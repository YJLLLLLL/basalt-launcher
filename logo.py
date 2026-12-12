"""Basalt 启动器图标：生成 basalt.ico / logo.png。

设计说明
--------
旧图标是深色底 + 6 个灰六边形 + 中间一个橙色六边形。问题不在"不好看"，
在于它**和界面没关系**：主界面是白卡片 + 系统蓝 #007AFF，图标却是深灰底 + 橙，
两者放在一起像两个产品；而且"蜂窝"是个极常见的通用图形，看不出这是什么应用。

新图标取三件事：

1. **玄武岩柱（columnar basalt）**——应用就叫 Basalt。玄武岩冷却收缩会裂成
   一根根六棱柱，侧面看是一排高低错落的**竖条**，端面是六边形。
   这是"Basalt"这个词唯一的独有形象，比蜂窝具体得多。

2. **一排竖条 = 柱状图 = 吞吐量**。这个应用是推理引擎的启动器/监控台，
   界面上到处是 tok/s 的柱状图。把柱子的高低做成真实的统计形态，
   图标在第一眼就说明"这是看性能的"，而不是一个抽象图案。

3. **系统蓝渐变 + 白色柱体**。与界面主色 #007AFF 同源，放在 Dock / 任务栏
   里和 macOS 原生应用是同一套语汇；白柱对蓝底对比度约 3.6:1，
   在 16×16 下柱体轮廓依然清楚（这一档是图标真正的考验）。

为什么是竖条不是六边形：六边形在 16×16 下只剩一个 5px 的小点，
看不出是六边形；四根 3–4px 的竖条在这一档仍能分辨高低，信息不丢。

生成方式：4× 超采样 + LANCZOS 降采样。PIL 的圆角矩形是硬边，
直接在小尺寸画会有锯齿；在 4 倍尺寸画完再缩，边缘才有抗锯齿的柔和过渡。
"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))

# 背景渐变：从深靛蓝到系统蓝。单独用 #007AFF 在深色任务栏上偏轻，
# 加一层更深的靛蓝让它在浅色/深色两种背景上都能立住。
BG_TOP = (0x12, 0x3E, 0xA8)
BG_BOT = (0x00, 0x63, 0xD6)
FG = (0xFF, 0xFF, 0xFF)

# macOS 圆角矩形的圆角半径约为边长的 22.37%（Big Sur 之后的 squircle 近似值）。
RADIUS_RATIO = 0.2237

# 五根柱子：(左边距比例, 宽度比例, 顶端 y 比例)。柱底对齐在 0.812。
#
# 为什么是 5 根而不是 4 根、也不是等差高低：
#   - 4 根时单柱占宽 0.128，看起来像三根"音轨"，圆头又被误读成胶囊；
#   - 5 根能让柱宽收到 0.104，端面圆角半径小于宽度一半，"柱"的形态才立住
#     （玄武岩柱本来就是**细长六棱柱**，不是胶囊）；
#   - 高度不做等差：等差像个装饰性的"信号格"，有起伏才像真实吞吐曲线。
#
# 竖向留白：柱顶最高 0.196、柱底 0.812，实测上 50 / 下 48（256px），
# 视觉重心居中。第一版最高柱顶在 0.215、柱底 0.782，上留白比下留白大 ——
# 肉眼看是"整块图案往下坠"，所以把柱底压到 0.812、柱顶抬到 0.196。
#
# 横向留白：柱群左缘 0.204、右缘 0.692+0.104=0.796，左右各留 0.204，
# 实测左 52 / 右 52。之前是 0.184 起、右缘 0.776，量得左 47 / 右 58 ——
# 整组靠左 0.02，往右挪这 0.02 才配平。
BARS = [
    (0.204, 0.104, 0.470),
    (0.326, 0.104, 0.318),
    (0.448, 0.104, 0.404),
    (0.570, 0.104, 0.196),
    (0.692, 0.104, 0.360),
]
FLOOR = 0.812
# 柱端圆角 = 柱宽的 0.40 倍（不是 0.5）。0.5 是胶囊，0.40 还看得出方肩。
BAR_R_RATIO = 0.40


def _grad(size):
    """竖向渐变。逐行填充，256 行 × 一次 putpixel 太慢，用整行 paste。"""
    w = size
    img = Image.new("RGB", (1, w))
    px = img.load()
    for y in range(w):
        t = y / max(w - 1, 1)
        # 轻微缓出：上深下浅，但中段变化更快，视觉重心落在中间
        tt = t ** 0.85
        px[0, y] = tuple(int(BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * tt) for i in range(3))
    return img.resize((w, w), Image.BILINEAR)


def render(size, ss=4):
    """画一张 size×size 的图标。ss 为超采样倍数。"""
    S = size * ss
    base = _grad(S).convert("RGBA")

    # 圆角遮罩：superellipse 近似。用圆角矩形即可 —— 真正的 squircle
    # 差异在 16px 下看不出来，而多画一层会把小尺寸的边缘弄糊。
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * RADIUS_RATIO), fill=255)
    base.putalpha(mask)

    # 柱体
    fg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    for x0, wd, top in BARS:
        r = max(1, int(S * wd * BAR_R_RATIO))
        fd.rounded_rectangle(
            [int(S * x0), int(S * top), int(S * (x0 + wd)), int(S * FLOOR)],
            radius=r, fill=FG + (255,))
    base.alpha_composite(fg)

    return base.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    # 256 单独存一张 png，README / 界面里可能要用
    imgs = [render(s) for s in sizes]
    imgs[-1].save(os.path.join(HERE, "logo.png"))
    imgs[-1].save(os.path.join(HERE, "basalt.ico"),
                  format="ICO", sizes=[(s, s) for s in sizes])
    # 预览图：把各尺寸并排放在浅色与深色两种底上，一次看清实际观感
    prev = Image.new("RGBA", (760, 300), (255, 255, 255, 255))
    d = ImageDraw.Draw(prev)
    d.rectangle([0, 150, 760, 300], fill=(28, 28, 30, 255))
    x = 20
    for s in [256, 128, 64, 48, 32, 24, 16]:
        im = render(s)
        y = 20 + (140 - s) // 2
        prev.alpha_composite(im, (x, y))
        y2 = 20 + (140 - s) // 2 + 150
        prev.alpha_composite(im, (x, y2))
        x += s + 18
    prev.save(os.path.join(HERE, "_shots", "_logo_sheet.png"))
    print("wrote basalt.ico / logo.png / _shots/_logo_sheet.png")


if __name__ == "__main__":
    main()
