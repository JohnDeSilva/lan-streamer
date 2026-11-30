#!/usr/bin/env python3
"""Sample host VM and Docker container resource statistics to a JSONL file."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_BYTES_PER_MB = 1024.0 * 1024.0
_BYTES_PER_GB = 1024.0 * 1024.0 * 1024.0


def _read_cpu_times_linux() -> tuple[int, int] | None:
    """Return (idle_time, total_time) from /proc/stat on Linux."""
    stat_path = Path("/proc/stat")
    if not stat_path.exists():
        return None
    try:
        first_line = stat_path.read_text(encoding="utf-8").splitlines()[0]
    except OSError, IndexError:
        return None
    parts = first_line.split()
    if len(parts) < 5 or parts[0] != "cpu":
        return None
    values = [int(value) for value in parts[1:]]
    idle_time = values[3] + (values[4] if len(values) > 4 else 0)
    total_time = sum(values)
    return idle_time, total_time


def _read_memory_linux() -> dict[str, float | None]:
    """Return memory and swap usage in MB from /proc/meminfo on Linux."""
    meminfo_path = Path("/proc/meminfo")
    if not meminfo_path.exists():
        return {
            "memory_used_mb": None,
            "memory_total_mb": None,
            "memory_percent": None,
            "swap_used_mb": None,
        }
    values_kb: dict[str, int] = {}
    try:
        for line in meminfo_path.read_text(encoding="utf-8").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            fields = rest.strip().split()
            if fields:
                values_kb[key] = int(fields[0])
    except OSError, ValueError:
        return {
            "memory_used_mb": None,
            "memory_total_mb": None,
            "memory_percent": None,
            "swap_used_mb": None,
        }

    total_kb = values_kb.get("MemTotal", 0)
    available_kb = values_kb.get("MemAvailable", values_kb.get("MemFree", 0))
    used_kb = max(0, total_kb - available_kb)
    swap_total_kb = values_kb.get("SwapTotal", 0)
    swap_free_kb = values_kb.get("SwapFree", 0)
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)

    total_mb = round(total_kb / 1024.0, 1) if total_kb else None
    used_mb = round(used_kb / 1024.0, 1) if total_kb else None
    memory_percent = round((used_kb / total_kb) * 100.0, 1) if total_kb else None
    swap_used_mb = round(swap_used_kb / 1024.0, 1)
    return {
        "memory_used_mb": used_mb,
        "memory_total_mb": total_mb,
        "memory_percent": memory_percent,
        "swap_used_mb": swap_used_mb,
    }


def _read_cpu_model() -> str:
    """Read the host CPU model string when available."""
    cpuinfo_path = Path("/proc/cpuinfo")
    if cpuinfo_path.exists():
        try:
            for line in cpuinfo_path.read_text(encoding="utf-8").splitlines():
                if line.lower().startswith("model name") and ":" in line:
                    return line.split(":", 1)[1].strip()
        except OSError:
            return platform.processor() or "unknown"
    return platform.processor() or "unknown"


def _parse_size_to_mb(size_text: str) -> float | None:
    """Parse docker stats size strings like '123.4MiB' or '1.5GiB' into MB."""
    cleaned = size_text.strip()
    units = [
        ("GiB", 1024.0),
        ("GB", 1000.0),
        ("MiB", 1.0),
        ("MB", 1.0),
        ("KiB", 1.0 / 1024.0),
        ("kB", 1.0 / 1000.0),
        ("B", 1.0 / _BYTES_PER_MB),
    ]
    for suffix, multiplier in units:
        if cleaned.endswith(suffix):
            number_part = cleaned[: -len(suffix)].strip()
            try:
                return round(float(number_part) * multiplier, 2)
            except ValueError:
                return None
    return None


def _read_docker_stats() -> list[dict[str, Any]]:
    """Collect a single non-streaming snapshot from running Docker containers."""
    docker_binary = shutil.which("docker")
    if not docker_binary:
        return []
    try:
        completed = subprocess.run(
            [
                docker_binary,
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return []

    if completed.returncode != 0 or not completed.stdout.strip():
        return []

    containers: list[dict[str, Any]] = []
    for line in completed.stdout.strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        name, cpu_text, memory_text = parts
        cpu_percent: float | None = None
        if cpu_text.strip().endswith("%"):
            try:
                cpu_percent = float(cpu_text.strip()[:-1])
            except ValueError:
                cpu_percent = None
        memory_used_mb: float | None = None
        memory_limit_mb: float | None = None
        if "/" in memory_text:
            used_part, limit_part = memory_text.split("/", 1)
            memory_used_mb = _parse_size_to_mb(used_part)
            memory_limit_mb = _parse_size_to_mb(limit_part)
        containers.append(
            {
                "name": name.strip(),
                "cpu_percent": cpu_percent,
                "memory_used_mb": memory_used_mb,
                "memory_limit_mb": memory_limit_mb,
            }
        )
    return containers


def collect_vm_metadata() -> dict[str, Any]:
    """Collect static host VM metadata."""
    memory_info = _read_memory_linux()
    return {
        "type": "metadata",
        "timestamp": datetime.now(UTC).isoformat(),
        "platform": platform.system(),
        "platform_release": platform.release(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count() or 1,
        "cpu_model": _read_cpu_model(),
        "total_memory_mb": memory_info["memory_total_mb"],
    }


def collect_sample(
    start_monotonic: float,
    previous_cpu_times: tuple[int, int] | None,
) -> tuple[dict[str, Any], tuple[int, int] | None]:
    """Collect one timestamped resource sample."""
    current_cpu_times = _read_cpu_times_linux()
    cpu_percent: float | None = None
    if previous_cpu_times is not None and current_cpu_times is not None:
        idle_delta = current_cpu_times[0] - previous_cpu_times[0]
        total_delta = current_cpu_times[1] - previous_cpu_times[1]
        if total_delta > 0:
            cpu_percent = round((1.0 - (idle_delta / total_delta)) * 100.0, 1)

    memory_info = _read_memory_linux()
    load_1m, load_5m, load_15m = os.getloadavg()
    disk_usage = shutil.disk_usage("/")

    sample = {
        "type": "sample",
        "timestamp": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - start_monotonic, 2),
        "cpu_percent": cpu_percent,
        "memory_used_mb": memory_info["memory_used_mb"],
        "memory_total_mb": memory_info["memory_total_mb"],
        "memory_percent": memory_info["memory_percent"],
        "swap_used_mb": memory_info["swap_used_mb"],
        "load_1m": round(load_1m, 2),
        "load_5m": round(load_5m, 2),
        "load_15m": round(load_15m, 2),
        "disk_used_gb": round(disk_usage.used / _BYTES_PER_GB, 2),
        "disk_free_gb": round(disk_usage.free / _BYTES_PER_GB, 2),
        "containers": _read_docker_stats(),
    }
    return sample, current_cpu_times


def _sampling_loop(
    output_path: Path,
    interval_seconds: float,
    stop_event: threading.Event,
) -> None:
    """Continuously write VM samples until stop_event is set."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    start_monotonic = time.monotonic()
    previous_cpu_times = _read_cpu_times_linux()

    with output_path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(collect_vm_metadata()) + "\n")
        handle.flush()

        while not stop_event.is_set():
            sample, previous_cpu_times = collect_sample(
                start_monotonic,
                previous_cpu_times,
            )
            handle.write(json.dumps(sample) + "\n")
            handle.flush()
            stop_event.wait(interval_seconds)

        final_sample, _ = collect_sample(start_monotonic, previous_cpu_times)
        handle.write(json.dumps(final_sample) + "\n")
        handle.flush()


def _command_run(arguments: argparse.Namespace) -> int:
    """Run sampler in foreground until SIGTERM or SIGINT."""
    stop_event = threading.Event()
    pid_file = Path(arguments.pid_file) if arguments.pid_file else None
    if pid_file is not None:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _handle_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        _sampling_loop(Path(arguments.output), arguments.interval, stop_event)
    finally:
        if pid_file is not None and pid_file.exists():
            pid_file.unlink(missing_ok=True)
    return 0


def _command_stop(arguments: argparse.Namespace) -> int:
    """Stop a background sampler using its PID file."""
    pid_file = Path(arguments.pid_file)
    if not pid_file.exists():
        return 0
    try:
        process_identifier = int(pid_file.read_text(encoding="utf-8").strip())
    except OSError, ValueError:
        pid_file.unlink(missing_ok=True)
        return 0

    try:
        os.kill(process_identifier, signal.SIGTERM)
    except ProcessLookupError:
        pid_file.unlink(missing_ok=True)
        return 0

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            os.kill(process_identifier, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)

    pid_file.unlink(missing_ok=True)
    return 0


def _command_wrap(arguments: argparse.Namespace) -> int:
    """Wrap a command while sampling VM metrics in a background thread."""
    command = list(arguments.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("Error: wrap requires a command to execute.", file=sys.stderr)
        return 2

    stop_event = threading.Event()
    sampler_thread = threading.Thread(
        target=_sampling_loop,
        args=(Path(arguments.output), arguments.interval, stop_event),
        daemon=True,
    )
    sampler_thread.start()
    try:
        completed = subprocess.run(command, check=False)
        return completed.returncode
    finally:
        stop_event.set()
        sampler_thread.join(timeout=5.0)


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch the requested subcommand."""
    parser = argparse.ArgumentParser(description="Sample VM and container metrics.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    run_parser = subparsers.add_parser("run", help="Run sampler until signalled.")
    run_parser.add_argument("--output", required=True, help="Output JSONL path.")
    run_parser.add_argument("--pid-file", default="", help="Optional PID file path.")
    run_parser.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Sampling interval in seconds.",
    )

    stop_parser = subparsers.add_parser("stop", help="Stop a running sampler.")
    stop_parser.add_argument("--pid-file", required=True, help="PID file path.")

    wrap_parser = subparsers.add_parser("wrap", help="Sample while running a command.")
    wrap_parser.add_argument("--output", required=True, help="Output JSONL path.")
    wrap_parser.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Sampling interval in seconds.",
    )
    wrap_parser.add_argument("command", nargs=argparse.REMAINDER)

    arguments = parser.parse_args(argv)
    if arguments.subcommand == "run":
        return _command_run(arguments)
    if arguments.subcommand == "stop":
        return _command_stop(arguments)
    if arguments.subcommand == "wrap":
        return _command_wrap(arguments)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
