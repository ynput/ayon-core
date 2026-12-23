from __future__ import annotations

import os
import sys
import io
import contextlib
import collections
import traceback
import urllib.request
from functools import partial
from typing import Union, Any, Optional

import ayon_api
from qtpy import QtWidgets, QtCore, QtGui
import qtawesome
import qtmaterialsymbols

from ayon_core.style import (
    get_objected_colors,
    get_app_icon_path,
)
from ayon_core.resources import get_image_path
from ayon_core.lib import Logger
from ayon_core.lib.icon_definitions import (
    IconBase,
    MaterialSymbolsIcon,
    AwesomeFontIcon,
    PathIcon,
    UrlIcon,
    AYONUrlIcon,
    TransparentIcon,
)

from .constants import (
    CHECKED_INT,
    UNCHECKED_INT,
    PARTIALLY_CHECKED_INT,
    DEFAULT_WEB_ICON_COLOR,
)

log = Logger.get_logger(__name__)
_PLACEHOLDER = object()


def checkstate_int_to_enum(state):
    if not isinstance(state, int):
        return state
    if state == CHECKED_INT:
        return QtCore.Qt.Checked

    if state == UNCHECKED_INT:
        return QtCore.Qt.Unchecked
    return QtCore.Qt.PartiallyChecked


def checkstate_enum_to_int(state):
    if isinstance(state, int):
        return state
    if state == QtCore.Qt.Checked:
        return CHECKED_INT
    if state == QtCore.Qt.PartiallyChecked:
        return PARTIALLY_CHECKED_INT
    return UNCHECKED_INT


def center_window(window):
    """Move window to center of it's screen."""
    screen = window.screen()
    screen_geo = screen.geometry()

    geo = window.frameGeometry()
    geo.moveCenter(screen_geo.center())
    if geo.y() < screen_geo.y():
        geo.setY(screen_geo.y())
    window.move(geo.topLeft())


class WindowStateKeeper(QtCore.QObject):
    """Remember geometry of a window, sizes of its splitters and columns.

    The state is stored by the controller on this machine, using
    'get_window_state' and 'set_window_state', whenever the window is
    closed or hidden, and when the application quits while the window is
    shown, e.g. the tray restarts. Sizes of a splitter or of columns of a
    header are remembered only once the user changed them.

    The state is restored only if the title bar of the window is on one of
    the current screens and the window fits on that screen, otherwise the
    window opens as the tool sets it up. E.g. a window that was on a screen
    that is now disconnected opens on the main screen.

    Args:
        window: Window of a tool.
        controller: Controller of the tool.
        splitters: Splitters of the window by name.
        headers: Headers of views of the window by name, to remember
            widths of their columns.

    """
    def __init__(
        self,
        window: QtWidgets.QWidget,
        controller: Any,
        splitters: dict[str, QtWidgets.QSplitter],
        headers: Optional[dict[str, QtWidgets.QHeaderView]] = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._controller = controller
        self._splitters = splitters
        self._headers = dict(headers or {})
        self._splitter_sizes: dict[str, list[int]] = {}
        self._column_sizes: dict[str, list[int]] = {}
        # Viewport of a header the user is pressing, i.e. resizing columns
        self._pressed_viewport: Optional[QtWidgets.QWidget] = None
        for name, splitter in splitters.items():
            splitter.splitterMoved.connect(
                partial(self._on_splitter_moved, name)
            )
        for name, header in self._headers.items():
            header.sectionResized.connect(
                partial(self._on_section_resized, name)
            )
            header.viewport().installEventFilter(self)
        window.installEventFilter(self)
        QtWidgets.QApplication.instance().aboutToQuit.connect(
            self._on_about_to_quit
        )

    def restore(self) -> bool:
        """Restore the stored state, when the window is shown first time.

        Returns:
            bool: Whether the state was restored.

        """
        state = self._controller.get_window_state()
        try:
            rect = QtCore.QRect(*state["geometry"])
        except (KeyError, TypeError):
            return False
        if not _fits_on_screen(rect):
            return False

        self._window.setGeometry(rect)
        if state.get("maximized"):
            self._window.setWindowState(QtCore.Qt.WindowMaximized)
        # After the geometry, so the sizes are of the restored window size
        for name, sizes in _get_sizes(state, "splitters", self._splitters):
            self._splitters[name].setSizes(sizes)
            self._splitter_sizes[name] = sizes
        for name, sizes in _get_sizes(state, "columns", self._headers):
            header = self._headers[name]
            for column, size in enumerate(sizes):
                header.resizeSection(column, size)
            self._column_sizes[name] = sizes
        return True

    def eventFilter(self, obj, event) -> bool:
        event_type = event.type()
        if obj is self._window:
            # Spontaneous hide is a minimized window
            if (
                event_type == QtCore.QEvent.Hide
                and not event.spontaneous()
            ):
                self._store()

        elif event_type in (
            QtCore.QEvent.MouseButtonPress,
            QtCore.QEvent.MouseButtonDblClick,
        ):
            self._pressed_viewport = obj

        elif event_type == QtCore.QEvent.MouseButtonRelease:
            self._pressed_viewport = None
        return False

    def _store(self) -> None:
        rect = self._window.normalGeometry()
        self._controller.set_window_state({
            "geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
            "maximized": self._window.isMaximized(),
            "splitters": self._splitter_sizes,
            "columns": self._column_sizes,
        })

    def _on_about_to_quit(self) -> None:
        # Hidden window stored its state when it was hidden
        if self._window.isVisible():
            self._store()

    def _on_splitter_moved(self, name: str, *args) -> None:
        self._splitter_sizes[name] = self._splitters[name].sizes()

    def _on_section_resized(self, name: str, *args) -> None:
        header = self._headers[name]
        if self._pressed_viewport is header.viewport():
            self._column_sizes[name] = [
                header.sectionSize(column)
                for column in range(header.count())
            ]


def _get_sizes(
    state: dict[str, Any],
    key: str,
    widgets: dict[str, Union[QtWidgets.QSplitter, QtWidgets.QHeaderView]],
) -> list[tuple[str, list[int]]]:
    """Stored sizes of widgets that still have the same number of parts."""
    sizes_by_name = state.get(key)
    if not isinstance(sizes_by_name, dict):
        return []
    output = []
    for name, sizes in sizes_by_name.items():
        widget = widgets.get(name)
        if (
            widget is not None
            and isinstance(sizes, list)
            and len(sizes) == widget.count()
            and all(isinstance(size, int) for size in sizes)
        ):
            output.append((name, sizes))
    return output


def _fits_on_screen(rect: QtCore.QRect) -> bool:
    """Title bar of a window is on a screen and the window fits on it."""
    top_center = QtCore.QPoint(rect.center().x(), rect.top())
    screen = QtGui.QGuiApplication.screenAt(top_center)
    if screen is None:
        return False
    available = screen.availableGeometry()
    return (
        available.contains(top_center)
        and rect.width() <= available.width()
        and rect.height() <= available.height()
    )


def html_escape(text):
    """Basic escape of html syntax symbols in text."""

    return (
        text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def set_style_property(widget, property_name, property_value):
    """Set widget's property that may affect style.

    If current property value is different then style of widget is polished.
    """
    cur_value = widget.property(property_name)
    if cur_value == property_value:
        return
    widget.setProperty(property_name, property_value)
    style = widget.style()
    style.polish(widget)


def fit_combobox_popup_to_items(combobox: QtWidgets.QComboBox) -> None:
    """Make combobox popup wide enough to show its items without eliding.

    Some styles (e.g. on Windows) make the popup only as wide as the
    combobox itself.
    """
    view = combobox.view()
    view.setMinimumWidth(
        view.sizeHintForColumn(0)
        + view.verticalScrollBar().sizeHint().width()
        + (2 * view.frameWidth())
    )


def paint_image_with_color(image, color):
    """Redraw image with single color using it's alpha.

    It is expected that input image is singlecolor image with alpha.

    Args:
        image (QImage): Loaded image with alpha.
        color (QColor): Color that will be used to paint image.
    """
    width = image.width()
    height = image.height()

    alpha_mask = image.createAlphaMask()
    alpha_region = QtGui.QRegion(QtGui.QBitmap.fromImage(alpha_mask))

    pixmap = QtGui.QPixmap(width, height)
    pixmap.fill(QtCore.Qt.transparent)

    painter = QtGui.QPainter(pixmap)
    render_hints = (
        QtGui.QPainter.Antialiasing
        | QtGui.QPainter.SmoothPixmapTransform
    )
    painter.setRenderHints(render_hints)

    painter.setClipRegion(alpha_region)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(color)
    painter.drawRect(QtCore.QRect(0, 0, width, height))
    painter.end()

    return pixmap


def format_version(value):
    """Formats integer to displayable version name"""
    value = int(value)  # convert e.g. HeroVersionType to its version value
    label = "v{0:03d}".format(abs(value))
    if value < 0:
        return "[{}]".format(label)
    return label


@contextlib.contextmanager
def qt_app_context():
    app = QtWidgets.QApplication.instance()

    if not app:
        print("Starting new QApplication..")
        app = QtWidgets.QApplication(sys.argv)
        yield app
        app.exec_()
    else:
        print("Using existing QApplication..")
        yield app


def get_qt_app():
    """Get Qt application.

    The function initializes new Qt application if it is not already
    initialized. It also sets some attributes to the application to
    ensure that it will work properly on high DPI displays.

    Returns:
        QtWidgets.QApplication: Current Qt application.
    """

    app = QtWidgets.QApplication.instance()
    if app is None:
        for attr_name in (
            "AA_EnableHighDpiScaling",
            "AA_UseHighDpiPixmaps",
        ):
            attr = getattr(QtCore.Qt, attr_name, None)
            if attr is not None:
                QtWidgets.QApplication.setAttribute(attr)

        policy = os.getenv("QT_SCALE_FACTOR_ROUNDING_POLICY")
        if (
            hasattr(
                QtWidgets.QApplication, "setHighDpiScaleFactorRoundingPolicy"
            )
            and not policy
        ):
            QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
                QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )

        app = QtWidgets.QApplication(sys.argv)

    return app


def get_ayon_qt_app():
    """Main Qt application initialized for AYON processed.

    This function should be used only inside AYON-launcher process
        and never inside other processes.
    """

    app = get_qt_app()
    app.setWindowIcon(QtGui.QIcon(get_app_icon_path()))
    return app


def iter_model_rows(model, column=0, include_root=False):
    """Iterate over all row indices in a model"""
    indexes_queue = collections.deque()
    # start iteration at root
    indexes_queue.append(QtCore.QModelIndex())
    while indexes_queue:
        index = indexes_queue.popleft()
        # Add children to the iterations
        for child_row in range(model.rowCount(index)):
            indexes_queue.append(model.index(child_row, column, index))

        if not include_root and not index.isValid():
            continue

        yield index


@contextlib.contextmanager
def preserve_expanded_rows(tree_view, column=0, role=None):
    """Preserves expanded row in QTreeView by column's data role.

    This function is created to maintain the expand vs collapse status of
    the model items. When refresh is triggered the items which are expanded
    will stay expanded and vice versa.

    Arguments:
        tree_view (QWidgets.QTreeView): the tree view which is
            nested in the application
        column (int): the column to retrieve the data from
        role (int): the role which dictates what will be returned

    Returns:
        None

    """
    if role is None:
        role = QtCore.Qt.DisplayRole
    model = tree_view.model()

    expanded = set()

    for index in iter_model_rows(model, column=column, include_root=False):
        if tree_view.isExpanded(index):
            value = index.data(role)
            expanded.add(value)

    yield

    if not expanded:
        return

    for index in iter_model_rows(model, column=column, include_root=False):
        value = index.data(role)
        state = value in expanded
        if state:
            tree_view.expand(index)
        else:
            tree_view.collapse(index)


@contextlib.contextmanager
def preserve_selection(tree_view, column=0, role=None, current_index=True):
    """Preserves row selection in QTreeView by column's data role.

    This function is created to maintain the selection status of
    the model items. When refresh is triggered the items which are expanded
    will stay expanded and vice versa.

        tree_view (QWidgets.QTreeView): the tree view nested in the application
        column (int): the column to retrieve the data from
        role (int): the role which dictates what will be returned

    Returns:
        None

    """
    if role is None:
        role = QtCore.Qt.DisplayRole
    model = tree_view.model()
    selection_model = tree_view.selectionModel()
    flags = (
        QtCore.QItemSelectionModel.Select
        | QtCore.QItemSelectionModel.Rows
    )

    if current_index:
        current_index_value = tree_view.currentIndex().data(role)
    else:
        current_index_value = None

    selected_rows = selection_model.selectedRows()
    if not selected_rows:
        yield
        return

    selected = set(row.data(role) for row in selected_rows)
    yield

    if not selected:
        return

    # Go through all indices, select the ones with similar data
    for index in iter_model_rows(model, column=column, include_root=False):
        value = index.data(role)
        state = value in selected
        if state:
            tree_view.scrollTo(index)  # Ensure item is visible
            selection_model.select(index, flags)

        if current_index_value and value == current_index_value:
            selection_model.setCurrentIndex(
                index, QtCore.QItemSelectionModel.NoUpdate
            )


class DynamicQThread(QtCore.QThread):
    """QThread which can run any function with argument and kwargs.

    Args:
        func (function): Function which will be called.
        args (tuple): Arguments which will be passed to function.
        kwargs (tuple): Keyword arguments which will be passed to function.
        parent (QObject): Parent of thread.
    """
    def __init__(self, func, args=None, kwargs=None, parent=None):
        super(DynamicQThread, self).__init__(parent)
        if args is None:
            args = tuple()
        if kwargs is None:
            kwargs = {}
        self._func = func
        self._args = args
        self._kwargs = kwargs

    def run(self):
        """Execute the function with arguments."""
        self._func(*self._args, **self._kwargs)


class WrappedCallbackItem:
    """Structure to store information about callback and args/kwargs for it.

    Item can be used to execute callback in main thread which may be needed
    for execution of Qt objects.

    Item store callback (callable variable), arguments and keyword arguments
    for the callback. Item hold information about it's process.
    """
    not_set = object()
    _log = None

    def __init__(self, callback, *args, **kwargs):
        self._done = False
        self._exception = self.not_set
        self._result = self.not_set
        self._callback = callback
        self._args = args
        self._kwargs = kwargs

    def __call__(self):
        self.execute()

    @property
    def log(self):
        cls = self.__class__
        if cls._log is None:
            cls._log = Logger.get_logger(cls.__name__)
        return cls._log

    @property
    def done(self):
        return self._done

    @property
    def exception(self):
        return self._exception

    @property
    def result(self):
        return self._result

    def execute(self):
        """Execute callback and store its result.

        Method must be called from main thread. Item is marked as `done`
        when callback execution finished. Store output of callback of exception
        information when callback raises one.
        """
        if self.done:
            self.log.warning("- item is already processed")
            return

        try:
            result = self._callback(*self._args, **self._kwargs)
            self._result = result

        except Exception as exc:
            self._exception = exc

        finally:
            self._done = True


def get_warning_pixmap(color=None):
    """Warning icon as QPixmap.

    Args:
        color(QtGui.QColor): Color that will be used to paint warning icon.
    """
    src_image_path = get_image_path("warning.png")
    src_image = QtGui.QImage(src_image_path)
    if color is None:
        color = get_objected_colors("delete-btn-bg").get_qcolor()

    return paint_image_with_color(src_image, color)


class RefreshThread(QtCore.QThread):
    refresh_finished = QtCore.Signal(str)

    def __init__(self, thread_id, func, *args, **kwargs):
        super(RefreshThread, self).__init__()
        self._id = thread_id
        self._callback = partial(func, *args, **kwargs)
        self._exception = None
        self._traceback = None
        self._result = None
        self.finished.connect(self._on_finish_callback)

    @property
    def id(self) -> str:
        return self._id

    @property
    def failed(self) -> bool:
        return self._exception is not None

    def run(self):
        try:
            self._result = self._callback()
        except Exception as exc:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            err_traceback = "".join(traceback.format_exception(
                exc_type, exc_value, exc_traceback
            ))
            print(err_traceback)
            self._traceback = err_traceback
            self._exception = exc

    def get_result(self) -> Any:
        return self._result

    def get_exception(self) -> Union[BaseException, None]:
        return self._exception

    def get_traceback(self) -> Union[str, None]:
        return self._traceback

    def _on_finish_callback(self):
        """Trigger custom signal with thread id.

        Listening for 'finished' signal we make sure that execution of thread
            finished and QThread object can be safely deleted.
        """

        self.refresh_finished.emit(self.id)


class _IconsCache:
    """Cache for icons."""

    _cache = {}
    _default = None
    _qtawesome_cache = {}
    # Downloaded content of url icons by '(icon type, url)'
    _content_cache: dict[tuple[str, str], bytes] = {}

    @classmethod
    def _get_url_icon_info(
        cls, icon_def: IconBase | dict
    ) -> tuple[str, str] | None:
        if isinstance(icon_def, UrlIcon):
            return "url", icon_def.url
        if isinstance(icon_def, AYONUrlIcon):
            return "ayon_url", icon_def.url
        if isinstance(icon_def, dict):
            icon_type = icon_def.get("type")
            if icon_type in {"url", "ayon_url"}:
                return icon_type, icon_def["url"]
        return None

    @classmethod
    def _get_url_content(cls, icon_type: str, url: str) -> bytes | None:
        """Download content of url icon, cached.

        Does not create any Qt object, safe to call from worker threads.
        Failed downloads are not cached so they are tried again later.
        """
        key = (icon_type, url)
        content = cls._content_cache.get(key)
        if content is not None:
            return content

        try:
            if icon_type == "url":
                content = urllib.request.urlopen(url).read()
            else:
                full_url = f"{ayon_api.get_base_url()}/{url.lstrip('/')}"
                stream = io.BytesIO()
                ayon_api.download_file_to_stream(full_url, stream)
                content = stream.getvalue()
        except Exception:
            log.warning(
                "Failed to download image '%s'", url, exc_info=True
            )
            return None
        cls._content_cache[key] = content
        return content

    @classmethod
    def _icon_from_url(cls, icon_type: str, url: str) -> QtGui.QIcon | None:
        content = cls._get_url_content(icon_type, url)
        if not content:
            return None
        pix = QtGui.QPixmap()
        pix.loadFromData(content)
        return QtGui.QIcon(pix)

    @classmethod
    def prefetch(cls, icon_defs) -> set[str]:
        """Download content of icons which need it.

        Meant to be called from a worker thread so that 'get_icon' on the
        UI thread does not wait for network. Invalid icon definitions are
        skipped, 'get_icon' handles them.

        Returns:
            set[str]: Urls of icons that are downloaded.

        """
        urls = set()
        for icon_def in icon_defs:
            if icon_def is None:
                continue
            try:
                info = cls._get_url_icon_info(icon_def)
            except Exception:
                log.debug(
                    "Invalid icon definition %s", icon_def, exc_info=True
                )
                continue
            if info is not None and cls._get_url_content(*info):
                urls.add(info[1])
        return urls

    @classmethod
    def _get_cache_key(cls, icon_def):
        parts = []
        icon_type = icon_def["type"]
        if icon_type == "path":
            parts = [icon_type, icon_def["path"]]

        elif icon_type == "awesome-font":
            color = icon_def.get("color") or ""
            if isinstance(color, QtGui.QColor):
                color = color.name()
            parts = [icon_type, icon_def["name"] or "", color]

        elif icon_type == "material-symbols":
            color = icon_def.get("color") or DEFAULT_WEB_ICON_COLOR
            if isinstance(color, QtGui.QColor):
                color = color.name()
            fill = bool(icon_def.get("fill"))
            parts = [icon_type, icon_def["name"] or "", color, str(fill)]

        elif icon_type in {"url", "ayon_url"}:
            parts = [icon_type, icon_def["url"]]

        elif icon_type == "transparent":
            size = icon_def.get("size")
            if size is None:
                size = 256
            parts = [icon_type, str(size)]

        return "|".join(parts)

    @classmethod
    def get_icon(
        cls,
        icon_def: IconBase | dict,
        *,
        default: Any = _PLACEHOLDER,
    ) -> QtGui.QIcon | Any:
        if icon_def is None:
            if default is _PLACEHOLDER:
                return None
            return default

        if isinstance(icon_def, IconBase):
            cache_key = icon_def.get_unique_id()
        elif isinstance(icon_def, dict):
            cache_key = cls._get_cache_key(icon_def)
        else:
            raise TypeError(
                "Unsupported icon type. Expected 'IconBase' or 'dict',"
                f" got '{type(icon_def)}'"
            )

        cache = cls._cache.get(cache_key)
        if cache is not None:
            return cache

        if not isinstance(icon_def, IconBase):
            icon = cls._get_icon_from_dict(icon_def)
            if icon is None:
                if default is not _PLACEHOLDER:
                    return default
                icon = cls.get_default()
            cls._cache[cache_key] = icon
            return icon

        icon = None
        if isinstance(icon_def, PathIcon):
            if os.path.exists(icon_def.path):
                icon = QtGui.QIcon(icon_def.path)

        elif isinstance(icon_def, AwesomeFontIcon):
            with contextlib.suppress(Exception):
                icon = qtawesome.icon(
                    icon_def.name,
                    color=icon_def.color,
                )

        elif isinstance(icon_def, MaterialSymbolsIcon):
            with contextlib.suppress(Exception):
                icon = qtmaterialsymbols.get_icon(
                    icon_def.name,
                    icon_def.color,
                    fill=icon_def.fill,
                )

        elif isinstance(icon_def, (UrlIcon, AYONUrlIcon)):
            icon = cls._icon_from_url(*cls._get_url_icon_info(icon_def))

        elif isinstance(icon_def, TransparentIcon):
            pix = QtGui.QPixmap(icon_def.size, icon_def.size)
            pix.fill(QtCore.Qt.transparent)
            icon = QtGui.QIcon(pix)

        if icon is None:
            # Do not cache 'default' value
            if default is not _PLACEHOLDER:
                return default

            icon = cls.get_default()
        cls._cache[cache_key] = icon
        return icon

    @classmethod
    def _get_icon_from_dict(
        cls, icon_def: dict[str, Any]
    ) -> QtGui.QIcon | None:
        """Get icon from dictionary definition.

        In ideal case dictionary definitions should be replace with 'IconBase'
            but that is request for future.

        """
        icon_type = icon_def["type"]
        icon = None
        if icon_type == "path":
            path = icon_def["path"]
            if os.path.exists(path):
                icon = QtGui.QIcon(path)

        elif icon_type == "awesome-font":
            icon_name = icon_def["name"]
            icon_color = icon_def.get("color")
            icon = cls.get_qta_icon_by_name_and_color(icon_name, icon_color)
            if icon is None:
                icon = cls.get_qta_icon_by_name_and_color(
                    "fa.{}".format(icon_name), icon_color)

        elif icon_type == "material-symbols":
            icon_name = icon_def["name"]
            icon_color = icon_def.get("color") or DEFAULT_WEB_ICON_COLOR
            if qtmaterialsymbols.get_icon_name_char(icon_name) is not None:
                icon = qtmaterialsymbols.get_icon(
                    icon_name,
                    icon_color,
                    fill=bool(icon_def.get("fill")),
                )

        elif icon_type in {"url", "ayon_url"}:
            icon = cls._icon_from_url(icon_type, icon_def["url"])

        elif icon_type == "transparent":
            size = icon_def.get("size")
            if size is None:
                size = 256
            pix = QtGui.QPixmap(size, size)
            pix.fill(QtCore.Qt.transparent)
            icon = QtGui.QIcon(pix)
        return icon

    @classmethod
    def get_default(cls):
        pix = QtGui.QPixmap(1, 1)
        pix.fill(QtCore.Qt.transparent)
        return QtGui.QIcon(pix)

    @classmethod
    def get_qta_icon_by_name_and_color(cls, icon_name, icon_color):
        if not icon_name or not icon_color:
            return None

        full_icon_name = "{0}-{1}".format(icon_name, icon_color)
        if full_icon_name in cls._qtawesome_cache:
            return cls._qtawesome_cache[full_icon_name]

        variants = [icon_name]
        qta_instance = qtawesome._instance()
        for key in qta_instance.charmap.keys():
            variants.append("{0}.{1}".format(key, icon_name))

        icon = None
        used_variant = None
        for variant in variants:
            try:
                icon = qtawesome.icon(variant, color=icon_color)
                used_variant = variant
                break
            except Exception:
                pass

        if used_variant is None:
            log.info("Didn't find icon \"{}\"".format(icon_name))

        elif used_variant != icon_name:
            log.debug(
                f"Icon \"{icon_name}\" was not found"
                f" \"{used_variant}\" is used instead"
            )

        cls._qtawesome_cache[full_icon_name] = icon
        return icon


def get_qt_icon(
    icon_def: IconBase | dict[str, Any],
    *,
    default: Any = _PLACEHOLDER,
) -> QtGui.QIcon | Any:
    """Returns icon from cache or creates new one.

    Args:
        icon_def (IconBase | dict[str, Any): Icon definition.
        default (Any): Default value to return if icon is not found.

    Returns:
        QtGui.QIcon: Icon.

    """
    return _IconsCache.get_icon(icon_def, default=default)


def prefetch_qt_icons(icon_defs) -> set[str]:
    """Download content of icons so 'get_qt_icon' does not wait for network.

    Safe to call from worker threads, does not create any Qt objects. Use it
    in the 'fetch' step of 'AsyncLoader' for icons shown by 'apply'.

    Args:
        icon_defs (Iterable[IconBase | dict[str, Any] | None]): Icon
            definitions.

    Returns:
        set[str]: Urls of icons that are downloaded. 'get_qt_icon' tries
            a failed download again, on the thread it is called from.

    """
    return _IconsCache.prefetch(icon_defs)


def get_qta_icon_by_name_and_color(icon_name, icon_color):
    """Returns icon from cache or creates new one.

    Args:
        icon_name (str): Icon name.
        icon_color (str): Icon color.

    Returns:
        QtGui.QIcon: Icon.

    """
    return _IconsCache.get_qta_icon_by_name_and_color(icon_name, icon_color)
