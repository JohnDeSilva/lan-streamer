"""Unit tests for AgentProbeWorker and AutoDetectMountsWorker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from lan_streamer.services.scan_agent_client import ScanAgentConnectionError
from lan_streamer.ui_views.dialogs.agent_probe_worker import (
    AgentProbeWorker,
    AutoDetectMountsWorker,
    auto_detect_agent_mounts,
    probe_scan_agent,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_probe_scan_agent_success_and_error() -> None:
    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.check_agent_health",
            return_value={"status": "ok", "version": "1.0.0"},
        ),
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_agent_libraries",
            return_value=[{"name": "TV", "media_type": "tv", "root_path": "/tv"}],
        ),
    ):
        result = probe_scan_agent("http://example.invalid:8080")
    assert result["health"] == {"status": "ok", "version": "1.0.0"}
    assert "TV" in result["libraries"]

    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.check_agent_health",
            side_effect=ScanAgentConnectionError("unreachable"),
        ),
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_agent_libraries",
            side_effect=ScanAgentConnectionError("unreachable"),
        ),
    ):
        failed = probe_scan_agent("http://example.invalid:8080")
    assert failed == {"health": None, "libraries": {}}


def test_auto_detect_agent_mounts_skips_mapped_and_handles_errors(
    tmp_path: Path,
) -> None:
    mapped_dir = tmp_path / "mapped"
    mapped_dir.mkdir()

    libraries: list[dict[str, Any]] = [
        {"id": "tv", "name": "TV", "media_type": "tv", "root_paths": ["/remote/tv"]},
        {
            "id": "movies",
            "name": "Movies",
            "media_type": "movie",
            "root_path": "/remote/movies",
        },
    ]

    with (
        patch(
            "lan_streamer.services.scan_agent_client.scan_agent_client.fetch_source_items",
            side_effect=[
                ScanAgentConnectionError("timeout"),
                {"Inception": {"path": "/remote/movies/Inception/Inception.mkv"}},
            ],
        ),
        patch(
            "lan_streamer.services.mount_discovery_service.auto_detect_mount_mappings_for_items",
            return_value={"/remote/movies": "/Volumes/Movies"},
        ) as mock_detect,
    ):
        detected = auto_detect_agent_mounts(
            "http://example.invalid:8080",
            libraries,
            existing_mappings={"/remote/already": str(mapped_dir)},
        )

    assert detected == {"/remote/movies": "/Volumes/Movies"}
    mock_detect.assert_called_once()


def test_agent_probe_and_mount_workers_emit_signals() -> None:
    probe_worker = AgentProbeWorker("http://example.invalid:8080")
    probed: list[tuple[str, dict[str, Any]]] = []
    probe_worker.probe_finished.connect(lambda url, res: probed.append((url, res)))
    with patch(
        "lan_streamer.ui_views.dialogs.agent_probe_worker.probe_scan_agent",
        return_value={"health": {"status": "ok"}, "libraries": {}},
    ):
        probe_worker.run()
    assert probed == [
        ("http://example.invalid:8080", {"health": {"status": "ok"}, "libraries": {}})
    ]

    mount_worker = AutoDetectMountsWorker(
        "http://example.invalid:8080",
        [{"id": "tv", "root_path": "/remote/tv"}],
    )
    detected: list[tuple[str, dict[str, str]]] = []
    mount_worker.mounts_detected.connect(
        lambda url, mounts: detected.append((url, mounts))
    )
    with patch(
        "lan_streamer.ui_views.dialogs.agent_probe_worker.auto_detect_agent_mounts",
        return_value={"/remote/tv": "/Volumes/TV"},
    ):
        mount_worker.run()
    assert detected == [("http://example.invalid:8080", {"/remote/tv": "/Volumes/TV"})]
