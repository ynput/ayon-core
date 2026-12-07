import inspect
import os

import pyblish.api

from ayon_core.host import IWorkfileHost
from ayon_core.pipeline import registered_host
from ayon_core.pipeline.publish import PublishValidationError
from ayon_core.pipeline.workfile import save_next_version
from ayon_core.tools.utils.host_tools import show_workfiles


class SaveByVersionUpAction(pyblish.api.Action):
    """Save Workfile."""
    label = "Save Workfile"
    on = "failed"
    icon = "save"

    def process(self, context, plugin):
        save_next_version()


class ShowWorkfilesAction(pyblish.api.Action):
    """Save Workfile."""
    label = "Show Workfiles Tool..."
    on = "failed"
    icon = "files-o"

    def process(self, context, plugin):
        show_workfiles()


class ValidateCurrentSaveFile(pyblish.api.ContextPlugin):
    """File must be saved before publishing

    This does not validate for unsaved changes. It only validates whether
    the current context was able to identify any 'currentFile'.
    """

    label = "Validate File Saved"
    order = pyblish.api.ValidatorOrder - 0.1
    actions = [SaveByVersionUpAction, ShowWorkfilesAction]

    def process(self, context):
        host = registered_host()
        if not isinstance(host, IWorkfileHost):
            self.log.debug(
                "Skipping file save validation because host does "
                "not implement workfiles."
            )
            return

        current_file = context.data["currentFile"]
        if not current_file:
            raise PublishValidationError(
                "Workfile is not saved. Please save your scene to continue.",
                title="File not saved",
                description=self.get_description())

    def get_description(self):
        return inspect.cleandoc("""
            ### File not saved

            Your workfile must be saved to continue publishing.

            The **Save Workfile** action will save it for you with the first
            available workfile version number in your current context.
        """)


class ValidateSceneVersion(pyblish.api.ContextPlugin):
    """Workfile name must contain a version number

    Fails only when 'CollectSceneVersion' ran for the current host but could
    not find a version number in the workfile name.
    """

    label = "Validate Scene Version"
    order = pyblish.api.ValidatorOrder - 0.1
    actions = [SaveByVersionUpAction, ShowWorkfilesAction]

    def process(self, context):
        if not context.data.get("workfileVersionMissing"):
            return

        filename = os.path.basename(context.data["currentFile"])
        raise PublishValidationError(
            f"Workfile name does not contain a version number: {filename}",
            title="Workfile name has no version",
            description=self.get_description(filename),
        )

    def get_description(self, filename):
        return inspect.cleandoc(f"""
            ### Workfile name has no version

            The publish reads the version number from the workfile name, but
            `{filename}` does not contain one. This usually happens when the
            workfile was saved manually instead of through the workfiles
            tool.

            Save your workfile under a name that contains a version number:

            - **Save Workfile** saves it with the next available workfile
              version in your current context.
            - **Show Workfiles Tool...** lets you save it yourself.
        """)
