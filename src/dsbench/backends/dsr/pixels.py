"""Reading fight state from screen pixels.

This needs no access to the game's memory. Bars and banners are measured in
regions given as fractions of the game window, so they work at any
resolution once calibrated with `dsbench calibrate` (16:9, HUD on).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from PIL.Image import Image

# A bar must be lit within this fraction of its left end to count as a bar.
BAR_START = 0.05

Region = tuple[float, float, float, float]  # x0, y0, x1, y1 as fractions


@dataclass
class PixelConfig:
    player_hp: Region
    player_stamina: Region
    boss_hp: Region
    death_banner: Region
    victory_banner: Region
    banner_ratio: float = 0.015

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PixelConfig:
        regions = {k: tuple(v) for k, v in data["regions"].items()}
        return cls(**regions, banner_ratio=float(data.get("banner_ratio", 0.015)))


def _is_red(p: tuple[int, int, int]) -> bool:
    r, g, b = p[:3]
    return r > 90 and r > 2 * g and r > 2 * b


def _is_player_hp(p: tuple[int, int, int]) -> bool:
    """The player's health bar, which the HUD can draw much darker than a banner."""
    r, g, b = p[:3]
    return r > 45 and r > 2 * g and r > 2 * b


def _is_player_stamina(p: tuple[int, int, int]) -> bool:
    r, g, b = p[:3]
    return g > 40 and g > 1.25 * r and g > 1.25 * b


def _is_gold(p: tuple[int, int, int]) -> bool:
    r, g, b = p[:3]
    return r > 150 and g > 110 and b < 0.6 * g and r >= g


def _crop(img: Image, region: Region) -> Image:
    w, h = img.size
    x0, y0, x1, y1 = region
    return img.crop(
        (
            int(x0 * w),
            int(y0 * h),
            max(int(x1 * w), int(x0 * w) + 1),
            max(int(y1 * h), int(y0 * h) + 1),
        )
    )


def bar_fraction(
    img: Image, region: Region, predicate: Callable[[tuple[int, int, int]], bool] = _is_red
) -> float:
    """Fraction of a left-to-right bar that is filled.

    A column counts as filled when most pixels in it match the colour; the
    result is the rightmost filled column over the region width, which is
    robust to small gaps from text or effects over the bar. Bars fill from the
    left, so colour that starts further along (such as a glowing orange message
    on the ground) is not a bar and reads as 0.
    """
    crop = _crop(img, region).convert("RGB")
    w, h = crop.size
    px = crop.load()
    assert px is not None
    leftmost = rightmost = -1
    for x in range(w):
        hits = sum(1 for y in range(h) if predicate(cast("tuple[int, int, int]", px[x, y])))
        if hits * 2 >= h:
            if leftmost < 0:
                leftmost = x
            rightmost = x
    if leftmost > BAR_START * w:
        return 0.0
    return (rightmost + 1) / w if w else 0.0


def colour_ratio(
    img: Image, region: Region, predicate: Callable[[tuple[int, int, int]], bool]
) -> float:
    raw = _crop(img, region).convert("RGB").tobytes()
    n = len(raw) // 3
    hits = sum(1 for i in range(0, n * 3, 3) if predicate((raw[i], raw[i + 1], raw[i + 2])))
    return hits / n if n else 0.0


@dataclass
class PixelReading:
    player_hp: float
    player_stamina: float
    boss_hp: float
    death_banner: bool
    victory_banner: bool


def read_pixels(img: Image, cfg: PixelConfig) -> PixelReading:
    return PixelReading(
        player_hp=bar_fraction(img, cfg.player_hp, _is_player_hp),
        player_stamina=bar_fraction(img, cfg.player_stamina, _is_player_stamina),
        boss_hp=bar_fraction(img, cfg.boss_hp, _is_red),
        death_banner=colour_ratio(img, cfg.death_banner, _is_red) >= cfg.banner_ratio,
        victory_banner=colour_ratio(img, cfg.victory_banner, _is_gold) >= cfg.banner_ratio,
    )


def is_title_screen(img: Image) -> bool:
    """Whether the title screen is showing: its white logo on black, with or without the menu."""

    def share(region: Region, test: Callable[[int], bool]) -> float:
        raw = _crop(img, region).convert("L").tobytes()
        return sum(1 for v in raw if test(v)) / len(raw)

    logo = share((0.09, 0.36, 0.92, 0.55), lambda v: v > 200)
    return 0.2 < logo < 0.4 and share((0.0, 0.0, 1.0, 0.3), lambda v: v < 25) > 0.9


def draw_regions(img: Image, cfg: PixelConfig) -> Image:
    """Return a copy of the image with the configured regions outlined."""
    from PIL import ImageDraw

    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    w, h = out.size
    colours = {
        "player_hp": (255, 0, 0),
        "player_stamina": (0, 255, 0),
        "boss_hp": (255, 0, 255),
        "death_banner": (255, 255, 0),
        "victory_banner": (0, 255, 255),
    }
    for name, colour in colours.items():
        x0, y0, x1, y1 = getattr(cfg, name)
        d.rectangle([x0 * w, y0 * h, x1 * w, y1 * h], outline=colour, width=2)
        d.text((x0 * w + 2, y1 * h + 2), name, fill=colour)
    return out
