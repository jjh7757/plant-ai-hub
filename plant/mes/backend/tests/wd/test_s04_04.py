"""04-04 용접사등록 화면 (MES 04 5.12절): 정의, 용접사·WPQ 저장, 처리 버튼, 기능·데이터 권한, 422·409."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from mes import core
from mes.modules.md.models import MdPlant
from mes.modules.wd.models import WdQualHist, WdQualState, WdWelder, WdWpq

from ..md.docs_util import pdf

BASE = "/api/v1/mes/wd/04-04"
TEST_DATE = clock.today() - timedelta(days=10)  # 오늘 기준(HTTP 요청은 시각을 얼리지 않는다)


def months6(d):
    from mes.modules.wd.qual_services import add_months

    return add_months(d, 6).isoformat()


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s44_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s44_qa", groups=["QAMGR"], plant="P1"),
            "view": make_user("s44_view", groups=["VIEWER"], plant="P1"), "none": make_user("s44_none", plant="P1"),
            "far": make_user("s44_far", groups=["WELDENG"], plant="TP1")}


@pytest.fixture()
def worker(make_worker):
    return make_worker("TS44-1", plant="P1", name="시험용접사")


def new_welder(c, worker, stamp="T-S44"):
    r = c.post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": worker, "stamp_no": stamp}, "sheets": {}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def upload(c):
    r = c.post("/api/v1/mes/sy/attach?program_id=04-04", data={"sec_grade": "2", "data_origin": "1"}, files={"file": ("wpq.pdf", pdf())})
    assert r.status_code == 200, r.text
    return r.json()["group_seq"]


def wpq_row(**kw):
    r = {"_state": "A", "wpq_no": "WQ-S44-GT-01", "process": core.code("4501", "GTAW"), "test_kind": core.code("4518", "최초"),
         "test_date": TEST_DATE.isoformat(), "cp_thk_mm": "4.0", "result": core.code("6034", "합격"), "witness": "감독", "rng_positions": "1G,6G", "rng_f_nos": "6"}
    r.update(kw)
    return r


def add_wpq(c, key, **kw):
    g = upload(c)
    r = c.post(f"{BASE}/save", json={"head": {**c.post(f"{BASE}/query", json={"cond": {}, "key": key}).json()["head"], "attach_group_seq": g},
                                     "sheets": {"wpq": [wpq_row(**kw)]}})
    assert r.status_code == 200, r.text
    return g


def open_(c, key):
    r = c.post(f"{BASE}/query", json={"cond": {}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()


def act(c, name, key=None, rows=None, params=None):
    return c.post(f"{BASE}/actions/{name}", json={"key": key, "rows": rows or [], "params": params or {}})


def test_definition_and_permissions(login_as, users):  # 04 5.12 화면 정의: 조회조건·머리·탭·버튼, 기능 권한별 버튼
    d = login_as("s44_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "용접사등록" and d["attach"] is True and d["layout"]["left"] == ["list"]
    assert [f["label"] for f in d["cond"]] == ["공장", "성명", "사번", "스탬프", "소속", "소속업체", "프로세스", "자격 상태", "용접사 상태"]
    assert [t["label"] for t in d["tabs"]] == ["자격(WPQ)", "프로세스별 상태", "자격 이력"]
    assert {a["id"] for a in d["actions"]} == {"wpq_add", "stop", "use", "rejudge", "card"}  # 자격 취소류는 품질책임자
    assert {j["id"]: j["target"] for j in d["jumps"]} == {"to_status": "04-05", "to_log": "04-06", "to_trace": "06-01"}
    heads = {f["name"]: f for f in d["head"]["fields"]}
    assert heads["worker_seq"]["required"] and heads["stamp_no"]["label"] == "스탬프" and heads["status"]["readonly"]
    wpq = {f["name"]: f for f in next(x for x in d["sheets"] if x["id"] == "wpq")["columns"]}
    assert wpq["wpq_no"]["label"] == "WPQ 번호" and wpq["witness"]["required"] and wpq["result"]["major"] == "6034"
    assert {a["id"] for a in login_as("s44_qa").get(f"{BASE}/def").json()["def"]["actions"]} == {"cancel", "release", "card"}
    assert login_as("s44_none").get(f"{BASE}/def").status_code == 403
    v = login_as("s44_view")
    assert "save" not in v.get(f"{BASE}/def").json()["def"]["buttons"]


def test_register_welder_and_duplicate_stamp(login_as, users, worker, make_worker):  # 04 5.12 머리: 스탬프 중복 불가, 작업자 한 번만. 기능 권한 WD.WELDER.EDIT
    c = login_as("s44_edit")
    key = new_welder(c, worker)
    h = open_(c, key)["head"]
    assert h["stamp_no"] == "T-S44" and h["status_nm"] == "사용" and h["emp_kind_nm"] == "내부사원" and h["worker_nm"] == "시험용접사"
    assert h["registered_at"] and h["stamp_assigned_by_nm"]
    other = make_worker("TS44-2", plant="P1")
    r = c.post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": other, "stamp_no": "T-S44"}, "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "stamp_no"
    r = c.post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": worker, "stamp_no": "T-S45"}, "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "worker_seq"
    assert login_as("s44_qa").post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": other, "stamp_no": "T-S46"}, "sheets": {}}).status_code == 403
    assert login_as("s44_view").post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": other, "stamp_no": "T-S46"}, "sheets": {}}).status_code == 403


def test_add_wpq_pass_and_tabs(login_as, users, worker):  # 04 5.12 ②: [WPQ 추가] 합격 → 유효, 사용일 = 시험일, 상태 탭·이력 탭
    c = login_as("s44_edit")
    key = new_welder(c, worker)
    g = add_wpq(c, key)
    r = open_(c, key)
    assert r["head"]["attach_group_seq"] == g
    w = r["sheets"]["wpq"]["rows"][0]
    assert w["wpq_no"] == "WQ-S44-GT-01" and w["status_nm"] == "유효" and w["process_nm"] == "GTAW" and w["file_count"] == 1
    s_ = r["sheets"]["state"]["rows"][0]
    assert s_["qual_state_nm"] == "유효" and s_["last_used_date"] == TEST_DATE.isoformat() and s_["expire_date"] == months6(TEST_DATE) and s_["gov_wpq_no"] == "WQ-S44-GT-01"
    h = r["sheets"]["hist"]["rows"][0]
    assert h["event_nm"] == "시험합격" and h["to_state_nm"] == "유효"
    lst = c.post(f"{BASE}/query", json={"cond": {}}).json()
    assert lst["head"] is None and any(x["stamp_no"] == "T-S44" and "GTAW" in x["qual_text"] for x in lst["sheets"]["list"]["rows"])


def test_wpq_validation_and_no_delete(login_as, users, worker):  # 04 5.12: 파일★·결과·감독자 필수, WPQ 번호 중복, WPQ는 지우지 않는다
    c = login_as("s44_edit")
    key = new_welder(c, worker)
    head = open_(c, key)["head"]
    r = c.post(f"{BASE}/save", json={"head": head, "sheets": {"wpq": [wpq_row()]}})
    assert r.status_code == 422 and any(e["field"] == "attach_group_seq" for e in r.json()["errors"])  # 파일 없음
    g = upload(c)
    r = c.post(f"{BASE}/save", json={"head": {**head, "attach_group_seq": g}, "sheets": {"wpq": [wpq_row(witness=None)]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "witness"
    add_wpq(c, key)
    head = open_(c, key)["head"]
    r = c.post(f"{BASE}/save", json={"head": head, "sheets": {"wpq": [wpq_row()]}})
    assert r.status_code == 422 and any(e["field"] == "wpq_no" for e in r.json()["errors"])
    wid = open_(c, key)["sheets"]["wpq"]["rows"][0]["wpq_seq"]
    assert c.post(f"{BASE}/save", json={"head": head, "sheets": {"wpq": [{"_state": "D", "wpq_seq": wid}]}}).status_code in (403, 422)


def test_cancel_and_release_by_quality_manager(login_as, users, worker, db):  # 04 5.12 ③·7.6: [자격 취소]·[취소 해제]는 WD.QUAL.CANCEL(품질책임자), 사유★. 취소 뒤 영향 이음 Jump
    c, qa = login_as("s44_edit"), login_as("s44_qa")
    key = new_welder(c, worker)
    add_wpq(c, key)
    wid = open_(c, key)["sheets"]["wpq"]["rows"][0]["wpq_seq"]
    assert act(c, "cancel", key, [{"wpq_seq": wid}], {"reason": "사유"}).status_code == 403  # 용접관리는 취소 못 한다
    assert c.post(f"{BASE}/jump/to_trace", json={"rows": [key]}).status_code == 422  # 취소한 자격이 없으면 켜지지 않는다
    assert act(qa, "cancel", key, [{"wpq_seq": wid}], {"reason": " "}).status_code == 422
    assert act(qa, "cancel", key, [], {"reason": "사유"}).status_code == 422
    r = act(qa, "cancel", key, [{"wpq_seq": wid}], {"reason": "같은 프로세스 이음 불합격 연속 3건"})
    assert r.status_code == 200, r.text
    o = open_(qa, key)
    assert o["sheets"]["state"]["rows"][0]["qual_state_nm"] == "취소" and o["sheets"]["wpq"]["rows"][0]["status_nm"] == "취소"
    assert o["sheets"]["wpq"]["rows"][0]["cancel_reason"].startswith("같은 프로세스")
    assert act(qa, "cancel", key, [{"wpq_seq": wid}], {"reason": "또"}).status_code == 409
    j = qa.post(f"{BASE}/jump/to_trace", json={"rows": [key]})
    assert j.status_code == 200, j.text
    cond = j.json()["cond"]
    assert cond["start_kind"] == "용접사" and cond["process"] == core.code("4501", "GTAW") and cond["date_from"] == TEST_DATE.isoformat()
    assert act(c, "release", key, [{"wpq_seq": wid}], {"reason": "x"}).status_code == 403
    assert act(qa, "release", key, [{"wpq_seq": wid}], {"reason": "잘못 취소"}).status_code == 200
    assert open_(qa, key)["sheets"]["wpq"]["rows"][0]["status_nm"] == "유효"
    with db() as s:
        events = [core.code_name(h.event) for h in s.scalars(select(WdQualHist).order_by(WdQualHist.hist_seq))]
        assert events[-2:] == ["취소", "취소해제"]


def test_stop_use_rejudge_card_retest_plan(login_as, users, worker):  # 04 5.12 ⑤: [정지]는 자격 기록을 그대로 둔다. [자격 다시 판정], [자격카드 출력], 재시험 예정일(판정에 쓰지 않는다)
    c = login_as("s44_edit")
    key = new_welder(c, worker)
    add_wpq(c, key)
    assert act(c, "stop", key).status_code == 200 and open_(c, key)["head"]["status_nm"] == "정지"
    assert act(c, "stop", key).status_code == 409
    assert act(c, "use", key).status_code == 200 and open_(c, key)["head"]["status_nm"] == "사용"
    r = act(c, "rejudge", key)
    assert r.status_code == 200 and "1개 프로세스" in r.json()["message"]
    card = act(c, "card", key).json()
    assert card["show"][0]["value"].startswith("T-S44") and "유효" in card["show"][1]["value"]
    add = act(c, "wpq_add").json()
    assert add["rows"]["wpq"][0]["_state"] == "A"
    o = open_(c, key)
    st = o["sheets"]["state"]["rows"][0]
    st["_state"] = "U"
    st["retest_plan_date"] = "2027-01-25"
    r = c.post(f"{BASE}/save", json={"head": o["head"], "sheets": {"state": [st]}})
    assert r.status_code == 200, r.text
    o = open_(c, key)
    assert o["sheets"]["state"]["rows"][0]["retest_plan_date"] == "2027-01-25" and o["sheets"]["state"]["rows"][0]["qual_state_nm"] == "유효"


def test_data_scope_and_filters(login_as, users, worker, make_worker, make_plant, db):  # 04 8.3: 공장 데이터 권한. 조회조건(프로세스·자격 상태·스탬프)
    c = login_as("s44_edit")
    key = new_welder(c, worker)
    add_wpq(c, key)
    from mes.modules.sy.seed.s120_groups import add_data_auth

    tp1 = make_plant("TP1")
    with db() as s:
        add_data_auth(s, "공장", worker_seq=users["far"].worker_seq, plant_seq=tp1, read=True, write=True)  # 작업자 행이 있으면 그 행만(8.3절)
    far = login_as("s44_far")  # TP1만 읽는다: P1 용접사는 보이지 않는다
    assert far.post(f"{BASE}/query", json={"cond": {}, "key": key}).status_code == 403
    assert far.post(f"{BASE}/save", json={"head": {"_state": "A", "worker_seq": make_worker("TS44-9", plant="P1"), "stamp_no": "T-S47"}, "sheets": {}}).status_code == 403
    assert not [x for x in far.post(f"{BASE}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"] if x["stamp_no"] == "T-S44"]
    with_plant = lambda **kw: c.post(f"{BASE}/query", json={"cond": kw}).json()["sheets"]["list"]["rows"]  # noqa: E731
    assert [x["stamp_no"] for x in with_plant(stamp_no="S44")] == ["T-S44"]
    assert with_plant(stamp_no="S44", process=core.code("4501", "GTAW")) and not with_plant(stamp_no="S44", process=core.code("4501", "SMAW"))
    assert with_plant(stamp_no="S44", qual_state=core.code("4503", "유효")) and not with_plant(stamp_no="S44", qual_state=core.code("4503", "만료"))
    assert with_plant(stamp_no="S44", kind="internal") and not with_plant(stamp_no="S44", kind="external")
    assert with_plant(stamp_no="S44", status=core.code("4517", "사용")) and not with_plant(stamp_no="S44", status=core.code("4517", "정지"))


def test_wpq_sheet_grade_release_columns_and_head(login_as, users, worker, db):  # 5.12: 머리 사번·성명, WPQ 시트의 등급과 취소 해제 한 사람·일·사유, 등급 열람 상한(8.3), Jump 기간 시작 = 마지막 유효 시험일(7.6)
    from mes.modules.sy.seed.s120_groups import add_data_auth

    c, qa = login_as("s44_edit"), login_as("s44_qa")
    key = new_welder(c, worker)
    add_wpq(c, key)
    add_wpq(c, key, wpq_no="WQ-S44-GT-02", result=core.code("6034", "불합격"), test_date=(TEST_DATE + timedelta(days=3)).isoformat())
    o = open_(c, key)
    assert o["head"]["emp_no"] == "TS44-1" and o["head"]["worker_name"] == "시험용접사"
    rows = {r["wpq_no"]: r for r in o["sheets"]["wpq"]["rows"]}
    assert rows["WQ-S44-GT-01"]["sec_grade_nm"] == "사내" and rows["WQ-S44-GT-02"]["status_nm"] == "불합격"
    wid = rows["WQ-S44-GT-01"]["wpq_seq"]
    assert act(qa, "cancel", key, [{"wpq_seq": wid}], {"reason": "품질 사유"}).status_code == 200
    cond = qa.post(f"{BASE}/jump/to_trace", json={"rows": [key]}).json()["cond"]
    assert cond["date_from"] == TEST_DATE.isoformat()  # 나중의 불합격 시험일(+3일)이 아니라 마지막 유효(합격) 시험일
    assert act(qa, "release", key, [{"wpq_seq": wid}], {"reason": "잘못 취소"}).status_code == 200
    r = {x["wpq_no"]: x for x in open_(qa, key)["sheets"]["wpq"]["rows"]}["WQ-S44-GT-01"]
    assert r["cancel_released_by_nm"] and r["cancel_released_at"] and r["cancel_release_reason"] == "잘못 취소"
    with db() as s:  # 열람 상한이 공개인 사람에게는 사내 WPQ 행이 가려진다
        add_data_auth(s, "등급", worker_seq=users["edit"].worker_seq, max_grade="공개")
    assert open_(c, key)["sheets"]["wpq"]["rows"] == []
    w = c.post(f"{BASE}/save", json={"head": open_(c, key)["head"], "sheets": {"wpq": [wpq_row(wpq_no="WQ-S44-GT-09", sec_grade=core.code("1511", "사내"))]}})
    assert w.status_code == 403


def test_cancel_release_only_this_welders_wpq(login_as, users, worker, make_worker, admin, db):  # 처리 입구 대조: 요청 행의 WPQ가 고른 용접사의 것인지, 열람 상한 이하인지
    from mes.modules.sy.seed.s120_groups import add_data_auth

    c, qa = login_as("s44_edit"), login_as("s44_qa")
    key = new_welder(c, worker)
    add_wpq(c, key)
    mine = open_(c, key)["sheets"]["wpq"]["rows"][0]["wpq_seq"]
    other_key = new_welder(admin, make_worker("TS44-2", plant="TP1"), stamp="T-S44B")  # 쓰기 범위 밖(다른 공장) 용접사
    add_wpq(admin, other_key, wpq_no="WQ-S44-GT-77")
    theirs = open_(admin, other_key)["sheets"]["wpq"]["rows"][0]["wpq_seq"]
    # 내 공장 용접사를 키로 대고 남의 WPQ를 행으로 보내면 거절(이전에는 200으로 남의 자격이 취소됐다)
    r = act(qa, "cancel", key, [{"wpq_seq": theirs}], {"reason": "x"})
    assert r.status_code == 422, r.text
    with db() as s:
        assert core.code_name(s.get(WdWpq, theirs).status, session=s) == "유효"
    assert act(admin, "cancel", other_key, [{"wpq_seq": theirs}], {"reason": "정상"}).status_code == 200
    assert act(qa, "release", key, [{"wpq_seq": theirs}], {"reason": "x"}).status_code == 422
    with db() as s:
        assert core.code_name(s.get(WdWpq, theirs).status, session=s) == "취소"
    # 열람 상한을 넘는 WPQ는 취소·해제할 수 없다
    with db() as s:
        add_data_auth(s, "등급", worker_seq=users["qa"].worker_seq, max_grade="공개")
    assert act(qa, "cancel", key, [{"wpq_seq": mine}], {"reason": "x"}).status_code == 403
    with db() as s:
        assert core.code_name(s.get(WdWpq, mine).status, session=s) == "유효"
    # 정상 요청(상한 이내, 내 용접사의 WPQ)은 그대로 된다
    with db() as s:
        add_data_auth(s, "등급", worker_seq=users["qa"].worker_seq, max_grade="대외비")
    assert act(qa, "cancel", key, [{"wpq_seq": mine}], {"reason": "정상"}).status_code == 200
