"""Textual TUI for monmon."""

from __future__ import annotations

import asyncio
import os
import queue
import time

import psutil
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Input, Static
from textual.widgets.data_table import ColumnKey

from .gpu import GpuActivity, GpuSampler
from .hardware import Hardware
from .panels import LILAC, MUTED, AnePanel, CpuPanel, GpuPanel, History, MemPanel, SummaryBar
from .power import PowermetricsError, PowermetricsReader
from .procs import ProcInfo, prime, snapshot, top

HELP_TEXT = """\
[bold]monmon[/]   [dim]Keyboard shortcuts[/]

  [bold cyan]↑ ↓[/]    Select a process
  [bold cyan]s[/]      Sort by CPU or memory
  [bold cyan]g[/]      Rank by recent GPU time
  [bold cyan]/[/]      Filter by name or PID
  [bold cyan]Enter[/]  Keep filter and return to the table
  [bold cyan]Esc[/]    Clear filter or close a dialog
  [bold cyan]k[/]      Send SIGTERM after confirmation
  [bold cyan]p[/]      Pause or resume the display
  [bold cyan]q[/]      Quit

[dim]100% CPU equals one fully busy core.
GPU s counts recently completed GPU time per process.
The Neural Engine bar shows estimated power.[/]

[bold cyan]Esc[/]  Close"""


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,question_mark", "close", "Close")]

    def compose(self) -> ComposeResult:
        yield Static(HELP_TEXT, id="help-body")

    def action_close(self) -> None:
        self.app.pop_screen()


class ConfirmKillScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "confirm", "Yes"),
        Binding("n,escape", "cancel", "No"),
    ]

    def __init__(self, pid: int, proc_name: str) -> None:
        super().__init__()
        self.pid = pid
        self.proc_name = proc_name

    def compose(self) -> ComposeResult:
        body = Text("Terminate ", style="bold")
        body.append(self.proc_name, style="bold cyan")
        body.append(f" (PID {self.pid})?\n\n")
        body.append("y  Send SIGTERM", style="bold red")
        body.append("    n / Esc  Cancel")
        yield Static(body, id="confirm-body")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class ProcPanel(Static):
    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        self.sort_by = "cpu"
        self.filter_text = ""
        self._rows: list[ProcInfo] = []
        self._visible: dict[str, ProcInfo] = {}
        self._gpu_col: ColumnKey | None = None
        self._follow_selection = False

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Name or PID · Enter to apply · Esc to clear", id="proc-filter")
        yield Static("Collecting processes…", id="empty")
        yield DataTable(id="proc-table", zebra_stripes=True, cursor_type="row")

    def on_mount(self) -> None:
        self.table = self.query_one(DataTable)
        self._pid_col = self.table.add_column("PID", width=5)
        self._name_col = self.table.add_column("Process", width=7)
        self._cpu_col = self.table.add_column(" CPU %", width=6)
        self._mem_col = self.table.add_column(" Mem MiB", width=8)

    def on_resize(self) -> None:
        if self._rows:
            self.refresh_rows()

    def show_filter(self) -> None:
        inp = self.query_one(Input)
        inp.display = True
        inp.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.filter_text = event.value
        self.refresh_rows(reset=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.table.focus()

    def on_data_table_row_highlighted(self) -> None:
        self._follow_selection = True

    def on_data_table_row_selected(self) -> None:
        self._follow_selection = True

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        for key, by in ((self._cpu_col, "cpu"), (self._mem_col, "mem"), (self._gpu_col, "gpu")):
            if event.column_key == key:
                self.sort_by = by
                self.refresh_rows(reset=True)

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape" and self.query_one(Input).display:
            event.stop()
            inp = self.query_one(Input)
            inp.value = ""
            inp.display = False
            self.table.focus()

    def selected(self) -> ProcInfo | None:
        if not self.table.row_count:
            return None
        key = self.table.coordinate_to_cell_key(self.table.cursor_coordinate).row_key
        return self._visible.get(key.value or "")

    def update_rows(self, rows: list[ProcInfo]) -> None:
        self._rows = rows
        self.refresh_rows()

    def cursor_visible(self) -> bool:
        table = self.table
        offset = table.cursor_row - table.scroll_offset.y
        return 0 <= offset < table.scrollable_content_region.height - table.header_height

    def refresh_rows(self, reset: bool = False) -> None:
        # Automatic highlights on insert and sort aren't user selections.
        with self.table.prevent(DataTable.RowHighlighted):
            self._sync_rows(reset)

    def _sync_rows(self, reset: bool) -> None:
        table = self.table
        cursor = self.selected() if not reset and (self._follow_selection or table.cursor_row) else None
        scroll_y = table.scroll_y
        visible = self.cursor_visible()
        if self._gpu_col is None and any(r.gpu_seconds is not None for r in self._rows):
            self._gpu_col = table.add_column("  GPU s", width=7)
        rows = top(self._rows, self.sort_by, self.filter_text)
        self._visible = {str(row.pid): row for row in rows}
        empty = self.query_one("#empty", Static)
        empty.display = not rows
        if not rows:
            empty.update("No matching processes" if self.filter_text else "Collecting processes…")
        sort = {"cpu": "CPU", "mem": "Memory", "gpu": "GPU time"}[self.sort_by]
        self.border_title = f"Processes  ·  {sort} ↓"
        self.border_subtitle = (
            f"{len(rows)} of {len(self._rows)}" if self.filter_text else f"{len(rows)} processes"
        )
        # Reserve room for numeric columns, padding and the vertical scrollbar.
        compact = self._gpu_col is not None and self.size.width < 46
        table.cell_padding = 0 if compact else 1
        table.columns[self._pid_col].width = 6 if compact else 5
        reserved = sum(c.get_render_width(table) for k, c in table.columns.items() if k != self._name_col)
        width = max(7, self.size.width - reserved - 2 * table.cell_padding - 1)
        column = table.columns[self._name_col]
        resized = column.width != width
        column.width = width
        gone = [k for k in table.rows if k.value not in self._visible]
        if len(gone) > 25:  # Avoid reindexing hundreds of rows on every filter keystroke.
            table.clear()
        else:
            for key_to_remove in gone:
                table.remove_row(key_to_remove)

        def number(value: float | None, width: int) -> str:
            if value is None:
                return "—".rjust(width)
            text = f"{value:{width}.1f}"
            # Compact columns share a boundary. Reserve a leading space.
            return f"{value:{width}.0f}" if compact and not text.startswith(" ") else text

        for key, row in self._visible.items():
            name = Text(row.name, no_wrap=True)
            name.truncate(width, overflow="ellipsis")
            cells = {
                self._name_col: name,
                self._cpu_col: number(row.cpu_percent, 6),
                self._mem_col: number(row.mem_mb, 8),
            }
            if self._gpu_col is not None:
                seconds = row.gpu_seconds
                if seconds is None:
                    cells[self._gpu_col] = Text("      —", style=MUTED)
                else:
                    gpu_value = "  <0.01" if 0 < seconds < 0.005 else f"{seconds:7.2f}"
                    cells[self._gpu_col] = Text(gpu_value, style=LILAC if seconds else MUTED)
            if key in table.rows:
                for col, value in cells.items():
                    if resized or value != table.get_cell(key, col):
                        table.update_cell(key, col, value, update_width=resized)
                        resized = False
            else:
                table.add_row(key, *cells.values(), key=key)

        # Preserve full-precision order even when the displayed numbers round to a tie.
        order = {key: i for i, key in enumerate(self._visible)}
        table.sort(self._pid_col, key=order.__getitem__)
        self._follow_selection = cursor is not None and str(cursor.pid) in order
        if reset:
            table.move_cursor(row=0, animate=False)
            table.scroll_home(animate=False)
        elif cursor and self._follow_selection:
            table.move_cursor(row=order[str(cursor.pid)], scroll=visible)
            if not visible:
                # Textual's coordinate watcher also scrolls on row changes.
                table.call_after_refresh(table.scroll_to, y=scroll_y, animate=False, immediate=True)


class MonMonApp(App):
    CSS = """
    Screen { layout: vertical; background: #101925; color: #e0ebf8; }
    #top-row { height: 1fr; }
    CpuPanel { width: 1fr; height: 1fr; }
    #right { width: 1fr; }
    Meter { height: 4; }
    GpuPanel { height: 5; }
    ProcPanel {
        height: 1fr; border: round #354961; border-title-color: #72ceff;
        border-title-style: bold; border-subtitle-color: #94a8bd;
    }
    SummaryBar { height: 1; padding: 0 1; background: #1c2b40; }
    #proc-filter { display: none; height: 1; border: none; padding: 0 1; background: #213851; }
    #empty { color: #94a8bd; padding: 0 1; }
    DataTable { height: 1fr; background: #101925; scrollbar-size: 1 1; }
    DataTable > .datatable--header { background: #1c2b40; color: #a9c4da; text-style: bold; }
    DataTable > .datatable--even-row { background: #101925; }
    DataTable > .datatable--odd-row { background: #152233; }
    DataTable:focus > .datatable--cursor { background: #26536c; color: #ffffff; text-style: bold; }
    Footer { background: #1c2b40; }
    FooterKey { background: #1c2b40; }
    FooterKey > .footer-key--key { color: #54dfbd; background: #1c2b40; }
    HelpScreen, ConfirmKillScreen { align: center middle; background: #060d18 70%; }
    #help-body, #confirm-body {
        width: auto; max-width: 95%; height: auto; max-height: 100%;
        padding: 1 2; background: #152233; border: round #72ceff;
    }
    Screen.-narrow #top-row { layout: vertical; }
    Screen.-narrow CpuPanel { width: 1fr; height: 40%; }
    Screen.-narrow #right { width: 1fr; height: 1fr; }
    Screen.-short Meter, Screen.-narrow.-medium Meter { height: 1; }
    """
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (80, "-wide")]
    VERTICAL_BREAKPOINTS = [(0, "-short"), (21, "-medium"), (35, "-tall")]
    AUTO_FOCUS = "#proc-table"
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("s", "toggle_sort", "Sort"),
        Binding("g", "sort_gpu", "GPU"),
        Binding("slash", "filter_procs", "Filter", key_display="/"),
        Binding("k", "kill_proc", "Terminate"),
        Binding("p", "toggle_pause", "Pause"),
        Binding("question_mark", "help", "Help", key_display="?"),
        Binding("ctrl+c", "quit", "Quit", show=False),
    ]

    def __init__(self, interval_ms: int = 1000, no_sudo: bool = False) -> None:
        super().__init__()
        self.interval_ms = max(200, interval_ms) if no_sudo else interval_ms
        self.no_sudo = no_sudo
        self.reader = PowermetricsReader(interval_ms=interval_ms)
        self.gpu = GpuSampler()
        self.hardware = Hardware.detect()
        self.history = History()
        self._last_error = 0.0
        self._last_sample = time.monotonic()
        self._stream_dead = False
        self._paused = False

    def compose(self) -> ComposeResult:
        yield SummaryBar(self.history, self.hardware, self.interval_ms, self.no_sudo)
        with Horizontal(id="top-row"):
            yield CpuPanel(self.history, self.hardware)
            with Vertical(id="right"):
                yield GpuPanel(self.history, id="gpu")
                yield AnePanel(self.history, id="ane")
                yield MemPanel(self.history, id="mem")
                yield ProcPanel(id="proc")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.title = "monmon"
        if self.no_sudo:
            self._use_cpu_only()
        else:
            try:
                self.reader.start()
            except PowermetricsError as exc:
                self._use_cpu_only(str(exc))
        # Notice a failed stream promptly, even at long sampling intervals.
        interval = self.interval_ms / 1000.0
        if not self.no_sudo and not self._stream_dead:
            self._power_timer = self.set_interval(max(0.2, min(1.0, interval)), self._poll_power)
        self._start_processes()

    @work
    async def _start_processes(self) -> None:
        self._poll_memory()
        await asyncio.to_thread(prime)
        await asyncio.to_thread(self.gpu.sample)
        await asyncio.sleep(0.5)
        while True:
            if not self._paused:
                gpu = await asyncio.to_thread(self.gpu.sample)
                rows = await asyncio.to_thread(snapshot, gpu)
                if not self._paused:
                    self._update_gpu(gpu)
                    self.query_one(ProcPanel).update_rows(rows)
                    self._poll_memory()
            await asyncio.sleep(1.5)

    def _update_gpu(self, gpu: GpuActivity) -> None:
        panel = self.query_one(GpuPanel)
        self.history.clients = gpu
        if self.no_sudo or self._stream_dead:
            panel.display = gpu.load is not None or bool(gpu.seconds)
            if gpu.load is not None:
                self.history.gpu_active.append(gpu.load)
            else:
                self.history.gpu_active.clear()
        panel.activity = gpu
        self.query_one(CpuPanel).refresh()

    def _poll_memory(self) -> None:
        vm = psutil.virtual_memory()
        self.history.ram_used.append(vm.percent / 100.0)
        self.query_one(MemPanel).mem = (vm, psutil.swap_memory())

    def _use_cpu_only(self, error: str = "") -> None:
        self.interval_ms = max(200, self.interval_ms)
        self.query_one(SummaryBar).interval = self.interval_ms
        self._power_timer = self.set_interval(self.interval_ms / 1000, self._poll_power)
        if error:
            self._stream_dead = True
            self.query_one(SummaryBar).stream_alive = False
            self.notify(
                f"{error}. Continuing without power readings. Retry with sudo -v && monmon.",
                severity="warning",
                timeout=6,
            )
            self.history.cpu_active.clear()
            self.history.cores.clear()
            self.query_one(CpuPanel).sample = None
            self.query_one(SummaryBar).sample = None
        self.query_one(GpuPanel).display = self.query_one(AnePanel).display = False
        self.query_one(GpuPanel).sample = None
        self.history.gpu_active.clear()
        self.history.gpu_mw.clear()
        psutil.cpu_percent(percpu=True)  # seed the first delta

    def _poll_power(self) -> None:
        if self.no_sudo or self._stream_dead:
            sample = self.hardware.cpu_sample()
            if self._paused:
                return
            self.history.record_cpu(sample)
        else:
            now = time.monotonic()
            if now - self._last_error > 5.0:
                try:
                    self.notify(self.reader.errors.get_nowait(), severity="warning", timeout=4)
                    self._last_error = now
                except queue.Empty:
                    pass
            sample = None
            try:
                while True:
                    sample = self.reader.samples.get_nowait()
                    if not self._paused:
                        self.history.record(sample)
            except queue.Empty:
                pass
            if self._paused:
                return
            if sample is None and not self.reader.is_alive():
                self._power_timer.stop()
                self._use_cpu_only("powermetrics ended")
                return
            if sample is not None:
                self._last_sample = now
            self.query_one(SummaryBar).stale = now - self._last_sample > max(5, 3 * self.interval_ms / 1000)
            if sample is None:
                return
            self.query_one(GpuPanel).sample = sample
            self.query_one(AnePanel).sample = sample

        self.query_one(CpuPanel).sample = sample
        self.query_one(SummaryBar).sample = sample

    def action_toggle_sort(self) -> None:
        panel = self.query_one(ProcPanel)
        panel.sort_by = "mem" if panel.sort_by == "cpu" else "cpu"
        panel.refresh_rows(reset=True)

    def action_sort_gpu(self) -> None:
        panel = self.query_one(ProcPanel)
        if panel._gpu_col is None:
            self.notify("No per-process GPU time reported yet.", timeout=3)
            return
        panel.sort_by = "gpu"
        panel.refresh_rows(reset=True)

    def action_filter_procs(self) -> None:
        self.query_one(ProcPanel).show_filter()

    def action_toggle_pause(self) -> None:
        self._paused = not self._paused
        self.query_one(SummaryBar).paused = self._paused

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_kill_proc(self) -> None:
        panel = self.query_one(ProcPanel)
        row = panel.selected()
        if not row:
            return
        if not panel.cursor_visible():
            panel.table.move_cursor(row=panel.table.cursor_row)
            self.notify("Selection was offscreen. Check the highlighted process and press k again.")
            return
        if row.pid in (0, 1, os.getpid()) or row.process is None:
            self.notify("This process is protected.", severity="warning")
            return

        def _done(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                if row.process is None or not row.process.is_running():
                    raise psutil.NoSuchProcess(row.pid)
                row.process.terminate()
                self.notify(f"Sent SIGTERM to PID {row.pid}")
            except psutil.NoSuchProcess:
                self.notify(f"PID {row.pid} already exited", severity="warning")
            except psutil.AccessDenied:
                self.notify(f"Permission denied for PID {row.pid}", severity="error")

        self.push_screen(ConfirmKillScreen(row.pid, row.name), _done)

    def on_unmount(self) -> None:
        if not self.no_sudo:
            self.reader.stop()


def run(interval_ms: int = 1000, no_sudo: bool = False) -> None:
    MonMonApp(interval_ms=interval_ms, no_sudo=no_sudo).run()
