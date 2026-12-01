import os
import json
import collections

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core import style
from ayon_core import resources
from ayon_core.lib.ayon_info import (
    get_all_current_info,
    extract_ayon_info_to_file,
)

IS_MAIN_ROLE = QtCore.Qt.UserRole


class EnvironmentValueDelegate(QtWidgets.QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        edit_widget = QtWidgets.QLineEdit(parent)
        edit_widget.setReadOnly(True)
        return edit_widget


class EnvironmentsView(QtWidgets.QTreeView):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._scroll_enabled = False

        model = QtGui.QStandardItemModel()

        env = os.environ.copy()
        keys = []
        values = []
        for key in sorted(env.keys()):
            key_item = QtGui.QStandardItem(key)
            key_item.setFlags(
                QtCore.Qt.ItemIsSelectable
                | QtCore.Qt.ItemIsEnabled
            )
            key_item.setData(True, IS_MAIN_ROLE)
            keys.append(key_item)

            value = env[key]
            value_item = QtGui.QStandardItem(value)
            value_item.setData(True, IS_MAIN_ROLE)
            values.append(value_item)

            value_parts = [
                part
                for part in value.split(os.pathsep) if part
            ]
            if len(value_parts) < 2:
                continue

            sub_parts = []
            for part_value in value_parts:
                part_item = QtGui.QStandardItem(part_value)
                part_item.setData(False, IS_MAIN_ROLE)
                sub_parts.append(part_item)
            key_item.appendRows(sub_parts)

        model.appendColumn(keys)
        model.appendColumn(values)
        model.setHorizontalHeaderLabels(["Key", "Value"])

        self.setModel(model)
        # self.setIndentation(0)
        delegate = EnvironmentValueDelegate(self)
        self.setItemDelegate(delegate)
        self.header().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeToContents
        )
        self.setSelectionMode(QtWidgets.QTreeView.ExtendedSelection)
        self.setIndentation(20)

    def get_selection_as_dict(self):
        indexes = self.selectionModel().selectedIndexes()

        main_mapping = collections.defaultdict(dict)
        for index in indexes:
            is_main = index.data(IS_MAIN_ROLE)
            if not is_main:
                continue
            row = index.row()
            value = index.data(QtCore.Qt.DisplayRole)
            if index.column() == 0:
                key = "key"
            else:
                key = "value"
            main_mapping[row][key] = value

        result = {}
        for item in main_mapping.values():
            result[item["key"]] = item["value"]
        return result

    def keyPressEvent(self, event):
        if (
            event.type() == QtGui.QKeyEvent.KeyPress
            and event.matches(QtGui.QKeySequence.Copy)
        ):
            selected_data = self.get_selection_as_dict()
            selected_str = json.dumps(selected_data, indent=4)

            mime_data = QtCore.QMimeData()
            mime_data.setText(selected_str)
            QtWidgets.QApplication.instance().clipboard().setMimeData(
                mime_data
            )
            event.accept()
        else:
            return super(EnvironmentsView, self).keyPressEvent(event)

    def set_scroll_enabled(self, value):
        self._scroll_enabled = value

    def wheelEvent(self, event):
        if not self._scroll_enabled:
            event.ignore()
            return
        return super(EnvironmentsView, self).wheelEvent(event)


class ClickableWidget(QtWidgets.QWidget):
    clicked = QtCore.Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
        super(ClickableWidget, self).mouseReleaseEvent(event)


class CollapsibleWidget(QtWidgets.QWidget):
    def __init__(self, label, parent):
        super(CollapsibleWidget, self).__init__(parent)

        self.content_widget = None

        top_part = ClickableWidget(parent=self)

        button_size = QtCore.QSize(5, 5)
        button_toggle = QtWidgets.QToolButton(parent=top_part)
        button_toggle.setIconSize(button_size)
        button_toggle.setArrowType(QtCore.Qt.RightArrow)
        button_toggle.setCheckable(True)
        button_toggle.setChecked(False)

        label_widget = QtWidgets.QLabel(label, parent=top_part)

        top_part_layout = QtWidgets.QHBoxLayout(top_part)
        top_part_layout.setContentsMargins(0, 0, 0, 5)
        top_part_layout.addWidget(button_toggle)
        top_part_layout.addWidget(label_widget)
        top_part_layout.addStretch(1)

        label_widget.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        self.button_toggle = button_toggle
        self.label_widget = label_widget

        top_part.clicked.connect(self._top_part_clicked)
        self.button_toggle.clicked.connect(self._btn_clicked)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.setAlignment(QtCore.Qt.AlignTop)
        main_layout.addWidget(top_part)

        self.main_layout = main_layout

    def set_content_widget(self, content_widget):
        content_widget.setVisible(self.button_toggle.isChecked())
        self.main_layout.addWidget(content_widget)
        self.content_widget = content_widget

    def _btn_clicked(self):
        self.toggle_content(self.button_toggle.isChecked())

    def _top_part_clicked(self):
        self.toggle_content()

    def toggle_content(self, *args):
        if len(args) > 0:
            checked = args[0]
        else:
            checked = not self.button_toggle.isChecked()
        arrow_type = QtCore.Qt.RightArrow
        if checked:
            arrow_type = QtCore.Qt.DownArrow
        self.button_toggle.setChecked(checked)
        self.button_toggle.setArrowType(arrow_type)
        if self.content_widget:
            self.content_widget.setVisible(checked)
        self.parent().updateGeometry()

    def resizeEvent(self, event):
        super(CollapsibleWidget, self).resizeEvent(event)
        if self.content_widget:
            self.content_widget.updateGeometry()


class InfoWidget(QtWidgets.QWidget):
    _resized = QtCore.Signal()

    def __init__(self, addons_manager=None, parent=None):
        super(InfoWidget, self).__init__(parent)

        self._scroll_at_bottom = False
        self._addons_manager = addons_manager

        self.setStyleSheet(style.load_stylesheet())

        icon = QtGui.QIcon(resources.get_ayon_icon_filepath())
        self.setWindowIcon(icon)
        self.setWindowTitle("AYON info")

        scroll_area = QtWidgets.QScrollArea(self)
        info_widget = InfoSubWidget(addons_manager, scroll_area)

        scroll_area.setWidget(info_widget)
        scroll_area.setWidgetResizable(True)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.addWidget(scroll_area, 1)
        main_layout.addWidget(self._create_btns_section(), 0)

        scroll_area.verticalScrollBar().valueChanged.connect(
            self._on_area_scroll
        )
        self._resized.connect(self._on_resize)
        self.resize(740, 540)

        self.scroll_area = scroll_area
        self.info_widget = info_widget

    def _on_area_scroll(self, value):
        vertical_bar = self.scroll_area.verticalScrollBar()
        self._scroll_at_bottom = vertical_bar.maximum() == vertical_bar.value()
        self.info_widget.set_scroll_enabled(self._scroll_at_bottom)

    def _on_resize(self):
        if not self._scroll_at_bottom:
            return
        vertical_bar = self.scroll_area.verticalScrollBar()
        vertical_bar.setValue(vertical_bar.maximum())

    def resizeEvent(self, event):
        super(InfoWidget, self).resizeEvent(event)
        self._resized.emit()
        self.info_widget.set_content_height(
            self.scroll_area.height()
        )

    def showEvent(self, event):
        super(InfoWidget, self).showEvent(event)
        self.info_widget.set_content_height(
            self.scroll_area.height()
        )

    def _create_btns_section(self):
        btns_widget = QtWidgets.QWidget(self)
        btns_layout = QtWidgets.QHBoxLayout(btns_widget)
        btns_layout.setContentsMargins(0, 0, 0, 0)

        copy_to_clipboard_btn = QtWidgets.QPushButton(
            "Copy to clipboard", btns_widget
        )
        export_to_file_btn = QtWidgets.QPushButton(
            "Export", btns_widget
        )
        btns_layout.addWidget(QtWidgets.QWidget(btns_widget), 1)
        btns_layout.addWidget(copy_to_clipboard_btn)
        btns_layout.addWidget(export_to_file_btn)

        copy_to_clipboard_btn.clicked.connect(self._on_copy_to_clipboard)
        export_to_file_btn.clicked.connect(self._on_export_to_file)

        return btns_widget

    def _on_export_to_file(self):
        dst_dir_path = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Choose directory",
            os.path.expanduser("~"),
            QtWidgets.QFileDialog.ShowDirsOnly
        )
        if not dst_dir_path or not os.path.exists(dst_dir_path):
            return

        filepath = extract_ayon_info_to_file(
            dst_dir_path, addons_manager=self._addons_manager
        )
        title = "Extraction done"
        message = "Extraction is done. Destination filepath is \"{}\"".format(
            filepath.replace("\\", "/")
        )
        dialog = QtWidgets.QMessageBox(self)
        dialog.setIcon(QtWidgets.QMessageBox.NoIcon)
        dialog.setWindowTitle(title)
        dialog.setText(message)
        dialog.exec_()

    def _on_copy_to_clipboard(self):
        all_data = get_all_current_info(self._addons_manager)
        all_data_str = json.dumps(all_data, indent=4)

        mime_data = QtCore.QMimeData()
        mime_data.setText(all_data_str)
        QtWidgets.QApplication.instance().clipboard().setMimeData(
            mime_data
        )


class InfoSubWidget(QtWidgets.QWidget):
    not_applicable = "N/A"

    def __init__(self, addons_manager=None, parent=None):
        super(InfoSubWidget, self).__init__(parent)

        self.env_view = None

        colors_data = style.get_colors_data()
        self._dim_color = colors_data["font-disabled"]
        self._highlight_color = colors_data["font-overridden"]

        info = get_all_current_info(addons_manager)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setAlignment(QtCore.Qt.AlignTop)
        main_layout.addWidget(
            self._create_info_widget(info["ayon"], info["ayon_user"]), 0
        )
        main_layout.addWidget(self._create_separator(), 0)
        main_layout.addWidget(
            self._create_workstation_widget(info["workstation"]), 0
        )
        main_layout.addWidget(self._create_separator(), 0)
        if "addons" in info:
            main_layout.addWidget(
                self._create_addons_widget(info["addons"]), 0
            )
            main_layout.addWidget(self._create_separator(), 0)
        main_layout.addWidget(self._create_environ_widget(), 0)
        main_layout.addWidget(self._create_separator(), 0)
        main_layout.addWidget(
            self._create_dependencies_widget(info["dependency_package"]), 0
        )
        main_layout.addStretch(1)

    def set_content_height(self, height):
        if self.env_view:
            self.env_view.setMinimumHeight(height)

    def set_scroll_enabled(self, value):
        if self.env_view:
            self.env_view.set_scroll_enabled(value)

    def _create_separator(self):
        separator_widget = QtWidgets.QWidget(self)
        separator_widget.setObjectName("Separator")
        separator_widget.setMinimumHeight(2)
        separator_widget.setMaximumHeight(2)
        return separator_widget

    def _create_label(self, text, parent, color=None, bold=False):
        label = QtWidgets.QLabel(text, parent)
        label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        styles = []
        if color:
            styles.append(f"color: {color};")
        if bold:
            styles.append("font-weight: bold;")
        if styles:
            label.setStyleSheet(" ".join(styles))
        return label

    def _create_grid_widget(self):
        widget = QtWidgets.QWidget(self)
        layout = QtWidgets.QGridLayout(widget)
        # Add spacer to last column
        layout.addWidget(QtWidgets.QWidget(widget), 0, 3)
        layout.setColumnStretch(3, 1)
        return widget, layout

    def _add_row(self, layout, label, *value_widgets):
        row = layout.rowCount()
        layout.addWidget(QtWidgets.QLabel(label), row, 0, 1, 1)
        if len(value_widgets) == 1:
            layout.addWidget(value_widgets[0], row, 1, 1, 2)
            return

        values_widget = QtWidgets.QWidget(layout.parentWidget())
        values_layout = QtWidgets.QHBoxLayout(values_widget)
        values_layout.setContentsMargins(0, 0, 0, 0)
        for widget in value_widgets:
            values_layout.addWidget(widget, 0)
        values_layout.addStretch(1)
        layout.addWidget(values_widget, row, 1, 1, 2)

    def _create_bundle_mode_widget(self, bundle_mode, parent):
        widget = QtWidgets.QWidget(parent)
        icon_label = QtWidgets.QLabel(widget)
        icon_size = self.fontMetrics().height()
        icon_label.setPixmap(
            QtGui.QIcon(resources.get_ayon_icon_filepath()).pixmap(
                icon_size, icon_size
            )
        )
        layout = QtWidgets.QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(self._create_label("(", widget, self._dim_color), 0)
        layout.addWidget(icon_label, 0)
        layout.addWidget(
            self._create_label(f"{bundle_mode})", widget, self._dim_color), 0
        )
        return widget

    def _create_workstation_widget(self, workstation_info):
        key_label_mapping = {
            "system_version": "System:",
            "site_id": "Site ID:",
            "username": "Username:",
            "hostname": "Hostname:",
            "host_ip": "Host IP:",
        }

        wokstation_info_widget = CollapsibleWidget("Workstation info", self)

        info_widget, info_layout = self._create_grid_widget()
        for key, label in key_label_mapping.items():
            self._add_row(
                info_layout,
                label,
                self._create_label(workstation_info[key], info_widget),
            )

        wokstation_info_widget.set_content_widget(info_widget)
        wokstation_info_widget.toggle_content()

        return wokstation_info_widget

    def _create_addons_widget(self, addons_info):
        addons_widget = CollapsibleWidget("Add-ons", self)

        content_widget, content_layout = self._create_grid_widget()
        for column, title in enumerate(("Name", "Version", "Server version")):
            content_layout.addWidget(
                self._create_label(title, content_widget, bold=True),
                0, column, 1, 1
            )

        for addon_info in addons_info:
            row = content_layout.rowCount()
            version = addon_info["version"]
            server_version = addon_info["server_version"]
            version_color = self._dim_color
            if version is None:
                version = ""
            elif server_version and version != server_version:
                version_color = self._highlight_color

            server_version_color = None
            if server_version is None:
                server_version = "-"
                server_version_color = self._dim_color

            for column, label_widget in enumerate((
                self._create_label(addon_info["name"], content_widget),
                self._create_label(version, content_widget, version_color),
                self._create_label(
                    server_version, content_widget, server_version_color
                ),
            )):
                content_layout.addWidget(label_widget, row, column, 1, 1)

        addons_widget.set_content_widget(content_widget)

        return addons_widget

    def _create_dependencies_widget(self, dependency_package):
        dependencies_widget = CollapsibleWidget("Dependencies", self)

        content_widget, content_layout = self._create_grid_widget()
        if dependency_package is None:
            content_layout.addWidget(
                self._create_label(
                    "No dependency package is used.",
                    content_widget,
                    self._dim_color,
                ),
                0, 0, 1, 3
            )
            dependencies_widget.set_content_widget(content_widget)
            return dependencies_widget

        package_label = self._create_label(
            dependency_package["name"], content_widget, bold=True
        )
        package_label.setToolTip(dependency_package["path"])
        content_layout.addWidget(package_label, 0, 0, 1, 3)
        for name, version in dependency_package["packages"].items():
            row = content_layout.rowCount()
            content_layout.addWidget(
                self._create_label(name, content_widget), row, 0, 1, 1
            )
            content_layout.addWidget(
                self._create_label(version, content_widget), row, 1, 1, 1
            )

        dependencies_widget.set_content_widget(content_widget)
        return dependencies_widget

    def _create_environ_widget(self):
        env_widget = CollapsibleWidget("Environments", self)

        env_view = EnvironmentsView(env_widget)
        env_view.setMinimumHeight(300)
        env_widget.set_content_widget(env_view)

        self.env_view = env_view

        return env_widget

    def _create_info_widget(self, ayon_info, user_info):
        """Create widget with information about application."""

        username = user_info["name"]
        if user_info["full_name"]:
            username = f"{user_info['full_name']} ({username})"

        info_widget, info_layout = self._create_grid_widget()

        title_label = QtWidgets.QLabel(info_widget)
        title_label.setText("Application information")
        title_label.setStyleSheet("font-weight: bold;")
        info_layout.addWidget(title_label, 0, 0, 1, 3)

        self._add_row(
            info_layout,
            "AYON Server:",
            self._create_label(ayon_info["server_url"], info_widget),
            self._create_label(
                f"({ayon_info['server_version']})",
                info_widget,
                self._dim_color,
            ),
        )
        self._add_row(
            info_layout,
            "AYON Bundle:",
            self._create_label(ayon_info["bundle_name"], info_widget),
            self._create_bundle_mode_widget(
                ayon_info["bundle_mode"], info_widget
            ),
        )
        self._add_row(
            info_layout,
            "AYON Username:",
            self._create_label(username, info_widget),
            self._create_label(
                f"({user_info['level']})", info_widget, self._dim_color
            ),
        )
        self._add_row(
            info_layout,
            "AYON Executable:",
            self._create_label(ayon_info["executable"], info_widget),
        )
        self._add_row(
            info_layout,
            "AYON Launcher:",
            self._create_label(
                ayon_info["ayon_launcher_version"] or self.not_applicable,
                info_widget,
            ),
            self._create_label(
                f"({ayon_info['version_type']})",
                info_widget,
                self._dim_color,
            ),
        )
        self._add_row(
            info_layout,
            "Python:",
            self._create_label(ayon_info["python_version"], info_widget),
            self._create_label(
                f"({ayon_info['python_architecture']})",
                info_widget,
                self._dim_color,
            ),
        )
        return info_widget
