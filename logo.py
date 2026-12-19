"""Basalt 启动器图标生成器（机械飞升主题）。

形
==
一枚 **铁翼托着棱镜**（机械飞升 / transhumanist 意象的极简表达）：

  - **中轴棱镜**：一根向上收窄的尖三角，是整个图标的"飞升之箭"；
    16px 下它仍是一根清楚的上尖，不会与圆/方/菱形混淆。
  - **两片掠翼**：左右对称、翼尖上挑，每片翼上一道斜缝；
    斜缝沿用旧图标的"层理"记忆（显存 / 内存 / 固态盘三层存储）。
  - **玄武岩基座**：底部一条带圆角的六边形截面横带 ——
    "玄武岩"本义就是熔岩冷却后的柱体，柱体截面就是六边形。
  - **青蓝冷光**：棱镜左缘一条窄带，义体通电的冷光；256 档可见，16 档自动消失。

为什么这样能"有辨识度"
----------------------
- 整体剪影是"两片翼 + 一根上尖 + 一条横座"，既不是圆、方、菱形，
  也不是齿轮/芯片这类常见科技图标；缩到 16px 仍有独特轮廓。
- 配色沿用界面主色 #007AFF 的深靛蓝系（#1B4178 → #091B38），
  浅底与深底任务栏上都立得住。
- 与旧版（深靛蓝底 + 一道贯穿斜缝的三层板）一脉相承，不是推倒重来。

几何全部由 SDF（有向距离场）定义，8× 超采样后 LANCZOS 降采样。
"""
import math
import os

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))

BG_TOP = (0x1B, 0x41, 0x78)
BG_BOT = (0x09, 0x1B, 0x38)
FG = (0xF7, 0xFA, 0xFF)          # 棱镜（近白）
WING = (0xD9, 0xE6, 0xF6)        # 翼面（冷银）
GLOW = (0x6F, 0xD3, 0xFF)        # 冷光
BASE = (0x9A, 0xC4, 0xEE)        # 基座

RADIUS_RATIO = 0.2237            # Big Sur 圆角 22.37%
SUPERSAMPLE = 8

# 写进 ico 的全部尺寸档；256 档同时存成 logo.png
SIZES = [16, 24, 32, 48, 64, 128, 256]


def _sd_poly(px, py, pts):
    """凸多边形有向距离场（屏幕坐标 y 向下；内部为负）。"""
    d = np.full(px.shape, np.inf, np.float64)
    n = len(pts)
    area = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    s = 1.0 if area > 0 else -1.0
    inside = np.ones(px.shape, bool)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        wx, wy = px - ax, py - ay
        t = np.clip((wx * ex + wy * ey) / (ex * ex + ey * ey), 0, 1)
        dx, dy = wx - ex * t, wy - ey * t
        d = np.minimum(d, dx * dx + dy * dy)
        inside &= ((ex * wy - ey * wx) * s) >= 0
    d = np.sqrt(d)
    return np.where(inside, -d, d)


def _sd_rounded_box(px, py, cx, cy, deg, hx, hy, r):
    """**旋转圆角矩形** 的有向距离场（精确解，不越界）。

    先把点转到矩形的局部坐标 (u,v)，再做圆角矩形的标准 SDF：
        q = |(u,v)| - (hx, hy)；sdf = |max(q,0)| + min(max(q.x,q.y),0) - r
    其中 hx,hy 是**含圆角**的半宽/半高（半径 r 内切）。
    中心和朝向由 (cx,cy,deg) 给定。
    """
    th = math.radians(deg)
    ct, st = math.cos(th), math.sin(th)
    dx, dy = px - cx, py - cy
    u = dx * ct + dy * st
    v = -dx * st + dy * ct
    qx = np.abs(u) - (hx - r)
    qy = np.abs(v) - (hy - r)
    return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r


def _seg_dist(xx, yy, x1, y1, x2, y2):
    """点到线段的最短距离 + 投影参数 t（0..1）。"""
    ex, ey = x2 - x1, y2 - y1
    t = np.clip(((xx - x1) * ex + (yy - y1) * ey) / (ex * ex + ey * ey), 0, 1)
    return np.hypot(xx - x1 - ex * t, yy - y1 - ey * t), t


def _bg_rgba(size):
    """size×size 的圆角渐变底（上深下浅）。"""
    S = size
    y = np.arange(S).reshape(-1, 1).astype(np.float64)
    tt = (y / max(S - 1, 1)) ** 0.85
    arr = np.zeros((S, S, 3), np.float64)
    for i in range(3):
        arr[:, :, i] = BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * tt
    rgb = Image.fromarray(arr.astype(np.uint8), "RGB")
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        [0, 0, S - 1, S - 1], radius=int(S * RADIUS_RATIO), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(rgb, (0, 0), m)
    out.putalpha(m)
    return out


def _masks(size):
    """返回 (wing, base, body, glow) 四个 L 蒙版。"""
    S = size
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float64)
    cx, cy = 0.5 * S, 0.5 * S

    # ---- 两片掠翼：旋转圆角矩形（长轴指向外上；右侧 +deg，左侧 -deg）----
    # 翼 = 一条斜置的圆角"板"：长轴由翼根指向外上角。
    # 圆心 (0.23S, 0.05S)，半长 0.22S，所以翼根在 0.23-0.22cos52=0.095（藏在棱镜后），
    # 外端在 0.23+0.22cos52=0.365，加半宽最大 0.125 → 最外约 0.49S，不会碰画布边。
    wr = _sd_rounded_box(xx, yy, cx + 0.23 * S, cy + 0.05 * S, 52.0,
                         0.22 * S, 0.115 * S, 0.045 * S)
    wl = _sd_rounded_box(xx, yy, cx - 0.23 * S, cy + 0.05 * S, -52.0,
                         0.22 * S, 0.115 * S, 0.045 * S)
    wing_all = (wr <= 0) | (wl <= 0)

    # 斜缝：沿翼长轴（镜像到右侧算），贯穿整片翼
    ax, ay = cx + 0.05 * S, cy + 0.14 * S
    bx, by = cx + 0.50 * S, cy + 0.04 * S
    X = np.where(xx >= cx, xx, 2 * cx - xx)
    dd, _ = _seg_dist(X, yy, ax, ay, bx, by)
    wing = wing_all & ~(dd < 0.024 * S)

    # ---- 棱镜：向上收窄的尖三角 ----
    body_pts = [(cx, cy - 0.42 * S), (cx - 0.205 * S, cy + 0.40 * S),
                (cx + 0.205 * S, cy + 0.40 * S)]
    body = _sd_poly(xx, yy, body_pts) <= 0

    # ---- 基座：一条实心的六边形截面横带，旋转圆角矩形（宽 0.72S，厚 0.12S）----
    base = (_sd_rounded_box(xx, yy, cx, cy + 0.42 * S, 0.0,
                            0.36 * S, 0.060 * S, 0.028 * S) <= 0) & ~body

    # ---- 冷光：棱镜左缘一条窄带 ----
    g1, t1 = _seg_dist(xx, yy, cx, cy - 0.42 * S, cx - 0.205 * S, cy + 0.40 * S)
    glow = (g1 < 0.015 * S) & body & (t1 > 0.06) & (t1 < 0.86)

    def L(m):
        return Image.fromarray((m.astype(np.uint8)) * 255, "L")
    return L(wing), L(base), L(body), L(glow)


def render(size):
    """画一张 size×size 的图标（RGBA）。"""
    ss = SUPERSAMPLE
    S = size * ss
    bg = _bg_rgba(S)
    wing, base, body, glow = _masks(S)

    bg.paste(Image.new("RGBA", (S, S), BASE + (255,)), (0, 0), base)
    bg.paste(Image.new("RGBA", (S, S), WING + (255,)), (0, 0), wing)
    bg.paste(Image.new("RGBA", (S, S), FG + (255,)), (0, 0), body)
    bg.paste(Image.new("RGBA", (S, S), GLOW + (255,)), (0, 0), glow)
    return bg.resize((size, size), Image.LANCZOS)


def make_sheet(path):
    """预览图：上排浅底、下排深底，各尺寸并排（与 README 的 docs/icon-sizes.png 同版式）。

    每排图标统一用"列游标"排布：x += 该图标尺寸 + 12，第二排与第一排同列对齐。
    """
    width, height = 760, 300
    gap = 12
    prev = Image.new("RGBA", (width, height), (255, 255, 255, 255))
    d = ImageDraw.Draw(prev)
    d.rectangle([0, 150, width, height], fill=(28, 28, 30, 255))
    x = 20
    for s in [256, 128, 64, 48, 32, 24, 16]:
        im = render(s)
        prev.alpha_composite(im, (x, 12 + (130 - s) // 2))
        prev.alpha_composite(im, (x, 158 + (130 - s) // 2))
        x += s + gap
    prev.save(path)


def main():
    imgs = [render(s) for s in SIZES]
    imgs[-1].save(os.path.join(HERE, "logo.png"))
    imgs[-1].save(os.path.join(HERE, "basalt.ico"),
                  format="ICO", sizes=[(s, s) for s in SIZES])
    # 大分辨率源图：512×512 PNG（文档/启动画面用；ico 仍按 SIZES 各档写入）
    render(512).save(os.path.join(HERE, "logo-512.png"))

    make_sheet(os.path.join(HERE, "_logo_sheet.png"))
    docs = os.path.join(HERE, "docs")
    if os.path.isdir(docs):
        make_sheet(os.path.join(docs, "icon-sizes.png"))
    print("wrote logo.png / logo-512.png / basalt.ico / _logo_sheet.png")


if __name__ == "__main__":
    main()
