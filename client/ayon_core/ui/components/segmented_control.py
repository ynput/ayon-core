"""Switch between a few named options."""

from __future__ import annotations

from typing import Sequence

from qtpy import QtWidgets
from qtpy.QtCore import Signal

from .buttons import AYButton
from .frame import AYFrame
from .layouts import AYHBoxLayout


class AYSegmentedControl(AYFrame):
    """Options shown next to each other, exactly one of them is selected.

    Args:
        options: Value and label of each option, the first is selected.
        parent: Parent widget.
    """

    value_changed = Signal(str)

    def __init__(
        self,
        options: Sequence[tuple[str, str]],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent, variant=AYFrame.Variants.Low)

        layout = AYHBoxLayout(self, margin=0, spacing=0)
        # Makes the buttons exclusive
        group = QtWidgets.QButtonGroup(self)
        buttons = {}
        for value, label in options:
            button = AYButton(
                label,
                parent=self,
                variant=AYButton.Variants.Nav,
                checkable=True,
            )
            button.setChecked(not buttons)
            group.addButton(button)
            layout.addWidget(button)
            buttons[value] = button

        group.buttonToggled.connect(self._on_button_toggled)

        self._group = group
        self._buttons: dict[str, AYButton] = buttons

    def value(self) -> str:
        """Value of the selected option."""
        for value, button in self._buttons.items():
            if button.isChecked():
                return value
        raise ValueError("Nothing is selected")

    def set_value(self, value: str) -> None:
        """Select option by its value."""
        self._buttons[value].setChecked(True)

    def _on_button_toggled(
        self, _button: QtWidgets.QAbstractButton, checked: bool
    ) -> None:
        # Previously selected button is toggled too
        if checked:
            self.value_changed.emit(self.value())
