"""Folder/Task labels are highlighted when not the current context."""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.tools.publisher.widgets.product_context import (
    GlobalAttrsWidget,
)


def _item(folder_path, task_name, instance_id="1"):
    return mock.Mock(
        id=instance_id,
        folder_path=folder_path,
        task_name=task_name,
        variant="Main",
        product_base_type="model",
        product_name="modelMain",
        creator_identifier="io.test.model",
        has_promised_context=False,
    )


def _make_widget(current_folder_path, current_task_name):
    controller = mock.MagicMock()
    controller.get_current_folder_path.return_value = current_folder_path
    controller.get_current_task_name.return_value = current_task_name
    # A mock would record the widget's callbacks, and the reference cycle
    #   would let the garbage collector delete the widget from any thread
    controller.register_event_callback = lambda *args, **kwargs: None
    return GlobalAttrsWidget(controller, None)


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([_item("/shots/sh010", "comp")], ("", "")),
        ([_item("/shots/sh020", "comp")], ("1", "")),
        ([_item("/shots/sh010", "lighting")], ("", "1")),
        (
            [
                _item("/shots/sh010", "comp", "1"),
                _item("/shots/sh020", "lighting", "2"),
            ],
            ("1", "1"),
        ),
        ([], ("", "")),
    ],
)
def test_context_labels_overridden(qapp, items, expected):
    widget = _make_widget("/shots/sh010", "comp")

    widget.set_current_instances(items)

    overridden = (
        widget._folder_label.property("overridden") or "",
        widget._task_label.property("overridden") or "",
    )
    assert overridden == expected
    if expected[0]:
        assert "/shots/sh010" in widget._folder_label.toolTip()


def test_context_labels_follow_applied_folder_change(qapp):
    widget = _make_widget("/shots/sh010", "comp")
    controller = widget._controller
    controller.get_product_name.return_value = "modelMain"
    folder_widget = widget.folder_value_widget
    widget.set_current_instances([_item("/shots/sh010", "comp")])

    # Changes made by the widget itself do not trigger value change event
    for folder_path, expected in (
        ("/shots/sh020", "1"),
        ("/shots/sh010", ""),
    ):
        folder_widget.has_value_changed = lambda: True
        folder_widget.get_selected_items = lambda: [folder_path]
        folder_widget.confirm_value = lambda: None
        controller.get_instance_items_by_id.return_value = {
            "1": _item(folder_path, "comp")
        }

        widget._apply_changes()

        assert (widget._folder_label.property("overridden") or "") == expected


def test_no_highlight_without_current_context(qapp):
    # e.g. Tray Publisher has no current folder
    widget = _make_widget(None, None)

    widget.set_current_instances([_item("/shots/sh020", "lighting")])

    assert not widget._folder_label.property("overridden")
    assert not widget._task_label.property("overridden")
