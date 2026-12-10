"""데이터북이 만드는 PDF — 목차 출력(06-10, 5.10절), 자재 목록(7.9절 `03자재목록`), 보수 기록 요약(7.9절 `04보수`).

PyMuPDF 내장 한글 글꼴(`korea`)로 그린다(05-03·02-08과 같다). 글은 한 줄 칸에 맞춰 자른다. 이 파일은 DB를 읽지 않는다: 부른 쪽이 만든 값만 그린다.
"""

from __future__ import annotations

from typing import Any, Sequence

import pymupdf

FONT = "korea"
PAGE_W, PAGE_H = 595.0, 842.0
M = 36.0


def _t(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "hour") else v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "예" if v else "아니오"
    return str(v)


def fit(text: str, width: float, size: float) -> str:
    t = text
    while t and pymupdf.get_text_length(t, fontname=FONT, fontsize=size) > width:
        t = t[:-1]
    return t


class Pdf:
    """세로 A4. `line`은 한 줄, `table`은 열 너비(비율)대로 줄을 그린다. 쪽 아래에 바닥글(등급·쪽)을 넣는다."""

    def __init__(self, title: str, foot: str, *, draft: bool = False):
        self.doc = pymupdf.open()
        self.title, self.foot, self.draft = title, foot, draft
        self.page = None
        self.pno = 0
        self.y = 0.0
        self._new()

    def _new(self) -> None:
        self.page = self.doc.new_page(width=PAGE_W, height=PAGE_H)
        self.pno += 1
        self.page.insert_text((M, 40), fit(self.title, PAGE_W - 2 * M, 13), fontname=FONT, fontsize=13)
        self.page.insert_text((M, PAGE_H - 20), fit(self.foot, PAGE_W - 2 * M - 60, 7), fontname=FONT, fontsize=7)
        self.page.insert_text((PAGE_W - M - 30, PAGE_H - 20), str(self.pno), fontname=FONT, fontsize=7)
        if self.draft:  # 초안 워터마크(5.10절 규칙 ②)
            self.page.insert_text((110, 480), "초안", fontname=FONT, fontsize=110, color=(0.88, 0.88, 0.88), rotate=0)
        self.y = 62.0

    def ensure(self, h: float) -> None:
        if self.y + h > PAGE_H - 40:
            self._new()

    def line(self, text: str, size: float = 9.0, gap: float = 14.0, *, bold: bool = False) -> None:
        self.ensure(gap)
        self.page.insert_text((M, self.y), fit(text, PAGE_W - 2 * M, size), fontname=FONT, fontsize=size,
                              color=(0, 0, 0.45) if bold else (0, 0, 0))
        self.y += gap

    def gap(self, h: float = 8.0) -> None:
        self.y += h

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float], *, size: float = 7.5, row_h: float = 15.0) -> None:
        total = float(sum(widths))
        scale = (PAGE_W - 2 * M) / total
        ws = [w * scale for w in widths]

        def draw_row(vals: Sequence[Any], head: bool) -> None:
            self.ensure(row_h + 2)
            x, y = M, self.y
            for w, v in zip(ws, vals):
                r = pymupdf.Rect(x, y - 10, x + w, y - 10 + row_h)
                self.page.draw_rect(r, color=(0, 0, 0), fill=(0.9, 0.9, 0.9) if head else None, width=0.4)
                self.page.insert_text((x + 2, y), fit(_t(v), w - 4, size), fontname=FONT, fontsize=size)
                x += w
            self.y += row_h

        draw_row(list(headers), True)
        for r in rows:
            self.ensure(row_h + 2)
            if self.y + row_h > PAGE_H - 40:
                self._new()
                draw_row(list(headers), True)
            draw_row(r, False)

    def tobytes(self) -> bytes:
        try:
            return self.doc.tobytes()
        finally:
            self.doc.close()


def render_simple(title: str, foot: str, head_lines: Sequence[str], headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float]) -> bytes:
    """머리 몇 줄 + 표 하나."""
    p = Pdf(title, foot)
    for ln in head_lines:
        p.line(ln, 9)
    p.gap()
    p.table(headers, rows, widths)
    return p.tobytes()


def render_toc(d: dict) -> bytes:
    """목차 출력(5.10절). `d` = `print_services.toc_data`의 결과.

    ① 표지 ② 목차 ③ 수록 파일 목록 ④ 점검 요약 ⑤ 확인 칸. 조립중·개정중(`d['draft']`)이면 "초안" 워터마크를 덮는다.
    """
    h = d["head"]
    title = f"데이터북 {h['book_no']}" + (f" Rev.{h['rev']}" if h.get("rev") is not None else " (초안)")
    p = Pdf(title, f"등급 {h.get('grade_name') or '-'} · 출력자 {h.get('printer') or '-'} · {h.get('printed_at') or ''}", draft=d["draft"])
    p.line(h.get("company") or "", 11, 18, bold=True)
    p.line(f"데이터북번호 {h['book_no']}" + (f"  Rev.{h['rev']}" if h.get("rev") is not None else "  (발행 전)"), 11, 18)
    p.line(f"프로젝트 {h.get('pjt_no') or ''} {h.get('pjt_name') or ''}", 10)
    p.line(f"매출처 {h.get('cust_name') or ''}", 10)
    p.line(f"호기 {h.get('unit_no') or ''} {h.get('unit_name') or ''}", 10)
    p.line(f"발행일 {_t(h.get('issued_at')) or '-'}   발행한 사람 {h.get('issued_by_name') or '-'}", 10)
    p.line(f"등급 {h.get('grade_name') or '-'}", 10)
    p.gap(12)
    p.line("목차", 11, 16, bold=True)
    p.table(["순번", "목차 항목", "안내", "요구", "수록 상태", "수록", "해당없음 사유"],
            [[r["sec_no"], r["sec_name"], r.get("guide_text"), r["req_name"], r["fill_name"], r["item_cnt"], r.get("na_reason")] for r in d["secs"]],
            [28, 150, 120, 42, 46, 28, 110], size=7)
    p.gap(12)
    p.line("수록 파일 목록", 11, 16, bold=True)
    p.table(["순번", "항목 제목", "원천번호", "파일명", "쪽", "해시", "등급"],
            [[f["sec_no"], f["title"], f.get("src_no"), f["file_name"], f.get("page_count"), (f.get("file_hash") or "")[:12], f.get("grade_name")]
             for f in d["files"]],
            [28, 130, 70, 130, 24, 60, 40], size=7)
    p.gap(12)
    c = d.get("check")
    p.line("점검 요약" + (f" — {_t(c['run_at'])} {c.get('kind_name') or ''}" if c else ""), 11, 16, bold=True)
    if c:
        p.table(["점검항목", "결과", "대상", "내용"], [[i["check_name"], i["result_name"], i.get("target_text"), i.get("detail")] for i in c["items"]],
                [80, 36, 150, 220], size=7)
    else:
        p.line("점검 기록 없음", 8)
    p.gap(20)
    p.line("확인", 11, 18, bold=True)
    p.line("품질책임자 서명 ________________________    공인검사원 확인 ________________________ (서명본은 순번 02에 수록)", 8.5, 24)
    return p.tobytes()
