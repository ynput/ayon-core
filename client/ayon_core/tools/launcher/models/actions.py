from __future__ import annotations

import collections
from dataclasses import dataclass, asdict
import os
import threading
from typing import Any, Iterable
import uuid
from urllib.parse import parse_qs, urlencode, urlparse
import webbrowser

import ayon_api

from ayon_core import resources
from ayon_core.lib import (
    Logger,
    NestedCacheItem,
    CacheItem,
    get_settings_variant,
)
from ayon_core.lib.icon_definitions import (
    get_icon_def_from_data,
    IconBase,
    MaterialSymbolsIcon,
    AwesomeFontIcon,
    PathIcon,
)
from ayon_core.lib.execute import (
    run_detached_ayon_launcher_process,
    clean_envs_for_ayon_process,
)
from ayon_core.pipeline.actions import (
    discover_launcher_actions,
    LauncherActionSelection,
    register_launcher_action_path,
)
from ayon_core.tools.launcher.abstract import (
    ActionItem,
    RecentActionItem,
    WebactionContext,
)

from .recent_actions import RecentActionsHistory

# Prefixes of applications addon webaction identifiers followed
#   by full application name e.g. 'application.launch.maya/2025'
APPLICATION_ACTION_PREFIXES = (
    "application.launch.",
    "application.launch-workfile.",
)


@dataclass
class WebactionForm:
    fields: list[dict[str, Any]]
    title: str
    submit_label: str
    submit_icon: dict[str, str] | None
    cancel_label: str
    cancel_icon: dict[str, str] | None


@dataclass
class WebactionResponse:
    response_type: str
    success: bool
    message: str | None = None
    clipboard_text: str | None = None
    form: WebactionForm | None = None
    error_message: str | None = None


def get_action_icon(action):
    """Get action icon info.

    Args:
        action (LacunherAction): Action instance.

    Returns:
        dict[str, str]: Icon info.
    """

    icon = action.icon
    if isinstance(icon, IconBase):
        return icon

    if not icon:
        return AwesomeFontIcon("fa.cube", color="white")

    if isinstance(icon, dict):
        return icon

    icon_path = resources.get_resource(icon)
    if not os.path.exists(icon_path):
        try:
            icon_path = icon.format(resources.RESOURCES_DIR)
        except Exception:
            pass

    if os.path.exists(icon_path):
        return PathIcon(icon_path)

    return {
        "type": "awesome-font",
        "name": icon,
        "color": action.color or "white"
    }


class ActionsModel:
    """Actions model.

    Args:
        controller (AbstractLauncherBackend): Controller instance.
    """

    def __init__(self, controller):
        self._controller = controller

        self._log = None

        # Action items are also collected from worker threads, discovery
        #   of actions must happen only once at a time.
        self._lock = threading.RLock()
        self._discovered_actions = None
        self._actions = None
        self._action_items = {}
        self._webaction_items = NestedCacheItem(
            levels=2, default_factory=list, lifetime=20,
        )

        self._variant = get_settings_variant()

        self._recent_actions = RecentActionsHistory(
            controller, self._get_local_action_label_icon
        )
        # Entries whose current icon was looked up already
        self._recent_icon_lookups: set[str] = set()

    @staticmethod
    def calculate_full_label(label: str, variant_label: str | None) -> str:
        """Calculate full label from label and variant_label."""
        if variant_label:
            return " ".join([label, variant_label])
        return label

    @property
    def log(self):
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    def refresh(self):
        self._controller.emit_event("actions.refresh.started")
        with self._lock:
            self._discovered_actions = None
            self._actions = None
            self._action_items = {}
            self._webaction_items.reset()
            self._get_action_objects()
        self._controller.emit_event("actions.refresh.finished")

    def get_action_items(
        self,
        project_name: str | None,
        folder_id: str | None,
        task_id: str | None,
        workfile_id: str | None,
    ) -> list[ActionItem]:
        """Get actions for project.

        Args:
            project_name (str | None): Project name.
            folder_id (str | None): Folder id.
            task_id (str | None): Task id.
            workfile_id (str | None): Workfile id.

        Returns:
            list[ActionItem]: List of actions.

        """
        selection = self._prepare_selection(
            project_name, folder_id, task_id, workfile_id
        )
        output = []
        actions, action_items = self._get_actions_snapshot(project_name)
        for identifier, action in actions.items():
            if action.is_compatible(selection):
                output.append(action_items[identifier])
        output.extend(self._get_webactions(selection))

        return output

    def trigger_action(
        self,
        identifier,
        project_name,
        folder_id,
        task_id,
        workfile_id,
    ):
        selection = self._prepare_selection(
            project_name, folder_id, task_id, workfile_id
        )
        failed = False
        error_message = None
        action_label = identifier
        actions, action_items = self._get_actions_snapshot(project_name)
        trigger_id = uuid.uuid4().hex
        try:
            action = actions[identifier]
            action_item = action_items[identifier]
            action_label = action_item.full_label
            self._controller.emit_event(
                "action.trigger.started",
                {
                    "trigger_id": trigger_id,
                    "identifier": identifier,
                    "full_label": action_label,
                }
            )

            action.process(selection)
        except Exception as exc:
            self.log.warning("Action trigger failed.", exc_info=True)
            failed = True
            error_message = str(exc)

        self._controller.emit_event(
            "action.trigger.finished",
            {
                "trigger_id": trigger_id,
                "identifier": identifier,
                "failed": failed,
                "error_message": error_message,
                "full_label": action_label,
            }
        )
        if not failed:
            self._recent_actions.record(
                "local",
                identifier,
                None,
                project_name,
                folder_id,
                task_id,
                workfile_id,
                action_label,
                action_item.icon,
            )

    def trigger_webaction(self, context, action_label, form_data):
        entity_type = None
        entity_ids = []
        identifier = context.identifier
        folder_id = context.folder_id
        task_id = context.task_id
        workfile_id = context.workfile_id
        project_name = context.project_name
        addon_name = context.addon_name
        addon_version = context.addon_version

        if workfile_id:
            entity_type = "workfile"
            entity_ids.append(workfile_id)
        elif task_id:
            entity_type = "task"
            entity_ids.append(task_id)
        elif folder_id:
            entity_type = "folder"
            entity_ids.append(folder_id)

        query = {
            "addonName": addon_name,
            "addonVersion": addon_version,
            "identifier": identifier,
            "variant": self._variant,
        }
        url = f"actions/execute?{urlencode(query)}"
        request_data = {
            "projectName": project_name,
            "entityType": entity_type,
            "entityIds": entity_ids,
            # Hint for addon action resolvers, ignored by older servers
            "clientType": "desktop",
        }
        if form_data is not None:
            request_data["formData"] = form_data

        trigger_id = uuid.uuid4().hex
        failed = False
        try:
            self._controller.emit_event(
                "webaction.trigger.started",
                {
                    "trigger_id": trigger_id,
                    "identifier": identifier,
                    "full_label": action_label,
                }
            )

            response = ayon_api.raw_post(url, json=request_data)
            if response.status == 403 and self._is_service_user():
                # Server requires 'Authorization' header to execute actions,
                #   but service users authorize using 'X-Api-Key' header.
                self.log.warning(
                    "Action trigger failed. Actions can't be executed"
                    f" by a service user: {response.data}"
                )
                handle_response = WebactionResponse(
                    "unknown",
                    False,
                    error_message=(
                        "Service users can't run actions."
                    ),
                )
            else:
                response.raise_for_status()
                handle_response = self._handle_webaction_response(
                    response.data
                )

        except Exception:
            failed = True
            self.log.warning("Action trigger failed.", exc_info=True)
            handle_response = WebactionResponse(
                "unknown",
                False,
                error_message="Failed to trigger webaction.",
            )

        data = asdict(handle_response)
        data.update({
            "trigger_failed": failed,
            "trigger_id": trigger_id,
            "identifier": identifier,
            "full_label": action_label,
            "project_name": project_name,
            "folder_id": folder_id,
            "task_id": task_id,
            "workfile_id": workfile_id,
            "addon_name": addon_name,
            "addon_version": addon_version,
        })
        self._controller.emit_event(
            "webaction.trigger.finished",
            data,
        )

        # A 'form' response only means the form was opened, the action
        #   itself runs when the form is submitted - which triggers the
        #   webaction again and records it then.
        if (
            failed
            or not handle_response.success
            or handle_response.error_message
            or handle_response.response_type == "form"
        ):
            return

        # Icon of the action as it was listed for the context
        entity_id = entity_ids[0] if entity_ids else None
        action_item = self._find_webaction_item(
            self._webaction_items[project_name][entity_id].get_data(),
            identifier,
            addon_name,
        )
        self._recent_actions.record(
            "webaction",
            identifier,
            addon_name,
            project_name,
            folder_id,
            task_id,
            workfile_id,
            action_label,
            action_item.icon if action_item is not None else None,
        )

    # Recent actions
    def get_recent_action_items(self) -> list[RecentActionItem]:
        return self._recent_actions.get_recent_action_items()

    def get_recent_action_item(
        self, record_id: str
    ) -> RecentActionItem | None:
        return self._recent_actions.get_recent_action_item(record_id)

    def are_recent_action_items_loaded(self) -> bool:
        return self._recent_actions.is_loaded()

    def is_recent_actions_supported(self) -> bool | None:
        return self._recent_actions.is_supported()

    def refresh_recent_action_items(self) -> None:
        self._recent_actions.refresh()

    def set_recent_action_favorite(
        self, record_id: str, favorite: bool
    ) -> None:
        self._recent_actions.set_favorite(record_id, favorite)

    def remove_recent_action(self, record_id: str) -> None:
        self._recent_actions.remove_recent_action(record_id)

    def refresh_recent_action_icons(self, record_ids: Iterable[str]) -> None:
        """Use the current icon of webactions whose stored icon is not found.

        The action is looked up in the context of the entry, which is a
        request per context. Each entry is looked up once while the launcher
        runs, a found icon is stored with the entry.

        Args:
            record_ids (Iterable[str]): Ids of history entries.

        """
        for record_id in record_ids:
            if record_id in self._recent_icon_lookups:
                continue
            self._recent_icon_lookups.add(record_id)
            item = self._recent_actions.get_recent_action_item(record_id)
            if item is None or item.action_type != "webaction":
                continue
            action_item = self._get_action_item(
                item.action_type,
                item.identifier,
                item.addon_name,
                item.project_name,
                item.folder_id,
                item.task_id,
                item.workfile_id,
            )
            if action_item is not None and action_item.icon:
                self._recent_actions.set_icon(record_id, action_item.icon)

    def trigger_recent_action(self, record_id: str) -> None:
        """Re-run a recent action against its stored context.

        What is stored with an entry is only a snapshot of how the action
        looked when it ran, so the action is looked up in its stored context
        first, against the addon versions of the bundle that is enabled now.
        An entry that cannot run is reported and kept, the history is
        shared with other machines and the action may be available there.
        Actions of inactive projects, which the launcher does not list, are
        not run either.

        Args:
            record_id (str): Id of the history entry.

        """
        item = self._recent_actions.get_recent_action_item(record_id)
        if item is None:
            return

        project_entity = None
        if item.project_name:
            project_entity = self._controller.get_project_entity(
                item.project_name
            )
        if project_entity and not project_entity["active"]:
            self._controller.emit_event(
                "recent_action.project_inactive",
                {"record_id": record_id, "project_name": item.project_name},
            )
            return

        action_item = self._get_action_item(
            item.action_type,
            item.identifier,
            item.addon_name,
            item.project_name,
            item.folder_id,
            item.task_id,
            item.workfile_id,
        )
        if action_item is None:
            self.log.warning(
                "Recent action '%s' is not available in its stored context.",
                item.identifier,
            )
            self._controller.emit_event(
                "recent_action.unavailable",
                {"record_id": record_id, "full_label": item.label},
            )
            return

        if item.action_type == "local":
            self.trigger_action(
                item.identifier,
                item.project_name,
                item.folder_id,
                item.task_id,
                item.workfile_id,
            )
            return

        context = WebactionContext(
            identifier=item.identifier,
            project_name=item.project_name,
            folder_id=item.folder_id,
            task_id=item.task_id,
            workfile_id=item.workfile_id,
            addon_name=item.addon_name,
            # Version of the addon that provides the action now, not
            #   the one that happened to provide it back then.
            addon_version=action_item.addon_version,
        )
        self.trigger_webaction(context, action_item.full_label, None)

    def get_action_config_values(self, context: WebactionContext):
        selection = self._prepare_selection(
            context.project_name,
            context.folder_id,
            context.task_id,
            context.workfile_id,
        )
        if not selection.is_project_selected:
            return {}

        request_data = self._get_webaction_request_data(selection)

        query = {
            "addonName": context.addon_name,
            "addonVersion": context.addon_version,
            "identifier": context.identifier,
            "variant": self._variant,
        }
        url = f"actions/config?{urlencode(query)}"
        try:
            response = ayon_api.post(url, **request_data)
            response.raise_for_status()
        except Exception:
            self.log.warning(
                "Failed to collect webaction config values.",
                exc_info=True
            )
            return {}
        return response.data

    def set_action_config_values(self, context, values):
        selection = self._prepare_selection(
            context.project_name,
            context.folder_id,
            context.task_id,
            context.workfile_id,
        )
        if not selection.is_project_selected:
            return {}

        request_data = self._get_webaction_request_data(selection)
        request_data["value"] = values

        query = {
            "addonName": context.addon_name,
            "addonVersion": context.addon_version,
            "identifier": context.identifier,
            "variant": self._variant,
        }
        url = f"actions/config?{urlencode(query)}"
        try:
            response = ayon_api.post(url, **request_data)
            response.raise_for_status()
        except Exception:
            self.log.warning(
                "Failed to store webaction config values.",
                exc_info=True
            )

    def _prepare_selection(
        self, project_name, folder_id, task_id, workfile_id
    ):
        project_entity = None
        if project_name:
            project_entity = self._controller.get_project_entity(project_name)
        project_settings = self._controller.get_project_settings(project_name)
        return LauncherActionSelection(
            project_name,
            folder_id,
            task_id,
            workfile_id,
            project_entity=project_entity,
            project_settings=project_settings,
        )

    def _get_webaction_request_data(self, selection: LauncherActionSelection):
        entity_type = None
        entity_id = None
        entity_subtypes = []
        if selection.is_workfile_selected:
            entity_type = "workfile"
            entity_id = selection.workfile_id
            entity_subtypes = []

        elif selection.is_task_selected:
            task_entity = selection.task_entity
            # Task does not exist anymore
            if task_entity is None:
                return None
            entity_type = "task"
            entity_id = task_entity["id"]
            entity_subtypes = [task_entity["taskType"]]

        elif selection.is_folder_selected:
            folder_entity = selection.folder_entity
            # Folder does not exist anymore
            if folder_entity is None:
                return None
            entity_type = "folder"
            entity_id = folder_entity["id"]
            entity_subtypes = [folder_entity["folderType"]]

        elif selection.is_project_selected:
            # Project actions are supported since AYON 1.9.1
            ma, mi, pa, _, _ = ayon_api.get_server_version_tuple()
            if (ma, mi, pa) < (1, 9, 1):
                return None
            entity_type = "project"

        entity_ids = []
        if entity_id:
            entity_ids.append(entity_id)

        project_name = selection.project_name
        return {
            "projectName": project_name,
            "entityType": entity_type,
            "entitySubtypes": entity_subtypes,
            "entityIds": entity_ids,
            # Hint for addon action resolvers, ignored by older servers
            "clientType": "desktop",
        }

    def _get_webactions(self, selection: LauncherActionSelection):
        request_data = self._get_webaction_request_data(selection)
        if request_data is None:
            return []

        project_name = selection.project_name
        entity_id = None
        if request_data["entityIds"]:
            entity_id = request_data["entityIds"][0]

        cache: CacheItem = self._webaction_items[project_name][entity_id]
        if cache.is_valid:
            return cache.get_data()

        try:
            # 'variant' query is supported since AYON backend 1.10.4
            query = urlencode({"variant": self._variant, "mode": "all"})
            response = ayon_api.post(
                f"actions/list?{query}", **request_data
            )
            response.raise_for_status()
        except Exception:
            self.log.warning("Failed to collect webactions.", exc_info=True)
            return []

        action_items = []
        for idx, action in enumerate(response.data["actions"]):
            # NOTE Settings variant may be important for triggering?
            # - action["variant"]
            icon = action.get("icon")
            if icon and icon["type"] == "url":
                if not urlparse(icon["url"]).scheme:
                    icon["type"] = "ayon_url"

            if icon:
                try:
                    icon = get_icon_def_from_data(icon)
                except ValueError:
                    icon = None

            config_fields = action.get("configFields") or []
            variant_label = action["label"]
            group_label = action.get("groupLabel")
            if not group_label:
                group_label = variant_label
                variant_label = None

            full_label = self.calculate_full_label(
                group_label, variant_label
            )
            identifier = action["identifier"]
            order = action["order"]
            if order is None:
                order = 0
                self.log.warning(
                    f"Got webaction without order. Identifier: {identifier}"
                )

            action_items.append(ActionItem(
                action_type="webaction",
                identifier=action["identifier"],
                order=order,
                suborder=idx,
                label=group_label,
                variant_label=variant_label,
                full_label=full_label,
                icon=icon,
                addon_name=action["addonName"],
                addon_version=action["addonVersion"],
                config_fields=config_fields,
                description=action.get("description"),
                # category=action["category"],
            ))

        action_items = self._filter_app_executables(
            project_name, selection.task_id, action_items
        )

        cache.update_data(action_items)
        return cache.get_data()

    def _get_action_item(
        self,
        action_type: str,
        identifier: str,
        addon_name: str | None,
        project_name: str | None,
        folder_id: str | None,
        task_id: str | None,
        workfile_id: str | None,
    ) -> ActionItem | None:
        """Get a single, already known action available in a context.

        Unlike 'get_action_items' this does not build the full list of
        actions for the context. A local action is resolved from the per
        project cache without contacting the server, webactions are only
        queried when a webaction is asked for.

        An action is identified by its identifier and the addon providing
        it, never by an addon version. The returned item is the action as
        the currently enabled bundle provides it, so callers re-triggering
        a previously seen action use the version that is enabled now.

        Args:
            action_type (str): Type of action, 'local' or 'webaction'.
            identifier (str): Action identifier.
            addon_name (str | None): Addon name (webactions only).
            project_name (str | None): Project name.
            folder_id (str | None): Folder id.
            task_id (str | None): Task id.
            workfile_id (str | None): Workfile id.

        Returns:
            ActionItem | None: Matching action item, 'None' if the action
                does not exist, is not compatible with the context or the
                context does not exist anymore.

        """
        controller = self._controller
        if project_name and (
            not controller.get_project_entity(project_name)
            or (
                folder_id
                and not controller.get_folder_entity(project_name, folder_id)
            )
            or (
                task_id
                and not controller.get_task_entity(project_name, task_id)
            )
        ):
            return None

        selection = self._prepare_selection(
            project_name, folder_id, task_id, workfile_id
        )
        if action_type == "local":
            actions, action_items = self._get_actions_snapshot(project_name)
            action = actions.get(identifier)
            if action is None or not action.is_compatible(selection):
                return None
            return action_items.get(identifier)

        return self._find_webaction_item(
            self._get_webactions(selection), identifier, addon_name
        )

    @staticmethod
    def _find_webaction_item(
        action_items: list[ActionItem],
        identifier: str,
        addon_name: str | None,
    ) -> ActionItem | None:
        for action_item in action_items:
            if (
                action_item.identifier == identifier
                and action_item.addon_name == addon_name
            ):
                return action_item
        return None

    @staticmethod
    def _get_app_name_from_action(action_item: ActionItem) -> str | None:
        """Get application full name from application webaction.

        Args:
            action_item (ActionItem): Action item.

        Returns:
            str | None: Application full name, or 'None' if action is not
                an application launch action of applications addon.

        """
        if action_item.addon_name != "applications":
            return None
        for prefix in APPLICATION_ACTION_PREFIXES:
            if action_item.identifier.startswith(prefix):
                return action_item.identifier[len(prefix):]
        return None

    def _get_app_action_ids_to_skip(
        self, project_name: str, app_action_ids: dict[str, list[str]]
    ) -> set[str]:
        """Get identifiers of application actions without valid executable.

        Only applications of passed actions are validated, results are
            cached per project and reused for other selections.

        Args:
            project_name (str): Project name.
            app_action_ids (dict[str, list[str]]): Action identifiers by
                application full name.

        Returns:
            set[str]: Identifiers of actions that should not be shown.

        """
        ids_to_skip = set()
        if not app_action_ids:
            return ids_to_skip

        validity = self._controller.get_app_executables_validity(
            project_name, app_action_ids.keys()
        )
        for app_name, valid in validity.items():
            if valid is False:
                ids_to_skip.update(app_action_ids[app_name])
        return ids_to_skip

    def _filter_app_executables(
        self,
        project_name: str | None,
        task_id: str | None,
        action_items: list[ActionItem],
    ) -> list[ActionItem]:
        """Filter out application actions without existing executable.

        Order of action items is kept.

        Args:
            project_name (str | None): Project name.
            task_id (str | None): Selected task id.
            action_items (list[ActionItem]): Webaction items.

        Returns:
            list[ActionItem]: Action items that can be triggered.

        """
        if not project_name or not task_id:
            return action_items

        app_action_ids = collections.defaultdict(list)
        for action_item in action_items:
            app_name = self._get_app_name_from_action(action_item)
            if app_name is not None:
                app_action_ids[app_name].append(action_item.identifier)

        ids_to_skip = self._get_app_action_ids_to_skip(
            project_name, app_action_ids
        )
        if not ids_to_skip:
            return action_items

        return [
            action_item
            for action_item in action_items
            if action_item.identifier not in ids_to_skip
        ]

    def _is_service_user(self) -> bool:
        """Check if the connection uses a service user API key.

        Uses cached token info of the connection, no request is made.

        Returns:
            bool: True if the connection uses a service user API key.

        """
        try:
            return ayon_api.is_service_user()
        except ValueError:
            # Raised when the connection is not logged in
            return False

    def _handle_webaction_response(self, data) -> WebactionResponse:
        response_type = data["type"]
        # Backwards compatibility -> 'server' type is not available since
        #   AYON backend 1.8.3
        if response_type == "server":
            return WebactionResponse(
                response_type,
                False,
                error_message="Please use AYON web UI to run the action.",
            )

        payload = data.get("payload") or {}

        download_uri = payload.get("extra_download")
        if download_uri is not None:
            # Find out if is relative or absolute URL
            if not urlparse(download_uri).scheme:
                ayon_url = ayon_api.get_base_url().rstrip("/")
                path = download_uri.lstrip("/")
                download_uri = f"{ayon_url}/{path}"

            # Use webbrowser to open file
            webbrowser.open_new_tab(download_uri)

        response = WebactionResponse(
            response_type,
            data["success"],
            data.get("message"),
            payload.get("extra_clipboard"),
        )
        if response_type == "simple":
            pass

        elif response_type == "redirect":
            # NOTE unused 'newTab' key because we always have to
            #   open new tab from desktop app.
            uri = payload["uri"]
            if not urlparse(uri).scheme:
                ayon_url = ayon_api.get_base_url().rstrip("/")
                path = uri.lstrip("/")
                uri = f"{ayon_url}/{path}"

            if not webbrowser.open_new_tab(uri):
                response.error_message = "Failed to open web browser."

        elif response_type == "form":
            p_submit_icon: str | None = payload["submit_icon"] or None
            p_cancel_icon: str | None = payload["cancel_icon"] or None

            submit_icon: dict[str, str] | None = None
            if p_submit_icon:
                submit_icon = MaterialSymbolsIcon(p_submit_icon).to_data()

            cancel_icon: dict[str, str] | None = None
            if p_cancel_icon:
                cancel_icon = MaterialSymbolsIcon(p_cancel_icon).to_data()

            response.form = WebactionForm(
                fields=payload["fields"],
                title=payload["title"],
                submit_label=payload["submit_label"],
                cancel_label=payload["cancel_label"],
                submit_icon=submit_icon,
                cancel_icon=cancel_icon,
            )

        elif response_type == "launcher":
            if payload is not None:
                uri = payload["uri"]
            else:
                uri = data["uri"]

            threading.Thread(
                target=self._run_launcher_action, args=(uri,), daemon=True
            ).start()

        elif response_type in ("query", "navigate"):
            response.error_message = (
                "Please use AYON web UI to run the action."
            )

        else:
            self.log.warning(
                f"Unknown webaction response type '{response_type}'"
            )
            response.error_message = "Unknown webaction response type."

        return response

    def _run_launcher_action(self, uri: str) -> None:
        """Run webaction of 'launcher' response type.

        AYON launcher started with the uri takes the action and starts
            AYON launcher with the action arguments, which picks the bundle
            and launcher version. To skip the first process, the action is
            taken here and the second process is started with the environment
            AYON launcher would prepare. That is possible only if
            the launcher would run the action as the same user.

        Args:
            uri (str): 'ayon-launcher://action' uri with server url
                and action token.

        """
        # Remove bundles from environment variables
        env = os.environ.copy()
        env.pop("AYON_BUNDLE_NAME", None)
        env.pop("AYON_STUDIO_BUNDLE_NAME", None)
        env = clean_envs_for_ayon_process(env)

        query = parse_qs(urlparse(uri).query)
        server_url = query["server_url"][0]
        try:
            if not self._uses_stored_token(server_url):
                run_detached_ayon_launcher_process(uri, env=env)
                return

            response = ayon_api.get(f"actions/take/{query['token'][0]}")
            response.raise_for_status()
            action_data = response.data

            for key in ("AYON_API_KEY", "AYON_USE_STAGING", "AYON_USE_DEV"):
                env.pop(key, None)
            variant = action_data["variant"]
            if variant == "staging":
                env["AYON_USE_STAGING"] = "1"
            elif variant != "production":
                env["AYON_USE_DEV"] = "1"
                env["AYON_BUNDLE_NAME"] = variant
            env["AYON_SERVER_URL"] = server_url
            env["AYON_IN_LOGIN_MODE"] = "1"
            env["AYON_WA_INTERNAL_EVENT_ID"] = action_data["eventId"]
            run_detached_ayon_launcher_process(
                *action_data["args"], env=env
            )
        except Exception:
            self.log.warning("Failed to run launcher action.", exc_info=True)

    def _uses_stored_token(self, server_url: str) -> bool:
        """Connection of this process uses the token stored for server url.

        AYON launcher started with the uri logs in with the stored token,
            and asks to log in if the token belongs to other user than
            the one who triggered the action.

        Args:
            server_url (str): Server url of the action uri.

        Returns:
            bool: Stored token is the token of current connection.

        """
        try:
            from ayon_common.connection.credentials import load_token

            token = load_token(server_url)
        except Exception:
            self.log.debug("Failed to load stored token.", exc_info=True)
            return False
        con = ayon_api.get_server_api_connection()
        return token is not None and token == con.access_token

    def _get_discovered_action_classes(self):
        with self._lock:
            return self._discover_action_classes()

    def _discover_action_classes(self):
        if self._discovered_actions is None:
            # NOTE We don't need to register the paths, but that would
            #   require to change discovery logic and deprecate all functions
            #   related to registering and discovering launcher actions.
            addons_manager = self._controller.get_addons_manager()
            actions_paths = addons_manager.collect_launcher_action_paths()
            for path in actions_paths:
                if path and os.path.exists(path):
                    register_launcher_action_path(path)
            self._discovered_actions = (
                discover_launcher_actions()
            )
        return self._discovered_actions

    def _get_action_objects(self):
        with self._lock:
            if self._actions is None:
                actions = {}
                for cls in self._get_discovered_action_classes():
                    obj = cls()
                    identifier = getattr(obj, "identifier", None)
                    if identifier is None:
                        identifier = cls.__name__
                    actions[identifier] = obj
                self._actions = actions
            return self._actions

    def _get_local_action_label_icon(
        self, identifier: str
    ) -> tuple[str, dict[str, str] | None] | None:
        """Get how a local action is labelled right now.

        Reads the discovered action itself, so it needs no project context
        and issues no requests. Meant for relabelling an action that is
        already known, when paying for a compatibility check is not worth
        it.

        Args:
            identifier (str): Action identifier.

        Returns:
            tuple[str, dict[str, str] | None] | None: Full label and icon
                definition of the action, 'None' if no such action exists.

        """
        action = self._get_action_objects().get(identifier)
        if action is None:
            return None
        full_label = self.calculate_full_label(
            action.label or identifier,
            getattr(action, "label_variant", None),
        )
        return full_label, get_action_icon(action)

    def _get_actions_snapshot(self, project_name):
        """Get action objects and their items from one discovery.

        A refresh from another thread must not change actions between
        getting the objects and their items.

        Returns:
            tuple[dict[str, LauncherAction], dict[str, ActionItem]]: Action
                objects and action items by identifier.

        """
        # Query server outside of the lock, controller caches the results
        project_entity = None
        if project_name:
            project_entity = self._controller.get_project_entity(project_name)
        project_settings = self._controller.get_project_settings(project_name)
        with self._lock:
            actions = self._get_action_objects()
            action_items = self._action_items.get(project_name)
            if action_items is None:
                action_items = self._build_action_items(
                    project_name, actions, project_entity, project_settings
                )
                self._action_items[project_name] = action_items
        return actions, action_items

    def _build_action_items(
        self, project_name, actions, project_entity, project_settings
    ):
        action_items = {}
        for identifier, action in actions.items():
            # Backwards compatibility from 0.3.3 (24/06/10)
            # TODO: Remove in future releases
            if hasattr(action, "project_settings"):
                action.project_entities[project_name] = project_entity
                action.project_settings[project_name] = project_settings

            label = action.label or identifier
            variant_label = getattr(action, "label_variant", None)
            full_label = self.calculate_full_label(
                label, variant_label
            )
            icon = get_action_icon(action)
            order = action.order
            # Make sure it is not 'None'
            if order is None:
                order = 0
                self.log.warning(
                    f"Got action without order. Identifier: {identifier}"
                )

            item = ActionItem(
                action_type="local",
                identifier=identifier,
                order=order,
                suborder=0,
                label=label,
                variant_label=variant_label,
                full_label=full_label,
                icon=icon,
                config_fields=[],
            )
            action_items[identifier] = item
        return action_items
