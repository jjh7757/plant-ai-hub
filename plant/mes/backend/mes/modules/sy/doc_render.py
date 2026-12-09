"""문서 그리기와 워터마크 (MES 01 7.10절 "그리기", 7.11절 `attach_get`·`attach_export`).

서버가 원본(PDF·이미지)을 쪽 이미지(PNG)로 그리고 워터마크(비스듬히 반복, 반투명)를 이미지에 넣어 보낸다.
원본은 POP로 내려가지 않는다. 라이브러리는 PyMuPDF(순수 파이썬 휠, Windows에서 바로 설치된다).
워터마크 글꼴은 PyMuPDF 내장 한글 글꼴(`korea`)이라 시스템 글꼴에 기대지 않는다.

이 파일은 DB를 모른다(바이트와 글자만 다룬다). 판정·기록은 `attach_services.py`·`doc_services.py`가 한다.
"""

from __future__ import annotations

import pymupdf

RENDERABLE_EXT = {"pdf", "png", "jpg", "jpeg", "tif", "tiff"}
_IMAGE_EXT = {"png", "jpg", "jpeg", "tif", "tiff"}
_FONT = "korea"
_GRAY = (0.35, 0.35, 0.35)


def ext_of(file_name: str | None) -> str:
    n = (file_name or "").rsplit(".", 1)
    return n[1].lower() if len(n) == 2 else ""


def is_renderable(file_name: str | None) -> bool:
    """PDF·이미지만 쪽 이미지로 그릴 수 있다(7.11절). 다른 형식(엑셀·DICOM 등)은 화면 보기를 줄 수 없다."""
    return ext_of(file_name) in RENDERABLE_EXT


def _open(data: bytes, ext: str) -> pymupdf.Document:
    return pymupdf.open(stream=data, filetype="pdf" if ext == "pdf" else ext)


def page_count(data: bytes, file_name: str) -> int:
    ext = ext_of(file_name)
    if ext not in RENDERABLE_EXT:
        return 0
    with _open(data, ext) as d:
        return d.page_count


def _stamp(page: pymupdf.Page, text: str, *, opacity: float = 0.28) -> None:
    """쪽 전체에 문구를 -30도로 비스듬히 반복해 넣는다(가로세로 간격은 쪽 크기에 비례)."""
    w, h = page.rect.width, page.rect.height
    size = max(12.0, min(w, h) / 34.0)
    step_x = max(size * (len(text) * 0.62 + 4), 160.0)
    step_y = size * 5.0
    mat = pymupdf.Matrix(-30)
    y = -h * 0.2
    row = 0
    while y < h * 1.4:
        x = -w * 0.2 + (step_x / 2 if row % 2 else 0)
        while x < w * 1.4:
            p = pymupdf.Point(x, y)
            page.insert_text(p, text, fontname=_FONT, fontsize=size, color=_GRAY, fill_opacity=opacity,
                             morph=(p, mat), overlay=True)
            x += step_x
        y += step_y
        row += 1


def render_page(data: bytes, file_name: str, page: int, dpi: int, watermark: str | None) -> tuple[bytes, int]:
    """`page`(1부터)쪽을 PNG로 그린다. 워터마크 문구가 있으면 그림 위에 덮는다. (PNG 바이트, 전체 쪽 수)."""
    ext = ext_of(file_name)
    if ext not in RENDERABLE_EXT:
        raise ValueError("그릴 수 없는 형식입니다.")
    with _open(data, ext) as d:
        total = d.page_count
        if page < 1 or page > total:
            raise IndexError(f"쪽 번호가 범위를 벗어났습니다: {page}/{total}")
        pix = d[page - 1].get_pixmap(dpi=max(36, int(dpi)))
    if not watermark:
        return pix.tobytes("png"), total
    # 그린 그림에 문구를 덮은 새 쪽을 72dpi로 다시 그리면 픽셀 크기가 그대로다
    with pymupdf.open() as out:
        pg = out.new_page(width=pix.width, height=pix.height)
        pg.insert_image(pg.rect, pixmap=pix)
        _stamp(pg, watermark)
        return pg.get_pixmap(dpi=72).tobytes("png"), total


def watermark_copy(data: bytes, file_name: str, text: str) -> tuple[bytes, str, str]:
    """제출용 사본(7.11절 `attach_export`): 모든 쪽에 워터마크를 넣는다. (바이트, 파일명, content_type).
    PDF는 PDF로(원본은 바뀌지 않는다), 이미지는 그린 그림 위에 덮은 PNG로 낸다."""
    ext = ext_of(file_name)
    if ext == "pdf":
        with _open(data, ext) as d:
            for pg in d:
                _stamp(pg, text)
            return d.tobytes(deflate=True), file_name, "application/pdf"
    if ext in _IMAGE_EXT:
        with _open(data, ext) as d:
            pix = d[0].get_pixmap(dpi=72)
        with pymupdf.open() as out:
            pg = out.new_page(width=pix.width, height=pix.height)
            pg.insert_image(pg.rect, pixmap=pix)
            _stamp(pg, text)
            stem = file_name.rsplit(".", 1)[0]
            return pg.get_pixmap(dpi=72).tobytes("png"), f"{stem}.png", "image/png"
    raise ValueError("워터마크를 넣을 수 없는 형식입니다.")


def make_placeholder_pdf(title: str, lines: list[str] | None = None, pages: int = 1) -> bytes:
    """seed·테스트용 자리표시 PDF. 쪽마다 제목과 줄을 적는다."""
    with pymupdf.open() as d:
        for i in range(pages):
            pg = d.new_page()
            pg.insert_text((60, 90), title, fontname=_FONT, fontsize=18)
            pg.insert_text((60, 120), f"{i + 1} / {pages}", fontname=_FONT, fontsize=11)
            for j, ln in enumerate(lines or []):
                pg.insert_text((60, 160 + j * 20), ln, fontname=_FONT, fontsize=11)
        return d.tobytes()
