"""Draws the panel image and the dock icon with Pillow (no fonts or assets required
beyond whatever TTF Pillow can find; trend arrows are drawn as shapes)."""
import math
import os
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from dexcom import Reading

W, H = 1280, 640
SIDEBAR_W = 220   # left = Test alert button, right = On/Off button (full height, so only x matters)

BG = (18, 20, 26, 255)
TEXT = (235, 238, 245, 255)
MUTED = (140, 146, 160, 255)
GREEN = (74, 214, 130, 255)
AMBER = (245, 190, 60, 255)
RED = (255, 90, 90, 255)
GREY = (110, 115, 128, 255)

FONT_CANDIDATES = [
    "DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "LiberationSans-Bold.ttf",
    "Arial Bold.ttf",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for name in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


# Arrow direction in degrees, 0 = right, positive = up. None = no arrow.
TREND_ANGLE = {1: 90, 2: 90, 3: 45, 4: 0, 5: -45, 6: -90, 7: -90}
TREND_DOUBLE = {1, 7}


def colour_for(mgdl: int, cfg: dict, stale: bool):
    if stale:
        return GREY
    if mgdl < cfg["urgent_low"] or mgdl > cfg["urgent_high"]:
        return RED
    if mgdl < cfg["low"] or mgdl > cfg["high"]:
        return AMBER
    return GREEN


def draw_arrow(d: ImageDraw.ImageDraw, cx, cy, angle_deg, size, colour, double=False):
    """Block arrow centred on (cx, cy) pointing at angle_deg (0=right, 90=up)."""
    a = math.radians(angle_deg)
    ux, uy = math.cos(a), -math.sin(a)  # screen y grows downwards
    px, py = -uy, ux

    def pt(along, across):
        return (cx + ux * along + px * across, cy + uy * along + py * across)

    def one(offset):
        L, shaft, head = size, size * 0.13, size * 0.34
        tail, neck, tip = -L * 0.5 + offset, L * 0.5 - head * 1.15 + offset, L * 0.5 + offset
        poly = [pt(tail, -shaft), pt(neck, -shaft), pt(neck, -head),
                pt(tip, 0), pt(neck, head), pt(neck, shaft), pt(tail, shaft)]
        d.polygon(poly, fill=colour)

    if double:
        one(-size * 0.22)
        one(size * 0.22)
    else:
        one(0)


def fmt_age(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    h, m = divmod(m, 60)
    return f"{h} h {m} min ago"


def display_value(r: Reading, units: str) -> str:
    if r.mgdl <= 40:
        return "LOW"
    if r.mgdl >= 400:
        return "HIGH"
    return f"{r.mmol:.1f}" if units == "mmol" else str(r.mgdl)


def _render_center(reading: Optional[Reading], cfg: dict, error: Optional[str] = None,
                   loading: bool = False) -> Image.Image:
    img = Image.new("RGBA", (W, H), BG)
    d = ImageDraw.Draw(img)
    units_label = "mmol/L" if cfg["units"] == "mmol" else "mg/dL"

    def centred(text, y, f, fill):
        w = d.textlength(text, font=f)
        d.text(((W - w) / 2, y), text, font=f, fill=fill)

    if reading is None:
        msg = "Fetching reading..." if loading else (error or "No recent readings")
        centred(msg, H / 2 - 30, font(44), MUTED if loading else AMBER)
        return img

    stale = reading.age_seconds > cfg["stale_minutes"] * 60
    col = colour_for(reading.mgdl, cfg, stale)
    val = display_value(reading, cfg["units"])
    vf = font(230 if len(val) <= 3 else 190)

    vw = d.textlength(val, font=vf)
    angle = TREND_ANGLE.get(reading.trend)
    arrow_w = 190 if angle is not None else 0
    total = vw + arrow_w
    x0 = (W - total) / 2
    d.text((x0, 95), val, font=vf, fill=col)
    if angle is not None:
        draw_arrow(d, x0 + vw + arrow_w / 2 + 10, 95 + 150, angle, 150, col,
                   double=reading.trend in TREND_DOUBLE)

    centred(units_label, 380, font(46), MUTED)
    trend_line = reading.trend_text
    if trend_line:
        centred(trend_line, 450, font(40), TEXT)
    age = fmt_age(reading.age_seconds)
    age_col = AMBER if stale else MUTED
    centred(("Old reading: " if stale else "") + age, 515, font(36), age_col)
    if error:
        centred("Update failed: " + error, 580, font(26), AMBER)
    return img


def render_icon(size: int = 256) -> Image.Image:
    """Dock icon: a blood-drop shape on a dark rounded square."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size // 5, fill=(28, 31, 40, 255))
    cx, cy, r = size / 2, size * 0.60, size * 0.22
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=RED)
    d.polygon([(cx, size * 0.17), (cx - r * 0.93, cy - r * 0.35), (cx + r * 0.93, cy - r * 0.35)],
              fill=RED)
    return img


def render_alert(reading: Reading, cfg: dict, level: str) -> Image.Image:
    """Banner shown in front of the player when glucose is low. Big, high contrast."""
    aw, ah = 1024, 360
    urgent = level == "urgent"
    bg = (200, 30, 40, 255) if urgent else (235, 160, 20, 255)
    fg = (255, 255, 255, 255) if urgent else (30, 22, 5, 255)

    img = Image.new("RGBA", (aw, ah), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, aw - 1, ah - 1], radius=56, fill=bg)
    d.rounded_rectangle([14, 14, aw - 15, ah - 15], radius=44, outline=fg, width=5)

    title = "URGENT LOW GLUCOSE" if urgent else "LOW GLUCOSE"
    tf = font(52)
    d.text(((aw - d.textlength(title, font=tf)) / 2, 40), title, font=tf, fill=fg)

    val = display_value(reading, cfg["units"])
    vf = font(150 if len(val) <= 3 else 120)
    angle = TREND_ANGLE.get(reading.trend)
    arrow_w = 130 if angle is not None else 0
    vw = d.textlength(val, font=vf)
    x0 = (aw - (vw + arrow_w)) / 2
    d.text((x0, 110), val, font=vf, fill=fg)
    if angle is not None:
        draw_arrow(d, x0 + vw + arrow_w / 2 + 6, 110 + 100, angle, 100, fg,
                   double=reading.trend in TREND_DOUBLE)

    sub = ("mmol/L" if cfg["units"] == "mmol" else "mg/dL") + "  -  " + fmt_age(reading.age_seconds)
    sf = font(34)
    d.text(((aw - d.textlength(sub, font=sf)) / 2, 292), sub, font=sf, fill=fg)
    return img


def button_at(x: float, width: float = W) -> Optional[str]:
    """Which side button a click at horizontal position x (in panel pixels) hits.
    Only x is used on purpose: the buttons are full-height, so it doesn't matter whether the
    headset reports vertical position from the top or the bottom."""
    if x < 0 or x > width:
        return None
    if x <= SIDEBAR_W:
        return "test"
    if x >= width - SIDEBAR_W:
        return "toggle"
    return None


def _draw_button(d, box, fill, outline, lines, sub=None):
    d.rounded_rectangle(box, radius=36, fill=fill, outline=outline, width=5)
    cx = (box[0] + box[2]) / 2
    f = font(54)
    y = (box[1] + box[3]) / 2 - 40 * len(lines) - (14 if sub else 0)
    for ln in lines:
        d.text((cx - d.textlength(ln, font=f) / 2, y), ln, font=f, fill=TEXT)
        y += 70
    if sub:
        sf = font(22)
        d.text((cx - d.textlength(sub, font=sf) / 2, y + 12), sub, font=sf, fill=MUTED)


def render_panel(reading: Optional[Reading], cfg: dict, error: Optional[str] = None,
                 loading: bool = False, paused: bool = False,
                 pressed: Optional[str] = None) -> Image.Image:
    """The full menu panel: reading in the middle, Test-alert button left, On/Off button right."""
    if paused:
        img = Image.new("RGBA", (W, H), BG)
        d = ImageDraw.Draw(img)
        for text, y, f, col in (("PAUSED", 220, font(120), GREY),
                                ("No data is fetched and alerts are off.", 380, font(34), MUTED),
                                ("Tap OFF on the right to resume.", 430, font(34), MUTED)):
            d.text(((W - d.textlength(text, font=f)) / 2, y), text, font=f, fill=col)
    else:
        img = _render_center(reading, cfg, error=error, loading=loading)
    d = ImageDraw.Draw(img)
    on = not paused
    left = (12, 16, SIDEBAR_W, H - 16)
    right = (W - SIDEBAR_W, 16, W - 12, H - 16)
    _draw_button(d, left, (70, 60, 25, 255) if pressed == "test" else (40, 44, 58, 255),
                 AMBER, ["TEST", "ALERT"], "tap to preview")
    _draw_button(d, right,
                 (30, 100, 65, 255) if on else (60, 62, 72, 255),
                 GREEN if on else GREY, ["ON" if on else "OFF"],
                 "tap to pause" if on else "tap to resume")
    return img
