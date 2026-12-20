"""UI behavior tests via Textual's headless test harness."""

from __future__ import annotations

import os
import shutil
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from rich.console import Console
from textual.app import App, ComposeResult
from textual.widgets import DataTable, Input

from monmon.app import ConfirmKillScreen, HelpScreen, MonMonApp, ProcPanel
from monmon.gpu import GpuActivity
from monmon.hardware import Hardware
from monmon.panels import (
    AnePanel,
    CpuPanel,
    GpuPanel,
    History,
    MemPanel,
    SummaryBar,
    chart,
    fmt_mhz,
    fmt_mw,
    hbar,
    overall_cpu_active,
    spark,
)
from monmon.power import ClusterSample, CoreSample, PowerSample, can_run_powermetrics, parse_sample
from monmon.procs import ProcInfo


def make_sample(ane_mw: float = 500.0) -> PowerSample:
    return PowerSample(
        elapsed_ns=1_000_000_000,
        clusters=[
            ClusterSample(
                name="E-Cluster",
                kind="E",
                freq_mhz=1200.0,
                active=0.5,
                cores=[
                    CoreSample(cpu_id=0, freq_mhz=1200.0, active=0.25),
                    CoreSample(cpu_id=1, freq_mhz=1200.0, active=0.75),
                ],
            )
        ],
        gpu_freq_mhz=900.0,
        gpu_active=0.4,
        gpu_power_mw=400.0,
        ane_power_mw=ane_mw,
        cpu_power_mw=1500.0,
        package_power_mw=2500.0,
        hw_model="Mac14,10",
    )


def test_hbar_clamps_and_fills() -> None:
    assert hbar(1.5, width=20).plain == "━" * 20
    assert hbar(-0.2, width=20).plain == "─" * 20
    assert len(hbar(0.5, width=20).plain) == 20


def test_spark_levels_padding_and_clamp() -> None:
    assert spark([0.0, 0.5, 1.0], width=5).plain == "  ⣀⠒⠉"
    assert spark([5.0], width=1).plain == "⠉"
    assert spark([-1.0], width=1).plain == "⣀"
    assert spark([], width=4).plain == "    "
    assert spark([0.1] * 50, width=8).plain == "⣀" * 8  # only last `width` render


def test_overall_cpu_active_averages_cores() -> None:
    assert overall_cpu_active(make_sample()) == pytest.approx(0.5)
    empty = PowerSample(0, [], 0.0, 0.0, None, None, None, None, None)
    assert overall_cpu_active(empty) == 0.0


def test_format_helpers() -> None:
    assert fmt_mhz(1234) == "1.23 GHz"
    assert fmt_mhz(800) == "800 MHz"
    assert fmt_mw(None) == "—"
    assert fmt_mw(1500) == "1.50 W"
    assert fmt_mw(250) == "250 mW"


def test_chart_preserves_a_single_sample_peak() -> None:
    data = deque([0.0] * 15 + [1.0] + [0.0] * 44)
    lines = chart("CPU load", data, "cyan", 39, 11)
    assert "peak 100.0%" in lines[0].plain
    assert any("\u2801" <= c <= "\u28ff" for c in lines[1].plain)


class ProcHarness(App):
    def compose(self) -> ComposeResult:
        yield ProcPanel(id="proc")


async def test_proc_table_keyed_updates() -> None:
    app = ProcHarness()
    async with app.run_test() as pilot:
        panel = app.query_one("#proc", ProcPanel)
        table = panel.query_one("#proc-table", DataTable)

        panel.update_rows(
            [
                ProcInfo(pid=10, name="alpha", cpu_percent=50.0, mem_mb=100.0),
                ProcInfo(pid=20, name="beta", cpu_percent=30.0, mem_mb=50.0),
                ProcInfo(pid=30, name="gamma", cpu_percent=10.0, mem_mb=25.0),
            ]
        )
        await pilot.pause()
        assert table.row_count == 3
        assert [table.get_row_at(i)[0] for i in range(3)] == ["10", "20", "30"]

        table.move_cursor(row=1)  # cursor on pid 20

        # beta spikes to the top, gamma exits, delta appears
        panel.update_rows(
            [
                ProcInfo(pid=20, name="beta", cpu_percent=90.0, mem_mb=55.0),
                ProcInfo(pid=10, name="alpha", cpu_percent=40.0, mem_mb=100.0),
                ProcInfo(pid=40, name="delta", cpu_percent=5.0, mem_mb=10.0),
            ]
        )
        await pilot.pause()
        assert [table.get_row_at(i)[0] for i in range(3)] == ["20", "10", "40"]
        cursor = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        assert cursor.value == "20", "cursor should follow the same PID across a re-sort"

        panel.update_rows([ProcInfo(10, "alpha", 90, 100), ProcInfo(20, "beta", 30, 50)])
        await pilot.pause()
        assert table.cursor_row == 1

        # cursor target disappearing must not crash
        panel.update_rows([ProcInfo(pid=10, name="alpha", cpu_percent=1.0, mem_mb=1.0)])
        await pilot.pause()
        assert table.row_count == 1


async def test_proc_table_sort_by_mem() -> None:
    app = ProcHarness()
    async with app.run_test() as pilot:
        panel = app.query_one("#proc", ProcPanel)
        panel.sort_by = "mem"
        panel.update_rows(
            [
                ProcInfo(pid=1, name="cpu-hog", cpu_percent=99.0, mem_mb=10.0),
                ProcInfo(pid=2, name="mem-hog", cpu_percent=1.0, mem_mb=500.0),
            ]
        )
        await pilot.pause()
        table = panel.query_one("#proc-table", DataTable)
        assert [table.get_row_at(i)[0] for i in range(2)] == ["2", "1"]


class MemHarness(App):
    def compose(self) -> ComposeResult:
        yield MemPanel(History(), id="mem")


async def test_mem_panel_renders() -> None:
    app = MemHarness()
    async with app.run_test() as pilot:
        panel = app.query_one("#mem", MemPanel)
        gib = 1024**3
        panel.history.ram_used.append(0.5)
        panel.mem = (
            SimpleNamespace(total=32 * gib, available=16 * gib, percent=50.0),
            SimpleNamespace(total=2 * gib, used=1 * gib, percent=50.0),
        )
        await pilot.pause()
        console = Console(width=60)
        with console.capture() as cap:
            console.print(panel.render())
        out = cap.get()
        assert "Memory" in out
        assert "16.0 / 32.0 GiB used" in out
        assert "swap" in out


async def test_fake_sample_flows_to_panels_and_history() -> None:
    """A sample in the reader queue must reach panels, history, and the ANE ceiling."""
    app = hermetic_app()
    async with app.run_test() as pilot:
        app.reader.samples.put_nowait(make_sample(ane_mw=12_000.0))
        app._poll_power()
        await pilot.pause()
        assert app.query_one("#cpu", CpuPanel).sample is not None
        assert list(app.history.gpu_active) == [pytest.approx(0.4)]
        assert list(app.history.cpu_active) == [pytest.approx(0.5)]
        assert list(app.history.package_mw) == [2500.0]
        # a 12 W draw must raise the ceiling above the 8 W default
        assert app.history.ane_peak == 12_000.0
        assert app.query_one("#ane", AnePanel).history.ane_peak == 12_000.0


def hermetic_app() -> MonMonApp:
    """MonMonApp with the real powermetrics stream kept out."""
    with patch.object(Hardware, "detect", return_value=Hardware()):
        app = MonMonApp(interval_ms=10000)
    app.reader.start = Mock()  # type: ignore[method-assign]
    app.reader.is_alive = Mock(return_value=True)  # type: ignore[method-assign]
    app._start_processes = Mock()  # type: ignore[method-assign]
    return app


async def test_top_row_follows_rank_until_user_selects_it() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        panel = app.query_one(ProcPanel)
        rows = [ProcInfo(10, "alpha", 50, 100), ProcInfo(20, "beta", 30, 50)]
        panel.update_rows(rows)
        await pilot.pause()
        rows[1].cpu_percent = 60
        panel.update_rows(rows)
        await pilot.pause()
        assert panel.table.cursor_row == 0
        await pilot.click("#proc-table", offset=(10, 1))
        rows[1].cpu_percent = 10
        panel.update_rows(rows)
        await pilot.pause()
        assert panel.table.cursor_row == 1


async def test_refresh_preserves_scroll_and_k_reveals_offscreen_selection() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        panel = app.query_one(ProcPanel)
        rows = [ProcInfo(i, "worker", 100 - i, 100, Mock()) for i in range(10, 110)]
        panel.update_rows(rows)
        await pilot.press("down")
        panel.table.scroll_to(y=60, animate=False)
        await pilot.pause()
        for load in (89, 110):
            rows[1].cpu_percent = load
            panel.update_rows(rows)
            await pilot.pause()
            assert panel.table.scroll_y == 60
        await pilot.press("k")
        assert not isinstance(app.screen, ConfirmKillScreen)
        assert panel.table.scroll_y == 0
        await pilot.press("k")
        assert isinstance(app.screen, ConfirmKillScreen)
        assert app.screen.pid == 11


async def test_large_compact_values_stay_separate() -> None:
    app = hermetic_app()
    async with app.run_test(size=(80, 24)) as pilot:
        panel = app.query_one(ProcPanel)
        panel.update_rows([ProcInfo(12070, "Very long name", 1123.4, 104522.3, gpu_seconds=0.01)])
        await pilot.pause()
        assert " 1123  104522   0.01" in screen_text(app)
        assert panel.table.max_scroll_x == 0


async def test_pause_freezes_updates() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        app.reader.samples.put_nowait(make_sample())
        app._poll_power()
        assert len(app.history.cpu_active) == 1

        await pilot.press("p")
        assert app._paused
        assert app.query_one("#summary", SummaryBar).paused
        app.reader.samples.put_nowait(make_sample())
        app._poll_power()
        assert len(app.history.cpu_active) == 1, "history must freeze while paused"

        await pilot.press("p")
        app.reader.samples.put_nowait(make_sample())
        app._poll_power()
        assert len(app.history.cpu_active) == 2


async def test_stream_failure_waits_for_resume_and_keeps_interval() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        sample = make_sample()
        app.reader.samples.put_nowait(sample)
        app._poll_power()
        await pilot.press("p")
        app.reader.is_alive = Mock(return_value=False)  # type: ignore[method-assign]
        app._poll_power()
        assert app.query_one(CpuPanel).sample is sample
        assert app.query_one(AnePanel).display
        await pilot.press("p")
        with patch.object(app, "set_interval", wraps=app.set_interval) as timer:
            app._poll_power()
            timer.assert_called_once_with(10.0, app._poll_power)
        assert app._stream_dead
        app._poll_power()
        assert len(app.history.cpu_active) == 1


async def test_filter_show_type_clear() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        panel = app.query_one("#proc", ProcPanel)
        inp = panel.query_one("#proc-filter", Input)
        assert not inp.display

        await pilot.press("slash")
        assert inp.display
        assert inp.has_focus
        await pilot.press("x", "y")
        assert panel.filter_text == "xy"

        await pilot.press("escape")
        assert not inp.display
        assert panel.filter_text == ""


async def test_help_screen_opens_and_closes() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        await pilot.press("question_mark")
        assert isinstance(app.screen, HelpScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpScreen)


async def test_kill_asks_and_handles_gone_pid() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        await pilot.press("p")  # freeze polling so the fake row stays put
        panel = app.query_one("#proc", ProcPanel)
        panel.update_rows(
            [
                ProcInfo(
                    pid=99_999_999,
                    name="ghost",
                    cpu_percent=1.0,
                    mem_mb=1.0,
                    process=Mock(is_running=Mock(return_value=False)),
                )
            ]
        )
        await pilot.pause()

        await pilot.press("k")
        assert isinstance(app.screen, ConfirmKillScreen)
        await pilot.press("n")
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmKillScreen)

        await pilot.press("k")
        assert isinstance(app.screen, ConfirmKillScreen)
        await pilot.press("y")  # pid doesn't exist -> "already exited" path, no crash
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmKillScreen)


async def test_horizontal_breakpoints() -> None:
    app = hermetic_app()
    async with app.run_test(size=(76, 40)) as pilot:
        await pilot.pause()
        assert app.screen.has_class("-narrow")
    app2 = hermetic_app()
    async with app2.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert app2.screen.has_class("-wide")


@pytest.mark.skipif(not can_run_powermetrics(), reason="needs passwordless powermetrics")
async def test_live_powermetrics_end_to_end() -> None:
    """Drive the real app against a live powermetrics stream."""
    app = MonMonApp(interval_ms=500)
    async with app.run_test() as pilot:
        cpu = app.query_one("#cpu", CpuPanel)
        for _ in range(16):  # powermetrics cold start can take a few seconds
            await pilot.pause(0.5)
            if cpu.sample is not None:
                break
        assert app.reader.is_alive()
        assert not app._stream_dead
        assert cpu.sample is not None, "no live sample arrived within ~8s"
        # virtualized runners (VirtualMac2,1 on GitHub Actions) stream samples
        # but expose no cluster telemetry — assert content on real hardware only
        if not (cpu.sample.hw_model or "").startswith("Virtual"):
            assert cpu.sample.clusters
            assert app.history.cpu_active


@pytest.mark.skipif(shutil.which("powermetrics") is None, reason="needs macOS powermetrics")
async def test_stream_state_is_surfaced() -> None:
    """Without cached sudo the stream dies and must be flagged; with it, no false alarm."""
    app = MonMonApp(interval_ms=1000)
    async with app.run_test() as pilot:
        await pilot.pause(2.5)  # a couple of _poll_power ticks
        summary = app.query_one("#summary", SummaryBar)
        if app.reader.is_alive():
            assert not app._stream_dead
            assert summary.stream_alive
        else:
            assert app._stream_dead
            assert not summary.stream_alive
            assert "powermetrics ended" in str(summary.render())


def screen_text(app: MonMonApp) -> str:
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


async def test_resize_keeps_readings_and_table_columns_visible() -> None:
    app = hermetic_app()
    sample = parse_sample((Path(__file__).parent / "fixtures/mac15-9-m3max-macos27.plist").read_bytes())
    async with app.run_test(size=(120, 36)) as pilot:
        app._poll_memory()
        app.reader.samples.put_nowait(sample)
        app._poll_power()
        panel = app.query_one(ProcPanel)
        panel.update_rows([ProcInfo(i, "A very long process name" * 3, 123.4, 9876.5) for i in range(30)])
        for size in [(120, 36), (80, 24), (60, 24), (100, 28), (80, 20), (140, 42)]:
            await pilot.resize_terminal(*size)
            await pilot.pause()
            text = screen_text(app)
            for label in [
                "Efficiency",
                "Performance",
                "38.9%",
                "Neural Engine",
                "Memory",
                "PID",
                "CPU %",
                "Mem MiB",
                "123.4",
                "9876.5",
            ]:
                assert label in text, (size, label, text)
            assert panel.table.max_scroll_x == 0


async def test_sort_filter_and_clear_while_paused() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        panel = app.query_one(ProcPanel)
        panel.update_rows([ProcInfo(123, "Busy", 123.4, 500), ProcInfo(456, "Large", 0.5, 1024)])
        with patch("monmon.app.snapshot") as snapshot:
            await pilot.press("p", "s")
            assert panel.table.get_row_at(0)[0] == "456"
            await pilot.press("slash", "1", "2", "3", "enter")
            assert panel.table.row_count == 1
            assert panel.table.has_focus
            await pilot.press("escape")
            assert panel.table.row_count == 2
            assert not panel.query_one(Input).display
            await pilot.press("slash", "z")
            assert "No matching processes" in screen_text(app)
            snapshot.assert_not_called()
            assert not app.history.ram_used


async def test_protected_and_gpu_only_processes_cannot_be_terminated() -> None:
    app = hermetic_app()
    proc = Mock()
    async with app.run_test() as pilot:
        panel = app.query_one(ProcPanel)
        for pid in (0, 1, os.getpid()):
            panel.update_rows([ProcInfo(pid, "protected", 0, 0, proc)])
            await pilot.press("k")
            assert not isinstance(app.screen, ConfirmKillScreen)
        panel.update_rows([ProcInfo(44, "GPU only", None, None, gpu_seconds=1)])
        await pilot.press("k")
        assert not isinstance(app.screen, ConfirmKillScreen)
        proc.terminate.assert_not_called()


async def test_confirm_uses_original_identity_and_literal_name() -> None:
    app = hermetic_app()
    proc = Mock()
    proc.is_running.return_value = False
    async with app.run_test() as pilot:
        panel = app.query_one(ProcPanel)
        panel.update_rows([ProcInfo(123, "[red]worker[/]", 13, 20, proc)])
        await pilot.press("k")
        assert "[red]worker[/]" in screen_text(app)
        replacement = Mock()
        panel.update_rows([ProcInfo(123, "new", 10, 25, replacement)])
        await pilot.press("y")
        proc.terminate.assert_not_called()
        replacement.terminate.assert_not_called()
        await pilot.press("k", "y")
        replacement.terminate.assert_called_once_with()


async def test_no_sudo_shows_live_cpu_memory_and_processes() -> None:
    app = MonMonApp(interval_ms=250, no_sudo=True)
    with patch.object(app.reader, "start") as start, patch.object(app.reader, "stop") as stop:
        async with app.run_test(size=(80, 24)) as pilot:
            for _ in range(20):
                await pilot.pause(0.1)
                if app.query_one(DataTable).row_count and app.history.cpu_active:
                    break
            assert app.history.ram_used
            assert app.history.cpu_active
            assert app.query_one(DataTable).row_count
            text = screen_text(app)
            assert "No sudo" in text and "Memory" in text
            assert "MHz" not in text and "GHz" not in text and "Package" not in text
            assert not app.query_one(AnePanel).display
            panel = app.query_one(GpuPanel)
            assert panel.activity is not None
            assert panel.display == (panel.activity.load is not None or bool(panel.activity.seconds))
        start.assert_not_called()
        stop.assert_not_called()


async def test_unavailable_is_distinct_from_zero() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        app.reader.samples.put_nowait(parse_sample(b'<?xml version="1.0"?><plist><dict/></plist>'))
        app._poll_power()
        await pilot.pause()
        text = screen_text(app)
        assert "Core data unavailable" in text
        assert text.count("Unavailable") == 2
        assert "Idle" not in text and "0 MHz" not in text
        assert not app.history.gpu_active and not app.history.ane_mw


async def test_drains_bursts_and_falls_back_on_stream_failure() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        for power in (100, 12000, 0):
            app.reader.samples.put_nowait(make_sample(power))
        app._poll_power()
        assert list(app.history.ane_mw) == [100, 12000, 0]
        assert app.history.ane_peak == 12000
        app.reader.is_alive = Mock(return_value=False)  # type: ignore[method-assign]
        app._poll_power()
        app._poll_power()
        await pilot.pause()
        assert "powermetrics ended" in screen_text(app)
        assert not app.query_one(GpuPanel).display
        assert len(app.history.cpu_active) == 1


async def test_stalled_stream_recovers() -> None:
    app = hermetic_app()
    async with app.run_test() as pilot:
        app._last_sample -= 60
        app._poll_power()
        await pilot.pause()
        assert "stale" in screen_text(app)
        app.reader.samples.put_nowait(make_sample())
        app._poll_power()
        await pilot.pause()
        assert "stale" not in screen_text(app) and "LIVE" in screen_text(app)


async def test_click_numeric_columns_to_sort() -> None:
    app = hermetic_app()
    async with app.run_test(size=(80, 24)) as pilot:
        panel = app.query_one(ProcPanel)
        panel.update_rows([ProcInfo(22, "Large", 0.5, 500), ProcInfo(23, "Busy", 85.1, 100)])
        await pilot.pause()
        await pilot.click("#proc-table", offset=(32, 0))
        assert panel.sort_by == "mem" and panel.table.get_row_at(0)[0] == "22"
        await pilot.click("#proc-table", offset=(22, 0))
        assert panel.sort_by == "cpu" and panel.table.get_row_at(0)[0] == "23"


async def test_m5_layout_and_gpu_ranking_across_all_processes() -> None:
    app = hermetic_app()
    sample = make_sample(ane_mw=0)
    sample.gpu_active = 1
    sample.clusters = [
        ClusterSample(name, name[0], 1600, load, [CoreSample(i, 1600, load) for i in range(start, start + 6)])
        for name, start, load in [("P0-Cluster", 0, 0), ("P1-Cluster", 6, 0.156), ("S-Cluster", 12, 0.165)]
    ]
    async with app.run_test(size=(172, 46)) as pilot:
        panel = app.query_one(ProcPanel)
        for power in [38120, 34819, 35560, 36824, 39626]:
            sample.gpu_power_mw = power
            app.reader.samples.put_nowait(sample)
            app._poll_power()
        gpu = GpuActivity(1, {826: "Metal worker"}, {826: 9.5}, 14)
        app._update_gpu(gpu)
        rows = [ProcInfo(pid, f"Worker {pid}", 100, 500) for pid in range(1, 826)]
        panel.update_rows([*rows, ProcInfo(826, "Metal worker", 1, 3000, gpu_seconds=9.5)])
        await pilot.pause()
        assert panel.table.row_count == 826
        assert panel.table.get_row_at(825)[0] == "826"
        text = screen_text(app)
        for label in ("Super", "CPU load", "GPU power", "39.6W", "Most GPU time", "Metal worker"):
            assert label in text
        assert "█" not in text
        await pilot.press("g")
        assert panel.table.get_row_at(0)[0] == "826"
        await pilot.press("ctrl+end")
        assert panel.table.cursor_row == 825
        await pilot.press("p", "slash", "8", "2", "6", "enter")
        assert panel.table.row_count == 1
        await pilot.press("escape")
        assert panel.table.row_count == 826
        for size in [(80, 24), (96, 24), (60, 24), (172, 46)]:
            await pilot.resize_terminal(*size)
            await pilot.pause()
            assert panel.table.max_scroll_x == 0
            for label in ("GPU s", "Mem MiB", "CPU %", "9.50"):
                assert label in screen_text(app)


async def test_no_sudo_device_utilization_without_inventing_hardware_values() -> None:
    app = hermetic_app()
    app.no_sudo = True
    async with app.run_test() as pilot:
        app._update_gpu(GpuActivity(0.83, {55: "Editor"}, {55: 3.4}, 12))
        await pilot.pause()
        text = screen_text(app)
        assert "83.0%" in text and "Editor" in text
        assert "MHz" not in text and "mW" not in text
        app._update_gpu(GpuActivity())
        assert not app.query_one(GpuPanel).display


async def test_flat_gpu_without_power_uses_memory_history() -> None:
    app = hermetic_app()
    async with app.run_test(size=(172, 46)) as pilot:
        sample = make_sample()
        sample.gpu_power_mw = None
        sample.gpu_active = 1.0
        app.history.ram_used.extend([0.5, 0.75])
        for _ in range(4):
            app.reader.samples.put_nowait(sample)
        app._poll_power()
        await pilot.pause()
        text = screen_text(app)
        assert "peak 75.0%" in text and "GPU load" not in text
        app._update_gpu(GpuActivity(1.0, {40: "Editor", 41: "Compiler"}, {40: 4, 41: 2}, 14))
        await pilot.pause()
        text = screen_text(app)
        assert "last 14.0s" in text and "Compiler" in text and "peak 75.0%" not in text
        sample.gpu_active = 0.5
        app.reader.samples.put_nowait(sample)
        app._poll_power()
        await pilot.pause()
        assert "GPU load" in screen_text(app)


async def test_missing_gpu_readings_retire_the_previous_chart() -> None:
    app = hermetic_app()
    async with app.run_test(size=(160, 46)) as pilot:
        app._update_gpu(GpuActivity(None, {88: "Editor"}, {88: 5}, 14))
        for power, load in [(400, 0.4), (800, 0.8), (None, None)]:
            sample = make_sample()
            sample.gpu_power_mw, sample.gpu_active = power, load
            app.reader.samples.put_nowait(sample)
            app._poll_power()
        await pilot.pause()
        text = screen_text(app)
        assert "GPU power" not in text and "GPU load" not in text
        assert "last 14.0s" in text
