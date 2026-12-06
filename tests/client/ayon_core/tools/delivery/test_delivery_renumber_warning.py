"""Delivery warns when frames can't be renumbered with the template."""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.tools.delivery.delivery import DeliveryOptionsDialog

TEMPLATES = {
    "plain": {
        "directory": "{root[delivery]}/{project[name]}/{folder[name]}",
        "file": "{product[name]}_v{version:0>3}.{frame}.{ext}",
    },
    "published": {
        "directory": "{root[delivery]}/{project[name]}/{folder[name]}",
        "file": "{publishedFilename}",
    },
    "original": {
        "directory": "{root[delivery]}/{project[name]}/{folder[name]}",
        "file": "{originalBasename}.{ext}",
    },
}


def _make_dialog(template_by_repre, renumber=True):
    dialog = mock.Mock()
    dialog.templates = TEMPLATES
    dialog.renumber_frame.isChecked.return_value = renumber
    dialog.dropdown.currentData.return_value = mock.Mock()
    dialog._get_selected_repres.return_value = list(template_by_repre)
    dialog._repres_by_name = {
        name: [{"name": name}] for name in template_by_repre
    }
    dialog._resolve_template.side_effect = lambda repre, _recipe: mock.Mock(
        template_name=template_by_repre[repre["name"]]
    )
    return dialog


@pytest.mark.parametrize(
    ("template_by_repre", "renumber", "expected_names"),
    [
        ({"exr": "plain"}, True, None),
        ({"exr": "published"}, False, None),
        ({"exr": "published"}, True, "'published'"),
        # Override template of one representation
        ({"exr": "plain", "mov": "original"}, True, "'original'"),
        (
            {"exr": "published", "mov": "original"}, True,
            "'original, published'",
        ),
    ],
)
def test_renumber_warning(template_by_repre, renumber, expected_names):
    dialog = _make_dialog(template_by_repre, renumber)

    DeliveryOptionsDialog._update_renumber_warning(dialog)

    visible = dialog.renumber_warning.setVisible.call_args.args[0]
    assert visible is (expected_names is not None)
    if expected_names:
        text = dialog.renumber_warning.setText.call_args.args[0]
        assert expected_names in text
