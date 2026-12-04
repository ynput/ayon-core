from __future__ import annotations

import os
import json
import time
import collections
import copy
import typing
from typing import Optional, Any

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core import (
    resources,
    style
)
from ayon_core.pipeline.publish import PublishReport
from ayon_core.tools.utils import (
    ErrorMessageBox,
    PlaceholderLineEdit,
    MessageOverlayObject,
    PixmapLabel,
    ConnectionOverlay,
)
from ayon_core.tools.utils.lib import center_window

from .constants import ResetKeySequence
from .publish_report_viewer import PublishReportViewerWidget
from .abstract import CardMessageTypes, AbstractPublisherFrontend
from .control_qt import QtPublisherController
from .widgets import (
    OverviewWidget,
    ReportPageWidget,
    PublishFrame,

    PublisherTabsWidget,

    SaveBtn,
    ResetBtn,
    StopBtn,
    ValidateBtn,
    PublishBtn,

    HelpButton,
    HelpDialog,

    CreateNextPageOverlay,
)

if typing.TYPE_CHECKING:
    from .widgets.typing import TabIdentifier


class PublisherWindow(QtWidgets.QDialog):
    """Main window of publisher."""
    default_width = 1300
    default_height = 800
    footer_border = 8
    publish_footer_spacer = 2

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        controller: Optional[AbstractPublisherFrontend] = None,
        reset_on_show: Optional[bool] = None
    ):
        if controller is None:
            controller = QtPublisherController()

        title = "AYON Publisher"
        subtitle = controller.get_window_subtitle()
        if subtitle:
            title += f" - {subtitle}"

        super().__init__(parent)

        self.setObjectName("PublishWindow")

        self.setWindowTitle(title)
        icon = QtGui.QIcon(resources.get_ayon_icon_filepath())
        self.setWindowIcon(icon)

        if reset_on_show is None:
            reset_on_show = True

        self.setWindowFlags(
            QtCore.Qt.Window
            | QtCore.Qt.WindowTitleHint
            | QtCore.Qt.WindowMaximizeButtonHint
            | QtCore.Qt.WindowMinimizeButtonHint
            | QtCore.Qt.WindowCloseButtonHint
        )

        help_dialog = HelpDialog(controller, self)

        overlay_object = MessageOverlayObject(self)

        # Header
        header_widget = QtWidgets.QWidget(self)

        icon_pixmap = QtGui.QPixmap(resources.get_ayon_icon_filepath())
        icon_label = PixmapLabel(icon_pixmap, header_widget)
        icon_label.setObjectName("PublishContextLabel")

        context_label = QtWidgets.QLabel(header_widget)
        context_label.setObjectName("PublishContextLabel")

        header_extra_widget = QtWidgets.QWidget(header_widget)

        help_btn = HelpButton(header_widget)

        header_layout = QtWidgets.QHBoxLayout(header_widget)
        header_layout.setContentsMargins(15, 15, 0, 15)
        header_layout.setSpacing(15)
        header_layout.addWidget(icon_label, 0)
        header_layout.addWidget(context_label, 0)
        header_layout.addStretch(1)
        header_layout.addWidget(header_extra_widget, 0)
        header_layout.addWidget(help_btn, 0)

        # Tabs widget under header
        tabs_widget = PublisherTabsWidget(self)
        create_tab = tabs_widget.add_tab("Create", "create")
        tabs_widget.add_tab("Publish", "publish")
        tabs_widget.add_tab("Report", "report")
        tabs_widget.add_tab("Details", "details")

        # Widget where is stacked publish overlay and widgets that should be
        #   covered by it
        under_publish_stack = QtWidgets.QWidget(self)
        # Added wrap widget where all widgets under overlay are added
        # - this is because footer is also under overlay and the top part
        #       is faked with floating frame
        under_publish_widget = QtWidgets.QWidget(under_publish_stack)

        # Footer
        footer_widget = QtWidgets.QWidget(under_publish_widget)
        footer_bottom_widget = QtWidgets.QWidget(footer_widget)

        comment_input = PlaceholderLineEdit(footer_widget)
        comment_input.setObjectName("PublishCommentInput")
        comment_input.setPlaceholderText(
            "Attach a comment to your publish"
        )

        save_btn = SaveBtn(footer_widget)
        reset_btn = ResetBtn(footer_widget)
        stop_btn = StopBtn(footer_widget)
        validate_btn = ValidateBtn(footer_widget)
        publish_btn = PublishBtn(footer_widget)

        save_btn.setEnabled(False)
        stop_btn.setEnabled(False)
        validate_btn.setEnabled(False)
        publish_btn.setEnabled(False)

        footer_bottom_layout = QtWidgets.QHBoxLayout(footer_bottom_widget)
        footer_bottom_layout.setSpacing(6)
        footer_bottom_layout.setContentsMargins(0, 0, 0, 0)
        footer_bottom_layout.addStretch(1)
        footer_bottom_layout.addWidget(save_btn, 0)
        footer_bottom_layout.addWidget(reset_btn, 0)
        footer_bottom_layout.addWidget(stop_btn, 0)
        footer_bottom_layout.addWidget(validate_btn, 0)
        footer_bottom_layout.addWidget(publish_btn, 0)

        # Spacer helps keep distance of Publish Frame when comment input
        #   is hidden - so when is shrunken it is not overlaying pages
        footer_spacer = QtWidgets.QWidget(footer_widget)
        footer_spacer.setMinimumHeight(self.publish_footer_spacer)
        footer_spacer.setMaximumHeight(self.publish_footer_spacer)
        footer_spacer.setVisible(False)

        footer_layout = QtWidgets.QVBoxLayout(footer_widget)
        footer_layout.setSpacing(6)
        footer_margins = footer_layout.contentsMargins()

        footer_layout.setContentsMargins(
            footer_margins.left() + self.footer_border,
            footer_margins.top(),
            footer_margins.right() + self.footer_border,
            footer_margins.bottom() + self.footer_border
        )

        footer_layout.addWidget(comment_input, 0)
        footer_layout.addWidget(footer_spacer, 0)
        footer_layout.addWidget(footer_bottom_widget, 0)

        # Content
        # - wrap stacked widget under one more widget to be able to propagate
        #   margins (QStackedLayout can't have margins)
        content_widget = QtWidgets.QWidget(under_publish_widget)

        content_stacked_widget = QtWidgets.QWidget(content_widget)

        content_layout = QtWidgets.QVBoxLayout(content_widget)
        content_layout.setSpacing(6)
        marings = content_layout.contentsMargins()
        marings.setLeft(marings.left() * 2)
        marings.setRight(marings.right() * 2)
        marings.setTop(marings.top() * 2)
        marings.setBottom(0)
        content_layout.setContentsMargins(marings)
        content_layout.addWidget(content_stacked_widget, 1)

        # Overview - create and attributes part
        overview_widget = OverviewWidget(
            controller, content_stacked_widget
        )

        report_widget = ReportPageWidget(controller, content_stacked_widget)

        # Details - Publish details
        publish_details_widget = PublishReportViewerWidget(
            content_stacked_widget
        )

        content_stacked_layout = QtWidgets.QStackedLayout(
            content_stacked_widget
        )
        content_stacked_layout.setContentsMargins(0, 0, 0, 0)
        content_stacked_layout.setStackingMode(
            QtWidgets.QStackedLayout.StackAll
        )
        content_stacked_layout.addWidget(overview_widget)
        content_stacked_layout.addWidget(report_widget)
        content_stacked_layout.addWidget(publish_details_widget)
        content_stacked_layout.setCurrentWidget(overview_widget)

        under_publish_layout = QtWidgets.QVBoxLayout(under_publish_widget)
        under_publish_layout.setContentsMargins(0, 0, 0, 0)
        under_publish_layout.setSpacing(0)
        under_publish_layout.addWidget(content_widget, 1)
        under_publish_layout.addWidget(footer_widget, 0)

        # Overlay which covers inputs during publishing
        publish_overlay = QtWidgets.QFrame(under_publish_stack)
        publish_overlay.setObjectName("OverlayFrame")

        under_publish_stack_layout = QtWidgets.QStackedLayout(
            under_publish_stack
        )
        under_publish_stack_layout.setContentsMargins(0, 0, 0, 0)
        under_publish_stack_layout.setStackingMode(
            QtWidgets.QStackedLayout.StackAll
        )
        under_publish_stack_layout.addWidget(under_publish_widget)
        under_publish_stack_layout.addWidget(publish_overlay)
        under_publish_stack_layout.setCurrentWidget(under_publish_widget)

        # Add main frame to this window
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(header_widget, 0)
        main_layout.addWidget(tabs_widget, 0)
        main_layout.addWidget(under_publish_stack, 1)

        # Floating publish frame
        publish_frame = PublishFrame(controller, self.footer_border, self)

        create_overlay_button = CreateNextPageOverlay(self)

        connection_overlay = ConnectionOverlay(controller, self)

        show_timer = QtCore.QTimer()
        show_timer.setInterval(1)
        show_timer.timeout.connect(self._on_show_timer)

        comment_invalid_timer = QtCore.QTimer()
        comment_invalid_timer.setSingleShot(True)
        comment_invalid_timer.setInterval(2500)
        comment_invalid_timer.timeout.connect(
            self._on_comment_invalid_timeout
        )

        errors_dialog_message_timer = QtCore.QTimer()
        errors_dialog_message_timer.setInterval(100)
        errors_dialog_message_timer.timeout.connect(
            self._on_errors_message_timeout
        )

        help_btn.clicked.connect(self._on_help_click)
        tabs_widget.tab_changed.connect(self._on_tab_change)
        overview_widget.create_requested.connect(
            self._on_create_request
        )
        overview_widget.convert_requested.connect(
            self._on_convert_requested
        )
        overview_widget.publish_tab_requested.connect(
            self._go_to_publish_tab
        )

        save_btn.clicked.connect(self._on_save_clicked)
        reset_btn.clicked.connect(self._on_reset_clicked)
        stop_btn.clicked.connect(self._on_stop_clicked)
        validate_btn.clicked.connect(self._on_validate_clicked)
        publish_btn.clicked.connect(self._on_publish_clicked)

        publish_frame.details_page_requested.connect(self._go_to_details_tab)
        create_overlay_button.clicked.connect(
            self._on_create_overlay_button_click
        )

        controller.register_event_callback(
            "create.model.reset", self._on_create_model_reset
        )
        controller.register_event_callback(
            "create.model.unsaved.changes.changed",
            self._on_unsaved_changes_changed
        )
        controller.register_event_callback(
            "create.context.added.instance",
            self._event_callback_validate_instances
        )
        controller.register_event_callback(
            "create.context.removed.instance",
            self._event_callback_validate_instances
        )
        controller.register_event_callback(
            "create.model.instances.context.changed",
            self._event_callback_validate_instances
        )
        controller.register_event_callback(
            "publish.reset.finished", self._on_publish_reset
        )
        controller.register_event_callback(
            "controller.reset.finished", self._on_controller_reset
        )
        controller.register_event_callback(
            "ayon.connection.opened",
            self._on_server_connection_opened,
        )
        controller.register_event_callback(
            "publish.process.started", self._on_publish_start
        )
        controller.register_event_callback(
            "publish.has_validated", self._on_publish_validated
        )
        controller.register_event_callback(
            "publish.finished", self._on_publish_finished
        )
        controller.register_event_callback(
            "publish.process.stopped", self._on_publish_stop
        )
        controller.register_event_callback(
            "show.card.message", self._on_overlay_message
        )
        controller.register_event_callback(
            "instances.collection.failed", self._on_creator_error
        )
        controller.register_event_callback(
            "instances.save.failed", self._on_creator_error
        )
        controller.register_event_callback(
            "instances.remove.failed", self._on_creator_error
        )
        controller.register_event_callback(
            "instances.create.failed", self._on_creator_error
        )
        controller.register_event_callback(
            "convertors.convert.failed", self._on_convertor_error
        )
        controller.register_event_callback(
            "convertors.find.failed", self._on_convertor_error
        )
        controller.register_event_callback(
            "publish.action.failed", self._on_action_error
        )
        controller.register_event_callback(
            "export_report.request", self._export_report
        )
        controller.register_event_callback(
            "copy_report.request", self._copy_report
        )

        # Store extra header widget for TrayPublisher
        # - can be used to add additional widgets to header between context
        #   label and help button
        self._help_dialog = help_dialog
        self._help_btn = help_btn

        self._header_extra_widget = header_extra_widget

        self._tabs_widget = tabs_widget
        self._create_tab = create_tab

        self._under_publish_stack_layout = under_publish_stack_layout

        self._under_publish_widget = under_publish_widget
        self._publish_overlay = publish_overlay
        self._publish_frame = publish_frame

        self._content_widget = content_widget
        self._content_stacked_layout = content_stacked_layout

        self._overview_widget = overview_widget
        self._report_widget = report_widget
        self._publish_details_widget = publish_details_widget

        self._context_label = context_label

        self._comment_input = comment_input
        self._footer_spacer = footer_spacer

        self._save_btn = save_btn
        self._reset_btn = reset_btn
        self._stop_btn = stop_btn
        self._validate_btn = validate_btn
        self._publish_btn = publish_btn

        self._overlay_object = overlay_object

        self._controller: AbstractPublisherFrontend = controller

        self._first_show = True
        self._first_reset = True
        # This is a little bit confusing but 'reset_on_first_show' is too long
        #   for init
        self._reset_on_first_show = reset_on_show
        self._reset_on_show = True
        self._publish_frame_visible = None
        self._tab_on_reset = None

        self._create_context_valid: bool = True
        self._blocked_by_crashed_paths: bool = False
        self._has_unsaved_changes: bool = False

        self._error_messages_to_show = collections.deque()
        self._errors_dialog_message_timer = errors_dialog_message_timer

        self._set_publish_visibility(False)

        self._create_overlay_button = create_overlay_button
        self._connection_overlay = connection_overlay
        # Reset was postponed because server was not available
        self._reset_on_connection = False
        self._app_event_listener_installed = False

        self._show_timer = show_timer
        self._comment_invalid_timer = comment_invalid_timer
        self._show_counter = 0
        self._window_is_visible = False

        self._update_footer_state()

    @property
    def controller(self) -> AbstractPublisherFrontend:
        """Kept for compatibility with traypublisher."""
        return self._controller

    def show_and_publish(
        self, comment: str | None = None
    ) -> None:
        """Show the window and start publishing.

        The method will reset controller and start the publishing afterwards.

        Todos:
            Move validations from '_on_publish_clicked' and change of
                'comment' value in controller to controller so it can be
                simplified.

        Args:
            comment (str | None): Comment to be set to publish.
                If is set to 'None' a comment is not changed at all.
        """

        self._reset_on_show = False
        self._reset_on_first_show = False

        if comment is not None:
            self.set_comment(comment)
        self.make_sure_is_visible()
        # Reset controller
        self._controller.reset()
        # Fake publish click to trigger save validation and propagate
        #   comment to controller
        self._on_publish_clicked()

    def set_comment(self, comment: str) -> None:
        """Change comment text.

        Todos:
            Be able to set the comment via controller.

        Args:
            comment (str): Comment text.

        """
        self._comment_input.setText(comment)

    def make_sure_is_visible(self) -> None:
        if self._window_is_visible:
            self.setWindowState(QtCore.Qt.WindowActive)
        else:
            self.show()

        self.raise_()
        self.activateWindow()
        self.showNormal()

    def showEvent(self, event) -> None:
        self._window_is_visible = True
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            self._on_first_show()

        self._show_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_publish_frame_rect()
        self._update_create_overlay_size()

    def closeEvent(self, event) -> None:
        if not self._handle_unsaved_changes_on_close():
            event.ignore()
            return

        self._window_is_visible = False
        self._uninstall_app_event_listener()
        self._comment_input.setText("")  # clear comment
        self._reset_on_show = True
        self._controller.clear_thumbnail_temp_dir_path()
        # Trigger custom event that should be captured only in UI
        #   - backend (controller) must not be dependent on this event topic!!!
        self._controller.emit_event("main.window.closed", {}, "window")
        super().closeEvent(event)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._update_create_overlay_visibility()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QtCore.QEvent.MouseMove:
            self._update_create_overlay_visibility(event.globalPos())
        return super().eventFilter(obj, event)

    def _install_app_event_listener(self) -> None:
        if self._app_event_listener_installed:
            return
        self._app_event_listener_installed = True
        app = QtWidgets.QApplication.instance()
        app.installEventFilter(self)

    def _uninstall_app_event_listener(self) -> None:
        if not self._app_event_listener_installed:
            return
        self._app_event_listener_installed = False
        app = QtWidgets.QApplication.instance()
        app.removeEventFilter(self)

    def keyPressEvent(self, event) -> None:
        if event.key() in {
            # Ignore escape button to close window
            QtCore.Qt.Key_Escape,
            # Ignore enter keyboard event which by default triggers
            #   first available button in QDialog
            QtCore.Qt.Key_Enter,
            QtCore.Qt.Key_Return,
        }:
            event.accept()
            return

        save_match = event.matches(QtGui.QKeySequence.Save)
        # PySide2 and PySide6 support
        if not isinstance(save_match, bool):
            save_match = save_match == QtGui.QKeySequence.ExactMatch

        if save_match:
            if not self._controller.publish_has_started():
                self._save_changes(True)
            event.accept()
            return

        # PySide6 Support
        if hasattr(event, "keyCombination"):
            reset_match_result = ResetKeySequence.matches(
                QtGui.QKeySequence(event.keyCombination())
            )
        else:
            reset_match_result = ResetKeySequence.matches(
                QtGui.QKeySequence(event.modifiers() | event.key())
            )

        if reset_match_result == QtGui.QKeySequence.ExactMatch:
            if not self._controller.publish_is_running():
                self.reset()
            event.accept()
            return

        super().keyPressEvent(event)

    def _on_overlay_message(self, event) -> None:
        self._overlay_object.add_message(
            event["message"],
            event.get("message_type")
        )

    def _on_first_show(self):
        self.resize(self.default_width, self.default_height)
        self.setStyleSheet(style.load_stylesheet())
        center_window(self)
        self._reset_on_show = self._reset_on_first_show

    def _on_show_timer(self) -> None:
        # Add 1 to counter until hits 2
        if self._show_counter < 3:
            self._show_counter += 1
            return

        # Stop the timer
        self._show_timer.stop()
        # Reset counter when done for next show event
        self._show_counter = 0

        self._update_create_overlay_size()
        self._update_create_overlay_visibility()
        if self._is_on_create_tab():
            self._install_app_event_listener()

        # Reset if requested
        if self._reset_on_show:
            self._reset_on_show = False
            # Postpone reset until server is available
            if self._controller.check_server_available():
                self.reset()
            else:
                self._reset_on_connection = True

    def _on_server_connection_opened(self):
        if self._reset_on_connection:
            self._reset_on_connection = False
            self.reset()

    def _checks_before_save(self, explicit_save: bool) -> bool:
        """Save of changes may trigger some issues.

        Check if context did change and ask user if he is really sure the
        save should happen. A dialog can be shown during this method.

        Args:
            explicit_save (bool): Method was called when user explicitly asked
                for save. Value affects shown message.

        Returns:
            bool: Save can happen.
        """

        if not self._controller.host_context_has_changed():
            return True

        title = "Host context changed"
        if explicit_save:
            message = (
                "Context has changed since Publisher window was refreshed last"
                " time.\n\nAre you sure you want to save changes?"
            )
        else:
            message = (
                "Your action requires save of changes but context has changed"
                " since Publisher window was refreshed last time.\n\nAre you"
                " sure you want to continue and save changes?"
            )

        result = QtWidgets.QMessageBox.question(
            self,
            title,
            message,
            QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Cancel
        )
        return result == QtWidgets.QMessageBox.Save

    def _handle_unsaved_changes_on_close(self) -> bool:
        """Ask user what to do with unsaved changes when window is closing.

        Changes are not saved when host context did change since last
            reset, to avoid storing them to a different workfile.

        Returns:
            bool: Window can be closed.

        """
        if (
            not self.isVisible()
            or self._controller.host_context_has_changed()
            or not self._controller.has_unsaved_changes()
        ):
            return True

        # Changes can't be made in Create tab during publishing, keep them
        #   and don't bother user with a dialog
        if self._controller.publish_has_started():
            self._save_changes(False)
            return True

        result = QtWidgets.QMessageBox.question(
            self,
            "Unsaved changes",
            "There are unsaved changes in Publisher.\n\n"
            "Do you want to save them before closing?",
            (
                QtWidgets.QMessageBox.Save
                | QtWidgets.QMessageBox.Discard
                | QtWidgets.QMessageBox.Cancel
            ),
            QtWidgets.QMessageBox.Save
        )
        if result == QtWidgets.QMessageBox.Save:
            # Keep window opened if save failed so user can see the error
            return self._save_changes(False)
        return result == QtWidgets.QMessageBox.Discard

    def _save_changes(self, explicit_save: bool) -> bool:
        """Save changes of Creation part.

        All possible triggers of save changes were moved to main window (here),
        so it can handle possible issues with save at one place. Do checks,
        so user don't accidentally save changes to different file or using
        different context.
        Moving responsibility to this place gives option to show the dialog and
        wait for user's response without breaking action he wanted to do.

        Args:
            explicit_save (bool): Method was called when user explicitly asked
                for save. Value affects shown message.

        Returns:
            bool: Save happened successfully.

        """
        if not self._checks_before_save(explicit_save):
            return False
        return self._controller.save_changes()

    def reset(self, force: bool = False) -> None:
        self._controller.reset(force)

    def set_context_label(self, label: str) -> None:
        self._context_label.setText(label)

    def set_tab_on_reset(self, tab: TabIdentifier) -> None:
        """Define tab that will be selected on window show.

        This is single use method, when publisher window is showed the value is
            unset and not used on next show.

        Args:
            tab (TabIdentifier): Identifier of tab which will be selected
                on show (after reset).

        """
        self._tab_on_reset = tab

    def set_current_tab(self, tab: TabIdentifier) -> None:
        if tab == "create":
            self._go_to_create_tab()
        elif tab == "publish":
            self._go_to_publish_tab()
        elif tab == "report":
            self._go_to_report_tab()
        elif tab == "details":
            self._go_to_details_tab()

        if not self._window_is_visible:
            self.set_tab_on_reset(tab)

    def _update_publish_details_widget(
        self,
        force: bool = False,
        report: PublishReport | None = None,
    ) -> None:
        if (
            report is None
            and not force
            and not self._is_on_details_tab()
        ):
            return

        if report is None:
            report = self._controller.get_publish_report()

        self._publish_details_widget.set_report(report)

    def _on_help_click(self) -> None:
        if self._help_dialog.isVisible():
            return

        self._help_dialog.show()

        window = self.window()
        screen = window.screen()
        screen_geo = screen.geometry()

        window_geo = window.geometry()
        dialog_x = window_geo.x() + window_geo.width()
        dialog_right = (dialog_x + self._help_dialog.width()) - 1
        diff = dialog_right - screen_geo.right()
        if diff > 0:
            dialog_x -= diff

        self._help_dialog.setGeometry(
            dialog_x, window_geo.y(),
            self._help_dialog.width(), self._help_dialog.height()
        )

    def _on_create_overlay_button_click(self) -> None:
        self._create_overlay_button.set_under_mouse(False)
        self._go_to_publish_tab()

    def _on_tab_change(
        self, old_tab: TabIdentifier, new_tab: TabIdentifier
    ) -> None:
        if old_tab == "details":
            self._publish_details_widget.set_active(False)

        if new_tab == "details":
            self._content_stacked_layout.setCurrentWidget(
                self._publish_details_widget
            )
            self._update_publish_details_widget()
            self._publish_details_widget.set_active(True)

        elif new_tab == "report":
            self._content_stacked_layout.setCurrentWidget(
                self._report_widget
            )

        old_on_overview = old_tab in ("create", "publish")
        if new_tab in ("create", "publish"):
            self._content_stacked_layout.setCurrentWidget(
                self._overview_widget
            )
            # Overview state is animated only when switching between
            #   'create' and 'publish' tab
            self._overview_widget.set_state(new_tab, old_on_overview)

        elif old_on_overview:
            # Make sure animation finished if previous tab was 'create'
            #   or 'publish'. That is just for safety to avoid stuck animation
            #   when user clicks too fast.
            self._overview_widget.make_sure_animation_is_finished()

        is_create = new_tab == "create"
        if is_create:
            self._install_app_event_listener()
        else:
            self._uninstall_app_event_listener()
        self._create_overlay_button.set_visible(is_create)

    def _on_context_or_active_change(self) -> None:
        self._validate_create_instances()

    def _on_create_request(self) -> None:
        self._go_to_create_tab()

    def _on_convert_requested(self) -> None:
        if not self._save_changes(False):
            return
        convertor_identifiers = (
            self._overview_widget.get_selected_legacy_convertors()
        )
        self._controller.trigger_convertor_items(convertor_identifiers)

    def _set_current_tab(self, identifier: TabIdentifier) -> None:
        self._tabs_widget.set_current_tab(identifier)

    def _is_current_tab(self, identifier: TabIdentifier) -> bool:
        return self._tabs_widget.is_current_tab(identifier)

    def _go_to_create_tab(self) -> None:
        if self._create_tab.isEnabled():
            self._set_current_tab("create")
            return

        self._overlay_object.add_message(
            "Can't switch to Create tab because publishing is paused.",
            message_type="info"
        )

    def _go_to_publish_tab(self) -> None:
        self._set_current_tab("publish")

    def _go_to_report_tab(self) -> None:
        self._set_current_tab("report")

    def _go_to_details_tab(self) -> None:
        self._set_current_tab("details")

    def _is_on_create_tab(self) -> bool:
        return self._is_current_tab("create")

    def _is_on_publish_tab(self) -> bool:
        return self._is_current_tab("publish")

    def _is_on_report_tab(self) -> bool:
        return self._is_current_tab("report")

    def _is_on_details_tab(self) -> bool:
        return self._is_current_tab("details")

    def _set_publish_overlay_visibility(self, visible: bool) -> None:
        if visible:
            widget = self._publish_overlay
        else:
            widget = self._under_publish_widget
        self._under_publish_stack_layout.setCurrentWidget(widget)

    def _set_publish_visibility(self, visible: bool) -> None:
        if visible is self._publish_frame_visible:
            return
        self._publish_frame_visible = visible
        self._publish_frame.setVisible(visible)
        self._update_publish_frame_rect()

    def _on_save_clicked(self) -> None:
        self._save_changes(True)

    def _on_reset_clicked(self) -> None:
        self.reset(force=True)

    def _on_stop_clicked(self) -> None:
        self._controller.stop_publish()

    def _set_publish_comment(self) -> None:
        self._controller.set_comment(self._comment_input.text())

    def _on_validate_clicked(self) -> None:
        if self._validate_comment() and self._save_changes(False):
            self._set_publish_comment()
            self._controller.validate()

    def _on_publish_clicked(self) -> None:
        if self._validate_comment() and self._save_changes(False):
            self._set_publish_comment()
            self._controller.publish()

    def _validate_comment(self) -> bool:
        # Validate comment length
        comment_def = self._controller.get_comment_def()
        char_count = len(self._comment_input.text().strip())
        if (
            comment_def.minimum_chars_required
            and char_count < comment_def.minimum_chars_required
        ):
            self._overlay_object.add_message(
                "Please enter a comment of at least "
                f"{comment_def.minimum_chars_required} characters",
                message_type="error"
            )
            self._invalidate_comment_field()
            return False
        return True

    def _invalidate_comment_field(self) -> None:
        self._comment_invalid_timer.start()
        self._comment_input.setStyleSheet("border-color: #DD2020")
        # Set focus so user can start typing and is pointed towards the field
        self._comment_input.setFocus()
        self._comment_input.setCursorPosition(
            len(self._comment_input.text())
        )

    def _on_comment_invalid_timeout(self) -> None:
        # Reset style
        self._comment_input.setStyleSheet("")

    def _set_create_context_valid(self, valid: bool) -> None:
        self._create_context_valid = valid
        self._update_footer_state()

    def _set_blocked(self, blocked: bool) -> None:
        self._blocked_by_crashed_paths = blocked
        self._overview_widget.setEnabled(not blocked)
        self._update_footer_state()
        if not blocked:
            return

        self.set_tab_on_reset("details")
        self._go_to_details_tab()

        QtWidgets.QMessageBox.critical(
            self,
            "Failed to load plugins",
            (
                "Failed to load plugins that do prevent you from"
                " using publish tool.\n"
                "Please contact your TD or administrator."
            )
        )

    def _update_footer_state(self) -> None:
        enabled = (
            not self._blocked_by_crashed_paths
            and self._create_context_valid
        )
        self._update_save_btn_state()
        self._reset_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._validate_btn.setEnabled(enabled)
        self._publish_btn.setEnabled(enabled)

    def _on_publish_reset(self) -> None:
        self._create_tab.setEnabled(True)
        self._set_comment_input_visiblity(True)
        self._set_publish_overlay_visibility(False)
        self._set_publish_visibility(False)

        report = self._controller.get_publish_report()
        blocked = bool(report.blocking_crashed_paths)
        self._set_blocked(blocked)
        self._update_publish_details_widget(report=report)

    def _on_controller_reset(self) -> None:
        self._update_publish_details_widget(force=True)
        self._first_reset, first_reset = False, self._first_reset
        if self._tab_on_reset is not None:
            self._tab_on_reset, new_tab = None, self._tab_on_reset
            self._set_current_tab(new_tab)
            return

        # On first reset change tab based on available items
        # - if there is at least one instance the tab is changed to 'publish'
        #   otherwise 'create' is used
        # - this happens only on first show
        if first_reset:
            self._go_to_create_tab()

        elif self._is_on_report_tab():
            # Go to 'Publish' tab if is on 'Details' tab
            #   - this can happen when publishing started and was reset
            #       at that moment it doesn't make sense to stay at publish
            #       specific tabs.
            self._go_to_publish_tab()

    def _on_publish_start(self) -> None:
        self._create_tab.setEnabled(False)

        self._reset_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._validate_btn.setEnabled(False)
        self._publish_btn.setEnabled(False)

        self._set_comment_input_visiblity(False)
        self._set_publish_visibility(True)
        self._set_publish_overlay_visibility(True)

        self._publish_details_widget.close_details_popup()

        if self._is_on_create_tab():
            self._go_to_publish_tab()

    def _on_publish_validated(self) -> None:
        self._validate_btn.setEnabled(False)

    def _on_publish_finished(self, event) -> None:
        # Successful publish, remove comment from UI
        self._comment_input.setText("")

    def _on_publish_stop(self) -> None:
        self._set_publish_overlay_visibility(False)
        self._reset_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        if self._is_on_publish_tab():
            self._go_to_report_tab()

        publish_enabled = self._controller.publish_can_continue()
        validate_enabled = (
            publish_enabled and not self._controller.publish_has_validated()
        )
        self._validate_btn.setEnabled(validate_enabled)
        self._publish_btn.setEnabled(publish_enabled)

        if not publish_enabled:
            self._publish_frame.set_shrunk_state(True)

        self._update_publish_details_widget()

    def _validate_create_instances(self) -> None:
        if not self._controller.is_host_valid():
            self._set_create_context_valid(True)
            return

        active_instances_by_id = {
            instance.id: instance
            for instance in self._controller.get_instance_items()
            if instance.is_active
        }
        context_info_by_id = self._controller.get_instances_context_info(
            active_instances_by_id.keys()
        )
        all_valid = None
        for instance_id, instance in active_instances_by_id.items():
            context_info = context_info_by_id[instance_id]
            if not context_info.is_valid:
                all_valid = False
                break

            if all_valid is None:
                all_valid = True

        self._set_create_context_valid(bool(all_valid))

    def _update_save_btn_state(self) -> None:
        self._save_btn.setEnabled(
            not self._blocked_by_crashed_paths
            and self._has_unsaved_changes
        )

    def _on_unsaved_changes_changed(self, event) -> None:
        self._has_unsaved_changes = event["has_unsaved_changes"]
        self._update_save_btn_state()

    def _on_create_model_reset(self) -> None:
        self._validate_create_instances()

        context_title = self._controller.get_context_title()
        self.set_context_label(context_title)
        self._update_publish_details_widget()

    def _event_callback_validate_instances(self, _event) -> None:
        self._validate_create_instances()

    def _set_comment_input_visiblity(self, visible: bool) -> None:
        self._comment_input.setVisible(visible)
        self._footer_spacer.setVisible(not visible)

    def _update_publish_frame_rect(self) -> None:
        if not self._publish_frame_visible:
            return

        window_size = self.size()
        size_hint = self._publish_frame.minimumSizeHint()

        width = window_size.width()
        height = size_hint.height()

        self._publish_frame.resize(width, height)

        self._publish_frame.move(
            0, window_size.height() - height
        )

    def add_error_message_dialog(
        self,
        title: str,
        failed_info: list[dict[str, Any]],
        message_start: str | None = None,
    ) -> None:
        self._error_messages_to_show.append(
            (title, failed_info, message_start)
        )
        self._errors_dialog_message_timer.start()

    def _on_errors_message_timeout(self) -> None:
        if not self._error_messages_to_show:
            self._errors_dialog_message_timer.stop()
            return

        item = self._error_messages_to_show.popleft()
        title, failed_info, message_start = item
        dialog = ErrorsMessageBox(
            title, failed_info, message_start, self
        )
        dialog.exec_()
        dialog.deleteLater()

    def _on_creator_error(self, event) -> None:
        new_failed_info = []
        for item in event["failed_info"]:
            new_item = copy.deepcopy(item)
            new_item["label"] = new_item.pop("creator_label")
            new_item["identifier"] = new_item.pop("creator_identifier")
            new_failed_info.append(new_item)
        self.add_error_message_dialog(
            event["title"],
             new_failed_info,
             "Creator:"
        )

    def _on_convertor_error(self, event) -> None:
        new_failed_info = []
        for item in event["failed_info"]:
            new_item = copy.deepcopy(item)
            new_item["identifier"] = new_item.pop("convertor_identifier")
            new_failed_info.append(new_item)
        self.add_error_message_dialog(
            event["title"], new_failed_info, "Convertor:"
        )

    def _on_action_error(self, event) -> None:
        self.add_error_message_dialog(
            event["title"],
            [{
                "message": event["message"],
                "traceback": event["traceback"],
                "label": event["label"],
                "identifier": event["identifier"]
            }],
            "Action:"
        )

    def _update_create_overlay_size(self) -> None:
        metrics = self._create_overlay_button.fontMetrics()
        height = int(metrics.height())
        width = int(height * 0.7)
        end_pos_x = self.width()
        start_pos_x = end_pos_x - width

        center = self._content_widget.parent().mapTo(
            self,
            self._content_widget.rect().center()
        )
        pos_y = center.y() - (height * 0.5)

        self._create_overlay_button.setGeometry(
            start_pos_x, pos_y,
            width, height
        )

    def _update_create_overlay_visibility(
        self, global_pos: QtCore.QPoint | None = None
    ) -> None:
        if global_pos is None:
            global_pos = QtGui.QCursor.pos()

        under_mouse = False
        my_pos = self.mapFromGlobal(global_pos)
        if self.rect().contains(my_pos):
            widget_geo = self._overview_widget.get_product_views_geo()
            widget_x = widget_geo.left() + (widget_geo.width() * 0.5)
            under_mouse = widget_x < global_pos.x()
        self._create_overlay_button.set_under_mouse(under_mouse)

    def _copy_report(self) -> None:
        data = self._controller.get_publish_report_data()
        report_string = json.dumps(data, indent=4)

        mime_data = QtCore.QMimeData()
        mime_data.setText(report_string)
        QtWidgets.QApplication.instance().clipboard().setMimeData(
            mime_data
        )
        self._controller.emit_card_message(
            "Report added to clipboard",
            CardMessageTypes.info
        )

    def _export_report(self) -> None:
        default_filename = "publish-report-{}".format(
            time.strftime("%y%m%d-%H-%M")
        )
        default_filepath = os.path.join(
            os.path.expanduser("~"),
            default_filename
        )
        new_filepath, ext = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save report", default_filepath, ".json"
        )
        if not ext or not new_filepath:
            return

        full_path = new_filepath + ext
        self._controller.store_publish_report(full_path)
        self._controller.emit_card_message(
            "Report saved",
            CardMessageTypes.info
        )


class ErrorsMessageBox(ErrorMessageBox):
    def __init__(self, error_title, failed_info, message_start, parent):
        self._failed_info = failed_info
        self._message_start = message_start
        self._info_with_id = [
            # Id must be string when used in tab widget
            {"id": str(idx), "info": info}
            for idx, info in enumerate(failed_info)
        ]
        self._widgets_by_id = {}
        self._tabs_widget = None
        self._stack_layout = None

        super().__init__(error_title, parent)

        layout = self.layout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        footer_layout = self._footer_widget.layout()
        footer_layout.setContentsMargins(5, 5, 5, 5)

    def _get_report_data(self) -> list[str]:
        output = []
        for info in self._failed_info:
            item_label = info.get("label")
            item_identifier = info["identifier"]
            if item_label:
                report_message = f"{item_label} ({item_identifier})"
            else:
                report_message = str(item_identifier)

            if self._message_start:
                report_message = f"{self._message_start} {report_message}"

            report_message += f"\n\nError: {info['message']}"
            formatted_traceback = info.get("traceback")
            if formatted_traceback:
                report_message += f"\n\n{formatted_traceback}"
            output.append(report_message)
        return output

    def _create_content(self, content_layout):
        tabs_widget = PublisherTabsWidget(self)

        stack_widget = QtWidgets.QFrame(self._content_widget)
        stack_layout = QtWidgets.QStackedLayout(stack_widget)

        first = True
        for item in self._info_with_id:
            item_id = item["id"]
            info = item["info"]
            message = info["message"]
            formatted_traceback = info.get("traceback")
            item_label = info.get("label")
            if not item_label:
                item_label = info["identifier"]

            msg_widget = QtWidgets.QWidget(stack_widget)
            msg_layout = QtWidgets.QVBoxLayout(msg_widget)
            msg_layout.setContentsMargins(9, 9, 9, 9)
            msg_layout.setSpacing(6)

            exc_msg_template = "<span style='font-weight:bold'>{}</span>"
            message_label_widget = QtWidgets.QLabel(msg_widget)
            message_label_widget.setText(
                exc_msg_template.format(self.convert_text_for_html(message))
            )
            msg_layout.addWidget(message_label_widget, 0)

            if formatted_traceback:
                line_widget = self._create_line(msg_widget)
                tb_widget = self._create_traceback_widget(formatted_traceback)
                msg_layout.addWidget(line_widget, 0)
                msg_layout.addWidget(tb_widget, 0)

            msg_layout.addStretch(1)

            tabs_widget.add_tab(item_label, item_id)
            stack_layout.addWidget(msg_widget)
            if first:
                first = False
                stack_layout.setCurrentWidget(msg_widget)

            self._widgets_by_id[item_id] = msg_widget

        content_layout.addWidget(tabs_widget, 0)
        content_layout.addWidget(stack_widget, 1)

        tabs_widget.tab_changed.connect(self._on_tab_change)

        self._tabs_widget = tabs_widget
        self._stack_layout = stack_layout

    def _on_tab_change(self, old_identifier, identifier):
        widget = self._widgets_by_id[identifier]
        self._stack_layout.setCurrentWidget(widget)
