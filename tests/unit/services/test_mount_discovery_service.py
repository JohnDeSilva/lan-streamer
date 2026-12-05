"""Unit tests for automatic OS network mount discovery."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from lan_streamer.services.mount_discovery_service import (
    auto_detect_mount_for_remote_root,
    auto_detect_mount_mappings_for_items,
    extract_sample_relative_paths,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_extract_sample_relative_paths_for_tv_and_movies() -> None:
    tv_items: dict[str, Any] = {
        "Show A": {
            "seasons": {
                "Season 01": {
                    "episodes": [
                        {
                            "path": "/media/tv/Show A/Season 01/S01E01.mkv",
                            "versions": [
                                {"path": "/media/tv/Show A/Season 01/S01E01.mp4"}
                            ],
                        }
                    ]
                }
            }
        }
    }
    tv_samples = extract_sample_relative_paths("/media/tv", tv_items, library_type="tv")
    assert tv_samples == [
        "Show A/Season 01/S01E01.mkv",
        "Show A/Season 01/S01E01.mp4",
    ]

    movie_items: dict[str, Any] = {
        "Movie A": {
            "path": "/media/movies/Movie A (2024)/Movie A.mkv",
            "versions": [{"path": "/other/root/Movie A.mkv"}],
        }
    }
    movie_samples = extract_sample_relative_paths(
        "/media/movies", movie_items, library_type="movie"
    )
    assert movie_samples == ["Movie A (2024)/Movie A.mkv"]


def test_auto_detect_mount_for_remote_root_direct_and_nested(tmp_path: Path) -> None:
    volumes_dir = tmp_path / "Volumes"
    direct_mount = volumes_dir / "tv"
    nested_root = volumes_dir / "NAS"
    nested_tv = nested_root / "tv"
    (direct_mount / "Show A").mkdir(parents=True)
    (direct_mount / "Show A" / "S01E01.mkv").write_bytes(b"video")

    (nested_tv / "Show B").mkdir(parents=True)
    (nested_tv / "Show B" / "S01E01.mkv").write_bytes(b"video")

    detected_direct = auto_detect_mount_for_remote_root(
        "/media/tv",
        ["Show A/S01E01.mkv"],
        mount_candidates=[str(direct_mount), str(nested_root)],
    )
    assert detected_direct == str(direct_mount)

    detected_nested = auto_detect_mount_for_remote_root(
        "/media/tv",
        ["Show B/S01E01.mkv"],
        mount_candidates=[str(direct_mount), str(nested_root)],
    )
    assert detected_nested == str(nested_tv)


def test_auto_detect_mount_for_deeply_nested_smb_share(tmp_path: Path) -> None:
    storage_mount = tmp_path / "Volumes" / "storage"
    deep_tv = storage_mount / "current" / "video" / "tv"
    (deep_tv / "Breaking Bad" / "Season 01").mkdir(parents=True)
    (deep_tv / "Breaking Bad" / "Season 01" / "S01E01.mkv").write_bytes(b"video")

    detected = auto_detect_mount_for_remote_root(
        "/media/tv",
        ["Breaking Bad/Season 01/S01E01.mkv"],
        mount_candidates=[str(storage_mount)],
    )
    assert detected == str(deep_tv)


def test_auto_detect_mount_mappings_skips_valid_existing_mounts(
    tmp_path: Path,
) -> None:
    existing_valid = tmp_path / "existing_mount"
    existing_valid.mkdir()
    new_mount = tmp_path / "Volumes" / "NAS"
    target_movies = new_mount / "movies"
    (target_movies / "Inception").mkdir(parents=True)
    (target_movies / "Inception" / "Inception.mkv").write_bytes(b"video")

    items: dict[str, Any] = {
        "Inception": {"path": "/media/movies/Inception/Inception.mkv"}
    }
    detected = auto_detect_mount_mappings_for_items(
        remote_roots=["/media/tv", "/media/movies"],
        items_dictionary=items,
        library_type="movie",
        existing_mappings={
            "/media/tv": str(existing_valid),
            "/media/movies": str(tmp_path / "missing_mount"),
        },
        mount_candidates=[str(new_mount)],
    )
    assert detected == {"/media/movies": str(target_movies)}


def test_collect_subdirectories_and_discover_darwin_mounts(tmp_path: Path) -> None:
    from pathlib import Path as RealPath
    from unittest.mock import patch

    from lan_streamer.services.mount_discovery_service import (
        _collect_subdirectories,
        _discover_darwin_mounts,
    )

    volumes = tmp_path / "Volumes"
    volumes.mkdir()
    share_a = volumes / "NAS_A"
    share_a.mkdir()
    (volumes / ".hidden").mkdir()
    root_link = volumes / "Macintosh HD"
    root_link.symlink_to("/")

    collected: list[str] = []
    _collect_subdirectories(volumes, lambda path_val: collected.append(str(path_val)))
    assert str(share_a) in collected
    assert str(volumes / ".hidden") not in collected

    # Missing directory is a no-op
    _collect_subdirectories(
        tmp_path / "nonexistent", lambda path_val: collected.append(str(path_val))
    )

    darwin_found: list[str] = []
    real_path_cls = RealPath

    def _fake_path(arg: str | Path) -> Path:
        if str(arg) == "/Volumes":
            return volumes
        return real_path_cls(arg)

    with patch(
        "lan_streamer.services.mount_discovery_service.Path", side_effect=_fake_path
    ):
        _discover_darwin_mounts(lambda path_val: darwin_found.append(str(path_val)))

    assert str(share_a) in darwin_found
    assert str(root_link) not in darwin_found


def test_discover_linux_and_windows_mounts(tmp_path: Path) -> None:
    from pathlib import Path as RealPath
    from types import SimpleNamespace
    from unittest.mock import patch

    from lan_streamer.services.mount_discovery_service import (
        _discover_linux_mounts,
        _discover_windows_mounts,
    )

    proc_mounts = tmp_path / "proc_mounts"
    nas_share = tmp_path / "My\\040NAS"
    (tmp_path / "My NAS").mkdir()
    proc_mounts.write_text(
        f"//server/share {nas_share} cifs rw 0 0\n/dev/sda1 / ext4 rw 0 0\n",
        encoding="utf-8",
    )
    mnt_dir = tmp_path / "mnt"
    (mnt_dir / "media_share").mkdir(parents=True)

    real_path_cls = RealPath

    def _fake_path(arg: str | Path) -> Path:
        if str(arg) == "/proc/mounts":
            return proc_mounts
        if str(arg) == "/mnt":
            return mnt_dir
        if str(arg) in ("/media", "/media/testuser", "/run/media/testuser"):
            return tmp_path / "empty_missing"
        if str(arg).startswith("/run/user/"):
            return tmp_path / "empty_missing"
        return real_path_cls(arg)

    linux_found: list[str] = []
    with (
        patch(
            "lan_streamer.services.mount_discovery_service.Path", side_effect=_fake_path
        ),
        patch.dict("os.environ", {"USER": "testuser"}),
    ):
        _discover_linux_mounts(lambda path_val: linux_found.append(str(path_val)))

    assert str(tmp_path / "My NAS") in linux_found
    assert str(mnt_dir / "media_share") in linux_found

    fake_windll = SimpleNamespace(
        kernel32=SimpleNamespace(
            GetDriveTypeW=lambda drive: 4 if drive == "Z:\\" else 3
        )
    )
    win_found: list[str] = []
    with (
        patch.dict("sys.modules", {"ctypes": SimpleNamespace(windll=fake_windll)}),
        patch("os.path.isdir", return_value=False),
    ):
        _discover_windows_mounts(lambda path_val: win_found.append(str(path_val)))
    assert win_found == ["Z:\\"]
