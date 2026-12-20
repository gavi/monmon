"""Terminal-sized meters and histories for the live dashboard."""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Iterable

import psutil
from rich.console import Group
from rich.panel import Panel
from rich.text import Text
from textual.reactive import reactive
from textual.widgets import Static

from .gpu import GpuActivity
from .hardware import Hardware
from .power import PowerSample

SPARK_CHARS = "⣀⠤⠒⠉"
MUTED = "#94a8bd"
EDGE = "#354961"
MINT = "#54dfbd"
CYAN = "#72ceff"
LILAC = "#c7a4ff"
AMBER = "#ffc677"
CORAL = "#ff838e"
CORE_TYPES = {
    "E": ("Efficiency", MINT),
    "P": ("Performance", CYAN),
    "S": ("Super", LILAC),
}


def _load_color(ratio: float) -> str:
    return MINT if ratio < 0.5 else AMBER if ratio < 0.8 else CORAL


def spark(values: Iterable[float], width: int = 24, style: str | None = None) -> Text:
    """Render the latest readings right-aligned."""
    vals = list(values)[-width:]
    text = Text(" " * (width - len(vals)))
    for v in vals:
        v = max(0.0, min(1.0, v))
        text.append(SPARK_CHARS[round(v * 3)], style=style or _load_color(v))
    return text


def hbar(ratio: float, width: int = 20) -> Text:
    ratio = max(0.0, min(1.0, ratio))
    # A thin rail keeps adjacent cores visually separate at every load.
    steps = max(int(ratio >= 0.0005), round(ratio * width * 2))
    bar = Text("━" * (steps // 2) + "╸" * (steps % 2), style=_load_color(ratio))
    bar.append("─" * (width - len(bar)), style=EDGE)
    return bar


def fmt_mhz(mhz: float) -> str:
    return f"{mhz / 1000:.2f} GHz" if mhz >= 1000 else f"{mhz:.0f} MHz"


def fmt_mw(mw: float | None) -> str:
    if mw is None:
        return "—"
    return f"{mw / 1000:.2f} W" if mw >= 1000 else f"{mw:.0f} mW"


def overall_cpu_active(sample: PowerSample) -> float:
    cores = [core for cluster in sample.clusters for core in cluster.cores]
    if cores:
        return sum(c.active for c in cores) / len(cores)
    if sample.clusters:
        return sum(c.active for c in sample.clusters) / len(sample.clusters)
    return 0.0


class History:
    def __init__(self, maxlen: int = 60) -> None:
        self.cpu_active: deque[float] = deque(maxlen=maxlen)
        self.cores: dict[int, deque[float]] = defaultdict(lambda: deque(maxlen=maxlen))
        self.gpu_active: deque[float] = deque(maxlen=maxlen)
        self.gpu_mw: deque[float] = deque(maxlen=maxlen)
        self.clients = GpuActivity()
        self.ane_mw: deque[float] = deque(maxlen=maxlen)
        self.package_mw: deque[float] = deque(maxlen=maxlen)
        self.ram_used: deque[float] = deque(maxlen=maxlen)
        self.ane_peak = 8000.0
        self.package_peak = 0.0

    def record_cpu(self, sample: PowerSample) -> None:
        if sample.clusters:
            self.cpu_active.append(overall_cpu_active(sample))
        for cluster in sample.clusters:
            for core in cluster.cores:
                self.cores[core.cpu_id].append(core.active)

    def record(self, sample: PowerSample) -> None:
        self.record_cpu(sample)
        # A missing field ends its trace. Don't join readings across gaps.
        for series, value in (
            (self.gpu_active, sample.gpu_active),
            (self.gpu_mw, sample.gpu_power_mw),
            (self.ane_mw, sample.ane_power_mw),
            (self.package_mw, sample.package_power_mw),
        ):
            if value is None:
                series.clear()
            else:
                series.append(value)
        if sample.ane_power_mw is not None:
            self.ane_peak = max(self.ane_peak, sample.ane_power_mw)
        if sample.package_power_mw is not None:
            self.package_peak = max(self.package_peak, sample.package_power_mw)


def _frame(title: str, color: str, lines: list[Text], height: int | None = None) -> Panel:
    return Panel(
        Group(*lines),
        title=Text(title, style=f"bold {color}"),
        title_align="left",
        border_style=EDGE,
        height=height,
    )


class SummaryBar(Static):
    sample: reactive[PowerSample | None] = reactive(None, always_update=True)
    stream_alive = reactive(True)
    stale = reactive(False)
    paused = reactive(False)

    def __init__(self, history: History, hardware: Hardware, interval: int, no_sudo: bool) -> None:
        super().__init__(id="summary")
        self.history = history
        self.hardware = hardware
        self.interval = interval
        self.no_sudo = no_sudo

    def on_mount(self) -> None:
        self.set_interval(1, self.refresh)

    def render(self) -> Text:
        line = Text("monmon", style="bold", no_wrap=True)
        if self.paused:
            line.append("  Ⅱ PAUSED", style=AMBER)
        elif not self.stream_alive:
            line.append("  powermetrics ended", style=CORAL)
        elif self.stale:
            line.append("  CPU/GPU data stale", style=CORAL)
        elif self.sample is None:
            line.append("  Starting…", style=MUTED)
        else:
            line.append("  ● LIVE", style=MINT)
        if self.no_sudo or not self.stream_alive:
            line.append("  No sudo", style=MUTED)
        s = self.sample
        chip = self.hardware.name
        if s and s.hw_model and s.hw_model != self.hardware.model:
            chip = s.hw_model
        line.append(f"   {chip}")
        count = sum(len(c.cores) for c in s.clusters) if s else 0
        if self.size.width >= 66:
            line.append(f" · {count or psutil.cpu_count()} cores", style=MUTED)
        if self.size.width >= 92:
            line.append(f" · {self.interval / 1000:g}s", style=MUTED)
        clock = time.strftime("   %H:%M:%S") if self.size.width >= 88 else ""
        if s and not self.stale and s.package_power_mw is not None:
            label = "Combined" if s.combined else "Package"
            power = f"{label} {fmt_mw(s.package_power_mw)}"
            space = self.size.width - line.cell_len - len(power) - len(clock)
            width = min(24, space - 4)
            if width > 5 and self.history.package_peak:
                line.append(" " * (space - width - 2))
                line.append_text(
                    spark((v / self.history.package_peak for v in self.history.package_mw), width, AMBER)
                )
                space = 2
            if space >= 1:
                line.append(" " * space + power, style=AMBER)
        if clock:
            line.append(clock.rjust(self.size.width - line.cell_len), style=MUTED)
        return line


def chart(
    title: str, data: deque[float], color: str, width: int, height: int, watts: bool = False
) -> list[Text]:
    """Draw a trace with labeled bounds and two by four dots per cell."""
    values = list(data)[-min(60, (width - 8) * 2) :]
    unit = "W" if watts else "%"
    scale = 0.001 if watts else 100
    peak = max(values) * scale
    step = 5 if watts else 10
    ceiling = max(step, math.ceil(peak / step) * step)
    floor = min(ceiling - step, math.floor(min(values) * scale / step) * step)
    heading = Text(title, style=f"bold {color}")
    stats = f"avg {sum(values) * scale / len(values):.1f}{unit}   peak {peak:.1f}{unit}"
    if width >= 54:
        heading.append(f"   {len(values)} samples", style=MUTED)
    heading.append(stats.rjust(width - heading.cell_len), style=MUTED)

    rows, cols = height - 1, width - 8
    cells = [[0] * cols for _ in range(rows)]
    # Braille dots are numbered down each side, with 7 and 8 on the bottom.
    bits = ((1, 2, 4, 64), (8, 16, 32, 128))
    # Anchor every real sample on a dot before connecting the points.
    # Resampling at fixed x positions can halve a one-sample spike.
    right = cols * 2 - 1
    x0 = y0 = 0
    for i, value in enumerate(values):
        x1 = round(i * right / (len(values) - 1)) if len(values) > 1 else right
        y1 = round((ceiling - value * scale) / (ceiling - floor) * (rows * 4 - 1))
        if i == 0:
            x0, y0 = x1 - 1, y1
        last = y0
        for x in range(x0 + 1, x1 + 1):
            y = round(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
            for dot in range(min(y, last), max(y, last) + 1):
                cells[dot // 4][x // 2] |= bits[x % 2][dot % 4]
            last = y
        x0, y0 = x1, y1
    lines = [heading]
    for i, row in enumerate(cells):
        tick = f"{ceiling}{unit}" if i == 0 else f"{floor}{unit}" if i == rows - 1 else ""
        line = Text(f"{tick:>5} ┊ ", style=MUTED)
        for j, mask in enumerate(row):
            if mask:
                line.append(chr(0x2800 + mask), style=color)
            else:
                line.append("┄" if i == rows - 1 else "·" if j % 8 == 0 else " ", style=EDGE)
        lines.append(line)
    return lines


def gpu_leaders(gpu: GpuActivity, width: int, height: int) -> list[Text]:
    """Compare recent work even when device utilization stays pinned at 100%."""
    title = Text("GPU time", style=f"bold {LILAC}")
    title.append(f"last {gpu.window:.1f}s".rjust(width - title.cell_len), style=MUTED)
    lines = [title]
    name_width = min(28, width // 2)
    longest = max(gpu.seconds.values())
    for pid in sorted(gpu.seconds, key=gpu.seconds.__getitem__, reverse=True):
        seconds = gpu.seconds[pid]
        if len(lines) >= height or seconds <= 0:
            break
        line = Text(gpu.names[pid], no_wrap=True)
        line.truncate(name_width, overflow="ellipsis", pad=True)
        line.append("  ")
        line.append_text(hbar(seconds / longest, width - name_width - 11))
        label = "<0.01s" if seconds < 0.005 else f"{seconds:.2f}s"
        line.append(label.rjust(9), style=LILAC)
        lines.append(line)
    return lines


class CpuPanel(Static):
    sample: reactive[PowerSample | None] = reactive(None, always_update=True)

    def __init__(self, history: History, hardware: Hardware) -> None:
        super().__init__(id="cpu")
        self.history = history
        self.hardware = hardware

    def render(self) -> Panel:
        s = self.sample
        width, height = max(16, self.size.width - 4), self.size.height
        if not s or not s.clusters:
            msg = "Collecting samples…" if not s else "Core data unavailable"
            return _frame("CPU", CYAN, [Text(msg, MUTED)], height)
        ncores = sum(len(c.cores) for c in s.clusters)
        rows = ncores + len(s.clusters) + 3
        paired = rows > height
        details = not paired or sum((len(c.cores) + 1) // 2 + 1 for c in s.clusters) + 3 <= height
        cell_width = (width - 2) // 2 if paired else width
        has_clock = not paired and any(c.freq_mhz is not None for c in s.clusters)
        show_peak = cell_width >= 65 and rows + len(s.clusters) + 1 <= height
        numbers = 7 + (10 if has_clock else 0) + (8 if show_peak else 0)
        available = cell_width - numbers - 4
        hist = min(60, max(10, available - 26)) if cell_width >= 46 else 0
        bar = max(1, available - hist - (2 if hist else 0))
        lines: list[Text] = []
        gaps = rows + len(s.clusters) <= height
        if hist and not paired and rows + len(s.clusters) + 1 <= height:
            columns = "ID  " + "Current".ljust(bar) + "  " + "History".rjust(hist)
            if show_peak:
                columns += "    Peak"
            lines.append(Text(columns + "   Load" + ("     Clock" if has_clock else ""), style=MUTED))
        for index, cluster in enumerate(s.clusters):
            if index and gaps and not paired:
                lines.append(Text())
            kind = cluster.kind
            if cluster.cores and self.hardware.model and s.hw_model == self.hardware.model:
                _, kind = self.hardware.cores.get(cluster.cores[0].cpu_id, (0, kind))
            label, color = CORE_TYPES.get(kind, (cluster.name, MUTED))
            freq = f"  {fmt_mhz(cluster.freq_mhz):>8}" if cluster.freq_mhz is not None else ""
            avg = f"{cluster.active:6.1%}{freq}"
            if label != cluster.name:
                suffix = cluster.name.removesuffix("-Cluster")
                if len(label) + len(suffix) + len(avg) + 4 <= width:
                    label += f" · {suffix}"
            heading = Text(label, style=f"bold {color}", no_wrap=True)
            heading.append(avg.rjust(width - heading.cell_len))
            lines.append(heading)
            if not details:
                continue
            for i, core in enumerate(cluster.cores):
                line = Text(f"{core.cpu_id:02}  ", style=MUTED, no_wrap=True)
                line.append_text(hbar(core.active, bar))
                if hist:
                    line.append("  ")
                    recent = self.history.cores[core.cpu_id]
                    peak = max(recent, default=core.active)
                    if peak < 0.0005:
                        line.append("idle".rjust(hist), style=MUTED)
                    elif show_peak and peak < 0.01:
                        line.append("<1%".rjust(hist), style=MUTED)
                    else:
                        # Resolve small bursts against the printed peak. Without
                        # that scale beside the trace, keep the absolute scale.
                        scale = peak if show_peak else 1.0
                        line.append_text(spark((v / scale for v in recent), hist, color))
                    if show_peak:
                        line.append(f"  {peak:6.1%}", style=MUTED)
                line.append(f" {core.active:6.1%}", style="#e0ebf8")
                if has_clock:
                    clock = fmt_mhz(core.freq_mhz) if core.freq_mhz is not None else "—"
                    line.append(f"  {clock:>8}", style=MUTED)
                if paired and i % 2:
                    lines[-1].append("  ").append_text(line)
                else:
                    lines.append(line)

        room = height - 2 - len(lines)
        history = self.history
        if room >= 5 and history.cpu_active and width >= 34:
            charts = [("CPU load", history.cpu_active, CYAN, False)]
            leaders = 0
            if room >= 10:
                if history.gpu_mw and max(history.gpu_mw) != min(history.gpu_mw):
                    charts.append(("GPU power", history.gpu_mw, LILAC, True))
                elif history.gpu_active and max(history.gpu_active) != min(history.gpu_active):
                    charts.append(("GPU load", history.gpu_active, LILAC, False))
                elif any(history.clients.seconds.values()):
                    leaders = min(room // 2, 2 + sum(t > 0 for t in history.clients.seconds.values()))
                    room -= leaders
                elif history.ram_used:
                    charts.append(("Memory", history.ram_used, MINT, False))
            for i, (label, values, color, watts) in enumerate(charts):
                lines.append(Text())
                size = room // len(charts) + int(i < room % len(charts)) - 1
                lines.extend(chart(label, values, color, width, size, watts))
            if leaders:
                lines.append(Text())
                lines.extend(gpu_leaders(history.clients, width, leaders - 1))
        elif room > 0:
            if room > 1:
                lines.append(Text())
            trend = Text("Total  ", style=MUTED)
            trend.append_text(spark(history.cpu_active, width - 14, CYAN))
            trend.append(f" {overall_cpu_active(s):6.1%}", style=f"bold {CYAN}")
            lines.append(trend)
        title = f"CPU  {overall_cpu_active(s):.1%}"
        if s.cpu_power_mw is not None:
            title += f"  ·  {fmt_mw(s.cpu_power_mw)}"
        return _frame(title, CYAN, lines, height)


class Meter(Static):
    def __init__(self, history: History, id: str | None = None) -> None:
        super().__init__(id=id)
        self.history = history

    def meter(
        self,
        title: str,
        color: str,
        ratio: float | None,
        value: str,
        detail: str = "",
        history: Iterable[float] = (),
        extra: Text | None = None,
    ) -> Panel | Text:
        width = max(12, self.size.width - 4)
        if self.size.height == 1:
            line = Text(f" {title}  ", style=f"bold {color}", no_wrap=True)
            line.append(value, style="bold #e0ebf8")
            line.append("   " + detail, style=MUTED)
            return line
        first = Text(value, style="bold #e0ebf8")
        recent = list(history)
        wide = width >= 54
        room = width - len(value) - 2
        if ratio is not None:
            first.append("  ")
            first.append_text(hbar(ratio, max(1, room - (len(detail) + 3 if wide else 0))))
        if wide:
            first.append(detail.rjust(width - first.cell_len), style=MUTED)
        second = Text("" if wide else detail, style=MUTED, no_wrap=True)
        if recent and ratio is not None:
            low, high = min(recent), max(recent)
            if wide:
                if high == low:
                    second.append(f"Steady  ·  {len(recent)} samples" if len(recent) > 1 else "First sample")
                elif title == "Neural Engine":
                    ceiling = self.history.ane_peak
                    second.append(f"Recent  {fmt_mw(low * ceiling)} – {fmt_mw(high * ceiling)}")
                else:
                    second.append(f"Recent  {low:.1%} – {high:.1%}")
            remaining = width - second.cell_len - 2
            if remaining > 3 and high - low >= 0.01:
                second.append("  ")
                if wide:  # The range printed just before this trace is its scale.
                    recent = [(v - low) / (high - low) for v in recent]
                second.append_text(spark(recent, remaining, color))
        lines = [first, second]
        if extra is not None:
            lines.append(extra)
        return _frame(title, color, lines)


class GpuPanel(Meter):
    sample: reactive[PowerSample | None] = reactive(None, always_update=True)
    activity: reactive[GpuActivity | None] = reactive(None, always_update=True)

    def render(self):
        s, gpu = self.sample, self.activity
        if not s and not gpu:
            return self.meter("GPU", LILAC, None, "Collecting samples…")
        load = s.gpu_active if s else gpu.load if gpu else None
        value = f"{load:.1%}" if load is not None else "Unavailable"
        detail = "Device utilization" if not s else fmt_mw(s.gpu_power_mw)
        if s and s.gpu_freq_mhz is not None:
            detail = f"{fmt_mhz(s.gpu_freq_mhz)}  ·  {detail}"
        extra = Text("Waiting for GPU counters…", style=MUTED, no_wrap=True)
        if gpu and gpu.seconds:
            pid = max(gpu.seconds, key=gpu.seconds.__getitem__)
            seconds = gpu.seconds[pid]
            wide = self.size.width >= 58
            extra = Text("Most GPU time  " if wide else "Top  ", style=MUTED, no_wrap=True)
            if seconds > 0:
                name = Text(gpu.names[pid], style=f"bold {LILAC}")
                stats = (
                    f"{seconds:.2f}s in {gpu.window:.1f}s" if wide else f"{seconds:.2f}s / {gpu.window:.1f}s"
                )
                space = self.size.width - 6 - extra.cell_len - len(stats)
                name.truncate(max(1, space), overflow="ellipsis")
                extra.append_text(name)
                if wide and name.cell_len + len(str(pid)) + 7 <= space:
                    extra.append(f"  PID {pid}")
                extra.append(stats.rjust(self.size.width - 4 - extra.cell_len), style=MUTED)
            else:
                extra = Text("No recent GPU work reported", style=MUTED)
        elif gpu:
            extra = Text("Process GPU time unavailable", style=MUTED)
        return self.meter("GPU", LILAC, load, value, detail, self.history.gpu_active, extra)


class AnePanel(Meter):
    sample: reactive[PowerSample | None] = reactive(None, always_update=True)

    def render(self):
        title = "Neural Engine"
        if not self.sample:
            return self.meter(title, AMBER, None, "Collecting samples…")
        mw = self.sample.ane_power_mw
        if mw is None:
            return self.meter(title, AMBER, None, "Unavailable")
        ceiling = self.history.ane_peak
        state = "In use" if mw > 1.0 else "Idle"
        return self.meter(
            title,
            AMBER,
            mw / ceiling,
            fmt_mw(mw),
            f"{state}  ·  {fmt_mw(ceiling)} scale",
            (v / ceiling for v in self.history.ane_mw),
        )


class MemPanel(Meter):
    mem: reactive[tuple | None] = reactive(None, always_update=True)

    def render(self):
        if not self.mem:
            return self.meter("Memory", MINT, None, "Collecting samples…")
        vm, swap = self.mem
        gib = 1024**3
        used = f"{(vm.total - vm.available) / gib:.1f} / {vm.total / gib:.1f} GiB used"
        swap_text = f"{swap.used / gib:.1f} GiB swap" if swap.total else "No swap"
        return self.meter(
            f"Memory  ·  {swap_text}",
            MINT,
            vm.percent / 100,
            f"{vm.percent:.1f}%",
            used,
            self.history.ram_used,
        )
