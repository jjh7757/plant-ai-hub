"""06-07 데이터북템플릿등록 (06 5.7절, 8.1·8.2절)."""

from __future__ import annotations

from sqlalchemy import select

from mes.modules.book import tmpl_services as ts
from mes.modules.book.models import DbTmpl
from mes.modules.sy.models import SyDataChangeLog

from .helpers import actor, default_secs, err_fields, make_tmpl, make_valid_tmpl, sec

P = "/api/v1/mes/db/06-07"


def _users(make_user, login_as):
    qa, _ = actor(make_user, login_as, "tdb7q", ["QAMGR"])
    qb, _ = actor(make_user, login_as, "tdb7r", ["QAMGR"])  # 승인하는 다른 품질책임자
    ins, _ = actor(make_user, login_as, "tdb7i", ["INSPECTOR"])
    return qa, qb, ins


def _head(cd, **kw):
    return {"_state": "A", "tmpl_cd": cd, "tmpl_name": f"시험 {cd}", "effective_date": "2027-01-01", **kw}


def _rows(db, n=3):
    with db() as s:
        return [{k: v for k, v in r.items()} for r in default_secs(s)[:n]]


def _save(c, head, secs=()):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"secs": list(secs)}})


def _open(c, seq):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"tmpl_seq": seq}, "from": "tmpls"})
    assert r.status_code == 200, r.text
    return r.json()


def _act(c, a, seq, params=None):
    return c.post(f"{P}/actions/{a}", json={"key": {"tmpl_seq": seq}, "params": params or {}})


def _seed_seq(db, cd="DBT-HRSG-UNIT"):
    with db() as s:
        return s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == cd)).one().tmpl_seq


def test_def(make_user, login_as):  # 5.7: 버튼·조회조건·머리·시트 열·처리 버튼 (항목명 글자 그대로), 8.1 INSPECTOR는 읽기만
    qa, _, ins = _users(make_user, login_as)
    d = qa.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"] and d["layout"]["left"] == ["tmpls"]
    assert [f["label"] for f in d["cond"]] == ["템플릿 코드", "개정상태"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "템플릿 코드", "템플릿 이름", "Rev", "개정상태", "적용 규칙", "시행일", "작성한 사람", "승인한 사람", "승인일시", "개정 사유", "최종작업일시"]
    secs = next(x for x in d["sheets"] if x["id"] == "secs")
    assert [f["label"] for f in secs["columns"] if not f.get("hidden")] == [
        "순번", "목차 항목 이름", "요구", "수집원천", "수집 조건", "해당없음 자동 판정", "목차 출력 안내 글", "출력 순서"]
    assert [a["label"] for a in d["actions"]] == ["개정", "승인", "폐지", "복사"]
    di = ins.get(f"{P}/def").json()["def"]
    assert di["buttons"] == ["query"] and di["actions"] == []


def test_query_list_and_seed(make_user, login_as, db):  # 3.3 seed 두 템플릿이 목록에 있고 열면 목차 22줄. 조회조건 템플릿 코드·개정상태
    qa, _, ins = _users(make_user, login_as)
    r = qa.post(f"{P}/query", json={"cond": {}, "key": None}).json()
    assert {x["tmpl_cd"] for x in r["sheets"]["tmpls"]["rows"]} >= {"DBT-HRSG-UNIT", "DBT-PV-UNIT"}
    r = ins.post(f"{P}/query", json={"cond": {"tmpl_cd": "HRSG"}, "key": None}).json()  # 읽기 권한으로 조회된다
    assert [x["tmpl_cd"] for x in r["sheets"]["tmpls"]["rows"]] == ["DBT-HRSG-UNIT"]
    with db() as s:
        valid = s.scalars(select(DbTmpl.rev_status).where(DbTmpl.tmpl_cd == "DBT-PV-UNIT")).one()
        old = make_tmpl(s, "DBT-T-S1")
        old_status = old.rev_status
    r = qa.post(f"{P}/query", json={"cond": {"rev_status": old_status, "tmpl_cd": "DBT-T-S"}, "key": None}).json()
    assert [x["tmpl_cd"] for x in r["sheets"]["tmpls"]["rows"]] == ["DBT-T-S1"]
    r = qa.post(f"{P}/query", json={"cond": {"rev_status": valid, "tmpl_cd": "DBT-T-S"}, "key": None}).json()
    assert r["sheets"]["tmpls"]["rows"] == []
    got = _open(qa, _seed_seq(db))
    assert got["head"]["rev_status_nm"] == "유효" and got["head"]["apply_pjt_prefix"] == "HRS-" and len(got["sheets"]["secs"]["rows"]) == 22
    assert got["sheets"]["secs"]["rows"][0]["sec_no"] == "01"


def test_save_new_open_and_change_log(make_user, login_as, db):  # 저장·열기, 6.0 변경 기록
    qa, _, _ = _users(make_user, login_as)
    r = _save(qa, _head("DBT-T-U1"), _rows(db))
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["tmpl_seq"]
    got = _open(qa, seq)
    assert got["head"]["tmpl_cd"] == "DBT-T-U1" and got["head"]["rev_no"] == 0 and got["head"]["rev_status_nm"] == "작성" and got["head"]["created_by_nm"]
    rows = got["sheets"]["secs"]["rows"]
    assert [x["sec_no"] for x in rows] == ["01", "02", "03"] and rows[0]["src_kind_nm"] == "시스템생성" and rows[2]["na_rule"] == "이음없음"
    with db() as s:
        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "db_tmpl", SyDataChangeLog.row_key.contains(str(seq)))).first()


def test_save_errors(make_user, login_as, db):  # 422(block·row·field)와 409(중복)
    qa, _, _ = _users(make_user, login_as)
    with db() as s:
        bad = sec(s, "02", "x", na="공정없음")
    r = _save(qa, _head("DBT-T-U2"), [bad])
    assert r.status_code == 422 and ("secs", 0, "src_filter") in err_fields(r)
    r = _save(qa, _head("DBT-T-U2", tmpl_name=None))
    assert r.status_code == 422 and ("head", None, "tmpl_name") in err_fields(r)
    r = _save(qa, _head("DBT-T-U2", effective_date=None))
    assert r.status_code == 422 and ("head", None, "effective_date") in err_fields(r)
    r = _save(qa, _head("DBT-T-U2", apply_pjt_prefix="HRS-"))  # 규칙 ④: 시연 템플릿과 겹침
    assert r.status_code == 422 and ("head", None, "apply_pjt_prefix") in err_fields(r)
    assert _save(qa, _head("DBT-T-U3")).status_code == 200
    assert _save(qa, _head("DBT-T-U3")).status_code == 409
    assert _save(qa, _head("DBT-HRSG-UNIT")).status_code == 409


def test_edit_in_progress_only(make_user, login_as, db):  # 유효 개정의 수정 금지(409), 낙관적 잠금, 행 고치기·지우기
    qa, _, _ = _users(make_user, login_as)
    seq = _save(qa, _head("DBT-T-U4"), _rows(db)).json()["key"]["tmpl_seq"]
    got = _open(qa, seq)
    h, rows = got["head"], got["sheets"]["secs"]["rows"]
    assert _save(qa, {**h, "_state": "U", "updated_at": "2020-01-01T00:00:00"}).status_code == 409
    r = _save(qa, {**h, "_state": "U", "tmpl_name": "바뀜"}, [{**rows[1], "_state": "U", "sec_name": "새 이름"}, {**rows[2], "_state": "D"}])
    assert r.status_code == 200, r.text
    got = _open(qa, seq)
    assert got["head"]["tmpl_name"] == "바뀜" and [x["sec_name"] for x in got["sheets"]["secs"]["rows"]] == ["표지·목차", "새 이름"]
    seed = _open(qa, _seed_seq(db))
    assert _save(qa, {**seed["head"], "_state": "U", "tmpl_name": "x"}).status_code == 409
    assert _save(qa, {**seed["head"], "_state": "U"}, [{**seed["sheets"]["secs"]["rows"][3], "_state": "D"}]).status_code == 409


def test_actions_flow(make_user, login_as, db):  # 개정·승인·폐지·복사 (5.7 규칙 ①②)
    qa, qb, _ = _users(make_user, login_as)
    seq = _save(qa, _head("DBT-T-U5"), _rows(db)).json()["key"]["tmpl_seq"]
    assert _act(qa, "approve", seq).status_code == 403  # 작성한 사람 아님
    assert _act(qb, "approve", seq).status_code == 200
    got = _open(qb, seq)["head"]
    assert got["rev_status_nm"] == "유효" and got["approved_by_nm"] and got["approved_at"]
    r = _act(qa, "revise", seq, {"rev_reason": ""})
    assert r.status_code == 422
    r = _act(qa, "revise", seq, {"rev_reason": "목차 추가"})
    assert r.status_code == 200, r.text
    new = r.json()["open"]["key"]["tmpl_seq"]
    h = _open(qa, new)["head"]
    assert (h["rev_no"], h["rev_status_nm"], h["rev_reason"]) == (1, "작성", "목차 추가")
    assert _act(qa, "revise", seq, {"rev_reason": "또"}).status_code == 409  # 진행 중 개정
    assert _act(qa, "approve", new).status_code == 403  # 개정을 만든 사람은 승인하지 못한다
    assert _act(qb, "approve", new).status_code == 200
    assert _open(qa, seq)["head"]["rev_status_nm"] == "폐지"  # 앞 Rev 폐지
    c = _act(qa, "copy", new, {"new_cd": "DBT-T-U6", "new_name": "복사본"})
    assert c.status_code == 200, c.text
    ch = _open(qa, c.json()["open"]["key"]["tmpl_seq"])
    assert ch["head"]["tmpl_cd"] == "DBT-T-U6" and ch["head"]["rev_status_nm"] == "작성" and len(ch["sheets"]["secs"]["rows"]) == 3
    assert _act(qa, "copy", new, {"new_cd": "DBT-T-U6"}).status_code == 409
    assert _act(qb, "retire", new).status_code == 200
    assert _open(qa, new)["head"]["rev_status_nm"] == "폐지"
    assert _act(qb, "retire", new).status_code == 409
    assert _act(qb, "retire", _seed_seq(db)).status_code == 409  # 기본 템플릿
    assert _act(qa, "approve", 999999).status_code == 404


def test_permissions(make_user, login_as, db):  # 8.1·8.2: 읽기만 가진 그룹은 저장·처리 403, 기능 권한은 서버가 막는다
    qa, _, ins = _users(make_user, login_as)
    assert _save(ins, _head("DBT-T-U7"), _rows(db)).status_code == 403
    seq = _save(qa, _head("DBT-T-U8"), _rows(db)).json()["key"]["tmpl_seq"]
    for a, p in (("approve", None), ("revise", {"rev_reason": "x"}), ("copy", {"new_cd": "DBT-T-U9"}), ("retire", None)):
        assert _act(ins, a, seq, p).status_code == 403
    assert ins.post(f"{P}/query", json={"cond": {}, "key": {"tmpl_seq": seq}, "from": "tmpls"}).status_code == 200
    # 메뉴 권한은 있어도 기능 권한(DB.TMPL.EDIT)이 없으면 저장 403 — 품질책임자가 아닌 쓰기 그룹
    prod, _ = actor(make_user, login_as, "tdb7p", ["PRODCTL"])
    assert _save(prod, _head("DBT-T-U10"), _rows(db)).status_code == 403
    assert _act(prod, "approve", seq).status_code == 403
    v = _open(qa, _seed_seq(db))
    assert v["head"]["tmpl_cd"] == "DBT-HRSG-UNIT"
