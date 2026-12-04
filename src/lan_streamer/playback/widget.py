import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, ClassVar

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from lan_streamer import db
from lan_streamer.playback.proxy import CacheWorker, vlc
from lan_streamer.playback.wakelock import WakeLock
from lan_streamer.system.async_task_manager import AsyncTaskManager
from lan_streamer.system.async_utils import run_in_executor
from lan_streamer.system.config import config

logger = logging.getLogger("lan_streamer.player_widget")

#: VLC ``sub-margin`` value used to force subtitles to the top of the video.
#: ``sub-margin`` is measured in video pixels; a value larger than any sane
#: video height clamps the subpicture to the top edge.
SUBTITLE_TOP_MARGIN = 10000


class RotatedButton(QPushButton):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._rotation: int = 0

    def setRotation(self, rot: int) -> None:
        if self._rotation != rot:
            self._rotation = rot
            self.update()

    def paintEvent(self, event: Any) -> None:
        if self._rotation == 0:
            super().paintEvent(event)
            return

        # Draw background/borders by temporarily clearing text/icon
        orig_text = self.text()
        orig_icon = self.icon()
        self.setText("")
        self.setIcon(QIcon())
        try:
            super().paintEvent(event)
        finally:
            self.setText(orig_text)
            self.setIcon(orig_icon)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = self.rect()
        painter.translate(rect.center())
        painter.rotate(self._rotation)

        logical_rect = QRect(
            -rect.height() // 2, -rect.width() // 2, rect.height(), rect.width()
        )

        if orig_text:
            # Color detection based on state & name
            obj_name = self.objectName()
            if self.isDown():
                color_str = "#0284c7"
            elif self.underMouse():
                color_str = "#38bdf8"
            elif obj_name in ("volumeMinusBtn", "volumePlusBtn"):
                color_str = "#94a3b8"
            else:
                color_str = "#f8fafc"

            painter.setFont(self.font())
            painter.setPen(QColor(color_str))
            painter.drawText(logical_rect, Qt.AlignmentFlag.AlignCenter, orig_text)


class RotatedLabel(QLabel):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._rotation: int = 0

    def setRotation(self, rot: int) -> None:
        if self._rotation != rot:
            self._rotation = rot
            self.update()

    def paintEvent(self, event: Any) -> None:
        if self._rotation == 0:
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = self.rect()
        painter.translate(rect.center())
        painter.rotate(self._rotation)

        logical_rect = QRect(
            -rect.height() // 2, -rect.width() // 2, rect.height(), rect.width()
        )

        painter.setFont(self.font())
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(logical_rect, self.alignment(), self.text())


class VerticalMediaButton(QWidget):
    """Custom widget wrapper containing a QPushButton and QLabel."""

    button: RotatedButton
    label: RotatedLabel

    def setRotation(self, rot: int) -> None:
        if hasattr(self, "button") and isinstance(self.button, RotatedButton):
            self.button.setRotation(rot)
        if hasattr(self, "label") and isinstance(self.label, RotatedLabel):
            self.label.setRotation(rot)
            if rot in (90, -90, 270):
                self.label.hide()
            else:
                self.label.show()

        layout = self.layout()
        if isinstance(layout, QBoxLayout):
            if rot == -90:  # Left position (clockwise rotation)
                layout.setDirection(QBoxLayout.Direction.LeftToRight)
            elif rot == 90:  # Right position (counter-clockwise rotation)
                layout.setDirection(QBoxLayout.Direction.RightToLeft)
            else:  # Top/Bottom position (unrotated)
                layout.setDirection(QBoxLayout.Direction.TopToBottom)


class FullscreenControlsView(QGraphicsView):
    """Custom QGraphicsView to automatically keep the rotated control bar scaled."""

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setStyleSheet("background: transparent; border: none;")
        self.viewport().setAutoFillBackground(False)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setSceneRect(0, 0, 1150, 120)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class VideoPlayerWidget(QWidget):
    """Embedded VLC media player widget with caching and advanced controls."""

    back_requested = Signal()
    watched_marked = Signal(str)  # path
    playback_position_updated = Signal(str, int)  # (path, position_seconds)
    fullscreen_changed = Signal(bool)
    _vlc_error_signal = Signal()
    _vlc_video_output_changed_signal = Signal(int)

    ASPECT_MODES: ClassVar[list[tuple[str, str]]] = [
        ("fit", "Fit (Original / Letterbox)"),
        ("fill", "Fill Screen (Crop / Zoom)"),
        ("stretch", "Stretch to Fit"),
        ("16:9", "16:9 (Widescreen)"),
        ("21:9", "21:9 (Ultrawide)"),
        ("4:3", "4:3 (Standard)"),
        ("16:10", "16:10"),
        ("2.35:1", "2.35:1 (Cinemascope)"),
        ("2.39:1", "2.39:1"),
    ]

    ZOOM_SCALES: ClassVar[list[tuple[float, str]]] = [
        (1.0, "100% (1.0x)"),
        (1.1, "110% (1.1x)"),
        (1.25, "125% (1.25x)"),
        (1.5, "150% (1.5x)"),
        (2.0, "200% (2.0x)"),
    ]

    VLC_SWSCALE_MODE_MAP: ClassVar[dict[str, int]] = {
        "fast_bilinear": 0,
        "bilinear": 1,
        "lanczos": 2,
    }

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.instance: Any = None
        self.mediaplayer: Any = None
        self._active_vlc_args: list[str] = []
        self._is_stopping: bool = False
        self._had_active_video_output: bool = False
        self._current_video_output_count: int = 0
        self._video_output_loss_timer = QTimer(self)
        self._video_output_loss_timer.setInterval(1500)
        self._video_output_loss_timer.setSingleShot(True)
        self._video_output_loss_timer.timeout.connect(
            self._on_video_output_loss_timeout
        )
        self._vlc_error_signal.connect(self._on_vlc_encountered_error)
        self._vlc_video_output_changed_signal.connect(self._on_vlc_video_output_changed)
        self._initialize_vlc()
        self.async_task_manager = AsyncTaskManager(parent=self)
        self.current_media_path: str | None = None
        self.cached_file_path: str | None = None
        self.pending_resume_position: int = 0
        self.is_watched_marked = False
        self._is_playback_finished = False
        self._last_checkpoint_seconds: int = 0
        self.is_muted = False
        self.previous_volume = 80
        self.wakelock = WakeLock()
        self.next_episode_popup_shown: bool = False
        self.next_episode_info: dict[str, Any] | None = None
        self.controller: Any | None = None
        self.is_transitioning_to_next: bool = False
        self.current_aspect_mode: str = (
            getattr(config, "default_video_aspect_mode", "fit") or "fit"
        )
        self.last_selected_subtitle_track_identifier: int | None = None
        self._subtitle_user_override: bool = False
        self._subtitles_user_enabled: bool = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Timer for auto-hiding fullscreen controls
        self.hide_controls_timer = QTimer(self)
        self.hide_controls_timer.setInterval(3000)  # 3 seconds
        self.hide_controls_timer.setSingleShot(True)
        self.hide_controls_timer.timeout.connect(self._hide_fullscreen_controls)

        self._setup_ui()

        # Timer for updating UI (seek bar, time labels, watched threshold)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.update_ui)

    def _build_vlc_args(self) -> list[str]:
        """Build the VLC instance argument list based on the current config."""
        args = [
            "--quiet",
            "--no-video-title-show",
            "--no-xlib",
            "--disable-screensaver",
        ]

        deinterlace_mode = getattr(config, "vlc_deinterlace_mode", "off")
        if deinterlace_mode == "on":
            args.extend(
                [
                    "--video-filter=deinterlace",
                    "--deinterlace=1",
                    "--deinterlace-mode=yadif",
                ]
            )
        elif deinterlace_mode == "auto":
            args.extend(
                [
                    "--video-filter=deinterlace",
                    "--deinterlace=-1",
                    "--deinterlace-mode=yadif",
                ]
            )
        else:
            args.append("--deinterlace=0")

        swscale_mode_key = getattr(config, "vlc_swscale_mode", "fast_bilinear")
        swscale_mode_value = self.VLC_SWSCALE_MODE_MAP.get(swscale_mode_key, 0)
        skip_loop_filter = int(getattr(config, "vlc_skip_loop_filter", 0))

        args.extend(
            [
                # Caching to ensure smooth delivery
                f"--file-caching={config.vlc_buffer_ms}",
                f"--network-caching={config.vlc_buffer_ms}",
                f"--live-caching={config.vlc_buffer_ms}",
                # Software scaling and decoding quality
                f"--swscale-mode={swscale_mode_value}",
                f"--avcodec-skiploopfilter={skip_loop_filter}",
                # Enable multi-threaded decoding
                "--avcodec-threads=0",  # Auto-detect cores
            ]
        )

        if config.enable_hw_accel:
            # 'auto' or 'any' lets VLC choose the best hardware decoder
            args.append("--avcodec-hw=auto")
        else:
            args.append("--avcodec-hw=none")

        # Add any user-defined extra arguments
        if config.vlc_extra_args:
            args.extend(config.vlc_extra_args)

        if sys.platform == "linux":
            args.append("--aout=pulse")

        # Subtitle vertical placement is an instance-level VLC option, so it is
        # baked into the argument list and applied whenever the instance is
        # (re)created.
        subtitle_position = getattr(config, "subtitle_position", "Bottom")
        if subtitle_position == "Top":
            args.append(f"--sub-margin={SUBTITLE_TOP_MARGIN}")

        return args

    def _initialize_vlc(self) -> None:
        """Create the VLC instance and media player using the current config."""
        if not vlc:
            self.instance = None
            self.mediaplayer = None
            self._active_vlc_args = []
            return

        args = self._build_vlc_args()
        self._active_vlc_args = list(args)
        logger.info(f"Initializing VLC Instance with args: {args}")
        self.instance = vlc.Instance(args)

        # Fallback for environments missing swscale plugin (e.g. PyInstaller executables)
        swscale_args = [arg for arg in args if arg.startswith("--swscale-mode=")]
        if self.instance is None and swscale_args:
            logger.warning(
                f"VLC initialization failed. Retrying without {swscale_args[0]}"
            )
            for swscale_arg in swscale_args:
                args.remove(swscale_arg)
            self._active_vlc_args = list(args)
            self.instance = vlc.Instance(args)

        if self.instance is not None:
            self.mediaplayer = self.instance.media_player_new()
            self._attach_vlc_events()
        else:
            self.mediaplayer = None
            logger.error("VLC Instance could not be initialized even after fallback.")

    def _attach_vlc_events(self) -> None:
        """Attach libvlc error and video-output callbacks to the active media player."""
        if not self.mediaplayer or not vlc:
            return
        try:
            event_manager = self.mediaplayer.event_manager()
        except Exception:
            logger.exception("Failed to acquire VLC event manager")
            return

        event_type = getattr(vlc, "EventType", None)
        if not event_manager or event_type is None:
            return

        encountered_error_event = getattr(
            event_type, "MediaPlayerEncounteredError", None
        )
        if encountered_error_event is not None:
            event_manager.event_attach(
                encountered_error_event, self._on_vlc_error_callback
            )

        video_output_event = getattr(event_type, "MediaPlayerVout", None)
        if video_output_event is not None:
            event_manager.event_attach(
                video_output_event, self._on_vlc_video_output_callback
            )

    def _on_vlc_error_callback(self, _event: Any) -> None:
        """libvlc thread callback for MediaPlayerEncounteredError."""
        self._vlc_error_signal.emit()

    def _on_vlc_video_output_callback(self, event: Any) -> None:
        """libvlc thread callback for MediaPlayerVout."""
        event_union = getattr(event, "u", None)
        raw_count = getattr(event_union, "new_count", 0)
        try:
            video_output_count = int(raw_count)
        except TypeError, ValueError:
            video_output_count = 0
        self._vlc_video_output_changed_signal.emit(video_output_count)

    @Slot()
    def _on_vlc_encountered_error(self) -> None:
        """Handle libvlc playback errors on the Qt UI thread."""
        if self._is_stopping or self._is_playback_finished:
            return
        logger.error(
            "VLC reported playback error (MediaPlayerEncounteredError) for %s; stopping playback",
            self.current_media_path,
        )
        self.stop()
        self.back_requested.emit()

    @Slot(int)
    def _on_vlc_video_output_changed(self, video_output_count: int) -> None:
        """Track active VLC video outputs and detect unexpected mid-playback loss."""
        self._current_video_output_count = video_output_count
        if video_output_count > 0:
            self._had_active_video_output = True
            self._video_output_loss_timer.stop()
            logger.info("VLC video output active (count=%d)", video_output_count)
            return

        if (
            self._had_active_video_output
            and not self._is_stopping
            and not self._is_playback_finished
            and not self.is_transitioning_to_next
            and self.current_media_path
        ):
            logger.warning(
                "VLC video output dropped to 0 during playback of %s; scheduling check",
                self.current_media_path,
            )
            self._video_output_loss_timer.start()

    @Slot()
    def _on_video_output_loss_timeout(self) -> None:
        """Stop playback cleanly if the video output remains missing after a brief grace period."""
        if (
            self._is_stopping
            or self._is_playback_finished
            or self.is_transitioning_to_next
            or not self.current_media_path
            or not self.mediaplayer
        ):
            return
        if self._current_video_output_count > 0:
            return
        has_vout = getattr(self.mediaplayer, "has_vout", None)
        if callable(has_vout):
            try:
                if int(has_vout()) > 0:
                    return
            except RuntimeError, TypeError, ValueError:
                logger.debug("Failed to query VLC video output count", exc_info=True)
        logger.error(
            "VLC video output remained lost for %s; stopping playback to prevent audio-only hang",
            self.current_media_path,
        )
        self.stop()
        self.back_requested.emit()

    def set_subtitle_position(self, position: str) -> None:
        """Change subtitle placement and apply it to the current playback.

        Subtitles are positioned with an instance-level VLC option, so the
        change requires recreating the VLC instance.  The current media is
        restarted from its current position afterwards.
        """
        if position not in ("Bottom", "Top"):
            logger.warning(f"Ignoring invalid subtitle position: {position}")
            return
        if getattr(config, "subtitle_position", "Bottom") == position:
            return

        logger.info(f"Changing subtitle position to: {position}")
        config.subtitle_position = position
        config.save_to_db()
        self._reinitialize_vlc_for_playback()

    def set_video_aspect_mode(self, mode: str, show_osd: bool = True) -> None:
        """Set the video aspect ratio / zoom mode."""
        self.current_aspect_mode = mode
        self._apply_current_aspect_geometry()

        if show_osd:
            display_name = mode
            for mode_key, label in self.ASPECT_MODES:
                if mode_key == mode:
                    display_name = label
                    break
            self._show_osd(f"Aspect: {display_name}")

    def set_video_zoom_scale(self, scale: float, show_osd: bool = True) -> None:
        """Set manual video zoom scale multiplier."""
        self.current_aspect_mode = f"zoom:{scale}"
        self._apply_current_aspect_geometry()

        if show_osd:
            self._show_osd(f"Zoom: {int(scale * 100)}%")

    def cycle_video_aspect_mode(self) -> None:
        """Cycle through the common aspect ratio and zoom modes."""
        cycle_modes = ["fit", "fill", "stretch", "16:9", "21:9", "4:3"]
        try:
            current_index = cycle_modes.index(self.current_aspect_mode)
            next_index = (current_index + 1) % len(cycle_modes)
        except ValueError:
            next_index = 0
        self.set_video_aspect_mode(cycle_modes[next_index], show_osd=True)

    def _apply_current_aspect_geometry(self) -> None:
        """Apply the aspect ratio, crop geometry, or scale to the underlying mediaplayer."""
        if not self.mediaplayer:
            return

        frame_width = max(1, self.video_frame.width())
        frame_height = max(1, self.video_frame.height())

        mode = self.current_aspect_mode
        if mode == "fit":
            self.mediaplayer.video_set_aspect_ratio(None)
            self.mediaplayer.video_set_crop_geometry(None)
            self.mediaplayer.video_set_scale(0.0)
        elif mode == "fill":
            self.mediaplayer.video_set_aspect_ratio(None)
            self.mediaplayer.video_set_crop_geometry(f"{frame_width}:{frame_height}")
            self.mediaplayer.video_set_scale(0.0)
        elif mode == "stretch":
            self.mediaplayer.video_set_crop_geometry(None)
            self.mediaplayer.video_set_aspect_ratio(f"{frame_width}:{frame_height}")
            self.mediaplayer.video_set_scale(0.0)
        elif mode.startswith("zoom:"):
            try:
                scale_factor = float(mode.split(":", 1)[1])
            except ValueError:
                scale_factor = 1.0
            self.mediaplayer.video_set_aspect_ratio(None)
            self.mediaplayer.video_set_crop_geometry(None)
            self.mediaplayer.video_set_scale(scale_factor)
        else:  # Fixed aspect ratios like "16:9", "21:9", "4:3", "16:10", "2.35:1", "2.39:1"
            self.mediaplayer.video_set_crop_geometry(None)
            self.mediaplayer.video_set_aspect_ratio(mode)
            self.mediaplayer.video_set_scale(0.0)

    def _reinitialize_vlc_for_playback(self) -> None:
        """Recreate the VLC instance and resume the current media if playing."""
        resume_position = 0
        current_path = self.current_media_path
        if self.mediaplayer and current_path:
            current_time = self.mediaplayer.get_time() // 1000
            if current_time > 5:
                resume_position = current_time

        # Suppress fullscreen exit while restarting the media, mirroring the
        # behaviour of play_next_episode.
        was_transitioning = self.is_transitioning_to_next
        self.is_transitioning_to_next = True
        try:
            self.stop()
        finally:
            self.is_transitioning_to_next = was_transitioning

        self._initialize_vlc()
        if current_path and self.instance and self.mediaplayer:
            self.pending_resume_position = resume_position
            self._load_and_play(current_path)
        else:
            self._update_subtitles_audio_pane_text()

    def _apply_fullscreen_styles(self) -> None:
        """Applies styling to fullscreen overlay based on config."""

    def _create_vertical_media_button(
        self, icon: str, label_text: str, slot: Any, font_size: int = 20
    ) -> VerticalMediaButton:
        container = VerticalMediaButton()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btn = RotatedButton(icon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(slot)
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                color: #f8fafc;
                border: none;
                font-size: {font_size}px;
                min-width: 40px;
                min-height: 40px;
            }}
            QPushButton:hover {{
                color: #38bdf8;
            }}
            QPushButton:pressed {{
                color: #0284c7;
            }}
        """)

        lbl = RotatedLabel(label_text)
        lbl.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        lbl.setStyleSheet("color: #94a3b8; background: transparent;")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(btn)
        layout.addWidget(lbl)
        container.button = btn
        container.label = lbl
        return container

    def _create_volume_layout(self, is_fullscreen: bool = False) -> QVBoxLayout:
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        vol_icon = RotatedButton("🔊")
        vol_icon.setObjectName("volumeIcon")
        vol_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        vol_icon.setFixedSize(20, 40)
        vol_icon.setStyleSheet("""
            QPushButton#volumeIcon {
                background: transparent;
                background-color: transparent;
                color: #f8fafc;
                border: none;
                border-radius: 0px;
                font-size: 14px;
                min-height: 40px;
                max-height: 40px;
                padding: 0px;
                margin: 0px;
            }
        """)
        vol_icon.clicked.connect(self.toggle_mute)

        minus_btn = RotatedButton("\u2212")
        minus_btn.setObjectName("volumeMinusBtn")
        minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        minus_btn.setFixedSize(12, 12)
        minus_btn.setStyleSheet("""
            QPushButton#volumeMinusBtn {
                background: transparent;
                background-color: transparent;
                color: #94a3b8;
                border: none;
                border-radius: 0px;
                font-size: 12px;
                font-weight: bold;
                min-width: 12px;
                max-width: 12px;
                min-height: 12px;
                max-height: 12px;
                padding: 0px;
                margin: 0px;
            }
            QPushButton#volumeMinusBtn:hover {
                color: #38bdf8;
            }
            QPushButton#volumeMinusBtn:pressed {
                color: #0284c7;
            }
        """)
        minus_btn.clicked.connect(self.decrease_volume)

        slider = self.fs_volume_slider if is_fullscreen else self.volume_slider
        slider.setOrientation(Qt.Orientation.Horizontal)
        slider.setFixedWidth(100)
        slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 4px;
                background: #475569;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #38bdf8;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #f8fafc;
                width: 12px;
                height: 12px;
                margin-top: -4px;
                margin-bottom: -4px;
                border-radius: 6px;
            }
            QSlider::handle:horizontal:hover {
                background: #38bdf8;
            }
        """)

        plus_btn = RotatedButton("+")
        plus_btn.setObjectName("volumePlusBtn")
        plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plus_btn.setFixedSize(12, 12)
        plus_btn.setStyleSheet("""
            QPushButton#volumePlusBtn {
                background: transparent;
                background-color: transparent;
                color: #94a3b8;
                border: none;
                border-radius: 0px;
                font-size: 12px;
                font-weight: bold;
                min-width: 12px;
                max-width: 12px;
                min-height: 12px;
                max-height: 12px;
                padding: 0px;
                margin: 0px;
            }
            QPushButton#volumePlusBtn:hover {
                color: #38bdf8;
            }
            QPushButton#volumePlusBtn:pressed {
                color: #0284c7;
            }
        """)
        plus_btn.clicked.connect(self.increase_volume)

        row.addWidget(vol_icon, alignment=Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(6)
        row.addWidget(minus_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(8)
        row.addWidget(slider, alignment=Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(8)
        row.addWidget(plus_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        layout.addLayout(row)

        percent_lbl = RotatedLabel(f"VOLUME: {slider.value()}%")
        percent_lbl.setFont(QFont("Inter", 8, QFont.Weight.Bold))
        percent_lbl.setStyleSheet("color: #94a3b8; background: transparent;")
        percent_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(percent_lbl)

        if is_fullscreen:
            self.fs_vol_percent_label = percent_lbl
            self.fs_vol_icon = vol_icon
            self.fs_volume_minus_btn = minus_btn
            self.fs_volume_plus_btn = plus_btn
        else:
            self.vol_percent_label = percent_lbl
            self.vol_icon = vol_icon
            self.volume_minus_btn = minus_btn
            self.volume_plus_btn = plus_btn

        return layout

    def _create_controls_set(
        self, is_fullscreen: bool = False
    ) -> tuple[
        VerticalMediaButton,
        VerticalMediaButton,
        VerticalMediaButton,
        VerticalMediaButton,
        VerticalMediaButton,
        VerticalMediaButton,
    ]:
        """Creates and returns the vertical media buttons set to avoid code duplication."""
        rew_btn = self._create_vertical_media_button(
            "◀◀", "REWIND", lambda: self.skip_backward(10)
        )
        play_btn = self._create_vertical_media_button(
            "▶", "PLAY/PAUSE", self.play_pause, font_size=32
        )
        stop_btn = self._create_vertical_media_button(
            "■", "STOP", self._on_stop_clicked, font_size=26
        )
        ff_btn = self._create_vertical_media_button(
            "▶▶", "FAST FORWARD", lambda: self.skip_forward(10)
        )
        rate_btn = self._create_vertical_media_button(
            "1.0x", "SPEED", self.toggle_fast_forward
        )
        fullscreen_btn = self._create_vertical_media_button(
            "⛶", "FULLSCREEN", self.toggle_fullscreen, font_size=32
        )

        if is_fullscreen:
            self.fs_new_rew_btn = rew_btn
            self.fs_new_play_btn = play_btn
            self.fs_new_stop_btn = stop_btn
            self.fs_new_ff_btn = ff_btn
            self.fs_new_rate_btn = rate_btn
            self.fs_new_fullscreen_btn = fullscreen_btn
        else:
            self.new_rew_btn = rew_btn
            self.new_play_btn = play_btn
            self.new_stop_btn = stop_btn
            self.new_ff_btn = ff_btn
            self.new_rate_btn = rate_btn
            self.new_fullscreen_btn = fullscreen_btn

        return rew_btn, play_btn, stop_btn, ff_btn, rate_btn, fullscreen_btn

    def _show_subtitles_audio_menu(self) -> None:
        self._refresh_tracks()
        sender = self.sender()
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 20px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #38bdf8;
                color: #0f172a;
            }
            QMenu::separator {
                height: 1px;
                background-color: #334155;
                margin: 4px 0px;
            }
        """)

        audio_menu = menu.addMenu("Audio Tracks")
        audio_menu.setStyleSheet(menu.styleSheet())
        for idx in range(self.audio_combo.count()):
            track_name = self.audio_combo.itemText(idx)
            action = audio_menu.addAction(track_name)

            def make_audio_slot(i: int) -> Any:
                return lambda: self._select_audio_track_from_menu(i)

            action.triggered.connect(make_audio_slot(idx))

        sub_menu = menu.addMenu("Subtitles")
        sub_menu.setStyleSheet(menu.styleSheet())
        for idx in range(self.subtitle_combo.count()):
            track_name = self.subtitle_combo.itemText(idx)
            action = sub_menu.addAction(track_name)

            def make_sub_slot(i: int) -> Any:
                return lambda: self._select_subtitle_track_from_menu(i)

            action.triggered.connect(make_sub_slot(idx))

        # Subtitle vertical placement toggle
        position_menu = menu.addMenu("Subtitle Position")
        position_menu.setStyleSheet(menu.styleSheet())
        current_position = getattr(config, "subtitle_position", "Bottom")
        for position in ("Bottom", "Top"):
            position_action = position_menu.addAction(position)
            position_action.setCheckable(True)
            position_action.setChecked(current_position == position)

            def make_position_slot(pos: str) -> Any:
                return lambda checked=False: self.set_subtitle_position(pos)

            position_action.triggered.connect(make_position_slot(position))

        # Video Aspect Ratio & Zoom
        aspect_menu = menu.addMenu("Aspect Ratio & Zoom")
        aspect_menu.setStyleSheet(menu.styleSheet())

        for mode_key, label in (
            ("fit", "Fit (Original / Letterbox)"),
            ("fill", "Fill Screen (Crop to Fit / Zoom)"),
            ("stretch", "Stretch to Screen"),
        ):
            mode_action = aspect_menu.addAction(label)
            mode_action.setCheckable(True)
            mode_action.setChecked(self.current_aspect_mode == mode_key)

            def make_aspect_slot(target_mode: str) -> Any:
                return lambda checked=False: self.set_video_aspect_mode(target_mode)

            mode_action.triggered.connect(make_aspect_slot(mode_key))

        aspect_menu.addSeparator()

        ratios_submenu = aspect_menu.addMenu("Aspect Ratios")
        ratios_submenu.setStyleSheet(menu.styleSheet())
        for ratio in ("16:9", "21:9", "4:3", "16:10", "2.35:1", "2.39:1"):
            ratio_action = ratios_submenu.addAction(ratio)
            ratio_action.setCheckable(True)
            ratio_action.setChecked(self.current_aspect_mode == ratio)

            def make_ratio_slot(target_ratio: str) -> Any:
                return lambda checked=False: self.set_video_aspect_mode(target_ratio)

            ratio_action.triggered.connect(make_ratio_slot(ratio))

        zoom_submenu = aspect_menu.addMenu("Zoom Levels")
        zoom_submenu.setStyleSheet(menu.styleSheet())
        for scale_value, scale_label in self.ZOOM_SCALES:
            zoom_action = zoom_submenu.addAction(scale_label)
            zoom_action.setCheckable(True)
            zoom_action.setChecked(self.current_aspect_mode == f"zoom:{scale_value}")

            def make_zoom_slot(target_scale: float) -> Any:
                return lambda checked=False: self.set_video_zoom_scale(target_scale)

            zoom_action.triggered.connect(make_zoom_slot(scale_value))

        # Audio Output Devices
        device_menu = menu.addMenu("Audio Devices")
        device_menu.setStyleSheet(menu.styleSheet())
        has_devices = False
        if vlc and self.mediaplayer:
            try:
                mods = self.mediaplayer.audio_output_device_enum()
                if mods:
                    current_device = self.mediaplayer.audio_output_device_get()
                    if isinstance(current_device, bytes):
                        current_device = current_device.decode("utf-8", errors="ignore")

                    curr = mods
                    while curr:
                        try:
                            dev_id = curr.contents.device
                            if isinstance(dev_id, bytes):
                                dev_id = dev_id.decode("utf-8", errors="ignore")
                            dev_desc = curr.contents.description
                            if isinstance(dev_desc, bytes):
                                dev_desc = dev_desc.decode("utf-8", errors="ignore")

                            if dev_id:
                                has_devices = True
                                action = device_menu.addAction(dev_desc or dev_id)
                                action.setCheckable(True)

                                is_active = current_device and dev_id == current_device
                                is_preferred = (
                                    config.preferred_audio_device
                                    and dev_id == config.preferred_audio_device
                                )
                                if is_active or (not current_device and is_preferred):
                                    action.setChecked(True)

                                def make_device_slot(d_id: str) -> Any:
                                    return lambda: self._select_audio_device(d_id)

                                action.triggered.connect(make_device_slot(dev_id))
                        except Exception:
                            logger.exception("Error parsing VLC audio device item")
                        curr = curr.contents.next

                    vlc.libvlc_audio_output_device_list_release(mods)
            except Exception:
                logger.exception("Failed to enumerate VLC audio devices")

        if not has_devices:
            action = device_menu.addAction("No Audio Devices Found")
            action.setEnabled(False)

        if isinstance(sender, QWidget):
            menu.exec(sender.mapToGlobal(sender.rect().bottomLeft()))
        else:
            menu.exec(
                self.subtitles_audio_button.mapToGlobal(
                    self.subtitles_audio_button.rect().bottomLeft()
                )
            )

    def _select_audio_device(self, device_id: str) -> None:
        if self.mediaplayer:
            logger.info(f"Setting audio output device to: {device_id}")
            self.mediaplayer.audio_output_device_set(None, device_id)
            config.preferred_audio_device = device_id
            config.save_to_db()
            self._show_osd("Audio Output Changed")

    def _select_audio_track_from_menu(self, index: int) -> None:
        self.audio_combo.setCurrentIndex(index)
        self._update_subtitles_audio_pane_text()

    def _select_subtitle_track_from_menu(self, index: int) -> None:
        self.subtitle_combo.setCurrentIndex(index)
        self._update_subtitles_audio_pane_text()

    def _update_subtitles_audio_pane_text(self) -> None:
        audio_text = self.audio_combo.currentText() or "None"
        sub_text = self.subtitle_combo.currentText() or "None"
        if len(audio_text) > 30:
            audio_text = audio_text[:27] + "..."
        if len(sub_text) > 30:
            sub_text = sub_text[:27] + "..."
        pane_text = f"AUDIO: {audio_text}\nSUBTITLES: {sub_text}"
        if hasattr(self, "subtitles_audio_button"):
            self.subtitles_audio_button.setText(pane_text)
        if hasattr(self, "fs_subtitles_audio_button"):
            self.fs_subtitles_audio_button.setText(pane_text)

    def _setup_ui(self) -> None:
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self._setup_video_frame()
        self._setup_progress_overlay()
        self._setup_fullscreen_overlay()
        self._build_fullscreen_layout()
        self._setup_osd_and_popup()
        self._setup_stats_overlay()
        self._setup_controls_widget()
        self._build_controls_seek_layout(self.controls_layout)
        self._build_controls_buttons_layout(self.controls_layout)

    def _setup_video_frame(self) -> None:
        self.video_frame = QFrame()
        self.video_frame.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.video_frame.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.video_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.video_frame.setStyleSheet("background-color: black;")
        self.video_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.video_frame.setMouseTracking(True)
        self.video_frame.installEventFilter(self)
        self.main_layout.addWidget(self.video_frame)

    def _setup_progress_overlay(self) -> None:
        self.progress_overlay = QWidget(self)
        self.progress_overlay.setStyleSheet("background-color: rgba(0, 0, 0, 150);")
        overlay_layout = QVBoxLayout(self.progress_overlay)
        self.progress_label = QLabel("Caching video... Please wait.")
        self.progress_label.setStyleSheet("color: white; font-size: 16px;")
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(400)
        overlay_layout.addStretch()
        overlay_layout.addWidget(self.progress_label, 0, Qt.AlignmentFlag.AlignCenter)
        overlay_layout.addWidget(self.progress_bar, 0, Qt.AlignmentFlag.AlignCenter)
        overlay_layout.addStretch()
        self.progress_overlay.hide()

    def _setup_fullscreen_overlay(self) -> None:
        self.fullscreen_scene = QGraphicsScene(self)
        self.fullscreen_scene.setBackgroundBrush(Qt.BrushStyle.NoBrush)

        self.fullscreen_overlay = QFrame()
        self.fullscreen_overlay.setObjectName("fullscreenOverlay")
        self.fullscreen_overlay.setStyleSheet("""
            QFrame#fullscreenOverlay {
                background-color: rgba(15, 23, 42, 220);
                border: 1px solid rgba(255, 255, 255, 15);
                border-radius: 12px;
            }
        """)
        self.fullscreen_overlay.setFixedWidth(1150)

        self.fullscreen_proxy = self.fullscreen_scene.addWidget(self.fullscreen_overlay)
        self.fullscreen_proxy.setPos(0, 0)

        self.fullscreen_view = FullscreenControlsView(self.fullscreen_scene, self)
        self.fullscreen_view.setObjectName("fullscreenView")
        self.fullscreen_view.hide()

        # Legacy fs controls for test compatibility
        self.fs_pause_button = QPushButton("Pause", self.fullscreen_overlay)
        self.fs_pause_button.hide()
        self.fs_skip_back_button = QPushButton("<<", self.fullscreen_overlay)
        self.fs_skip_back_button.hide()
        self.fs_skip_fwd_button = QPushButton(">>", self.fullscreen_overlay)
        self.fs_skip_fwd_button.hide()
        self.fs_time_label = QLabel("00:00 / 00:00", self.fullscreen_overlay)
        self.fs_time_label.hide()
        self.fs_vol_label = QLabel("Volume:", self.fullscreen_overlay)
        self.fs_vol_label.hide()

        # Volume sliders for layout parent checks in test_widget.py
        self.fs_volume_slider = QSlider(
            Qt.Orientation.Horizontal, self.fullscreen_overlay
        )
        self.fs_volume_slider.setMaximum(200)
        self.fs_volume_slider.setValue(80)
        self.fs_volume_slider.valueChanged.connect(self.set_volume)

        self.fs_seek_slider = QSlider(
            Qt.Orientation.Horizontal, self.fullscreen_overlay
        )
        self.fs_seek_slider.setMaximum(1000)
        self.fs_seek_slider.sliderMoved.connect(self.set_position)

    def _build_fullscreen_layout(self) -> None:
        fs_main_layout = QVBoxLayout(self.fullscreen_overlay)
        fs_main_layout.setContentsMargins(20, 15, 20, 15)
        fs_main_layout.setSpacing(10)

        # 1. Fullscreen Seek Row
        fs_seek_layout = QHBoxLayout()
        fs_seek_layout.setContentsMargins(0, 0, 0, 0)
        fs_seek_layout.setSpacing(10)

        self.fs_elapsed_label = RotatedLabel("00:00")
        self.fs_elapsed_label.setFont(QFont("Inter", 10))
        self.fs_elapsed_label.setStyleSheet("color: #94a3b8; background: transparent;")
        self.fs_elapsed_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.fs_duration_label = RotatedLabel("00:00")
        self.fs_duration_label.setFont(QFont("Inter", 10))
        self.fs_duration_label.setStyleSheet("color: #94a3b8; background: transparent;")
        self.fs_duration_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        fs_seek_layout.addWidget(self.fs_elapsed_label)
        fs_seek_layout.addWidget(self.fs_seek_slider)
        fs_seek_layout.addWidget(self.fs_duration_label)
        fs_main_layout.addLayout(fs_seek_layout)

        # 2. Fullscreen Buttons Row
        fs_buttons_layout = QHBoxLayout()
        fs_buttons_layout.setContentsMargins(0, 0, 0, 0)
        fs_buttons_layout.setSpacing(15)

        fs_rew_btn, fs_play_btn, fs_stop_btn, fs_ff_btn, fs_rate_btn, fs_fs_btn = (
            self._create_controls_set(is_fullscreen=True)
        )

        fs_buttons_layout.addWidget(fs_rew_btn)
        fs_buttons_layout.addWidget(fs_play_btn)
        fs_buttons_layout.addWidget(fs_stop_btn)
        fs_buttons_layout.addWidget(fs_ff_btn)
        fs_buttons_layout.addWidget(fs_rate_btn)

        fs_buttons_layout.addStretch()

        self.fs_subtitles_audio_button = RotatedButton()
        self.fs_subtitles_audio_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fs_subtitles_audio_button.setText("AUDIO: None\nSUBTITLES: None")
        self.fs_subtitles_audio_button.setStyleSheet("""
            QPushButton {
                background-color: rgba(30, 41, 59, 120);
                border: 1px solid rgba(255, 255, 255, 15);
                border-radius: 8px;
                padding: 6px 16px;
                color: #f8fafc;
                font-family: 'Inter';
                font-size: 11px;
                text-align: center;
                line-height: 14px;
            }
            QPushButton:hover {
                background-color: rgba(30, 41, 59, 200);
                border-color: #38bdf8;
            }
        """)
        self.fs_subtitles_audio_button.clicked.connect(self._show_subtitles_audio_menu)
        fs_buttons_layout.addWidget(self.fs_subtitles_audio_button)

        fs_volume_layout = self._create_volume_layout(is_fullscreen=True)
        fs_buttons_layout.addLayout(fs_volume_layout)

        fs_buttons_layout.addWidget(fs_fs_btn)

        fs_main_layout.addLayout(fs_buttons_layout)

        self._apply_fullscreen_styles()
        self.fullscreen_overlay.hide()

    def _setup_osd_and_popup(self) -> None:
        # Volume OSD
        self.osd_label = QLabel(self)
        self.osd_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.osd_label.setStyleSheet(
            "color: white; font-size: 32px; font-weight: bold; background-color: rgba(0, 0, 0, 150); padding: 15px; border-radius: 10px;"
        )
        self.osd_label.hide()
        self.osd_timer = QTimer(self)
        self.osd_timer.setInterval(2000)
        self.osd_timer.setSingleShot(True)
        self.osd_timer.timeout.connect(self.osd_label.hide)

        # Next Episode Popup Overlay
        self.next_episode_popup_frame = QFrame(self)
        self.next_episode_popup_frame.setObjectName("nextEpisodePopupFrame")
        self.next_episode_popup_frame.setStyleSheet("""
            QFrame#nextEpisodePopupFrame {
                background-color: rgba(15, 15, 20, 210);
                border: 1px solid rgba(255, 255, 255, 15);
                border-radius: 16px;
            }
            QLabel {
                background: transparent;
                color: #f8fafc;
            }
        """)

        popup_layout = QHBoxLayout(self.next_episode_popup_frame)
        popup_layout.setContentsMargins(15, 15, 15, 15)
        popup_layout.setSpacing(15)

        self.popup_thumbnail_label = QLabel()
        self.popup_thumbnail_label.setFixedSize(90, 130)
        self.popup_thumbnail_label.setStyleSheet(
            "border-radius: 8px; background-color: #1e293b; border: 1px solid #334155;"
        )
        self.popup_thumbnail_label.setScaledContents(True)
        popup_layout.addWidget(self.popup_thumbnail_label)

        right_column = QWidget()
        right_column.setStyleSheet("background: transparent;")
        right_layout = QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        header_label = QLabel("NEXT EPISODE")
        header_label.setFont(QFont("Inter", 9, QFont.Weight.Bold))
        header_label.setStyleSheet("color: #38bdf8;")
        right_layout.addWidget(header_label)

        self.popup_title_label = QLabel("EPISODE TITLE")
        self.popup_title_label.setFont(QFont("Inter", 13, QFont.Weight.Bold))
        self.popup_title_label.setWordWrap(True)
        self.popup_title_label.setStyleSheet("color: #f8fafc;")
        right_layout.addWidget(self.popup_title_label)

        self.popup_info_label = QLabel("Season X, Episode Y")
        self.popup_info_label.setFont(QFont("Inter", 11))
        self.popup_info_label.setStyleSheet("color: #94a3b8;")
        right_layout.addWidget(self.popup_info_label)

        button_layout = QHBoxLayout()
        button_layout.setSpacing(10)

        self.popup_ignore_button = QPushButton("Ignore")
        self.popup_ignore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.popup_ignore_button.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #94a3b8;
                border: 1px solid #334155;
                border-radius: 14px;
                padding: 5px 12px;
                font-weight: bold;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 10);
                color: #f8fafc;
            }
        """)
        self.popup_ignore_button.clicked.connect(self.ignore_next_episode)

        self.popup_play_next_button = QPushButton("PLAY NOW")
        self.popup_play_next_button.setObjectName("playNextPill")
        self.popup_play_next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.popup_play_next_button.setStyleSheet("""
            QPushButton#playNextPill {
                background-color: #ffffff;
                color: #0f0f11;
                border-radius: 14px;
                font-weight: bold;
                padding: 5px 16px;
                font-size: 11px;
                border: none;
            }
            QPushButton#playNextPill:hover {
                background-color: #e2e8f0;
            }
        """)
        self.popup_play_next_button.clicked.connect(self.play_next_episode)

        button_layout.addWidget(self.popup_ignore_button)
        button_layout.addWidget(self.popup_play_next_button)
        button_layout.addStretch()
        right_layout.addLayout(button_layout)

        popup_layout.addWidget(right_column)

        self.next_episode_popup_frame.hide()

    def _setup_stats_overlay(self) -> None:
        self.stats_overlay = QFrame(self)
        self.stats_overlay.setStyleSheet(
            "background-color: rgba(0, 0, 0, 220); color: white; border: 1px solid #555; border-radius: 5px;"
        )
        stats_layout = QVBoxLayout(self.stats_overlay)
        self.stats_label = QLabel("Playback Information")
        self.stats_label.setStyleSheet(
            "font-family: monospace; font-size: 10px; color: white;"
        )
        stats_layout.addWidget(self.stats_label)
        self.stats_overlay.hide()

    def _setup_controls_widget(self) -> None:
        # Controls Widget (container for easy hiding in fullscreen)
        self.controls_widget = QWidget()
        self.controls_widget.setObjectName("controlsWidget")
        self.controls_widget.setStyleSheet("""
            QWidget#controlsWidget {
                background-color: rgba(15, 23, 42, 220);
                border-top: 1px solid rgba(255, 255, 255, 10);
            }
            QLabel {
                background: transparent;
                color: #f8fafc;
            }
        """)
        self.controls_layout = QVBoxLayout(self.controls_widget)
        self.controls_layout.setContentsMargins(20, 15, 20, 15)
        self.controls_layout.setSpacing(10)

        # Legacy controls for test compatibility
        self.time_label = QLabel("00:00 / 00:00", self.controls_widget)
        self.time_label.hide()
        self.play_button = QPushButton("Play", self.controls_widget)
        self.play_button.hide()
        self.stop_button = QPushButton("Stop", self.controls_widget)
        self.stop_button.hide()
        self.skip_back_button = QPushButton("<< 10s", self.controls_widget)
        self.skip_back_button.hide()
        self.skip_fwd_button = QPushButton("10s >>", self.controls_widget)
        self.skip_fwd_button.hide()
        self.rate_button = QPushButton("1.0x", self.controls_widget)
        self.rate_button.hide()
        self.audio_combo = QComboBox(self.controls_widget)
        self.audio_combo.setPlaceholderText("Audio Track")
        self.audio_combo.hide()
        self.subtitle_combo = QComboBox(self.controls_widget)
        self.subtitle_combo.setPlaceholderText("Subtitles")
        self.subtitle_combo.hide()
        self.mute_button = QPushButton("Mute", self.controls_widget)
        self.mute_button.hide()
        self.back_button = QPushButton("Back", self.controls_widget)
        self.back_button.hide()
        self.fullscreen_button = QPushButton("Fullscreen", self.controls_widget)
        self.fullscreen_button.hide()

        # Connect legacy combos to the track changes slots
        self.audio_combo.currentIndexChanged.connect(self.change_audio_track)
        self.subtitle_combo.currentIndexChanged.connect(self.change_subtitle_track)

    def _build_controls_seek_layout(self, controls_layout: QVBoxLayout) -> None:
        # 1. Seek Slider Row
        seek_layout = QHBoxLayout()
        seek_layout.setContentsMargins(0, 0, 0, 0)
        seek_layout.setSpacing(10)

        self.elapsed_label = QLabel("00:00")
        self.elapsed_label.setFont(QFont("Inter", 10))
        self.elapsed_label.setStyleSheet("color: #94a3b8;")

        self.seek_slider = QSlider(Qt.Orientation.Horizontal, self.controls_widget)
        self.seek_slider.setMaximum(1000)
        self.seek_slider.sliderMoved.connect(self.set_position)
        self.seek_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 6px;
                background: #334155;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: #38bdf8;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #f8fafc;
                width: 14px;
                height: 14px;
                margin-top: -4px;
                margin-bottom: -4px;
                border-radius: 7px;
            }
            QSlider::handle:horizontal:hover {
                background: #38bdf8;
                width: 16px;
                height: 16px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 8px;
            }
        """)

        self.duration_label = QLabel("00:00")
        self.duration_label.setFont(QFont("Inter", 10))
        self.duration_label.setStyleSheet("color: #94a3b8;")

        seek_layout.addWidget(self.elapsed_label)
        seek_layout.addWidget(self.seek_slider)
        seek_layout.addWidget(self.duration_label)
        controls_layout.addLayout(seek_layout)

    def _build_controls_buttons_layout(self, controls_layout: QVBoxLayout) -> None:
        # 2. Buttons / Pane Row
        buttons_layout = QHBoxLayout()
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(15)

        rew_btn, play_btn, stop_btn, ff_btn, rate_btn, fs_btn = (
            self._create_controls_set(is_fullscreen=False)
        )

        buttons_layout.addWidget(rew_btn)
        buttons_layout.addWidget(play_btn)
        buttons_layout.addWidget(stop_btn)
        buttons_layout.addWidget(ff_btn)
        buttons_layout.addWidget(rate_btn)

        buttons_layout.addStretch()

        self.subtitles_audio_button = QPushButton()
        self.subtitles_audio_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.subtitles_audio_button.setText("AUDIO: None\nSUBTITLES: None")
        self.subtitles_audio_button.setStyleSheet("""
            QPushButton {
                background-color: rgba(30, 41, 59, 120);
                border: 1px solid rgba(255, 255, 255, 15);
                border-radius: 8px;
                padding: 6px 16px;
                color: #f8fafc;
                font-family: 'Inter';
                font-size: 11px;
                text-align: center;
                line-height: 14px;
            }
            QPushButton:hover {
                background-color: rgba(30, 41, 59, 200);
                border-color: #38bdf8;
            }
        """)
        self.subtitles_audio_button.clicked.connect(self._show_subtitles_audio_menu)
        buttons_layout.addWidget(self.subtitles_audio_button)

        buttons_layout.addSpacing(10)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self.controls_widget)
        self.volume_slider.setMaximum(200)
        self.volume_slider.setValue(80)
        self.volume_slider.valueChanged.connect(self.set_volume)

        volume_layout = self._create_volume_layout(is_fullscreen=False)
        buttons_layout.addLayout(volume_layout)

        buttons_layout.addSpacing(10)

        buttons_layout.addWidget(fs_btn)

        controls_layout.addLayout(buttons_layout)
        self.main_layout.addWidget(self.controls_widget)

    def eventFilter(self, watched: Any, event: Any) -> bool:
        if watched == self.video_frame:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
            if event.type() == QEvent.Type.MouseMove:
                self._handle_mouse_move()
        return super().eventFilter(watched, event)

    def _handle_mouse_move(self) -> None:
        if self.window().isFullScreen():
            self._show_fullscreen_controls()
            self.hide_controls_timer.start()

    def _show_fullscreen_controls(self) -> None:
        self.fullscreen_overlay.show()
        if hasattr(self, "fullscreen_proxy") and self.fullscreen_proxy:
            self.fullscreen_proxy.show()
        if hasattr(self, "fullscreen_view") and self.fullscreen_view:
            self.fullscreen_view.show()
            self.fullscreen_view.raise_()
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def _hide_fullscreen_controls(self) -> None:
        if self.window().isFullScreen() and self.mediaplayer:
            if (
                hasattr(self, "next_episode_popup_frame")
                and not self.next_episode_popup_frame.isHidden()
            ):
                self.setCursor(Qt.CursorShape.ArrowCursor)
                return
            self.fullscreen_overlay.hide()
            if hasattr(self, "fullscreen_proxy") and self.fullscreen_proxy:
                self.fullscreen_proxy.hide()
            if hasattr(self, "fullscreen_view") and self.fullscreen_view:
                self.fullscreen_view.hide()
            self.setCursor(Qt.CursorShape.BlankCursor)

    def keyPressEvent(self, event: Any) -> None:
        if (
            event.key() == Qt.Key.Key_Escape and self.window().isFullScreen()
        ) or event.key() == Qt.Key.Key_F:
            self.toggle_fullscreen()
        elif event.key() == Qt.Key.Key_Space:
            self.play_pause()
        elif event.key() == Qt.Key.Key_Up:
            self.increase_volume()
        elif event.key() == Qt.Key.Key_Down:
            self.decrease_volume()
        elif event.key() == Qt.Key.Key_Left or event.key() == Qt.Key.Key_J:
            self.skip_backward(10)
        elif event.key() == Qt.Key.Key_Right or event.key() == Qt.Key.Key_L:
            self.skip_forward(10)
        elif event.key() == Qt.Key.Key_K:
            self.play_pause()
        elif event.key() == Qt.Key.Key_S:
            self.toggle_fast_forward()
        elif event.key() == Qt.Key.Key_M:
            self.toggle_mute()
        elif event.key() == Qt.Key.Key_I:
            self.toggle_stats()
        elif event.key() == Qt.Key.Key_Z:
            self.cycle_video_aspect_mode()
        elif event.key() == Qt.Key.Key_C:
            if (
                event.modifiers() == Qt.KeyboardModifier.NoModifier
                and not event.isAutoRepeat()
            ):
                self.toggle_subtitles()
        else:
            super().keyPressEvent(event)

    def toggle_fullscreen(self) -> None:
        main_win = self.window()
        if main_win.isFullScreen():
            logger.info("Exiting fullscreen mode")
            main_win.showNormal()
            self.controls_widget.show()
            self.fullscreen_overlay.hide()
            if hasattr(self, "fullscreen_proxy") and self.fullscreen_proxy:
                self.fullscreen_proxy.hide()
            if hasattr(self, "fullscreen_view") and self.fullscreen_view:
                self.fullscreen_view.hide()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.hide_controls_timer.stop()
            self.fullscreen_changed.emit(False)
            # Show menu bar and status bar if they exist
            if isinstance(main_win, QMainWindow):
                main_win.menuBar().show()
                main_win.statusBar().show()
        else:
            logger.info("Entering fullscreen mode")
            main_win.showFullScreen()
            self.controls_widget.hide()
            # Position overlay at bottom center
            self._show_fullscreen_controls()
            self.hide_controls_timer.start()
            self.fullscreen_changed.emit(True)
            self._reposition_overlays()
            if isinstance(main_win, QMainWindow):
                main_win.menuBar().hide()
                main_win.statusBar().hide()
        self._reposition_overlays()

    def _reposition_overlays(self) -> None:
        self.progress_overlay.resize(self.video_frame.size())

        pos = getattr(config, "fullscreen_control_bar_position", "Bottom")
        v_geom = self.video_frame.geometry()

        is_visible = not self.fullscreen_overlay.isHidden()

        bar_thickness = 150 if pos in ("Left", "Right") else 120
        fs_size = QSize(1150, bar_thickness)
        self.fullscreen_overlay.resize(fs_size)
        self.fullscreen_proxy.setGeometry(QRectF(0, 0, 1150, bar_thickness))

        if pos in ("Left", "Right"):
            self.fullscreen_scene.setSceneRect(0, 0, bar_thickness, 1150)
            self.fullscreen_view.setSceneRect(0, 0, bar_thickness, 1150)

            if pos == "Left":
                self.fullscreen_proxy.setRotation(90)
                self.fullscreen_proxy.setPos(bar_thickness, 0)
            else:
                self.fullscreen_proxy.setRotation(-90)
                self.fullscreen_proxy.setPos(0, 1150)

            view_width = bar_thickness
            view_height = min(1150, v_geom.height() - 40)
            x = (
                v_geom.x()
                if pos == "Left"
                else v_geom.x() + v_geom.width() - view_width
            )
            y = v_geom.y() + (v_geom.height() - view_height) // 2

            self.fullscreen_view.setGeometry(x, y, view_width, view_height)
            self.fullscreen_view.resetTransform()
            self.fullscreen_view.fitInView(
                0, 0, bar_thickness, 1150, Qt.AspectRatioMode.KeepAspectRatio
            )
        else:
            self.fullscreen_scene.setSceneRect(0, 0, 1150, bar_thickness)
            self.fullscreen_view.setSceneRect(0, 0, 1150, bar_thickness)

            self.fullscreen_proxy.setRotation(0)
            self.fullscreen_proxy.setPos(0, 0)

            view_width = 1150
            view_height = bar_thickness
            x = v_geom.x() + (v_geom.width() - view_width) // 2
            if pos == "Top":
                y = v_geom.y() + 20
            else:  # "Bottom"
                y = v_geom.y() + v_geom.height() - view_height - 20

            self.fullscreen_view.setGeometry(x, y, view_width, view_height)
            self.fullscreen_view.resetTransform()
            self.fullscreen_view.fitInView(
                0, 0, 1150, bar_thickness, Qt.AspectRatioMode.KeepAspectRatio
            )

        if is_visible:
            self.fullscreen_overlay.show()
            self.fullscreen_proxy.show()
            self.fullscreen_view.show()
            self.fullscreen_view.raise_()
        else:
            self.fullscreen_overlay.hide()
            self.fullscreen_proxy.hide()
            self.fullscreen_view.hide()

        # Rotate individual controls to compensate for the toolbar rotation
        comp_rot = 0
        if pos == "Left":
            comp_rot = -90
        elif pos == "Right":
            comp_rot = 90

        rotated_widgets = [
            self.fs_new_rew_btn,
            self.fs_new_play_btn,
            self.fs_new_stop_btn,
            self.fs_new_ff_btn,
            self.fs_new_rate_btn,
            self.fs_new_fullscreen_btn,
            self.fs_vol_icon,
            self.fs_volume_minus_btn,
            self.fs_volume_plus_btn,
            self.fs_vol_percent_label,
            self.fs_elapsed_label,
            self.fs_duration_label,
            self.fs_subtitles_audio_button,
        ]
        for w in rotated_widgets:
            if hasattr(w, "setRotation"):
                w.setRotation(comp_rot)

        # Center OSD label
        self.osd_label.adjustSize()
        v_geom = self.video_frame.geometry()
        osd_x = v_geom.x() + (v_geom.width() - self.osd_label.width()) // 2
        osd_y = v_geom.y() + (v_geom.height() - self.osd_label.height()) // 2
        self.osd_label.move(osd_x, osd_y)

        # Position Next Episode Popup Overlay at the bottom-right corner
        if hasattr(self, "next_episode_popup_frame"):
            popup_size = QSize(500, 200)
            self.next_episode_popup_frame.resize(popup_size)
            popup_x = v_geom.x() + v_geom.width() - popup_size.width() - 20
            popup_y = v_geom.y() + v_geom.height() - popup_size.height() - 20
            self.next_episode_popup_frame.move(popup_x, popup_y)

        # Position Stats Overlay at top-left
        self.stats_overlay.move(v_geom.x() + 20, v_geom.y() + 20)

        # Update dynamic crop / aspect geometry if in fill or stretch mode
        if self.current_aspect_mode in {"fill", "stretch"}:
            self._apply_current_aspect_geometry()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._reposition_overlays()

    def play_video(
        self, file_path: str, canonical_media_path: str | None = None
    ) -> None:
        """Starts the playback process (caching if enabled)."""
        logger.info(
            f"Request to play video: {file_path} (canonical: {canonical_media_path})"
        )
        self.setFocus()
        self.stop()
        self.current_media_path = canonical_media_path or file_path
        self.playable_media_path = file_path
        self.is_watched_marked = False
        self._is_playback_finished = False
        self.next_episode_popup_shown = False
        if (
            hasattr(self, "controller")
            and self.controller is not None
            and hasattr(self.controller, "get_next_episode")
        ):
            self.next_episode_info = self.controller.get_next_episode(
                self.current_media_path
            )
        else:
            self.next_episode_info = db.get_next_episode(self.current_media_path)
        self.pending_resume_position = 0

        if (
            hasattr(self, "controller")
            and self.controller is not None
            and hasattr(self.controller, "get_playback_position")
        ):
            saved_pos = self.controller.get_playback_position(self.current_media_path)
        else:
            saved_pos = db.get_episode_playback_position(self.current_media_path)
        if saved_pos > 60:
            formatted_time = self._format_time(saved_pos)
            if self._ask_resume_playback(formatted_time):
                logger.info(f"User chose to resume playback from {saved_pos}s")
                self.pending_resume_position = saved_pos
            else:
                logger.info("User chose to start playback from the beginning")
                self._save_playback_position_async(self.current_media_path, 0)
        elif saved_pos > 0:
            logger.info(
                f"Saved position {saved_pos}s is <= 60s, starting from beginning without prompt"
            )
            self._save_playback_position_async(self.current_media_path, 0)

        load_path = self.playable_media_path
        if config.enable_caching:
            logger.info("Caching is enabled, starting cache process")
            self._start_caching(load_path)
        else:
            logger.info("Caching is disabled, playing directly")
            self._load_and_play(load_path)

    def _ask_resume_playback(self, formatted_time: str) -> bool:
        """Prompts the user with custom buttons to resume or restart."""
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("Resume Playback")
        msg_box.setText(
            f"Do you want to resume playback from {formatted_time} or start from the beginning?"
        )
        resume_btn = msg_box.addButton(
            "Resume Playback", QMessageBox.ButtonRole.AcceptRole
        )
        msg_box.addButton("Start from Beginning", QMessageBox.ButtonRole.RejectRole)
        msg_box.exec()
        return msg_box.clickedButton() == resume_btn

    def _start_caching(self, file_path: str) -> None:
        self.progress_overlay.show()
        self.progress_overlay.raise_()
        self.progress_bar.setValue(0)

        # Create destination path in cache directory
        cache_dir = Path(config.cache_directory)
        cache_dir.mkdir(parents=True, exist_ok=True)

        dest_path = cache_dir / Path(file_path).name
        self.cached_file_path = str(dest_path)

        try:
            source_path = Path(file_path)
            if (
                dest_path.exists()
                and source_path.exists()
                and dest_path.stat().st_size == source_path.stat().st_size
            ):
                logger.info(f"File already cached: {dest_path}, playing directly")
                dest_path.touch()
                self.progress_overlay.hide()
                self._load_and_play(str(dest_path))
                return
        except Exception:
            logger.exception("Could not verify existing cache file size")

        self._cleanup_cache()

        self.cache_worker = CacheWorker(
            file_path, str(dest_path), async_task_manager=self.async_task_manager
        )
        self.cache_worker.progress.connect(self.progress_bar.setValue)
        self.cache_worker.finished.connect(self._on_caching_finished)
        self.cache_worker.error.connect(self._on_caching_error)
        self.cache_worker.start()

    @Slot(str)
    def _on_caching_finished(self, cached_path: str) -> None:
        self.progress_overlay.hide()
        self._load_and_play(cached_path)

    @Slot(str)
    def _on_caching_error(self, error_msg: str) -> None:
        self.progress_overlay.hide()
        logger.error(f"Caching error: {error_msg}")
        # Fallback to direct playback
        if self.current_media_path:
            self._load_and_play(self.current_media_path)

    def _load_and_play(self, file_path: str) -> None:
        if vlc and self._build_vlc_args() != self._active_vlc_args:
            logger.info("VLC configuration changed; reinitializing VLC instance.")
            self._initialize_vlc()

        if not vlc or not self.instance:
            error_msg = "VLC library could not be loaded."
            if sys.platform == "darwin":
                error_msg += (
                    "\n\nCAUSE: Architecture Mismatch.\nYou are likely running the app on Apple Silicon (M1/M2/M3) "
                    "using a native ARM64 Python, but you have an Intel (x86_64) version of VLC installed."
                    "\n\nFIX: Download the 'Apple Silicon' version of VLC from the official VideoLAN website."
                )

            QMessageBox.critical(self, "VLC Error", error_msg)
            logger.error(error_msg)
            return

        logger.info(f"Initializing VLC playback for: {file_path}")
        self._had_active_video_output = False
        self._current_video_output_count = 0
        self._video_output_loss_timer.stop()
        # Ensure the widget is realized before getting winId
        self.video_frame.show()

        self.media = self.instance.media_new(file_path)
        self.mediaplayer.set_media(self.media)

        # Set the window handle for video output
        win_id = int(self.video_frame.winId())
        if sys.platform == "linux":
            self.mediaplayer.set_xwindow(win_id)
        elif sys.platform == "win32":
            self.mediaplayer.set_hwnd(win_id)
        elif sys.platform == "darwin":
            self.mediaplayer.set_nsobject(win_id)

        self.mediaplayer.play()
        self.wakelock.inhibit(f"Playing {os.path.basename(file_path)}")
        self.timer.start()
        self.play_button.setText("Pause")
        self.fs_pause_button.setText("Pause")
        if hasattr(self, "new_play_btn"):
            self.new_play_btn.button.setText("⏸")
        if hasattr(self, "fs_new_play_btn"):
            self.fs_new_play_btn.button.setText("⏸")
        self.last_selected_subtitle_track_identifier = None
        self._subtitle_user_override = False
        self._subtitles_user_enabled = False
        self._update_subtitles_audio_pane_text()

        # Initial volume
        self.mediaplayer.audio_set_volume(self.volume_slider.value())

        # Initial audio output device
        if getattr(config, "preferred_audio_device", None):
            logger.info(
                f"Applying preferred audio output device: {config.preferred_audio_device}"
            )
            self.mediaplayer.audio_output_device_set(
                None, config.preferred_audio_device
            )

        # Schedule playback resumption seek, aspect geometry, and track refresh
        QTimer.singleShot(500, self._apply_pending_resume)
        QTimer.singleShot(600, self._apply_current_aspect_geometry)
        QTimer.singleShot(1000, self._refresh_tracks)

    def _apply_pending_resume(self) -> None:
        if self.pending_resume_position > 0 and self.mediaplayer:
            logger.info(f"Seeking to resumed position: {self.pending_resume_position}s")
            self.mediaplayer.set_time(self.pending_resume_position * 1000)
            self._show_osd(
                f"Resumed from {self._format_time(self.pending_resume_position)}"
            )
            self.pending_resume_position = 0

    def _refresh_tracks(self, auto_select: bool = True) -> None:
        if not self.mediaplayer:
            return
        # Audio tracks
        self.audio_combo.blockSignals(True)
        self.audio_combo.clear()
        audio_tracks = self.mediaplayer.audio_get_track_description()
        decoded_audio = []
        for track_id, track_name in audio_tracks:
            decoded_name = (
                track_name.decode() if isinstance(track_name, bytes) else track_name
            )
            self.audio_combo.addItem(decoded_name, track_id)
            decoded_audio.append((track_id, decoded_name))

        selected_audio = None
        active_audio = [
            (t_id, t_name)
            for t_id, t_name in decoded_audio
            if t_id != -1 and "disable" not in t_name.lower()
        ]

        if active_audio:
            english_audio = [
                (t_id, t_name)
                for t_id, t_name in active_audio
                if "english" in t_name.lower()
            ]
            if english_audio:
                if len(english_audio) == 1:
                    selected_audio = english_audio[0][0]
                else:
                    excluded_words = [
                        "commentary",
                        "description",
                        "descriptive",
                        "director",
                    ]
                    preferred_audio = [
                        (t_id, t_name)
                        for t_id, t_name in english_audio
                        if not any(word in t_name.lower() for word in excluded_words)
                    ]
                    if preferred_audio:
                        selected_audio = preferred_audio[0][0]
                    else:
                        selected_audio = english_audio[0][0]

        if selected_audio is not None:
            logger.info(f"Automatically selecting audio track ID: {selected_audio}")
            self.mediaplayer.audio_set_track(selected_audio)
            current_audio = selected_audio
        else:
            current_audio = self.mediaplayer.audio_get_track()

        idx = self.audio_combo.findData(current_audio)
        if idx != -1:
            self.audio_combo.setCurrentIndex(idx)
        self.audio_combo.blockSignals(False)

        # Subtitle tracks (SPU)
        self.subtitle_combo.blockSignals(True)
        self.subtitle_combo.clear()
        subtitle_tracks = self.mediaplayer.video_get_spu_description()
        decoded_subs = []
        if subtitle_tracks:
            for track_id, track_name in subtitle_tracks:
                decoded_name = (
                    track_name.decode() if isinstance(track_name, bytes) else track_name
                )
                self.subtitle_combo.addItem(decoded_name, track_id)
                decoded_subs.append((track_id, decoded_name))

        selected_spu = None
        active_subs = [(t_id, t_name) for t_id, t_name in decoded_subs if t_id != -1]

        if self._subtitle_user_override:
            # The user has explicitly toggled or picked a track. Re-apply that
            # choice instead of running the English auto-selection heuristic,
            # which would otherwise overwrite the choice one second into
            # playback.
            can_restore_selected_track = (
                self._subtitles_user_enabled
                and self.last_selected_subtitle_track_identifier is not None
                and any(
                    track_identifier == self.last_selected_subtitle_track_identifier
                    for track_identifier, _ in active_subs
                )
            )
            if can_restore_selected_track:
                selected_spu = self.last_selected_subtitle_track_identifier
                logger.info(
                    "Restoring user-selected subtitle track ID: %s", selected_spu
                )
                self.mediaplayer.video_set_spu(selected_spu)
                current_sub = selected_spu
            else:
                logger.info("Restoring user-disabled subtitle state")
                self.mediaplayer.video_set_spu(-1)
                current_sub = -1
        elif not auto_select:
            # Populate the combo without changing the active track. Used by
            # toggle_subtitles() so its first press reflects the real state.
            current_sub = self.mediaplayer.video_get_spu()
            if isinstance(current_sub, int) and current_sub != -1:
                self.last_selected_subtitle_track_identifier = current_sub
        elif active_subs:
            english_subs = [
                (t_id, t_name)
                for t_id, t_name in active_subs
                if "english" in t_name.lower()
            ]
            if english_subs:
                if len(english_subs) == 1:
                    selected_spu = english_subs[0][0]
                else:
                    excluded_words = ["forced", "signs", "songs"]
                    preferred_subs = [
                        (t_id, t_name)
                        for t_id, t_name in english_subs
                        if not any(word in t_name.lower() for word in excluded_words)
                    ]
                    if preferred_subs:
                        selected_spu = preferred_subs[0][0]
                    else:
                        selected_spu = english_subs[0][0]
            else:
                selected_spu = active_subs[0][0]

            logger.info(f"Automatically selecting subtitle track ID: {selected_spu}")
            self.mediaplayer.video_set_spu(selected_spu)
            current_sub = selected_spu
            if selected_spu != -1:
                self.last_selected_subtitle_track_identifier = selected_spu
        else:
            current_sub = self.mediaplayer.video_get_spu()
            if isinstance(current_sub, int) and current_sub != -1:
                self.last_selected_subtitle_track_identifier = current_sub

        idx = self.subtitle_combo.findData(current_sub)
        if idx != -1:
            self.subtitle_combo.setCurrentIndex(idx)
        self.subtitle_combo.blockSignals(False)
        self._update_subtitles_audio_pane_text()

    def change_audio_track(self, index: int) -> None:
        track_id = self.audio_combo.itemData(index)
        if track_id is not None:
            logger.info(f"Changing audio track to ID: {track_id}")
            self.mediaplayer.audio_set_track(track_id)

    def change_subtitle_track(self, index: int) -> None:
        track_identifier = self.subtitle_combo.itemData(index)
        if track_identifier is None:
            return

        logger.info(f"Changing subtitle track to ID: {track_identifier}")
        self.mediaplayer.video_set_spu(track_identifier)

        is_disable_entry = track_identifier == -1
        # Any explicit track choice must survive the delayed auto-selection
        # performed by _refresh_tracks() after playback starts.
        self._subtitle_user_override = True
        if is_disable_entry:
            self._subtitles_user_enabled = False
        else:
            self._subtitles_user_enabled = True
            self.last_selected_subtitle_track_identifier = track_identifier

    def play_pause(self) -> None:
        if self.mediaplayer.is_playing():
            logger.info("Pausing playback")
            self.mediaplayer.pause()
            self.play_button.setText("Play")
            self.fs_pause_button.setText("Play")
            if hasattr(self, "new_play_btn"):
                self.new_play_btn.button.setText("▶")
            if hasattr(self, "fs_new_play_btn"):
                self.fs_new_play_btn.button.setText("▶")
            if self.current_media_path and not self.is_watched_marked:
                time_value = self.mediaplayer.get_time()
                current_time_seconds: int = (
                    int(time_value // 1000)
                    if isinstance(time_value, (int, float))
                    else 0
                )
                if current_time_seconds > 60:
                    self._save_playback_position_async(
                        self.current_media_path, current_time_seconds
                    )
                    self.playback_position_updated.emit(
                        self.current_media_path, current_time_seconds
                    )
        else:
            logger.info("Resuming playback")
            self.mediaplayer.play()
            self.play_button.setText("Pause")
            self.fs_pause_button.setText("Pause")
            if hasattr(self, "new_play_btn"):
                self.new_play_btn.button.setText("⏸")
            if hasattr(self, "fs_new_play_btn"):
                self.fs_new_play_btn.button.setText("⏸")

    def stop(self) -> None:
        logger.info("Stopping playback")
        self._is_stopping = True
        self._video_output_loss_timer.stop()
        self._had_active_video_output = False
        self._current_video_output_count = 0
        try:
            self._stop_playback_impl()
        finally:
            self._is_stopping = False

    def _stop_playback_impl(self) -> None:
        if self.window().isFullScreen() and not getattr(
            self, "is_transitioning_to_next", False
        ):
            self.toggle_fullscreen()
        if hasattr(self, "next_episode_popup_frame"):
            self.next_episode_popup_frame.hide()
        if self.mediaplayer:
            media = self.mediaplayer.get_media()
            if media and self.current_media_path:
                time_value = self.mediaplayer.get_time()
                length_value = self.mediaplayer.get_length()
                current_time_seconds: int = (
                    int(time_value // 1000)
                    if isinstance(time_value, (int, float))
                    else 0
                )
                duration: int = (
                    int(length_value // 1000)
                    if isinstance(length_value, (int, float))
                    else 0
                )
                if duration > 0:
                    is_completed = (
                        self._is_playback_finished
                        or (current_time_seconds / duration) >= config.watched_threshold
                    )
                    if not self.is_watched_marked and is_completed:
                        logger.info(
                            f"Playback completed or exceeded watched threshold. Marking as watched for {self.current_media_path}"
                        )
                        self._mark_as_watched()
                        self._save_playback_position_async(self.current_media_path, 0)
                        self.playback_position_updated.emit(self.current_media_path, 0)
                    elif not self.is_watched_marked:
                        if current_time_seconds > 60:
                            logger.info(
                                f"Saving playback position for {self.current_media_path} at {current_time_seconds}s"
                            )
                            self._save_playback_position_async(
                                self.current_media_path, current_time_seconds
                            )
                            self.playback_position_updated.emit(
                                self.current_media_path, current_time_seconds
                            )
                        else:
                            logger.info(
                                f"Playback stopped before 1 minute ({current_time_seconds}s), clearing saved position for {self.current_media_path}"
                            )
                            self._save_playback_position_async(
                                self.current_media_path, 0
                            )
                            self.playback_position_updated.emit(
                                self.current_media_path, 0
                            )
                    else:
                        logger.info(
                            f"Video already marked watched, clearing saved position for {self.current_media_path}"
                        )
                        self._save_playback_position_async(self.current_media_path, 0)
                        self.playback_position_updated.emit(self.current_media_path, 0)

            self.mediaplayer.stop()
        self.wakelock.uninhibit()
        self.timer.stop()
        self.play_button.setText("Play")
        if hasattr(self, "new_play_btn"):
            self.new_play_btn.button.setText("▶")
        if hasattr(self, "fs_new_play_btn"):
            self.fs_new_play_btn.button.setText("▶")
        if hasattr(self, "new_rate_btn") and self.new_rate_btn:
            self.new_rate_btn.button.setText("1.0x")
        if hasattr(self, "fs_new_rate_btn") and self.fs_new_rate_btn:
            self.fs_new_rate_btn.button.setText("1.0x")
        self.seek_slider.setValue(0)
        self.fs_seek_slider.setValue(0)
        self.time_label.setText("00:00 / 00:00")
        if hasattr(self, "elapsed_label"):
            self.elapsed_label.setText("00:00")
            self.duration_label.setText("00:00")
        if hasattr(self, "fs_elapsed_label"):
            self.fs_elapsed_label.setText("00:00")
            self.fs_duration_label.setText("00:00")
        self._cleanup_cache()
        self._is_playback_finished = False
        self._last_checkpoint_seconds = 0

    def _on_stop_clicked(self) -> None:
        """Called when user clicks the stop button."""
        self.stop()
        self.back_requested.emit()

    def set_volume(self, volume: int) -> None:
        logger.debug(f"Setting playback volume to {volume}%")
        if self.mediaplayer:
            self.mediaplayer.audio_set_volume(volume)

        # Sync sliders
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(volume)
        self.volume_slider.blockSignals(False)

        self.fs_volume_slider.blockSignals(True)
        self.fs_volume_slider.setValue(volume)
        self.fs_volume_slider.blockSignals(False)

        if hasattr(self, "vol_percent_label"):
            self.vol_percent_label.setText(f"{volume}%")
        if hasattr(self, "fs_vol_percent_label"):
            self.fs_vol_percent_label.setText(f"{volume}%")

        if volume > 0 and self.is_muted:
            self.is_muted = False
            self._update_mute_ui()

    def increase_volume(self) -> None:
        new_vol = min(self.volume_slider.value() + 5, 200)
        self.set_volume(new_vol)
        self._show_volume_osd(new_vol)

    def decrease_volume(self) -> None:
        new_vol = max(self.volume_slider.value() - 5, 0)
        self.set_volume(new_vol)
        self._show_volume_osd(new_vol)

    def toggle_mute(self) -> None:
        if self.is_muted:
            self.is_muted = False
            self.set_volume(self.previous_volume)
        else:
            self.previous_volume = self.volume_slider.value()
            self.is_muted = True
            self.set_volume(0)
        self._update_mute_ui()
        self._show_volume_osd(
            0 if self.is_muted else self.volume_slider.value(), muted=self.is_muted
        )

    def _update_mute_ui(self) -> None:
        text = "Unmute" if self.is_muted else "Mute"
        self.mute_button.setText(text)
        icon = "🔇" if self.is_muted else "🔊"
        if hasattr(self, "vol_icon"):
            self.vol_icon.setText(icon)
        if hasattr(self, "fs_vol_icon"):
            self.fs_vol_icon.setText(icon)

    def _show_volume_osd(self, volume: int, muted: bool = False) -> None:
        if muted:
            self.osd_label.setText("Muted")
        else:
            self.osd_label.setText(f"Volume: {volume}%")

        self._reposition_overlays()
        self.osd_label.show()
        self.osd_timer.start()

    def skip_forward(self, seconds: int) -> None:
        if self.mediaplayer:
            curr_time = self.mediaplayer.get_time()
            self.mediaplayer.set_time(curr_time + (seconds * 1000))
            self._show_osd(f"Skip Forward {seconds}s")

    def skip_backward(self, seconds: int) -> None:
        if self.mediaplayer:
            curr_time = self.mediaplayer.get_time()
            self.mediaplayer.set_time(max(0, curr_time - (seconds * 1000)))
            self._show_osd(f"Skip Backward {seconds}s")

    def toggle_fast_forward(self) -> None:
        if not self.mediaplayer:
            return

        current_rate = self.mediaplayer.get_rate()
        if current_rate < 1.4:
            new_rate = 1.5
        elif current_rate < 1.9:
            new_rate = 2.0
        else:
            new_rate = 1.0

        self.mediaplayer.set_rate(new_rate)
        text = f"{new_rate}x"
        self.rate_button.setText(text)
        if hasattr(self, "new_rate_btn") and self.new_rate_btn:
            self.new_rate_btn.button.setText(text)
        if hasattr(self, "fs_new_rate_btn") and self.fs_new_rate_btn:
            self.fs_new_rate_btn.button.setText(text)
        self._show_osd(f"Playback Speed: {text}")

    def _show_osd(self, text: str) -> None:
        self.osd_label.setText(text)
        self._reposition_overlays()
        self.osd_label.show()
        self.osd_label.raise_()
        self.osd_timer.start()

    def set_position(self, position: int) -> None:
        logger.debug(f"Seeking player position to: {position}/1000")
        self.mediaplayer.set_position(position / 1000.0)

    def toggle_stats(self) -> None:
        if self.stats_overlay.isHidden():
            self.stats_overlay.show()
            self.stats_overlay.raise_()
            self._update_stats()
            self._show_osd("Playback Stats: ON")
        else:
            self.stats_overlay.hide()
            self._show_osd("Playback Stats: OFF")

    def toggle_subtitles(self) -> None:
        """Toggle subtitles (captions) on or off."""
        if not self.mediaplayer:
            return

        if self.subtitle_combo.count() == 0:
            # Populate the combo without triggering the English auto-selection
            # heuristic; the toggle decision below must reflect the real VLC
            # state so the first press enables subtitles.
            self._refresh_tracks(auto_select=False)

        available_subtitle_indices = [
            index
            for index in range(self.subtitle_combo.count())
            if self.subtitle_combo.itemData(index) is not None
            and self.subtitle_combo.itemData(index) != -1
        ]

        if not available_subtitle_indices:
            logger.info("No subtitle tracks available to toggle")
            self._show_osd("Subtitles Unavailable")
            return

        current_index = self.subtitle_combo.currentIndex()
        if self.mediaplayer:
            try:
                current_subtitle_track_identifier = self.mediaplayer.video_get_spu()
                if current_subtitle_track_identifier == -1:
                    # VLC reports subtitles off even when the combo has no
                    # explicit "Disable" entry and is sitting on a real track.
                    current_index = -1
                elif isinstance(current_subtitle_track_identifier, int):
                    matched_index = self.subtitle_combo.findData(
                        current_subtitle_track_identifier
                    )
                    if matched_index != -1:
                        current_index = matched_index
            except AttributeError, TypeError:
                logger.debug(
                    "Could not retrieve current subtitle track from mediaplayer"
                )

        is_currently_enabled = current_index in available_subtitle_indices

        if is_currently_enabled:
            current_track_identifier = self.subtitle_combo.itemData(current_index)
            if current_track_identifier is not None:
                self.last_selected_subtitle_track_identifier = current_track_identifier

            self._subtitle_user_override = True
            self._subtitles_user_enabled = False
            disable_index = self.subtitle_combo.findData(-1)

            if disable_index != -1:
                if self.subtitle_combo.currentIndex() != disable_index:
                    self.subtitle_combo.setCurrentIndex(disable_index)
                else:
                    self.change_subtitle_track(disable_index)
            else:
                self.mediaplayer.video_set_spu(-1)
                self.subtitle_combo.setCurrentIndex(-1)

            self._update_subtitles_audio_pane_text()
            self._show_osd("Subtitles: OFF")
            logger.info("Subtitles disabled")
        else:
            self._subtitle_user_override = True
            self._subtitles_user_enabled = True
            target_index: int | None = None
            if self.last_selected_subtitle_track_identifier is not None:
                matched_index = self.subtitle_combo.findData(
                    self.last_selected_subtitle_track_identifier
                )
                if matched_index in available_subtitle_indices:
                    target_index = matched_index

            if target_index is None:
                english_indices = [
                    index
                    for index in available_subtitle_indices
                    if "english" in self.subtitle_combo.itemText(index).lower()
                ]
                if english_indices:
                    excluded_words = ["forced", "signs", "songs"]
                    preferred_indices = [
                        index
                        for index in english_indices
                        if not any(
                            word in self.subtitle_combo.itemText(index).lower()
                            for word in excluded_words
                        )
                    ]
                    target_index = (
                        preferred_indices[0]
                        if preferred_indices
                        else english_indices[0]
                    )
                else:
                    target_index = available_subtitle_indices[0]

            selected_track_identifier = self.subtitle_combo.itemData(target_index)
            if selected_track_identifier is not None:
                self.last_selected_subtitle_track_identifier = selected_track_identifier

            if self.subtitle_combo.currentIndex() != target_index:
                self.subtitle_combo.setCurrentIndex(target_index)
            else:
                self.change_subtitle_track(target_index)

            self._update_subtitles_audio_pane_text()
            track_name = self.subtitle_combo.itemText(target_index)
            if track_name and "disable" not in track_name.lower():
                self._show_osd(f"Subtitles: ON ({track_name})")
            else:
                self._show_osd("Subtitles: ON")
            logger.info(
                f"Subtitles enabled: {track_name} (ID: {selected_track_identifier})"
            )

    def toggle_captions(self) -> None:
        """Alias for toggle_subtitles."""
        self.toggle_subtitles()

    def _update_stats(self) -> None:
        if not self.mediaplayer or self.stats_overlay.isHidden():
            return

        self.stats_overlay.raise_()
        media = self.mediaplayer.get_media()
        if not media:
            return

        stats = vlc.MediaStats()
        if media.get_stats(stats):
            # Resolution & FPS
            size = self.mediaplayer.video_get_size(0)
            width, height = size if size and len(size) == 2 else (0, 0)
            fps = self.mediaplayer.get_fps()

            # Calculate bitrates in Mbps
            in_br = (stats.input_bitrate * 8) / 1024.0
            demux_br = (stats.demux_bitrate * 8) / 1024.0

            text = (
                f"<b>Playback Information</b><br/>"
                f"Resolution: {width}x{height}<br/>"
                f"Frame Rate: {fps:.2f} fps<br/>"
                f"Input Bitrate: {in_br:.2f} Mbps<br/>"
                f"Demux Bitrate: {demux_br:.2f} Mbps<br/>"
                f"Video Decoded: {stats.decoded_video}<br/>"
                f"Frames Displayed: {stats.displayed_pictures}<br/>"
                f"Frames Lost: <font color='{'red' if stats.lost_pictures > 0 else 'white'}'>{stats.lost_pictures}</font><br/>"
                f"Audio Decoded: {stats.decoded_audio}<br/>"
                f"Audio Buffers Lost: <font color='{'red' if stats.lost_abuffers > 0 else 'white'}'>{stats.lost_abuffers}</font>"
            )
            self.stats_label.setText(text)
            self.stats_overlay.adjustSize()

    def update_ui(self) -> None:
        if not self.mediaplayer.get_media():
            return

        # Check if VLC playback has ended naturally
        try:
            if self.mediaplayer.get_state() == vlc.State.Ended:
                self._handle_playback_finished()
                return
        except AttributeError, ImportError:
            pass

        # Update seek bar
        pos = self.mediaplayer.get_position()
        self.seek_slider.setValue(int(pos * 1000))
        self.fs_seek_slider.setValue(int(pos * 1000))

        # Update stats if visible
        self._update_stats()

        # Update time label
        curr_time = self.mediaplayer.get_time() // 1000
        duration = self.mediaplayer.get_length() // 1000

        if duration > 0:
            time_text = (
                f"{self._format_time(curr_time)} / {self._format_time(duration)}"
            )
            self.time_label.setText(time_text)
            self.fs_time_label.setText(time_text)

            # Update our new labels
            if hasattr(self, "elapsed_label"):
                self.elapsed_label.setText(self._format_time(curr_time))
            if hasattr(self, "duration_label"):
                self.duration_label.setText(self._format_time(duration))
            if hasattr(self, "fs_elapsed_label"):
                self.fs_elapsed_label.setText(self._format_time(curr_time))
            if hasattr(self, "fs_duration_label"):
                self.fs_duration_label.setText(self._format_time(duration))

            is_currently_playing = bool(
                self.mediaplayer and self.mediaplayer.is_playing()
            )

            if (
                is_currently_playing
                and self.current_media_path
                and not self.is_watched_marked
                and curr_time > 60
                and (curr_time - self._last_checkpoint_seconds >= 30)
            ):
                self._last_checkpoint_seconds = int(curr_time)
                self._save_playback_position_async(
                    self.current_media_path, int(curr_time)
                )
                self.playback_position_updated.emit(
                    self.current_media_path, int(curr_time)
                )

            # Show next episode popup if playback reaches 98% watched and a next episode exists
            if (
                config.enable_next_episode_popup
                and not self.next_episode_popup_shown
                and self.next_episode_info is not None
                and self.next_episode_info.get("path")
                and (curr_time / duration) >= 0.98
            ):
                self.show_next_episode_popup()

    def show_next_episode_popup(self) -> None:
        """Shows the next episode popup overlay with next episode details."""
        if not self.next_episode_info or not self.next_episode_info.get("path"):
            return

        self.next_episode_popup_shown = True
        logger.info(f"Showing next episode popup overlay: {self.next_episode_info}")

        title: str = self.next_episode_info.get("title") or "Unknown Title"
        season: str = self.next_episode_info.get("season") or "Unknown Season"
        episode_number: Any | None = self.next_episode_info.get("episode_number")
        poster_path: str = self.next_episode_info.get("poster_path") or ""

        # Load poster if path exists
        if poster_path and os.path.exists(poster_path):
            from PySide6.QtGui import QPixmap

            pixmap = QPixmap(poster_path)
            if not pixmap.isNull():
                self.popup_thumbnail_label.setPixmap(pixmap)
            else:
                self.popup_thumbnail_label.setText("No Image")
        else:
            self.popup_thumbnail_label.setText("No Image")

        episode_string: str = (
            f"Episode {episode_number}"
            if episode_number is not None
            else "Next Episode"
        )
        info_text: str = f'{season}, {episode_string}\n"{title}"'
        self.popup_info_label.setText(info_text)
        self.popup_title_label.setText(title.upper())

        if self.window().isFullScreen():
            self.setCursor(Qt.CursorShape.ArrowCursor)

        self.next_episode_popup_frame.show()
        self.next_episode_popup_frame.raise_()
        self._reposition_overlays()

    def ignore_next_episode(self) -> None:
        """Dismisses the next episode popup overlay and continues playing."""
        logger.info("User ignored the next episode popup")
        self.next_episode_popup_frame.hide()
        self.setFocus()

    def play_next_episode(self) -> None:
        """Plays the next episode immediately, preserving fullscreen state."""
        logger.info("User requested to play the next episode immediately")
        next_episode_path: str | None = (
            self.next_episode_info.get("path") if self.next_episode_info else None
        )
        self.next_episode_popup_frame.hide()

        if self.current_media_path:
            self._mark_as_watched()
            self._save_playback_position_async(self.current_media_path, 0)

        self.is_transitioning_to_next = True
        try:
            self.stop()
            if next_episode_path:
                resolved_next_path = next_episode_path
                if (
                    hasattr(self, "controller")
                    and self.controller is not None
                    and hasattr(self.controller, "resolve_playback_path")
                ):
                    resolved_candidate = self.controller.resolve_playback_path(
                        next_episode_path
                    )
                    if isinstance(resolved_candidate, str):
                        resolved_next_path = resolved_candidate
                if resolved_next_path != next_episode_path:
                    self.play_video(
                        resolved_next_path, canonical_media_path=next_episode_path
                    )
                else:
                    self.play_video(resolved_next_path)
        finally:
            self.is_transitioning_to_next = False

    def _format_time(self, seconds: int) -> str:
        m, s = divmod(seconds, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def _save_playback_position_async(
        self, media_path: str, position_seconds: int
    ) -> None:
        """Persist playback position to database asynchronously off the UI thread."""
        if not media_path:
            return

        async def run_save_playback_position_task() -> None:
            await run_in_executor(
                db.update_episode_playback_position, media_path, position_seconds
            )

        task_name = f"save_playback_position_{uuid.uuid4().hex}"
        self.async_task_manager.create_task(
            run_save_playback_position_task(), name=task_name
        )

    def _mark_as_watched(self) -> None:
        if self.current_media_path:
            logger.info(f"Marking as watched: {self.current_media_path}")
            db.update_episode_watched_status(self.current_media_path, True)
            self.is_watched_marked = True
            self.watched_marked.emit(self.current_media_path)

    def _cleanup_cache(self) -> None:
        cache_dir = Path(config.cache_directory)
        if not cache_dir.exists():
            return

        try:
            current_time = time.time()
            # 1. Delete files older than 24 hours
            for file_path in cache_dir.iterdir():
                if file_path.is_file():
                    try:
                        if current_time - file_path.stat().st_mtime > 86400:
                            logger.info(
                                f"Deleting cached file older than 24 hours: {file_path}"
                            )
                            file_path.unlink()
                            if self.cached_file_path == str(file_path):
                                self.cached_file_path = None
                    except Exception:
                        logger.exception(
                            f"Error checking or deleting old cache file {file_path}"
                        )

            # 2. Enforce maximum cache size
            max_size_bytes = config.max_cache_size_gb * 1024 * 1024 * 1024
            cached_files = []
            total_size_bytes = 0
            for file_path in cache_dir.iterdir():
                if file_path.is_file():
                    try:
                        file_status = file_path.stat()
                        cached_files.append(
                            (file_status.st_mtime, file_status.st_size, file_path)
                        )
                        total_size_bytes += file_status.st_size
                    except Exception:
                        logger.exception(f"Error stating cache file {file_path}")

            if total_size_bytes > max_size_bytes:
                cached_files.sort(key=lambda item: item[0])
                for _modification_time, file_size, file_path in cached_files:
                    if total_size_bytes <= max_size_bytes:
                        break
                    try:
                        logger.info(
                            f"Deleting cached file to free space (cache exceeds max size): {file_path}"
                        )
                        file_path.unlink()
                        total_size_bytes -= file_size
                        if self.cached_file_path == str(file_path):
                            self.cached_file_path = None
                    except Exception:
                        logger.exception(
                            f"Error deleting cache file {file_path} for size enforcement"
                        )

        except Exception:
            logger.exception("Error during cache cleanup")

    def on_back_clicked(self) -> None:
        self.stop()
        self.back_requested.emit()

    @Slot()
    def _handle_playback_finished(self) -> None:
        """Handles the end of playback on the UI thread."""
        self._is_playback_finished = True
        self.stop()
        self.back_requested.emit()

    def closeEvent(self, event: Any) -> None:
        self.stop()
        super().closeEvent(event)
