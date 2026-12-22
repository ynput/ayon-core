"""Switch between a few named options."""

from __future__ import annotations

from typing import Sequence

from qtpy import QtWidgets
from qtpy.QtCore import QSize, Signal

from .buttons import AYButton
from .frame import AYFrame
from .layouts import AYHBoxLayout


class _Segment(AYButton):
    """Smaller button, to have the control as high as other inputs."""

    def __init__(self, text: str, parent: QtWidgets.QWidget) -> None:
        super().__init__(
            text,
            parent=parent,
            variant=AYButton.Variants.Row_Action,
            checkable=True,
        )
        self.toggled.connect(self._on_toggled)

    def sizeHint(self) -> QSize:
        return super().sizeHint() + QSize(4, -6)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _on_toggled(self, checked: bool) -> None:
        # There is no variant with the colors of both states
        self.set_variant(
            AYButton.Variants.Nav if checked else AYButton.Variants.Row_Action
        )


class AYSegmentedControl(AYFrame):
    """Options shown next to each other, exactly one of them is selected.

    Desktop counterpart of the frontend 'TableGridSwitch'.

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
        super().__init__(parent, variant=AYFrame.Variants.High_Dark)

        layout = AYHBoxLayout(self, margin=2, spacing=4)
        # Makes the buttons exclusive
        group = QtWidgets.QButtonGroup(self)
        buttons = {}
        for value, label in options:
            button = _Segment(label, self)
            button.setChecked(not buttons)
            group.addButton(button)
            layout.addWidget(button)
            buttons[value] = button

        group.buttonToggled.connect(self._on_button_toggled)

        self._buttons: dict[str, AYButton] = buttons

    def value(self) -> str:
        """Value of the selected option."""
        return next(
            value
            for value, button in self._buttons.items()
            if button.isChecked()
        )

    def set_value(self, value: str) -> None:
        """Select option by its value."""
        self._buttons[value].setChecked(True)

    def _on_button_toggled(
        self, _button: QtWidgets.QAbstractButton, checked: bool
    ) -> None:
        # Previously selected button is toggled too
        if checked:
            self.value_changed.emit(self.value())
