"""Process snapshot and in-memory ranking tests."""

from __future__ import annotations

from unittest.mock import Mock, patch

from monmon.gpu import GpuActivity
from monmon.procs import ProcInfo, prime, snapshot, top


def test_snapshot_sorts_by_requested_key() -> None:
    prime()
    rows = snapshot()
    assert rows
    assert all(r.process and r.process.pid == r.pid for r in rows)
    mems = [r.mem_mb or 0 for r in top(rows, by="mem", contains="", limit=10)]
    assert mems == sorted(mems, reverse=True)
    cpus = [r.cpu_percent or 0 for r in top(rows, by="cpu", contains="", limit=10)]
    assert cpus == sorted(cpus, reverse=True)


def test_filter_applies_before_limit() -> None:
    rows = [ProcInfo(1234, "TextEdit", 2, 100), ProcInfo(4567, "Mail", 1, 200)]
    assert top(rows, "cpu", "mail", limit=1) == rows[1:]
    assert top(rows, "mem", "1234", limit=1) == rows[:1]
    assert top(rows, "mem", "missing") == []


def test_process_names_stay_on_one_line_and_gpu_only_rows_are_read_only() -> None:
    proc = Mock(pid=22, info={"name": "an\napp\x1b", "memory_info": None})
    proc.cpu_percent.return_value = 1
    gpu = GpuActivity(None, {33: "Driver"}, {33: 0.25}, 12)
    with patch("psutil.process_iter", return_value=[proc]):
        first, second = snapshot(gpu)
    assert first.name == "an app" and first.process is proc
    assert second == ProcInfo(33, "Driver", None, None, process=None, gpu_seconds=0.25)
