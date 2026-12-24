"""Noti 品牌图标生成器（纯 Python + Pillow，确定性、可重跑）。

用法：
    .venv\\Scripts\\python.exe assets\\make_icon.py

产物：
    assets\\icon.ico、icon-16.png、icon-256.png、icon-512.png
    assets\\icon-beta.ico、icon-256-beta.png

设计：钴蓝圆角瓦片 + 白色通知气泡 + 深墨对勾 + 冰青未读点（beta 用暖橙变体）。
同一套几何同时用在 Web 页头、网页 icon 与桌面/托盘图标。
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
MASTER = 1024

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
PNG_SIZES = (16, 256, 512)

STABLE = {
    "bg_top": (58, 111, 224),     # #3A6FE0
    "bg_bottom": (35, 88, 200),   # #2358C8
    "ink": (17, 46, 55),          # #112E37
    "paper": (248, 251, 255),     # #F8FBFF
    "dot": (140, 227, 210),       # #8CE3D2
}

BETA = {
    "bg_top": (224, 122, 46),     # #E07A2E
    "bg_bottom": (181, 69, 27),   # #B5451B
    "ink": (17, 46, 55),
    "paper": (248, 251, 255),
    "dot": (255, 226, 184),       # #FFE2B8
}


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int, int]:
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
        255,
    )


def _cubic(p0, p1, p2, p3, n=96):
    points = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        points.append((
            u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
        ))
    return points


def _arc(cx, cy, r, a0, a1, n=96):
    return [
        (
            cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
            cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)),
        )
        for i in range(n + 1)
    ]


def _bubble_outline():
    """气泡 + 一体式左下尾巴轮廓（512 坐标系，顺时针）。

    尾尖是 r=9 圆头：内边（120°）、圆头、外边（240°）切线首尾对齐；
    内边起点切平底边，外边接回左侧竖边，整条轮廓无台阶与折角。
    """
    tip_c = (149.0, 420.0)
    tip_r = 9.0
    root3 = math.sqrt(3)
    tip_b = (tip_c[0] + tip_r * math.cos(math.radians(30)), tip_c[1] + tip_r * math.sin(math.radians(30)))
    tip_e = (tip_c[0] + tip_r * math.cos(math.radians(150)), tip_c[1] + tip_r * math.sin(math.radians(150)))
    inner_c2 = (tip_b[0] + 11.0, tip_b[1] - 11.0 * root3)
    outer_c1 = (tip_e[0] - 15.0, tip_e[1] - 15.0 * root3)
    points = [(172.0, 112.0), (332.0, 112.0)]
    points += _arc(332, 196, 84, -90, 0)[1:]
    points += [(416.0, 282.0)]
    points += _arc(332, 282, 84, 0, 90)[1:]
    points += [(238.0, 366.0)]
    points += _cubic((238.0, 366.0), (208.0, 366.0), inner_c2, tip_b)[1:]
    points += _arc(tip_c[0], tip_c[1], tip_r, 30, 150)[1:]
    points += _cubic(tip_e, outer_c1, (88.0, 328.0), (88.0, 280.0))[1:]
    points += [(88.0, 196.0)]
    points += _arc(172, 196, 84, 180, 270)[1:]
    return points


def render_master(palette: dict[str, tuple[int, int, int]]) -> Image.Image:
    top, bottom = palette["bg_top"], palette["bg_bottom"]
    img = Image.new("RGBA", (MASTER, MASTER), (0, 0, 0, 0))
    pixels = img.load()
    for y in range(MASTER):
        for x in range(MASTER):
            pixels[x, y] = _mix(top, bottom, (x * 0.35 + y * 0.65) / MASTER)

    mask = Image.new("L", (MASTER, MASTER), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, MASTER - 1, MASTER - 1), radius=round(MASTER * 120 / 512), fill=255
    )
    img.putalpha(mask)
    draw = ImageDraw.Draw(img)

    def sc(value: float) -> int:
        return round(value * MASTER / 512)

    ink = (*palette["ink"], 255)
    paper = (*palette["paper"], 255)
    dot = (*palette["dot"], 255)

    draw.rounded_rectangle(
        (sc(8), sc(8), sc(504), sc(504)),
        radius=sc(112),
        outline=(255, 255, 255, 40),
        width=sc(4),
    )
    # 通知气泡 + 一体式左下圆头尾巴 + 气泡内对勾
    draw.polygon([(sc(x), sc(y)) for x, y in _bubble_outline()], fill=paper)
    points = [(sc(182), sc(238)), (sc(236), sc(292)), (sc(324), sc(198))]
    draw.line(points, fill=ink, width=sc(46), joint="curve")
    radius = sc(23)
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=ink)
    # 右上未读角标：白环 + 冰青/暖橙内点
    cx, cy = sc(408), sc(104)
    draw.ellipse((cx - sc(62), cy - sc(62), cx + sc(62), cy + sc(62)), fill=paper)
    draw.ellipse((cx - sc(42), cy - sc(42), cx + sc(42), cy + sc(42)), fill=dot)
    return img


def _save_ico(path: Path, master: Image.Image) -> None:
    images = [master.resize((size, size), Image.LANCZOS) for size in ICO_SIZES]
    largest = images[-1]
    largest.save(
        path,
        format="ICO",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=images[:-1],
    )


def _ico_entries(path: Path) -> list[tuple[int, int, int]]:
    data = path.read_bytes()
    count = struct.unpack("<H", data[4:6])[0]
    out = []
    for i in range(count):
        base = 6 + i * 16
        width, height = data[base], data[base + 1]
        size = struct.unpack("<I", data[base + 8:base + 12])[0]
        out.append((width or 256, height or 256, size))
    return out


def main() -> int:
    stable = render_master(STABLE)
    beta = render_master(BETA)

    stable_ico = HERE / "icon.ico"
    _save_ico(stable_ico, stable)
    _save_ico(HERE / "icon-beta.ico", beta)
    for size in PNG_SIZES:
        stable.resize((size, size), Image.LANCZOS).save(HERE / ("icon-%d.png" % size), format="PNG")
    beta.resize((256, 256), Image.LANCZOS).save(HERE / "icon-256-beta.png", format="PNG")

    print("icon.ico = %d sizes (%s)" % (len(_ico_entries(stable_ico)), ICO_SIZES))
    print("icon-beta.ico = %d sizes" % len(_ico_entries(HERE / "icon-beta.ico")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
