"""Publisher feedback when a product name template cannot be filled."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from ayon_core.pipeline.create import TemplateFillError
from ayon_core.tools.publisher.abstract import CardMessageTypes
from ayon_core.tools.publisher.widgets.create_widget import CreateWidget
from ayon_core.tools.publisher.widgets.product_context import (
    GlobalAttrsWidget,
)

ERROR_MESSAGE = (
    'Template "{product[baseType]}_{product[type]}{Variant}" is unsolved.'
    ' Missing keys: "product[baseType]".'
)


def _create_widget(qtbot, controller):
    widget = CreateWidget(controller, None)
    qtbot.addWidget(widget)
    widget._prereq_available = True
    widget._selected_creator_identifier = "creator.model"
    widget._selected_product_type = "model"
    widget._context_change_is_enabled = lambda: True
    widget._get_folder_path = lambda: "/film/sh010"
    widget._get_task_name = lambda: "modeling"
    return widget


def test_create_widget_shows_template_error(qtbot):
    controller = MagicMock()
    controller.get_product_name.return_value = "modelMain"
    widget = _create_widget(qtbot, controller)

    widget._on_variant_change("Main")
    assert widget.product_name_input.text() == "modelMain"
    assert widget._create_btn.isEnabled()

    controller.get_product_name.side_effect = TemplateFillError(
        ERROR_MESSAGE
    )
    widget._on_variant_change("Other")
    assert widget.product_name_input.text() == ""
    assert widget._product_name_hint.text() == (
        "< Invalid product name template >"
    )
    assert widget._product_name_hint.toolTip() == ERROR_MESSAGE
    assert not widget._create_btn.isEnabled()

    widget._prereq_available = False
    widget._on_variant_change("Other")
    assert widget._product_name_hint.toolTip() == ""

    widget._prereq_available = True
    controller.get_product_name.side_effect = None
    controller.get_product_name.return_value = "modelOther"
    widget._on_variant_change("Other")
    assert widget.product_name_input.text() == "modelOther"
    assert widget._product_name_hint.toolTip() == ""
    assert widget._create_btn.isEnabled()


def _instance_item(instance_id, creator_identifier):
    return SimpleNamespace(
        id=instance_id,
        creator_identifier=creator_identifier,
        product_base_type="model",
        product_type="model",
        product_name="modelMain",
        variant="Main",
        folder_path="/film/sh010",
        task_name="modeling",
        has_promised_context=False,
    )


def _global_attrs_widget(qtbot, items, errors_by_creator):
    def get_product_name(creator_identifier, *args, **kwargs):
        raise TemplateFillError(errors_by_creator[creator_identifier])

    controller = MagicMock()
    controller.get_product_name.side_effect = get_product_name
    controller.get_creator_icon.return_value = None
    controller.get_instance_items_by_id.return_value = {
        item.id: item
        for item in items
    }
    controller.are_folder_paths_valid.return_value = True
    controller.get_task_items_by_folder_paths.return_value = {
        "/film/sh010": [
            SimpleNamespace(name="modeling", task_type="Modeling")
        ]
    }
    controller.get_task_type_items.return_value = []
    widget = GlobalAttrsWidget(controller, None)
    qtbot.addWidget(widget)
    widget.set_current_instances(items)
    return widget, controller


def test_global_attrs_template_error_keeps_instance(qtbot):
    item = _instance_item("instance-id", "creator.model")
    widget, controller = _global_attrs_widget(
        qtbot, [item], {"creator.model": ERROR_MESSAGE}
    )

    widget.variant_input.setText("Other")
    widget.variant_input.editingFinished.emit()

    controller.emit_card_message.assert_called_once_with(
        ERROR_MESSAGE, CardMessageTypes.error
    )
    controller.set_instances_context_info.assert_called_once_with({})
    assert widget.variant_input.text() == "Main"


def test_global_attrs_shows_each_template_error_once(qtbot):
    other_message = (
        'Template "{product[type]}{Variant}{missing}" is unsolved.'
        ' Missing keys: "missing".'
    )
    items = [
        _instance_item("instance-a", "creator.model"),
        _instance_item("instance-b", "creator.model"),
        _instance_item("instance-c", "creator.look"),
    ]
    widget, controller = _global_attrs_widget(
        qtbot,
        items,
        {"creator.model": ERROR_MESSAGE, "creator.look": other_message},
    )

    widget.variant_input.setText("Other")
    widget.variant_input.editingFinished.emit()

    messages = [
        call.args[0]
        for call in controller.emit_card_message.call_args_list
    ]
    assert sorted(messages) == sorted([ERROR_MESSAGE, other_message])
