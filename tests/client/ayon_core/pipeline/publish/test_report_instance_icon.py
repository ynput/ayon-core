"""Instances created during publishing can define their report icon."""
from __future__ import annotations

import pyblish.api

from ayon_core.pipeline.publish.report import PublishInstanceInfo


def _make_instance(**data):
    context = pyblish.api.Context()
    instance = context.create_instance(name="usdShot_sh010")
    instance.data.update(data)
    return instance


def test_instance_info_takes_icon_from_instance_data():
    instance = _make_instance(label="usdShot", icon="link")

    info = PublishInstanceInfo.from_instance(instance)

    assert info.icon == "link"
    data = info.to_data()
    assert data["icon"] == "link"
    assert PublishInstanceInfo.from_data(data, info.id).icon == "link"


def test_instance_info_without_icon():
    info = PublishInstanceInfo.from_instance(_make_instance(label="model"))
    assert info.icon is None

    # Reports saved before the icon was stored
    data = info.to_data()
    data.pop("icon")
    assert PublishInstanceInfo.from_data(data, info.id).icon is None
