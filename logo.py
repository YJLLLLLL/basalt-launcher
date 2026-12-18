"""Basalt 启动器图标：生成 basalt.ico / logo.png。

这个图标要表达什么
==================
一句话：**一块被切成层的板**。

为什么是"层"，而不是别的东西
----------------------------
Basalt 这个启动器最独特的机制是**三层存储**：显存 → 内存 → 固态盘。
普通推理软件只有"显存够就加载、不够就报错"两态；
这里是把权重按热度分层放置，模型比显存大也能跑起来。
界面上"专家"那张点阵图、引擎详情里的"盘上未缓存"，说的都是这件事。

"玄武岩"这个词本身也是这个意思：熔岩冷却收缩时会裂成一层层规则的柱体，
剖面看就是**平行的层理**。所以"层"同时是产品机制和名字本义，
这是唯一一个能把两者连起来的形。

为什么不是一排竖条
------------------
第一版画的是五根高低错落的竖条（想说"柱状图 = 吞吐量"），
实测 16px 下被读成信号格 / 暂停键 / 汉堡菜单 —— 三个完全无关的东西。
柱高参差 + 多根并排，这个组合在图标尺寸上必然被误读，因为**没有轮廓**。

为什么不是"一根柱子被割一刀"
--------------------------
第二版是一根柱中间一道横线。缩到 32px 就只剩一个带缝的白方块，
而且"两截"的感觉比"多层"更强，读不出层数。

现在这个形
----------
一整块**斜置的圆角板**，被两道**平行的斜缝**贯穿，切成三层。

- 三层 = 显存 / 内存 / 固态盘，数得出来，语义直接；
- 斜置给整体一个方向感，比水平堆叠活；
- 缝是贯穿的、上下等宽，读成"层理"而不是"划痕"；
- 一整块外轮廓 = 强识别度，缩到 16px 仍是"一块有横纹的板"，
  不会散成三根面条。

配色
----
深靛蓝渐变底 + 纯白实体。与界面主色 #007AFF 同源，
放在浅色/深色任务栏上都立得住；白对蓝底对比度约 13:1。

几何怎么算的（这段别改坏了）
----------------------------
十八轮尝试里，右上角/左上角反复出现"一步台阶"，原因是**拼凑判定**：
直边用一个不等式、圆角换另一个不等式，两者交界处不可能连续。

最终采用 **SDF（有向距离场）**：
  板 = 宽 W、高 H、中心旋转 θ 的矩形；
  圆角 = 把矩形 SDF 减去 R（等距内缩）；
  缝   = 局部坐标 v 方向的一段等宽区间。
旋转 + 等距线天然光滑，圆角与直边在数学上是同一条等距线，
**不存在交界**，所以不可能出现台阶。8× 超采样 + LANCZOS 降采样。
"""
import math
import os

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))

# 背景渐变：上深下浅，深靛蓝 → 稍亮的蓝。
BG_TOP = (0x17, 0x3A, 0x6B)
BG_BOT = (0x0B, 0x1F, 0x3D)
FG = (250, 250, 252)

# macOS Big Sur 之后的圆角矩形半径约为边长的 22.37%
RADIUS_RATIO = 0.2237
SUPERSAMPLE = 8

# 板的几何（比例值，256 基准实测留白 上39/下39/左40/右40）
SLAB_W = 0.63        # 板宽
SLAB_H = 0.64        # 板高
SLAB_SLOPE = 0.080   # 顶边从左到右的抬升量（占画布比例）
SLAB_R = 0.092       # 圆角半径
N_SLOTS = 2          # 切几道缝 → (N_SLOTS + 1) 层
SLOT_H = 0.048       # 缝宽

# 16px 档实测中列纵向分布：白3 空1 白6 空3
# → 顶层与中层连成一片（第一道缝在这一档糊掉），第二道缝保住，
#   观感是"两层"，正好与"显存 / 其余"的主次一致，不算错。
# 缝宽再收到 0.042 会让 16px 完全看不出分层（实测 白10 空3），所以 0.048 是下限。


def _bg_rgba(size):
    """size×size 的圆角渐变底。"""
    S = size
    y = np.arange(S).reshape(-1, 1).astype(np.float64)
    t = y / max(S - 1, 1)
    tt = t ** 0.85          # 轻微缓出，视觉重心落在中间
    arr = np.zeros((S, S, 3), np.float64)
    for i in range(3):
        arr[:, :, i] = BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * tt
    rgb = Image.fromarray(arr.astype(np.uint8), "RGB")

    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        [0, 0, S - 1, S - 1], radius=int(S * RADIUS_RATIO), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(rgb, (0, 0), m)
    a = Image.new("L", (S, S), 0)
    a.paste(m, (0, 0))
    out.putalpha(a)
    return out


def _slab_mask(size):
    """斜圆角板 + 贯穿斜缝的蒙版（L 模式）。全部由 SDF 定义。"""
    S = size
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float64)
    cx, cy = 0.5 * S, 0.5 * S
    W, H = SLAB_W * S, SLAB_H * S
    SL = SLAB_SLOPE * S

    # 顶边抬升 SL 对应中心旋转 θ = atan(SL / W)
    th = math.atan2(SL, W)
    ct, st = math.cos(th), math.sin(th)

    dx, dy = xx - cx, yy - cy
    u = dx * ct + dy * st
    v = -dx * st + dy * ct

    a, b = W / 2.0, H / 2.0
    R = min(SLAB_R * S, a - 1.0, b - 1.0)

    # 圆角矩形 SDF：外距为正
    qx = np.abs(u) - (a - R)
    qy = np.abs(v) - (b - R)
    sdf = (np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
           + np.minimum(np.maximum(qx, qy), 0) - R)
    inside = sdf <= 0

    # 缝：沿 v 等分，上下等宽
    layers = N_SLOTS + 1
    sh = SLOT_H * S
    lh = (H - N_SLOTS * sh) / layers
    for i in range(N_SLOTS):
        v0 = -H / 2.0 + (i + 1) * lh + i * sh
        inside &= ~((v >= v0) & (v <= v0 + sh))

    return Image.fromarray((inside.astype(np.uint8)) * 255, "L")


def render(size):
    """画一张 size×size 的图标（RGBA）。"""
    ss = SUPERSAMPLE
    bg = _bg_rgba(size * ss)
    mask = _slab_mask(size * ss)
    fg = Image.new("RGBA", (size * ss, size * ss), FG + (255,))
    bg.paste(fg, (0, 0), mask)
    return bg.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [render(s) for s in sizes]
    imgs[-1].save(os.path.join(HERE, "logo.png"))
    imgs[-1].save(os.path.join(HERE, "basalt.ico"),
                  format="ICO", sizes=[(s, s) for s in sizes])

    # 预览图：各尺寸并排放在浅色与深色两种底上，一次看清实际观感
    prev = Image.new("RGBA", (760, 300), (255, 255, 255, 255))
    d = ImageDraw.Draw(prev)
    d.rectangle([0, 150, 760, 300], fill=(28, 28, 30, 255))
    x = 20
    for s in [256, 128, 64, 48, 32, 24, 16]:
        im = render(s)
        prev.alpha_composite(im, (x, 20 + (140 - s) // 2))
        prev.alpha_composite(im, (x, 170 + (140 - s) // 2))
        x += s + 18
    prev.save(os.path.join(HERE, "_shots", "_logo_sheet.png"))
    print("wrote basalt.ico / logo.png / _shots/_logo_sheet.png")


if __name__ == "__main__":
    main()
