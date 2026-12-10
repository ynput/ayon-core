"""Visual regression and behavioral tests for AYCheckBox."""

from __future__ import annotations

from qtpy.QtWidgets import QWidget

from widget_test import WidgetTest
from ayon_core.ui.components.check_box import AYCheckBox
from ayon_core.ui.components.container import AYContainer


class CheckBoxTest(WidgetTest):
    """Tests all AYCheckBox variants across checked/unchecked states."""

    size = (400, 300)
    tolerance = 0.0

    def build(self) -> QWidget:
        container = AYContainer(
            layout=AYContainer.Layout.VBox,
            layout_margin=20,
            layout_spacing=12,
        )
        self._checkboxes: list[AYCheckBox] = []
        for variant in AYCheckBox.Variants:
            cb = AYCheckBox(f"{variant.name} Checkbox", variant=variant)
            container.add_widget(cb)
            self._checkboxes.append(cb)
        return container

    def check_all(self) -> None:
        for cb in self._checkboxes:
            cb.setChecked(True)

    def uncheck_all(self) -> None:
        for cb in self._checkboxes:
            cb.setChecked(False)

    def wait_loaded(self, qtbot) -> None:
        # Let the toggle animation finish before the snapshot is taken.
        qtbot.waitUntil(
            lambda: not any(cb.is_animating() for cb in self._checkboxes)
        )

    def steps(self):
        return [self.check_all, self.uncheck_all]


def test_paints_state_set_with_blocked_signals(qtbot):
    """Toggle shows the check state even when 'toggled' was blocked."""
    expected = AYCheckBox()
    qtbot.addWidget(expected)
    expected.setChecked(True)
    expected.show()

    checkbox = AYCheckBox()
    qtbot.addWidget(checkbox)
    checkbox.show()
    checkbox.blockSignals(True)
    checkbox.setChecked(True)
    checkbox.blockSignals(False)

    assert checkbox.size() == expected.size()
    assert checkbox.grab().toImage() == expected.grab().toImage()


def test_toggle_progress_follows_state_set_with_blocked_signals(qtbot):
    """Toggle position follows a blocked change without a repaint and the
    next toggle animates from the drawn position."""
    checkbox = AYCheckBox()
    qtbot.addWidget(checkbox)
    checkbox.show()

    checkbox.blockSignals(True)
    checkbox.setChecked(True)
    checkbox.blockSignals(False)
    assert checkbox.toggle_progress == 1.0

    checkbox.setChecked(False)
    assert checkbox.is_animating()
    assert checkbox.toggle_progress == 1.0
    qtbot.waitUntil(lambda: not checkbox.is_animating())
    assert checkbox.toggle_progress == 0.0
