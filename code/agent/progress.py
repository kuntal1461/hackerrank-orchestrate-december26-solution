"""Lightweight live progress for long local runs (M03-T05).

One line per event goes to stderr (flushed) and to ``<work dir>/progress.log``. ``<work dir>/status.json`` always
holds the current snapshot (phase, model, case, counts, elapsed), so ``cat`` or ``tail -f`` shows where a run is.
No case data beyond the case ID is written, and no credentials.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import TextIO


class Progress:
    def __init__(self, out_dir: Path, stream: TextIO | None = sys.stderr) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        self.log, self.status = out_dir / "progress.log", out_dir / "status.json"
        self.stream = stream
        self.run_t0 = time.perf_counter()
        self.phase_name, self.model, self.total = "", "", 0
        self.i = self.ok = self.failed = self.skipped = 0
        self.item: str | None = None
        self.t0 = self.item_t0 = self.run_t0

    def _emit(self, msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}"
        if self.stream is not None:
            print(line, file=self.stream, flush=True)
        with self.log.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        snap = {"updated": time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), "phase": self.phase_name,
                "model": self.model, "current": self.item, "position": self.i, "total": self.total, "ok": self.ok,
                "failed": self.failed, "skipped": self.skipped,
                "pending": max(self.total - self.ok - self.failed - self.skipped, 0),
                "phase_elapsed_s": round(time.perf_counter() - self.t0, 1),
                "run_elapsed_s": round(time.perf_counter() - self.run_t0, 1)}
        tmp = self.status.with_suffix(".tmp")
        tmp.write_text(json.dumps(snap, indent=1), encoding="utf-8")
        tmp.replace(self.status)

    def _counts(self) -> str:
        return (f"ok={self.ok} failed={self.failed} skipped={self.skipped} "
                f"elapsed={time.perf_counter() - self.t0:.0f}s")

    def phase(self, name: str, model: str, total: int) -> None:
        self.phase_name, self.model, self.total = name, model, total
        self.i = self.ok = self.failed = self.skipped = 0
        self.item, self.t0 = None, time.perf_counter()
        self._emit(f"[{name}] phase start · model {model} · {total} item(s)")

    def start(self, item: str) -> None:
        self.i += 1
        self.item, self.item_t0 = item, time.perf_counter()
        self._emit(f"[{self.phase_name}] {self.i}/{self.total} {item} · {self.model} · running · {self._counts()}")

    def skip(self, item: str, why: str) -> None:
        self.i += 1
        self.skipped += 1
        self._emit(f"[{self.phase_name}] {self.i}/{self.total} {item} · skipped ({why})")

    def done(self, item: str, status: str) -> None:
        if status == "ok" or status.startswith("ok "):
            self.ok += 1
        else:
            self.failed += 1
        secs = time.perf_counter() - self.item_t0
        self.item = None
        self._emit(f"[{self.phase_name}] {item} · {status} in {secs:.0f}s · {self._counts()}")

    def end(self) -> None:
        self.item = None
        self._emit(f"[{self.phase_name}] phase end · {self._counts()}")
