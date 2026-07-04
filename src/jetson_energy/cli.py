"""Command-line interface: `energy discover|watch|log|run`."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from .api import EnergyMonitor
from .models import MeasurementResult, Sample
from .sources import DiscoveryReport, PowerSourceError, discover_all
from .writers import write_json_summary


def split_argv(argv: list[str]) -> tuple[list[str], list[str] | None]:
    """Split on the first bare '--'. Left goes to argparse; right is the
    literal wrapped command, passed through untouched."""
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1 :]
    return argv, None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="energy", description="Measure energy/power on Jetson hardware.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_discover = subparsers.add_parser("discover", help="Probe available power sources on this device.")
    p_discover.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of a table.")

    p_watch = subparsers.add_parser("watch", help="Show a live view of power draw.")
    p_watch.add_argument("-i", "--interval", type=float, default=1.0, help="Refresh interval in seconds.")
    p_watch.add_argument("--source", default="auto", help="auto, hwmon-ina3221, or tegrastats.")
    p_watch.add_argument("--summary-out", metavar="PATH", help="Write a JSON summary here on exit.")

    p_log = subparsers.add_parser("log", help="Log power continuously to CSV/JSON.")
    p_log.add_argument("-i", "--interval", type=float, default=0.1, help="Sampling interval in seconds.")
    p_log.add_argument("-d", "--duration", type=float, default=None, help="Stop after N seconds (default: until Ctrl-C).")
    p_log.add_argument("--source", default="auto")
    p_log.add_argument("--csv", metavar="PATH", help="Write per-sample CSV here.")
    p_log.add_argument("--json-out", metavar="PATH", default="-", help="Write JSON summary here (default: stdout).")
    p_log.add_argument("--label", default=None)

    p_run = subparsers.add_parser("run", help="Measure a wrapped command: energy run -- <cmd> [args...]")
    p_run.add_argument("-i", "--interval", type=float, default=0.1)
    p_run.add_argument("--source", default="auto")
    p_run.add_argument("--csv", metavar="PATH")
    p_run.add_argument("--json-out", metavar="PATH", default="-")
    p_run.add_argument("--label", default=None)

    p_plot = subparsers.add_parser("plot", help="Plot power over time from a saved CSV (requires the `analysis` extra).")
    p_plot.add_argument("csv", help="CSV produced by `energy log --csv ...` or `energy run --csv ...`.")
    p_plot.add_argument("-o", "--out", default="power.png", help="Output image path.")
    p_plot.add_argument("--rails", default=None, help="Comma-separated rail names to overlay (default: total only).")

    return parser


def _start_or_die(monitor: EnergyMonitor) -> int | None:
    """Returns an exit code if startup failed, otherwise None to proceed."""
    try:
        monitor.start()
    except PowerSourceError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return None


def _write_summary(result: MeasurementResult, json_out: str) -> None:
    if json_out == "-":
        write_json_summary(result, sys.stdout)
        print()
    else:
        write_json_summary(result, json_out)


def _cmd_discover(args: argparse.Namespace) -> int:
    reports = discover_all()
    if args.json:
        print(json.dumps([_report_to_dict(r) for r in reports], indent=2))
    else:
        chosen = None
        for r in reports:
            print(f"[{'OK' if r.ok else 'FAIL'}] {r.source_name}")
            if r.ok:
                print(f"        rails: {', '.join(r.rails)}")
                chosen = chosen or r.source_name
            else:
                print(f"        error: {r.error}")
        print(f"\nchosen backend (auto): {chosen or 'none available'}")
    return 0 if any(r.ok for r in reports) else 1


def _report_to_dict(r: DiscoveryReport) -> dict:
    return {"source": r.source_name, "ok": r.ok, "rails": list(r.rails), "error": r.error}


def _format_watch_line(sample: Sample) -> str:
    parts = [f"total {sample.total_power_mw / 1000:.2f}W"]
    parts += [f"{rail.name} {rail.power_mw / 1000:.2f}W" for rail in sample.rails]
    return " | ".join(parts)


def _cmd_watch(args: argparse.Namespace) -> int:
    def on_sample(sample: Sample) -> None:
        sys.stdout.write("\r" + _format_watch_line(sample).ljust(100))
        sys.stdout.flush()

    monitor = EnergyMonitor(source=args.source, interval_s=args.interval, on_sample=on_sample)
    if (code := _start_or_die(monitor)) is not None:
        return code

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        result = monitor.stop()

    print(f"\ntotal: {result.total_joules:.1f} J over {result.duration_s:.1f}s (avg {result.average_power_w:.2f} W)")
    if args.summary_out:
        write_json_summary(result, args.summary_out)
    return 0


def _cmd_log(args: argparse.Namespace) -> int:
    monitor = EnergyMonitor(source=args.source, interval_s=args.interval, label=args.label, csv_path=args.csv)
    if (code := _start_or_die(monitor)) is not None:
        return code

    try:
        if args.duration is not None:
            time.sleep(args.duration)
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        result = monitor.stop()

    _write_summary(result, args.json_out)
    return 0


def _cmd_run(args: argparse.Namespace, command: list[str]) -> int:
    monitor = EnergyMonitor(source=args.source, interval_s=args.interval, label=args.label, csv_path=args.csv)
    if (code := _start_or_die(monitor)) is not None:
        return code

    proc = subprocess.Popen(command)
    try:
        returncode = proc.wait()
    except KeyboardInterrupt:
        if proc.poll() is None:
            proc.terminate()
        returncode = proc.wait()
    finally:
        result = monitor.stop()

    _write_summary(result, args.json_out)
    return returncode


def _cmd_plot(args: argparse.Namespace) -> int:
    from . import analysis

    rails = args.rails.split(",") if args.rails else None
    try:
        analysis.plot_power(args.csv, args.out, rails=rails)
    except ImportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"wrote {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv[1:])
    cli_argv, command_argv = split_argv(argv)
    parser = build_parser()
    args = parser.parse_args(cli_argv)

    if args.command == "run":
        if not command_argv:
            parser.error("'run' requires a command after '--', e.g. energy run -- python script.py")
        return _cmd_run(args, command_argv)

    handlers = {"discover": _cmd_discover, "watch": _cmd_watch, "log": _cmd_log, "plot": _cmd_plot}
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
