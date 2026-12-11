"""결정적 글자 PDF(`plant_common.textpdf`). 같은 입력이면 바이트가 같고, 글꼴을 넣지 않으며, PDF 구조(xref 위치)가 맞는다."""

import re

import pytest

from plant_common import textpdf

ITEMS = [("고압 헤더 가공품(HP 헤더 A)", "SA-335 P91 가공", 2), ("고압 헤더 가공품(HP 헤더 B)", "SA-335 P91 가공", 1)]
QUOTES = [("갑업체(주)", [51_000_000, 66_300_000], "2026-12-28"), ("을업체(주)", [53_500_000, 69_000_000], "2027-01-08")]


def _sheet():
    return textpdf.quote_sheet_pdf("PUApproReq202611160002", ITEMS, QUOTES, writer="구매팀 이하늘")


def test_same_input_same_bytes():
    assert _sheet() == _sheet()
    assert _sheet() != textpdf.quote_sheet_pdf("PUApproReq202611160003", ITEMS, QUOTES, writer="구매팀 이하늘")


def test_structure_and_no_embedded_font():
    b = _sheet()
    assert b.startswith(b"%PDF-1.4\n") and b.endswith(b"%%EOF\n")
    assert b"/FontFile" not in b and b"/CreationDate" not in b and b"/ID" not in b
    assert b"/BaseFont /HYGoThic-Medium" in b and b"/Encoding /UniKS-UCS2-H" in b and b"/ToUnicode" in b
    # startxref가 xref 표를 가리키고, 표의 위치마다 "n 0 obj"가 있다
    xref = int(re.search(rb"startxref\n(\d+)\n", b).group(1))
    assert b[xref:xref + 5] == b"xref\n"
    count = int(re.match(rb"xref\n0 (\d+)\n", b[xref:]).group(1))
    offs = [int(m) for m in re.findall(rb"(\d{10}) 00000 n ", b[xref:])]
    assert len(offs) == count - 1
    for i, o in enumerate(offs, start=1):
        assert b[o:o + len(f"{i} 0 obj")] == f"{i} 0 obj".encode()
    # 한글은 UTF-16BE 코드로 들어간다(견 = U+ACAC)
    assert b"ACAC" in b
    # 합계 금액이 글자로 있다
    assert "168,300,000".encode("utf-16-be").hex().upper().encode() in b


def test_text_pdf_pages_and_bad_char():
    b = textpdf.text_pdf([f"{i}번째 줄" for i in range(120)], title="여러 쪽")
    assert b.count(b"/Type /Page ") == 3
    with pytest.raises(ValueError):
        textpdf.text_pdf(["\U0001F600"])
