"""Loader hook plugins must run exactly once per loader method call."""
import pytest

from ayon_core.pipeline.load import plugins as load_plugins
from ayon_core.pipeline.load.plugins import (
    LoaderPlugin,
    LoaderHookPlugin,
    discover_loader_plugins,
    register_loader_plugin,
    deregister_loader_plugin,
    register_loader_hook_plugin,
    deregister_loader_hook_plugin,
)

CALLS = []


class CountingHook(LoaderHookPlugin):
    @classmethod
    def is_compatible(cls, Loader):
        return True

    def pre_load(self, plugin, context, name, namespace, options):
        CALLS.append(("pre_load", type(plugin).__name__))

    def post_load(self, plugin, result, context, name, namespace, options):
        CALLS.append(("post_load", type(plugin).__name__))

    def pre_update(self, plugin, container, context):
        pass

    def post_update(self, plugin, result, container, context):
        pass

    def pre_remove(self, plugin, container):
        pass

    def post_remove(self, plugin, result, container):
        pass


def _make_loaders():
    class BaseTestLoader(LoaderPlugin):
        def load(self, context, name=None, namespace=None, options=None):
            return "loaded"

    class ChildTestLoader(BaseTestLoader):
        pass

    return BaseTestLoader, ChildTestLoader


@pytest.fixture
def registered(monkeypatch):
    monkeypatch.setattr(
        load_plugins, "get_project_settings", lambda project_name: {}
    )
    CALLS.clear()
    base_loader, child_loader = _make_loaders()
    register_loader_hook_plugin(CountingHook)
    register_loader_plugin(base_loader)
    yield base_loader, child_loader
    deregister_loader_plugin(base_loader)
    deregister_loader_hook_plugin(CountingHook)


def test_hooks_run_once_after_repeated_discovery(registered):
    """Loader tool / scene inventory discover loaders many times per session.

    Registered (not path based) loader classes are the same objects on every
    discovery, so the load method must not be wrapped again each time.
    """
    base_loader, _ = registered
    for _ in range(3):
        discover_loader_plugins(project_name="test")

    base_loader().load({}, "name", None, {})

    assert CALLS == [
        ("pre_load", "BaseTestLoader"),
        ("post_load", "BaseTestLoader"),
    ]


def test_hooks_run_once_for_inherited_load(registered):
    """Subclass that does not override 'load' must run hooks once."""
    _, child_loader = registered
    register_loader_plugin(child_loader)
    try:
        discover_loader_plugins(project_name="test")
        child_loader().load({}, "name", None, {})
    finally:
        deregister_loader_plugin(child_loader)

    assert CALLS == [
        ("pre_load", "ChildTestLoader"),
        ("post_load", "ChildTestLoader"),
    ]
