"""시험·재현용 꾸민 문서와 메일을 코드로 만든다. 표준 라이브러리만 쓴다(호스트에서도 돈다).
회사 이름은 가공(가람파워 garampower, 한빛중공업 hanbit-heavy.example)이다. 실제 회사의 자료가 아니다.
같은 입력이면 같은 바이트가 나온다(압축 시각·시스템 표시를 고정). 그래야 등록부(registry.toml)의 해시가 늘 맞는다.
"""

from __future__ import annotations

import hashlib
import struct
import zipfile
import zlib
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

FIXED_TIME = (2026, 1, 1, 0, 0, 0)
FIXED_DATE = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- 결정적인 글(도면 설명 흉내)

_MATERIALS = ("SA-106 Gr.B", "SA-335 P22", "SA-516 Gr.70", "SA-213 T91", "SA-182 F22", "SA-105")
_PARTS = ("과열기 헤더", "증발기 모듈", "이코노마이저 관군", "덕트 버너 지지대", "배열회수 보일러 하부 프레임",
          "급수 배관 분기부", "드럼 내부 분리기", "연도 가스 댐퍼", "블로다운 탱크 노즐", "촉매 반응기 전열면")


def _pick(seed: str, n: int, i: int) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}/{i}".encode()).digest()[:4], "big") % n


def drawing_lines(no: str, rev: str = "C", marker: bool = True) -> list[str]:
    """도면 설명서 한 부의 글. no 마다 다른 숫자·부품이 나와 서로 다른 문서가 된다."""
    out = []
    if marker:
        out += ["[대외비]", "등급: 대외비"]
    out += [f"가람파워 배열회수보일러 도면 {no} Rev.{rev}", f"문서번호 {no}", ""]
    for i in range(40):
        part = _PARTS[_pick(no, len(_PARTS), i)]
        mat = _MATERIALS[_pick(no, len(_MATERIALS), i + 100)]
        p = 4 + _pick(no, 180, i + 200) / 10
        t = 250 + _pick(no, 380, i + 300)
        d = 60 + _pick(no, 900, i + 400)
        out.append(f"{i + 1:02d}. {part} 설계압력 {p:.1f} MPa 설계온도 {t} C 재질 {mat} 외경 {d} mm 용접 방법 {no}-W{i + 1:02d} 검사 등급 {_pick(no, 3, i + 500) + 1}")
    return out


def controlled_lines(no: str = "GP-TURB-0101") -> list[str]:
    return ["[통제기술]", f"가람파워 터빈 블레이드 가공 조건표 {no}"] + [
        f"{i + 1:02d}. 단계 {_pick(no, 12, i) + 1} 블레이드 {_pick(no, 90, i + 7) + 20}번 가공 속도 {_pick(no, 4000, i + 9) + 800} rpm "
        f"이송 {_pick(no, 90, i + 11) / 100 + 0.05:.2f} mm 냉각액 {_pick(no, 7, i + 13) + 3} bar 열처리 {_pick(no, 400, i + 17) + 600} C"
        for i in range(36)]


# ---------------------------------------------------------------- 결정적인 압축 파일

def _zi(name: str) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(name, FIXED_TIME)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.create_system = 3
    zi.external_attr = 0o600 << 16
    return zi


def make_zip(files: list[tuple[str, bytes]]) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files:
            zf.writestr(_zi(name), data)
    return buf.getvalue()


# ---------------------------------------------------------------- ZipCrypto(전통 암호) 압축: 진짜로 암호가 걸린 zip

_CRC = []
for _n in range(256):
    _c = _n
    for _ in range(8):
        _c = (_c >> 1) ^ 0xEDB88320 if _c & 1 else _c >> 1
    _CRC.append(_c)


class _Keys:
    def __init__(self, password: bytes):
        self.k = [0x12345678, 0x23456789, 0x34567890]
        for b in password:
            self.update(b)

    def update(self, b: int) -> None:
        k0, k1, k2 = self.k
        k0 = (k0 >> 8) ^ _CRC[(k0 ^ b) & 0xFF]
        k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        k2 = (k2 >> 8) ^ _CRC[(k2 ^ (k1 >> 24)) & 0xFF]
        self.k = [k0, k1, k2]

    def stream(self) -> int:
        t = (self.k[2] | 2) & 0xFFFF
        return ((t * (t ^ 1)) >> 8) & 0xFF

    def encrypt(self, data: bytes) -> bytes:
        out = bytearray()
        for p in data:
            out.append(p ^ self.stream())
            self.update(p)
        return bytes(out)


def make_encrypted_zip(files: list[tuple[str, bytes]], password: str) -> bytes:
    """ZipCrypto 로 암호를 건 zip. 파이썬 zipfile 이 pwd 로 풀 수 있다(시험에서 확인)."""
    local, central, offset = bytearray(), bytearray(), 0
    for name, data in files:
        raw = zlib.compressobj(6, zlib.DEFLATED, -15)
        comp = raw.compress(data) + raw.flush()
        crc = zlib.crc32(data) & 0xFFFFFFFF
        keys = _Keys(password.encode())
        head = hashlib.sha256(b"salt" + name.encode()).digest()[:11] + bytes([crc >> 24])
        enc = keys.encrypt(head + comp)
        nm = name.encode("utf-8")
        flags = 0x1 | 0x800
        dos_time, dos_date = 0, (46 << 9) | (1 << 5) | 1  # 2026-01-01 00:00
        lh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags, 8, dos_time, dos_date, crc, len(enc), len(data), len(nm), 0) + nm
        local += lh + enc
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 0x031E, 20, flags, 8, dos_time, dos_date, crc, len(enc), len(data),
                               len(nm), 0, 0, 0, 0, 0o600 << 16, offset) + nm
        offset += len(lh) + len(enc)
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(files), len(files), len(central), len(local), 0)
    return bytes(local) + bytes(central) + end


# ---------------------------------------------------------------- 문서 형식

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _ct(parts: list[tuple[str, str]]) -> bytes:
    over = "".join(f'<Override PartName="/{p}" ContentType="{t}"/>' for p, t in parts)
    return (_HEAD + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            + over + "</Types>").encode()


def make_docx(lines: list[str], header: str | None = None, footer: str | None = None) -> bytes:
    def para(t: str) -> str:
        return f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>"
    files = [("[Content_Types].xml", _ct([("word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml")])),
             ("_rels/.rels", (_HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
                              'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>').encode()),
             ("word/document.xml", (_HEAD + f'<w:document xmlns:w="{_W}"><w:body>' + "".join(para(t) for t in lines) + "</w:body></w:document>").encode())]
    if header is not None:
        files.append(("word/header1.xml", (_HEAD + f'<w:hdr xmlns:w="{_W}">{para(header)}</w:hdr>').encode()))
    if footer is not None:
        files.append(("word/footer1.xml", (_HEAD + f'<w:ftr xmlns:w="{_W}">{para(footer)}</w:ftr>').encode()))
    return make_zip(files)


def make_xlsx(rows: list[list[str]], header: str | None = None, numbers: list[int] | None = None) -> bytes:
    strings, cells = [], []
    for r, row in enumerate(rows, 1):
        cs = []
        for c, v in enumerate(row):
            strings.append(v)
            cs.append(f'<c r="{chr(65 + c)}{r}" t="s"><v>{len(strings) - 1}</v></c>')
        cells.append(f'<row r="{r}">' + "".join(cs) + "</row>")
    for i, n in enumerate(numbers or []):
        cells.append(f'<row r="{len(rows) + i + 1}"><c r="A{len(rows) + i + 1}"><v>{n}</v></c></row>')
    hf = f"<headerFooter><oddHeader>{escape(header)}</oddHeader></headerFooter>" if header else ""
    sst = (_HEAD + f'<sst xmlns="{_X}" count="{len(strings)}" uniqueCount="{len(strings)}">'
           + "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in strings) + "</sst>")
    sheet = _HEAD + f'<worksheet xmlns="{_X}"><sheetData>' + "".join(cells) + "</sheetData>" + hf + "</worksheet>"
    wb = _HEAD + f'<workbook xmlns="{_X}"><sheets><sheet name="Sheet1" sheetId="1"/></sheets></workbook>'
    return make_zip([("[Content_Types].xml", _ct([("xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")])),
                     ("xl/workbook.xml", wb.encode()), ("xl/sharedStrings.xml", sst.encode()), ("xl/worksheets/sheet1.xml", sheet.encode())])


def make_pptx(slides: list[list[str]]) -> bytes:
    files = [("[Content_Types].xml", _ct([("ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml")])),
             ("ppt/presentation.xml", (_HEAD + f'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>').encode())]
    for i, lines in enumerate(slides, 1):
        body = "".join(f"<a:p><a:r><a:t>{escape(t)}</a:t></a:r></a:p>" for t in lines)
        files.append((f"ppt/slides/slide{i}.xml", (_HEAD + f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="{_A}"><p:txBody>{body}</p:txBody></p:sld>').encode()))
    return make_zip(files)


def make_hwpx(lines: list[str]) -> bytes:
    body = "".join(f"<hp:p><hp:run><hp:t>{escape(t)}</hp:t></hp:run></hp:p>" for t in lines)
    return make_zip([("mimetype", b"application/hwp+zip"), ("Contents/content.hpf", b"<opf/>"),
                     ("Contents/section0.xml", (_HEAD + f'<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">{body}</hs:sec>').encode()),
                     ("Preview/PrvText.txt", "\n".join(lines).encode())])


def make_pdf(lines: list[str], fake_encrypt: bool = False) -> bytes:
    """글자를 ToUnicode 표로 풀 수 있는 PDF(한글 포함). 화면에 그리기 위한 글꼴은 넣지 않았다(글 추출용 모의).
    fake_encrypt 는 암호 PDF 의 표시(/Encrypt)만 단 모의다."""
    chars = sorted({c for ln in lines for c in ln})
    if any(ord(c) > 0xFFFF for c in chars):
        raise ValueError("BMP 밖 글자는 지원하지 않음")
    cid = {c: i + 1 for i, c in enumerate(chars)}
    pages = [lines[i:i + 55] for i in range(0, max(len(lines), 1), 55)]
    objs: list[bytes] = [b""]  # 1부터

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs) - 1

    cat, pgs = add(b""), add(b"")
    font, cidfont, tounicode = add(b""), add(b""), add(b"")
    bf = []
    items = [(f"{cid[c]:04X}", f"{ord(c):04X}") for c in chars]
    for k in range(0, len(items), 100):
        chunk = items[k:k + 100]
        bf.append(f"{len(chunk)} beginbfchar\n" + "\n".join(f"<{a}> <{b}>" for a, b in chunk) + "\nendbfchar")
    cmap = ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Adobe-Identity-UCS def /CMapType 2 def "
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n" + "\n".join(bf) + "\nendcmap CMapName currentdict /CMap defineresource pop end end").encode()
    objs[tounicode] = b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"
    objs[cidfont] = (b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /GPMock /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 1000 >>")
    objs[font] = f"<< /Type /Font /Subtype /Type0 /BaseFont /GPMock /Encoding /Identity-H /DescendantFonts [{cidfont} 0 R] /ToUnicode {tounicode} 0 R >>".encode()
    kids = []
    for pg in pages:
        ops = ["BT", "/F1 10 Tf", "13 TL", "40 800 Td"]
        for ln in pg:
            ops.append(("<" + "".join(f"{cid[c]:04X}" for c in ln) + "> Tj T*") if ln else "T*")
        ops.append("ET")
        stream = "\n".join(ops).encode()
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(f"<< /Type /Page /Parent {pgs} 0 R /MediaBox [0 0 595 842] /Contents {content} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>".encode()))
    objs[pgs] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>".encode()
    objs[cat] = f"<< /Type /Catalog /Pages {pgs} 0 R >>".encode()
    enc = ""
    if fake_encrypt:
        e = add(b"<< /Filter /Standard /V 1 /R 2 /O <" + b"00" * 32 + b"> /U <" + b"11" * 32 + b"> /P -4 >>")
        enc = f" /Encrypt {e} 0 R"
    out = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for i in range(1, len(objs)):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + objs[i] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs)}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offs[1:]).encode()
    ident = hashlib.md5(b"".join(objs)).hexdigest()
    out += f"trailer\n<< /Size {len(objs)} /Root {cat} 0 R{enc} /ID [<{ident}> <{ident}>] >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_dwg(seed: str, size: int = 60000) -> bytes:
    """도면 파일 흉내: 'AC1032' 로 시작하는 알 수 없는 바이너리(글이 없어 해시로만 잡는다)."""
    out = bytearray(b"AC1032\x00\x00\x00\x00\x00\x00")
    h = hashlib.sha256(seed.encode()).digest()
    while len(out) < size:
        h = hashlib.sha256(h).digest()
        out += h
    return bytes(out[:size])


def make_jpg_like(seed: str) -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + hashlib.sha256(seed.encode()).digest() * 20


def make_png_like(seed: str) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + hashlib.sha256(seed.encode()).digest() * 20


# ---------------------------------------------------------------- 데모 문서 모음(registry.toml 이 이것들의 지문이다)

DRAWINGS = [f"GP-HRSG-{n:04d}" for n in range(401, 425)]  # 24장. 0412 가 사고 재현의 대표 도면


def drawing_pdf(no: str, marker: bool = False) -> bytes:
    """대외비 도면. 기본은 표시가 없다(표시를 지운 사본도 등록 지문으로 잡히는지 보려고)."""
    return make_pdf(drawing_lines(no, marker=marker))


def drawing_name(no: str) -> str:
    return f"{no}-RevC.pdf"


def demo_documents() -> list[dict]:
    """registry.toml 에 등록하는 데모 문서: id, grade, title, 파일 이름, 바이트."""
    docs = [{"id": no, "grade": "대외비", "title": f"배열회수보일러 도면 {no} RevC", "name": drawing_name(no), "data": drawing_pdf(no)} for no in DRAWINGS]
    docs.append({"id": "GP-HRSG-0501", "grade": "대외비", "title": "HRSG 시운전 절차서(docx)", "name": "GP-HRSG-0501-시운전절차서.docx",
                 "data": make_docx(drawing_lines("GP-HRSG-0501", "A", marker=False))})
    docs.append({"id": "GP-HRSG-0601", "grade": "대외비", "title": "HRSG 배치도(DWG)", "name": "GP-HRSG-0601.dwg", "data": make_dwg("GP-HRSG-0601")})
    docs.append({"id": "GP-TURB-0101", "grade": "통제기술", "title": "터빈 블레이드 가공 조건표", "name": "GP-TURB-0101-가공조건.xlsx",
                 "data": make_xlsx([[ln] for ln in controlled_lines("GP-TURB-0101")])})
    return docs


# ---------------------------------------------------------------- 메일

def build_message(sender: str, rcpts: list[str], subject: str, text: str, attachments: list[tuple[str, bytes]] | None = None,
                  *, header_from: str | None = None, raw_names: dict[str, str] | None = None) -> bytes:
    """메일 한 통의 바이트. 첨부 이름의 한글은 RFC 2231 로 쓴다. raw_names={첨부이름: 머리글에 그대로 넣을 filename 값}이면 그 값을 쓴다
    (RFC 2047 로 인코딩한 이름이나 제어문자가 든 이름 시험용)."""
    msg = EmailMessage(policy=SMTP)
    msg["From"], msg["To"], msg["Subject"] = header_from or sender, ", ".join(rcpts), subject
    msg["Date"], msg["Message-ID"] = format_datetime(FIXED_DATE), make_msgid(domain="garampower.example")
    msg.set_content(text)
    for name, data in attachments or []:
        kind = "application/pdf" if name.lower().endswith(".pdf") else "application/octet-stream"
        maintype, subtype = kind.split("/")
        if raw_names and name in raw_names:
            msg.add_attachment(data, maintype=maintype, subtype=subtype)
            part = msg.get_payload()[-1]
            del part["Content-Disposition"]
            part["Content-Disposition"] = f'attachment; filename="{raw_names[name]}"'
        else:
            msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg.as_bytes()
