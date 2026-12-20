"""Local chip names and no-sudo core topology."""

import plistlib
from unittest.mock import patch

import pytest

from monmon.hardware import Hardware


@pytest.mark.parametrize(
    ("fastest", "kinds", "expected"),
    [
        ("Super", "MMP", ["P", "P", "S"]),
        ("Performance", "EPP", ["E", "P", "P"]),
    ],
)
def test_chip_names_and_logical_order(fastest: str, kinds: str, expected: list[str]) -> None:
    # IORegistry order and logical CPU order can differ.
    entries = [
        {"logical-cpu-id": i, "logical-cluster-id": i // 2, "cluster-type": kinds[i // 2].encode() + b"\0"}
        for i in reversed(range(6))
    ]
    tree = plistlib.dumps([{"IORegistryEntryChildren": entries}])
    with patch("subprocess.check_output", side_effect=[f"Apple Silicon\nMac17,10\n{fastest}\n", tree]):
        hardware = Hardware.detect()
    with patch("psutil.cpu_percent", return_value=[0, 100, 10, 20, 40, 80]):
        sample = hardware.cpu_sample()
    assert [c.kind for c in sample.clusters] == expected
    assert [c.active for c in sample.clusters] == pytest.approx([0.5, 0.15, 0.6])
    assert sample.cpu_power_mw is None and sample.gpu_active is None


def test_unknown_topology_preserves_load_without_guessing_chip() -> None:
    with patch("subprocess.check_output", side_effect=FileNotFoundError):
        hardware = Hardware.detect()
    with patch("psutil.cpu_percent", return_value=[0, 50]):
        sample = hardware.cpu_sample()
    assert sample.clusters[0].kind == "?"
    assert sample.clusters[0].active == 0.25


def test_truncated_device_tree_keeps_chip_name() -> None:
    info = "Apple M1\nMac1\nPerformance\n"
    with patch("subprocess.check_output", side_effect=[info, b"<?xml version='1.0'?><plist><array>"]):
        hardware = Hardware.detect()
    assert hardware == Hardware("Apple M1", "Mac1")
