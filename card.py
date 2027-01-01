from io import BytesIO

from .forecast import ResetTime


def render_card(last: ResetTime, upcoming: ResetTime, zone: str) -> bytes:
    """Draw a compact status image using AstrBot's local fonts.

    Args:
        last: Confirmed reset time and elapsed time.
        upcoming: Announcement deadline, estimate or placeholder.
        zone: Timezone shared by both columns.

    Returns:
        An in-memory PNG for the platform adapter.

    Raises:
        OSError: No usable Chinese font is available.
    """
    from PIL import Image, ImageDraw

    from astrbot.core.utils.t2i.local_strategy import FontManager

    font = FontManager.get_font
    small = font(32)
    if bytes(small.getmask("重")) == bytes(small.getmask("置")):
        raise OSError("The selected font does not support Chinese")

    # A promise with no deadline is still an announcement.
    if upcoming.is_watch:
        title, accent, tint = "Codex 重置预告", (255, 202, 112), "#683726"
    elif upcoming.date:
        title, accent, tint = "Codex 重置预测", (128, 242, 204), "#104e50"
    else:
        title, accent, tint = "Codex 额度重置", (190, 208, 229), "#2c3f59"

    image = Image.new("RGB", (1000, 472), "#101c30")
    glow = Image.radial_gradient("L").crop((0, 48, 134, 128)).resize(image.size)
    image = Image.composite(image, Image.new("RGB", image.size, tint), glow)
    draw = ImageDraw.Draw(image, "RGBA")
    for i in range(15):
        draw.arc(
            (-680 + i * 66, 405 + i * 4, 1020 + i * 66, 1200 + i * 5),
            180,
            360,
            fill=(*accent, 24 + i * 3),
            width=2,
        )
    white, ink = "#f4f8ff", "#102435"
    dim = "#f4dbc8" if upcoming.is_watch else "#bdd2df"
    draw.rounded_rectangle((46, 36, 106, 96), radius=16, fill=accent)
    if upcoming.is_watch:
        draw.rounded_rectangle((56, 58, 70, 72), radius=4, fill=ink)
        draw.polygon([(69, 58), (87, 49), (87, 81), (69, 72)], fill=ink)
        draw.line((64, 71, 68, 83), fill=ink, width=6)
        draw.arc((83, 56, 96, 74), -60, 60, fill=ink, width=4)
    elif upcoming.date:
        draw.line([(56, 78), (70, 64), (78, 71), (95, 54)], ink, 5, joint="curve")
        draw.line([(80, 54), (95, 54), (95, 69)], ink, 5)
    else:
        draw.ellipse((57, 47, 95, 85), outline=ink, width=4)
        draw.line([(76, 54), (76, 66), (85, 71)], ink, 4)
    draw.text((125, 64), title, white, font(44), anchor="lm", stroke_width=1)
    draw.text((950, 65), zone, dim, small, anchor="rm")
    draw.line((48, 125, 952, 125), fill=(200, 240, 250, 49), width=2)

    for center, item, color in [(250, last, white), (750, upcoming, accent)]:
        draw.text(
            (center, 187), item.label, color, font(40), anchor="mm", stroke_width=1
        )
        size = 106 if item.date else 68
        if item.is_watch and item.date:
            size = 84
        draw.text(
            (center, 274), item.time, color, font(size), anchor="mm", stroke_width=2
        )
        caption = "  ·  ".join(filter(None, (item.date, item.note)))
        draw.text((center, 373), caption, dim, font(35), anchor="mm")

    if upcoming.is_watch:
        draw.line((449, 280, 547, 280), fill=accent, width=6)
    else:
        for x in range(449, 547, 20):
            draw.line((x, 280, x + 12, 280), fill=accent, width=5)
    draw.line([(531, 264), (547, 280), (531, 296)], fill=accent, width=5, joint="curve")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
