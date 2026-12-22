from __future__ import annotations

try:
    import commonmark
except Exception:
    commonmark = None

from qtpy import QtWidgets, QtCore

from ayon_core.tools.publisher.abstract import AbstractPublisherFrontend


class HelpWidget(QtWidgets.QWidget):
    """Widget showing help for single functionality."""

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)

        # TODO add hints what to help with?
        detail_description_input = QtWidgets.QTextEdit(self)
        detail_description_input.setObjectName("CreatorDetailedDescription")
        detail_description_input.setTextInteractionFlags(
            QtCore.Qt.TextBrowserInteraction
        )

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(detail_description_input, 1)

        self._detail_description_input = detail_description_input

        self.set_detailed_text()

    def set_detailed_text(
        self, text: str | None = None, creator_label: str | None = None
    ) -> None:
        if not text:
            placeholder = "No help available."
            if creator_label:
                placeholder = f"No help available for {creator_label} creator."
            self._detail_description_input.clear()
            self._detail_description_input.setPlaceholderText(placeholder)
            return

        if commonmark:
            html = commonmark.commonmark(text)
            self._detail_description_input.setHtml(html)
        elif hasattr(self._detail_description_input, "setMarkdown"):
            self._detail_description_input.setMarkdown(text)
        else:
            self._detail_description_input.setText(text)


class HelpDialog(QtWidgets.QDialog):
    default_width = 530
    default_height = 340

    def __init__(
        self, controller: AbstractPublisherFrontend, parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)

        self.setWindowTitle("Help dialog")

        help_content = HelpWidget(self)

        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setContentsMargins(11, 11, 11, 11)
        main_layout.setSpacing(6)
        main_layout.addWidget(help_content, 1)

        controller.register_event_callback(
            "show.detailed.help", self._on_help_request
        )

        self._controller: AbstractPublisherFrontend = controller

        self._help_content = help_content

    def _on_help_request(self, event) -> None:
        self.set_detailed_text(
            event.get("message"), event.get("creator_label")
        )

    def set_detailed_text(
        self, text: str | None = None, creator_label: str | None = None
    ) -> None:
        self._help_content.set_detailed_text(text, creator_label)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.resize(self.default_width, self.default_height)
