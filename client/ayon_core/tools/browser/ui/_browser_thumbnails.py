"""Thumbnail utilities and lazy-loading widgets for the reviews panel."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ayon_core.ui.components.entity_thumbnail import AYEntityThumbnail
from ayon_core.ui.components.task_queue import AsyncTask, get_task_queue
from ayon_core.ui.image_cache import ImageCache
from qtpy import QtCore, QtGui, QtWidgets, shiboken

from ayon_core.lib import Logger, log_span

from ._browser_filmstrip import FilmstripOverlay

if TYPE_CHECKING:
    from ._browser_model import VisibilityAwarePaginatedTableModel

log = Logger.get_logger(__name__)


def _browser_card_mapper(row_data: dict) -> dict:
    """Map a version row dict to the fields expected by AYEntityCard."""
    version_id = row_data.get("_version_id") or row_data.get("id", "")
    key: str = (
        f"{row_data.get('project_name', '')}/"
        f"{version_id}/"
        f"{row_data.get('thumbnailId', '')}"
    )
    status_data = row_data.get("status")
    return {
        "header": row_data.get("folderName", ""),
        "title": row_data.get("productName", ""),
        "title_icon": row_data.get("productType__icon", ""),
        "title_color": row_data.get("productType__color", ""),
        "status": (
            {
                "name": "",
                "color": row_data.get("status__color", ""),
                "icon": row_data.get("status__icon", ""),
            }
            if status_data
            else None
        ),
        "version": row_data.get("version", ""),
        "image_src": key,
        "placeholder_icon": row_data.get("productType__icon", "image"),
    }


def _thumbnail_loader(key: str, controller: Any) -> str:
    """Get a version thumbnail from the controller into the image cache.

    The controller downloads the thumbnail into the thumbnails cache of
    the machine, which is shared by all AYON tools and processes. The
    image cache only makes it available by its key to the widgets.

    Args:
        key: Cache key in the form
          ``"<project_name>/<version_id>/<thumbnail_id>"``.
        controller: Controller with ``get_version_thumbnail_path``.

    Returns:
        Absolute path to the cached image file, or empty string when the
        version has no thumbnail.
    """
    with log_span("thumbnail.fetch", key=key):
        if not key:
            log.debug("  |_ No thumbnail key provided; skipping fetch")
            return ""

        ic = ImageCache.get_instance()

        def _fetch() -> str:
            log.debug("  |_ Cache miss; asking the controller: %r", key)
            project_name, version_id, thumbnail_id = key.split("/", 2)
            path = controller.get_version_thumbnail_path(
                project_name, version_id, thumbnail_id
            )
            if not path:
                raise ValueError(f"No thumbnail for key {key!r}")
            return path

        try:
            return ic.get(key, _fetch)
        except Exception:
            log.debug(
                "Failed to fetch thumbnail for key %r",
                key,
                exc_info=True,
            )
            return ""


def _make_card_async_fetcher(
    model: VisibilityAwarePaginatedTableModel,
    controller: Any,
) -> Callable[[str, Callable[[str], None]], None]:
    """Return an async thumbnail fetcher for use with ``AYEntityCard``.

    The returned callable matches the ``async_file_cacher`` signature
    expected by
    :class:`ayon_ui_qt.components.entity_thumbnail.AYEntityThumbnail`:
    ``(key: str, on_loaded: Callable[[str], None]) -> None``.

    On each call it enqueues an :class:`AsyncTask` on the shared task
    queue at priority 2.  If the key is already in ``ImageCache`` it
    calls ``on_loaded`` synchronously with the cached path.

    Args:
        model: The paginated table model; provides the current request
            context ID via :attr:`request_id`.
        controller: Controller with ``get_version_thumbnail_path``.

    Returns:
        A non-blocking fetcher callable suitable for
        ``AYEntityCard(async_file_cacher=...)``.
    """

    def _fetcher(key: str, on_loaded: Callable[[str], None]) -> None:
        parts = key.split("/", 2) if key else []
        if len(parts) != 3 or not all(parts):
            return

        ic = ImageCache.get_instance()
        if ic.has(key):
            cached = ic.get_path(key)
            if cached:
                on_loaded(cached)
            return

        get_task_queue().enqueue(
            AsyncTask(
                name=f"card_thumb_{key}",
                function=lambda k=key: _thumbnail_loader(k, controller),
                callback=on_loaded,
                priority=2,
                context_id=model.request_id,
                cancellable=True,
            )
        )

    return _fetcher


class LazyThumbnailWidget(AYEntityThumbnail):
    """Thumbnail widget that defers loading until the first paint event.

    Persistent-editor widgets only receive ``paintEvent`` when they are
    within the viewport's visible area.  By deferring the async thumbnail
    fetch to the first paint, we avoid issuing network requests for
    off-screen rows.

    Args:
        key: ImageCache key in the form
            ``"<project>/<version_id>/<thumbnail_id>"``.
        context_id: Model request-ID used to scope the task-queue
            entry so stale tasks can be cancelled on model reset.
        controller: Controller with ``get_version_thumbnail_path``.
        size: ``(width, height)`` dimensions for the thumbnail.
        parent: Optional parent widget.
    """

    def __init__(
        self,
        key: str,
        context_id: str,
        controller: Any,
        size: tuple[int, int] = (66, 32),
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(
            size=size,
            parent=parent,
            fade_duration=500,
            transparent=True,
            image_inset=0,
        )
        self._thumb_key: str = key
        self._context_id: str = context_id
        self._controller = controller
        self._load_requested: bool = False
        self._filmstrip: FilmstripOverlay | None = None

    def get_filmstrip(self) -> FilmstripOverlay:
        """Return the hover-scrub preview of the thumbnail.

        Created on first use. Driven by the table, cell widgets do not
        receive mouse events.
        """
        if self._filmstrip is None:
            project_name, version_id, _ = self._thumb_key.split("/", 2)
            self._filmstrip = FilmstripOverlay(self)
            self._filmstrip.set_source(project_name, version_id)
        return self._filmstrip

    def paintEvent(  # type: ignore[override]
        self, event: QtGui.QPaintEvent
    ) -> None:
        """Load the thumbnail on the first paint, using the cache when hot.

        On the first paint event:

        1. Check ``ImageCache`` — if the image is already cached, call
           :meth:`set_thumbnail` synchronously and skip the async enqueue.
        2. Otherwise, enqueue an async fetch at priority 2.

        Args:
            event: The paint event forwarded to the parent class.
        """
        if not self._load_requested:
            self._load_requested = True
            ic = ImageCache.get_instance()
            cached_path = (
                ic.get_path(self._thumb_key) if self._thumb_key else None
            )
            if cached_path:
                with log_span("thumbnail.set_cached", key=self._thumb_key):
                    self.set_thumbnail(cached_path)
            else:
                w = self

                def _on_thumb_loaded(_w, _fpath) -> None:
                    if not shiboken.isValid(_w):
                        return
                    _w.set_thumbnail(_fpath)

                get_task_queue().enqueue(
                    AsyncTask(
                        name=f"thumbnail_loader_{self._thumb_key}",
                        function=lambda: _thumbnail_loader(
                            self._thumb_key, self._controller
                        ),
                        callback=lambda fpath: _on_thumb_loaded(w, fpath),
                        priority=2,
                        context_id=self._context_id,
                    )
                )
        super().paintEvent(event)


class PlaceholderThumbnail(QtWidgets.QWidget):
    """Lightweight placeholder that creates the real thumbnail lazily.

    The widget returned by a ``widget_factory`` is instantiated by Qt as
    soon as ``openPersistentEditor`` is called, whether or not the row is
    visible.  This class acts as a near-zero-cost stand-in: construction
    costs a single ``QWidget`` allocation plus ``setFixedSize``.  The
    real :class:`LazyThumbnailWidget` is only created on the first
    ``paintEvent``, i.e. when the row actually scrolls into view.

    Args:
        make_real: Callable with no arguments that returns the real
            :class:`LazyThumbnailWidget` when invoked.
        parent: Optional parent widget (viewport).
    """

    def __init__(
        self,
        make_real: Callable | None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 1, 0, 1)
        self.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            True,
        )
        self.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TranslucentBackground,
            True,
        )
        self.setAutoFillBackground(False)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self._make_real: Callable | None = make_real
        self._real: LazyThumbnailWidget | None = None

    def get_filmstrip(self) -> FilmstripOverlay | None:
        """Return the filmstrip overlay, once the thumbnail is created."""
        if self._real is None or not shiboken.isValid(self._real):
            return None
        return self._real.get_filmstrip()

    def _update_thumbnail_geometry(self) -> None:
        """Resize and center the thumbnail within the current cell."""
        if self._real is None:
            return
        rect = self.contentsRect()
        size = rect.width(), rect.height()
        if not all(size):
            self._real.hide()
            return
        if (
            self._real.width(),
            self._real.height(),
        ) != size:
            self._real.set_size(size)
        self._real.move(
            rect.x() + (rect.width() - size[0]) // 2,
            rect.y() + (rect.height() - size[1]) // 2,
        )
        self._real.show()

    def resizeEvent(  # type: ignore[override]
        self, event: QtGui.QResizeEvent
    ) -> None:
        """Keep the thumbnail fitted and centered as row height changes."""
        super().resizeEvent(event)
        self._update_thumbnail_geometry()

    def paintEvent(  # type: ignore[override]
        self, event: QtGui.QPaintEvent
    ) -> None:
        """Materialise the real thumbnail widget on the first paint.

        Because ``paintEvent`` is only called when the widget is within
        the visible viewport, the real widget (and its expensive
        constructor) is never created for off-screen rows.

        The actual creation/reparenting/``show()`` is deferred to the
        next event-loop iteration via ``QTimer.singleShot(0, ...)``
        rather than done here directly: Qt widgets must not be shown,
        resized or reparented from within their own ``paintEvent()``,
        and some bindings (PySide2) corrupt the in-flight
        ``QPaintEvent`` when that happens anyway, later raising a
        spurious "paintEvent() called with wrong argument types"
        ``TypeError`` from this method's own ``super().paintEvent()``
        call below.

        Args:
            event: The paint event forwarded to the real widget.
        """
        if self._make_real and self._real is None:
            make_real, self._make_real = self._make_real, None
            QtCore.QTimer.singleShot(
                0, lambda: self._materialize_real(make_real)
            )
        super().paintEvent(event)

    def _materialize_real(self, make_real: Callable) -> None:
        """Create, parent, and position the real thumbnail widget.

        Runs on the next event-loop iteration after the placeholder's
        first paint (see :meth:`paintEvent`), never synchronously from
        within a paint event.

        Args:
            make_real: Callable returning the real thumbnail widget.
        """
        if not shiboken.isValid(self) or self._real is not None:
            return
        self._real = make_real()
        if self._real:
            self._real.setParent(self)
            self._update_thumbnail_geometry()
