from __future__ import annotations

from functools import lru_cache
from typing import NamedTuple

from qtpy.QtGui import QColor


@lru_cache(maxsize=256)
def relative_luminance(
    r: int, g: int, b: int, *_unused: object
) -> float:
    """Calculate relative luminance of a color, i.e. sRGB luminance in
    linear space.

    Args:
        r: Red component (0-255).
        g: Green component (0-255).
        b: Blue component (0-255).
        *_unused: Trailing components (e.g. alpha from
            ``QColor.toTuple()``) are accepted and ignored so callers
            can splat a 3- or 4-tuple directly.

    Returns:
        sRGB relative luminance in [0.0, 1.0].
    """
    comp = [r, g, b]
    for i in range(3):
        comp[i] /= 255
        if comp[i] <= 0.03928:
            comp[i] /= 12.92
        else:
            comp[i] = ((comp[i] + 0.055) / 1.055) ** 2.4
    return comp[0] * 0.2126 + comp[1] * 0.7152 + comp[2] * 0.0722


def contrast_ratio(lum1: float, lum2: float) -> float:
    """Calculate the contrast ratio between two relative luminance values
    per WCAG 2.1.

    The contrast ratio ranges from 1:1 (no contrast) to 21:1 (maximum,
    black vs white). WCAG recommends:
    - 4.5:1 minimum for normal text (AA)
    - 7:1 minimum for enhanced contrast (AAA)
    - 3:1 minimum for large text or UI components
    """
    if lum1 > lum2:
        return (lum1 + 0.05) / (lum2 + 0.05)
    return (lum2 + 0.05) / (lum1 + 0.05)


@lru_cache(maxsize=256)
def _compute_color_for_contrast_rgba(
    background: tuple,  # (r, g, b, a)
    foreground: tuple,  # (r, g, b, a)
    min_contrast_ratio: float = 4.5,
) -> tuple:
    """Internal cached implementation returning an immutable RGBA tuple.

    Cached separately from :func:`compute_color_for_contrast` so that
    the public function can always return a fresh :class:`QColor`
    instance — mutating the result of a cached function would otherwise
    poison the cache for subsequent identical inputs.

    Args:
        background: Background color as ``(r, g, b, a)``.
        foreground: Foreground color as ``(r, g, b, a)``.
        min_contrast_ratio: Target minimum contrast ratio.

    Returns:
        Adjusted color as an immutable ``(r, g, b, a)`` tuple.
    """
    bg_lum = relative_luminance(*background)
    fg_lum = relative_luminance(*foreground)

    # Check if already sufficient
    current_ratio = contrast_ratio(bg_lum, fg_lum)
    if current_ratio >= min_contrast_ratio:
        return tuple(foreground)

    fg_col = QColor(*foreground)

    # Get HSL components (hue, saturation preserved)
    h = fg_col.hslHueF()
    s = fg_col.hslSaturationF()
    original_l = fg_col.lightnessF()

    # Determine if we should lighten or darken based on background
    # Use luminance midpoint (0.1791 for 4.5:1 contrast with both black/white)
    should_lighten = bg_lum < 0.1791

    # Binary search for optimal lightness
    if should_lighten:
        low, high = original_l, 1.0
        # return QColor("white")
    else:
        low, high = 0.0, original_l
        # return QColor("black")

    result = QColor(
        fg_col.red(),
        fg_col.green(),
        fg_col.blue(),
        fg_col.alpha(),
    )
    original_alpha = result.alpha()

    # Binary search (8 iterations gives ~0.4% precision)
    for _ in range(8):
        mid = (low + high) * 0.5
        result.setHslF(h if h >= 0 else 0.0, s, mid)
        result.setAlpha(original_alpha)  # Preserve alpha

        test_lum = relative_luminance(*result.toRgb().toTuple())
        test_ratio = contrast_ratio(bg_lum, test_lum)

        if test_ratio >= min_contrast_ratio:
            if should_lighten:
                high = mid  # Can use darker shade
            else:
                low = mid  # Can use lighter shade
        else:
            if should_lighten:
                low = mid  # Need lighter
            else:
                high = mid  # Need darker

    # Final adjustment to ensure we meet the threshold
    final_l = high if should_lighten else low
    result.setHslF(h if h >= 0 else 0.0, s, max(0.0, min(1.0, final_l)))
    result.setAlpha(original_alpha)  # Preserve alpha
    result = result.toRgb()

    # Verify and fallback to black/white if HSL adjustment isn't enough
    final_ratio = contrast_ratio(bg_lum, relative_luminance(*result.toTuple()))
    if final_ratio < min_contrast_ratio:
        # HSL adjustment insufficient (saturated colors can't reach target)
        # Fall back to black or white
        white_ratio = 1.05 / (bg_lum + 0.05)
        black_ratio = (bg_lum + 0.05) * 20.0
        result = (
            QColor(255, 255, 255, original_alpha)
            if white_ratio > black_ratio
            else QColor(0, 0, 0, original_alpha)
        )
    return tuple(result.toTuple())


def compute_color_for_contrast(
    background: tuple,
    foreground: tuple,
    min_contrast_ratio: float = 4.5,
) -> QColor:
    """Adjust foreground color to achieve minimum contrast with background.

    Preserves the hue and saturation of the original foreground color,
    adjusting only the lightness to achieve the required contrast ratio.

    The heavy computation is memoized via
    :func:`_compute_color_for_contrast_rgba`; this wrapper always
    returns a fresh :class:`QColor` instance so callers may mutate it
    safely without poisoning the cache.

    Args:
        background: The background color as ``(r, g, b, a)``.
        foreground: The foreground color as ``(r, g, b, a)``.
        min_contrast_ratio: Target minimum contrast ratio (default 4.5).

    Returns:
        A new :class:`QColor` with adjusted lightness meeting the
        requested contrast ratio (or the original colour when contrast
        was already sufficient).
    """
    rgba = _compute_color_for_contrast_rgba(
        tuple(background), tuple(foreground), min_contrast_ratio
    )
    return QColor(*rgba)


class PillColors(NamedTuple):
    """Colours of a value shown as a pill.

    Attributes:
        background: Fill colour.
        border: Inner border colour, ``None`` for a filled pill.
        text: Text and icon colour.
    """

    background: str
    border: str | None
    text: str


PILL_DARK_TEXT = "#1a1e23"
PILL_LIGHT_TEXT = "#f4f5f5"
# OKLCH lightness of each part of a tinted pill on the dark theme, and the
# share of the colour's chroma it keeps
_TINT_TONES = {
    "background": (0.34, 0.4),
    "border": (0.39, 0.6),
    "text": (0.9, 0.8),
}


def _to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _to_gamma(c: float) -> float:
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * c ** (1 / 2.4) - 0.055


def _rgb_to_oklab(rgb: tuple[float, float, float]) -> tuple[float, ...]:
    r, g, b = (_to_linear(c) for c in rgb)
    lc = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    mc = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    sc = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * lc + 0.793617785 * mc - 0.0040720468 * sc,
        1.9779984951 * lc - 2.428592205 * mc + 0.4505937099 * sc,
        0.0259040371 * lc + 0.7827717662 * mc - 0.808675766 * sc,
    )


def _oklab_to_linear(
    lightness: float, a: float, b: float
) -> tuple[float, float, float]:
    lc = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    mc = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    sc = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3
    return (
        4.0767416621 * lc - 3.3077115913 * mc + 0.2309699292 * sc,
        -1.2684380046 * lc + 2.6097574011 * mc - 0.3413193965 * sc,
        -0.0041960863 * lc - 0.7034186147 * mc + 1.707614701 * sc,
    )


def _from_lightness(lightness: float, a: float, b: float) -> tuple[int, ...]:
    """Colour at OKLab ``lightness`` with the hue of ``a``/``b``.

    Chroma is reduced until the colour fits sRGB.
    """
    def in_gamut(scale: float) -> bool:
        return all(
            -1e-4 <= c <= 1 + 1e-4
            for c in _oklab_to_linear(lightness, a * scale, b * scale)
        )

    scale = 1.0
    if not in_gamut(scale):
        low, high = 0.0, 1.0
        for _ in range(16):
            mid = (low + high) / 2
            if in_gamut(mid):
                low = mid
            else:
                high = mid
        scale = low
    return tuple(
        round(_to_gamma(min(1.0, max(0.0, c))) * 255)
        for c in _oklab_to_linear(lightness, a * scale, b * scale)
    )


def _ensure_contrast(
    rgb: tuple[int, ...], background: tuple[int, ...], min_contrast: float
) -> tuple[int, ...]:
    """Move ``rgb`` along OKLab lightness until it reads on ``background``."""
    bg_lum = relative_luminance(*background)

    def passes(color: tuple[int, ...]) -> bool:
        lum = relative_luminance(*color)
        return contrast_ratio(lum, bg_lum) >= min_contrast

    if passes(rgb):
        return rgb
    darken = contrast_ratio(0.0, bg_lum) >= contrast_ratio(1.0, bg_lum)
    end = 0.0 if darken else 1.0
    lightness, a, b = _rgb_to_oklab(tuple(c / 255 for c in rgb))
    low, high = 0.0, 1.0
    for _ in range(20):
        mid = (low + high) / 2
        if passes(_from_lightness(lightness + (end - lightness) * mid, a, b)):
            high = mid
        else:
            low = mid
    return _from_lightness(lightness + (end - lightness) * high, a, b)


def _to_hex(rgb: tuple[int, ...]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


@lru_cache(maxsize=256)
def get_pill_colors(color: str, filled: bool = False) -> PillColors:
    """Colours for a value shown as a pill, matching the web frontend.

    A filled pill (a status) keeps ``color`` as its fill with dark or light
    text, whichever reads. Any other coloured value (a tag) is tinted: a
    dark shade of ``color`` with a border a step stronger and light text in
    the same hue.

    Args:
        color: Colour of the value, any format ``QColor`` accepts.
        filled: Fill the pill with ``color`` instead of tinting it.

    Returns:
        Colours of the pill as hex strings.
    """
    rgb = QColor(color).getRgb()[:3]
    if filled:
        dark_lum = relative_luminance(*QColor(PILL_DARK_TEXT).getRgb())
        readable = contrast_ratio(relative_luminance(*rgb), dark_lum) >= 4.5
        text = PILL_DARK_TEXT if readable else PILL_LIGHT_TEXT
        return PillColors(_to_hex(rgb), None, text)

    lightness, a, b = _rgb_to_oklab(tuple(c / 255 for c in rgb))
    tones = {
        key: _from_lightness(tone_lightness, a * chroma, b * chroma)
        for key, (tone_lightness, chroma) in _TINT_TONES.items()
        if key != "text"
    }
    text_lightness, text_chroma = _TINT_TONES["text"]
    text = _from_lightness(
        max(lightness, text_lightness), a * text_chroma, b * text_chroma
    )
    text = _ensure_contrast(text, tones["background"], 4.5)
    return PillColors(
        _to_hex(tones["background"]), _to_hex(tones["border"]), _to_hex(text)
    )
