"""把用户提供的 Logo（白底深蓝线条扫描图）处理为应用图标套件。

原图线条极细（750px 画布上线宽约 7px），直接缩到界面尺寸会消失或糊成一片。
因此对 UI 用小尺寸统一做一次形态学加粗（膨胀半径 5px，等效线宽约 2.4 倍），
再按目标尺寸降采样，保证 44px 下双 C 与笔记本仍可辨认。

输出（assets/）：
  logo-mark.png   750×750 透明底原始精度（README / 关于页大图）
  logo.png        512×512 透明底原始精度
  logo-invert.png 512×512 浅色线条版（深色主题）
  logo-176.png    176×176 加粗版，顶栏 4× 超采样（CSS 显示 44px）
  favicon.png     64×64 加粗版
  apple-touch-icon.png 180×180 加粗版
  logo.ico        Windows 多尺寸（小尺寸走加粗母版）
"""

from __future__ import annotations

import io
from pathlib import Path

try:  # 仅生成图标时需要；打包脚本在无源图时会跳过，不强制安装
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:  # pragma: no cover
    np = None
    Image = ImageDraw = ImageFilter = None

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "logo-source.png"  # 用户提供的原始 Logo（白底深蓝线条）
OUT = ROOT / "assets"
OUT.mkdir(exist_ok=True)

INK = (10, 24, 40)          # 实测主色 #0A1828
INK_LIGHT = (222, 233, 246)  # 深色主题下用的浅色线条
BOLD_RADIUS = 5             # 膨胀半径（750 画布像素）


def load_alpha() -> np.ndarray:
    """白底图 -> alpha 通道：白=透明，深色=不透明，保留原始抗锯齿。"""
    a = np.asarray(Image.open(SRC).convert("RGB")).astype(np.float32)
    luma = 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    return np.clip((250.0 - luma) / 250.0 * 255.0, 0, 255).astype(np.uint8)


def trim_square(alpha: np.ndarray, pad_ratio: float = 0.035) -> np.ndarray:
    """按内容裁边并补成正方形，使各尺寸缩放时不变形、图形居中。"""
    ys, xs = np.where(alpha > 12)
    y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
    h, w = y1 - y0 + 1, x1 - x0 + 1
    side = max(h, w) + 2 * int(max(h, w) * pad_ratio)
    canvas = np.zeros((side, side), dtype=np.uint8)
    canvas[(side - h) // 2 : (side - h) // 2 + h, (side - w) // 2 : (side - w) // 2 + w] = alpha[
        y0 : y1 + 1, x0 : x1 + 1
    ]
    return canvas


def colorize(mask: np.ndarray, rgb) -> Image.Image:
    h, w = mask.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    rgba[:, :, 3] = mask
    return Image.fromarray(rgba, "RGBA")


def resize(im: Image.Image, size: int) -> Image.Image:
    return im.resize((size, size), Image.LANCZOS)


def write_ico(frames: list[Image.Image], path: Path) -> None:
    """手工拼 ICO，避免 Pillow 把所有帧从单张图重采样（会让小尺寸线条消失）。"""
    import struct

    blobs = []
    for im in frames:
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        blobs.append((im.size[0], buf.getvalue()))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = len(header) + 16 * len(blobs)
    entries, payload = b"", b""
    for side, data in blobs:
        # ICO 里 256 用 0 表示
        dim = 0 if side >= 256 else side
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data
    path.write_bytes(header + entries + payload)


def main() -> None:
    if not SRC.exists():
        print(f"[skip] 未找到源图 {SRC}，沿用现有 assets 图标")
        return
    if np is None or Image is None:
        print("[skip] 未安装 numpy / Pillow，沿用现有 assets 图标（如需重生成请安装 requirements-build.txt）")
        return
    fine = trim_square(load_alpha())
    bold = np.asarray(
        Image.fromarray(fine, "L").filter(ImageFilter.MaxFilter(BOLD_RADIUS * 2 + 1))
    )

    fine_img = colorize(fine, INK)
    light_img = colorize(fine, INK_LIGHT)
    bold_img = colorize(bold, INK)

    # 原始精度：大图展示
    fine_img.save(OUT / "logo-mark.png", optimize=True)
    resize(fine_img, 512).save(OUT / "logo.png", optimize=True)
    resize(light_img, 512).save(OUT / "logo-invert.png", optimize=True)
    resize(colorize(bold, INK_LIGHT), 512).save(OUT / "logo-invert-bold.png", optimize=True)

    # UI 小尺寸：加粗母版
    resize(bold_img, 176).save(OUT / "logo-176.png", optimize=True)
    resize(colorize(bold, INK_LIGHT), 176).save(OUT / "logo-invert-176.png", optimize=True)

    # 浏览器标签页 / iOS 主屏：白色圆角底板（标签栏深色模式下深蓝线条不可见）
    def plated(size: int, radius: int) -> Image.Image:
        canvas = Image.new("RGBA", (size, size), (255, 255, 255, 255))
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
        canvas.putalpha(mask)
        mark = resize(bold_img, size - 4)
        canvas.paste(mark, (2, 2), mark)
        return canvas

    plated(64, 14).save(OUT / "favicon.png", optimize=True)
    plated(180, 40).save(OUT / "apple-touch-icon.png", optimize=True)
    resize(bold_img, 256).save(OUT / "logo256.png", optimize=True)

    # ICO：小尺寸走加粗母版，大尺寸保留原始精度
    frames = [resize(bold_img, s) for s in (16, 32, 48, 64)] + [
        resize(fine_img, s) for s in (128, 256)
    ]
    write_ico(frames, OUT / "logo.ico")

    (OUT / "logo.svg").unlink(missing_ok=True)
    print(f"canvas {fine.shape[0]}px, bold radius {BOLD_RADIUS}")
    for f in sorted(OUT.iterdir()):
        print(f"  {f.name:22s} {f.stat().st_size / 1024:7.1f} KB")


if __name__ == "__main__":
    main()
