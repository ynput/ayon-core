"""Selection and product settings after instances were created."""

from __future__ import annotations

from unittest import mock

from ayon_core.tools.publisher.widgets.overview_widget import OverviewWidget

from test_products_filter import FakeController


def _create_overview(qtbot) -> tuple[OverviewWidget, FakeController]:
    fake = FakeController()
    controller = mock.MagicMock()
    controller.get_instance_items.side_effect = fake.get_instance_items
    controller.get_instance_items_by_id.side_effect = (
        fake.get_instance_items_by_id
    )
    controller.get_instances_context_info.side_effect = (
        fake.get_instances_context_info
    )
    controller.get_thumbnail_paths_for_instances.side_effect = (
        lambda instance_ids: dict.fromkeys(instance_ids)
    )
    controller.get_convertor_items.return_value = {}
    controller.get_creator_items.return_value = {}
    controller.get_creator_icon.return_value = None
    widget = OverviewWidget(controller, None)
    qtbot.addWidget(widget)
    return widget, fake


def test_created_instance_is_selected_with_one_settings_refresh(qtbot):
    widget, fake = _create_overview(qtbot)
    created = fake.instances[-1]
    fake.instances = fake.instances[:-1]
    widget._refresh_instances()
    fake.instances.append(created)

    with mock.patch.object(
        widget._product_attributes_widget, "set_current_instances"
    ) as set_current_instances:
        widget._on_instances_added({"instance_ids": [created.id]})

    set_current_instances.assert_called_once_with([created], False, set())
    assert widget.get_selected_items().instance_ids == {created.id}
