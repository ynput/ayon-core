"""Filters of the Details views when a report is updated in place."""

from __future__ import annotations

from types import SimpleNamespace

from ayon_core.pipeline.publish.report import PublishPluginReportInfo
from ayon_core.tools.publisher.publish_report_viewer.model import (
    InstanceProxyModel,
    InstancesModel,
    PluginProxyModel,
    PluginsModel,
)


def _plugin(name: str, order: float) -> PublishPluginReportInfo:
    return PublishPluginReportInfo(
        id=name,
        name=name,
        label=name,
        order=order,
        filepath="",
        docstring=None,
        plugin_type="instance",
        families=[],
        targets=[],
    )


def _instance(instance_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=instance_id,
        create_instance_id=instance_id,
        label=instance_id,
        family="render",
        exists=True,
    )


def test_plugin_skipped_during_publish_gets_hidden():
    plugins = [
        _plugin("CollectScene", 0.0),
        _plugin("CollectOTIORanges", 0.1),
    ]
    report = SimpleNamespace(plugins_info=plugins)
    model = PluginsModel()
    proxy = PluginProxyModel()
    proxy.setSourceModel(model)
    model.set_report(report, set(), set())
    assert proxy.rowCount(proxy.index(0, 0)) == 2

    plugins[1].skipped = True
    assert not model.set_report(report, set(), set())

    assert proxy.rowCount(proxy.index(0, 0)) == 1


def test_instance_removed_during_publish_gets_hidden():
    instances = [_instance("renderMain"), _instance("renderBg")]
    report = SimpleNamespace(
        context=SimpleNamespace(label="Context"),
        instances_by_id={instance.id: instance for instance in instances},
    )
    model = InstancesModel()
    proxy = InstanceProxyModel()
    proxy.setSourceModel(model)
    model.set_report(report, set())
    family_index = proxy.index(1, 0)
    assert proxy.rowCount(family_index) == 2

    instances[1].exists = False
    assert not model.set_report(report, set())

    assert proxy.rowCount(proxy.index(1, 0)) == 1
