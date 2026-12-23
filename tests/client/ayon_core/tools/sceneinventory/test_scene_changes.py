"""Scene inventory notices that the scene has other containers.

The scene is a list of host records, no server is needed.
"""
from __future__ import annotations

import uuid

import pytest

from ayon_core.lib.events import register_event_callback
from ayon_core.pipeline.load.context import LoadContext
from ayon_core.pipeline.load.structures import ContainerItem
from ayon_core.tools.sceneinventory.models.containers import ContainersModel


class SceneController:
    """Controller of a scene that tests change."""

    def __init__(self, load_context):
        self._load_context = load_context

    def get_load_context(self):
        return self._load_context


class SceneLoadContext:
    """Lists the scene like 'LoadContext', without load plugins."""

    def __init__(self):
        self.scene = []
        self._containers = None

    def reset_containers(self):
        self._containers = None

    def get_containers(self):
        if self._containers is None:
            self._containers = {
                record["scene_identifier"]: ContainerItem(
                    load_plugin_identifier="AbcLoader",
                    project_name="test_project",
                    namespace="",
                    transient_data={"node": object(), "host_record": record},
                    **record,
                )
                for record in self.scene
            }
        return self._containers


def _record(name, repre_id=None):
    return {
        "scene_identifier": name,
        "label": name,
        "representation_id": repre_id or uuid.uuid4().hex,
    }


@pytest.fixture
def scene():
    return SceneLoadContext()


@pytest.fixture
def model(scene):
    scene.scene = [_record("Read1"), _record("Read2")]
    model = ContainersModel(SceneController(scene))
    model.get_container_items()
    return model


def test_same_containers_are_not_a_change(scene, model):
    assert model.have_containers_changed() is False


@pytest.mark.parametrize("change", [
    lambda records: records.append(_record("Read3")),
    lambda records: records.pop(),
    lambda records: records[0].update(representation_id=uuid.uuid4().hex),
    lambda records: records[0].update(label="hero"),
    lambda records: records[0].update(parent_scene_identifier="Read2"),
])
def test_changed_scene(scene, model, change):
    change(scene.scene)
    assert model.have_containers_changed() is True


def test_switching_back_to_the_shown_comp_clears_the_change(scene, model):
    shown_comp = scene.scene
    scene.scene = [_record("Read1")]
    assert model.have_containers_changed() is True
    scene.scene = shown_comp
    assert model.have_containers_changed() is False


@pytest.mark.parametrize("parents, expected", [
    ({"Read1": "Read1"}, {"Read1": None, "Read2": None}),
    ({"Read1": "Read2", "Read2": "Read1"}, {"Read1": None, "Read2": "Read1"}),
    ({"Read1": "deleted"}, {"Read1": "deleted", "Read2": None}),
])
def test_containers_that_are_their_own_parent(scene, parents, expected):
    scene.scene = [
        {**_record(name), "parent_scene_identifier": parents.get(name)}
        for name in ("Read1", "Read2")
    ]
    model = ContainersModel(SceneController(scene))
    assert {
        item.item_id: item.parent_item_id
        for item in model.get_container_items()
    } == expected
    assert model.have_containers_changed() is False


def test_operations_skip_containers_that_changed(scene, model):
    # Another comp has another node with the same name, and no Read2
    scene.scene = [_record("Read1"), _record("Read3")]
    assert model.get_load_containers(["Read1", "Read2", "Read3"]) == {
        "Read1": None, "Read2": None, "Read3": None
    }


def test_operations_keep_working_when_other_containers_changed(scene, model):
    scene.scene.pop()
    containers = model.get_load_containers(["Read1", "Read2"])
    assert containers["Read1"].id == "Read1"
    assert containers["Read2"] is None


def test_operations_use_the_current_nodes(scene, model):
    # Reopening the scene creates new nodes
    old = model.get_load_containers(["Read1"])["Read1"]
    new = model.get_load_containers(["Read1"])["Read1"]
    assert new.transient_data["node"] is not old.transient_data["node"]


def test_inventory_actions_get_current_records_only(scene, model):
    scene.scene.pop()
    assert model.get_containers_by_item_ids(["Read1", "Read2"]) == {
        "Read1": scene.scene[0]
    }


def test_load_context_tells_about_finished_operations():
    operations = []

    def on_change(event):
        operations.append(event["operation"])

    # Callbacks are referenced weakly, 'on_change' must stay alive
    callback = register_event_callback("containers.changed", on_change)
    try:
        load_context = LoadContext(host=None)
        load_context.remove_containers([])
        with load_context._operation_scope("update"):
            load_context.remove_containers([])
    finally:
        callback.deregister()
    assert operations == ["remove", "update"]
