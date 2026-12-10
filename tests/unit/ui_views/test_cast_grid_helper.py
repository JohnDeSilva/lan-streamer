"""Unit tests for shared cast_grid_helper UI components."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from lan_streamer.ui_views.cast_grid_helper import build_cast_card, clear_layout_widgets

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def test_clear_layout_widgets_removes_all_children(qtbot: QtBot) -> None:
    container = QWidget()
    qtbot.addWidget(container)
    layout = QHBoxLayout(container)
    layout.addWidget(QLabel("one"))
    layout.addWidget(QLabel("two"))
    assert layout.count() == 2

    clear_layout_widgets(layout)
    assert layout.count() == 0


def test_build_cast_card_renders_labels_role_fallback_and_click(qtbot: QtBot) -> None:
    clicked: list[int] = []
    card = build_cast_card(
        {
            "person_id": 7,
            "name": "Jane Doe",
            "profile_path": "",
            "character": "",
            "role": "director",
        },
        card_size=(116, 178),
        photo_size=72,
        card_style="background: #111;",
        photo_style="background: #222;",
        name_style="color: #fff;",
        subtitle_style="color: #aaa;",
        include_role_fallback=True,
        click_handler_factory=lambda pid: lambda _event: clicked.append(pid),
    )
    qtbot.addWidget(card)

    labels = [label.text() for label in card.findChildren(QLabel)]
    assert "🎭" in labels
    assert "Jane Doe" in labels
    assert "Director" in labels
    assert card.cursor().shape() == Qt.CursorShape.PointingHandCursor
    card.mousePressEvent(None)  # type: ignore[arg-type]
    assert clicked == [7]
