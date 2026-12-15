from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from qtpy.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from qtpy.QtGui import (
    QCloseEvent,
    QContextMenuEvent,
    QFontMetricsF,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from qtpy.QtWidgets import (
    QFrame,
    QStyle,
    QStyleOptionButton,
    QShortcut,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from ..color_utils import get_pill_colors
from ..style_types import get_ayon_style
from .buttons import AYButton
from .check_box import AYCheckBox
from .container import AYClickableRow, AYContainer
from .dropdown import AYDropdownPopup
from .frame import AYFrame, HoverReveal, RowHoverTracker
from .label import AYLabel
from .layouts import AYHBoxLayout, AYVBoxLayout
from .line_edit import AYLineEdit
from .tag import AYValuePill, paint_value_pill, value_pill_width
from .table_model import (
    FLAG_VALUE,
    FilterEntry,
    PaginatedTableModel,
    TableColumn,
    ValueOption,
)

ENTITY_ICONS = {
    "Folder": "folder",
    "Product": "inventory_2",
    "Task": "check_circle",
    "Version": "layers",
    "Representation": "view_in_ar",
}

#: Order the entity scopes are offered in on the dropdown's first page,
#: from the entity the table's rows actually are outwards to their
#: context. Scopes not listed here (attribute groups, anything an addon
#: contributes) follow, in the order they were declared.
ENTITY_ORDER = ("Version", "Product", "Task", "Folder", "Representation")

#: Criterion value matching rows where the filtered field is empty.
NO_VALUE = "noValue"
#: Criterion value matching rows where the filtered field is not empty.
HAS_VALUE = "hasValue"
EMPTY_VALUE_OPTIONS = (NO_VALUE, HAS_VALUE)

#: Values of a filter found in the data, called with the key of the filter.
ValuesGetter = Callable[[str], Iterable["str | ValueOption"]]


def is_empty_filter_value(value: Any) -> bool:
    """Return whether a row value counts as empty for a filter."""
    return (
        value is None
        or value == ""
        or (isinstance(value, (list, tuple, set)) and not value)
    )


def split_filter_text(text: str) -> list[str]:
    """Split text typed into a filter into the parts it searches for.

    Parts are separated by commas, so ``main, lighting`` searches for
    ``main`` or ``lighting``. Whitespace around each part is dropped, as
    are empty parts.

    Args:
        text: Text typed into the filter.

    Returns:
        Parts to search for; any of them may match.
    """
    return [part.strip() for part in text.split(",") if part.strip()]


def filter_values_match(
    cell_value: Any,
    values: Iterable[str],
    use_substring: bool = False,
    is_empty: Callable[[], bool] | None = None,
) -> bool:
    """Return whether a row value matches any of a criterion's values.

    The exclude flag of the criterion is left to the caller.

    Args:
        cell_value: Row value compared to the values.
        values: Values of the criterion, combined with OR logic.
        use_substring: Match the values as case-insensitive substrings
            instead of whole values. Each value is typed text and may
            hold several comma-separated parts, see
            :func:`split_filter_text`.
        is_empty: Returns whether the row value counts as empty, for the
            "No value" and "Has value" options. Checks *cell_value* by
            default.

    Returns:
        ``True`` when any of the values matches.
    """
    cell_str = "" if cell_value is None else str(cell_value).lower()
    for value in values:
        if value in EMPTY_VALUE_OPTIONS:
            if is_empty is None:
                empty = is_empty_filter_value(cell_value)
            else:
                empty = is_empty()
            if empty == (value == NO_VALUE):
                return True
            continue
        value_lower = value.lower()
        if use_substring:
            parts = split_filter_text(value_lower)
            # Text holding no part (e.g. only commas) does not filter.
            if not parts or any(part in cell_str for part in parts):
                return True
        elif cell_str == value_lower:
            return True
    return False

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class FilterCriterion:
    """A single active filter criterion.

    Attributes:
        key: Column key this criterion applies to.
        attribute_label: Human-readable label for the column.
        values: List of accepted values (OR logic within criterion).
        use_substring: When True use case-insensitive substring matching;
            False uses exact match (used for enum columns).
        exclude: When True the criterion matches rows that do *not*
            match any of its values.
    """

    key: str
    attribute_label: str
    values: list[str] = field(default_factory=list)
    use_substring: bool = False
    exclude: bool = False

    def to_def(self) -> dict[str, Any]:
        """Serialise this criterion to the View payload condition format.

        Returns:
            A plain ``dict`` suitable for embedding under
            ``settings.filter.conditions``.
        """
        return {
            "key": self.key,
            "label": self.attribute_label,
            "values": list(self.values),
            "useSubstring": self.use_substring,
            "exclude": self.exclude,
        }

    @classmethod
    def from_def(cls, payload: dict[str, Any]) -> "FilterCriterion":
        """Build a :class:`FilterCriterion` from a payload condition dict.

        Args:
            payload: Condition dict (as produced by :meth:`to_def`).
                Unknown keys are ignored so newer payloads roundtrip
                gracefully.

        Returns:
            A new :class:`FilterCriterion`.
        """
        raw_values = payload.get("values") or []
        return cls(
            key=str(payload.get("key", "")),
            attribute_label=str(payload.get("label", payload.get("key", ""))),
            values=[str(v) for v in raw_values],
            use_substring=bool(payload.get("useSubstring", False)),
            exclude=bool(payload.get("exclude", False)),
        )


def criterion_text_value(value: str) -> str:
    """Return how one criterion value reads in the filter bar."""
    return {NO_VALUE: "No value", HAS_VALUE: "Has value"}.get(value, value)


def criterion_text(
    criterion: "FilterCriterion", compact: bool = False
) -> str:
    """Return the one-line description shown for a criterion.

    Shared by the inline badge, the bar's tooltip and its context menu so
    the three never drift apart.

    Args:
        criterion: The criterion to describe.
        compact: Leave out the label, for a badge showing the icon of
            the filter instead.

    Returns:
        Text of the form ``"Label: value or other"``, or
        ``"Label: not value or other"`` for an excluding criterion. Only
        the label, ``"Label"`` or ``"Not label"``, for a flag.
    """
    if criterion.values == [FLAG_VALUE]:
        label = criterion.attribute_label
        return f"Not {label.lower()}" if criterion.exclude else label
    values_text = (
        " or ".join(criterion_text_value(value) for value in criterion.values)
        if criterion.values
        else "…"
    )
    if criterion.exclude:
        values_text = f"not {values_text}"
    if compact:
        return values_text
    return f"{criterion.attribute_label}: {values_text}"


# ---------------------------------------------------------------------------
# Proxy model
# ---------------------------------------------------------------------------


class AYTableFilterProxyModel(QSortFilterProxyModel):
    """Proxy model that filters rows using a list of FilterCriterion.

    All criteria are combined with AND; values within a single criterion
    are combined with OR, and an excluding criterion passes the rows that
    match none of its values.  When no criteria are set every row passes.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._criteria: list[FilterCriterion] = []
        self._columns: list[TableColumn] = []
        self._source_column_indices: dict[str, int] = {}
        self._extra_filter_keys: set[str] = set()
        self._row_value_getter: (
            Callable[[QModelIndex, str], Any] | None
        ) = None
        self._tree_mode_getter: Callable[[], bool] | None = None
        self._unloaded_children_getter: (
            Callable[[QModelIndex], bool] | None
        ) = None
        self.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        # Check if the model supports beginFilterChange / endFilterChange
        #   (since Qt 6.10).
        # The invalidateFilter is deprecated, available up to 6.13.
        self._use_filter_change = hasattr(self, "beginFilterChange")

    def set_row_value_getter(
        self,
        getter: Callable[[QModelIndex, str], Any] | None,
    ) -> None:
        """Set the callback used to read values outside table columns."""
        self._row_value_getter = getter

    def set_tree_state_getters(
        self,
        tree_mode_getter: Callable[[], bool] | None,
        unloaded_children_getter: Callable[[QModelIndex], bool] | None,
    ) -> None:
        """Set callbacks used to preserve parents with unloaded children."""
        self._tree_mode_getter = tree_mode_getter
        self._unloaded_children_getter = unloaded_children_getter

    def set_criteria(
        self,
        criteria: list[FilterCriterion],
        columns: list[TableColumn],
        filter_entries: list[FilterEntry] | None = None,
    ) -> None:
        """Replace active criteria and refresh the filter.

        Args:
            criteria: List of active filter criteria.
            columns: Column definitions from the source model.
        """
        if self._use_filter_change:
            self.beginFilterChange()
        self._criteria = [c for c in criteria if c.values]
        self._columns = columns
        self._source_column_indices = {
            column.key: index for index, column in enumerate(columns)
        }
        # Extra filters are backed by row data rather than source columns.
        # Keep this separate so an extra entry cannot overwrite a real
        # column index when both use the same key.
        self._extra_filter_keys = {
            entry.key
            for entry in (filter_entries or [])
            if entry.key not in self._source_column_indices
        }
        if self._use_filter_change:
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def _is_empty_value(
        self,
        source_model: Any,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
        key: str,
        cell_value: Any,
    ) -> bool:
        """Return whether a row's value for *key* counts as empty.

        Judged on the raw row value where available: a column's display
        text has already been stringified, which would make an empty list
        read as ``"[]"`` and a text value of ``"[]"`` indistinguishable
        from it.
        """
        if self._row_value_getter is not None:
            index = source_model.index(source_row, 0, source_parent)
            cell_value = self._row_value_getter(index, key)
        return is_empty_filter_value(cell_value)

    def _direct_match(
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        """Return True if a single row satisfies every active criterion.

        Args:
            source_row: Row number in the source model.
            source_parent: Parent index in the source model.

        Returns:
            ``True`` when all criteria are satisfied (AND logic).
        """
        if not self._criteria:
            return True

        source_model = self.sourceModel()
        if source_model is None:
            return True

        for criterion in self._criteria:
            if not criterion.values:
                continue
            col_idx = self._source_column_indices.get(criterion.key)
            if col_idx is not None:
                index = source_model.index(source_row, col_idx, source_parent)
                cell_value = source_model.data(
                    index, Qt.ItemDataRole.DisplayRole
                )
            elif criterion.key in self._extra_filter_keys:
                index = source_model.index(source_row, 0, source_parent)
                if self._row_value_getter is None:
                    continue
                cell_value = self._row_value_getter(index, criterion.key)
            else:
                continue

            matched = filter_values_match(
                cell_value,
                criterion.values,
                criterion.use_substring,
                lambda key=criterion.key, value=cell_value: (
                    self._is_empty_value(
                        source_model, source_row, source_parent,
                        key, value,
                    )
                ),
            )
            if matched == criterion.exclude:
                return False

        return True

    def filterAcceptsRow(  # noqa: N802
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        """Return True if the row (or any of its loaded children) matches.

        In flat mode the recursive child check is a no-op because leaf
        nodes have ``rowCount() == 0``.  In tree mode parent folders are
        kept visible as long as at least one loaded descendant passes the
        criteria, preserving the tree structure.

        Args:
            source_row: Row number in the source model.
            source_parent: Parent index in the source model.

        Returns:
            ``True`` when the row or a descendant satisfies all criteria.
        """
        if not self._criteria:
            return True

        # Tentatively accept tree-mode folder nodes whose children haven't
        # been fetched yet. We can't know whether any descendant will match
        # until the children are loaded. PaginatedTableModel emits dataChanged
        # for the node once its children are loaded, which causes this method
        # to be called again with real data to decide.
        source_model = self.sourceModel()
        if (
            self._tree_mode_getter is not None
            and self._tree_mode_getter()
            and self._unloaded_children_getter is not None
        ):
            src_idx = source_model.index(source_row, 0, source_parent)
            if self._unloaded_children_getter(src_idx):
                return True

        if self._direct_match(source_row, source_parent):
            return True

        # Tree hierarchy: keep parent visible if any loaded child matches.
        if source_model is None:
            return False
        source_index = source_model.index(source_row, 0, source_parent)
        for child_row in range(source_model.rowCount(source_index)):
            if self.filterAcceptsRow(child_row, source_index):
                return True

        return False

    def refresh_filter(self) -> None:
        """Re-apply the current filter criteria (e.g. after source data
        changes)."""
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            self.endFilterChange()
        else:
            self.invalidateFilter()


class _ValuePillButton(AYButton):
    """Value row showing a coloured value as a pill, like the web filter.

    The label stays the button text, so searching the values still works.
    """

    PADDING = 6
    PILL_HEIGHT = 20

    def __init__(self, option: ValueOption) -> None:
        super().__init__(
            option.label,
            variant=AYButton.Variants.Text,
            fixed_width=False,
            checkable=True,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        self._option = option
        self._colors = get_pill_colors(option.color, option.filled)

    def _pill_width(self) -> int:
        return value_pill_width(
            QFontMetricsF(self.font()), self._option.label, self._option.icon
        )

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        width = self._pill_width() + 2 * self.PADDING
        return QSize(max(hint.width(), width), hint.height())

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        option.icon = QIcon()
        self.setFixedHeight(self.sizeHint().height())
        get_ayon_style().drawControl(
            QStyle.ControlElement.CE_PushButton, option, painter, self
        )
        height = min(self.PILL_HEIGHT, self.height())
        rect = self.rect().adjusted(self.PADDING, 0, -self.PADDING, 0)
        rect.setTop((self.height() - height) // 2)
        rect.setHeight(height)
        rect.setWidth(min(self._pill_width(), rect.width()))
        painter.setFont(self.font())
        paint_value_pill(
            painter, rect, self._option.label, self._colors,
            self._option.icon,
        )


# ---------------------------------------------------------------------------
# Floating two-page dropdown
# ---------------------------------------------------------------------------


class _FilterDropdown(AYDropdownPopup):
    """Two-page floating dropdown for attribute + value selection.

    Page 0: attribute list (with live search).
    Page 1: value list or free-text input for a specific attribute.

    Signals:
        criterion_ready: Emitted when the user clicks Apply.
                         Passes (key, values, use_substring, exclude).
        popup_closed: Inherited from ``AYDropdownPopup``. Emitted when
            the popup is dismissed.
    """

    # key, values, use_substring, exclude
    criterion_ready = Signal(str, list, bool, bool)

    def __init__(
        self,
        values_getter: ValuesGetter | None,
        filter_bar: QWidget,
        filters: list[FilterEntry],
        parent: QWidget | None = None,
        search_key: str | None = None,
    ) -> None:
        super().__init__(
            parent,
            variant=AYDropdownPopup.Variants.Low_Framed_Thin,
            translucent_bg=False,
        )
        self._values_getter = values_getter
        self._filter_bar = filter_bar
        # Filter that typed text is searched with, offered as the first
        #   result of a search
        self._search_key = search_key
        self._filters = filters
        self._column_values: dict[str, list[str | ValueOption]] = {}
        self._filters_by_key: dict[str, FilterEntry] = {}
        self._filters_by_entity: dict[str, list[FilterEntry]] = {}
        self._reindex_filters()
        self._current_key: str = ""
        self._current_label: str = ""
        self._value_buttons: dict[str, AYButton] = {}
        # Picks the typed text itself, for filters allowing custom values.
        self._custom_value_btn: AYButton | None = None
        self._is_free_text: bool = False
        self._selected_entity: str | None = None
        self._value_scroll: QScrollArea | None = None
        self._value_back_btn: AYButton | None = None
        self._attr_selection_index = -1
        self._applying = False
        # Whether the checked value was picked for the user rather than by
        # them, so dismissing the popup does not apply a filter they never
        # chose.
        self._preselected = False

        self.setMinimumWidth(220)

        self._build()

    def set_filters(self, filters: list[FilterEntry]) -> None:
        """Replace available filters while keeping the current criteria."""
        self._filters = list(filters)
        self._reindex_filters()

    def _reindex_filters(self) -> None:
        """Build lookup maps used by the dropdown pages.

        Entity groups are ordered by :data:`ENTITY_ORDER` rather than by
        however the caller happened to declare its filters, so the first
        page always reads the same way.
        """
        self._filters_by_key = {}
        grouped: dict[str, list[FilterEntry]] = {}
        for entry in self._filters:
            self._filters_by_key[entry.key] = entry
            grouped.setdefault(entry.entity, []).append(entry)

        def _entity_rank(name: str) -> tuple[int, int]:
            if name in ENTITY_ORDER:
                return (0, ENTITY_ORDER.index(name))
            # Unranked scopes sort after, keeping their declared order
            # (``sorted`` is stable over the dict's insertion order).
            return (1, 0)

        self._filters_by_entity = {
            name: grouped[name]
            for name in sorted(grouped, key=_entity_rank)
        }

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def _build(self) -> None:
        root_layout = AYVBoxLayout(self, margin=4, spacing=4)

        self._attr_search = AYLineEdit(
            placeholder="Search",
            variant=AYLineEdit.Variants.Search_Field,
        )
        self._attr_search.installEventFilter(self)
        self._attr_search.textChanged.connect(
            self._on_attr_search_changed
        )
        self._attr_search.returnPressed.connect(
            self._on_search_return_pressed
        )
        root_layout.addWidget(self._attr_search)

        self._stack = QStackedWidget(self)
        root_layout.addWidget(self._stack)

        # Declared up front: the dropdown can open straight onto the value
        # page (editing an existing criterion), and going Back from there
        # measures the attribute page before it has ever been populated.
        self._search_separator = None
        self._attr_buttons: dict[str, AYButton] = {}
        self._attr_groups: dict[str, list[AYButton]] = {}
        self._attr_selection_index = -1

        self._stack.addWidget(self._build_attribute_page())
        self._stack.addWidget(self._build_value_page())

    def _build_attribute_page(self) -> QWidget:
        """Build Page 0 - attribute selector."""
        page = AYFrame(variant=AYFrame.Variants.Low)
        layout = AYVBoxLayout(page, margin=0, spacing=4)

        self._attr_back_btn = AYButton(
            "Back",
            icon="arrow_back",
            variant=AYButton.Variants.Text,
            fixed_width=False,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        self._attr_back_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._attr_back_btn.clicked.connect(self._show_entity_page)
        self._attr_breadcrumb = AYLabel(dim=True, rel_text_size=-1)
        self._attr_breadcrumb.setVisible(False)
        attr_nav_layout = AYHBoxLayout(spacing=4, margin=0)
        attr_nav_layout.addWidget(self._attr_back_btn)
        attr_nav_layout.addWidget(self._attr_breadcrumb)
        layout.addLayout(attr_nav_layout)

        # Scrollable column list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        self._attr_container = AYFrame(variant=AYFrame.Variants.Low)
        self._attr_layout = AYVBoxLayout(
            self._attr_container, margin=0, spacing=0
        )
        scroll.setWidget(self._attr_container)
        layout.addWidget(scroll, stretch=1)

        self._attr_scroll = scroll
        return page

    def _build_value_page(self) -> QWidget:
        """Build Page 1 - value selector."""
        page = AYFrame(variant=AYFrame.Variants.Low)
        layout = AYVBoxLayout(page, margin=0, spacing=4)
        layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )

        value_back_btn = AYButton(
            "Back",
            icon="arrow_back",
            variant=AYButton.Variants.Text,
            fixed_width=False,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        value_back_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        value_back_btn.clicked.connect(self._go_to_attribute_page)
        value_back_btn.installEventFilter(self)
        self._value_back_btn = value_back_btn
        self._value_breadcrumb = AYLabel(dim=True, rel_text_size=-1)
        value_nav_layout = AYHBoxLayout(spacing=4, margin=0)
        value_nav_layout.addWidget(value_back_btn)
        value_nav_layout.addWidget(self._value_breadcrumb)
        layout.addLayout(value_nav_layout)

        # Content area (swapped depending on column type)
        self._value_content_container = AYFrame(variant=AYFrame.Variants.Low)
        self._value_content_layout = AYVBoxLayout(
            self._value_content_container, margin=0, spacing=0
        )
        layout.addWidget(self._value_content_container, stretch=1)

        # Footer: multi-select helpers on the left, Confirm on the right.
        # The helpers are dimmed so they do not read as list entries.
        footer = AYContainer(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Low,
            layout_margin=4,
            layout_spacing=4,
        )
        self._select_all_btn = AYButton(
            "Select all",
            variant=AYButton.Variants.Chip,
            tooltip="Select all listed values",
        )
        self._select_all_btn.clicked.connect(self._on_select_all)
        self._clear_btn = AYButton(
            "Clear",
            variant=AYButton.Variants.Chip,
            tooltip="Deselect all values",
        )
        self._clear_btn.clicked.connect(self._on_clear_selection)
        self._toggle_btn = AYButton(
            "Toggle",
            variant=AYButton.Variants.Chip,
            tooltip="Invert the selection of listed values",
        )
        self._toggle_btn.clicked.connect(self._on_toggle_selection)
        self._multiselect_btns = (
            self._select_all_btn,
            self._clear_btn,
            self._toggle_btn,
        )
        for btn in self._multiselect_btns:
            btn.installEventFilter(self)
            footer.add_widget(btn)
        footer.addStretch()

        self._exclude_checkbox = AYCheckBox(
            "Excludes",
            variant=AYCheckBox.Variants.Button,
        )
        self._exclude_checkbox.setToolTip(
            "Match rows that have none of the selected values"
        )
        self._exclude_checkbox.installEventFilter(self)
        footer.add_widget(self._exclude_checkbox)

        self._apply_btn = AYButton(
            "Confirm",
            variant=AYButton.Variants.Filled,
            icon="check",
        )
        self._apply_btn.clicked.connect(self._on_apply)
        footer.add_widget(self._apply_btn)
        layout.addWidget(footer)

        return page

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def open_for_new(self, anchor: QWidget) -> None:
        """Open the dropdown on Page 0 (attribute selection).

        Args:
            anchor: Widget to position the popup below.
        """
        self._show_entity_page()
        self._stack.setCurrentIndex(0)
        self._adjust_height()
        self.show_below(anchor)
        self._attr_search.setFocus()

    def open_for_edit(
        self,
        criterion: FilterCriterion,
        anchor: QWidget,
    ) -> None:
        """Open the dropdown on Page 1 pre-populated with *criterion*.

        Args:
            criterion: Existing criterion to edit.
            anchor: Widget to position the popup below.
        """
        self._populate_value_page(
            criterion.key,
            criterion.attribute_label,
            criterion.values,
            use_substring=criterion.use_substring,
        )
        self._exclude_checkbox.setChecked(
            criterion.exclude and not self._exclude_checkbox.isHidden()
        )
        self._stack.setCurrentIndex(1)
        self._adjust_height()
        self.show_below(anchor)
        self._attr_search.setFocus()

    def set_column_values(
        self, values: dict[str, list[str | ValueOption]]
    ) -> None:
        """Set stable value lists for columns backed by project metadata."""
        self._column_values = {
            key: list(items) for key, items in values.items()
        }

    def get_value_options(self) -> dict[str, dict[str, ValueOption]]:
        """Return the known value options per filter key, by value."""
        output: dict[str, dict[str, ValueOption]] = {}
        sources = [
            (entry.key, entry.options) for entry in self._filters
        ] + list(self._column_values.items())
        for key, items in sources:
            by_value = output.setdefault(key, {})
            for item in items:
                if isinstance(item, ValueOption):
                    by_value.setdefault(item.value, item)
        return output

    # ------------------------------------------------------------------
    # Attribute page helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _label_with_icon_spacing(
        label: str,
        icon: str | None,
    ) -> str:
        """Add a small visual gap between an icon and button text."""
        return f" {label}" if icon else label

    def _show_entity_page(self) -> None:
        """Show the top-level entity selection page."""
        entities = {entry.entity for entry in self._filters}
        # Filters without entities are listed right away
        self._selected_entity = "Other" if entities == {"Other"} else None
        self._attr_breadcrumb.setText("")
        self._attr_breadcrumb.setVisible(False)
        self._attr_search.blockSignals(True)
        self._attr_search.clear()
        self._attr_search.blockSignals(False)
        # This is the first page, there is nothing to go back to
        self._attr_back_btn.setVisible(False)
        self._populate_attribute_page(self._selected_entity)
        self._attr_search.setFocus()

    def _populate_attribute_page(self, entity: str | None = None) -> None:
        """Show entity choices or filters for one entity."""
        # Remove old buttons
        self._attr_layout.clear()

        self._search_separator = None
        self._attr_buttons = {}
        self._attr_groups = {}
        self._attr_selection_index = -1

        if entity is None:
            for entity_name in self._filters_by_entity:
                self._add_entity_button(entity_name)
        else:
            for entry in self._filters_by_entity.get(entity, []):
                self._add_attribute_button(
                    entry,
                    entry.label,
                )

        self._attr_layout.addStretch()
        self._adjust_height()

    def _add_entity_button(self, entity: str) -> AYButton:
        """Add an entity scope button to the attribute selector."""
        icon = ENTITY_ICONS.get(entity, "label")
        btn = AYButton(
            self._label_with_icon_spacing(entity, icon),
            icon=icon,
            icon_color="#dedede",
            variant=AYButton.Variants.Text,
            checkable=True,
            fixed_width=False,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        btn.installEventFilter(self)
        btn.clicked.connect(
            lambda _checked=False, name=entity: (
                self._show_entity_filters(name)
            )
        )
        self._attr_buttons[entity] = btn
        self._attr_layout.addWidget(btn)
        self._attr_groups[entity] = [btn]
        btn.show()
        return btn

    def _add_attribute_button(
        self,
        entry: FilterEntry,
        label: str | None = None,
    ) -> None:
        """Add one filter option to the attribute selector."""
        label = label or entry.label
        icon = entry.icon or "label"
        btn = AYButton(
            self._label_with_icon_spacing(label, icon),
            icon=icon,
            icon_color="#dedede",
            variant=AYButton.Variants.Text,
            checkable=True,
            fixed_width=False,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        btn.installEventFilter(self)
        btn.clicked.connect(
            lambda _checked=False, k=entry.key, lbl=label: (
                self._on_attr_selected(k, lbl)
            )
        )
        self._attr_buttons[entry.key] = btn
        self._attr_layout.addWidget(btn)
        btn.show()

    def _add_search_button(self, entry: FilterEntry) -> None:
        """Add the option to search for the typed text.

        It is the first option, so pressing Enter right after typing
        searches for the text.
        """
        text = self._attr_search.text().strip()
        btn = AYButton(
            self._label_with_icon_spacing(f'Search "{text}"', "search"),
            icon="search",
            icon_color="#dedede",
            variant=AYButton.Variants.Text,
            checkable=True,
            fixed_width=False,
            label_alignment=Qt.AlignmentFlag.AlignLeft,
        )
        btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        btn.installEventFilter(self)
        btn.clicked.connect(
            lambda _checked=False, k=entry.key, t=text: (
                self._apply_criterion(k, [t], True, False)
            )
        )
        # Keyed so it can not collide with the key of a filter
        self._attr_buttons[f"__search__{entry.key}"] = btn
        self._attr_layout.addWidget(btn)
        btn.show()

    def _show_entity_filters(self, entity: str) -> None:
        """Show filters belonging to one entity."""
        self._selected_entity = entity
        self._attr_breadcrumb.setText(entity)
        self._attr_breadcrumb.setVisible(True)
        self._attr_back_btn.setVisible(True)
        self._stack.setCurrentIndex(0)
        self._attr_search.blockSignals(True)
        self._attr_search.clear()
        self._attr_search.blockSignals(False)
        self._populate_attribute_page(entity)
        self._attr_search.setFocus()

    def _on_attr_search_changed(self, text: str) -> None:
        if self._stack.currentIndex() == 1:
            self._on_value_search_changed(text)
            return

        query = text.lower().strip()
        if not query:
            if self._selected_entity is None:
                self._populate_attribute_page()
            else:
                self._populate_attribute_page(self._selected_entity)
            return

        entity = self._selected_entity
        if entity is None:
            self._attr_back_btn.setVisible(False)
        self._populate_search_results(query, entity=entity)
        self._adjust_height()

    def _populate_search_results(
        self,
        query: str,
        entity: str | None = None,
    ) -> None:
        """Show matching scopes and filters in one search result list."""
        self._attr_layout.clear()

        self._search_separator = None
        self._attr_buttons = {}
        self._attr_groups = {}
        self._attr_selection_index = -1
        entities = (
            [entity]
            if entity is not None
            else list(self._filters_by_entity)
        )

        matching_entities = [
            entity_name
            for entity_name in entities
            if query in entity_name.lower()
        ]
        matching_attributes: list[tuple[str, FilterEntry]] = []
        for entity_name in entities:
            for entry in self._filters_by_entity[entity_name]:
                if (
                    query in entry.label.lower()
                    or query in entry.key.lower()
                ):
                    matching_attributes.append((entity_name, entry))

        search_entry = self._filters_by_key.get(self._search_key or "")
        if search_entry is not None:
            self._add_search_button(search_entry)

        if entity is None:
            for entity_name in matching_entities:
                self._add_entity_button(entity_name)

        if entity is None and matching_entities and matching_attributes:
            separator = QFrame()
            separator.setFrameShape(QFrame.Shape.HLine)
            separator.setFrameShadow(QFrame.Shadow.Plain)
            separator.setStyleSheet(
                "QFrame { border-top: 1px solid #41474d; }"
            )
            separator.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )
            separator.setFixedHeight(1)
            self._attr_layout.addWidget(separator)
            self._search_separator = separator

        for entity_name, entry in matching_attributes:
            self._add_attribute_button(
                entry,
                (
                    entry.label
                    if entity is not None
                    else f"{entity_name} > {entry.label}"
                ),
            )

        self._attr_layout.addStretch()

    def _on_attr_selected(self, key: str, label: str) -> None:
        entry = self._filters_by_key.get(key)
        if entry is not None and entry.flag:
            # Nothing to pick, the flag is the whole choice
            self._apply_criterion(key, [FLAG_VALUE], False, False)
            return
        self._populate_value_page(key, label, [], preselect=True)
        self._stack.setCurrentIndex(1)
        self._adjust_height()
        self._attr_search.setFocus()

    def _go_to_attribute_page(self) -> None:
        """Return from the value page to the attribute list."""
        if not self._attr_buttons:
            # Reached the value page directly by editing a criterion, so
            # the page behind it was never built; Back would otherwise
            # land on an empty list.
            self._show_entity_page()
        else:
            # Disable the active checked state that was there from potential
            # arrow keys highlighting whilst in the search text field
            for button in self._attr_buttons.values():
                button.setChecked(False)
        self._stack.setCurrentIndex(0)
        self._attr_search.blockSignals(True)
        self._attr_search.clear()
        self._attr_search.setPlaceholderText("Search")
        self._attr_search.blockSignals(False)
        self._adjust_height()
        self._attr_search.setFocus()

    def _on_value_search_changed(self, text: str) -> None:
        """Filter value buttons or edit a free-text criterion."""
        if self._is_free_text:
            return

        typed = split_filter_text(text)
        parts = [part.lower() for part in typed]
        for value, button in self._value_buttons.items():
            label = button.text().lower()
            button.setVisible(
                not parts or any(part in label for part in parts)
            )
        if self._custom_value_btn is not None:
            quoted = " or ".join(f'"{part}"' for part in typed)
            self._custom_value_btn.setText(
                self._label_with_icon_spacing(f"Contains {quoted}", "search")
            )
            self._custom_value_btn.setVisible(bool(typed))
            if not typed:
                self._custom_value_btn.setChecked(False)
        self._adjust_height()

    def _on_search_return_pressed(self) -> None:
        """Apply free-text values when Enter is pressed in the top field."""
        if self._stack.currentIndex() == 1 and self._is_free_text:
            self._on_apply()

    @staticmethod
    def _ensure_widget_visible(
        scroll: QScrollArea | None,
        widget: QWidget,
    ) -> None:
        """Scroll a popup list until the active widget is visible."""
        if scroll is not None:
            scroll.ensureWidgetVisible(widget)

    # ------------------------------------------------------------------
    # Value page helpers
    # ------------------------------------------------------------------

    def _populate_value_page(
        self,
        key: str,
        label: str,
        selected_values: list[str],
        preselect: bool = False,
        use_substring: bool = False,
    ) -> None:
        """Rebuild the value content area for the given column.

        Args:
            key: Column key.
            label: Column label shown in header.
            selected_values: Values currently selected (for edit mode).
            preselect: Check the first value of a single-select filter
                when nothing is selected, so it only needs confirming.
            use_substring: Whether *selected_values* were typed text,
                which goes back into the search field.
        """
        self._current_key = key
        self._current_label = label
        self._value_buttons = {}
        self._custom_value_btn = None
        self._preselected = False
        self._exclude_checkbox.setChecked(False)
        self._attr_search.blockSignals(True)
        self._attr_search.clear()
        self._attr_search.setPlaceholderText("Search")
        self._attr_search.blockSignals(False)

        # Clear previous content
        self._value_content_layout.clear()

        entry = self._filters_by_key.get(key)
        if entry is not None and entry.entity != "Other":
            self._value_breadcrumb.setText(
                f"{entry.entity} / {entry.label}"
            )
        elif entry is not None:
            self._value_breadcrumb.setText(entry.label)
        else:
            self._value_breadcrumb.setText(label)
        # Whether this filter takes typed text is declared by the entry.
        # Deciding it from "we found no values to list" instead made a
        # multi-select filter fall back to a text box - pre-filled with
        # its own current value - whenever its list happened to come up
        # short.
        is_text_search = entry is not None and entry.text_search
        # Every source contributes, rather than the first non-empty one
        # winning. Picking just one made the page's contents depend on how
        # much of the table had paged in by the time it was opened: a
        # column whose values are configured showed them, but one relying
        # on loaded rows came up empty on first open and filled in later,
        # so re-entering the same filter gave a different list. Configured
        # values lead, in their configured order; values only the data
        # knows about follow.
        listed: list[ValueOption | str] = []
        if not is_text_search:
            listed = [
                *(entry.options if entry is not None else []),
                *(self._column_values.get(key) or []),
                *(
                    self._values_getter(key)
                    if self._values_getter is not None
                    else []
                ),
            ]
        # Typed text goes back into the search field; listed values stay
        # checked rows.
        typed_values: list[str] = []
        if is_text_search or (
            use_substring
            and entry is not None
            and entry.allows_custom_values
        ):
            listed_ids = {
                value.value if isinstance(value, ValueOption) else value
                for value in listed
            }
            typed_values = [
                value
                for value in selected_values
                if value not in EMPTY_VALUE_OPTIONS
                and value not in listed_ids
            ]
            selected_values = [
                value
                for value in selected_values
                if value not in typed_values
            ]
        distinct = []
        seen_ids: set[str] = set()
        for value in (*listed, *selected_values):
            value_id: str = (
                value.value if isinstance(value, ValueOption) else value
            )
            if (
                value_id not in seen_ids
                and value_id not in EMPTY_VALUE_OPTIONS
            ):
                seen_ids.add(value_id)
                distinct.append(value)

        # Like the web frontend: "No {label}" and "Has {label}" lead the
        # list, and exist for text filters too, next to the typed text.
        empty_options: dict[str, ValueOption] = {}
        if entry is not None and entry.show_has_value_filters:
            empty_options = {
                NO_VALUE: ValueOption(
                    NO_VALUE, f"No {entry.label}", icon="unpublished",
                ),
                HAS_VALUE: ValueOption(
                    HAS_VALUE, f"Has {entry.label}", icon="check",
                ),
            }
        self._is_free_text = is_text_search or not distinct
        # `distinct` never contains an EMPTY_VALUE_OPTIONS value (excluded
        # above), so these rows and empty_options can't collide.
        options = [
            *empty_options.values(),
            *(ValueOption.from_value(val) for val in distinct),
        ]

        if options:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
            )
            scroll.setFrameShape(QFrame.Shape.NoFrame)

            inner = AYFrame(variant=AYFrame.Variants.Low)
            inner_layout = AYVBoxLayout(inner, margin=0, spacing=0)

            if (
                entry is not None
                and entry.allows_custom_values
                and not self._is_free_text
            ):
                # Shown with the typed text once something is typed.
                custom_btn = AYButton(
                    "",
                    icon="search",
                    variant=AYButton.Variants.Text,
                    fixed_width=False,
                    checkable=True,
                    label_alignment=Qt.AlignmentFlag.AlignLeft,
                )
                custom_btn.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
                )
                custom_btn.setVisible(False)
                custom_btn.installEventFilter(self)
                inner_layout.addWidget(custom_btn)
                self._custom_value_btn = custom_btn

            for option in options:
                if option.color:
                    btn = _ValuePillButton(option)
                else:
                    btn = AYButton(
                        self._label_with_icon_spacing(
                            option.label, option.icon
                        ),
                        icon=option.icon,
                        variant=AYButton.Variants.Text,
                        fixed_width=False,
                        checkable=True,
                        label_alignment=Qt.AlignmentFlag.AlignLeft,
                    )
                btn.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
                )
                btn.setChecked(option.value in selected_values)
                btn.clicked.connect(
                    lambda _checked=False, v=option.value: (
                        self._on_value_clicked(v)
                    )
                )
                self._value_buttons[option.value] = btn
                btn.installEventFilter(self)
                inner_layout.addWidget(btn)

            inner_layout.addStretch()
            scroll.setWidget(inner)
            self._value_content_layout.addWidget(scroll)
            self._value_scroll = scroll

            if (
                preselect
                and entry is not None
                and entry.single_select
                and distinct
                and not selected_values
            ):
                first = distinct[0]
                first_id: str = (
                    first.value if isinstance(first, ValueOption) else first
                )
                self._value_buttons[first_id].setChecked(True)
                self._preselected = True
        else:
            self._value_scroll = None

        # Bulk selection only makes sense for a list of regular values
        # that can be combined.
        single_select = entry is not None and entry.single_select
        is_multiselect = bool(distinct) and not single_select
        for btn in self._multiselect_btns:
            btn.setVisible(is_multiselect)
        # Excluding one of two mutually exclusive values, like Yes/No, is
        # the same as picking the other one.
        self._exclude_checkbox.setVisible(not single_select)

        # Typed text goes back into the search box; values picked from the
        # list are shown checked above and leave the box free for searching.
        if typed_values:
            text = ", ".join(typed_values)
            self._attr_search.blockSignals(True)
            self._attr_search.setText(text)
            self._attr_search.blockSignals(False)
            self._on_value_search_changed(text)
            if self._custom_value_btn is not None:
                self._custom_value_btn.setChecked(True)

        self._apply_btn.installEventFilter(self)

    def _on_value_clicked(self, value: str) -> None:
        """Keep mutually exclusive values from being selected together.

        A single-select filter behaves like radio buttons. "No value" and
        "Has value" exclude only each other, as both together would match
        everything; either still combines with regular values (OR).
        """
        self._preselected = False
        button = self._value_buttons.get(value)
        if button is None:
            return
        entry = self._filters_by_key.get(self._current_key)
        single_select = entry is not None and entry.single_select
        if not button.isChecked():
            if single_select:
                button.setChecked(True)
            return

        is_empty_option = value in EMPTY_VALUE_OPTIONS
        for other_value, other_button in self._value_buttons.items():
            if other_value == value:
                continue
            if single_select or (
                is_empty_option and other_value in EMPTY_VALUE_OPTIONS
            ):
                other_button.setChecked(False)

    def _listed_value_buttons(self) -> list[AYButton]:
        """Return buttons of regular values matching the value search.

        The "No value"/"Has value" options are left out: selecting both
        would match everything, so bulk actions leave them alone.
        """
        return [
            button
            for value, button in self._value_buttons.items()
            if value not in EMPTY_VALUE_OPTIONS and not button.isHidden()
        ]

    def _on_select_all(self) -> None:
        self._preselected = False
        for button in self._listed_value_buttons():
            button.setChecked(True)

    def _on_clear_selection(self) -> None:
        self._preselected = False
        for button in self._value_buttons.values():
            button.setChecked(False)
        if self._custom_value_btn is not None:
            self._custom_value_btn.setChecked(False)

    def _on_toggle_selection(self) -> None:
        self._preselected = False
        for button in self._listed_value_buttons():
            button.setChecked(not button.isChecked())

    def _get_value_navigation_widgets(self) -> list[QWidget]:
        """Return controls in the value-page keyboard navigation order.

        The search field leads the ring, so Down steps from typing
        straight into the values and Up wraps back to it - the search box
        was previously left out entirely unless the filter took free
        text, which made the first Down land on the Back button.

        Uses ``isHidden`` rather than ``isVisible`` for the same reason
        :meth:`_adjust_height` does: the page is laid out before the
        popup reaches the screen, where every child reports itself
        invisible and the ring would come out empty.
        """
        widgets: list[QWidget] = [self._attr_search]
        if self._custom_value_btn is not None:
            widgets.append(self._custom_value_btn)
        widgets.extend(self._value_buttons.values())
        if self._value_back_btn is not None:
            widgets.append(self._value_back_btn)
        widgets.extend(self._multiselect_btns)
        widgets.append(self._exclude_checkbox)
        widgets.append(self._apply_btn)
        return [
            widget for widget in widgets
            if not widget.isHidden() and widget.isEnabled()
        ]

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Navigate and activate visible filter members from the keyboard."""
        if not hasattr(self, "_stack"):
            return super().eventFilter(watched, event)

        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Left
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            # Ctrl+Left (Cmd+Left on macOS, which Qt reports as Control)
            # steps back out a level, mirroring whichever Back button is
            # on screen, so the dropdown can be walked entirely by key.
            if self._stack.currentIndex() == 1:
                self._go_to_attribute_page()
                return True
            if self._attr_back_btn.isVisible():
                self._show_entity_page()
                self._adjust_height()
                self._attr_search.setFocus()
                return True
            return False

        if self._stack.currentIndex() == 1:
            widgets = self._get_value_navigation_widgets()
            if (
                event.type() == QEvent.Type.KeyPress
                and event.key() in (
                    Qt.Key.Key_Up,
                    Qt.Key.Key_Down,
                )
                and widgets
            ):
                current = widgets.index(watched) if watched in widgets else -1
                step = -1 if event.key() == Qt.Key.Key_Up else 1
                widget = widgets[(current + step) % len(widgets)]
                widget.setFocus()
                if (
                    widget is self._custom_value_btn
                    or widget in self._value_buttons.values()
                ):
                    self._ensure_widget_visible(
                        self._value_scroll,
                        widget,
                    )
                return True
            if (
                event.type() == QEvent.Type.KeyPress
                and event.key() in (
                    Qt.Key.Key_Enter,
                    Qt.Key.Key_Return,
                )
                and widgets
            ):
                if watched in widgets:
                    widget = watched
                else:
                    widget = widgets[0]
                if widget is self._attr_search:
                    if self._is_free_text:
                        self._on_apply()
                    elif (
                        self._custom_value_btn is not None
                        and not self._custom_value_btn.isHidden()
                    ):
                        # Enter takes the typed text itself; a listed
                        # value is reached with the arrow keys.
                        self._custom_value_btn.setChecked(True)
                        self._on_apply()
                    else:
                        # Enter straight from typing takes the first
                        # match, so a value can be picked without ever
                        # leaving the search field.
                        first = next(
                            (
                                button
                                for button in self._value_buttons.values()
                                if not button.isHidden()
                            ),
                            None,
                        )
                        if first is not None:
                            first.click()
                            entry = self._filters_by_key.get(
                                self._current_key
                            )
                            if entry is not None and entry.single_select:
                                # Only one value can be picked, so picking
                                # it is the whole choice.
                                self._on_apply()
                elif isinstance(widget, (AYButton, AYCheckBox)):
                    widget.click()
                return True
            return super().eventFilter(watched, event)

        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            )
        ):
            buttons = [
                button for button in self._attr_buttons.values()
                if not button.isHidden() and button.isEnabled()
            ]
            if buttons:
                focused = (
                    buttons.index(watched)
                    if watched in buttons
                    else self._attr_selection_index
                )
                step = -1 if event.key() == Qt.Key.Key_Up else 1
                self._attr_selection_index = (focused + step) % len(buttons)
                selected_index = self._attr_selection_index
                for index, button in enumerate(buttons):
                    button.setChecked(index == selected_index)
                self._ensure_widget_visible(
                    self._attr_scroll,
                    buttons[selected_index],
                )
                self._attr_search.setFocus()
                return True
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return)
        ):
            buttons = [
                button for button in self._attr_buttons.values()
                if not button.isHidden() and button.isEnabled()
            ]
            if buttons:
                if watched in buttons:
                    index = buttons.index(watched)
                elif self._attr_selection_index >= 0:
                    index = self._attr_selection_index
                else:
                    index = 0
                self._attr_selection_index = index
                buttons[index].click()
                return True
        return super().eventFilter(watched, event)

    def _on_apply(self) -> None:
        if not self._current_key:
            return

        values, use_substring = self._current_values()
        self._apply_criterion(
            self._current_key,
            values,
            use_substring,
            self._exclude_checkbox.isChecked(),
        )

    def _apply_criterion(
        self,
        key: str,
        values: list[str],
        use_substring: bool,
        exclude: bool,
    ) -> None:
        """Report a criterion and close the popup."""
        self._applying = True
        try:
            self.criterion_ready.emit(key, values, use_substring, exclude)
            self.close()
        finally:
            self._applying = False

    def _current_values(self) -> tuple[list[str], bool]:
        """Return the current value-page selection and match mode.

        Typed text, split at commas, matches every value containing any
        of its parts. Values picked next to it then match the same way.
        """
        values = [
            val
            for val, btn in self._value_buttons.items()
            if btn.isChecked()
        ]
        typed: list[str] = []
        if self._is_free_text or (
            self._custom_value_btn is not None
            and self._custom_value_btn.isChecked()
        ):
            typed = split_filter_text(self._attr_search.text())
        return values + typed, bool(typed)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Commit a non-empty value selection when dismissing the popup."""
        if (
            not self._applying
            and not self._preselected
            and self._stack.currentIndex() == 1
            and self._current_key
        ):
            values, use_substring = self._current_values()
            if values:
                self.criterion_ready.emit(
                    self._current_key,
                    values,
                    use_substring,
                    self._exclude_checkbox.isChecked(),
                )
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Positioning / layout helpers
    # ------------------------------------------------------------------

    def _adjust_height(self) -> None:
        """Resize the popup to its content, capped by a scrollable list."""
        max_popup_height = 640
        min_popup_height = 100
        max_list_height = 500

        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self._stack.setMinimumHeight(0)
        self._stack.setMaximumHeight(16777215)

        if self._stack.currentIndex() == 0:
            self._attr_layout.activate()
            scroll = self._attr_scroll
            buttons = [
                button for button in self._attr_buttons.values()
                if not button.isHidden()
            ]
            separator = getattr(self, "_search_separator", None)
            empty_search = bool(
                self._attr_search.text().strip()
            ) and not buttons
            scroll.setVisible(not empty_search)
        else:
            self._value_content_layout.activate()
            scroll = self._value_scroll
            # isHidden(), not isVisible(): editing a criterion measures
            # this page while the popup is still off screen, where every
            # child reports itself invisible - which sized the value list
            # to nothing and left the page apparently empty. Search
            # filtering hides buttons explicitly, so isHidden() still
            # excludes exactly the ones it should.
            buttons = [
                button
                for button in (
                    self._custom_value_btn,
                    *self._value_buttons.values(),
                )
                if button is not None and not button.isHidden()
            ]
            separator = None

        if scroll is not None:
            button_height = max(
                (button.sizeHint().height() for button in buttons),
                default=0,
            )
            spacing = (
                self._attr_layout.spacing()
                if self._stack.currentIndex() == 0
                else self._value_content_layout.spacing()
            )
            content_height = (
                len(buttons) * button_height
                + max(0, len(buttons) - 1) * spacing
            )
            if separator is not None:
                content_height += separator.sizeHint().height() + spacing
            list_height = min(content_height, max_list_height)
            scroll.setMinimumHeight(list_height)
            scroll.setMaximumHeight(list_height)

        page = self._stack.currentWidget()
        page.layout().activate()
        popup_layout = self.layout()
        margins = popup_layout.contentsMargins()
        vertical_margins = margins.top() + margins.bottom()
        search_extra_height = (
            self._attr_search.sizeHint().height()
            + popup_layout.spacing()
        )
        content_min_height = max(
            0,
            min_popup_height - vertical_margins - search_extra_height,
        )
        if self._stack.currentIndex() == 0 and not buttons:
            content_min_height = 0
        content_max_height = max(
            0,
            max_popup_height - vertical_margins - search_extra_height,
        )
        height = max(page.sizeHint().height(), content_min_height)
        height = min(height, content_max_height)
        self._stack.setMinimumHeight(height)
        self._stack.setMaximumHeight(height)
        self.setMinimumHeight(
            height + search_extra_height + vertical_margins
        )
        self.setMaximumHeight(
            height + search_extra_height + vertical_margins
        )
        self.setMinimumWidth(max(220, self._filter_bar.width()))


# ---------------------------------------------------------------------------
# Criterion badge
# ---------------------------------------------------------------------------


class _CriterionBadge(AYContainer):
    """Displays one active filter criterion as an inline badge.

    Signals:
        edit_requested: User clicked the badge body.
        remove_requested: User clicked the close button.
    """

    edit_requested = Signal(object)  # FilterCriterion
    remove_requested = Signal(object)  # FilterCriterion

    def __init__(
        self,
        criterion: FilterCriterion,
        parent: QWidget | None = None,
        icon: str | None = None,
        options: dict[str, ValueOption] | None = None,
    ) -> None:
        super().__init__(
            parent=parent,
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Criterion,
            layout_margin=2,
            layout_spacing=4,
            hover_enabled=True,
        )
        self._criterion = criterion
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # A badge with the icon of its filter does not repeat its label
        self.setToolTip(criterion_text(criterion) if icon else "")

        if icon:
            front_icon = AYLabel(icon=icon, icon_size=14)
        else:
            front_icon = AYLabel(
                icon=(
                    "do_not_disturb_on" if criterion.exclude
                    else "check_small"
                ),
                icon_size=12 if criterion.exclude else 16,
            )
        front_icon.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self.add_widget(front_icon)

        options = options or {}
        if any(
            options.get(value) and options[value].color
            for value in criterion.values
        ):
            self._add_pill_values(criterion, options, compact=bool(icon))
        else:
            self._label = AYLabel(
                criterion_text(criterion, compact=bool(icon))
            )
            self._label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            self.add_widget(self._label)

        self._close_btn = AYButton(
            icon="close",
            icon_size=14,
            variant=AYButton.Variants.Nav_Small_Circle,
        )
        self._close_btn.setFixedSize(20, 20)
        self._close_btn.clicked.connect(
            lambda: self.remove_requested.emit(self._criterion)
        )
        self.add_widget(self._close_btn)

    def _add_pill_values(
        self,
        criterion: FilterCriterion,
        options: dict[str, ValueOption],
        compact: bool = False,
    ) -> None:
        """Show the label, then each value as a pill when it has a colour.

        A compact badge leaves out the label, as its icon names the filter.
        """
        label_parts = [] if compact else [f"{criterion.attribute_label}:"]
        if criterion.exclude:
            label_parts.append("not")
        widgets: list[QWidget] = (
            [AYLabel(" ".join(label_parts))] if label_parts else []
        )
        for i, value in enumerate(criterion.values):
            if i > 0:
                widgets.append(AYLabel("or", dim=True))
            option = options.get(value)
            if option is not None and option.color:
                widgets.append(AYValuePill(
                    option.label,
                    get_pill_colors(option.color, option.filled),
                    option.icon,
                ))
            else:
                widgets.append(AYLabel(criterion_text_value(value)))
        for widget in widgets:
            widget.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            self.add_widget(widget)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.edit_requested.emit(self._criterion)
            event.accept()
            return
        super().mousePressEvent(event)


class _CriterionListPopup(AYDropdownPopup):
    """Lists every active criterion, so overflowed ones stay reachable.

    The bar only draws as many badges as fit across its width, which
    leaves criteria added earlier unreachable once it fills up.  Rows
    here mirror the Views menu: the row body opens the criterion for
    editing and a trailing button, revealed on hover, removes it.

    Signals:
        edit_requested: Emitted with the criterion whose row was clicked.
        remove_requested: Emitted with the criterion to drop.
    """

    _ROW_HEIGHT = 28

    edit_requested = Signal(object)  # FilterCriterion
    remove_requested = Signal(object)  # FilterCriterion

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, variant=AYDropdownPopup.Variants.Popover)
        self._layout = AYVBoxLayout(self, margin=4, spacing=2)

    def show_for(
        self,
        criteria: list[FilterCriterion],
        entries_by_key: dict[str, FilterEntry],
        anchor: QWidget,
    ) -> None:
        """Rebuild the rows for *criteria* and drop the popup below *anchor*.

        Args:
            criteria: The active criteria, in bar order.
            entries_by_key: Filter entries, used for each row's icon.
            anchor: Widget to position the popup under.
        """
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item is not None and item.widget():
                item.widget().deleteLater()

        if not criteria:
            label = AYLabel("No active filters", dim=True)
            label.setContentsMargins(8, 4, 8, 4)
            self._layout.addWidget(label)
        else:
            for criterion in criteria:
                self._layout.addWidget(
                    self._make_row(criterion, entries_by_key)
                )

        self.adjustSize()
        self.show_below(anchor)

    def _make_row(
        self,
        criterion: FilterCriterion,
        entries_by_key: dict[str, FilterEntry],
    ) -> AYClickableRow:
        """Build one criterion row."""
        row = AYClickableRow(
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Popover,
            layout_spacing=4,
            layout_margin=0,
            hover_enabled=True,
            on_click=lambda c=criterion: self._on_row_clicked(c),
        )
        row.layout().setContentsMargins(4, 2, 4, 2)
        row.setMinimumHeight(self._ROW_HEIGHT)

        entry = entries_by_key.get(criterion.key)
        label = AYLabel(
            criterion_text(criterion),
            icon=entry.icon if entry is not None else "",
        )
        row.add_widget(label, stretch=1)

        remove_btn = AYButton(
            icon="close",
            icon_size=14,
            variant=AYButton.Variants.Row_Action,
            tooltip="Remove this filter",
        )
        # Reserve the button's space up front so revealing it on hover
        # cannot shuffle the row's contents.
        policy = remove_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        remove_btn.setSizePolicy(policy)
        remove_btn.clicked.connect(
            lambda _checked=False, c=criterion: self._on_remove_clicked(c)
        )
        # Parent before hiding: setVisible() on a parentless widget makes
        # Qt treat it as its own window, which steals activation from this
        # popup and closes it.
        row.add_widget(remove_btn)
        remove_btn.setVisible(False)

        row.installEventFilter(HoverReveal(remove_btn, row))
        RowHoverTracker(row).watch(remove_btn)
        return row

    def _on_row_clicked(self, criterion: FilterCriterion) -> None:
        self.close()
        self.edit_requested.emit(criterion)

    def _on_remove_clicked(self, criterion: FilterCriterion) -> None:
        # Left open on purpose: pruning filters usually means removing a
        # few. The bar closes it once nothing is left to list.
        self.remove_requested.emit(criterion)


# ---------------------------------------------------------------------------
# Main filter bar
# ---------------------------------------------------------------------------


class AYFilterBar(AYContainer):
    """Search and filter field showing the active criteria as badges.

    Picking a filter from its dropdown adds a criterion, clicking a badge
    edits it. The bar does not filter anything itself: its owner applies
    the criteria reported by :attr:`filters_changed`, e.g. with
    :func:`filter_values_match`. :class:`AYTableFilter` is the bar that
    applies them to a table model.

    Quick actions are buttons that toggle a flag filter with one click,
    placed next to the bar by its owner, see :meth:`create_quick_action`.

    Args:
        filters: Filters offered by the dropdown.
        parent: Parent widget.
        values_getter: Values of a filter found in the data, offered after
            the options of its entry.
        placeholder: Text of the bar without criteria.
        search_key: Key of a text filter that typed text is searched
            with, offered as the first option of the dropdown.
        shortcut: Key sequence that opens the dropdown, e.g. "Ctrl+F".
            Only one bar of a window should have it.
        compact: Badges show the icon of their filter with the values
            only, to fit narrow panels.

    Signals:
        filters_changed: Emitted after any criteria change.
                         Passes the current list of FilterCriterion.
    """

    filters_changed = Signal(list)  # list[FilterCriterion]

    def __init__(
        self,
        filters: list[FilterEntry] | None = None,
        parent: QWidget | None = None,
        values_getter: ValuesGetter | None = None,
        placeholder: str = "Filter",
        search_key: str | None = None,
        shortcut: str | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(
            parent=parent,
            layout=AYContainer.Layout.HBox,
            variant=AYContainer.Variants.Low_Framed_Thin,
            layout_margin=4,
            hover_enabled=True,
        )
        # Room before the search icon, as in the field of the frontend
        self._layout.setContentsMargins(8, 4, 4, 4)
        self._compact = compact
        self.setFixedHeight(32)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )

        self._filters = list(filters or [])
        self._placeholder = placeholder
        self._criteria: list[FilterCriterion] = []
        self._editing_criterion: FilterCriterion | None = None
        self._quick_actions: dict[str, AYButton] = {}

        # Shared dropdown instance (reused across open calls)
        self._dropdown = _FilterDropdown(
            values_getter,
            self,
            filters=self._filters,
            search_key=search_key,
        )
        self._dropdown.criterion_ready.connect(self._on_criterion_ready)

        # Reachable list of the criteria, for the ones the bar clips.
        self._criteria_popup = _CriterionListPopup(self)
        self._criteria_popup.edit_requested.connect(self._on_badge_edit)
        self._criteria_popup.remove_requested.connect(self._on_badge_remove)

        # search button - always visible, opens empty dropdown for new
        # criterion
        self._search_btn = AYButton(
            icon="search",
            variant=AYButton.Variants.Nav_Small,
        )
        self._search_btn.setFixedSize(24, 24)
        self._search_btn.clicked.connect(self._open_filter_dropdown)
        self.add_widget(self._search_btn)
        if shortcut:
            self._filter_shortcut = QShortcut(QKeySequence(shortcut), self)
            self._filter_shortcut.activated.connect(
                self._open_filter_dropdown
            )

        # main container for criteria badges
        self._criteria_container = AYHBoxLayout(spacing=4, margin=0)
        self.add_layout(self._criteria_container, stretch=1)

        self._rebuild_bar()

    def minimumSizeHint(self) -> QSize:
        """Keep badge widths from increasing the containing UI minimum."""
        return QSize(self._search_btn.width() + 100, self.height())

    def _open_filter_dropdown(self) -> None:
        """Open the filter dropdown for a new criterion."""
        self._editing_criterion = None
        self._dropdown.open_for_new(self)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_criteria(self) -> list[FilterCriterion]:
        """Return a copy of the currently active filter criteria.

        Returns:
            A new list of :class:`FilterCriterion` instances.
        """
        return list(self._criteria)

    def set_active_criteria(self, criteria: list[FilterCriterion]) -> None:
        """Replace the active filter criteria and refresh the bar.

        Args:
            criteria: New criteria to apply.  An empty list clears the
                filter bar.
        """
        self._criteria = list(criteria)
        filter_keys = {entry.key for entry in self._filters}
        for criterion in self._criteria:
            if criterion.key in filter_keys:
                criterion.attribute_label = self._get_criterion_label(
                    criterion.key
                )
        self._editing_criterion = None
        self._rebuild_bar()
        self._on_criteria_changed()

    def set_filters(
        self,
        filters: list[FilterEntry],
        retain_unavailable_criteria: bool = True,
    ) -> None:
        """Replace available filters and optionally prune stale criteria."""
        self._filters = list(filters)
        self._dropdown.set_filters(self._filters)
        if retain_unavailable_criteria:
            return

        available_keys = self._get_available_filter_keys()
        criteria = [
            item for item in self._criteria
            if item.key in available_keys
        ]
        if criteria == self._criteria:
            return
        self._criteria = criteria
        self._rebuild_bar()
        self._on_criteria_changed()

    def set_filter_entry_values(
        self,
        key: str,
        values: list[str | ValueOption],
    ) -> None:
        """Update the fixed values offered by a filter entry."""
        for entry in self._filters:
            if entry.key == key:
                entry.options = list(values)
                return

    def set_column_filter_values(
        self,
        values: dict[str, list[str | ValueOption]],
    ) -> None:
        """Set project-wide values offered for regular column filters."""
        self._dropdown.set_column_values(values)

    def create_quick_action(
        self,
        key: str,
        icon: str,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> AYButton:
        """Create a button toggling a flag filter of the bar.

        The button is checked while the filter is active. It is not part
        of the bar, the owner places it, e.g. next to the bar as the
        frontend does.

        Args:
            key: Key of a filter entry that is a flag.
            icon: Material symbol of the button.
            tooltip: Tooltip of the button.
            parent: Parent widget of the button.

        Returns:
            The button, e.g. to show a count with its text.
        """
        # Filled, as the buttons next to the field of the frontend
        button = AYButton(
            icon=icon,
            icon_size=18,
            variant=AYButton.Variants.Surface,
            checkable=True,
            tooltip=tooltip,
            parent=parent,
        )
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setFixedHeight(self.minimumHeight())
        button.setMinimumWidth(self.minimumHeight())
        button.clicked.connect(
            lambda _checked=False, k=key: self._toggle_flag(k)
        )
        self._quick_actions[key] = button
        self._update_quick_actions()
        return button

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Open the add-filter menu when unused bar space is clicked."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._open_filter_dropdown()
        super().mousePressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Open the list of active criteria."""
        self._criteria_popup.show_for(
            self._criteria,
            {entry.key: entry for entry in self._filters},
            self,
        )
        event.accept()

    # ------------------------------------------------------------------
    # Overridable hooks
    # ------------------------------------------------------------------

    def _on_criteria_changed(self) -> None:
        """Called after the criteria changed, reports them."""
        self.filters_changed.emit(list(self._criteria))

    def _get_available_filter_keys(self) -> set[str]:
        """Keys of the criteria kept when the filters are replaced."""
        return {item.key for item in self._filters}

    def _update_tooltip(self) -> None:
        """Describe every active criterion, one per line.

        Reads the way the criteria combine, which the badges cannot show
        once they overflow::

            Version: Latest
            and Product Base Type: render
        """
        if not self._criteria:
            self.setToolTip("No active filters")
            return
        lines = [
            ("" if index == 0 else "and ") + criterion_text(criterion)
            for index, criterion in enumerate(self._criteria)
        ]
        self.setToolTip("\n".join(lines))

    # ------------------------------------------------------------------
    # Bar management
    # ------------------------------------------------------------------

    def _rebuild_bar(self) -> None:
        """Clear and repopulate the bar with current criteria."""
        self._criteria_container.clear()
        self._update_tooltip()
        self._update_quick_actions()

        if not self._criteria:
            empty_btn = AYButton(
                self._placeholder,
                variant=AYButton.Variants.Table_Filter,
                label_alignment=Qt.AlignmentFlag.AlignLeft,
                fixed_width=False,
            )
            empty_btn.clicked.connect(self._open_filter_dropdown)
            self._criteria_container.addWidget(empty_btn)
            return

        icons = {entry.key: entry.icon for entry in self._filters}
        options_by_key = self._dropdown.get_value_options()
        for i, criterion in enumerate(self._criteria):
            if i > 0 and not self._compact:
                sep = AYLabel("and", dim=True)
                sep.setContentsMargins(2, 0, 2, 0)
                sep.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
                self._criteria_container.addWidget(sep)

            badge = _CriterionBadge(
                criterion,
                icon=icons.get(criterion.key) if self._compact else None,
                options=options_by_key.get(criterion.key),
            )
            badge.edit_requested.connect(self._on_badge_edit)
            badge.remove_requested.connect(self._on_badge_remove)
            self._criteria_container.addWidget(badge)

        # "+" button to add another criterion
        add_btn = AYButton(
            icon="add",
            variant=AYButton.Variants.Nav_Small,
        )
        add_btn.setFixedSize(24, 24)
        add_btn.clicked.connect(self._open_filter_dropdown)
        self._criteria_container.addWidget(add_btn)

        self._criteria_container.addStretch()

    def _update_quick_actions(self) -> None:
        active_keys = {criterion.key for criterion in self._criteria}
        for key, button in self._quick_actions.items():
            button.setChecked(key in active_keys)

    # ------------------------------------------------------------------
    # Criterion handlers
    # ------------------------------------------------------------------

    def _get_criterion_label(self, key: str) -> str:
        """Return the qualified label shown for an active criterion."""
        entry = next(
            (item for item in self._filters if item.key == key),
            None,
        )
        if entry is None:
            return key
        if entry.entity == "Other" or entry.label.startswith(entry.entity):
            return entry.label
        return f"{entry.entity} {entry.label}"

    def _toggle_flag(self, key: str) -> None:
        """Add the criterion of a flag filter, or remove it."""
        criteria = [c for c in self._criteria if c.key != key]
        if len(criteria) == len(self._criteria):
            criteria.append(
                FilterCriterion(
                    key=key,
                    attribute_label=self._get_criterion_label(key),
                    values=[FLAG_VALUE],
                )
            )
        self.set_active_criteria(criteria)

    def _on_criterion_ready(
        self,
        key: str,
        values: list[str],
        use_substring: bool,
        exclude: bool,
    ) -> None:
        criterion_label = self._get_criterion_label(key)
        if not values:
            # Empty apply — remove existing criterion for this key if any
            self._criteria = [c for c in self._criteria if c.key != key]
        elif self._editing_criterion is not None:
            # Update in-place
            self._editing_criterion.values = values
            self._editing_criterion.use_substring = use_substring
            self._editing_criterion.exclude = exclude
            self._editing_criterion.attribute_label = criterion_label
        else:
            # Check if criterion for this key already exists
            existing = next((c for c in self._criteria if c.key == key), None)
            if existing:
                existing.values = values
                existing.use_substring = use_substring
                existing.exclude = exclude
                existing.attribute_label = criterion_label
            else:
                self._criteria.append(
                    FilterCriterion(
                        key=key,
                        attribute_label=criterion_label,
                        values=values,
                        use_substring=use_substring,
                        exclude=exclude,
                    )
                )

        self._editing_criterion = None
        self._rebuild_bar()
        self._on_criteria_changed()

    def _on_badge_edit(self, criterion: FilterCriterion) -> None:
        self._editing_criterion = criterion
        self._dropdown.open_for_edit(criterion, self)

    def _on_badge_remove(self, criterion: FilterCriterion) -> None:
        self._criteria = [c for c in self._criteria if c is not criterion]
        self._rebuild_bar()
        self._on_criteria_changed()
        self._refresh_criteria_popup()

    def _refresh_criteria_popup(self) -> None:
        """Keep an open criteria list in step after a removal.

        Removing one of several is usually part of pruning a few, so the
        popup stays up and simply re-lists what is left; it closes only
        once there is nothing left to show.
        """
        if not self._criteria_popup.isVisible():
            return
        if not self._criteria:
            self._criteria_popup.close()
            return
        self._criteria_popup.show_for(
            self._criteria,
            {entry.key: entry for entry in self._filters},
            self,
        )


class AYTableFilter(AYFilterBar):
    """Filter bar bound to a PaginatedTableModel.

    Applies the criteria via an internal ``AYTableFilterProxyModel``,
    and offers the values found in the loaded rows of a column.

    Typical usage::

        filter_bar = AYTableFilter(model=source_model)
        table.setModel(filter_bar.filter_model)
        layout.addWidget(filter_bar)
        layout.addWidget(table)

    Signals:
        filters_changed: Emitted after any criteria change.
                         Passes the current list of FilterCriterion.
    """

    def __init__(
        self,
        model: PaginatedTableModel,
        parent: QWidget | None = None,
        extra_filters: list[FilterEntry] | None = None,
        filters: list[FilterEntry] | None = None,
        filter_locally: bool = True,
        local_filter_keys: set[str] | None = None,
    ) -> None:
        if filters is not None:
            filters = list(filters)
        else:
            filters = [
                FilterEntry(
                    key=column.key,
                    label=column.label,
                    options=[],
                    icon=column.icon,
                    entity=column.entity,
                )
                for column in model.columns
                if column.filterable
            ]
        if extra_filters:
            filters.extend(extra_filters)

        self._model = model
        self._filter_locally = filter_locally
        self._local_filter_keys = set(local_filter_keys or set())
        self._filter_columns = list(model.columns)

        # Proxy model wraps the source model
        self._proxy = AYTableFilterProxyModel()
        self._proxy.setSourceModel(model)
        self._proxy.set_row_value_getter(self._get_row_value)
        self._proxy.set_tree_state_getters(
            self._is_tree_mode,
            self._has_unloaded_children,
        )

        super().__init__(
            filters,
            parent=parent,
            values_getter=model.get_distinct_values,
            shortcut="Ctrl+F",
        )
        self.setObjectName("AYTableFilter")
        self._proxy.setParent(self)

        # Force a full re-scan whenever new rows are loaded, but only in
        # tree mode. There a parent folder can be tentatively accepted
        # while its children are still unloaded (see
        # `AYTableFilterProxyModel.filterAcceptsRow`); once children
        # arrive that parent's real verdict can only be resolved by
        # re-running the filter. `QSortFilterProxyModel` already runs
        # `filterAcceptsRow` automatically for every newly inserted row on
        # its own, and again for a row whose `dataChanged` fires, so in
        # flat mode - where a leaf row's verdict depends only on its own
        # (already-enriched) data - forcing a full O(loaded rows) re-scan
        # on every page is pure waste. That waste compounds badly with a
        # local (client-side-only) filter: matches can be rare, pages keep
        # arriving, and each re-scan gets more expensive than the last.
        # Debounced for the tree-mode case, so a burst of pages arriving
        # in quick succession triggers one re-scan instead of one per page.
        self._refresh_filter_timer = QTimer(self)
        self._refresh_filter_timer.setSingleShot(True)
        self._refresh_filter_timer.setInterval(60)
        self._refresh_filter_timer.timeout.connect(self._proxy.refresh_filter)

        def _on_source_rows_inserted(*_args: Any) -> None:
            if self._is_tree_mode():
                self._refresh_filter_timer.start()

        model.rowsInserted.connect(_on_source_rows_inserted)

    def _get_row_value(self, index: QModelIndex, key: str) -> Any:
        """Return an extra filter value for a source-model row."""
        node = index.internalPointer()
        return getattr(node, "row_data", {}).get(key)

    def _is_tree_mode(self) -> bool:
        """Return whether the source model currently represents a tree."""
        return bool(getattr(self._model, "_tree_mode", False))

    @staticmethod
    def _has_unloaded_children(index: QModelIndex) -> bool:
        """Return whether a tree row has children that are not loaded."""
        node = index.internalPointer()
        return bool(
            node is not None
            and getattr(node, "row_has_children", False)
            and not getattr(node, "children_loaded", True)
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def filter_model(self) -> AYTableFilterProxyModel:
        """Return the proxy model to set on the view."""
        return self._proxy

    def set_columns(self, columns: list[TableColumn]) -> None:
        """Update the source columns used for local filtering."""
        self._filter_columns = list(columns)
        self._update_proxy()

    def set_local_filter_keys(self, keys: set[str]) -> None:
        """Set criteria that should always be evaluated by the proxy."""
        normalized = set(keys)
        if self._local_filter_keys == normalized:
            return
        self._local_filter_keys = normalized
        self._update_proxy()

    def _on_criteria_changed(self) -> None:
        self._update_proxy()

    def _get_available_filter_keys(self) -> set[str]:
        available_keys = super()._get_available_filter_keys()
        available_keys.update(column.key for column in self._filter_columns)
        return available_keys

    def _update_proxy(self) -> None:
        if self._filter_locally:
            criteria = self._criteria
        else:
            criteria = [
                item
                for item in self._criteria
                if item.key in self._local_filter_keys
            ]
        self._proxy.set_criteria(
            criteria,
            self._filter_columns,
            self._filters,
        )
        self.filters_changed.emit(list(self._criteria))
