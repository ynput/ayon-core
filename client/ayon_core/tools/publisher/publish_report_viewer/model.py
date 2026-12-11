from __future__ import annotations

import collections
from qtpy import QtCore, QtGui

import pyblish.api

from ayon_core.pipeline.publish.report import (
    PublishReport,
    PublishInstanceInfo,
    PublishPluginReportInfo,
    CONTEXT_ID,
)
from ayon_core.tools.utils.lib import html_escape
from .constants import (
    ITEM_ID_ROLE,
    ITEM_IS_GROUP_ROLE,
    ITEM_LABEL_ROLE,
    ITEM_ERRORED_ROLE,
    PLUGIN_SKIPPED_ROLE,
    PLUGIN_PASSED_ROLE,
    PLUGIN_WARNED_ROLE,
    ITEM_KEY_ROLE,
    INSTANCE_REMOVED_ROLE,
)


def _set_item_data(item: QtGui.QStandardItem, role: int, value) -> None:
    """Set item data only when changed, to not repaint views for nothing."""
    if item.data(role) != value:
        item.setData(value, role)


class InstancesModel(QtGui.QStandardItemModel):
    """Instances of report grouped by product type.

    Items are updated in place when a report with the same instances is set,
        e.g. during publishing, so views keep their selection and state.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._items_by_id = {}
        self._instance_items_by_id = {}
        self._structure = None

    def get_items_by_id(self):
        return self._items_by_id

    def set_report(
        self,
        report: PublishReport | None,
        errored_instance_ids: set[str],
    ) -> bool:
        """Set report to show.

        Returns:
            bool: Items were recreated, views lost selection of items.

        """
        instance_items_by_family: dict[
            str | None, list[PublishInstanceInfo]
        ] = collections.defaultdict(list)
        structure = None
        if report is not None:
            for instance in report.instances_by_id.values():
                instance_items_by_family[instance.family].append(instance)

            families = set(instance_items_by_family)
            families.discard(None)
            structure = tuple(
                (family, tuple(
                    instance.id
                    for instance in instance_items_by_family[family]
                ))
                for family in sorted(families)
            )

        if structure is not None and structure == self._structure:
            self._update_items(
                report, instance_items_by_family, errored_instance_ids
            )
            return False

        self._structure = structure
        root_item = self.invisibleRootItem()
        if root_item.rowCount() > 0:
            root_item.removeRows(0, root_item.rowCount())
        self._items_by_id.clear()
        self._instance_items_by_id.clear()
        if report is None:
            return True

        context_item = QtGui.QStandardItem()
        context_item.setData(CONTEXT_ID, ITEM_ID_ROLE)
        context_item.setData(CONTEXT_ID, ITEM_KEY_ROLE)
        context_item.setData(False, ITEM_IS_GROUP_ROLE)
        context_item.setData(False, INSTANCE_REMOVED_ROLE)
        self._instance_items_by_id[CONTEXT_ID] = context_item

        family_items = [context_item]
        for family, instance_ids in structure:
            items = []
            for instance_id in instance_ids:
                instance = report.instances_by_id[instance_id]
                item = QtGui.QStandardItem()
                item.setData(instance_id, ITEM_ID_ROLE)
                item.setData(
                    instance.create_instance_id or instance_id,
                    ITEM_KEY_ROLE,
                )
                item.setData(False, ITEM_IS_GROUP_ROLE)
                items.append(item)
                self._items_by_id[instance_id] = item
                self._instance_items_by_id[instance_id] = item

            family_item = QtGui.QStandardItem(family)
            family_item.setData(family, ITEM_LABEL_ROLE)
            family_item.setFlags(QtCore.Qt.ItemIsEnabled)
            family_id = f"family:{family}"
            family_item.setData(family_id, ITEM_ID_ROLE)
            family_item.setData(True, ITEM_IS_GROUP_ROLE)
            family_item.appendRows(items)
            family_items.append(family_item)
            self._items_by_id[family_id] = family_item

        self._update_items(
            report, instance_items_by_family, errored_instance_ids
        )
        # 'appendRows' in Qt 5 doesn't set the model to children of the
        #   items, changes of their data would not be emitted
        for family_item in family_items:
            root_item.appendRow(family_item)
        return True

    def _update_items(
        self,
        report: PublishReport,
        instance_items_by_family: dict[
            str | None, list[PublishInstanceInfo]
        ],
        errored_instance_ids: set[str],
    ) -> None:
        context_item = self._instance_items_by_id[CONTEXT_ID]
        context_label = html_escape(report.context.label)
        _set_item_data(context_item, QtCore.Qt.DisplayRole, context_label)
        _set_item_data(
            context_item, QtCore.Qt.ToolTipRole, report.context.label
        )
        _set_item_data(context_item, ITEM_LABEL_ROLE, context_label)
        _set_item_data(
            context_item,
            ITEM_ERRORED_ROLE,
            CONTEXT_ID in errored_instance_ids,
        )

        for family, instances in instance_items_by_family.items():
            if family is None:
                continue
            all_removed = True
            for instance in instances:
                item = self._instance_items_by_id[instance.id]
                label = instance.label
                if label is None:
                    # Do not cause UI crash if label is 'None'
                    label = "No label"
                _set_item_data(item, QtCore.Qt.DisplayRole, label)
                _set_item_data(item, QtCore.Qt.ToolTipRole, label)
                _set_item_data(item, ITEM_LABEL_ROLE, html_escape(label))
                _set_item_data(
                    item,
                    ITEM_ERRORED_ROLE,
                    instance.id in errored_instance_ids,
                )
                _set_item_data(
                    item, INSTANCE_REMOVED_ROLE, not instance.exists
                )
                if instance.exists:
                    all_removed = False

            family_item = self._items_by_id[f"family:{family}"]
            _set_item_data(family_item, INSTANCE_REMOVED_ROLE, all_removed)


class InstanceProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._ignore_removed: bool = True

    @property
    def ignore_removed(self) -> bool:
        return self._ignore_removed

    def set_ignore_removed(self, value: bool) -> None:
        if value == self._ignore_removed:
            return
        self._ignore_removed = value

        if self.sourceModel():
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        source_index = self.sourceModel().index(row, 0, parent)
        if self._ignore_removed and source_index.data(INSTANCE_REMOVED_ROLE):
            return False
        return True


class PluginsModel(QtGui.QStandardItemModel):
    order_label_mapping = (
        (pyblish.api.CollectorOrder + 0.5, "Collect"),
        (pyblish.api.ValidatorOrder + 0.5, "Validate"),
        (pyblish.api.ExtractorOrder + 0.5, "Extract"),
        (pyblish.api.IntegratorOrder + 0.5, "Integrate"),
        (None, "Other")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._items_by_id = {}
        self._plugin_items_by_id = {}
        self._structure = None

    def get_items_by_id(self):
        return self._items_by_id

    def set_report(
        self,
        report_item: PublishReport | None,
        errored_plugin_ids: set[str],
        warned_plugin_ids: set[str],
    ) -> bool:
        """Set report to show.

        Items are updated in place when the report has the same plugins,
            e.g. during publishing, so views keep their selection and state.

        Returns:
            bool: Items were recreated, views lost selection of items.

        """
        structure = None
        if report_item is not None:
            structure = tuple(
                plugin_info.id for plugin_info in report_item.plugins_info
            )
        if structure is not None and structure == self._structure:
            for plugin_info in report_item.plugins_info:
                self._update_plugin_item(
                    self._plugin_items_by_id[plugin_info.id],
                    plugin_info,
                    errored_plugin_ids,
                    warned_plugin_ids,
                )
            return False

        self._structure = structure
        root_item = self.invisibleRootItem()
        if root_item.rowCount() > 0:
            root_item.removeRows(0, root_item.rowCount())
        self._items_by_id.clear()
        self._plugin_items_by_id.clear()
        if report_item is None:
            return True

        labels_iter = iter(self.order_label_mapping)
        cur_order, cur_label = next(labels_iter)
        cur_plugin_items: list[PublishPluginReportInfo] = []

        plugin_items_by_group_labels: list[
            tuple[str, list[PublishPluginReportInfo]]
        ] = []
        plugin_items_by_group_labels.append((cur_label, cur_plugin_items))
        for plugin_info in report_item.plugins_info:
            if cur_order is not None and plugin_info.order >= cur_order:
                cur_order, cur_label = next(labels_iter)
                cur_plugin_items = []
                plugin_items_by_group_labels.append(
                    (cur_label, cur_plugin_items)
                )

            cur_plugin_items.append(plugin_info)

        group_items = []
        for group_label, plugin_items in plugin_items_by_group_labels:
            group_id = f"group:{group_label}"
            group_item = QtGui.QStandardItem(group_label)
            group_item.setData(group_label, ITEM_LABEL_ROLE)
            group_item.setData(group_id, ITEM_ID_ROLE)
            group_item.setData(True, ITEM_IS_GROUP_ROLE)
            group_item.setFlags(QtCore.Qt.ItemIsEnabled)
            group_items.append(group_item)

            self._items_by_id[group_id] = group_item

            if not plugin_items:
                continue

            items = []
            for plugin_item in plugin_items:
                item = QtGui.QStandardItem()
                item.setData(False, ITEM_IS_GROUP_ROLE)
                item.setData(plugin_item.id, ITEM_ID_ROLE)
                item.setData(plugin_item.name, ITEM_KEY_ROLE)
                self._update_plugin_item(
                    item, plugin_item, errored_plugin_ids, warned_plugin_ids
                )
                items.append(item)
                self._items_by_id[plugin_item.id] = item
                self._plugin_items_by_id[plugin_item.id] = item
            group_item.appendRows(items)

        # 'appendRows' in Qt 5 doesn't set the model to children of the
        #   items, changes of their data would not be emitted
        for group_item in group_items:
            root_item.appendRow(group_item)
        return True

    @staticmethod
    def _update_plugin_item(
        item: QtGui.QStandardItem,
        plugin_info: PublishPluginReportInfo,
        errored_plugin_ids: set[str],
        warned_plugin_ids: set[str],
    ) -> None:
        label = plugin_info.label or plugin_info.name
        _set_item_data(item, QtCore.Qt.DisplayRole, label)
        _set_item_data(item, QtCore.Qt.ToolTipRole, label)
        _set_item_data(item, ITEM_LABEL_ROLE, plugin_info.label)
        _set_item_data(item, PLUGIN_SKIPPED_ROLE, plugin_info.skipped)
        _set_item_data(item, PLUGIN_PASSED_ROLE, plugin_info.passed)
        _set_item_data(
            item, ITEM_ERRORED_ROLE, plugin_info.id in errored_plugin_ids
        )
        _set_item_data(
            item, PLUGIN_WARNED_ROLE, plugin_info.id in warned_plugin_ids
        )


class PluginProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._ignore_skipped: bool = True

    @property
    def ignore_skipped(self) -> bool:
        return self._ignore_skipped

    def set_ignore_skipped(self, value: bool) -> None:
        if value == self._ignore_skipped:
            return
        self._ignore_skipped = value

        if self.sourceModel():
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()
        source_index = model.index(row, 0, parent)
        if source_index.data(ITEM_IS_GROUP_ROLE):
            return model.rowCount(source_index) > 0

        if self._ignore_skipped and source_index.data(PLUGIN_SKIPPED_ROLE):
            return False
        return True
