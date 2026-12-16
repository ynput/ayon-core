from __future__ import annotations

import re
import collections
import typing

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core.pipeline.create import (
    PRODUCT_NAME_ALLOWED_SYMBOLS,
    PRE_CREATE_THUMBNAIL_KEY,
    DEFAULT_VARIANT_VALUE,
    TaskNotSetError,
    TemplateFillError,
)

from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.tools.publisher.constants import (
    VARIANT_TOOLTIP,
    CREATOR_IDENTIFIER_ROLE,
    PRODUCT_TYPE_ROLE,
    PRODUCT_BASE_TYPE_ROLE,
    CREATOR_THUMBNAIL_ENABLED_ROLE,
    CREATOR_SORT_ROLE,
)
from ayon_core.tools.utils import HintedLineEdit, MarkdownLabel
from ayon_core.ui.components import (
    AYButton,
    AYContainer,
    AYLabel,
    AYTreeView,
)

from .thumbnail_widget import IDENTITY_THUMBNAIL_SIZE, ThumbnailWidget
from .widgets import (
    IconValuePixmapLabel,
    CreateBtn,
    SectionWidget,
    get_creator_qt_icon,
)
from .create_context_widgets import CreateContextWidget
from .precreate_widget import PreCreateWidget
from .product_attributes import align_attr_label, setup_attr_grid_layout

if typing.TYPE_CHECKING:
    from ayon_core.tools.publisher.abstract import CreatorItem


class CreatorTitleWidget(QtWidgets.QWidget):
    """Label and product type of selected creator.

    ┌───────────────────────────────────────────┐
    │ <icon> Creator label  [type]              │
    └───────────────────────────────────────────┘
    """
    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent=parent)

        icon_widget = IconValuePixmapLabel(None, self)
        icon_widget.setObjectName("ProductTypeIconLabel")
        title_label = AYLabel(
            parent=self,
            bold=True,
            rel_text_size=3,
            elide_mode=QtCore.Qt.ElideRight,
        )
        type_label = AYLabel(
            parent=self,
            variant=AYLabel.Variants.Entity_Label,
            rel_text_size=-1,
        )
        type_label.setVisible(False)

        # Same height as other title rows to align lists below them
        self.setFixedHeight(SectionWidget.title_height)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(icon_widget, 0)
        layout.addWidget(title_label, 0)
        layout.addWidget(type_label, 0)
        layout.addStretch(1)

        self._icon_widget = icon_widget
        self._title_label = title_label
        self._type_label = type_label

    def set_creator_item(
        self,
        creator_item: CreatorItem | None = None,
        product_type: str | None = None,
    ) -> None:
        if not creator_item:
            self._icon_widget.set_icon_def(None)
            self._title_label.setText("")
            self._type_label.setVisible(False)
            return

        label = next(
            (
                ui_item.label
                for ui_item in creator_item.ui_items
                if ui_item.product_type == product_type
            ),
            creator_item.label,
        )
        product_base_type = creator_item.product_base_type
        type_text = product_type or product_base_type or ""
        if product_type and product_base_type not in (None, product_type):
            type_text = f"{product_type} ({product_base_type})"
        self._icon_widget.set_icon_def(get_creator_qt_icon(creator_item.icon))
        self._title_label.setText(label)
        self._type_label.setText(type_text)
        self._type_label.setVisible(bool(type_text))


class CreatorShortDescWidget(QtWidgets.QWidget):
    """Short description of selected creator next to thumbnail.

    Hidden when the creator has no description and does not allow thumbnail.

    Short description ┌───────────┐
                      │ Thumbnail │
                      └───────────┘
    """
    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent=parent)

        description_label = MarkdownLabel(self)
        description_label.setAlignment(
            QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft
        )

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(12)
        layout.addWidget(description_label, 1)

        self._layout = layout
        self._description_label = description_label
        self._thumbnail_widget = None

    def set_thumbnail_widget(self, widget: QtWidgets.QWidget) -> None:
        """Show thumbnail widget on the right side of description."""
        self._layout.addWidget(
            widget, 0, QtCore.Qt.AlignTop | QtCore.Qt.AlignRight
        )
        self._thumbnail_widget = widget

    def set_creator_item(self, creator_item: CreatorItem | None) -> None:
        description = ""
        allow_thumbnail = False
        if creator_item:
            description = creator_item.description or ""
            allow_thumbnail = creator_item.create_allow_thumbnail
        self._description_label.setText(description)
        self._description_label.setVisible(bool(description))
        if self._thumbnail_widget is not None:
            self._thumbnail_widget.setVisible(allow_thumbnail)
        self.setVisible(bool(description) or allow_thumbnail)


class CreatorsProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.setSortCaseSensitivity(QtCore.Qt.CaseInsensitive)

    def lessThan(self, left, right):
        l_show_order = left.data(CREATOR_SORT_ROLE)
        r_show_order = right.data(CREATOR_SORT_ROLE)
        if l_show_order == r_show_order:
            return super().lessThan(left, right)
        return l_show_order < r_show_order


class CreateWidget(QtWidgets.QWidget):
    # Global position above which the guide should be shown
    help_requested = QtCore.Signal(QtCore.QPoint)

    def __init__(
        self,
        controller: AbstractPublisherFrontend,
        parent: QtWidgets.QWidget,
    ) -> None:
        super().__init__(parent)

        self._controller: AbstractPublisherFrontend = controller

        self._folder_path = None
        self._product_names = None
        self._selected_creator_identifier = None
        self._selected_product_type = None

        self._prereq_available = False

        name_pattern = f"^[{PRODUCT_NAME_ALLOWED_SYMBOLS}]*$"
        self._name_pattern = name_pattern
        self._compiled_name_pattern = re.compile(name_pattern)

        main_splitter_widget = QtWidgets.QSplitter(self)
        main_splitter_widget.setHandleWidth(2)

        context_widget = CreateContextWidget(controller, main_splitter_widget)

        # --- Creators view ---
        # Title of selected creator is above product types and its settings
        creators_widget = QtWidgets.QWidget(main_splitter_widget)
        creator_title_widget = CreatorTitleWidget(creators_widget)
        creators_splitter = QtWidgets.QSplitter(creators_widget)
        creators_splitter.setHandleWidth(2)

        creators_view = AYTreeView(
            creators_splitter, variant=AYTreeView.Variants.Dark_Header
        )
        creators_view.setIndentation(0)
        creators_view.setSelectionMode(
            AYTreeView.SelectionMode.SingleSelection
        )
        creators_model = QtGui.QStandardItemModel()
        creators_model.setHorizontalHeaderLabels(["Product type"])
        creators_sort_model = CreatorsProxyModel()
        creators_sort_model.setSourceModel(creators_model)
        creators_view.setModel(creators_sort_model)

        # --- Creator attr defs ---
        creators_attrs_widget = AYContainer(
            creators_splitter,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low_Raised,
            layout_spacing=8,
        )
        creators_attrs_widget.setObjectName("PublisherPanel")

        # Identity - thumbnail, product type, product name and description
        creator_short_desc_widget = CreatorShortDescWidget(
            creators_attrs_widget
        )
        thumbnail_widget = ThumbnailWidget(
            controller, creator_short_desc_widget
        )
        thumbnail_widget.setFixedSize(*IDENTITY_THUMBNAIL_SIZE)
        thumbnail_widget.set_buttons_on_hover(True)
        creator_short_desc_widget.set_thumbnail_widget(thumbnail_widget)

        # Same columns as create settings below
        product_variant_widget = QtWidgets.QWidget(creators_attrs_widget)
        variant_label = AYLabel(
            "Variant", parent=product_variant_widget, dim=True
        )
        variant_widget = HintedLineEdit(parent=product_variant_widget)
        variant_widget.set_text_widget_object_name("VariantInput")
        variant_widget.setToolTip(VARIANT_TOOLTIP)

        # Product name may be unresolved, e.g. when task is missing
        product_name_title = AYLabel(
            "Product name", parent=product_variant_widget, dim=True
        )
        product_name_input = AYLabel(
            parent=product_variant_widget,
            elide_mode=QtCore.Qt.ElideRight,
        )
        product_name_hint = AYLabel(
            parent=product_variant_widget,
            dim=True,
            elide_mode=QtCore.Qt.ElideRight,
        )

        product_variant_layout = QtWidgets.QGridLayout(product_variant_widget)
        setup_attr_grid_layout(product_variant_layout)
        for row, (label_widget, widget) in enumerate((
            (variant_label, variant_widget),
            (product_name_title, product_name_input),
        )):
            align_attr_label(label_widget)
            product_variant_layout.addWidget(label_widget, row, 0)
            product_variant_layout.addWidget(widget, row, 1)
        product_variant_layout.addWidget(product_name_hint, 1, 1)

        # Precreate attributes widget
        pre_create_widget = PreCreateWidget(controller, creators_attrs_widget)

        # Guide and create button
        create_btn_wrapper = QtWidgets.QWidget(creators_attrs_widget)
        help_btn = AYButton(
            "Guide",
            create_btn_wrapper,
            variant=AYButton.Variants.Text,
            icon="menu_book",
            tooltip="Show the guide of this product type",
        )
        help_btn.setVisible(False)
        create_btn = CreateBtn(create_btn_wrapper)
        create_btn.setEnabled(False)

        create_btn_wrap_layout = QtWidgets.QHBoxLayout(create_btn_wrapper)
        create_btn_wrap_layout.setSpacing(6)
        create_btn_wrap_layout.setContentsMargins(0, 0, 0, 0)
        create_btn_wrap_layout.addWidget(help_btn, 0)
        create_btn_wrap_layout.addStretch(1)
        create_btn_wrap_layout.addWidget(create_btn, 0)

        creators_attrs_layout = creators_attrs_widget.layout()
        creators_attrs_layout.setContentsMargins(12, 12, 12, 12)
        creators_attrs_layout.addWidget(creator_short_desc_widget, 0)
        creators_attrs_layout.addWidget(product_variant_widget, 0)
        creators_attrs_layout.addSpacing(4)
        creators_attrs_layout.addWidget(pre_create_widget, 1)
        creators_attrs_layout.addWidget(create_btn_wrapper, 0)

        creators_splitter.addWidget(creators_view)
        creators_splitter.addWidget(creators_attrs_widget)
        creators_splitter.setStretchFactor(0, 1)
        creators_splitter.setStretchFactor(1, 2)

        creators_layout = QtWidgets.QVBoxLayout(creators_widget)
        creators_layout.setContentsMargins(0, 0, 0, 0)
        creators_layout.setSpacing(8)
        creators_layout.addWidget(creator_title_widget, 0)
        creators_layout.addWidget(creators_splitter, 1)
        # ------------

        # --- Detailed information about creator ---
        # Detailed description of creator
        # TODO this has no way how can be showed now

        # -------------------------------------------
        main_splitter_widget.addWidget(context_widget)
        main_splitter_widget.addWidget(creators_widget)
        main_splitter_widget.setStretchFactor(0, 1)
        main_splitter_widget.setStretchFactor(1, 3)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(main_splitter_widget, 1)

        prereq_timer = QtCore.QTimer()
        prereq_timer.setInterval(50)
        prereq_timer.setSingleShot(True)

        prereq_timer.timeout.connect(self._invalidate_prereq)

        create_btn.clicked.connect(self._on_create)
        help_btn.clicked.connect(self._on_help_click)
        variant_widget.returnPressed.connect(self._on_create)
        variant_widget.textChanged.connect(self._on_variant_change)
        creators_view.selectionModel().currentChanged.connect(
            self._on_creator_item_change
        )
        context_widget.folder_changed.connect(self._on_folder_change)
        context_widget.task_changed.connect(self._on_task_change)
        thumbnail_widget.thumbnail_created.connect(self._on_thumbnail_create)
        thumbnail_widget.thumbnail_cleared.connect(self._on_thumbnail_clear)

        controller.register_event_callback(
            "main.window.closed", self._on_main_window_close
        )
        controller.register_event_callback(
            "controller.reset.finished", self._on_controler_reset
        )

        self._main_splitter_widget = main_splitter_widget

        self._creators_splitter = creators_splitter

        self._context_widget = context_widget

        self.product_name_input = product_name_input
        self._product_name_hint = product_name_hint
        self._set_product_name("")

        self._variant_widget = variant_widget

        self._creators_model = creators_model
        self._creators_sort_model = creators_sort_model
        self._creators_view = creators_view
        self._create_btn = create_btn
        self._help_btn = help_btn

        self._creator_title_widget = creator_title_widget
        self._creator_short_desc_widget = creator_short_desc_widget
        self._thumbnail_widget = thumbnail_widget
        self._pre_create_widget = pre_create_widget

        self._prereq_timer = prereq_timer
        self._first_show = True
        self._last_thumbnail_path = None

        self._last_current_context_folder_path = None
        self._last_current_context_task = None
        self._use_current_context = True
        self._current_creator_variant_hints = []

    def get_current_folder_path(self) -> str | None:
        return self._controller.get_current_folder_path()

    def get_current_task_name(self) -> str | None:
        return self._controller.get_current_task_name()

    def _context_change_is_enabled(self) -> bool:
        return self._context_widget.is_enabled()

    def _get_folder_path(self) -> str | None:
        folder_path = None
        if self._context_change_is_enabled():
            folder_path = self._context_widget.get_selected_folder_path()
        return folder_path or None

    def _get_folder_id(self) -> str | None:
        folder_id = None
        if self._context_widget.is_enabled():
            folder_id = self._context_widget.get_selected_folder_id()
        return folder_id

    def _get_task_name(self) -> str | None:
        task_name = None
        if self._context_change_is_enabled():
            # Don't use selection of task if folder is not set
            folder_path = self._context_widget.get_selected_folder_path()
            if folder_path:
                task_name = self._context_widget.get_selected_task_name()
        return task_name

    def _set_context_enabled(self, enabled: bool) -> None:
        check_prereq = self._context_widget.is_enabled() != enabled
        self._context_widget.set_enabled(enabled)
        if check_prereq:
            self._invalidate_prereq()

    def _on_main_window_close(self) -> None:
        """Publisher window was closed."""

        # Use current context on next refresh
        self._use_current_context = True

    def refresh(self) -> None:
        self._pre_create_widget.reset_cache()

        current_folder_path = self._controller.get_current_folder_path()
        current_task_name = self._controller.get_current_task_name()

        # Get context before refresh to keep selection of folder and
        #   task widgets
        folder_path = self._get_folder_path()
        task_name = self._get_task_name()

        # Replace by current context if last loaded context was
        #   'current context' before reset
        if (
            self._use_current_context
            or (
                self._last_current_context_folder_path
                and folder_path == self._last_current_context_folder_path
                and task_name == self._last_current_context_task
            )
        ):
            folder_path = current_folder_path
            task_name = current_task_name

        # Store values for future refresh
        self._last_current_context_folder_path = current_folder_path
        self._last_current_context_task = current_task_name
        self._use_current_context = False

        self._prereq_available = False

        # Disable context widget so refresh of folder will use context folder
        #   path
        self._set_context_enabled(False)

        # Refresh data before update of creators
        self._context_widget.refresh()
        self._refresh_product_name()

        # Then refresh creators which may trigger callbacks using refreshed
        #   data
        self._refresh_creators()

        self._context_widget.update_current_context_btn()
        self._context_widget.set_selected_context(folder_path, task_name)

        self._invalidate_prereq_deffered()

    def _invalidate_prereq_deffered(self) -> None:
        self._prereq_timer.start()

    def _invalidate_prereq(self) -> None:
        prereq_available = True
        creator_btn_tooltips = []

        available_creators = self._creators_model.rowCount() > 0
        if available_creators != self._creators_view.isEnabled():
            self._creators_view.setEnabled(available_creators)

        if not available_creators:
            prereq_available = False
            creator_btn_tooltips.append("Creator is not selected")

        if (
            self._context_change_is_enabled()
            and self._get_folder_path() is None
        ):
            # QUESTION how to handle invalid folder?
            prereq_available = False
            creator_btn_tooltips.append("Context is not selected")

        if prereq_available != self._prereq_available:
            self._prereq_available = prereq_available

            self._create_btn.setEnabled(prereq_available)

            self._variant_widget.setEnabled(prereq_available)

        tooltip = ""
        if creator_btn_tooltips:
            tooltip = "\n".join(creator_btn_tooltips)
        self._create_btn.setToolTip(tooltip)

        self._on_variant_change()

    def _refresh_product_name(self) -> None:
        folder_path = self._get_folder_path()

        # Skip if folder did not change
        if self._folder_path and self._folder_path == folder_path:
            return

        # Make sure `_folder_path` and `_product_names` variables are reset
        self._folder_path = folder_path
        self._product_names = None
        if folder_path is None:
            return

        product_names = self._controller.get_existing_product_names(
            folder_path
        )

        self._product_names = product_names
        if product_names is None:
            self._set_product_name("", "< Folder is not set >")

    def _refresh_creators(self) -> None:
        # Refresh creators and add their product base types to list
        existing_items = collections.defaultdict(dict)
        for row in range(self._creators_model.rowCount()):
            item = self._creators_model.item(row, 0)
            identifier = item.data(CREATOR_IDENTIFIER_ROLE)
            product_type = item.data(PRODUCT_TYPE_ROLE)
            existing_items[identifier][product_type] = item

        # Add new create plugins
        new_creators = collections.defaultdict(set)
        creator_items_by_identifier = self._controller.get_creator_items()
        for identifier, creator_item in creator_items_by_identifier.items():
            if creator_item.creator_type != "artist":
                continue

            icon = get_creator_qt_icon(creator_item.icon)
            # TODO add details about creator
            for ui_item in creator_item.ui_items:
                if ui_item.filtered:
                    continue

                items_by_identifier = new_creators[identifier]
                items_by_identifier.add(ui_item.product_type)
                is_new = False
                item = existing_items[identifier].get(ui_item.product_type)
                if item is None:
                    is_new = True
                    item = QtGui.QStandardItem()
                    item.setFlags(
                        QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
                    )

                item.setData(ui_item.label, QtCore.Qt.DisplayRole)
                item.setData(icon, QtCore.Qt.DecorationRole)
                item.setData(creator_item.show_order, CREATOR_SORT_ROLE)
                item.setData(identifier, CREATOR_IDENTIFIER_ROLE)
                item.setData(
                    creator_item.product_base_type,
                    PRODUCT_BASE_TYPE_ROLE
                )
                item.setData(ui_item.product_type, PRODUCT_TYPE_ROLE)
                item.setData(
                    creator_item.create_allow_thumbnail,
                    CREATOR_THUMBNAIL_ENABLED_ROLE
                )
                if is_new:
                    self._creators_model.appendRow(item)

        # Remove create plugins that are no more available
        for identifier, items_by_pt in existing_items.items():
            n_product_types = new_creators[identifier]
            for product_type, item in items_by_pt.items():
                if product_type not in n_product_types:
                    self._creators_model.takeRow(item.row())

        if self._creators_model.rowCount() < 1:
            return

        self._creators_sort_model.sort(0)
        # Make sure there is a selection
        indexes = self._creators_view.selectedIndexes()
        if not indexes:
            index = self._creators_sort_model.index(0, 0)
            self._creators_view.setCurrentIndex(index)
        else:
            index = indexes[0]

        identifier = index.data(CREATOR_IDENTIFIER_ROLE)
        product_type = index.data(PRODUCT_TYPE_ROLE)
        create_item = creator_items_by_identifier.get(identifier)

        self._set_creator(create_item, product_type)

    def _on_controler_reset(self) -> None:
        # Trigger refresh only if is visible
        self.refresh()

    def _on_folder_change(self) -> None:
        self._refresh_product_name()
        if self._context_change_is_enabled():
            self._invalidate_prereq_deffered()

    def _on_task_change(self) -> None:
        if self._context_change_is_enabled():
            self._invalidate_prereq_deffered()

    def _on_thumbnail_create(self, thumbnail_path: str) -> None:
        self._last_thumbnail_path = thumbnail_path
        self._thumbnail_widget.set_current_thumbnails([thumbnail_path])

    def _on_thumbnail_clear(self) -> None:
        self._last_thumbnail_path = None

    def _on_creator_item_change(self, new_index, _old_index):
        identifier = None
        product_type = None
        if new_index.isValid():
            identifier = new_index.data(CREATOR_IDENTIFIER_ROLE)
            product_type = new_index.data(PRODUCT_TYPE_ROLE)
        self._set_creator_by_identifier(identifier, product_type)

    def _set_creator_detailed_text(
        self, creator_item: CreatorItem | None
    ) -> None:
        description = ""
        creator_label = None
        if creator_item is not None:
            description = creator_item.detailed_description or description
            creator_label = creator_item.label
        self._help_btn.setVisible(bool(description.strip()))
        self._controller.emit_event(
            "show.detailed.help",
            {
                "message": description,
                "creator_label": creator_label,
            },
            "create.widget"
        )

    def _on_help_click(self) -> None:
        self.help_requested.emit(self._help_btn.mapToGlobal(QtCore.QPoint()))

    def _set_creator_by_identifier(
        self,
        identifier: str | None,
        product_type: str | None,
    ) -> None:
        creator_item = self._controller.get_creator_item_by_id(
            identifier
        )
        self._set_creator(creator_item, product_type)

    def _set_creator(
        self,
        creator_item: CreatorItem | None,
        product_type: str | None,
    ) -> None:
        """Set current creator item.

        Args:
            creator_item (CreatorItem): Item representing creator that can be
                triggered by artist.
            product_type (str): Product type of creator item.

        """
        self._creator_title_widget.set_creator_item(
            creator_item, product_type
        )
        self._creator_short_desc_widget.set_creator_item(creator_item)
        self._set_creator_detailed_text(creator_item)
        self._pre_create_widget.set_creator_item(creator_item)

        if not creator_item:
            self._selected_creator_identifier = None
            self._selected_product_type = None
            self._set_context_enabled(False)
            return

        self._selected_creator_identifier = creator_item.identifier
        self._selected_product_type = product_type

        if (
            creator_item.create_allow_context_change
            != self._context_change_is_enabled()
        ):
            self._set_context_enabled(creator_item.create_allow_context_change)
            self._refresh_product_name()

        default_variants = creator_item.default_variants
        if not default_variants:
            default_variants = [DEFAULT_VARIANT_VALUE]

        default_variant = creator_item.default_variant
        if not default_variant:
            default_variant = default_variants[0]

        self._current_creator_variant_hints = list(default_variants)
        self._variant_widget.set_options(default_variants)

        variant_text = default_variant or DEFAULT_VARIANT_VALUE
        # Make sure product name is updated to new plugin
        if variant_text == self._variant_widget.text():
            self._on_variant_change()
        else:
            self._variant_widget.setText(variant_text)

    def _on_variant_change(self, variant_value: str | None = None) -> None:
        self.product_name_input.setToolTip("")
        if not self._prereq_available:
            return

        # This should probably never happen?
        if not self._selected_creator_identifier:
            self._set_product_name("")
            return

        if variant_value is None:
            variant_value = self._variant_widget.text()

        if not self._compiled_name_pattern.match(variant_value):
            self._create_btn.setEnabled(False)
            self._set_variant_state_property("invalid")
            self._set_product_name("", "< Invalid variant >")
            return

        if not self._context_change_is_enabled():
            self._create_btn.setEnabled(True)
            self._set_variant_state_property("")
            self._set_product_name("", "< Valid variant >")
            return

        folder_path = self._get_folder_path()
        task_name = self._get_task_name()
        # Calculate product name with Creator plugin
        try:
            product_name = self._controller.get_product_name(
                self._selected_creator_identifier,
                self._selected_product_type,
                variant_value,
                folder_path,
                task_name,
            )
        except TaskNotSetError:
            self._create_btn.setEnabled(False)
            self._set_variant_state_property("invalid")
            self._set_product_name("", "< Missing task >")
            return
        except TemplateFillError as exc:
            self._create_btn.setEnabled(False)
            self._set_variant_state_property("invalid")
            self.product_name_input.setText(
                "< Invalid product name template >"
            )
            self.product_name_input.setToolTip(str(exc))
            return

        self._set_product_name(product_name)

        self._create_btn.setEnabled(True)
        self._validate_product_name(product_name, variant_value)

    def _set_product_name(self, product_name: str, hint: str = "") -> None:
        """Show the product name, or a dimmed hint when there is none."""
        self.product_name_input.setText(product_name)
        self._product_name_hint.setText(hint or "< Undefined >")
        self.product_name_input.setVisible(bool(product_name))
        self._product_name_hint.setVisible(not product_name)

    def _validate_product_name(
        self, product_name: str, variant_value: str
    ) -> None:
        # Get all products of the current folder
        if self._product_names:
            existing_product_names = set(self._product_names)
        else:
            existing_product_names = set()
        existing_product_names_low = set(
            _name.lower()
            for _name in existing_product_names
        )

        # Replace
        compare_regex = re.compile(re.sub(
            variant_value, "(.+)", product_name, flags=re.IGNORECASE
        ))
        variant_hints = set()
        if variant_value:
            for _name in existing_product_names:
                _result = compare_regex.search(_name)
                if _result:
                    variant_hints |= set(_result.groups())

        options = list(self._current_creator_variant_hints)
        if options:
            options.append("---")
        options.extend(sorted(variant_hints))
        # Add hints to actions
        self._variant_widget.set_options(options)

        # Indicate product existence
        if not variant_value:
            property_value = "empty"

        elif product_name.lower() in existing_product_names_low:
            # validate existence of product name with lowered text
            #   - "renderMain" vs. "rendermain" mean same path item for
            #   windows
            property_value = "exists"
        else:
            property_value = "new"

        self._set_variant_state_property(property_value)

        variant_is_valid = variant_value.strip() != ""
        if variant_is_valid != self._create_btn.isEnabled():
            self._create_btn.setEnabled(variant_is_valid)

    def _set_variant_state_property(self, state: str) -> None:
        # "" | "empty" | "exists" | "new" | "invalid"
        self._variant_widget.set_text_widget_property("state", state)

    def _on_first_show(self) -> None:
        width = self.width()
        part = int(width / 9)
        context_width = part * 3
        create_sel_width = part * 2
        rem_width = width - context_width
        self._main_splitter_widget.setSizes([context_width, rem_width])
        rem_width -= create_sel_width
        self._creators_splitter.setSizes([create_sel_width, rem_width])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            self._on_first_show()

    def _on_create(self) -> None:
        indexes = self._creators_view.selectedIndexes()
        if not indexes or len(indexes) > 1:
            return

        if not self._create_btn.isEnabled():
            return

        index = indexes[0]
        creator_identifier = index.data(CREATOR_IDENTIFIER_ROLE)
        product_type = index.data(PRODUCT_TYPE_ROLE)
        product_base_type = index.data(PRODUCT_BASE_TYPE_ROLE)
        variant = self._variant_widget.text()
        # Care about product name only if context change is enabled
        product_name = None
        folder_path = None
        task_name = None
        if self._context_change_is_enabled():
            product_name = self.product_name_input.text()
            folder_path = self._get_folder_path()
            task_name = self._get_task_name()

        pre_create_data = self._pre_create_widget.current_value()
        if index.data(CREATOR_THUMBNAIL_ENABLED_ROLE):
            pre_create_data[PRE_CREATE_THUMBNAIL_KEY] = (
                self._last_thumbnail_path
            )

        # Where to define these data?
        # - what data show be stored?
        instance_data = {
            "folderPath": folder_path,
            "task": task_name,
            "variant": variant,
            "productBaseType": product_base_type,
            "productType": product_type,
        }

        success = self._controller.create(
            creator_identifier,
            product_name,
            instance_data,
            pre_create_data
        )

        if success:
            self._set_creator_by_identifier(
                self._selected_creator_identifier,
                self._selected_product_type,
            )
            self._variant_widget.setText(variant)
            self._controller.emit_card_message("Creation finished...")
            self._last_thumbnail_path = None
            self._thumbnail_widget.set_current_thumbnails()
