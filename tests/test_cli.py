"""Check startup without actually asking for credentials."""

import sys
from unittest.mock import patch

import pytest

from monmon.__main__ import main


def test_no_sudo_skips_all_permission_checks() -> None:
    with (
        patch.object(sys, "platform", "darwin"),
        patch("monmon.__main__.run") as run,
        patch("monmon.__main__.can_run_powermetrics") as probe,
        patch("monmon.__main__._prompt_sudo") as prompt,
    ):
        assert main(["--no-sudo", "-i", "500"]) == 0
        run.assert_called_once_with(interval_ms=500, no_sudo=True)
        probe.assert_not_called()
        prompt.assert_not_called()


@pytest.mark.parametrize("arg", ["-1", "0", "2147483648", "foo"])
def test_invalid_interval_fails_before_sudo(arg: str) -> None:
    with patch("monmon.__main__.can_run_powermetrics") as probe, pytest.raises(SystemExit) as exc:
        main(["--interval", arg])
    assert exc.value.code == 2
    probe.assert_not_called()


def test_denied_sudo_explains_alternative(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch.object(sys, "platform", "darwin"),
        patch("monmon.__main__.Path.is_file", return_value=True),
        patch("monmon.__main__.can_run_powermetrics", return_value=False),
        patch("monmon.__main__._prompt_sudo", return_value=False),
    ):
        assert main([]) == 1
        assert "--no-sudo" in capsys.readouterr().err
