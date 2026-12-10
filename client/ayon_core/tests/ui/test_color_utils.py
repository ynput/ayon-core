"""Pill colours shared by statuses and tags."""

import pytest

from ayon_core.ui.color_utils import (
    PILL_DARK_TEXT,
    PILL_LIGHT_TEXT,
    contrast_ratio,
    get_pill_colors,
    relative_luminance,
)
from qtpy.QtGui import QColor


def _contrast(color_a: str, color_b: str) -> float:
    return contrast_ratio(
        relative_luminance(*QColor(color_a).getRgb()),
        relative_luminance(*QColor(color_b).getRgb()),
    )


def test_tinted_pill_matches_web_frontend():
    # Computed style of a tag in #cacaca on the web frontend (dark theme)
    assert get_pill_colors("#cacaca") == ("#383838", "#454545", "#dedede")


@pytest.mark.parametrize(
    ("color", "text"),
    [
        ("#ffcd19", PILL_DARK_TEXT),
        ("#08f094", PILL_DARK_TEXT),
        ("#cb1a1a", PILL_LIGHT_TEXT),
        ("#3d444f", PILL_LIGHT_TEXT),
    ],
)
def test_filled_pill_keeps_color_and_picks_readable_text(color, text):
    assert get_pill_colors(color, filled=True) == (color, None, text)


@pytest.mark.parametrize(
    "color", ["#ff2450", "#5be1c6", "#ffcd19", "#0000ff", "#111111"]
)
def test_tinted_pill_text_reads_on_its_background(color):
    background, border, text = get_pill_colors(color)

    assert border is not None
    assert _contrast(text, background) >= 4.5
