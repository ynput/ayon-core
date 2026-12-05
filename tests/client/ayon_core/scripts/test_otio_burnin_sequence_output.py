"""Burnins rendered to an image sequence finish without an error."""
from __future__ import annotations

import importlib.util
import sys
import types

import pytest

import ayon_core.lib


@pytest.fixture
def otio_burnin(monkeypatch):
    """Load a private copy of 'otio_burnin' without ffmpeg and the adapter.

    The copy is not added to 'sys.modules', so patching it does not leak
    into other tests.
    """
    try:
        import otio_burnins_adapter  # noqa: F401
    except ImportError:
        ffmpeg_burnins = types.ModuleType("ffmpeg_burnins")
        ffmpeg_burnins.Burnins = object
        for name in (
            "TOP_LEFT", "TOP_CENTERED", "TOP_RIGHT",
            "BOTTOM_LEFT", "BOTTOM_CENTERED", "BOTTOM_RIGHT",
        ):
            setattr(ffmpeg_burnins, name, name.lower())
        adapter = types.ModuleType("otio_burnins_adapter")
        adapter.ffmpeg_burnins = ffmpeg_burnins
        monkeypatch.setitem(sys.modules, "otio_burnins_adapter", adapter)
        monkeypatch.setitem(
            sys.modules, "otio_burnins_adapter.ffmpeg_burnins", ffmpeg_burnins
        )

    monkeypatch.setattr(
        ayon_core.lib, "get_ffmpeg_tool_args", lambda *args: ["ffmpeg"]
    )
    spec = importlib.util.find_spec("ayon_core.scripts.otio_burnin")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Process:
    """Successful ffmpeg run that writes nothing itself."""
    returncode = 0

    def __init__(self, *args, **kwargs):
        pass

    def wait(self):
        return self.returncode

    def communicate(self):
        return b"", b""


def _get_burnin(otio_burnin, monkeypatch, first_frame):
    monkeypatch.setattr(
        otio_burnin,
        "subprocess",
        types.SimpleNamespace(Popen=_Process, PIPE=None),
    )

    class _Burnins(otio_burnin.ModifiedBurnins):
        def __init__(self):
            self.first_frame = first_frame
            self.cleanup_paths = []

        def command(self, output=None, args=None, overwrite=False):
            return "ffmpeg"

    return _Burnins()


@pytest.mark.parametrize("first_frame, written_frames", [
    (1001, range(1001, 1011)),
    # ffmpeg starts numbering at 1 without '-start_number'
    (None, range(1, 11)),
])
def test_render_sequence_output(
    otio_burnin, monkeypatch, tmp_path_factory, first_frame, written_frames
):
    """Rendering to a sequence checks the first frame ffmpeg wrote."""
    tmp_path = tmp_path_factory.mktemp("burnin")
    for frame in written_frames:
        (tmp_path / f"review.{frame:04d}_burnin.png").touch()

    burnin = _get_burnin(otio_burnin, monkeypatch, first_frame)
    burnin.render(str(tmp_path / "review.%04d_burnin.png"), overwrite=True)


def test_render_sequence_output_missing(
    otio_burnin, monkeypatch, tmp_path_factory
):
    """Rendering to a sequence fails when ffmpeg wrote no files."""
    tmp_path = tmp_path_factory.mktemp("burnin")
    burnin = _get_burnin(otio_burnin, monkeypatch, 1001)
    with pytest.raises(RuntimeError):
        burnin.render(
            str(tmp_path / "review.%04d_burnin.png"), overwrite=True
        )
