"""Tests for ExtractReviewSlate."""
from __future__ import annotations

from ayon_core.plugins.publish import extract_review_slate
from ayon_core.plugins.publish.extract_review_slate import ExtractReviewSlate


def test_codec_args_when_ffprobe_fails(monkeypatch):
    """Slate is still created without codec arguments from the source."""
    def _ffprobe_fails(*args, **kwargs):
        raise RuntimeError("ffprobe failed")

    monkeypatch.setattr(
        extract_review_slate, "get_ffprobe_data", _ffprobe_fails
    )
    repre = {"files": ["review.mp4"], "stagingDir": "/staging"}

    format_args, codec_args = ExtractReviewSlate()._get_format_codec_args(
        repre
    )

    assert (format_args, codec_args) == ([], [])
