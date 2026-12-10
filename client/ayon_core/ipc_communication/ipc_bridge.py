"""Server side of IPC communication.

This module implements a TCP server, usually running in a DCC, that listens
for connections from external processes (e.g. UI tools running in AYON
launcher process). Both sides can send requests and respond to them. It
handles:
- Session management and authentication
- Requests from clients handled by channel handlers
- Requests to clients, with or without response
- Graceful handling of DCC unresponsiveness (render/processing)
- Automatic reconnect support
"""
from __future__ import annotations

import os
import hmac
import time
import uuid
import socket
import logging
import threading
import collections
from typing import Any, Callable

from .ipc_protocol import (
    ContentTypeValue,
    JSONCodec,
    Message,
    MessageType,
    HelloMessage,
    HelloAckMessage,
    ResponseMessage,
    RequestMessage,
    PongMessage,
    ErrorMessage,
    read_message_from_socket,
    wait_readable,
)

logger = logging.getLogger(__name__)

ChannelHandler = Callable[["IPCServer", RequestMessage], Any]


class IPCServer:
    """TCP server for IPC communication between DCC and external UIs.

    This is the DCC-side server. It listens for connections and dispatches
    requests to DCC via main-thread callbacks.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        json_codec: JSONCodec | None = None,
    ):
        """Initialize IPC server.

        Args:
            host: Bind address (127.0.0.1 only for security)
            port: Port number (0 = auto-select)
            json_codec: Codec used for 'JSON' content of messages.
                Default JSON codec is used if not passed.
        """
        self.host = host
        self.port = port
        self.json_codec: JSONCodec | None = json_codec
        self.server_socket: socket.socket | None = None
        self.running = False
        self.server_thread: threading.Thread | None = None
        self.clients: dict[str, "IPCClientConnection"] = {}
        self.session_token = os.urandom(16).hex()

        self.channel_handlers: dict[str, ChannelHandler] = {}

        self.requests_queue: collections.deque[RequestMessage] = (
            collections.deque()
        )
        self._lock = threading.RLock()

    def start(self) -> int:
        """Start the IPC server.

        Returns:
            Port number the server is listening on
        """
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # 'SO_REUSEADDR' on Windows allows other process to bind
        #   the same port, use exclusive address there.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.server_socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1
            )
        else:
            self.server_socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_REUSEADDR, 1
            )
        self.server_socket.bind((self.host, self.port))
        self.server_socket.listen(5)
        actual_host, actual_port = self.server_socket.getsockname()
        self.port = actual_port

        self.running = True
        self.server_thread = threading.Thread(
            target=self._server_loop, daemon=True
        )
        self.server_thread.start()

        logger.info(
            f"IPC server started on {actual_host}:{actual_port} "
            f"(token: {self.session_token[:8]}...)"
        )
        return actual_port

    def stop(self):
        """Stop the IPC server."""
        self.running = False
        if self.server_socket:
            try:
                self.server_socket.close()
            except Exception:
                pass

        # Close client connections
        with self._lock:
            for client in list(self.clients.values()):
                try:
                    client.close()
                except Exception:
                    pass

        if self.server_thread:
            self.server_thread.join(timeout=5)

        logger.info("IPC server stopped")

    def register_handler(
        self, channel: str, handler: ChannelHandler
    ):
        """Register a request handler.

        Args:
            channel: Channel name.
            handler: Callable that accepts (request: RequestMessage) -> Any
        """
        old_handler = self.channel_handlers.get(channel)
        if handler is old_handler:
            return

        if old_handler is not None:
            raise ValueError(
                f"Handler already registered for channel: {channel}"
            )
        self.channel_handlers[channel] = handler
        logger.debug(f"Registered handler for channel: {channel}")

    def trigger_method(
        self,
        channel: str,
        method: str,
        params: Any = None,
        content_type: ContentTypeValue | None = None,
    ) -> RequestMessage:
        """Queue request to all connected clients.

        Requests are sent on next call of 'process_requests'.

        Args:
            channel: Channel name.
            method: Method name.
            params: Parameters, JSON serializable value or bytes.
            content_type: Content type of params, guessed from params
                if not passed.

        Returns:
            Queued request message.

        """
        msg = RequestMessage(
            channel=channel,
            method=method,
            params=params,
            content_type=content_type,
        )
        with self._lock:
            self.requests_queue.append(msg)
        return msg

    def send_request(
        self,
        channel: str,
        method: str,
        params: Any = None,
        callback: Callable[[ResponseMessage], None] | None = None,
        content_type: ContentTypeValue | None = None,
        session_id: str | None = None,
    ) -> str:
        """Send request to a connected client and get response.

        Unlike 'trigger_method' the request is sent immediately, from
            the current thread, and the callback receives the response.
            The callback is called from a connection thread.

        Don't wait for the response inside a channel handler, handlers
            run in the connection thread that receives the response.

        Args:
            channel: Channel name.
            method: Method name.
            params: Parameters, JSON serializable value or bytes.
            callback: Called with 'ResponseMessage'. Also called with
                error response if connection is lost.
            content_type: Content type of params, guessed from params
                if not passed.
            session_id: Session id of client. Can be skipped if only one
                client is connected.

        Returns:
            Request id.

        Raises:
            RuntimeError: No client is connected, or more clients are
                connected and session id was not passed.

        """
        client = self._get_client(session_id)
        return client.send_request(
            channel,
            method,
            params,
            callback=callback,
            content_type=content_type,
        )

    def get_client_ids(self) -> list[str]:
        """Session ids of connected clients."""
        with self._lock:
            return list(self.clients)

    def wait_for_client(self, timeout: float | None = None) -> bool:
        """Wait until at least one client is connected.

        Args:
            timeout: Timeout in seconds, wait forever if not passed.

        Returns:
            A client is connected.

        """
        deadline = None if timeout is None else time.time() + timeout
        while self.running:
            if self.clients:
                return True
            if deadline is not None and time.time() >= deadline:
                return False
            time.sleep(0.05)
        return False

    def get_session_token(self) -> str:
        """Get the session token for validating client connections."""
        return self.session_token

    def _get_client(self, session_id: str | None) -> IPCClientConnection:
        with self._lock:
            if session_id is not None:
                client = self.clients.get(session_id)
                if client is None:
                    raise RuntimeError(
                        f"Client '{session_id}' is not connected"
                    )
                return client

            clients = list(self.clients.values())

        if not clients:
            raise RuntimeError("No client is connected")
        if len(clients) > 1:
            raise RuntimeError(
                "More clients are connected, pass 'session_id'"
            )
        return clients[0]

    def process_requests(self) -> bool:
        """Process pending events and dispatch to clients.

        Should be called from DCC main thread via timer callback.

        Returns:
            True if there were events to process
        """
        # Don't hold the lock while sending, sending may block
        with self._lock:
            requests = list(self.requests_queue)
            self.requests_queue.clear()
            clients = list(self.clients.values())

        for request in requests:
            # Send to all connected clients
            for client in clients:
                try:
                    client.send_message(request)
                except Exception:
                    logger.warning(
                        "Failed to send event to client",
                        exc_info=True
                    )

        return bool(requests)

    def _server_loop(self):
        """Main server loop (runs in background thread)."""
        threads = []
        while self.running:
            try:
                # Accept connections with timeout to allow check
                #   of self.running
                self.server_socket.settimeout(1.0)
                try:
                    client_socket, addr = self.server_socket.accept()
                except socket.timeout:
                    continue

                logger.info(f"Client connected from {addr}")
                client = IPCClientConnection(self, client_socket, addr)

                # Start client handler in separate thread
                client_thread = threading.Thread(
                    target=client.handle, daemon=True
                )
                client_thread.start()
                threads.append((client, client_thread))

            except Exception as e:
                if self.running:
                    logger.error(f"Server loop error: {e}", exc_info=True)
                break

        for client, thread in threads:
            try:
                client.close()
            except Exception:
                pass
            thread.join(timeout=2)

        logger.debug("Server loop exited")


class IPCClientConnection:
    """Represents a single client connection to the IPC server."""

    def __init__(
        self,
        server: IPCServer,
        socket_obj: socket.socket,
        addr: tuple,
    ):
        self.server = server
        self.socket = socket_obj
        self.addr = addr
        self.session_id: str | None = None
        self.authenticated = False
        self._send_lock = threading.RLock()
        self._recv_lock = threading.RLock()
        self._connected = True
        self._pending_lock = threading.Lock()
        self._pending_callbacks: dict[
            str, Callable[[ResponseMessage], None] | None
        ] = {}

    def handle(self):
        """Handle client connection (runs in separate thread)."""
        try:
            self.socket.settimeout(30.0)

            while True:
                msg_type = MessageType.from_socket(self.socket)
                if msg_type is None:
                    logger.debug(f"Client {self.addr} disconnected")
                    return

                if msg_type != MessageType.HELLO:
                    self._send_error("Expected HELLO message")
                    return

                msg = HelloMessage.from_socket(self.socket)
                if msg is None:
                    logger.debug(f"Client {self.addr} disconnected")
                    return

                if not hmac.compare_digest(
                    msg.session_token.encode("utf-8"),
                    self.server.session_token.encode("utf-8"),
                ):
                    logger.warning(
                        f"Client {self.addr} sent invalid session token"
                    )
                    self._send_error("Invalid session token")
                    return

                if msg.version != "1.0":
                    self._send_error("Unsupported protocol version")
                    return

                self.session_id = msg.session_id
                self.authenticated = True
                self._connected = True

                with self.server._lock:
                    self.server.clients[msg.session_id] = self
                ack = HelloAckMessage(session_id=msg.session_id)
                self._send_message(ack)
                logger.info(
                    f"Client {self.addr} authenticated: {self.session_id}"
                )
                break

            # Timeout was only for the handshake. A timeout during read
            #   of a message would leave the stream misaligned, so
            #   'wait_readable' is used to wait for messages instead.
            self.socket.settimeout(None)

            # Main message loop
            while self._connected and self.server.running:
                # Client may be idle for long periods
                if not wait_readable(self.socket, 1.0):
                    continue

                msg = self._receive_msg()
                if msg is None:
                    logger.debug(f"Client {self.addr} disconnected")
                    break

                self._handle_message(msg)

        except Exception:
            # Socket errors are expected when connection was closed
            if self._connected and self.server.running:
                logger.error(
                    f"Error handling client {self.addr}.",
                    exc_info=True
                )
        finally:
            self.close()

    def _handle_message(self, msg: Message):
        """Handle incoming message."""
        try:
            if msg.type == MessageType.REQUEST:
                self._handle_request(msg)
            elif msg.type == MessageType.RESPONSE:
                self._handle_response(msg)
            elif msg.type == MessageType.PING:
                self._send_message(PongMessage())
            elif msg.type == MessageType.PONG:
                # Keep-alive acknowledgement
                pass
            elif msg.type == MessageType.ERROR:
                logger.error(
                    f"Got error message from client {self.addr}: {msg.error}"
                )
            else:
                logger.warning(f"Unexpected message type: {msg.type}")

        except Exception:
            logger.error("Error handling message", exc_info=True)

    def _handle_request(self, req: RequestMessage):
        """Handle incoming request."""
        channel = req.channel

        logger.debug(f"Handling request {req.id}: {req.method}")

        # Check if handler is registered
        handler = self.server.channel_handlers.get(channel)
        if not handler:
            self._send_response(ResponseMessage(
                request_id=req.id,
                ok=False,
                error=f"Unknown channel: {channel}"
            ))
            return

        try:
            # Call handler (may be queued to main thread by handler)
            # - handler can return 'MessageContent' to define content type
            result = handler(self.server, req)
            response = ResponseMessage(request_id=req.id, result=result)
        except Exception as exc:
            logger.error(
                f"Handler error for {req.channel} {req.method}",
                exc_info=True,
            )
            # Keep request_id so client can finish matching
            #   pending request.
            response = ResponseMessage(
                request_id=req.id, ok=False, error=str(exc)
            )
        self._send_response(response)

    def _send_response(self, response: ResponseMessage) -> None:
        try:
            self._send_message(response)
        except Exception as exc:
            # e.g. result is not JSON serializable, the other side would
            #   wait for the response forever
            logger.error("Failed to send response", exc_info=True)
            if not response.ok:
                return
            try:
                self._send_message(ResponseMessage(
                    request_id=response.request_id,
                    ok=False,
                    error=f"Failed to send response: {exc}",
                ))
            except Exception:
                logger.error("Failed to send response", exc_info=True)

    def send_request(
        self,
        channel: str,
        method: str,
        params: Any = None,
        callback: Callable[[ResponseMessage], None] | None = None,
        content_type: ContentTypeValue | None = None,
    ) -> str:
        """Send request to the client.

        Args:
            channel: Channel name.
            method: Method name.
            params: Parameters, JSON serializable value or bytes.
            callback: Called with 'ResponseMessage'.
            content_type: Content type of params.

        Returns:
            Request id.

        """
        req = RequestMessage(
            channel=channel,
            method=method,
            params=params,
            request_id=uuid.uuid4().hex,
            content_type=content_type,
        )
        with self._pending_lock:
            self._pending_callbacks[req.id] = callback
        try:
            self._send_message(req)
        except Exception:
            with self._pending_lock:
                self._pending_callbacks.pop(req.id, None)
            raise
        return req.id

    def _handle_response(self, resp: ResponseMessage) -> None:
        with self._pending_lock:
            if resp.request_id not in self._pending_callbacks:
                # Response to request sent by 'trigger_method'
                return
            callback = self._pending_callbacks.pop(resp.request_id)

        if callback is not None:
            try:
                callback(resp)
            except Exception:
                logger.error("Error in response callback", exc_info=True)

    def _fail_pending_requests(self, error: str) -> None:
        with self._pending_lock:
            callbacks = list(self._pending_callbacks.items())
            self._pending_callbacks.clear()

        for request_id, callback in callbacks:
            if callback is None:
                continue
            try:
                callback(ResponseMessage(
                    request_id=request_id, ok=False, error=error
                ))
            except Exception:
                logger.error("Error in response callback", exc_info=True)

    def _send_message(self, msg: Message):
        """Send message to client."""
        with self._send_lock:
            if not self._connected:
                raise RuntimeError("Client disconnected")
            self.socket.sendall(msg.to_bytes(self.server.json_codec))

    def send_message(self, msg: Message):
        """Public method to send message to client."""
        self._send_message(msg)

    def _send_error(self, error_msg: str):
        """Send error message."""
        msg = ErrorMessage(error=error_msg)
        try:
            self._send_message(msg)
        except Exception:
            pass

    def _receive_msg(self) -> Message | None:
        if not self._connected:
            return None

        with self._recv_lock:
            msg = read_message_from_socket(
                self.socket, self.server.json_codec
            )

        if msg is None:
            self._connected = False
        return msg

    def close(self):
        """Close the client connection."""
        self._connected = False
        try:
            self.socket.close()
        except Exception:
            pass

        # Unregister from server, a reconnected client with the same
        #   session id might already have a new connection
        if self.session_id:
            with self.server._lock:
                if self.server.clients.get(self.session_id) is self:
                    self.server.clients.pop(self.session_id)

        self._fail_pending_requests("Connection to client was lost")
