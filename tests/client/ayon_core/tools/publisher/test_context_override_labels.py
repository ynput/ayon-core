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


def test_no_highlight_without_current_context(qapp):
    # e.g. Tray Publisher has no current folder
    widget = _make_widget(None, None)

    widget.set_current_instances([_item("/shots/sh020", "lighting")])

    assert not widget._folder_label.property("overridden")
    assert not widget._task_label.property("overridden")
