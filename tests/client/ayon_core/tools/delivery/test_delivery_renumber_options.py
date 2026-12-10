"""Delivery disables renumbering when templates keep frame numbers."""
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


def _make_dialog(template_by_repre, selected):
    dialog = mock.Mock()
    dialog.templates = TEMPLATES
    dialog.dropdown.currentData.return_value = mock.Mock()
    dialog._get_selected_repres.return_value = selected
    dialog._repres_by_name = {
        name: [{"name": name}] for name in template_by_repre
    }
    dialog._resolve_template.side_effect = lambda repre, _recipe: mock.Mock(
        template_name=template_by_repre[repre["name"]]
    )
    # Labels and inputs of 'Renumber Frame' and 'Renumber start frame'
    dialog._renumber_widgets = [mock.Mock() for _ in range(4)]
    return dialog


@pytest.mark.parametrize(
    ("template_by_repre", "selected", "enabled", "tooltip_part"),
    [
        ({"exr": "plain"}, ["exr"], True, None),
        # Template missing in anatomy is not delivered
        ({"exr": "missing"}, ["exr"], True, None),
        (
            {"exr": "published"}, ["exr"], False,
            "Frames can't be renumbered: template 'published' keeps",
        ),
        # All representations are used when none is selected
        ({"exr": "published"}, [], False, "template 'published'"),
        ({"exr": "plain", "mov": "original"}, ["exr"], True, None),
        # Override template of one representation
        (
            {"exr": "plain", "mov": "original"}, ["exr", "mov"], True,
            "Frames of some representations are not renumbered:"
            " template 'original' keeps",
        ),
        (
            {"exr": "published", "mov": "original"}, ["exr", "mov"], False,
            "templates 'original', 'published' keep",
        ),
    ],
)
def test_renumber_options_state(
    template_by_repre, selected, enabled, tooltip_part
):
    dialog = _make_dialog(template_by_repre, selected)

    DeliveryOptionsDialog._update_renumber_state(dialog)

    for widget in dialog._renumber_widgets:
        widget.setEnabled.assert_called_once_with(enabled)
        tooltip = widget.setToolTip.call_args.args[0]
        if tooltip_part is None:
            assert tooltip == ""
        else:
            assert tooltip_part in tooltip
