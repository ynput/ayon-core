"""Abstraction of workfile template builder tool backend."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ayon_core.pipeline.workfile.workfile_template_builder import (
    PlaceholderPreview,
)

# Event topics emitted by the controller
PLACEHOLDERS_REFRESHED_TOPIC = "placeholders.refreshed"
PLACEHOLDER_CREATED_TOPIC = "placeholder.created"
PLACEHOLDER_UPDATED_TOPIC = "placeholder.updated"
PLACEHOLDER_DELETED_TOPIC = "placeholder.deleted"
BUILD_CONTEXT_CHANGED_TOPIC = "build_context.changed"


class PlaceholderOptionsError(Exception):
    """Options of a placeholder plugin could not be collected."""


class PlaceholderCompletionsError(Exception):
    """Completion suggestions of a placeholder plugin could not be
    collected."""


@dataclass
class PlaceholderDynamicData:
    """Preview, completions, and dynamic enum items for one editor state."""

    completions: dict[str, list[str]] = field(default_factory=dict)
    completions_error: Optional[str] = None
    enum_items: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    enum_values: dict[str, Any] = field(default_factory=dict)
    preview: Optional[PlaceholderPreview] = None


@dataclass
class BuildStep:
    """Step of a template build for a single placeholder."""

    scene_identifier: str
    label: str
    order: int
    # succeeded | failed | skipped
    status: str
    duration: float = 0.0
    error: str = ""


@dataclass
class PlaceholderPluginItem:
    """Placeholder plugin available in the current host."""
    identifier: str
    label: str
    icon: Optional[dict[str, Any]] = None
    delete_supported: bool = False
    select_supported: bool = False
    run_supported: bool = False


@dataclass
class PlaceholderPresetItem:
    """Default placeholder preset suggested for the current folder."""

    plugin_identifier: str
    plugin_label: str
    label: str
    data: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    icon: Optional[dict[str, Any]] = None
    group: str = ""


@dataclass
class PlaceholderItemInfo:
    """Placeholder that exists in the current scene."""
    scene_identifier: str
    plugin_identifier: str
    plugin_label: str
    label: str
    order: int = 0
    icon: Optional[dict[str, Any]] = None
    data: dict[str, Any] = field(default_factory=dict)
    delete_supported: bool = False
    run_supported: bool = False


@dataclass
class ActionResult:
    """Result of an action that changes the scene."""
    success: bool
    scene_identifier: Optional[str] = None
    error_title: Optional[str] = None
    error_detail: Optional[str] = None


@dataclass
class BuildContextItem:
    """Context in which placeholders are previewed and populated."""
    folder_path: Optional[str] = None
    task_name: Optional[str] = None
    is_override: bool = False
    folder_type: Optional[str] = None
    task_type: Optional[str] = None

    @property
    def label(self) -> str:
        """Label of the context shown in UI."""
        if not self.folder_path:
            return "No context"
        if not self.task_name:
            return self.folder_path
        return "{} \u00b7 {}".format(self.folder_path, self.task_name)


__all__ = (
    "PLACEHOLDERS_REFRESHED_TOPIC",
    "PLACEHOLDER_CREATED_TOPIC",
    "PLACEHOLDER_UPDATED_TOPIC",
    "PLACEHOLDER_DELETED_TOPIC",
    "BUILD_CONTEXT_CHANGED_TOPIC",

    "PlaceholderOptionsError",
    "PlaceholderCompletionsError",

    "BuildContextItem",

    "PlaceholderPluginItem",
    "PlaceholderPresetItem",
    "PlaceholderItemInfo",
    "ActionResult",

)
