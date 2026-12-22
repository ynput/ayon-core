"""Abstract base classes for loader tool."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
import typing
from typing import Iterable, Any, Callable, Literal

from ayon_core.lib.icon_definitions import (
    IconBase,
    get_icon_def_from_data,
)
from ayon_core.lib.attribute_definitions import (
    AbstractAttrDef,
    deserialize_attr_defs,
    serialize_attr_defs,
)
from ayon_core.tools.common_models import TaskItem, ProjectItem

if typing.TYPE_CHECKING:
    from ayon_core.tools.common_models import FolderTypeItem, StatusItem
    from ayon_core.tools.common_models.settings import TaskSortMode


@dataclass
class RepreItem:
    """Representation item.

    Attributes:
        representation_id (str): Representation id.
        representation_name (str): Representation name.
        representation_icon (IconBase): Representation icon definition.
        product_name (str): Product name.
        folder_label (str): Folder label.
        colorspace (str | None): Colorspace stored on publish, or
            'display / view' for outputs baked to a display.
        ocio_config (str | None): OCIO config template (or path) stored
            with the colorspace on publish.
    """

    representation_id: str
    representation_name: str
    representation_icon: IconBase
    product_name: str
    folder_label: str
    colorspace: str | None
    ocio_config: str | None

    def to_data(self) -> dict[str, Any]:
        return dict(
            representation_id=self.representation_id,
            representation_name=self.representation_name,
            representation_icon=self.representation_icon.to_data(),
            product_name=self.product_name,
            folder_label=self.folder_label,
            colorspace=self.colorspace,
            ocio_config=self.ocio_config,
        )

    @classmethod
    def from_data(cls, data) -> RepreItem:
        data["representation_icon"] = get_icon_def_from_data(
            data["representation_icon"]
        )
        return cls(**data)


@dataclass
class ProductGroupsInfo:
    """Product group names related to a selection of products.

    Attributes:
        selected (set[str]): Group names set on the selected products.
        available (set[str]): Group names used by any product in the
            folders of the selected products.
    """

    selected: set[str] = field(default_factory=set)
    available: set[str] = field(default_factory=set)

    def to_data(self) -> dict[str, Any]:
        return dict(
            selected=list(self.selected),
            available=list(self.available),
        )

    @classmethod
    def from_data(cls, data) -> ProductGroupsInfo:
        return cls(
            selected=set(data["selected"]),
            available=set(data["available"]),
        )


class LoadersGrouping(Enum):
    """How the actions menu lists loaders that load per representation.

    Attributes:
        UNGROUPED: An item for each loader and representation.
        GROUPED: A submenu for each loader, listing its representations.
        GROUPED_IF_MULTIPLE: A submenu only for the loaders that can load
            more than one representation, the others get a single item.

    """
    UNGROUPED = "ungrouped"
    GROUPED = "grouped"
    GROUPED_IF_MULTIPLE = "grouped_if_multiple"


@dataclass
class ActionAlternativeItem:
    """Alternative way how to launch an action.

    Args:
        identifier (str): Alternative launch identifier.
        icon (IconBase | dict[str, Any] | None): Icon definition. Default
            option box icon is used if not set.
        tooltip (str | None): Tooltip.

    """
    identifier: str
    icon: IconBase | dict[str, Any] | None = None
    tooltip: str | None = None

    def to_data(self) -> dict[str, Any]:
        return dict(
            identifier=self.identifier,
            icon=self.icon,
            tooltip=self.tooltip,
        )

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "ActionAlternativeItem":
        return cls(**data)


@dataclass
class ActionItem:
    """Action item that can be triggered.

    Action item is defined for a specific context. To trigger the action
    use 'identifier' and context, it necessary also use 'options'.

    Args:
        identifier (str): Action identifier.
        label (str): Action label.
        group_label (str | None): Group label.
        icon (IconBase | dict[str, Any] | None): Action icon definition.
        tooltip (str | None): Action tooltip.
        order (int): Action order.
        data (dict[str, Any] | None): Additional action data.
        options (list[AbstractAttrDef] | None):
            Action options. Note: 'qargparse' is considered as deprecated.
        alternative_launch_items (list[ActionAlternativeItem]): Alternative
            ways how to launch the action. A button is shown next to
            the action for each of them.

    """
    identifier: str
    label: str
    group_label: str | None
    icon: IconBase | dict[str, Any] | None
    tooltip: str | None
    order: int
    data: dict[str, Any] | None
    options: list[AbstractAttrDef] | None
    alternative_launch_items: list[ActionAlternativeItem]

    @property
    def full_label(self) -> str:
        """Label including the group, e.g. 'Open file / exr'."""
        if self.group_label:
            return f"{self.group_label} / {self.label}"
        return self.label

    def _options_to_data(self):
        options = self.options
        if not options:
            return options
        if isinstance(options[0], AbstractAttrDef):
            return serialize_attr_defs(options)
        # NOTE: Data conversion is not used by default in loader tool. But for
        #   future development of detached UI tools it would be better to be
        #   prepared for it.
        raise NotImplementedError(
            f"{self.__class__.__name__}.to_data is not implemented."
            " Use Attribute definitions from 'ayon_core.lib'"
            " instead of 'qargparse'."
        )

    def to_data(self) -> dict[str, Any]:
        options = self._options_to_data()
        return dict(
            identifier=self.identifier,
            label=self.label,
            group_label=self.group_label,
            icon=self.icon,
            tooltip=self.tooltip,
            order=self.order,
            data=self.data,
            options=options,
            alternative_launch_items=[
                item.to_data()
                for item in self.alternative_launch_items
            ],
        )

    @classmethod
    def from_data(cls, data) -> "ActionItem":
        options = data["options"]
        if options:
            options = deserialize_attr_defs(options)
        data["options"] = options
        data["alternative_launch_items"] = [
            ActionAlternativeItem.from_data(item)
            for item in data["alternative_launch_items"]
        ]
        return cls(**data)


DefaultActionTrigger = Literal["double_click", "spacebar"]


class AbstractBrowserController(ABC):
    """Base loader controller abstraction.

    Abstract base class that is required for both frontend and backed.
    """

    @abstractmethod
    def process_server_events(self) -> None:
        """Process AYON server events received via websocket.

        Server events are received in a background thread and are queued.
        This method must be called from the main (UI) thread periodically,
        the queued events are emitted as controller events:
        - "ayon.connection.opened"
        - "ayon.connection.closed"
        - "ayon.auth.failed"
        - "ayon.server.restart"

        """
        pass

    @abstractmethod
    def check_server_available(self) -> bool:
        """Check if server is available.

        Request to server is sent only if the connection state is not
        known yet. Starts listening to server events, so
        "ayon.connection.opened" is emitted once connection is established.

        Can be used to postpone refresh of UI until the server is available.

        Returns:
            bool: 'False' if server is not available.

        """
        pass

    @abstractmethod
    def get_server_connection_state(self) -> bool | None:
        """Server connection state.

        Returns:
            bool | None: 'True' if connected, 'False' if disconnected
                and 'None' if state is not known yet.

        """
        pass

    @abstractmethod
    def get_window_subtitle(self) -> str | None:
        """Get window subtitle.

        Returns:
            str | None: Window subtitle.

        """

    @abstractmethod
    def reset(self) -> None:
        """Reset all cached data to reload everything.

        Triggers events "controller.reset.started" and
        "controller.reset.finished".
        """

        pass

    @abstractmethod
    def reset_hierarchy(self) -> None:
        """Reset cached folders and tasks.

        Folders are kept if server events confirm that they did not
        change, so they are not queried on each refresh.
        """

        pass

    @abstractmethod
    def emit_event(
        self,
        topic: str,
        data: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> None:
        """Emit event with a certain topic, data and source.

        The event should be sent to both frontend and backend.

        Args:
            topic (str): Event topic name.
            data (dict[str, Any] | None): Event data.
            source (str | None): Event source.

        """
        pass

    @abstractmethod
    def register_event_callback(
        self, topic: str, callback: Callable
    ) -> None:
        """Register callback for an event topic.

        Args:
            topic (str): Event topic name.
            callback (func): Callback triggered when the event is emitted.

        """
        pass

    @abstractmethod
    def get_current_context(self) -> dict[str, str | None]:
        """Current context is a context of the current scene.

        Example output:
            {
                "project_name": "MyProject",
                "folder_id": "0011223344-5566778-99",
                "task_name": "Compositing",
            }

        Returns:
            dict[str, str | None]: Context data.

        """
        pass

    @abstractmethod
    def get_host_name(self) -> str:
        """Name of the host the tool runs in.

        Returns:
            str: Host name, empty string if the tool does not run in
                a host, e.g. in tray.

        """
        pass

    @abstractmethod
    def get_project_settings(self, project_name: str) -> dict[str, Any]:
        """Project settings.

        Args:
            project_name (str): Project name.

        Returns:
            dict[str, Any]: Project settings.

        """
        pass

    @abstractmethod
    def get_project_items(
        self, sender: str | None = None
    ) -> list[ProjectItem]:
        """Items for all projects available on server.

        Triggers event topics "projects.refresh.started" and
        "projects.refresh.finished" with data:
            {
                "sender": sender
            }

        Notes:
            Filtering of projects is done in UI.

        Args:
            sender (str | None): Sender who requested the items.

        Returns:
            list[ProjectItem]: List of project items.

        """
        pass

    @abstractmethod
    def get_project_entity(
        self, project_name: str | None
    ) -> dict[str, Any] | None:
        """Project entity, served from the shared projects cache.

        Args:
            project_name (str | None): Project name.

        Returns:
            dict[str, Any] | None: Project entity, or None when the
                project was not found.

        """
        pass

    @abstractmethod
    def get_folder_type_items(
        self, project_name: str, sender: str | None = None
    ) -> list[FolderTypeItem]:
        """Folder type items for a project.

        This function may trigger events with topics
        'projects.folder_types.refresh.started' and
        'projects.folder_types.refresh.finished' which will contain
        'sender' value in data.

        Args:
            project_name (str): Project name.
            sender (str | None): Who requested folder type items.

        Returns:
            list[FolderTypeItem]: Folder type information.

        """
        pass

    @abstractmethod
    def get_project_status_items(
        self, project_name: str, sender: str | None = None
    ) -> list[StatusItem]:
        """Status items for a project.

        Triggers event topics "projects.statuses.refresh.started" and
        "projects.statuses.refresh.finished" with 'sender' and
        'project_name' in data.

        Args:
            project_name (str): Project name.
            sender (str | None): Who requested status items.

        Returns:
            list[StatusItem]: Project status information.

        """
        pass

    @abstractmethod
    def get_folder_items(
        self,
        project_name: str,
        sender: str | None = None,
    ):
        """Folder items for a project.

        Args:
            project_name (str): Project name.
            sender (str | None): Sender who requested the name.

        Returns:
            dict[str, FolderItem]: Folder items by folder id.

        """
        pass

    @abstractmethod
    def get_task_items(
        self,
        project_name: str,
        folder_ids: Iterable[str],
        sender: str | None = None,
    ) -> list[TaskItem]:
        """Task items for folder ids.

        Args:
            project_name (str): Project name.
            folder_ids (Iterable[str]): Folder ids.
            sender (str | None): Sender who requested the items.

        Returns:
            list[TaskItem]: List of task items.

        """
        pass

    @abstractmethod
    def get_thumbnail_paths(
        self,
        project_name: str,
        entity_type: str,
        entity_ids: set[str],
        use_server_fallback: bool = True,
    ) -> dict[str, str | None]:
        """Get paths to thumbnails of entities.

        Thumbnails that are not cached yet are downloaded from server, so
        the method should not be called from the main thread.

        Args:
            project_name (str): Project name.
            entity_type (str): Entity type, e.g. 'folder' or 'task'.
            entity_ids (set[str]): Entity ids.
            use_server_fallback (bool): Let the server resolve thumbnails
                of entities without own thumbnail, like AYON frontend
                does. Requires a request for each such entity.

        Returns:
            dict[str, str | None]: Thumbnail path by entity id.

        """
        pass

    @abstractmethod
    def get_task_type_items(self, project_name, sender=None):
        """Task type items for a project.

        This function may trigger events with topics
        'projects.task_types.refresh.started' and
        'projects.task_types.refresh.finished' which will contain 'sender'
        value in data.
        That may help to avoid re-refresh of items in UI elements.

        Args:
            project_name (str): Project name.
            sender (str): Who requested task type items.

        Returns:
            list[TaskTypeItem]: Task type information.

        """
        pass

    @abstractmethod
    def get_task_sorting_mode(self, project_name: str | None) -> TaskSortMode:
        """Used by tasks widget to define how tasks are sorted.

        Args:
            project_name (str | None): Name of the project.

        Returns:
            TaskSortMode: Task sorting mode.

        """

    @abstractmethod
    def get_my_tasks_entity_ids(
        self, project_name: str
    ) -> dict[str, list[str]]:
        """Get entity ids for my tasks.

        Args:
            project_name (str): Project name.

        Returns:
            dict[str, list[str]]: Folder and task ids.

        """
        pass

    @abstractmethod
    def get_representation_items(
        self, project_name: str, version_ids: Iterable[str]
    ) -> list[RepreItem]:
        """Representation items for version ids.

        Triggers event topics "model.representations.refresh.started" and
        "model.representations.refresh.finished" with data:
            {
                "project_name": project_name,
                "version_ids": version_ids,
                "sender": sender
            }

        Args:
            project_name (str): Project name.
            version_ids (Iterable[str]): Version ids.

        Returns:
            list[RepreItem]: List of representation items.

        """
        pass

    @abstractmethod
    def get_versions_representation_count(
        self, project_name: str, version_ids: set[str]
    ) -> dict[str, int]:
        """
        Args:
            project_name (str): Project name.
            version_ids (set[str]): Version ids.

        Returns:
            dict[str, int]: Representation count by version id.

        """
        pass

    @abstractmethod
    def get_product_groups_info(
        self, project_name: str, product_ids: set[str]
    ) -> ProductGroupsInfo:
        """Product group names related to passed products.

        Args:
            project_name (str): Project name.
            product_ids (set[str]): Product ids.

        Returns:
            ProductGroupsInfo: Group names of the products and group names
                available in their folders.

        """
        pass

    @abstractmethod
    def can_change_products_group(self, project_name: str) -> bool:
        """Whether current user may write the product group attribute.

        Args:
            project_name (str): Project name.

        Returns:
            bool: Product group attribute can be changed by the user.

        """
        pass

    @abstractmethod
    def change_products_group(
        self, project_name: str, product_ids: set[str], group_name: str
    ) -> None:
        """Change group name of passed products.

        Triggers event "products.group.changed" with data:
            {
                "project_name": project_name,
                "product_ids": product_ids,
                "group_name": group_name,
            }

        Args:
            project_name (str): Project name.
            product_ids (set[str]): Product ids to change group name for.
            group_name (str): Group name to set, empty string to ungroup.

        """
        pass

    @abstractmethod
    def set_selected_project(self, project_name: str) -> None:
        """Set selected project.

        Project selection changed in UI. This is required method
            by ProjectsCombobox.
        """
        pass

    # Load action items
    @abstractmethod
    def get_action_items(
        self,
        project_name: str,
        entity_ids: list[str],
        entity_type: str,
        loaders_grouping: LoadersGrouping,
    ) -> list[ActionItem]:
        """Action items for versions selection.

        Args:
            project_name (str): Project name.
            entity_ids (list[str]): Entity ids, in the order the tool
                lists them.
            entity_type (str): Entity type.
            loaders_grouping (LoadersGrouping): Whether the items of a
                loader that loads per representation are grouped under
                the loader label, with the representation name as item
                label.

        Returns:
            list[ActionItem]: List of action items.

        """
        pass

    @abstractmethod
    def warm_up_action_items(self, project_name: str) -> None:
        """Discover action plugins for a project.

        Makes the first context menu for the project open faster. Must be
        called from the main thread as plugins may use host APIs.

        Args:
            project_name (str): Project name.

        """
        pass

    @abstractmethod
    def prefetch_version_action_contexts(
        self, project_name: str, version_ids: set[str]
    ) -> None:
        """Cache data needed for version action items.

        Makes the context menu for the selection open faster. Only queries
        the server, so it is safe to call from a background thread.

        Args:
            project_name (str): Project name.
            version_ids (set[str]): Selected version ids.

        """
        pass

    @abstractmethod
    def trigger_default_action(
        self,
        project_name: str,
        version_id: str,
        trigger: DefaultActionTrigger,
    ) -> bool:
        """Trigger the default action of a version.

        The action is defined by 'ayon+settings://core/tools/loader'
        profiles, matched by the host and task the tool runs in and by
        the version's product.
        The first available action of the matching profile is triggered
        the same way as with 'trigger_action_item'.

        Triggers event "default_action.triggered" with data:
            {
                "project_name": project_name,
                "version_id": version_id,
                "trigger": trigger,
                "action_names": [<Action names from settings>],
                "action_label": <Label of triggered action> | None,
            }

        The "action_label" is None if none of the actions is available
        for the version, nothing is triggered in that case.

        Args:
            project_name (str): Project name.
            version_id (str): Version id.
            trigger (DefaultActionTrigger): What the user did.

        Returns:
            bool: False if no action is set for the trigger, so the UI
                should handle the trigger its own way.

        """
        pass

    @abstractmethod
    def trigger_action_item(
        self,
        identifier: str,
        project_name: str,
        selected_ids: list[str],
        selected_entity_type: str,
        data: dict[str, Any] | None,
        options: dict[str, Any],
        form_values: dict[str, Any],
        alternative_identifier: str | None,
    ):
        """Trigger action item.

        Triggers event "load.started" with data:
            {
                "identifier": identifier,
                "id": <Random UUID>,
            }

        And triggers "load.finished" with data:
            {
                "identifier": identifier,
                "id": <Random UUID>,
                "error_info": [...],
            }

        Args:
            identifier (sttr): Plugin identifier.
            project_name (str): Project name.
            selected_ids (list[str]): Selected entity ids, in the order
                the tool lists them. Loaders run in this order.
            selected_entity_type (str): Selected entity type.
            data (dict[str, Any] | None): Additional action item data.
            options (dict[str, Any]): Action option values from UI.
            form_values (dict[str, Any]): Action form values from UI.
            alternative_identifier (str | None): Identifier of alternative
                launch used to launch the action.

        """
        pass

    @abstractmethod
    def is_standard_projects_filter_enabled(self):
        """Is standard projects filter enabled.

        This is used for filtering out when loader tool is used in a host. In
        that case only current project and library projects should be shown.

        Returns:
            bool: Frontend should filter out non-library projects, except
                current context project.

        """
        pass
