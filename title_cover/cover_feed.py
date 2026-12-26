"""在本地用实图和标题排小卡片。角标和折行只模拟阅读环境，不给作品打分。"""

import os
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

from mcp.types import ImageContent, TextContent
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import Field

from .protocol import OperationError, media_blocks
from .storage import fingerprint, inspect_cover
from .platform_covers import Picture, Preview, Record, find_plan


DEFAULT_PAGE_SIZE = 6


def sheet_fonts():
    # Windows 的 MCP 子进程保留 SYSTEMROOT，Pillow 自动找字体依赖的 WINDIR 可能为空。
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR")
    folder = Path(root) / "Fonts" if root else Path()
    try:
        return (
            ImageFont.truetype(folder / "msyhbd.ttc", 16),
            ImageFont.truetype(folder / "msyh.ttc", 14),
            True,
        )
    except OSError:
        return ImageFont.load_default(size=16), ImageFont.load_default(size=14), False


def jpeg(canvas, budget):
    for quality in (90, 84, 75, 65):
        out = BytesIO()
        canvas.save(out, "JPEG", quality=quality, optimize=True)
        if out.tell() <= budget:
            return out.getvalue()
    return jpeg(
        canvas.resize(
            (canvas.width * 4 // 5, canvas.height * 4 // 5), Image.Resampling.LANCZOS
        ),
        budget,
    )


class Neighbor(Record):
    """本片工程内的同平台邻卡。真实对照请标 reference，其他自制候选标 candidate。"""

    file: str
    title: str
    kind: Literal["candidate", "reference"] = "candidate"


# 卡片宽度与遮挡只用于缩图检查，不作为发布限制。
_LAYOUTS = {
    "main": ("B 站 · 主图", 224, 2, "time"),
    "wide": ("B 站 · 宽版", 304, 3, "time"),
    "note": ("小红书 · 笔记", 192, 2, "play"),
    "vertical": ("抖音 · 竖图", 171, 3, "bottom"),
    "horizontal": ("抖音 · 横图", 228, 2, "bottom"),
    "profile": ("视频号 · 主页", 165, 3, "bottom"),
    "share": ("视频号 · 分享", 236, 2, "play"),
    "thumbnail": ("YouTube", 304, 3, "time"),
    "shorts": ("YouTube Shorts", 189, 3, "actions"),
}


def _lines(title, font, width):
    """按实际字宽模拟两行可见区，保存时仍用原始标题。"""
    lines = [""]
    for char in title:
        if char == "\r":
            continue
        if char == "\n" or font.getlength(lines[-1] + char) > width:
            if len(lines) == 2:
                while lines[-1] and font.getlength(lines[-1] + "…") > width:
                    lines[-1] = lines[-1][:-1]
                lines[-1] += "…"
                return lines, True
            lines.append("")
        if char != "\n":
            lines[-1] += char
    return lines, False


def _tile(path, size, overlay, font, zh):
    w, h = size
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        # 邻卡可以有不同画幅。当前候选在排版前已经按本位置实测过比例。
        tile = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(tile, "RGBA")
    shadow = (0, 0, 0, 155)
    if overlay == "time":
        draw.rounded_rectangle((w - 48, h - 26, w - 5, h - 5), 4, fill=shadow)
        draw.text((w - 26, h - 16), "时长" if zh else "TIME", font=font, fill="white", anchor="mm")
    elif overlay == "play":
        draw.ellipse((w - 30, 7, w - 7, 30), fill=shadow)
        draw.polygon([(w - 21, 13), (w - 21, 24), (w - 13, 18)], fill="white")
    else:
        draw.rectangle((0, h - 31, w, h), fill=shadow)
        draw.text((9, h - 16), "底部信息区" if zh else "Overlay", font=font, fill="white", anchor="lm")
        if overlay == "actions":
            for y in range(h - 128, h - 32, 32):
                draw.ellipse((w - 29, y, w - 8, y + 21), fill=shadow, outline="white")
    return tile


def _sheet(slot, cards, position, layout):
    label, w, columns, overlay = _LAYOUTS[slot.slot]
    a, b = map(int, slot.ratio.split(":"))
    h = round(w * b / a)
    gap, top, step = 14, 48, h + 62
    cols = 2 if len(cards) == 4 else min(len(cards), columns)
    rows = (len(cards) + cols - 1) // cols
    width = (w + gap) * cols + gap
    canvas = Image.new("RGB", (width, top + rows * step), "#f4f5f7")
    bold, regular, zh = sheet_fonts()
    draw = ImageDraw.Draw(canvas)
    ink = "#17202c"
    subtitle = {"single": "单图检查", "comparison": "候选对照", "feed": "邻卡对照"}[layout]
    head = f"{label}  {slot.ratio}" if zh else f"{slot.slot}  {slot.ratio}"
    draw.text((gap, 7), head, font=bold, fill=ink, anchor="lt")
    draw.text((gap, 27), f"本地模拟 · {subtitle}" if zh else f"Simulation / {layout}",
              font=regular, fill="#57616f", anchor="lt")
    issues = []
    if not zh and any(not title.isascii() for _, title in cards):
        issues.append("font_unavailable")
    for i, (path, title) in enumerate(cards):
        x = gap + i % cols * (w + gap)
        y = top + i // cols * step
        tile = _tile(path, (w, h), overlay, regular, zh)
        canvas.paste(tile, (x, y))
        lines, clipped = _lines(title, bold, w - 4)
        if i + 1 == position and clipped:
            issues.append("title_clipped")
        for j, line in enumerate(lines):
            draw.text((x + 2, y + h + 7 + j * 21), line, font=bold, fill=ink, anchor="lt")
    return jpeg(canvas, budget=390_000), issues


def preview_cover_feed(
    plan_id: str,
    slot: str,
    title: str,
    file: str,
    neighbors: list[Neighbor] | None = None,
    position: Annotated[int, Field(ge=1)] = 1,
    offset: Annotated[int, Field(ge=0)] = 0,
) -> list[TextContent | ImageContent]:
    """用当前计划的 S 编号、完整标题和工程内相对图片路径做小图检查，返回 V 编号与模拟图。
    neighbors 可给同工程内同平台的 file、title 和 kind（真实邻卡 reference，另一个候选 candidate）。
    position 从 1 起，换位时保持邻卡顺序。分页沿用完整 neighbors，按 next_offset 续看。仅本地预览，不保存定稿或预测点击率。
    """
    plan = find_plan(plan_id)
    target = plan.slot(slot)
    if not title.strip():
        raise ValueError("请给出配图的实际标题")
    neighbors = neighbors or []
    if offset and offset >= len(neighbors):
        raise ValueError("按 next_offset 续看本组邻卡")
    shown = neighbors[offset:offset + DEFAULT_PAGE_SIZE - 1]
    if position > len(shown) + 1:
        raise ValueError("position 须在本屏卡片范围内，从 1 起")
    path = plan.path(file)
    digest = fingerprint(path)
    width, height = inspect_cover(path, target.ratio)
    cards = []
    for row in shown:
        other = plan.path(row.file)
        if not row.title.strip():
            raise ValueError("请给出实际邻卡标题")
        if row.kind == "candidate":
            inspect_cover(other, target.ratio)
        cards.append((other, row.title))
    cards.insert(position - 1, (path, title))
    layout = "single" if not shown else "comparison"
    if any(row.kind == "reference" for row in shown):
        layout = "feed"
    try:
        image, issues = _sheet(target, cards, position, layout)
    except (OSError, ValueError) as exc:
        raise OperationError("invalid_media", "cover", str(exc), "核对本屏候选和邻卡原图") from exc
    if fingerprint(path) != digest:
        raise OperationError("file_changed", "cover", "预览过程中原图已变", "按原参数重新预览")
    relative = path.relative_to(Path(plan.project).resolve()).as_posix()
    preview = Preview(target, title, relative, Picture(sha256=digest, width=width, height=height))
    info = dict(preview_id=plan.remember(preview), slot=slot, width=width, height=height,
                layout=layout, issues=issues)
    if shown:
        end = offset + len(shown)
        info.update(position=position, offset=offset, shown=len(shown), total=len(neighbors),
                    next_offset=end if end < len(neighbors) else None)
    return media_blocks(info, image)
