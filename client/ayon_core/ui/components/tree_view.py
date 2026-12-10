"""AYTreeView component module."""

from __future__ import annotations

from qtpy.QtCore import (
    QAbstractItemModel,
    QAbstractProxyModel,
    QEvent,
    QItemSelection,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
    QPoint,
)
from qtpy.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
)
from qtpy.QtWidgets import (
    QStyle,
    QStyledItemDelegate,
    QStyleOption,
    QStyleOptionViewItem,
    QTreeView,
    QWidget,
)

from ..drawers import enum_to_str
from ..style_types import StyleData, get_ayon_style
from ..variants import QTreeViewVariants
from .scroll_area import AYScrollBar
from .skeleton import AYSkeletonLoader
from .style_mixin import StyleMixin
from .header_view import AYHeaderView


class AYTreeView(StyleMixin, QTreeView):
    """AYON-styled tree view.

    Fully self-contained: uses AYONStyle for all painting, a custom
    item delegate that draws directly bypassing any parent QSS, and
    AYScrollBar instances for scrollbars.

    The view shows an animated skeleton placeholder (`AYSkeletonLoader`)
    while its model is loading and has no rows to show yet. A model opts
    in by exposing a ``loading_changed = Signal(bool)`` signal and,
    optionally, an ``is_loading() -> bool`` method. The model is found
    automatically when set with ``setModel``, also through proxy models.
    Loading state can be also set manually with ``set_loading``.

    Args:
        parent: Optional parent widget.
        variant: Visual style variant controlling background colour and
            item-state colours.
    """

    Variants = QTreeViewVariants
    selection_changed = Signal(QItemSelection, QItemSelection)
    double_clicked = Signal(QMouseEvent)

    def __init__(
        self,
        parent: QWidget | None = None,
        variant: QTreeViewVariants = QTreeViewVariants.Default,
    ) -> None:
        self._variant_str: str = variant.value

        super().__init__(parent)

        style = get_ayon_style()

        header = AYHeaderView(
            Qt.Orientation.Horizontal,
            parent=self,
            style_model=style.model,
            variant=self._variant_str,
        )
        self.setHeader(header)

        self.setStyle(style)

        # Self-contained: do not inherit parent background or stylesheet.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)

        # Viewport must also be opaque with our colour.
        self.viewport().setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground, False
        )
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.viewport().setMouseTracking(True)
        self.viewport().installEventFilter(self)
        self._mouse_pos: QPoint = QPoint(-1, -1)
        self._row_styles: dict[str, dict] | None = None
        self._sync_viewport_palette()

        # Custom item delegate — paints items directly, avoids QSS.
        delegate = TreeViewItemDelegate(
            parent=self,
            style_model=style.model,
            variant=self._variant_str,
        )
        self.setItemDelegate(delegate)

        # Styled scrollbars.
        vsb = AYScrollBar(Qt.Orientation.Vertical, self)
        self.setVerticalScrollBar(vsb)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        hsb = AYScrollBar(Qt.Orientation.Horizontal, self)
        self.setHorizontalScrollBar(hsb)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        # No header — single-column hierarchical browser.

        # Indentation from style data.
        tv_style = style.model.get_style("QTreeView", self._variant_str)
        self.setIndentation(int(tv_style.get("indent", 20)))

        # Selection behaviour.
        self.setSelectionMode(QTreeView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QTreeView.SelectionBehavior.SelectRows)

        # No default frame — drawn manually in paintEvent.
        self.setFrameShape(QTreeView.Shape.NoFrame)

        # Loading placeholder, created lazily when first needed.
        self._skeleton: AYSkeletonLoader | None = None
        self._skeleton_delay: int = 80
        self._loading: bool = False
        self._loading_model: QAbstractItemModel | None = None

    def setModel(self, model: QAbstractItemModel | None) -> None:
        """Set model and connect to its loading state if it has one.

        Args:
            model: Model to show, can be a proxy model.
        """
        self._disconnect_loading_model()
        super().setModel(model)
        self._connect_loading_model(model)

    def is_loading(self) -> bool:
        """Whether the view is in loading state.

        Returns:
            bool: True if the view's data are loading.
        """
        return self._loading

    def set_loading(self, loading: bool) -> None:
        """Show animated placeholder rows while data are loading.

        The placeholder shows only when the model has no rows, a refresh
        of visible rows happens in place. Called automatically when
        the model has ``loading_changed`` signal.

        Args:
            loading: Whether the model is loading data.
        """
        self._loading = loading
        self._update_skeleton()

    def set_loading_delay(self, delay: int) -> None:
        """Delay before the loading placeholder appears.

        Loads finishing sooner never show the placeholder.

        Args:
            delay: Delay in milliseconds.
        """
        self._skeleton_delay = delay
        if self._skeleton is not None:
            self._skeleton.set_show_delay(delay)

    def _update_skeleton(self) -> None:
        show = self._loading
        if show:
            model = self._loading_model or self.model()
            show = model is None or model.rowCount() == 0

        if self._skeleton is None:
            if not show:
                return
            self._skeleton = AYSkeletonLoader(
                self,
                variant=QTreeViewVariants(self._variant_str),
                show_delay=self._skeleton_delay,
            )
        self._skeleton.set_loading(show)

    def _on_loading_model_rows_changed(self, *args) -> None:
        # Rows appeared or were removed while loading
        if self._loading:
            self._update_skeleton()

    @staticmethod
    def _find_loading_model(
        model: QAbstractItemModel | None,
    ) -> QAbstractItemModel | None:
        """Find model with 'loading_changed' signal, look through proxies.

        Args:
            model: Model set to the view.

        Returns:
            QAbstractItemModel | None: Model reporting its loading state.
        """
        while model is not None:
            if hasattr(model, "loading_changed"):
                return model
            if not isinstance(model, QAbstractProxyModel):
                break
            model = model.sourceModel()
        return None

    def _connect_loading_model(
        self, model: QAbstractItemModel | None
    ) -> None:
        loading_model = self._find_loading_model(model)
        self._loading_model = loading_model
        if loading_model is None:
            self.set_loading(False)
            return

        loading_model.loading_changed.connect(self.set_loading)
        for signal in self._loading_model_row_signals(loading_model):
            signal.connect(self._on_loading_model_rows_changed)

        is_loading = getattr(loading_model, "is_loading", None)
        self.set_loading(bool(is_loading()) if is_loading else False)

    def _disconnect_loading_model(self) -> None:
        loading_model, self._loading_model = self._loading_model, None
        if loading_model is None:
            return
        try:
            loading_model.loading_changed.disconnect(self.set_loading)
            for signal in self._loading_model_row_signals(loading_model):
                signal.disconnect(self._on_loading_model_rows_changed)
        except (RuntimeError, TypeError):
            # Model was already deleted or signals were not connected
            pass

    @staticmethod
    def _loading_model_row_signals(model: QAbstractItemModel) -> list:
        return [
            model.rowsInserted,
            model.rowsRemoved,
            model.modelReset,
            model.layoutChanged,
        ]

    def _sync_viewport_palette(self) -> None:
        """Apply the variant background colour to the viewport palette."""
        style = get_ayon_style()
        tv_style = style.model.get_style("QTreeView", self._variant_str)
        bg = QColor(tv_style.get("background-color", "#252a31"))
        p = self.viewport().palette()
        p.setColor(QPalette.ColorRole.Base, bg)
        p.setColor(QPalette.ColorRole.Window, bg)
        self.viewport().setPalette(p)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the outer container background before the items.

        Args:
            event: The paint event.
        """
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        style = get_ayon_style()
        tv_style = style.model.get_style("QTreeView", self._variant_str)
        bg = QColor(tv_style.get("background-color", "#252a31"))
        painter.fillRect(self.viewport().rect(), bg)
        painter.end()

        # Let QTreeView draw its items on top.
        super().paintEvent(event)

    def _get_row_styles(self) -> dict[str, dict]:
        """Return the row style of each state, resolved once."""
        if self._row_styles is None:
            self._row_styles = get_ayon_style().model.get_styles(
                "QTreeView",
                self._variant_str,
                ["base", "hover", "selected", "selected-hover"],
            )
        return self._row_styles

    @property
    def paints_row_background(self) -> bool:
        """Whether the view paints hovered and selected rows itself.

        Rows are then rounded shapes across the whole row, so the item
        delegate and the branch indicators leave the background alone.
        """
        return bool(self._get_row_styles()["base"].get("row-radius"))

    def drawRow(self, painter, option, index) -> None:
        if self.paints_row_background and self.isEnabled():
            self._paint_row_background(painter, option.rect, index)
        super().drawRow(painter, option, index)

    def _paint_row_background(
        self, painter: QPainter, row_rect: QRect, index: QModelIndex
    ) -> None:
        """Paint the hovered or selected row as a rounded shape.

        Args:
            painter: Painter of the viewport.
            row_rect: Rectangle with the vertical position of the row.
            index: Index of the row.
        """
        selection_model = self.selectionModel()
        is_selected = (
            selection_model is not None and selection_model.isSelected(index)
        )
        hovered_idx = self.indexAt(self._mouse_pos)
        is_hovered = (
            self._get_index_rows(index)
            == self._get_index_rows(hovered_idx)
        )
        if is_selected and is_hovered:
            state = "selected-hover"
        elif is_selected:
            state = "selected"
        elif is_hovered:
            state = "hover"
        else:
            return

        styles = self._get_row_styles()
        base_style = styles["base"]
        margin_v, margin_h = base_style.get("row-margin", [0, 0])
        radius = base_style.get("row-radius", 0)
        rect = QRect(
            0, row_rect.y(), self.viewport().width(), row_rect.height()
        ).adjusted(margin_h, margin_v, -margin_h, -margin_v)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(styles[state]["background-color"]))
        painter.drawRoundedRect(QRectF(rect), radius, radius)
        painter.restore()

    def eventFilter(self, obj, event):
        if obj is self.viewport():
            if event.type() == QEvent.Type.MouseMove:
                self._mouse_pos = event.pos()
            elif event.type() == QEvent.Type.Leave:
                self._mouse_pos = QPoint(-1, -1)
        return super().eventFilter(obj, event)

    def drawBranches(self, painter, rect, index):
        """Draw branch indicators with AYONStyle directly.

        Bypasses ``self.style()`` because, when an application-level QSS is
        active, Qt wraps the widget's style in a ``QStyleSheetStyle`` proxy
        which would otherwise intercept ``PE_IndicatorBranch`` and apply
        QSS ``QTreeView::branch`` rules on top of (or instead of) ours.
        """
        style = get_ayon_style()  # the raw AYONStyle, never wrapped

        if self.paints_row_background:
            # Qt fills the branch area before this (with the highlight of
            #   a parent stylesheet), paint the row over it again.
            painter.save()
            painter.setClipRect(rect)
            painter.fillRect(
                rect,
                QColor(self._get_row_styles()["base"]["background-color"]),
            )
            if self.isEnabled():
                self._paint_row_background(painter, rect, index)
            painter.restore()

        opt = QStyleOption()
        opt.rect = rect
        opt.palette = self.palette()
        state = QStyle.StateFlag.State_Item
        if self.model() is not None and self.model().hasChildren(index):
            state |= QStyle.StateFlag.State_Children
        if self.isExpanded(index):
            state |= QStyle.StateFlag.State_Open
        if self.selectionModel().isSelected(index):
            state |= QStyle.StateFlag.State_Selected
        if self.isEnabled():
            state |= QStyle.StateFlag.State_Enabled

        # Row-level hover: is the cursor on the same row as `index`?
        hovered_idx = self.indexAt(self._mouse_pos)
        idx_rows = self._get_index_rows(index)
        if idx_rows == self._get_index_rows(hovered_idx):
            state |= QStyle.StateFlag.State_MouseOver

        opt.state = state

        # Call our drawer directly, not through self.style().
        style.drawers[
            enum_to_str(
                QStyle.PrimitiveElement,
                QStyle.PrimitiveElement.PE_IndicatorBranch,
                "QTreeView",
            )
        ](opt, painter, self)

    def _get_index_rows(self, index: QModelIndex) -> list[int]:
        """Return a list of row numbers from the given index to the root."""
        rows = []
        while index.isValid():
            rows.append(index.row())
            index = index.parent()
        return rows

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Emit double_clicked signal on double-click."""
        self.double_clicked.emit(event)
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        """Deselect all items when clicking in an empty area."""
        index = self.indexAt(event.pos())
        if not index.isValid():
            self.clearSelection()
            self.setCurrentIndex(self.rootIndex())
            return
        super().mousePressEvent(event)

    def selectionChanged(
        self,
        selected: QItemSelection,
        deselected: QItemSelection,
    ) -> None:
        """Override to emit a public signal on selection change.

        Args:
            selected: Newly selected items.
            deselected: Newly deselected items.
        """
        super().selectionChanged(selected, deselected)
        self.selection_changed.emit(selected, deselected)


class TreeViewItemDelegate(StyleMixin, QStyledItemDelegate):
    """Item delegate for AYTreeView that paints directly, bypassing QSS.

    Reads style data from the QTreeView style entry to draw item
    backgrounds (hover, selected) and text/icons.  The paint() method
    uses raw QPainter calls so that a parent-level QStyleSheet cannot
    intercept and override the colours.

    Args:
        parent: The parent widget (expected to be an AYTreeView instance).
        style_model: StyleData instance providing colour/dimension data.
        variant: The variant string used to look up the correct style.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        style_model: StyleData | None = None,
        variant: str = "default",
    ) -> None:
        super().__init__(parent)
        self._style_model = style_model
        self._variant_str = variant
        self._icon_cache: dict[str, QIcon] = {}
        self._styles_cache: dict[str, dict] | None = None

    def _tv_styles(self) -> dict[str, dict]:
        """Return *base*, *hover* and *selected* style dicts at once.

        Resolved once and kept: every state lookup deep-copies the style
        data, which is too costly to repeat for each painted row.  The
        underlying style data is loaded once per process, so the cached
        result never goes stale.
        """
        if self._styles_cache is None:
            if self._style_model is None:
                return {
                    "base": {},
                    "hover": {},
                    "selected": {},
                    "selected-hover": {},
                }
            self._styles_cache = self._style_model.get_styles(
                "QTreeView",
                self._variant_str,
                ["base", "hover", "selected", "selected-hover"],
            )
        return self._styles_cache

    def initStyleOption(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        """Initialize the style option with the default implementation, then
        override any properties needed for our custom painting.

        Args:
            option: The style option to initialize.
            index: The model index of the item.
        """
        super().initStyleOption(option, index)
        font = index.data(Qt.ItemDataRole.FontRole)
        option.font = QFont(font) if font is not None else self.font()
        option.fontMetrics = QFontMetrics(option.font)
        option.decorationAlignment = Qt.AlignmentFlag.AlignCenter
        option.displayAlignment = (
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QSize:
        """Return a fixed row height from the style data.

        Args:
            option: The style option for the item.
            index: The model index of the item.

        Returns:
            The size hint for the item.
        """
        sh = index.data(Qt.SizeHintRole)
        if sh is not None:
            return sh

        h = int(self._tv_styles()["base"].get("item-height", 28))
        return QSize(option.rect.width(), h)

    def _get_reserved_right_width(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> int:
        """Width on the right side of the item kept free of icon and text.

        Allows subclasses to paint additional content on the far right of
        the item without overlapping the text, which is elided earlier.

        Args:
            option: The initialized style option for the item.
            index: The model index of the item.

        Returns:
            Reserved width in pixels.
        """
        return 0

    @staticmethod
    def _paints_cell_background(widget: QWidget | None) -> bool:
        """Whether the item background is left to the delegate.

        A view painting rounded rows skips them while it is disabled,
        the background of a parent stylesheet would show through then.

        Args:
            widget: The view the item is painted in.

        Returns:
            True if the delegate should fill the item background.
        """
        return not (
            getattr(widget, "paints_row_background", False)
            and widget.isEnabled()
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        """Paint a tree-view item directly, bypassing QStyle completely.

        Args:
            painter: The QPainter to use.
            option: The style option for the item.
            index: The model index of the item.
        """
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        state = opt.state
        is_selected = bool(state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(state & QStyle.StateFlag.State_MouseOver)

        styles = self._tv_styles()
        base_style = styles["base"]
        colors_style = {}
        if is_selected and is_hovered:
            colors_style = styles["selected-hover"]
        elif is_selected:
            colors_style = styles["selected"]
        elif is_hovered:
            colors_style = styles["hover"]

        # --- bg and fg colors ------------------------------------------
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        if state & QStyle.StateFlag.State_Enabled:
            bg_color = QColor(colors_style.get(
                "background-color",
                base_style.get("background-color", "transparent")
            ))
            text_color = QColor(colors_style.get(
                "color",
                base_style.get("color", "#f4f5f5"),
            ))
            if foreground is not None and not is_selected:
                text_color = QBrush(foreground).color()
        else:
            # Use base colors for disabled state
            bg_color = QColor(
                base_style.get("background-color", "transparent")
            )
            text_color = QColor(base_style.get("color", "#f4f5f5"))
            if foreground is not None:
                text_color = QBrush(foreground).color()
            # - apply disabled opacity to text color
            text_color.setAlpha(
                int(
                    text_color.alpha()
                    * base_style.get("disabled-opacity", 0.5)
                )
            )

        font_weight = colors_style.get(
            "font-weight", base_style.get("font-weight")
        )
        if font_weight != base_style.get("font-weight"):
            font = QFont(opt.font)
            font.setWeight(QFont.Weight(font_weight))
            opt.font = font
            opt.fontMetrics = QFontMetrics(font)

        if self._paints_cell_background(opt.widget):
            painter.setBrush(QBrush(bg_color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(opt.rect)

        # --- icon + text layout ----------------------------------------
        item_padding = base_style.get("item-padding", [4, 8])
        icon_text_spacing = int(base_style.get("icon-text-spacing", 6))
        content_rect = QRect(opt.rect).adjusted(
            item_padding[1],
            item_padding[0],
            -item_padding[1],
            -item_padding[0],
        )
        view = opt.widget
        if getattr(view, "paints_row_background", False):
            # Content at the ends of the row stays inside the row shape
            margin_h = base_style.get("row-margin", [0, 0])[1]
            row_right = view.viewport().width() - 1 - margin_h
            content_rect.adjust(
                min(margin_h, max(0, margin_h - opt.rect.left())),
                0,
                -min(margin_h, max(0, opt.rect.right() - row_right)),
                0,
            )
        content_rect.setRight(
            content_rect.right() - self._get_reserved_right_width(opt, index)
        )

        icon = opt.icon
        icon_offset = 0
        content_left = content_rect.left()
        if not icon.isNull():
            icon_size = opt.decorationSize
            icon_rect = QRect(content_rect)
            icon_rect.setSize(icon_size)
            if opt.decorationAlignment & Qt.AlignmentFlag.AlignBottom:
                icon_rect.moveTop(
                    (content_rect.bottom() - icon_size.height()) + 1
                )
            elif opt.decorationAlignment & Qt.AlignmentFlag.AlignVCenter:
                icon_rect.moveTop(
                    (
                        content_rect.center().y() - (icon_size.height() // 2)
                    ) + 1
                )

            icon_offset = icon_rect.width()
            if opt.text:
                icon_offset += icon_text_spacing

            content_left = icon_rect.right() + icon_text_spacing
            mode = (
                QIcon.Mode.Normal
                if state & QStyle.StateFlag.State_Enabled
                else QIcon.Mode.Disabled
            )
            icon.paint(
                painter,
                icon_rect,
                opt.decorationAlignment,
                mode,
            )

        if opt.text:
            metrics = opt.fontMetrics
            bound = metrics.boundingRect(opt.text)

            content_width = icon_offset + bound.width()
            if content_width > content_rect.width():
                # Text is too long to fit in the available space, so elide it.
                metrics = opt.fontMetrics
                elided_text = metrics.elidedText(
                    opt.text,
                    opt.textElideMode,
                    content_rect.width() - icon_offset,
                )
                opt.text = elided_text

        if opt.text:
            text_rect = QRect(content_rect)
            text_rect.setLeft(content_left)
            painter.setPen(text_color)
            painter.setFont(opt.font)
            painter.drawText(
                text_rect,
                opt.displayAlignment,
                opt.text,
            )

        painter.restore()


class CenteredIconDelegate(TreeViewItemDelegate):
    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        state = opt.state
        is_selected = bool(state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(state & QStyle.StateFlag.State_MouseOver)

        styles = self._tv_styles()
        base_style = styles["base"]
        colors_style = {}
        if is_selected and is_hovered:
            colors_style = styles["selected-hover"]
        elif is_selected:
            colors_style = styles["selected"]
        elif is_hovered:
            colors_style = styles["hover"]

        # --- bg and fg colors ------------------------------------------
        if state & QStyle.StateFlag.State_Enabled:
            bg_color = QColor(colors_style.get(
                "background-color",
                base_style.get("background-color", "transparent")
            ))
        else:
            # Use base colors for disabled state
            bg_color = QColor(
                base_style.get("background-color", "transparent")
            )

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._paints_cell_background(opt.widget):
            painter.setBrush(QBrush(bg_color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(opt.rect)

        icon = opt.icon
        if icon.isNull():
            painter.restore()
            return

        item_padding = base_style.get("item-padding", [4, 8])
        content_rect = QRect(opt.rect).adjusted(
            item_padding[1],
            item_padding[0],
            -item_padding[1],
            -item_padding[0],
        )
        icon_rect = QRect(content_rect)
        icon_rect.setSize(opt.decorationSize)
        icon_rect.moveCenter(content_rect.center())
        icon.paint(painter, icon_rect, Qt.AlignmentFlag.AlignCenter)
        painter.restore()


# =============================================================================
# __main__ - visual test harness
# =============================================================================


if __name__ == "__main__":
    from qtpy import QtWidgets

    from qtmaterialsymbols import get_icon  # type: ignore  # noqa: F401

    from ..tester import Style, test

    def _build() -> QtWidgets.QWidget:
        """Show one AYTreeView per variant with lazy-loaded fake data."""
        from .layouts import AYVBoxLayout
        from .tree_model import PRODUCTS_TEST_DATA, LazyTreeModel, TreeNode

        def fetch_children(
            parent_id: str | None,
        ) -> list[TreeNode]:
            print(f"fetching children of {parent_id}")
            return PRODUCTS_TEST_DATA.get(parent_id, [])

        # ----------------------------------------------------------

        container = QtWidgets.QWidget()
        root_lyt = AYVBoxLayout(container, margin=8, spacing=8)

        for variant in AYTreeView.Variants:
            label = QtWidgets.QLabel(f"variant: {variant.value}")
            label.setFixedHeight(20)
            root_lyt.addWidget(label)

            tv = AYTreeView(variant=variant)
            tv.setModel(LazyTreeModel(fetch_children=fetch_children))
            tv.setMinimumHeight(160)
            root_lyt.addWidget(tv)

            tv.selection_changed.connect(
                lambda selected, deselected, tv=tv: print(
                    "selection changed: "
                    f"Selected {[i.data() for i in selected.indexes()]} "
                    "and deselected "
                    f"{[i.data() for i in deselected.indexes()]}) "
                    "(full selection: "
                    f"{[i.data() for i in tv.selectedIndexes()]})"
                )
            )

        container.setMinimumWidth(360)
        return container

    test(_build, style=Style.AyonStyleOverCSS)
