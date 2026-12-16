import inspect

import pyblish.api

from ayon_core.lib import filter_profiles
from ayon_core.pipeline.publish import (
    PublishValidationError,
    OptionalPyblishPluginMixin
)
from ayon_core.pipeline import get_current_host_name


class ValidateVersion(pyblish.api.InstancePlugin, OptionalPyblishPluginMixin):
    """Validate instance version.

    AYON does not allow overwriting previously published versions.
    """

    order = pyblish.api.ValidatorOrder

    label = "Validate Version"
    settings_category = "core"

    optional = False
    active = True

    @classmethod
    def apply_settings(cls, settings):
        # Disable if no profile is found for the current host
        profiles = (
            settings
            ["core"]
            ["publish"]
            ["ValidateVersion"]
            ["plugin_state_profiles"]
        )
        profile = filter_profiles(
            profiles, {"host_names": get_current_host_name()}
        )
        if not profile:
            cls.enabled = False
            return

        # Apply settings from profile
        for attr_name in {
            "enabled",
            "optional",
            "active",
        }:
            setattr(cls, attr_name, profile[attr_name])

    def process(self, instance):
        if not self.is_active(instance.data):
            return

        version = instance.data.get("version")
        latest_version = instance.data.get("latestVersion")

        if latest_version is None or int(version) > int(latest_version):
            return

        instance_name = instance.data["name"]
        version = f"v{int(version):03d}"
        latest_version = f"v{int(latest_version):03d}"
        raise PublishValidationError(
            title="Same or higher version already exists",
            message=(
                f"Version {version} of instance '{instance_name}' is not"
                f" higher than the highest existing version {latest_version}."
                " Please version up your workfile and publish again."
            ),
            description=inspect.cleandoc(f"""
                ### Same or higher version already exists

                You are publishing **{version}** of **{instance_name}**, but
                the highest existing version is **{latest_version}**.
                Published versions can't be overwritten.

                Version up your workfile to a version higher than
                **{latest_version}** and publish again.
            """),
        )
