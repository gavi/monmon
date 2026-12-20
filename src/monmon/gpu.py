"""Recent GPU work reported by Apple Silicon accelerator clients, without sudo."""

from __future__ import annotations

import plistlib
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from xml.parsers.expat import ExpatError

from .procs import display_name


@dataclass
class GpuActivity:
    load: float | None = None
    names: dict[int, str] = field(default_factory=dict)
    seconds: dict[int, float] = field(default_factory=dict)
    window: float = 0


class GpuSampler:
    """Accumulate completed GPU time by client, then group the recent deltas by PID.

    Long jobs update their counters in bursts. A single poll can contain
    several seconds of GPU time, so this is deliberately not a utilization %.
    """

    def __init__(self) -> None:
        self._last: dict[tuple[int, int], int] = {}
        self._intervals: deque[tuple[float, dict[int, int]]] = deque()
        self._time: float | None = None

    def sample(self) -> GpuActivity:
        try:
            data = subprocess.check_output(
                ["/usr/sbin/ioreg", "-r", "-c", "IOAccelerator", "-d", "2", "-al"],
                stderr=subprocess.DEVNULL,
                timeout=1,
            )
            return self.update(plistlib.loads(data), time.monotonic())
        except (
            OSError,
            subprocess.SubprocessError,
            plistlib.InvalidFileException,
            ExpatError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            # GPU telemetry is optional on older machines and virtual Macs.
            return GpuActivity()

    def update(self, devices: list[dict], now: float) -> GpuActivity:
        activity = GpuActivity()
        current = {}
        for device in devices:
            load = device.get("PerformanceStatistics", {}).get("Device Utilization %")
            if isinstance(load, (int, float)) and 0 <= load <= 100:
                activity.load = load / 100
            for client in device.get("IORegistryEntryChildren") or []:
                if not isinstance(client, dict):
                    continue
                owner = client.get("IOUserClientCreator")
                usage = client.get("AppUsage")
                if not isinstance(owner, str) or not isinstance(usage, list):
                    continue
                pid, _, name = owner.removeprefix("pid ").partition(", ")
                entry = client.get("IORegistryEntryID")
                if not pid.isdecimal() or not isinstance(entry, int):
                    continue
                counters = [q.get("accumulatedGPUTime") for q in usage if isinstance(q, dict)]
                times = [t for t in counters if isinstance(t, int) and t >= 0]
                if times:
                    current[int(pid), entry] = sum(times)
                    activity.names[int(pid)] = display_name(name)

        if self._time is None or now - self._time > 15 or now <= self._time:
            self._intervals.clear()
        else:
            # Ignore the first lifetime reading and reset counters. Different
            # clients belonging to one PID can appear and disappear independently.
            deltas: dict[int, int] = {}
            for key, value in current.items():
                if key in self._last and value >= self._last[key]:
                    owner_pid = key[0]
                    deltas[owner_pid] = deltas.get(owner_pid, 0) + value - self._last[key]
            # Keep completed work from closed clients while at least one
            # client proves continuity. A reused PID starts a fresh window.
            for _, prior in self._intervals:
                for old_pid in prior.keys() - deltas.keys():
                    del prior[old_pid]
            self._intervals.append((self._time, deltas))
            while self._intervals and self._intervals[0][0] < now - 15:
                self._intervals.popleft()
        self._last, self._time = current, now
        if self._intervals:
            activity.window = now - self._intervals[0][0]
            for _, delta in self._intervals:
                for owner_pid, nanos in delta.items():
                    activity.seconds[owner_pid] = activity.seconds.get(owner_pid, 0) + nanos / 1e9
        return activity
