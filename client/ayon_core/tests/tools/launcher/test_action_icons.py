"""Tests for icons of launcher actions."""

from __future__ import annotations

import pytest

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon, UrlIcon
from ayon_core.tools.launcher.ui.actions_widget import _get_action_icon
from ayon_core.tools.utils import get_qt_icon, lib


@pytest.fixture
def fallback_key(qapp, monkeypatch):
    monkeypatch.setattr(lib._IconsCache, "_cache", {})
    return get_qt_icon(MaterialSymbolsIcon("category")).cacheKey()


@pytest.mark.parametrize("icon_def", [
    None,
    {},
    {"type": "path"},
    UrlIcon("https://example.com/missing.png"),
    UrlIcon("https://example.com/not_an_image.png"),
])
def test_missing_or_broken_icon_uses_fallback(
    icon_def, fallback_key, monkeypatch
):
    monkeypatch.setattr(
        lib._IconsCache,
        "_get_url_content",
        lambda _type, url: b"<html>" if "not_an_image" in url else None,
    )

    icon = _get_action_icon(icon_def)

    assert icon.cacheKey() == fallback_key


def test_valid_icon_is_used(fallback_key):
    icon = _get_action_icon(MaterialSymbolsIcon("terminal"))

    assert not icon.isNull()
    assert icon.cacheKey() != fallback_key
