"""Collect IPC channel handlers from addons."""
from __future__ import annotations

import logging
import typing
from typing import Iterable

from ayon_core.addon import IIPCAddon, get_addons_manager

if typing.TYPE_CHECKING:
    from ayon_core.addon import AYONAddon
    from ayon_core.ipc_communication import IPCHandlerRegistry

logger = logging.getLogger(__name__)

# Channels used by AYON tools, can't be registered by hosts and addons
CORE_CHANNELS = (
    "loader",
    "browser",
    "publisher",
    "workfiles",
    "sceneinventory",
    "workfile_template",
    "clipboard",
)


def register_addons_ipc_handlers(
    registry: IPCHandlerRegistry,
    host_name: str | None,
    server_side: bool,
    addons: Iterable[AYONAddon] | None = None,
) -> None:
    """Let addons implementing 'IIPCAddon' register IPC handlers.

    An addon that fails to register its handlers is logged and skipped.

    Args:
        registry (IPCHandlerRegistry): Registry of handlers.
        host_name (str | None): Name of host running the IPC server.
        server_side (bool): Registry is for the server side (DCC process),
            otherwise for the client side (external process).
        addons (Iterable[AYONAddon] | None): Addons to use. Enabled addons
            of shared addons manager are used if not passed.

    """
    if addons is None:
        try:
            addons = get_addons_manager().get_enabled_addons()
        except Exception:
            logger.error(
                "Failed to load addons, IPC handlers of addons"
                " are not registered.",
                exc_info=True,
            )
            return

    for addon in addons:
        if not isinstance(addon, IIPCAddon):
            continue

        if server_side:
            func = addon.register_ipc_server_handlers
        else:
            func = addon.register_ipc_client_handlers
        try:
            func(registry, host_name)
        except Exception:
            logger.error(
                f"Failed to register IPC handlers of addon '{addon.name}'.",
                exc_info=True,
            )
