"""Controller of workfile template builder tool.

Wraps 'AbstractTemplateBuilder' of a host and converts its objects to plain
data that the UI can consume.
"""

from __future__ import annotations

import copy
import os
import traceback
from typing import Any, Callable, Optional

from ayon_core.lib import Logger, register_event_callback
from ayon_core.lib.attribute_definitions import AbstractAttrDef
from ayon_core.lib.events import QueuedEventSystem
from ayon_core.pipeline import (
    get_current_host_name,
    get_current_project_name,
)
from ayon_core.pipeline.workfile.workfile_template_builder import (
    AbstractTemplateBuilder,
    PlaceholderItem,
    PlaceholderLoadMixin,
    PlaceholderPlugin,
    PlaceholderPreview,
    TemplatePreset,
)

from .abstract import (
    BUILD_CONTEXT_CHANGED_TOPIC,
    PLACEHOLDERS_REFRESHED_TOPIC,
    PLACEHOLDER_CREATED_TOPIC,
    PLACEHOLDER_UPDATED_TOPIC,
    PLACEHOLDER_DELETED_TOPIC,
    ActionResult,
    BuildContextItem,
    BuildStep,
    PlaceholderCompletionsError,
    PlaceholderDynamicData,
    PlaceholderItemInfo,
    PlaceholderOptionsError,
    PlaceholderPluginItem,
    PlaceholderPresetItem,
)
from .build_results import BuildResultsMixin, _can_run_placeholder


class WorkfileTemplateBuilderController(BuildResultsMixin):
    """In-process controller of workfile template builder tool.

    Args:
        builder (Optional[AbstractTemplateBuilder]): Template builder
            implementation of the host. Tool shows an explanation message
            when the host does not have one.

    """

    def __init__(self, builder: Optional[AbstractTemplateBuilder] = None):
        self._log = Logger.get_logger(self.__class__.__name__)
        self._builder = builder
        self._event_system = QueuedEventSystem()

        # Cache of collected placeholders by scene identifier. Cleared on
        #   'reset' and after any action that changes the scene.
        self._placeholders_by_id = None
        # Error from the last placeholder collection, shown in the UI.
        self._placeholders_error: Optional[str] = None

        # Results of the last template build
        self._build_steps: list[BuildStep] = []
        self._build_log: list[str] = []
        self._build_history: list[list[BuildStep]] = []
        self._build_durations: dict[str, float] = {}

        # Builder event callback is lost when the builder refreshes its
        #   event system; keep the handle so it can be registered again.
        self._builder_event_callback = None
        self._host_event_callbacks: list[Any] = []
        self._host_project_name = get_current_project_name()
        # Last error while reading template settings, shown instead of
        #   pretending no template is configured.
        self._template_preset_error: Optional[str] = None
        self._template_preset_cache_set = False
        self._template_preset_cache: Optional[TemplatePreset] = None
        self._preset_items_cache: Optional[
            tuple[
                tuple[Optional[str], Optional[str]],
                list[PlaceholderPresetItem],
            ]
        ] = None
        # Optional callback used by the UI to show progress while the
        #   (blocking) build runs.
        self._progress_callback = None

        self._bind_builder_events()
        self._register_host_events()

    # --- Events -------------------------------------------------------
    def register_event_callback(self, topic: str, callback: Callable) -> Any:
        return self._event_system.add_callback(topic, callback)

    def _bind_builder_events(self) -> None:
        """Register builder event callbacks, e.g. after a builder refresh."""
        if self._builder is None:
            return
        if self._builder_event_callback is not None:
            deregister = getattr(
                self._builder_event_callback, "deregister", None
            )
            if deregister is not None:
                deregister()
        self._builder_event_callback = self._builder.add_event_callback(
            "template.placeholder_finished",
            self._on_placeholder_finished,
        )

    def _register_host_events(self) -> None:
        """Listen to host scene/context changes while the tool is open."""
        for topic in ("taskChanged", "open", "new"):
            callback = register_event_callback(topic, self._on_host_event)
            self._host_event_callbacks.append(callback)

    def _on_host_event(self, event) -> None:
        """Invalidate the tool when the host scene or context changed."""
        project_name = get_current_project_name()
        if (
            self._builder is not None
            and self._host_project_name != project_name
            and self._builder.get_context_override() is not None
        ):
            # The context belongs to the previous project.
            self._builder.set_context_override(None)
        self._host_project_name = project_name

        self.reset()
        self.emit_event(BUILD_CONTEXT_CHANGED_TOPIC)

    def close(self) -> None:
        """Deregister callbacks held by the controller."""
        if self._builder_event_callback is not None:
            deregister = getattr(
                self._builder_event_callback, "deregister", None
            )
            if deregister is not None:
                deregister()
            self._builder_event_callback = None
        for callback in self._host_event_callbacks:
            deregister = getattr(callback, "deregister", None)
            if deregister is not None:
                deregister()
        self._host_event_callbacks = []

    def emit_event(
        self,
        topic: str,
        data: Optional[dict[str, Any]] = None,
        source: Optional[str] = None,
    ) -> None:
        if data is None:
            data = {}
        self._event_system.emit(topic, data, source)

    # --- Context ------------------------------------------------------
    def get_host_name(self) -> str:
        if self._builder is not None:
            host_name = self._builder.host_name
            if host_name:
                return host_name
        return get_current_host_name() or "NA"

    def is_builder_available(self) -> bool:
        return self._builder is not None

    def get_project_name(self) -> Optional[str]:
        if self._builder is not None:
            return self._builder.project_name
        return get_current_project_name()

    def get_workfile_name(self) -> Optional[str]:
        if self._builder is None:
            return None
        get_current_workfile = getattr(
            self._builder.host, "get_current_workfile", None
        )
        if get_current_workfile is None:
            return None
        try:
            filepath = get_current_workfile()
        except Exception:
            self._log.debug("Failed to get current workfile.", exc_info=True)
            return None
        if not filepath:
            return None
        return os.path.basename(filepath)

    def get_build_context_folder_id(self) -> Optional[str]:
        """Return folder id of the active build context, or None."""
        if self._builder is None:
            return None
        try:
            folder_entity = self._builder.current_folder_entity
        except Exception:
            self._log.debug("Failed to read folder id.", exc_info=True)
            return None
        if not folder_entity:
            return None
        return folder_entity.get("id")

    def get_build_context(self) -> BuildContextItem:
        if self._builder is None:
            return BuildContextItem()
        folder_type = None
        task_type = None
        try:
            folder_entity = self._builder.current_folder_entity
            if folder_entity:
                folder_type = folder_entity.get("folderType")
        except Exception:
            self._log.debug("Failed to read folder type.", exc_info=True)
        try:
            task_type = self._builder.current_task_type
        except Exception:
            self._log.debug("Failed to read task type.", exc_info=True)
        return BuildContextItem(
            folder_path=self._builder.current_folder_path,
            task_name=self._builder.current_task_name,
            is_override=self._builder.get_context_override() is not None,
            folder_type=folder_type,
            task_type=task_type,
        )

    def set_build_context(
        self,
        folder_path: Optional[str] = None,
        task_name: Optional[str] = None,
    ) -> ActionResult:
        """Use a different context for previews and executions.

        The folder and task are validated against the project before the
        override is applied, so a deleted/invalid context is rejected instead
        of silently breaking every preview.

        Returns:
            ActionResult: Whether the context was accepted.

        """
        if self._builder is None:
            return ActionResult(
                success=False,
                error_title="Template builder is not available.",
            )

        previous_override = self._builder.get_context_override()
        self._builder.set_context_override(folder_path, task_name)

        if folder_path:
            validation_error = None
            task_entity = self._builder.current_task_entity
            # Plate product types have no task name, so only validate a task
            #   when one was supplied.
            if task_name and not task_entity:
                validation_error = (
                    "Task '{}' was not found in folder '{}'."
                    .format(task_name, folder_path)
                )
            folder_entity = self._builder.current_folder_entity
            if not folder_entity:
                validation_error = (
                    "Folder '{}' was not found in the current project."
                    .format(folder_path)
                )

            if validation_error is not None:
                if previous_override is None:
                    self._builder.set_context_override(None)
                else:
                    self._builder.set_context_override(*previous_override)
                self._log.warning(
                    "Invalid preview context: %s", validation_error
                )
                return ActionResult(
                    success=False,
                    error_title="Invalid preview context",
                    error_detail=validation_error,
                )

        self._preset_items_cache = None
        self._template_preset_cache_set = False
        self.emit_event(BUILD_CONTEXT_CHANGED_TOPIC)
        return ActionResult(success=True)

    def reset(self) -> None:
        self._invalidate_placeholders()
        self._preset_items_cache = None
        self._template_preset_cache_set = False
        if self._builder is not None:
            self._builder.refresh()
            self._bind_builder_events()
        self.emit_event(PLACEHOLDERS_REFRESHED_TOPIC)

    # --- Data ---------------------------------------------------------
    def get_placeholder_plugin_items(self) -> list[PlaceholderPluginItem]:
        plugin_items = [
            PlaceholderPluginItem(
                identifier=identifier,
                label=plugin.label or identifier,
                icon=plugin.icon,
                delete_supported=plugin.is_method_implemented("delete_placeholder"),
                select_supported=plugin.is_method_implemented("select_placeholder"),
                run_supported=_can_run_placeholder(plugin),
            )
            for identifier, plugin in self._get_plugins().items()
        ]
        plugin_items.sort(key=lambda item: item.label.lower())
        return plugin_items

    def get_placeholder_items(self) -> list[PlaceholderItemInfo]:
        return [
            self._create_placeholder_item_info(placeholder)
            for placeholder in self._get_placeholders().values()
        ]

    def get_selected_placeholder_identifiers(
        self,
    ) -> Optional[list[str]]:
        """Scene identifiers of placeholders selected in the host."""
        if self._builder is None:
            return None
        identifiers = self._builder.get_selected_placeholder_identifiers()
        if identifiers is None:
            return None
        return list(identifiers)

    def get_placeholders_error(self) -> Optional[str]:
        """Error from the last placeholder collection.

        Returns:
            Optional[str]: Short user-facing error message, or None when the
                last collection did not fail.

        """
        return self._placeholders_error

    def get_placeholder_options(
        self,
        plugin_identifier: str,
        placeholder_data: Optional[dict[str, Any]] = None,
    ) -> list[AbstractAttrDef]:
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return []
        try:
            return list(plugin.get_placeholder_options(placeholder_data))
        except Exception as exc:
            self._log.warning(
                "Failed to collect options of placeholder plugin"
                f" '{plugin_identifier}'.",
                exc_info=True
            )
            raise PlaceholderOptionsError(
                "Failed to collect options of placeholder plugin"
                " '{}': {}".format(plugin_identifier, exc)
            ) from exc

    def get_placeholder_preview(
        self, plugin_identifier: str, placeholder_data: dict[str, Any]
    ) -> Optional[PlaceholderPreview]:
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return None

        try:
            return plugin.get_placeholder_preview(placeholder_data)
        except Exception:
            self._log.warning(
                "Failed to calculate preview of placeholder plugin"
                f" '{plugin_identifier}'.",
                exc_info=True
            )
            return PlaceholderPreview(
                title="Preview failed",
                hint=traceback.format_exc(limit=0).strip(),
                is_error=True,
            )

    def get_placeholder_completions(
        self, plugin_identifier: str, placeholder_data: dict[str, Any]
    ) -> dict[str, list[str]]:
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return {}

        try:
            return plugin.get_placeholder_completions(placeholder_data) or {}
        except Exception as exc:
            self._log.warning(
                "Failed to collect completions of placeholder plugin"
                f" '{plugin_identifier}'.",
                exc_info=True
            )
            raise PlaceholderCompletionsError(
                "Failed to collect completion suggestions of placeholder"
                " plugin '{}': {}".format(plugin_identifier, exc)
            ) from exc

    def get_placeholder_enum_items(
        self,
        plugin_identifier: str,
        placeholder_data: dict[str, Any],
        reset_invalid_representation: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return {}

        try:
            if reset_invalid_representation:
                try:
                    return (
                        plugin.get_placeholder_enum_items(
                            placeholder_data,
                            reset_invalid_representation=True,
                        )
                        or {}
                    )
                except TypeError:
                    pass
            return plugin.get_placeholder_enum_items(placeholder_data) or {}
        except Exception:
            self._log.warning(
                "Failed to collect enum items of placeholder plugin"
                f" '{plugin_identifier}'.",
                exc_info=True
            )
            return {}

    def get_placeholder_preset_items(self) -> list[PlaceholderPresetItem]:
        """Collect default presets suggested for the current context."""
        cache_key = (
            self.get_project_name(),
            self.get_build_context().folder_path,
        )
        if (
            self._preset_items_cache is not None
            and self._preset_items_cache[0] == cache_key
        ):
            return list(self._preset_items_cache[1])

        preset_items: list[PlaceholderPresetItem] = []
        for identifier, plugin in self._get_plugins().items():
            try:
                presets = plugin.get_placeholder_presets() or []
            except Exception:
                self._log.warning(
                    "Failed to collect presets of placeholder plugin"
                    f" '{identifier}'.",
                    exc_info=True,
                )
                continue
            plugin_label = plugin.label or identifier
            for preset in presets:
                preset_items.append(PlaceholderPresetItem(
                    plugin_identifier=identifier,
                    plugin_label=plugin_label,
                    label=preset.label,
                    data=dict(preset.data),
                    description=preset.description,
                    icon=plugin.icon,
                    group=preset.group,
                ))
        preset_items.sort(
            key=lambda item: (item.plugin_label.lower(), item.label.lower())
        )
        self._preset_items_cache = (cache_key, list(preset_items))
        return preset_items

    def get_default_preset_items(self) -> list[PlaceholderPresetItem]:
        """Collect host-supported default presets for all plugins."""
        items: list[PlaceholderPresetItem] = []
        for identifier, plugin in self._get_plugins().items():
            try:
                presets = plugin.get_default_placeholder_presets() or []
            except Exception:
                self._log.warning(
                    "Failed to collect default presets of placeholder plugin"
                    f" '{identifier}'.",
                    exc_info=True,
                )
                continue
            plugin_label = plugin.label or identifier
            for preset in presets:
                items.append(PlaceholderPresetItem(
                    plugin_identifier=identifier,
                    plugin_label=plugin_label,
                    label=preset.label,
                    data=dict(preset.data),
                    description=preset.description,
                    icon=plugin.icon,
                    group=preset.group,
                ))
        items.sort(
            key=lambda item: (item.plugin_label.lower(), item.label.lower())
        )
        return items

    def get_placeholder_loader_option_defs(
        self,
        plugin_identifier: str,
        placeholder_data: dict[str, Any],
    ) -> Optional[list[AbstractAttrDef]]:
        """Return typed option definitions exposed by the selected loader."""
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return None

        try:
            return plugin.get_placeholder_loader_option_defs(
                placeholder_data
            )
        except Exception:
            self._log.warning(
                "Failed to collect loader options of placeholder plugin"
                f" '{plugin_identifier}'.",
                exc_info=True,
            )
            return None

    def get_placeholder_dynamic_data(
        self,
        plugin_identifier: str,
        placeholder_data: dict[str, Any],
        reset_invalid_representation: bool = False,
    ) -> PlaceholderDynamicData:
        """Collect preview, completions, and enum items in one call.

        Args:
            plugin_identifier (str): Placeholder plugin identifier.
            placeholder_data (dict[str, Any]): Current option values.
            reset_invalid_representation (bool): When True, replace an
                invalid representation selection with the first valid one.

        Returns:
            PlaceholderDynamicData: Preview, completions, and enum items.

        """
        plugin = self._get_plugin(plugin_identifier)
        if (
            isinstance(plugin, PlaceholderLoadMixin)
            and type(plugin).get_placeholder_preview
            is PlaceholderPlugin.get_placeholder_preview
            and type(plugin).get_placeholder_completions
            is PlaceholderPlugin.get_placeholder_completions
            and type(plugin).get_placeholder_enum_items
            is PlaceholderPlugin.get_placeholder_enum_items
        ):
            completions, enum_items, preview = (
                plugin.get_load_placeholder_dynamic_data(
                    placeholder_data,
                    reset_invalid_representation=reset_invalid_representation,
                )
            )
            enum_values: dict[str, Any] = {}
            if (
                reset_invalid_representation
                and "representation" in enum_items
            ):
                valid_repres = {
                    item["value"]
                    for item in enum_items["representation"]
                    if item.get("value")
                }
                current_repre = placeholder_data.get("representation") or ""
                if current_repre and current_repre not in valid_repres:
                    enum_values["representation"] = ""
            return PlaceholderDynamicData(
                completions=completions,
                completions_error=None,
                enum_items=enum_items,
                enum_values=enum_values,
                preview=preview,
            )

        completions = {}
        completions_error = None
        try:
            completions = self.get_placeholder_completions(
                plugin_identifier, placeholder_data
            )
        except PlaceholderCompletionsError as exc:
            completions_error = str(exc)

        enum_items = self.get_placeholder_enum_items(
            plugin_identifier,
            placeholder_data,
            reset_invalid_representation=reset_invalid_representation,
        )
        enum_values: dict[str, Any] = {}
        effective_data = placeholder_data
        if reset_invalid_representation and "representation" in enum_items:
            valid_repres = {
                item["value"]
                for item in enum_items["representation"]
                if item.get("value")
            }
            current_repre = placeholder_data.get("representation") or ""
            if current_repre and current_repre not in valid_repres:
                enum_values["representation"] = ""
                effective_data = dict(placeholder_data, representation="")

        preview = self.get_placeholder_preview(
            plugin_identifier, effective_data
        )
        return PlaceholderDynamicData(
            completions=completions,
            completions_error=completions_error,
            enum_items=enum_items,
            enum_values=enum_values,
            preview=preview,
        )

    # --- Actions ------------------------------------------------------
    def create_placeholder(
        self, plugin_identifier: str, placeholder_data: dict[str, Any]
    ) -> ActionResult:
        plugin = self._get_plugin(plugin_identifier)
        if plugin is None:
            return ActionResult(
                success=False,
                error_title=(
                    f"Placeholder plugin '{plugin_identifier}' is not"
                    " available."
                ),
            )

        # Placeholder plugins are not required to return the created item,
        #   so identifiers before creation are used to find out which
        #   placeholder is the new one.
        known_identifiers = set(self._get_placeholders())

        try:
            placeholder = plugin.create_placeholder(placeholder_data)
        except Exception:
            return self._action_failed("Failed to create placeholder")
        finally:
            # A failed plugin may still have changed the scene.
            self._invalidate_placeholders()

        scene_identifier = None
        if isinstance(placeholder, PlaceholderItem):
            scene_identifier = placeholder.scene_identifier
        else:
            new_identifiers = set(self._get_placeholders()) - known_identifiers
            if len(new_identifiers) == 1:
                scene_identifier = next(iter(new_identifiers))

        self.emit_event(
            PLACEHOLDER_CREATED_TOPIC,
            {"scene_identifier": scene_identifier},
        )
        return ActionResult(success=True, scene_identifier=scene_identifier)

    def create_placeholder_from_preset(
        self, preset_item: PlaceholderPresetItem
    ) -> ActionResult:
        """Create a placeholder using default option values + preset."""
        plugin = self._get_plugin(preset_item.plugin_identifier)
        if plugin is None:
            return ActionResult(
                success=False,
                error_title=(
                    f"Placeholder plugin '{preset_item.plugin_identifier}'"
                    " is not available."
                ),
            )

        data: dict[str, Any] = {}
        try:
            attr_defs = list(
                plugin.get_placeholder_options(dict(preset_item.data)) or ()
            )
            data = {
                attr_def.key: copy.deepcopy(attr_def.default)
                for attr_def in attr_defs
                if getattr(attr_def, "is_value_def", False)
            }
        except Exception:
            self._log.debug(
                "Failed to resolve option defaults for preset '%s'.",
                preset_item.label,
                exc_info=True,
            )

        for key, value in preset_item.data.items():
            if value is not None or key not in data:
                data[key] = copy.deepcopy(value)
        return self.create_placeholder(preset_item.plugin_identifier, data)

    def update_placeholder(
        self, scene_identifier: str, placeholder_data: dict[str, Any]
    ) -> ActionResult:
        placeholder = self._get_placeholder(scene_identifier)
        if placeholder is None:
            return self._placeholder_not_found(scene_identifier)

        known_identifiers = set(self._get_placeholders())
        try:
            self._builder.update_placeholder(placeholder, placeholder_data)
        except Exception:
            return self._action_failed(
                "Failed to save placeholder changes", scene_identifier
            )
        finally:
            # A failed plugin may still have changed the scene.
            self._invalidate_placeholders()

        # Some hosts (e.g. Houdini) rename the placeholder node when its
        #   options change. Resolve the identifier so the UI can keep it
        #   selected.
        placeholders = self._get_placeholders()
        if scene_identifier not in placeholders:
            new_identifiers = set(placeholders) - known_identifiers
            if len(new_identifiers) == 1:
                scene_identifier = next(iter(new_identifiers))

        self.emit_event(
            PLACEHOLDER_UPDATED_TOPIC,
            {"scene_identifier": scene_identifier},
        )
        return ActionResult(success=True, scene_identifier=scene_identifier)

    def _get_supported_placeholder(
        self,
        scene_identifier: str,
        check: Callable[[PlaceholderPlugin], bool],
        unsupported_action: str,
    ) -> tuple[Optional[PlaceholderItem], Optional[ActionResult]]:
        placeholder = self._get_placeholder(scene_identifier)
        if placeholder is None:
            return None, self._placeholder_not_found(scene_identifier)
        plugin = placeholder.plugin
        if not check(plugin):
            return None, ActionResult(
                success=False,
                scene_identifier=scene_identifier,
                error_title="{} is not supported by plugin '{}'.".format(
                    unsupported_action, plugin.identifier
                ),
            )
        return placeholder, None

    def delete_placeholder(self, scene_identifier: str) -> ActionResult:
        placeholder, error = self._get_supported_placeholder(
            scene_identifier,
            lambda plugin: plugin.is_method_implemented("delete_placeholder"),
            "Deleting placeholders",
        )
        if error is not None:
            return error

        try:
            self._builder.delete_placeholder(placeholder)
        except Exception:
            return self._action_failed(
                "Failed to delete placeholder", scene_identifier
            )
        finally:
            # A failed plugin may still have changed the scene.
            self._invalidate_placeholders()

        self.emit_event(
            PLACEHOLDER_DELETED_TOPIC,
            {"scene_identifier": scene_identifier},
        )
        return ActionResult(success=True, scene_identifier=scene_identifier)

    def select_placeholder(self, scene_identifier: str) -> ActionResult:
        placeholder, error = self._get_supported_placeholder(
            scene_identifier,
            lambda plugin: plugin.is_method_implemented("select_placeholder"),
            "Selecting placeholders",
        )
        if error is not None:
            return error

        try:
            self._builder.select_placeholder(placeholder)
        except Exception:
            return self._action_failed(
                "Failed to select placeholder in scene", scene_identifier
            )
        return ActionResult(success=True, scene_identifier=scene_identifier)

    def run_placeholder(self, scene_identifier: str) -> ActionResult:
        placeholder, error = self._get_supported_placeholder(
            scene_identifier,
            _can_run_placeholder,
            "Running a placeholder",
        )
        if error is not None:
            return error

        try:
            self._builder.repopulate_placeholder(placeholder)
            errors = list(placeholder.get_errors())
        except Exception:
            return self._action_failed(
                "Failed to run placeholder", scene_identifier
            )
        finally:
            # Running a placeholder can change or remove it from the scene.
            self._invalidate_placeholders()

        if errors:
            return ActionResult(
                success=False,
                scene_identifier=scene_identifier,
                error_title="Placeholder failed to populate",
                error_detail="\n".join(errors),
            )
        return ActionResult(success=True, scene_identifier=scene_identifier)

    def run_template_build(self, progress_callback=None) -> ActionResult:
        if self._builder is None:
            return ActionResult(
                success=False,
                error_title="Template builder is not available.",
            )

        self._build_steps = []
        self._build_log = []
        self._build_durations = {}

        self._progress_callback = progress_callback
        try:
            with self._capture_build_log():
                # Re-populates the placeholders that are already in the
                #   scene. The template file is not imported again, so this
                #   can be used to test the currently opened template.
                placeholders = self._builder.rebuild_template() or []
        except Exception:
            return self._action_failed("Failed to run template build")
        finally:
            self._progress_callback = None

        self._build_steps = [
            self._create_build_step(placeholder)
            for placeholder in placeholders
        ]
        if self._build_steps:
            self._store_build_history()

        # The build can change or remove placeholders in the scene.
        self._invalidate_placeholders()

        failed = [
            step for step in self._build_steps if step.status == "failed"
        ]
        skipped = [
            step for step in self._build_steps if step.status == "skipped"
        ]
        succeeded = [
            step for step in self._build_steps if step.status == "succeeded"
        ]
        if failed:
            return ActionResult(
                success=False,
                error_title="{} placeholder(s) failed during build".format(
                    len(failed)
                ),
                error_detail="\n\n".join(
                    "{} ({}):\n{}".format(step.label, step.scene_identifier,
                                          step.error)
                    for step in failed
                ),
            )

        if self._build_steps and not succeeded:
            return ActionResult(
                success=False,
                error_title=(
                    "No placeholder could be run: the host does not"
                    " support re-running placeholders."
                ),
                error_detail="\n".join(
                    "{} ({})".format(step.label, step.scene_identifier)
                    for step in skipped
                ),
            )
        return ActionResult(success=True)

    def get_template_path(self) -> Optional[str]:
        preset = self._get_template_preset()
        if preset is None or not preset.profile:
            return None
        return preset.path

    def open_template(self) -> ActionResult:
        preset, result = self._get_valid_template_preset()
        if result is not None:
            return result

        error = None
        try:
            self._builder.open_template(preset)
        except Exception:
            error = self._action_failed("Failed to open the template")
        finally:
            self._invalidate_placeholders()
            self._bind_builder_events()

        if error is not None:
            # The scene may have been left in a usable but different state.
            self.emit_event(PLACEHOLDERS_REFRESHED_TOPIC)
            return error

        # Another scene is opened, everything has to be collected again.
        self.reset()
        return ActionResult(success=True)

    def build_template(self, progress_callback=None) -> ActionResult:
        preset, result = self._get_valid_template_preset()
        if result is not None:
            return result

        error = None
        self._build_steps = []
        self._progress_callback = progress_callback
        processed_placeholders = None
        try:
            with self._capture_build_log():
                processed_placeholders = self._builder.build_template(
                    preset=preset
                )
        except Exception:
            error = self._action_failed(
                "Failed to build from the template"
            )
        finally:
            self._progress_callback = None
            # The template import/population may leave or replace scene
            #   data even when it fails.
            self._invalidate_placeholders()
            self._bind_builder_events()

        if processed_placeholders:
            self._build_steps = [
                self._create_build_from_template_step(placeholder)
                for placeholder in processed_placeholders
            ]
            self._store_build_history()

        self.emit_event(PLACEHOLDERS_REFRESHED_TOPIC)
        if error is not None:
            return error
        return ActionResult(success=True)

    def _get_host(self):
        if self._builder is not None and self._builder.host is not None:
            return self._builder.host
        from ayon_core.pipeline import registered_host

        return registered_host()

    def supports_remove_loaded_assets(self) -> bool:
        """Whether the active host exposes loaded containers for removal."""
        try:
            host = self._get_host()
        except Exception:
            return False
        return host is not None and callable(
            getattr(host, "get_containers", None)
        )

    def get_loaded_containers_count(self) -> Optional[int]:
        """Return number of loaded containers in the current scene, or None."""
        try:
            host = self._get_host()
        except Exception:
            return None
        get_containers = getattr(host, "get_containers", None)
        if not callable(get_containers):
            return None
        try:
            return len(list(get_containers() or ()))
        except Exception:
            self._log.debug(
                "Failed to count loaded containers.", exc_info=True
            )
            return None

    def remove_loaded_assets(self) -> ActionResult:
        """Remove all loaded containers from the current scene."""
        try:
            host = self._get_host()
        except Exception:
            return self._action_failed("Host integration is not available.")

        get_containers = getattr(host, "get_containers", None)
        if not callable(get_containers):
            return ActionResult(
                success=False,
                error_title="Removing loaded assets is not supported.",
                error_detail=(
                    f"Host '{self.get_host_name()}' does not expose loaded"
                    " containers."
                ),
            )

        from ayon_core.pipeline.load import remove_container

        try:
            containers = list(get_containers() or ())
        except Exception:
            return self._action_failed(
                "Failed to list loaded containers in the scene."
            )

        failures: list[str] = []
        for container in containers:
            try:
                remove_container(container)
            except Exception:
                name = (
                    container.get("objectName")
                    or container.get("name")
                    or repr(container)
                    if isinstance(container, dict)
                    else repr(container)
                )
                self._log.warning(
                    "Failed to remove loaded container '%s'.",
                    name,
                    exc_info=True,
                )
                failures.append(
                    f"{name}:{os.linesep}{traceback.format_exc()}"
                )

        self._invalidate_placeholders()
        self.emit_event(PLACEHOLDERS_REFRESHED_TOPIC)
        if failures:
            return ActionResult(
                success=False,
                error_title=(
                    f"Failed to remove {len(failures)} loaded asset(s)."
                ),
                error_detail="\n".join(failures),
            )
        return ActionResult(success=True)

    def _get_plugins(self) -> dict[str, PlaceholderPlugin]:
        if self._builder is None:
            return {}
        return self._builder.placeholder_plugins

    def _get_plugin(
        self, plugin_identifier: str
    ) -> Optional[PlaceholderPlugin]:
        return self._get_plugins().get(plugin_identifier)

    def _invalidate_placeholders(self) -> None:
        """Drop cached placeholders so they are collected from scene again."""
        self._placeholders_by_id = None
        self._placeholders_error = None

    def _get_placeholders(self) -> dict[str, PlaceholderItem]:
        if self._placeholders_by_id is not None:
            return self._placeholders_by_id

        placeholders_by_id = {}
        self._placeholders_error = None
        if self._builder is not None:
            # Placeholder plugins cache their scene scan in shared populate
            #   data. Bypass that cache for this collection so changes made
            #   outside the tool are visible, without clearing the cache that
            #   the builder manages during population.
            try:
                placeholders = self._builder.get_placeholders(
                    force_refresh=True
                )
            except Exception:
                self._log.warning(
                    "Failed to collect placeholders from scene.",
                    exc_info=True
                )
                self._placeholders_error = (
                    "Failed to read placeholders from the scene. See the"
                    " AYON log for details."
                )
                # Do not cache a failed collection, so it can be retried.
                return {}

            plugin_errors = self._builder.get_placeholder_errors()
            if plugin_errors:
                self._placeholders_error = "\n".join(plugin_errors)
                # If nothing could be collected, do not cache the empty
                #   result so the collection is retried.
                if not placeholders:
                    return {}

            placeholders_by_id = {}
            duplicate_ids = {}
            for placeholder in placeholders:
                scene_identifier = placeholder.scene_identifier
                existing = placeholders_by_id.get(scene_identifier)
                if existing is not None:
                    duplicate_ids.setdefault(scene_identifier, [existing])
                    duplicate_ids[scene_identifier].append(placeholder)
                    continue
                placeholders_by_id[scene_identifier] = placeholder

            if duplicate_ids:
                parts = []
                for scene_identifier, duplicates in duplicate_ids.items():
                    plugins = sorted({
                        placeholder.plugin.identifier
                        for placeholder in duplicates
                    })
                    parts.append(
                        "'{}' (plugins: {})".format(
                            scene_identifier, ", ".join(plugins)
                        )
                    )
                message = (
                    "Duplicate placeholder scene identifiers were found: {}."
                    " Only the first placeholder of each identifier can be"
                    " managed.".format("; ".join(parts))
                )
                self._log.warning(message)
                if self._placeholders_error:
                    self._placeholders_error = "{}\n{}".format(
                        self._placeholders_error, message
                    )
                else:
                    self._placeholders_error = message

        self._placeholders_by_id = placeholders_by_id
        return placeholders_by_id

    def _get_placeholder(
        self, scene_identifier: str
    ) -> Optional[PlaceholderItem]:
        return self._get_placeholders().get(scene_identifier)

    def _create_placeholder_item_info(
        self, placeholder: PlaceholderItem
    ) -> PlaceholderItemInfo:
        plugin = placeholder.plugin
        plugin_label = plugin.label or plugin.identifier
        try:
            label = plugin.get_placeholder_label(placeholder)
        except Exception:
            self._log.warning(
                "Failed to get label of placeholder"
                f" '{placeholder.scene_identifier}'.",
                exc_info=True
            )
            label = placeholder.scene_identifier

        return PlaceholderItemInfo(
            scene_identifier=placeholder.scene_identifier,
            plugin_identifier=plugin.identifier,
            plugin_label=plugin_label,
            label=label or placeholder.scene_identifier,
            order=placeholder.order,
            icon=plugin.icon,
            data=placeholder.to_dict(),
            delete_supported=plugin.is_method_implemented("delete_placeholder"),
            run_supported=_can_run_placeholder(plugin),
        )

    def _action_failed(
        self, error_title: str, scene_identifier: Optional[str] = None
    ) -> ActionResult:
        self._log.warning(error_title, exc_info=True)
        return ActionResult(
            success=False,
            scene_identifier=scene_identifier,
            error_title=error_title,
            error_detail=traceback.format_exc(),
        )

    def _get_template_preset(self) -> Optional[TemplatePreset]:
        if self._builder is None:
            return None
        if self._template_preset_cache_set:
            return self._template_preset_cache
        try:
            preset = self._builder.get_template_preset()
        except Exception:
            self._template_preset_error = traceback.format_exc()
            self._template_preset_cache = None
            self._template_preset_cache_set = True
            self._log.warning(
                "Failed to get template preset.", exc_info=True
            )
            return None
        self._template_preset_error = None
        self._template_preset_cache = preset
        self._template_preset_cache_set = True
        return preset

    def _get_valid_template_preset(
        self,
    ) -> tuple[Optional[TemplatePreset], Optional[ActionResult]]:
        """Template preset of the build context that can be used.

        Returns:
            tuple[Optional[TemplatePreset], Optional[ActionResult]]: The
                preset, or result with the reason why there is none.

        """
        if self._builder is None:
            return None, ActionResult(
                success=False,
                error_title="Template builder is not available.",
            )

        preset = self._get_template_preset()
        context_label = self.get_build_context().label
        if preset is None or not preset.profile:
            if self._template_preset_error:
                return None, ActionResult(
                    success=False,
                    error_title=(
                        "Failed to read the template settings for {}.".format(
                            context_label
                        )
                    ),
                    error_detail=self._template_preset_error,
                )
            return None, ActionResult(
                success=False,
                error_title=(
                    "No template is set in settings for {}.".format(
                        context_label
                    )
                ),
            )

        if not preset.has_valid_path():
            return None, ActionResult(
                success=False,
                error_title="Template file does not exist.",
                error_detail=str(preset.path),
            )
        return preset, None

    def _placeholder_not_found(self, scene_identifier: str) -> ActionResult:
        return ActionResult(
            success=False,
            scene_identifier=scene_identifier,
            error_title=(
                "Placeholder is not available in the scene anymore."
            ),
        )
