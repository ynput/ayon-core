from __future__ import annotations

import sys
from typing import Any, Optional

from qtpy import QtCore

from ayon_core.ui.components.table_model import (
    PaginatedTableModel,
    TableColumn,
)

from .rows import sort_rows


class InventoryModel(PaginatedTableModel):
    """Table model of the containers in the scene.

    The rows are local, so they are loaded synchronously in one page,
    and the containers of every group are loaded right away so filters
    can match them while the groups are collapsed.
    """

    rows_reset = QtCore.Signal()

    def __init__(
        self,
        columns: list[TableColumn],
        parent: Optional[QtCore.QObject] = None,
    ) -> None:
        self._rows_by_parent_id: dict[Optional[str], list[dict]] = {}
        super().__init__(
            fetch_page=self._fetch_page_rows,
            columns=columns,
            page_size=sys.maxsize,
            no_async=True,
            parent=parent,
        )

    def set_rows(
        self, rows_by_parent_id: dict[Optional[str], list[dict[str, Any]]]
    ) -> None:
        """Set rows by parent row id, None is the root."""
        self._rows_by_parent_id = rows_by_parent_id
        self.reset_data()

    def reset_data(self) -> None:
        super().reset_data()
        for row in range(self.rowCount()):
            index = self.index(row, 0)
            if self.canFetchMore(index):
                self.fetch_more(index)
        self.rows_reset.emit()

    def get_container_rows(self) -> list[dict[str, Any]]:
        return [
            row
            for row in self.get_loaded_rows()
            if row.get("_is_container")
        ]

    def _fetch_page_rows(
        self,
        page: int,
        page_size: int,
        sort_key: Optional[str],
        descending: bool,
        parent_id: Optional[str],
    ) -> list[dict[str, Any]]:
        return sort_rows(
            self._rows_by_parent_id.get(parent_id, []),
            sort_key,
            descending,
        )
