#!/usr/bin/env python3
"""Aggregate CI job metrics, compare against history, and append trend records."""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_HISTORY_RECORDS = 500


def _format_delta(current: float | None, baseline: float | None, unit: str) -> str:
    """Format a signed delta string with percentage change."""
    if current is None or baseline is None:
        return "—"
    difference = current - baseline
    sign = "+" if difference > 0 else ""
    if baseline > 0:
        percent = (difference / baseline) * 100.0
        return f"{sign}{difference:.1f}{unit} ({sign}{percent:.1f}%)"
    return f"{sign}{difference:.1f}{unit}"


def load_history(history_path: Path) -> list[dict[str, Any]]:
    """Load existing JSONL metric history records."""
    if not history_path.exists():
        return []
    records: list[dict[str, Any]] = []
    for raw_line in history_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        try:
            records.append(json.loads(raw_line))
        except json.JSONDecodeError:
            continue
    return records


def select_baseline(
    history: list[dict[str, Any]],
    current_commit: str,
    branch_name: str,
) -> dict[str, Any] | None:
    """Pick the most recent prior run (preferring the same branch)."""
    candidates = [
        record for record in history if record.get("commit_sha") != current_commit
    ]
    if not candidates:
        return None
    same_branch = [
        record for record in candidates if record.get("branch") == branch_name
    ]
    return same_branch[-1] if same_branch else candidates[-1]


def merge_job_summaries(summary_paths: list[Path]) -> dict[str, Any]:
    """Merge per-job JSON summaries into a single run record."""
    jobs: dict[str, dict[str, Any]] = {}
    merged_groups: dict[str, dict[str, Any]] = {}
    all_slowest: list[dict[str, Any]] = []

    for summary_path in sorted(summary_paths):
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            continue

        job_name = summary.get("job_name", summary_path.stem)
        jobs[job_name] = {
            "wall_seconds": summary.get("wall_seconds", 0.0),
            "vm_info": summary.get("vm_info", {}),
            "vm_stats": summary.get("vm_stats", {}),
        }

        for group_name, group_metrics in summary.get("test_groups", {}).items():
            target = merged_groups.setdefault(
                group_name,
                {
                    "tests": 0,
                    "failures": 0,
                    "errors": 0,
                    "skipped": 0,
                    "duration_seconds": 0.0,
                },
            )
            target["tests"] += int(group_metrics.get("tests", 0))
            target["failures"] += int(group_metrics.get("failures", 0))
            target["errors"] += int(group_metrics.get("errors", 0))
            target["skipped"] += int(group_metrics.get("skipped", 0))
            target["duration_seconds"] = round(
                target["duration_seconds"]
                + float(group_metrics.get("duration_seconds", 0.0)),
                3,
            )

        for slow_test in summary.get("slowest_tests", []):
            all_slowest.append({**slow_test, "job": job_name})

    all_slowest.sort(key=lambda item: item.get("duration_seconds", 0.0), reverse=True)
    return {
        "jobs": jobs,
        "test_groups": merged_groups,
        "slowest_tests": all_slowest[:10],
    }


def render_report_markdown(
    run_record: dict[str, Any],
    baseline: dict[str, Any] | None,
) -> str:
    """Render the cross-job CI metrics and baseline delta report."""
    baseline_note = (
        f"comparing against `{baseline.get('commit_sha', '?')[:7]}` "
        f"(`{baseline.get('branch', '?')}`)"
        if baseline
        else "no prior baseline yet"
    )
    lines = [
        "## CI Runtime & VM Metrics",
        "",
        (
            f"Commit `{run_record['commit_sha'][:7]}` on `{run_record['branch']}` "
            f"({baseline_note})."
        ),
        "",
        "### Jobs & VM Resources",
        "",
        (
            "| Job | Wall Time | Delta | Host CPU (avg / max) | "
            "Host Peak RAM | RAM Delta | Container Peak RAM | Runner |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]

    baseline_jobs = (baseline or {}).get("jobs", {})
    for job_name, job_data in sorted(run_record["jobs"].items()):
        vm_info = job_data.get("vm_info", {})
        vm_stats = job_data.get("vm_stats", {})
        base_job = baseline_jobs.get(job_name, {})
        base_vm = base_job.get("vm_stats", {})

        wall_seconds = job_data.get("wall_seconds", 0.0)
        wall_delta = _format_delta(wall_seconds, base_job.get("wall_seconds"), "s")

        cpu_avg = vm_stats.get("cpu_avg_pct")
        cpu_max = vm_stats.get("cpu_max_pct")
        cpu_text = (
            f"{cpu_avg}% / {cpu_max}%"
            if cpu_avg is not None and cpu_max is not None
            else "n/a"
        )

        mem_max = vm_stats.get("memory_max_mb")
        mem_text = f"{mem_max} MB" if mem_max is not None else "n/a"
        mem_delta = _format_delta(mem_max, base_vm.get("memory_max_mb"), " MB")

        container_mem = vm_stats.get("container_memory_max_mb")
        container_text = f"{container_mem} MB" if container_mem is not None else "—"

        runner_text = f"{vm_info.get('cpu_count', '?')} vCPU / {vm_info.get('total_memory_mb', '?')} MB"
        lines.append(
            f"| `{job_name}` | {wall_seconds:.1f}s | {wall_delta} | {cpu_text} | "
            f"{mem_text} | {mem_delta} | {container_text} | {runner_text} |"
        )

    test_groups = run_record.get("test_groups", {})
    baseline_groups = (baseline or {}).get("test_groups", {})
    if test_groups:
        lines.extend(
            [
                "",
                "### Test Group Runtimes",
                "",
                "| Test Group | Tests | Failures | Skipped | Duration | Delta |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for group_name, metrics in sorted(
            test_groups.items(),
            key=lambda item: item[1]["duration_seconds"],
            reverse=True,
        ):
            failures_total = metrics["failures"] + metrics["errors"]
            duration_seconds = metrics["duration_seconds"]
            base_duration = baseline_groups.get(group_name, {}).get("duration_seconds")
            delta_text = _format_delta(duration_seconds, base_duration, "s")
            lines.append(
                f"| `{group_name}` | {metrics['tests']} | {failures_total} | "
                f"{metrics['skipped']} | {duration_seconds:.2f}s | {delta_text} |"
            )

    slowest_tests = run_record.get("slowest_tests", [])
    if slowest_tests:
        lines.extend(
            [
                "",
                "### Top 10 Slowest Tests",
                "",
                "| Test | Group | Job | Duration |",
                "| --- | --- | --- | ---: |",
            ]
        )
        for test_entry in slowest_tests:
            lines.append(
                f"| `{test_entry['name']}` | `{test_entry['group']}` | "
                f"`{test_entry['job']}` | {test_entry['duration_seconds']:.2f}s |"
            )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Aggregate job summaries, update history JSONL, and write step summary."""
    parser = argparse.ArgumentParser(description="Aggregate CI metrics.")
    parser.add_argument("--input-dir", required=True, help="Directory with job JSONs.")
    parser.add_argument("--history", required=True, help="History JSONL path.")
    parser.add_argument(
        "--commit-sha",
        default=os.environ.get("GITHUB_SHA", "local"),
        help="Commit SHA for this run.",
    )
    parser.add_argument(
        "--branch",
        default=os.environ.get("GITHUB_REF_NAME", "local"),
        help="Branch or ref name for this run.",
    )
    parser.add_argument(
        "--event-name",
        default=os.environ.get("GITHUB_EVENT_NAME", "local"),
        help="CI event name.",
    )
    parser.add_argument(
        "--run-id",
        default=os.environ.get("GITHUB_RUN_ID", "0"),
        help="CI run identifier.",
    )
    parser.add_argument(
        "--summary-file",
        default=os.environ.get("GITHUB_STEP_SUMMARY", ""),
        help="Markdown summary output path.",
    )
    arguments = parser.parse_args(argv)

    input_directory = Path(arguments.input_dir)
    summary_paths = list(input_directory.rglob("job-summary-*.json"))
    merged = merge_job_summaries(summary_paths)

    history_path = Path(arguments.history)
    history = load_history(history_path)
    baseline = select_baseline(history, arguments.commit_sha, arguments.branch)

    run_record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "commit_sha": arguments.commit_sha,
        "branch": arguments.branch,
        "event_name": arguments.event_name,
        "run_id": arguments.run_id,
        "jobs": merged["jobs"],
        "test_groups": merged["test_groups"],
        "slowest_tests": merged["slowest_tests"],
    }

    updated_history = [*history, run_record][-_MAX_HISTORY_RECORDS:]
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(
        "\n".join(json.dumps(record) for record in updated_history) + "\n",
        encoding="utf-8",
    )

    if arguments.summary_file:
        summary_path = Path(arguments.summary_file)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(render_report_markdown(run_record, baseline) + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
