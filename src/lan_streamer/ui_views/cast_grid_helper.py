"""Shared cast-card grid helpers for SeriesDetailView and MovieDetailView."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QLayout, QVBoxLayout

if TYPE_CHECKING:
    from collections.abc import Callable


def clear_layout_widgets(layout: QLayout) -> None:
    """Remove and schedule deletion for all widgets in *layout*."""
    while layout.count():
        item = layout.takeAt(0)
        if item is not None:
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


def build_cast_card(
    cast_entry: dict[str, Any],
    *,
    card_size: tuple[int, int],
    photo_size: int,
    card_style: str,
    photo_style: str,
    name_style: str,
    subtitle_style: str,
    include_role_fallback: bool,
    click_handler_factory: Callable[[Any], Any],
) -> QFrame:
    """Build a styled cast member card widget with photo, name, and subtitle."""
    person_database_identifier = cast_entry["person_id"]
    person_name = cast_entry["name"]
    profile_path = cast_entry["profile_path"]
    character = cast_entry.get("character")
    role = cast_entry.get("role")

    card = QFrame()
    card.setFrameShape(QFrame.Shape.StyledPanel)
    card.setFixedSize(*card_size)
    card.setStyleSheet(card_style)

    card_layout = QVBoxLayout(card)
    card_layout.setSpacing(4)
    card_layout.setContentsMargins(4, 4, 4, 4)

    photo = QLabel()
    photo.setFixedSize(photo_size, photo_size)
    photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
    if profile_path and Path(profile_path).is_file():
        pixmap = QPixmap(profile_path)
        if not pixmap.isNull():
            scaled_pixmap = pixmap.scaled(
                photo_size,
                photo_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            photo.setPixmap(scaled_pixmap)
        else:
            photo.setText("🎭")
    else:
        photo.setText("🎭")
    photo.setStyleSheet(photo_style)
    card_layout.addWidget(photo, 0, Qt.AlignmentFlag.AlignCenter)

    name_label = QLabel(person_name or "Unknown")
    name_label.setWordWrap(True)
    name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    name_label.setStyleSheet(name_style)
    card_layout.addWidget(name_label)

    subtitle = (
        character or (role.capitalize() if role and role != "actor" else "")
        if include_role_fallback
        else character
    )
    if subtitle:
        character_label = QLabel(subtitle)
        character_label.setWordWrap(True)
        character_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        character_label.setStyleSheet(subtitle_style)
        card_layout.addWidget(character_label)

    if person_database_identifier:
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.mousePressEvent = click_handler_factory(person_database_identifier)

    return card
