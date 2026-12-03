import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMessageBox

from lan_streamer.ui_views.dialogs.update_dialog import UpdateDialog


@pytest.fixture
def dialog(qtbot) -> UpdateDialog:
    dlg = UpdateDialog(
        current_version="0.26.0",
        new_version="0.27.0",
        release_notes="## Enhancements\n- Added cool update feature",
        download_url="https://example.invalid/releases/download/v0.27.0/lan-streamer-ubuntu",
    )
    qtbot.addWidget(dlg)
    return dlg


def test_update_dialog_init(dialog) -> None:
    assert dialog.windowTitle() == "Update Available"
    assert "0.26.0" in dialog.version_label.text()
    assert "0.27.0" in dialog.version_label.text()
    assert not dialog.download_button.isHidden()
    assert not dialog.ignore_button.isHidden()
    assert dialog.progress_container.isHidden()


def test_update_dialog_start_download(dialog, qtbot) -> None:
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = False
    with patch(
        "lan_streamer.ui_views.dialogs.update_dialog.DownloadWorker",
        return_value=mock_worker,
    ) as mock_worker_class:
        dialog.start_download()

        mock_worker_class.assert_called_once_with(
            "https://example.invalid/releases/download/v0.27.0/lan-streamer-ubuntu",
            str(
                os.path.expanduser("~/.config/lan-streamer/updates/lan-streamer-ubuntu")
            ),
        )
        mock_worker.start.assert_called_once()
        assert dialog.download_button.isHidden()
        assert dialog.ignore_button.isHidden()
        assert not dialog.progress_container.isHidden()


def test_update_dialog_progress(dialog) -> None:
    # Trigger progress update
    dialog.on_progress(1048576, 2097152)  # 1MB of 2MB
    assert dialog.progress_bar.value() == 50
    assert "1.0 MB / 2.0 MB (50%)" in dialog.progress_label.text()

    # Indeterminate progress
    dialog.on_progress(0, 0)
    assert dialog.progress_bar.minimum() == 0
    assert dialog.progress_bar.maximum() == 0


def test_update_dialog_finished_success(dialog, qtbot) -> None:
    with (
        patch.object(dialog, "_launch_detached_clean_env") as mock_launch,
        patch("os.chmod") as mock_chmod,
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.QApplication.quit"
        ) as mock_quit,
    ):
        dialog.on_finished(True, "/path/to/downloaded/update")
        if sys.platform != "win32":
            from pathlib import Path

            mock_chmod.assert_called_once_with(
                Path("/path/to/downloaded/update"), 0o755
            )  # chmod called on path
        if sys.platform == "darwin":
            mock_launch.assert_called_once_with("open", ["/path/to/downloaded/update"])
        else:
            mock_launch.assert_called_once_with("/path/to/downloaded/update")
        mock_quit.assert_called_once()


def test_update_dialog_finished_error(dialog, qtbot) -> None:
    with patch(
        "lan_streamer.ui_views.dialogs.update_dialog.QMessageBox.critical"
    ) as mock_msg:
        dialog.ignore_button.setVisible(False)
        dialog.download_button.setVisible(False)
        dialog.progress_container.setVisible(True)

        dialog.on_finished(False, "Connection reset by peer")

        mock_msg.assert_called_once()
        assert not dialog.ignore_button.isHidden()
        assert not dialog.download_button.isHidden()
        assert dialog.progress_container.isHidden()


def test_update_dialog_close_event_not_downloading(dialog) -> None:
    # Closing when not downloading should accept directly
    mock_event = MagicMock()
    dialog.closeEvent(mock_event)
    mock_event.accept.assert_called_once()


def test_update_dialog_close_event_downloading_cancel(dialog) -> None:
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = True
    dialog.worker = mock_worker

    mock_event = MagicMock()
    with patch(
        "lan_streamer.ui_views.dialogs.update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        dialog.closeEvent(mock_event)
        mock_worker.cancel.assert_called_once()
        mock_worker.wait.assert_called_once()
        mock_event.accept.assert_called_once()
        dialog.worker = None


def test_update_dialog_close_event_downloading_ignore(dialog) -> None:
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = True
    dialog.worker = mock_worker

    mock_event = MagicMock()
    with patch(
        "lan_streamer.ui_views.dialogs.update_dialog.QMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    ):
        dialog.closeEvent(mock_event)
        mock_worker.cancel.assert_not_called()
        mock_event.ignore.assert_called_once()
        dialog.worker = None


def test_update_dialog_start_download_linux_frozen(dialog, qtbot) -> None:
    mock_download_worker = MagicMock()
    mock_download_worker.isRunning.return_value = False

    with (
        patch("sys.platform", "linux"),
        patch("sys.frozen", True, create=True),
        patch("sys.executable", "/usr/bin/lan-streamer"),
        patch("os.access", return_value=True),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.DownloadWorker",
            return_value=mock_download_worker,
        ) as mock_download_worker_class,
    ):
        dialog.start_download()

        mock_download_worker_class.assert_called_once_with(
            "https://example.invalid/releases/download/v0.27.0/lan-streamer-ubuntu",
            "/usr/bin/lan-streamer.tmp",
        )
        assert dialog.use_in_place is True
        mock_download_worker.start.assert_called_once()


def test_update_dialog_start_download_linux_frozen_not_writable(dialog, qtbot) -> None:
    mock_download_worker = MagicMock()
    mock_download_worker.isRunning.return_value = False

    with (
        patch("sys.platform", "linux"),
        patch("sys.frozen", True, create=True),
        patch("sys.executable", "/usr/bin/lan-streamer"),
        patch("os.access", return_value=False),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.DownloadWorker",
            return_value=mock_download_worker,
        ) as mock_download_worker_class,
    ):
        dialog.start_download()

        # Should fall back to home updates directory
        expected_fallback_path = os.path.expanduser(
            "~/.config/lan-streamer/updates/lan-streamer-ubuntu"
        )
        mock_download_worker_class.assert_called_once_with(
            "https://example.invalid/releases/download/v0.27.0/lan-streamer-ubuntu",
            expected_fallback_path,
        )
        assert dialog.use_in_place is False


def test_update_dialog_finished_success_in_place(dialog, qtbot) -> None:
    dialog.use_in_place = True
    mock_install_worker = MagicMock()

    with (
        patch("sys.executable", "/usr/bin/lan-streamer"),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.InstallWorker",
            return_value=mock_install_worker,
        ) as mock_install_worker_class,
    ):
        dialog.on_finished(True, "/usr/bin/lan-streamer.tmp")

        mock_install_worker_class.assert_called_once_with(
            "/usr/bin/lan-streamer.tmp", "/usr/bin/lan-streamer"
        )
        mock_install_worker.start.assert_called_once()
        assert dialog.progress_label.text() == "Installing update in-place..."


def test_update_dialog_install_finished_success(dialog, qtbot) -> None:
    with (
        patch("sys.executable", "/usr/bin/lan-streamer"),
        patch.object(dialog, "_launch_detached_clean_env") as mock_launch,
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.QApplication.quit"
        ) as mock_quit,
    ):
        dialog.on_install_finished(True, "")
        mock_launch.assert_called_once_with("/usr/bin/lan-streamer")
        mock_quit.assert_called_once()


def test_update_dialog_install_finished_failure(dialog, qtbot) -> None:
    with patch(
        "lan_streamer.ui_views.dialogs.update_dialog.QMessageBox.critical"
    ) as mock_message_box:
        dialog.ignore_button.setVisible(False)
        dialog.download_button.setVisible(False)
        dialog.progress_container.setVisible(True)

        dialog.on_install_finished(False, "Permission Denied")

        mock_message_box.assert_called_once()
        assert not dialog.ignore_button.isHidden()
        assert not dialog.download_button.isHidden()
        assert dialog.progress_container.isHidden()


def test_launch_detached_clean_env(dialog) -> None:
    with (
        patch("subprocess.Popen") as mock_popen,
        patch(
            "os.environ",
            {
                "MEIPASS": "old_pass",
                "_PYI_ARCHIVE_FILE": "old_archive",
                "PYI_LOG_LEVEL": "DEBUG",
                "LD_LIBRARY_PATH_ORIG": "orig_path",
                "PATH": "some_path",
            },
        ),
    ):
        dialog._launch_detached_clean_env("/bin/test-app", ["--arg"])
        mock_popen.assert_called_once()
        called_args, called_kwargs = mock_popen.call_args
        assert called_args[0] == ["/bin/test-app", "--arg"]
        env = called_kwargs["env"]
        assert "MEIPASS" not in env
        assert "_PYI_ARCHIVE_FILE" not in env
        assert "PYI_LOG_LEVEL" not in env
        assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
        assert env["LD_LIBRARY_PATH"] == "orig_path"


def test_update_dialog_finished_macos_app_bundle_replaces_in_place(
    dialog, tmp_path
) -> None:
    downloaded_dmg = tmp_path / "lan-streamer-macos.dmg"
    downloaded_dmg.write_text("dmg", encoding="utf-8")
    target_bundle = tmp_path / "Applications" / "Lan Streamer.app"
    expected_script = tmp_path / "apply_macos_update.sh"

    with (
        patch("sys.platform", "darwin"),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.get_macos_app_bundle_path",
            return_value=target_bundle,
        ),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.create_macos_update_script",
            return_value=expected_script,
        ) as mock_create_script,
        patch.object(dialog, "_launch_detached_clean_env") as mock_launch,
        patch.object(dialog, "_quit_application_for_update") as mock_quit_for_update,
    ):
        dialog.on_finished(True, str(downloaded_dmg))

        mock_create_script.assert_called_once()
        mock_launch.assert_called_once_with("/bin/bash", [str(expected_script)])
        mock_quit_for_update.assert_called_once()
        assert dialog.progress_label.text() == "Installing update and restarting..."


def test_update_dialog_finished_macos_non_bundle_opens_dmg(dialog, tmp_path) -> None:
    downloaded_dmg = tmp_path / "lan-streamer-macos.dmg"
    downloaded_dmg.write_text("dmg", encoding="utf-8")

    with (
        patch("sys.platform", "darwin"),
        patch(
            "lan_streamer.ui_views.dialogs.update_dialog.get_macos_app_bundle_path",
            return_value=None,
        ),
        patch.object(dialog, "_launch_detached_clean_env") as mock_launch,
        patch.object(dialog, "_quit_application_for_update") as mock_quit_for_update,
    ):
        dialog.on_finished(True, str(downloaded_dmg))

        mock_launch.assert_called_once_with("open", [str(downloaded_dmg)])
        mock_quit_for_update.assert_called_once()
