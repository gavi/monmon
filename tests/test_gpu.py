"""Deterministic IORegistry samples. No Metal workload or sudo required."""

from unittest.mock import patch

from monmon.gpu import GpuSampler


def device(*clients: tuple[int, int, list[int]]) -> list[dict]:
    return [
        {
            "PerformanceStatistics": {"Device Utilization %": 94},
            "IORegistryEntryChildren": [
                {
                    "IOUserClientCreator": f"pid {pid}, Worker",
                    "IORegistryEntryID": key,
                    "AppUsage": [{"accumulatedGPUTime": t * 1_000_000_000} for t in times],
                }
                for pid, key, times in clients
            ],
        }
    ]


def test_completed_gpu_work_ages_out_and_does_not_count_lifetime() -> None:
    sampler = GpuSampler()
    first = sampler.update(device((55, 3, [600, 50]), (55, 4, [20])), 0)
    assert first.load == 0.94 and not first.seconds
    latest = device((55, 3, [605, 51]), (55, 4, [21]), (47, 5, [300]))
    # Seven seconds of completed work reported in one update.
    assert sampler.update(latest, 1).seconds == {55: 7.0}
    sustained = sampler.update(latest, 14)
    assert sustained.seconds == {55: 7.0, 47: 0.0}
    assert sustained.window == 14
    assert sampler.update(latest, 16).seconds[55] == 0
    assert not sampler.update(latest, 60).seconds


def test_reset_and_reused_pid_never_inherit_old_gpu_time() -> None:
    sampler = GpuSampler()
    sampler.update(device((17, 3, [500])), 1)
    assert sampler.update(device((17, 3, [502])), 2).seconds[17] == 2
    assert not sampler.update(device((17, 3, [3])), 3).seconds
    assert sampler.update(device((17, 3, [4])), 4).seconds[17] == 1
    assert not sampler.update(device((17, 4, [999])), 5).seconds
    assert not sampler.update([], 6).seconds


def test_closed_client_work_stays_in_window_while_another_client_continues() -> None:
    sampler = GpuSampler()
    sampler.update(device((15, 3, [1]), (15, 4, [5])), 0)
    assert sampler.update(device((15, 3, [3]), (15, 4, [8])), 1).seconds == {15: 5}
    assert sampler.update(device((15, 3, [5])), 2).seconds == {15: 7}
    assert sampler.update(device((15, 3, [5])), 16).seconds == {15: 2}


def test_skip_invalid_clients_and_sanitize_process_names() -> None:
    sampler = GpuSampler()
    sample = device((15, 3, [1]))
    children = sample[0]["IORegistryEntryChildren"]
    children[0]["IOUserClientCreator"] = "pid 15, Work\ter\x1b"
    children.extend([{"IOUserClientCreator": 3}, {"IOUserClientCreator": "pid 2", "AppUsage": None}])
    assert sampler.update(sample, 0).names == {15: "Work er"}


def test_no_accelerator_is_supported() -> None:
    sampler = GpuSampler()
    with patch("subprocess.check_output", side_effect=FileNotFoundError):
        assert sampler.sample().load is None
    with patch("subprocess.check_output", return_value=b"not a plist"):
        assert not sampler.sample().seconds
