"""04-06 연속성기록 화면 (MES 04 5.14절, 7.5절): 조회, 수동 기록 추가(저장), 승인·반려·정정, 권한(FOREMAN RW 예외, 기능 권한, 공장)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from plant_common import clock

from mes import core
from mes.modules.wd import qual_services as qs

from ..md.docs_util import pdf
from ..wo.helpers import p1
from .helpers import add_log, add_wpq, make_welder

BASE = "/api/v1/mes/wd/04-06"
TODAY = clock.today()


@pytest.fixture()
def users(make_user):
    return {"a": make_user("s46_a", groups=["WELDENG"], plant="P1"), "b": make_user("s46_b", groups=["WELDENG"], plant="P1"),
            "fore": make_user("s46_fore", groups=["FOREMAN"], plant="P1"), "view": make_user("s46_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s46_none", plant="P1")}


@pytest.fixture()
def scene(db, make_worker):
    wk = make_worker("TS46-1", plant="P1", name="기록용접사")
    with db() as s:
        w = make_welder(s, wk, "T-46A")
        add_wpq(s, w, "GTAW", TODAY - timedelta(days=60))
        add_log(s, w, "GTAW", TODAY - timedelta(days=40), first_joint_no="J-1", last_joint_no="J-9", wo_nos="W1", pass_count=4)
        qs.qual_refresh(w.welder_seq, "GTAW", session=s)
        return {"plant": p1(s).plant_seq, "welder": w.welder_seq, "gtaw": core.code("4501", "GTAW")}


def upload(c):
    r = c.post("/api/v1/mes/sy/attach?program_id=04-06", data={"sec_grade": "2", "data_origin": "1"}, files={"file": ("work.pdf", pdf())})
    assert r.status_code == 200, r.text
    return r.json()["group_seq"]


def add(c, scene, group=None, **kw):
    head = {"_state": "A", "welder_seq": scene["welder"], "process": scene["gtaw"], "used_date": (TODAY - timedelta(days=5)).isoformat(),
            "place_text": "3공장 보일러 수리 현장", "supervisor": "홍감독(외주사)", "attach_group_seq": group if group is not None else upload(c)}
    head.update(kw)
    return c.post(f"{BASE}/save", json={"head": head, "sheets": {}})


def rows(c, scene, **cond):
    r = c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"], "welder_seq": scene["welder"], **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["logs"]["rows"]


def act(c, name, log_seqs, **params):
    return c.post(f"{BASE}/actions/{name}", json={"rows": [{"log_seq": x} for x in log_seqs], "params": params})


def test_definition(login_as, users):  # 04 5.14 버튼·조회조건·시트 열, FOREMAN RW 예외(8.1절)
    d = login_as("s46_a").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "연속성기록" and d["attach"] is True and d["cond"][0]["name"] == "plant_seq"
    assert {a["id"] for a in d["actions"]} == {"approve", "reject", "correct"}
    assert [f["label"] for f in d["cond"]] == ["공장", "용접사", "프로세스", "사용일 부터", "사용일 까지", "출처", "승인상태", "승인 대기만"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols[:4] == ["사용일", "스탬프", "성명", "프로세스"] and "승인상태" in cols and "정정 사유" in cols and "이음번호(처음·마지막)" in cols
    f = login_as("s46_fore").get(f"{BASE}/def")
    assert f.status_code == 200 and "save" in f.json()["def"]["buttons"] and not f.json()["def"]["actions"]  # 반장은 RW지만 승인 기능은 없다
    v = login_as("s46_view").get(f"{BASE}/def").json()["def"]
    assert "save" not in v["buttons"]
    assert login_as("s46_none").get(f"{BASE}/def").status_code == 403


def test_auto_rows_from_welding_and_test(login_as, users, scene):  # 5.14 ①: 용접기록·자격시험 출처 행은 자동으로 생기고 승인. 패스 수·이음번호·작업지시
    r = rows(login_as("s46_view"), scene)
    by = {x["src_kind_nm"]: x for x in r}
    assert set(by) == {"용접기록", "자격시험"} and all(x["approval_nm"] == "승인" for x in r)
    w = by["용접기록"]
    assert w["pass_count"] == 4 and w["joint_text"] == "J-1 ~ J-9" and w["wo_nos"] == "W1" and w["stamp_no"] == "T-46A" and w["worker_name"] == "기록용접사"
    assert [x["src_kind_nm"] for x in rows(login_as("s46_view"), scene, src_kind=core.code("4506", "자격시험"))] == ["자격시험"]


def test_manual_add_approve_flow(login_as, users, scene):  # 5.14 ②③④·7.5: 수동 기록은 대기, 승인 전에는 판정에 안 들어가고, 승인(다른 사람)하면 만료일이 늘어난다
    a, b = login_as("s46_a"), login_as("s46_b")
    r = add(a, scene)
    assert r.status_code == 200, r.text
    log = r.json()["key"]["log_seq"]
    h = a.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"]}, "key": {"log_seq": log}}).json()["head"]
    assert h["approval_nm"] == "대기" and h["place_text"] == "3공장 보일러 수리 현장" and h["welder_cd"] == "T-46A" and h["attach_group_seq"]
    pend = rows(a, scene, pending_only=True)
    assert [x["log_seq"] for x in pend] == [log] and pend[0]["evidence_count"] == 1 and pend[0]["entered_by_nm"]
    assert act(a, "approve", [log]).status_code == 403  # 넣은 사람
    def expire():
        r = a.post("/api/v1/mes/wd/04-05/query", json={"cond": {"plant_seq": scene["plant"]}}).json()["sheets"]["status"]["rows"]
        return next(x for x in r if x["stamp_no"] == "T-46A")["expire_date"]

    before = expire()
    assert act(b, "approve", [log]).status_code == 200
    assert expire() == qs.add_months(TODAY - timedelta(days=5), 6).isoformat() and expire() > before  # 승인하면 사슬이 이어져 만료일이 늘어난다
    done = rows(a, scene, src_kind=core.code("4506", "수동기록"))[0]
    assert done["approval_nm"] == "승인" and done["approved_by_nm"] and not rows(a, scene, pending_only=True)
    assert act(b, "approve", [log]).status_code == 409
    assert act(b, "correct", [log], reason=" ").status_code == 422
    assert act(b, "correct", [log], reason="날짜 오입력").status_code == 200
    fixed = rows(a, scene, src_kind=core.code("4506", "수동기록"))[0]
    assert fixed["is_corrected"] is True and fixed["correct_reason"] == "날짜 오입력"


def test_reject(login_as, users, scene):  # 5.14·7.5 반려: 사유★. 반려된 기록은 판정에 들어가지 않는다
    a, b = login_as("s46_a"), login_as("s46_b")
    log = add(a, scene).json()["key"]["log_seq"]
    assert act(b, "reject", [log], reason="").status_code == 422
    assert act(b, "reject", [log], reason="증빙 불충분").status_code == 200
    row = rows(a, scene, src_kind=core.code("4506", "수동기록"))[0]
    assert row["approval_nm"] == "반려" and row["reject_reason"] == "증빙 불충분"
    assert act(b, "approve", [log]).status_code == 409


def test_add_validation_and_permissions(login_as, users, scene):  # 7.5: 필수 항목(증빙★), 사용일 범위, 기능 권한(반장은 명단 밖 용접사 불가, 읽기 전용은 403)
    a = login_as("s46_a")
    g = upload(a)
    r = add(a, scene, group=g, place_text="")
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"place_text"}
    r = a.post(f"{BASE}/save", json={"head": {"_state": "A", "welder_seq": scene["welder"], "process": scene["gtaw"],
                                             "used_date": (TODAY - timedelta(days=5)).isoformat(), "place_text": "x", "supervisor": "y"}, "sheets": {}})
    assert r.status_code == 422 and any(e["field"] == "attach_group_seq" for e in r.json()["errors"])
    assert add(a, scene, group=g, used_date=(TODAY + timedelta(days=1)).isoformat()).status_code == 422
    assert add(a, scene, group=g, used_date=(TODAY - timedelta(days=45)).isoformat()).status_code == 422  # wd.manual_log_days(30일)
    assert a.post(f"{BASE}/save", json={"head": {"log_seq": 1, "welder_seq": scene["welder"]}, "sheets": {}}).status_code == 422  # 저장된 기록은 고치지 않는다
    assert add(login_as("s46_fore"), scene, group=g).status_code == 403  # 반장이지만 명단 밖(이 사용자는 반장이 아니다)
    assert add(login_as("s46_view"), scene, group=g).status_code == 403
    assert act(login_as("s46_fore"), "approve", [1]).status_code == 403


def test_plant_scope(login_as, users, scene, make_plant, db):  # 8.3 공장 데이터 권한
    from mes.modules.sy.seed.s120_groups import add_data_auth

    tp1 = make_plant("TP1")
    with db() as s:
        add_data_auth(s, "공장", worker_seq=users["view"].worker_seq, plant_seq=tp1, read=True)
    v = login_as("s46_view")
    assert v.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"]}}).status_code == 403


def test_approver_can_open_evidence(login_as, users, scene):  # 7.5: 넣은 사람이 아닌 승인자(·읽기 권한자)도 증빙 첨부를 열 수 있다(01 첨부 API가 `evidence_attach_group_seq`를 문서 칸으로 찾는다)
    a, b, v = login_as("s46_a"), login_as("s46_b"), login_as("s46_view")
    log = add(a, scene).json()["key"]["log_seq"]
    group = a.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"]}, "key": {"log_seq": log}}).json()["head"]["attach_group_seq"]
    for who in (b, v):
        r = who.get(f"/api/v1/mes/sy/attach/{group}?program_id=04-06")
        assert r.status_code == 200, r.text
        rowsx = r.json()["rows"]
        assert len(rowsx) == 1 and rowsx[0]["name"] == "work.pdf"
        g = who.get(f"/api/v1/mes/sy/attach/{group}/{rowsx[0]['serl']}?program_id=04-06")
        assert g.status_code == 200, g.text
    assert login_as("s46_none").get(f"/api/v1/mes/sy/attach/{group}?program_id=04-06").status_code == 403
