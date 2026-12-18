"""Publisher passes the edited instance to creator on product name update."""
from __future__ import annotations

from unittest.mock import patch

from ayon_core.tools.publisher.control import PublisherController

from tests.client.ayon_core.pipeline.create.test_create_context import (  # noqa: F401
    _ContextStoringHost,
    _TestCreator,
    server_calls,
)


def test_product_name_update_gets_instance(
    server_calls, monkeypatch  # noqa: F811
):
    """Creator gets the instance of which the product name is updated."""
    instances = []

    def get_product_name(self, *args, instance=None, **kwargs):
        instances.append(instance)
        return "product"

    monkeypatch.setattr(_TestCreator, "get_product_name", get_product_name)

    with patch(
        "ayon_core.tools.publisher.control.registered_host",
        _ContextStoringHost,
    ):
        controller = PublisherController()
    monkeypatch.setattr(
        controller, "get_folder_item_by_path", lambda *args: None
    )
    monkeypatch.setattr(controller, "get_project_entity", lambda *args: None)
    controller._create_model.reset()

    item = controller.get_instance_items()[0]
    controller.get_product_name(
        item.creator_identifier,
        item.product_type,
        "changed",
        item.folder_path,
        item.task_name,
        item.id,
    )

    assert [getattr(instance, "id", None) for instance in instances] == [
        item.id
    ]
