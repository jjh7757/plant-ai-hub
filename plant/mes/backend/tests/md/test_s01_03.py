"""01-03 작업반등록 (01 5.3절, 7.2절)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdCrew, MdCrewMember
from mes.modules.sy.models import SyAccountChangeLog, SyPopLoginLog, SyPopTerminal

from .helpers import (
    err_fields, grant_plants, make_crew, make_term, make_wc, only, open_session, prodctl, session_row,
)

P = "/api/v1/mes/md/01-03"


def _list(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["crew"]["rows"]


def _open(c, plant, crew_seq):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"crew_seq": crew_seq}, "from": "crew"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, crews=(), members=(), head=None):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"crew": list(crews), "member": list(members)}})


def _new_crew(plant, wc, cd, **kw):
    return {"_state": "A", "plant_seq": plant, "crew_cd": cd, "crew_name": kw.pop("name", f"시험반 {cd}"), "wc_seq": wc, **kw}


def _env(make_user, login_as, db, make_plant, **kw):
    c, u = prodctl(make_user, login_as, db, make_plant, **kw)
    tp1 = make_plant("TP1")
    return c, u, tp1, make_wc(db, tp1, "TWC03")


def _crew(c, plant, cd):
    rows = [r for r in _list(c, plant, include_unused=True) if r["crew_cd"] == cd]
    assert rows, cd
    return rows[0]


def test_def(make_user, login_as, db, make_plant):  # 01 5.3: 버튼·조회조건·왼쪽 시트·탭 (항목명 글자 그대로)
    c, _ = prodctl(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [f["label"] for f in d["cond"]] == ["공장", "워크센터", "사용 안 함 포함"] and d["cond"][0]["required"] is True
    assert d["layout"]["left"] == ["crew"]
    sheets = {sh["id"]: sh for sh in d["sheets"]}
    assert [f["label"] for f in sheets["crew"]["columns"] if not f.get("hidden")][:10] == [
        "작업반코드", "작업반명", "워크센터", "반장", "투입유형", "산출유형", "순서", "사용여부", "단말 수", "최종작업자"]
    assert [f["label"] for f in sheets["member"]["columns"]] == [
        "작업자", "사번", "고용형태", "소속업체", "주 작업반", "시작일", "종료일", "비고"]
    assert [t["label"] for t in d["tabs"]] == ["작업반 명단", "단말"]
    assert [f["label"] for f in sheets["term"]["columns"] if not f.get("hidden")] == ["단말번호", "단말명", "위치", "상태"]
    assert [j["label"] for j in d["jumps"]] == ["POP단말등록", "조업시간등록"]
    ro = {f["label"]: f.get("readonly", False) for f in sheets["crew"]["columns"]}
    assert ro["투입유형"] and ro["단말 수"] and not ro["작업반명"]
    assert sheets["term"]["editable"] is False


def test_cond_plant_required(admin):  # 01 5.3 조회조건 공장★
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and ("cond", None, "plant_seq") in err_fields(r)


def test_query_seed_and_open(admin, db):  # 시연 자료(3.6절): P1에 작업반 10개, WC150-A는 명단 둘·단말 둘
    from mes.modules.md.models import MdPlant

    with db() as s:
        p1 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq
    rows = _list(admin, p1)
    assert len(rows) == 10
    w150 = [r for r in rows if r["crew_cd"] == "WC150-A"][0]
    assert w150["wc_cd"] == "WC150" and w150["term_count"] == 2 and w150["leader_worker_nm"] == "박서준"
    assert w150["input_kind_nm"] == "작업지시" and w150["output_kind_nm"] == "단품"
    d = _open(admin, p1, w150["crew_seq"])
    assert d["head"]["crew_seq"] == w150["crew_seq"]
    assert sorted(m["emp_no"] for m in d["sheets"]["member"]["rows"]) == ["190027", "X250031"]
    assert [t["term_no"] for t in d["sheets"]["term"]["rows"]] == ["POP-P1-005", "POP-P1-006"]
    assert [r["crew_cd"] for r in _list(admin, p1, wc_seq=w150["wc_seq"])] == ["WC150-A"]


def test_72_plant_scope(make_user, login_as, db, make_plant):  # 01 7.2: 조회조건의 공장은 읽기 공장만, 저장은 쓰기 공장만
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    u = make_user("tc03r", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tc03r")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 200
    wc = make_wc(db, tp1, "TWC03R")
    resp = _save(c, [_new_crew(tp1, wc, "TC-R")])  # 읽기만 있는 공장에는 저장할 수 없다
    assert resp.status_code == 403
    k = make_crew(db, tp1, wc, "TC-R2")  # 있는 작업반도 못 고친다
    row = _crew(c, tp1, "TC-R2")
    assert _save(c, [{**row, "_state": "U", "crew_name": "바꿈"}]).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}, "key": {"crew_seq": k}}).status_code == 200
    make_crew(db, tp2, make_wc(db, tp2, "TWC03X"), "TC-X")
    other = [c_.crew_seq for c_ in _all_crews(db) if c_.crew_cd == "TC-X"][0]
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}, "key": {"crew_seq": other}}).status_code == 403


def _all_crews(db):
    with db() as s:
        rows = list(s.scalars(select(MdCrew)))
        s.expunge_all()
        return rows


def test_create_crew_defaults_and_rules(make_user, login_as, db, make_plant):  # 01 5.3: 투입유형 작업지시, 산출유형 기본 단품
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    resp = _save(c, [_new_crew(tp1, wc, "TC-01", sort_order=5)])
    assert resp.status_code == 200, resp.text
    r = _crew(c, tp1, "TC-01")
    assert r["input_kind_nm"] == "작업지시" and r["output_kind_nm"] == "단품" and r["use_yn"] is True and r["sort_order"] == 5
    assert r["wc_cd"] == "TWC03" and r["term_count"] == 0 and r["updated_at"]
    fifo = code("1534", "선입선출")
    assert _save(c, [_new_crew(tp1, wc, "TC-02", output_kind=fifo)]).status_code == 200
    assert _crew(c, tp1, "TC-02")["output_kind_nm"] == "선입선출"


def test_crew_code_format_and_unique_in_plant(make_user, login_as, db, make_plant):  # 01 5.3 작업반코드: 공장 안에서 유일, 영문·숫자·- 20자
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant, rw=("TP1", "TP2"))
    tp2 = make_plant("TP2")
    wc2 = make_wc(db, tp2, "TWC03B")
    assert _save(c, [_new_crew(tp1, wc, "TC-U1")]).status_code == 200
    for bad in ("TC U1", "한글반", "X" * 21, "TC_U1"):
        resp = _save(c, [_new_crew(tp1, wc, bad)])
        assert resp.status_code == 422 and ("crew", 0, "crew_cd") in err_fields(resp), bad
    resp = _save(c, [_new_crew(tp1, wc, "TC-U1")])
    assert resp.status_code == 422 and ("crew", 0, "crew_cd") in err_fields(resp)
    resp = _save(c, [_new_crew(tp1, wc, "TC-U2"), _new_crew(tp1, wc, "TC-U2")])  # 같은 저장 안의 중복
    assert resp.status_code == 422
    assert _save(c, [_new_crew(tp2, wc2, "TC-U1")]).status_code == 200  # 다른 공장에는 같은 코드가 있어도 된다


def test_workcenter_rules(make_user, login_as, db, make_plant):  # 01 5.3: 워크센터는 그 공장의 사용 중 워크센터, 저장 뒤 바꿀 수 없다
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant, rw=("TP1", "TP2"))
    tp2 = make_plant("TP2")
    wc_other = make_wc(db, tp2, "TWC03C")
    wc_off = make_wc(db, tp1, "TWC03D", use_yn=False)
    for bad, why in ((wc_other, "다른 공장"), (wc_off, "사용 안 함"), (999999, "없음")):
        resp = _save(c, [_new_crew(tp1, bad, "TC-W1")])
        assert resp.status_code == 422 and ("crew", 0, "wc_seq") in err_fields(resp), why
    assert _save(c, [_new_crew(tp1, wc, "TC-W1")]).status_code == 200
    row = _crew(c, tp1, "TC-W1")
    wc_new = make_wc(db, tp1, "TWC03E")
    resp = _save(c, [{**row, "_state": "U", "wc_seq": wc_new}])  # 저장 뒤 바꿀 수 없다
    assert resp.status_code == 422 and ("crew", 0, "wc_seq") in err_fields(resp)
    resp = _save(c, [{**row, "_state": "U", "crew_name": "이름만 바꿈", "sort_order": 9}])  # 같은 값을 다시 보내면 괜찮다
    assert resp.status_code == 200, resp.text
    r2 = _crew(c, tp1, "TC-W1")
    assert r2["crew_name"] == "이름만 바꿈" and r2["wc_cd"] == "TWC03"


def test_leader_warning_not_error(make_user, login_as, db, make_plant, make_worker):  # 01 5.3 반장은 명단에 있고 FOREMAN 그룹이어야 한다(아니면 경고)
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    w1 = make_worker("TW0301", plant="TP1", name="반장후보")
    resp = _save(c, [_new_crew(tp1, wc, "TC-L1", leader_worker_seq=w1)])
    assert resp.status_code == 200 and "경고" in resp.json()["message"]
    assert "명단에 없습니다" in resp.json()["message"] and "FOREMAN" in resp.json()["message"]
    assert _crew(c, tp1, "TC-L1")["leader_worker_nm"] == "반장후보"  # 저장은 된다
    # 명단에 넣고 FOREMAN 그룹이면 경고가 없다
    w2 = make_worker("TW0302", plant="TP1", groups=["FOREMAN"])
    assert _save(c, [_new_crew(tp1, wc, "TC-L2", leader_worker_seq=w2)]).status_code == 200
    k = _crew(c, tp1, "TC-L2")["crew_seq"]
    resp = _save(c, members=[{"_state": "A", "worker_seq": w2, "from_date": "2020-01-01", "is_primary": True}],
                 head={"crew_seq": k, "plant_seq": tp1})
    assert resp.status_code == 200 and "경고" not in resp.json()["message"], resp.text


def test_member_add_update_delete(make_user, login_as, db, make_plant, make_worker):  # 01 5.3 탭 [작업반 명단]
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    assert _save(c, [_new_crew(tp1, wc, "TC-M1")]).status_code == 200
    k = _crew(c, tp1, "TC-M1")["crew_seq"]
    head = {"crew_seq": k, "plant_seq": tp1}
    w = make_worker("TW0303", plant="TP1", name="명단작업자")
    resp = _save(c, members=[{"_state": "A", "worker_seq": w, "from_date": "2027-01-01", "is_primary": True, "remark": "처음"}],
                 head=head)
    assert resp.status_code == 200 and resp.json()["key"] == {"crew_seq": k}, resp.text
    row = _open(c, tp1, k)["sheets"]["member"]["rows"][0]
    assert row["emp_no"] == "TW0303" and row["worker_nm"] == "명단작업자" and row["employ_type_nm"] == "정규직"
    assert row["from_date"] == "2027-01-01" and row["to_date"] is None and row["is_primary"] is True
    resp = _save(c, members=[{**row, "_state": "U", "to_date": "2027-12-31", "remark": "종료"}], head=head)
    assert resp.status_code == 200, resp.text
    row = _open(c, tp1, k)["sheets"]["member"]["rows"][0]
    assert row["to_date"] == "2027-12-31" and row["remark"] == "종료"
    resp = _save(c, members=[{**row, "_state": "U", "to_date": "2026-12-31"}], head=head)  # 종료일 < 시작일
    assert resp.status_code == 422 and ("member", 0, "to_date") in err_fields(resp)
    assert _save(c, members=[{**row, "_state": "D"}], head=head).status_code == 200
    assert _open(c, tp1, k)["sheets"]["member"]["rows"] == []


def test_member_needs_crew_and_active_worker(make_user, login_as, db, make_plant, make_worker):  # 01 5.3·4.3: 재직 작업자만, 작업반을 먼저 고른다
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    w = make_worker("TW0304", plant="TP1")
    resp = _save(c, members=[{"_state": "A", "worker_seq": w, "from_date": "2027-01-01"}])  # 머리(작업반) 없음
    assert resp.status_code == 422 and ("member", 0, "worker_seq") in err_fields(resp)
    assert _save(c, [_new_crew(tp1, wc, "TC-M2")]).status_code == 200
    head = {"crew_seq": _crew(c, tp1, "TC-M2")["crew_seq"], "plant_seq": tp1}
    ret = make_worker("TW0305", plant="TP1", work_status="퇴직")
    resp = _save(c, members=[{"_state": "A", "worker_seq": ret, "from_date": "2027-01-01"}], head=head)
    assert resp.status_code == 422 and ("member", 0, "worker_seq") in err_fields(resp)
    ok = {"_state": "A", "worker_seq": w, "from_date": "2027-01-01"}
    assert _save(c, members=[ok], head=head).status_code == 200
    resp = _save(c, members=[ok], head=head)  # 같은 작업자·시작일
    assert resp.status_code == 422 and ("member", 0, "from_date") in err_fields(resp)


def test_one_primary_crew_per_day(make_user, login_as, db, make_plant, make_worker):  # 01 5.3: 작업자 한 사람은 같은 날 주 작업반이 하나
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    assert _save(c, [_new_crew(tp1, wc, "TC-P1"), _new_crew(tp1, wc, "TC-P2")]).status_code == 200
    k1, k2 = _crew(c, tp1, "TC-P1")["crew_seq"], _crew(c, tp1, "TC-P2")["crew_seq"]
    w = make_worker("TW0306", plant="TP1")
    h1, h2 = {"crew_seq": k1, "plant_seq": tp1}, {"crew_seq": k2, "plant_seq": tp1}
    first = {"_state": "A", "worker_seq": w, "from_date": "2027-01-01", "to_date": "2027-06-30", "is_primary": True}
    assert _save(c, members=[first], head=h1).status_code == 200
    # 다른 작업반에 기간이 겹치는 주 작업반 → 422
    clash = {"_state": "A", "worker_seq": w, "from_date": "2027-06-01", "to_date": "2027-06-30", "is_primary": True}
    resp = _save(c, members=[clash], head=h2)
    assert resp.status_code == 422 and ("member", 0, "is_primary") in err_fields(resp) and "TC-P1" in resp.json()["message"]
    # 주 작업반이 아니면 겹쳐도 된다(겸임), 기간이 겹치지 않으면 주 작업반이어도 된다
    assert _save(c, members=[{**clash, "is_primary": False}], head=h2).status_code == 200
    after = {"_state": "A", "worker_seq": w, "from_date": "2027-07-01", "is_primary": True}
    assert _save(c, members=[after], head=h2).status_code == 200
    # 겸임 행을 주 작업반으로 고치면 겹친다
    row = [m for m in _open(c, tp1, k2)["sheets"]["member"]["rows"] if m["from_date"] == "2027-06-01"][0]
    resp = _save(c, members=[{**row, "_state": "U", "is_primary": True}], head=h2)
    assert resp.status_code == 422 and ("member", 0, "is_primary") in err_fields(resp)
    # 같은 작업반 안에서 같은 작업자의 기간이 겹치는 것도 막는다
    resp = _save(c, members=[{"_state": "A", "worker_seq": w, "from_date": "2027-03-01", "is_primary": False}], head=h1)
    assert resp.status_code == 422 and ("member", 0, "from_date") in err_fields(resp)


def test_use_off_stops_terminals_and_sessions(make_user, login_as, db, make_plant, make_worker):  # 01 5.3: 끄면 그 작업반 단말이 정지된다
    c, u, tp1, wc = _env(make_user, login_as, db, make_plant)
    k = make_crew(db, tp1, wc, "TC-S1")
    t_on, t_wait = make_term(db, tp1, k, "POP-TP1-931"), make_term(db, tp1, k, "POP-TP1-932", "등록대기")
    w = make_worker("TW0307", plant="TP1")
    tok = open_session(db, t_on, w)
    with db() as s:  # 로그인 기록(로그아웃 칸은 비어 있다)
        s.add(SyPopLoginLog(attempt_at=clock.now(), term_seq=t_on, worker_seq=w, input_emp_no="TW0307",
                            result=code("1503", "성공", session=s), other_crew=False, client_ip="127.0.0.1", pop_session_hash=tok))
    row = _crew(c, tp1, "TC-S1")
    resp = _save(c, [{**row, "_state": "U", "use_yn": False}])
    assert resp.status_code == 200 and "단말 1대" in resp.json()["message"], resp.text
    with db() as s:
        assert code_name(s.get(SyPopTerminal, t_on).status) == "정지"
        assert code_name(s.get(SyPopTerminal, t_wait).status) == "등록대기"  # 사용 중인 단말만 정지
        logs = [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == t_on))
                if code_name(l.work_kind) == "단말정지"]
        assert logs and logs[0].actor_user_seq == u.user_seq
    assert code_name(session_row(db, tok).end_kind) == "단말정지"
    with db() as s:  # 세션 종료가 POP 로그인 기록의 로그아웃 칸에도 남는다(pop_end_sessions)
        lg = s.scalars(select(SyPopLoginLog).where(SyPopLoginLog.pop_session_hash == tok)).one()
        assert lg.logout_at is not None and code_name(lg.logout_kind) == "단말정지"
    assert _crew(c, tp1, "TC-S1")["use_yn"] is False
    assert "TC-S1" not in [r["crew_cd"] for r in _list(c, tp1)]  # ☐사용 안 함 포함이 꺼져 있으면 안 보인다


def test_delete_blocked_when_terminals_or_members(make_user, login_as, db, make_plant, make_worker):  # 01 5.3: 실적·단말이 있는 작업반은 지우지 않는다
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    k_term, k_mem, k_free = (make_crew(db, tp1, wc, cd) for cd in ("TC-D1", "TC-D2", "TC-D3"))
    make_term(db, tp1, k_term, "POP-TP1-941")
    w = make_worker("TW0308", plant="TP1")
    with db() as s:
        s.add(MdCrewMember(crew_seq=k_mem, worker_seq=w, from_date=__import__("datetime").date(2027, 1, 1), is_primary=False))
    for cd in ("TC-D1", "TC-D2"):
        resp = _save(c, [{**_crew(c, tp1, cd), "_state": "D"}])
        assert resp.status_code == 409 and "사용여부" in resp.json()["message"], cd
    assert _save(c, [{**_crew(c, tp1, "TC-D3"), "_state": "D"}]).status_code == 200
    assert not [r for r in _list(c, tp1, include_unused=True) if r["crew_cd"] == "TC-D3"]


def test_delete_blocked_by_result(make_user, login_as, db, make_plant):  # 01 5.3: 실적(열 이름이 crew_seq인 다른 문서 테이블)이 가리켜도 지우지 못한다
    from mes.modules.md.admin_services import crew_references
    from mes.modules.pp.models import PpResult
    from plant_common import clock

    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    k = make_crew(db, tp1, wc, "TC-D4")
    with db() as s:
        assert crew_references(s, k) == []
        now = clock.now()
        s.add(PpResult(result_no="WR202701180001", plant_seq=tp1, wo_seq=1, plan_seq=1, proc_seq=1, item_seq=1, wc_seq=wc,
                       crew_seq=k, work_date=now.date(), status="3501001", start_at=now, rep_worker_seq=1, prod_lot_seq=1,
                       lot_no="L1", started_by=1, last_activity_at=now, src_kind="POP",
                       sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s)))
        s.flush()
        assert crew_references(s, k) == ["pp_result 1건"]
    resp = _save(c, [{**_crew(c, tp1, "TC-D4"), "_state": "D"}])
    assert resp.status_code == 409 and "pp_result" in resp.json()["message"]


def test_update_row_not_found_and_lock(make_user, login_as, db, make_plant):
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    resp = _save(c, [{"_state": "U", "crew_seq": 999999, "crew_cd": "TC-Z", "crew_name": "없음", "wc_seq": wc}])
    assert resp.status_code == 422 and ("crew", 0, "crew_cd") in err_fields(resp)


def test_jumps(make_user, login_as, db, make_plant):  # 01 5.3 Jump [POP단말등록], [조업시간등록]
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    k = make_crew(db, tp1, wc, "TC-J1")
    r = c.post(f"{P}/jump/to_term", json={"rows": [{"crew_seq": k, "plant_seq": tp1}]})
    assert r.status_code == 200 and r.json() == {"program_id": "01-06", "cond": {"plant_seq": tp1, "crew_seq": k}}, r.text
    r = c.post(f"{P}/jump/to_shift", json={"rows": [{"crew_seq": k, "plant_seq": tp1}]})
    assert r.json() == {"program_id": "01-04", "cond": {"plant_seq": tp1}}


def test_codehelp_crew_wc(make_user, login_as, db, make_plant):  # 코드도움 crew_wc: 그 공장의 사용 중 워크센터
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    make_wc(db, tp1, "TWC03F", use_yn=False)
    import json

    r = c.get("/api/v1/mes/sy/codehelp/crew_wc", params={"q": "TWC03", "ctx": json.dumps({"plant_seq": tp1})}).json()
    assert [x["crew_wc_cd"] for x in r["rows"]] == ["TWC03"] and r["value"] == "crew_wc_seq"
    other = make_plant("TP2")  # 읽기 공장이 아니면 안 나온다
    assert c.get("/api/v1/mes/sy/codehelp/crew_wc", params={"ctx": json.dumps({"plant_seq": other})}).json()["rows"] == []


def test_71_permissions(make_user, login_as, db, make_plant):  # 01 7.1: 읽기만이면 저장 403, 읽기 없으면 403
    tp1 = make_plant("TP1")
    make_user("tw03", ["WORKER"])
    assert login_as("tw03").post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 403
    u = make_user("tv03", ["VIEWER"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[tp1])
    c = login_as("tv03")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 200
    assert "save" not in c.get(f"{P}/def").json()["def"]["buttons"]
    assert _save(c, [_new_crew(tp1, 1, "TC-V")]).status_code == 403


def test_member_add_requires_same_plant_worker(make_user, login_as, db, make_plant, make_worker):  # 작업반 명단에는 그 작업반의 공장 작업자만(쓰기 범위는 작업반 기준이라 여기서 대조)
    c, _, tp1, wc = _env(make_user, login_as, db, make_plant)
    assert _save(c, [_new_crew(tp1, wc, "TC-M9")]).status_code == 200
    k = _crew(c, tp1, "TC-M9")["crew_seq"]
    head = {"crew_seq": k, "plant_seq": tp1}
    make_plant("TP2")
    far = make_worker("TW0390", plant="TP2")
    resp = _save(c, members=[{"_state": "A", "worker_seq": far, "from_date": "2027-01-01", "is_primary": False}], head=head)
    assert resp.status_code == 422 and ("member", 0, "worker_seq") in err_fields(resp), resp.text  # 이전에는 200
    assert _open(c, tp1, k)["sheets"]["member"]["rows"] == []
    near = make_worker("TW0391", plant="TP1")
    assert _save(c, members=[{"_state": "A", "worker_seq": near, "from_date": "2027-01-01", "is_primary": False}], head=head).status_code == 200
