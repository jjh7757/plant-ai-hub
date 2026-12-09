"""03-11 식별표라벨 — 라벨 내용과 PDF 그리기 (MES 03 5.23절).

라벨 크기는 환경설정 `mt.label_size`(기본 `100x50` mm)다. PDF는 PyMuPDF로 그린다(글꼴은 내장 한글 글꼴 `korea`).

## QR 대신 Code 128 바코드 (정함)

설계서는 QR을 적었지만(5.23절) QR 생성 라이브러리를 의존성에 더하지 않기로 했다. 라벨에는 **Code 128(부분집합 B) 바코드**를 그린다. 바코드가 담는 글은
QR과 같은(식별표 번호·피스 번호·생산 LotNo) 그대로이고, 스캐너는 글만 POP로 보내므로(`GET /api/v1/pop/mt/scan?code=`, `mt_scan_resolve`) 읽는 쪽 동작은
같다. 나중에 QR 라이브러리를 더하면 `draw_barcode` 한 곳만 바꾼다.

라벨 종류(`kind`): `식별표`(`tag`), `피스`(`piece`), `생산Lot`(`lot`). 출력 횟수는 식별표·피스만 센다(생산 Lot 테이블에 출력 횟수 칸이 없다).
재출력(`print_count`가 0보다 크면)에는 "재출력 n"이 찍힌다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.models import MdItem
from ..sy import services as _sy
from ..wo.models import WoPlan
from .models import MtIdtag, MtIssue, MtPiece, MtProdLot

FONT = "korea"
MAX_NOS = 50  # 한 번에 낼 라벨 수
KINDS = {"식별표": "tag", "피스": "piece", "생산Lot": "lot", "tag": "tag", "piece": "piece", "lot": "lot"}

# ---------------------------------------------------------------- Code 128-B

_C128 = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213", "221312", "231212", "112232", "122132",
    "122231", "113222", "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212",
    "322112", "322211", "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313", "231113", "231311",
    "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111", "111242", "121142", "121241", "114212",
    "124112", "124211", "411212", "421112", "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113",
    "411311", "113141", "114131", "311141", "411131", "211412", "211214", "211232", "2331112",
]
START_B, STOP = 104, 106


def code128_values(text: str) -> list[int]:
    """Code 128-B 값 목록(시작 + 글자 + 검사값 + 끝). 인쇄 가능한 ASCII(32~126)만 된다."""
    vals = [START_B]
    for ch in text:
        o = ord(ch)
        if not 32 <= o <= 126:
            raise ValueError(f"바코드로 만들 수 없는 글자입니다: {ch!r}")
        vals.append(o - 32)
    check = (START_B + sum(i * v for i, v in enumerate(vals[1:], start=1))) % 103
    return [*vals, check, STOP]


def code128_modules(text: str) -> str:
    """막대(`1`)·여백(`0`) 모듈열. 앞뒤 조용한 구간은 넣지 않는다."""
    bits, bar = [], True
    for v in code128_values(text):
        for w in _C128[v]:
            bits.append(("1" if bar else "0") * int(w))
            bar = not bar
        bar = True
    return "".join(bits)


def draw_barcode(page: pymupdf.Page, text: str, rect: pymupdf.Rect) -> None:
    mods = code128_modules(text)
    w = rect.width / (len(mods) + 20)  # 양쪽 조용한 구간 10모듈
    x = rect.x0 + 10 * w
    i = 0
    while i < len(mods):
        if mods[i] == "1":
            j = i
            while j < len(mods) and mods[j] == "1":
                j += 1
            page.draw_rect(pymupdf.Rect(x + i * w, rect.y0, x + j * w, rect.y1), color=None, fill=(0, 0, 0))
            i = j
        else:
            i += 1


# ---------------------------------------------------------------- 라벨 내용


def _grade_mark(s: Session, grade: str | None) -> str:
    return _sy.code_name(grade, session=s) or "" if grade else ""


def label_info(s: Session, kind: str, no: str) -> dict | None:
    """라벨에 찍을 값. 없는 번호면 None. 키: `kind`(`tag`·`piece`·`lot`), `no`, `barcode`, `title`, `lines`(왼쪽 위에서 아래로 [(이름, 값)]), `big`(큰 글자 [(이름, 값)]),
    `print_count`, `seq`, `plant_seq`, `sec_grade`."""
    k = KINDS.get(kind)
    if k == "tag":
        t = s.scalars(select(MtIdtag).where(MtIdtag.tag_no == no)).first()
        if t is None:
            return None
        item, iss = s.get(MdItem, t.item_seq), s.get(MtIssue, t.issue_seq)
        consumable = False
        try:
            from .tag_services import is_consumable

            consumable = is_consumable(s, t.item_seq)
        except Exception:  # noqa: BLE001
            pass
        heat_label = "제조 Lot" if consumable else "용해번호"
        return {"kind": "tag", "no": t.tag_no, "barcode": t.tag_no, "title": "자재식별표", "seq": t.tag_seq, "plant_seq": t.plant_seq,
                "sec_grade": t.sec_grade, "print_count": t.print_count,
                "big": [("식별표", t.tag_no), (heat_label, t.heat_no)],
                "lines": [("품번", item.item_no if item else ""), ("품명", item.item_name if item else ""), ("규격", item.spec if item else ""),
                          ("LotNo", t.lot_no), ("성적서", t.mill_cert_no or ""),
                          ("프로젝트·호기", f"{t.pjt_no or ''} {t.unit_no or ''}".strip()),
                          ("수량", f"{t.qty.normalize():f} {t.unit_cd}"), ("발행일", t.issued_at.date().isoformat()),
                          ("등급", _grade_mark(s, t.sec_grade))]}
    if k == "piece":
        p = s.scalars(select(MtPiece).where(MtPiece.piece_no == no)).first()
        if p is None:
            return None
        item, tag = s.get(MdItem, p.item_seq), s.get(MtIdtag, p.tag_seq)
        size = f"{p.length_mm}mm" if p.length_mm else f"{p.qty.normalize():f} {p.unit_cd}"
        if p.dims_text:
            size += f" {p.dims_text}"
        return {"kind": "piece", "no": p.piece_no, "barcode": p.piece_no, "title": "피스", "seq": p.piece_seq, "plant_seq": p.plant_seq,
                "sec_grade": tag.sec_grade if tag else None, "print_count": p.print_count,
                "big": [("피스", p.piece_no), ("용해번호", p.heat_no)],
                "lines": [("품명", f"{item.item_name} {item.spec}".strip() if item else ""), ("길이·치수", size),
                          ("원 식별표", tag.tag_no if tag else ""), ("잔재", "잔재" if p.is_remnant else ""),
                          ("절단일", p.transfer_at.date().isoformat() if p.transfer_at else "")]}
    if k == "lot":
        lot = s.scalars(select(MtProdLot).where(MtProdLot.lot_no == no)).first()
        if lot is None:
            return None
        item, plan = s.get(MdItem, lot.item_seq), s.get(WoPlan, lot.plan_seq)
        return {"kind": "lot", "no": lot.lot_no, "barcode": lot.lot_no, "title": "생산 Lot", "seq": lot.prod_lot_seq, "plant_seq": lot.plant_seq,
                "sec_grade": None, "print_count": 0, "big": [("생산 LotNo", lot.lot_no)],
                "lines": [("품번", item.item_no if item else ""), ("품명", item.item_name if item else ""),
                          ("호기품명", plan.unit_name if plan else ""), ("생산계획번호", plan.erp_plan_no if plan else ""),
                          ("완성일", lot.done_at.date().isoformat() if lot.done_at else "")]}
    return None


def bump_print(s: Session, info: dict) -> int:
    """출력 횟수를 올린다(식별표·피스만). 올린 뒤의 횟수."""
    if info["kind"] == "tag":
        t = s.get(MtIdtag, info["seq"])
        t.print_count += 1
        t.last_printed_at = clock.now()
        return t.print_count
    if info["kind"] == "piece":
        p = s.get(MtPiece, info["seq"])
        p.print_count += 1
        return p.print_count
    return 0


def label_size_mm(s: Session | None = None) -> tuple[float, float]:
    v = _sy.env("mt.label_size", "100x50", session=s) or "100x50"
    try:
        w, h = v.lower().replace("×", "x").split("x")
        return float(w), float(h)
    except ValueError:
        return 100.0, 50.0


def _fit(text: str, max_w: float, size: float) -> str:
    font = pymupdf.Font(FONT)
    t = text or ""
    while t and font.text_length(t, fontsize=size) > max_w:
        t = t[:-1]
    return t


def render_labels(infos: list[dict], size_mm: tuple[float, float] = (100.0, 50.0), *, reprint: dict[str, int] | None = None) -> bytes:
    """라벨 한 장 = 한 쪽. `reprint[번호]`가 0보다 크면 "재출력 n"을 찍는다."""
    mm = 72 / 25.4
    w, h = size_mm[0] * mm, size_mm[1] * mm
    with pymupdf.open() as doc:
        for info in infos:
            pg = doc.new_page(width=w, height=h)
            m = 4 * mm
            pg.draw_rect(pymupdf.Rect(1.5, 1.5, w - 1.5, h - 1.5), color=(0, 0, 0), width=0.6)
            pg.insert_text((m, m + 6), f"{info['title']}", fontname=FONT, fontsize=7.5, color=(0.25, 0.25, 0.25))
            n = (reprint or {}).get(info["no"], 0)
            if n:
                pg.insert_text((w - m - 48, m + 6), f"재출력 {n}", fontname=FONT, fontsize=7.5, color=(0.7, 0, 0))
            if info.get("sec_grade_name"):
                pg.insert_text((w - m - 100, m + 6), info["sec_grade_name"], fontname=FONT, fontsize=7.5)
            y = m + 6 + 11
            for name, val in info["big"]:
                pg.insert_text((m, y), _fit(f"{name} {val}", w - 2 * m, 12.5), fontname=FONT, fontsize=12.5)
                y += 14
            line_h = 8.8
            for name, val in info["lines"]:
                if val in ("", None):
                    continue
                if y + line_h > h - 38:
                    break
                pg.insert_text((m, y), _fit(f"{name}: {val}", w - 2 * m, 7.2), fontname=FONT, fontsize=7.2)
                y += line_h
            bar = pymupdf.Rect(m, h - m - 26, w - m, h - m - 6)
            draw_barcode(pg, info["barcode"], bar)
            pg.insert_text((m, h - m + 1), info["barcode"], fontname=FONT, fontsize=6.5, color=(0.2, 0.2, 0.2))
        return doc.tobytes(deflate=True)


def render_one(s: Session, kind: str, nos: list[str], *, count_print: bool = True) -> tuple[bytes, list[dict]]:
    """번호 목록의 라벨 PDF. `count_print`면 출력 횟수를 올리고 재출력 표시를 단다. 없는 번호가 있으면 `LookupError`."""
    infos, reprint = [], {}
    for no in nos:
        info = label_info(s, kind, no)
        if info is None:
            raise LookupError(no)
        info["sec_grade_name"] = _grade_mark(s, info.get("sec_grade"))
        if info["print_count"] > 0:
            reprint[no] = info["print_count"]
        infos.append(info)
    pdf = render_labels(infos, label_size_mm(s), reprint=reprint)
    if count_print:
        for info in infos:
            info["print_count"] = bump_print(s, info)
    return pdf, infos


def now_text(d: datetime | None = None) -> str:
    return (d or clock.now()).strftime("%Y-%m-%d %H:%M")


def row_of(info: dict, s: Session | Any = None) -> dict:
    """03-11 미리보기 한 줄."""
    lines = dict(info["lines"])
    big = dict(info["big"])
    return {"kind_key": info["kind"], "label_kind": info["title"], "label_no": info["no"], "item_no": lines.get("품번"), "item_name": lines.get("품명"),
            "heat_no": big.get("용해번호") or big.get("제조 Lot"), "lot_no": lines.get("LotNo") or lines.get("생산계획번호"),
            "qty_text": lines.get("수량") or lines.get("길이·치수"), "print_count": info["print_count"]}
