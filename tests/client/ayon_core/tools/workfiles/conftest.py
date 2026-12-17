from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _shutdown_task_queue():
    """Work area files model fetches published versions in the task queue.

    Stop the queue after each test, so its thread does not outlive the
    objects of the test.
    """
    yield
    from ayon_core.ui.components.task_queue import shutdown_task_queue

    shutdown_task_queue()
