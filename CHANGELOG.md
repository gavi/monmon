# Changelog

## 0.4.0 — 2026-12-21

### Added
- `monmon --no-sudo` shows live per-core load, available GPU counters, memory,
  swap and processes.
- Press `g` to rank processes by recent GPU time. The GPU panel identifies
  the leading client and shows the measurement window in both modes.
- The process table scrolls through the full list, with no top-30 cutoff.
- Thin per-core meters and adaptive CPU and GPU charts use the available
  terminal height and show recent averages and peaks.
- The dashboard names the chip and core types, including Performance and
  Super on M5 Max, and shows per-core histories in wider windows.
- Filter by PID or name and sort by clicking the CPU or memory heading.
  Sorting and filtering also work on paused snapshots.

### Fixed
- Compact layouts keep numeric columns and the process table visible at 80×24.
- Process scanning runs off the UI thread. Typing no longer resets CPU deltas.
- Termination uses the identity of the selected process even if its PID is reused.
- Missing telemetry, stale data and combined power are labeled explicitly.
  An ended hardware stream falls back to CPU, memory and processes.
- Invalid intervals fail before sudo. Repeated malformed samples no longer
  stop the reader, and queued peaks count toward the power scales.

## 0.3.0 — 2026-07-10

### Added
- `/` filters the process table by name as you type (esc clears)
- `k` kills the selected process, with a confirmation prompt
- `p` pauses / resumes sampling; `?` opens a help screen
- The layout stacks vertically on terminals narrower than 100 columns
- Animated demo GIF and refreshed screenshot in the README

### Fixed
- macOS 27 power-gated ("down") cores no longer read 100% active at 0 MHz —
  `down_ratio` now counts as inactive time
- Keybindings no longer get swallowed by the hidden filter input on startup
- Cluster headers render on one line instead of wrapping at narrow widths
- CI actions bumped off the deprecated Node 20 runtime

## 0.2.0 — 2026-07-10

### Added
- Rolling history sparklines for CPU load, GPU, ANE, package power, and RAM
- Memory panel: RAM used vs total, swap, history
- `s` key toggles the process table between CPU and memory sort
- `--version` flag
- Test suite (25 tests) with recorded powermetrics plist fixtures, including
  a real M3 Max / macOS 27 capture; ruff + mypy + GitHub Actions CI
- Passwordless operation via a powermetrics-scoped NOPASSWD sudoers rule
  (documented in the README); startup probes the actual capability instead
  of generic sudo

### Fixed
- Energy-key samples (`ane_energy` etc., mJ over the window) are now converted
  to mW using the sample window — previously read 2× low at 500 ms intervals
- GPU frequency on macOS 27, which reports MHz despite the `freq_hz` key
  (showed 0 MHz before)
- Cluster "avg" now averages per-core residency instead of whole-cluster
  power-gating, which reads 100% under any load on macOS 27
- A dead powermetrics stream is detected and surfaced in the UI instead of
  silently freezing on stale data (and the per-second `sudo -n true` probe
  on the render loop is gone)
- Process table updates rows in place with stable PID keys — the cursor
  follows the selected process across re-sorts
- ANE utilization ceiling self-calibrates to the session's peak draw instead
  of pegging at a fixed 8 W guess
- Quitting no longer prints sudo errors when only powermetrics is passwordless

## 0.1.0 — 2026-07-03

Initial release — E/P-core clusters, GPU, ANE, and process table in a
Textual TUI over a single `powermetrics` plist stream.
