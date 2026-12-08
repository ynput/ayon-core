"""IPC protocol definitions for DCC<->Qt UI communication.

This module defines the message protocol used for inter-process communication
between DCC (server) and external Qt UI processes (clients).

Protocol is binary with message types:
- hello: Session negotiation
- hello_ack: Acknowledgement of session
- request: Request from one side to the other
- response: Response to request
- error: Error message
- ping/pong: Keep-alive

Request and response messages carry content with a content type. Content
type tells how the content is encoded, it is 'JSON' or 'RAW' (bytes) at
this moment. JSON content is encoded with 'JSONCodec' which can be
replaced to support custom objects.
"""
from __future__ import annotations

import json
import uuid
import select
import socket
import struct
from typing import Any, Union
from enum import Enum

from .json_encoding import DataEncoder, DataDecoder

MAX_PAGE_SIZE, = struct.unpack(">Q", b'\xff\xff\xff\xff\xff\xff\xff\xff')
# Strings are prefixed with unsigned short length in bytes
MAX_STRING_SIZE = 0xFFFF


def wait_readable(sock: socket.socket, timeout: float) -> bool:
    """Wait until socket has data to read.

    Sockets are blocking, so once a message starts it is read whole. Use
        this to wait for the start of a message with a timeout. A timeout
        in the middle of a message would leave the stream misaligned.

    Args:
        sock (socket.socket): Socket to wait for.
        timeout (float): Timeout in seconds.

    Returns:
        bool: Socket has data to read, or was closed by the other side.

    """
    readable, _, _ = select.select([sock], [], [], timeout)
    return bool(readable)


def _recv_exact(sock: socket.socket, size: int) -> bytes | None:
    """Read exactly specific length of bytes from socket."""
    if size == 0:
        return b""

    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def content_to_pages(content: bytes) -> bytes:
    pages = []
    while len(content) > MAX_PAGE_SIZE:
        pages.append(content[:MAX_PAGE_SIZE])
        content = content[MAX_PAGE_SIZE:]

    if content:
        pages.append(content)

    output = bytearray()

    output.extend(struct.pack(">Q", len(pages)))
    for page in pages:
        output.extend(struct.pack(">Q", len(page)))
        output.extend(page)
    return bytes(output)


def strings_to_bytes(*args: str) -> bytes:
    if not args:
        return b""

    output = bytearray()
    output.extend(struct.pack(">H", len(args)))
    for arg in args:
        # Length is in bytes, not characters
        arg_b = arg.encode(encoding="utf-8")
        if len(arg_b) > MAX_STRING_SIZE:
            # Truncate too long strings (e.g. error messages) and drop
            #   a character that might be cut in half
            arg_b = (
                arg_b[:MAX_STRING_SIZE]
                .decode("utf-8", errors="ignore")
                .encode("utf-8")
            )
        output.extend(struct.pack(">H", len(arg_b)))
        output.extend(arg_b)

    return bytes(output)


def strings_from_sock(sock: socket.socket) -> tuple[str] | None:
    lengths_b = _recv_exact(sock, 2)
    if lengths_b is None:
        return None
    num_strings = struct.unpack(">H", lengths_b)[0]

    strings = []
    for _ in range(num_strings):
        length_b = _recv_exact(sock, 2)
        if length_b is None:
            return None
        length = struct.unpack(">H", length_b)[0]

        string_b = _recv_exact(sock, length)
        if string_b is None:
            return None
        strings.append(string_b.decode(encoding="utf-8"))

    return tuple(strings)


class MessageType(int, Enum):
    """Message types in the IPC protocol."""
    HELLO = 1
    HELLO_ACK = 2
    PING = 3
    PONG = 4
    REQUEST = 5
    RESPONSE = 6
    ERROR = 7

    @classmethod
    def from_socket(cls, sock: socket.socket) -> MessageType | None:
        """Read the message type from a socket."""
        msg_type_b = _recv_exact(sock, 2)
        if msg_type_b is None:
            return None
        msg_type_value = struct.unpack(">H", msg_type_b)[0]
        return cls(msg_type_value)


class ContentType(int, Enum):
    """How content of request and response messages is encoded.

    RAW: Content are bytes that are passed as they are.
    JSON: Content is a JSON serializable value encoded with 'JSONCodec'.
    """
    RAW = 1
    JSON = 2

    @classmethod
    def from_socket(cls, sock: socket.socket) -> ContentType | None:
        """Read the content type from a socket."""
        msg_type_b = _recv_exact(sock, 2)
        if msg_type_b is None:
            return None
        msg_type_value = struct.unpack(">H", msg_type_b)[0]
        return cls(msg_type_value)


ContentTypeValue = Union[ContentType, str, int]

_NOT_SET = object()


class JSONCodec:
    """Encode and decode JSON content of messages.

    By default objects of types registered with 'register_json_type' are
        supported. Pass custom encoder and decoder classes to change it.
        Both sides of the connection should use compatible codecs.

    Args:
        encoder_cls (type[json.JSONEncoder] | None): Encoder class used
            for 'json.dumps'. 'DataEncoder' is used if not passed.
        decoder_cls (type[json.JSONDecoder] | None): Decoder class used
            for 'json.loads'. 'DataDecoder' is used if not passed.

    """
    def __init__(
        self,
        encoder_cls: type[json.JSONEncoder] | None = None,
        decoder_cls: type[json.JSONDecoder] | None = None,
    ) -> None:
        if encoder_cls is None:
            encoder_cls = DataEncoder
        if decoder_cls is None:
            decoder_cls = DataDecoder
        self._encoder_cls = encoder_cls
        self._decoder_cls = decoder_cls

    def encode(self, value: Any) -> bytes:
        return json.dumps(value, cls=self._encoder_cls).encode("utf-8")

    def decode(self, content: bytes) -> Any:
        return json.loads(content.decode("utf-8"), cls=self._decoder_cls)


DEFAULT_JSON_CODEC = JSONCodec()


def _is_bytes_like(value: Any) -> bool:
    return isinstance(value, (bytes, bytearray, memoryview))


def _convert_content_type(
    content_type: ContentTypeValue | None, value: Any
) -> ContentType:
    """Convert content type to 'ContentType', or guess it from value."""
    if content_type is None:
        if _is_bytes_like(value):
            return ContentType.RAW
        return ContentType.JSON

    if isinstance(content_type, ContentType):
        return content_type

    if isinstance(content_type, str):
        try:
            return ContentType[content_type.upper()]
        except KeyError:
            raise ValueError(
                f"Unknown content type: {content_type}"
            ) from None
    return ContentType(content_type)


class MessageContent:
    """Content of request or response message with its content type.

    Content created from a value is encoded when the message is sent.
        Content received from socket keeps the encoded bytes and decodes
        them on first access to 'value'. A handler can use the bytes and
        decode them on its own, and decode errors don't break
        the connection.

    Content type is guessed from the value if is not passed. 'RAW' is
        used for bytes-like values, 'JSON' for everything else.

    Args:
        value (Any): Value of the content. Must be bytes-like for 'RAW'.
        content_type (ContentTypeValue | None): Content type. Can be
            'ContentType', its name (e.g. 'json') or its value.

    """
    def __init__(
        self,
        value: Any = None,
        content_type: ContentTypeValue | None = None,
    ) -> None:
        content_type = _convert_content_type(content_type, value)
        content = None
        if content_type == ContentType.RAW:
            if value is None:
                value = b""
            elif not _is_bytes_like(value):
                raise TypeError(
                    "Value of 'RAW' content must be bytes-like,"
                    f" got '{type(value).__name__}'."
                )
            value = bytes(value)
            content = value

        self._content_type: ContentType = content_type
        self._value: Any = value
        self._content: bytes | None = content
        self._json_codec: JSONCodec | None = None

    def __repr__(self) -> str:
        return f"MessageContent(content_type={self._content_type.name})"

    @classmethod
    def from_bytes(
        cls,
        content: bytes,
        content_type: ContentTypeValue,
        json_codec: JSONCodec | None = None,
    ) -> MessageContent:
        """Create content from encoded bytes.

        Args:
            content (bytes): Encoded content.
            content_type (ContentTypeValue): Content type of the bytes.
            json_codec (JSONCodec | None): Codec used to decode
                'JSON' content on access to 'value'.

        Returns:
            MessageContent: Content object.

        """
        content_type = _convert_content_type(content_type, content)
        content = bytes(content)
        obj = cls(content, ContentType.RAW)
        obj._content_type = content_type
        obj._json_codec = json_codec
        if content_type != ContentType.RAW:
            obj._value = _NOT_SET
        return obj

    @property
    def content_type(self) -> ContentType:
        return self._content_type

    @property
    def value(self) -> Any:
        """Decoded value of the content.

        Bytes for 'RAW' content. 'JSON' content received from socket is
            decoded on first access.

        Raises:
            Exception: Decoding of received content failed.

        """
        if self._value is _NOT_SET:
            self._value = self.decode()
        return self._value

    def decode(self, json_codec: JSONCodec | None = None) -> Any:
        """Decode content bytes, optionally with a custom codec.

        Result is not cached, use 'value' to get the cached value.

        Args:
            json_codec (JSONCodec | None): Codec to use for 'JSON'
                content. Codec of the connection is used if not passed.

        Returns:
            Any: Decoded value.

        """
        content = self.to_bytes()
        if self._content_type == ContentType.RAW:
            return content
        if json_codec is None:
            json_codec = self._json_codec or DEFAULT_JSON_CODEC
        return json_codec.decode(content)

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        """Encoded content.

        Args:
            json_codec (JSONCodec | None): Codec used to encode
                'JSON' value if is not encoded yet.

        Returns:
            bytes: Encoded content.

        """
        if self._content is None:
            if json_codec is None:
                json_codec = self._json_codec or DEFAULT_JSON_CODEC
            self._content = json_codec.encode(self._value)
            self._json_codec = json_codec
        return self._content


def _to_message_content(
    value: Any,
    content_type: ContentTypeValue | None,
) -> MessageContent:
    if not isinstance(value, MessageContent):
        return MessageContent(value, content_type)

    if (
        content_type is not None
        and _convert_content_type(content_type, None) != value.content_type
    ):
        raise ValueError(
            "Content type does not match content type of"
            " passed 'MessageContent'."
        )
    return value


def _content_from_socket(
    sock: socket.socket,
    content_type: ContentType,
    json_codec: JSONCodec | None,
) -> MessageContent | None:
    content = read_pages_from_socket(sock)
    if content is None:
        return None
    return MessageContent.from_bytes(content, content_type, json_codec)


class Message:
    """Base class for IPC messages."""

    def __init__(self, msg_type: MessageType):
        self.type = msg_type

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        """Serialize the message to bytes.

        Args:
            json_codec (JSONCodec | None): Codec used to encode 'JSON'
                content.

        """
        return struct.pack(">H", self.type.value)


class HelloMessage(Message):
    """Session negotiation message."""

    def __init__(
        self,
        session_token: str,
        version: str = "1.0",
        session_id: str = "",
    ):
        super().__init__(MessageType.HELLO)
        self.session_token = session_token
        self.version = version
        self.session_id = session_id

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        output = bytearray()
        output.extend(super().to_bytes(json_codec))
        output.extend(strings_to_bytes(
            self.session_token,
            self.version,
            self.session_id,
        ))
        return bytes(output)

    @classmethod
    def from_socket(cls, sock: socket.socket):
        output = strings_from_sock(sock)
        if output is None:
            return None

        return cls(*output)


class HelloAckMessage(Message):
    """Acknowledgement of session."""

    def __init__(self, session_id: str):
        super().__init__(MessageType.HELLO_ACK)
        self.session_id = session_id

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        output = bytearray()
        output.extend(super().to_bytes(json_codec))
        output.extend(strings_to_bytes(self.session_id))
        return bytes(output)

    @classmethod
    def from_socket(cls, sock: socket.socket) -> HelloAckMessage | None:
        output = strings_from_sock(sock)
        if output is None:
            return None

        return cls(*output)


def read_pages_from_socket(sock: socket.socket) -> bytes | None:
    """Read content from socket in pages."""
    pages_len_b = _recv_exact(sock, 8)
    if pages_len_b is None:
        return None
    pages_len, = struct.unpack(">Q", pages_len_b)
    value = bytearray()
    for _ in range(pages_len):
        page_len_b = _recv_exact(sock, 8)
        if page_len_b is None:
            return None
        page_len, = struct.unpack(">Q", page_len_b)

        page_b = _recv_exact(sock, page_len)
        if page_b is None:
            return None
        value.extend(page_b)
    return bytes(value)


class RequestMessage(Message):
    """Request message sent to the other side of connection.

    Args:
        channel (str): Channel name.
        method (str): Method name.
        params (Any): Parameters of the request. A JSON serializable
            value, bytes or 'MessageContent'. Empty dict is used
            for 'JSON' content if not passed.
        request_id (str | None): Request id, generated if not passed.
        content_type (ContentTypeValue | None): Content type of params.
            Guessed from params if not passed.

    """

    def __init__(
        self,
        channel: str,
        method: str,
        params: Any = None,
        request_id: str | None = None,
        content_type: ContentTypeValue | None = None,
    ) -> None:
        if request_id is None:
            request_id = uuid.uuid4().hex

        if (
            params is None
            and _convert_content_type(content_type, None) == ContentType.JSON
        ):
            params = {}

        self.id: str = request_id
        self.channel: str = channel
        self.method: str = method
        self.content: MessageContent = _to_message_content(
            params, content_type
        )

        super().__init__(MessageType.REQUEST)

    def __str__(self) -> str:
        return (
            f"RequestMessage(id={self.id}, channel={self.channel},"
            f" method={self.method},"
            f" content_type={self.content_type.name})"
        )

    @property
    def params(self) -> Any:
        """Decoded parameters, bytes for 'RAW' content."""
        return self.content.value

    @property
    def content_type(self) -> ContentType:
        return self.content.content_type

    def get_content_type(self) -> ContentType:
        """Return the content type of the message."""
        return self.content.content_type

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        output = bytearray()
        output.extend(super().to_bytes(json_codec))
        output.extend(struct.pack(">H", self.content_type.value))
        output.extend(strings_to_bytes(
            self.id, self.channel, self.method
        ))
        output.extend(content_to_pages(self.content.to_bytes(json_codec)))
        return bytes(output)

    @classmethod
    def from_socket(
        cls,
        sock: socket.socket,
        json_codec: JSONCodec | None = None,
    ) -> RequestMessage | None:
        """Read request message from socket.

        Content is decoded on first access to 'params'.

        """
        content_type = ContentType.from_socket(sock)
        if content_type is None:
            return None

        output = strings_from_sock(sock)
        if output is None:
            return None

        request_id, channel, method = output
        content = _content_from_socket(sock, content_type, json_codec)
        if content is None:
            return None

        return cls(channel, method, params=content, request_id=request_id)


class ResponseMessage(Message):
    """Response message to a request.

    Args:
        request_id (str): Id of request to which the response belongs.
        ok (bool): Request was processed successfully.
        result (Any): Result of the request. A JSON serializable value,
            bytes or 'MessageContent'.
        error (str | None): Error message.
        content_type (ContentTypeValue | None): Content type of result.
            Guessed from result if not passed.

    """

    def __init__(
        self,
        request_id: str,
        ok: bool = True,
        result: Any = None,
        error: str | None = None,
        content_type: ContentTypeValue | None = None,
    ) -> None:
        if error is None:
            error = ""
        self.request_id = request_id
        self.ok = ok
        self.content: MessageContent = _to_message_content(
            result, content_type
        )
        self.error = error

        super().__init__(MessageType.RESPONSE)

    def __str__(self) -> str:
        return (
            f"ResponseMessage(request_id={self.request_id}, ok={self.ok},"
            f" content_type={self.content_type.name}, error={self.error})"
        )

    @property
    def result(self) -> Any:
        """Decoded result, bytes for 'RAW' content."""
        return self.content.value

    @property
    def content_type(self) -> ContentType:
        return self.content.content_type

    def get_content_type(self) -> ContentType:
        """Return the content type of the message."""
        return self.content.content_type

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        output = bytearray()
        output.extend(super().to_bytes(json_codec))
        output.extend(struct.pack(">H", self.content_type.value))
        output.extend(struct.pack("?", self.ok))
        output.extend(strings_to_bytes(
            self.request_id, self.error
        ))
        output.extend(content_to_pages(self.content.to_bytes(json_codec)))
        return bytes(output)

    @classmethod
    def from_socket(
        cls,
        sock: socket.socket,
        json_codec: JSONCodec | None = None,
    ) -> ResponseMessage | None:
        """Read response message from socket.

        Content is decoded on first access to 'result'.

        """
        content_type = ContentType.from_socket(sock)
        if content_type is None:
            return None

        ok_b = _recv_exact(sock, 1)
        if ok_b is None:
            return None
        ok, = struct.unpack("?", ok_b)

        output = strings_from_sock(sock)
        if output is None:
            return None

        request_id, error = output
        content = _content_from_socket(sock, content_type, json_codec)
        if content is None:
            return None

        return cls(request_id, ok=ok, error=error, result=content)


class PingMessage(Message):
    """Keep-alive ping message."""

    def __init__(self):
        super().__init__(MessageType.PING)


class PongMessage(Message):
    """Keep-alive pong message."""

    def __init__(self):
        super().__init__(MessageType.PONG)


class ErrorMessage(Message):
    """Error message."""

    def __init__(self, error: str):
        super().__init__(MessageType.ERROR)
        self.error = error

    def to_bytes(self, json_codec: JSONCodec | None = None) -> bytes:
        content = super().to_bytes(json_codec)
        content += strings_to_bytes(self.error)
        return content

    @classmethod
    def from_socket(cls, sock: socket.socket):
        output = strings_from_sock(sock)
        if output is None:
            return None
        return cls(*output)


def read_message_from_socket(
    sock: socket.socket,
    json_codec: JSONCodec | None = None,
) -> Message | None:
    """Read one full message from socket.

    Args:
        sock (socket.socket): Socket to read from.
        json_codec (JSONCodec | None): Codec used to decode 'JSON'
            content of request and response messages.

    Returns:
        Message | None: Message or None if connection was closed.

    """
    msg_type = MessageType.from_socket(sock)
    if msg_type is None:
        return None

    if msg_type == MessageType.PING:
        return PingMessage()

    if msg_type == MessageType.PONG:
        return PongMessage()

    if msg_type == MessageType.HELLO:
        return HelloMessage.from_socket(sock)

    if msg_type == MessageType.HELLO_ACK:
        return HelloAckMessage.from_socket(sock)

    if msg_type == MessageType.REQUEST:
        return RequestMessage.from_socket(sock, json_codec)

    if msg_type == MessageType.RESPONSE:
        return ResponseMessage.from_socket(sock, json_codec)

    if msg_type == MessageType.ERROR:
        return ErrorMessage.from_socket(sock)

    raise ValueError(f"Unknown message type: {msg_type}")
