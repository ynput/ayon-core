"""Tests for the 'default_variant' class attribute of creators."""
from __future__ import annotations

from unittest.mock import MagicMock

from ayon_core.pipeline.create import Creator


class _BaseTestCreator(Creator):
    product_type = "model"
    product_base_type = "model"

    def create(self, *args, **kwargs):
        pass

    def collect_instances(self):
        pass

    def update_instances(self, *args, **kwargs):
        pass

    def remove_instances(self, *args, **kwargs):
        pass


def test_class_default_variant_survives_creator_reinitialization():
    """Creators are created again on each CreateContext reset."""

    class _VariantCreator(_BaseTestCreator):
        identifier = "test.creator.variant"
        label = "Variant"
        default_variant = "Hero"

    create_context = MagicMock()
    first = _VariantCreator({}, create_context)
    second = _VariantCreator({}, create_context)

    assert first.get_default_variant() == "Hero"
    assert second.get_default_variant() == "Hero"


def test_default_variant_set_on_instance_stays_on_instance():
    """Settings overrides set the value per creator instance."""

    class _VariantCreator(_BaseTestCreator):
        identifier = "test.creator.variant.override"
        label = "Variant"
        default_variant = "Hero"

    create_context = MagicMock()
    first = _VariantCreator({}, create_context)
    first.default_variant = "Override"
    second = _VariantCreator({}, create_context)

    assert first.default_variant == "Override"
    assert second.default_variant == "Hero"
