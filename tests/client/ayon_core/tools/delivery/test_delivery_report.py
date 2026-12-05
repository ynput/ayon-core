"""Tests of the report shown after delivery."""
from __future__ import annotations

import collections

from ayon_core.pipeline.delivery import DeliveryRecipe
from ayon_core.tools.delivery import delivery as delivery_module
from ayon_core.tools.delivery.delivery import DeliveryOptionsDialog

TEMPLATE_NAME = "client"


class _FakeAnatomy:
    def __init__(self, *args, **kwargs):
        self.templates = {
            "delivery": {
                TEMPLATE_NAME: {
                    "directory": "{root[work]}/delivery/{folder[name]}",
                    "file": "{product[name]}_v{version:0>3}.{ext}",
                },
            },
        }


def _repre(repre_id, version):
    return {
        "id": repre_id,
        "name": "exr",
        "versionId": f"version-{version}",
        "context": {"ext": "exr"},
        "files": [{"path": f"{{root[work]}}/{repre_id}.exr", "size": 1}],
    }


def test_report_lists_every_failed_representation(qtbot, monkeypatch):
    """Each representation failing the template check must be reported."""
    repres = [_repre("repre-1", 1), _repre("repre-2", 2)]
    template_data = {
        repre["id"]: {
            "folder": {"path": "/shots/sh010", "name": "sh010"},
            "product": {"name": "renderMain", "basetype": "render"},
            "version": idx,
        }
        for idx, repre in enumerate(repres, 1)
    }

    monkeypatch.setattr(delivery_module, "Anatomy", _FakeAnatomy)
    monkeypatch.setattr(
        delivery_module.ayon_api,
        "get_representations",
        lambda *args, **kwargs: list(repres),
    )
    monkeypatch.setattr(
        delivery_module, "get_project_settings", lambda *args: {}
    )
    monkeypatch.setattr(
        delivery_module,
        "get_representations_delivery_template_data",
        lambda *args: template_data,
    )
    monkeypatch.setattr(
        delivery_module,
        "get_delivery_recipes",
        lambda *args: [DeliveryRecipe(TEMPLATE_NAME, TEMPLATE_NAME)],
    )
    monkeypatch.setattr(
        delivery_module, "filter_delivery_template_names", lambda *a: []
    )
    monkeypatch.setattr(
        delivery_module, "get_delivery_tool_settings", lambda *args: {}
    )
    monkeypatch.setattr(
        delivery_module,
        "get_representation_path_with_anatomy",
        lambda repre, anatomy: repre["files"][0]["path"],
    )

    def _check_destination_path(repre_id, *args, **kwargs):
        # Same report as 'check_destination_path' for missing keys
        report_items = collections.defaultdict(list)
        msg = (
            "Missing keys in Representation's context"
            f" for anatomy template \"{TEMPLATE_NAME}\"."
        )
        report_items[msg].append(f"Representation: {repre_id}<br>")
        return report_items

    monkeypatch.setattr(
        delivery_module, "check_destination_path", _check_destination_path
    )

    dialog = DeliveryOptionsDialog("test_project", ["version-1", "version-2"])
    qtbot.addWidget(dialog)
    dialog.repre_list.selectAll()

    dialog.deliver()

    report = dialog.text_area.toPlainText()
    assert "repre-1" in report
    assert "repre-2" in report
