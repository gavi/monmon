# monmon

Watch Apple Silicon at work from your terminal. See how load moves between CPU
cores, follow GPU and Neural Engine activity, and find the processes using the
most CPU time, GPU time or memory.

<p align="center">
  <img src="docs/demo.gif" alt="monmon showing per-core histories, GPU, Neural Engine and memory, then sorting, filtering and pausing the process table" width="960">
</p>

<p align="center"><sub>Interactive dashboard with illustrative readings and process names · <a href="docs/screenshot.png">Still image</a></sub></p>

## Quick start

On an Apple Silicon Mac, open the project directory and use
[uv](https://github.com/astral-sh/uv) to run the current source with
Python 3.12 or newer. Start without a password.

```sh
uv run monmon --no-sudo
```

For full hardware readings, run `uv run monmon`. See
[Development](#development) for checkout instructions.

For the last published release, use [Homebrew](https://github.com/gavi/homebrew-monmon).

```sh
brew install gavi/monmon/monmon
monmon
```

If Homebrew asks you to trust the tap, review it and run `brew trust gavi/monmon`
before installing. The updated dashboard and `--no-sudo` are in the source
version and aren't in Homebrew 0.3.0.

## Choose what to monitor

| Command | Readings |
| --- | --- |
| `monmon` | Per-core activity and frequency, GPU, Neural Engine, power, RAM, swap and processes |
| `monmon -i 500` | The same hardware readings every half second |
| `monmon --no-sudo` | Per-core CPU load, available GPU counters, RAM, swap and processes without a password |

Full mode starts one Apple `powermetrics` stream. If needed, monmon runs
`sudo -v` before opening the dashboard. The UI and process controls run as
your user. If the prompt fails, try `sudo -v && monmon` in the same shell.

The default sample interval is one second. Shorter intervals cost more CPU.
The display refreshes at most five times a second. Processes, memory and
GPU client counters refresh separately, about every 1.5 seconds.

### Optional: skip the password prompt

Run `monmon --no-sudo` to skip all sudo checks. This mode uses the CPU time
macOS reports to `psutil` and GPU counters from the I/O Registry where available.
It works without changing your system settings.
Full mode also works with existing permission to run `powermetrics` without
a password.

## Find a busy process

**When the GPU is busy, press `g`.** This ranks processes by their recent
GPU time. The GPU panel also names the leading process and shows the time
window, so you can keep the table sorted by CPU or memory.

Press `/`, type part of a name or PID, and press **Enter** to move back
to the table. Press **p** to freeze the readings and **s** to compare CPU
and memory use in that same snapshot. You can scroll and search the whole
process list, including rows that start offscreen.

The cursor follows the top rank until you select a process. It then follows
that PID through changes in rank. If the selection is offscreen, pressing
`k` brings it back into view. Press `k` again to open the confirmation.

| Key | Action |
| --- | --- |
| ↑ / ↓ | Select a process |
| Ctrl+Home / Ctrl+End | Jump to the first or last process |
| `s` | Switch between CPU and memory sort, or click the CPU or memory heading |
| `g` | Sort by recent GPU time, or click the GPU s heading |
| `/` | Filter by name or PID |
| Enter | Keep the filter and return to the table |
| Esc | Clear the filter or dismiss a dialog |
| `p` | Pause or resume the display |
| `k` | Review the process name and PID, then press `y` to send SIGTERM or `n` to cancel |
| `?` | Show keyboard shortcuts |
| `q` | Quit |

At 80×24 the dashboard keeps the process table alongside the CPU panel.
Short windows pair cores or show cluster averages. Below 80 columns, the
panels stack. Wider windows add per-core histories and peaks. Taller windows
use the space below the cores for CPU and GPU charts. Each chart shows its
scale, average and peak over the displayed samples. When the Peak column is
visible, each core's history scales to that peak to reveal small bursts.
The current load meters always use a fixed 0–100% scale. If GPU power and
load are unavailable or steady, the second chart compares recent GPU time
relative to the busiest process. It falls back to memory when no process
reports GPU work.

## Reading the numbers

- **CPU** shows the mean activity across individual cores. Full mode measures
  time spent neither idle nor powered down. Core labels use the local hardware
  topology when available, including Performance and Super cores on M5 Max.
- **GPU** shows active residency, frequency and estimated power in full mode.
  Without sudo it shows device utilization when the driver reports it.
- **GPU s** sums increases in each process's accelerator client counters over
  the last 15 seconds or less. The GPU panel shows the actual window. Long
  jobs can report in bursts and queues can overlap, so these times can exceed
  wall time. They measure reported work and don't divide up device utilization.
  Closing one GPU client preserves its recent work while another client of
  that process remains active. A dash indicates an unavailable reading.
  A GPU-only row is read-only.
- **Neural Engine** activity is inferred from power draw. Its bar starts with an 8 W
  scale and expands to the highest reading observed in the session.
- **Power** is labeled *Package* or *Combined* according to the field macOS
  supplies. Some macOS versions report zero CPU power even under load.
  Missing power readings appear as a dash or *Unavailable*.
- **Memory** shows total RAM minus available RAM, with swap usage alongside.
  **Mem MiB** is the process's resident memory. **CPU %** can exceed 100%
  when a process uses more than one core.

If hardware readings stall, the status bar flags stale data. If the stream
exits, monmon keeps the unprivileged readings live. Restart with
`sudo -v && monmon` to recover the hardware panels.

## Development

```sh
git clone https://github.com/gavi/monmon.git
cd monmon
uv sync --locked
uv run monmon --no-sudo
uv run monmon
```

Run the same checks as CI. The live hardware test skips when passwordless
access is unavailable.

```sh
uv run pytest
uv run ruff check .
uv run mypy
```

Hardware parsing uses NUL-delimited XML plists from the `cpu_power`,
`gpu_power` and `ane_power` samplers. [Recorded samples](tests/fixtures/README.md)
from other chips and macOS versions are welcome.

## Upgrade or uninstall

```sh
brew update && brew upgrade monmon
brew uninstall monmon
brew untap gavi/monmon
```

<details>
<summary>Original prompt</summary>

The first working version was generated in one pass by Claude Opus 4.7
(1M context) in Claude Code from this prompt.

```
lets build a mac monitoring system that shows gpu
lets use
uv for package management and tui
we need to see e-cores and p-cores and also gpu and npu to see what is being run
go ahead a build it
```
</details>
