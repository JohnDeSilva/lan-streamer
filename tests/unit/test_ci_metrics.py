"""Unit tests for CI runtime and VM metrics collection scripts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / ".github" / "scripts"


def _load_script_module(module_name: str) -> Any:
    """Load a Python module from .github/scripts by filename."""
    script_path = _SCRIPTS_DIR / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_sample_vm_metrics_wrap_writes_jsonl(tmp_path: Path) -> None:
    """Wrapping a quick command writes metadata and at least one sample."""
    sampler = _load_script_module("sample_vm_metrics")
    output_path = tmp_path / "vm-samples.jsonl"

    exit_code = sampler.main(
        [
            "wrap",
            "--output",
            str(output_path),
            "--interval",
            "0.1",
            "--",
            sys.executable,
            "-c",
            "print('ok')",
        ]
    )

    assert exit_code == 0
    records = [
        json.loads(line)
        for line in output_path.read_text(encoding="utf-8").splitlines()
    ]
    assert records[0]["type"] == "metadata"
    assert records[0]["cpu_count"] >= 1
    assert any(record["type"] == "sample" for record in records)


def test_parse_size_to_mb() -> None:
    """Docker memory strings convert to MB accurately."""
    sampler = _load_script_module("sample_vm_metrics")
    assert sampler._parse_size_to_mb("512MiB") == 512.0
    assert sampler._parse_size_to_mb("2GiB") == 2048.0
    assert sampler._parse_size_to_mb("invalid") is None


def test_summarize_job_metrics_groups_junit_and_samples(tmp_path: Path) -> None:
    """Job summarizer aggregates JUnit test groups and VM/container samples."""
    summarizer = _load_script_module("summarize_job_metrics")

    samples_path = tmp_path / "vm-samples.jsonl"
    samples_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "metadata",
                        "cpu_count": 4,
                        "cpu_model": "Test CPU",
                        "total_memory_mb": 16000.0,
                    }
                ),
                json.dumps(
                    {
                        "type": "sample",
                        "elapsed_seconds": 12.5,
                        "cpu_percent": 50.0,
                        "memory_used_mb": 4000.0,
                        "memory_percent": 25.0,
                        "swap_used_mb": 0.0,
                        "load_1m": 1.5,
                        "disk_free_gb": 40.0,
                        "containers": [
                            {
                                "name": "test-run",
                                "cpu_percent": 80.0,
                                "memory_used_mb": 1200.0,
                            }
                        ],
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    junit_path = tmp_path / "junit.xml"
    junit_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="3" failures="1" errors="0" skipped="1">
    <testcase classname="tests.unit.db.test_library" name="test_insert" time="0.250" />
    <testcase classname="tests.unit.db.test_library" name="test_query" time="0.750">
      <failure message="boom">traceback</failure>
    </testcase>
    <testcase classname="tests.unit.scanner.test_core" name="test_skip" time="0.010">
      <skipped message="skip" />
    </testcase>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )

    output_path = tmp_path / "job-summary.json"
    summary_md_path = tmp_path / "step-summary.md"
    exit_code = summarizer.main(
        [
            "--job-name",
            "test-desktop-ubuntu-shard-0",
            "--samples",
            str(samples_path),
            "--junit",
            str(junit_path),
            "--output",
            str(output_path),
            "--summary-file",
            str(summary_md_path),
        ]
    )

    assert exit_code == 0
    summary = json.loads(output_path.read_text(encoding="utf-8"))
    assert summary["wall_seconds"] == 12.5
    assert summary["vm_stats"]["cpu_max_pct"] == 50.0
    assert summary["vm_stats"]["container_memory_max_mb"] == 1200.0
    assert summary["test_groups"]["tests.unit.db"]["tests"] == 2
    assert summary["test_groups"]["tests.unit.db"]["failures"] == 1
    assert summary["test_groups"]["tests.unit.db"]["duration_seconds"] == 1.0
    assert summary["test_groups"]["tests.unit.scanner"]["skipped"] == 1
    assert summary["slowest_tests"][0]["name"] == "test_query"
    assert "tests.unit.db" in summary_md_path.read_text(encoding="utf-8")


def test_aggregate_metrics_merges_shards_and_computes_deltas(tmp_path: Path) -> None:
    """Aggregator merges shard summaries, compares baseline, and appends history."""
    aggregator = _load_script_module("aggregate_metrics")

    input_dir = tmp_path / "collected"
    (input_dir / "shard0").mkdir(parents=True)
    (input_dir / "shard1").mkdir(parents=True)

    (input_dir / "shard0" / "job-summary-desktop-0.json").write_text(
        json.dumps(
            {
                "job_name": "test-desktop-ubuntu-shard-0",
                "wall_seconds": 20.0,
                "vm_info": {"cpu_count": 4, "total_memory_mb": 16000.0},
                "vm_stats": {
                    "cpu_avg_pct": 60.0,
                    "cpu_max_pct": 90.0,
                    "memory_max_mb": 5000.0,
                },
                "test_groups": {
                    "tests.unit.db": {
                        "tests": 10,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                        "duration_seconds": 4.0,
                    }
                },
                "slowest_tests": [
                    {
                        "group": "tests.unit.db",
                        "name": "test_a",
                        "duration_seconds": 1.5,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (input_dir / "shard1" / "job-summary-desktop-1.json").write_text(
        json.dumps(
            {
                "job_name": "test-desktop-ubuntu-shard-1",
                "wall_seconds": 18.0,
                "vm_info": {"cpu_count": 4, "total_memory_mb": 16000.0},
                "vm_stats": {
                    "cpu_avg_pct": 55.0,
                    "cpu_max_pct": 85.0,
                    "memory_max_mb": 4800.0,
                },
                "test_groups": {
                    "tests.unit.db": {
                        "tests": 5,
                        "failures": 0,
                        "errors": 0,
                        "skipped": 0,
                        "duration_seconds": 2.0,
                    }
                },
                "slowest_tests": [
                    {
                        "group": "tests.unit.db",
                        "name": "test_b",
                        "duration_seconds": 2.5,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    history_path = tmp_path / "history.jsonl"
    history_path.write_text(
        json.dumps(
            {
                "commit_sha": "1111111",
                "branch": "main",
                "jobs": {
                    "test-desktop-ubuntu-shard-0": {
                        "wall_seconds": 10.0,
                        "vm_stats": {"memory_max_mb": 4000.0},
                    }
                },
                "test_groups": {"tests.unit.db": {"duration_seconds": 5.0}},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    summary_md_path = tmp_path / "summary.md"
    exit_code = aggregator.main(
        [
            "--input-dir",
            str(input_dir),
            "--history",
            str(history_path),
            "--commit-sha",
            "2222222",
            "--branch",
            "main",
            "--summary-file",
            str(summary_md_path),
        ]
    )

    assert exit_code == 0
    history_lines = history_path.read_text(encoding="utf-8").splitlines()
    assert len(history_lines) == 2
    latest = json.loads(history_lines[-1])
    assert latest["test_groups"]["tests.unit.db"]["tests"] == 15
    assert latest["test_groups"]["tests.unit.db"]["duration_seconds"] == 6.0
    assert latest["slowest_tests"][0]["name"] == "test_b"

    markdown = summary_md_path.read_text(encoding="utf-8")
    assert "+10.0s (+100.0%)" in markdown
    assert "+1.0s (+20.0%)" in markdown
