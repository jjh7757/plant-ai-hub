"""프로젝트유형등록 (ERP 02 5.1절 S01, 3.1·3.2절)과 프로젝트유형조회(S02)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.da.models import DaItem
from erp.modules.pj.master_services import bill_basis_choices, inv_sales_point_name, tab_state
from erp.modules.pj.models import PjType, PjTypeTab
from erp.modules.pj.seed.s700_pj_link_master import TYPES, _tab_use
from erp.modules.sy.models import SyCodeInitial

from .masterkit import ctx_system, make_project, make_type, project_class

P = "/api/v1/pj/FrmWPJType"
L = "/api/v1/pj/FrmWPJTypeList"


def _head(name, *, sales="납품기준", bill="매출과연계", **kw):
    h = {"type_name": name, "sales_basis_cd": code("7001", sales), "cc_class_cd": code("8001", "프로젝트직접"),
         "cc_cost_kind_cd": code("3001", "제조"), "mh_unit_seq": 1, "unit_mgmt_yn": True}
    if bill:
        h["bill_basis_cd"] = code("7002", bill)
    h.update(kw)
    return h


@pytest.fixture()
def mh(db):
    from erp.modules.pj.models import PjMhUnit

    with db() as s:
        return s.scalars(select(PjMhUnit).where(PjMhUnit.is_base == True)).one().mh_unit_seq  # noqa: E712


def _save(c, head, tabs=None):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"tab": tabs or []}})


def _open(c, seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"type_seq": seq}}).json()


def test_def_and_menu(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트유형등록" and [s["id"] for s in d["sheets"]] == ["tab"]
    req = {f["name"] for f in d["head"]["fields"] if f["required"]}
    assert {"type_name", "sales_basis_cd", "cc_class_cd", "cc_cost_kind_cd", "mh_unit_seq"} <= req
    assert d["jumps"][0]["target"] == "FrmWPJTypeList"
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") in ("FrmWPJType", "FrmWPJTypeList")]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# ---- 3.1 청구기준·거래명세서매출시점 (S01 항목 설명)
def test_bill_basis_auto_and_inv_point(admin, mh):
    r = _save(admin, _head("T-납품계약", bill="계약기준", mh_unit_seq=mh))
    assert r.status_code == 200, r.text
    h = _open(admin, r.json()["key"]["type_seq"])["head"]
    assert h["inv_sales_point_cd_nm"] == "출고매출" and h["bill_basis_cd_nm"] == "계약기준"
    # 매출과연계 → 세금계산서매출
    h = _open(admin, _save(admin, _head("T-납품연계", mh_unit_seq=mh)).json()["key"]["type_seq"])["head"]
    assert h["inv_sales_point_cd_nm"] == "세금계산서매출"
    # 예산투입진행률은 계약기준으로 고정, 요청의 값은 무시된다. 매출시점 없음
    h = _open(admin, _save(admin, _head("T-진행률", sales="예산투입진행률", bill="매출과연계", mh_unit_seq=mh)).json()["key"]["type_seq"])["head"]
    assert h["bill_basis_cd_nm"] == "계약기준" and h["inv_sales_point_cd"] is None
    # 매출인식대상제외는 청구대상아님 고정
    h = _open(admin, _save(admin, _head("T-제외", sales="매출인식대상제외", bill=None, mh_unit_seq=mh)).json()["key"]["type_seq"])["head"]
    assert h["bill_basis_cd_nm"] == "청구대상아님"


def test_bill_basis_required_when_not_fixed(admin, mh):
    r = _save(admin, _head("T-청구없음", bill=None, mh_unit_seq=mh))
    assert r.status_code == 422
    assert any(e["field"] == "bill_basis_cd" and e["block"] == "head" for e in r.json()["errors"])


def test_pure_rules():
    assert bill_basis_choices("매출인식대상제외") == ["청구대상아님"] and bill_basis_choices("예산투입진행률") == ["계약기준"]
    assert len(bill_basis_choices("납품기준")) == 3
    assert inv_sales_point_name("납품기준", "계약기준") == "출고매출"
    assert inv_sales_point_name("납품기준", "청구대상아님") is None and inv_sales_point_name("기간반복", "계약기준") is None


# ---- 탭 구성 (S01 시트 표)
def test_tab_rows_follow_basis_and_user_choice(admin, mh):
    r = _save(admin, _head("T-탭", bill="계약기준", mh_unit_seq=mh))
    seq = r.json()["key"]["type_seq"]
    rows = {x["tab_cd"]: x for x in _open(admin, seq)["sheets"]["tab"]["rows"]}
    assert list(rows) == ["CONTRACT", "DELIVERY", "BILLING", "UNIT", "ATTACH", "NOTE", "MGMT", "PROGRESS"]
    assert rows["CONTRACT"]["use_yn"] and rows["CONTRACT"]["is_locked"]  # 매출인식대상제외가 아니면 자동 체크·잠금
    assert rows["DELIVERY"]["use_yn"] and rows["DELIVERY"]["is_locked"]  # 납품기준
    assert rows["BILLING"]["use_yn"] and rows["BILLING"]["is_locked"]  # 계약기준
    assert rows["UNIT"]["use_yn"] and not rows["MGMT"]["use_yn"] and rows["MGMT"]["is_locked"]  # 관리항목은 2차
    # 사용자가 고르는 탭은 바뀌고 잠긴 탭은 요청 값을 무시한다
    r = _save(admin, {**_open(admin, seq)["head"], "type_seq": seq}, [
        {"_state": "U", "tab_cd": "NOTE", "use_yn": False}, {"_state": "U", "tab_cd": "BILLING", "use_yn": False},
        {"_state": "U", "tab_cd": "CONTRACT", "use_yn": False}])
    assert r.status_code == 200, r.text
    rows = {x["tab_cd"]: x for x in _open(admin, seq)["sheets"]["tab"]["rows"]}
    assert not rows["NOTE"]["use_yn"] and rows["ATTACH"]["use_yn"] and rows["BILLING"]["use_yn"] and rows["CONTRACT"]["use_yn"]
    # 청구기준이 바뀌면 청구조건 탭은 해제·잠금
    h = {**_open(admin, seq)["head"], "bill_basis_cd": code("7002", "매출과연계")}
    assert _save(admin, h).status_code == 200
    rows = {x["tab_cd"]: x for x in _open(admin, seq)["sheets"]["tab"]["rows"]}
    assert not rows["BILLING"]["use_yn"] and rows["BILLING"]["is_locked"]


def test_screen_save_matches_seed(admin, db, mh):
    """seed가 넣은 유형 4개와 같은 값을 화면으로 저장하면 같은 탭 구성·거래명세서매출시점이 나온다(3.1절 견본)."""
    with db() as s:
        seeded = {t.type_name: t for t in s.scalars(select(PjType)) if t.type_name in {x[0] for x in TYPES}}
        assert len(seeded) == 4
        for name, sales, bill, point, cogs, gen, cls, initial in TYPES:
            t = seeded[name]
            tabs = {x.tab_cd: (bool(x.use_yn), bool(x.is_locked)) for x in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == t.type_seq))}
            for tab, (use, locked) in tabs.items():
                assert tab_state(sales, bill, True, tab)[:2] == (use, locked) == _tab_use(sales, bill, tab), (name, tab)
            assert inv_sales_point_name(sales, bill) == point == code_name(t.inv_sales_point_cd)
    # 같은 값을 화면으로 다시 저장해도 달라지지 않는다
    for name, *_ in TYPES:
        with db() as s:
            seq = [t.type_seq for t in s.scalars(select(PjType)) if t.type_name == name][0]
        before = _open(admin, seq)
        assert _save(admin, before["head"]).status_code == 200
        after = _open(admin, seq)
        assert {k: v for k, v in after["head"].items() if k != "updated_at"} == {k: v for k, v in before["head"].items() if k != "updated_at"}
        assert after["sheets"] == before["sheets"]


# ---- S01 규칙: 이름 중복, 필수
def test_name_unique_and_required(admin, mh):
    assert _save(admin, _head("T-유일", mh_unit_seq=mh)).status_code == 200
    r = _save(admin, _head("T-유일", mh_unit_seq=mh))
    assert r.status_code == 422 and any(e["field"] == "type_name" for e in r.json()["errors"])
    r = _save(admin, {"type_name": "T-빈", "sales_basis_cd": code("7001", "납품기준")})
    fields = {e["field"] for e in r.json()["errors"]}
    assert r.status_code == 422 and {"cc_class_cd", "cc_cost_kind_cd", "mh_unit_seq"} <= fields


def test_cc_class_limited_to_project_classes(admin, mh):
    r = _save(admin, _head("T-코스트", mh_unit_seq=mh, cc_class_cd=code("8001", "생산직접")))
    assert r.status_code == 422 and any(e["field"] == "cc_class_cd" for e in r.json()["errors"])


# ---- S01 규칙: 쓰는 프로젝트가 있으면 바꿀 수 없다
def test_used_type_locks_basis(admin, db, mh):
    seq = _save(admin, _head("T-잠금", mh_unit_seq=mh)).json()["key"]["type_seq"]
    with ctx_system(), db() as s:
        make_project(s, "T-LK-1", type_seq=seq)
        s.commit()
    base = _open(admin, seq)["head"]
    for field, val, label in (("sales_basis_cd", code("7001", "예산투입진행률"), "매출인식기준"),
                              ("bill_basis_cd", code("7002", "계약기준"), "청구기준"),
                              ("cc_class_cd", code("8001", "프로젝트간접"), "코스트센터분류"), ("unit_mgmt_yn", False, "호기관리")):
        r = _save(admin, {**base, field: val})
        assert r.status_code == 409 and label in r.json()["message"], (field, r.text)
    # 그 밖의 항목(개요, 미사용)은 바꿀 수 있다
    assert _save(admin, {**base, "summary": "고침", "is_unused": True}).status_code == 200
    assert _open(admin, seq)["head"]["summary"] == "고침"


# ---- 3.2 유형 품목
def test_type_item_created_once(admin, db, mh):
    cls = None
    with db() as s:
        cls = project_class(s).class_seq
    h = _head("T-유형품목", mh_unit_seq=mh, item_gen_cd=code("7008", "프로젝트유형별생성"), class_s_seq=cls)
    r = _save(admin, h)
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["type_seq"]
    with db() as s:
        t = s.get(PjType, seq)
        item = s.get(DaItem, t.type_item_seq)
        assert item.item_name == "T-유형품목" and item.pjt_seq is None
        assert code_name(item.pjt_item_kind) == "유형품목" and code_name(item.proc_type) == "사내제작"
        assert item.class_s_seq == cls and item.item_no == f"TYPE-{seq:04d}"
        first = t.type_item_seq
    # 다시 저장해도 품목은 하나다
    assert _save(admin, {**_open(admin, seq)["head"]}).status_code == 200
    with db() as s:
        assert s.get(PjType, seq).type_item_seq == first
        assert len(list(s.scalars(select(DaItem).where(DaItem.item_name == "T-유형품목")))) == 1


def test_item_gen_needs_project_class(admin, mh, db):
    gen = code("7008", "프로젝트별생성")
    r = _save(admin, _head("T-소분류없음", mh_unit_seq=mh, item_gen_cd=gen))
    assert r.status_code == 422 and any(e["field"] == "class_s_seq" for e in r.json()["errors"])
    with db() as s:  # 구매품(전용)은 자산분류 원자재의 기본값이라 프로젝트제품에는 없다
        other = project_class(s, "구매품(전용)").class_seq
    r = _save(admin, _head("T-다른소분류", mh_unit_seq=mh, item_gen_cd=gen, class_s_seq=other))
    assert r.status_code == 422 and any(e["field"] == "class_s_seq" for e in r.json()["errors"])
    # 품목생성안함이면 소분류는 비운다
    with db() as s:
        cls = project_class(s).class_seq
    seq = _save(admin, _head("T-생성안함", mh_unit_seq=mh, item_gen_cd=code("7008", "품목생성안함"), class_s_seq=cls)).json()["key"]["type_seq"]
    assert _open(admin, seq)["head"]["class_s_seq"] is None


def test_type_item_class_help(admin):
    rows = admin.get("/api/v1/sy/codehelp/pj_type_class").json()["rows"]
    names = {r["pj_type_class_nm"] for r in rows}
    assert {"배열회수보일러", "보조기기"} <= names and "구매품(전용)" not in names
    assert len(names) == len(rows)  # 사업단위가 둘이어도 한 번씩


# ---- 3.1 번호 이니셜(01의 코드별이니셜에 함께)
def test_initial_saved_with_type(admin, db, mh):
    r = _save(admin, _head("T-이니셜", mh_unit_seq=mh, auto_no_yn=True, no_initial="TQA"))
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["type_seq"]
    with db() as s:
        row = s.scalars(select(SyCodeInitial).where(SyCodeInitial.ref_seq == seq)).one()
        assert row.initial == "TQA" and code_name(row.initial_kind) == "프로젝트유형"
    # 같은 이니셜을 다른 유형이 쓰면 머리 항목 오류
    r = _save(admin, _head("T-이니셜2", mh_unit_seq=mh, auto_no_yn=True, no_initial="TQA"))
    assert r.status_code == 422 and any(e["field"] == "no_initial" and e["block"] == "head" for e in r.json()["errors"])
    # 이니셜을 바꾸면 따라 바뀌고 비우면 지워진다
    h = _open(admin, seq)["head"]
    assert _save(admin, {**h, "no_initial": "TQB"}).status_code == 200
    h = _open(admin, seq)["head"]  # 방금 저장으로 최종작업일시가 바뀌었다(초가 넘어가면 옛 값은 409)
    assert _save(admin, {**h, "no_initial": None, "auto_no_yn": False}).status_code == 200
    with db() as s:
        assert s.scalars(select(SyCodeInitial).where(SyCodeInitial.ref_seq == seq, SyCodeInitial.initial_kind == code("1016", "프로젝트유형"))).first() is None


def test_auto_no_needs_initial_and_format(admin, mh):
    r = _save(admin, _head("T-이니셜없음", mh_unit_seq=mh, auto_no_yn=True))
    assert r.status_code == 422 and any(e["field"] == "no_initial" for e in r.json()["errors"])
    r = _save(admin, _head("T-이니셜소문자", mh_unit_seq=mh, auto_no_yn=True, no_initial="abc"))
    assert r.status_code == 422 and any(e["field"] == "no_initial" for e in r.json()["errors"])


# ---- 삭제
def test_delete_type(admin, db, mh):
    with db() as s:
        cls = project_class(s).class_seq
    seq = _save(admin, _head("T-삭제", mh_unit_seq=mh, auto_no_yn=True, no_initial="TDL",
                             item_gen_cd=code("7008", "프로젝트유형별생성"), class_s_seq=cls)).json()["key"]["type_seq"]
    with db() as s:
        item_seq = s.get(PjType, seq).type_item_seq
    assert admin.post(f"{P}/delete", json={"key": {"type_seq": seq}}).status_code == 200
    with db() as s:
        assert s.get(PjType, seq) is None
        assert not list(s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == seq)))
        assert s.scalars(select(SyCodeInitial).where(SyCodeInitial.ref_seq == seq, SyCodeInitial.initial == "TDL")).first() is None
        assert code_name(s.get(DaItem, item_seq).item_status) == "중지"  # 자동 생성 품목은 지우지 않고 중지한다(3.2절)


def test_delete_used_type_refused(admin, db, mh):
    seq = _save(admin, _head("T-삭제불가", mh_unit_seq=mh)).json()["key"]["type_seq"]
    with ctx_system(), db() as s:
        make_project(s, "T-DEL-1", type_seq=seq)
        s.commit()
    r = admin.post(f"{P}/delete", json={"key": {"type_seq": seq}})
    assert r.status_code == 409 and "프로젝트" in r.json()["message"]


# ---- 낙관적 잠금, 권한
def test_optimistic_lock(admin, mh):
    seq = _save(admin, _head("T-낙관", mh_unit_seq=mh)).json()["key"]["type_seq"]
    h = _open(admin, seq)["head"]
    h["updated_at"] = "2001-01-01T00:00:00"
    assert _save(admin, h).status_code == 409


def test_rw_needed(make_user, login_as):
    make_user("pjmaster1", ["프로젝트"])
    make_user("pjreader1", ["구매/수입"])
    assert login_as("pjmaster1").get(f"{P}/def").json()["auth"]["can_rw"]
    c = login_as("pjreader1")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": {"type_name": "x"}, "sheets": {}}).status_code == 403
    assert c.post(f"{P}/delete", json={"key": {"type_seq": 1}}).status_code == 403


# ---- S02 프로젝트유형조회
def test_list_filters_and_jump(admin, mh):
    _save(admin, _head("T-조회가", bill="계약기준", mh_unit_seq=mh))
    _save(admin, _head("T-조회나", sales="예산투입진행률", bill=None, mh_unit_seq=mh))
    q = admin.post(f"{L}/query", json={"cond": {"type_name": "T-조회"}}).json()
    rows = q["sheets"]["list"]["rows"]
    assert [r["type_name"] for r in rows] == ["T-조회가", "T-조회나"] and q["head"] is None
    assert rows[0]["inv_sales_point_cd_nm"] == "출고매출" and rows[0]["mh_unit_nm"] == "Man/Hour"
    q = admin.post(f"{L}/query", json={"cond": {"type_name": "T-조회", "sales_basis_cd": code("7001", "예산투입진행률")}}).json()
    assert [r["type_name"] for r in q["sheets"]["list"]["rows"]] == ["T-조회나"]
    q = admin.post(f"{L}/query", json={"cond": {"type_name": "T-조회", "bill_basis_cd": code("7002", "계약기준")}}).json()
    assert len(q["sheets"]["list"]["rows"]) == 2
    d = admin.get(f"{L}/def").json()["def"]
    assert d["sheets"][0]["dblclick_jump"] == "to_type"
    j = admin.post(f"{L}/jump/to_type", json={"rows": [rows[0]]}).json()
    assert j["program_id"] == "FrmWPJType" and j["key"] == {"type_seq": rows[0]["type_seq"]}
    j = admin.post(f"{P}/jump/to_list", json={"rows": [{"type_name": "T-조회가"}]}).json()
    assert j["program_id"] == "FrmWPJTypeList" and j["cond"] == {"type_name": "T-조회가"}


def test_seed_types_listed(admin):
    rows = admin.post(f"{L}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"]
    names = {r["type_name"] for r in rows}
    assert {x[0] for x in TYPES} <= names
    first = next(r for r in rows if r["type_name"] == TYPES[0][0])
    assert first["auto_no_yn"] and first["sales_basis_cd_nm"] == "납품기준" and first["class_s_nm"] == "배열회수보일러"


def test_first_type_when_no_key(admin):
    q = admin.post(f"{P}/query", json={"cond": {"type_name": "HRSG"}}).json()
    assert q["head"]["type_name"].startswith("HRSG") and len(q["sheets"]["tab"]["rows"]) == 8
    q = admin.post(f"{P}/query", json={"cond": {"type_name": "없는유형명"}}).json()
    assert q["head"] is None


def test_make_type_helper_unused():
    assert make_type  # 도우미를 다른 테스트가 쓴다
