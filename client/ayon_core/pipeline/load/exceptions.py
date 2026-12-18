class UnsupportedSwitchError(Exception):
    """Raised when load plugin does not support switching containers."""
    pass


class UnavailableSharedData(Exception):
    """Shared data are used outside of container collection."""
    pass
