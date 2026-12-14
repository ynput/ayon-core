"""Tests for serializing the publisher's 'CreatorItem'."""

from __future__ import annotations

import json

import pytest

from ayon_core.lib import AwesomeFontIcon, MaterialSymbolsIcon, PathIcon
from ayon_core.tools.publisher.models.create import (
    CreatorItem,
    CreatorTypes,
    CreatorUIItem,
)


def _creator_item(icon) -> CreatorItem:
    return CreatorItem(
        identifier="io.ayon.creators.test.render",
        creator_type=CreatorTypes.artist,
        product_base_type="render",
        label="Render",
        group_label="Render",
        icon=icon,
        description="Render description",
        detailed_description=None,
        default_variant="Main",
        default_variants=["Main"],
        create_allow_context_change=True,
        create_allow_thumbnail=False,
        show_order=10,
        ui_items=[CreatorUIItem("render", "Render")],
    )


@pytest.mark.parametrize(
    "icon",
    [
        MaterialSymbolsIcon("movie", color="#ff0000", fill=True),
        AwesomeFontIcon("fa.film"),
        PathIcon("/icons/render.png"),
        {"type": "material-symbols", "name": "movie"},
        "fa.film",
        None,
    ],
)
def test_creator_item_json_round_trip(icon):
    item = _creator_item(icon)

    data = json.loads(json.dumps(item.to_data()))
    restored = CreatorItem.from_data(data)

    assert restored.icon == icon
    assert restored.creator_type is CreatorTypes.artist
    assert restored.ui_items[0].product_type == "render"
