"""Creators without a usable icon get a generic product icon."""

from __future__ import annotations

import pytest

from ayon_core.tools.publisher.widgets.widgets import get_creator_qt_icon


@pytest.mark.parametrize("icon_def", [None, "", "no-such-icon-name"])
def test_missing_icon_uses_generic_icon(qtbot, icon_def):
    icon = get_creator_qt_icon(icon_def)

    assert not icon.isNull()
    assert icon.cacheKey() == get_creator_qt_icon(None).cacheKey()


def test_creator_icon_is_used(qtbot):
    icon = get_creator_qt_icon("fa5s.eye")

    assert not icon.isNull()
    assert icon.cacheKey() != get_creator_qt_icon(None).cacheKey()
