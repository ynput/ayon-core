"""checkbox"""

from __future__ import annotations

from qtpy.QtCore import (
    QEasingCurve,
    QRect,
    QSize,
    QVariantAnimation,
    QPoint,
    Qt,
)
from qtpy.QtGui import QPainter, QPaintEvent, QFont
from qtpy.QtWidgets import QCheckBox, QSizePolicy, QStyle, QStyleOptionButton

from ..style_types import get_ayon_style
from ..variants import QCheckBoxVariants
from .style_mixin import StyleMixin


class AYCheckBox(StyleMixin, QCheckBox):
    """AYON styled checkbox widget.

    Overrides Qt's stylesheet painting with AYONStyle custom rendering.

    Args:
        *args: Positional arguments passed to QCheckBox.
        **kwargs: Keyword arguments passed to QCheckBox.
    """

    Variants = QCheckBoxVariants

    _TOGGLE_ANIMATION_DURATION = 120

    def __init__(
        self,
        *args,
        variant: Variants = Variants.Default,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._variant_str = variant.value
        self._style_dict = None
        self.setStyle(get_ayon_style())

        # Animated toggle position, only used while the toggle animation
        # runs. See 'toggle_progress'.
        self._toggle_progress = self._state_progress()
        self._toggle_anim = QVariantAnimation(self)
        self._toggle_anim.setDuration(self._TOGGLE_ANIMATION_DURATION)
        self._toggle_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._toggle_anim.valueChanged.connect(self._on_toggle_anim_changed)
        self.stateChanged.connect(self._on_state_changed)

        if variant == AYCheckBox.Variants.Button:
            # Use a fixed size policy instead of 'setFixedSize' so the size
            # follows text/font changes.
            self.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )

    @property
    def toggle_progress(self) -> float:
        """Toggle position, 0.0 (unchecked) to 1.0 (checked).

        Read by the CheckboxDrawer to paint the sliding toggle. Follows the
        check state unless the toggle is animating, so it is also correct
        when the state was set while signals were blocked and 'toggled'
        was not emitted.
        """
        if self.is_animating():
            return self._toggle_progress
        return self._state_progress()

    def is_animating(self) -> bool:
        """Whether the toggle slider is currently animating."""
        return self._toggle_anim.state() == QVariantAnimation.State.Running

    def _state_progress(self) -> float:
        state = self.checkState()
        if state == Qt.CheckState.Checked:
            return 1.0
        if state == Qt.CheckState.PartiallyChecked:
            return 0.5
        return 0.0

    def nextCheckState(self) -> None:
        """Click toggles between checked and unchecked.

        Partially checked state can be only set with 'setCheckState'.
        """
        if self.checkState() == Qt.CheckState.Checked:
            self.setCheckState(Qt.CheckState.Unchecked)
        else:
            self.setCheckState(Qt.CheckState.Checked)

    def _on_state_changed(self, _state) -> None:
        target = self._state_progress()
        # Start from the drawn position. It is outdated when the state was
        # changed while signals were blocked and nothing was painted since.
        start = self._toggle_progress
        if not self.is_animating() and start == target:
            start = 1.0 - target
        self._toggle_anim.stop()
        if not (self.isVisible() and self.isEnabled()):
            # Do not animate hidden or disabled checkboxes.
            self._toggle_progress = target
            self.update()
            return
        self._toggle_anim.setStartValue(start)
        self._toggle_anim.setEndValue(target)
        self._toggle_anim.start()

    def _on_toggle_anim_changed(self, value: float) -> None:
        self._toggle_progress = float(value)
        self.update()

    @property
    def style_dict(self):
        if self._style_dict is None:
            self._style_dict = get_ayon_style().model.get_style(
                "QCheckBox", variant=self._variant_str
            )
            self._style_dict.set_context(self)
        return self._style_dict

    def initStyleOption(self, option: QStyleOptionButton) -> None:
        """Initialize the style option with the default implementation, then
        override any properties needed for our custom painting.

        Args:
            option: The style option to initialize.
        """
        super().initStyleOption(option)
        option.fontMetrics = self.fontMetrics()

    def paintEvent(self, arg__1: QPaintEvent) -> None:
        """Render the checkbox using the AYON custom style.

        Args:
            arg__1: The paint event delivered by Qt.
        """
        if not self.is_animating():
            # State may change while signals are blocked.
            self._toggle_progress = self._state_progress()

        p = QPainter(self)
        p.setFont(self.font())

        option = QStyleOptionButton()
        self.initStyleOption(option)
        _style = get_ayon_style()

        if not self.isEnabled():
            # Fade the whole checkbox, the toggle is painted with its
            # checked / unchecked colors only.
            disabled_style = _style.model.get_style(
                "QCheckBox", variant=self._variant_str, state="disabled"
            )
            p.setOpacity(disabled_style.get("opacity", 1.0))

        _expanding = self.sizePolicy().horizontalPolicy() in (
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        if _expanding:
            ind_w = _style.pixelMetric(
                QStyle.PixelMetric.PM_IndicatorWidth, option, self
            )
            ind_h = _style.pixelMetric(
                QStyle.PixelMetric.PM_IndicatorHeight, option, self
            )
            spacing = _style.pixelMetric(
                QStyle.PixelMetric.PM_CheckBoxLabelSpacing, option, self
            )
            cy = self.height() // 2

            ind_opt = QStyleOptionButton(option)
            ind_opt.rect = QRect(0, cy - ind_h // 2, ind_w, ind_h)
            _style.drawPrimitive(
                QStyle.PrimitiveElement.PE_IndicatorCheckBox, ind_opt, p, self
            )

            label_opt = QStyleOptionButton(option)
            label_opt.rect = QRect(
                ind_w + spacing,
                0,
                self.width() - ind_w - spacing,
                self.height(),
            )
            _style.drawControl(
                QStyle.ControlElement.CE_CheckBoxLabel, label_opt, p, self
            )
        else:
            _style.drawControl(
                QStyle.ControlElement.CE_CheckBox, option, p, self
            )

    def _indicator_on_right(self) -> bool:
        return self.style_dict.get("indicator-position", "left") == "right"

    def _content_size(self) -> QSize:
        """Size of the painted [indicator + label] group.

        Computed only from the AYON style metrics and the style font
        (``self.fontMetrics()``) used for painting. ``QCheckBox.sizeHint``
        must not be used as it measures with the C++ widget font, which
        may differ (e.g. when an application stylesheet sets a font).
        """
        option = QStyleOptionButton()
        self.initStyleOption(option)
        _style = get_ayon_style()
        ind_w = _style.pixelMetric(
            QStyle.PixelMetric.PM_IndicatorWidth, option, self
        )
        ind_h = _style.pixelMetric(
            QStyle.PixelMetric.PM_IndicatorHeight, option, self
        )
        text = self.text()
        if not text:
            return QSize(ind_w, ind_h)

        spacing = _style.pixelMetric(
            QStyle.PixelMetric.PM_CheckBoxLabelSpacing, option, self
        )
        text_size = _style.itemTextRect(
            self.fontMetrics(),
            QRect(),
            Qt.TextFlag.TextShowMnemonic,
            False,
            text,
        ).size()
        # Qt adds 4px label margins (see QCommonStyle CT_CheckBox).
        return QSize(
            ind_w + spacing + text_size.width() + 4,
            max(ind_h, text_size.height() + 4),
        )

    def sizeHint(self) -> QSize:
        size = self._content_size()
        if self._variant_str == AYCheckBox.Variants.Button.value:
            h_pad, v_pad = self.style_dict.get("padding", [6, 6])
            size += QSize(h_pad * 2, v_pad * 2)
        return size

    def minimumSizeHint(self) -> QSize:
        # QCheckBox.minimumSizeHint returns its own cached sizeHint, make
        # sure the custom one is used.
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:
        """Clickable area matching what is actually painted.

        Qt's default uses 'SE_CheckBoxClickRect' (left aligned indicator +
        text) which does not match the centered '[label  toggle]' layout
        of right-indicator variants nor the button background.
        """
        if (
            self._variant_str == AYCheckBox.Variants.Button.value
            or self._indicator_on_right()
        ):
            return self.rect().contains(pos)
        content = self._content_size()
        if self.sizePolicy().horizontalPolicy() in (
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        ):
            # Label is painted over the remaining width.
            content.setWidth(self.width())
        rect = QRect(0, 0, content.width(), self.height())
        return rect.intersected(self.rect()).contains(pos)

    def set_font(self, font: QFont) -> None:
        super().set_font(font)
        self.updateGeometry()
