from __future__ import annotations

import typing

from ayon_core.host.abstract import AbstractHost

if typing.TYPE_CHECKING:
    from ayon_core.pipeline.workfile.task_usage import (
        TaskInUseNotice,
        TaskUsageContext,
    )


class ITaskInUseHost(AbstractHost):
    """Host integration that supports task in-use notification.

    The host integration starts the tracking with
    'install_task_usage_tracker' from
    'ayon_core.pipeline.workfile.task_usage', when the user works in the
    application interactively. Methods of the interface decide which
    contexts the application works on and how the user is notified, the
    default implementation works for most host integrations.

    The host integration must be also 'IWorkfileHost', default
    implementation uses current context and current workfile of the host.

    """
    def get_task_usage_contexts(self) -> list[TaskUsageContext]:
        """Contexts the application is working on.

        Each task of the contexts is registered as in use by the
        application. Default implementation returns current context and
        workfile. Host integrations of applications that can have opened
        more workfiles at the same time, e.g. more compositions or
        projects, can return a context for each of them. A task is released
        when it is not returned anymore. Call 'sync_task_usage' when the
        contexts did change without events the tracker follows.

        Is called from the main thread of the application.

        Returns:
            list[TaskUsageContext]: Contexts the application works on.

        """
        from ayon_core.pipeline.workfile.task_usage import TaskUsageContext

        context = self.get_current_context()
        return [
            TaskUsageContext(
                context["project_name"],
                context["folder_path"],
                context["task_name"],
                self.get_current_workfile() or None,
            )
        ]

    def show_task_in_use_notice(self, notice: TaskInUseNotice) -> bool:
        """Inform the user that other users work on a claimed task.

        Host integration can override it to decide how and where the
        notice is shown, e.g. pass it to another process that shows UI of
        the integration. The notice contains only plain data, see
        'TaskInUseNotice.to_data'.

        Default implementation shows the notice in Qt UI of this process
        with 'request_task_in_use_notice' from 'ayon_core.tools.task_in_use',
        if the application has Qt UI.

        Warning:
            Is called from a background thread. It must not block and must
            not touch the application or its UI directly.

        Args:
            notice (TaskInUseNotice): Sessions of other users working on
                the task and context of the application that claimed it.

        Returns:
            bool: The notice was or will be shown to the user. The user
                is asked about the sessions in the Workfiles tool
                otherwise.

        """
        # Qt and tools are imported only when a notice is shown
        try:
            from ayon_core.tools.task_in_use import (
                request_task_in_use_notice,
            )

            return request_task_in_use_notice(notice)
        except Exception:
            self.log.debug(
                "Failed to show task in-use notice.", exc_info=True
            )
        return False
