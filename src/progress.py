"""Live terminal progress for execution / dry-run / rollback (no third-party dependency).

On an interactive terminal it redraws a compact dashboard in place:

  NGM MIGRATION  mode=APPROVED_EXECUTION  run=RUN-...  plan=...-MP2.0-xxxx
  Overall  [##########--------------]  41.2%  721/1751  elapsed 00:03:12  ETA 00:04:35
  Stage    S6_COPY                     [#######-------]  311/1198
  Copied   2.31 GiB / 5.60 GiB   done=700 reused=21 hold=0 failed=0
  Current  ACT-1A2B…  copy_file  20260601_trench_photo_012.jpg

Stage transitions and every HOLD/FAILED are printed as permanent lines, so the scroll-back
is an execution transcript. When stdout is not a TTY (log file, CI) it prints one line every
`line_every` actions instead of redrawing. Untrusted names are stripped of control characters.
"""
from __future__ import annotations

import re
import sys
import time
from collections import Counter
from typing import Any, TextIO

_CTRL = re.compile(r"[\x00-\x1f\x7f]")
STAGE_LABELS = {"S0_PRECHECK": "Pre-checks (approval, source refresh, capability)", "S1_ARCHIVE_CREATE": "Archive structure",
                "S2_ARCHIVE_MOVE": "Archive: relocate legacy branches intact", "S3_ARCHIVE_VERIFY": "Archive preservation gate",
                "S4_FOLDER_CREATE": "New standard folder skeleton", "S5_REGISTER_CREATE": "Mandatory register files",
                "S6_COPY": "Server-side copies", "S7_POST_VERIFY": "Post-migration verification"}


def _fmt_t(s: float) -> str:
    s = int(max(0, s))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _fmt_b(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.2f} TiB"


def _bar(frac: float, width: int) -> str:
    frac = min(1.0, max(0.0, frac))
    k = int(round(frac * width))
    return "[" + "#" * k + "-" * (width - k) + "]"


def _clean(s: Any, n: int = 70) -> str:
    t = _CTRL.sub("?", str(s or ""))
    return t if len(t) <= n else t[: n - 1] + "…"


class TerminalProgress:
    def __init__(self, stream: TextIO | None = None, interactive: bool | None = None, line_every: int = 50, min_redraw_s: float = 0.1):
        self.out = stream or sys.stdout
        self.tty = self.out.isatty() if interactive is None else interactive
        self.line_every = line_every
        self.min_redraw = min_redraw_s
        self.lines_drawn = 0
        self.last_draw = 0.0

    # -- lifecycle -------------------------------------------------------------------------
    def start(self, actions: list[dict[str, Any]], mode: str, run_id: str, plan_version: str, already_done: set[str] | None = None) -> None:
        self.mode, self.run_id, self.plan = mode, run_id, plan_version
        self.total = len(actions)
        self.stage_total = Counter(a["stage"] for a in actions)
        self.stage_done: Counter = Counter()
        self.bytes_total = sum((a.get("expected_source") or {}).get("size_bytes") or 0 for a in actions if a["operation"] == "copy_file")
        self.bytes_done = 0
        self.counts: Counter = Counter()
        self.t0 = time.monotonic()
        self.current = ""
        self.stage = ""
        self.processed = 0
        self.resumed = 0
        done = already_done or set()
        for a in actions:
            if a["action_id"] in done:
                self._account(a, "SKIPPED_DONE")
                self.resumed += 1
        self._line(f"NGM MIGRATION started  mode={mode}  run={run_id}  plan={plan_version}  actions={self.total}"
                   + (f"  (resume: {self.resumed} already verified)" if self.resumed else ""))
        if mode == "DRY_RUN":
            self._line("DRY RUN – mock Drive only; no production object is created, moved or copied.")

    def update(self, action: dict[str, Any], state: str, detail: str = "") -> None:
        if action["stage"] != self.stage:
            if self.stage:
                self._stage_summary(self.stage)
            self.stage = action["stage"]
            self._line(f"▶ {self.stage}  {STAGE_LABELS.get(self.stage, '')}  ({self.stage_total[self.stage]} actions)")
        self.current = f"{action['action_id'][:20]}  {action['operation']}  {_clean(action.get('destination_name') or action.get('gate') or '')}"
        self._account(action, state)
        if state in ("HOLD", "FAILED_RETRYABLE"):
            self._line(f"  !! {state}  {action['action_id']}  {action['operation']}  {_clean(action.get('destination_name'), 60)}  -> {_clean(detail, 160)}")
        self._draw()

    def finish(self, status: str, summary: dict[str, Any] | None = None) -> None:
        if self.stage:
            self._stage_summary(self.stage)
        self._draw(force=True)
        if self.tty:
            self.out.write("\n")
        el = time.monotonic() - self.t0
        self._line(f"NGM MIGRATION finished  status={status}  elapsed={_fmt_t(el)}  done={self.counts['DONE_VERIFIED']} "
                   f"reused={self.counts['REUSED']} skipped(resume)={self.counts['SKIPPED_DONE']} hold={self.counts['HOLD']} "
                   f"failed={self.counts['FAILED_RETRYABLE']}  copied={_fmt_b(self.bytes_done)}")
        if summary:
            self._line("  " + "  ".join(f"{k}={v}" for k, v in summary.items()))

    # -- internals -------------------------------------------------------------------------
    def _account(self, a: dict[str, Any], state: str) -> None:
        self.counts[state] += 1
        if state in ("DONE_VERIFIED", "REUSED", "SKIPPED_DONE"):
            self.stage_done[a["stage"]] += 1
            self.processed += 1
            if a["operation"] == "copy_file":
                self.bytes_done += (a.get("expected_source") or {}).get("size_bytes") or 0

    def _stage_summary(self, stage: str) -> None:
        self._clear()
        self._line(f"  ✓ {stage}: {self.stage_done[stage]}/{self.stage_total[stage]} verified")

    def _eta(self) -> str:
        el = time.monotonic() - self.t0
        work = self.processed - self.resumed
        if work <= 0:
            return "--:--:--"
        rate = el / work
        return _fmt_t(rate * (self.total - self.processed))

    def _draw(self, force: bool = False) -> None:
        now = time.monotonic()
        if self.tty:
            if not force and now - self.last_draw < self.min_redraw:
                return
            self.last_draw = now
            frac = self.processed / self.total if self.total else 1.0
            st_tot = self.stage_total.get(self.stage, 0) or 1
            rows = [
                f"Overall  {_bar(frac, 30)} {frac * 100:5.1f}%  {self.processed}/{self.total}  elapsed {_fmt_t(now - self.t0)}  ETA {self._eta()}",
                f"Stage    {self.stage:<20} {_bar(self.stage_done[self.stage] / st_tot, 20)}  {self.stage_done[self.stage]}/{self.stage_total.get(self.stage, 0)}",
                f"Copied   {_fmt_b(self.bytes_done)} / {_fmt_b(self.bytes_total)}   done={self.counts['DONE_VERIFIED']} reused={self.counts['REUSED']} "
                f"hold={self.counts['HOLD']} failed={self.counts['FAILED_RETRYABLE']}",
                f"Current  {self.current}",
            ]
            self._clear()
            self.out.write("\n".join(rows))
            self.out.flush()
            self.lines_drawn = len(rows)
        elif force or self.processed % self.line_every == 0:
            self.out.write(f"[{_fmt_t(now - self.t0)}] {self.processed}/{self.total} {self.stage} done={self.counts['DONE_VERIFIED']} "
                           f"hold={self.counts['HOLD']} copied={_fmt_b(self.bytes_done)} ETA {self._eta()}\n")
            self.out.flush()

    def _clear(self) -> None:
        if self.tty and self.lines_drawn:
            self.out.write("\r" + "\x1b[2K" + ("\x1b[1A\x1b[2K" * (self.lines_drawn - 1)) + "\r")
            self.lines_drawn = 0

    def _line(self, text: str) -> None:
        self._clear()
        self.out.write(text + "\n")
        self.out.flush()


class NullProgress:
    def start(self, *a: Any, **k: Any) -> None: ...
    def update(self, *a: Any, **k: Any) -> None: ...
    def finish(self, *a: Any, **k: Any) -> None: ...
