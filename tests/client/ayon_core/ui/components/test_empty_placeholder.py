"""Tests for AYEmptyPlaceholder."""

from __future__ import annotations

from qtpy.QtGui import QColor, QFontInfo
from qtpy.QtWidgets import QGridLayout, QWidget

from widget_test import WidgetTest
from ayon_core.ui.components import AYEmptyPlaceholder
from ayon_core.ui.components.container import AYContainer

Variants = AYEmptyPlaceholder.Variants


class EmptyPlaceholderTest(WidgetTest):
    """Tests AYEmptyPlaceholder across all variants."""

    size = (720, 520)
    tolerance = 0.0

    def build(self) -> QWidget:
        root = AYContainer(layout=AYContainer.Layout.VBox)
        grid = QGridLayout()
        root.layout().addLayout(grid)
        cases = (
            (Variants.Default, "No versions or products found", "info"),
            (Variants.Muted, "Select a folder to show its versions", "info"),
            (Variants.Compact, "No workfiles", "home_repair_service"),
            (
                Variants.Compact_Muted,
                "Select a task to see its workfiles",
                "home_repair_service",
            ),
        )
        for idx, (variant, text, icon) in enumerate(cases):
            grid.addWidget(
                AYEmptyPlaceholder(text, icon=icon, variant=variant),
                idx // 2,
                idx % 2,
            )
        return root


def _show(qtbot, widget, width=300, height=300):
    qtbot.addWidget(widget)
    widget.resize(width, height)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


def test_text_size_follows_variant(qtbot):
    placeholder = _show(qtbot, AYEmptyPlaceholder("No workfiles"))
    label = placeholder._label
    # Label size is in points, Qt 5 rounds the pixel size up
    assert abs(QFontInfo(label.font()).pixelSize() - 22) <= 1

    placeholder.set_variant(Variants.Compact)
    assert abs(QFontInfo(label.font()).pixelSize() - 16) <= 1


def test_long_message_wraps_to_its_height(qtbot):
    placeholder = _show(
        qtbot,
        AYEmptyPlaceholder(
            "Select a folder to show its versions and products",
            variant=Variants.Compact,
        ),
        width=160,
    )
    label = placeholder._label
    qtbot.waitUntil(
        lambda: label.height() >= 2 * label.fontMetrics().lineSpacing()
    )
    assert label.width() <= placeholder.width()


def test_muted_icon_has_no_circle(qtbot):
    placeholder = _show(qtbot, AYEmptyPlaceholder("Select a project"))
    icon_widget = placeholder._icon_widget
    # Inside of the circle, left of the icon
    point = (3, icon_widget.height() // 2)

    image = icon_widget.grab().toImage()
    assert image.pixelColor(*point) == QColor("#384956")

    placeholder.set_variant(Variants.Muted)
    image = icon_widget.grab().toImage()
    # Same as the corner, which is outside of the circle
    assert image.pixelColor(*point) == image.pixelColor(0, 0)
