class MissingMethodsError(ValueError):
    """Exception when host miss some required methods for a specific workflow.

    Args:
        host (HostBase): Host implementation where are missing methods.
        missing_methods (list[str]): List of missing methods.
    """

    def __init__(self, host, missing_methods):
        joined_missing = ", ".join(
            ['"{}"'.format(item) for item in missing_methods]
        )
        super().__init__(
            f"Host \"{host.name}\" miss methods {joined_missing}"
        )


class WorkfileError(Exception):
    """Workfile operation failed with a message for the artist.

    Raise it from the workfile methods of a host when an operation can't be
    done and the artist can do something about it, e.g. a project has to be
    created before it can be saved. The Workfiles tool shows the message
    in a dialog instead of a generic "failed" message.
    """
