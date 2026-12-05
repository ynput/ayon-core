"""Legacy 'build_template' call with an explicit template path."""
from __future__ import annotations

import logging
from types import SimpleNamespace

from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
    TemplatePreset,
)


def _build(template_path: str, preset_path: str) -> list[str]:
    imported = []
    builder = SimpleNamespace(
        log=logging.getLogger(__name__),
        host=SimpleNamespace(get_current_workfile=lambda: None),
        get_template_preset=lambda: TemplatePreset(
            path=preset_path, profile={"path": preset_path}
        ),
        import_template=imported.append,
        populate_scene_placeholders=lambda *args, **kwargs: None,
    )
    AbstractTemplateBuilder.old_build_template(
        builder, template_path=template_path
    )
    return imported


def test_explicit_template_path_is_built(tmp_path_factory):
    """Settings only fill the arguments that were not passed."""
    directory = tmp_path_factory.mktemp("templates")
    explicit = directory / "explicit.ma"
    from_settings = directory / "settings.ma"
    explicit.write_text("")
    from_settings.write_text("")

    assert _build(str(explicit), str(from_settings)) == [str(explicit)]


def test_explicit_template_path_without_settings_template(tmp_path_factory):
    """A missing settings template does not matter when a path is passed."""
    explicit = tmp_path_factory.mktemp("templates") / "explicit.ma"
    explicit.write_text("")

    assert _build(str(explicit), "/missing/settings.ma") == [str(explicit)]
