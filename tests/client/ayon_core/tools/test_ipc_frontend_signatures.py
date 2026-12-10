"""IPC frontends must accept the same arguments as their interfaces.

Tool widgets call the controller with arguments of the abstract
interface. A frontend method with a different signature fails only when
the widget calls it, e.g. 'reset(force)' broke workfiles tool refresh.
"""
from __future__ import annotations

import importlib
import inspect

import pytest

FRONTENDS = (
    ("loader", "IPCLoaderFrontend"),
    ("browser", "IPCBrowserFrontend"),
    ("workfiles", "IPCWorkfilesFrontend"),
    ("publisher", "IPCPublisherFrontend"),
    ("sceneinventory", "IPCSceneInventoryFrontend"),
    ("workfile_template_build", "IPCTemplateBuildFrontend"),
)
_POSITIONAL = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)


def _get_frontend_class(package: str, class_name: str) -> type:
    module = importlib.import_module(
        f"ayon_core.tools.{package}.ipc_frontend_control"
    )
    return getattr(module, class_name)


def _iter_interface_methods(cls: type):
    for base in cls.__mro__[1:]:
        if not base.__module__.startswith("ayon_core.tools."):
            continue
        for name, func in vars(base).items():
            if name.startswith("_") or not inspect.isfunction(func):
                continue
            yield base, name, func


def _signature_issue(interface_func, impl_func) -> str | None:
    """Describe why implementation can't be called like the interface."""
    expected = inspect.signature(interface_func).parameters
    actual = inspect.signature(impl_func).parameters
    accepts_kwargs = any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in actual.values()
    )
    missing = [
        name
        for name, param in expected.items()
        if param.kind not in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        )
        and name not in actual
        and not accepts_kwargs
    ]
    if missing:
        return f"missing arguments {missing}"

    for name, param in actual.items():
        if param.kind not in _POSITIONAL:
            continue
        if param.default is not inspect.Parameter.empty:
            continue
        expected_param = expected.get(name)
        if (
            expected_param is not None
            and expected_param.default is not inspect.Parameter.empty
        ):
            return f"argument '{name}' has no default value"
    return None


@pytest.mark.parametrize(("package", "class_name"), FRONTENDS)
def test_frontend_matches_interface(package: str, class_name: str):
    cls = _get_frontend_class(package, class_name)
    issues = []
    for base, name, interface_func in _iter_interface_methods(cls):
        impl_func = getattr(cls, name, None)
        if impl_func is None or impl_func is interface_func:
            continue
        if not inspect.isfunction(impl_func):
            continue
        issue = _signature_issue(interface_func, impl_func)
        if issue:
            issues.append(f"{name} ({base.__name__}): {issue}")
    assert not issues, "\n".join(issues)
