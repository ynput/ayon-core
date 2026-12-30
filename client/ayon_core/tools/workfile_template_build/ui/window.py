"""Main window of workfile template builder tool."""

from __future__ import annotations

import traceback
from typing import Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core import resources, style
from ayon_core.ui.components import AYButton, AYContainer

from ..abstract import (
    BUILD_CONTEXT_CHANGED_TOPIC,
    PLACEHOLDERS_REFRESHED_TOPIC,
    ActionResult,
    PlaceholderItemInfo,
    PlaceholderPluginItem,
)
from ..control import WorkfileTemplateBuilderController
from .window_actions import WindowActionsMixin
from .constants import (
    BUILD_VIEW_PAGE,
    CREATE_VIEW_PAGE,
    EDITOR_PAGE,
    HINT_PAGE,
    SETTINGS_VIEW_PAGE,
)
from .context_bar import ContextBarWidget
from .create_page import (
    CREATE_SPLITTER_OBJECT_NAME,
    CreatePlaceholdersPage,
)
from .editor_widget import (
    OPTIONS_CONTENT_OBJECT_NAME,
    OPTIONS_SCROLL_OBJECT_NAME,
    PlaceholderEditorWidget,
    create_preset_worker,
)
from .guide_widget import PlaceholderGuideWidget
from .placeholders_widget import PlaceholdersWidget
from .template_build_page import TemplateBuildPage
from .utils import (
    DIVIDER_COLOR,
    INPUT_COLOR,
    PANEL_COLOR,
    get_palette_color,
)


SPLITTER_OBJECT_NAME = "WorkfileTemplateBuilderSplitter"
PAGES_OBJECT_NAME = "WorkfileTemplateBuilderPages"
VIEW_STACK_OBJECT_NAME = "WorkfileTemplateBuilderViewStack"

# Margin inside of the panels
PANEL_MARGIN = 10
# Width of the splitter handle between the panels
SPLITTER_HANDLE_WIDTH = 6

# How often the tool follows the scene selection while it is open
SELECTION_SYNC_INTERVAL_MS = 250

# Input widgets of the placeholder options
OPTION_INPUT_TYPES = (
    "QAbstractSpinBox",
    "QLineEdit",
    "QPlainTextEdit",
    "QTextEdit",
    "QComboBox",
)

_CACHED_WINDOW_STYLESHEET: Optional[str] = None


def _get_cached_stylesheet() -> str:
    """Return the combined AYON and window stylesheet cached in process."""
    global _CACHED_WINDOW_STYLESHEET
    if _CACHED_WINDOW_STYLESHEET is None:
        _CACHED_WINDOW_STYLESHEET = (
            style.load_stylesheet() + _get_window_stylesheet()
        )
    return _CACHED_WINDOW_STYLESHEET


def _get_window_stylesheet() -> str:
    """Rules applied on top of the AYON stylesheet.

    The AYON stylesheet paints every widget with a background color, widgets
    between the panel and the option inputs should show the panel instead.
    Option inputs use the same color as the inputs of the AYON components,
    e.g. the placeholders filter. Separators of the options are as thin as
    the divider below the context bar.

    Returns:
        str: Stylesheet.

    """
    content = "#{}".format(OPTIONS_CONTENT_OBJECT_NAME)
    inputs_selector = ",\n".join(
        "{} {}".format(content, widget_type)
        for widget_type in OPTION_INPUT_TYPES
    )
    disabled_selector = ",\n".join(
        "{} {}:disabled".format(content, widget_type)
        for widget_type in OPTION_INPUT_TYPES
    )
    return """
#{splitter},
#{create_splitter},
#{pages},
#{view_stack},
#{scroll},
#{scroll} > QWidget,
{content} {{
    background: transparent;
}}
{content} #Separator {{
    background: {divider_color};
    min-height: 1px;
    max-height: 1px;
}}
{inputs_selector} {{
    background: {input_color};
}}
{disabled_selector} {{
    background: {panel_color};
}}
""".format(
        splitter=SPLITTER_OBJECT_NAME,
        create_splitter=CREATE_SPLITTER_OBJECT_NAME,
        pages=PAGES_OBJECT_NAME,
        view_stack=VIEW_STACK_OBJECT_NAME,
        scroll=OPTIONS_SCROLL_OBJECT_NAME,
        content=content,
        divider_color=get_palette_color(DIVIDER_COLOR),
        inputs_selector=inputs_selector,
        input_color=get_palette_color(INPUT_COLOR),
        disabled_selector=disabled_selector,
        panel_color=get_palette_color(PANEL_COLOR),
    )


class WorkfileTemplateBuilderWindow(WindowActionsMixin, AYContainer):
    """Manage placeholders of a workfile template.

    Args:
        controller (WorkfileTemplateBuilderController): Backend of the tool.
        parent (Optional[QtWidgets.QWidget]): Parent widget.

    """

    def __init__(
        self,
        controller: WorkfileTemplateBuilderController,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
        )

        self.setWindowTitle("AYON Workfile Template Builder - {}".format(
            controller.get_host_name()
        ))
        self.setWindowIcon(QtGui.QIcon(resources.get_ayon_icon_filepath()))
        self.setObjectName("WorkfileTemplateBuilderWindow")
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Window)

        # --- Workfile and context ---
        context_bar = ContextBarWidget(PANEL_MARGIN, self)

        # --- Placeholders panel ---
        placeholders_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=PANEL_MARGIN,
            layout_spacing=8,
        )
        placeholders_widget = PlaceholdersWidget(
            placeholders_panel, show_add_button=False
        )
        placeholders_panel.add_widget(placeholders_widget, stretch=1)

        # --- Editor panel ---
        editor_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=PANEL_MARGIN,
        )
        pages_widget = QtWidgets.QStackedWidget(editor_panel)
        pages_widget.setObjectName(PAGES_OBJECT_NAME)
        hint_widget = PlaceholderGuideWidget(
            pages_widget, show_add_pointer=False
        )
        editor_widget = PlaceholderEditorWidget(controller, pages_widget)
        # Keep the editor top-aligned with the placeholders list.
        editor_panel.layout().setContentsMargins(
            0, PANEL_MARGIN, PANEL_MARGIN, PANEL_MARGIN
        )
        editor_widget.setContentsMargins(PANEL_MARGIN, 0, 0, 0)
        pages_widget.addWidget(hint_widget)
        pages_widget.addWidget(editor_widget)
        editor_panel.add_widget(pages_widget, stretch=1)

        # Preview is its own third pane so options and result can be read
        #   side by side instead of scrolling past the preview.
        preview_widget = editor_widget.preview_widget
        preview_widget.setContentsMargins(
            PANEL_MARGIN, PANEL_MARGIN, PANEL_MARGIN, PANEL_MARGIN
        )
        preview_widget.setVisible(False)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal, self)
        splitter.setObjectName(SPLITTER_OBJECT_NAME)
        splitter.setHandleWidth(SPLITTER_HANDLE_WIDTH)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(placeholders_panel)
        splitter.addWidget(editor_panel)
        splitter.addWidget(preview_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([400, 500, 350])

        view_stack = QtWidgets.QStackedWidget(self)
        view_stack.setObjectName(VIEW_STACK_OBJECT_NAME)
        create_page = CreatePlaceholdersPage(
            view_stack,
            margin=PANEL_MARGIN,
            splitter_width=SPLITTER_HANDLE_WIDTH,
        )
        template_build_page = TemplateBuildPage(view_stack)
        view_stack.addWidget(create_page)
        view_stack.addWidget(splitter)
        view_stack.addWidget(template_build_page)

        # Shared status footer visible on Create, Settings, and Build pages.
        status_bar = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=4,
        )
        status_bar.layout().setContentsMargins(
            PANEL_MARGIN, 4, PANEL_MARGIN, PANEL_MARGIN
        )
        build_status_btn = AYButton(
            "",
            parent=status_bar,
            variant=AYButton.Variants.Text,
            icon="description",
        )
        build_status_btn.setVisible(False)
        build_progress_bar = QtWidgets.QProgressBar(status_bar)
        build_progress_bar.setRange(0, 0)
        build_progress_bar.setTextVisible(False)
        build_progress_bar.setFixedHeight(3)
        build_progress_bar.setVisible(False)
        status_bar.layout().addWidget(
            build_status_btn, 0, QtCore.Qt.AlignLeft
        )
        status_bar.layout().addWidget(build_progress_bar)
        status_bar.setVisible(False)

        self.add_widget(context_bar)
        self.add_widget(view_stack, stretch=1)
        self.add_widget(status_bar)

        context_bar.context_change_requested.connect(
            self._on_context_change_request
        )
        context_bar.context_reset_requested.connect(
            self._on_context_reset_request
        )
        context_bar.execute_build_requested.connect(
            self._on_execute_build_request
        )
        context_bar.page_changed.connect(self.set_current_page)
        create_page.preset_create_requested.connect(
            self._on_create_preset_immediate
        )
        create_page.custom_create_requested.connect(self._on_create_request)
        create_page.edit_placeholder_requested.connect(
            self.select_placeholder
        )
        create_page.select_in_scene_requested.connect(
            self._on_select_in_scene_request
        )
        create_page.run_requested.connect(self._on_run_request)
        create_page.delete_requested.connect(self._on_remove_request)
        create_page.refresh_requested.connect(self._on_refresh_request)
        template_build_page.open_template_requested.connect(
            self._on_open_template_request
        )
        template_build_page.build_from_template_requested.connect(
            self._on_build_from_template_request
        )
        template_build_page.remove_loaded_assets_requested.connect(
            self._on_remove_loaded_assets_request
        )
        placeholders_widget.selection_changed.connect(
            self._on_selection_change
        )
        placeholders_widget.create_requested.connect(self._on_create_request)
        hint_widget.go_to_create_requested.connect(
            lambda: self.set_current_page(CREATE_VIEW_PAGE)
        )
        placeholders_widget.select_in_scene_requested.connect(
            self._on_select_in_scene_request
        )
        placeholders_widget.run_requested.connect(self._on_run_request)
        placeholders_widget.delete_requested.connect(self._on_remove_request)
        placeholders_widget.refresh_requested.connect(self._on_refresh_request)
        pages_widget.currentChanged.connect(self._update_preview_pane)
        editor_widget.create_requested.connect(self._on_create_confirmed)
        editor_widget.save_requested.connect(self._on_save_confirmed)
        editor_widget.cancel_requested.connect(self._on_create_cancelled)
        editor_widget.run_requested.connect(self._on_run_request)
        editor_widget.remove_requested.connect(self._on_remove_request)
        editor_widget.select_in_scene_requested.connect(
            self._on_select_in_scene_request
        )
        editor_widget.unsaved_changes_changed.connect(
            self._on_unsaved_changes_change
        )
        build_status_btn.clicked.connect(self._on_show_build_report)

        self._event_callbacks = [
            controller.register_event_callback(
                PLACEHOLDERS_REFRESHED_TOPIC,
                self._on_placeholders_refreshed,
            ),
            controller.register_event_callback(
                BUILD_CONTEXT_CHANGED_TOPIC,
                self._on_build_context_changed,
            ),
        ]

        self._controller = controller
        self._context_bar = context_bar
        self._create_page = create_page
        self._placeholders_widget = placeholders_widget
        self._pages_widget = pages_widget
        self._hint_widget = hint_widget
        self._editor_widget = editor_widget
        self._preview_widget = preview_widget
        self._splitter = splitter
        self._view_stack = view_stack
        self._template_build_page = template_build_page
        self._status_bar = status_bar
        self._build_status_btn = build_status_btn
        self._build_progress_bar = build_progress_bar

        self._first_show = True
        self._ignore_selection_change = False
        self._current_identifier: Optional[str] = None
        self._plugin_items: list[PlaceholderPluginItem] = []
        self._placeholder_items_by_id: dict[str, PlaceholderItemInfo] = {}
        self._hint_notice: Optional[str] = None
        self._busy = False
        self._busy_previous_status = ("", False)
        self._last_host_selection: Optional[tuple[str, ...]] = None
        self._preset_generation = 0
        self._preset_worker = None
        self._preset_thread_pool = QtCore.QThreadPool.globalInstance()
        self._context_preset_items: list = []
        self._last_workfile_name: Optional[str] = None
        self._status_has_report = False
        status_clear_timer = QtCore.QTimer(self)
        status_clear_timer.setInterval(4000)
        status_clear_timer.setSingleShot(True)
        status_clear_timer.timeout.connect(lambda: self._set_status_text(""))
        self._status_clear_timer = status_clear_timer

        self._setup_shortcuts()
        self._setup_tab_order()
        selection_timer = QtCore.QTimer(self)
        selection_timer.setInterval(SELECTION_SYNC_INTERVAL_MS)
        selection_timer.timeout.connect(self._sync_host_selection)
        self._selection_sync_timer = selection_timer
        self._editor_widget._confirm_btn.setAutoDefault(True)
        self._editor_widget._confirm_btn.setDefault(True)
        self._update_build_state()
        self._update_loaded_assets_state()
        self._update_build_context()
        self._update_preview_pane()
        self.set_current_page(SETTINGS_VIEW_PAGE)
        self.resize(1250, 720)

    def _setup_shortcuts(self):
        save_shortcut = QtWidgets.QShortcut(
            QtGui.QKeySequence.Save, self
        )
        save_shortcut.activated.connect(self._on_save_shortcut)
        refresh_shortcut = QtWidgets.QShortcut(
            QtGui.QKeySequence.Refresh, self
        )
        refresh_shortcut.activated.connect(self._on_refresh_request)
        escape_shortcut = QtWidgets.QShortcut(
            QtGui.QKeySequence(QtCore.Qt.Key_Escape), self
        )
        escape_shortcut.activated.connect(self._on_escape)
        # Keep a reference so the shortcuts are not garbage collected.
        self._shortcuts = [
            save_shortcut,
            refresh_shortcut,
            escape_shortcut,
        ]

    def _setup_tab_order(self):
        QtWidgets.QWidget.setTabOrder(
            self._placeholders_widget._filter_input,
            self._placeholders_widget._view,
        )
        QtWidgets.QWidget.setTabOrder(
            self._placeholders_widget._view,
            self._editor_widget._confirm_btn,
        )

    # --- Qt overrides -------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self._selection_sync_timer.start()
        if self._first_show:
            self._first_show = False
            self.setStyleSheet(_get_cached_stylesheet())
            self._refresh_guarded()
        elif (
            not self._editor_widget.has_unsaved_changes()
            and not self._busy
        ):
            # Re-showing a hidden window must not show stale scene data.
            self._refresh_guarded()

    def closeEvent(self, event):
        if not self._confirm_discard_changes():
            event.ignore()
            return

        self._editor_widget.stop_dynamic_timer()
        self._stop_preset_worker()
        self._selection_sync_timer.stop()
        self._status_clear_timer.stop()
        for callback in self._event_callbacks:
            deregister = getattr(callback, "deregister", None)
            if deregister is not None:
                deregister()
        self._controller.close()
        super().closeEvent(event)

    def hideEvent(self, event):
        # Do not keep a preview/completion timer running while hidden.
        self._selection_sync_timer.stop()
        self._status_clear_timer.stop()
        self._editor_widget.stop_dynamic_timer()
        self._stop_preset_worker()
        super().hideEvent(event)

    # --- Public API ---------------------------------------------------
    def refresh(self):
        """Collect placeholders from the scene and update the UI."""
        self._controller.reset()

    def set_current_page(self, page_index: int) -> None:
        """Switch between Create, Settings, and Build pages."""
        if page_index not in (
            CREATE_VIEW_PAGE,
            SETTINGS_VIEW_PAGE,
            BUILD_VIEW_PAGE,
        ):
            return
        current_page = self._view_stack.currentIndex()
        if (
            current_page == SETTINGS_VIEW_PAGE
            and page_index != SETTINGS_VIEW_PAGE
        ):
            if not self._confirm_discard_changes():
                self._context_bar.set_current_page(SETTINGS_VIEW_PAGE)
                return
            if self._pages_widget.currentIndex() == EDITOR_PAGE:
                if self._editor_widget.is_create_mode():
                    self._editor_widget.revert_to_original()
                    self._editor_widget.stop_dynamic_timer()
                    self._show_hint_page()
                elif self._editor_widget.has_unsaved_changes():
                    self._editor_widget.revert_to_original()
                    self._editor_widget.stop_dynamic_timer()
        self._view_stack.setCurrentIndex(page_index)
        self._context_bar.set_current_page(page_index)

    def select_placeholder(self, scene_identifier: str) -> bool:
        """Select a placeholder and show its options.

        Hosts can use it to show the placeholder that is selected in the
        scene when the tool is opened.

        Args:
            scene_identifier (str): Scene identifier of the placeholder.

        Returns:
            bool: Placeholder was found and selected.

        """
        if scene_identifier not in self._placeholder_items_by_id:
            return False
        self.set_current_page(SETTINGS_VIEW_PAGE)
        self._placeholders_widget.select_identifier(scene_identifier)
        return self._current_identifier == scene_identifier

    # --- Implementation -----------------------------------------------
    def _on_placeholders_refreshed(self):
        try:
            workfile_name = self._controller.get_workfile_name()
            if (
                self._last_workfile_name is not None
                and workfile_name != self._last_workfile_name
            ):
                self._set_status_text("")
            self._last_workfile_name = workfile_name
            self._context_bar.set_workfile(
                workfile_name,
                self._controller.get_host_name(),
            )
            self._update_template_path()
            self._update_placeholders()
            self._update_presets()
        except Exception:
            self._show_unexpected_error(
                "Failed to update the placeholder list"
            )

    def _on_build_context_changed(self):
        try:
            self._update_build_context()
            self._update_presets()
            if self._pages_widget.currentIndex() == EDITOR_PAGE:
                self._editor_widget.refresh_preview()
        except Exception:
            self._show_unexpected_error("Failed to update the build context")

    def _update_build_context(self):
        context_item = self._controller.get_build_context()
        builder_available = self._controller.is_builder_available()
        self._context_bar.set_build_context(context_item)
        self._context_bar.set_context_enabled(builder_available)
        self._template_build_page.set_build_context(context_item)
        self._template_build_page.set_context_enabled(builder_available)
        self._editor_widget.set_build_context_label(context_item.label)
        self._update_template_path()

    def _update_loaded_assets_state(self):
        supported = self._controller.supports_remove_loaded_assets()
        count = (
            self._controller.get_loaded_containers_count()
            if supported
            else None
        )
        self._template_build_page.set_loaded_assets_state(supported, count)

    def _update_template_path(self):
        self._template_build_page.set_template_path(
            self._controller.get_template_path()
        )

    def _update_placeholders(self):
        try:
            self._update_placeholders_impl()
        except Exception:
            self._show_unexpected_error("Failed to update placeholders")

    def _update_placeholders_impl(self):
        self._plugin_items = self._controller.get_placeholder_plugin_items()
        placeholder_items = self._controller.get_placeholder_items()
        placeholders_error = self._controller.get_placeholders_error()
        self._placeholder_items_by_id = {
            item.scene_identifier: item for item in placeholder_items
        }
        self._update_build_state()
        self._update_loaded_assets_state()

        self._ignore_selection_change = True
        self._placeholders_widget.set_plugin_items(self._plugin_items)
        self._placeholders_widget.set_placeholder_items(placeholder_items)
        self._placeholders_widget.set_error(placeholders_error)
        self._placeholders_widget.select_identifier(self._current_identifier)
        self._ignore_selection_change = False

        self._create_page.set_builder_available(
            self._controller.is_builder_available()
        )
        self._create_page.set_plugin_items(self._plugin_items)
        self._create_page.set_placeholder_items(placeholder_items)
        self._create_page.set_error(placeholders_error)
        self._sync_create_page_presets()

        # Placeholder that was edited may be gone from the scene
        if self._current_identifier not in self._placeholder_items_by_id:
            self._current_identifier = None

        if self._pages_widget.currentIndex() == EDITOR_PAGE:
            editor_identifier = self._editor_widget.get_scene_identifier()
            if (
                editor_identifier is not None
                and editor_identifier not in self._placeholder_items_by_id
            ):
                self._hint_notice = (
                    "The placeholder that was being edited is no longer in"
                    " the scene. It may have been removed outside of the"
                    " tool."
                )
                if self._editor_widget.has_unsaved_changes():
                    # Keep the form so unsaved values are not lost.
                    return
                self._show_hint_page()
                return
            self._hint_notice = None
            if (
                editor_identifier is not None
                and not self._editor_widget.has_unsaved_changes()
            ):
                # Rebuild the editor from the refreshed scene data, so
                #   changes made outside the tool are visible.
                self._show_editor_page(editor_identifier)

        if self._pages_widget.currentIndex() == HINT_PAGE:
            self._update_hint_message()

    def _update_build_state(self):
        """Enable building only when the host supports it and there is
        something to build."""
        builder_available = self._controller.is_builder_available()
        has_placeholders = bool(self._placeholder_items_by_id)
        supports_run = any(
            plugin_item.run_supported for plugin_item in self._plugin_items
        )
        enabled = has_placeholders and builder_available and supports_run
        reason = None
        if not builder_available:
            reason = "Template build is not available in this host."
        elif not has_placeholders:
            reason = (
                "No placeholders in the current scene. Add a placeholder"
                " first."
            )
        elif not supports_run:
            reason = (
                "No placeholder type in this host supports re-running"
                " placeholders."
            )
        self._context_bar.set_execute_build_enabled(enabled, reason)

    def _update_hint_message(self):
        if not self._controller.is_builder_available():
            self._hint_widget.set_unavailable(
                "Template build is not available",
                (
                    "Host \"{}\" does not implement workfile template"
                    " build.".format(self._controller.get_host_name())
                ),
            )
            return

        placeholders_error = self._controller.get_placeholders_error()
        if placeholders_error:
            self._hint_widget.set_unavailable(
                "Could not read placeholders",
                placeholders_error,
            )
            return

        if self._hint_notice:
            self._hint_widget.set_unavailable(
                "Placeholder no longer exists",
                self._hint_notice,
            )
            return

        if not self._plugin_items:
            self._hint_widget.set_unavailable(
                "No placeholder types available",
                (
                    "Host \"{}\" does not have any placeholder plugins"
                    " registered.".format(self._controller.get_host_name())
                ),
            )
            return

        self._hint_widget.set_guide(bool(self._placeholder_items_by_id))

    def _update_preview_pane(self, _index=None):
        """Show the preview pane only while editing a placeholder."""
        is_editor = self._pages_widget.currentIndex() == EDITOR_PAGE
        self._preview_widget.setVisible(is_editor)
        if not is_editor:
            return

        sizes = self._splitter.sizes()
        if len(sizes) != 3 or sizes[2] < 100:
            self._splitter.setSizes([400, 500, 350])

    def _sync_host_selection(self):
        """Follow placeholder selection made in the host scene."""
        if (
            self._busy
            or not self.isVisible()
            or self._view_stack.currentIndex() != SETTINGS_VIEW_PAGE
            or (
                self._pages_widget.currentIndex() == EDITOR_PAGE
                and self._editor_widget.is_create_mode()
            )
            or self._editor_widget.has_unsaved_changes()
        ):
            return

        identifiers = (
            self._controller.get_selected_placeholder_identifiers()
        )
        if identifiers is None:
            return

        selection = tuple(identifiers)
        if selection == self._last_host_selection:
            # Do not fight the user when they browse the tool's own list.
            return
        self._last_host_selection = selection

        matches = [
            identifier
            for identifier in identifiers
            if identifier in self._placeholder_items_by_id
        ]
        if not matches or self._current_identifier in matches:
            return

        identifier = min(
            matches,
            key=lambda item_id: self._placeholder_items_by_id[item_id].order,
        )
        self._select_silently(identifier)
        self._show_editor_page(identifier)

    def _show_hint_page(self):
        self._current_identifier = None
        self._set_pending_item(None)
        self._update_hint_message()
        self._pages_widget.setCurrentIndex(HINT_PAGE)

    def _get_plugin_item(
        self, plugin_identifier: Optional[str]
    ) -> Optional[PlaceholderPluginItem]:
        for plugin_item in self._plugin_items:
            if plugin_item.identifier == plugin_identifier:
                return plugin_item
        return None

    def _show_editor_page(self, scene_identifier):
        placeholder_item = self._placeholder_items_by_id.get(scene_identifier)
        if placeholder_item is None:
            self._show_hint_page()
            return

        plugin_item = self._get_plugin_item(placeholder_item.plugin_identifier)
        focus_widget = QtWidgets.QApplication.focusWidget()
        restore_focus = (
            focus_widget is not None
            and self._editor_widget.isAncestorOf(focus_widget)
        )
        self._hint_notice = None
        self._current_identifier = scene_identifier
        self._set_pending_item(None)
        self._editor_widget.set_edit_mode(
            placeholder_item,
            select_supported=(
                plugin_item is not None and plugin_item.select_supported
            ),
        )
        self._pages_widget.setCurrentIndex(EDITOR_PAGE)
        if restore_focus:
            self._editor_widget.focus_first_option()

    def _stop_preset_worker(self) -> None:
        self._preset_generation += 1
        if self._preset_worker is not None:
            try:
                self._preset_worker.signals.finished.disconnect(
                    self._on_presets_loaded
                )
            except (RuntimeError, TypeError):
                pass
            self._preset_worker = None
        self._create_page.set_presets_loading(False)

    def _sync_create_page_presets(self) -> None:
        """Merge context-discovered presets with host-supported defaults."""
        if not self._controller.is_builder_available():
            self._create_page.set_preset_items([])
            return

        def _preset_key(item):
            if not item.data:
                return (item.plugin_identifier, "blank", item.label)
            load_keys = (
                item.data.get("builder_type"),
                item.data.get("link_type"),
                item.data.get("product_base_type"),
                item.data.get("representation"),
            )
            if any(load_keys):
                return (item.plugin_identifier, "load", *load_keys)
            return (
                item.plugin_identifier,
                "custom",
                item.label,
                repr(sorted(item.data.items())),
            )

        combined = list(self._context_preset_items)
        seen = {_preset_key(item) for item in combined}
        for item in self._controller.get_default_preset_items():
            key = _preset_key(item)
            if key not in seen:
                seen.add(key)
                combined.append(item)
        self._create_page.set_preset_items(combined)

    def _update_presets(self) -> None:
        self._stop_preset_worker()
        self._context_preset_items = []
        if not self._controller.is_builder_available():
            self._create_page.set_presets_loading(False)
            self._create_page.set_preset_items([])
            return
        self._sync_create_page_presets()
        self._create_page.set_presets_loading(True)
        worker = create_preset_worker(
            self._controller, self._preset_generation
        )
        worker.signals.finished.connect(self._on_presets_loaded)
        self._preset_worker = worker
        self._preset_thread_pool.start(worker)

    def _on_presets_loaded(self, generation: int, preset_items) -> None:
        self._preset_worker = None
        if generation != self._preset_generation:
            return
        self._create_page.set_presets_loading(False)
        self._context_preset_items = list(preset_items)
        self._sync_create_page_presets()

    def _show_create_page(
        self,
        plugin_item: PlaceholderPluginItem,
        initial_data: Optional[dict] = None,
        preset_label: Optional[str] = None,
    ):
        self._hint_notice = None
        self._current_identifier = None
        self._set_pending_item(plugin_item)
        self._editor_widget.set_create_mode(
            plugin_item,
            initial_data=initial_data,
            preset_label=preset_label,
        )
        self._pages_widget.setCurrentIndex(EDITOR_PAGE)

    def _set_pending_item(
        self, plugin_item: Optional[PlaceholderPluginItem]
    ) -> None:
        """Show the placeholder that is being created in the list."""
        self._ignore_selection_change = True
        self._placeholders_widget.set_pending_item(plugin_item)
        self._ignore_selection_change = False

    def _select_silently(self, scene_identifier):
        self._ignore_selection_change = True
        self._placeholders_widget.select_identifier(scene_identifier)
        self._ignore_selection_change = False

    def _confirm_discard_changes(self):
        """Ask the user before losing changed options.

        Returns:
            bool: Changes can be discarded.

        """
        if self._pages_widget.currentIndex() != EDITOR_PAGE:
            return True
        if not self._editor_widget.has_unsaved_changes():
            return True

        if self._editor_widget.is_create_mode():
            title = "Discard new placeholder?"
            message = (
                "The new placeholder has options filled in but is not"
                " created yet.\nDo you want to discard it?"
            )
        else:
            title = "Discard changes?"
            message = (
                "Placeholder options were changed and are not saved."
                "\nDo you want to discard the changes?"
            )

        answer = QtWidgets.QMessageBox.question(
            self,
            title,
            message,
            QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel,
            QtWidgets.QMessageBox.Cancel,
        )
        return answer == QtWidgets.QMessageBox.Discard

    def _show_action_error(self, result: ActionResult) -> bool:
        """Show a message box when an action failed.

        Args:
            result (ActionResult): Result of the action.

        Returns:
            bool: Action failed.

        """
        if result.success:
            return False

        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle("Workfile Template Builder")
        dialog.setIcon(QtWidgets.QMessageBox.Warning)
        dialog.setText(result.error_title or "Action failed")
        if result.error_detail:
            dialog.setDetailedText(result.error_detail)
        dialog.exec_()
        return True

    def _show_unexpected_error(self, title: str) -> None:
        """Show an error that happened outside an action result."""
        self._show_action_error(ActionResult(
            success=False,
            error_title=title,
            error_detail=traceback.format_exc(),
        ))

    def _refresh_guarded(self) -> None:
        try:
            self.refresh()
        except Exception:
            self._show_unexpected_error("Failed to refresh the placeholders")

    def _set_busy(self, busy: bool, message: Optional[str] = None) -> None:
        """Disable actions while a host operation is running."""
        self._busy = busy
        self._context_bar.setEnabled(not busy)
        self._create_page.setEnabled(not busy)
        self._placeholders_widget.setEnabled(not busy)
        self._template_build_page.setEnabled(not busy)
        if busy:
            self._busy_previous_status = (
                self._build_status_btn.text(),
                self._build_status_btn.isVisible(),
            )
            self._editor_widget.stop_dynamic_timer()
            self._build_status_btn.setText(message or "Working...")
            self._build_status_btn.setVisible(True)
            self._build_progress_bar.setVisible(True)
        else:
            self._build_progress_bar.setVisible(False)
            text, visible = self._busy_previous_status
            self._build_status_btn.setText(text)
            self._build_status_btn.setVisible(visible)
            self._update_build_state()
        self._update_status_bar_visibility()

    def _update_status_bar_visibility(self) -> None:
        visible = (
            not self._build_status_btn.isHidden()
            or not self._build_progress_bar.isHidden()
        )
        self._status_bar.setVisible(visible)

    def _set_status_text(self, text: str) -> None:
        self._status_clear_timer.stop()
        self._status_has_report = False
        self._build_status_btn.setText(text)
        self._build_status_btn.set_icon("check_circle" if text else "")
        self._build_status_btn.setToolTip("")
        self._build_status_btn.setVisible(bool(text))
        self._update_status_bar_visibility()
        if text:
            self._status_clear_timer.start()

    def _on_build_progress(self, count: int, event_data: dict) -> None:
        """Show progress between populated placeholders."""
        self._build_status_btn.setText(
            "Executing to populate... {} placeholder(s)".format(count)
        )
        # Let the status paint while the host operation keeps running.
        QtWidgets.QApplication.processEvents(
            QtCore.QEventLoop.ExcludeUserInputEvents
        )

    def _on_save_shortcut(self) -> None:
        if self._busy:
            return
        if (
            self._view_stack.currentIndex() == SETTINGS_VIEW_PAGE
            and self._pages_widget.currentIndex() == EDITOR_PAGE
        ):
            self._editor_widget.save()

    def _on_escape(self) -> None:
        if self._busy:
            return
        if (
            self._view_stack.currentIndex() != SETTINGS_VIEW_PAGE
            or self._pages_widget.currentIndex() != EDITOR_PAGE
        ):
            self.close()
            return

        if self._editor_widget.is_create_mode():
            self._on_create_cancelled()
        elif self._editor_widget.has_unsaved_changes():
            self._editor_widget.revert_to_original()
        else:
            self.close()
