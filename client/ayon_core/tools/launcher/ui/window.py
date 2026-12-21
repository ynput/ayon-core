from __future__ import annotations

from pathlib import Path

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core import resources
from ayon_core.tools.launcher.control import BaseLauncherController
from ayon_core.tools.utils import (
    MessageOverlayObject,
    ProjectsWidget,
    ConnectionOverlay,
    WindowStateKeeper,
)
from ayon_core.tools.utils.view_preferences import request_user_preference
from ayon_core.ui.components import (
    AYContainer,
    AYHBoxLayout,
    AYVBoxLayout,
    AYLineEdit,
    AYButton,
    AYMenu,
)

from .hierarchy_page import HierarchyPage
from .actions_widget import ActionsWidget
from .recent_actions_widget import RecentActionsButton

LAUNCHER_CSS_PATH = Path(__file__).parent / "launcher_style.css"


class LauncherWindow(AYContainer):
    """Launcher interface"""
    message_interval = 5000
    refresh_interval = 10000
    page_side_anim_interval = 250

    def __init__(self, controller=None, parent=None):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_margin=10,
            layout_spacing=16,
        )

        if controller is None:
            controller = BaseLauncherController()

        icon = QtGui.QIcon(resources.get_ayon_icon_filepath())
        self.setWindowIcon(icon)
        self.setWindowTitle("Launcher")
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
        self.setStyleSheet(LAUNCHER_CSS_PATH.read_text())

        # Allow minimize
        self.setWindowFlags(
            QtCore.Qt.Window
            | QtCore.Qt.CustomizeWindowHint
            | QtCore.Qt.WindowTitleHint
            | QtCore.Qt.WindowMinimizeButtonHint
            | QtCore.Qt.WindowCloseButtonHint
        )

        self._controller = controller

        overlay_object = MessageOverlayObject(self)

        # Main content - Pages & Actions
        content_body = QtWidgets.QSplitter(self)

        # Pages
        pages_widget = QtWidgets.QWidget(content_body)

        # - First page - Projects
        projects_page = QtWidgets.QWidget(pages_widget)
        projects_header_widget = QtWidgets.QWidget(projects_page)

        projects_filter_text = AYLineEdit(
            placeholder="Filter projects...",
            variant=AYLineEdit.Variants.Search_Field,
            parent=projects_header_widget,
        )

        refresh_btn = AYButton(
            icon="sync",
            variant=AYButton.Variants.Surface,
            tooltip="Refresh projects",
            parent=projects_header_widget,
        )
        preferences_btn = AYButton(
            icon="settings",
            variant=AYButton.Variants.Surface,
            tooltip="Launcher preferences",
            parent=projects_header_widget,
        )

        projects_header_layout = AYHBoxLayout(
            projects_header_widget, margin=0, spacing=4
        )
        recent_actions_btn = RecentActionsButton(
            controller, projects_header_widget
        )

        projects_header_layout.addWidget(projects_filter_text, 1)
        projects_header_layout.addWidget(refresh_btn, 0)
        projects_header_layout.addWidget(recent_actions_btn, 0)
        projects_header_layout.addWidget(preferences_btn, 0)

        projects_widget = ProjectsWidget(controller, pages_widget)

        projects_layout = AYVBoxLayout(projects_page, margin=0, spacing=4)
        projects_layout.addWidget(projects_header_widget, 0)
        projects_layout.addWidget(projects_widget, 1)

        # - Second page - Hierarchy (folders & tasks)
        hierarchy_page = HierarchyPage(controller, pages_widget)
        # Folders load while the page slides in, show loading placeholder
        #   only if they are not loaded when the slide finishes.
        hierarchy_page.set_folders_loading_delay(self.page_side_anim_interval)

        pages_layout = AYHBoxLayout(pages_widget, margin=0, spacing=0)
        pages_layout.addWidget(projects_page, 1)
        pages_layout.addWidget(hierarchy_page, 1)

        # Actions
        actions_widget = ActionsWidget(controller, content_body)

        # Vertically split Pages and Actions
        content_body.setContentsMargins(0, 0, 0, 0)
        content_body.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Expanding
        )
        content_body.setOrientation(QtCore.Qt.Vertical)
        content_body.addWidget(pages_widget)
        content_body.addWidget(actions_widget)

        # Set useful default sizes and set stretch
        # for the pages so that is the only one that
        # stretches on UI resize.
        content_body.setStretchFactor(0, 10)
        content_body.setSizes([580, 160])

        # Use AYContainer's add_widget instead of manual layout
        self.add_widget(content_body)

        actions_refresh_timer = QtCore.QTimer()
        actions_refresh_timer.setInterval(self.refresh_interval)

        page_slide_anim = QtCore.QVariantAnimation(self)
        page_slide_anim.setDuration(self.page_side_anim_interval)
        page_slide_anim.setStartValue(0.0)
        page_slide_anim.setEndValue(1.0)
        page_slide_anim.setEasingCurve(QtCore.QEasingCurve.OutQuad)

        refresh_btn.clicked.connect(self._on_refresh_request)
        preferences_btn.clicked.connect(self._on_preferences_click)
        projects_widget.refreshed.connect(self._on_projects_refresh)
        # After the pages were refreshed
        projects_widget.refreshed.connect(self._restore_last_context)

        actions_refresh_timer.timeout.connect(
            self._on_actions_refresh_timeout)
        page_slide_anim.valueChanged.connect(
            self._on_page_slide_value_changed)
        page_slide_anim.finished.connect(self._on_page_slide_finished)
        projects_filter_text.textChanged.connect(
            self._on_project_filter_change)

        controller.register_event_callback(
            "selection.project.changed",
            self._on_project_selection_change,
        )
        controller.register_event_callback(
            "action.trigger.started",
            self._on_action_trigger_started,
        )
        controller.register_event_callback(
            "action.trigger.finished",
            self._on_action_trigger_finished,
        )
        controller.register_event_callback(
            "webaction.trigger.started",
            self._on_webaction_trigger_started,
        )
        controller.register_event_callback(
            "webaction.trigger.finished",
            self._on_webaction_trigger_finished,
        )
        controller.register_event_callback(
            "recent_action.unavailable",
            self._on_recent_action_unavailable,
        )
        controller.register_event_callback(
            "recent_action.context_not_found",
            self._on_recent_action_context_not_found,
        )
        controller.register_event_callback(
            "recent_action.project_inactive",
            self._on_recent_action_project_inactive,
        )
        controller.register_event_callback(
            "expected_selection_changed",
            self._on_expected_selection_changed,
        )
        controller.register_event_callback(
            "ayon.connection.opened",
            self._on_server_connection_opened,
        )

        connection_overlay = ConnectionOverlay(controller, self)

        window_state = WindowStateKeeper(
            self,
            controller,
            {
                "content": content_body,
                "hierarchy": hierarchy_page.get_splitter(),
            },
            {"workfiles": hierarchy_page.get_workfiles_header()},
        )

        self._window_state = window_state
        self._first_show = True
        # User preference to open the last context after a restart
        self._restore_preference: bool | None = None
        self._restore_pending = False
        self._skip_page_slide = False
        self._overlay_object = overlay_object
        self._connection_overlay = connection_overlay
        # Refresh was postponed because server was not available
        self._refresh_on_connection = False

        self._controller = controller

        self._is_on_projects_page = True
        self._window_is_active = False
        self._refresh_on_activate = False
        self._selected_project_name = None

        self._pages_widget = pages_widget
        self._pages_layout = pages_layout
        self._projects_page = projects_page
        self._projects_widget = projects_widget
        self._preferences_btn = preferences_btn
        self._projects_filter_text = projects_filter_text
        self._hierarchy_page = hierarchy_page
        self._actions_widget = actions_widget
        # self._action_history = action_history

        self._actions_refresh_timer = actions_refresh_timer
        self._page_slide_anim = page_slide_anim

        hierarchy_page.setVisible(not self._is_on_projects_page)
        self.resize(1100, 740)

    def showEvent(self, event):
        if self._first_show:
            self._first_show = False
            self._window_state.restore()
            request_user_preference(
                self._controller,
                "restore_last_context",
                self._on_restore_preference,
            )
        super().showEvent(event)
        self._window_is_active = True
        if not self._actions_refresh_timer.isActive():
            self._actions_refresh_timer.start()
        # Postpone refresh until server is available
        if self._controller.check_server_available():
            self._controller.refresh()
        else:
            self._refresh_on_connection = True

    def closeEvent(self, event):
        super().closeEvent(event)
        self._window_is_active = False
        self._actions_refresh_timer.stop()

    def changeEvent(self, event):
        if event.type() in (
            QtCore.QEvent.Type.WindowStateChange,
            QtCore.QEvent.ActivationChange,
        ):
            is_active = self.isActiveWindow() and not self.isMinimized()
            self._window_is_active = is_active
            if is_active and self._refresh_on_activate:
                self._refresh_on_activate = False
                self._on_actions_refresh_timeout()
                self._actions_refresh_timer.start()

        super().changeEvent(event)

    def _on_server_connection_opened(self):
        if self._refresh_on_connection:
            self._refresh_on_connection = False
            self._controller.refresh()

    def _on_actions_refresh_timeout(self):
        # Skip actions refresh while server is not available
        if self._controller.get_server_connection_state() is False:
            return
        # Stop timer if widget is not visible
        if self._window_is_active:
            self._controller.refresh_actions()
        else:
            self._refresh_on_activate = True

    def _on_project_selection_change(self, event):
        project_name = event["project_name"]
        self._selected_project_name = project_name
        if not project_name:
            self._go_to_projects_page()

        elif self._is_on_projects_page:
            self._go_to_hierarchy_page(project_name)

    def _on_expected_selection_changed(self, event):
        # Only the project is handled here, it is picked in the projects
        #   list that lives in this window. The rest of the expected
        #   selection is handled by the widgets of the hierarchy page.
        project_data = event.data.get("project")
        if (
            not project_data
            or not project_data["current"]
            or project_data["selected"]
        ):
            return

        project_name = project_data["name"]
        # Opens the hierarchy page if the projects page is shown.
        self._projects_widget.set_selected_project(project_name)
        if (
            self._projects_filter_text.text()
            and self._projects_widget.get_selected_project() != project_name
        ):
            # The project is hidden by the filter
            self._projects_filter_text.setText("")
            self._projects_widget.set_selected_project(project_name)
        # Already on the hierarchy page - show the project in its header.
        self._hierarchy_page.set_selected_project(project_name)
        # The project may not be available anymore.
        if self._controller.get_selected_project_name() == project_name:
            self._controller.expected_project_selected(project_name)

    def _on_preferences_click(self):
        menu = AYMenu(self)
        menu.setToolTipsVisible(True)
        action = menu.addAction("Remember where you left off")
        action.setToolTip(
            "After a restart, open the project, folder and task"
            " you were at."
        )
        action.setCheckable(True)
        action.setChecked(self._restore_preference is True)
        # Until the stored choice is known
        action.setEnabled(self._restore_preference is not None)
        action.toggled.connect(self._on_restore_toggled)
        # Below the button, aligned to its right side
        btn = self._preferences_btn
        pos = QtCore.QPoint(
            btn.width() - menu.sizeHint().width(), btn.height()
        )
        menu.exec_(btn.mapToGlobal(pos))
        menu.deleteLater()

    def _on_restore_toggled(self, checked: bool) -> None:
        self._restore_preference = checked
        self._controller.set_user_preference("restore_last_context", checked)

    def _on_restore_preference(self, value) -> None:
        # On unless the user turned it off
        self._restore_preference = value is not False
        self._restore_pending = self._restore_preference
        self._restore_last_context()

    def _restore_last_context(self) -> None:
        # Once projects are loaded, unless the user opened one meanwhile
        if (
            not self._restore_pending
            or not self._projects_widget.has_content()
        ):
            return
        self._restore_pending = False
        if not self._is_on_projects_page:
            return
        # Straight into the restored project, without the slide
        self._skip_page_slide = True
        if not self._controller.restore_last_context():
            self._skip_page_slide = False

    def _on_project_filter_change(self, text):
        self._projects_widget.set_name_filter(text)

    def _on_refresh_request(self):
        self._controller.refresh(force=True)

    def _on_projects_refresh(self):
        # Refresh only actions on projects page
        if self._is_on_projects_page:
            self._actions_widget.refresh()
            return

        # No projects were found -> go back to projects page
        if not self._projects_widget.has_content():
            self._go_to_projects_page()
            return

        self._hierarchy_page.refresh()
        self._actions_widget.refresh()

    def _show_toast_message(self, message, success=True, message_id=None):
        message_type = None
        if not success:
            message_type = "error"

        self._overlay_object.add_message(
            message, message_type, message_id=message_id
        )

    def _on_recent_action_unavailable(self, event):
        self._show_toast_message(
            "Not available: {}".format(event["full_label"]),
            success=False,
            message_id=event["record_id"],
        )

    def _on_recent_action_context_not_found(self, event):
        self._show_toast_message(
            "{} not found: {}".format(
                event["entity_type"].capitalize(), event["label"]
            ),
            success=False,
            message_id=event["record_id"],
        )

    def _on_recent_action_project_inactive(self, event):
        self._show_toast_message(
            "Project is inactive: {}".format(event["project_name"]),
            success=False,
            message_id=event["record_id"],
        )

    def _on_action_trigger_started(self, event):
        self._show_toast_message(
            "Running: {}".format(event["full_label"]),
            message_id=event["trigger_id"],
        )

    def _on_action_trigger_finished(self, event):
        action_label = event["full_label"]
        if event["failed"]:
            message = f"Failed to run: {action_label}"
        else:
            message = f"Finished: {action_label}"
        self._show_toast_message(
            message,
            not event["failed"],
            message_id=event["trigger_id"],
        )

    def _on_webaction_trigger_started(self, event):
        self._show_toast_message(
            "Running: {}".format(event["full_label"]),
            message_id=event["trigger_id"],
        )

    def _on_webaction_trigger_finished(self, event):
        clipboard_text = event["clipboard_text"]
        if clipboard_text:
            clipboard = QtWidgets.QApplication.clipboard()
            clipboard.setText(clipboard_text)

        action_label = event["full_label"]
        # Avoid to show exception message
        if event["trigger_failed"]:
            self._show_toast_message(
                f"Failed to run: {action_label}",
                message_id=event["trigger_id"]
            )
            return

        # Failed to run webaction, e.g. because of missing webaction handling
        # - not reported by server
        if event["error_message"]:
            self._show_toast_message(
                event["error_message"],
                success=False,
                message_id=event["trigger_id"]
            )
            return

        if event["message"]:
            self._show_toast_message(event["message"], event["success"])

        if event["form"]:
            self._actions_widget.handle_webaction_form_event(event)

    def _is_page_slide_anim_running(self):
        return (
            self._page_slide_anim.state() == QtCore.QAbstractAnimation.Running
        )

    def _go_to_projects_page(self):
        if self._is_on_projects_page:
            return

        # Deselect project in projects widget
        self._projects_widget.set_selected_project(None)
        self._is_on_projects_page = True
        self._hierarchy_page.set_page_visible(False)

        self._start_page_slide_animation()

    def _go_to_hierarchy_page(self, project_name):
        if not self._is_on_projects_page:
            return
        self._is_on_projects_page = False
        self._hierarchy_page.set_page_visible(True, project_name)

        if self._skip_page_slide:
            self._skip_page_slide = False
            self._projects_page.setVisible(False)
            self._hierarchy_page.setVisible(True)
            return
        self._start_page_slide_animation()

    def _start_page_slide_animation(self):
        if self._is_on_projects_page:
            direction = QtCore.QAbstractAnimation.Backward
        else:
            direction = QtCore.QAbstractAnimation.Forward
        self._page_slide_anim.setDirection(direction)
        if self._is_page_slide_anim_running():
            return

        layout_spacing = self._pages_layout.spacing()
        if self._is_on_projects_page:
            hierarchy_geo = self._hierarchy_page.geometry()
            projects_geo = QtCore.QRect(hierarchy_geo)
            projects_geo.moveRight(
                hierarchy_geo.left() - (layout_spacing + 1))

            self._projects_page.setVisible(True)

        else:
            projects_geo = self._projects_page.geometry()
            hierarchy_geo = QtCore.QRect(projects_geo)
            hierarchy_geo.moveLeft(projects_geo.right() + layout_spacing)
            self._hierarchy_page.setVisible(True)

        while self._pages_layout.count():
            self._pages_layout.takeAt(0)

        self._projects_page.setGeometry(projects_geo)
        self._hierarchy_page.setGeometry(hierarchy_geo)

        self._page_slide_anim.start()

    def _on_page_slide_value_changed(self, value):
        layout_spacing = self._pages_layout.spacing()
        content_width = self._pages_widget.width() - layout_spacing
        content_height = self._pages_widget.height()

        # Visible widths of other widgets
        hierarchy_width = int(content_width * value)

        hierarchy_geo = QtCore.QRect(
            content_width - hierarchy_width, 0, content_width, content_height
        )
        projects_geo = QtCore.QRect(hierarchy_geo)
        projects_geo.moveRight(hierarchy_geo.left() - (layout_spacing + 1))

        self._projects_page.setGeometry(projects_geo)
        self._hierarchy_page.setGeometry(hierarchy_geo)

    def _on_page_slide_finished(self):
        self._pages_layout.addWidget(self._projects_page, 1)
        self._pages_layout.addWidget(self._hierarchy_page, 1)
        self._projects_page.setVisible(self._is_on_projects_page)
        self._hierarchy_page.setVisible(not self._is_on_projects_page)

    # def _on_history_action(self, history_data):
    #     action, session = history_data
    #     app = QtWidgets.QApplication.instance()
    #     modifiers = app.keyboardModifiers()
    #
    #     is_control_down = QtCore.Qt.ControlModifier & modifiers
    #     if is_control_down:
    #         # Revert to that "session" location
    #         self.set_session(session)
    #     else:
    #         # User is holding control, rerun the action
    #         self.run_action(action, session=session)
