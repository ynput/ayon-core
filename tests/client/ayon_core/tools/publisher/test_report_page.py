"""Tests for the error description on the publisher report page."""
from __future__ import annotations

from qtpy import QtGui

from ayon_core.tools.publisher.abstract import UIPublishErrorItem
from ayon_core.tools.publisher.widgets.report_page import PublishFailWidget


def _error_item(description, description_is_markdown):
    return UIPublishErrorItem(
        instance_id=None,
        instance_label=None,
        plugin_id="plugin",
        is_context_plugin=True,
        is_validation_error=True,
        title="Title",
        description=description,
        detail=None,
        description_is_markdown=description_is_markdown,
    )


def test_plain_text_description_keeps_line_breaks(qtbot):
    widget = PublishFailWidget(None)
    qtbot.addWidget(widget)
    description = "First line.\nNode: /out/rop <x>\nPath: C:\\proj\\_temp"

    widget.set_error_item(_error_item(description, False))

    assert widget._error_description_input.toPlainText() == description


def test_markdown_description_is_rendered(qtbot):
    widget = PublishFailWidget(None)
    qtbot.addWidget(widget)

    widget.set_error_item(_error_item("Some **bold**\ntext", True))

    assert widget._error_description_input.toPlainText() == "Some bold text"


def test_plain_text_description_does_not_keep_previous_format(qtbot):
    widget = PublishFailWidget(None)
    qtbot.addWidget(widget)
    text_input = widget._error_description_input
    widget.set_error_item(_error_item("## Heading", True))
    cursor = text_input.textCursor()
    cursor.setPosition(1)
    text_input.setTextCursor(cursor)

    widget.set_error_item(_error_item("Plain", False))

    cursor = QtGui.QTextCursor(text_input.document())
    cursor.setPosition(1)
    char_format = cursor.charFormat()
    assert not char_format.font().bold()
    assert not char_format.hasProperty(
        QtGui.QTextFormat.FontSizeAdjustment
    )
