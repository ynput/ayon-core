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
                    transient_data={"node": object()},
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


def test_rows_keep_their_containers_when_the_scene_changed(scene, model):
    shown = model.get_load_containers(["Read1"])["Read1"]
    # Another comp has a node with the same name
    scene.scene = [_record("Read1")]
    model.have_containers_changed()
    assert model.get_load_containers(["Read1"])["Read1"] is shown


def test_reopened_scene_uses_its_new_nodes(scene, model):
    old = model.get_load_containers(["Read1"])["Read1"]
    model.have_containers_changed()
    new = model.get_load_containers(["Read1"])["Read1"]
    assert new.transient_data["node"] is not old.transient_data["node"]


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
