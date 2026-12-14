"""Layout of the pills ValuePillDelegate paints in a table cell."""

from __future__ import annotations

import pytest
from qtpy import QtGui

from ayon_core.ui.components.table_model import ValueOption
from ayon_core.ui.components.tag import ValuePillDelegate, value_pill_width


@pytest.fixture
def metrics(qapp) -> QtGui.QFontMetricsF:
    return QtGui.QFontMetricsF(QtGui.QFont())


def _texts(lines) -> list[list[str]]:
    return [[text for _, text, _ in line] for line in lines]


def test_short_label_is_used_when_label_does_not_fit(metrics):
    pill = ValueOption(
        "In Progress", "In Progress", icon="play_arrow", short_label="IP"
    )
    full_width = value_pill_width(metrics, "In Progress", "play_arrow")
    delegate = ValuePillDelegate()

    fits = delegate._layout_lines([pill], full_width, metrics, 1)
    narrow = delegate._layout_lines([pill], full_width - 1, metrics, 1)

    assert _texts(fits) == [["In Progress"]]
    assert _texts(narrow) == [["IP"]]


def test_pills_wrap_then_summarise_the_rest(metrics):
    names = ("aaa", "bbb", "ccc", "ddd")
    pills = [ValueOption(name, name) for name in names]
    width = max(value_pill_width(metrics, name) for name in names) * 2 + 4
    delegate = ValuePillDelegate()

    two_lines = delegate._layout_lines(pills, width, metrics, 2)
    one_line = delegate._layout_lines(pills, width, metrics, 1)

    assert _texts(two_lines) == [["aaa", "bbb"], ["ccc", "ddd"]]
    assert _texts(one_line) == [["aaa", "+3"]]
    assert all(
        sum(w for _, _, w in line) + 4 * (len(line) - 1) <= width
        for line in two_lines + one_line
    )
