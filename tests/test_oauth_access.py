"""Group 6 (BK26-APR-20261203-006): OAuth 2.0 Desktop app executing identity and DEC-PATH-01 path exception scope.
No network: Google libraries are replaced by fakes; nothing is written to Drive."""
from __future__ import annotations

import csv
import datetime as dt
import json

import pytest

from src import drive_client as dc
from src import pipeline as P
from tests.conftest import make_workspace, mock_records

READ, WRITE = dc.GoogleDriveApiClient.READ_SCOPE, dc.GoogleDriveApiClient.WRITE_SCOPE
APPROVED = "approved.user@example.org"


def _token(path, scopes, expired=False):
    exp = dt.datetime.utcnow() + dt.timedelta(hours=(-1 if expired else 1))
    path.write_text(json.dumps({"token": "AT-OLD", "refresh_token": "RT-SECRET", "client_id": "cid", "client_secret": "csecret",
                                "token_uri": "https://oauth2.googleapis.com/token", "scopes": scopes,
                                "expiry": exp.strftime("%Y-%m-%dT%H:%M:%SZ")}), encoding="utf-8")
    return path


class _FakeClient:
    def __init__(self, email):
        self.email = email

    def about(self):
        return {"emailAddress": self.email, "permissionId": "p1"}


def _ws(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ws = make_workspace(tmp_path)
    ws.mc["executor_identity"] = {"account_sha256": dc.identity_digest(APPROVED), "auth_method": "OAUTH_DESKTOP_APP"}
    return ws


def test_oa01_oauth_desktop_authorization_stores_readonly_token_without_printing(tmp_path, capsys):
    seen = {}

    class Creds:
        def to_json(self):
            return json.dumps({"token": "AT-SECRET", "refresh_token": "RT-SECRET", "scopes": [READ]})

    class Flow:
        def run_local_server(self, **kw):
            seen["kw"] = kw
            return Creds()

    def factory(path, scopes):
        seen["scopes"] = scopes
        return Flow()
    tok = tmp_path / "secrets" / "token_readonly.json"
    dc.oauth_authorize(tmp_path / "client.json", tok, write=False, flow_factory=factory)
    assert seen["scopes"] == [READ] and seen["kw"]["port"] == 0 and seen["kw"]["open_browser"] is True
    assert json.loads(tok.read_text())["scopes"] == [READ]
    out = capsys.readouterr()
    assert "SECRET" not in out.out + out.err                                              # secrets never printed


def test_oa02_expired_token_is_refreshed_and_saved(tmp_path, monkeypatch):
    from google.oauth2 import credentials as gc
    tok = _token(tmp_path / "token_readonly.json", [READ], expired=True)

    def fake_refresh(self, request):
        self.token = "AT-NEW"
        self.expiry = dt.datetime.utcnow() + dt.timedelta(hours=1)
    monkeypatch.setattr(gc.Credentials, "refresh", fake_refresh)
    creds = dc.load_oauth_token(tok, READ, refresh_request=object())
    assert creds.valid and creds.token == "AT-NEW"
    assert json.loads(tok.read_text())["token"] == "AT-NEW"                               # refreshed token persisted
    # a token that cannot be refreshed is rejected
    bad = _token(tmp_path / "t2.json", [READ], expired=True)
    d = json.loads(bad.read_text())
    d.pop("refresh_token")
    bad.write_text(json.dumps(d))
    with pytest.raises(Exception):
        dc.load_oauth_token(bad, READ, refresh_request=object())


def test_oa03_readonly_and_write_tokens_are_separate(tmp_path):
    ro = _token(tmp_path / "ro.json", [READ])
    rw = _token(tmp_path / "rw.json", [WRITE])
    assert dc.load_oauth_token(ro, READ).token == "AT-OLD"
    with pytest.raises(dc.PermanentDriveError, match="READ-ONLY"):
        dc.load_oauth_token(ro, WRITE)                                                    # never executes with a read-only token
    with pytest.raises(dc.PermanentDriveError, match="read-only OAuth token"):
        dc.load_oauth_token(rw, READ)                                                     # write token not used for read-only steps


def test_oa04_incorrect_executing_account_rejected(tmp_path, monkeypatch):
    exp = {"account_sha256": dc.identity_digest(APPROVED)}
    ok = dc.verify_identity(_FakeClient(APPROVED.upper()), exp)
    assert ok["identity_match"] and ok["account_domain"] == "example.org" and APPROVED not in json.dumps(ok)
    with pytest.raises(dc.IdentityMismatch):
        dc.verify_identity(_FakeClient("someone.else@example.org"), exp)
    with pytest.raises(dc.IdentityMismatch):
        dc.verify_identity(_FakeClient(APPROVED), {})                                     # no approved identity -> no PASS
    # the auth step discards a token obtained for a non-approved account
    ws = _ws(tmp_path / "w")
    cs = tmp_path / "client.json"
    cs.write_text(json.dumps({"installed": {"client_id": "x"}}))
    tok = tmp_path / "token_readonly.json"
    monkeypatch.setattr(dc, "oauth_authorize", lambda c, t, w: _token(t, [READ]))
    monkeypatch.setattr(dc.GoogleDriveApiClient, "_build_service", staticmethod(lambda p, s, t: None))
    monkeypatch.setattr(dc.GoogleDriveApiClient, "about", lambda self: {"emailAddress": "someone.else@example.org"})
    with pytest.raises(P.NotAuthorized, match="NOT the approved"):
        P.step_auth(ws, cs, tok, "readonly")
    assert not tok.exists()
    monkeypatch.setattr(dc.GoogleDriveApiClient, "about", lambda self: {"emailAddress": APPROVED})
    out = P.step_auth(ws, cs, tok, "readonly")
    assert out["status"] == "AUTHORIZED" and out["access"] == "READ_ONLY" and tok.exists() and APPROVED not in json.dumps(out)


def test_oa05_readonly_client_and_service_account_backward_compatible(tmp_path, monkeypatch):
    import googleapiclient.discovery as gd
    from google.oauth2 import service_account
    seen = {}
    monkeypatch.setattr(gd, "build", lambda *a, **k: "SERVICE")
    monkeypatch.setattr(service_account.Credentials, "from_service_account_file",
                        classmethod(lambda cls, p, scopes: seen.setdefault("sa", scopes)))
    sa = tmp_path / "sa.json"
    sa.write_text(json.dumps({"type": "service_account"}))
    c = dc.GoogleDriveApiClient(sa)
    assert c.auth_method == "SERVICE_ACCOUNT" and seen["sa"] == [READ]                    # unchanged: read-only scope by default
    cs = tmp_path / "client.json"
    cs.write_text(json.dumps({"installed": {"client_id": "x"}}))
    c2 = dc.GoogleDriveApiClient(cs, token_path=_token(tmp_path / "ro.json", [READ]))
    assert c2.auth_method == "OAUTH_DESKTOP_APP"
    with pytest.raises(dc.PermanentDriveError, match="auth"):
        dc.GoogleDriveApiClient(cs)                                                       # OAuth without token -> consent flow first


def test_oa06_secrets_must_be_outside_repository(tmp_path):
    with pytest.raises(P.NotAuthorized, match="outside the repository"):
        P._secret_file(P.ROOT / "config" / "credentials.json", "--credentials", must_exist=False)
    assert P._secret_file(tmp_path / "x.json", "--token", must_exist=False).name == "x.json"


def test_oa07_production_execution_protection(tmp_path, monkeypatch):
    ws = _ws(tmp_path / "w")
    called = {}
    monkeypatch.setattr(dc, "oauth_authorize", lambda *a: called.setdefault("flow", True))
    cs = tmp_path / "client.json"
    cs.write_text("{}")
    with pytest.raises(P.NotAuthorized, match="NOT_AUTHORIZED"):
        P.step_auth(ws, cs, tmp_path / "token_write.json", "write")                      # write scope only inside the final approval
    assert "flow" not in called
    with pytest.raises(P.NotAuthorized):
        P.step_execute(ws, "execute", P.ROOT / "config" / "execution_policy.json", None, None, cs, None,
                       token=_token(tmp_path / "rw.json", [WRITE]))
    pol = json.loads((P.ROOT / "config" / "execution_policy.json").read_text(encoding="utf-8"))
    assert pol["mode"] == "MIGRATION_PLAN" and pol["allow_production_write"] is False and pol["allow_production_delete"] is False


def test_oa08_path_exception_limited_to_named_files(tmp_path):
    from src.drive_client import MockDriveClient
    F = "application/vnd.google-apps.folder"
    longname = "L" * 90
    recs = mock_records() + [
        {"id": "M-PL1", "name": longname + "1", "mimeType": F, "parents": ["M-TGT"]},
        {"id": "M-PL2", "name": longname + "2", "mimeType": F, "parents": ["M-PL1"]},
        {"id": "M-PLA", "name": "a.csv", "mimeType": "text/csv", "parents": ["M-PL2"], "size": 3},
        {"id": "M-PLB", "name": "b.csv", "mimeType": "text/csv", "parents": ["M-PL2"], "size": 4}]
    ws = make_workspace(tmp_path)
    ws.pc["path_exception_policy"] = {"policy_id": "PE-T", "approval_status": "APPROVED", "approval_ref": "REF-T", "file_ids": ["M-PLA"]}
    P.step_scan(ws, scan_id="SCAN-PE", client=MockDriveClient(recs))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    bl = {a["source_id"]: a["blockers"] for a in plan["actions"] if a["operation"] == "copy_file"}
    rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
    assert "PATH_LENGTH_OR_PORTABILITY_EXCEPTION_PENDING" not in bl["M-PLA"] and "PATH_EXCEPTION_APPROVED[PE-T]" in rows["M-PLA"]["reason"]
    assert "PATH_LENGTH_OR_PORTABILITY_EXCEPTION_PENDING" in bl["M-PLB"]                 # never extended to other files
    assert rows["M-PLA"]["proposed_physical_filename"] == "a.csv"                         # name unchanged
    with open(ws.d("05_Migration_Plan") / "PATH_EXCEPTION_REGISTER.csv", encoding="utf-8-sig") as fh:
        reg = {r["source_file_id"]: r for r in csv.DictReader(fh)}
    assert reg["M-PLA"]["exception_status"] == "APPROVED" and reg["M-PLA"]["approval_ref"] == "REF-T"
    assert reg["M-PLB"]["exception_status"] == "PENDING" and reg["M-PLB"]["approval_ref"] == ""
    a = reg["M-PLA"]
    assert int(a["added_characters"]) == int(a["new_path_length"]) - int(a["original_path_length"])
    assert a["new_longer_than_source"] in ("YES", "NO") and a["qgis_qfield_openability"].startswith("NOT_TESTED")
