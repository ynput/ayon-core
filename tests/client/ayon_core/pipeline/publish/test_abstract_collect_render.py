"""AbstractCollectRender runs early, with only early context data."""
from __future__ import annotations

from unittest.mock import patch

import pyblish.api

from ayon_core.pipeline.publish import AbstractCollectRender, RenderInstance
from ayon_core.plugins.publish.collect_context_entities import (
    CollectContextEntities,
)
from ayon_core.plugins.publish.collect_instance_entities import (
    CollectInstanceEntities,
)
from ayon_core.plugins.publish.collect_scene_version import (
    CollectSceneVersion,
)


class _CollectRender(AbstractCollectRender):
    sync_workfile_version = True

    def get_instances(self, context):
        source_instance = context.create_instance("renderMain")
        source_instance.data["families"] = ["render"]
        return [
            RenderInstance(
                version=None,
                time="",
                source=context.data["currentFile"],
                label="renderMain",
                family="render",
                productType="render",
                productName="renderMain",
                folderPath="/shots/sh010",
                task="comp",
                attachTo=False,
                setMembers=[],
                publish=True,
                name="renderMain",
                resolutionWidth=1920,
                resolutionHeight=1080,
                pixelAspect=1.0,
                frameStart=1001,
                frameEnd=1010,
                frameStep=1,
                source_instance=source_instance,
            )
        ]

    def get_expected_files(self, render_instance):
        return [
            f"/renders/renderMain.{frame}.exr"
            for frame in range(
                render_instance.frameStart, render_instance.frameEnd + 1
            )
        ]


def test_order_between_context_and_instance_collectors():
    order = AbstractCollectRender.order
    assert CollectContextEntities.order < order
    assert CollectSceneVersion.order < order
    assert order < CollectInstanceEntities.order


def test_process_with_early_context_data_only():
    context = pyblish.api.Context()
    # Data collected before 'AbstractCollectRender.order', no 'user'
    context.data.update({
        "currentFile": "/work/sh010_comp_v003.comp",
        "version": 3,
        "frameStart": 1001,
        "frameEnd": 1010,
        "handleStart": 0,
        "handleEnd": 0,
        "frameStartHandle": 1001,
        "frameEndHandle": 1010,
    })

    with patch(
        "ayon_core.lib.local_settings.get_ayon_user_entity",
        return_value={"name": "artist"},
    ):
        _CollectRender().process(context)

    assert len(context) == 1
    instance_data = context[0].data
    assert instance_data["author"] == "artist"
    assert instance_data["version"] == 3
    assert instance_data["frameStart"] == 1001
    assert instance_data["frameEnd"] == 1010
    assert len(instance_data["expectedFiles"]) == 10
