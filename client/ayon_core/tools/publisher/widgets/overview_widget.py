from __future__ import annotations

from typing import Generator

from qtpy import QtWidgets, QtCore

from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend
from ayon_core.ui.components import AYButton, AYLabel

from .card_view_widgets import InstanceCardView
from .list_view_widgets import InstanceListView
from .widgets import (
    AbstractInstanceView,
    CreateInstanceBtn,
    ExpandingFilterWidget,
    GroupByBtn,
    InstancesSelection,
    RemoveInstanceBtn,
    SectionWidget,
    ViewTypeSwitch,
    WidthHandle,
    instance_matches_filter_text,
)
from .create_widget import CreateWidget
from .product_info import ProductInfoWidget


class OverviewWidget(QtWidgets.QFrame):
    create_requested = QtCore.Signal()
    convert_requested = QtCore.Signal()
    publish_tab_requested = QtCore.Signal()
    help_requested = QtCore.Signal(QtCore.QPoint)

    anim_end_value = 200
    anim_duration = 200
    views_default_width = 320
    views_min_width = 220

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ):
        super().__init__(parent)

        self._refreshing_instances = False
        self._controller: AbstractPublisherFrontend = controller

        product_content_widget = QtWidgets.QWidget(self)

        create_widget = CreateWidget(controller, product_content_widget)

        # --- Created Products/Instances ---
        # Common widget for creation and overview
        product_views_widget = QtWidgets.QWidget(product_content_widget)

        products_title = AYLabel(
            "Products to publish", parent=product_views_widget, bold=True
        )
        products_title.setMinimumHeight(SectionWidget.title_height)
        product_filter_widget = ExpandingFilterWidget(
            product_views_widget,
            placeholder="Filter products...",
            tooltip=(
                "Show products with all the words in their name, type,"
                " folder or task, e.g. 'sh050 review'"
            ),
            button_variant=AYButton.Variants.Text,
        )
        group_by_btn = GroupByBtn(product_views_widget)

        filter_summary_widget = QtWidgets.QWidget(product_views_widget)
        filter_summary_widget.setVisible(False)
        filter_summary_label = AYLabel(
            parent=filter_summary_widget, dim=True, rel_text_size=-1
        )
        select_matching_btn = AYButton(
            "Select all",
            filter_summary_widget,
            variant=AYButton.Variants.Text,
            tooltip="Select all products matching the filter",
        )
        filter_summary_layout = QtWidgets.QHBoxLayout(filter_summary_widget)
        filter_summary_layout.setContentsMargins(4, 0, 0, 0)
        filter_summary_layout.addWidget(filter_summary_label, 1)
        filter_summary_layout.addWidget(select_matching_btn, 0)

        product_view_cards = InstanceCardView(controller, product_views_widget)
        product_list_view = InstanceListView(controller, product_views_widget)
        product_list_view.set_parent_grouping(False)
        product_list_view_grouped = InstanceListView(
            controller, product_views_widget
        )
        product_list_view_grouped.set_parent_grouping(True)

        product_views_layout = QtWidgets.QStackedLayout()
        product_views_layout.addWidget(product_view_cards)
        product_views_layout.addWidget(product_list_view)
        product_views_layout.addWidget(product_list_view_grouped)
        product_views_layout.setCurrentWidget(product_view_cards)

        # Buttons at the bottom of product view
        create_btn = CreateInstanceBtn(product_views_widget)
        delete_btn = RemoveInstanceBtn(product_views_widget)
        view_type_switch = ViewTypeSwitch(product_views_widget)

        # --- Overview ---
        # Product details widget
        product_attributes_wrap = QtWidgets.QWidget(product_content_widget)
        product_attributes_wrap.setVisible(False)
        product_attributes_widget = ProductInfoWidget(
            controller, product_attributes_wrap
        )
        product_attributes_layout = QtWidgets.QVBoxLayout(
            product_attributes_wrap
        )
        product_attributes_layout.setContentsMargins(0, 0, 0, 0)
        product_attributes_layout.addWidget(product_attributes_widget, 1)

        # Layout of buttons at the bottom of product view
        product_view_btns_layout = QtWidgets.QHBoxLayout()
        product_view_btns_layout.setSpacing(4)
        product_view_btns_layout.setContentsMargins(0, 0, 0, 0)
        product_view_btns_layout.addWidget(delete_btn)
        product_view_btns_layout.addStretch(1)
        product_view_btns_layout.addWidget(view_type_switch)
        product_view_btns_layout.addWidget(create_btn)

        # Layout of view and buttons
        # - widget 'product_view_widget' is necessary
        # - only layout won't be resized automatically to minimum size hint
        #   on child resize request!
        product_view_widget = QtWidgets.QWidget(product_views_widget)
        product_view_layout = QtWidgets.QVBoxLayout(product_view_widget)
        product_view_layout.setSpacing(8)
        product_view_layout.setContentsMargins(0, 0, 0, 0)
        title_layout = QtWidgets.QHBoxLayout()
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(4)
        title_layout.addWidget(products_title, 0)
        title_layout.addWidget(product_filter_widget, 1)
        title_layout.addWidget(group_by_btn, 0)

        product_view_layout.addLayout(title_layout, 0)
        product_view_layout.addWidget(filter_summary_widget, 0)
        product_view_layout.addLayout(product_views_layout, 1)
        product_view_layout.addLayout(product_view_btns_layout, 0)

        product_views_wrap_layout = QtWidgets.QVBoxLayout(
            product_views_widget
        )
        product_views_wrap_layout.setContentsMargins(0, 0, 0, 0)
        product_views_wrap_layout.addWidget(product_view_widget, 1)
        product_views_widget.setFixedWidth(self.views_default_width)

        # Products width is changed by dragging the gap to the visible
        #   widget next to them, the width stays when the page changes
        create_handle = WidthHandle(product_content_widget)
        attrs_handle = WidthHandle(product_content_widget)

        # Whole product layout with attributes and details
        product_content_layout = QtWidgets.QHBoxLayout(product_content_widget)
        product_content_layout.setSpacing(0)
        product_content_layout.setContentsMargins(0, 0, 0, 0)

        # Product frame layout
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(6)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(product_content_widget, 1)

        change_anim = QtCore.QVariantAnimation()
        change_anim.setStartValue(float(0))
        change_anim.setEndValue(float(self.anim_end_value))
        change_anim.setDuration(self.anim_duration)
        change_anim.setEasingCurve(QtCore.QEasingCurve.InOutQuad)

        # --- Calbacks for instances/products view ---
        create_widget.help_requested.connect(self.help_requested)
        create_btn.clicked.connect(self._on_create_clicked)
        delete_btn.clicked.connect(self._on_delete_clicked)
        product_filter_widget.text_changed.connect(
            self._on_filter_text_changed
        )
        group_by_btn.group_by_changed.connect(self._on_group_by_changed)
        select_matching_btn.clicked.connect(self._on_select_matching)
        view_type_switch.view_type_changed.connect(
            self._on_view_type_changed
        )

        change_anim.valueChanged.connect(self._on_change_anim)
        change_anim.finished.connect(self._on_change_anim_finished)

        create_handle.drag_started.connect(self._on_handle_drag_start)
        attrs_handle.drag_started.connect(self._on_handle_drag_start)
        create_handle.dragged.connect(self._on_create_handle_drag)
        attrs_handle.dragged.connect(self._on_attrs_handle_drag)

        # Selection changed
        product_list_view.selection_changed.connect(
            self._on_product_change
        )
        product_list_view.double_clicked.connect(
            self.publish_tab_requested
        )
        product_list_view_grouped.selection_changed.connect(
            self._on_product_change
        )
        product_list_view_grouped.double_clicked.connect(
            self.publish_tab_requested
        )
        product_view_cards.selection_changed.connect(
            self._on_product_change
        )
        product_view_cards.double_clicked.connect(
            self.publish_tab_requested
        )
        # Instance context has changed
        product_attributes_widget.convert_requested.connect(
            self._on_convert_requested
        )

        # --- Controller callbacks ---
        controller.register_event_callback(
            "publish.process.started", self._on_publish_start
        )
        controller.register_event_callback(
            "controller.reset.started", self._on_controller_reset_start
        )
        controller.register_event_callback(
            "publish.reset.finished", self._on_publish_reset
        )
        controller.register_event_callback(
            "create.model.reset",
            self._on_create_model_reset
        )
        controller.register_event_callback(
            "create.context.added.instance",
            self._on_instances_added
        )
        controller.register_event_callback(
            "create.context.removed.instance",
            self._on_instances_removed
        )
        controller.register_event_callback(
            "create.model.instances.context.changed",
            self._on_instance_context_change
        )
        controller.register_event_callback(
            "create.model.instance.requirement.changed",
            self._on_instance_requirement_changed
        )
        controller.register_event_callback(
            "create.model.instance.parent.changed",
            self._on_instance_parent_changed
        )

        self._product_content_widget = product_content_widget
        self._product_content_layout = product_content_layout

        self._product_view_cards = product_view_cards
        self._product_list_view = product_list_view
        self._product_list_view_grouped = product_list_view_grouped
        self._product_views_layout = product_views_layout
        self._product_filter_widget = product_filter_widget
        self._group_by_btn = group_by_btn
        self._filter_summary_widget = filter_summary_widget
        self._filter_summary_label = filter_summary_label

        self._create_btn = create_btn
        self._delete_btn = delete_btn
        self._view_type_switch = view_type_switch

        self._product_attributes_widget = product_attributes_widget
        self._create_widget = create_widget
        self._product_views_widget = product_views_widget
        self._product_attributes_wrap = product_attributes_wrap
        self._create_handle = create_handle
        self._attrs_handle = attrs_handle
        self._drag_start_width = self.views_default_width

        self._change_anim = change_anim

        # Start in create mode
        self._current_state = "create"
        create_btn.setVisible(False)
        self._on_change_anim_finished()

    def make_sure_animation_is_finished(self):
        if self._change_anim.state() == QtCore.QAbstractAnimation.Running:
            self._change_anim.stop()
        self._on_change_anim_finished()

    def set_state(self, new_state, animate):
        if new_state == self._current_state:
            return

        self._current_state = new_state
        self._create_btn.setVisible(new_state != "create")

        if not animate:
            self.make_sure_animation_is_finished()
            return

        if new_state == "create":
            direction = QtCore.QAbstractAnimation.Backward
        else:
            direction = QtCore.QAbstractAnimation.Forward
        self._change_anim.setDirection(direction)

        if (
            self._change_anim.state() != QtCore.QAbstractAnimation.Running
        ):
            self._start_animation()

    def _start_animation(self):
        views_geo = self._product_views_widget.geometry()
        layout_spacing = self._create_handle.width()
        if self._create_widget.isVisible():
            create_geo = self._create_widget.geometry()
            product_geo = QtCore.QRect(create_geo)
            product_geo.moveTop(views_geo.top())
            product_geo.moveLeft(views_geo.right() + layout_spacing)
            self._product_attributes_wrap.setVisible(True)

        elif self._product_attributes_wrap.isVisible():
            product_geo = self._product_attributes_wrap.geometry()
            create_geo = QtCore.QRect(product_geo)
            create_geo.moveTop(views_geo.top())
            create_geo.moveRight(views_geo.left() - (layout_spacing + 1))
            self._create_widget.setVisible(True)
        else:
            self._change_anim.start()
            return

        while self._product_content_layout.count():
            self._product_content_layout.takeAt(0)
        self._create_handle.setVisible(False)
        self._attrs_handle.setVisible(False)
        self._product_views_widget.setGeometry(views_geo)
        self._create_widget.setGeometry(create_geo)
        self._product_attributes_wrap.setGeometry(product_geo)

        self._change_anim.start()

    def get_product_views_geo(self):
        parent = self._product_views_widget.parent()
        global_pos = parent.mapToGlobal(self._product_views_widget.pos())
        return QtCore.QRect(
            global_pos.x(),
            global_pos.y(),
            self._product_views_widget.width(),
            self._product_views_widget.height()
        )

    def has_items(self):
        view = self._get_current_view()
        return view.has_items()

    def _on_create_clicked(self):
        """Pass signal to parent widget which should care about changing state.

        We don't change anything here until the parent will care about it.
        """

        self.create_requested.emit()

    def _on_delete_clicked(self):
        selection = self.get_selected_items()
        instance_ids = selection.instance_ids

        # Ask user if he really wants to remove instances
        dialog = QtWidgets.QMessageBox(self)
        dialog.setIcon(QtWidgets.QMessageBox.Question)
        if len(instance_ids) > 1:
            title = "Delete products"
            msg = "Do you really want to delete {} products?".format(
                len(instance_ids)
            )
        else:
            title = "Delete product"
            msg = "Do you really want to delete the product?"
        dialog.setWindowTitle(title)
        dialog.setText(msg)
        dialog.setStandardButtons(
            QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel
        )
        dialog.setDefaultButton(QtWidgets.QMessageBox.Ok)
        dialog.setEscapeButton(QtWidgets.QMessageBox.Cancel)
        dialog.exec_()
        # Skip if OK was not clicked
        if dialog.result() == QtWidgets.QMessageBox.Ok:
            instance_ids = set(instance_ids)
            self._controller.remove_instances(instance_ids)

    def _on_filter_text_changed(self, text: str) -> None:
        self._get_current_view().set_filter_text(text)
        self._update_filter_summary()

    def _get_matching_instance_ids(self) -> list[str]:
        filter_text = self._product_filter_widget.text()
        return [
            instance.id
            for instance in self._controller.get_instance_items()
            if instance_matches_filter_text(filter_text, instance)
        ]

    def _update_filter_summary(self) -> None:
        filtering = bool(self._product_filter_widget.text().strip())
        self._filter_summary_widget.setVisible(filtering)
        if not filtering:
            return
        count = len(self._controller.get_instance_items())
        matching = len(self._get_matching_instance_ids())
        self._filter_summary_label.setText(f"{matching} of {count} products")

    def _on_select_matching(self) -> None:
        self._get_current_view().set_selected_items(
            InstancesSelection(set(self._get_matching_instance_ids()))
        )
        self._on_product_change()

    def _on_group_by_changed(self, group_by: str) -> None:
        for view in self._iter_views():
            view.set_group_by(group_by)
        self._refresh_instances(keep_selection=True)

    def _on_view_type_changed(self, view_type: str) -> None:
        self._change_view_type(view_type)

    def _on_product_change(self, *_args):
        # Ignore changes if in middle of refreshing
        if self._refreshing_instances:
            return

        selection = self.get_selected_items()

        # Disable delete button if nothing is selected
        self._delete_btn.setEnabled(len(selection.instance_ids) > 0)
        instances_by_id = self._controller.get_instance_items_by_id(
            selection.instance_ids
        )
        instances = [
            instances_by_id[instance_id]
            for instance_id in selection.instance_ids
        ]
        # TODO find out if we can just pass in 'selection'
        self._product_attributes_widget.set_current_instances(
            instances,
            selection.context_selected,
            selection.convertor_identifiers,
        )

    def _on_change_anim(self, value: float) -> None:
        self._create_widget.setVisible(True)
        self._product_attributes_wrap.setVisible(True)
        layout_spacing = self._create_handle.width()

        content_width = (
            self._product_content_widget.width() - (layout_spacing * 2)
        )
        content_height = self._product_content_widget.height()
        views_width = self._product_views_widget.width()
        width = content_width - views_width
        # Visible widths of other widgets
        product_attrs_width = int((float(width) / self.anim_end_value) * value)
        create_width = width - product_attrs_width

        views_geo = QtCore.QRect(
            create_width + layout_spacing, 0,
            views_width, content_height
        )
        create_geo = QtCore.QRect(0, 0, width, content_height)
        product_attrs_geo = QtCore.QRect(create_geo)
        create_geo.moveRight(views_geo.left() - (layout_spacing + 1))
        product_attrs_geo.moveLeft(views_geo.right() + layout_spacing)

        self._product_views_widget.setGeometry(views_geo)
        self._create_widget.setGeometry(create_geo)
        self._product_attributes_wrap.setGeometry(product_attrs_geo)

    def _on_change_anim_finished(self) -> None:
        self._change_visibility_for_state()
        layout = self._product_content_layout
        layout.addWidget(self._create_widget, 1)
        layout.addWidget(self._create_handle, 0)
        layout.addWidget(self._product_views_widget, 0)
        layout.addWidget(self._attrs_handle, 0)
        layout.addWidget(self._product_attributes_wrap, 1)

    def _change_visibility_for_state(self) -> None:
        is_create = self._current_state == "create"
        self._create_widget.setVisible(is_create)
        self._create_handle.setVisible(is_create)
        self._product_attributes_wrap.setVisible(not is_create)
        self._attrs_handle.setVisible(not is_create)

    def _on_handle_drag_start(self) -> None:
        self._drag_start_width = self._product_views_widget.width()

    def _on_create_handle_drag(self, offset: int) -> None:
        self._set_views_width(self._drag_start_width - offset)

    def _on_attrs_handle_drag(self, offset: int) -> None:
        self._set_views_width(self._drag_start_width + offset)

    def _set_views_width(self, width: int) -> None:
        other_widget = self._create_widget
        if self._current_state != "create":
            other_widget = self._product_attributes_wrap
        max_width = (
            self._product_content_widget.width()
            - self._create_handle.width()
            - other_widget.minimumSizeHint().width()
        )
        width = max(self.views_min_width, min(width, max_width))
        self._product_views_widget.setFixedWidth(width)

    def _on_instance_context_change(self, event) -> None:
        if self._group_by_btn.get_group_by() == "type":
            self._refresh_instance_states(event["instance_ids"])
            return
        # Products may move to another folder or task group
        self._refresh_instances(keep_selection=True)

    def _on_instance_requirement_changed(self, event) -> None:
        self._refresh_instance_states(event["instance_ids"])

    def _on_instance_parent_changed(self, event) -> None:
        # Hierarchy changed, views have to rebuild parent-child relations
        self._refresh_instances()

    def _refresh_instance_states(self, instance_ids: set[str]) -> None:
        current_view = self._get_current_view()
        for view in self._iter_views():
            if view is current_view:
                current_view = view
            elif view.refreshed:
                view.set_refreshed(False)

        current_view.refresh_instance_states(instance_ids)
        self._update_filter_summary()

    def _on_convert_requested(self) -> None:
        self.convert_requested.emit()

    def get_selected_items(self) -> InstancesSelection:
        """Selected items in current view widget.

        Returns:
            InstancesSelection: Selected items. List of
                instance ids, context is selected, list of selected legacy
                convertor plugins.
        """

        view = self._get_current_view()
        return view.get_selected_items()

    def get_selected_legacy_convertors(self) -> set[str]:
        """Selected legacy convertor identifiers.

        Returns:
            set[str]: Selected legacy convertor identifiers.
                Example: ['io.ayon.creators.houdini.legacy']
        """

        selection = self.get_selected_items()
        return selection.convertor_identifiers

    def _change_view_type(self, view_type: str) -> None:
        old_view = self._get_current_view()
        if view_type == "list":
            new_view = self._product_list_view
        elif view_type == "list-parent-grouping":
            new_view = self._product_list_view_grouped
        else:
            new_view = self._product_view_cards

        self._view_type_switch.set_view_type(view_type)
        if new_view is old_view:
            return

        self._refreshing_instances = True
        new_view.set_filter_text(self._product_filter_widget.text())
        if not new_view.refreshed:
            new_view.refresh()
            new_view.set_refreshed(True)
        else:
            new_view.refresh_instance_states()

        new_view.set_selected_items(old_view.get_selected_items())

        self._product_views_layout.setCurrentWidget(new_view)
        self._refreshing_instances = False

        self._on_product_change()

    def _iter_views(self) -> Generator[AbstractInstanceView, None, None]:
        for idx in range(self._product_views_layout.count()):
            widget = self._product_views_layout.widget(idx)
            if not isinstance(widget, AbstractInstanceView):
                raise TypeError(
                    "Current widget is not instance of 'AbstractInstanceView'"
                )
            yield widget

    def _get_current_view(self) -> AbstractInstanceView:
        widget = self._product_views_layout.currentWidget()
        if isinstance(widget, AbstractInstanceView):
            return widget
        raise TypeError(
            "Current widget is not instance of 'AbstractInstanceView'"
        )

    def _refresh_instances(
        self,
        keep_selection: bool = False,
        selection: InstancesSelection | None = None,
    ) -> None:
        if self._refreshing_instances:
            return

        self._refreshing_instances = True

        for view in self._iter_views():
            view.set_refreshed(False)

        view = self._get_current_view()
        if selection is None and keep_selection:
            selection = view.get_selected_items()
        view.refresh()
        if selection is not None:
            view.set_selected_items(selection)
        selection = view.get_selected_items()
        if not (
            selection.instance_ids
            or selection.context_selected
            or selection.convertor_identifiers
        ):
            view.set_selected_items(InstancesSelection(context_selected=True))
        view.set_refreshed(True)

        self._refreshing_instances = False
        self._update_filter_summary()

        # Force to change instance and refresh details
        self._on_product_change()

        # Give a change to process Resize Request
        QtWidgets.QApplication.processEvents()
        # Trigger update geometry
        view.updateGeometry()

    def _on_publish_start(self) -> None:
        """Publish started."""

        self._create_btn.setEnabled(False)
        self._product_attributes_wrap.setEnabled(False)
        for view in self._iter_views():
            view.set_active_toggle_enabled(False)

    def _on_controller_reset_start(self) -> None:
        """Controller reset started."""

        for view in self._iter_views():
            view.set_active_toggle_enabled(True)

    def _on_publish_reset(self) -> None:
        """Context in controller has been reseted."""

        self._create_btn.setEnabled(True)
        self._product_attributes_wrap.setEnabled(True)
        self._product_content_widget.setEnabled(
            self._controller.is_host_valid()
        )

    def _on_create_model_reset(self) -> None:
        self._refresh_instances()

    def _on_instances_added(self, event) -> None:
        view = self._get_current_view()
        is_card_view = False
        count = 0
        if isinstance(view, InstanceCardView):
            is_card_view = True
            count = view.get_current_instance_count()

        self._refresh_instances(
            selection=InstancesSelection(set(event["instance_ids"]))
        )

        if is_card_view and count < 10:
            new_count = view.get_current_instance_count()
            if new_count > count and new_count >= 10:
                self._change_view_type("list")

    def _on_instances_removed(self) -> None:
        self._refresh_instances()
