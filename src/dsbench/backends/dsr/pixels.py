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

# Banner text runs across the screen, so gold must show in this share of the
# columns. A bonfire's flame is just as gold but only fills a few of them.
BANNER_COLUMNS = 20
BANNER_SPREAD = 0.6

# A bar must be lit within this fraction of its left end to count as a bar.
BAR_START = 0.05

# The player's health bar reads below this when it is empty or hidden.
EMPTY_HP = 0.02

# Widest break allowed in a boss bar, as a share of its region.
BOSS_BAR_GAP = 0.05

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


def boss_bar_fraction(img: Image, region: Region) -> float:
    """Fill of the boss bar, rejecting red scenery that is not shaped like one.

    A bar is one unbroken run from the left and only a few pixels tall, so red
    that carries on both above and below it belongs to something else.
    """
    fraction = bar_fraction(img, region, _is_red)
    if not fraction:
        return 0.0
    x0, y0, x1, y1 = region
    height = y1 - y0
    end = x0 + fraction * (x1 - x0)
    above = (x0, y0 - 2 * height, end, y0 - height)
    below = (x0, y1 + height, end, y1 + 2 * height)
    if min(colour_ratio(img, above, _is_red), colour_ratio(img, below, _is_red)) >= 0.5:
        return 0.0
    crop = _crop(img, (x0, y0, end, y1)).convert("RGB")
    w, h = crop.size
    px = crop.load()
    assert px is not None
    max_gap = BOSS_BAR_GAP * (x1 - x0) * img.size[0]
    gap = 0
    for x in range(w):
        hits = sum(1 for y in range(h) if _is_red(cast("tuple[int, int, int]", px[x, y])))
        gap = 0 if hits * 2 >= h else gap + 1
        if gap > max_gap:
            return 0.0
    return fraction


def colour_ratio(
    img: Image, region: Region, predicate: Callable[[tuple[int, int, int]], bool]
) -> float:
    raw = _crop(img, region).convert("RGB").tobytes()
    n = len(raw) // 3
    hits = sum(1 for i in range(0, n * 3, 3) if predicate((raw[i], raw[i + 1], raw[i + 2])))
    return hits / n if n else 0.0


def is_banner_text(img: Image, region: Region) -> bool:
    """Whether gold is spread across the region like text, not gathered like a flame."""
    x0, y0, x1, y1 = region
    step = (x1 - x0) / BANNER_COLUMNS
    lit = sum(
        colour_ratio(img, (x0 + i * step, y0, x0 + (i + 1) * step, y1), _is_gold) > 0.01
        for i in range(BANNER_COLUMNS)
    )
    return lit >= BANNER_SPREAD * BANNER_COLUMNS


@dataclass
class PixelReading:
    player_hp: float
    player_stamina: float
    boss_hp: float
    death_banner: bool
    victory_banner: bool
    banner_text: bool = False  # the gold is laid out like text: a banner of some kind


def read_pixels(img: Image, cfg: PixelConfig) -> PixelReading:
    gold = colour_ratio(img, cfg.victory_banner, _is_gold) >= cfg.banner_ratio
    player_hp = bar_fraction(img, cfg.player_hp, _is_player_hp)
    red_banner = colour_ratio(img, cfg.death_banner, _is_red) >= cfg.banner_ratio
    return PixelReading(
        player_hp=player_hp,
        player_stamina=bar_fraction(img, cfg.player_stamina, _is_player_stamina),
        boss_hp=boss_bar_fraction(img, cfg.boss_hp),
        # Red scenery fills the banner area too, but nobody dies with health left.
        death_banner=red_banner and player_hp < EMPTY_HP,
        victory_banner=gold,
        banner_text=gold and is_banner_text(img, cfg.victory_banner),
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
