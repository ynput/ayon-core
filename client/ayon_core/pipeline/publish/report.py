from __future__ import annotations

import os
from copy import deepcopy
from dataclasses import InitVar, dataclass, field
import inspect
import json
import logging
from typing import Any, Literal, Generator
import traceback
import uuid

import arrow
import pyblish.api

from ayon_core.pipeline.plugin_discover import DiscoverResult

from .lib import get_publish_instance_label

CONTEXT_ID = "context"


@dataclass
class ReportLog:
    type: Literal["record", "error"]
    message: str
    filename: str
    lineno: int
    name: str | None = None
    levelno: int | None = None
    levelname: str | None = None
    thread_name: str | None = None
    threadName: InitVar[str | None] = None
    pathname: str | None = None
    created: float | None = None
    msecs: float | None = None
    exc_info: str | None = None
    func: str | None = None
    traceback: str | None = None
    is_validation_error: bool | None = None

    def __post_init__(self, threadName: str | None) -> None:
        # Backward compatibility for camelCase payloads.
        if self.thread_name is None:
            self.thread_name = threadName

    def to_data(self) -> dict[str, Any]:
        if self.type == "error":
            return {
                "type": self.type,
                "msg": self.message,
                "filename": self.filename,
                "lineno": self.lineno,
                "func": self.func,
                "traceback": self.traceback,
                "is_validation_error": self.is_validation_error,
            }
        return {
            "type": "record",
            "msg": self.message,
            "filename": self.filename,
            "lineno": self.lineno,
            "name": self.name,
            "levelno": self.levelno,
            "levelname": self.levelname,
            "threadName": self.thread_name,
            "pathname": self.pathname,
            "created": self.created,
            "msecs": self.msecs,
            "exc_info": self.exc_info,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> ReportLog:
        return cls(
            type=data["type"],
            message=data["msg"],
            filename=data["filename"],
            lineno=data["lineno"],
            name=data.get("name"),
            levelno=data.get("levelno"),
            levelname=data.get("levelname"),
            thread_name=data.get("thread_name"),
            pathname=data.get("pathname"),
            created=data.get("created"),
            msecs=data.get("msecs"),
            exc_info=data.get("exc_info"),
            func=data.get("func"),
            traceback=data.get("traceback"),
            is_validation_error=data.get("is_validation_error"),
        )

    @classmethod
    def log_items_from_result(
        cls, result: dict[str, Any]
    ) -> list[ReportLog]:
        output = []
        records = result.get("records") or []
        for record in records:
            record_exc_info = record.exc_info
            if record_exc_info is not None:
                record_exc_info = "".join(
                    traceback.format_exception(*record_exc_info)
                )

            try:
                msg = record.getMessage()
            except Exception:
                msg = str(record.msg)

            output.append(ReportLog(
                type="record",
                message=msg,
                name=record.name,
                lineno=record.lineno,
                levelno=record.levelno,
                levelname=record.levelname,
                thread_name=record.threadName,
                filename=record.filename,
                pathname=record.pathname,
                created=record.created,
                msecs=record.msecs,
                exc_info=record_exc_info,
            ))

        exception = result.get("error")
        if exception:
            fname, line_no, func, _ = exception.traceback

            # Conversion of exception into string may crash
            try:
                msg = str(exception)
            except BaseException:
                msg = (
                    "Publisher Controller: ERROR"
                    " - Failed to get exception message"
                )

            # Action result does not have 'is_validation_error'
            output.append(ReportLog(
                type="error",
                message=msg,
                lineno=line_no,
                filename=str(fname),
                func=str(func),
                traceback=exception.formatted_traceback,
                is_validation_error=result.get(
                    "is_validation_error", False
                ),
            ))

        return output


@dataclass
class PublishPluginActionReport:
    success: bool
    name: str
    label: str
    logs: list[ReportLog]

    def to_data(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "name": self.name,
            "label": self.label,
            "logs": [log.to_data() for log in self.logs],
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> PublishPluginActionReport:
        return cls(
            success=data["success"],
            name=data["name"],
            label=data["label"],
            logs=[ReportLog.from_data(log_data) for log_data in data["logs"]],
        )


@dataclass
class PublishProcessReport:
    instance_id: str
    logs: list[ReportLog]
    process_time: float

    def to_data(self) -> dict[str, Any]:
        return {
            "id": self.instance_id,
            "logs": [log.to_data() for log in self.logs],
            "process_time": self.process_time,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> PublishProcessReport:
        return cls(
            instance_id=data["id"] or CONTEXT_ID,
            logs=[ReportLog.from_data(log_data) for log_data in data["logs"]],
            process_time=data["process_time"],
        )

    @classmethod
    def from_result(cls, result: dict[str, Any]) -> PublishProcessReport:
        instance = result["instance"]
        instance_id = CONTEXT_ID
        if instance is not None:
            instance_id = instance.id
        return cls(
            instance_id=instance_id,
            logs=ReportLog.log_items_from_result(result),
            process_time=result["duration"],
        )


@dataclass
class PublishPluginReportInfo:
    """Information about single plugin in publish process."""
    id: str
    name: str
    label: str
    order: float
    filepath: str
    docstring: str | None
    plugin_type: Literal["instance", "context"]
    families: list[str]
    targets: list[str]
    skipped: bool = False
    passed: bool = False
    process_reports: list[PublishProcessReport] = field(
        default_factory=list
    )
    actions_reports: list[PublishPluginActionReport] = field(
        default_factory=list
    )

    def to_data(self, current_plugin_id: str | None = None) -> dict[str, Any]:
        passed = self.passed
        if current_plugin_id == self.id:
            passed = True
        return {
            "id": self.id,
            "name": self.name,
            "label": self.label,
            "order": self.order,
            "filepath": self.filepath,
            "docstring": self.docstring,
            "plugin_type": self.plugin_type,
            "families": self.families,
            "targets": self.targets,
            "instances_data": [r.to_data() for r in self.process_reports],
            "actions_data": [r.to_data() for r in self.actions_reports],
            "skipped": self.skipped,
            "passed": passed,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> PublishPluginReportInfo:
        return cls(
            id=data["id"],
            name=data["name"],
            label=data["label"],
            order=data["order"],
            filepath=data["filepath"],
            docstring=data.get("docstring"),
            plugin_type=data["plugin_type"],
            families=data["families"],
            targets=data["targets"],
            skipped=data.get("skipped", False),
            passed=data.get("passed", False),
            process_reports=[
                PublishProcessReport.from_data(r)
                for r in data.get("instances_data", [])
            ],
            actions_reports=[
                PublishPluginActionReport.from_data(action_data)
                for action_data in data["actions_data"]
            ],
        )

    @classmethod
    def from_plugin(
        cls, plugin: pyblish.api.Plugin
    ) -> PublishPluginReportInfo:
        label = None
        if hasattr(plugin, "label"):
            label = plugin.label

        if not label:
            label = plugin.__name__

        plugin_type = "instance" if plugin.__instanceEnabled__ else "context"
        # Get docstring
        # NOTE we do care only about docstring from the plugin so we can't
        #   use 'inspect.getdoc' which also looks for docstring in parent
        #   classes.
        docstring = getattr(plugin, "__doc__", None)
        if docstring:
            docstring = inspect.cleandoc(docstring)
        return cls(
            id=plugin.id,
            name=plugin.__name__,
            label=label,
            order=plugin.order,
            filepath=inspect.getfile(plugin),
            docstring=docstring,
            plugin_type=plugin_type,
            families=list(plugin.families),
            targets=list(plugin.targets),
        )


@dataclass
class PublishContextInfo:
    label: str

    @classmethod
    def new(cls):
        return PublishContextInfo("Context")

    def to_data(self) -> dict[str, Any]:
        return {
            "label": self.label,
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> PublishContextInfo:
        return cls(
            label=data["label"],
        )


@dataclass
class PublishInstanceInfo:
    id: str
    name: str | None
    label: str
    product_type: str | None
    product_base_type: str | None
    family: str | None
    families: list[str]
    creator_identifier: str | None
    create_instance_id: str | None
    exists: bool

    def to_data(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "label": self.label,
            "product_type": self.product_type,
            "product_base_type": self.product_base_type,
            "family": self.family,
            "families": list(self.families),
            "creator_identifier": self.creator_identifier,
            "instance_id": self.create_instance_id,
            "exists": self.exists,
        }

    @classmethod
    def from_data(
        cls, data: dict[str, Any], instance_id: str
    ) -> PublishInstanceInfo:
        return cls(
            id=instance_id,
            name=data.get("name"),
            label=data["label"],
            product_type=data.get("product_type"),
            product_base_type=data.get("product_base_type"),
            family=data.get("family"),
            families=data.get("families", []),
            creator_identifier=data.get("creator_identifier"),
            create_instance_id=data.get("instance_id"),
            exists=data.get("exists", False),
        )

    @classmethod
    def from_instance(
        cls, instance: pyblish.api.Instance
    ) -> PublishInstanceInfo:
        return cls(
            id=instance.id,
            name=instance.data.get("name"),
            label=get_publish_instance_label(instance),
            product_type=instance.data.get("productType"),
            product_base_type=instance.data.get("productBaseType"),
            family=instance.data.get("family"),
            families=instance.data.get("families") or [],
            creator_identifier=instance.data.get("creator_identifier"),
            create_instance_id=instance.data.get("instance_id"),
            exists=instance in instance.context,
        )


def _new_id() -> str:
    return uuid.uuid4().hex


def _new_created_at() -> str:
    return arrow.utcnow().to("local").isoformat()


@dataclass
class LogsSummary:
    warned_instance_ids: set[str]
    errored_instance_ids: set[str]
    errored_plugin_ids: set[str]
    warned_plugin_ids: set[str]


class _PublishReportDataUpdate:
    """Update report data from older versions of reports.

    The object is working with report data in dictionary form
        and updates it in place.

    If you trigger 'process' the data object you pass in might be modified.

    """
    def __init__(
        self,
        data: dict[str, Any],
        filepath: str | None = None,
    ) -> None:
        self.data: dict[str, Any] = data
        self.filepath: str | None = filepath
        self.changed: bool = False
        self.version: tuple[int, int, int] = self._parse_version()

    def process(self) -> None:
        """Trigger the conversion of data."""
        self._fix_report_label()
        self._fix_context_label()
        self._fix_version()
        self._fill_id()
        self._fix_created_at()
        self._update_instances()

    def _parse_version(self) -> tuple[int, int, int]:
        version_str = self.data.get("report_version") or "0.0.1"
        parts = version_str.split(".")
        if len(parts) >= 3:
            maj, minor, patch = parts[:3]
            return int(maj), int(minor), int(patch)
        return 0, 0, 1

    def _fill_id(self) -> None:
        item_id = self.data.get("id")
        if not item_id:
            item_id = uuid.uuid4().hex
            self.changed = True
            self.data["id"] = item_id

    def _fix_report_label(self) -> None:
        if self.data.get("label"):
            return

        label = "Report"
        if self.filepath is not None:
            label = os.path.splitext(os.path.basename(self.filepath))[0]
        self.data["label"] = label
        self.changed = True

    def _fix_context_label(self) -> None:
        context = self.data.setdefault("context", {})
        label = context.get("label")
        if label is None:
            context["label"] = "Context"
            self.changed = True

    def _fix_version(self) -> None:
        # Key 'report_version' was added in report version 1.0.0
        version = self.data.get("report_version")
        if version:
            return

        self.data["report_version"] = ".".join(str(p) for p in self.version)
        self.changed = True

    def _fix_created_at(self) -> None:
        # Key 'create_at' was added in report version 1.0.1
        created_at = self.data.get("created_at")
        if created_at:
            return

        file_modified = None
        if self.filepath:
            file_modified = os.path.getmtime(self.filepath)

        # Auto fix 'created_at', use file modification time if it is not set
        #   or current time if modification could not be received.
        if file_modified is not None:
            created_at_obj = arrow.Arrow.fromtimestamp(file_modified)
        else:
            created_at_obj = arrow.utcnow()
        self.data["created_at"] = created_at_obj.to("local").isoformat()
        self.changed = True

    def _update_instances(self) -> None:
        instances = self.data.get("instances")
        if not instances or not isinstance(instances, dict):
            return

        has_family = fill_id = fill_pt = fill_pbt = False
        for first_instance in instances.values():
            fill_id = "id" not in first_instance
            fill_pt = "product_type" not in first_instance
            fill_pbt = "product_base_type" not in first_instance
            has_family = "family" in first_instance
            break

        changed = fill_id or fill_pt or fill_pbt
        if not changed:
            return

        # Something is terribly wrong
        if not has_family:
            return

        self.changed = True
        for instance_id, instance in instances.items():
            if fill_id:
                instance["id"] = instance_id

            if fill_pbt and fill_pt:
                product_base_type = instance["family"]
                instance["product_type"] = product_base_type
                instance["product_base_type"] = product_base_type
            elif fill_pbt:
                product_base_type = instance["product_type"]
                instance["product_base_type"] = product_base_type
            elif fill_pt:
                product_type = instance["product_base_type"]
                instance["product_type"] = product_type


@dataclass
class PublishReport:
    version: str = "1.1.1"
    label: str = ""
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_new_created_at)
    crashed_filepaths: dict[str, str] = field(default_factory=dict)
    blocking_crashed_paths: list[str] = field(default_factory=list)
    plugins_info: list[PublishPluginReportInfo] = field(default_factory=list)
    instances_by_id: dict[str, PublishInstanceInfo] = field(
        default_factory=dict
    )
    context: PublishContextInfo = field(
        default_factory=PublishContextInfo.new
    )

    def to_data(self, current_plugin_id: str | None = None) -> dict[str, Any]:
        return {
            "label": self.label,
            "plugins_data": [
                p.to_data(current_plugin_id) for p in self.plugins_info
            ],
            "instances": {
                instance_id: instance_info.to_data()
                for instance_id, instance_info in self.instances_by_id.items()
            },
            "context": self.context.to_data(),
            "crashed_file_paths": deepcopy(self.crashed_filepaths),
            "blocking_crashed_paths": list(self.blocking_crashed_paths),
            "created_at": self.created_at,
            "report_version": self.version,
            "id": self.id,
        }

    def update_created_at(self) -> None:
        self.created_at = _new_created_at()

    def get_logs_summary(self) -> LogsSummary:
        warned_instance_ids = set()
        errored_instance_ids = set()
        errored_plugin_ids = set()
        warned_plugin_ids = set()
        for plugin_info in self.plugins_info:
            for process_report in plugin_info.process_reports:
                for log in process_report.logs:
                    if log.type == "error":
                        errored_instance_ids.add(process_report.instance_id)
                        errored_plugin_ids.add(plugin_info.id)
                    elif (
                        log.type == "record"
                        and log.levelno
                        and log.levelno >= logging.WARNING
                    ):
                        warned_instance_ids.add(process_report.instance_id)
                        warned_plugin_ids.add(plugin_info.id)

        return LogsSummary(
            warned_instance_ids=warned_instance_ids,
            errored_instance_ids=errored_instance_ids,
            errored_plugin_ids=errored_plugin_ids,
            warned_plugin_ids=warned_plugin_ids,
        )

    def iter_logs(
        self,
        plugin_ids_filter: set[str | None] | None = None,
        instance_ids_filter: set[str | None] | None = None,
    ) -> Generator[tuple[str, str, ReportLog]]:
        if plugin_ids_filter is not None and not plugin_ids_filter:
            return

        if instance_ids_filter is not None and not instance_ids_filter:
            return

        for plugin_info in self.plugins_info:
            if (
                plugin_ids_filter is not None
                and plugin_info.id not in plugin_ids_filter
            ):
                continue

            for process_report in plugin_info.process_reports:
                if (
                    instance_ids_filter is not None
                    and process_report.instance_id not in instance_ids_filter
                ):
                    continue

                for log in process_report.logs:
                    yield plugin_info.id, process_report.instance_id, log

    @classmethod
    def from_filepath(cls, filepath: str) -> PublishReport:
        with open(filepath, "r", encoding="utf-8") as stream:
            content = stream.read()

        data = json.loads(content)
        if not data.get("label"):
            data["label"] = os.path.splitext(os.path.basename(filepath))[0]

        updater = _PublishReportDataUpdate(data, filepath)
        updater.process()

        return cls.from_data(data, skip_data_update=True)

    @classmethod
    def from_data(
        cls,
        data: dict[str, Any],
        *,
        skip_data_update: bool = False,
    ) -> PublishReport:
        if not skip_data_update:
            updater = _PublishReportDataUpdate(data)
            updater.process()
        return cls(
            id=data["id"],
            label=data["label"],
            version=data["report_version"],
            created_at=data["created_at"],
            crashed_filepaths=data.get("crashed_file_paths", {}),
            blocking_crashed_paths=data.get("blocking_crashed_paths", []),
            context=PublishContextInfo.from_data(data["context"]),
            plugins_info=[
                PublishPluginReportInfo.from_data(plugin_info)
                for plugin_info in data["plugins_data"]
            ],
            instances_by_id={
                instance_id: PublishInstanceInfo.from_data(
                    instance_info, instance_id
                )
                for (
                    instance_id, instance_info
                ) in data["instances"].items()
            },
        )

    def store_to_file(
        self,
        filepath: str,
        current_plugin_id: str | None = None,
    ) -> None:
        with open(filepath, "w", encoding="utf-8") as stream:
            json.dump(self.to_data(current_plugin_id), stream)


class PublishReportMaker:
    """Report for single publishing process.

    Report keeps current state of publishing and currently processed plugin.
    """
    def __init__(
        self,
        publish_plugins: list[pyblish.api.Plugin] | None = None,
        crashed_filepaths: dict[str, str] | None = None,
        blocking_crashed_paths: set[str] | None = None,
    ) -> None:
        if publish_plugins is None:
            publish_plugins = []

        if crashed_filepaths is None:
            crashed_filepaths = {}

        if blocking_crashed_paths is None:
            blocking_crashed_paths = set()

        # Make sure plugins are sorted
        # TODO try to comment this to find out if it is necessary...
        publish_plugins.sort(key=lambda p: p.order)

        # Track information if instances have been updated since
        #   last report generation.
        self._instances_updated: bool = False

        # Current plugin id which is being processed.
        self._current_plugin_id: str | None = None

        self._plugin_info_by_id: dict[str, PublishPluginReportInfo] = {}
        self._all_instances_by_id: dict[str, pyblish.api.Instance] = {}
        self._report = PublishReport(
            crashed_filepaths=crashed_filepaths,
            blocking_crashed_paths=list(blocking_crashed_paths),
        )
        self._prepare_publish_plugin_items(publish_plugins)

    @property
    def report_version(self) -> str:
        return self._report.version

    def get_current_plugin_id(self) -> str | None:
        return self._current_plugin_id

    current_plugin_id = property(get_current_plugin_id)

    def reset(
        self,
        publish_plugins: list[pyblish.api.Plugin] | None = None,
        crashed_filepaths: dict[str, str] | None = None,
        blocking_crashed_paths: set[str] | None = None,
    ) -> None:
        """Reset report and clear all data."""
        if publish_plugins is None:
            publish_plugins = []

        if crashed_filepaths is None:
            crashed_filepaths = {}

        if blocking_crashed_paths is None:
            blocking_crashed_paths = set()

        self._instances_updated = False
        self._current_plugin_id = None
        self._plugin_info_by_id = {}
        self._all_instances_by_id = {}

        self._report = PublishReport(
            crashed_filepaths=crashed_filepaths,
            blocking_crashed_paths=list(blocking_crashed_paths),
        )

        self._prepare_publish_plugin_items(publish_plugins)

    def reset_with_discover_results(
        self,
        creator_discover_result: DiscoverResult,
        convertor_discover_result: DiscoverResult,
        publish_discover_result: DiscoverResult,
        blocking_crashed_paths: set[str],
    ) -> None:
        """Reset report and set discover results."""

        crashed_filepaths = {}
        for report in (
            creator_discover_result,
            convertor_discover_result,
            publish_discover_result,
        ):
            items = report.crashed_file_paths.items()
            for filepath, exc_info in items:
                crashed_filepaths[filepath] = "".join(
                    traceback.format_exception(*exc_info)
                )

        self.reset(
            publish_discover_result.plugins,
            crashed_filepaths,
            blocking_crashed_paths,
        )

    def add_plugin_iter(
        self, plugin_id: str, context: pyblish.api.Context
    ) -> None:
        """Add report about single iteration of plugin."""
        self.update_publish_instances(context)
        context_label = context.data.get("label")
        if context_label:
            self._report.context.label = context_label

        self._current_plugin_id = plugin_id

    def set_plugin_passed(self, plugin_id: str) -> None:
        plugin_info = self._plugin_info_by_id[plugin_id]
        plugin_info.passed = True

    def set_plugin_skipped(self, plugin_id: str) -> None:
        """Set that current plugin has been skipped."""
        plugin_info = self._plugin_info_by_id[plugin_id]
        plugin_info.skipped = True

    def add_result(self, plugin_id: str, result: dict[str, Any]) -> None:
        """Handle result of one plugin and it's instance."""
        plugin_info = self._plugin_info_by_id[plugin_id]
        plugin_info.process_reports.append(
            PublishProcessReport.from_result(result)
        )

    def add_action_result(
        self, action: pyblish.api.Action, result: dict[str, Any]
    ) -> None:
        """Add result of single action."""
        plugin = result["plugin"]

        plugin_info = self._plugin_info_by_id[plugin.id]

        action_name = action.__name__
        action_label = action.label or action_name
        plugin_info.actions_reports.append(PublishPluginActionReport(
            success=result["success"],
            name=action_name,
            label=action_label,
            logs=ReportLog.log_items_from_result(result),
        ))

    def get_report(self) -> PublishReport:
        self._update_instances()
        return self._report

    def get_report_data(self) -> dict[str, Any]:
        self._update_instances()
        return self._report.to_data(
            current_plugin_id=self._current_plugin_id,
        )

    def update_publish_instances(
        self, context: pyblish.api.Context
    ) -> None:
        """Report data with all details of current state."""
        for instance in context:
            if instance.id not in self._all_instances_by_id:
                self._instances_updated = False
                self._all_instances_by_id[instance.id] = instance

    def _update_instances(self) -> None:
        if self._instances_updated:
            return

        self._report.instances_by_id = {
            instance.id: PublishInstanceInfo.from_instance(instance)
            for instance in self._all_instances_by_id.values()
        }
        self._instances_updated = True

    def _prepare_publish_plugin_items(
        self, publish_plugins: list[pyblish.api.Plugin]
    ) -> None:
        for plugin in publish_plugins:
            if plugin.id in self._plugin_info_by_id:
                # A plugin would be processed more than once.
                #   What can cause it:
                #   - there is a bug in iteration logic
                #   - plugin class is imported into multiple files
                #       - this can happen even with base classes from
                #            'pyblish'
                raise ValueError(
                    f"Plugin '{plugin}' is already stored"
                )

            plugin_info = PublishPluginReportInfo.from_plugin(plugin)
            self._plugin_info_by_id[plugin.id] = plugin_info
            self._report.plugins_info.append(plugin_info)
