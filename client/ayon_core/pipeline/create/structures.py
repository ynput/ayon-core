from __future__ import annotations

import copy
import collections
from uuid import uuid4
from dataclasses import dataclass
from enum import Enum
import typing
from typing import (
    Any,
    Callable,
    ItemsView,
    Iterable,
    Iterator,
    KeysView,
    ValuesView,
)

from ayon_core.lib import Logger
from ayon_core.lib.attribute_definitions import (
    AbstractAttrDef,
    ButtonDef,
    UnknownDef,
    serialize_attr_defs,
    deserialize_attr_defs,
)

from ayon_core.pipeline import (
    AYON_INSTANCE_ID,
    AVALON_INSTANCE_ID,
)

from .exceptions import ImmutableKeyError
from .changes import TrackChangesItem

if typing.TYPE_CHECKING:
    from .context import CreateContext
    from .creator_plugins import BaseCreator

log = Logger.get_logger(__name__)


class IntEnum(int, Enum):
    """An int-based Enum class that allows for int comparison."""

    def __int__(self) -> int:
        return self.value


class ParentFlags(IntEnum):
    # Delete instance if parent is deleted
    parent_lifetime = 1
    # Active state is propagated from parent to children
    # - the active state is propagated in collection phase
    # NOTE It might be helpful to have a function that would return "real"
    #   active state for instances
    share_active = 1 << 1


@dataclass
class ButtonCallbackInfo:
    """Button callback info passed to button definition callback."""
    create_context: CreateContext
    instance_ids: list[str | None]


@dataclass
class ProductTypeItem:
    """Structure to define product types for a create plugin.

    Product types can be used as studio definitions of a product base type.

    It is expected that attributes will be added/removed in the future,
        in that regards it is recommended to use pre-defined methods
        'new' and 'from_data' that do safely handle those cases and
        can contain backwards/forwards compatibility if needed.

    Attributes:
        product_type (str): Name of a product type.
        label (str): Product type label shown in Create view.

    """
    product_type: str
    label: str | None = None

    @classmethod
    def new(
        cls,
        *,
        product_type: str,
        label: str,
        **unknown: Any,
    ) -> ProductTypeItem:
        if unknown:
            unknown_keys = ", ".join(f"'{k}'" for k in unknown.keys())
            log.info(
                f"Unknown keys in ProductTypeItem: {unknown_keys}"
            )

        return cls(
            product_type=product_type,
            label=label,
        )

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> ProductTypeItem:
        return cls.new(**data)


class ConvertorItem:
    """Item representing convertor plugin.

    Args:
        identifier (str): Identifier of convertor.
        label (str): Label which will be shown in UI.
    """

    def __init__(self, identifier: str, label: str) -> None:
        self._id = str(uuid4())
        self.identifier = identifier
        self.label = label

    @property
    def id(self) -> str:
        return self._id

    def to_data(self) -> dict[str, str]:
        return {
            "id": self.id,
            "identifier": self.identifier,
            "label": self.label
        }

    @classmethod
    def from_data(cls, data: dict[str, str]) -> ConvertorItem:
        obj = cls(data["identifier"], data["label"])
        obj._id = data["id"]
        return obj


class InstanceMember:
    """Representation of instance member.

    TODO:
    Implement and use!
    """

    def __init__(self, instance: CreatedInstance, name: str) -> None:
        self.instance = instance

        instance.add_members([self])

        self.name = name
        self._actions: list[dict[str, Any]] = []

    def add_action(self, label: str, callback: Callable[[], Any]) -> None:
        self._actions.append({
            "label": label,
            "callback": callback
        })


class InstanceFamilies:
    """Helper class to handle families of an instance.

    Works with families as with set of strings. Changes are tracked and
        instance is notified about changes.

    Args:
        instance (CreatedInstance): Instance to which families belong.
        families (list[str] | set[str] | None): Current families of
            the instance.

    """
    def __init__(
        self,
        instance: CreatedInstance,
        families: list[str] | set[str] | None,
    ) -> None:
        if families is None:
            families = set()
        elif isinstance(families, list):
            families = set(families)
        elif not isinstance(families, set):
            families = set()

        self.origin_data: list[str] = sorted(families)
        self.families: set[str] = families
        self._instance = instance

    def __iter__(self) -> Iterator[str]:
        return iter(self.families)

    def __contains__(self, family: str) -> bool:
        return family in self.families

    def __add__(self, other: Any) -> set[str]:
        if isinstance(other, str):
            return self.families.union({other})
        if isinstance(other, InstanceFamilies):
            return self.families.union(other.families)
        return self.families.union(set(other))

    def __iadd__(self, other: Any) -> InstanceFamilies:
        if isinstance(other, str):
            other = {other}
        self.extend(other)
        return self

    def mark_as_stored(self) -> None:
        self.origin_data = sorted(self.families)

    def data_to_store(self) -> list[str]:
        return sorted(self.families)

    def set(self, value: Any) -> None:
        old = self.families.copy()
        if isinstance(value, InstanceFamilies):
            self.families = value.families.copy()
        elif isinstance(value, (list, set, tuple)):
            self.families = set(value)
        elif isinstance(value, str):
            self.families = {value}
        else:
            raise TypeError(
                f"Got invalid type for families '{type(value)}'."
            )

        if old != self.families:
            self._instance.families_changed(self.families.copy())

    def add(self, family: str) -> None:
        if family in self.families:
            return
        self.families.add(family)
        self._instance.families_changed(self.families.copy())

    def remove(self, *families: str) -> None:
        removed = set()
        for family in families:
            if family not in self.families:
                continue
            self.families.remove(family)
            removed.add(family)

        if removed:
            self._instance.families_changed(self.families.copy())

    def extend(self, families: Iterable[str]) -> None:
        added = set()
        for family in families:
            if family not in self.families:
                added.add(family)
                self.families.add(family)

        if added:
            self._instance.families_changed(self.families.copy())

    def append(self, family: str) -> None:
        """Backwards compatibility."""
        self.add(family)


class AttributeValues:
    """Container which keep values of Attribute definitions.

    Goal is to have one object which hold values of attribute definitions for
    single instance.

    Has dictionary like methods. Not all of them are allowed all the time.

    Args:
        parent (CreatedInstance | PublishAttributes): Parent object.
        key (str): Key of attribute values.
        attr_defs (Iterable[AbstractAttrDef]): Definitions of value type
            and properties.
        values (dict[str, Any]): Values after possible conversion.
        origin_data (dict[str, Any] | None): Values loaded from host before
            conversion.

    """
    def __init__(
        self,
        parent: CreatedInstance | PublishAttributes,
        key: str,
        attr_defs: Iterable[AbstractAttrDef],
        values: dict[str, Any],
        origin_data: dict[str, Any] | None = None,
    ) -> None:
        self._parent = parent
        self._key = key
        if origin_data is None:
            origin_data = copy.deepcopy(values)
        self._origin_data = origin_data

        attr_defs = list(attr_defs)

        attr_defs_by_key: dict[str, AbstractAttrDef] = {}
        button_defs_by_key: dict[str, ButtonDef] = {}
        for attr_def in attr_defs:
            if attr_def.is_value_def:
                attr_defs_by_key[attr_def.key] = attr_def
            elif isinstance(attr_def, ButtonDef):
                button_defs_by_key[attr_def.key] = attr_def

        for key, value in values.items():
            if key not in attr_defs_by_key:
                new_def = UnknownDef(key, label=key, default=value)
                attr_defs.append(new_def)
                attr_defs_by_key[key] = new_def

        self._attr_defs = attr_defs
        self._attr_defs_by_key = attr_defs_by_key
        self._button_defs_by_key = button_defs_by_key

        self._data: dict[str, Any] = {}
        for attr_def in attr_defs:
            value = values.get(attr_def.key)
            if value is None:
                continue
            converted_value = attr_def.convert_value(value)
            # QUESTION Could we just use converted value all the time?
            if converted_value == value:
                self._data[attr_def.key] = value

    def __setitem__(self, key: str, value: Any) -> None:
        if key not in self._attr_defs_by_key:
            raise KeyError("Key \"{}\" was not found.".format(key))

        self.update({key: value})

    def __getitem__(self, key: str) -> Any:
        if key not in self._attr_defs_by_key:
            return self._data[key]
        return self._data.get(key, self._attr_defs_by_key[key].default)

    def __contains__(self, key: str) -> bool:
        return key in self._attr_defs_by_key

    def __iter__(self) -> Iterator[str]:
        for key in self._attr_defs_by_key:
            yield key

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._attr_defs_by_key:
            return self[key]
        return default

    def keys(self) -> KeysView[str]:
        return self._attr_defs_by_key.keys()

    def values(self) -> Iterator[Any]:
        for key in self._attr_defs_by_key.keys():
            yield self._data.get(key)

    def items(self) -> Iterator[tuple[str, Any]]:
        for key in self._attr_defs_by_key.keys():
            yield key, self._data.get(key)

    def get_attr_def(
        self, key: str, default: AbstractAttrDef | None = None
    ) -> AbstractAttrDef | None:
        button_def = self._button_defs_by_key.get(key)
        if button_def is not None:
            return button_def
        return self._attr_defs_by_key.get(key, default)

    def update(self, value: dict[str, Any]) -> None:
        changes = self._update(value)
        if changes:
            self._parent.attribute_value_changed(self._key, changes)

    def pop(self, key: str, default: Any = None) -> Any:
        value, changes = self._pop(key, default)
        if changes:
            self._parent.attribute_value_changed(self._key, changes)
        return value

    def set_value(self, value: dict[str, Any]) -> None:
        pop_keys = set(self._data.keys()) - set(value.keys())
        changes = self._update(value)
        for key in pop_keys:
            _, key_changes = self._pop(key, None)
            changes.update(key_changes)

        if changes:
            self._parent.attribute_value_changed(self._key, changes)

    def reset_values(self) -> None:
        self._data = {}

    def mark_as_stored(self) -> None:
        self._origin_data = copy.deepcopy(self._data)

    @property
    def attr_defs(self) -> list[AbstractAttrDef]:
        """Pointer to attribute definitions.

        Returns:
            list[AbstractAttrDef]: Attribute definitions.
        """

        return list(self._attr_defs)

    @property
    def origin_data(self) -> dict[str, Any]:
        return copy.deepcopy(self._origin_data)

    def data_to_store(self) -> dict[str, Any]:
        """Create new dictionary with data to store.

        Returns:
            dict[str, Any]: Attribute values that should be stored.
        """

        output = {}
        for key in self._data:
            output[key] = self[key]

        for key, attr_def in self._attr_defs_by_key.items():
            if key not in output:
                output[key] = attr_def.default
        return output

    def get_serialized_attr_defs(self) -> list[dict[str, Any]]:
        """Serialize attribute definitions to json serializable types.

        Returns:
            list[dict[str, Any]]: Serialized attribute definitions.
        """

        return serialize_attr_defs(self._attr_defs)

    def _update(self, value: dict[str, Any]) -> dict[str, Any]:
        changes = {}
        for key, key_value in dict(value).items():
            if key in self._data and self._data.get(key) == key_value:
                continue
            self._data[key] = key_value
            changes[key] = key_value
        return changes

    def _pop(self, key: str, default: Any) -> tuple[Any, dict[str, Any]]:
        has_key = key in self._data
        value = self._data.pop(key, default)
        # Remove attribute definition if is 'UnknownDef'
        # - gives option to get rid of unknown values
        attr_def = self._attr_defs_by_key.get(key)
        changes: dict[str, Any] = {}
        if isinstance(attr_def, UnknownDef):
            self._attr_defs_by_key.pop(key)
            self._attr_defs.remove(attr_def)
        elif has_key:
            changes[key] = None
        return value, changes


class CreatorAttributeValues(AttributeValues):
    """Creator specific attribute values of an instance."""
    _parent: CreatedInstance

    @property
    def instance(self) -> CreatedInstance:
        return self._parent


class PublishAttributeValues(AttributeValues):
    """Publish plugin specific attribute values.

    Values are for single plugin which can be on `CreatedInstance`
    or context values stored on `CreateContext`.
    """
    _parent: PublishAttributes

    @property
    def publish_attributes(self) -> PublishAttributes:
        return self._parent


class PublishAttributes:
    """Wrapper for publish plugin attribute definitions.

    Cares about handling attribute definitions of multiple publish plugins.
    Keep information about attribute definitions and their values.

    Args:
        parent (CreatedInstance | CreateContext): Parent for which will be
            data stored and from which are data loaded.
        origin_data (dict[str, dict[str, Any]]): Loaded data by plugin
            class name.

    """
    def __init__(
        self,
        parent: CreatedInstance | CreateContext,
        origin_data: dict[str, dict[str, Any]],
    ) -> None:
        self._parent = parent
        self._origin_data = copy.deepcopy(origin_data)

        self._data: dict[str, PublishAttributeValues | dict[str, Any]] = (
            copy.deepcopy(origin_data)
        )

    def __getitem__(
        self, key: str
    ) -> PublishAttributeValues | dict[str, Any]:
        return self._data[key]

    def __setitem__(self, key: str, value: dict[str, Any]) -> None:
        """Set value for plugin.

        Args:
            key (str): Plugin name.
            value (dict[str, Any]): Value to set.

        """
        current_value = self._data.get(key)
        if isinstance(current_value, PublishAttributeValues):
            current_value.set_value(value)
        else:
            self._data[key] = value

    def __delitem__(self, key: str) -> None:
        self.pop(key)

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def keys(self) -> KeysView[str]:
        return self._data.keys()

    def values(
        self,
    ) -> ValuesView[PublishAttributeValues | dict[str, Any]]:
        return self._data.values()

    def items(
        self,
    ) -> ItemsView[str, PublishAttributeValues | dict[str, Any]]:
        return self._data.items()

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def update(self, value: dict[str, dict[str, Any]]) -> None:
        """Set values for multiple plugins.

        Args:
            value (dict[str, dict[str, Any]]): Values by plugin name.

        """
        for key, plugin_value in value.items():
            self[key] = plugin_value

    def pop(self, key: str, default: Any = None) -> Any:
        """Remove or reset value for plugin.

        Plugin values are reset to defaults if plugin is available but
        data of plugin which was not found are removed.

        Args:
            key (str): Plugin name.
            default (Any): Default value if plugin was not found.

        Returns:
            Any: Values of the plugin before removal or reset, or 'default'
                if plugin was not found.

        """

        if key not in self._data:
            return default

        value = self._data[key]
        if not isinstance(value, AttributeValues):
            self.attribute_value_changed(key, None)
            return self._data.pop(key)

        value_item = self._data[key]
        # Prepare value to return
        output = value_item.data_to_store()
        # Reset values
        value_item.reset_values()
        self.attribute_value_changed(
            key, value_item.data_to_store()
        )
        return output

    def mark_as_stored(self) -> None:
        self._origin_data = copy.deepcopy(self.data_to_store())

    def data_to_store(self) -> dict[str, dict[str, Any]]:
        """Convert attribute values to "data to store"."""
        output = {}
        for key, attr_value in self._data.items():
            if isinstance(attr_value, AttributeValues):
                output[key] = attr_value.data_to_store()
            else:
                output[key] = attr_value
        return output

    @property
    def origin_data(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._origin_data)

    def attribute_value_changed(
        self, key: str, changes: dict[str, Any] | None
    ) -> None:
        self._parent.publish_attribute_value_changed(key, changes)

    def set_publish_plugin_attr_defs(
        self,
        plugin_name: str,
        attr_defs: list[AbstractAttrDef],
        value: dict[str, Any] | None = None
    ) -> None:
        """Set attribute definitions for plugin.

        Args:
            plugin_name (str): Name of plugin.
            attr_defs (list[AbstractAttrDef]): Attribute definitions.
            value (dict[str, Any] | None): Attribute values.

        """
        # TODO what if 'attr_defs' is 'None'?
        origin_value = None
        if value is None:
            current_value = self._data.get(plugin_name)
            # Keep current values and origin data when attribute
            #   definitions are set again
            if isinstance(current_value, AttributeValues):
                origin_value = current_value.origin_data
                current_value = current_value.data_to_store()
            value = current_value

        if value is None:
            value = {}

        if origin_value is None:
            origin_value = value

        self._data[plugin_name] = PublishAttributeValues(
            self, plugin_name, attr_defs, value, origin_value
        )

    def serialize_attributes(self) -> dict[str, dict[str, Any]]:
        attr_defs = {}
        plugin_values = {}
        for plugin_name, attrs_value in self._data.items():
            if isinstance(attrs_value, AttributeValues):
                attr_defs[plugin_name] = (
                    attrs_value.get_serialized_attr_defs()
                )
            else:
                plugin_values[plugin_name] = copy.deepcopy(attrs_value)

        return {
            "attr_defs": attr_defs,
            "plugin_values": plugin_values,
        }

    def deserialize_attributes(
        self, data: dict[str, dict[str, Any]]
    ) -> None:
        origin_data = self._origin_data
        current_data = self._data
        self._data = {}

        added_keys = set()
        for plugin_name, attr_defs_data in data["attr_defs"].items():
            attr_defs = deserialize_attr_defs(attr_defs_data)
            value = current_data.get(plugin_name) or {}
            if isinstance(value, AttributeValues):
                value = value.data_to_store()
            orig_value = copy.deepcopy(origin_data.get(plugin_name) or {})
            self._data[plugin_name] = PublishAttributeValues(
                self, plugin_name, attr_defs, value, orig_value
            )
            added_keys.add(plugin_name)

        for plugin_name, values in data["plugin_values"].items():
            self._data[plugin_name] = copy.deepcopy(values)
            added_keys.add(plugin_name)

        for key, value in current_data.items():
            if key not in added_keys:
                self._data[key] = value


class InstanceContextInfo:
    def __init__(
        self,
        folder_path: str | None,
        task_name: str | None,
        folder_is_valid: bool,
        task_is_valid: bool,
    ) -> None:
        self.folder_path: str | None = folder_path
        self.task_name: str | None = task_name
        self.folder_is_valid: bool = folder_is_valid
        self.task_is_valid: bool = task_is_valid

    @property
    def is_valid(self) -> bool:
        return self.folder_is_valid and self.task_is_valid

    def to_data(self) -> dict[str, Any]:
        return dict(
            folder_path=self.folder_path,
            task_name=self.task_name,
            folder_is_valid=self.folder_is_valid,
            task_is_valid=self.task_is_valid,
        )

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> InstanceContextInfo:
        return cls(**data)


class CreatedInstance:
    """Instance entity with data that will be stored to workfile.

    I think `data` must be required argument containing all minimum information
    about instance like "folderPath" and "task" and all data used for filling
    product name as creators may have custom data for product name filling.

    Notes:
        Object have 2 possible initialization. One using 'creator' object which
            is recommended for api usage. Second by passing information about
            creator.

    Args:
        product_type (str): Product type that will be created.
        product_name (str): Name of product that will be created.
        data (dict[str, Any]): Data used for filling product name or override
            data from already existing instance.
        creator (BaseCreator): Creator responsible for instance.
        transient_data (dict[str, Any] | None): Data stored for lifetime
            of instance object.
        product_base_type (str | None): Product base type that will be
            created. If not provided then product base type is taken from
            creator plugin. If creator does not have product base type then
            deprecation warning is raised.
    """

    # Keys that can't be changed or removed from data after loading using
    #   creator.
    # - 'creator_attributes' and 'publish_attributes' can change values of
    #   their individual children but not on their own
    __immutable_keys = (
        "id",
        "instance_id",
        "productType",
        "productBaseType",
        "creator_identifier",
        "creator_attributes",
        "publish_attributes"
    )
    # Keys that can be changed, but should not be removed from instance
    __required_keys = {
        "folderPath": None,
        "task": None,
        "productName": None,
        "active": True,
    }

    def __init__(
        self,
        product_type: str,
        product_name: str,
        data: dict[str, Any],
        creator: BaseCreator,
        transient_data: dict[str, Any] | None = None,
        product_base_type: str | None = None
    ) -> None:
        """Initialize CreatedInstance."""
        # fallback to product type for backward compatibility
        if not product_base_type:
            product_base_type = creator.product_base_type or product_type

        self._creator = creator
        creator_identifier = creator.identifier
        group_label = creator.get_group_label()
        creator_label = creator.label

        self._creator_label = creator_label
        self._group_label = group_label or creator_identifier

        # Instance members may have actions on them
        # TODO implement members logic
        self._members: list[InstanceMember] = []

        # Data that can be used for lifetime of object
        if transient_data is None:
            transient_data = {}
        self._transient_data = transient_data
        self._is_mandatory: bool = False
        self._parent_instance_id: str | None = None
        self._parent_flags: int = 0

        # Create a copy of passed data to avoid changing them on the fly
        data = copy.deepcopy(data or {})

        # Pop dictionary values that will be converted to objects to be able
        #   catch changes
        orig_families = data.pop("families", None)
        orig_creator_attributes = data.pop("creator_attributes", None) or {}
        orig_publish_attributes = data.pop("publish_attributes", None) or {}

        # Store original value of passed data
        self._orig_data = copy.deepcopy(data)

        # Pop 'productType' and 'productName' to prevent unexpected changes
        data.pop("productType", None)
        data.pop("productName", None)
        # Backwards compatibility with OpenPype instances
        data.pop("family", None)
        data.pop("subset", None)

        asset_name = data.pop("asset", None)
        if "folderPath" not in data:
            data["folderPath"] = asset_name

        # QUESTION Does it make sense to have data stored as ordered dict?
        self._data: dict[str, Any] = collections.OrderedDict()
        # QUESTION Do we need this "id" information on instance?
        item_id = data.get("id")
        # TODO use only 'AYON_INSTANCE_ID' when all hosts support it
        if item_id not in {AYON_INSTANCE_ID, AVALON_INSTANCE_ID}:
            item_id = AYON_INSTANCE_ID
        self._data["id"] = item_id
        self._data["productType"] = product_type
        self._data["productName"] = product_name

        self._data["productBaseType"] = product_base_type

        self._data["active"] = data.get("active", True)
        self._data["creator_identifier"] = creator_identifier

        # Pop from source data all keys that are defined in `_data` before
        #   this moment and through their values away
        # - they should be the same and if are not then should not change
        #   already set values
        for key in self._data.keys():
            if key in data:
                data.pop(key)

        self._data["variant"] = self._data.get("variant") or ""

        self._data["families"] = InstanceFamilies(self, orig_families)

        # Stored creator specific attribute values
        # {key: value}
        creator_values = copy.deepcopy(orig_creator_attributes)

        self._data["creator_attributes"] = creator_values

        # Stored publish specific attribute values
        # {<plugin name>: {key: value}}
        self._data["publish_attributes"] = PublishAttributes(
            self, orig_publish_attributes
        )

        if data:
            self._data.update(data)

        for key, default in self.__required_keys.items():
            self._data.setdefault(key, default)

        if not self._data.get("instance_id"):
            self._data["instance_id"] = str(uuid4())

        creator_attr_defs = creator.get_attr_defs_for_instance(self)
        self.set_create_attr_defs(
            creator_attr_defs, creator_values
        )

    def __str__(self) -> str:
        return (
            "<CreatedInstance {product[name]}"
            " ({product[type]}[{creator_identifier}])> {data}"
        ).format(
            creator_identifier=self.creator_identifier,
            product={"name": self.product_name, "type": self.product_type},
            data=str(self._data)
        )

    # --- Dictionary like methods ---
    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def __setitem__(self, key: str, value: Any) -> None:
        # Validate immutable keys
        if key in self.__immutable_keys:
            if value == self._data.get(key):
                return
            # Raise exception if key is immutable and value has changed
            raise ImmutableKeyError(key)

        if key == "families":
            self.families.set(value)
            return

        if key in self._data and self._data[key] == value:
            return

        if self.is_mandatory and key == "active" and value is not True:
            raise ImmutableKeyError(
                key,
                "Instance is mandatory and can't be disabled."
            )

        self._data[key] = value
        self._create_context.instance_values_changed(
            self.id, {key: value}
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def pop(self, key: str, *args: Any, **kwargs: Any) -> Any:
        # Raise exception if is trying to pop key which is immutable
        if key in self.__immutable_keys:
            raise ImmutableKeyError(key)

        has_key = key in self._data
        output = self._data.pop(key, *args, **kwargs)
        if has_key:
            if key in self.__required_keys:
                self._data[key] = self.__required_keys[key]
            self._create_context.instance_values_changed(
                self.id, {key: None}
            )
        return output

    def keys(self) -> KeysView[str]:
        return self._data.keys()

    def values(self) -> ValuesView[Any]:
        return self._data.values()

    def items(self) -> ItemsView[str, Any]:
        return self._data.items()
    # ------

    @property
    def product_base_type(self) -> str:
        return self._data["productBaseType"]

    @property
    def product_type(self) -> str:
        return self._data["productType"]

    @property
    def product_name(self) -> str:
        return self._data["productName"]

    @property
    def label(self) -> str:
        label = self._data.get("label")
        if not label:
            label = self.product_name
        return label

    @property
    def group_label(self) -> str:
        label = self._data.get("group")
        if label:
            return label
        return self._group_label

    @property
    def origin_data(self) -> dict[str, Any]:
        output = copy.deepcopy(self._orig_data)
        output["creator_attributes"] = self.creator_attributes.origin_data
        output["publish_attributes"] = self.publish_attributes.origin_data
        output["families"] = self.families.origin_data
        return output

    @property
    def creator_identifier(self) -> str:
        return self._data["creator_identifier"]

    @property
    def creator_label(self) -> str:
        return self._creator.label or self.creator_identifier

    @property
    def id(self) -> str:
        """Instance identifier.

        Returns:
            str: UUID of instance.
        """

        return self._data["instance_id"]

    @property
    def data(self) -> CreatedInstance:
        """Legacy access to data.

        Access to data is needed to modify values.

        Returns:
            CreatedInstance: Object can be used as dictionary but with
                validations of immutable keys.
        """

        return self

    @property
    def transient_data(self) -> dict[str, Any]:
        """Data stored for lifetime of instance object.

        These data are not stored to scene and will be lost on object
        deletion.

        Can be used to store objects. In some host implementations is not
        possible to reference to object in scene with some unique identifier
        (e.g. node in Fusion.). In that case it is handy to store the object
        here. Should be used that way only if instance data are stored on the
        node itself.

        Returns:
            dict[str, Any]: Dictionary object where you can store data related
                to instance for lifetime of instance object.
        """

        return self._transient_data

    @property
    def is_mandatory(self) -> bool:
        """Check if instance is mandatory.

        Returns:
            bool: True if instance is mandatory, False otherwise.

        """
        return self._is_mandatory

    def set_mandatory(self, value: bool) -> None:
        """Set instance as mandatory or not.

        Mandatory instance can't be disabled in UI.

        Args:
            value (bool): True if instance should be mandatory, False
                otherwise.

        """
        if value is self._is_mandatory:
            return
        self._is_mandatory = value
        if value is True:
            self["active"] = True
        self._create_context.instance_requirement_changed(self.id)

    @property
    def parent_instance_id(self) -> str | None:
        return self._parent_instance_id

    @property
    def parent_flags(self) -> int:
        return self._parent_flags

    def set_parent(
        self, instance_id: str | None, flags: int
    ) -> None:
        """Set parent instance id and parenting flags.

        Args:
            instance_id (str | None): Parent instance id.
            flags (int): Parenting flags.

        """
        changed = False
        if instance_id != self._parent_instance_id:
            changed = True
            self._parent_instance_id = instance_id

        if flags is None:
            flags = 0

        if self._parent_flags != flags:
            self._parent_flags = flags
            changed = True

        if changed:
            self._create_context.instance_parent_changed(self.id)

    def changes(self) -> TrackChangesItem:
        """Calculate and return changes."""

        return TrackChangesItem(self.origin_data, self.data_to_store())

    def mark_as_stored(self) -> None:
        """Should be called when instance data are stored.

        Origin data are replaced by current data so changes are cleared.
        """

        orig_keys = set(self._orig_data.keys())
        for key, value in self._data.items():
            orig_keys.discard(key)
            if key in (
                "creator_attributes",
                "publish_attributes",
                "families",
            ):
                continue
            self._orig_data[key] = copy.deepcopy(value)

        for key in orig_keys:
            self._orig_data.pop(key)

        self.families.mark_as_stored()
        self.creator_attributes.mark_as_stored()
        self.publish_attributes.mark_as_stored()

    @property
    def families(self) -> InstanceFamilies:
        return self._data["families"]

    @property
    def creator_attributes(self) -> CreatorAttributeValues:
        return self._data["creator_attributes"]

    @property
    def creator_attribute_defs(self) -> list[AbstractAttrDef]:
        """Attribute definitions defined by creator plugin.

        Returns:
              list[AbstractAttrDef]: Attribute definitions.

        """
        return self.creator_attributes.attr_defs

    @property
    def publish_attributes(self) -> PublishAttributes:
        return self._data["publish_attributes"]

    @property
    def has_promised_context(self) -> bool:
        """Get context data that are promised to be set by creator.

        Returns:
            bool: Has context that won't bo validated. Artist can't change
                value when set to True.

        """
        return self._transient_data.get("has_promised_context", False)

    def data_to_store(self) -> dict[str, Any]:
        """Collect data that contain json parsable types.

        It is possible to recreate the instance using these data.

        Todos:
            We probably don't need OrderedDict. When data are loaded they
                are not ordered anymore.

        Returns:
            dict[str, Any]: Ordered dictionary with instance data.
        """

        output = collections.OrderedDict()
        for key, value in self._data.items():
            if key in (
                "creator_attributes",
                "publish_attributes",
                "families",
            ):
                continue
            output[key] = value

        if isinstance(self.creator_attributes, AttributeValues):
            creator_attributes = self.creator_attributes.data_to_store()
        else:
            creator_attributes = copy.deepcopy(self.creator_attributes)
        output["families"] = self.families.data_to_store()
        output["creator_attributes"] = creator_attributes
        output["publish_attributes"] = self.publish_attributes.data_to_store()

        return output

    def set_create_attr_defs(
        self,
        attr_defs: list[AbstractAttrDef],
        value: dict[str, Any] | None = None,
    ) -> None:
        """Create plugin updates create attribute definitions.

        Method called by create plugin when attribute definitions should
            be changed.

        Args:
            attr_defs (list[AbstractAttrDef]): Attribute definitions.
            value (dict[str, Any] | None): Values of attribute definitions.
                Current values are used if not passed in.

        """
        if value is None:
            value = self._data["creator_attributes"]

        if isinstance(value, AttributeValues):
            value = value.data_to_store()

        if isinstance(self._data["creator_attributes"], AttributeValues):
            origin_data = self._data["creator_attributes"].origin_data
        else:
            origin_data = copy.deepcopy(self._data["creator_attributes"])
        self._data["creator_attributes"] = CreatorAttributeValues(
            self,
            "creator_attributes",
            attr_defs,
            value,
            origin_data
        )
        self._create_context.instance_create_attr_defs_changed(self.id)

    @classmethod
    def from_existing(
        cls,
        instance_data: dict[str, Any],
        creator: BaseCreator,
        transient_data: dict[str, Any] | None = None,
    ) -> CreatedInstance:
        """Convert instance data from workfile to CreatedInstance.

        Args:
            instance_data (dict[str, Any]): Data in a structure ready for
                'CreatedInstance' object.
            creator (BaseCreator): Creator plugin which is creating the
                instance of for which the instance belongs.
            transient_data (dict[str, Any] | None): Instance transient
                data.

        Returns:
            CreatedInstance: Instance object.

        """
        instance_data = copy.deepcopy(instance_data)

        product_type = instance_data.get("productType")
        product_base_type = (
            instance_data.get("productBaseType")
            or product_type
            or instance_data.get("family")
            or creator.product_base_type
        )
        if product_type is None:
            product_type = product_base_type

        product_name = instance_data.get("productName")
        if product_name is None:
            product_name = instance_data.get("subset")

        return cls(
            product_base_type=product_base_type,
            product_type=product_type,
            product_name=product_name,
            data=instance_data,
            creator=creator,
            transient_data=transient_data,
        )

    def families_changed(self, families: set[str]) -> None:
        """A value changed.

        Args:
            families (set[str]): New families.

        """
        self._create_context.instance_values_changed(
            self.id, {"families": families}
        )

    def attribute_value_changed(
        self, key: str, changes: dict[str, Any]
    ) -> None:
        """A value changed.

        Args:
            key (str): Key of attribute values.
            changes (dict[str, Any]): Changes in values.

        """
        self._create_context.instance_values_changed(self.id, {key: changes})

    def set_publish_plugin_attr_defs(
        self, plugin_name: str, attr_defs: list[AbstractAttrDef]
    ) -> None:
        """Set attribute definitions for publish plugin.

        Args:
            plugin_name (str): Name of publish plugin.
            attr_defs (list[AbstractAttrDef]): Attribute definitions.

        """
        self.publish_attributes.set_publish_plugin_attr_defs(
            plugin_name, attr_defs
        )
        self._create_context.instance_publish_attr_defs_changed(
            self.id, plugin_name
        )

    def publish_attribute_value_changed(
        self, plugin_name: str, value: dict[str, Any] | None
    ) -> None:
        """Method called from PublishAttributes.

        Args:
            plugin_name (str): Plugin name.
            value (dict[str, Any] | None): Changes in values for the plugin.

        """
        self._create_context.instance_values_changed(
            self.id,
            {
                "publish_attributes": {
                    plugin_name: value,
                },
            },
        )

    def add_members(self, members: Iterable[InstanceMember]) -> None:
        """Currently unused method."""

        for member in members:
            if member not in self._members:
                self._members.append(member)

    @property
    def _create_context(self) -> CreateContext:
        """Get create context.

        Returns:
            CreateContext: Context object which wraps object.

        """
        return self._creator.create_context
