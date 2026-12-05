"""Tests for CollectAnatomyInstanceData."""
from __future__ import annotations

import pyblish.api

from ayon_core.plugins.publish.collect_anatomy_instance_data import (
    CollectAnatomyInstanceData,
)


def _fill_anatomy_data(**instance_data) -> dict:
    context = pyblish.api.Context()
    context.data["projectEntity"] = {"taskTypes": []}
    context.data["anatomyData"] = {"project": {"name": "test"}}
    instance = context.create_instance("modelMain")
    instance.data.update({
        "name": "modelMain",
        "productName": "modelMain",
        "productType": "model",
        "version": 1,
    })
    instance.data.update(instance_data)

    CollectAnatomyInstanceData().fill_anatomy_data(context)
    return instance.data["anatomyData"]


def test_product_variant_in_anatomy_data():
    anatomy_data = _fill_anatomy_data(variant="Main")
    assert anatomy_data["product"] == {
        "name": "modelMain",
        "type": "model",
        "basetype": "model",
        "variant": "Main",
    }


def test_instance_without_variant():
    anatomy_data = _fill_anatomy_data()
    assert "variant" not in anatomy_data["product"]
