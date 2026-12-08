"""Diff 图片渲染：PIL 把变更差异画成行内红绿对比（图文可视化模式）。

仅依赖 Pillow；字体按优先级探测（Linux 常见中文字体 -> 默认）。
"""

from __future__ import annotations

import os
import re
import json
from urllib.parse import quote
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from .config import WikiSite
from .formatter import diff_url, local_time, recent_changes_url
from .models import Change, DiffInfo

# 配色（深色卡片）
BG = (24, 26, 32)
HEADER_FG = (240, 240, 245)
META_FG = (160, 165, 175)
ADD_BG = (28, 46, 34)
ADD_FG = (140, 230, 160)
DEL_BG = (52, 30, 32)
DEL_FG = (240, 150, 150)
LINK_FG = (110, 160, 235)
# 单条 diff 使用黑底，只有改动的词带色块；聚合摘要沿用原有卡片配色。
DIFF_BG = (0, 0, 0)
DIFF_FG = (224, 224, 224)
INLINE_ADD_BG = (0, 76, 61)
INLINE_ADD_FG = (143, 220, 196)
INLINE_DEL_BG = (102, 12, 8)
INLINE_DEL_FG = (241, 149, 147)
LINE_H = 30
PAD = 22
MAX_W = 900

_FONT_CANDIDATES = [
    # 系统级 MiSans（服务器 /usr/local/share/fonts/MiSans）
    "/usr/local/share/fonts/MiSans/MiSans-Regular.ttf",
    "/usr/local/share/fonts/MiSans/MiSans-Normal.ttf",
    "/usr/share/fonts/truetype/misans/MiSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:\\Windows\\Fonts\\msyh.ttc",
    "C:\\Windows\\Fonts\\simhei.ttf",
]

_FONT_BOLD_CANDIDATES = [
    "/usr/local/share/fonts/MiSans/MiSans-Semibold.ttf",
    "/usr/local/share/fonts/MiSans/MiSans-Demibold.ttf",
    "/usr/local/share/fonts/MiSans/MiSans-Bold.ttf",
    "/usr/share/fonts/truetype/misans/MiSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "C:\\Windows\\Fonts\\msyhbd.ttc",
]


def _font(size: int, bold: bool = False):
    candidates = list(_FONT_BOLD_CANDIDATES if bold else []) + list(_FONT_CANDIDATES)
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap(draw, text, font, max_w):
    """按像素宽度折行。"""
    lines = []
    for raw in text.split("\n"):
        cur = ""
        for ch in raw:
            if draw.textlength(cur + ch, font=font) > max_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines


def _inline_spans(before: str, after: str) -> list[tuple[str, str]]:
    """英文按词、中文按字比对，避免把单词中偶然相同的字母当作上下文。"""
    old = re.findall(r"[A-Za-z0-9_]+|\s+|.", before)
    new = re.findall(r"[A-Za-z0-9_]+|\s+|.", after)
    spans = []
    for kind, i1, i2, j1, j2 in SequenceMatcher(
        None, old, new, autojunk=False
    ).get_opcodes():
        if kind == "equal":
            spans.append(("ctx", "".join(old[i1:i2])))
        else:
            if i1 != i2:
                spans.append(("del", "".join(old[i1:i2])))
            if j1 != j2:
                spans.append(("add", "".join(new[j1:j2])))
    return spans


def _diff_rows(info: DiffInfo) -> list[list[tuple[str, str]]]:
    """合并相邻的删除/新增行；上下文边界与单独增删仍各自保留。"""
    rows = []
    index = 0
    while index < len(info.lines):
        if info.lines[index].kind not in ("del", "add"):
            index += 1
            continue
        deleted, added = [], []
        while index < len(info.lines) and info.lines[index].kind == "del":
            deleted.append(info.lines[index].text)
            index += 1
        while index < len(info.lines) and info.lines[index].kind == "add":
            added.append(info.lines[index].text)
            index += 1
        for before, after in zip_longest(deleted, added, fillvalue=""):
            rows.append(_inline_spans(before, after))
    return rows


def _wrap_spans(draw, spans, font, bold_font, max_w):
    """按实际字宽折行，跨行后保留每段文字的增删样式。"""
    lines = [[]]
    width = 0
    for kind, text in spans:
        span_font = bold_font if kind in ("add", "del") else font
        for ch in text:
            if ch == "\n":
                lines.append([])
                width = 0
                continue
            line = lines[-1]
            previous = line[-1][1] if line and line[-1][0] == kind else ""
            advance = draw.textlength(previous + ch, font=span_font) - draw.textlength(
                previous, font=span_font
            )
            if line and width + advance > max_w:
                lines.append([])
                line = lines[-1]
                previous = ""
                width = 0
                advance = draw.textlength(ch, font=span_font)
            if previous:
                line[-1] = (kind, previous + ch)
            else:
                line.append((kind, ch))
            width += advance
    return lines


def _draw_diff_line(draw, spans, x, y, font, bold_font):
    """原文自然连排，删除处画红底删除线，新增处画绿底。"""
    ascent, descent = font.getmetrics()
    baseline = y + (LINE_H - ascent - descent) / 2 + ascent
    for kind, text in spans:
        span_font = bold_font if kind in ("add", "del") else font
        width = draw.textlength(text, font=span_font)
        fg = DIFF_FG
        if kind in ("add", "del"):
            bg, fg = (
                (INLINE_ADD_BG, INLINE_ADD_FG)
                if kind == "add" else (INLINE_DEL_BG, INLINE_DEL_FG)
            )
            draw.rectangle((x, y, x + width, y + LINE_H - 3), fill=bg)
        draw.text((x, baseline), text, font=span_font, fill=fg, anchor="ls")
        if kind == "del":
            box = draw.textbbox((x, baseline), text, font=span_font, anchor="ls")
            strike_y = (box[1] + box[3]) / 2
            draw.line((x, strike_y, x + width, strike_y), fill=fg, width=2)
        x += width


def render_change_image(
    site: WikiSite,
    change: Change,
    info: DiffInfo | None,
    out_path: str | Path,
    *,
    max_lines: int = 12,
    template_lang: str | None = None,
) -> Path:
    """把单条变更渲染为 PNG 卡片。返回图片路径。"""
    site_lang = site.language
    lang = template_lang or site_lang
    zh = lang.startswith("zh")
    site_tag = "[EN]" if site_lang.startswith("en") else ("[ZH]" if site_lang.startswith("zh") else f"[{site_lang.upper()}]")

    head_title = (
        f"{site_tag} {change.title}"
        + (" · " + (zh and "新页面" or "new page") if change.type == "new" else "")
    )
    meta = [
        ((zh and "编辑者" or "Editor") + ": " + change.user),
        ((zh and "时间" or "Time") + ": " + local_time(change.timestamp, site.timezone)),
        (
            (zh and "变更" or "Changes") + ": "
            + (("+" if change.sizediff >= 0 else "") + str(change.sizediff) + " bytes")
        ),
    ]
    if change.comment:
        meta.append((zh and "摘要" or "Summary") + ": " + change.comment)

    # 一组旧/新文本合并为一行，截断时保留完整的替换内容。
    diff_rows: list[list[tuple[str, str]]] = []
    if info and info.lines:
        rows = _diff_rows(info)
        diff_rows = rows[:max_lines]
        hidden = len(rows) - len(diff_rows)
        if hidden > 0:
            diff_rows.append([("more", zh and f"… 其余 {hidden} 行" or f"… {hidden} more lines")])
    if change.type == "new" and info is None:
        diff_rows.append([("add", zh and "（新页面）" or "(new page)")])

    # 布局
    W = 600
    font_head = _font(28, bold=True)
    font_meta = _font(22)
    font_diff = _font(24)
    font_diff_bold = _font(24, bold=True)
    font_link = _font(18)
    tmp = Image.new("RGB", (10, 10))
    td = ImageDraw.Draw(tmp)
    inner_w = W - PAD * 2 - 20

    head_lines = _wrap(td, head_title, font_head, inner_w)
    meta_lines = []
    for mtext in meta:
        meta_lines.extend(_wrap(td, mtext, font_meta, inner_w))
    diff_lines_all = []
    for spans in diff_rows:
        diff_lines_all.extend(
            _wrap_spans(td, spans, font_diff, font_diff_bold, inner_w - 24)
        )
    url = diff_url(site, change)
    link_lines = ["完整差异可在页面历史中查看。" if zh else "The full diff is available in the page history."]

    h = PAD * 2
    h += len(head_lines) * 38 + 10
    h += len(meta_lines) * 28 + 14
    if diff_lines_all:
        h += 18 + 8 + len(diff_lines_all) * LINE_H + 14
    h += len(link_lines) * 24 + 6

    img = Image.new("RGB", (W, h), DIFF_BG)
    d = ImageDraw.Draw(img)
    y = PAD
    for seg in head_lines:
        d.text((PAD, y), seg, font=font_head, fill=HEADER_FG)
        y += 38
    y += 10
    for seg in meta_lines:
        d.text((PAD, y), seg, font=font_meta, fill=META_FG)
        y += 28
    y += 14

    if diff_lines_all:
        d.line([(PAD, y), (W - PAD, y)], fill=(60, 64, 74), width=2)
        y += 18
        for spans in diff_lines_all:
            _draw_diff_line(d, spans, PAD + 12, y, font_diff, font_diff_bold)
            y += LINE_H
        y += 14

    for seg in link_lines:
        d.text((PAD, y), seg, font=font_link, fill=LINK_FG)
        y += 24

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = PngInfo()
    metadata.add_text("wiki_presentation",json.dumps({"diff_url":url,
        "page_url":site.base_url.rstrip('/')+'/wiki/'+quote(change.title.replace(' ','_'),safe=''),
        "recent_url":recent_changes_url(site)},ensure_ascii=False))
    img.save(out_path, "PNG",pnginfo=metadata)
    return out_path


def render_digest_image(
    site: WikiSite,
    changes: list,
    out_path: str | Path,
    *,
    max_items: int = 10,
    template_lang: str | None = None,
) -> Path:
    """把聚合摘要渲染为图片卡片：站点标签 + 每条变更一行。"""
    site_lang = site.language
    lang = template_lang or site_lang
    zh = lang.startswith("zh")
    site_tag = "[EN]" if site_lang.startswith("en") else ("[ZH]" if site_lang.startswith("zh") else f"[{site_lang.upper()}]")
    n = len(changes)

    head = f"{site_tag} " + (zh and f"聚合推送：{n} 条变更" or f"Digest: {n} changes")

    W = MAX_W
    font_head = _font(26)
    font_item = _font(20)
    font_link = _font(18)
    tmp = Image.new("RGB", (10, 10))
    td = ImageDraw.Draw(tmp)
    inner_w = W - PAD * 2 - 20

    rows = []  # (kind, text)
    for c in changes[:max_items]:
        kind = "add" if c.sizediff >= 0 else "del"
        size = ("+" if c.sizediff >= 0 else "") + str(c.sizediff)
        title = f"{c.title}  ({c.user}, {size} bytes)"
        segs = _wrap(td, title, font_item, inner_w - 30)
        rows.append((kind, segs[0]))
        for extra in segs[1:]:
            rows.append(("ctx", extra))
    hidden = n - min(n, max_items)
    if hidden > 0:
        rows.append(("ctx", zh and f"… 其余 {hidden} 条" or f"… {hidden} more"))

    url = recent_changes_url(site)
    link_lines = _wrap(td, url, font_link, inner_w)

    h = PAD * 2 + 38 + 14
    h += len(rows) * LINE_H + 14
    h += len(link_lines) * 24

    img = Image.new("RGB", (W, h), BG)
    d = ImageDraw.Draw(img)
    y = PAD
    d.text((PAD, y), head, font=font_head, fill=HEADER_FG)
    y += 38 + 14
    for kind, seg in rows:
        if kind == "add":
            bg, fg, marker = ADD_BG, ADD_FG, "+"
        elif kind == "del":
            bg, fg, marker = DEL_BG, DEL_FG, "-"
        else:
            bg, fg, marker = (30, 32, 40), META_FG, " "
        d.rounded_rectangle((PAD, y - 4, W - PAD, y - 4 + LINE_H), radius=8, fill=bg)
        d.text((PAD + 12, y), marker + " " + seg, font=font_item, fill=fg)
        y += LINE_H
    y += 14
    for seg in link_lines:
        d.text((PAD, y), seg, font=font_link, fill=LINK_FG)
        y += 24

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path
