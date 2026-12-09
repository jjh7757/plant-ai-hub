"""품목등록 (ERP 01 5.48절)과 자재등록 (5.49절). 7.6 중복, 7.8 변경 이력, 7.12 평가대상, 9.4 IF-MES-01."""

import json

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da import services
from erp.modules.da.models import DaItem, DaItemUnit
from erp.modules.ifm.models import IfOutbox
from erp.modules.sy.models import SyDataChangeLog, SyEnv

from .itemhelp import asset, cls, item_kw, outbox_keys, unit

P = "/api/v1/da/FrmWDAItem"
M = "/api/v1/da/FrmWDAMaterial"


def _head(db, asset_name="제품", class_name="발전용보일러", **kw):
    with db() as s:
        h = {"item_no": "FG-001", "item_name": "시험 제품", "spec": "규격", "asset_seq": asset(s, asset_name).asset_seq,
             "class_s_seq": cls(s, class_name).class_seq, "base_unit_seq": unit(s, "EA").unit_seq,
             "item_status": code("1105", "사용"), "dom_imp": code("1106", "내자"), "proc_type": code("1107", "구매"),
             "vat_kind": code("1108", "일반과세율"), "vat_type": code("1109", "과세"), "sec_grade": 2, "data_origin": 1,
             "is_stock": True}
    h.update(kw)
    return h


def _save(c, head, prefix=P):
    return c.post(f"{prefix}/save", json={"head": head, "sheets": {}})


def _make(db, no="X-1", **kw):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        return services.create_item(s, **item_kw(s, no, **kw))


def test_def_shape(admin):  # 5.48 버튼·머리 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert d["program_id"] == "FrmWDAItem" and d["name"] == "품목등록" and d["buttons"] == ["new", "query", "save", "delete"]
    f = {x["name"]: x for x in d["head"]["fields"]}
    for n in ("item_name", "item_no", "asset_seq", "class_s_seq", "base_unit_seq", "item_status", "dom_imp", "vat_kind",
              "vat_type", "sec_grade", "data_origin"):
        assert f[n]["required"] is True, n
    assert f["class_l_nm"]["readonly"] and f["class_m_nm"]["readonly"] and f["is_valued"]["readonly"]
    assert f["pjt_seq"]["readonly"] and f["pjt_item_kind"]["readonly"] and f["unit_order"]["readonly"]
    assert f["sec_grade"]["type"] == "select" and [o["value"] for o in f["sec_grade"]["options"]] == [1, 2, 3, 4]
    assert [o["label"] for o in f["data_origin"]["options"]] == ["자사", "발주처 제공", "라이선서 제공"]
    assert f["in_insp_yn"]["default"] is False
    assert [a["id"] for a in d["actions"]] == ["copy_save"] and d["actions"][0]["label"] == "복사하여저장"
    assert d["jumps"][0]["target"] == "FrmWDAItemList"
    assert d["change_log"]["tables"] == ["da_item", "da_item_unit"]
    mf = {x["name"]: x for x in admin.get(f"{M}/def").json()["def"]["head"]["fields"]}
    assert mf["in_insp_yn"]["default"] is True  # 5.48 자재는 수입검사 기본 켜짐


def test_save_query_roundtrip(admin, db):  # 5.48 저장·조회, 7.12 평가대상, 7.8 변경 이력, 9.4 대기열
    r = _save(admin, _head(db))
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    h = q["head"]
    assert h["item_no"] == "FG-001" and h["is_valued"] is True and h["item_status_nm"] == "사용"
    assert h["asset_nm"] == "제품" and h["class_s_nm"] == "발전용보일러" and h["class_m_nm"] == "보일러"
    assert h["class_l_nm"] == "프로젝트제품" and h["base_unit_nm"] == "EA"
    assert h["in_insp_yn"] is False and h["updated_by_nm"] == "admin"
    # 키 없는 조회는 조건에 맞는 첫 건. 제상품 화면이라 자재는 나오지 않는다
    assert admin.post(f"{P}/query", json={"cond": {"item_no": "TB-"}}).json()["head"] is None
    assert admin.post(f"{P}/query", json={"cond": {"item_name": "시험"}}).json()["head"]["item_no"] == "FG-001"
    with db() as s:
        assert outbox_keys(s) == ["items:FG-001"]
        assert s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == key["item_seq"])).one().conv_num == 1  # 5.47
        log = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "da_item",
                                                      SyDataChangeLog.row_key == str(key["item_seq"]))).all()
        assert [x.work_kind for x in log] == ["추가"] and log[0].program_seq is not None
    # 수정 → 다시 대기열(같은 키의 대기 건은 대체), 변경내역 버튼의 API
    r = _save(admin, {**h, "spec": "새 규격"})
    assert r.status_code == 200, r.text
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWDAItem", "table": "da_item,da_item_unit",
                                                      "key": str(key["item_seq"])}).json()
    assert any(x["field"] == "spec" and x["after"] == "새 규격" for x in hist["rows"])
    with db() as s:
        states = [(o.if_key, code_state) for o in s.scalars(select(IfOutbox).order_by(IfOutbox.outbox_seq))
                  for code_state in [o.state]]
        assert [k for k, _ in states] == ["items:FG-001", "items:FG-001"] and states[0][1] != states[1][1]  # 옛 건은 취소


def test_required_and_server_rules(admin, db):  # 5.48 필수 항목(서버), 7.6 중복
    r = _save(admin, _head(db, item_name=""))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_name"
    assert _save(admin, _head(db)).status_code == 200
    r = _save(admin, _head(db, item_name="다른 이름"))  # 7.6 품번은 항상 유일
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_no" and r.json()["errors"][0]["block"] == "head"
    r = _save(admin, _head(db, item_no="FG-002", sec_grade=7))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sec_grade"


def test_dup_combo_env(admin, db):  # 7.6 환경설정이 품번+품명+규격이면 조합도 유일
    with db() as s:
        s.query(SyEnv).filter_by(env_key="DA_ITEM_DUP_CHECK").one().env_value = "품번+품명+규격"
    assert _save(admin, _head(db, item_no="AB-1", item_name="품 명", spec="규 격")).status_code == 200
    r = _save(admin, _head(db, item_no="ab-1", item_name="품명", spec="규격"))
    assert r.status_code == 422 and "같은 품목" in r.json()["errors"][0]["message"]


def test_group_split(admin, db):  # 5.48·5.49 품목등록은 제상품, 자재등록은 자재 자산분류만
    r = _save(admin, _head(db, asset_name="원자재", class_name="강판"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "asset_seq"
    r = _save(admin, _head(db, item_no="MT-1", asset_name="원자재", class_name="강판"), M)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = admin.post(f"{M}/query", json={"cond": {}, "key": key}).json()
    assert q["head"]["is_valued"] is True and q["head"]["asset_nm"] == "원자재"
    assert admin.post(f"{P}/query", json={"cond": {}, "key": key}).status_code == 409  # 자재는 자재등록에서 연다
    r = _save(admin, _head(db, item_no="MT-2"), M)  # 제상품 자산분류를 자재등록에 넣으면 거절
    assert r.status_code == 422
    # 코드도움도 화면의 구분을 따른다
    h = admin.get("/api/v1/sy/codehelp/item_asset", params={"program_id": "FrmWDAMaterial"}).json()
    assert {x["item_asset_nm"] for x in h["rows"]} == {"원자재", "부자재", "저장품"}
    h = admin.get("/api/v1/sy/codehelp/item_asset", params={"program_id": "FrmWDAItem"}).json()
    assert "원자재" not in {x["item_asset_nm"] for x in h["rows"]}


def test_valued_proc_type(admin, db):  # 7.12 사내제작이면 평가대상 아님
    r = _save(admin, _head(db, proc_type=code("1107", "사내제작")))
    assert r.status_code == 200
    q = admin.post(f"{P}/query", json={"cond": {}, "key": r.json()["key"]}).json()
    assert q["head"]["is_valued"] is False
    # 프로젝트제품 자산분류도 아님. 서버는 요청의 is_valued를 믿지 않는다
    r = _save(admin, _head(db, item_no="PJ-1", asset_name="프로젝트제품", class_name="보조기기", is_valued=True))
    q = admin.post(f"{P}/query", json={"cond": {}, "key": r.json()["key"]}).json()
    assert q["head"]["is_valued"] is False


def test_item_no_cannot_change_and_optimistic_lock(admin, db):  # 6.7 품번은 연동 키, 2.2 낙관적 잠금
    from datetime import timedelta

    from plant_common import clock

    key = _save(admin, _head(db)).json()["key"]
    h = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    r = _save(admin, {**h, "item_no": "CHG-1", "spec": "x"})  # key_edit 칸은 수정에서 옮겨지지 않는다
    assert r.status_code == 200
    assert admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]["item_no"] == "FG-001"
    h2 = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    with clock.freeze(clock.now() + timedelta(seconds=10)):
        assert _save(admin, {**h2, "spec": "b"}).status_code == 200
        assert _save(admin, {**h2, "spec": "c"}).status_code == 409


def test_project_item_limited_edit(admin, db):  # 5.48 프로젝트와 함께 만든 품목은 규격·설계정보만 고친다
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        seq = services.create_item(s, **item_kw(s, "HG-01", "2호기", asset_name="프로젝트제품", class_name="배열회수보일러",
                                                proc_type="사내제작", pjt_item_kind="호기품목", pjt_seq=5, unit_order=2))
    h = admin.post(f"{P}/query", json={"cond": {}, "key": {"item_seq": seq}}).json()["head"]
    assert h["pjt_item_kind_nm"] == "호기품목" and h["unit_order"] == 2
    r = _save(admin, {**h, "item_name": "바꾼 이름"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_name"
    assert _save(admin, {**h, "spec": "바뀐 규격", "material": "SA-516", "drawing_no": "DWG-1"}).status_code == 200
    # 지울 수 없다(02가 중지로 바꾼다)
    r = admin.post(f"{P}/delete", json={"key": {"item_seq": seq}})
    assert r.status_code == 409


def test_ledger_lock_and_status_via_screen(admin, db):  # 5.48 수불 뒤 기준단위·자산분류·조달구분 불변, 상태 변경도 같은 검사
    seq = _save(admin, _head(db)).json()["key"]["item_seq"]
    ledger = lambda s, i: "수불이 있는 품목"  # noqa: E731
    stock = lambda s, i: "현재고가 남아 있습니다"  # noqa: E731
    services.register_item_ledger_check(ledger)
    services.register_item_stock_check(stock)
    try:
        h = admin.post(f"{P}/query", json={"cond": {}, "key": {"item_seq": seq}}).json()["head"]
        with db() as s:
            ton = unit(s, "TON").unit_seq
        r = _save(admin, {**h, "base_unit_seq": ton})
        assert r.status_code == 409 and "수불" in r.json()["message"]
        r = _save(admin, {**h, "proc_type": code("1107", "사내제작")})
        assert r.status_code == 409
        r = _save(admin, {**h, "item_status": code("1105", "중지")})  # set_item_status와 같은 검사
        assert r.status_code == 409 and "재고" in r.json()["message"]
        assert _save(admin, {**h, "spec": "다른 칸은 된다"}).status_code == 200
        assert admin.post(f"{P}/delete", json={"key": {"item_seq": seq}}).status_code == 409
    finally:
        services.ITEM_LEDGER_CHECKS.remove(ledger)
        services.ITEM_STOCK_CHECKS.remove(stock)
    h = admin.post(f"{P}/query", json={"cond": {}, "key": {"item_seq": seq}}).json()["head"]
    assert _save(admin, {**h, "item_status": code("1105", "중지")}).status_code == 200
    with db() as s:
        assert s.get(DaItem, seq).item_status == code("1105", "중지")


def test_delete(admin, db):  # 5.48 다른 문서가 쓴 품목은 지울 수 없고 품목상태를 중지로
    seq = _save(admin, _head(db)).json()["key"]["item_seq"]
    services.register_in_use_check("da_item", lambda s, i: "발주가 쓴 품목")
    try:
        r = admin.post(f"{P}/delete", json={"key": {"item_seq": seq}})
        assert r.status_code == 409 and "중지" in r.json()["message"]
    finally:
        services.IN_USE["da_item"].clear()
    assert admin.post(f"{P}/delete", json={"key": {"item_seq": seq}}).status_code == 200
    with db() as s:
        assert s.get(DaItem, seq) is None and not s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == seq)).all()


def test_copy_save(admin, db):  # 5.48 복사하여저장
    with db() as s:
        seq = _make_unit_item(s)
    r = admin.post(f"{P}/actions/copy_save", json={"key": {"item_seq": seq}, "params": {"item_no": "CP-2"}})
    assert r.status_code == 200, r.text
    new = r.json()["open"]
    assert new["program_id"] == "FrmWDAItem" and new["key"]["item_seq"] != seq
    with db() as s:
        n = s.get(DaItem, new["key"]["item_seq"])
        assert n.item_no == "CP-2" and n.item_name == "원본" and n.is_valued is True
        assert sorted(u.unit_seq for u in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == n.item_seq))) == \
            sorted(u.unit_seq for u in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == seq)))
        assert outbox_keys(s)[-1] == "items:CP-2" or "items:CP-2" in outbox_keys(s)
    r = admin.post(f"{P}/actions/copy_save", json={"key": {"item_seq": seq}, "params": {"item_no": "CP-2"}})
    assert r.status_code == 422  # 새 품번도 중복 검사를 지난다
    r = admin.post(f"{P}/actions/copy_save", json={"key": {"item_seq": seq}, "params": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params"


def _make_unit_item(s):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"):
        seq = services.create_item(s, **item_kw(s, "CP-1", "원본", asset_name="제품", class_name="발전용보일러", unit_cd="EA"))
        s.add(DaItemUnit(item_seq=seq, unit_seq=unit(s, "SET").unit_seq, conv_num=2, conv_den=1))
        s.flush()
        services.update_item(s, seq, {"sales_unit_seq": unit(s, "SET").unit_seq})
        return seq


def test_purchase_unit_needs_conversion(admin, db):  # 7.7 기준단위가 아닌 구매·판매 단위는 환산이 등록돼 있어야 한다
    key = _save(admin, _head(db)).json()["key"]
    h = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    with db() as s:
        ton = unit(s, "TON").unit_seq
    r = _save(admin, {**h, "purchase_unit_seq": ton})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "purchase_unit_seq"
    r = _save(admin, _head(db, item_no="FG-9", sales_unit_seq=ton))  # 새 품목은 기준단위만
    assert r.status_code == 422


def test_weld_material_lot_hint(admin, db):  # 5.48 등록 안내: 용접재료 품목은 Lot관리를 켠다
    r = _save(admin, _head(db, item_no="WR-1", asset_name="부자재", class_name="용접재료", is_lot=False), M)
    assert r.status_code == 200 and "Lot관리" in r.json()["message"]
    r = _save(admin, _head(db, item_no="WR-2", asset_name="부자재", class_name="용접재료", is_lot=True), M)
    assert "Lot관리" not in r.json()["message"]


def test_jump_to_list_and_codehelp(admin, db):  # 5.48 Jump [품목조회], 5.0 코드도움
    _save(admin, _head(db))
    j = admin.post(f"{P}/jump/to_list", json={"rows": [{"item_no": "FG-001", "item_name": "시험 제품"}]}).json()
    assert j["program_id"] == "FrmWDAItemList" and j["cond"]["item_no"] == "FG-001"  # 응답 ③
    h = admin.get("/api/v1/sy/codehelp/item", params={"q": "FG-"}).json()
    assert h["value"] == "item_seq" and h["rows"][0]["item_no"] == "FG-001" and h["rows"][0]["asset_nm"] == "제품"
    # 중지 품목은 새 입력의 코드도움에 나오지 않는다(5.0). 조회조건용 include_unused로는 나온다
    seq = h["rows"][0]["item_seq"]
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        services.set_item_status(s, seq, "중지")
    assert admin.get("/api/v1/sy/codehelp/item", params={"q": "FG-"}).json()["rows"] == []
    ctx = json.dumps({"include_unused": True})
    assert len(admin.get("/api/v1/sy/codehelp/item", params={"q": "FG-", "ctx": ctx}).json()["rows"]) == 1
    # 5.44 코드도움설정: 업무별로 켜진 자산분류의 품목만
    ctx = json.dumps({"help_for": "pjt", "include_unused": True})  # 제품 자산분류는 프로젝트 품명이 꺼져 있다
    assert admin.get("/api/v1/sy/codehelp/item", params={"q": "FG-", "ctx": ctx}).json()["rows"] == []
    ctx = json.dumps({"help_for": "sales", "include_unused": True})
    assert len(admin.get("/api/v1/sy/codehelp/item", params={"q": "FG-", "ctx": ctx}).json()["rows"]) == 1


def test_class_codehelp_chain(admin):  # 5.45 소분류를 고르면 중·대분류가 따라 정해진다
    r = admin.get("/api/v1/sy/codehelp/item_class_s", params={"q": "강판"}).json()
    row = r["rows"][0]
    assert row["item_class_s_nm"] == "강판" and row["class_m_nm"] == "강재" and row["class_l_nm"] == "원자재"
    ls = admin.get("/api/v1/sy/codehelp/item_class_m", params={"ctx": json.dumps({"class_l_seq": row["class_l_seq"]})}).json()
    assert {x["item_class_m_nm"] for x in ls["rows"]} == {"구매자재", "강재"}


def test_permissions(make_user, login_as, db):  # 8.1 [기본] 품목정보: 회계 R, 구매/수입 RW, 협력사 없음
    make_user("acct", ["회계"])
    make_user("buyer", ["구매/수입"])
    make_user("ext", ["협력사"], ext=True)
    acct, buyer, ext = login_as("acct"), login_as("buyer"), login_as("ext")
    for pref in (P, M):
        assert ext.get(f"{pref}/def").status_code == 403
        assert ext.post(f"{pref}/query", json={"cond": {}}).status_code == 403
        assert acct.post(f"{pref}/query", json={"cond": {}}).status_code == 200
        assert acct.post(f"{pref}/save", json={"head": {}, "sheets": {}}).status_code == 403  # 읽기만
        assert acct.post(f"{pref}/delete", json={"key": {"item_seq": 1}}).status_code == 403
        assert acct.post(f"{pref}/actions/copy_save", json={"key": {"item_seq": 1}, "params": {"item_no": "a"}}).status_code == 403
    assert "new" not in acct.get(f"{P}/def").json()["def"]["buttons"]
    assert buyer.get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert _save(buyer, _head(db)).status_code == 200
