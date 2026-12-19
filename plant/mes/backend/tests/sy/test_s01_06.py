"""01-06 POP단말등록 (01 5.6절, 4.5절 단말 상태, 7.4절 정지·폐기·작업반 변경, 8.2절 `SY.TERM.ENROLL`)."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.md.models import MdCrew, MdPlant
from mes.modules.sy.models import SyAccountChangeLog, SyPopSession, SyPopTerminal

P = "/api/v1/mes/sy/01-06"


def _p1(db):
    with db() as s:
        return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq


def _crew(db, cd):
    with db() as s:
        return s.scalars(select(MdCrew).where(MdCrew.crew_cd == cd)).one().crew_seq


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["term"]["rows"]


def _row(c, plant, term_no):
    return [r for r in _q(c, plant) if r["term_no"] == term_no][0]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"term": rows}})


def _act(c, action, rows):
    return c.post(f"{P}/actions/{action}", json={"rows": rows})


def _kinds(db, term_seq):
    with db() as s:
        return [(code_name(l.work_kind), l.detail) for l in s.scalars(select(SyAccountChangeLog).where(
            SyAccountChangeLog.target_kind == "단말", SyAccountChangeLog.target_seq == term_seq).order_by(SyAccountChangeLog.log_seq))]


def _open(db, term_seq):
    with db() as s:
        return list(s.scalars(select(SyPopSession).where(SyPopSession.term_seq == term_seq, SyPopSession.ended_at.is_(None))))


def test_def(admin):  # 01 5.6 버튼·조회조건·시트 열(항목명 글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [a["label"] for a in d["actions"]] == ["등록 코드 발급", "정지", "정지 해제", "폐기"]
    assert [f["label"] for f in d["cond"]] == ["공장", "작업반", "상태"] and d["cond"][0]["required"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols[:13] == ["단말번호", "단말명", "작업반", "위치", "상태", "IP 대역", "등록 코드 유효시각", "단말 키 발급일시",
                         "단말 키 만료일", "마지막 접속", "마지막 IP", "라벨 프린터", "비고"]
    ro = {f["name"] for f in d["sheets"][0]["columns"] if f.get("readonly")}
    assert {"term_no", "status", "enroll_expires_at", "key_issued_at", "key_expires_at", "last_seen_at", "last_ip"} <= ro


def test_query_seed_terminals(admin, db):  # 01 3.6·7.16 시연 단말 POP-P1-001~011
    rows = _q(admin, _p1(db))
    nos = [r["term_no"] for r in rows]
    assert "POP-P1-001" in nos and "POP-P1-011" in nos
    r = rows[nos.index("POP-P1-001")]
    assert r["crew_cd"] and r["status_nm"] == "사용" and r["key_expires_at"] == "2027-10-31"
    only = _q(admin, _p1(db), crew_seq=_crew(db, "WC150-A"))
    assert only and all(x["crew_seq"] == _crew(db, "WC150-A") for x in only)


def test_new_numbering_and_log(admin, db):  # 01 5.6 단말번호 저장 때 채번(SY_TERM), 3.3 POP-(C)-(B), 등록대기, 단말등록
    p1 = _p1(db)
    r = _save(admin, [{"_state": "A", "plant_seq": p1, "term_name": "시험 단말 A", "crew_seq": _crew(db, "WC150-A"),
                       "location": "A동", "ip_cidr": "10.1.2.0/24"}])
    assert r.status_code == 200, r.text
    new = [x for x in _q(admin, p1) if x["term_name"] == "시험 단말 A"][0]
    assert re.fullmatch(r"POP-P1-\d{3}", new["term_no"]) and new["term_no"] > "POP-P1-011"
    assert new["status_nm"] == "등록대기" and new["ip_cidr"] == "10.1.2.0/24"
    assert [k for k, _ in _kinds(db, new["term_seq"])] == ["단말등록"]


def test_save_checks(admin, db):  # 01 5.6 단말명★·작업반★(그 공장)·IP 대역(CIDR)
    p1 = _p1(db)
    with db() as s:
        other = s.scalars(select(MdCrew).where(MdCrew.plant_seq != p1)).first()
    r = _save(admin, [{"_state": "A", "plant_seq": p1, "term_name": "", "crew_seq": _crew(db, "WC150-A")}])
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"term_name"}
    rows = [{"_state": "A", "plant_seq": p1, "term_name": "x", "crew_seq": _crew(db, "WC150-A"), "ip_cidr": "nope"}]
    if other is not None:
        rows.append({"_state": "A", "plant_seq": p1, "term_name": "y", "crew_seq": other.crew_seq})
    r = _save(admin, rows)
    assert r.status_code == 422
    fields = {e["field"] for e in r.json()["errors"]}
    assert "ip_cidr" in fields and (other is None or "crew_seq" in fields)


def test_crew_change_ends_sessions(admin, db, pop_terminal, pop_login):  # 01 5.6·7.4 작업반을 바꾸면 세션 종료(단말정지)
    c = pop_terminal("WC150-A")
    pop_login("190027", client=c)
    assert _open(db, c.term_seq)
    row = _row(admin, c.plant_seq, c.term_no)
    r = _save(admin, [{**row, "_state": "U", "crew_seq": _crew(db, "WC151-A")}])
    assert r.status_code == 200 and "세션 1개" in r.json()["message"]
    assert not _open(db, c.term_seq)
    with db() as s:
        assert s.get(SyPopTerminal, c.term_seq).crew_seq == _crew(db, "WC151-A")
        sess = s.scalars(select(SyPopSession).where(SyPopSession.term_seq == c.term_seq)).one()
        assert code_name(sess.end_kind) == "단말정지"
    assert c.get("/api/v1/pop/terminal").json()["crew"]["crew_cd"] == "WC151-A"


def test_delete_row_rules(admin, db, pop_terminal):  # 01 5.6 행삭제는 등록대기이고 접속 기록이 없을 때만
    p1 = _p1(db)
    _save(admin, [{"_state": "A", "plant_seq": p1, "term_name": "지울 단말", "crew_seq": _crew(db, "WC150-A")}])
    row = [x for x in _q(admin, p1) if x["term_name"] == "지울 단말"][0]
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 200
    assert not [x for x in _q(admin, p1) if x["term_name"] == "지울 단말"]
    used = _row(admin, p1, "POP-P1-001")
    assert _save(admin, [{**used, "_state": "D"}]).status_code == 409


def test_enroll_code_action_shows_once(admin, app, db):  # 01 5.6 [등록 코드 발급]: 8자, 한 번 보이기(show), 해시만
    p1 = _p1(db)
    _save(admin, [{"_state": "A", "plant_seq": p1, "term_name": "등록 시험", "crew_seq": _crew(db, "WC150-A")}])
    row = [x for x in _q(admin, p1) if x["term_name"] == "등록 시험"][0]
    r = _act(admin, "enroll_code", [row])
    assert r.status_code == 200, r.text
    shown = r.json()["show"]
    raw = shown[0]["value"]
    assert len(raw) == 8 and shown[0]["copy"] is True and "result" not in r.json()
    again = [x for x in _q(admin, p1) if x["term_name"] == "등록 시험"][0]
    assert again["enroll_expires_at"] and raw not in str(again)
    k = TestClient(app)
    assert k.post("/api/v1/pop/terminal/enroll", json={"code": raw}).status_code == 200
    assert [x for x in _q(admin, p1) if x["term_name"] == "등록 시험"][0]["status_nm"] == "사용"
    assert all(raw not in d for _, d in _kinds(db, row["term_seq"]))


def test_stop_resume_discard(admin, db, pop_terminal, pop_login):  # 01 4.5·5.6 정지(세션 종료)·정지 해제·폐기(되돌릴 수 없음)
    c = pop_terminal("WC150-A")
    pop_login("190027", client=c)
    row = _row(admin, c.plant_seq, c.term_no)
    assert _act(admin, "stop", [row]).status_code == 200
    assert not _open(db, c.term_seq)
    assert c.get("/api/v1/pop/terminal").json()["code"] == "term_stopped"
    assert _act(admin, "enroll_code", [row]).status_code == 409  # 정지 단말에는 발급하지 않는다
    r = _act(admin, "resume", [row])
    assert r.status_code == 200 and "사용" in r.json()["message"]
    assert c.get("/api/v1/pop/terminal").status_code == 200
    assert _act(admin, "discard", [row]).status_code == 200
    assert c.get("/api/v1/pop/terminal").json()["code"] == "term_unknown"  # 단말 키 무효
    with db() as s:
        t = s.get(SyPopTerminal, c.term_seq)
        assert code_name(t.status) == "폐기" and t.term_key_hash is None
    assert _act(admin, "resume", [row]).status_code == 409
    assert _save(admin, [{**_row(admin, c.plant_seq, c.term_no), "_state": "U", "remark": "x"}]).status_code == 409
    kinds = [k for k, _ in _kinds(db, c.term_seq)]
    assert kinds.count("단말정지") == 3


def test_actions_need_function(make_user, login_as, db):  # 01 8.2 SY.TERM.ENROLL(SYSADMIN)
    make_user("t06_prod", groups=["PRODCTL"], plant="P1")
    c = login_as("t06_prod")
    row = {"term_seq": 1}
    for a in ("enroll_code", "stop", "resume", "discard"):
        assert _act(c, a, [row]).status_code == 403, a
