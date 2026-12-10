"""Registry used by hosts and addons to register IPC channel handlers."""
from __future__ import annotations

import typing
from typing import Any, Callable, Iterable

from .json_encoding import register_json_type

if typing.TYPE_CHECKING:
    from .ipc_protocol import (
        ContentTypeValue,
        RequestMessage,
        ResponseMessage,
    )

    ChannelHandler = Callable[[RequestMessage], Any]
    SendRequestFunc = Callable[..., Any]


class IPCHandlerRegistry:
    """Register IPC channel handlers and JSON types on one side.

    Hosts and addons get the registry instead of the server or client, so
    the connection is not exposed to them. The same interface is used on
    both sides of the connection.

    Handlers are called with 'RequestMessage' from a connection thread.
        Returned value is sent back as response, return 'MessageContent' to
        define content type. A handler must not wait for a response of
        a request sent over the same connection.

    Args:
        register_func (Callable[[str, ChannelHandler], None]): Registers
            handler of a channel on the connection.
        send_request_func (SendRequestFunc): Sends request to the other
            side of the connection.
        reserved_channels (Iterable[str]): Channels that can't be
            registered through the registry.

    """
    def __init__(
        self,
        register_func: Callable[[str, ChannelHandler], None],
        send_request_func: SendRequestFunc,
        reserved_channels: Iterable[str] = (),
    ) -> None:
        self._register_func = register_func
        self._send_request_func = send_request_func
        self._reserved_channels = frozenset(reserved_channels)

    def register_handler(self, channel: str, handler: ChannelHandler) -> None:
        """Register handler of requests on a channel.

        Prefix the channel with addon name, e.g. 'otio.convert'.

        Args:
            channel (str): Channel name.
            handler (ChannelHandler): Called with 'RequestMessage',
                returned value is sent back as response.

        Raises:
            ValueError: Channel is reserved or already has a handler.

        """
        if channel in self._reserved_channels:
            raise ValueError(f"Channel '{channel}' is reserved.")
        self._register_func(channel, handler)

    def register_json_type(
        self,
        cls: type,
        type_id: str | None = None,
        to_data: Callable[[Any], dict[str, Any]] | None = None,
        from_data: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        """Register object type that can be passed as JSON.

        Register the type on both sides of the connection. Arguments are
            same as in 'register_json_type'.

        """
        register_json_type(cls, type_id, to_data, from_data)

    def send_request(
        self,
        channel: str,
        method: str,
        params: Any = None,
        callback: Callable[[ResponseMessage], None] | None = None,
        content_type: ContentTypeValue | None = None,
    ) -> Any:
        """Send request to the other side of the connection.

        Args:
            channel (str): Channel name.
            method (str): Method name.
            params (Any): Parameters, JSON serializable value or bytes.
            callback (Callable[[ResponseMessage], None] | None): Called
                with response from a connection thread.
            content_type (ContentTypeValue | None): Content type of
                params, guessed from params if not passed.

        """
        return self._send_request_func(
            channel,
            method,
            params,
            callback=callback,
            content_type=content_type,
        )
