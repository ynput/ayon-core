"""Tests for integrating hero versions of multiple instances together."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyblish.api
import pytest

from ayon_core.plugins.publish import integrate_hero_version
from ayon_core.plugins.publish.integrate_hero_version import (
    HeroItem,
    IntegrateHeroVersion,
)

PRODUCTS = ("modelA", "modelB", "modelNew")


@pytest.mark.parametrize(
    "product_base_type, families, expected",
    (
        ("model", [], ["active"]),
        ("custom", ["model"], ["active"]),
        ("custom", [], []),
    )
)
def test_optional_per_instance(product_base_type, families, expected):
    instance = SimpleNamespace(
        product_base_type=product_base_type, families=families
    )
    attr_defs = IntegrateHeroVersion.get_attr_defs_for_instance(None, instance)

    assert [attr_def.key for attr_def in attr_defs] == expected
    assert IntegrateHeroVersion.get_attr_defs_for_context(None) == []


def test_process_skips_inactive_instances(monkeypatch: pytest.MonkeyPatch):
    context = pyblish.api.Context()
    context.data["anatomy"] = SimpleNamespace(project_name="project")
    for name, family, data in (
        ("default", "model", {}),
        ("other family", "camera", {}),
        ("not published", "model", {"publish": False}),
        ("toggled off", "model", {
            "publish_attributes": {"IntegrateHeroVersion": {"active": False}}
        }),
    ):
        context.create_instance(name, family=family, productName=name, **data)

    integrated = []
    plugin = IntegrateHeroVersion()
    monkeypatch.setattr(plugin, "_prepare_item", lambda instance: instance)
    monkeypatch.setattr(
        plugin,
        "_integrate_items",
        lambda _project_name, items: integrated.extend(items),
    )
    plugin.process(context)

    assert [instance.name for instance in integrated] == ["default"]


class _Integration:
    """Integrate products, where all but the last have a hero version."""

    def __init__(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.root = root
        self.commits = 0
        self.failing_product = None
        for name in PRODUCTS[:-1]:
            (root / name).mkdir()
            (root / name / "old").touch()

        self._items = [
            HeroItem(
                SimpleNamespace(name=name),
                "default",
                {"id": f"{name}_v001", "productId": name, "version": 1},
                {},
            )
            for name in PRODUCTS
        ]
        self._plugin = IntegrateHeroVersion()
        for method in (
            "get_publish_dir", "_prepare_hero_version", "integrate_instance"
        ):
            monkeypatch.setattr(self._plugin, method, getattr(self, method))

        module = integrate_hero_version
        monkeypatch.setattr(module.ayon_api, "get_hero_versions", self._heroes)
        monkeypatch.setattr(
            module.ayon_api, "get_representations", lambda *_, **__: []
        )
        monkeypatch.setattr(
            module, "OperationsSession", lambda: SimpleNamespace(
                commit=self._commit
            )
        )

    def run(self) -> None:
        self._plugin._integrate_items("project", self._items)

    def get_files(self) -> dict[str, list[str]]:
        return {
            path.name: sorted(os.listdir(path)) for path in self.root.iterdir()
        }

    def get_publish_dir(self, instance: Any, _template_key: str) -> str:
        return str(self.root / instance.name)

    def integrate_instance(self, item: HeroItem, *_args) -> None:
        name = item.instance.name
        (self.root / name).mkdir()
        (self.root / name / "new").touch()
        if name == self.failing_product:
            raise OSError("Failed to copy")

    @staticmethod
    def _prepare_hero_version(*_args) -> dict[str, Any]:
        return {}

    @staticmethod
    def _heroes(_project_name: str, product_ids: set[str]):
        return [
            {"id": f"{product_id}_hero", "productId": product_id}
            for product_id in product_ids
            if product_id != PRODUCTS[-1]
        ]

    def _commit(self) -> None:
        if self.failing_product == "commit":
            raise OSError("Failed to commit")
        self.commits += 1


@pytest.fixture
def integration(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> _Integration:
    return _Integration(tmp_path_factory.mktemp("heroes"), monkeypatch)


def test_all_products_use_single_commit(integration: _Integration):
    integration.run()

    assert integration.commits == 1
    assert integration.get_files() == {name: ["new"] for name in PRODUCTS}


@pytest.mark.parametrize("failing_product", (PRODUCTS[-1], "commit"))
def test_failure_keeps_all_previous_hero_versions(
    integration: _Integration, failing_product: str
):
    integration.failing_product = failing_product
    with pytest.raises(OSError, match="Failed to"):
        integration.run()

    assert integration.commits == 0
    assert integration.get_files() == {
        name: ["old"] for name in PRODUCTS[:-1]
    }
