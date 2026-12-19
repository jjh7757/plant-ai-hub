"""01-15 품목정보조회 (01 5.15절, 7.2절, 9.6절)."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import (
    MdBom, MdDrawing, MdDrawingItem, MdDrawingRev, MdItem, MdStdDoc, MdStdDocRev, MdStdDocScope,
)

from .helpers import err_fields, only

P = "/api/v1/mes/md/01-15"
SEED_ITEM = "HRS-260202-001-02-HPSH"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["item"]["rows"]


def _row(c, item_no, **cond):
    rows = [r for r in _q(c, **cond) if r["item_no"] == item_no]
    assert rows, item_no
    return rows[0]


def _detail(c, item_seq, from_="item", **key):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"item_seq": item_seq, **key}, "from": from_})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"item": rows}})


def _item(db, no, *, grade="사내", name=None, abbr="TI", **kw) -> int:
    with db() as s:
        it = MdItem(item_no=no, item_name=name or f"시험품목 {no}", spec=kw.pop("spec", "규격X"), asset_name="반제품",
                    item_class_name="시험", base_unit_cd="EA", base_unit_name="EA", proc_type=code("1107", "사내제작", session=s),
                    is_lot=False, material="SS", drawing_no=kw.pop("drawing_no", None), item_status=code("1105", "사용", session=s),
                    sec_grade=code("1511", grade, session=s), data_origin=code("1512", "자사", session=s), item_abbr=abbr,
                    erp_deleted=False, **kw)
        s.add(it)
        s.flush()
        return it.item_seq


def test_def(admin):  # 01 5.15: 버튼·조회조건·시트 열·탭·Jump (항목명 글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [f["label"] for f in d["cond"]] == ["품목자산분류", "품명", "품번", "프로젝트번호", "조달구분", "품목상태", "등급"]
    assert [t["label"] for t in d["tabs"]] == ["BOM", "공정흐름", "도면·표준류"]
    assert [j["label"] for j in d["jumps"]] == ["공정정보조회", "도면등록"] and [a["label"] for a in d["actions"]] == ["보기"]
    sh = {s["id"]: s for s in d["sheets"]}
    assert [f["label"] for f in sh["item"]["columns"] if not f.get("hidden")] == [
        "품번", "품명", "규격", "품목자산분류", "품목소분류", "기준단위", "조달구분", "Lot관리", "재질", "도면번호", "품목상태", "프로젝트번호",
        "프로젝트품목구분", "호기순번", "등급", "출처", "품목 약호", "최종 수신일시"]
    assert [f["label"] for f in sh["bom"]["columns"] if not f.get("hidden")] == [
        "BOM차수", "순번", "자품명", "자품번", "규격", "단위", "소요량분자", "소요량분모", "적용시작일", "적용종료일"]
    assert [f["label"] for f in sh["routing"]["columns"] if not f.get("hidden")] == ["유형", "차수", "기본"]
    assert [f["label"] for f in sh["rstep"]["columns"]] == ["순서", "공정", "최종공정"]
    assert [f["label"] for f in sh["ipwc"]["columns"]] == ["순서", "공정", "워크센터", "기본", "공정품명", "공정품번", "표준작업시간(분)"]
    ro = {f["name"]: f.get("readonly", False) for f in sh["item"]["columns"]}
    assert [n for n, v in ro.items() if not v and n != "item_seq"] == ["item_abbr"]  # ERP 칸은 모두 회색(고치는 칸은 품목 약호뿐)
    assert "이음번호" in sh["item"]["label"] and "HPEV1" in sh["item"]["label"]  # 약호 안내


def test_query_seed_and_filters(admin):  # 시연 자료(10.2절): 2호기 품목 셋의 프로젝트번호·약호·도면번호
    r = _row(admin, SEED_ITEM)
    assert r["item_name"] == "[2호기] 고압 과열기 코일" and r["item_abbr"] == "HPSH" and r["erp_pjt_no"] == "HRS-260202-001"
    assert r["sec_grade_nm"] == "대외비" and r["data_origin_nm"] == "자사" and r["proc_type_nm"] == "사내제작" and r["unit_order"] is None
    assert r["drawing_no"] == "D-HRS260202-HPSH-001" and r["masked"] is False and r["erp_changed_at"]
    pj = {x["item_no"] for x in _q(admin, erp_pjt_no="HRS-260202-001")}
    assert {SEED_ITEM, "HRS-260202-001-02-HPEV", "HRS-260202-001-01-HPDR"} <= pj and "RM-TB-213T22-3840" not in pj
    assert [x["item_no"] for x in _q(admin, item_no="CM-ER90SB3")] == ["CM-ER90SB3-24"]
    assert [x["item_no"] for x in _q(admin, item_name="용접봉 ER70")] == ["CM-ER70S2-24"]
    assert {x["asset_name"] for x in _q(admin, asset_name="원자재")} == {"원자재"}
    assert {x["item_no"] for x in _q(admin, proc_type=code("1107", "구매"))} >= {"RM-TB-213T22-3840", "CM-ER90SB3-24"}
    assert all(x["sec_grade_nm"] == "사내" for x in _q(admin, sec_grade=code("1511", "사내")))
    assert {x["item_no"] for x in _q(admin, item_status=code("1105", "사용"))} >= {SEED_ITEM}


def test_detail_routing_and_ipwc(admin):  # 01 5.15 탭 [공정흐름]: 시연 자료 CWELD 01 = P50 용접 → P70 비파괴검사(최종), WC150·WC170
    it = _row(admin, SEED_ITEM)
    s = _detail(admin, it["item_seq"])
    assert [(r["routing_cd"], r["routing_rev"], r["is_default"]) for r in s["routing"]["rows"]] == [("CWELD", "01", True)]
    assert [(r["step_no"], r["proc_label"], r["is_last"]) for r in s["rstep"]["rows"]] == [
        (10, "P50 용접", False), (20, "P70 비파괴검사", True)]
    assert [(r["step_no"], r["proc_label"], r["wc_label"], r["is_default"]) for r in s["ipwc"]["rows"]] == [
        (10, "P50 용접", "WC150 용접 1작업장", True), (20, "P70 비파괴검사", "WC170 비파괴검사실", True)]
    assert s["ipwc"]["rows"][0]["proc_item_no"] == SEED_ITEM and s["bom"]["rows"] == [] and "doc" in s
    # 헤더 조립체는 HWELD 하나
    hd = _detail(admin, _row(admin, "HRS-260202-001-02-HPHD")["item_seq"])
    assert [r["routing_cd"] for r in hd["routing"]["rows"]] == ["HWELD"] and len(hd["rstep"]["rows"]) == 1
    # 위 시트의 유형을 고르면 그 유형의 순서·워크센터만 다시 준다(from=routing)
    rseq = s["routing"]["rows"][0]["routing_seq"]
    again = _detail(admin, it["item_seq"], from_="routing", routing_seq=rseq)
    assert set(again) == {"rstep", "ipwc"} and len(again["rstep"]["rows"]) == 2


def test_detail_unknown_item_404(admin):
    r = admin.post(f"{P}/query", json={"cond": {}, "key": {"item_seq": 999999}, "from": "item"})
    assert r.status_code == 404


def test_detail_bom_masks_child_and_skips_deleted(admin, make_user, login_as, db):  # 01 5.15 탭 [BOM], 7.2 등급 가림
    parent = _item(db, "TI-BOM-P", grade="사내")
    kid_open = _item(db, "TI-BOM-K1", grade="사내", name="공개 자품", spec="S1")
    kid_secret = _item(db, "TI-BOM-K2", grade="통제기술", name="비밀 자품", spec="S2")
    gone = _item(db, "TI-BOM-K3", grade="사내", name="지워진 자품")
    with db() as s:
        for serl, child, num, den, rev, deleted in ((1, kid_open, "2", "1", "01", False), (2, kid_secret, "1.5", "3", "01", False),
                                                    (3, gone, "1", "1", "01", True)):
            s.add(MdBom(parent_item_seq=parent, bom_rev=rev, serl=serl, child_item_seq=child, unit_cd="EA", qty_numer=Decimal(num),
                        qty_denom=Decimal(den), valid_from=date(2026, 1, 1), valid_to=date(9999, 12, 31), erp_deleted=deleted))
    rows = _detail(admin, parent)["bom"]["rows"]  # 설치 관리자는 통제기술까지 본다
    assert [(r["serl"], r["child_no"], r["child_name"], r["qty_numer"], r["qty_denom"]) for r in rows] == [
        (1, "TI-BOM-K1", "공개 자품", "2", "1"), (2, "TI-BOM-K2", "비밀 자품", "1.5", "3")]
    make_user("tv15b", ["VIEWER"])
    rows = _detail(login_as("tv15b"), parent)["bom"]["rows"]
    assert rows[0]["child_name"] == "공개 자품" and rows[1]["child_name"] == "***" and rows[1]["child_spec"] == "***"
    assert rows[1]["child_no"] == "TI-BOM-K2"  # 품번은 가리지 않는다


# ---------------------------------------------------------------- 7.2 등급 가림


def test_72_grade_mask_and_name_cond(make_user, login_as, db):  # 01 7.2·5.15: 등급 상한보다 높은 품목은 품명·규격·도면번호를 ***로
    _item(db, "TI-G-SEC", grade="통제기술", name="통제 코일", spec="규격-비밀", drawing_no="D-SECRET-1")
    _item(db, "TI-G-IN", grade="사내", name="사내 코일", spec="규격-사내", drawing_no="D-OPEN-1")
    make_user("tv15", ["VIEWER"])  # 상한 = 기본(대외비)
    c = login_as("tv15")
    sec, op = _row(c, "TI-G-SEC"), _row(c, "TI-G-IN")
    assert sec["masked"] is True and sec["item_name"] == "***" and sec["spec"] == "***" and sec["drawing_no"] == "***"
    assert sec["sec_grade_nm"] == "통제기술" and sec["asset_name"] == "반제품"  # 등급·분류는 보인다
    assert op["masked"] is False and op["item_name"] == "사내 코일" and op["drawing_no"] == "D-OPEN-1"
    # 도면번호가 없는 품목은 가릴 것도 없다
    _item(db, "TI-G-NODWG", grade="통제기술")
    assert _row(c, "TI-G-NODWG")["drawing_no"] is None
    # 품명 조건으로 가려진 값을 짐작하지 못한다(상한 안의 품목만 맞춘다)
    assert [r["item_no"] for r in _q(c, item_name="통제 코일")] == []
    assert [r["item_no"] for r in _q(c, item_name="사내 코일")] == ["TI-G-IN"]
    assert [r["item_no"] for r in _q(c, item_no="TI-G-SEC")] == ["TI-G-SEC"]  # 품번 조건은 된다
    # 통제기술 상한 그룹(QAMGR)과 설치 관리자에게는 보인다
    make_user("tq15", ["QAMGR"])
    assert _row(login_as("tq15"), "TI-G-SEC")["item_name"] == "통제 코일"


def test_72_excel_excludes_locked_items(make_user, login_as, db):  # 01 7.2·5.15: 엑셀에서도 뺀다
    _item(db, "TI-X-SEC", grade="통제기술", name="엑셀비밀")
    _item(db, "TI-X-IN", grade="사내", name="엑셀공개")
    make_user("tp15", ["PRODCTL"])  # 기본정보 폴더 R = 엑셀 권한 있음, 상한 대외비
    c = login_as("tp15")
    r = c.get(f"{P}/excel", params={"cond": '{"item_no": "TI-X-"}'})
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    vals = [[c_.value for c_ in row] for row in ws.iter_rows()]
    flat = {v for row in vals for v in row}
    assert "TI-X-IN" in flat and "엑셀공개" in flat
    assert "TI-X-SEC" not in flat and "엑셀비밀" not in flat and "***" not in flat
    make_user("tv15x", ["VIEWER"])  # 읽기만(r)이면 엑셀 권한이 없다
    assert login_as("tv15x").get(f"{P}/excel").status_code == 403


# ---------------------------------------------------------------- 5.15 품목 약호


def test_save_abbr(make_user, login_as, db):  # 01 5.15: 품목 약호(입력). 다른 칸은 요청 값을 믿지 않는다
    seq = _item(db, "TI-A-1", abbr="OLD1")
    make_user("tw15", ["SYSADMIN"])
    c = login_as("tw15")
    r = _row(c, "TI-A-1")
    resp = _save(c, [{**r, "_state": "U", "item_abbr": "NEW1", "item_name": "해킹", "sec_grade": code("1511", "공개")}])
    assert resp.status_code == 200, resp.text
    r2 = _row(c, "TI-A-1")
    assert r2["item_abbr"] == "NEW1" and r2["item_name"] == "시험품목 TI-A-1" and r2["sec_grade_nm"] == "사내"
    with db() as s:
        assert s.get(MdItem, seq).item_abbr == "NEW1"


def test_abbr_format(make_user, login_as, db):  # 01 5.15: 영문 대문자·숫자 2~10자
    _item(db, "TI-A-2", abbr="OK2")
    make_user("tw15b", ["SYSADMIN"])
    c = login_as("tw15b")
    r = _row(c, "TI-A-2")
    for bad in ("A", "abc", "ABCDEFGHIJK", "A B", "가나다", "AB-C", ""):
        resp = _save(c, [{**r, "_state": "U", "item_abbr": bad}])
        assert resp.status_code == 422 and ("item", 0, "item_abbr") in err_fields(resp), bad
    for ok in ("AB", "ABCDEFGHIJ", "HPEV1", "12"):
        assert _save(c, [{**_row(c, "TI-A-2"), "_state": "U", "item_abbr": ok}]).status_code == 200, ok


def test_96_abbr_locked_when_joints_exist(make_user, login_as, db, monkeypatch):  # 01 9.6: 이음이 이미 있는 품목의 약호는 바꿀 수 없다(04 joint_count > 0)
    seq = _item(db, "TI-A-3", abbr="JOIN3")
    make_user("tw15c", ["SYSADMIN"])
    c = login_as("tw15c")
    r = _row(c, "TI-A-3")
    calls = []
    import mes.modules.md.screens.s01_15 as scr

    monkeypatch.setattr(scr, "joint_count", lambda item_seq: calls.append(item_seq) or 2)
    resp = _save(c, [{**r, "_state": "U", "item_abbr": "OTHER"}])
    assert resp.status_code == 409 and "이음" in resp.json()["message"] and calls == [seq]
    assert _row(c, "TI-A-3")["item_abbr"] == "JOIN3"
    # 약호를 바꾸지 않는 저장은 이음이 있어도 된다
    assert _save(c, [{**r, "_state": "U"}]).status_code == 200
    monkeypatch.setattr(scr, "joint_count", lambda item_seq: 0)
    assert _save(c, [{**r, "_state": "U", "item_abbr": "OTHER"}]).status_code == 200


def test_96_joint_count_no_joint_is_zero(db):  # 9.6절: 04 joint_count를 부른다. 이음이 없는 품목은 0
    from mes.modules.md.admin_services import joint_count

    with db():
        assert joint_count(999999) == 0


def test_save_rules_add_delete_locked_permission(make_user, login_as, db):
    _item(db, "TI-A-4", grade="통제기술", abbr="LOCK4")
    _item(db, "TI-A-5", grade="사내", abbr="OPEN5")
    make_user("tw15d", ["SYSADMIN"])  # 상한 대외비
    c = login_as("tw15d")
    resp = _save(c, [{"_state": "A", "item_no": "NEWITEM", "item_abbr": "NEW"}])
    assert resp.status_code == 422 and ("item", 0, None) in err_fields(resp)
    r5 = _row(c, "TI-A-5")
    assert _save(c, [{**r5, "_state": "D"}]).status_code == 422
    r4 = _row(c, "TI-A-4")  # 가려진 품목은 고칠 수 없다
    assert _save(c, [{**r4, "_state": "U", "item_abbr": "CHG4"}]).status_code == 403
    with db() as s:
        assert s.scalars(select(MdItem).where(MdItem.item_no == "TI-A-4")).one().item_abbr == "LOCK4"
    make_user("tv15c", ["VIEWER"])
    assert _save(login_as("tv15c"), [{**r5, "_state": "U", "item_abbr": "NEW5"}]).status_code == 403  # 읽기만
    assert "save" not in login_as("tv15c").get(f"{P}/def").json()["def"]["buttons"]
    make_user("tw15z", ["WORKER"])
    assert login_as("tw15z").post(f"{P}/query", json={"cond": {}}).status_code == 403


# ---------------------------------------------------------------- 도면·표준류 탭, 보기


def _docs(db, item_seq, *, grade="사내"):
    """도면(유효 Rev 하나 + 폐지 Rev 하나)과 표준류(작업표준서 + 폐지 문서)를 이 품목에 건다. (도면 개정, 표준류 개정) 키를 돌려준다."""
    with db() as s:
        valid, old = code("1510", "유효", session=s), code("1510", "폐지", session=s)
        g, o = code("1511", grade, session=s), code("1512", "자사", session=s)
        d = MdDrawing(drawing_no="TD-15-001", title="시험 도면", use_yn=True)
        s.add(d)
        s.flush()
        r0 = MdDrawingRev(dwg_seq=d.dwg_seq, rev_no="A", status=old, effective_from=date(2025, 1, 1), sec_grade=g, data_origin=o,
                          attach_group_seq=0, registered_by=1)
        r1 = MdDrawingRev(dwg_seq=d.dwg_seq, rev_no="B", status=valid, effective_from=date(2026, 1, 1), sec_grade=g, data_origin=o,
                          attach_group_seq=0, registered_by=1)
        s.add_all([r0, r1])
        s.flush()
        d.current_rev_seq = r1.dwg_rev_seq
        s.add(MdDrawingItem(dwg_seq=d.dwg_seq, item_seq=item_seq))
        wi = MdStdDoc(doc_kind=code("1509", "작업표준서", session=s), doc_no="WI-T15-001", title="시험 작업표준서", main_proc_seq=1, use_yn=True)
        gone = MdStdDoc(doc_kind=code("1509", "검사기준서", session=s), doc_no="IS-T15-001", title="폐지된 기준서", main_proc_seq=1, use_yn=False)
        s.add_all([wi, gone])
        s.flush()
        revs = []
        for doc, no in ((wi, "2"), (gone, "0")):
            rv = MdStdDocRev(doc_seq=doc.doc_seq, rev_no=no, status=valid, effective_from=date(2026, 1, 1), sec_grade=g, data_origin=o,
                             attach_group_seq=0, drafted_by=1)
            s.add(rv)
            s.flush()
            doc.current_rev_seq = rv.doc_rev_seq
            s.add(MdStdDocScope(doc_seq=doc.doc_seq, proc_seq=1, item_seq=item_seq))
            revs.append(rv.doc_rev_seq)
        s.add(MdStdDocScope(doc_seq=wi.doc_seq, proc_seq=2, item_seq=None))  # 범위가 "모든 품목"이면 이 품목의 것으로 세지 않는다
        return r1.dwg_rev_seq, revs[0]


def test_docs_tab_and_view(make_user, login_as, db):  # 01 5.15 탭 [도면·표준류]: 유효 Rev만, [보기]는 P01-04 주소
    seq = _item(db, "TI-D-1")
    dwg_rev, wi_rev = _docs(db, seq)
    make_user("tp15d", ["PRODCTL"])
    c = login_as("tp15d")
    rows = _detail(c, seq)["doc"]["rows"]
    assert [(r["doc_kind_nm"], r["doc_no"], r["rev_no"], r["sec_grade_nm"]) for r in rows] == [
        ("도면", "TD-15-001", "B", "사내"), ("작업표준서", "WI-T15-001", "2", "사내")]
    resp = c.post(f"{P}/actions/view", json={"rows": [rows[0]]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["open_url"].startswith(f"/pop/#/P01-04?kind=") and f"rev={dwg_rev}" in resp.json()["open_url"]
    resp = c.post(f"{P}/actions/view", json={"rows": [rows[1]]})
    assert resp.status_code == 200 and f"rev={wi_rev}" in resp.json()["open_url"] and "%EC%9E%91%EC%97%85" in resp.json()["open_url"]
    assert c.post(f"{P}/actions/view", json={"rows": []}).status_code == 422
    assert c.post(f"{P}/actions/view", json={"rows": [{**rows[0], "rev_seq": 999999}]}).status_code == 409


def test_view_denied_above_ceiling(make_user, login_as, db):  # 열람 판정: 상한을 넘는 문서는 거부
    seq = _item(db, "TI-D-2", grade="사내")
    _docs(db, seq, grade="통제기술")
    make_user("tp15e", ["PRODCTL"])
    c = login_as("tp15e")
    row = _detail(c, seq)["doc"]["rows"][0]
    assert row["sec_grade_nm"] == "통제기술"
    resp = c.post(f"{P}/actions/view", json={"rows": [row]})
    assert resp.status_code == 403 and "등급" in resp.json()["message"]
    make_user("tq15v", ["QAMGR"])
    assert login_as("tq15v").post(f"{P}/actions/view", json={"rows": [row]}).status_code == 200


def test_jumps(make_user, login_as, db):  # 01 5.15 Jump [공정정보조회], [도면등록]
    seq = _item(db, "TI-J-1")
    make_user("tp15j", ["PRODCTL"])
    c = login_as("tp15j")
    # 도면등록(01-20)은 생산관리가 읽고쓰기, 공정정보조회(01-16)는 기본정보 폴더 읽기
    assert c.post(f"{P}/jump/to_proc", json={"rows": [{"item_seq": seq}]}).json() == {"program_id": "01-16", "cond": {}}
    assert c.post(f"{P}/jump/to_dwg", json={"rows": [{"item_seq": seq}]}).json() == {"program_id": "01-20", "cond": {"item_seq": seq}}
