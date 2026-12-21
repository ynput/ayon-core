import os

from qtpy import QtWidgets, QtCore, QtGui

from ayon_core import resources, style
from ayon_core.tools.utils import paint_image_with_color


class PixmapLabel(QtWidgets.QLabel):
    """Label resizing image to height of font."""
    def __init__(self, pixmap, parent):
        super(PixmapLabel, self).__init__(parent)
        self._empty_pixmap = QtGui.QPixmap(0, 0)
        self._source_pixmap = pixmap

    def set_source_pixmap(self, pixmap):
        """Change source image."""
        self._source_pixmap = pixmap
        self._set_resized_pix()

    def _get_pix_size(self):
        size = self.fontMetrics().height() * 3
        return size, size

    def _set_resized_pix(self):
        if self._source_pixmap is None:
            self.setPixmap(self._empty_pixmap)
            return
        width, height = self._get_pix_size()
        self.setPixmap(
            self._source_pixmap.scaled(
                width,
                height,
                QtCore.Qt.KeepAspectRatio,
                QtCore.Qt.SmoothTransformation
            )
        )

    def resizeEvent(self, event):
        self._set_resized_pix()
        super(PixmapLabel, self).resizeEvent(event)


def _format_minutes(minutes):
    if minutes % 60:
        return f"{minutes} min"
    hours = minutes // 60
    if hours == 1:
        return "1 hour"
    return f"{hours} hours"


class UpdateDialog(QtWidgets.QDialog):
    """Ask user to restart AYON to use the new bundle.

    User can postpone the dialog instead, by 'remind_minutes' or by hours
    picked from the 'Remind me later' menu. Closing the dialog postpones
    it by 'remind_minutes'.

    Args:
        remind_minutes (int): Minutes of the first 'Remind me later'
            option. The option is not available when 0.
        parent (Optional[QtWidgets.QWidget]): Parent widget.

    """
    restart_requested = QtCore.Signal()
    # Minutes until the dialog may show again
    postpone_requested = QtCore.Signal(int)

    _min_width = 400
    _min_height = 130
    _remind_hours = (1, 2, 8, 24)

    def __init__(self, remind_minutes, parent=None):
        super(UpdateDialog, self).__init__(parent)

        icon = QtGui.QIcon(resources.get_ayon_icon_filepath())
        self.setWindowIcon(icon)
        self.setWindowTitle("AYON update")
        self.setWindowFlags(
            self.windowFlags()
            | QtCore.Qt.WindowStaysOnTopHint
        )

        self.setMinimumWidth(self._min_width)
        self.setMinimumHeight(self._min_height)

        top_widget = QtWidgets.QWidget(self)

        gift_pixmap = self._get_gift_pixmap()
        gift_icon_label = PixmapLabel(gift_pixmap, top_widget)

        label_widget = QtWidgets.QLabel(
            (
                "<b>An AYON update is available.</b>"
                "<br/><br/>Save your work, then restart AYON launcher and"
                " all running applications to use it."
                "<br/><br/>Not a good time? Choose when to be reminded."
                " You can also restart from the AYON tray menu at any time."
            ),
            top_widget
        )
        label_widget.setWordWrap(True)

        top_layout = QtWidgets.QHBoxLayout(top_widget)
        top_layout.setContentsMargins(9, 9, 9, 9)
        top_layout.setSpacing(10)
        top_layout.addWidget(gift_icon_label, 0, QtCore.Qt.AlignCenter)
        top_layout.addWidget(label_widget, 1)

        remind_menu = QtWidgets.QMenu(self)
        if remind_minutes > 0:
            action = remind_menu.addAction(
                f"In {_format_minutes(remind_minutes)}"
            )
            action.setData(remind_minutes)
            remind_menu.addSeparator()
        for hours in self._remind_hours:
            if hours * 60 == remind_minutes:
                continue
            action = remind_menu.addAction(
                f"In {_format_minutes(hours * 60)}"
            )
            action.setData(hours * 60)
        remind_btn = QtWidgets.QPushButton("Remind me later", self)
        remind_btn.setMenu(remind_menu)

        restart_btn = QtWidgets.QPushButton("Restart && Update", self)
        restart_btn.setObjectName("TrayRestartButton")
        restart_btn.setToolTip(
            "Restart AYON launcher now. Restart running applications"
            " yourself."
        )

        btns_layout = QtWidgets.QHBoxLayout()
        btns_layout.setContentsMargins(0, 0, 0, 0)
        btns_layout.setSpacing(6)
        btns_layout.addStretch(1)
        btns_layout.addWidget(remind_btn, 0)
        btns_layout.addWidget(restart_btn, 0)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.setSpacing(6)
        layout.addWidget(top_widget, 0)
        layout.addStretch(1)
        layout.addLayout(btns_layout, 0)

        remind_menu.triggered.connect(self._on_remind_action)
        restart_btn.clicked.connect(self._on_restart)

        self._label_widget = label_widget
        self._gift_icon_label = gift_icon_label
        self._remind_btn = remind_btn
        self._remind_menu = remind_menu
        self._restart_btn = restart_btn

        self._remind_minutes = remind_minutes

        self.setStyleSheet(style.load_stylesheet())

    def close_silently(self):
        """Close the dialog without postponing it."""
        self.hide()

    def reject(self):
        # Called by 'Escape' and window close
        super(UpdateDialog, self).reject()
        self.postpone_requested.emit(self._remind_minutes)

    def _on_remind_action(self, action):
        self.hide()
        self.postpone_requested.emit(action.data())

    def _on_restart(self):
        self.hide()
        self.restart_requested.emit()

    def _get_gift_pixmap(self):
        image_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "images",
            "gifts.png"
        )
        src_image = QtGui.QImage(image_path)
        color_value = style.get_objected_colors("font")

        return paint_image_with_color(
            src_image,
            color_value.get_qcolor()
        )
