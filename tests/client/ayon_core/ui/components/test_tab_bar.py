from __future__ import annotations

import pytest
from qtpy import QtCore, QtGui, QtWidgets

from widget_test import WidgetTest
from ayon_core.ui.components import AYButton, AYContainer, AYTabBar


class TabBarTest(WidgetTest):
    """Tests all AYTabBar variants with icons, a badge and a corner button."""

    size = (400, 120)
    tolerance = 0.0

    def build(self) -> QtWidgets.QWidget:
        container = AYContainer(
            layout=AYContainer.Layout.VBox,
            layout_margin=20,
            layout_spacing=12,
        )
        self._bars: list[AYTabBar] = []
        for variant in AYTabBar.Variants:
            bar = AYTabBar(container, variant=variant)
            bar.add_tab("Logs", "logs", icon="subject")
            bar.add_tab("Plugins", "plugins")
            bar.add_tab("Crashed", "crashed", icon="error")
            bar.set_tab_badge("crashed", "2", "#ffc46e", "#16191d")
            bar.add_corner_widget(
                AYButton(
                    parent=bar,
                    variant=AYButton.Variants.Nav,
                    icon="open_in_new",
                )
            )
            container.add_widget(bar)
            self._bars.append(bar)
        return container

    def select_crashed(self) -> None:
        for bar in self._bars:
            bar.set_current_tab("crashed")

    def steps(self):
        return [self.select_crashed]


def _create_bar(qtbot, variant=AYTabBar.Variants.Default):
    bar = AYTabBar(variant=variant)
    qtbot.addWidget(bar)
    bar.add_tab("Logs", "logs")
    bar.add_tab("Plugins", "plugins")
    return bar


@pytest.mark.parametrize("variant", list(AYTabBar.Variants))
def test_click_changes_current_tab(qtbot, variant):
    bar = _create_bar(qtbot, variant)
    changes = []
    bar.tab_changed.connect(lambda old, new: changes.append((old, new)))
    assert bar.current_tab() == "logs"

    logs_btn = bar._buttons_by_identifier["logs"]
    plugins_btn = bar._buttons_by_identifier["plugins"]
    qtbot.mouseClick(plugins_btn, QtCore.Qt.LeftButton)
    assert bar.is_current_tab("plugins")
    assert plugins_btn.isChecked() and not logs_btn.isChecked()

    # Current tab stays checked when clicked again
    qtbot.mouseClick(plugins_btn, QtCore.Qt.LeftButton)
    assert plugins_btn.isChecked()
    assert changes == [("logs", "plugins")]


def test_corner_widget_is_on_the_right(qtbot):
    bar = _create_bar(qtbot)
    corner = QtWidgets.QPushButton("x", bar)
    bar.add_corner_widget(corner)
    bar.add_tab("Crashed", "crashed")
    bar.resize(600, bar.sizeHint().height())
    bar.show()

    crashed_btn = bar._buttons_by_identifier["crashed"]
    assert corner.geometry().right() == bar.rect().right()
    assert crashed_btn.geometry().right() < corner.x()


def test_underline_is_under_current_tab(qtbot):
    bar = _create_bar(qtbot, AYTabBar.Variants.Underline)
    bar.resize(400, bar.sizeHint().height())
    bar.show()
    bar.set_current_tab("plugins")

    image = bar.grab().toImage()
    ratio = image.devicePixelRatio()
    y = image.height() - 1

    def color_under(identifier):
        x = bar._buttons_by_identifier[identifier].geometry().center().x()
        return image.pixelColor(int(x * ratio), y).name()

    style_data = bar._style_data
    current_color = QtGui.QColor(style_data["current-line-color"]).name()
    line_color = QtGui.QColor(style_data["line-color"]).name()
    assert color_under("plugins") == current_color
    assert color_under("logs") == line_color


@pytest.mark.parametrize("variant", list(AYTabBar.Variants))
@pytest.mark.parametrize("parent_has_qss", [False, True])
@pytest.mark.parametrize("icon", [None, "error"])
def test_badge_is_next_to_label(qtbot, variant, parent_has_qss, icon):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    if parent_has_qss:
        parent.setStyleSheet("QPushButton {padding: 0px;}")
    bar = AYTabBar(parent, variant=variant)
    button = bar.add_tab("Logs", "logs", icon=icon)
    layout = QtWidgets.QHBoxLayout(parent)
    layout.addWidget(bar)
    bar.set_tab_badge("logs", "3", "#ff00ff", "#ff00ff")
    parent.show()

    image = button.grab().toImage()
    ratio = image.devicePixelRatio()
    y = image.height() // 2
    # Edge pixel of the badge is blended
    badge_left = next(
        x
        for x in range(image.width())
        if image.pixelColor(x, y).name() == "#ff00ff"
    )
    padding = button._style_data["text-padding"][1]
    label_right = padding + button.fontMetrics().horizontalAdvance("Logs")
    if icon:
        label_right += button._icon_size + 3
    assert label_right + 6 <= badge_left / ratio <= label_right + 8
