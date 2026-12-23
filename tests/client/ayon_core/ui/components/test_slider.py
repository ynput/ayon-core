"""Visual regression tests for AYSlider."""

from __future__ import annotations

from qtpy import QtCore
from qtpy.QtWidgets import QWidget

from widget_test import WidgetTest
from ayon_core.ui.components.slider import AYSlider
from ayon_core.ui.components.container import AYContainer


class SliderTest(WidgetTest):
    """Tests AYSlider with default, disabled, and stepped variants."""

    size = (420, 260)
    tolerance = 0.0

    def build(self) -> QWidget:
        root = AYContainer(
            layout=AYContainer.Layout.VBox,
            layout_margin=20,
            layout_spacing=10,
        )

        # Default slider matching the mockup.
        self._grid_size = AYSlider(
            label="Grid size",
            value=220,
            minimum=0,
            maximum=500,
            step=1,
        )
        root.add_widget(self._grid_size)

        # Disabled state.
        self._disabled = AYSlider(
            label="Opacity (disabled)",
            value=50,
            minimum=0,
            maximum=100,
        )
        self._disabled.setEnabled(False)
        root.add_widget(self._disabled)

        # Stepped slider.
        self._stepped = AYSlider(
            label="Step 10",
            value=30,
            minimum=0,
            maximum=100,
            step=10,
        )
        root.add_widget(self._stepped)

        # min position.
        self._min_pos = AYSlider(
            label="Min position",
            value=0,
            minimum=0,
            maximum=100,
            step=10,
        )
        root.add_widget(self._min_pos)

        # max position.
        self._max_pos = AYSlider(
            label="Max position",
            value=100,
            minimum=0,
            maximum=100,
            step=10,
        )
        root.add_widget(self._max_pos)
        root.addStretch()

        return root

    def set_value_min(self) -> None:
        self._grid_size.setValue(0)

    def set_value_max(self) -> None:
        self._grid_size.setValue(500)

    def disable_stepped(self) -> None:
        self._stepped.setEnabled(False)

    def steps(self):
        return [
            self.set_value_min,
            self.set_value_max,
            self.disable_stepped,
        ]


def test_drag_sets_value_and_commits_on_release(qtbot):
    slider = AYSlider(value=24, minimum=20, maximum=60, step=2)
    qtbot.addWidget(slider)
    slider.resize(200, 40)
    slider.show()
    qtbot.waitExposed(slider)
    bar = slider._bar
    y = bar.height() // 2
    changed = []
    committed = []
    slider.value_changed.connect(changed.append)
    slider.value_committed.connect(committed.append)

    qtbot.mousePress(
        bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(bar.width() // 2, y)
    )
    assert slider.value() == 40
    qtbot.mouseMove(bar, QtCore.QPoint(bar.width() - 1, y))
    assert slider.value() == 60
    assert committed == []

    qtbot.mouseRelease(bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(0, y))
    assert changed == [40, 60]
    assert committed == [60]
