"""Scene inventory toolbar buttons that can hide their text."""
from __future__ import annotations

import pytest

from ayon_core.tools.sceneinventory.window import CollapsibleButton


@pytest.mark.parametrize("label_visible", [True, False])
def test_label_width_is_what_showing_the_label_adds(qtbot, label_visible):
    button = CollapsibleButton("Outdated", icon="history")
    qtbot.addWidget(button)
    button.set_label_visible(label_visible)
    button.set_label("Outdated (10)")
    label_width = button.get_label_width()

    button.set_label_visible(False)
    assert button.text() == ""
    icon_width = button.sizeHint().width()

    button.set_label_visible(True)
    assert button.text() == "Outdated (10)"
    assert button.sizeHint().width() - icon_width == label_width > 0
