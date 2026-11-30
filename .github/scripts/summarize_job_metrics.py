#!/usr/bin/env python3
"""Summarize VM sample JSONL and JUnit XML test results for a single CI job."""

from __future__ import annotations

import argparse
import json
import os
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def classify_test_group(classname: str, suite_name: str) -> str:
    """Map a JUnit testcase classname to a stable, human-readable test group."""
    cleaned = classname.strip()
    if not cleaned:
        return suite_name or "ungrouped"

    parts = cleaned.split(".")
    if parts[0] == "tests":
        if len(parts) >= 3 and parts[1] == "unit":
            return ".".join(parts[:3])
        if len(parts) >= 2:
            return ".".join(parts[:2])
    if len(parts) >= 2:
        return ".".join(parts[:2])
    return parts[0]


def parse_junit_files(
    junit_paths: list[Path],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Parse JUnit XML files into grouped totals and individual test records."""
    groups: dict[str, dict[str, Any]] = {}
    all_tests: list[dict[str, Any]] = []

    for junit_path in junit_paths:
        if not junit_path.exists():
            continue
        try:
            root = ET.parse(junit_path).getroot()
        except ET.ParseError:
            continue

        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        for suite in suites:
            suite_name = suite.attrib.get("name", junit_path.stem)
            for testcase in suite.findall("testcase"):
                classname = testcase.attrib.get("classname", "")
                name = testcase.attrib.get("name", "unknown")
                try:
                    duration_seconds = float(testcase.attrib.get("time", "0") or "0")
                except ValueError:
                    duration_seconds = 0.0

                is_failure = testcase.find("failure") is not None
                is_error = testcase.find("error") is not None
                is_skipped = testcase.find("skipped") is not None

                group_name = classify_test_group(classname, suite_name)
                group_entry = groups.setdefault(
                    group_name,
                    {
                        "tests": 0,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                        "duration_seconds": 0.0,
                    },
                )
                group_entry["tests"] += 1
                group_entry["failures"] += int(is_failure)
                group_entry["errors"] += int(is_error)
                group_entry["skipped"] += int(is_skipped)
                group_entry["duration_seconds"] = round(
                    group_entry["duration_seconds"] + duration_seconds,
                    3,
                )

                all_tests.append(
                    {
                        "group": group_name,
                        "classname": classname,
                        "name": name,
                        "duration_seconds": round(duration_seconds, 3),
                    }
                )

    all_tests.sort(key=lambda item: item["duration_seconds"], reverse=True)
    return groups, all_tests


def summarize_vm_samples(
    samples_path: Path | None,
) -> tuple[dict[str, Any], dict[str, Any], float]:
    """Aggregate VM and container statistics from a JSONL sample file."""
    vm_info: dict[str, Any] = {}
    cpu_values: list[float] = []
    memory_used_values: list[float] = []
    memory_percent_values: list[float] = []
    swap_values: list[float] = []
    load_values: list[float] = []
    disk_free_values: list[float] = []
    container_cpu_values: list[float] = []
    container_memory_values: list[float] = []
    wall_seconds = 0.0

    if samples_path is not None and samples_path.exists():
        for raw_line in samples_path.read_text(encoding="utf-8").splitlines():
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            if record.get("type") == "metadata":
                vm_info = {
                    key: value
                    for key, value in record.items()
                    if key not in {"type", "timestamp"}
                }
                continue

            if record.get("type") != "sample":
                continue

            elapsed = record.get("elapsed_seconds")
            if isinstance(elapsed, (int, float)):
                wall_seconds = max(wall_seconds, float(elapsed))

            for target_list, field_name in (
                (cpu_values, "cpu_percent"),
                (memory_used_values, "memory_used_mb"),
                (memory_percent_values, "memory_percent"),
                (swap_values, "swap_used_mb"),
                (load_values, "load_1m"),
                (disk_free_values, "disk_free_gb"),
            ):
                field_value = record.get(field_name)
                if isinstance(field_value, (int, float)):
                    target_list.append(float(field_value))

            containers = record.get("containers") or []
            if containers:
                total_container_cpu = sum(
                    float(container["cpu_percent"])
                    for container in containers
                    if isinstance(container.get("cpu_percent"), (int, float))
                )
                total_container_memory = sum(
                    float(container["memory_used_mb"])
                    for container in containers
                    if isinstance(container.get("memory_used_mb"), (int, float))
                )
                container_cpu_values.append(total_container_cpu)
                container_memory_values.append(total_container_memory)

    def _avg(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 1) if values else None

    def _max(values: list[float]) -> float | None:
        return round(max(values), 1) if values else None

    vm_stats = {
        "sample_count": len(load_values),
        "cpu_avg_pct": _avg(cpu_values),
        "cpu_max_pct": _max(cpu_values),
        "memory_avg_mb": _avg(memory_used_values),
        "memory_max_mb": _max(memory_used_values),
        "memory_max_pct": _max(memory_percent_values),
        "swap_max_mb": _max(swap_values),
        "load_1m_max": _max(load_values),
        "disk_free_min_gb": round(min(disk_free_values), 2)
        if disk_free_values
        else None,
        "container_cpu_max_pct": _max(container_cpu_values),
        "container_memory_max_mb": _max(container_memory_values),
    }
    return vm_info, vm_stats, round(wall_seconds, 2)


def render_job_markdown(summary: dict[str, Any]) -> str:
    """Render a compact markdown summary for GITHUB_STEP_SUMMARY."""
    vm_info = summary.get("vm_info", {})
    vm_stats = summary.get("vm_stats", {})
    lines = [
        f"### Metrics: `{summary['job_name']}`",
        "",
        f"- **Wall time:** {summary['wall_seconds']:.2f}s",
        (
            f"- **Runner:** {vm_info.get('cpu_count', '?')} vCPU "
            f"({vm_info.get('cpu_model', 'unknown')}), "
            f"{vm_info.get('total_memory_mb', '?')} MB RAM"
        ),
        (
            f"- **Host CPU (avg / max):** {vm_stats.get('cpu_avg_pct', 'n/a')}% / "
            f"{vm_stats.get('cpu_max_pct', 'n/a')}%"
        ),
        (
            f"- **Host Memory (avg / max):** {vm_stats.get('memory_avg_mb', 'n/a')} MB / "
            f"{vm_stats.get('memory_max_mb', 'n/a')} MB "
            f"({vm_stats.get('memory_max_pct', 'n/a')}%)"
        ),
    ]
    if vm_stats.get("container_memory_max_mb") is not None:
        lines.append(
            f"- **Container Peak:** {vm_stats.get('container_cpu_max_pct', 'n/a')}% CPU, "
            f"{vm_stats.get('container_memory_max_mb', 'n/a')} MB RAM"
        )

    test_groups = summary.get("test_groups", {})
    if test_groups:
        lines.extend(
            [
                "",
                "| Test Group | Tests | Failures | Skipped | Duration (s) |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for group_name, metrics in sorted(
            test_groups.items(),
            key=lambda item: item[1]["duration_seconds"],
            reverse=True,
        ):
            failures_total = metrics["failures"] + metrics["errors"]
            lines.append(
                f"| `{group_name}` | {metrics['tests']} | {failures_total} | "
                f"{metrics['skipped']} | {metrics['duration_seconds']:.2f} |"
            )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, build job metrics JSON, and optionally append summary."""
    parser = argparse.ArgumentParser(description="Summarize CI job metrics.")
    parser.add_argument("--job-name", required=True, help="Logical job name.")
    parser.add_argument("--samples", default="", help="Path to vm-samples.jsonl.")
    parser.add_argument(
        "--junit",
        nargs="*",
        default=[],
        help="JUnit XML file paths.",
    )
    parser.add_argument("--output", required=True, help="Output JSON path.")
    parser.add_argument(
        "--summary-file",
        default=os.environ.get("GITHUB_STEP_SUMMARY", ""),
        help="Optional markdown summary file (defaults to GITHUB_STEP_SUMMARY).",
    )
    arguments = parser.parse_args(argv)

    samples_path = Path(arguments.samples) if arguments.samples else None
    junit_paths = [Path(raw_path) for raw_path in arguments.junit]

    vm_info, vm_stats, wall_seconds = summarize_vm_samples(samples_path)
    test_groups, slowest_tests = parse_junit_files(junit_paths)

    summary = {
        "job_name": arguments.job_name,
        "timestamp": datetime.now(UTC).isoformat(),
        "wall_seconds": wall_seconds,
        "vm_info": vm_info,
        "vm_stats": vm_stats,
        "test_groups": test_groups,
        "slowest_tests": slowest_tests[:10],
    }

    output_path = Path(arguments.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if arguments.summary_file:
        summary_path = Path(arguments.summary_file)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(render_job_markdown(summary) + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
