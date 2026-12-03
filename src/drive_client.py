"""Google Drive access layer.

Three interchangeable read clients share one normalised record format (`DriveObject` dict):

* GoogleDriveApiClient   – official Drive API v3 (google-api-python-client), Shared Drive aware,
                            read-only scope unless the ExecutionGuard has authorised execution.
* ConnectorExportClient  – replays read-only metadata pages captured through the Claude Google
                            Drive connector (search_files JSON). Used when no API credential is
                            available locally. Provenance is recorded on every record.
* MockDriveClient        – in-memory Drive used by tests and DRY_RUN, with fault injection.

Mutation methods exist only on clients that implement them and ALWAYS call
ExecutionGuard.authorize() first. Non-idempotent operations (copy/create) are never retried
blindly: a timeout raises UncertainOutcome so the executor can reconcile.
"""
from __future__ import annotations

import glob
import json
import logging
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from .common import FOLDER_MIME, NATIVE_PREFIX, SHORTCUT_MIME, drive_url, split_ext
from .policy import ExecutionGuard, ProductionWriteBlocked

log = logging.getLogger("ngm.drive")

API_FIELDS = ("id,name,mimeType,parents,size,md5Checksum,sha1Checksum,sha256Checksum,createdTime,modifiedTime,version,"
              "trashed,driveId,webViewLink,shortcutDetails(targetId,targetMimeType),appProperties,"
              "capabilities(canCopy,canEdit,canAddChildren,canMoveItemWithinDrive,canTrash,canRename,canDownload),"
              "contentRestrictions,fileExtension")


class TransientDriveError(Exception):
    """Retryable error (HTTP 429/5xx, rate limit, connection reset)."""


class PermanentDriveError(Exception):
    """Non-retryable error (403 permission, 404 not found, invalid request) -> HOLD."""


class IdentityMismatch(PermissionError):
    """The authenticated Drive account is not the approved executing identity."""


class UncertainOutcome(Exception):
    """A mutation may or may not have been applied (timeout after send). Must be reconciled."""


@dataclass
class RetryPolicy:
    max_retries: int = 5
    base: float = 1.0
    cap: float = 64.0
    sleep: Callable[[float], None] = time.sleep

    def delay(self, attempt: int) -> float:
        # full jitter exponential backoff
        return random.uniform(0, min(self.cap, self.base * (2 ** attempt)))


def with_retry(fn: Callable[[], Any], retry: RetryPolicy, what: str = "request") -> Any:
    attempt = 0
    while True:
        try:
            return fn()
        except TransientDriveError as e:
            if attempt >= retry.max_retries:
                raise PermanentDriveError(f"{what}: retries exhausted ({e})") from e
            d = retry.delay(attempt)
            log.warning("transient error on %s (attempt %d): %s; backing off %.2fs", what, attempt + 1, e, d)
            retry.sleep(d)
            attempt += 1


def normalize(raw: dict[str, Any], provenance: str) -> dict[str, Any]:
    """Normalise a Drive API v3 or connector record into the internal DriveObject dict."""
    caps = raw.get("capabilities") or {}
    mime = raw.get("mimeType", "")
    name = raw.get("name", raw.get("title", ""))
    parents = raw.get("parents") or ([raw["parentId"]] if raw.get("parentId") else [])
    size = raw.get("size", raw.get("fileSize"))
    sc = raw.get("shortcutDetails") or {}
    checksum, ctype = None, None
    for k, t in (("sha256Checksum", "SHA256"), ("md5Checksum", "MD5"), ("sha1Checksum", "SHA1")):
        if raw.get(k):
            checksum, ctype = raw[k], t
            break
    ext = raw.get("fileExtension") or (split_ext(name)[1] if mime != FOLDER_MIME and not mime.startswith(NATIVE_PREFIX) else "")
    return {
        "id": raw["id"], "name": name, "mime_type": mime, "parent_id": parents[0] if parents else None,
        "parents": parents, "size_bytes": int(size) if size not in (None, "") else None,
        "created_time": raw.get("createdTime"), "modified_time": raw.get("modifiedTime"),
        "checksum": checksum, "checksum_type": ctype,
        "checksum_status": "AVAILABLE" if checksum else ("NOT_APPLICABLE" if mime == FOLDER_MIME or mime.startswith(NATIVE_PREFIX) else "NOT_AVAILABLE_FROM_SOURCE_API"),
        "is_folder": mime == FOLDER_MIME, "is_native": mime.startswith(NATIVE_PREFIX) and mime not in (FOLDER_MIME, SHORTCUT_MIME),
        "is_shortcut": mime == SHORTCUT_MIME, "shortcut_target_id": sc.get("targetId"), "shortcut_target_mime": sc.get("targetMimeType"),
        "can_edit": caps.get("canEdit"), "can_move": caps.get("canMoveItemWithinDrive"), "can_trash": caps.get("canTrash"),
        "can_copy": caps.get("canCopy"), "can_add_children": caps.get("canAddChildren"),
        "download_restricted": bool(raw.get("downloadRestriction")) and any(bool(v) for v in (raw.get("downloadRestriction") or {}).values()),
        "etag": raw.get("etag"), "version": raw.get("version"), "trashed": bool(raw.get("trashed")),
        "drive_id": raw.get("driveId", raw.get("sharedDriveId")), "url": raw.get("webViewLink") or raw.get("viewUrl") or drive_url(raw["id"], mime),
        "extension": (ext or "").lower(), "app_properties": raw.get("appProperties") or {}, "provenance": provenance,
    }


class DriveReader(Protocol):
    provenance: str

    def get(self, file_id: str) -> dict[str, Any]: ...

    def list_children(self, folder_id: str, page_token: str | None = None, page_size: int = 1000) -> tuple[list[dict[str, Any]], str | None]: ...


# --------------------------------------------------------------------------------------------
class GoogleDriveApiClient:
    """Official Drive API v3 client. Read-only scope by default."""

    provenance = "DRIVE_API_V3"
    READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
    WRITE_SCOPE = "https://www.googleapis.com/auth/drive"

    def __init__(self, credentials_path: Path, guard: ExecutionGuard | None = None, retry: RetryPolicy | None = None,
                 token_path: Path | None = None):
        self.guard = guard
        self.retry = retry or RetryPolicy()
        write = guard is not None and guard.policy.mode in ("APPROVED_EXECUTION", "ROLLBACK") and guard.policy.allow_production_write
        scopes = [self.WRITE_SCOPE if write else self.READ_SCOPE]
        self.auth_method = ""
        self.service = self._build_service(Path(credentials_path), scopes, token_path)

    def _build_service(self, cred_path: Path, scopes: list[str], token_path: Path | None):
        from googleapiclient.discovery import build  # local import: optional dependency at runtime
        info = json.loads(cred_path.read_text(encoding="utf-8"))
        if info.get("type") == "service_account":
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_file(str(cred_path), scopes=scopes)
            self.auth_method = "SERVICE_ACCOUNT"
        else:                                    # OAuth 2.0 Desktop app client: a separately stored user token per access level
            if not token_path or not Path(token_path).exists():
                raise PermanentDriveError("OAuth user token not found: run `python main.py auth` (browser consent) first.")
            creds = load_oauth_token(Path(token_path), scopes[0])
            self.auth_method = "OAUTH_DESKTOP_APP"
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    # ---- identity / capability (read-only) ---------------------------------------------------
    def about(self) -> dict[str, Any]:
        """Authenticated account (Drive API about.get). Never logged by this client."""
        res = self._exec(self.service.about().get(fields="user(emailAddress,permissionId)"), "about")
        return res.get("user") or {}

    def get_capabilities(self, file_id: str) -> dict[str, Any]:
        return self._exec(self.service.files().get(fileId=file_id, fields="id,name,mimeType,driveId,parents,capabilities",
                                                   supportsAllDrives=True), f"capabilities {file_id}")

    def get_drive(self, drive_id: str) -> dict[str, Any]:
        return self._exec(self.service.drives().get(driveId=drive_id, fields="id,name,capabilities,restrictions"), f"drive {drive_id}")

    def _exec(self, req, what: str):
        from googleapiclient.errors import HttpError

        def call():
            try:
                return req.execute(num_retries=0)
            except HttpError as e:
                status = getattr(e.resp, "status", 0)
                if status in (429, 500, 502, 503, 504) or (status == 403 and "rateLimitExceeded" in str(e)):
                    raise TransientDriveError(str(e)) from e
                raise PermanentDriveError(f"HTTP {status}: {e}") from e
            except (TimeoutError, ConnectionError, OSError) as e:
                raise TransientDriveError(str(e)) from e
        return with_retry(call, self.retry, what)

    def get(self, file_id: str) -> dict[str, Any]:
        raw = self._exec(self.service.files().get(fileId=file_id, fields=API_FIELDS, supportsAllDrives=True), f"get {file_id}")
        return normalize(raw, self.provenance)

    def list_children(self, folder_id: str, page_token: str | None = None, page_size: int = 1000):
        req = self.service.files().list(q=f"'{folder_id}' in parents and trashed = false", pageSize=page_size, pageToken=page_token,
                                        fields=f"nextPageToken, files({API_FIELDS})", supportsAllDrives=True,
                                        includeItemsFromAllDrives=True, corpora="allDrives", orderBy="folder,name")
        res = self._exec(req, f"list {folder_id}")
        return [normalize(f, self.provenance) for f in res.get("files", [])], res.get("nextPageToken")

    def permissions(self, file_id: str) -> list[dict[str, Any]]:
        """Read-only: principals, roles and whether each grant is inherited (permissionDetails)."""
        out, token = [], None
        while True:
            res = self._exec(self.service.permissions().list(fileId=file_id, supportsAllDrives=True, pageSize=100, pageToken=token,
                                                             fields="nextPageToken, permissions(id,role,type,permissionDetails(inherited,role,permissionType))"),
                             f"permissions {file_id}")
            for p in res.get("permissions", []):
                det = p.get("permissionDetails") or []
                out.append({"id": p.get("id"), "role": p.get("role"), "type": p.get("type"),
                            "inherited": bool(det) and all(bool(d.get("inherited")) for d in det)})
            token = res.get("nextPageToken")
            if not token:
                return out

    def find_by_app_property(self, parent_id: str, key: str, value: str) -> list[dict[str, Any]]:
        q = f"'{parent_id}' in parents and trashed = false and appProperties has {{ key='{key}' and value='{value}' }}"
        res = self._exec(self.service.files().list(q=q, fields=f"files({API_FIELDS})", supportsAllDrives=True,
                                                   includeItemsFromAllDrives=True, corpora="allDrives"), "find appProperty")
        return [normalize(f, self.provenance) for f in res.get("files", [])]

    # ---- guarded mutations (never retried blindly) -------------------------------------------
    def _mutate(self, op: str, action_id: str, req, what: str):
        if self.guard is None:
            raise ProductionWriteBlocked("No execution guard configured.")
        self.guard.authorize(op, action_id)
        from googleapiclient.errors import HttpError
        try:
            return req.execute(num_retries=0)
        except HttpError as e:
            status = getattr(e.resp, "status", 0)
            if status in (429, 500, 502, 503, 504):
                raise UncertainOutcome(f"{what}: HTTP {status}") from e
            raise PermanentDriveError(f"{what}: HTTP {status}: {e}") from e
        except (TimeoutError, ConnectionError, OSError) as e:
            raise UncertainOutcome(f"{what}: {e}") from e

    def create_folder(self, name: str, parent_id: str, action_id: str, app_properties: dict[str, str]) -> dict[str, Any]:
        body = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id], "appProperties": app_properties}
        return normalize(self._mutate("create_folder", action_id, self.service.files().create(body=body, fields=API_FIELDS, supportsAllDrives=True), "create_folder"), self.provenance)

    def copy_file(self, file_id: str, parent_id: str, name: str, action_id: str, app_properties: dict[str, str]) -> dict[str, Any]:
        body = {"name": name, "parents": [parent_id], "appProperties": app_properties}
        return normalize(self._mutate("copy_file", action_id, self.service.files().copy(fileId=file_id, body=body, fields=API_FIELDS, supportsAllDrives=True), "copy_file"), self.provenance)

    def create_file(self, name: str, parent_id: str, local_path: Path, mime_type: str, action_id: str,
                    app_properties: dict[str, str]) -> dict[str, Any]:
        from googleapiclient.http import MediaFileUpload
        body = {"name": name, "parents": [parent_id], "appProperties": app_properties}
        media = MediaFileUpload(str(local_path), mimetype=mime_type, resumable=False)
        req = self.service.files().create(body=body, media_body=media, fields=API_FIELDS, supportsAllDrives=True)
        return normalize(self._mutate("create_file", action_id, req, "create_file"), self.provenance)

    def move_file(self, file_id: str, old_parent: str, new_parent: str, action_id: str) -> dict[str, Any]:
        req = self.service.files().update(fileId=file_id, addParents=new_parent, removeParents=old_parent, fields=API_FIELDS, supportsAllDrives=True)
        return normalize(self._mutate("move_file", action_id, req, "move_file"), self.provenance)


# --------------------------------------------------------------------------------------------
# OAuth 2.0 Desktop app tokens (read-only and write tokens are separate files; secrets are never printed)
def _token_scopes(path: Path) -> set[str]:
    return set(json.loads(Path(path).read_text(encoding="utf-8")).get("scopes") or [])


def save_oauth_token(path: Path, creds) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(creds.to_json(), encoding="utf-8")
    tmp.replace(path)


def load_oauth_token(path: Path, required_scope: str, refresh_request=None):
    """Load a stored user token; the token must carry exactly the access level requested (a write token is never used for a
    read-only step and a read-only token never for execution). Expired access tokens are refreshed with the refresh token
    and the file is updated; a token that cannot be refreshed is rejected (re-run the consent flow)."""
    from google.oauth2.credentials import Credentials
    granted = _token_scopes(path)
    want_write = required_scope == GoogleDriveApiClient.WRITE_SCOPE
    if want_write and GoogleDriveApiClient.WRITE_SCOPE not in granted:
        raise PermanentDriveError("The supplied OAuth token is READ-ONLY; execution needs the separately authorised write token.")
    if not want_write and (GoogleDriveApiClient.READ_SCOPE not in granted or GoogleDriveApiClient.WRITE_SCOPE in granted):
        raise PermanentDriveError("Read-only steps require the read-only OAuth token (drive.readonly only); a write token is not used here.")
    creds = Credentials.from_authorized_user_file(str(path), sorted(granted))
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            if refresh_request is None:
                from google.auth.transport.requests import Request
                refresh_request = Request()
            creds.refresh(refresh_request)
            save_oauth_token(path, creds)
        else:
            raise PermanentDriveError("OAuth token is invalid and cannot be refreshed: re-run `python main.py auth`.")
    return creds


def oauth_authorize(client_secrets: Path, token_path: Path, write: bool, flow_factory=None):
    """Browser-based consent (InstalledAppFlow, loopback redirect). Returns the credentials and stores the token file."""
    scope = GoogleDriveApiClient.WRITE_SCOPE if write else GoogleDriveApiClient.READ_SCOPE
    if flow_factory is None:
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow_factory = InstalledAppFlow.from_client_secrets_file
    flow = flow_factory(str(client_secrets), [scope])
    creds = flow.run_local_server(port=0, open_browser=True,
                                  authorization_prompt_message="Browser-аар Google account-аа сонгож зөвшөөрнө үү (URL-г хуваалцахгүй).",
                                  success_message="Authorization complete. You may close this window.")
    save_oauth_token(Path(token_path), creds)
    return creds


def identity_digest(email: str) -> str:
    import hashlib
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()


def verify_identity(client, expected: dict[str, Any] | None) -> dict[str, Any]:
    """Compare the authenticated account (about.get) with the approved executing identity stored as a sha256 digest
    (no address is written to configuration, logs or reports). Raises IdentityMismatch on any difference."""
    user = client.about()
    email = user.get("emailAddress") or ""
    dig = identity_digest(email)
    exp = (expected or {}).get("account_sha256")
    if not exp:
        raise IdentityMismatch("No approved executing identity is configured (migration_config.executor_identity).")
    if dig != exp:
        raise IdentityMismatch("The authenticated Google account is NOT the approved executing identity; nothing was done.")
    return {"identity_match": True, "account_sha256": dig, "account_domain": email.split("@")[-1].lower() if "@" in email else ""}


# --------------------------------------------------------------------------------------------
class ConnectorExportClient:
    """Replays metadata pages captured read-only through the Google Drive connector.

    The pages are JSON objects {files:[...], nextPageToken?}. Records from all pages are merged by
    Drive ID (search pagination may repeat items). The client answers list_children() from the
    merged parentId index, so the normal recursive traversal + exclusion logic is applied.
    """

    provenance = "DRIVE_CONNECTOR_EXPORT"

    def __init__(self, page_globs: list[str], root_records: list[dict[str, Any]] | None = None):
        self.pages: list[str] = []
        self.records: dict[str, dict[str, Any]] = {}
        self.page_stats: list[dict[str, Any]] = []
        for g in page_globs:
            for p in sorted(glob.glob(g)):
                self.pages.append(p)
                data = json.loads(Path(p).read_text(encoding="utf-8"))
                files = data.get("files", [])
                self.page_stats.append({"page": Path(p).name, "items": len(files), "has_next": bool(data.get("nextPageToken"))})
                for f in files:
                    self.records[f["id"]] = normalize(f, self.provenance)
        for r in root_records or []:
            self.records.setdefault(r["id"], normalize(r, self.provenance))
        self.children: dict[str, list[str]] = {}
        for rid, r in self.records.items():
            for par in r["parents"]:
                self.children.setdefault(par, []).append(rid)
        for k in self.children:
            self.children[k].sort(key=lambda i: (not self.records[i]["is_folder"], self.records[i]["name"].casefold(), i))

    def get(self, file_id: str) -> dict[str, Any]:
        if file_id not in self.records:
            raise PermanentDriveError(f"{file_id} not present in connector export")
        return self.records[file_id]

    def list_children(self, folder_id: str, page_token: str | None = None, page_size: int = 1000):
        ids = self.children.get(folder_id, [])
        start = int(page_token or 0)
        chunk = ids[start:start + page_size]
        nxt = str(start + page_size) if start + page_size < len(ids) else None
        return [self.records[i] for i in chunk], nxt


# --------------------------------------------------------------------------------------------
class MockDriveClient:
    """In-memory Drive for tests and DRY_RUN. Supports fault injection and guarded mutations."""

    provenance = "MOCK"

    def __init__(self, records: list[dict[str, Any]] | None = None, guard: ExecutionGuard | None = None, dry_run: bool = False):
        self.store: dict[str, dict[str, Any]] = {}
        self.guard = guard
        self.dry_run = dry_run
        self.calls: list[tuple[str, Any]] = []
        self.fail_list_once: set[str] = set()
        self.transient_failures: dict[str, int] = {}
        self.timeout_after_commit: set[str] = set()   # action ids whose copy "succeeds" but caller sees a timeout
        self.permanent_fail: set[str] = set()
        self._seq = 0
        for r in records or []:
            self.add(r)

    def add(self, raw: dict[str, Any]) -> dict[str, Any]:
        rec = raw if "mime_type" in raw else normalize(raw, self.provenance)
        self.store[rec["id"]] = rec
        return rec

    def _new_id(self) -> str:
        self._seq += 1
        return f"MOCK{self._seq:06d}"

    def get(self, file_id: str) -> dict[str, Any]:
        self.calls.append(("get", file_id))
        if file_id not in self.store:
            raise PermanentDriveError(f"404 {file_id}")
        return dict(self.store[file_id])

    def list_children(self, folder_id: str, page_token: str | None = None, page_size: int = 1000):
        self.calls.append(("list", folder_id, page_token))
        if folder_id in self.fail_list_once:
            self.fail_list_once.discard(folder_id)
            raise TransientDriveError("simulated 503")
        if self.transient_failures.get(folder_id, 0) > 0:
            self.transient_failures[folder_id] -= 1
            raise TransientDriveError("simulated 429")
        ids = sorted([i for i, r in self.store.items() if folder_id in r["parents"] and not r.get("trashed")],
                     key=lambda i: (not self.store[i]["is_folder"], self.store[i]["name"].casefold(), i))
        start = int(page_token or 0)
        nxt = str(start + page_size) if start + page_size < len(ids) else None
        return [dict(self.store[i]) for i in ids[start:start + page_size]], nxt

    def find_by_app_property(self, parent_id: str, key: str, value: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.store.values() if parent_id in r["parents"] and r.get("app_properties", {}).get(key) == value]

    MOCK_PERMISSIONS = [{"id": "MOCK-DRIVE-MEMBERS", "role": "fileOrganizer", "type": "group", "inherited": True}]

    def permissions(self, file_id: str) -> list[dict[str, Any]]:
        self.calls.append(("permissions", file_id))
        if file_id not in self.store:
            raise PermanentDriveError(f"404 {file_id}")
        return [dict(p) for p in self.store[file_id].get("permissions") or self.MOCK_PERMISSIONS]

    def _authorize(self, op: str, action_id: str) -> None:
        self.calls.append((op, action_id))
        if self.dry_run:
            return  # DRY_RUN mutates only the in-memory mock, never production
        if self.guard is None:
            raise ProductionWriteBlocked("No execution guard configured.")
        self.guard.authorize(op, action_id)

    def _maybe_fail(self, action_id: str, rec: dict[str, Any] | None):
        if action_id in self.permanent_fail:
            raise PermanentDriveError(f"simulated 403 for {action_id}")
        if action_id in self.timeout_after_commit:
            self.timeout_after_commit.discard(action_id)
            raise UncertainOutcome(f"simulated timeout after commit for {action_id}")
        return rec

    def create_folder(self, name: str, parent_id: str, action_id: str, app_properties: dict[str, str]) -> dict[str, Any]:
        self._authorize("create_folder", action_id)
        rec = self.add({"id": self._new_id(), "name": name, "mimeType": FOLDER_MIME, "parents": [parent_id], "appProperties": app_properties})
        return dict(self._maybe_fail(action_id, rec))

    def copy_file(self, file_id: str, parent_id: str, name: str, action_id: str, app_properties: dict[str, str]) -> dict[str, Any]:
        self._authorize("copy_file", action_id)
        src = self.store[file_id]
        raw = {"id": self._new_id(), "name": name, "mimeType": src["mime_type"], "parents": [parent_id],
               "size": src["size_bytes"], "md5Checksum": src["checksum"] if src["checksum_type"] == "MD5" else None,
               "appProperties": app_properties}
        rec = self.add(raw)
        return dict(self._maybe_fail(action_id, rec))

    def create_file(self, name: str, parent_id: str, local_path: Path, mime_type: str, action_id: str,
                    app_properties: dict[str, str]) -> dict[str, Any]:
        self._authorize("create_file", action_id)
        size = Path(local_path).stat().st_size if Path(local_path).exists() else 0
        rec = self.add({"id": self._new_id(), "name": name, "mimeType": mime_type, "parents": [parent_id], "size": size,
                        "appProperties": app_properties})
        return dict(self._maybe_fail(action_id, rec))

    def move_file(self, file_id: str, old_parent: str, new_parent: str, action_id: str) -> dict[str, Any]:
        self._authorize("move_file", action_id)
        rec = self.store[file_id]
        if old_parent not in rec["parents"]:
            raise PermanentDriveError(f"{file_id} not in expected parent {old_parent}")
        rec["parents"] = [new_parent if p == old_parent else p for p in rec["parents"]]
        rec["parent_id"] = rec["parents"][0]
        return dict(self._maybe_fail(action_id, rec))

    def delete_file(self, file_id: str, action_id: str = "") -> None:  # exists only to prove it is blocked
        if self.guard is None:
            raise ProductionWriteBlocked("delete not permitted")
        self.guard.authorize("delete_file", action_id)

    def walk(self, root: str) -> Iterator[dict[str, Any]]:
        stack = [root]
        while stack:
            fid = stack.pop()
            for r in self.store.values():
                if fid in r["parents"]:
                    yield r
                    if r["is_folder"]:
                        stack.append(r["id"])
