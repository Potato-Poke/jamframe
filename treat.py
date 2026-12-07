"""Turn an album cover into a muted, matted 4K picture for the TV's art mode.

The still for TVs that take pictures rather than the animated page. It follows the same look settings as the
page (display.look): fading, mat, cover size, grain, the caption, and the real-size scale for the TV it is
going to.

Usage: python treat.py cover.jpg out.jpg
"""
import colorsys
import hashlib
import io
import math
import random
import sys

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

W, H = 3840, 2160
MATS = {"paper": (232, 226, 215), "white": (240, 239, 235), "charcoal": (46, 44, 41)}     # as in display/index.html
LOOK = {"style": "print", "mute": 0.5, "mat": "paper", "cover": 0.62, "grain": True, "scale": 1,
        "caption": True, "align": "center", "fields": ["title", "artist", "album"], "size": "medium"}
SIZES = {"small": 0.8, "medium": 1, "large": 1.3}
# The page's caption face, then what other computers have: (file, index of the upright face, of the italic).
FONTS = [("/System/Library/Fonts/Supplemental/Iowan Old Style.ttc", 0, 2), ("/System/Library/Fonts/Palatino.ttc", 0, 1),
         ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", 0, None), ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf", None, 0)]


def _font(px, italic=False):
    for path, upright, slanted in FONTS:
        index = slanted if italic else upright
        if index is not None:
            try:
                return ImageFont.truetype(path, px, index=index)
            except OSError:
                pass
    return ImageFont.load_default(px)       # no serif on this computer: Pillow's own


def _line(draw, text, font, width):
    """text, cut short with an ellipsis if it is wider than the cover."""
    while text and draw.textlength(text, font=font) > width:
        text = text[:-2].rstrip() + "\u2026"
    return text


def _mix(img, color, amount):
    return Image.blend(img, Image.new("RGB", img.size, color), amount)


def palette(cover):
    """Five colours of the cover, as the page picks them: its liveliest, far apart in hue, turned up."""
    found = []
    for r, g, b in cover.convert("RGB").resize((16, 16)).getdata():
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        found.append((s * (1 - abs(l - 0.5)), h, l, s))
    found.sort(reverse=True)
    apart = lambda a, b: min(abs(a - b), 1 - abs(a - b)) > 0.07
    picks = []
    for f in found:
        if len(picks) < 5 and all(apart(f[1], q[1]) for q in picks):
            picks.append(f)
    picks += [f for f in found if f not in picks][:5 - len(picks)]
    return [tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, min(max(l, 0.45), 0.6), s if s < 0.1 else max(s, 0.8)))
            for _, h, l, s in picks]


POP = [((255, 46, 136), (255, 226, 0)), ((0, 190, 255), (255, 128, 0)), ((120, 230, 40), (150, 50, 220)), ((255, 64, 40), (40, 220, 200))]


def _blur(cover, avg, cols):
    """CarPlay's: the cover blown up and blurred to fill the screen, darker."""
    small = ImageOps.fit(cover, (384, 216)).filter(ImageFilter.GaussianBlur(14))
    small = _mix(ImageEnhance.Color(small).enhance(1.6), (0, 0, 0), 0.3)
    return small.resize((W, H), Image.BICUBIC), tuple(v // 2 for v in avg)


def _aurora(cover, avg, cols):
    """The cover's colours as pools of light on a dark screen."""
    w, h = 384, 216
    base = tuple(round(v * 0.12) for v in cols[4])
    sky = Image.new("RGB", (w, h), base)
    for i in range(10):
        p = (i * 7.3) / (3.5 + i * 0.9)
        cx, cy = w * (0.5 + 0.52 * math.sin(p * 1.3 + i * 2.1)), h * (0.5 + 0.55 * math.cos(p + i * 1.7))
        r = h * (0.38 + 0.16 * math.sin(p * 0.7 + i))
        glow = Image.new("L", (w, h), 0)
        ImageDraw.Draw(glow).ellipse((cx - r / 2, cy - r / 2, cx + r / 2, cy + r / 2), fill=255)
        glow = glow.filter(ImageFilter.GaussianBlur(r / 3))
        sky = ImageChops.screen(sky, Image.composite(Image.new("RGB", (w, h), cols[i % 5]), Image.new("RGB", (w, h)), glow))
    return sky.resize((W, H), Image.BICUBIC), base


def _pop(cover, avg, cols):
    """Rows of the cover screen-printed in loud pairs of ink."""
    T = -(-H // 3)
    grey = cover.convert("L").resize((T, T))
    seen = sorted(grey.getdata())
    q1, q2 = seen[len(seen) * 33 // 100], seen[len(seen) * 68 // 100]
    tiles = []
    for one, two in POP:
        lut = [(26, 20, 44) if v < q1 else one if v < q2 else two for v in range(256)]
        tiles.append(Image.merge("RGB", [grey.point([c[k] for c in lut]) for k in range(3)]))
    wall = Image.new("RGB", (W, H))
    for r in range(3):
        for i in range(-1, W // T + 2):
            wall.paste(tiles[(i + r * 2) % len(tiles)], (i * T + (T // 2 if r % 2 else 0), r * T))
    return wall, (250, 246, 236)


def _kaleido(cover, avg, cols):
    """The cover in twelve mirrored slices around the middle of the screen."""
    w, h, n = 960, 540, 12
    D = math.ceil(math.hypot(w, h)) + 4
    src = ImageEnhance.Color(cover.resize((D, D))).enhance(1.7)
    wedge = Image.new("L", (D, D), 0)
    a, c = 2 * math.pi / n, D / 2
    ImageDraw.Draw(wedge).polygon([(c, c)] + [(c + D * math.cos(-a * k / 8), c + D * math.sin(-a * k / 8)) for k in range(-1, 10)], fill=255)
    piece = Image.composite(src, Image.new("RGB", (D, D)), wedge)
    flipped, wedge_f = ImageOps.flip(piece), ImageOps.flip(wedge)
    out = Image.new("RGB", (D, D))
    for i in range(n):
        img, m = (flipped, wedge_f) if i % 2 else (piece, wedge)
        turn = math.degrees(a * (i + 1 if i % 2 else i))
        out.paste(img.rotate(turn), (0, 0), m.rotate(turn))
    out = out.crop(((D - w) // 2, (D - h) // 2, (D - w) // 2 + w, (D - h) // 2 + h))
    return _mix(out, (0, 0, 0), 0.3).resize((W, H), Image.BICUBIC), tuple(round(v * 0.4) for v in avg)


def _snow(cover, avg, cols):
    """A darker blur, with a fixed scatter of soft flakes (the page's fall; the same cover always scatters the same)."""
    small = ImageOps.fit(cover, (384, 216)).filter(ImageFilter.GaussianBlur(14))
    back = _mix(ImageEnhance.Color(small).enhance(1.3), (0, 0, 0), 0.55).resize((W, H), Image.BICUBIC)
    rnd = random.Random(hashlib.sha1(cover.convert("RGB").resize((8, 8)).tobytes()).digest())
    flakes = Image.new("RGB", (W, H), (0, 0, 0))
    draw = ImageDraw.Draw(flakes)
    for _ in range(350):
        x, y, r = rnd.uniform(0, W), rnd.uniform(0, H), H * rnd.uniform(0.0015, 0.005)
        tint = cols[rnd.randrange(5)]
        light = tuple(round(255 - (255 - v) * 0.15) for v in tint) if rnd.random() < 0.3 else (255, 255, 255)
        level = rnd.uniform(0.35, 0.9)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=tuple(round(v * level) for v in light))
    flakes = flakes.filter(ImageFilter.GaussianBlur(H * 0.0012))
    return ImageChops.screen(back, flakes), tuple(round(v * 0.45) for v in avg)


STYLES = {"blur": _blur, "aurora": _aurora, "pop": _pop, "kaleido": _kaleido, "snow": _snow}


def pick_style(data):
    """Which style suits a cover (file bytes): "print", "blur", "aurora", "pop" or "kaleido". Judged on a 32x32
    copy: its brightness, its colour, and how much detail it has."""
    img = Image.open(io.BytesIO(data)).convert("RGB").resize((32, 32), Image.BILINEAR)
    px = list(img.getdata())
    lum = [(0.299 * r + 0.587 * g + 0.114 * b) / 255 for r, g, b in px]
    L = sum(lum) / len(lum)
    S = sum(colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)[1] for r, g, b in px) / len(px)
    pairs = [(lum[y * 32 + x], lum[y * 32 + x + 1]) for y in range(32) for x in range(31)]
    pairs += [(lum[y * 32 + x], lum[(y + 1) * 32 + x]) for y in range(31) for x in range(32)]
    D = sum(abs(a - b) for a, b in pairs) / len(pairs)
    # Tuned on real covers: Dark Side of the Moon -> blur, Abbey Road -> print, Born in the U.S.A. -> pop,
    # the Velvet Underground's banana -> pop, Currents -> kaleido, Midnights -> aurora.
    if L < 0.22:
        return "blur"                                   # dark and moody
    if D > 0.068:
        return "print" if S < 0.38 else "pop"           # a photo reads best plain; a loud one goes pop
    if L > 0.8 and S < 0.25:
        return "pop"                                    # mostly white: room for colour
    if D < 0.035:
        return "kaleido"                                # a bold, simple graphic
    return "pop" if S > 0.45 else "aurora"


def treat(cover, look=None, caption=None, link=None):
    """PIL image in, 3840x2160 PIL image out. look: any of LOOK's settings; the rest take its values.
    caption: {"title", "artist", "album"} of the song, printed under the cover as the page does.
    link: the song's song.link address, drawn as the page's QR code in the bottom-right corner."""
    look = {**LOOK, **(look or {})}
    edge = round(H * min(look["cover"] * look["scale"], 0.84))
    full = cover.convert("RGB")
    cover = full.resize((edge, edge), Image.LANCZOS)
    style = STYLES.get(look["style"])

    # The cover should read as a print, not a screen: less colour and contrast,
    # blacks lifted towards grey, a slight warm cast. The other styles show it in full colour.
    m = 0 if style else look["mute"]
    cover = ImageEnhance.Color(cover).enhance(1 - 0.9 * m)
    cover = ImageEnhance.Contrast(cover).enhance(1 - 0.36 * m)
    cover = _mix(cover, (128, 120, 108), 0.16 * m)
    cover = _mix(cover, (255, 236, 205), 0.12 * m)
    avg = tuple(int(v) for v in ImageStat.Stat(cover.resize((32, 32))).mean)

    # Mat: its own colour with a hint of the cover's, or mostly the cover's.
    base, tint = (MATS["paper"], 0.55) if look["mat"] == "cover" else (MATS.get(look["mat"], MATS["paper"]), 0.12)
    mat = tuple(int(p * (1 - tint) + a * tint) for p, a in zip(base, avg))
    canvas = Image.new("RGB", (W, H), mat)
    x, y = (W - edge) // 2, (H - edge) // 2
    cols = palette(full)
    if style:
        canvas, mat = style(full, avg, cols)

    if look["style"] == "pop":          # a white border and a hard, flat shadow
        b, d = round(H * 0.012), round(H * 0.02)
        ImageDraw.Draw(canvas).rectangle((x - b + d, y - b + d, x + edge + b + d, y + edge + b + d), fill=(26, 20, 44))
        ImageDraw.Draw(canvas).rectangle((x - b, y - b, x + edge + b, y + edge + b), fill=(255, 255, 255))
    else:
        # Soft shadow so the cover sits in the mat instead of floating on it; on the moodier styles, a glow.
        ink, size, spread, strength = {"aurora": (cols[0], 50, 30, 200), "kaleido": (cols[0], 45, 26, 190),
                                       "blur": ((0, 0, 0), 40, 24, 150), "snow": ((0, 0, 0), 40, 24, 150)}.get(look["style"], ((40, 36, 30), 18, 10, 90))
        shadow = Image.new("L", (W, H), 0)
        shadow.paste(strength, (x - spread, y - spread // 2, x + edge + spread, y + edge + spread * 2))
        shadow = shadow.filter(ImageFilter.GaussianBlur(size))
        canvas = Image.composite(Image.new("RGB", (W, H), ink), canvas, shadow)
    canvas.paste(cover, (x, y))

    # The caption, like a gallery label: the song, then artist and album in italics. Sizes as on the page.
    words = {k: (caption or {}).get(k) or "" for k in ("title", "artist", "album") if k in look["fields"]}
    if look["caption"] and any(words.values()):
        unit = H / 100 * look["scale"] * SIZES.get(look["size"], 1)
        dark = mat[0] * 0.3 + mat[1] * 0.59 + mat[2] * 0.11 < 110
        ink = (236, 230, 220) if dark else (60, 54, 46)
        draw, top = ImageDraw.Draw(canvas, "RGBA"), y + edge + H / 100 * look["scale"] * 2.2
        lines = [(words.get("title", ""), _font(round(unit * 2.3)), 200),
                 (" \u2014 ".join(w for w in (words.get("artist"), words.get("album")) if w), _font(round(unit * 1.6), italic=True), 160)]
        if look.get("line"):         # today's news from the dashboard (no clock: a still cannot tick)
            lines.append((" \u00b7 ".join(look["line"]), _font(round(unit * 1.3), italic=True), 130))
        placed = []
        for text, font, alpha in lines:
            text = _line(draw, text, font, edge)
            if text:
                at = x if look["align"] == "left" else x + (edge - draw.textlength(text, font=font)) / 2
                placed.append(((at, top), text, font, alpha))
                top += font.size * 1.45
        if look["style"] == "pop" and placed:      # a label plate, cut and shadowed like the cover's border
            box = [ImageDraw.Draw(canvas).textbbox(at, text, font=font) for at, text, font, _ in placed]
            pad, d = unit * 1.2, round(H * 0.02)
            plate = (x - round(H * 0.012), min(b[1] for b in box) - pad, x + edge + round(H * 0.012), max(b[3] for b in box) + pad)
            draw.rectangle(tuple(v + d for v in plate), fill=(26, 20, 44))
            draw.rectangle(plate, fill=(250, 246, 236))
        elif style:     # a soft halo in the backdrop's own mood, so the words read over a busy picture
            halo = Image.new("L", (W, H), 0)
            for at, text, font, _ in placed:
                ImageDraw.Draw(halo).text(at, text, font=font, fill=255)
            halo = halo.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(unit * 0.9)).point(lambda v: min(255, v * 2))
            canvas = Image.composite(Image.new("RGB", (W, H), mat), canvas, halo)
            draw = ImageDraw.Draw(canvas, "RGBA")
        for at, text, font, alpha in placed:
            draw.text(at, text, font=font, fill=ink + (alpha,))
    if look["grain"]:                   # paper grain over mat and cover alike
        grain = Image.effect_noise((W // 2, H // 2), 14).resize((W, H), Image.BILINEAR)
        canvas = Image.blend(canvas, grain.convert("RGB"), 0.05)
    if link:                            # after the grain: a phone reads a crisp code best
        _qr(canvas, link, avg)
    return canvas


def _qr(canvas, link, avg):
    """The page's QR code, as the page draws it: a deep shade of the cover on a pale tint of it, on a rounded tile
    with a soft shadow, 7% of the screen's height, bottom right."""
    import segno
    light = tuple(round(v + (255 - v) * 0.86) for v in avg)
    dark = tuple(round(v * 0.2) for v in avg)
    rows = segno.make(link, error="m").matrix
    n, side = len(rows) + 4, round(H * 0.07)        # with a quiet border of two modules, like the page's
    scale = max(1, side // n)
    code = Image.new("RGB", (n, n), light)
    code.putdata([dark if 2 <= r < n - 2 and 2 <= c < n - 2 and rows[r - 2][c - 2] else light
                  for r in range(n) for c in range(n)])
    code = code.resize((n * scale, n * scale), Image.NEAREST)
    pad, radius = round(H * 0.004), round(H * 0.01)
    size = code.width + 2 * pad
    x, y = W - round(H * 0.055) - size, H - round(H * 0.045) - size
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((x, y + round(H * 0.003), x + size, y + size + round(H * 0.003)), radius, fill=56)
    canvas.paste((0, 0, 0), (0, 0), shadow.filter(ImageFilter.GaussianBlur(H * 0.008)))
    tile = Image.new("L", (size, size), 0)
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    canvas.paste(light, (x, y), tile)
    canvas.paste(code, (x + pad, y + pad))


def treat_bytes(data, look=None, caption=None, link=None):
    """Cover file bytes in, JPEG bytes out."""
    out = io.BytesIO()
    treat(Image.open(io.BytesIO(data)), look, caption, link).save(out, "JPEG", quality=90)
    return out.getvalue()


if __name__ == "__main__":
    treat(Image.open(sys.argv[1])).save(sys.argv[2], quality=90)
