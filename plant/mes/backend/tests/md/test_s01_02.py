"""01-02 공장정보 (01 5.2절, 7.2절)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock

from plant_common.codes import code_name

from mes.modules.md.models import MdPlant

from .helpers import err_fields, grant_plants, make_crew, make_term, make_wc, open_session, prodctl, session_row

P = "/api/v1/mes/md/01-02"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["plant"]["rows"]


def _row(c, cd, **cond):
    rows = [r for r in _q(c, **cond) if r["biz_unit_cd"] == cd]
    assert rows, f"{cd} 행이 없다"
    return rows[0]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"plant": rows}})


def test_def(make_user, login_as, db, make_plant):  # 01 5.2: 버튼·조회조건·시트 열(항목명 글자 그대로)
    c, _ = prodctl(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [f["label"] for f in d["cond"]] == ["공장명", "사용 안 함 포함"]
    sh = d["sheets"][0]
    assert sh["row_add"] is False and sh["row_delete"] is False
    labels = [f["label"] for f in sh["columns"] if not f.get("hidden")]
    assert labels[:9] == ["사업단위코드", "공장명", "사용여부", "공장 약호", "POP 사용", "작업반 수", "단말 수", "최종 수신일시", "비고"]
    ro = {f["label"]: f.get("readonly", False) for f in sh["columns"]}  # 5.2 회색 칸
    assert all(ro[k] for k in ("사업단위코드", "공장명", "사용여부", "작업반 수", "단말 수", "최종 수신일시"))
    assert not any(ro[k] for k in ("공장 약호", "POP 사용", "비고"))


def test_query_seed_plants_and_filters(admin):  # 시연 자료: P1 POP 사용, P2·P3 사용 안 함(3.6절)
    rows = {r["biz_unit_cd"]: r for r in _q(admin)}
    assert rows["P1"]["plant_name"] == "본사·1공장" and rows["P1"]["plant_abbr"] == "P1" and rows["P1"]["pop_use_yn"] is True
    assert rows["P2"]["pop_use_yn"] is False and rows["P1"]["crew_count"] == 10 and rows["P1"]["term_count"] == 11
    assert [r["biz_unit_cd"] for r in _q(admin, plant_name="2공장")] == ["P2"]


def test_72_query_only_read_plants(make_user, login_as, db, make_plant):  # 01 7.2: 읽기 공장만 보인다
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    u = make_user("tq02", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tq02")
    assert [r["biz_unit_cd"] for r in _q(c)] == ["TP1"]
    grant_plants(db, u.worker_seq, rw=[tp2])
    assert [r["biz_unit_cd"] for r in _q(c)] == ["TP1", "TP2"]


def test_query_include_unused(make_user, login_as, db, make_plant):  # 01 5.2 ☐사용 안 함 포함
    c, _ = prodctl(make_user, login_as, db, make_plant, rw=("TP1", "TP2"))
    with db() as s:
        s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "TP2")).one().use_yn = False
    assert [r["biz_unit_cd"] for r in _q(c)] == ["TP1"]
    rows = _q(c, include_unused=True)
    assert [r["biz_unit_cd"] for r in rows] == ["TP1", "TP2"] and rows[1]["use_yn"] is False


def test_counts_crew_and_terminals(make_user, login_as, db, make_plant):  # 01 5.2 작업반 수·단말 수(회색)
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    wc = make_wc(db, tp1, "TWC02")
    k1, _k2 = make_crew(db, tp1, wc, "TC02-A"), make_crew(db, tp1, wc, "TC02-B", use_yn=False)
    make_term(db, tp1, k1, "POP-TP1-901")
    make_term(db, tp1, k1, "POP-TP1-902", "폐기")
    r = _row(c, "TP1")
    assert r["crew_count"] == 1 and r["term_count"] == 1  # 사용 중인 작업반, 폐기를 뺀 단말


def test_save_abbr_pop_remark_and_log(make_user, login_as, db, make_plant):  # 01 5.2: 고치는 칸은 약호·POP 사용·비고
    c, u = prodctl(make_user, login_as, db, make_plant)
    r = _row(c, "TP1")
    r.update({"_state": "U", "plant_abbr": "TPA1", "pop_use_yn": False, "remark": "시험", "plant_name": "해킹", "use_yn": False})
    resp = _save(c, [r])
    assert resp.status_code == 200, resp.text
    r2 = _row(c, "TP1")
    assert r2["plant_abbr"] == "TPA1" and r2["pop_use_yn"] is False and r2["remark"] == "시험"
    assert r2["plant_name"] == "시험공장 TP1" and r2["use_yn"] is True  # ERP 칸은 요청 값을 믿지 않는다
    assert r2["updated_by_nm"] is not None and r2["updated_at"]


def test_abbr_format_and_unique(make_user, login_as, db, make_plant):  # 01 5.2 공장 약호 영문 대문자·숫자 1~5자, 공장 사이 유일
    c, _ = prodctl(make_user, login_as, db, make_plant, rw=("TP1", "TP2"))
    r = _row(c, "TP1")
    for bad in ("abc", "ABCDEF", "A B", "가나"):
        r2 = {**r, "_state": "U", "plant_abbr": bad}
        resp = _save(c, [r2])
        assert resp.status_code == 422 and ("plant", 0, "plant_abbr") in err_fields(resp), bad
    r_tp2 = _row(c, "TP2")
    resp = _save(c, [{**r, "_state": "U", "plant_abbr": r_tp2["plant_abbr"]}])  # TP2와 같다
    assert resp.status_code == 422 and ("plant", 0, "plant_abbr") in err_fields(resp)
    # 같은 저장 안에서 서로 바꾸는 것은 겹치지 않는다
    resp = _save(c, [{**r, "_state": "U", "plant_abbr": "TQ2"}, {**r_tp2, "_state": "U", "plant_abbr": "TQ1"}])
    assert resp.status_code == 200, resp.text
    # 시연 공장 P1과 같은 약호는 거절(읽기 공장 밖이라도 유일은 전체 기준)
    resp = _save(c, [{**_row(c, "TP1"), "_state": "U", "plant_abbr": "P1"}])
    assert resp.status_code == 422


def test_no_add_no_delete(make_user, login_as, db, make_plant):  # 01 5.2: 행은 수신으로만 생긴다. 추가·삭제 없음
    c, _ = prodctl(make_user, login_as, db, make_plant)
    r = _row(c, "TP1")
    resp = _save(c, [{"_state": "A", "biz_unit_cd": "TX", "plant_name": "새 공장", "plant_abbr": "TX"}])
    assert resp.status_code == 422 and ("plant", 0, None) in err_fields(resp)
    resp = _save(c, [{**r, "_state": "D"}])
    assert resp.status_code == 422 and ("plant", 0, None) in err_fields(resp)


def test_pop_off_ends_sessions(make_user, login_as, db, make_plant, make_worker):  # 01 5.2: POP 사용을 끄면 그 공장 단말의 세션을 모두 끝낸다
    c, u = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    k = make_crew(db, tp1, make_wc(db, tp1, "TWC02B"), "TC02-C")
    t1, t2 = make_term(db, tp1, k, "POP-TP1-911"), make_term(db, tp1, k, "POP-TP1-912", "정지")
    w = make_worker("TW0201", plant="TP1")
    a, b = open_session(db, t1, w, "a" * 64), open_session(db, t2, w, "b" * 64)
    r = _row(c, "TP1")
    assert _save(c, [{**r, "_state": "U", "remark": "비고만"}]).status_code == 200  # 끄지 않으면 세션은 그대로
    assert session_row(db, a).ended_at is None
    resp = _save(c, [{**_row(c, "TP1"), "_state": "U", "pop_use_yn": False}])
    assert resp.status_code == 200 and "POP 세션 2개" in resp.json()["message"], resp.text
    for tok in (a, b):
        row = session_row(db, tok)
        assert row.ended_at is not None and code_name(row.end_kind) == "강제" and row.ended_by == u.user_seq
    with db() as s:  # 단말 상태는 그대로(5.2절)
        from mes.modules.sy.models import SyPopTerminal

        assert code_name(s.get(SyPopTerminal, t1).status) == "사용"


def test_pop_on_needs_active_plant(make_user, login_as, db, make_plant):  # 01 5.2: ERP에서 사용여부가 꺼지면 POP 사용도 꺼진다 → 켤 수 없다
    c, _ = prodctl(make_user, login_as, db, make_plant)
    with db() as s:
        p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "TP1")).one()
        p.use_yn, p.pop_use_yn = False, False
    r = _row(c, "TP1", include_unused=True)
    resp = _save(c, [{**r, "_state": "U", "pop_use_yn": True}])
    assert resp.status_code == 422 and ("plant", 0, "pop_use_yn") in err_fields(resp)


def test_72_save_needs_write_plant(make_user, login_as, db, make_plant):  # 01 7.2: 쓰기 공장이 아니면 저장 거절(403)
    c, _ = prodctl(make_user, login_as, db, make_plant, rw=(), r=("TP1",))
    r = _row(c, "TP1")
    resp = _save(c, [{**r, "_state": "U", "remark": "x"}])
    assert resp.status_code == 403
    with db() as s:
        assert s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "TP1")).one().remark is None


def test_71_screen_permission(make_user, login_as):  # 01 7.1: 읽기 없으면 403, 읽기만이면 저장 403
    make_user("tw02", ["WORKER"])
    assert login_as("tw02").post(f"{P}/query", json={"cond": {}}).status_code == 403
    make_user("tv02", ["VIEWER"])  # 기본정보 폴더 읽기(r)
    c = login_as("tv02")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.get(f"{P}/def").json()["def"]["buttons"] == ["query"]  # 저장 버튼은 읽고쓰기가 있어야 보인다
    assert _save(c, []).status_code == 403


def test_optimistic_lock(make_user, login_as, db, make_plant):  # 화면 틀: 낙관적 잠금(먼저 고친 사람이 있으면 409)
    c, _ = prodctl(make_user, login_as, db, make_plant)
    assert _save(c, [{**_row(c, "TP1"), "_state": "U", "remark": "첫째"}]).status_code == 200
    stale = _row(c, "TP1")
    with clock.freeze(clock.now() + timedelta(seconds=10)):
        assert _save(c, [{**stale, "_state": "U", "remark": "다른 사람"}]).status_code == 200
    resp = _save(c, [{**stale, "_state": "U", "remark": "내 것"}])
    assert resp.status_code == 409 and resp.json()["code"] == "conflict"
