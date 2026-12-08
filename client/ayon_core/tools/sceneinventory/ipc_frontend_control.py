"""Scene Inventory controller running in the external UI process.

All methods are sent to 'IPCSceneInventoryBackend' in the host process,
the UI process does not use the host nor pipeline logic.
"""
from __future__ import annotations

import typing
from typing import Any, Callable, Iterable, Optional

from qtpy import QtCore

from ayon_core.ipc_communication import WaitCallback
from ayon_core.lib.events import QueuedEventSystem
from ayon_core.tools.ipc_utils.utils import execute_in_main_thread

from .abstract import AbstractSceneInventoryController

if typing.TYPE_CHECKING:
    from ayon_core.ipc_communication import RequestMessage
    from ayon_core.tools.common_models import (
        FolderItem,
        FolderTypeItem,
        ProductTypeIconMapping,
        ProjectItem,
        StatusItem,
    )
    from ayon_core.tools.ipc_utils.utils import CommunicationInfo

    from .abstract import (
        ContainerItem,
        InventoryActionItem,
        InventoryActionResult,
        RepresentationInfo,
        SwitchLoaderItem,
        VersionItem,
        VersionValue,
    )
    from .window import SceneInventoryWindow

_NOT_SET = object()


def _to_set(value: Optional[Iterable[Any]]) -> Optional[set[Any]]:
    """Convert iterable to set that can be passed via IPC."""
    if value is None:
        return None
    return set(value)


class _WorkerTask(QtCore.QRunnable):
    def __init__(self, func, *args, **kwargs):
        super().__init__()
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def run(self):
        self._func(*self._args, **self._kwargs)


class IPCSceneInventoryFrontend(AbstractSceneInventoryController):
    """Scene Inventory controller proxying all methods via IPC.

    Args:
        com_info (CommunicationInfo): Communication with the host process.

    """
    channel_name = "sceneinventory"

    def __init__(self, com_info: CommunicationInfo) -> None:
        self._com_info: CommunicationInfo = com_info
        self._window: Optional[SceneInventoryWindow] = None
        self._event_system = QueuedEventSystem()
        # Values that don't change for the lifetime of the host process
        self._host_values: dict[str, Any] = {}
        # One thread keeps order of the requests
        self._thread_pool = QtCore.QThreadPool()
        self._thread_pool.setMaxThreadCount(1)

        com_info.register_channel_handler(
            self.channel_name, self._handle_request
        )

    def get_window_subtitle(self) -> Optional[str]:
        return self._get_host_value("get_window_subtitle")

    def emit_event(
        self,
        topic: str,
        data: Optional[dict[str, Any]] = None,
        source: Optional[str] = None,
    ) -> None:
        if data is None:
            data = {}
        self._event_system.emit(topic, data, source)

    def register_event_callback(
        self, topic: str, callback: Callable
    ) -> None:
        self._event_system.add_callback(topic, callback)

    def reset(self, force: bool = False) -> None:
        self._trigger_method("reset", force=force)

    # Server connection
    def process_server_events(self) -> None:
        self._trigger_method("process_server_events")

    def check_server_available(self) -> bool:
        return self._trigger_getter("check_server_available")

    def get_server_connection_state(self) -> Optional[bool]:
        return self._trigger_getter("get_server_connection_state")

    # Context
    def get_current_context(self) -> dict[str, Optional[str]]:
        return self._trigger_getter("get_current_context")

    def get_current_project_name(self) -> Optional[str]:
        return self._trigger_getter("get_current_project_name")

    def get_current_folder_id(self) -> Optional[str]:
        return self._trigger_getter("get_current_folder_id")

    # Projects
    def get_project_items(
        self, sender: Optional[str] = None
    ) -> list[ProjectItem]:
        return self._trigger_getter("get_project_items", sender=sender)

    def get_project_status_items(
        self, project_name: Optional[str] = None
    ) -> list[StatusItem]:
        return self._trigger_getter(
            "get_project_status_items", project_name=project_name
        )

    def get_product_type_icons_mapping(
        self, project_name: Optional[str]
    ) -> ProductTypeIconMapping:
        return self._trigger_getter(
            "get_product_type_icons_mapping", project_name=project_name
        )

    # Containers
    def get_container_items(self) -> list[ContainerItem]:
        return self._trigger_getter("get_container_items")

    def get_container_items_by_id(
        self, item_ids: set[str]
    ) -> dict[str, Optional[ContainerItem]]:
        return self._trigger_getter(
            "get_container_items_by_id", item_ids=_to_set(item_ids)
        )

    def get_representation_info_items(
        self, project_name: str, representation_ids: set[str]
    ) -> dict[str, RepresentationInfo]:
        return self._trigger_getter(
            "get_representation_info_items",
            project_name=project_name,
            representation_ids=_to_set(representation_ids),
        )

    def get_version_items(
        self, project_name: str, product_ids: set[str]
    ) -> dict[str, dict[str, VersionItem]]:
        return self._trigger_getter(
            "get_version_items",
            project_name=project_name,
            product_ids=_to_set(product_ids),
        )

    def update_containers(
        self,
        item_ids: list[str],
        versions: list[VersionValue],
    ) -> dict[str, str]:
        return self._trigger_getter(
            "update_containers",
            item_ids=list(item_ids),
            versions=list(versions),
        )

    def remove_containers(self, item_ids: list[str]) -> dict[str, str]:
        return self._trigger_getter(
            "remove_containers", item_ids=list(item_ids)
        )

    # Inventory actions
    def get_inventory_action_items(
        self, item_ids: set[str]
    ) -> list[InventoryActionItem]:
        return self._trigger_getter(
            "get_inventory_action_items", item_ids=_to_set(item_ids)
        )

    def trigger_inventory_action(
        self, identifier: str, item_ids: set[str]
    ) -> InventoryActionResult:
        return self._trigger_getter(
            "trigger_inventory_action",
            identifier=identifier,
            item_ids=_to_set(item_ids),
        )

    # Switch dialog
    def get_switch_loader_items(
        self, project_name: str, representation_ids: set[str]
    ) -> list[SwitchLoaderItem]:
        return self._trigger_getter(
            "get_switch_loader_items",
            project_name=project_name,
            representation_ids=_to_set(representation_ids),
        )

    def switch_containers(
        self,
        project_name: str,
        representation_id_by_item_id: dict[str, str],
        loader_identifier: Optional[str] = None,
    ) -> dict[str, str]:
        return self._trigger_getter(
            "switch_containers",
            project_name=project_name,
            representation_id_by_item_id=dict(representation_id_by_item_id),
            loader_identifier=loader_identifier,
        )

    def get_folder_items(
        self, project_name: str, sender: Optional[str] = None
    ) -> dict[str, FolderItem]:
        return self._trigger_getter(
            "get_folder_items", project_name=project_name, sender=sender
        )

    def get_folder_type_items(
        self, project_name: str, sender: Optional[str] = None
    ) -> list[FolderTypeItem]:
        return self._trigger_getter(
            "get_folder_type_items",
            project_name=project_name,
            sender=sender,
        )

    def get_folder_label(
        self, project_name: str, folder_id: Optional[str]
    ) -> Optional[str]:
        return self._trigger_getter(
            "get_folder_label",
            project_name=project_name,
            folder_id=folder_id,
        )

    def get_folder_entities(
        self,
        project_name: str,
        folder_ids: set[str],
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        return self._trigger_getter(
            "get_folder_entities",
            project_name=project_name,
            folder_ids=_to_set(folder_ids),
            fields=_to_set(fields),
        )

    def get_product_entities(
        self,
        project_name: str,
        product_ids: Optional[set[str]] = None,
        folder_ids: Optional[set[str]] = None,
        product_names: Optional[set[str]] = None,
        fields: Optional[set[str]] = None,
        active: Optional[bool] = True,
    ) -> list[dict[str, Any]]:
        return self._trigger_getter(
            "get_product_entities",
            project_name=project_name,
            product_ids=_to_set(product_ids),
            folder_ids=_to_set(folder_ids),
            product_names=_to_set(product_names),
            fields=_to_set(fields),
            active=active,
        )

    def get_version_entities(
        self,
        project_name: str,
        version_ids: Optional[set[str]] = None,
        product_ids: Optional[set[str]] = None,
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        return self._trigger_getter(
            "get_version_entities",
            project_name=project_name,
            version_ids=_to_set(version_ids),
            product_ids=_to_set(product_ids),
            fields=_to_set(fields),
        )

    def get_last_version_entities(
        self,
        project_name: str,
        product_ids: set[str],
        fields: Optional[set[str]] = None,
    ) -> dict[str, dict[str, Any]]:
        return self._trigger_getter(
            "get_last_version_entities",
            project_name=project_name,
            product_ids=_to_set(product_ids),
            fields=_to_set(fields),
        )

    def get_representation_entities(
        self,
        project_name: str,
        representation_ids: Optional[set[str]] = None,
        version_ids: Optional[set[str]] = None,
        representation_names: Optional[set[str]] = None,
        names_by_version_ids: Optional[dict[str, list[str]]] = None,
        fields: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        if names_by_version_ids is not None:
            names_by_version_ids = {
                version_id: list(names)
                for version_id, names in names_by_version_ids.items()
            }
        return self._trigger_getter(
            "get_representation_entities",
            project_name=project_name,
            representation_ids=_to_set(representation_ids),
            version_ids=_to_set(version_ids),
            representation_names=_to_set(representation_names),
            names_by_version_ids=names_by_version_ids,
            fields=_to_set(fields),
        )

    # Site Sync
    def is_sitesync_enabled(self) -> bool:
        return self._trigger_getter("is_sitesync_enabled")

    def get_sites_information(
        self, project_name: str
    ) -> dict[str, Any]:
        return self._trigger_getter(
            "get_sites_information", project_name=project_name
        )

    def get_site_provider_icons(self) -> dict[str, str]:
        return self._trigger_getter("get_site_provider_icons")

    def get_representations_site_progress(
        self, project_name: str, representation_ids: set[str]
    ) -> dict[str, dict[str, float]]:
        return self._trigger_getter(
            "get_representations_site_progress",
            project_name=project_name,
            representation_ids=_to_set(representation_ids),
        )

    def resync_representations(
        self,
        project_name: str,
        representation_ids: set[str],
        site_type: str,
    ) -> None:
        self._trigger_getter(
            "resync_representations",
            project_name=project_name,
            representation_ids=_to_set(representation_ids),
            site_type=site_type,
        )

    def _handle_request(self, req: RequestMessage) -> None:
        if req.method == "show":
            execute_in_main_thread(self._show_window)

        elif req.method == "emit_event":
            execute_in_main_thread(self.emit_event, **req.params)

    def _show_window(self) -> None:
        if self._window is None:
            from .window import SceneInventoryWindow

            self._window = SceneInventoryWindow(controller=self)
            self._window.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)

        self._window.show()
        self._window.refresh()
        self._window.raise_()
        self._window.activateWindow()
        self._window.showNormal()

    def _get_host_value(self, method_name: str) -> Any:
        value = self._host_values.get(method_name, _NOT_SET)
        if value is _NOT_SET:
            value = self._trigger_getter(method_name)
            self._host_values[method_name] = value
        return value

    def _trigger_getter(self, method_name: str, **kwargs) -> Any:
        """Call a backend method and wait for the result.

        Can be called from any thread.

        Args:
            method_name (str): Name of method to call.
            **kwargs: Parameters for the method.

        Returns:
            Any: Result of the method.

        """
        return self._trigger(method_name, kwargs, True)

    def _trigger_method(self, method_name: str, **kwargs) -> None:
        """Call a backend method without waiting for a response.

        Args:
            method_name (str): Name of method to call.
            **kwargs: Parameters for the method.

        """
        self._trigger(method_name, kwargs, False)

    def _trigger(
        self,
        method_name: str,
        params: dict[str, Any],
        wait: bool,
    ) -> Any:
        response_callback = WaitCallback()
        task = _WorkerTask(
            self._com_info.send_request,
            self.channel_name,
            method_name,
            params,
            callback=response_callback,
        )
        self._thread_pool.start(task)
        if not wait:
            return None

        app = QtCore.QCoreApplication.instance()
        # Folders widget calls the controller from worker threads,
        #   only the main thread may process Qt events while waiting.
        in_main_thread = (
            app is not None
            and QtCore.QThread.currentThread() == app.thread()
        )
        while not response_callback.is_done():
            if not self._com_info.is_parent_process_alive():
                raise RuntimeError(
                    "Parent process has exited"
                    f" while waiting for '{method_name}'"
                )
            if in_main_thread:
                # Keep UI and queued callbacks responsive
                app.processEvents(QtCore.QEventLoop.AllEvents, 5)
                response_callback.wait(0.01)
            else:
                response_callback.wait(0.1)

        response = response_callback.response
        if response is None:
            raise RuntimeError(f"No response payload for '{method_name}'")

        if not response.ok:
            raise RuntimeError(
                response.error or f"Request '{method_name}' failed"
            )
        return response.result
