from __future__ import annotations

import copy
import os
import platform
from collections import defaultdict
from operator import attrgetter
from typing import (
    Any,
    Dict,
    List,
    Literal,
    Optional,
    Union,
    TYPE_CHECKING,
)

import pyblish.api
try:
    from pxr import Sdf
except ImportError:
    Sdf = None

from ayon_core.lib import (
    TextDef,
    BoolDef,
    NumberDef,
    UISeparatorDef,
    UILabelDef,
    EnumDef,
    filter_profiles,
)
try:
    from ayon_core.pipeline.usdlib import (
        get_or_define_prim_spec,
        add_ordered_reference,
        variant_nested_prim_path,
        setup_asset_layer,
        add_ordered_sublayer,
        set_layer_defaults,
        get_sdf_format_args,
        get_standard_default_prim_name,
        BaseContribution,
        ReferenceContribution,
        VariantContribution,
        SublayerContribution
    )
except ImportError:
    pass
from ayon_core.pipeline.entity_uri import (
    construct_ayon_entity_uri,
    parse_ayon_entity_uri
)
from ayon_core.pipeline.load.utils import get_representation_path_by_names
from ayon_core.pipeline.publish.lib import get_instance_expected_output_path
from ayon_core.pipeline import publish, PublishError

if TYPE_CHECKING:
    import logging


# This global toggle is here mostly for debugging purposes and should usually
# be True so that new publishes merge and extend on previous contributions.
# With this enabled a new variant model layer publish would e.g. merge with
# the model layer's other variants nicely, so you can build up an asset by
# individual publishes instead of requiring to republish each contribution
# all the time at the same time
BUILD_INTO_LAST_VERSIONS = True

USDContributionURI = Literal[
    "filepath",
    "ayon_entity_uri",
    "ayon_entity_uri_latest",
    "ayon_entity_uri_latest_approved",
]


CONTRIBUTION_VARIANT_DEFAULT_POLICY = {
    "if_not_set": "Set as default if no current default",
    "always": "Set as default",
    "never": "Do not set"
}


def get_representation_path_in_publish_context(
    context: pyblish.api.Context,
    project_name,
    folder_path,
    product_name,
    version_name,
    representation_name,
):
    """Return resolved path for product if present in publishing context.

    Allow resolving 'latest' paths from a publishing context's instances
    as if they will exist after publishing without them being integrated yet.

    Use first instance that has same folder path and product name,
    and contains representation with passed name.

    Args:
        context (pyblish.api.Context): Publishing context.
        project_name (str): Project name.
        folder_path (str): Folder path.
        product_name (str): Product name.
        version_name (str): Version name.
        representation_name (str): Representation name.

    Returns:
        Union[str, None]: Returns the path if it could be resolved

    """
    # The AYON publishing logic is set up in such a way that you can not
    # publish to another project. As such, we know if the project name we're
    # looking for doesn't match the publishing context it'll not be in there.
    if context.data["projectName"] != project_name:
        return None

    if version_name == "hero":
        raise NotImplementedError(
            "Hero version resolving not implemented from context"
        )

    # Search first in publish context to allow resolving latest versions
    # from e.g. the current publish session if the context is provided
    specific_version = isinstance(version_name, int)
    for instance in context:
        if instance.data.get("folderPath") != folder_path:
            continue

        if instance.data.get("productName") != product_name:
            continue

        # Only consider if the instance has a representation by
        # that name
        representations = instance.data.get("representations", [])
        if not any(representation.get("name") == representation_name
                   for representation in representations):
            continue

        return get_instance_expected_output_path(
            instance,
            representation_name=representation_name,
            ext=None,
            version=version_name if specific_version else None
        )
    return None


def get_instance_uri_path(
    instance: pyblish.api.Instance,
    uri_mode: USDContributionURI = "filepath"
) -> str:
    """Return path for instance's usd representation"""
    context = instance.context
    project_name: str = context.data["projectName"]
    folder_path: str = instance.data["folderPath"]
    product_name: str = instance.data["productName"]
    version: int = instance.data["version"]
    representation_name: str = "usd"

    # Handle AYON entity URI modes
    if uri_mode in {
        "ayon_entity_uri",
        "ayon_entity_uri_latest",
        "ayon_entity_uri_latest_approved",
    }:
        uri_version: int | str = version
        if uri_mode == "ayon_entity_uri_latest":
            uri_version = "latest"
        elif uri_mode == "ayon_entity_uri_latest_approved":
            uri_version = "latestDone"
        return construct_ayon_entity_uri(
            project_name=project_name,
            folder_path=folder_path,
            product=product_name,
            version=uri_version,
            representation_name=representation_name
        )

    # Resolve the layer's published path.
    names = {
        "project_name": project_name,
        "folder_path": folder_path,
        "product_name": product_name,
        "version_name": version,
        "representation_name": representation_name,
    }

    # We want to resolve the paths live from the publishing context.
    path = get_representation_path_in_publish_context(context, **names)
    if path:
        return path

    # If for whatever reason we were unable to retrieve from the context
    # then get the path from an existing database entry.
    path = get_representation_path_by_names(
        anatomy=context.data["anatomy"],
        **names
    )
    if not path:
        raise RuntimeError(f"Unable to resolve publish path for: {names}")

    # Ensure `None` for now is also a string.
    path = str(path)
    if platform.system().lower() == "windows":
        path = path.replace("\\", "/")

    return path


def _layer_contents(layer: Sdf.Layer | None) -> str | None:
    """Return a stable serialized representation of an SDF layer."""
    if layer is None:
        return None
    layer: Sdf.Layer
    return layer.ExportToString()


def get_last_publish(
    instance: pyblish.api.Instance,
    representation: str = "usd"
) -> Optional[str]:
    """Wrapper to quickly get last representation publish path"""
    return get_representation_path_by_names(
        project_name=instance.context.data["projectName"],
        folder_path=instance.data["folderPath"],
        product_name=instance.data["productName"],
        version_name="latest",
        representation_name=representation
    )


def add_representation(
    instance: pyblish.api.Instance,
    name: str,
    files: Union[str, list[str]],
    staging_dir: str,
    ext: Optional[str] = None,
    output_name: Optional[str] = None,
) -> dict[str, Any]:
    """Add a representation to publish and integrate.

    A representation must exist of either a single file or a
    single file sequence. It can *not* contain multiple files.

    For the integration to succeed the instance must provide the context
    for asset, frame range, etc. even though the representation can
    override some parts of it.

    Arguments:
        instance (pyblish.api.Instance): Publish instance
        name (str): The representation name
        files (str | List[str]): List of files or single file of the
            representation. This should be the filename only.
        staging_dir (str): The directory containing the files.
        ext (Optional[str]): Explicit extension for the output
        output_name (Optional[str]): Output name suffix for the
            destination file to ensure the file is unique if
            multiple representations share the same extension.

    Returns:
        dict: Representation data for integration.

    """
    if ext is None:
        # TODO: Use filename
        ext = name

    representation = {
        "name": name,
        "ext": ext,
        "stagingDir": staging_dir,
        "files": files
    }
    if output_name:
        representation["outputName"] = output_name

    instance.data.setdefault("representations", []).append(representation)
    return representation


class CollectUSDLayerContributions(pyblish.api.InstancePlugin,
                                   publish.AYONPyblishPluginMixin):
    """Collect the USD Layer Contributions and create dependent instances.

    Our contributions go to the layer

        Instance representation -> Department Layer -> Asset

    So that for example:
        modelMain --> variant 'main' in model.usd -> asset.usd
        modelDamaged --> variant 'damaged' in model.usd -> asset.usd

    """

    order = pyblish.api.CollectorOrder + 0.35
    label = "Collect USD Layer Contributions (Asset/Shot)"
    section_label = "USD"
    families = ["usd"]
    enabled = True
    settings_category = "core"

    # A contribution defines a contribution into a (department) layer which
    # will get layered into the target product, usually the asset or shot.
    # We need to at least know what it targets (e.g. where does it go into) and
    # in what order (which contribution is stronger?)
    # Preferably the bootstrapped data (e.g. the Shot) preserves metadata about
    # the contributions so that we can design a system where custom
    # contributions outside the predefined orders are possible to be
    # managed. So that if a particular asset requires an extra contribution
    # level, you can add it directly from the publisher at that particular
    # order. Future publishes will then see the existing contribution and will
    # persist adding it to future bootstraps at that order
    contribution_layers: Dict[str, Dict[str, int]] = {
        # asset layers
        "asset": {
            "model": 100,
            "assembly": 150,
            "groom": 175,
            "look": 200,
            "rig": 300,
        },
        # shot layers
        "shot": {
            "layout": 200,
            "animation": 300,
            "simulation": 400,
            "fx": 500,
            "lighting": 600,
        }
    }
    # Default profiles to set certain instance attribute defaults based on
    # profiles in settings
    profiles: List[Dict[str, Any]] = []

    @classmethod
    def apply_settings(cls, project_settings):
        # Override contribution_layers logic to turn data into Dict[str, int]
        plugin_settings = project_settings["core"]["publish"].get(
            "CollectUSDLayerContributions", {}
        )

        cls.enabled = plugin_settings.get("enabled", cls.enabled)

        # Define contribution layers via settings by their scope
        contribution_layers = defaultdict(dict)
        for entry in plugin_settings.get("contribution_layers", []):
            for scope in entry.get("scope", []):
                contribution_layers[scope][entry["name"]] = int(entry["order"])
        if contribution_layers:
            cls.contribution_layers = dict(contribution_layers)
        else:
            cls.log.warning(
                "No scoped contribution layers found in settings, falling back"
                " to CollectUSDLayerContributions plug-in defaults..."
            )

        cls.profiles = plugin_settings.get("profiles", [])

    def process(self, instance):

        attr_values = self.get_attr_values_from_data(instance.data)
        if not attr_values.get("contribution_enabled"):
            return

        instance.data["productGroup"] = (
            instance.data.get("productGroup") or "USD Layer"
        )

        # Allow formatting in variant set name and variant name
        data = instance.data.copy()
        data["layer"] = attr_values["contribution_layer"]
        for key in [
            "contribution_variant_set_name",
            "contribution_variant"
        ]:
            attr_values[key] = attr_values[key].format_map(data)

        # Define contribution
        # The contribution into the department layer is identified by the
        # product name so that republishing a product replaces its previous
        # contribution, while multiple products can still contribute to the
        # same department layer.
        department_layer: str = attr_values["contribution_layer"]
        contribution_id: str = instance.data["productName"]
        in_layer_order: int = attr_values.get("contribution_in_layer_order", 0)
        if attr_values["contribution_apply_as_variant"]:
            # Set target prim for variant contributions
            default_prim: str = get_standard_default_prim_name(
                folder_path=instance.data["folderPath"]
            )
            target_prim_path = f"/{default_prim}"
            variant_default_policy = attr_values[
                "contribution_variant_default_policy"]

            contribution = VariantContribution(
                source=instance,
                layer_id=contribution_id,
                target_prim_path=target_prim_path,
                variant_set_name=attr_values["contribution_variant_set_name"],
                variant_name=attr_values["contribution_variant"],
                variant_default_policy=variant_default_policy,
                order=in_layer_order
            )
        else:
            contribution = SublayerContribution(
                source=instance,
                layer_id=contribution_id,
                order=in_layer_order
            )

        asset_product = attr_values["contribution_target_product"]
        layer_product = f"{asset_product}_{department_layer}"

        scope: str = attr_values["contribution_target_product_init"]
        layer_order: int = (
            self.contribution_layers[scope][department_layer]
        )
        # Department layer contribution instance
        layer_instance = self.get_or_create_instance(
            product_name=layer_product,
            variant=department_layer,
            source_instance=instance,
            families=["usd", "usdLayer"],
        )
        layer_instance.data.setdefault("usd_contributions", []).append(
            contribution
        )
        layer_instance.data["usd_layer_id"] = department_layer
        layer_instance.data["usd_layer_order"] = layer_order

        layer_instance.data["productGroup"] = (
            instance.data.get("productGroup") or "USD Layer"
        )

        # Asset/Shot contribution instance
        target_instance = self.get_or_create_instance(
            product_name=asset_product,
            variant=asset_product,
            source_instance=layer_instance,
            families=["usd", "usdAsset"],
        )
        target_contributions = target_instance.data.setdefault(
            "usd_contributions", []
        )
        if not any(
            existing_contribution.layer_id == department_layer
            for existing_contribution in target_contributions
        ):
            target_contributions.append(
                SublayerContribution(
                    source=layer_instance,
                    layer_id=department_layer,
                    order=layer_order,
                )
            )
        target_instance.data["contribution_target_product_init"] = attr_values[
            "contribution_target_product_init"
        ]

        self.log.info(
            f"Contributing {instance.data['productName']} to "
            f"{layer_product} -> {asset_product}"
        )

    def find_instance(
        self,
        context: pyblish.api.Context,
        data: dict,
        ignore_instance: pyblish.api.Instance
    ) -> Optional[pyblish.api.Instance]:
        """Return instance in context that has matching `instance.data`.

        If no matching instance is found, then `None` is returned.
        """
        for instance in context:
            if instance is ignore_instance:
                continue
            if all(
                instance.data.get(key) == value
                for key, value in data.items()
            ):
                return instance
        return None

    def get_or_create_instance(self,
                               product_name,
                               variant,
                               source_instance,
                               families):
        """Get or create the instance matching the product/variant.

        The source instance will be used to do additional matching, like
        ensuring it's a product for the same asset and task. If the instance
        already exists in the `context` then the existing one is returned.

        For each source instance this is called the sources will be appended
        to a `instance.data["source_instances"]` list on the returned instance.

        Arguments:
            product_name (str): product name
            variant (str): Variant name
            source_instance (pyblish.api.Instance): Source instance to
                be related to for asset, task.
            families (list): The families required to be set on the instance.

        Returns:
            pyblish.api.Instance: The resulting instance.

        """
        # Potentially the instance already exists due to multiple instances
        # contributing to the same layer or asset - so we first check for
        # existence
        context = source_instance.context
        task_name = source_instance.data.get("task")

        # Required matching vars
        data = {
            "folderPath": source_instance.data["folderPath"],
            "productName": product_name,
            "variant": variant,
            "families": families
        }
        existing_instance = self.find_instance(context, data,
                                               ignore_instance=source_instance)
        if existing_instance:
            existing_instance.append(source_instance.id)
            existing_instance.data["source_instances"].append(source_instance)

            # If the instance already exists, we want to ensure the task name
            # is set if any of the source instances specify it.
            existing_instance_task_name = existing_instance.data.get("task")
            if task_name and existing_instance_task_name != task_name:
                if existing_instance_task_name:
                    # Log the difference, but do not change task name
                    # on the existing instance
                    self.log.debug(
                        "Instance has different task name"
                        f" '{existing_instance_task_name}' than source"
                        f" instance '{task_name}' because it already"
                        " inherited the task name from another source"
                        " instance."
                    )
                else:
                    # Set the task name
                    existing_instance.data["task"] = task_name

            return existing_instance

        # Otherwise create the instance
        product_base_type = "usd"
        new_instance = context.create_instance(name=product_name)
        new_instance.data.update(data)

        new_instance.data["label"] = (
            "{0} ({1})".format(product_name, new_instance.data["folderPath"])
        )
        new_instance.data["family"] = product_base_type
        new_instance.data["productBaseType"] = product_base_type
        new_instance.data["productType"] = product_base_type
        new_instance.data["icon"] = "link"
        new_instance.data["comment"] = "Automated bootstrap USD file."
        new_instance.append(source_instance.id)
        new_instance.data["source_instances"] = [source_instance]
        if task_name:
            new_instance.data["task"] = task_name

        # The contribution target publishes should never match versioning of
        # the workfile but should just always increment from their last version
        # so that there will never be conflicts between contributions from
        # different departments and scenes.
        new_instance.data["followWorkfileVersion"] = False

        # Transfer any creator and publish attributes, to ensure any optional
        # validators that may also apply to these instances will have the
        # state inherited from its parent
        for key in ("creator_attributes", "publish_attributes"):
            if key in source_instance.data:
                new_instance.data[key] = copy.deepcopy(
                    source_instance.data[key]
                )

        return new_instance

    @classmethod
    def get_attr_defs_for_instance(cls, create_context, instance):
        # Filtering of instance, if needed, can be customized
        if not cls.instance_matches_plugin_families(instance):
            return []

        # Set default target layer based on product type
        current_context_task_type = create_context.get_current_task_type()
        product_base_type = instance.data.get("productBaseType")
        if not product_base_type:
            product_base_type = instance.data["productType"]
        filtering_criteria = {
            "product_base_types": product_base_type,
            "task_types": current_context_task_type,
            "task_names": create_context.get_current_task_name()
        }
        profile = filter_profiles(cls.profiles, filtering_criteria)

        if not profile:
            profile = {
                "contribution_enabled": True,
                "contribution_layer": None,
                "contribution_target_product": "usdAsset",
                "contribution_apply_as_variant": False,
                "contribution_variant_set_name": "{layer}",
                "contribution_variant": "{variant}",
                "contribution_variant_default_policy":
                    "if_not_set",
            }

        # Define defaults
        default_target_product: str = profile["contribution_target_product"]
        default_init_as: str = (
            "asset"
            if default_target_product == "usdAsset"
            else "shot"
        )
        init_as_visible = True

        # Attributes logic
        publish_attributes = instance["publish_attributes"].get(
            cls.__name__, {})

        # Convert legacy attribute value
        if "contribution_variant_is_default" in publish_attributes:
            contribution_variant_is_default = publish_attributes.pop(
                "contribution_variant_is_default"
            )

            publish_attributes["contribution_variant_default_policy"] = (
                "always"
                if contribution_variant_is_default
                else "if_not_set"
            )

        visible = publish_attributes.get("contribution_enabled", True)
        variant_visible = visible and publish_attributes.get(
            "contribution_apply_as_variant", True)
        init_as: str = publish_attributes.get(
            "contribution_target_product_init", default_init_as)

        contribution_layers = cls.contribution_layers.get(
            init_as, {}
        )

        return [
            UISeparatorDef("usd_container_settings1"),
            UILabelDef(label="<b>USD Contribution</b>"),
            BoolDef("contribution_enabled",
                    label="Enable",
                    tooltip=(
                        "When enabled this publish instance will be added "
                        "into a department layer into a target product, "
                        "usually an asset or shot.\n"
                        "When disabled this publish instance will not be "
                        "added into another USD file and remain as is.\n"
                        "In both cases the USD data itself is free to have "
                        "references and sublayers of its own."
                    ),
                    default=profile["contribution_enabled"]),
            TextDef("contribution_target_product",
                    label="Target product",
                    tooltip=(
                        "The target product the contribution should be added "
                        "to. Usually this is the asset or shot product.\nThe "
                        "department layer will be added to this product, and "
                        "the contribution itself will be added to the "
                        "department layer."
                    ),
                    default=default_target_product,
                    visible=visible),
            EnumDef("contribution_target_product_init",
                    label="Initialize as",
                    tooltip=(
                        "The target product's USD file will be initialized "
                        "based on this type if there's no existing USD of "
                        "that product yet.\nIf there's already an existing "
                        "product with the name of the 'target product' this "
                        "setting will do nothing."
                    ),
                    items=["asset", "shot"],
                    default=default_init_as,
                    visible=visible and init_as_visible),

            # Asset layer, e.g. model.usd, look.usd, rig.usd
            EnumDef("contribution_layer",
                    label="Add to department layer",
                    tooltip=(
                        "The layer the contribution should be made to in the "
                        "target product.\nThe layers have their own "
                        "predefined ordering.\nA higher order (further down "
                        "the list) will contribute as a stronger opinion."
                    ),
                    items=list(contribution_layers.keys()),
                    default=profile["contribution_layer"],
                    visible=visible),
            # TODO: We may want to make the visibility of this optional
            #  based on studio preference, to avoid complexity when not needed
            NumberDef("contribution_in_layer_order",
                    label="Strength order",
                    tooltip=(
                        "The contribution inside the department layer will be "
                        "made with this offset applied. A higher number means "
                        "a stronger opinion."
                    ),
                    default=0,
                    minimum=-99999,
                    maximum=99999,
                    visible=visible),
            BoolDef("contribution_apply_as_variant",
                    label="Add as variant",
                    tooltip=(
                        "When enabled the contribution to the department "
                        "layer will be added as a variant where the variant "
                        "on the default root prim will be added as a "
                        "reference.\nWhen disabled the contribution will be "
                        "appended as a sublayer to the department layer "
                        "instead."
                    ),
                    default=profile["contribution_apply_as_variant"],
                    visible=visible),
            TextDef("contribution_variant_set_name",
                    label="Variant Set Name",
                    default=profile["contribution_variant_set_name"],
                    visible=variant_visible),
            TextDef("contribution_variant",
                    label="Variant Name",
                    default=profile["contribution_variant"],
                    visible=variant_visible),
            EnumDef(
                "contribution_variant_default_policy",
                label="Set as default variant selection",
                tooltip=(
                    "Controls whether this contribution's variant name is "
                    "authored as the selected default for the variant set.\n"
                    f"'{CONTRIBUTION_VARIANT_DEFAULT_POLICY['never']}' leaves "
                    "the variant selection unchanged.\n"
                    f"'{CONTRIBUTION_VARIANT_DEFAULT_POLICY['if_not_set']}' "
                    "sets it only when "
                    "the variant set has no default selection yet.\n"
                    f"'{CONTRIBUTION_VARIANT_DEFAULT_POLICY['always']}' always"
                    " sets it as the default and may "
                    "override a selection authored by another contribution.\n"
                    f"When multiple contributions use "
                    f"'{CONTRIBUTION_VARIANT_DEFAULT_POLICY['always']}', "
                    "the final result depends on their contribution order."
                ),
                items=CONTRIBUTION_VARIANT_DEFAULT_POLICY,
                default=profile.get(
                    "contribution_variant_default_policy",
                    "if_not_set",
                ),
                visible=variant_visible,
            ),
            UISeparatorDef("usd_container_settings3"),
        ]

    @classmethod
    def register_create_context_callbacks(cls, create_context):
        create_context.add_value_changed_callback(cls.on_values_changed)

    @classmethod
    def on_values_changed(cls, event):
        """Update instance attribute definitions on attribute changes."""

        # Update attributes if any of the following plug-in attributes
        # change:
        keys = {
            "contribution_enabled",
            "contribution_apply_as_variant",
            "contribution_target_product_init",
        }

        for instance_change in event["changes"]:
            instance = instance_change["instance"]
            if not cls.instance_matches_plugin_families(instance):
                continue
            value_changes = instance_change["changes"]
            plugin_attribute_changes = (
                value_changes.get("publish_attributes", {})
                .get(cls.__name__, {}))

            if not any(key in plugin_attribute_changes for key in keys):
                continue

            # Update the attribute definitions
            new_attrs = cls.get_attr_defs_for_instance(
                event["create_context"], instance
            )
            instance.set_publish_plugin_attr_defs(cls.__name__, new_attrs)


class ValidateUSDDependencies(pyblish.api.InstancePlugin):
    families = ["usdLayer"]

    order = pyblish.api.ValidatorOrder

    def process(self, instance):
        if Sdf is None:
            raise PublishError("USD library 'Sdf' is not available.")


class USDContributionStackingMixin:
    # TODO: Move mix-in to pipeline or lib
    log: "logging.Logger"  # from pyblish plug-ins
    use_ayon_entity_uri: USDContributionURI = "filepath"

    def get_instance_contributions(
        self,
        instance: pyblish.api.Instance
    ) -> list[BaseContribution]:
        return list(instance.data.get("usd_contributions", []))

    def add_contributions_to_layer(
        self,
        contributions: list[BaseContribution],
        sdf_layer: Sdf.Layer
    ):
        """Add contributions in the right order to the layer."""
        if not contributions:
            return

        # Variants a previous contribution got removed from, by variant prim
        # path. The value is the variant name the contribution moved to if it
        # remained in the same variant set.
        emptied_variants: dict[Sdf.Path, Optional[str]] = {}
        for contribution in sorted(contributions, key=attrgetter("order")):
            emptied_variants.update(
                self._add_contribution_to_layer(contribution, sdf_layer)
            )

        # Clean up after all contributions are added, because a variant may
        # also be filled again by another contribution.
        for variant_prim_path, replacement in emptied_variants.items():
            self.remove_variant_if_empty(
                layer=sdf_layer,
                variant_prim_path=variant_prim_path,
                replacement_variant_name=replacement
            )

    def _add_contribution_to_layer(
        self,
        contribution: BaseContribution,
        sdf_layer: Sdf.Layer
    ) -> dict[Sdf.Path, Optional[str]]:
        """Add a single contribution to the layer.

        Returns:
            dict[Sdf.Path, Optional[str]]: The variant prim paths a previous
                reference of this contribution was removed from. The value is
                the variant name the contribution moved to if it remained in
                the same variant set of the same prim.

        """
        path = self._resolve_contribution_path(contribution)
        emptied_variants: dict[Sdf.Path, Optional[str]] = {}

        # Handle references, and references in variants
        if isinstance(contribution, ReferenceContribution):
            target_prim_path = contribution.target_prim_path
            if not target_prim_path:
                raise ValueError(
                    "Reference contribution requires 'target_prim_path'."
                )
            self.log.debug(f"Adding reference: {contribution}")

            # Make sure at least the prim exists outside the variant
            # selection, so it can house the variant selection and the
            # variants themselves
            prim_path = Sdf.Path(target_prim_path)
            prim_spec = get_or_define_prim_spec(
                sdf_layer, prim_path, "Xform"
            )

            # Go into a variant prim path for variant contributions
            if isinstance(contribution, VariantContribution):
                variant_set_name: str = contribution.variant_set_name
                variant_name: str = contribution.variant_name
                policy = contribution.variant_default_policy
                if (
                    policy == "always"
                    or (
                        policy == "if_not_set"
                        and variant_set_name not in prim_spec.variantSelections
                    )
                ):
                    prim_spec.variantSelections[variant_set_name] = variant_name  # noqa: E501

                # Set the prim path contribution to be inside the variant
                target_prim_path = variant_nested_prim_path(
                    prim_path=prim_path,
                    variant_selections=[
                        (contribution.variant_set_name,
                         contribution.variant_name)
                    ]
                )

            # Remove any existing matching entry of same contribution key.
            # This is done for the full layer so that no stale contribution
            # remains if the target prim path, variant set name or variant
            # name changed since the last publish, or if it previously was a
            # sublayer contribution.
            for variant_prim_path in (
                self.remove_previous_reference_contributions(
                    layer=sdf_layer,
                    contribution=contribution
                )
            ):
                # Keep track of the new variant name if the contribution only
                # moved to another variant in the same variant set
                replacement: Optional[str] = None
                if isinstance(contribution, VariantContribution):
                    variant_set_name, _ = (
                        variant_prim_path.GetVariantSelection()
                    )
                    if (
                        variant_prim_path.GetParentPath() == prim_path
                        and variant_set_name == contribution.variant_set_name
                    ):
                        replacement = contribution.variant_name
                emptied_variants[variant_prim_path] = replacement

            self.remove_previous_sublayer_contribution(
                layer=sdf_layer,
                contribution=contribution
            )

            # Add the contribution at the indicated order
            self.add_reference_contribution(
                sdf_layer, target_prim_path, path, contribution
            )

        # Handle sublayers
        elif isinstance(contribution, SublayerContribution):
            # Sublayer source file
            self.log.debug(f"Adding sublayer: {contribution}")

            # The contribution may have been a reference contribution before.
            # An existing sublayer of the same contribution key is replaced
            # when adding the sublayer.
            for variant_prim_path in (
                self.remove_previous_reference_contributions(
                    layer=sdf_layer,
                    contribution=contribution
                )
            ):
                emptied_variants[variant_prim_path] = None

            add_ordered_sublayer(
                layer=sdf_layer,
                contribution_path=path,
                layer_id=contribution.layer_id,
                order=contribution.order,
                add_sdf_arguments_metadata=True
            )
        else:
            raise TypeError(
                f"Unsupported contribution type: {type(contribution)}"
            )
        return emptied_variants

    def remove_variant_if_empty(
        self,
        layer: "Sdf.Layer",
        variant_prim_path: "Sdf.Path",
        replacement_variant_name: Optional[str] = None
    ) -> bool:
        """Remove the variant from the layer if it has no opinions left.

        A variant selection on the prim for the removed variant is set to the
        replacement variant if provided, otherwise the selection is removed.
        The variant set is removed if it has no variants left.

        Returns:
            bool: Whether the variant was removed.

        """
        variant_prim_spec = layer.GetPrimAtPath(variant_prim_path)
        if not variant_prim_spec:
            return False

        # A variant created by a contribution only has a specifier and type
        # name authored aside of its references. Anything else is considered
        # to be data we should preserve.
        if (
            variant_prim_spec.nameChildren
            or variant_prim_spec.properties
            or variant_prim_spec.variantSets
            or set(variant_prim_spec.ListInfoKeys()) - {
                "specifier", "typeName"
            }
        ):
            return False

        variant_set_name, variant_name = (
            variant_prim_path.GetVariantSelection()
        )
        prim_spec = layer.GetPrimAtPath(variant_prim_path.GetParentPath())
        variant_set_spec = prim_spec.variantSets[variant_set_name]
        self.log.debug("Removing empty variant: %s", variant_prim_path)
        variant_set_spec.RemoveVariant(variant_set_spec.variants[variant_name])

        # Do not leave a variant selection behind for a non-existing variant
        if prim_spec.variantSelections.get(variant_set_name) == variant_name:
            if replacement_variant_name in variant_set_spec.variants:
                prim_spec.variantSelections[variant_set_name] = (
                    replacement_variant_name
                )
            else:
                del prim_spec.variantSelections[variant_set_name]

        # Remove the variant set if this was its last variant
        if not variant_set_spec.variants:
            self.log.debug(
                "Removing empty variant set '%s' on: %s",
                variant_set_name, prim_spec.path
            )
            del prim_spec.variantSets[variant_set_name]
            prim_spec.variantSetNameList.Erase(variant_set_name)
            if not prim_spec.variantSetNameList.GetAddedOrExplicitItems():
                prim_spec.ClearInfo("variantSetNames")
        return True

    def remove_previous_sublayer_contribution(
        self,
        layer: "Sdf.Layer",
        contribution: BaseContribution
    ):
        """Remove existing sublayer of the contribution key in the layer."""
        remove_indices = [
            index for index, path in enumerate(layer.subLayerPaths)
            if (
                get_sdf_format_args(path).get("layer_id")
                == contribution.layer_id
            )
        ]
        for index in reversed(remove_indices):
            self.log.debug(
                "Removing existing sublayer: %s", layer.subLayerPaths[index]
            )
            del layer.subLayerPaths[index]

    def remove_previous_reference_contributions(
        self,
        layer: "Sdf.Layer",
        contribution: BaseContribution
    ):
        """Remove existing references of the contribution key in the layer.

        This includes any prims inside variants.

        Returns:
            list[Sdf.Path]: The variant prim paths a reference was removed
                from, e.g. `/prim{variant_set=variant}`.

        """
        prim_paths = []
        emptied_variants: list[Sdf.Path] = []

        def _collect_prim_path(path: "Sdf.Path"):
            if path.IsPrimPath() or path.IsPrimVariantSelectionPath():
                prim_paths.append(path)

        layer.Traverse(Sdf.Path.absoluteRootPath, _collect_prim_path)
        for prim_path in prim_paths:
            prim_spec = layer.GetPrimAtPath(prim_path)
            if not prim_spec:
                continue
            removed = self.remove_previous_reference_contribution(
                prim_spec=prim_spec,
                contribution=contribution
            )
            if removed and prim_path.IsPrimVariantSelectionPath():
                emptied_variants.append(prim_path)
        return emptied_variants

    def remove_previous_reference_contribution(
        self,
        prim_spec: "Sdf.PrimSpec",
        contribution: BaseContribution
    ) -> bool:
        """Remove existing references of the contribution key on the prim.

        Returns:
            bool: Whether any reference was removed.

        """
        remove_indices = set()
        key_to_match = contribution.layer_id
        for index, ref in enumerate(prim_spec.referenceList.prependedItems):
            key = ref.customData.get("AYON_layer_id")
            if key == key_to_match:
                self.log.debug("Removing existing reference: %s", ref)
                remove_indices.add(index)
                continue

            # Backward-compatible cleanup for older publishes that only
            # authored AYON URI metadata.
            uri = ref.customData.get("AYON_uri")
            for legacy_key in ("ayon_uri", "ayon_entity_uri"):
                if uri and parse_ayon_entity_uri(uri):
                    break
                uri = ref.customData.get(legacy_key)
            source = contribution.source
            if uri and not isinstance(source, str):
                if self.instance_match_ayon_uri(source, uri):
                    self.log.debug("Removing existing reference: %s", ref)
                    remove_indices.add(index)

        # Remove in reverse order to keep indices valid
        for index in sorted(remove_indices, reverse=True):
            del prim_spec.referenceList.prependedItems[index]
        return bool(remove_indices)

    def add_reference_contribution(
        self,
        layer: "Sdf.Layer",
        prim_path: "Sdf.Path",
        filepath: str,
        contribution: ReferenceContribution
    ):
        custom_data = {
            "AYON_layer_id": contribution.layer_id
        }

        # Backwards compatibility
        source = contribution.source
        if isinstance(source, pyblish.api.Instance):
            uri = construct_ayon_entity_uri(
                project_name=source.data["projectEntity"]["name"],
                folder_path=source.data["folderPath"],
                product=source.data["productName"],
                version=source.data["version"],
                representation_name="usd"
            )
            custom_data["AYON_uri"] = uri

        reference = Sdf.Reference(assetPath=filepath, customData=custom_data)
        add_ordered_reference(
            layer=layer,
            prim_path=prim_path,
            reference=reference,
            order=contribution.order
        )

    def instance_match_ayon_uri(
        self,
        instance: pyblish.api.Instance,
        ayon_uri: str
    ) -> bool:
        uri_data = parse_ayon_entity_uri(ayon_uri)
        if not uri_data:
            return False

        # Check if project, asset and product match
        if instance.data["projectEntity"]["name"] != uri_data.get("project"):
            return False
        if instance.data["folderPath"] != uri_data.get("folderPath"):
            return False
        if instance.data["productName"] != uri_data.get("product"):
            return False
        return True

    def _resolve_contribution_path(
        self,
        contribution: BaseContribution
    ) -> str:
        """Return contribution asset path/identifier for authoring.

        - Instance-sourced contributions resolve through existing AYON URI or
          expected published path.
        - String-sourced contributions are passed through as-is.
        """
        source = contribution.source
        if isinstance(source, str):
            return source

        if isinstance(source, pyblish.api.Instance):
            return get_instance_uri_path(
                source,
                uri_mode=self.use_ayon_entity_uri
            )
        raise TypeError(
            "Unsupported contribution source type: {}".format(type(source))
        )


class ExtractUSDLayerContribution(USDContributionStackingMixin,
                                  publish.Extractor):
    """Creates the department layer USD file.

    Given `instance.data["usd_contributions"]` populate the department layer
    with new contributions.
    """

    families = ["usdLayer"]
    label = "Extract USD Department Layer Contributions"
    order = pyblish.api.ExtractorOrder + 0.45

    settings_category = "core"

    use_ayon_entity_uri: USDContributionURI = "filepath"
    enforce_default_prim = False

    def process(self, instance):

        folder_path = instance.data["folderPath"]
        product_name = instance.data["productName"]
        self.log.debug(f"Building layer: {folder_path} > {product_name}")

        path = get_last_publish(instance)
        if path and BUILD_INTO_LAST_VERSIONS:
            sdf_layer = Sdf.Layer.OpenAsAnonymous(path)
            original_contents = _layer_contents(sdf_layer)

            # If enabled in settings, ignore any default prim specified on
            # older publish versions and always publish with the AYON
            # standard default prim
            if self.enforce_default_prim:
                sdf_layer.defaultPrim = get_standard_default_prim_name(
                    folder_path
                )
        else:
            default_prim = get_standard_default_prim_name(folder_path)
            sdf_layer = Sdf.Layer.CreateAnonymous()
            set_layer_defaults(sdf_layer, default_prim=default_prim)
            original_contents = None

        self.add_contributions_to_layer(
            contributions=self.get_instance_contributions(instance),
            sdf_layer=sdf_layer,
        )

        # Only publish if there are changes compared to last version,
        # otherwise do not generate a new file.
        if (
            original_contents is not None
            and original_contents == _layer_contents(sdf_layer)
        ):
            self.log.info(
                "USD contribution layer is unchanged; skipping publish."
            )
            instance.data["publish"] = False
            return

        # Save the file
        staging_dir = self.staging_dir(instance)
        filename = f"{instance.name}.usd"
        filepath = os.path.join(staging_dir, filename)
        sdf_layer.Export(filepath, args={"format": "usda"})

        add_representation(
            instance,
            name="usd",
            files=filename,
            staging_dir=staging_dir
        )


class ExtractUSDAssetContribution(USDContributionStackingMixin,
                                  publish.Extractor):
    """Creates a usdAsset or usdShot.

    Given `instance.data["usd_contributions"]` this will build up the
    target USD file contents.
    """

    families = ["usdAsset"]
    label = "Extract USD Asset/Shot Contributions"
    order = ExtractUSDLayerContribution.order + 0.01

    settings_category = "core"

    use_ayon_entity_uri: USDContributionURI = "filepath"

    def process(self, instance):

        folder_path = instance.data["folderPath"]
        product_name = instance.data["productName"]
        self.log.debug(f"Building asset: {folder_path} > {product_name}")

        # Contribute layers to asset
        # Use existing asset and add to it, or initialize a new asset layer
        path = get_last_publish(instance)
        payload_layer = None
        original_asset_contents = None
        original_payload_contents = None
        if path and BUILD_INTO_LAST_VERSIONS:
            # If there's a payload file, put it in the payload instead
            folder = os.path.dirname(path)
            payload_path = os.path.join(folder, "payload.usd")
            if os.path.exists(payload_path):
                payload_layer = Sdf.Layer.OpenAsAnonymous(payload_path)
                original_payload_contents = _layer_contents(payload_layer)

            asset_layer = Sdf.Layer.OpenAsAnonymous(path)
            original_asset_contents = _layer_contents(asset_layer)
        else:
            # If no existing publish of this product exists then we initialize
            # the layer as either a default asset or shot structure.
            init_type = instance.data["contribution_target_product_init"]
            self.log.debug("Initializing layer as type: %s", init_type)
            asset_name = get_standard_default_prim_name(folder_path)
            asset_layer, payload_layer = self.init_layer(
                asset_name=asset_name, init_type=init_type
            )

        # Author timeCodesPerSecond and framesPerSecond if the asset layer
        # is currently lacking any but our current context does specify an FPS
        fps = instance.data.get("fps", instance.context.data.get("fps"))
        if fps is not None:
            if (
                not asset_layer.HasTimeCodesPerSecond()
                and not asset_layer.HasFramesPerSecond()
            ):
                # Author FPS on the asset layer since there is no opinion yet
                self.log.info("Authoring FPS on Asset Layer: %s FPS", fps)
                asset_layer.timeCodesPerSecond = fps
                asset_layer.framesPerSecond = fps

            if fps != asset_layer.timeCodesPerSecond:
                self.log.warning(
                    "Current instance FPS '%s' does not match asset layer "
                    "timecodes per second '%s'",
                    fps, asset_layer.timeCodesPerSecond
                )
            if fps != asset_layer.framesPerSecond:
                self.log.warning(
                    "Current instance FPS '%s' does not match asset layer "
                    "frames per second '%s'",
                    fps, asset_layer.framesPerSecond
                )

        target_layer: "Sdf.Layer" = (
            payload_layer if payload_layer else asset_layer
        )

        self.add_contributions_to_layer(
            contributions=self.get_instance_contributions(instance),
            sdf_layer=target_layer,
        )

        if (
            original_asset_contents is not None
            and original_asset_contents == _layer_contents(asset_layer)
            and original_payload_contents == _layer_contents(payload_layer)
        ):
            self.log.info(
                "USD asset contribution is unchanged; skipping publish."
            )
            instance.data["publish"] = False
            return

        # Save the file
        staging_dir = self.staging_dir(instance)
        filename = f"{instance.name}.usd"
        filepath = os.path.join(staging_dir, filename)
        asset_layer.Export(filepath, args={"format": "usda"})

        add_representation(
            instance,
            name="usd",
            files=filename,
            staging_dir=staging_dir
        )

        if payload_layer:
            payload_path = os.path.join(staging_dir, "payload.usd")
            payload_layer.Export(payload_path, args={"format": "usda"})
            self.add_relative_file(instance, payload_path)

    def init_layer(self, asset_name: str, init_type: str):
        """Initialize layer if no previous version exists"""

        if init_type == "asset":
            asset_layer = Sdf.Layer.CreateAnonymous()
            created_layers = setup_asset_layer(asset_layer, asset_name,
                                               force_add_payload=True,
                                               set_payload_path=True)
            payload_layer = created_layers[0].layer
            return asset_layer, payload_layer

        elif init_type == "shot":
            shot_layer = Sdf.Layer.CreateAnonymous()
            set_layer_defaults(shot_layer, default_prim=None)
            return shot_layer, None

        else:
            raise ValueError(
                "USD Target Product contribution can only initialize "
                "as 'asset' or 'shot', got: '{}'".format(init_type)
            )

    def add_relative_file(self, instance, source, staging_dir=None):
        """Add transfer for a relative path form staging to publish dir.

        Unlike files in representations, the file will not be renamed and
        will be ingested one-to-one into the publish directory.

        Note: This file does not get registered as a representation, because
          representation files always get renamed by the publish template
          system. These files get included in the `representation["files"]`
          info with all the representations of the version - and thus will
          appear multiple times per version.

        """
        # TODO: It can be nice to force a particular representation no matter
        #  what to adhere to a certain filename on integration because e.g. a
        #  particular file format relies on that file named like that or alike
        #  and still allow regular registering with the database as a file of
        #  the version. As such we might want to tweak integrator logic?
        if staging_dir is None:
            staging_dir = self.staging_dir(instance)

        assert isinstance(staging_dir, str), "Staging dir must be string"
        publish_dir: str = instance.data["publishDir"]

        relative_path = os.path.relpath(source, staging_dir)
        destination = os.path.join(publish_dir, relative_path)
        destination = os.path.normpath(destination)

        transfers = instance.data.setdefault("transfers", [])
        self.log.debug(f"Adding relative file {source} -> {relative_path}")
        transfers.append((source, destination))
