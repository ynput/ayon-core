"""Top-level reviews widget combining the slicer panel and version table."""

from __future__ import annotations

from typing import Any

from ayon_core.ui.components.container import AYContainer
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.lib import Logger
from ayon_core.tools.browser.abstract import DefaultActionTrigger
from ayon_core.tools.browser.ui.actions_utils import (
    show_actions_menu,
    sort_indexes_by_view_order,
)
from ayon_core.tools.browser.ui.browser_controller import (
    BrowserWidgetController,
)
from ayon_core.tools.browser.control import BrowserController

from ._browser_slicer import BrowserSlicer
from ._browser_table import BrowserTable
from .browser_inspector import ReviewInspector
from .product_group_dialog import ProductGroupDialog

log = Logger.get_logger(__name__)


class BrowserWidget(AYContainer):
    """Top-level widget combining the slicer panel and version table."""

    default_view_message = QtCore.Signal(str, bool)

    # Max selected versions for which context menu data are prefetched
    prefetch_selection_limit = 50
    # Versions of selected group headers above which actions are only
    # shown after confirmation
    group_versions_confirm_limit = 500

    def __init__(
        self,
        browser_controller: BrowserController,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            *args,
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Default,
            layout_margin=0,
            layout_spacing=4,
            **kwargs,
        )
        self._controller = BrowserWidgetController(
            browser_controller,
            parent=self,
        )
        self._slicer = BrowserSlicer(
            self._controller,
            browser_controller,
            self,
        )
        self._table = BrowserTable(self._controller, self)
        self._table.table.setContextMenuPolicy(
            QtCore.Qt.ContextMenuPolicy.CustomContextMenu
        )
        self._table.table.customContextMenuRequested.connect(
            self._on_context_menu
        )
        self._table.card_view.setContextMenuPolicy(
            QtCore.Qt.ContextMenuPolicy.CustomContextMenu
        )
        self._table.card_view.customContextMenuRequested.connect(
            self._on_context_menu
        )
        self._prefetch_context_id = f"browser_prefetch_{id(self)}"
        for view in (self._table.table, self._table.card_view):
            view.selection_changed.connect(self._on_view_selection_changed)
            view.doubleClicked.connect(self._on_double_click)
            view.installEventFilter(self)
        self._inspector = ReviewInspector(self._controller)
        self._table.display_type_changed.connect(self._inspector.set_view)
        self._table.default_view_message.connect(
            self.default_view_message
        )
        self._inspector.set_view(self._table.active_view)
        self._build()

        # Grouping products on pressing Ctrl + G
        self._group_dialog = ProductGroupDialog(self._controller, self)
        self._controller.products_group_changed.connect(
            self._on_product_group_changed
        )
        self._group_dialog.group_change_failed.connect(
            self._on_product_group_change_failed
        )
        group_shortcut = QtWidgets.QShortcut(
            QtGui.QKeySequence("Ctrl+G"), self
        )
        group_shortcut.setContext(
            QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        group_shortcut.setAutoRepeat(False)
        group_shortcut.activated.connect(self._show_group_dialog)
        self._group_shortcut = group_shortcut

        self._controller.project_changed.connect(self._on_project_changed)
        self._controller.selection_changed.connect(self._on_folder_selected)
        self._controller.category_changed.connect(
            self._table.on_category_changed
        )
        self._controller.project_info_changed.connect(
            self._table.on_project_info_changed
        )
        self._slicer.task_names_changed.connect(
            self._on_task_names_changed
        )
        self._table.filter_criteria_changed.connect(
            self._on_filter_criteria_changed
        )
        self._table.refresh_requested.connect(self._slicer.refresh)

    def _build(self) -> None:
        main_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        main_splitter.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TranslucentBackground
        )
        main_splitter.addWidget(self._slicer)
        main_splitter.addWidget(self._table)
        main_splitter.addWidget(self._inspector)
        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 6)
        main_splitter.setStretchFactor(2, 2)
        self.add_widget(main_splitter)

    def refresh_loaded_state(self) -> None:
        """Refresh rows that depend on the host's loaded containers.

        A Load action never changes which rows the server would return,
        only how already-loaded ones should display (and, if an In
        Scene filter is active, which of them stay visible) - so this
        re-enriches and repaints in place rather than resetting the
        table.
        """
        self._table.refresh_column_provider_data()

    def _on_project_changed(self, project_name: str) -> None:
        """Clear selection state and refresh table on project change.

        Args:
            project_name: Newly selected project name.
        """
        self._table.set_auto_expand(False)
        self._table.clear_expansion_state()
        self._table.reset_data()
        self._slicer.set_task_names([])
        # Discover action plugins before the first context menu, deferred
        #   to not block the project change. Plugins may use host APIs so
        #   it must run in the main thread.
        QtCore.QTimer.singleShot(0, self._warm_up_action_items)

    def _on_task_names_changed(self, names: list[str]) -> None:
        """Apply task-list selection to the table's Task criterion."""
        self._table.set_task_filter_names(names)

    def select_current_context(self) -> None:
        """Navigate the Browser slicer to the host's current context."""
        self._slicer.select_current_context()

    def select_current_context_if_empty(self) -> None:
        """Use the host context when Browser has no existing selection."""
        if self._controller.current_project or self._controller.has_selection:
            return
        self.select_current_context()

    def _on_filter_criteria_changed(self, criteria: list[Any]) -> None:
        """Reflect the filter bar's Task criterion in the task list."""
        names = []
        for criterion in criteria:
            if criterion.key == "task":
                names = criterion.values
                break
        self._slicer.set_task_names(names)

    def _on_folder_selected(self, ids: list[str]) -> None:
        """Refresh the version table when folders are selected or cleared.

        In tree mode, selecting one or more folders makes those folders
        the root rows of the table and enables auto-expansion so that
        the full sub-tree is shown immediately.

        Args:
            ids: IDs of the selected folders, or empty when deselected.
            names: Names of the selected folders (parallel to *ids*).
        """
        # Group headers stay collapsed so versions are fetched on demand,
        # matching the frontend's grouped-table behavior.
        auto_expand = (
            bool(ids)
            and self._controller.tree_mode
            and self._controller.group_by_key == "none"
        )
        self._table.set_auto_expand(auto_expand)
        self._table.reset_data()

    @staticmethod
    def _get_row_version_id(row_dict: dict[str, Any]) -> str | None:
        """Return the version id actions of a row apply to.

        Product group headers resolve to their featured version, other
        group headers and folders have none.
        """
        if row_dict.get("entityType", "") == "Folder":
            return None
        version_id = (
            row_dict.get("_action_version_id")
            or row_dict.get("_version_id")
            or row_dict.get("id", "")
        )
        if version_id and not version_id.startswith("grp:"):
            return version_id
        return None

    def _get_selected_rows(self) -> list[dict[str, Any]]:
        """Return row data of the rows selected in the active view.

        The rows are in the order the view lists them.
        """
        selection_model = self._table.active_view.selectionModel()
        # The card view selects only the first column of a row, so
        #   'selectedRows()' would return nothing there
        indexes = [
            proxy_idx
            for proxy_idx in selection_model.selectedIndexes()
            if proxy_idx.column() == 0
        ]
        rows: list[dict[str, Any]] = []
        for proxy_idx in sort_indexes_by_view_order(indexes):
            row_dict = proxy_idx.data(QtCore.Qt.ItemDataRole.UserRole)
            if row_dict:
                rows.append(row_dict)
        return rows

    def _get_selected_version_ids(self) -> set[str]:
        """Return version IDs of the rows selected in the active view.

        Group headers other than Product are skipped, their versions are
        resolved only when a context menu is requested.
        """
        version_ids: set[str] = set()
        for row_dict in self._get_selected_rows():
            version_id = self._get_row_version_id(row_dict)
            if version_id:
                version_ids.add(version_id)
        return version_ids

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        """Run the default action when space bar is pressed in a view.

        The view always takes the space bar, also when no action runs,
        so it does not trigger a host hotkey or change the selection.
        """
        event_type = event.type()
        if (
            obj is self._table.active_view
            and event_type in (
                QtCore.QEvent.Type.ShortcutOverride,
                QtCore.QEvent.Type.KeyPress,
            )
            and event.key() == QtCore.Qt.Key.Key_Space
            and event.modifiers() == QtCore.Qt.KeyboardModifier.NoModifier
        ):
            if event_type == QtCore.QEvent.Type.ShortcutOverride:
                # Space bar is a hotkey in most hosts (e.g. Maya, Nuke),
                #   claim it so the key press is delivered to the view
                event.accept()
            # Skip key repeats to not run the action more than once
            elif not event.isAutoRepeat():
                self._trigger_default_action(
                    self._get_focused_version_id(), "spacebar"
                )
            return True
        return super().eventFilter(obj, event)

    @staticmethod
    def _get_index_row(index: QtCore.QModelIndex) -> dict[str, Any]:
        """Return row data of the row at a view index."""
        if not index.isValid():
            return {}
        index = index.sibling(index.row(), 0)
        return index.data(QtCore.Qt.ItemDataRole.UserRole) or {}

    def _get_focused_version_id(self) -> str | None:
        """Return version ID of the row keyboard actions should apply to.

        That is the only selected row, keyboard actions do nothing when
        more rows or none are selected. Group headers that stand for
        versions of more products, e.g. a Product header of same-named
        products in multiple folders, have no single version to act on.
        """
        rows = self._get_selected_rows()
        if len(rows) != 1 or self._is_versions_group_row(rows[0]):
            return None
        return self._get_row_version_id(rows[0])

    def _on_double_click(self, index: QtCore.QModelIndex) -> None:
        row_dict = self._get_index_row(index)
        # Double click on a group header expands or collapses it
        if (row_dict.get("id") or "").startswith("grp:"):
            return
        self._trigger_default_action(
            self._get_row_version_id(row_dict), "double_click"
        )

    def _trigger_default_action(
        self,
        version_id: str | None,
        trigger: DefaultActionTrigger,
    ) -> bool:
        """Run the action set in settings for a double click or space bar.

        Args:
            version_id: Version the user interacted with, if any.
            trigger: What the user did.

        Returns:
            True if an action is set for the trigger and the version.
        """
        project_name = self._controller.current_project
        if not project_name or not version_id:
            log.debug(
                "Default action (%s): no version row to run it on.", trigger
            )
            return False

        try:
            return self._controller.trigger_default_action(
                project_name, version_id, trigger
            )
        except Exception:
            log.warning("Failed to trigger default action", exc_info=True)
            return False

    @staticmethod
    def _is_versions_group_row(row_dict: dict[str, Any]) -> bool:
        """Return whether actions of the row apply to all its versions.

        That is every group header except a Product header of a single
        product, which stands for its featured version only (those carry
        ``_product_id``). A Product header merging same-named products of
        multiple folders applies to all their versions.
        """
        row_id = row_dict.get("id") or ""
        return (
            row_id.startswith("grp:")
            and not row_dict.get("_product_id")
        )

    def _confirm_group_versions(self, count: int) -> bool:
        """Ask whether to show actions for many versions of groups."""
        result = QtWidgets.QMessageBox.question(
            self,
            "Many versions selected",
            (
                f"The selected groups contain {count} versions.\n"
                "Show the actions for all of them?"
            ),
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Cancel,
        )
        return result == QtWidgets.QMessageBox.StandardButton.Yes

    def _get_group_version_ids(
        self, group_rows: list[dict[str, Any]]
    ) -> list[str] | None:
        """Return the version ids listed under group headers.

        Groups with all their versions loaded in the table use those,
        others query only the version ids from the server. Groups with
        more than :attr:`group_versions_confirm_limit` versions in total
        ask for confirmation first.

        Args:
            group_rows: Row data of the group headers.

        Returns:
            Version ids of the groups, or ``None`` when cancelled or the
            query failed.
        """
        # Ordered set
        version_ids: dict[str, None] = {}
        query_group_ids: list[str] = []
        unknown_count = False
        query_count = 0
        for row_dict in group_rows:
            group_id = row_dict["id"]
            child_rows = self._table.get_all_child_rows(group_id)
            if child_rows is not None:
                for child_row in child_rows:
                    version_id = self._get_row_version_id(child_row)
                    if version_id:
                        version_ids[version_id] = None
                continue
            child_count = row_dict.get("child_count")
            if child_count is None:
                unknown_count = True
            elif child_count == 0:
                continue
            else:
                query_count += child_count
            query_group_ids.append(group_id)

        limit = self.group_versions_confirm_limit
        confirmed = False
        expected_count = len(version_ids) + query_count
        if expected_count > limit:
            if not self._confirm_group_versions(expected_count):
                return None
            confirmed = True

        if query_group_ids:
            QtWidgets.QApplication.setOverrideCursor(
                QtCore.Qt.CursorShape.WaitCursor
            )
            try:
                for group_id in query_group_ids:
                    version_ids.update(dict.fromkeys(
                        self._controller.get_group_version_ids(group_id)
                    ))
            except Exception:
                log.warning(
                    "Failed to query versions of groups", exc_info=True
                )
                self.default_view_message.emit(
                    "Failed to query versions of the groups", False
                )
                return None
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()

        if (
            unknown_count
            and not confirmed
            and len(version_ids) > limit
            and not self._confirm_group_versions(len(version_ids))
        ):
            return None
        return list(version_ids)

    def _get_selected_product_ids(self) -> set[str]:
        """Return product IDs of the rows selected in the active view.

        Covers version rows and the group headers of the Product
        group-by, other group headers and folders have no product.
        """
        selection_model = self._table.active_view.selectionModel()
        product_ids: set[str] = set()
        for proxy_idx in selection_model.selectedIndexes():
            if proxy_idx.column() != 0:
                continue
            row_dict = proxy_idx.data(QtCore.Qt.ItemDataRole.UserRole) or {}
            group_product_ids = row_dict.get("_product_ids")
            if group_product_ids:
                product_ids.update(group_product_ids)
                continue
            product_id = row_dict.get("productId")
            if product_id:
                product_ids.add(product_id)
        return product_ids

    def _show_group_dialog(self) -> None:
        """Ask for a product group to set on the selected products."""
        project_name = self._controller.current_project
        product_ids = self._get_selected_product_ids()
        if not project_name or not product_ids:
            return

        try:
            if not self._controller.can_change_products_group(project_name):
                self.default_view_message.emit(
                    "You don't have permissions to set"
                    " the product group attribute",
                    False,
                )
                return
            self._group_dialog.set_product_ids(project_name, product_ids)
        except Exception:
            log.warning("Failed to query product groups", exc_info=True)
            self.default_view_message.emit(
                "Failed to query product groups", False
            )
            return
        self._group_dialog.show()

    def _on_product_group_changed(self) -> None:
        self._table.reset_data()

    def _on_product_group_change_failed(self, message: str) -> None:
        log.warning(message)
        self.default_view_message.emit(message, False)

    def _on_view_selection_changed(self, *args: Any) -> None:
        """Prefetch context menu data for the new selection.

        A right-click selects the row on mouse press but the context menu
        is requested on release, so the data is usually ready in time.
        """
        project_name = self._controller.current_project
        version_ids = self._get_selected_version_ids()
        task_queue = get_task_queue()
        # Only the latest selection is relevant
        task_queue.clear_context_tasks(self._prefetch_context_id)
        # Don't query large selections that may never get a context menu
        if (
            not project_name
            or not version_ids
            or len(version_ids) > self.prefetch_selection_limit
        ):
            return

        controller = self._controller
        task_queue.enqueue(
            AsyncTask(
                name="browser_prefetch_action_contexts",
                function=lambda: (
                    controller.prefetch_version_action_contexts(
                        project_name, version_ids
                    )
                ),
                callback=lambda _result: None,
                priority=1,
                context_id=self._prefetch_context_id,
            )
        )

    def _warm_up_action_items(self) -> None:
        project_name = self._controller.current_project
        if project_name:
            self._controller.warm_up_action_items(project_name)

    def _on_context_menu(self, pos: QtCore.QPoint) -> None:
        """Show a contextual actions menu for the selected rows.

        Collects version IDs from the current table selection, queries
        the loader controller for applicable action items and presents
        them via :func:`show_actions_menu`.

        Args:
            pos: Cursor position in viewport coordinates.
        """
        project_name = self._controller.current_project
        global_point = self._table.active_view.viewport().mapToGlobal(pos)

        # Ordered set, actions run in the order the view lists the rows
        version_ids: dict[str, None] = {}
        group_rows: list[dict[str, Any]] = []
        for row_dict in self._get_selected_rows():
            if self._is_versions_group_row(row_dict):
                group_rows.append(row_dict)
                continue
            version_id = self._get_row_version_id(row_dict)
            if version_id:
                version_ids[version_id] = None

        if project_name and group_rows:
            group_version_ids = self._get_group_version_ids(group_rows)
            if group_version_ids is None:
                return
            version_ids.update(dict.fromkeys(group_version_ids))

        if not version_ids or not project_name:
            log.debug("No version ids or project name")
            return

        action_items = self._controller.get_action_items(
            project_name,
            list(version_ids),
            "version",
            loaders_grouping=self._controller.loaders_grouping,
        )

        if not action_items:
            log.warning("No action items available")
            return

        result = show_actions_menu(
            action_items,
            global_point,
            len(version_ids) == 1,
            self,
        )
        action_item, options, alternative_identifier = result
        if action_item is None or options is None:
            return

        self._controller.trigger_action_item(
            identifier=action_item.identifier,
            project_name=project_name,
            selected_ids=list(version_ids),
            selected_entity_type="version",
            data=action_item.data,
            options=options,
            form_values={},
            alternative_identifier=alternative_identifier,
        )
