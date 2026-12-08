from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import typing
from typing import Any, Callable

from ayon_core.lib import (
    get_ayon_launcher_args,
    get_launcher_storage_dir,
)
from ayon_core.host import AbstractHost
from ayon_core.lib.clipboard import (
    get_clipboard_handler,
    register_clipboard_handler,
)
from ayon_core.pipeline import registered_host

from ayon_core.ipc_communication import (
    IPCServer,
    IPCHandlerRegistry,
    ContentType,
    RequestMessage,
    ResponseMessage,
)

from .addons import CORE_CHANNELS, register_addons_ipc_handlers
from .clipboard import IPCClipboardHandler
from .json_types import register_tools_json_types

from ayon_core.tools.browser.ipc_backend_control import IPCBrowserBackend
from ayon_core.tools.browser.lib import use_legacy_loader
from ayon_core.tools.loader.ipc_backend_control import IPCLoaderBackend
from ayon_core.tools.publisher.ipc_backend_control import IPCPublisherBackend
from ayon_core.tools.sceneinventory.ipc_backend_control import (
    IPCSceneInventoryBackend,
)
from ayon_core.tools.workfiles.ipc_backend_control import IPCWorkfilesBackend
from ayon_core.tools.workfile_template_build.ipc_backend_control import (
    IPCTemplateBuildBackend,
)

if typing.TYPE_CHECKING:
    from typing import Literal

    from ayon_core.pipeline.workfile.workfile_template_builder import (
        AbstractTemplateBuilder,
        PlaceholderItem,
    )

    PublisherTab = Literal["create", "publish"] | None


CURRENT_DIR = Path(__file__).parent
SRIPT_PATH = CURRENT_DIR / "default_run.py"

logger = logging.getLogger(__name__)


# IPC and external UI process management
class _IPCConnection:
    server: IPCServer | None = None
    ui_process: subprocess.Popen | None = None
    loader_backend: IPCLoaderBackend | None = None
    browser_backend: IPCBrowserBackend | None = None
    publisher_backend: IPCPublisherBackend | None = None
    workfiles_backend: IPCWorkfilesBackend | None = None
    scene_inventory_backend: IPCSceneInventoryBackend | None = None
    template_build_backend: IPCTemplateBuildBackend | None = None
    # Custom channel handlers, kept to register them on a new server
    channel_handlers: dict[str, Callable[[RequestMessage], Any]] = {}
    # Handlers of host and addons were collected
    custom_handlers_collected: bool = False
    # 'IPCHostTools.init' was called and tools run in external process
    initialized: bool = False


def _launch_ui_process(
    ipc_host: str, ipc_port: int, session_token: str
) -> subprocess.Popen:
    env = os.environ.copy()
    env["AYON_IPC_PID"] = str(os.getpid())
    env["AYON_IPC_HOST"] = ipc_host
    env["AYON_IPC_PORT"] = str(ipc_port)
    env["AYON_IPC_TOKEN"] = session_token
    launch_args = get_ayon_launcher_args(
        str(SRIPT_PATH), "--skip-bootstrap"
    )
    logger.info("Launching external UI host with: %s", launch_args)
    # TODO find a better way how to add current dependency packages to
    # PYTHONPATH for the external UI process. This is needed because of
    # '--skip-bootstrap' argument.
    dp_dir = Path(get_launcher_storage_dir("dependency_packages"))
    runtime_dir = None
    python_path = []
    for path in os.getenv("PYTHONPATH", "").split(os.pathsep):
        if not path:
            continue
        python_path.append(path)
        path_obj = Path(path).resolve()
        if path_obj.is_relative_to(dp_dir):
            relative_path = path_obj.relative_to(dp_dir)
            dp_name = relative_path.parts[0]
            runtime_dir = dp_dir / dp_name / "runtime"
            if runtime_dir.exists():
                break

    if runtime_dir:
        python_path.insert(0, str(runtime_dir))
        env["PYTHONPATH"] = os.pathsep.join(python_path)

    # NOTE This is for dev purposes (shows the process terminal)
    # return subprocess.Popen(
    #     launch_args,
    #     env=env,
    #     creationflags=(
    #         subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    #     ),
    # )
    return subprocess.Popen(
        launch_args,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _is_ipc_server_healthy() -> bool:
    """Return whether IPC server instance is alive and listening."""
    server = _IPCConnection.server
    if server is None:
        return False

    thread = server.server_thread
    if not server.running or thread is None or not thread.is_alive():
        return False

    return server.server_socket is not None


def _init_ipc_server():
    """Initialize the IPC server for external UI communication."""
    if _is_ipc_server_healthy():
        return _IPCConnection.server

    # Recover from stale server objects that are no longer listening.
    if _IPCConnection.server is not None:
        logger.warning("IPC server was stale; recreating it")
        try:
            _IPCConnection.server.stop()
        except Exception:
            logger.debug("Failed stopping stale IPC server", exc_info=True)
        _IPCConnection.server = None

    try:
        register_tools_json_types()
        server = IPCServer()
        port = server.start()
        logger.info("IPC server listening on 127.0.0.1:%s", port)

        # Register handlers for common operations
        _register_ipc_handlers(server)
        _IPCConnection.server = server

        _ensure_external_ui_process()

        return _IPCConnection.server

    except Exception as e:
        logger.error(f"Failed to initialize IPC server: {e}", exc_info=True)
        _IPCConnection.server = None
        return None


def _ensure_external_ui_process():
    """Ensure external UI process is running."""
    if not _is_ipc_server_healthy():
        _init_ipc_server()

    if _IPCConnection.server is None:
        return

    if _IPCConnection.ui_process and _IPCConnection.ui_process.poll() is None:
        return

    token = _IPCConnection.server.get_session_token()
    _IPCConnection.ui_process = _launch_ui_process(
        ipc_host="127.0.0.1",
        ipc_port=_IPCConnection.server.port,
        session_token=token,
    )
    logger.info(
        "External UI process launched (PID: %s)",
        _IPCConnection.ui_process.pid
    )


def _register_ipc_handlers(server: IPCServer):
    """Register request handlers for IPC server."""
    for backend in (
        _IPCConnection.loader_backend,
        _IPCConnection.browser_backend,
        _IPCConnection.publisher_backend,
        _IPCConnection.workfiles_backend,
        _IPCConnection.scene_inventory_backend,
        _IPCConnection.template_build_backend,
    ):
        if backend is not None:
            backend.register_ipc_handler(server)

    for channel, handler in _IPCConnection.channel_handlers.items():
        server.register_handler(channel, _wrap_handler(handler))


def _wrap_handler(
    handler: Callable[[RequestMessage], Any]
) -> Callable[[IPCServer, RequestMessage], Any]:
    """Wrap handler of request to handler signature of 'IPCServer'."""
    def _server_handler(_server: IPCServer, request: RequestMessage) -> Any:
        return handler(request)
    return _server_handler


def _collect_custom_handlers(host: AbstractHost | None) -> None:
    """Let host and addons register their IPC handlers.

    Host can implement 'register_ipc_handlers(registry)'. Addons implement
        'IIPCAddon.register_ipc_server_handlers'.

    """
    if _IPCConnection.custom_handlers_collected:
        return
    _IPCConnection.custom_handlers_collected = True

    registry = IPCHandlerRegistry(
        IPCHostTools.register_handler,
        IPCHostTools.send_request,
        reserved_channels=CORE_CHANNELS,
    )
    host_name = os.getenv("AYON_HOST_NAME")
    if host is not None:
        host_name = host.name
        register_func = getattr(host, "register_ipc_handlers", None)
        if register_func is not None:
            try:
                register_func(registry)
            except Exception:
                logger.error(
                    "Failed to register IPC handlers of host.",
                    exc_info=True,
                )

    register_addons_ipc_handlers(registry, host_name, server_side=True)

    # TODO allow to register custom handlers
    # if hasattr(host, "register_ipc_handlers"):
    #     host.register_ipc_handlers(server)
    #
    # emit_event(
    #     "ipc.handlers.registered",
    #     {
    #         "host": host,
    #         "server": server,
    #     }
    # )


def _shutdown_ipc_server() -> None:
    """Shutdown the IPC server and external UI process."""
    if _IPCConnection.server:
        try:
            _IPCConnection.server.stop()
        except Exception as e:
            logger.error(f"Error stopping IPC server: {e}")
        _IPCConnection.server = None

    if _IPCConnection.ui_process:
        try:
            _IPCConnection.ui_process.terminate()
            _IPCConnection.ui_process.wait(timeout=5)
        except Exception as e:
            logger.warning(f"Error terminating UI process: {e}")
        _IPCConnection.ui_process = None


class IPCHostTools:
    @classmethod
    def init(cls, host: AbstractHost | None = None):
        """Initialize the IPC server and external process.

        On first call the host and addons can register their IPC
            handlers. Host can implement 'register_ipc_handlers(registry)'
            that receives 'IPCHandlerRegistry', addons implement
            'IIPCAddon'.

        Args:
            host: Host integration, registered host is used if not passed.

        """
        if host is None:
            host = registered_host()

        if host is not None:
            if _IPCConnection.loader_backend is None:
                _IPCConnection.loader_backend = IPCLoaderBackend(host)
            if _IPCConnection.browser_backend is None:
                _IPCConnection.browser_backend = IPCBrowserBackend(host)
            if _IPCConnection.publisher_backend is None:
                _IPCConnection.publisher_backend = IPCPublisherBackend(host)
            if _IPCConnection.workfiles_backend is None:
                _IPCConnection.workfiles_backend = IPCWorkfilesBackend(host)
            if _IPCConnection.scene_inventory_backend is None:
                _IPCConnection.scene_inventory_backend = (
                    IPCSceneInventoryBackend(host)
                )
            if _IPCConnection.template_build_backend is None:
                _IPCConnection.template_build_backend = (
                    IPCTemplateBuildBackend(host)
                )

        _IPCConnection.initialized = True
        # Clipboard is handled by the UI process, host may not have Qt
        if not isinstance(get_clipboard_handler(), IPCClipboardHandler):
            register_clipboard_handler(
                IPCClipboardHandler(cls._send_clipboard_request)
            )
        _collect_custom_handlers(host)
        _init_ipc_server()

    @classmethod
    def is_initialized(cls) -> bool:
        """Tools of the current process run in the external process.

        Shared logic, e.g. publish plugin actions, can use it to decide
            whether to show the tools via IPC or in-process.

        Returns:
            bool: 'init' was called and 'shutdown' was not.

        """
        return _IPCConnection.initialized

    @classmethod
    def process_requests(cls):
        """Process IPC requests send pending requests to client."""
        if _IPCConnection.server is None:
            return

        _IPCConnection.server.process_requests()

    @classmethod
    def execute(
        cls,
        channel: str,
        method_name: str,
        params: Any = None,
        content_type: ContentType | str | None = None,
    ) -> bool:
        """Send request to the external UI process.

        Args:
            channel: Channel name.
            method_name: Method name.
            params: Parameters, JSON serializable value or bytes.
            content_type: Content type of params, guessed from params
                if not passed.

        Returns:
            bool: Request was queued.

        """
        _ensure_external_ui_process()

        server = _IPCConnection.server
        if not server:
            return False

        server.trigger_method(
            channel,
            method_name,
            params,
            content_type=content_type,
        )
        return True

    @classmethod
    def register_handler(
        cls,
        channel: str,
        handler: Callable[[RequestMessage], Any],
    ) -> None:
        """Register handler of requests sent by the external process.

        The handler is called with 'RequestMessage' from a connection
            thread, not from the main thread. Returned value is sent back
            as response, return 'MessageContent' to define content type.

        Args:
            channel: Channel name, must not be used by other handler.
            handler: Handler of the channel requests.

        """
        existing = _IPCConnection.channel_handlers.get(channel)
        if existing is not None and existing is not handler:
            raise ValueError(
                f"Handler already registered for channel: {channel}"
            )
        if existing is handler:
            return
        _IPCConnection.channel_handlers[channel] = handler
        if _IPCConnection.server is not None:
            _IPCConnection.server.register_handler(
                channel, _wrap_handler(handler)
            )

    @classmethod
    def send_request(
        cls,
        channel: str,
        method_name: str,
        params: Any = None,
        callback: Callable[[ResponseMessage], None] | None = None,
        content_type: ContentType | str | None = None,
        timeout: float = 30.0,
    ) -> str:
        """Send request to the external process and get response.

        Starts the external process if is not running and waits until
            it is connected. Use 'WaitCallback' to wait for the response.

        Example:
            >>> callback = WaitCallback()
            >>> IPCHostTools.send_request(
            ...     "my_channel", "my_method", {"key": "value"}, callback
            ... )
            >>> callback.wait(10)
            >>> callback.response.result

        Args:
            channel: Channel name.
            method_name: Method name.
            params: Parameters, JSON serializable value or bytes.
            callback: Called with 'ResponseMessage' from a connection
                thread.
            content_type: Content type of params, guessed from params
                if not passed.
            timeout: Timeout in seconds to wait for the process to
                connect.

        Returns:
            str: Request id.

        Raises:
            RuntimeError: The process did not connect in time.

        """
        _ensure_external_ui_process()
        server = _IPCConnection.server
        if server is None or not server.wait_for_client(timeout):
            raise RuntimeError("External process is not connected")

        return server.send_request(
            channel,
            method_name,
            params,
            callback=callback,
            content_type=content_type,
        )

    @classmethod
    def shutdown(cls):
        _IPCConnection.initialized = False
        if isinstance(get_clipboard_handler(), IPCClipboardHandler):
            register_clipboard_handler(None)
        _shutdown_ipc_server()

    @classmethod
    def _send_clipboard_request(
        cls,
        channel: str,
        method_name: str,
        params: Any = None,
        callback: Callable[[ResponseMessage], None] | None = None,
    ) -> str:
        # Don't block the host for long when the UI process can't start
        return cls.send_request(
            channel, method_name, params, callback=callback, timeout=10.0
        )

    @classmethod
    def show_loader(cls) -> None:
        """Show the tool used to load products.

        The Browser is shown unless the legacy loader should be used,
        the same as in 'HostToolsHelper.get_loader_tool'.
        """
        if not use_legacy_loader():
            cls.show_browser()
            return

        if _IPCConnection.loader_backend is None:
            raise ValueError(
                "Loader backend is not initialized."
                " Use 'set_loader_backend' to set it."
            )
        cls.execute("loader", "show")

    @classmethod
    def show_browser(cls) -> None:
        if _IPCConnection.browser_backend is None:
            raise ValueError(
                "Browser backend is not initialized."
                " Use 'set_browser_backend' to set it."
            )
        cls.execute("browser", "show")

    @classmethod
    def show_publisher(cls, tab: PublisherTab = None) -> None:
        if _IPCConnection.publisher_backend is None:
            raise ValueError(
                "Publisher backend is not initialized."
                " Use 'set_publisher_backend' to set it."
            )
        cls.execute("publisher", "show", {"tab": tab})

    @classmethod
    def show_workfiles(cls) -> None:
        if _IPCConnection.workfiles_backend is None:
            raise ValueError(
                "Workfiles backend is not initialized."
                " Use 'set_workfiles_backend' to set it."
            )
        cls.execute("workfiles", "show")

    @classmethod
    def show_scene_inventory(cls) -> None:
        """Show the tool to manage loaded containers."""
        if _IPCConnection.scene_inventory_backend is None:
            raise ValueError(
                "Scene inventory backend is not initialized."
                " Use 'set_scene_inventory_backend' to set it."
            )
        cls.execute("sceneinventory", "show")

    @classmethod
    def show_placeholder_dialog(
        cls,
        builder: AbstractTemplateBuilder | None,
        update_mode: bool = False,
        update_item: PlaceholderItem | None = None,
    ) -> None:
        """Show dialog to create or update workfile template placeholder.

        Args:
            builder: Template builder of the host.
            update_mode: Update 'update_item' instead of creating
                a placeholder. The dialog shows a message if 'update_item'
                is not passed.
            update_item: Placeholder to update.

        """
        backend = cls._get_template_build_backend()
        backend.set_builder(builder, update_mode, update_item)
        cls.execute("workfile_template", "show_placeholder_dialog")

    @classmethod
    def open_workfile_template(
        cls, builder: AbstractTemplateBuilder | None
    ) -> None:
        """Ask user to confirm and open the workfile template.

        Args:
            builder: Template builder of the host.

        """
        backend = cls._get_template_build_backend()
        backend.set_builder(builder)
        cls.execute("workfile_template", "show_open_template")

    @classmethod
    def _get_template_build_backend(cls) -> IPCTemplateBuildBackend:
        if _IPCConnection.template_build_backend is None:
            raise ValueError(
                "Template build backend is not initialized."
                " Use 'set_template_build_backend' to set it."
            )
        return _IPCConnection.template_build_backend

    @classmethod
    def set_template_build_backend(
        cls, backend: IPCTemplateBuildBackend | None
    ) -> None:
        _IPCConnection.template_build_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)

    @classmethod
    def set_loader_backend(
        cls, backend: IPCLoaderBackend | None
    ) -> None:
        _IPCConnection.loader_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)

    @classmethod
    def set_browser_backend(
        cls, backend: IPCBrowserBackend | None
    ) -> None:
        _IPCConnection.browser_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)

    @classmethod
    def set_publisher_backend(
        cls, backend: IPCPublisherBackend | None
    ) -> None:
        _IPCConnection.publisher_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)

    @classmethod
    def set_scene_inventory_backend(
        cls, backend: IPCSceneInventoryBackend | None
    ) -> None:
        _IPCConnection.scene_inventory_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)

    @classmethod
    def set_workfiles_backend(
        cls, backend: IPCWorkfilesBackend | None
    ) -> None:
        _IPCConnection.workfiles_backend = backend
        if backend is None:
            return
        if _IPCConnection.server is not None:
            backend.register_ipc_handler(_IPCConnection.server)
