from __future__ import annotations

import atexit
import contextlib
import copy
import functools
import datetime
import getpass
import inspect
import logging
import queue
from logging.handlers import (
    QueueHandler,
    TimedRotatingFileHandler,
)
import os
import platform
import secrets
import socket
import string
import sys
import time
import threading
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Any, Callable, Mapping, TextIO, TypeVar
import warnings

from .local_settings import get_launcher_local_dir

from .env_tools import env_value_to_bool


# Oldest 'structlog' version this module works with, it uses some of its
#   non-public names, e.g. 'structlog.dev._plain_styles'
MIN_STRUCTLOG_VERSION = (25, 5)


def _is_structlog_version_supported(version: str) -> bool:
    """Whether 'structlog' of 'version' is supported.

    Only major and minor version are compared, e.g. '25.5.0.dev1' is
    handled as '25.5'.

    Args:
        version (str): Version of 'structlog', e.g. '25.5.0'.

    Returns:
        bool: Version is supported. Unknown version is not supported.

    """
    try:
        major, minor = (int(part) for part in version.split(".")[:2])
    except ValueError:
        return False
    return (major, minor) >= MIN_STRUCTLOG_VERSION


try:
    import structlog

    # Version is resolved from package metadata, missing metadata
    #   raises 'PackageNotFoundError', a subclass of 'ImportError'
    if not _is_structlog_version_supported(structlog.__version__):
        raise ImportError(
            f"'structlog' {structlog.__version__} is not supported."
        )
except ImportError:
    # Older AYON launcher or dependency package without 'structlog', or
    #   'structlog' older than 'MIN_STRUCTLOG_VERSION' was imported
    #   instead, e.g. from site-packages of a host application.
    # Logging falls back to standard library 'logging' without structured
    #   fields, log file and Vector delivery.
    structlog = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from types import TracebackType

    from structlog.typing import EventDict, ExceptionRenderer, WrappedLogger

_F = TypeVar("_F", bound=Callable[..., Any])

# force the logger to use the same format for all log levels.
USE_STD_FMT = env_value_to_bool("AYON_USE_STD_LOG_FORMAT", default=False)


# Record attribute holding the structlog logger, method name and event
#   dict, see '_render_for_stdlib' and '_EventDictProcessorFormatter'.
# - must not be '_logger' and '_name' used by 'wrap_for_formatter', plain
#   'ProcessorFormatter' would expect the event dict in 'record.msg'
_EVENT_DICT_ATTR = "_ayon_event_dict"


def _render_for_stdlib(
        logger: logging.Logger,
        method_name: str,
        event_dict: dict[str, Any]) -> tuple[tuple[str], dict[str, Any]]:
    """Last structlog processor handing the event over to stdlib logging.

    Unlike 'ProcessorFormatter.wrap_for_formatter', which stores the event
    dict in 'record.msg', the record keeps a plain string message. Handlers
    not using AYON formatters (DCC script editors, pyblish, the publisher
    report) show the message instead of a dict repr. The event dict is
    attached to the record for '_EventDictProcessorFormatter'.

    Args:
        logger (logging.Logger): The standard library logger.
        method_name (str): The logging method name (e.g., "info", "error").
        event_dict (dict[str, Any]): The structlog event dictionary.

    Returns:
        tuple[tuple[str], dict[str, Any]]: A tuple containing
            the message tuple and keyword arguments for
            the standard library logger.

    """
    kwargs: dict[str, Any] = {
        "extra": {
            _EVENT_DICT_ATTR: (logger, method_name, event_dict),
        }
    }
    exc_info = event_dict.get("exc_info")
    if exc_info:
        # Let foreign handlers show the traceback too
        kwargs["exc_info"] = exc_info
    return (str(event_dict.get("event", "")),), kwargs


# Field of JSON records holding the message template, see
#   'render_message_template'
MESSAGE_TEMPLATE_KEY = "message_template"
# Parser of Python format strings, used for message templates
_TEMPLATE_PARSER = string.Formatter()


@functools.lru_cache(maxsize=1024)
def _parse_message_template(
    message: str,
) -> tuple[tuple[str, str | None, str | None, str | None], ...] | None:
    """Parse message as Python format string.

    Parsed templates are cached, messages logged repeatedly are parsed
    only once.

    Args:
        message (str): Message of a log record.

    Returns:
        tuple | None: Items of 'string.Formatter.parse', 'None' when
            the message is not a template, i.e. has no replacement
            field or is not a valid format string, e.g. 'Unclosed {'.

    """
    try:
        parsed = tuple(_TEMPLATE_PARSER.parse(message))
    except ValueError:
        return None
    if all(field_name is None for _, field_name, _, _ in parsed):
        return None
    return parsed


def _get_message_template(
    message: Any,
) -> tuple[tuple[str, str | None, str | None, str | None], ...] | None:
    """Parsed message template, 'None' if 'message' is not a template."""
    if not isinstance(message, str) or "{" not in message:
        return None
    return _parse_message_template(message)


def render_message_template(
    template: str, fields: Mapping[str, Any]
) -> str:
    """Render a message template with values of fields.

    Template uses Python format string syntax with named fields, e.g.
    'Published {product} v{version:03d}'. Conversions ('{name!r}') and
    format specs ('{name:>10}') are supported, '{{' and '}}' are literal
    braces.

    Unlike 'str.format', rendering never raises and each field is handled
    on its own:
        - Field without a value is kept as written, e.g. '{missing:03d}'.
        - Positional ('{}', '{0}'), attribute ('{obj.name}') and index
            ('{data[key]}') fields are kept as written, values are only
            looked up by name.
        - Value not matching its format spec is rendered by 'str'.
        - Message which is not a valid format string, e.g. 'Unclosed {',
            is returned unchanged.

    Args:
        template (str): Message template, e.g. 'Loaded {product}'.
        fields (Mapping[str, Any]): Values of fields.

    Returns:
        str: Rendered message.

    """
    parsed = _get_message_template(template)
    if parsed is None:
        return template

    parts = []
    for literal, field_name, format_spec, conversion in parsed:
        parts.append(literal)
        if field_name is None:
            continue
        if field_name not in fields:
            token = "{" + field_name
            if conversion:
                token += "!" + conversion
            if format_spec:
                token += ":" + format_spec
            parts.append(token + "}")
            continue
        value = fields[field_name]
        try:
            if conversion == "r":
                value = repr(value)
            elif conversion == "s":
                value = str(value)
            elif conversion == "a":
                value = ascii(value)
            parts.append(format(value, format_spec or ""))
        except Exception:
            try:
                parts.append(str(value))
            except Exception:
                parts.append("{" + field_name + "}")
    return "".join(parts)


def _render_message(
    logger: WrappedLogger, method_name: str, event_dict: EventDict
) -> EventDict:
    """Processor rendering the message template of the event.

    E.g. 'log.info("Loaded {product}", product="modelMain")' has message
    'Loaded modelMain', field 'product' and the template in field
    'MESSAGE_TEMPLATE_KEY', so records of the same message can be grouped.
    Message which is not a template is kept as it is, also its escaped
    braces.

    Messages with '%s' style arguments are not handled as templates.
    """
    template = event_dict.get("event")
    if (
        event_dict.get("positional_args")
        or _get_message_template(template) is None
    ):
        return event_dict
    event_dict["event"] = render_message_template(template, event_dict)
    event_dict[MESSAGE_TEMPLATE_KEY] = template
    return event_dict


# Levels of logging methods of structlog loggers, see
#   '_LevelAwareBoundLogger'
_METHOD_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "warn": logging.WARNING,
    "error": logging.ERROR,
    "exception": logging.ERROR,
    "critical": logging.CRITICAL,
    "fatal": logging.CRITICAL,
}


if structlog is not None:
    class _EventDictProcessorFormatter(structlog.stdlib.ProcessorFormatter):
        """ProcessorFormatter reading the event dict from the record.

        Counterpart of '_render_for_stdlib'. Other handlers may modify
        'record.msg' (pyblish does), the event dict is not affected.
        Records from 'wrap_for_formatter' and foreign stdlib records are
        processed as by 'ProcessorFormatter'.
        """

        def format(self, record: logging.LogRecord) -> str:
            """Format the log record, extracting the event dict if present.

            Args:
                record (logging.LogRecord): The log record to format.

            Returns:
                str: The formatted log message.

            """
            structlog_data = getattr(record, _EVENT_DICT_ATTR, None)
            if structlog_data is not None:
                logger, method_name, event_dict = structlog_data
                # Attributes are set only on the copy, see '_EVENT_DICT_ATTR'
                record = logging.makeLogRecord(record.__dict__)
                record._logger = logger
                record._name = method_name
                record.msg = event_dict
                record.args = ()
            return super().format(record)

    class _LevelAwareBoundLogger(structlog.stdlib.BoundLogger):
        """BoundLogger checking the log level before processing an event.

        'structlog.stdlib.BoundLogger' runs all processors first and leaves
        the level check to the standard library logger. A call of disabled
        level, e.g. 'log.debug' with INFO log level, then costs as much as
        an enabled one without the output, and raises when '%s' style
        arguments do not match the message, which standard library logger
        never formats for a disabled level.
        """

        def _proxy_to_logger(
            self,
            method_name: str,
            event: str | None = None,
            *event_args: Any,
            **event_kw: Any,
        ) -> Any:
            level = _METHOD_LEVELS.get(method_name)
            if level is not None and not self._logger.isEnabledFor(level):
                return None
            return super()._proxy_to_logger(
                method_name, event, *event_args, **event_kw
            )


def bind_contextvars(**kwargs: Any) -> Mapping[str, Token[Any]]:
    """Bind values to the logging context of the current thread or task.

    Does nothing when 'structlog' is not available.

    Returns:
        Mapping[str, Token[Any]]: Tokens to reset the bound values.

    """
    if structlog is None:
        return {}
    return structlog.contextvars.bind_contextvars(**kwargs)


def clear_contextvars() -> None:
    """Clear the logging context of the current thread or task.

    Does nothing when 'structlog' is not available.
    """
    if structlog is not None:
        structlog.contextvars.clear_contextvars()


def unbind_contextvars(*keys: str) -> None:
    """Remove keys from the logging context of the current thread or task.

    Does nothing when 'structlog' is not available.
    """
    if structlog is not None:
        structlog.contextvars.unbind_contextvars(*keys)


# Fields added to every record of the process, see 'set_process_context'.
#   Replaced on change, never mutated, so it can be read without the lock.
_process_context: dict[str, Any] = {}
_process_context_lock = threading.Lock()


def set_process_context(**values: Any) -> None:
    """Set fields added to every log record of the process.

    Meant for values same for the whole process, e.g. host name and
    current project, folder and task. Unlike values bound by
    'bind_contextvars', which are available only in the current thread
    or task, these are in records of all threads, e.g. of 'QThread'
    workers.

    Fields are shown in log file and Vector, not in console output.

    Args:
        **values (Any): Fields to set. Value 'None' removes the field.

    """
    global _process_context

    with _process_context_lock:
        context = dict(_process_context)
        for key, value in values.items():
            if value is None:
                context.pop(key, None)
            else:
                context[key] = value
        _process_context = context


def get_process_context() -> dict[str, Any]:
    """Fields added to every log record of the process.

    Returns:
        dict[str, Any]: Copy of the fields, see 'set_process_context'.

    """
    return dict(_process_context)


def _add_process_context(
    logger: WrappedLogger, method_name: str, event_dict: EventDict
) -> EventDict:
    for key, value in _process_context.items():
        event_dict.setdefault(key, value)
    return event_dict


def _get_level_names_mapping() -> dict[str, int]:
    """Level name to level mapping, including custom levels.

    'logging.getLevelName' is deprecated for name to level lookup.
    'logging.getLevelNamesMapping' is available since Python 3.11,
    older interpreters in DCCs fall back to the private mapping.

    Returns:
        dict[str, int]: Level name to level mapping.

    """
    getter = getattr(logging, "getLevelNamesMapping", None)
    if getter is not None:
        return getter()
    return dict(logging._nameToLevel)


def get_log_level_from_env() -> int:
    """Resolve the AYON log level from environment variables.

    'AYON_LOG_LEVEL' accepts a numeric ('10') or a named ('DEBUG') level.
    When it is not set or is invalid, enabled 'AYON_DEBUG' gives DEBUG,
    otherwise the level is INFO.

    Returns:
        int: Log level.

    """
    log_level = os.getenv("AYON_LOG_LEVEL", "").strip()
    if log_level:
        if log_level.isdigit():
            level = int(log_level)
        else:
            level = _get_level_names_mapping().get(log_level.upper(), 0)
        if level > 0:
            return level
    # AYON launcher without structured logging sets only 'AYON_DEBUG'
    #   for '--debug' argument, newer one also sets 'AYON_LOG_LEVEL'.
    if env_value_to_bool("AYON_DEBUG", default=False):
        return logging.DEBUG
    return logging.INFO


VECTOR_LOG_URL = os.getenv("AYON_VECTOR_LOG_URL", None)
LOG_FILE_ENABLED = os.getenv("AYON_LOG_TO_FILE") == "1"
try:
    LOG_FILE_RETENTION_DAYS = int(
        max(1, int(
            os.getenv("AYON_LOG_RETENTION_DAYS", "3")
        ))
    )
except ValueError:
    LOG_FILE_RETENTION_DAYS = 3
# Each process writes its own file, see '_get_log_file_path'
LOG_FILE_PREFIX = "ayon_"
LOG_FILE_EXT = ".ndjson"
# Default 'strftime' format of console timestamps, see
#   'get_console_time_format_from_env'
DEFAULT_CONSOLE_TIME_FORMAT = "%Y/%m/%d %H:%M:%S"
# Console layouts, see 'get_console_style_from_env'
CONSOLE_STYLE_AYON = "ayon"
CONSOLE_STYLE_STRUCTLOG = "structlog"


def get_console_style_from_env() -> str:
    """Resolve console layout from environment variables.

    'AYON_LOG_CONSOLE_STYLE' accepts:
        - 'ayon' (default) - log level without padding, e.g. '[info]',
            'key=value' fields of records never shown and logger name
            shown only with DEBUG log level.
        - 'structlog' - default structlog layout, padded log level,
            logger name and 'key=value' fields always shown.

    Invalid value is handled as 'ayon'.

    Returns:
        str: 'CONSOLE_STYLE_AYON' or 'CONSOLE_STYLE_STRUCTLOG'.

    """
    style = os.getenv("AYON_LOG_CONSOLE_STYLE", "").strip().lower()
    if style == CONSOLE_STYLE_STRUCTLOG:
        return CONSOLE_STYLE_STRUCTLOG
    return CONSOLE_STYLE_AYON


def get_console_time_format_from_env() -> str:
    """Resolve format of console timestamps from environment variables.

    Console timestamps are in local time. 'AYON_LOG_CONSOLE_TIME_FORMAT'
    accepts a 'strftime' format, e.g. '%H:%M:%S.%f'. Defaults to
    'DEFAULT_CONSOLE_TIME_FORMAT' when it is not set or is invalid.
    JSON output for log file and Vector always uses ISO 8601 in UTC.

    Returns:
        str: Format of console timestamps.

    """
    time_format = os.getenv("AYON_LOG_CONSOLE_TIME_FORMAT", "")
    if not time_format:
        return DEFAULT_CONSOLE_TIME_FORMAT
    try:
        # Invalid directives raise 'ValueError' on some platforms
        datetime.datetime.now().strftime(time_format)
    except ValueError:
        return DEFAULT_CONSOLE_TIME_FORMAT
    return time_format


def _create_console_timestamper(time_format: str) -> Callable:
    """Processor replacing 'timestamp' with local time in 'time_format'.

    Shared processors add ISO timestamp in UTC used by JSON output. Console
    shows time of the log record instead. Must run before
    'ProcessorFormatter.remove_processors_meta' removes the record.

    Args:
        time_format (str): 'strftime' format of the timestamp.

    Returns:
        Callable: structlog processor.

    """
    def _format_timestamp(
        logger: WrappedLogger, method_name: str, event_dict: EventDict
    ) -> EventDict:
        record = event_dict.get("_record")
        if record is not None:
            event_dict["timestamp"] = datetime.datetime.fromtimestamp(
                record.created
            ).strftime(time_format)
        return event_dict

    return _format_timestamp


def _get_log_file_path(log_dir: str) -> str:
    """Log file path unique for the current process.

    Multiple AYON processes (tray, hosts, publish jobs) log at the same
    time. They must not share one file: writes would interleave and
    rotation of a shared file fails on Windows when another process has
    the file open.
    """
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    return os.path.join(
        log_dir,
        f"{LOG_FILE_PREFIX}{timestamp}_{os.getpid()}{LOG_FILE_EXT}"
    )


def _remove_old_log_files(log_dir: str, retention_days: int) -> None:
    """Remove AYON log files not modified within retention period.

    Includes files of other processes, and rotated files of this one.
    """
    threshold = time.time() - (retention_days * 24 * 60 * 60)
    try:
        filenames = os.listdir(log_dir)
    except OSError:
        return
    for filename in filenames:
        if (
            not filename.startswith(LOG_FILE_PREFIX)
            or LOG_FILE_EXT not in filename
        ):
            continue
        path = os.path.join(log_dir, filename)
        try:
            if os.path.getmtime(path) < threshold:
                os.remove(path)
        except OSError:
            # Removed meanwhile or still open by other process on Windows
            pass


# Max records buffered for Vector delivery. Beyond this, new records are
# dropped rather than growing memory unbounded during an outage.
VECTOR_QUEUE_MAX_SIZE = 10_000
# Max records sent to Vector in one request.
VECTOR_BATCH_SIZE = 500
# Max seconds a record waits for more records to be batched with it.
VECTOR_FLUSH_INTERVAL = 1.0
# Consecutive send failures after which the circuit opens (stop trying
# HTTP calls for a while, just drop records fast).
VECTOR_FAILURE_THRESHOLD = 5
# How long the circuit stays open once tripped.
VECTOR_CIRCUIT_COOLDOWN = 30.0
# Minimum time between "records are being dropped" warnings, to avoid
# flooding the console/log file during a prolonged outage.
VECTOR_WARN_INTERVAL = 30.0
# Logger for problems of Vector delivery. Its records are not sent to
# Vector, see '_DroppingQueueHandler'.
_VECTOR_LOGGER_NAME = "ayon.vector_log"
# Name of thread sending records to Vector. Records logged in it are not
#   sent to Vector, see '_DroppingQueueHandler'.
_VECTOR_THREAD_NAME = "AYONVectorSender"
# Attribute marking handlers writing structured records (log file, Vector),
#   see 'Logger.get_structured_handlers'. Other packages configuring
#   logging (e.g. 'ayon_common' in ayon-launcher) should set it on their
#   handlers too.
STRUCTURED_HANDLER_ATTR = "ayon_structured_handler"


class _RateLimitedLogger:
    """Log a warning at most once per 'interval' seconds.

    Used in logging to vector to prevent flooding the log
    with repeated warnings when there is vector delivery failure.

    """
    def __init__(self, logger: logging.Logger, interval: float) -> None:
        self._logger = logger
        self._interval = interval
        # Not '0.0', 'time.monotonic' may be lower than 'interval' shortly
        #   after boot and the first warning would be suppressed.
        self._last_emit: float | None = None

    def warning(self, msg: str, *args: Any) -> None:
        """Log a warning message if the rate limit allows.

        Args:
            msg (str): The warning message.
            *args (Any): Positional arguments for the log message.

        Returns:
            None

        """
        now = time.monotonic()
        if (
            self._last_emit is not None
            and now - self._last_emit < self._interval
        ):
            return
        self._last_emit = now
        # Only positional arguments - the wrapped logger is a plain
        #   stdlib logger which raises 'TypeError' on unknown kwargs.
        self._logger.warning(msg, *args)


_vector_warn_logger = _RateLimitedLogger(
    logging.getLogger(_VECTOR_LOGGER_NAME), VECTOR_WARN_INTERVAL
)


class _DroppingQueueHandler(QueueHandler):
    """QueueHandler rendering records for Vector, dropping on overflow.

    Records are rendered with the handler's formatter in the logging
    thread and the resulting JSON string is queued. Rendering in the
    sender thread instead would race with other handlers mutating the
    shared record (e.g. pyblish's 'MessageHandler' replaces 'record.msg')
    and with later changes of mutable log arguments.

    Records about Vector delivery itself are not queued, they would only
    add load to an endpoint that is already failing. Records logged in
    the sender thread are not queued either, e.g. 'urllib3' logs each
    request to Vector. Each sent batch would cause another record to send.
    """

    def __init__(self, log_queue: queue.Queue[str | None]) -> None:
        super().__init__(log_queue)
        self.addFilter(self._filter_vector_records)

    @staticmethod
    def _filter_vector_records(record: logging.LogRecord) -> bool:
        return (
            record.name != _VECTOR_LOGGER_NAME
            and record.threadName != _VECTOR_THREAD_NAME
        )

    def prepare(self, record: logging.LogRecord) -> str:
        return self.format(record)

    def enqueue(self, record: logging.LogRecord) -> None:
        # handle full queue gracefully by dropping
        # the record instead of raising.
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            _vector_warn_logger.warning(
                "Vector log queue is full, dropping log records."
            )


class VectorHTTPSender:
    """Send rendered log records from a queue to a Vector HTTP source.

    A daemon thread collects up to 'batch_size' records, or what arrived
    within 'flush_interval' seconds, and sends them as one JSON array per
    request. Vector's 'json' decoding creates one event per array item.

    A circuit breaker stops sending for 'cooldown' seconds after
    'failure_threshold' consecutive failed requests. Records are dropped
    meanwhile so a dead endpoint cannot slow down the process.

    Failed requests are not repeated, except for a temporary error
    response of the endpoint. The next batch is the next attempt.

    'None' in the queue is the stop sentinel, see 'stop'.
    """

    def __init__(
        self,
        url: str,
        log_queue: queue.Queue[str | None],
        batch_size: int = VECTOR_BATCH_SIZE,
        flush_interval: float = VECTOR_FLUSH_INTERVAL,
        failure_threshold: int = VECTOR_FAILURE_THRESHOLD,
        cooldown: float = VECTOR_CIRCUIT_COOLDOWN,
    ) -> None:
        self._url = url
        self._queue = log_queue
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._failure_threshold = failure_threshold
        self._cooldown = cooldown
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._thread: threading.Thread | None = None
        # 'stop' was called, see '_send'
        self._stopping = False
        self._gave_up = False

        # Import only when Vector is used, to not slow down import of
        #   'ayon_core.lib' in every process.
        import requests
        import requests.adapters
        import urllib3.util

        # Reuse a single session so repeated POSTs reuse pooled
        # connections instead of opening a new one per request.
        self._session = requests.Session()
        # Only temporary error responses are retried. Connection and read
        #   errors are not: an unreachable endpoint rarely recovers within
        #   the backoff, each attempt waits for the timeout again, and
        #   a batch whose response was not read would be sent twice.
        retry = urllib3.util.Retry(
            total=2,
            connect=0,
            read=0,
            backoff_factor=0.3,
            status_forcelist=(502, 503, 504),
            allowed_methods=("POST",),
        )
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=1, pool_maxsize=1, max_retries=retry
        )
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def start(self) -> None:
        self._stopping = False
        self._gave_up = False
        self._thread = threading.Thread(
            target=self._run, name=_VECTOR_THREAD_NAME, daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Send records remaining in the queue and stop the thread.

        Called on exit of the process. Remaining records are dropped
        after the first failed request, an unreachable endpoint must
        not delay the exit by an attempt for each remaining batch.
        """
        if self._thread is None:
            return
        self._stopping = True
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            pass
        self._thread.join(timeout)
        self._thread = None
        self._session.close()

    def reset_after_fork(self) -> None:
        """Forget the sender thread in a child process created by fork.

        Only the forking thread exists in the child, 'stop' would wait for
        the sender thread and put to a queue nobody reads.
        """
        self._thread = None

    def _run(self) -> None:
        stop = False
        while not stop:
            item = self._queue.get()
            if item is None:
                break
            batch = [item]
            deadline = time.monotonic() + self._flush_interval
            while len(batch) < self._batch_size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    item = self._queue.get(timeout=remaining)
                except queue.Empty:
                    break
                if item is None:
                    stop = True
                    break
                batch.append(item)
            self._send(batch)

    def _send(self, batch: list[str]) -> None:
        now = time.monotonic()
        if now < self._circuit_open_until:
            # Circuit is open - skip the HTTP attempt entirely so a dead
            # Vector endpoint cannot slow down the sender thread.
            return
        if self._gave_up:
            return
        try:
            response = self._session.post(
                self._url,
                data="[{}]".format(",".join(batch)).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=(0.3, 2.0),
            )
            response.raise_for_status()
        except Exception:
            if self._stopping:
                # Process is exiting, see 'stop'
                self._gave_up = True
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._circuit_open_until = now + self._cooldown
                self._consecutive_failures = 0
                _vector_warn_logger.warning(
                    "Vector endpoint unreachable, pausing log delivery"
                    " for %s seconds.",
                    self._cooldown,
                )
            else:
                # Rate-limit warnings in case of Vector outage.
                _vector_warn_logger.warning(
                    "Failed to send %s log records to Vector.", len(batch)
                )
        else:
            self._consecutive_failures = 0


# Sender of this process, see 'Logger._configure_logger'
_vector_sender: VectorHTTPSender | None = None


def _disable_vector_after_fork(
    queue_handler: logging.Handler, vector_sender: VectorHTTPSender
) -> None:
    """Disable Vector delivery in a child process created by 'os.fork'.

    The sender thread does not exist in the child, records would only
    fill the queue. The queue lock is also copied in the state of the
    fork, if the sender thread held it, logging would block forever.
    """
    global _vector_sender

    logging.getLogger().removeHandler(queue_handler)
    # Must not be added back by 'Logger.ensure_handlers'
    if queue_handler in Logger._structured_handlers:
        Logger._structured_handlers.remove(queue_handler)
    vector_sender.reset_after_fork()
    _vector_sender = None


def _is_running_from_sources() -> bool:
    """AYON launcher runs from sources, not from a build.

    Same check as 'ayon_info.is_running_from_build', which can't be
    imported here because of an import cycle.


    Returns:
        bool: True if running from sources, False otherwise.

    """
    executable = os.environ.get("AYON_EXECUTABLE") or sys.executable
    return "python" in os.path.basename(executable).lower()


def _get_console_exception_formatter(colors: bool) -> ExceptionRenderer:
    """Exception formatter for console output.

    Rich tracebacks are used only when running from sources. Builds use
    plain tracebacks. Locals are never shown, they may hold large or
    sensitive values (e.g. credentials).

    Returns:
        ExceptionRenderer: The exception formatter for console output.

    """
    if structlog is None:
        raise RuntimeError("Console exception formatter requires 'structlog'.")
    if _is_running_from_sources():
        try:
            import rich  # noqa: F401
        except ImportError:
            pass
        else:
            return structlog.dev.RichTracebackFormatter(
                color_system="truecolor" if colors else None,  # ty: ignore[invalid-argument-type]
                show_locals=False,
            )
    return structlog.dev.plain_traceback


if structlog is not None:
    class _LevelColumnFormatter(structlog.dev.LogLevelColumnFormatter):
        """Format a log level with styled brackets, e.g. '[debug]'.

        Unlike structlog the brackets have the style of the level too.
        """

        def __call__(self, key: str, value: object) -> str:
            level = str(value)
            style = (
                ""
                if self.level_styles is None
                else self.level_styles.get(level, "")
            )
            reset = self.reset_style if style else ""
            return f"{style}[{level:<{self.width}}]{reset}"

    def _hide_column(key: str, value: object) -> str:
        """Column formatter hiding the value, see '_ConsoleRenderer'."""
        return ""

    class _ConsoleRenderer(structlog.dev.ConsoleRenderer):
        """ConsoleRenderer not initializing colorama on Windows.

        'colorama.init()' replaces 'sys.stdout' and 'sys.stderr' of the
        whole process, which breaks hosts redirecting them. Whether the
        stream supports colors is resolved by '_StderrHandler' instead.

        Log levels use AYON colors, see '_LEVEL_STYLES'.

        Args:
            compact_level (bool): Log level is not padded, e.g. '[info]'
                instead of '[info     ]'.
            show_key_values (bool): Show additional fields of the event
                as 'key=value' pairs.
            show_logger_name (bool): Show name of the logger.
            *args (Any): Arguments of 'ConsoleRenderer'.
            **kwargs (Any): Keyword arguments of 'ConsoleRenderer'.

        """

        def __init__(
            self,
            *args: Any,
            compact_level: bool = False,
            show_key_values: bool = True,
            show_logger_name: bool = True,
            **kwargs: Any,
        ) -> None:
            # Used by '_configure_columns' called in '__init__' of base
            #   class
            self._compact_level = compact_level
            self._show_key_values = show_key_values
            self._show_logger_name = show_logger_name
            super().__init__(*args, **kwargs)

        _PLAIN_STYLES = structlog.dev._plain_styles
        # ANSI 256-color styles of log levels, 'exception' is logged
        #   as error. Muted colors matching the terminal output of AYON
        #   before structlog, readable on dark backgrounds
        _LEVEL_STYLES = {
            "critical": "\x1b[38;5;202m",  # orangered2
            "exception": "\x1b[38;5;209m",  # salmon1
            "error": "\x1b[38;5;209m",  # salmon1
            "warn": "\x1b[38;5;178m",  # goldenrod
            "warning": "\x1b[38;5;178m",  # goldenrod
            "info": "\x1b[38;5;110m",  # lightskyblue3
            "debug": "\x1b[38;5;244m",  # grey
            "notset": "",
        }

        # Muted colors replacing structlog's default blue and magenta
        #   which are harsh on dark backgrounds, keys keep cyan of the
        #   terminal theme
        _COLORFUL_STYLES = structlog.dev.ColumnStyles(
            reset="\x1b[0m",
            bright="\x1b[1m",
            level_critical=_LEVEL_STYLES["critical"],
            level_exception=_LEVEL_STYLES["exception"],
            level_error=_LEVEL_STYLES["error"],
            level_warn=_LEVEL_STYLES["warning"],
            level_info=_LEVEL_STYLES["info"],
            level_debug=_LEVEL_STYLES["debug"],
            level_notset="",
            timestamp="\x1b[38;5;242m",  # dark grey
            logger_name="\x1b[38;5;79m",  # aquamarine3
            kv_key="\x1b[36m",  # cyan of the terminal theme
            kv_value="\x1b[38;5;222m",  # lightgoldenrod2
        )

        @classmethod
        def get_default_column_styles(
            cls, colors: bool, force_colors: bool = False
        ) -> structlog.dev.ColumnStyles:
            if colors:
                return cls._COLORFUL_STYLES
            return cls._PLAIN_STYLES

        @staticmethod
        def get_default_level_styles(colors: bool = True) -> dict[str, str]:
            if colors:
                return dict(_ConsoleRenderer._LEVEL_STYLES)
            return dict.fromkeys(_ConsoleRenderer._LEVEL_STYLES, "")

        def _configure_columns(self) -> None:
            # Called by structlog whenever styles change, columns of the
            #   base class are adjusted
            super()._configure_columns()
            if not self._show_key_values:
                # Fields without own column, exceptions are rendered
                #   separately
                self._default_column_formatter = _hide_column

            columns = []
            for column in self._columns:
                formatter = column.formatter
                if (
                    not self._show_logger_name
                    and column.key in ("logger", "logger_name")
                ):
                    column = structlog.dev.Column(column.key, _hide_column)
                elif (
                    column.key == "level"
                    and isinstance(
                        formatter, structlog.dev.LogLevelColumnFormatter
                    )
                ):
                    column = structlog.dev.Column(
                        column.key,
                        _LevelColumnFormatter(
                            formatter.level_styles,
                            reset_style=formatter.reset_style,
                            width=0 if self._compact_level else None,
                        ),
                    )
                columns.append(column)
            self._columns = columns


class _PlainFormatter(logging.Formatter):
    """Console formatter used when 'structlog' is not available."""

    FORMAT = (
        "%(asctime)s %(levelname)8s [%(name)s]  %(funcName)s: %(message)s"
    )

    def __init__(
        self, time_format: str = DEFAULT_CONSOLE_TIME_FORMAT
    ) -> None:
        super().__init__(self.FORMAT)
        self._time_format = time_format

    def formatTime(
        self, record: logging.LogRecord, datefmt: str | None = None
    ) -> str:
        return datetime.datetime.fromtimestamp(record.created).strftime(
            self._time_format
        )


# Console mode flag enabling ANSI escape sequences on Windows
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


@functools.lru_cache(maxsize=None)
def _enable_windows_ansi(fileno: int) -> bool:
    """Enable ANSI escape sequences in Windows console of 'fileno'.

    Returns:
        bool: The console supports ANSI escape sequences.

    """
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = msvcrt.get_osfhandle(fileno)  # type: ignore[attr-defined]
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if mode.value & _ENABLE_VIRTUAL_TERMINAL_PROCESSING:
            return True
        return bool(kernel32.SetConsoleMode(
            handle, mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
        ))
    except Exception:
        return False


def _stream_supports_colors(stream: Any) -> bool:
    """Stream is a terminal able to show ANSI colors.

    'NO_COLOR' and 'FORCE_COLOR' environment variables have precedence,
    see https://no-color.org and https://force-color.org.
    """
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    try:
        if not stream.isatty():
            return False
        if sys.platform == "win32":
            return _enable_windows_ansi(stream.fileno())
    except (AttributeError, ValueError, OSError):
        # Replaced streams may not implement 'isatty' or 'fileno'
        return False
    return os.environ.get("TERM") != "dumb"


class _StderrHandler(logging.StreamHandler):
    """StreamHandler writing to the current 'sys.stderr'.

    Hosts and AYON tools replace 'sys.stderr' after logging is configured.
    'logging.StreamHandler' would keep writing to the stream it received
    on creation. Same approach as stdlib 'logging._StderrHandler'.

    Logs go to stderr so stdout of AYON CLI commands stays usable for
    their output.

    Records are formatted with 'color_formatter' when the current stream
    supports colors, otherwise with the handler's formatter.
    """

    def __init__(
        self,
        level: int | str = logging.NOTSET,
        color_formatter: logging.Formatter | None = None,
    ) -> None:
        logging.Handler.__init__(self, level)
        self.color_formatter = color_formatter

    @property
    def stream(self) -> TextIO:
        return sys.stderr

    def format(self, record: logging.LogRecord) -> str:
        if (
            self.color_formatter is not None
            and _stream_supports_colors(sys.stderr)
        ):
            return self.color_formatter.format(record)
        return super().format(record)

    def emit(self, record: logging.LogRecord) -> None:
        stream = sys.stderr
        # 'sys.stderr' is None in GUI processes without console
        if stream is None:
            return
        try:
            msg = self.format(record) + self.terminator
            try:
                stream.write(msg)
            except UnicodeEncodeError:
                # Stream encoding can't represent some characters, e.g.
                #   non-latin names on a 'cp1252' Windows console.
                encoding = getattr(stream, "encoding", None) or "ascii"
                stream.write(
                    msg.encode(encoding, "backslashreplace").decode(encoding)
                )
            self.flush()
        except RecursionError:
            raise
        except Exception:
            # Logging must never break the caller. Some hosts replace
            # 'sys.stdout' and 'sys.stderr' with streams that raise when
            # written to from a non-main thread, in which case reporting
            # the error through 'handleError' fails as well.
            try:
                self.handleError(record)
            except Exception:
                pass

    def formatTime(
        self, record: logging.LogRecord, datefmt: str | None = None
    ) -> str:
        return (
            datetime.datetime.fromtimestamp(record.created)
            .astimezone(datetime.timezone.utc)
            .isoformat(timespec="milliseconds")
        )


def _has_explicit_level(name: str) -> bool:
    """Level is set on the logger or on one of its parents below root.

    Looks to the logger registry directly, 'logging.getLogger' would
    acquire the logging module lock for each record.

    Args:
        name (str): Name of the logger.

    Returns:
        bool: Level of the logger does not come from the root logger.

    """
    logger = logging.Logger.manager.loggerDict.get(name)
    if not isinstance(logger, logging.Logger):
        return False
    while logger is not None and logger is not logging.root:
        if logger.level != logging.NOTSET:
            return True
        logger = logger.parent
    return False


class _AyonLevelFilter(logging.Filter):
    """Apply AYON log level to records of loggers without own level.

    Loggers without a level use the level of the root logger. It belongs
    to the host application and pyblish sets it to DEBUG while a publish
    plugin is processed, see 'pyblish.plugin.logger'. Without this filter
    debug records of all libraries (e.g. 'urllib3') would be sent to log
    file and Vector during publishing.

    Pyblish also sets DEBUG level on logger of every plugin when the plugin
    class is created, see 'pyblish.plugin.append_logger', the AYON level
    is applied to pyblish loggers too.

    Level set on any other logger, or on its parent, is respected, e.g.
    DEBUG level set on a single logger to debug it. Loggers from
    'Logger.get_logger' are children of the 'AYON' logger with the AYON
    level.

    Used only by log file and Vector handlers. Console shows all plugin
    records, including DEBUG, e.g. in output of farm publish jobs.
    """

    def __init__(self, level: int) -> None:
        super().__init__()
        self._level = level

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= self._level:
            return True
        if record.name == "pyblish" or record.name.startswith("pyblish."):
            return False
        return _has_explicit_level(record.name)


def _console_handler_enabled() -> bool:
    """AYON console handler should be added to the root logger.

    'AYON_LOG_CONSOLE' set to '1' or '0' forces it on or off. When not set,
    the console handler is added only if the root logger has no handlers.
    Host applications (e.g. Maya script editor) attach their own handler
    to the root logger, AYON records propagate to it and a second console
    handler would show them twice.

    Returns:
        bool: Console handler should be added.

    """
    value = os.getenv("AYON_LOG_CONSOLE", "").strip()
    if value:
        return env_value_to_bool(value=value, default=True)
    return all(
        isinstance(handler, logging.NullHandler)
        for handler in logging.getLogger().handlers
    )


def _deprecated_getter(
    func: Callable[[type[Logger], str], Any],
) -> Callable[[type[Logger], str | None], Any]:
    def _get_logger_deprecate(
        cls: type[Logger], name: str | None = None
    ) -> Any:
        # Empty name would return the root logger, it can't be reparented
        #   under the 'AYON' logger, which is its child
        if not name:
            warnings.warn(
                "DEPRECATION: 'Logger.get_logger' without passed name is"
                " deprecated and will be removed in future versions.",
                stacklevel=2,
            )
            name = "__main__"
        return func(cls, name)
    return _get_logger_deprecate


class Logger:
    # Is static class initialized
    initialized = False
    # Handlers were added to root logger, see '_configure_logger'
    _logging_configured = False
    _init_lock = threading.Lock()
    _root_logger: logging.Logger | None = None
    # Log file and Vector handlers added to root logger, see
    #   '_configure_logger' and 'ensure_handlers'
    _structured_handlers: list[logging.Handler] = []

    # Logging level - AYON_LOG_LEVEL
    log_level: int | None = None

    # Data same for all record documents
    process_data: dict[str, str] | None = None
    # Cached process name or ability to set different process name
    _process_name: str | None = None

    @classmethod
    @_deprecated_getter
    def get_logger(cls, name: str) -> Any:
        """Get a logger by name, initializing the logging system if necessary.

        Reparent the underlying stdlib logger under the "AYON" root so
        its effective level/propagation is controlled from one place,
        regardless of where the logger's dotted name places it in the
        stdlib logger hierarchy.

        Args:
            name (str): The name of the logger to retrieve.

        Returns:
            structlog.stdlib.BoundLogger | logging.Logger: The logger
                associated with the given name. Standard library logger
                when 'structlog' is not available.

        """
        if not cls.initialized:
            cls.initialize()

        logger = logging.getLogger(name)
        if logger is not cls._root_logger:
            logger.parent = cls._root_logger

        if structlog is None:
            return logger
        return structlog.get_logger(name)

    @classmethod
    def get_root_logger(cls) -> logging.Logger:
        if not cls.initialized:
            cls.initialize()
        return cls._root_logger  # type: ignore[invalid-return-type, return-value]

    @classmethod
    def initialize(cls) -> None:
        # TODO update already created loggers on re-initialization
        if cls.initialized:
            return

        with cls._init_lock:
            if cls.initialized:
                return
            cls._initialize()

    @classmethod
    def _initialize(cls) -> None:
        # Change initialization state to prevent runtime changes
        # if is executed during runtime
        cls.initialized = False
        cls._configure_logger()

        cls.log_level = get_log_level_from_env()
        root_logger = logging.getLogger("AYON")
        root_logger.setLevel(cls.log_level)
        # Records propagate to the stdlib root logger which holds
        #   the handlers, see '_configure_logger'.
        cls._root_logger = root_logger

        # Mark as initialized
        cls.initialized = True

    @classmethod
    def get_structured_handlers(cls) -> list[logging.Handler]:
        """Handlers of root logger writing structured records.

        Log file and Vector handlers, without console handlers. Can be
        attached to a logger which does not propagate its records to
        the root logger, to keep its records out of the console but still
        in the log file and Vector.

        Handlers added by AYON are returned even when they were removed
        from the root logger, see 'ensure_handlers'.

        Returns:
            list[logging.Handler]: Handlers added by AYON and handlers
                of root logger marked by 'STRUCTURED_HANDLER_ATTR'.

        """
        if not cls.initialized:
            cls.initialize()
        handlers = list(cls._structured_handlers)
        for handler in logging.getLogger().handlers:
            if (
                handler not in handlers
                and getattr(handler, STRUCTURED_HANDLER_ATTR, False)
            ):
                handlers.append(handler)
        return handlers

    @classmethod
    def ensure_handlers(cls) -> None:
        """Add back log file and Vector handlers removed from root logger.

        Host applications or their plugins may remove all handlers of
        the root logger, e.g. Component Creator plugin of MayaUSD does
        it on load. Records would not reach the log file and Vector
        anymore.

        Console handler is not added back, the host replacing handlers
        shows records in its own console.

        Safe to call often, handlers already on the root logger are kept.

        """
        if not cls.initialized:
            cls.initialize()
        root_logger = logging.getLogger()
        missing = [
            handler
            for handler in cls._structured_handlers
            if handler not in root_logger.handlers
        ]
        if not missing:
            return
        # 'addHandler' ignores handlers which are already added, e.g. by
        #   another thread meanwhile
        for handler in missing:
            root_logger.addHandler(handler)
        logging.getLogger(__name__).debug(
            "Log handlers were removed from root logger, added them back."
        )

    @classmethod
    def get_process_data(cls) -> dict[str, str]:
        """Data about current process which should be same for all records.

        Process data are used for each record sent to mongo database.
        """
        if cls.process_data is not None:
            return copy.deepcopy(cls.process_data)

        if not cls.initialized:
            cls.initialize()

        host_name = socket.gethostname()
        try:
            host_ip = socket.gethostbyname(host_name)
        except socket.gaierror:
            host_ip = "127.0.0.1"

        process_name = cls.get_process_name()

        cls.process_data = {
            "hostname": host_name,
            "hostip": host_ip,
            "username": getpass.getuser(),
            "system_name": platform.system(),
            "process_name": process_name,
        }
        return copy.deepcopy(cls.process_data)

    @classmethod
    def set_process_name(cls, process_name: str) -> None:
        """Set process name for mongo logs."""
        # Just change the attribute
        cls._process_name = process_name
        # Update process data if are already set
        if cls.process_data is not None:
            cls.process_data["process_name"] = process_name

    @classmethod
    def get_process_name(cls) -> str:
        """Process name that is like "label" of a process.

        AYON logging can be used from OpenPyppe itself of from hosts.
        Even in AYON process it's good to know if logs are from tray or
        from other cli commands. This should help to identify that information.
        """
        if cls._process_name is not None:
            return cls._process_name

        # Get process name
        process_name = os.environ.get("AYON_APP_NAME")
        if not process_name:
            try:
                import psutil

                process = psutil.Process(os.getpid())
                process_name = process.name()

            except ImportError:
                pass

        if not process_name:
            process_name = os.path.basename(sys.executable)

        cls._process_name = process_name
        return cls._process_name

    @classmethod
    def _configure_logger(cls) -> None:
        """Configure logging handlers and structlog.

        Adds handlers for console, log file and Vector HTTP to the root
        logger. Log file and Vector are available only with 'structlog',
        without it only console output is configured. Console handler is
        not added when the host application already handles root logger
        records, see '_console_handler_enabled'.

        Level of the root logger is not changed, it belongs to the host
        application. Records of loggers without own level, and of pyblish
        loggers, are filtered by AYON log level on log file and Vector
        handlers, see '_AyonLevelFilter'.

        Safe to call multiple times, and safe even if another package (e.g.
        'ayon_common' in ayon-launcher) configures logging first - only the
        first call in the process has any effect, to avoid attaching
        duplicate handlers.

        """
        global _vector_sender

        if cls._logging_configured:
            return
        # 'structlog.is_configured()' is process-wide, so it also guards
        # against other packages configuring logging first.
        if structlog is not None and structlog.is_configured():
            return
        cls._logging_configured = True

        if structlog is None:
            console_formatter: logging.Formatter = _PlainFormatter(
                get_console_time_format_from_env()
            )
            color_formatter = None
            json_formatter = None
        else:
            console_formatter, color_formatter, json_formatter = (
                cls._configure_structlog()
            )

        level_filter = _AyonLevelFilter(get_log_level_from_env())
        root_logger = logging.getLogger()
        if _console_handler_enabled():
            handler = _StderrHandler(color_formatter=color_formatter)
            handler.setFormatter(console_formatter)
            root_logger.addHandler(handler)

        if json_formatter is None:
            if LOG_FILE_ENABLED or VECTOR_LOG_URL:
                logging.getLogger(__name__).warning(
                    "Log file and Vector logging require 'structlog' 25.5"
                    " or newer, which is not available. Update AYON"
                    " launcher or dependency package."
                )
            return

        # Failed setup of log file or Vector must not break the process,
        #   this runs on import of 'ayon_core.lib'. Console output is kept.
        setup_log = logging.getLogger(__name__)
        if LOG_FILE_ENABLED:
            try:
                log_dir = get_launcher_local_dir("logs")
                os.makedirs(log_dir, exist_ok=True)
                _remove_old_log_files(log_dir, LOG_FILE_RETENTION_DAYS)
                file_handler = TimedRotatingFileHandler(
                    _get_log_file_path(log_dir),
                    when="midnight",
                    backupCount=LOG_FILE_RETENTION_DAYS,
                    encoding="utf-8",
                )
            except Exception as exc:
                # E.g. the directory is not writable or the disk is full
                setup_log.warning(
                    "Failed to create AYON log file, logging to file"
                    " is disabled: %s",
                    exc,
                )
            else:
                file_handler.addFilter(level_filter)
                file_handler.setFormatter(json_formatter)
                setattr(file_handler, STRUCTURED_HANDLER_ATTR, True)
                root_logger.addHandler(file_handler)
                cls._structured_handlers.append(file_handler)

        if VECTOR_LOG_URL:
            # Send logs to Vector asynchronously so HTTP calls
            # don't block the app.
            # Queue is bounded so a Vector outage drops records instead of
            # growing memory without bound.
            log_queue: queue.Queue[str | None] = queue.Queue(
                VECTOR_QUEUE_MAX_SIZE
            )
            queue_handler = _DroppingQueueHandler(log_queue)
            queue_handler.addFilter(level_filter)
            queue_handler.setFormatter(json_formatter)
            setattr(queue_handler, STRUCTURED_HANDLER_ATTR, True)
            try:
                vector_sender = VectorHTTPSender(VECTOR_LOG_URL, log_queue)
                vector_sender.start()
            except Exception as exc:
                # E.g. 'requests' can't be imported in the host
                setup_log.warning(
                    "Failed to start sending of logs to Vector, it"
                    " is disabled: %s",
                    exc,
                )
            else:
                _vector_sender = vector_sender
                # The sender thread is a daemon thread, it would be killed
                # on interpreter exit with records still in the queue.
                # Stopping it at exit delivers the queued records first.
                atexit.register(vector_sender.stop)
                # Available only on POSIX, Windows does not fork
                if hasattr(os, "register_at_fork"):
                    os.register_at_fork(
                        after_in_child=functools.partial(
                            _disable_vector_after_fork,
                            queue_handler,
                            vector_sender,
                        )
                    )
                root_logger.addHandler(queue_handler)
                cls._structured_handlers.append(queue_handler)

    @staticmethod
    def _configure_structlog() -> tuple[
        logging.Formatter, logging.Formatter, logging.Formatter
    ]:
        """Configure structlog and create formatters for its records.

        Returns:
            tuple[logging.Formatter, logging.Formatter, logging.Formatter]:
                Console formatter without colors, console formatter with
                colors and JSON formatter for log file and Vector.

        Raises:
            RuntimeError: 'structlog' is not available.

        """
        if structlog is None:
            raise RuntimeError("'structlog' is not available.")

        def _add_site_id(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            event_dict.setdefault(
                "site_id", os.environ.get("AYON_SITE_ID", "unknown")
            )
            return event_dict

        def _add_session_id(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            session_id = os.environ.get("AYON_SESSION_ID")
            if session_id:
                event_dict.setdefault("session_id", session_id)
            return event_dict

        def _drop_log_context(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            # Keep context fields in JSON sent to Vector but not
            # in console output
            for key in (
                "site_id",
                "session_id",
                "trace_id",
                "span_id",
                "parent_span_id",
                MESSAGE_TEMPLATE_KEY,
            ):
                event_dict.pop(key, None)
            # Same for each record of the process, values passed
            #   explicitly to the record are kept
            for key, value in _process_context.items():
                if event_dict.get(key) == value:
                    event_dict.pop(key)
            return event_dict

        def _add_span_duration_to_event(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            # Show duration of span in console message, e.g.
            #   'thumbnail.fetch (duration 0.12s)'. JSON output keeps the
            #   span name as the event, so records of a span can be
            #   grouped by it, and the duration in 'duration_ms'.
            duration_ms = event_dict.get("duration_ms")
            if (
                event_dict.get("logger") == SPAN_LOGGER_NAME
                and isinstance(duration_ms, (int, float))
            ):
                event = event_dict.get("event")
                event_dict["event"] = (
                    f"{event} (duration {duration_ms / 1000:.2f}s)"
                )
            return event_dict

        positional_args_formatter = (
            structlog.stdlib.PositionalArgumentsFormatter()
        )

        def _format_positional_args(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            # Arguments not matching the message must not raise in the
            #   code that logs, e.g. 'log.info("Data:", data)'. Standard
            #   library logger reports them to stderr and drops the
            #   record, here they are added to the message instead.
            try:
                return positional_args_formatter(
                    logger, method_name, event_dict
                )
            except Exception:
                args = event_dict.pop("positional_args", ())
                try:
                    formatted_args = " ".join(repr(arg) for arg in args)
                except Exception:
                    formatted_args = "<unprintable arguments>"
                event_dict["event"] = (
                    f"{event_dict.get('event')} {formatted_args}"
                )
                return event_dict

        def _format_message(
            logger: WrappedLogger, method_name: str, event_dict: EventDict
        ) -> EventDict:
            # Message template, or '%s' style arguments
            event_dict = _render_message(logger, method_name, event_dict)
            return _format_positional_args(logger, method_name, event_dict)

        shared_processors: list[Callable] = [
            structlog.contextvars.merge_contextvars,
            _add_process_context,
            structlog.processors.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            _add_site_id,
            _add_session_id,
        ]

        structlog.configure(
            processors=shared_processors + [
                # Support message templates, e.g.
                #   'log.info("Loaded {name}", name=name)', and '%s' style
                #   arguments, e.g. 'log.info("Loaded %s", name)'. Records
                #   from plain stdlib loggers are already formatted by
                #   'ProcessorFormatter' via 'record.getMessage()'.
                _format_message,
                # Hand over to standard logging, rendered by formatters
                _render_for_stdlib,
            ],
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=_LevelAwareBoundLogger,
            cache_logger_on_first_use=True,
        )

        remove_processors_meta = (
            structlog.stdlib.ProcessorFormatter.remove_processors_meta
        )

        console_timestamper = _create_console_timestamper(
            get_console_time_format_from_env()
        )
        ayon_console_style = (
            get_console_style_from_env() == CONSOLE_STYLE_AYON
        )
        # AYON layout shows only the message, fields are in log file and
        #   Vector. Logger name is shown only for debugging.
        show_key_values = not ayon_console_style
        show_logger_name = (
            not ayon_console_style
            or get_log_level_from_env() <= logging.DEBUG
        )

        def _create_console_formatter(
            colors: bool,
        ) -> _EventDictProcessorFormatter:
            return _EventDictProcessorFormatter(
                foreign_pre_chain=shared_processors,
                processors=[
                    console_timestamper,
                    remove_processors_meta,
                    _drop_log_context,
                    _add_span_duration_to_event,
                    _ConsoleRenderer(
                        colors=colors,
                        exception_formatter=(
                            _get_console_exception_formatter(colors)
                        ),
                        compact_level=ayon_console_style,
                        show_key_values=show_key_values,
                        show_logger_name=show_logger_name,
                    ),
                ],
            )

        json_formatter = _EventDictProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[
                remove_processors_meta,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
        )

        return (
            _create_console_formatter(colors=False),
            _create_console_formatter(colors=True),
            json_formatter,
        )


# Logger receiving span events, see 'log_span'. AYON log level controls
#   which spans are logged, e.g. 'AYON_LOG_LEVEL=DEBUG' enables all of them.
SPAN_LOGGER_NAME = "ayon.span"
# Currently open span in this context as '(trace_id, span_id)'.
_current_span: ContextVar[tuple[str, str] | None] = ContextVar(
    "ayon_current_span", default=None
)
_span_logger = None


def _get_span_logger() -> Any:
    """Structlog logger for span events, created on first use.

    Created lazily so importing 'ayon_core.lib' does not configure
    logging.
    """
    global _span_logger
    if _span_logger is None:
        _span_logger = Logger.get_logger(SPAN_LOGGER_NAME)
    return _span_logger


class log_span(contextlib.ContextDecorator):  # noqa: N801
    """Measure a block of code and log it as one structured span event.

    Event is logged when the block ends, with fields 'duration_ms',
    'status' ('ok' or 'error'), 'trace_id', 'span_id', 'parent_span_id',
    'module', 'func_name' and passed attributes. The span name is used
    as the event, it should be stable and low-cardinality
    (e.g. 'thumbnail.fetch'), variable data belong to attributes. Console
    message also contains the duration, e.g.
    'thumbnail.fetch (duration 0.12s)'.

    While the block runs, 'trace_id' and 'span_id' are bound to structlog
    context variables, so all records logged inside carry them. Nested
    spans share 'trace_id' of the outermost span. Correlation across
    processes is done by 'session_id', see 'AYON_SESSION_ID'.

    Spans are logged at 'level' by 'SPAN_LOGGER_NAME' logger, DEBUG by
    default. A span taking longer than 'slow_threshold' seconds is logged
    at least as WARNING, so slow operations are visible even when DEBUG
    logs are disabled.

    Can be used as a context manager or as a decorator.

    Args:
        name (str): Span name used as the log event.
        level (int): Log level of the span event.
        slow_threshold (float | None): Duration in seconds from which
            the span is considered slow.
        **attributes (Any): Additional fields of the span event.

    Example:
        with log_span("thumbnail.fetch", key=key) as span:
            path = cache.get(key)
            span.set(cache_hit=bool(path))

        @log_span("activities.load", slow_threshold=2.0)
        def load_activities():
            ...

    """

    def __init__(
        self,
        name: str,
        *,
        level: int = logging.DEBUG,
        slow_threshold: float | None = None,
        **attributes: Any,
    ) -> None:
        self._name = name
        self._level = level
        self._slow_threshold = slow_threshold
        self._attributes = attributes
        self._callsite: tuple[str, str] | None = None
        self._start = 0.0
        self._trace_id = ""
        self._span_id = ""
        self._parent_span_id: str | None = None
        self._span_token: Token[tuple[str, str] | None] | None = None
        self._contextvars_tokens: Mapping[str, Token[Any]] = {}

    def __call__(self, func: _F) -> _F:
        self._callsite = (
            getattr(func, "__module__", "") or "",
            getattr(func, "__qualname__", "") or "",
        )
        return super().__call__(func)

    def _recreate_cm(self) -> "log_span":
        # Decorated function gets a new span on each call, which also
        #   makes the decorator thread safe
        span = type(self)(
            self._name,
            level=self._level,
            slow_threshold=self._slow_threshold,
            **self._attributes,
        )
        span._callsite = self._callsite
        return span

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @property
    def span_id(self) -> str:
        return self._span_id

    def set(self, **attributes: Any) -> None:
        """Add attributes known only inside the block.

        Args:
            **attributes (Any): Additional fields of the span event.

        """
        self._attributes.update(attributes)

    def __enter__(self) -> "log_span":
        if self._callsite is None:
            frame = inspect.currentframe()
            caller = frame.f_back if frame is not None else None
            if caller is not None:
                self._callsite = (
                    caller.f_globals.get("__name__", ""),
                    caller.f_code.co_name,
                )
            # Break reference cycle of frames
            del frame, caller

        parent = _current_span.get()
        if parent is None:
            self._trace_id = secrets.token_hex(16)
            self._parent_span_id = None
        else:
            self._trace_id, self._parent_span_id = parent
        self._span_id = secrets.token_hex(8)
        self._span_token = _current_span.set((self._trace_id, self._span_id))
        self._contextvars_tokens = bind_contextvars(
            trace_id=self._trace_id,
            span_id=self._span_id,
        )
        self._start = time.perf_counter()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        duration = time.perf_counter() - self._start
        if structlog is not None:
            structlog.contextvars.reset_contextvars(
                **self._contextvars_tokens
            )
        if self._span_token is not None:
            _current_span.reset(self._span_token)

        level = self._level
        slow = (
            self._slow_threshold is not None
            and duration >= self._slow_threshold
        )
        if slow:
            level = max(level, logging.WARNING)

        span_logger = _get_span_logger()
        if not logging.getLogger(SPAN_LOGGER_NAME).isEnabledFor(level):
            return

        fields: dict[str, Any] = {
            "trace_id": self._trace_id,
            "span_id": self._span_id,
            "duration_ms": round(duration * 1000, 3),
        }
        fields.update(self._attributes)
        if self._slow_threshold is not None:
            fields["slow"] = slow
        if exc_type is None:
            fields["status"] = "ok"
        else:
            fields["status"] = "error"
            fields["error_type"] = exc_type.__name__
        if self._parent_span_id is not None:
            fields["parent_span_id"] = self._parent_span_id
        if self._callsite is not None:
            fields["module"], fields["func_name"] = self._callsite

        if structlog is not None:
            span_logger.log(level, self._name, **fields)
            return

        # Standard library logger does not accept event fields
        span_logger.log(
            level,
            "%s %s",
            self._name,
            " ".join(f"{key}={value!r}" for key, value in fields.items()),
        )
