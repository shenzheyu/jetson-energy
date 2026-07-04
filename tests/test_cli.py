"""Tests for jetson_energy.cli: argv splitting, argument parsing, and dispatch."""

from __future__ import annotations

import json
import time

import pytest

from jetson_energy import cli, sources
from jetson_energy.models import Sample

# ---- `--` splitting ----------------------------------------------------


def test_split_argv_no_double_dash():
    assert cli.split_argv(["discover", "--json"]) == (["discover", "--json"], None)


def test_split_argv_splits_on_first_double_dash():
    cli_argv, command = cli.split_argv(["run", "--interval", "1", "--", "python3", "generate.py", "--temperature", "0.8"])
    assert cli_argv == ["run", "--interval", "1"]
    assert command == ["python3", "generate.py", "--temperature", "0.8"]


def test_split_argv_only_consumes_first_double_dash():
    cli_argv, command = cli.split_argv(["run", "--", "grep", "--", "pattern", "file"])
    assert cli_argv == ["run"]
    assert command == ["grep", "--", "pattern", "file"]


def test_split_argv_dash_dash_with_nothing_after():
    assert cli.split_argv(["run", "--"]) == (["run"], [])


# ---- argument parsing defaults ------------------------------------------


def test_log_parser_defaults():
    args = cli.build_parser().parse_args(["log"])
    assert args.interval == 0.1
    assert args.duration is None
    assert args.source == "auto"
    assert args.csv is None
    assert args.json_out == "-"


def test_plot_parser_defaults():
    args = cli.build_parser().parse_args(["plot", "run.csv"])
    assert args.csv == "run.csv"
    assert args.out == "power.png"
    assert args.rails is None


# ---- main() dispatch: 'run' requires a command after '--' ---------------


def test_run_without_dash_dash_errors(capsys):
    with pytest.raises(SystemExit):
        cli.main(["run"])
    assert "requires a command" in capsys.readouterr().err


def test_run_with_empty_command_errors(capsys):
    with pytest.raises(SystemExit):
        cli.main(["run", "--"])
    assert "requires a command" in capsys.readouterr().err


# ---- end-to-end command execution, against a fake backend ---------------


class _FakeSource:
    name = "hwmon-ina3221"

    def open(self):
        pass

    def sample(self):
        return Sample(t_monotonic=time.monotonic(), rails=(), total_power_mw=1000.0, warnings=())

    def close(self):
        pass

    def rail_names(self):
        return ("FAKE_RAIL",)

    def min_interval_s(self):
        return 0.001


class _AlwaysFailsSource:
    name = "hwmon-ina3221"

    def open(self):
        raise sources.PowerSourceError("no hardware here")

    def sample(self):
        raise NotImplementedError

    def close(self):
        pass

    def rail_names(self):
        return ()

    def min_interval_s(self):
        return 0.01


def test_discover_json_output(monkeypatch, capsys):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _FakeSource)
    monkeypatch.setitem(sources._BACKENDS, "tegrastats", _AlwaysFailsSource)

    code = cli.main(["discover", "--json"])

    assert code == 0
    data = json.loads(capsys.readouterr().out)
    by_name = {d["source"]: d for d in data}
    assert by_name["hwmon-ina3221"]["ok"] is True
    assert by_name["hwmon-ina3221"]["rails"] == ["FAKE_RAIL"]
    assert by_name["tegrastats"]["ok"] is False


def test_log_with_duration_writes_json_to_stdout(monkeypatch, capsys):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _FakeSource)

    code = cli.main(["log", "--source", "hwmon-ina3221", "--interval", "0.01", "--duration", "0.05"])

    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert data["total_joules"] > 0


def test_log_reports_error_when_source_unavailable(monkeypatch, capsys):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _AlwaysFailsSource)

    code = cli.main(["log", "--source", "hwmon-ina3221", "--duration", "0.01"])

    assert code == 1
    assert "no hardware here" in capsys.readouterr().err


def test_run_wraps_subprocess_and_propagates_exit_code(monkeypatch, capsys):
    monkeypatch.setitem(sources._BACKENDS, "hwmon-ina3221", _FakeSource)

    code = cli.main(
        [
            "run",
            "--source",
            "hwmon-ina3221",
            "--interval",
            "0.01",
            "--",
            "python3",
            "-c",
            "import sys; sys.exit(7)",
        ]
    )

    assert code == 7
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
