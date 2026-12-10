"""03-08 인쇄물을 그리는 부품 (그룹웨어 03 7.8절). 순수 파이썬: `pillow`로 쪽 이미지를 그려 PDF로 묶는다.

- 종이는 A4(150dpi, 1240×1754). 글꼴은 01 첨부 화면 보기의 워터마크가 찾는 한글 글꼴(`sy/attach_services._font`)을 그대로 쓴다.
- `Sheet`는 쪽을 넘기며 글줄·표·결재란을 그린다. 그린 글줄은 `texts`에 쪽별로 모아 둔다(시험이 인쇄물의 글을 확인하는 길).
- 바닥글과 워터마크는 모든 쪽을 그린 뒤(`finish`) 쪽 수를 알고 나서 붙인다.
- 자유 본문 HTML은 02가 거른 허용 목록(`p br strong b em i u s ul ol li h3 h4 blockquote`)만 온다. 여기서는 글자만 뽑아 줄로 그린다.
"""

from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from html.parser import HTMLParser
from typing import Any

from PIL import Image, ImageDraw

from gw.modules.sy.attach_services import _font as _raw_font

PAGE_W, PAGE_H = 1240, 1754
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 90, 90, 120
CONTENT_W = PAGE_W - 2 * MARGIN_X
MAX_PAGES = 100  # 본문이 끝없이 길어도 한 요청이 서버를 오래 잡지 않게 한다
INK, GRAY, LIGHT, SHADE = (20, 20, 20), (110, 110, 110), (190, 190, 190), (236, 236, 236)


@lru_cache(maxsize=32)
def font(size: int):
    return _raw_font(size)


def wrap(text: Any, f, width: int) -> list[str]:
    """글자 단위로 줄을 나눈다(한글은 띄어쓰기와 상관없이 끊는다). 너무 길면 공백 쪽에서 먼저 끊는다."""
    out: list[str] = []
    for para in ("" if text is None else str(text)).split("\n"):
        cur = ""
        for ch in para:
            if cur and f.getlength(cur + ch) > width:
                sp = cur.rfind(" ")
                if sp > len(cur) * 0.4 and ch != " ":
                    out.append(cur[:sp])
                    cur = cur[sp + 1:] + ch
                else:
                    out.append(cur)
                    cur = ch.lstrip() if ch == " " else ch
            else:
                cur += ch
        out.append(cur)
    return out


def fmt_dt(v: Any) -> str:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    return "" if v is None else str(v)


def fmt_cell(v: Any, typ: str | None = None) -> str:
    """명세표·머리표 칸 값. 숫자는 천 단위 쉼표(금액은 정수), 참거짓은 예·아니오."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "예" if v else "아니오"
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
        if d == d.to_integral_value():
            return f"{int(d):,}"
        return f"{d.normalize():,f}"
    return str(v)


class _Html(HTMLParser):
    """자유 본문 → `[(종류, 글)]`. 종류는 `p`·`h`·`li`·`quote`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.cur = ""
        self.kind = "p"
        self.lists: list[list] = []  # [ordered, count]
        self.quote = 0

    def _flush(self) -> None:
        t = self.cur.strip("\n")
        if t.strip():
            self.blocks.append((self.kind, t.strip()))
        self.cur = ""

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.cur += "\n"
        elif tag in ("p", "h3", "h4", "blockquote", "ul", "ol", "li"):
            self._flush()
            if tag in ("ul", "ol"):
                self.lists.append([tag == "ol", 0])
            elif tag == "li":
                self.kind = "li"
                if self.lists:
                    self.lists[-1][1] += 1
                    self.cur = (f"{self.lists[-1][1]}. " if self.lists[-1][0] else "• ")
            elif tag == "blockquote":
                self.quote += 1
                self.kind = "quote"
            else:
                self.kind = "h" if tag in ("h3", "h4") else ("quote" if self.quote else "p")

    def handle_endtag(self, tag):
        if tag in ("p", "h3", "h4", "li", "blockquote", "ul", "ol"):
            self._flush()
            if tag in ("ul", "ol") and self.lists:
                self.lists.pop()
            if tag == "blockquote":
                self.quote = max(0, self.quote - 1)
            self.kind = "quote" if self.quote else "p"

    def handle_data(self, data):
        self.cur += data


def html_blocks(html: str) -> list[tuple[str, str]]:
    p = _Html()
    p.feed(html or "")
    p._flush()
    return p.blocks


class Sheet:
    def __init__(self) -> None:
        self.pages: list[Image.Image] = []
        self.texts: list[list[str]] = []
        self.draw: ImageDraw.ImageDraw | None = None
        self.y = MARGIN_TOP
        self.truncated = False
        self._new_page()

    # ---- 쪽
    def _new_page(self) -> None:
        if len(self.pages) >= MAX_PAGES:
            self.truncated = True
            return
        img = Image.new("RGB", (PAGE_W, PAGE_H), "white")
        self.pages.append(img)
        self.texts.append([])
        self.draw = ImageDraw.Draw(img)
        self.y = MARGIN_TOP

    def ensure(self, h: int) -> None:
        if self.truncated:
            return
        if self.y + h > PAGE_H - MARGIN_BOTTOM and self.y > MARGIN_TOP:
            self._new_page()

    def _put(self, x: int, y: int, text: str, size: int, *, bold: bool = False, fill=INK, anchor: str = "la") -> None:
        if self.truncated or not text:
            return
        self.draw.text((x, y), text, font=font(size), fill=fill, anchor=anchor, stroke_width=1 if bold else 0, stroke_fill=fill)
        self.texts[-1].append(text)

    # ---- 글
    def text(self, text: Any, size: int = 22, *, bold: bool = False, indent: int = 0, gap: int = 8, fill=INK, center: bool = False) -> None:
        f = font(size)
        lh = int(size * 1.45)
        width = CONTENT_W - indent
        for line in wrap(text, f, width):
            self.ensure(lh)
            if self.truncated:
                return
            if center:
                self._put(MARGIN_X + CONTENT_W // 2, self.y, line, size, bold=bold, fill=fill, anchor="ma")
            else:
                self._put(MARGIN_X + indent, self.y, line, size, bold=bold, fill=fill)
            self.y += lh
        self.y += gap

    def rule(self, color=LIGHT, gap: int = 10) -> None:
        self.ensure(gap + 2)
        if self.truncated:
            return
        self.draw.line((MARGIN_X, self.y, MARGIN_X + CONTENT_W, self.y), fill=color, width=2)
        self.y += gap

    def space(self, h: int) -> None:
        self.y += h

    def heading(self, text: str) -> None:
        self.ensure(70)
        self.space(10)
        self.text(text, 26, bold=True, gap=6)
        self.rule(INK, gap=12)

    # ---- 표
    def grid(self, head: list[str], rows: list[list[str]], widths: list[float], *, aligns: list[str] | None = None,
             total: list[str] | None = None, size: int = 20) -> None:
        """열 너비 비율 `widths`. 쪽을 넘기면 머리 줄을 다시 그린다."""
        f = font(size)
        lh = int(size * 1.4)
        pad = 8
        sumw = sum(widths)
        xs = [MARGIN_X]
        for w in widths:
            xs.append(xs[-1] + int(CONTENT_W * w / sumw))
        xs[-1] = MARGIN_X + CONTENT_W
        aligns = aligns or ["l"] * len(widths)

        def cells(vals: list[str]) -> list[list[str]]:
            return [wrap(v, f, xs[i + 1] - xs[i] - 2 * pad) for i, v in enumerate(vals)]

        def draw_row(vals: list[str], shade: bool, bold: bool, is_head: bool = False) -> None:
            cs = cells(vals)
            h = max(len(c) for c in cs) * lh + 2 * pad
            self.ensure(h)
            if self.truncated:
                return
            y0 = self.y
            if shade:
                self.draw.rectangle((xs[0], y0, xs[-1], y0 + h), fill=SHADE)
            for i, lines in enumerate(cs):
                self.draw.rectangle((xs[i], y0, xs[i + 1], y0 + h), outline=LIGHT, width=1)
                for j, ln in enumerate(lines):
                    a = "c" if is_head else aligns[i]
                    if a == "r":
                        self._put(xs[i + 1] - pad, y0 + pad + j * lh, ln, size, bold=bold, anchor="ra")
                    elif a == "c":
                        self._put((xs[i] + xs[i + 1]) // 2, y0 + pad + j * lh, ln, size, bold=bold, anchor="ma")
                    else:
                        self._put(xs[i] + pad, y0 + pad + j * lh, ln, size, bold=bold)
            self.y = y0 + h

        draw_row(head, True, True, True)
        for r in rows:
            h_est = max(len(c) for c in cells(r)) * lh + 2 * pad
            if self.y + h_est > PAGE_H - MARGIN_BOTTOM and self.y > MARGIN_TOP and not self.truncated:
                self._new_page()
                draw_row(head, True, True, True)
            draw_row(r, False, False)
        if total:
            draw_row(total, True, True)
        self.space(12)

    def kv(self, items: list[tuple[str, str]], *, label_w: int = 250, size: int = 21) -> None:
        f = font(size)
        lh = int(size * 1.4)
        for label, value in items:
            lines = wrap(value, f, CONTENT_W - label_w - 20) or [""]
            h = len(lines) * lh + 12
            self.ensure(h)
            if self.truncated:
                return
            y0 = self.y
            self.draw.rectangle((MARGIN_X, y0, MARGIN_X + label_w, y0 + h), fill=SHADE, outline=LIGHT)
            self.draw.rectangle((MARGIN_X + label_w, y0, MARGIN_X + CONTENT_W, y0 + h), outline=LIGHT)
            self._put(MARGIN_X + 10, y0 + 6, label, size, bold=True)
            for j, ln in enumerate(lines):
                self._put(MARGIN_X + label_w + 10, y0 + 6 + j * lh, ln, size)
            self.y = y0 + h
        self.space(12)

    def approval_boxes(self, boxes: list[dict], *, w: int = 170, h: int = 232) -> None:
        """결재란: 칸마다 머리(결재·협조·기안), 도장 모양 상태, 이름, 부서, 일시."""
        per_row = max(1, CONTENT_W // w)
        for start in range(0, len(boxes), per_row):
            self.ensure(h + 14)
            if self.truncated:
                return
            y0 = self.y
            for i, b in enumerate(boxes[start:start + per_row]):
                x0 = MARGIN_X + i * w
                self.draw.rectangle((x0, y0, x0 + w, y0 + h), outline=INK, width=2)
                self.draw.rectangle((x0, y0, x0 + w, y0 + 38), fill=SHADE, outline=INK, width=2)
                self._put(x0 + w // 2, y0 + 6, b["head"], 22, bold=True, anchor="ma")
                if b.get("stamp"):
                    cx, cy = x0 + w // 2, y0 + 38 + 52
                    self.draw.ellipse((cx - 40, cy - 40, cx + 40, cy + 40), outline=(180, 40, 40), width=3)
                    self._put(cx, cy - 13, b["stamp"], 22 if len(b["stamp"]) <= 3 else 17, bold=True, fill=(180, 40, 40), anchor="ma")
                self._put(x0 + w // 2, y0 + 38 + 108, b.get("name") or "", 21, bold=True, anchor="ma")
                if b.get("sub"):
                    self._put(x0 + w // 2, y0 + 38 + 136, b["sub"], 17, fill=GRAY, anchor="ma")
                if b.get("at"):
                    self._put(x0 + w // 2, y0 + 38 + 160, b["at"], 17, fill=GRAY, anchor="ma")
            self.y = y0 + h + 14

    # ---- 끝
    def finish(self, footer: str, watermark: str | None) -> list[Image.Image]:
        """모든 쪽에 바닥글(`{n}/{m}쪽`)과 워터마크를 붙인다. `footer`는 `{n}`·`{m}` 자리를 가진 글."""
        m = len(self.pages)
        out: list[Image.Image] = []
        for n, img in enumerate(self.pages, start=1):
            d = ImageDraw.Draw(img)
            line = footer.format(n=n, m=m)
            d.text((PAGE_W // 2, PAGE_H - 70), line, font=font(18), fill=GRAY, anchor="ma")
            self.texts[n - 1].append(line)
            out.append(center_watermark(img, watermark) if watermark else img)
        return out


def center_watermark(img: Image.Image, text: str) -> Image.Image:
    """쪽 가운데에 비스듬한(30도) 옅은 글씨 한 줄(7.8절 "모든 쪽 가운데에 비스듬히")."""
    img = img.convert("RGBA")
    w, h = img.size
    size = 40
    while size > 16 and font(size).getlength(text) > w * 0.95:
        size -= 2
    f = font(size)
    tw = int(f.getlength(text)) + 40
    th = size * 2
    layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((20, th // 2), text, font=f, fill=(90, 90, 90, 80), anchor="lm", stroke_width=1, stroke_fill=(90, 90, 90, 80))
    layer = layer.rotate(30, resample=Image.BICUBIC, expand=True)
    base = Image.new("RGBA", img.size, (0, 0, 0, 0))
    base.paste(layer, ((w - layer.width) // 2, (h - layer.height) // 2), layer)
    return Image.alpha_composite(img, base).convert("RGB")


def to_pdf(pages: list[Image.Image], *, title: str = "") -> bytes:
    """쪽 이미지를 A4 PDF로 묶는다(150dpi → 595×842pt). 글자는 이미지라 복사·검색이 되지 않는다(7.8절은 글 복사를 요구하지 않는다)."""
    buf = io.BytesIO()
    first, rest = pages[0], pages[1:]
    first.save(buf, "PDF", save_all=True, append_images=rest, resolution=150.0, quality=88, title=title[:100], producer="gw-print")
    return buf.getvalue()
