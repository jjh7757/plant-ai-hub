"""거래처등록 (ERP 01 5.52절) — 머리 + 탭 + 시트 견본. 7.5 채번, 7.6 중복, 7.8 변경 이력."""

import json
import re

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaCust
from erp.modules.sy.models import SyDataChangeLog

P = "/api/v1/da/FrmWDACust"
GOOD_BIZNO = "9999900010"  # 검증번호만 맞춘 가짜 번호


def _head(**kw):
    h = {"cust_name": "(가칭) 가공협력 주식회사", "domestic_kind": code("1103", "국내"), "biz_reg_no": GOOD_BIZNO,
         "trade_status": code("1104", "거래중"), "cust_class": code("1102", "가공외주")}
    h.update(kw)
    return h


def _save(c, head, kinds=("외주처",), persons=()):
    return c.post(f"{P}/save", json={"head": head, "sheets": {
        "kind": [{"_state": "A", "cust_kind": code("1101", k)} for k in kinds],
        "person": [{"_state": "A", **p} for p in persons]}})


def test_def_shape(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["program_id"] == "FrmWDACust" and d["kind"] == "입력"
    assert d["head"]["key"] == ["cust_seq"]
    assert [t["id"] for t in d["tabs"]] == ["kind", "person"] and d["tabs"][0]["blocks"] == ["kind"]
    assert [s["id"] for s in d["sheets"]] == ["kind", "person"]
    names = {f["name"]: f for f in d["head"]["fields"]}
    assert names["cust_cd"]["readonly"] is True and names["cust_name"]["required"] is True
    assert names["trade_status"]["type"] == "code" and names["trade_status"]["major"] == "1104"
    assert names["charge_dept_seq"]["help"] == "dept" and "help_map" not in names["charge_dept_seq"]
    assert d["change_log"] == {"tables": ["da_cust", "da_cust_kind", "da_cust_person"], "key": "cust_seq"}
    assert d["jumps"] == [{"id": "to_list", "label": "거래처조회", "target": "FrmWDACustList", "from": "head"}]


def test_save_query_and_numbering(admin, db):
    r = _save(admin, _head(), persons=[{"person_name": "담당1", "is_main": True}, {"person_name": "담당2"}])
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    cd = q["head"]["cust_cd"]
    assert re.fullmatch(r"C\d{5}", cd)  # 01 7.5 채번: C(B), 5자리(시연 seed 거래처 다음 번호)
    assert q["head"]["trade_status_nm"] == "거래중"
    assert [p["serl"] for p in q["sheets"]["person"]["rows"]] == [1, 2]
    assert q["sheets"]["kind"]["rows"][0]["cust_kind_nm"] == "외주처"
    # 키 없이 조회하면 조건에 맞는 첫 건
    r2 = _save(admin, _head(cust_name="둘째 거래처", biz_reg_no=None, domestic_kind=code("1103", "해외")), kinds=("매출처",))
    assert admin.post(f"{P}/query", json={"cond": {"cust_name": "둘째"}}).json()["head"]["cust_cd"] == f"C{int(cd[1:]) + 1:05d}"
    assert admin.post(f"{P}/query", json={"cond": {"cust_name": "없음"}}).json()["head"] is None
    # 수정: 담당자 1행 고치고 2행 지우기. 표시용 칸(_nm)이 섞여 와도 무시한다
    upd = {**q["head"], "_state": "U", "tel": "02-000-0000"}
    r3 = admin.post(f"{P}/save", json={"head": upd, "sheets": {"person": [
        {**q["sheets"]["person"]["rows"][0], "_state": "U", "person_name": "담당1-수정"},
        {**q["sheets"]["person"]["rows"][1], "_state": "D"}]}})
    assert r3.status_code == 200, r3.text
    q2 = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    assert q2["head"]["tel"] == "02-000-0000"
    assert [p["person_name"] for p in q2["sheets"]["person"]["rows"]] == ["담당1-수정"]
    assert q2["head"]["updated_by_nm"] == "admin"
    # 01 7.8 변경 이력: 같은 트랜잭션에서 자동으로
    with db() as s:
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "da_cust")
                         .order_by(SyDataChangeLog.log_seq)).all()
        assert [lg.work_kind for lg in logs[:1]] == ["추가"]
        upd_log = [lg for lg in logs if lg.work_kind == "수정"][0]
        assert json.loads(upd_log.changes)["tel"] == [None, "02-000-0000"] and upd_log.program_seq is not None
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWDACust", "table": "da_cust,da_cust_person",
                                                      "key": str(key["cust_seq"])}).json()
    assert any(r["field"] == "tel" and r["after"] == "02-000-0000" and r["changed_by"] == "admin" for r in hist["rows"])
    assert any(r["table"] == "da_cust_person" and r["action"] == "삭제" for r in hist["rows"])
    _ = r2


def test_rules(admin, db):
    # 국내 거래처는 사업자번호 필수 + 검증번호
    r = _save(admin, _head(biz_reg_no=None))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "biz_reg_no"
    r = _save(admin, _head(biz_reg_no="1234567890"))
    assert r.status_code == 422 and "검증번호" in r.json()["errors"][0]["message"]
    # 필수 항목(서버 검사)
    r = _save(admin, _head(cust_name=""))
    assert r.status_code == 422 and {"block": "head", "row": None, "field": "cust_name"}.items() <= r.json()["errors"][0].items()
    # 거래처종류가 하나 이상
    r = _save(admin, _head(), kinds=())
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "kind"
    # 같은 사업자번호: 환경설정 기본(허용 안 함) → 막음
    assert _save(admin, _head()).status_code == 200
    r = _save(admin, _head(cust_name="다른 이름"))
    assert r.status_code == 422 and "사업자번호" in r.json()["message"]
    # 생략어·공백을 뺀 이름이 같으면 경고만
    r = _save(admin, _head(cust_name="가칭 가공협력", biz_reg_no=None, domestic_kind=code("1103", "해외")))
    assert r.status_code == 200
    r = _save(admin, _head(cust_name="(주)가칭 가공협력", biz_reg_no=None, domestic_kind=code("1103", "해외")))
    assert r.status_code == 200 and "이름이 같은 거래처" in r.json()["message"]


def test_optimistic_lock_and_delete(admin, db):
    key = _save(admin, _head()).json()["key"]
    q = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    # updated_at은 초 단위(datetime2(0))라 다른 사람의 저장을 몇 초 뒤로 둔다
    from datetime import timedelta

    from plant_common import clock

    with clock.freeze(clock.now() + timedelta(seconds=5)):
        assert admin.post(f"{P}/save", json={"head": {**q["head"], "remark": "1"}, "sheets": {}}).status_code == 200
    r = admin.post(f"{P}/save", json={"head": {**q["head"], "remark": "2"}, "sheets": {}})  # 옛 updated_at
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    # 외주처 창고가 쓰는 거래처는 지울 수 없다
    from erp.modules.da.models import DaBizUnit, DaWh

    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()  # 시연 seed의 사업단위
        s.add(DaWh(biz_unit_seq=bu.biz_unit_seq, wh_cd="TW9", wh_name="외주창고", wh_type=code("1111", "외주처창고"),
                   wh_kind=code("1110", "관리창고"), cust_seq=key["cust_seq"]))
    r = admin.post(f"{P}/delete", json={"key": key})
    assert r.status_code == 409 and "외주처 창고" in r.json()["message"]
    key2 = _save(admin, _head(cust_name="지울 거래처", biz_reg_no=None, domestic_kind=code("1103", "해외")),
                 kinds=("매출처",)).json()["key"]
    assert admin.post(f"{P}/delete", json={"key": key2}).status_code == 200
    with db() as s:
        assert s.get(DaCust, key2["cust_seq"]) is None


def test_mes_target_enqueued(admin, db):
    # 외주처 종류 거래처는 저장하면 IF-MES-01 대기열에 쌓인다(9.4절)
    from erp.modules.ifm.models import IfOutbox

    with db() as s:
        before = {r.outbox_seq for r in s.scalars(select(IfOutbox))}
    k1 = _save(admin, _head()).json()["key"]
    _save(admin, _head(cust_name="매출처만", biz_reg_no=None, domestic_kind=code("1103", "해외"),
                       cust_class=code("1102", "발전사")), kinds=("매출처",))
    with db() as s:
        cd = s.get(DaCust, k1["cust_seq"]).cust_cd
        rows = [r for r in s.scalars(select(IfOutbox)) if r.outbox_seq not in before]
        assert [(r.if_no, r.if_key) for r in rows] == [("IF-MES-01", f"customers:{cd}")]
        assert json.loads(rows[0].payload)["rows"][0]["cust_kinds"][0]["name"] == "외주처"


def test_jump_and_codehelp(admin):
    k = _save(admin, _head()).json()["key"]
    cd = admin.post(f"{P}/query", json={"cond": {}, "key": k}).json()["head"]["cust_cd"]
    j = admin.post(f"{P}/jump/to_list", json={"rows": [{"cust_name": "가공"}]}).json()
    assert j == {"program_id": "FrmWDACustList", "cond": {"cust_name": "가공"}}  # 응답 ③
    rows = admin.post("/api/v1/da/FrmWDACustList/query", json={"cond": j["cond"]}).json()["sheets"]["list"]["rows"]
    assert cd in [x["cust_cd"] for x in rows]
    h = admin.get("/api/v1/sy/codehelp/cust", params={"q": "(가칭) 가공협력", "ctx": json.dumps({"cust_kind": "외주처"})}).json()
    assert [r["cust_cd"] for r in h["rows"]] == [cd] and h["value"] == "cust_seq"
    assert [c["name"] for c in h["columns"]][:2] == ["cust_cd", "cust_nm"]
