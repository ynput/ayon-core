from pathlib import Path

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core import resources
from ayon_core.pipeline.actions import WorkfileAreaType
from ayon_core.pipeline.actions.workfile import (
    SAVE_AS_FORM_KEY,
    SAVE_CHANGES_FORM_KEY,
    TASK_IN_USE_FORM_KEY,
)
from ayon_core.style import get_default_entity_icon_color
from ayon_core.tools.attribute_defs import AttributeDefinitionsDialog
from ayon_core.tools.utils import (
    TASKS_MODEL_SENDER_NAME,
    FoldersWidget,
    MessageOverlayObject,
    TasksWidget,
    FoldersFiltersWidget,
    get_qt_icon,
    ConnectionOverlay,
)
from ayon_core.tools.utils.entity_thumbnails import EntityThumbnailsLoader
from ayon_core.tools.workfiles.abstract import ActionSelectionData
from ayon_core.tools.workfiles.control import BaseWorkfileController
from ayon_core.ui.components import (
    AYButton,
    AYLabel,
    AYContainer,
    AYHBoxLayout,
    AYVBoxLayout,
    AYLineEdit,
    AYSegmentedControl,
    ContextBreadcrumb,
)
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue

from .files_widget import FilesWidget
from .save_as_dialog import SaveAsDialog
from .side_panel import SidePanelWidget
from .utils import (
    BaseOverlayFrame,
    save_changes_prompt,
    confirm_task_in_use,
)

WORKFILE_CSS_PATH = Path(__file__).parent / "workfiles_style.css"


class InvalidHostOverlay(BaseOverlayFrame):
    def __init__(self, parent):
        super().__init__(parent)

        label_widget = AYLabel(
            (
                "Workfiles tool is not supported in this host/DCCs."
                "<br/><br/>This may be caused by a bug."
                " Please contact your TD for more information."
            ),
            parent=self,
        )
        label_widget.setAlignment(QtCore.Qt.AlignCenter)
        label_widget.setObjectName("OverlayFrameLabel")

        layout = AYVBoxLayout(self)
        layout.addStretch(2)
        layout.addWidget(label_widget, 0, QtCore.Qt.AlignCenter)
        layout.addStretch(3)

        label_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)


class WorkfilesToolWindow(AYContainer):
    """WorkFiles Window.

    Main windows of workfiles tool.

    Args:
        controller (AbstractWorkfilesFrontend): Frontend controller.
        parent (Optional[QtWidgets.QWidget]): Parent widget.
    """
    def __init__(self, controller=None, parent=None):
        if controller is None:
            controller = BaseWorkfileController()

        title = "AYON Workfiles"
        subtitle = controller.get_window_subtitle()
        if subtitle:
            title += f" - {subtitle}"

        super().__init__(
            parent,
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Default,
            layout_margin=8,
            layout_spacing=8,
        )
        self.setWindowTitle(title)
        icon = QtGui.QIcon(resources.get_ayon_icon_filepath())
        self.setWindowIcon(icon)
        flags = self.windowFlags() | QtCore.Qt.Window
        self.setWindowFlags(flags)

        self._default_window_flags = flags

        self._folders_widget = None

        self._files_widget = None

        self._first_show = True
        self._controller_refreshed = False
        self._context_to_set = None
        # Host validation should happen only once
        self._host_is_valid = None

        self._controller = controller

        # Create pages widget and set it as central widget
        pages_widget = QtWidgets.QStackedWidget(self)

        home_page_widget = QtWidgets.QWidget(pages_widget)

        # Current context of the host
        context_path = ContextBreadcrumb(home_page_widget, clickable=True)
        project_thumbnail_loader = EntityThumbnailsLoader(
            controller,
            "project",
            QtCore.QSize(28, 16),
            radius=2,
            parent=self,
        )

        home_body_widget = QtWidgets.QWidget(home_page_widget)

        col_1_widget = self._create_col_1_widget(controller, parent)
        col_2_widget = self._create_col_2_widget(controller, home_body_widget)
        col_3_widget = self._create_col_3_widget(controller, home_body_widget)
        side_panel = SidePanelWidget(controller, home_body_widget)

        pages_widget.addWidget(home_page_widget)

        # Build home
        home_page_layout = AYVBoxLayout(home_page_widget, margin=0, spacing=8)
        home_page_layout.addWidget(context_path, 0, QtCore.Qt.AlignLeft)
        home_page_layout.addWidget(home_body_widget, 1)

        # Build home - body
        body_layout = AYVBoxLayout(home_body_widget, margin=0, spacing=4)
        split_widget = QtWidgets.QSplitter(home_body_widget)
        split_widget.addWidget(col_1_widget)
        split_widget.addWidget(col_2_widget)
        split_widget.addWidget(col_3_widget)
        split_widget.addWidget(side_panel)
        split_widget.setSizes([350, 175, 550, 190])

        body_layout.addWidget(split_widget)

        self.add_widget(pages_widget, stretch=1)

        overlay_messages_widget = MessageOverlayObject(self)
        overlay_invalid_host = InvalidHostOverlay(self)
        overlay_invalid_host.setVisible(False)
        connection_overlay = ConnectionOverlay(controller, self)

        show_timer = QtCore.QTimer()
        show_timer.setSingleShot(True)
        show_timer.setInterval(50)

        show_timer.timeout.connect(self._on_show)
        context_path.folder_clicked.connect(self._on_context_folder_clicked)
        context_path.task_clicked.connect(self._on_go_to_current_clicked)
        project_thumbnail_loader.thumbnails_changed.connect(
            self._update_project_thumbnail
        )

        controller.register_event_callback(
            "save_as.finished",
            self._on_save_as_finished,
        )
        controller.register_event_callback(
            "copy_representation.finished",
            self._on_copy_representation_finished,
        )
        controller.register_event_callback(
            "open_workfile.finished",
            self._on_open_finished
        )
        controller.register_event_callback(
            "workfile_action.finished",
            self._on_workfile_action_finished
        )
        controller.register_event_callback(
            "controller.reset.started",
            self._on_controller_refresh_started,
        )
        controller.register_event_callback(
            "controller.reset.finished",
            self._on_controller_refresh_finished,
        )
        controller.register_event_callback(
            "current_context.changed",
            self._on_current_context_changed,
        )
        controller.register_event_callback(
            "ayon.connection.opened",
            self._on_server_connection_opened,
        )

        self._overlay_messages_widget = overlay_messages_widget
        self._overlay_invalid_host = overlay_invalid_host
        self._connection_overlay = connection_overlay
        # Refresh was postponed because server was not available
        self._refresh_on_connection = False
        self._home_page_widget = home_page_widget
        self._pages_widget = pages_widget
        self._home_body_widget = home_body_widget
        self._split_widget = split_widget

        self._project_name = self._controller.get_current_project_name()

        self._context_path = context_path
        self._project_thumbnail_loader = project_thumbnail_loader
        self._task_icon_context_id = f"workfiles_task_icon_{id(self)}"
        self._side_panel = side_panel

        self._show_timer = show_timer

        self._post_init()

    def _post_init(self):
        self._on_files_view_changed()

        # Keep column headers of all views on one line
        header_widgets = (
            self._folders_header_widget,
            self._tasks_header_widget,
            self._files_header_widget,
        )
        header_height = max(
            widget.sizeHint().height() for widget in header_widgets
        )
        for widget in header_widgets:
            widget.setFixedHeight(header_height)

        # Force focus on the open button by default, required for Houdini.
        self._files_widget.setFocus()

        self.resize(1260, 600)

    def _create_col_1_widget(self, controller, parent):
        col_widget = QtWidgets.QWidget(parent)
        header_widget = QtWidgets.QWidget(col_widget)

        filters_widget = FoldersFiltersWidget(header_widget)

        go_to_current_btn = AYButton(
            icon="arrow_downward",
            variant=AYButton.Variants.Surface,
            tooltip="Select the current context in the hierarchy",
            parent=header_widget,
        )
        refresh_btn = AYButton(
            icon="sync",
            variant=AYButton.Variants.Surface,
            tooltip="Refresh",
            parent=header_widget,
        )

        header_layout = AYHBoxLayout(header_widget, margin=0, spacing=4)
        header_layout.addWidget(filters_widget, 1)
        header_layout.addWidget(go_to_current_btn, 0)
        header_layout.addWidget(refresh_btn, 0)

        folder_widget = FoldersWidget(
            controller, col_widget, handle_expected_selection=True
        )
        folder_widget.set_status_column_visible(True)

        col_layout = AYVBoxLayout(col_widget, margin=0, spacing=4)
        col_layout.addWidget(header_widget, 0)
        col_layout.addWidget(folder_widget, 1)

        filters_widget.text_changed.connect(self._on_folder_filter_change)
        filters_widget.my_tasks_changed.connect(
            self._on_my_tasks_checkbox_state_changed
        )
        go_to_current_btn.clicked.connect(self._on_go_to_current_clicked)
        refresh_btn.clicked.connect(self._on_refresh_clicked)

        self._folders_widget = folder_widget
        self._folders_header_widget = header_widget

        self._filters_widget = filters_widget

        return col_widget

    def _create_col_2_widget(self, controller, parent):
        col_widget = QtWidgets.QWidget(parent)

        # Empty space next to headers of the other columns
        header_widget = QtWidgets.QWidget(col_widget)

        tasks_widget = TasksWidget(
            controller, col_widget, handle_expected_selection=True
        )
        tasks_widget.set_status_column_visible(True)

        col_layout = AYVBoxLayout(col_widget, margin=0, spacing=4)
        col_layout.addWidget(header_widget, 0)
        col_layout.addWidget(tasks_widget, 1)

        self._tasks_widget = tasks_widget
        self._tasks_header_widget = header_widget

        return col_widget

    def _create_col_3_widget(self, controller, parent):
        col_widget = QtWidgets.QWidget(parent)

        header_widget = QtWidgets.QWidget(col_widget)

        files_filter_input = AYLineEdit(
            placeholder="Filter files...",
            variant=AYLineEdit.Variants.Search_Field,
            parent=header_widget,
        )

        files_view_switch = AYSegmentedControl(
            [
                (WorkfileAreaType.workarea, "Work area"),
                (WorkfileAreaType.published, "Published"),
            ],
            parent=header_widget,
        )

        header_layout = AYHBoxLayout(header_widget, margin=0, spacing=4)
        header_layout.addWidget(files_filter_input, 1)
        header_layout.addWidget(files_view_switch, 0)

        files_widget = FilesWidget(controller, col_widget)

        col_layout = AYVBoxLayout(col_widget, margin=0, spacing=4)
        col_layout.addWidget(header_widget, 0)
        col_layout.addWidget(files_widget, 1)

        files_filter_input.textChanged.connect(
            self._on_file_text_filter_change)
        files_view_switch.value_changed.connect(self._on_files_view_changed)

        self._files_filter_input = files_filter_input
        self._files_view_switch = files_view_switch

        self._files_widget = files_widget
        self._files_header_widget = header_widget

        return col_widget

    def set_window_on_top(self, on_top):
        """Set window on top of other windows.

        Args:
            on_top (bool): Show on top of other windows.
        """

        flags = self._default_window_flags
        if on_top:
            flags |= QtCore.Qt.WindowStaysOnTopHint
        if self.windowFlags() != flags:
            self.setWindowFlags(flags)

    def ensure_visible(self, use_context=True, save=True, on_top=False):
        """Ensure the window is visible.

        This method expects arguments for compatibility with previous variant
            of Workfiles tool.

        Args:
            use_context (Optional[bool]): DEPRECATED: This argument is
                ignored.
            save (Optional[bool]): Allow to save workfiles.
            on_top (Optional[bool]): Show on top of other windows.
        """

        save = True if save is None else save
        on_top = False if on_top is None else on_top

        is_visible = self.isVisible()
        self._controller.set_save_enabled(save)
        self.set_window_on_top(on_top)

        self.show()
        self.raise_()
        self.activateWindow()
        if is_visible:
            self.refresh()

    def refresh(self, force: bool = False):
        """Trigger refresh of workfiles tool controller.

        Args:
            force (bool): Reset also data shared with other tools.

        """
        self._controller.reset(force)

    def showEvent(self, event):
        super(WorkfilesToolWindow, self).showEvent(event)
        self._show_timer.start()
        if self._first_show:
            self._first_show = False
            self.setStyleSheet(WORKFILE_CSS_PATH.read_text())

    def keyPressEvent(self, event):
        """Custom keyPressEvent.

        Override keyPressEvent to do nothing so that Maya's panels won't
        take focus when pressing "SHIFT" whilst mouse is over viewport or
        outliner. This way users don't accidentally perform Maya commands
        whilst trying to name an instance.
        """

        pass

    def _on_show(self):
        # Postpone refresh until server is available
        if self._controller.check_server_available():
            self.refresh()
        else:
            self._refresh_on_connection = True

    def _on_server_connection_opened(self):
        if self._refresh_on_connection:
            self._refresh_on_connection = False
            self.refresh()

    def _on_file_text_filter_change(self, text):
        self._files_widget.set_text_filter(text)

    def _on_files_view_changed(self):
        """Work area or published view was selected.

        Tell children widgets about it so they can handle the mode.
        """

        published_mode = (
            self._files_view_switch.value() == WorkfileAreaType.published
        )
        self._files_widget.set_published_mode(published_mode)
        self._side_panel.set_published_mode(published_mode)

    def _on_folder_filter_change(self, text):
        self._folders_widget.set_name_filter(text)

    def _on_go_to_current_clicked(self):
        self._controller.go_to_current_context()
        self._folders_widget.scroll_to_selected_folder()

    def _on_context_folder_clicked(self, folder_path: str) -> None:
        self._folders_widget.set_selected_folder_path(folder_path)
        self._folders_widget.scroll_to_selected_folder()

    def _on_current_context_changed(self) -> None:
        # Window is refreshed when it is shown
        if self.isVisible():
            self._update_context_path()

    def _update_context_path(self) -> None:
        """Show current context of the host."""
        project_name = self._controller.get_current_project_name()
        if not project_name:
            return

        context = self._controller.get_current_context()
        task_name = context["task_name"]
        parts = [project_name]
        if context["folder_path"]:
            parts.append(context["folder_path"].strip("/"))
            if task_name:
                parts.append(task_name)
        path = "/".join(parts)

        # Keep the task icon if the context is the same
        if path != self._context_path.text():
            self._context_path.setText(path, task_name)
        self._load_task_icon(
            path, project_name, context["folder_id"], task_name
        )

        self._project_thumbnail_loader.load(
            [project_name], self.devicePixelRatioF()
        )
        self._update_project_thumbnail()

    def _load_task_icon(self, path, project_name, folder_id, task_name):
        """Show icon of the current task once its type is fetched."""
        task_queue = get_task_queue()
        # Drop pending fetch of previous context
        task_queue.clear_context_tasks(self._task_icon_context_id)
        if not folder_id or not task_name:
            return

        controller = self._controller

        def _fetch_task_type_item():
            # Tasks widget would refresh in this thread with other sender
            sender = TASKS_MODEL_SENDER_NAME
            task_item = controller.get_task_item_by_name(
                project_name, folder_id, task_name, sender
            )
            if task_item is None:
                return None
            for task_type_item in controller.get_task_type_items(
                project_name, sender
            ):
                if task_type_item.name == task_item.task_type:
                    return task_type_item
            return None

        task_queue.enqueue(AsyncTask(
            name="fetch_current_task_type",
            function=_fetch_task_type_item,
            callback=lambda item: self._on_task_type_fetched(
                path, task_name, item
            ),
            context_id=self._task_icon_context_id,
        ))

    def _on_task_type_fetched(self, path, task_name, task_type_item):
        # Context changed meanwhile, or fetching failed
        if task_type_item is None or path != self._context_path.text():
            return
        self._context_path.setText(
            path,
            task_name,
            task_type_item.icon or "task_alt",
            task_type_item.color or get_default_entity_icon_color(),
        )

    def _update_project_thumbnail(self) -> None:
        self._context_path.set_thumbnail(
            self._project_thumbnail_loader.get_pixmap(
                self._controller.get_current_project_name()
            )
        )

    def _on_refresh_clicked(self):
        self.refresh(force=True)

    def _on_controller_refresh_started(self):
        self._controller_refreshed = True

    def _on_controller_refresh_finished(self):
        if self._host_is_valid is None:
            self._host_is_valid = self._controller.is_host_valid()
            self._overlay_invalid_host.setVisible(not self._host_is_valid)

        if not self._host_is_valid:
            return

        self._project_name = self._controller.get_current_project_name()
        self._update_context_path()
        self._folders_widget.set_project_name(self._project_name)
        self._tasks_widget.refresh()

        # Update my tasks
        self._on_my_tasks_checkbox_state_changed(
            self._filters_widget.is_my_tasks_checked()
        )

    def _on_save_as_finished(self, event):
        if event["failed"]:
            self._show_failed_message(
                "Failed to save workfile", event["error_message"]
            )
        else:
            self._overlay_messages_widget.add_message(
                "Workfile saved"
            )

    def _on_copy_representation_finished(self, event):
        if event["failed"]:
            self._show_failed_message(
                "Failed to copy published workfile", event["error_message"]
            )
        else:
            self._overlay_messages_widget.add_message(
                "Publish workfile saved"
            )

    def _on_open_finished(self, event):
        if event["failed"]:
            self._show_failed_message(
                "Failed to open workfile", event["error_message"]
            )
        else:
            self.close()

    def _show_failed_message(self, title, error_message):
        if not error_message:
            self._overlay_messages_widget.add_message(title, "error")
            return
        QtWidgets.QMessageBox.warning(self, title, error_message)

    def _on_workfile_action_finished(self, event):
        if event["crashed"]:
            self._overlay_messages_widget.add_message(
                "Action failed",
                "error",
            )
            return

        result = event["result"]
        if result is None:
            return

        if result.message:
            message_type = None if result.success else "error"
            self._overlay_messages_widget.add_message(
                result.message, message_type
            )

        # Action continues when the form, Save As dialog, save changes
        #   prompt or task in-use prompt is accepted
        form_values = None
        if result.form is not None:
            form_values = self._exec_action_form(
                result.form, result.form_values
            )
        elif result.show_save_as_form is not None:
            save_as_values = self._exec_save_as_dialog(
                result.show_save_as_form
            )
            if save_as_values is not None:
                form_values = {SAVE_AS_FORM_KEY: save_as_values}
        elif result.show_save_changes_form:
            save_changes = save_changes_prompt(self)
            if save_changes is not None:
                form_values = {SAVE_CHANGES_FORM_KEY: save_changes}
        elif result.show_task_in_use_form is not None:
            task_in_use_form = result.show_task_in_use_form
            if confirm_task_in_use(
                self._controller, task_in_use_form.task_id, self
            ):
                form_values = {TASK_IN_USE_FORM_KEY: True}
        else:
            self._apply_action_result(result)
            return

        if form_values is not None:
            self._controller.trigger_workfile_action(
                event["identifier"],
                ActionSelectionData.from_data(event["selection"]),
                event["data"],
                form_values,
            )

    def _apply_action_result(self, result):
        if result.close_tool:
            self.close()
            return

        redirect = result.redirect
        # Redirect does refresh too, so files created by the action can be
        #   selected
        if result.refresh or redirect is not None:
            self.refresh()

        if redirect is not None:
            self._redirect(redirect)

    def _exec_save_as_dialog(self, form_inputs):
        dialog = SaveAsDialog(
            self._controller,
            self,
            extension=form_inputs.extension,
            folder_id=form_inputs.folder_id,
            task_id=form_inputs.task_id,
            version=form_inputs.version,
            comment=form_inputs.comment,
            description=form_inputs.description,
        )
        dialog.update_context()
        dialog.exec_()
        return dialog.get_result()

    def _exec_action_form(self, form, form_values):
        dialog = AttributeDefinitionsDialog(
            form.fields,
            title=form.title,
            parent=self,
        )
        if form_values:
            dialog.set_values(form_values)

        if form.submit_label:
            dialog.set_submit_label(form.submit_label)
        else:
            dialog.set_submit_visible(False)

        if form.submit_icon:
            dialog.set_submit_icon(get_qt_icon(form.submit_icon))

        if form.cancel_label:
            dialog.set_cancel_label(form.cancel_label)
        else:
            dialog.set_cancel_visible(False)

        if form.cancel_icon:
            dialog.set_cancel_icon(get_qt_icon(form.cancel_icon))

        dialog.setMinimumSize(300, 140)
        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return None
        return dialog.get_values()

    def _redirect(self, redirect):
        if redirect.area is not None:
            self._files_view_switch.set_value(redirect.area)

        # Use current selection if the context is not defined
        folder_id = redirect.folder_id
        task_name = redirect.task_name
        if not folder_id:
            folder_id = self._controller.get_selected_folder_id()
            if not task_name:
                task_name = self._controller.get_selected_task_name()

        self._controller.set_expected_selection(
            folder_id,
            task_name,
            workfile_name=redirect.workfile_name,
            representation_id=redirect.representation_id,
        )

    def _on_my_tasks_checkbox_state_changed(self, enabled: bool) -> None:
        folder_ids = None
        task_ids = None
        if enabled:
            entity_ids = self._controller.get_my_tasks_entity_ids(
                self._project_name
            )
            folder_ids = entity_ids["folder_ids"]
            task_ids = entity_ids["task_ids"]
        self._folders_widget.set_folder_ids_filter(folder_ids)
        self._tasks_widget.set_task_ids_filter(task_ids)
