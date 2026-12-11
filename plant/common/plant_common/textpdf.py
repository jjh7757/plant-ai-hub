"""글자가 있는 결정적 PDF 만들기 (2026-12-11 추가).

같은 입력이면 어느 PC에서 만들어도 바이트가 같다. 두 시스템이 같은 첨부를 따로 만들어 크기·해시를 대조할 때 쓴다
(ERP 시연 seed가 구매품의 견적비교표를 만들고, 그룹웨어 시연 seed가 같은 입력으로 다시 만들어 ERP가 알려 준 크기·해시와 대조한다).

- 글꼴을 **넣지 않는다**: 한글은 Adobe-Korea1 CID 글꼴 이름(`HYGoThic-Medium`)과 표준 CMap `UniKS-UCS2-H`만 적고
  글자는 UTF-16BE 코드로 쓴다. 설치된 글꼴을 읽지 않으므로 바이트가 환경에 따라 달라지지 않는다. 보여 줄 때는 열어 보는 쪽(PDF 뷰어·pdfium)이
  자기 한글 글꼴로 바꿔 그린다. 글자 폭은 PDF 안의 폭 표(라틴 500, 그 밖 1000)를 따른다.
- 복사·검색이 되도록 `ToUnicode`(코드 = 유니코드)를 싣는다.
- 만든 날짜·문서 ID처럼 실행할 때마다 달라지는 값을 넣지 않는다. 좌표는 소수 둘째 자리까지 고정 형식으로 쓴다.
- BMP 밖 글자(이모지 등)는 받지 않는다(`ValueError`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

FONT_NAME = "HYGoThic-Medium"
A4 = (595, 842)
A4_LANDSCAPE = (842, 595)
MARGIN = 40


def char_width(ch: str) -> int:
    """글자 폭(글꼴 크기 1000 기준). 폭 표(`/W`)와 같다: 출력 가능한 ASCII는 500, 그 밖은 1000."""
    return 500 if " " <= ch <= "~" else 1000


def text_width(text: str, size: float) -> float:
    return sum(char_width(c) for c in text) * size / 1000


def _num(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _hex(text: str) -> str:
    out = []
    for c in text:
        o = ord(c)
        if o > 0xFFFF or 0xD800 <= o <= 0xDFFF:
            raise ValueError(f"PDF에 쓸 수 없는 글자: {c!r}")
        if o < 0x20:
            o = 0x20
        out.append(f"{o:04X}")
    return "<" + "".join(out) + ">"


@dataclass
class Page:
    """한 쪽의 그리기 명령. 좌표는 왼쪽 위가 (0, 0)이고 아래로 늘어난다(PDF 좌표로 바꿔 쓴다)."""

    size: tuple[int, int] = A4
    ops: list[str] = field(default_factory=list)
    used: set[int] = field(default_factory=set)

    def text(self, x: float, y: float, text: str, size: float = 10, *, align: str = "left") -> None:
        """`y`는 글자 아랫줄(기준선)의 위에서부터 거리."""
        if not text:
            return
        w = text_width(text, size)
        if align == "right":
            x -= w
        elif align == "center":
            x -= w / 2
        self.used.update(ord(c) >> 8 for c in text)
        self.ops.append(f"BT /F1 {_num(size)} Tf {_num(x)} {_num(self.size[1] - y)} Td {_hex(text)} Tj ET")

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5) -> None:
        h = self.size[1]
        self.ops.append(f"{_num(width)} w {_num(x1)} {_num(h - y1)} m {_num(x2)} {_num(h - y2)} l S")

    def rect(self, x: float, y: float, w: float, h: float, width: float = 0.5) -> None:
        self.ops.append(f"{_num(width)} w {_num(x)} {_num(self.size[1] - y - h)} {_num(w)} {_num(h)} re S")


def _tounicode(high_bytes: set[int]) -> bytes:
    ranges = [f"<{b:02X}00> <{b:02X}FF> <{b:02X}00>" for b in sorted(high_bytes) if not (0xD8 <= b <= 0xDF)]
    body = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def", "/CMapName /Adobe-Identity-UCS def",
            "/CMapType 2 def", "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
    for i in range(0, len(ranges), 100):
        chunk = ranges[i:i + 100]
        body += [f"{len(chunk)} beginbfrange", *chunk, "endbfrange"]
    body += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return ("\n".join(body) + "\n").encode("ascii")


def build(pages: list[Page], *, title: str | None = None) -> bytes:
    """쪽들을 PDF 바이트로."""
    if not pages:
        raise ValueError("쪽이 없습니다")
    objs: list[bytes] = []  # 1부터: objs[i-1]

    def add(b: bytes | str) -> int:
        objs.append(b.encode("latin-1") if isinstance(b, str) else b)
        return len(objs)

    def stream(data: bytes, extra: str = "") -> bytes:
        return f"<< /Length {len(data)}{extra} >>\nstream\n".encode("ascii") + data + b"\nendstream"

    catalog = add("")  # 1, 나중에 채운다
    pages_obj = add("")  # 2
    used = set().union(*(p.used for p in pages)) or {0}
    desc = add(f"<< /Type /FontDescriptor /FontName /{FONT_NAME} /Flags 6 /FontBBox [-6 -145 1003 880] /ItalicAngle 0 "
               "/Ascent 880 /Descent -120 /CapHeight 880 /StemV 93 /MissingWidth 500 >>")
    cid = add(f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /{FONT_NAME} "
              f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Korea1) /Supplement 1 >> /FontDescriptor {desc} 0 R "
              "/DW 1000 /W [1 95 500] >>")
    tou = add(stream(_tounicode(used)))
    font = add(f"<< /Type /Font /Subtype /Type0 /BaseFont /{FONT_NAME} /Encoding /UniKS-UCS2-H "
               f"/DescendantFonts [{cid} 0 R] /ToUnicode {tou} 0 R >>")
    kids = []
    for p in pages:
        content = add(stream(("\n".join(p.ops) + "\n").encode("ascii")))
        kids.append(add(f"<< /Type /Page /Parent {pages_obj} 0 R /MediaBox [0 0 {p.size[0]} {p.size[1]}] "
                        f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {content} 0 R >>"))
    info = None
    if title:
        info = add(f"<< /Title <FEFF{_hex(title)[1:-1]}> >>")
    objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages_obj} 0 R >>".encode("ascii")
    objs[pages_obj - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, b in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode("ascii") + b + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii")
    for o in offsets:
        out += f"{o:010d} 00000 n \n".encode("ascii")
    trailer = f"/Size {len(objs) + 1} /Root {catalog} 0 R" + (f" /Info {info} 0 R" if info else "")
    out += f"trailer\n<< {trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    return bytes(out)


def text_pdf(lines: list[str], *, title: str | None = None, size: float = 10, page_size: tuple[int, int] = A4) -> bytes:
    """줄글 PDF. 쪽이 넘치면 다음 쪽으로 간다(줄은 자르지 않는다). 첫 줄 앞에 `title`이 있으면 크게 쓴다."""
    lead = size * 1.6
    pages = [Page(page_size)]
    y = MARGIN
    if title:
        y += 16
        pages[0].text(MARGIN, y, title, 16)
        y += 16
    for ln in lines:
        y += lead
        if y > page_size[1] - MARGIN:
            pages.append(Page(page_size))
            y = MARGIN + lead
        pages[-1].text(MARGIN, y, ln, size)
    return build(pages, title=title)


def table_pdf(title: str, head: list[tuple[str, str]], cols: list[str], rows: list[list[str]], *, widths: list[float] | None = None,
              aligns: list[str] | None = None, notes: list[str] = (), size: float = 9, page_size: tuple[int, int] = A4_LANDSCAPE) -> bytes:
    """제목 + 머리 항목(이름: 값) + 표 + 꼬리 글. 표는 한 쪽에 들어가는 만큼만 쓴다(넘치면 `ValueError`: 견본 문서용이다).

    `widths`는 칸 폭의 비(없으면 똑같이), `aligns`는 칸마다 `left`·`right`·`center`."""
    p = Page(page_size)
    W, H = page_size
    x0, x1 = MARGIN, W - MARGIN
    y = MARGIN + 18
    p.text(W / 2, y, title, 18, align="center")
    y += 14
    p.line(x0, y, x1, y, 1)
    y += 6
    for label, value in head:
        y += size * 1.7
        p.text(x0, y, f"{label}", size)
        p.text(x0 + 90, y, f": {value}", size)
    y += size * 1.2
    n = len(cols)
    ws = widths or [1] * n
    tot = sum(ws)
    xs = [x0]
    for w in ws:
        xs.append(xs[-1] + (x1 - x0) * w / tot)
    al = aligns or ["left"] * n
    rh = size * 2
    table = [cols, *rows]
    if y + rh * len(table) > H - MARGIN - size * 2 * (len(notes) + 1):
        raise ValueError("표가 한 쪽을 넘습니다")
    for r, row in enumerate(table):
        top = y
        p.rect(x0, top, x1 - x0, rh, 1 if r == 0 else 0.5)
        for c in range(n):
            if c:
                p.line(xs[c], top, xs[c], top + rh)
            v = str(row[c]) if c < len(row) and row[c] is not None else ""
            a = "center" if r == 0 else al[c]
            tx = {"left": xs[c] + 4, "right": xs[c + 1] - 4, "center": (xs[c] + xs[c + 1]) / 2}[a]
            p.text(tx, top + rh - size * 0.65, v, size, align=a)
        y += rh
    for nt in notes:
        y += size * 2
        p.text(x0, y, nt, size)
    return build([p], title=title)


def quote_sheet_pdf(doc_no: str, items: list[tuple[str, str, int]], quotes: list[tuple[str, list[int], str]], *, writer: str) -> bytes:
    """견적비교표(구매품의 첨부). `items` = [(품명, 규격, 수량)], `quotes` = [(업체, [품목마다 단가], 납기)], 첫 업체가 선정 업체.

    업체마다 금액(수량 × 단가)과 합계·납기를 한 표에 놓는다. 금액은 원, 부가세 별도."""
    cols = ["품명", "규격", "수량", *[q[0] for q in quotes]]
    rows = [[n, sp, f"{qty:,}", *[f"{qty * q[1][i]:,}" for q in quotes]] for i, (n, sp, qty) in enumerate(items)]
    rows.append(["합계", "", f"{sum(i[2] for i in items):,}", *[f"{sum(it[2] * q[1][k] for k, it in enumerate(items)):,}" for q in quotes]])
    rows.append(["납기", "", "", *[q[2] for q in quotes]])
    best = quotes[0]
    return table_pdf("견적비교표", [("품의번호", doc_no), ("작성", writer), ("비교 업체", f"{len(quotes)}곳")], cols, rows,
                     widths=[3.4, 2.2, 0.8, *[2.0] * len(quotes)], aligns=["left", "left", "right", *["right"] * len(quotes)],
                     notes=[f"선정: {best[0]} (합계 최저, 납기 {best[2]})", "금액 단위: 원(부가세 별도)"])
