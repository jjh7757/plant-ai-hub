from __future__ import annotations

import time
import zipfile
from io import BytesIO

import fixtures
import pytest
from conftest import make_rrn

from dlpgate.scan import clean_name, scan_message, sniff


def scan(cfg, raw):
    return scan_message(raw, cfg.policy, cfg.registry)


def mail(attachments, text="안녕하세요. 자료 보냅니다.", subject="자료 송부", **kw):
    return fixtures.build_message("kim.ys@garampower.example", ["a@hanbit-heavy.example"], subject, text, attachments, **kw)


# ---- 문서 형식에서 글을 꺼낸다 ----

def test_docx_header_footer_and_body(cfg):
    f = scan(cfg, mail([("a.docx", fixtures.make_docx(["본문입니다"], header="[대외비]", footer="쪽 1"))]))
    assert f.markers == ["대외비"] and f.files[0]["type"] == "docx"
    f = scan(cfg, mail([("a.docx", fixtures.make_docx(["대외비가 아닌 일반 공지입니다"]))]))
    assert f.markers == []


def test_xlsx_shared_strings_header_and_numeric_rrn(cfg):
    f = scan(cfg, mail([("a.xlsx", fixtures.make_xlsx([["이름", "등급: 통제기술"]]))]))
    assert f.markers == ["통제기술"]
    f = scan(cfg, mail([("b.xlsx", fixtures.make_xlsx([["x"]], header='&C&"맑은 고딕"대외비'))]))
    assert f.markers == ["대외비"]
    nums = [int(make_rrn("85%02d01" % m, 1, "%05d" % (2000 + m)).replace("-", "")) for m in range(1, 6)]
    f = scan(cfg, mail([("c.xlsx", fixtures.make_xlsx([["명단"]], numbers=nums))]))
    assert f.rrn == 5


def test_pptx_hwpx_pdf_txt_and_zip_inside(cfg):
    f = scan(cfg, mail([("a.pptx", fixtures.make_pptx([["제목"], ["[대외비]"]]))]))
    assert f.markers == ["대외비"]
    f = scan(cfg, mail([("a.hwpx", fixtures.make_hwpx(["본문", "등급: 통제기술"]))]))
    assert f.markers == ["통제기술"] and f.files[0]["type"] == "hwpx"
    f = scan(cfg, mail([("a.pdf", fixtures.make_pdf(["본문", "CONFIDENTIAL"]))]))
    assert f.markers == ["대외비"] and f.files[0]["type"] == "pdf"
    f = scan(cfg, mail([("a.txt", "메모\n[대외비]\n".encode("cp949"))]))
    assert f.markers == ["대외비"]
    inner = fixtures.make_zip([("sub/b.docx", fixtures.make_docx(["[통제기술]"]))])
    f = scan(cfg, mail([("a.zip", fixtures.make_zip([("x.zip", inner)]))]))
    assert f.markers == ["통제기술"] and f.unscannable == []


def test_marker_in_subject_and_body(cfg):
    assert scan(cfg, mail([], subject="[대외비] 일정")).markers == ["대외비"]
    assert scan(cfg, mail([], text="안녕하세요\n대외비\n감사합니다")).markers == ["대외비"]
    assert scan(cfg, mail([], text="대외비가 아닙니다")).markers == []


def test_rrn_count_in_body(cfg):
    nums = [make_rrn("90%02d15" % m, 2, "%05d" % (3000 + m)) for m in range(1, 5)]
    assert scan(cfg, mail([], text="\n".join(nums))).rrn == 4
    nums.append(make_rrn("9105" + "15", 1, "11111"))
    assert scan(cfg, mail([], text="\n".join(nums))).rrn == 5


# ---- 등록한 문서 ----

def test_registered_document_found_by_hash_even_when_renamed(cfg):
    pdf = fixtures.drawing_pdf("GP-HRSG-0412")
    f = scan(cfg, mail([("점심메뉴.pdf", pdf)]))
    assert [d["id"] for d in f.docs] == ["GP-HRSG-0412"] and f.markers == []


def test_registered_dwg_by_hash_only(cfg):
    f = scan(cfg, mail([("그림.dwg", fixtures.make_dwg("GP-HRSG-0601"))]))
    assert [d["id"] for d in f.docs] == ["GP-HRSG-0601"] and f.files[0]["type"] == "dwg"


def test_partial_paste_of_registered_text(cfg):
    lines = fixtures.drawing_lines("GP-HRSG-0412", marker=False)
    part = "\n".join(lines[8:22])  # 문서의 일부(약 1/3)만 본문에 붙임
    f = scan(cfg, mail([], text=part))
    assert [d["id"] for d in f.docs] == ["GP-HRSG-0412"]
    tiny = "\n".join(lines[8:10])
    assert scan(cfg, mail([], text=tiny)).docs == []
    other = "\n".join(fixtures.drawing_lines("GP-HRSG-0999", marker=False))
    assert scan(cfg, mail([], text=other)).docs == []  # 비슷한 형식의 다른 문서는 잡지 않는다


def test_resaved_docx_copy_matches_by_text(cfg):
    again = fixtures.make_docx(fixtures.drawing_lines("GP-HRSG-0501", "A", marker=False), header="다시 저장")
    f = scan(cfg, mail([("보고.docx", again)]))
    assert [d["id"] for d in f.docs] == ["GP-HRSG-0501"]


# ---- 위장·검사불가 ----

def test_disguised_extension(cfg):
    f = scan(cfg, mail([("사진.jpg", fixtures.drawing_pdf("GP-HRSG-0412"))]))
    assert f.mislabeled and [d["id"] for d in f.docs] == ["GP-HRSG-0412"]
    f = scan(cfg, mail([("사진.jpg", fixtures.make_dwg("x"))]))
    assert f.mislabeled
    assert scan(cfg, mail([("진짜.jpg", fixtures.make_jpg_like("x"))])).mislabeled == []
    assert scan(cfg, mail([("a.docx", fixtures.make_docx(["x"]))])).mislabeled == []
    assert scan(cfg, mail([("a.zip", fixtures.make_docx(["x"]))])).mislabeled == []  # docx 는 zip 이다


def test_encrypted_zip_is_unscannable(cfg):
    enc = fixtures.make_encrypted_zip([("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], "pw1234")
    with zipfile.ZipFile(BytesIO(enc)) as z:  # 진짜 암호가 걸렸는지: 암호 없이는 못 읽고 있으면 읽힌다
        with pytest.raises(RuntimeError):
            z.read("a.pdf")
        assert z.read("a.pdf", pwd=b"pw1234") == fixtures.drawing_pdf("GP-HRSG-0412")
    f = scan(cfg, mail([("자료.zip", enc)]))
    assert f.unscannable and f.docs == []


def test_encrypted_pdf_ole2_and_opaque_archives(cfg):
    assert scan(cfg, mail([("a.pdf", fixtures.make_pdf(["x"], fake_encrypt=True))])).unscannable
    assert scan(cfg, mail([("a.hwp", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600)])).unscannable
    assert scan(cfg, mail([("a.7z", b"7z\xbc\xaf\x27\x1c" + b"\0" * 100)])).unscannable
    assert scan(cfg, mail([("a.pdf", b"%PDF-1.4\nnot really a pdf")])).unscannable  # 읽지 못하는 PDF 는 통과시키지 않는다
    assert scan(cfg, mail([("a.zip", b"PK\x03\x04broken")])).unscannable


def test_nesting_depth_limit(cfg):
    leaf = fixtures.make_docx(["[대외비]"])
    z = leaf
    for _ in range(4):  # 첨부 zip(1단) 안에 3겹 더 = 모두 5단
        z = fixtures.make_zip([("n.zip", z)])
    f = scan(cfg, mail([("a.zip", z)]))
    assert f.unscannable == [] and f.markers == ["대외비"]
    z = fixtures.make_zip([("n.zip", z)])  # 6단
    assert scan(cfg, mail([("a.zip", z)])).unscannable


def test_zip_bomb_is_stopped_fast(cfg):
    bomb = fixtures.make_zip([(f"z{i}.txt", b"0" * 40_000_000) for i in range(5)])  # 푼 크기 2억(압축은 수백 KB)
    assert len(bomb) < 1_000_000
    t = time.monotonic()
    f = scan(cfg, mail([("a.zip", bomb)]))
    assert f.unscannable and time.monotonic() - t < 3  # 선언한 크기 합계에서 풀기 전에 걸린다


def test_zip_bomb_with_lying_header(cfg):
    big = fixtures.make_zip([("a.txt", b"0" * 30_000_000)])
    raw = bytearray(big)
    # 지역·중앙 머리글의 '풀린 크기'를 작게 속인다
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = raw.find(sig)
        off = 22 if sig == b"PK\x03\x04" else 24
        raw[i + off:i + off + 4] = (100).to_bytes(4, "little")
    f = scan(cfg, mail([("a.zip", bytes(raw))]))
    assert f.unscannable and f.error == ""  # 속여도 멈추지 않고 끝나고, 크기가 안 맞는 항목은 통과시키지 않는다


def test_many_entries_limit(cfg):
    z = fixtures.make_zip([(f"f{i}.txt", b"x") for i in range(1200)])
    assert scan(cfg, mail([("a.zip", z)])).unscannable


def test_xml_doctype_and_entities_refused(cfg):
    evil = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document xmlns:w="w"><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:document>')
    z = fixtures.make_zip([("word/document.xml", evil), ("[Content_Types].xml", b"<Types/>")])
    f = scan(cfg, mail([("a.docx", z)]))
    assert f.unscannable and f.rrn == 0
    laugh = b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "' + b"x" * 100 + b'"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]><w:document xmlns:w="w"><w:t>&b;</w:t></w:document>'
    z = fixtures.make_zip([("word/document.xml", laugh)])
    assert scan(cfg, mail([("a.docx", z)])).unscannable
    utf16 = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x "y">]><d/>'.encode("utf-16")
    assert scan(cfg, mail([("a.docx", fixtures.make_zip([("word/document.xml", utf16)]))])).unscannable


def test_text_volume_limit(cfg):
    lines = ["가나다라마바사 " * 100] * 5000  # 3백만 글자 넘음
    assert scan(cfg, mail([("a.txt", "\n".join(lines).encode())])).unscannable


def test_malformed_mail_never_raises(cfg):
    for raw in (b"", b"garbage\x00\xff" * 100, b"Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\n" * 50,
                b"Subject: =?utf-8?B?%%%%?=\r\n\r\nbody"):
        f = scan(cfg, raw)
        assert isinstance(f.files, list)


# ---- 파일 이름 ----

def test_filename_decoding_and_cleaning(cfg):
    # RFC 2231 (build_message 의 기본)
    assert scan(cfg, mail([("설계 도면 RevC.pdf", fixtures.make_pdf(["x"]))])).files[0]["name"] == "설계 도면 RevC.pdf"
    # RFC 2047
    enc = "=?UTF-8?B?7ISk6rOEX+uPhOuptC5wZGY=?="
    f = scan(cfg, mail([("a.pdf", fixtures.make_pdf(["x"]))], raw_names={"a.pdf": enc}))
    assert f.files[0]["name"] == "설계_도면.pdf"
    # 제어문자·글 방향 바꾸기·경로
    assert clean_name("a\r\nb\u202etxt.exe") == "abtxt.exe"
    assert clean_name("..\\..\\C:/x/y\x00.pdf") == "y.pdf"
    assert len(clean_name("가" * 500)) == 100
    assert clean_name("\x01\x02") == "(이름 없음)"


def test_sniff():
    assert sniff(b"%PDF-1.7") == "pdf" and sniff(b"hello") == "text" and sniff(b"\x00\x01\x02\xfe") == "bin"
    assert sniff(fixtures.make_dwg("a")) == "dwg"
