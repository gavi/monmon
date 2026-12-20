"""Take one process snapshot per tick. Sorting and filtering reuse the CPU deltas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import psutil

if TYPE_CHECKING:
    from .gpu import GpuActivity


def display_name(name: str) -> str:
    """Keep process names on one line without terminal control characters."""
    return "".join(c if c.isprintable() else " " for c in name).strip() or "?"


@dataclass
class ProcInfo:
    pid: int
    name: str
    cpu_percent: float | None  # may exceed 100 on multi-core
    mem_mb: float | None
    # Preserve the original identity for psutil's PID reuse check on terminate().
    process: psutil.Process | None = None
    gpu_seconds: float | None = None


def prime() -> None:
    """Seed the per-process CPU timers before the first visible sample."""
    for p in psutil.process_iter():
        try:
            p.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def snapshot(gpu: GpuActivity | None = None) -> list[ProcInfo]:
    rows: dict[int, ProcInfo] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            mem = p.info["memory_info"]
            rows[p.pid] = ProcInfo(
                pid=p.pid,
                name=display_name(p.info["name"] or "?"),
                cpu_percent=p.cpu_percent(None),
                mem_mb=mem.rss / (1024 * 1024) if mem else None,
                process=p,
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if gpu:
        for pid, seconds in gpu.seconds.items():
            # System clients such as WindowServer may have GPU counters even
            # when psutil cannot read them. Keep those rows read-only.
            if pid not in rows:
                rows[pid] = ProcInfo(pid, gpu.names[pid], None, None)
            rows[pid].gpu_seconds = seconds
    return list(rows.values())


def top(rows: list[ProcInfo], by: str, contains: str, limit: int | None = None) -> list[ProcInfo]:
    """Filter all processes, ranking unavailable measurements last."""
    needle = contains.casefold().strip()
    matches = (r for r in rows if needle in r.name.casefold() or needle in str(r.pid))
    attr = {"cpu": "cpu_percent", "mem": "mem_mb", "gpu": "gpu_seconds"}[by]

    def score(row: ProcInfo) -> float:
        value = getattr(row, attr)
        return value if value is not None else -1

    return sorted(matches, key=score, reverse=True)[:limit]
