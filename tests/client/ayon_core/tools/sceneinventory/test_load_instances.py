"""Scene inventory lists load instances and acts on the selected ones.

The load plugin is shaped like Resolve: a container per media pool item,
the timeline clips that use it are its load instances.

Load plugins are injected through a patched discovery, no server is
needed.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from ayon_core.pipeline.load import context as context_module
from ayon_core.pipeline.load.plugins import (
    LoaderHookPlugin,
    LoaderPlugin,
    LoadPlugin,
)
from ayon_core.pipeline.load.structures import (
    ContainerItem,
    LoadInstance,
    RepresentationContext,
)
from ayon_core.tools.sceneinventory.control import (
    CONTAINER_CHANGED_ERROR,
    SceneInventoryController,
)

PROJECT_NAME = "test_project"
# Media pool item id -> {"repre_id": str, "locked": bool}
MEDIA: dict[str, dict] = {}
# Clip id -> (clip name, media pool item id)
CLIPS: dict[str, tuple[str, str]] = {}
CALLS: list[tuple] = []


class FakeHost:
    name = "fake"

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_containers(self):
        return []


def make_context(repre_id=None):
    return RepresentationContext(
        project_entity={"name": PROJECT_NAME},
        folder_entity={"id": uuid.uuid4().hex, "path": "/shots/sh010"},
        product_entity={
            "id": uuid.uuid4().hex,
            "name": "plateMain",
            "productType": "plate",
            "productBaseType": "plate",
        },
        version_entity={"id": uuid.uuid4().hex, "version": 1},
        representation_entity={
            "id": repre_id or uuid.uuid4().hex,
            "name": "exr",
            "context": {"ext": "exr"},
        },
    )


class MediaPoolPlugin(LoadPlugin):
    label = "Media pool"
    product_base_types = {"plate"}
    representations = {"exr"}
    extensions = {"exr"}

    def collect_containers(self):
        return [
            ContainerItem(
                load_plugin_identifier=self.identifier,
                scene_identifier=media_id,
                project_name=PROJECT_NAME,
                representation_id=media["repre_id"],
                label=media_id,
                namespace=media_id,
                version_locked=media["locked"],
                load_instances=[
                    LoadInstance(clip_id, name)
                    for clip_id, (name, clip_media_id) in CLIPS.items()
                    if clip_media_id == media_id
                ],
            )
            for media_id, media in MEDIA.items()
        ]

    def _update_container(self, container, context):
        CALLS.append(("update", container.id, []))

    def _update_load_instances(self, container, context, load_instance_ids):
        CALLS.append(("update", container.id, load_instance_ids))
        return []

    def _remove_container(self, container):
        CALLS.append(("remove", container.id, []))

    def _remove_load_instances(self, container, load_instance_ids):
        CALLS.append(("remove", container.id, load_instance_ids))


@pytest.fixture
def controller(monkeypatch):
    MEDIA.clear()
    CLIPS.clear()
    CALLS.clear()
    contexts = {}
    monkeypatch.setattr(
        context_module, "get_project_settings", lambda project_name: {}
    )
    monkeypatch.setattr(
        context_module,
        "discover_with_report",
        lambda superclasses: {
            LoadPlugin: SimpleNamespace(plugins=[MediaPoolPlugin]),
            LoaderPlugin: SimpleNamespace(plugins=[]),
            LoaderHookPlugin: SimpleNamespace(plugins=[]),
        },
    )
    monkeypatch.setattr(
        context_module.LoadContext,
        "get_representation_contexts",
        lambda self, ids, project_name=None: {
            repre_id: contexts.setdefault(repre_id, make_context(repre_id))
            for repre_id in ids
        },
    )
    monkeypatch.setattr(
        context_module.LoadContext,
        "_get_update_contexts",
        lambda self, project_name, items_by_index: {
            index: make_context() for index in items_by_index
        },
    )
    return SceneInventoryController(FakeHost())


def add_media(clip_names=(), locked=False):
    media_id = f"media_{len(MEDIA)}"
    MEDIA[media_id] = {"repre_id": uuid.uuid4().hex, "locked": locked}
    for name in clip_names:
        CLIPS[uuid.uuid4().hex] = (name, media_id)
    return media_id


def get_items(controller, media_id):
    container_item, *load_instance_items = (
        item
        for item in controller.get_container_items()
        if item.container_id == media_id
    )
    return container_item, load_instance_items


def test_items_list_load_instances(controller):
    media_id = add_media(["sh010", "sh020", "sh030"])
    unused_id = add_media()

    container_item, load_instance_items = get_items(controller, media_id)
    unused_item, unused_load_instance_items = get_items(
        controller, unused_id
    )

    assert [item.label for item in load_instance_items] == [
        "sh010", "sh020", "sh030"
    ]
    assert [item.load_instance_id for item in load_instance_items] == list(
        CLIPS
    )
    for item in load_instance_items:
        assert item.parent_item_id == media_id
        assert item.representation_id == container_item.representation_id
        assert item.item_id not in (media_id, item.load_instance_id)
    assert container_item.load_instance_id is None
    assert unused_item.load_instance_id is None
    assert unused_load_instance_items == []


def test_remove_load_instance_keeps_container(controller):
    media_id = add_media(["sh010", "sh020"])
    _, load_instance_items = get_items(controller, media_id)
    item = load_instance_items[1]

    errors = controller.remove_containers([item.item_id])

    assert errors == []
    assert CALLS == [("remove", media_id, [item.load_instance_id])]


def test_load_instances_that_changed_are_skipped(controller):
    media_id = add_media(["sh010", "sh020"])
    _, (deleted, kept) = get_items(controller, media_id)
    del CLIPS[deleted.load_instance_id]
    assert controller.have_containers_changed() is True

    errors = controller.remove_containers([deleted.item_id, kept.item_id])

    assert errors == [(deleted.item_id, CONTAINER_CHANGED_ERROR)]
    assert CALLS == [("remove", media_id, [kept.load_instance_id])]


def test_container_item_wins_over_its_load_instances(controller):
    media_id = add_media(["sh010", "sh020"])
    container_item, load_instance_items = get_items(controller, media_id)

    errors = controller.remove_containers(
        [load_instance_items[0].item_id, container_item.item_id]
    )

    assert errors == []
    assert CALLS == [("remove", media_id, [])]


def test_switch_merges_load_instances_of_one_container(controller):
    media_id = add_media(["sh010", "sh020", "sh030"])
    _, load_instance_items = get_items(controller, media_id)
    selected = load_instance_items[:2]
    repre_id = uuid.uuid4().hex

    errors = controller.change_representations(
        PROJECT_NAME,
        [item.item_id for item in selected],
        [repre_id] * len(selected),
    )

    assert errors == []
    assert CALLS == [
        ("update", media_id, [item.load_instance_id for item in selected])
    ]


def test_update_load_instance_of_locked_container(controller):
    media_id = add_media(["sh010", "sh020"], locked=True)
    container_item, load_instance_items = get_items(controller, media_id)
    item = load_instance_items[0]

    errors = controller.update_containers(
        [container_item.item_id, item.item_id], [-1, -1]
    )

    assert errors == []
    assert CALLS == [("update", media_id, [item.load_instance_id])]
