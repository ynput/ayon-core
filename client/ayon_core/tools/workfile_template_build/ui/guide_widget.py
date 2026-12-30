"""Guide shown next to the placeholders when none is being edited."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.ui.components import AYButton, AYContainer, AYLabel
from ayon_core.ui.components.scroll_area import AYScrollArea

from .utils import (
    HIGHEST_SURFACE_COLOR,
    ON_PRIMARY_COLOR,
    ON_SURFACE_COLOR,
    OUTLINE_COLOR,
    PRIMARY_COLOR,
    get_palette_color,
)

STEP_TODO = "todo"
STEP_ACTIVE = "active"
STEP_DONE = "done"

# Steps of building a template as (title, explanation)
GUIDE_STEPS = (
    (
        "Create placeholders",
        (
            "Open the Create tab and double-click a preset or custom"
            " type to add placeholders to the template."
        ),
    ),
    (
        "Configure and preview",
        (
            "Select a placeholder in Settings to adjust its options"
            " and preview what it will load for the active context."
        ),
    ),
    (
        "Execute or build",
        (
            "Use Execute in the top bar to test placeholders in this"
            " scene, or open the Build tab to import and build from"
            " a saved template."
        ),
    ),
)

ARROW_SIZE = QtCore.QSize(82, 48)
# Vertical position of the arrow tip. Matches the middle of the "Add" button
#   at the top of the placeholders panel next to the guide.
ARROW_TIP_Y = 15
ARROW_HEAD_LENGTH = 9
ARROW_SPACING = 8
STEP_BADGE_SIZE = 22
# Space between the steps of the guide
STEP_SPACING = 14


class _ArrowWidget(QtWidgets.QWidget):
    """Hand drawn arrow that points to the left, at the "Add" button."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(ARROW_SIZE)
        self._color = QtGui.QColor(get_palette_color(PRIMARY_COLOR))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(self._color, 2)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        painter.setPen(pen)

        tail_y = min(self.height() - 6, ARROW_TIP_Y + 24)
        # A swoop with a small loop, drawn from the text on the right
        #   towards the tip on the left.
        point = QtCore.QPointF
        tip = point(3, ARROW_TIP_Y)
        path = QtGui.QPainterPath(
            point(ARROW_SIZE.width() - 2, tail_y)
        )
        path.cubicTo(
            point(70, tail_y), point(58, tail_y), point(55, tail_y - 8)
        )
        path.cubicTo(
            point(52, ARROW_TIP_Y + 7),
            point(62, ARROW_TIP_Y + 1),
            point(65, ARROW_TIP_Y + 9)
        )
        path.cubicTo(
            point(68, ARROW_TIP_Y + 17), point(55, ARROW_TIP_Y + 21),
            point(45, ARROW_TIP_Y + 16)
        )
        # Ends level, so the line comes in straight towards the button
        path.cubicTo(
            point(34, ARROW_TIP_Y + 10), point(26, ARROW_TIP_Y), tip
        )
        painter.drawPath(path)

        # The head is symmetric around the direction the line comes in
        angle = path.angleAtPercent(1.0)
        for offset in (150, -150):
            line = QtCore.QLineF(tip, tip + point(ARROW_HEAD_LENGTH, 0))
            line.setAngle(angle + offset)
            painter.drawLine(line)


class _StepBadge(QtWidgets.QWidget):
    """Number of a step, or a check mark when the step is done."""

    def __init__(
        self, number: int, parent: Optional[QtWidgets.QWidget] = None
    ):
        super().__init__(parent)
        self.setFixedSize(STEP_BADGE_SIZE, STEP_BADGE_SIZE)
        self._number = number
        self._state = STEP_TODO

    def get_state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        if self._state == STEP_ACTIVE:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(get_palette_color(PRIMARY_COLOR)))
            painter.drawEllipse(rect)
            self._draw_number(
                painter, get_palette_color(ON_PRIMARY_COLOR)
            )
            return

        if self._state == STEP_DONE:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(
                QtGui.QColor(get_palette_color(HIGHEST_SURFACE_COLOR))
            )
            painter.drawEllipse(rect)
            pen = QtGui.QPen(
                QtGui.QColor(get_palette_color(ON_SURFACE_COLOR)), 2
            )
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            painter.setPen(pen)
            size = STEP_BADGE_SIZE
            check = QtGui.QPainterPath(QtCore.QPointF(size * 0.3, size * 0.5))
            check.lineTo(size * 0.45, size * 0.65)
            check.lineTo(size * 0.72, size * 0.36)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawPath(check)
            return

        outline_color = get_palette_color(OUTLINE_COLOR)
        painter.setPen(QtGui.QPen(QtGui.QColor(outline_color), 1))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawEllipse(rect)
        self._draw_number(painter, outline_color)

    def _draw_number(self, painter: QtGui.QPainter, color: str) -> None:
        font = QtGui.QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(color))
        painter.drawText(
            self.rect(), QtCore.Qt.AlignCenter, str(self._number)
        )


class _StepsWidget(QtWidgets.QWidget):
    """Numbered steps of the guide with a short explanation each."""

    def __init__(
        self,
        steps: tuple[tuple[str, str], ...],
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(parent)

        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(2)
        layout.setColumnStretch(1, 1)

        badges = []
        row = 0
        for number, (title, text) in enumerate(steps, 1):
            if row:
                layout.setRowMinimumHeight(row, STEP_SPACING)
                row += 1
            badge = _StepBadge(number, self)
            title_label = AYLabel(
                title, parent=self, bold=True, flexible=True
            )
            title_label.setWordWrap(True)
            text_label = AYLabel(
                text, parent=self, dim=True, flexible=True
            )
            text_label.setWordWrap(True)
            layout.addWidget(
                badge, row, 0, 2, 1, QtCore.Qt.AlignTop
            )
            layout.addWidget(title_label, row, 1)
            layout.addWidget(text_label, row + 1, 1)
            badges.append(badge)
            row += 2

        self._badges = badges

    def get_states(self) -> list[str]:
        return [badge.get_state() for badge in self._badges]

    def set_states(self, states: tuple[str, ...]) -> None:
        for badge, state in zip(self._badges, states):
            badge.set_state(state)


class PlaceholderGuideWidget(AYContainer):
    """Guide through building a template, shown when nothing is edited."""

    go_to_create_requested = QtCore.Signal()

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        show_add_pointer: bool = True,
        show_go_to_create: bool = True,
    ):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_spacing=0,
        )

        # --- Scroll container ---
        scroll_area = AYScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarAlwaysOff
        )
        scroll_area.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll_area.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget,"
            " QScrollArea > QWidget > QWidget"
            " { background: transparent; border: none; }"
        )
        scroll_body = AYContainer(
            scroll_area,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=0,
        )
        scroll_body.setContentsMargins(
            0 if show_add_pointer else 10, 0, 8, 8
        )

        # --- Pointer to the "Add" button ---
        pointer_widget = AYContainer(
            scroll_body,
            layout=AYContainer.Layout.HBox,
            layout_spacing=ARROW_SPACING,
        )
        arrow_widget = _ArrowWidget(pointer_widget)
        pointer_label = AYLabel(
            "Start here: add your first placeholder",
            parent=pointer_widget,
            text_color=get_palette_color(PRIMARY_COLOR),
            rel_text_size=1,
        )
        pointer_widget.add_widget(arrow_widget)
        pointer_widget.layout().addWidget(
            pointer_label, 0, QtCore.Qt.AlignBottom
        )
        pointer_widget.addStretch(1)

        # --- Guide ---
        # Texts are aligned with the text next to the arrow when shown.
        content_widget = AYContainer(
            scroll_body,
            layout=AYContainer.Layout.VBox,
            layout_spacing=20,
        )
        if show_add_pointer:
            content_widget.setContentsMargins(
                ARROW_SIZE.width() + ARROW_SPACING, 0, 0, 0
            )
            content_widget.setMaximumWidth(
                ARROW_SIZE.width() + ARROW_SPACING + 480
            )
        else:
            content_widget.setContentsMargins(0, 0, 0, 0)
            content_widget.setMaximumWidth(520)

        header_widget = AYContainer(
            content_widget,
            layout=AYContainer.Layout.VBox,
            layout_spacing=6,
        )
        title_label = AYLabel(
            parent=header_widget, rel_text_size=4, bold=True
        )
        # Word wrapped labels are flexible, otherwise they require width of
        #   the whole text and the wrapped lines are cut off.
        message_label = AYLabel(
            parent=header_widget, dim=True, flexible=True
        )
        message_label.setWordWrap(True)
        header_widget.add_widget(title_label)
        header_widget.add_widget(message_label)

        steps_widget = _StepsWidget(GUIDE_STEPS, content_widget)

        go_to_create_btn = AYButton(
            "Go to Create",
            parent=content_widget,
            variant=AYButton.Variants.Filled,
            icon="add",
            tooltip="Open the Create page to add placeholders.",
        )
        go_to_create_btn.setVisible(False)
        go_to_create_btn.clicked.connect(self.go_to_create_requested)

        content_widget.add_widget(header_widget)
        content_widget.add_widget(go_to_create_btn)
        content_widget.add_widget(steps_widget)

        scroll_body.add_widget(pointer_widget)
        if show_add_pointer:
            scroll_body.layout().addSpacing(24)
        scroll_body.add_widget(content_widget)
        scroll_body.addStretch(1)
        scroll_area.setWidget(scroll_body)
        self.add_widget(scroll_area, stretch=1)

        self._show_add_pointer = show_add_pointer
        self._show_go_to_create = show_go_to_create
        self._pointer_widget = pointer_widget
        self._arrow_widget = arrow_widget
        self._go_to_create_btn = go_to_create_btn
        self._title_label = title_label
        self._message_label = message_label
        self._steps_widget = steps_widget

    def set_guide(self, has_placeholders: bool) -> None:
        """Show the steps of building a template.

        Args:
            has_placeholders (bool): The scene already has placeholders, so
                the first step is done.

        """
        if has_placeholders:
            title = "Select a placeholder"
            message = (
                "Pick a placeholder on the left to change its options and"
                " see what it would do, or add another one."
            )
            states = (STEP_DONE, STEP_ACTIVE, STEP_TODO)
        else:
            title = "Build your first template"
            message = (
                "Placeholders tell AYON what to load or create when an"
                " artist starts a workfile from this template."
            )
            states = (STEP_ACTIVE, STEP_TODO, STEP_TODO)

        self._title_label.setText(title)
        self._message_label.setText(message)
        self._steps_widget.set_states(states)
        self._pointer_widget.setVisible(
            self._show_add_pointer and not has_placeholders
        )
        self._go_to_create_btn.setVisible(
            self._show_go_to_create
            and not self._show_add_pointer
            and not has_placeholders
        )
        self._steps_widget.setVisible(True)

    def set_unavailable(self, title: str, message: str) -> None:
        """Explain why placeholders can't be created.

        Args:
            title (str): Heading of the message.
            message (str): Explanation shown under the heading.

        """
        self._title_label.setText(title)
        self._message_label.setText(message)
        self._pointer_widget.setVisible(False)
        self._go_to_create_btn.setVisible(False)
        self._steps_widget.setVisible(False)
