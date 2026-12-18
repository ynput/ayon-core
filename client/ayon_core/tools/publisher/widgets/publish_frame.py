from __future__ import annotations

import typing

from qtpy import QtWidgets, QtCore, QtGui
from qtmaterialsymbols import get_icon

from ayon_core.style import get_objected_colors
from ayon_core.ui.components import (
    AYButton,
    AYLabel,
)
from ayon_core.ui.style_types import get_ayon_style

from .widgets import (
    StopBtn,
    ResetBtn,
    ValidateBtn,
    PublishBtn,
    PublishReportBtn,
)

if typing.TYPE_CHECKING:
    from ayon_core.tools.publisher.abstract import (
        AbstractPublisherFrontend,
        PublishDebugState,
        UIFailInfo,
    )


def _mix_color(
    color_a: QtGui.QColor, color_b: QtGui.QColor, ratio: float
) -> QtGui.QColor:
    return QtGui.QColor.fromRgbF(
        *(
            a + (b - a) * ratio
            for a, b in zip(color_a.getRgbF(), color_b.getRgbF())
        )
    )


def _plural(count: int, word: str) -> str:
    if count == 1:
        return f"{count} {word}"
    return f"{count} {word}s"


# Icon and icon color token for each publish state
# - warning uses 'publisher' color from style data like report cards
_STATE_ICONS = {
    0: ("check_circle", "--md-sys-color-tertiary-dark"),
    1: ("error", "--md-sys-color-error-dark"),
    3: ("progress_activity", "--md-sys-color-primary-dark"),
    4: ("pause_circle", "--md-sys-color-on-surface-variant-dark"),
    5: ("check_circle", "--md-sys-color-tertiary-dark"),
    6: ("check_circle", "warning"),
}

# State with spinning icon
_BUSY_STATE = 3
# Frames of one spin of the icon
_BUSY_FRAMES = 36


def _get_spin_frames(icon_name: str, color: str) -> list[QtGui.QIcon]:
    """Icon rotated around its center by an equal step in each frame."""
    source = get_icon(icon_name, color=color).pixmap(64, 64)
    dpr = source.devicePixelRatio()
    center = QtCore.QPointF(
        source.width() / dpr / 2, source.height() / dpr / 2
    )
    frames = []
    for idx in range(_BUSY_FRAMES):
        pixmap = QtGui.QPixmap(source.size())
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.translate(center)
        painter.rotate(360 * idx / _BUSY_FRAMES)
        painter.translate(-center)
        painter.drawPixmap(0, 0, source)
        painter.end()
        frames.append(QtGui.QIcon(pixmap))
    return frames


# Background and text color tokens of states that fill the whole frame
# - crash and validation use 'publisher' colors from style data
_STATE_FILLS = {
    0: ("--md-sys-color-tertiary-dark", "--md-sys-color-on-tertiary-dark"),
    1: ("crash", "--md-ref-palette-error5"),
    2: ("warning", "--md-sys-color-on-warning-dark"),
    3: ("--md-ref-palette-primary90", "--md-ref-palette-primary10"),
}


class _StatusFrame(QtWidgets.QWidget):
    """Bottom sheet filled with the color of the publish state."""

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self._fill_color = QtGui.QColor(
            get_ayon_style().model.palette()[
                "--md-sys-color-surface-container-high-dark"
            ]
        )

    def set_fill_color(self, color: QtGui.QColor) -> None:
        self._fill_color = color
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), self._fill_color)


class PublishFrame(QtWidgets.QWidget):
    """Frame showed during publishing.

    Shows all information related to publishing. Contains validation error
    widget which is showed if only validation error happens during validation.

    Processing layer is default layer. Validation error layer is shown if only
    validation exception is raised during publishing. Report layer is available
    only when publishing process is stopped and must be manually triggered to
    change into that layer.

    +------------------------------------------------------------------------+
    | <Main label> <Message> <Plugin label>                 <Instance label> |
    | (####                     <Progress bar>                             ) |
    | <Report>                 <Show report><Reset><Stop><Validate><Publish> |
    +------------------------------------------------------------------------+
    """

    details_page_requested = QtCore.Signal()
    report_page_requested = QtCore.Signal()

    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        borders: int,
        parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        # Bottom part of widget where process and callback buttons are showed
        content_frame = _StatusFrame(self)

        top_content_widget = QtWidgets.QWidget(content_frame)

        # Current state with currently processed plugin and instance
        status_widget = QtWidgets.QWidget(top_content_widget)
        main_label = AYLabel(parent=status_widget, bold=True)
        message_label_top = AYLabel(
            parent=status_widget,
            elide_mode=QtCore.Qt.ElideRight,
        )
        plugin_label = AYLabel(parent=status_widget)
        instance_label = AYLabel(parent=status_widget)

        status_layout = QtWidgets.QHBoxLayout(status_widget)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)
        status_layout.addWidget(main_label, 0)
        status_layout.addWidget(message_label_top, 1)
        status_layout.addWidget(plugin_label, 0)
        status_layout.addWidget(instance_label, 0)

        # Progress bar showing progress of publishing
        progress_bar = QtWidgets.QProgressBar(top_content_widget)
        progress_bar.setObjectName("PublishProgressBar")

        top_content_layout = QtWidgets.QVBoxLayout(top_content_widget)
        top_content_layout.setContentsMargins(0, 0, 0, 0)
        top_content_layout.setSpacing(6)
        top_content_layout.addWidget(status_widget)
        top_content_layout.addWidget(progress_bar)

        # Publishing buttons to stop, reset or trigger publishing
        footer_widget = QtWidgets.QWidget(content_frame)

        report_btn = PublishReportBtn(footer_widget)

        shrunk_main_label = AYLabel(parent=footer_widget, bold=True)
        shrunk_main_label.setAlignment(
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft
        )
        shrunk_message_label = AYLabel(
            parent=footer_widget, elide_mode=QtCore.Qt.ElideRight
        )

        show_report_btn = AYButton("Show report", parent=footer_widget)
        reset_btn = ResetBtn(footer_widget)
        stop_btn = StopBtn(footer_widget)
        validate_btn = ValidateBtn(footer_widget)
        publish_btn = PublishBtn(footer_widget)

        show_report_btn.setVisible(False)
        # Keep buttons on the same place as in window footer
        stop_size_policy = stop_btn.sizePolicy()
        stop_size_policy.setRetainSizeWhenHidden(True)
        stop_btn.setSizePolicy(stop_size_policy)
        stop_btn.setVisible(False)
        validate_btn.setEnabled(False)

        # Same icons as buttons of crash page
        report_btn.add_action("Go to details", "go_to_report", "arrow_forward")
        report_btn.add_action("Copy report", "copy_report", "content_copy")
        report_btn.add_action("Export report", "export_report", "download")

        # Footer on info frame layout
        footer_layout = QtWidgets.QHBoxLayout(footer_widget)
        footer_layout.setSpacing(4)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.addWidget(report_btn, 0)
        footer_layout.addSpacing(4)
        footer_layout.addWidget(shrunk_main_label, 0)
        footer_layout.addSpacing(4)
        footer_layout.addWidget(shrunk_message_label, 1)
        footer_layout.addWidget(show_report_btn, 0)
        footer_layout.addWidget(stop_btn, 0)
        footer_layout.addWidget(reset_btn, 0)
        footer_layout.addWidget(validate_btn, 0)
        footer_layout.addWidget(publish_btn, 0)

        # Info frame content
        content_layout = QtWidgets.QVBoxLayout(content_frame)
        content_layout.setContentsMargins(borders, borders, borders, borders)
        content_layout.setSpacing(6)

        content_layout.addWidget(top_content_widget)
        content_layout.addWidget(footer_widget)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(content_frame)

        shrunk_anim = QtCore.QVariantAnimation()
        shrunk_anim.setDuration(140)
        shrunk_anim.setEasingCurve(QtCore.QEasingCurve.InOutQuad)

        # Fade between state colors so a quick validation does not flash
        color_anim = QtCore.QVariantAnimation(self)
        color_anim.setDuration(300)
        color_anim.setStartValue(0.0)
        color_anim.setEndValue(1.0)
        color_anim.setEasingCurve(QtCore.QEasingCurve.InOutQuad)

        # Spins state icon while publishing is in progress
        busy_anim = QtCore.QVariantAnimation(self)
        busy_anim.setDuration(1000)
        busy_anim.setStartValue(0)
        busy_anim.setEndValue(_BUSY_FRAMES)
        busy_anim.setLoopCount(-1)

        # Force translucent background for widgets
        for widget in (
            self,
            top_content_widget,
            footer_widget,
            status_widget,
        ):
            widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        report_btn.triggered.connect(self._on_report_triggered)
        show_report_btn.clicked.connect(self.report_page_requested)
        reset_btn.clicked.connect(self._on_reset_clicked)
        stop_btn.clicked.connect(self._on_stop_clicked)
        validate_btn.clicked.connect(self._on_validate_clicked)
        publish_btn.clicked.connect(self._on_publish_clicked)

        shrunk_anim.valueChanged.connect(self._on_shrunk_anim)
        shrunk_anim.finished.connect(self._on_shrunk_anim_finish)
        color_anim.valueChanged.connect(self._on_color_anim)
        busy_anim.valueChanged.connect(self._on_busy_anim)

        controller.register_event_callback(
            "publish.reset.finished", self._on_publish_reset
        )
        controller.register_event_callback(
            "publish.process.started", self._on_publish_start
        )
        controller.register_event_callback(
            "publish.has_validated", self._on_publish_validated
        )
        controller.register_event_callback(
            "publish.process.stopped", self._on_publish_stop
        )

        controller.register_event_callback(
            "publish.process.instance.changed", self._on_instance_change
        )
        controller.register_event_callback(
            "publish.process.plugin.changed", self._on_plugin_change
        )

        self._shrunk_anim = shrunk_anim
        self._color_anim = color_anim
        self._busy_anim = busy_anim
        self._busy_frames: list[QtGui.QIcon] = []

        self._controller: AbstractPublisherFrontend = controller

        self._content_frame = content_frame
        self._content_layout = content_layout
        self._top_content_layout = top_content_layout
        self._top_content_widget = top_content_widget

        self._main_label = main_label
        self._message_label_top = message_label_top

        self._instance_label = instance_label
        self._plugin_label = plugin_label

        self._progress_bar = progress_bar

        self._shrunk_main_label = shrunk_main_label
        self._shrunk_message_label = shrunk_message_label
        self._show_report_btn = show_report_btn
        self._reset_btn = reset_btn
        self._stop_btn = stop_btn
        self._validate_btn = validate_btn
        self._publish_btn = publish_btn

        self._main_text = ""
        self._message_text = ""
        self._state_icon = ("", "")
        # Fill, text and secondary text colors shown now and animated to
        self._colors: tuple[QtGui.QColor, ...] | None = None
        self._colors_start: tuple[QtGui.QColor, ...] = ()
        self._colors_end: tuple[QtGui.QColor, ...] = ()
        self._has_failed = False
        self._publish_tab_active = False
        self._shrunken = False
        self._top_widget_max_height = None
        self._top_widget_size_policy = top_content_widget.sizePolicy()
        self._last_instance_label = None
        self._last_plugin_label = None
        self._stop_after_validation = False

        self._set_publish_enabled(False)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._change_shrunk_state()

    def set_publish_tab_active(self, active: bool) -> None:
        """Show 'Show report' button only on the publish page."""
        self._publish_tab_active = active
        self._update_failed_state()

    def _change_shrunk_state(self):
        self.set_shrunk_state(not self._shrunken)

    def set_shrunk_state(self, shrunk):
        if shrunk is self._shrunken:
            return

        if self._top_widget_max_height is None:
            self._top_widget_max_height = (
                self._top_content_widget.maximumHeight()
            )

        self._shrunken = shrunk

        anim_is_running = (
            self._shrunk_anim.state() == QtCore.QAbstractAnimation.Running
        )
        if not self.isVisible():
            if anim_is_running:
                self._shrunk_anim.stop()
            self._on_shrunk_anim_finish()
            return

        start = 0
        end = 0
        if shrunk:
            start = self._top_content_widget.height()
        else:
            if anim_is_running:
                start = self._shrunk_anim.currentValue()
            hint = self._top_content_widget.minimumSizeHint()
            end = hint.height()

        self._shrunk_anim.setStartValue(float(start))
        self._shrunk_anim.setEndValue(float(end))
        if not anim_is_running:
            self._shrunk_anim.start()

    def _on_shrunk_anim(self, value):
        diff = self._top_content_widget.height() - int(value)
        if not self._top_content_widget.isVisible():
            diff -= self._content_layout.spacing()

        window_pos = self.pos()
        window_pos_y = window_pos.y() + diff
        window_height = self.height() - diff

        self._top_content_widget.setMinimumHeight(value)
        self._top_content_widget.setMaximumHeight(value)
        self._top_content_widget.setVisible(True)

        self.resize(self.width(), window_height)
        self.move(window_pos.x(), window_pos_y)

    def _on_shrunk_anim_finish(self):
        self._top_content_widget.setVisible(not self._shrunken)
        self._top_content_widget.setMinimumHeight(0)
        self._top_content_widget.setMaximumHeight(
            self._top_widget_max_height
        )
        self._top_content_widget.setSizePolicy(self._top_widget_size_policy)

        self._update_main_labels()

        if self._shrunken:
            content_frame_hint = self._content_frame.sizeHint()

            layout = self.layout()
            margins = layout.contentsMargins()
            window_height = (
                content_frame_hint.height()
                + margins.bottom()
                + margins.top()
            )
            diff = self.height() - window_height
            window_pos = self.pos()
            window_pos_y = window_pos.y() + diff
            self.resize(self.width(), window_height)
            self.move(window_pos.x(), window_pos_y)

    def _set_main_label(self, message):
        self._main_text = message
        self._update_main_labels()

    def _set_message(self, message: str, tooltip: str = "") -> None:
        # Status bar has a single line, the message is elided
        message = " ".join(message.split())
        self._message_text = message
        self._message_label_top.setText(message)
        self._message_label_top.setToolTip(tooltip)
        self._shrunk_message_label.setToolTip(tooltip)
        self._update_main_labels()

    def _update_main_labels(self):
        # QLabel clears its pixmap on 'setText' and text on 'setPixmap',
        #   AYLabel paints both from its own values so set both each time
        icon_name, color = self._state_icon
        self._main_label.setText(self._main_text)
        self._main_label.set_icon(icon_name, color)
        if self._shrunken:
            self._shrunk_main_label.setText(self._main_text)
            self._shrunk_main_label.set_icon(icon_name, color)
            self._shrunk_message_label.setText(self._message_text)
        else:
            self._shrunk_main_label.setText("")
            self._shrunk_main_label.set_icon("")
            self._shrunk_message_label.setText("")

    def _on_publish_reset(self):
        self._last_instance_label = None
        self._last_plugin_label = None

        self._set_success_property()
        self._set_progress_visibility(True)

        self._set_main_label("")
        self._set_message("")
        self._set_failed(False)

        self._reset_btn.setEnabled(True)
        self._stop_btn.setVisible(False)
        self._validate_btn.setEnabled(True)
        self._set_publish_enabled(True)

        self._progress_bar.setMaximum(
            self._controller.get_publish_max_progress()
        )
        self._progress_bar.setValue(
            self._controller.get_publish_progress()
        )

    def _on_publish_start(self, event):
        if self._last_plugin_label:
            self._plugin_label.setText(self._last_plugin_label)

        if self._last_instance_label:
            self._instance_label.setText(self._last_instance_label)

        self._set_success_property(3)
        self._set_progress_visibility(True)
        self._stop_after_validation = event["stop_after_validation"]
        if self._stop_after_validation:
            self._set_main_label("Validating...")
        else:
            self._set_main_label("Publishing...")
        self._set_message("")
        self._set_failed(False)

        self._reset_btn.setEnabled(False)
        self._stop_btn.setVisible(True)
        self._validate_btn.setEnabled(False)
        self._set_publish_enabled(False)

        self.set_shrunk_state(False)

    def _on_publish_validated(self):
        self._validate_btn.setEnabled(False)

    def _on_instance_change(self, event):
        """Change instance label when instance is going to be processed."""

        self._last_instance_label = event["instance_label"]
        self._instance_label.setText(event["instance_label"])
        QtWidgets.QApplication.processEvents()

    def _on_plugin_change(self, event):
        """Change plugin label when instance is going to be processed."""

        self._last_plugin_label = event["plugin_label"]
        self._progress_bar.setValue(self._controller.get_publish_progress())
        self._plugin_label.setText(event["plugin_label"])
        QtWidgets.QApplication.processEvents()

    def _on_publish_stop(self):
        self._progress_bar.setValue(self._controller.get_publish_progress())

        self._reset_btn.setEnabled(True)
        self._stop_btn.setVisible(False)

        self._instance_label.setText("")
        self._plugin_label.setText("")

        publish_enabled = self._controller.publish_can_continue()
        validate_enabled = (
            publish_enabled and not self._controller.publish_has_validated()
        )
        self._validate_btn.setEnabled(validate_enabled)
        self._set_publish_enabled(publish_enabled)

        debug_state = self._controller.get_publish_debug_state()
        if debug_state.is_paused:
            self._set_debug_paused(debug_state)

        elif self._controller.publish_has_crashed():
            self._set_error_msg()

        elif self._controller.publish_has_validation_errors():
            self._set_progress_visibility(False)
            self._set_validation_errors()

        elif self._controller.publish_has_finished():
            self._set_finished()

        else:
            self._set_stopped()

    def _set_stopped(self):
        # Paused by user unless validation was all that should run
        main_label = "Publish paused"
        state = 4
        if (
            self._stop_after_validation
            and self._controller.publish_has_validated()
        ):
            main_label = "Validation passed"
            state = 5
            logs_summary = (
                self._controller.get_publish_report().get_logs_summary()
            )
            if logs_summary.warned_instance_ids:
                state = 6

        self._set_main_label(main_label)
        self._set_message("Press Publish to continue.")

        self._set_success_property(state)

    def _set_debug_paused(self, debug_state: PublishDebugState):
        if debug_state.pause_reason == "breakpoint":
            main_label = "Paused at breakpoint"
        else:
            main_label = "Paused by debugger"
        self._set_main_label(main_label)
        self._set_message(
            f"Next: {debug_state.plugin_label} on {debug_state.item_label}"
        )
        self._set_success_property(4)

    def _set_error_msg(self):
        """Show error message to artist on publish crash."""
        main_label = "Publish failed"
        if self._last_plugin_label:
            main_label = f"Publish failed in {self._last_plugin_label}"
        self._set_main_label(main_label)
        fail_info: UIFailInfo | None = (
            self._controller.get_publish_fail_info()
        )

        error_message = "Unknown error happened"
        message = f"{error_message}. Reset to try again."
        if fail_info is not None:
            error_message = fail_info.message
            message = error_message
            # Artist facing message says what to do
            if not fail_info.is_known_error:
                message = f"{error_message.rstrip('.')}. Reset to try again."

        self._set_message(message, tooltip=error_message)

        self._set_success_property(1)
        self._set_failed(True)

    def _set_validation_errors(self):
        error_reports = self._controller.get_publish_errors_reports()
        instance_ids = {
            error_item.instance_id
            for error_report in error_reports
            for error_item in error_report.error_items
            if error_item.instance_id is not None
        }
        issues = _plural(len(error_reports), "issue")
        main_label = f"Validation failed: {issues}"
        if instance_ids:
            main_label += f" on {_plural(len(instance_ids), 'product')}"
        self._set_main_label(main_label)
        fix_target = "it" if len(error_reports) == 1 else "them"
        self._set_message(f"Fix {fix_target}, then reset to try again.")
        self._set_success_property(2)
        self._set_failed(True)

    def _set_finished(self):
        self._set_main_label("Published")
        self._set_message("")
        self._set_success_property(0)

    def _set_publish_enabled(self, enabled: bool) -> None:
        self._publish_btn.setEnabled(enabled)
        # Gray while publish can't continue, e.g. during publishing
        self._publish_btn.set_variant(
            AYButton.Variants.Filled if enabled else AYButton.Variants.Surface
        )

    def _set_failed(self, failed: bool) -> None:
        self._has_failed = failed
        self._update_failed_state()

    def _update_failed_state(self) -> None:
        self._show_report_btn.setVisible(
            self._has_failed and self._publish_tab_active
        )

    def _set_progress_visibility(self, visible):
        window_height = self.height()
        self._progress_bar.setVisible(visible)
        # Ignore rescaling and move of widget if is shrunken of progress bar
        #   should be visible
        if self._shrunken or visible:
            return

        height = self._progress_bar.height()
        diff = height + self._top_content_layout.spacing()

        window_pos = self.pos()
        window_pos_y = self.pos().y() + diff
        window_height -= diff

        self.resize(self.width(), window_height)
        self.move(window_pos.x(), window_pos_y)

    def _set_success_property(self, state=None):
        """Apply styles by state.

        State enum:
        - None - Default state after restart
        - 0 - Success finish
        - 1 - Error happened
        - 2 - Validation error
        - 3 - In progress
        - 4 - Stopped/Paused
        - 5 - Stopped after successful validation
        - 6 - Stopped after successful validation with warnings
        """

        icon_name, color_key = _STATE_ICONS.get(state, ("", None))
        palette = get_ayon_style().model.palette()

        def get_color(key: str) -> str:
            if key.startswith("--"):
                return palette[key]
            return get_objected_colors(
                "publisher", key
            ).get_qcolor().name()

        fill_color = palette["--md-sys-color-surface-container-high-dark"]
        text_color = palette["--md-sys-color-on-surface-dark"]
        secondary_color = palette["--md-sys-color-on-surface-variant-dark"]
        if state in _STATE_FILLS:
            fill_key, text_key = _STATE_FILLS[state]
            fill_color = get_color(fill_key)
            text_color = secondary_color = palette[text_key]
            color_key = text_key

        color = ""
        if color_key:
            color = get_color(color_key)
        colors = tuple(
            QtGui.QColor(c)
            for c in (fill_color, text_color, secondary_color)
        )
        self._color_anim.stop()
        if self._colors is None:
            self._apply_colors(colors)
        elif colors != self._colors:
            self._colors_start = self._colors
            self._colors_end = colors
            self._color_anim.start()

        icon = icon_name
        if state == _BUSY_STATE:
            if not self._busy_frames:
                self._busy_frames = _get_spin_frames(icon_name, color)
            icon = self._busy_frames[0]
            if self._busy_anim.state() != QtCore.QAbstractAnimation.Running:
                self._busy_anim.start()
        else:
            self._busy_anim.stop()
        self._state_icon = (icon, color)
        self._update_main_labels()

        state = "" if state is None else str(state)
        if self._progress_bar.property("state") != state:
            self._progress_bar.setProperty("state", state)
            self._progress_bar.style().polish(self._progress_bar)

    def _on_busy_anim(self, value: int) -> None:
        icon = self._busy_frames[value % _BUSY_FRAMES]
        self._state_icon = (icon, self._state_icon[1])
        self._main_label.set_icon(icon)
        if self._shrunken:
            self._shrunk_main_label.set_icon(icon)

    def _on_color_anim(self, ratio: float) -> None:
        self._apply_colors(tuple(
            _mix_color(start, end, ratio)
            for start, end in zip(self._colors_start, self._colors_end)
        ))

    def _apply_colors(self, colors: tuple[QtGui.QColor, ...]) -> None:
        self._colors = colors
        fill_color, text_color, secondary_color = colors
        self._content_frame.set_fill_color(fill_color)
        for label in (
            self._main_label,
            self._shrunk_main_label,
            self._shrunk_message_label,
        ):
            label.set_text_color(text_color.name())
        for label in (
            self._message_label_top,
            self._plugin_label,
            self._instance_label,
        ):
            label.set_text_color(secondary_color.name())

    def _on_report_triggered(self, identifier):
        if identifier == "export_report":
            self._controller.emit_event(
                "export_report.request", {}, "publish_frame")

        elif identifier == "copy_report":
            self._controller.emit_event(
                "copy_report.request", {}, "publish_frame")

        elif identifier == "go_to_report":
            self.details_page_requested.emit()

    def _on_reset_clicked(self):
        self._controller.reset(force=True)

    def _on_stop_clicked(self):
        self._controller.stop_publish()

    def _on_validate_clicked(self):
        self._controller.validate()

    def _on_publish_clicked(self):
        self._controller.publish()
