"""05-01 ITP템플릿등록 (05 5.9절, 7.1절)."""

from __future__ import annotations

import pytest

from plant_common.codes import code

from mes.modules.qi import tpl_services as ts
from mes.modules.qi.models import QiItpTpl

from .helpers import act, actor, err_fields, item_seq, make_tpl, make_valid_tpl

pytestmark = pytest.mark.usefixtures("d0118")
P = "/api/v1/mes/qi/05-01"


def _users(make_user, login_as, db, make_plant):
    return (actor(make_user, login_as, db, make_plant, "tq01i", ["INSPECTOR"])[0], actor(make_user, login_as, db, make_plant, "tq01q", ["QAMGR"])[0],
            actor(make_user, login_as, db, make_plant, "tq01r", ["QAMGR"])[0])


def _a(db, no, name="육안", **kw):
    with db() as s:
        r = act(s, no, name, "공정검사", item="VT", block="이음 단위", self_="H", **kw)
    return {k: (str(v) if k == "hydro_factor" and v is not None else v) for k, v in r.items()}


def _head(cd, **kw):
    return {"_state": "A", "tpl_cd": cd, "tpl_name": f"시험 {cd}", "routing_cds": "DRUM", **kw}


def _save(c, head, acts=()):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"acts": list(acts)}})


def _open(c, seq):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"tpl_seq": seq}, "from": "tpls"})
    assert r.status_code == 200, r.text
    return r.json()


def _act(c, a, seq, params=None):
    return c.post(f"{P}/actions/{a}", json={"key": {"tpl_seq": seq}, "params": params or {}})


def test_def(make_user, login_as, db, make_plant):  # 5.9: 버튼·조회조건·머리·시트 열·처리 버튼·Jump (항목명 글자 그대로)
    ins, qa, _ = _users(make_user, login_as, db, make_plant)
    d = qa.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"] and d["layout"]["left"] == ["tpls"]
    assert [f["label"] for f in d["cond"]] == ["템플릿코드", "공정흐름유형", "개정상태", "유효만"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "템플릿코드", "템플릿명", "공정흐름유형", "적용 코드·사양", "Rev", "개정상태", "바뀐 점", "작성자", "승인자", "승인일시", "최종작업일시"]
    acts = next(x for x in d["sheets"] if x["id"] == "acts")
    assert [f["label"] for f in acts["columns"] if not f.get("hidden")] == [
        "순서", "활동 이름", "활동종류", "공정", "검사항목", "기준·절차서", "합격 기준", "수압 계수", "최소 유지(분)", "기록 양식", "막는대상",
        "자체", "공인검사원", "발주처", "비고"]
    assert [a["label"] for a in d["actions"]] == ["개정", "검토 요청", "승인", "반려", "폐지", "복사", "기본값 채우기"]
    assert [j["label"] for j in d["jumps"]] == ["ITP관리"]
    di = ins.get(f"{P}/def").json()["def"]  # 8.1: INSPECTOR는 R. 읽기 전용이라 처리 버튼이 없다
    assert di["buttons"] == ["query"] and di["actions"] == []


def test_save_new_and_open(make_user, login_as, db, make_plant):
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    r = _save(qa, _head("TG-U1"), [_a(db, 10), _a(db, 20, "육안2")])
    assert r.status_code == 200, r.text
    got = _open(qa, r.json()["key"]["tpl_seq"])
    assert got["head"]["tpl_cd"] == "TG-U1" and got["head"]["rev_no"] == 0 and got["head"]["rev_status_nm"] == "작성" and got["head"]["created_by_nm"]
    rows = got["sheets"]["acts"]["rows"]
    assert [x["sort_no"] for x in rows] == [10, 20] and rows[0]["insp_item_cd"] == "VT" and rows[0]["pt_self_nm"] == "H" and rows[0]["block_target_nm"] == "이음 단위"


def test_save_errors(make_user, login_as, db, make_plant):  # 5.9 규칙 ④ 등: 422 행·칸, 중복 409
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    with db() as s:
        bad = act(s, 10, "H인데 막지 않음", "공정검사", item="VT", block="없음", self_="H")
    r = _save(qa, _head("TG-U2"), [bad])
    assert r.status_code == 422 and ("acts", 0, "block_target") in err_fields(r)
    r = _save(qa, _head("TG-U2", routing_cds="NOPE"))
    assert r.status_code == 422 and ("head", None, "routing_cds") in err_fields(r)
    r = _save(qa, _head("TG-U2", tpl_name=None))
    assert r.status_code == 422 and ("head", None, "tpl_name") in err_fields(r)
    assert _save(qa, _head("TG-U3")).status_code == 200
    assert _save(qa, _head("TG-U3")).status_code == 409
    assert _save(qa, _head("ITPT-CWELD")).status_code == 409


def test_edit_in_progress_only(make_user, login_as, db, make_plant):  # 5.9: 유효 개정의 수정 금지(409), 낙관적 잠금
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    seq = _save(qa, _head("TG-U4"), [_a(db, 10)]).json()["key"]["tpl_seq"]
    h = _open(qa, seq)["head"]
    a = _open(qa, seq)["sheets"]["acts"]["rows"][0]
    assert _save(qa, {**h, "_state": "U", "updated_at": "2020-01-01T00:00:00"}).status_code == 409
    r = _save(qa, {**h, "_state": "U", "tpl_name": "바뀜"}, [{**a, "_state": "U", "act_name": "새 이름"}, {**_a(db, 30, "추가"), "_state": "A"}])
    assert r.status_code == 200, r.text
    got = _open(qa, seq)
    assert got["head"]["tpl_name"] == "바뀜" and [x["act_name"] for x in got["sheets"]["acts"]["rows"]] == ["새 이름", "추가"]
    seed = _open(qa, _seed_seq(db))
    assert _save(qa, {**seed["head"], "_state": "U", "tpl_name": "x"}).status_code == 409  # 유효 개정


def _seed_seq(db, cd="ITPT-CWELD"):
    with db() as s:
        return s.query(QiItpTpl).filter_by(tpl_cd=cd).one().tpl_seq


def test_list_filters(make_user, login_as, db, make_plant):  # 5.9 조회조건: 템플릿코드·공정흐름유형·개정상태·유효만
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    with db() as s:
        make_tpl(s, "TG-F1", "DRUM")
        make_valid_tpl(s, "TG-F2", "DRUM")
    q = lambda **k: [(x["tpl_cd"], x["rev_status_nm"]) for x in qa.post(f"{P}/query", json={"cond": k}).json()["sheets"]["tpls"]["rows"]]  # noqa: E731
    assert q(tpl_cd="TG-F") == [("TG-F1", "작성"), ("TG-F2", "유효")]
    assert q(routing_cd="DRUM", valid_only=True) == [("TG-F2", "유효")]
    assert q(routing_cd="DRU") == [] and ("ITPT-CWELD", "유효") in q(routing_cd="CWELD")
    assert q(tpl_cd="TG-F", rev_status=code("1510", "작성")) == [("TG-F1", "작성")]


def test_review_flow_with_two_users(make_user, login_as, db, make_plant):  # 5.9 규칙 ①: 승인은 QI.ITP.APPROVE, 작성한 사람 아님
    ins, qa, qb = _users(make_user, login_as, db, make_plant)
    seq = _save(qa, _head("TG-W1"), [_a(db, 10)]).json()["key"]["tpl_seq"]
    assert _act(ins, "approve", seq).status_code == 403  # 읽기 전용 화면이라 처리 버튼이 막힌다
    assert _act(qb, "approve", seq).status_code == 409  # 아직 검토 전
    assert _act(qa, "submit", seq).status_code == 200
    assert _open(qa, seq)["head"]["rev_status_nm"] == "검토"
    assert _save(qa, {**_open(qa, seq)["head"], "_state": "U", "tpl_name": "x"}).status_code == 409  # 검토 중엔 고칠 수 없다
    assert _act(qa, "reject", seq).status_code == 200 and _open(qa, seq)["head"]["rev_status_nm"] == "작성"
    _act(qa, "submit", seq)
    assert _act(qb, "approve", seq).status_code == 200
    h = _open(qa, seq)["head"]
    assert h["rev_status_nm"] == "유효" and h["approved_by_nm"] and h["approved_at"]
    # 품질책임자가 쓴 템플릿은 그 사람이 승인하지 못한다
    seq2 = _save(qa, _head("TG-W2"), [_a(db, 10)]).json()["key"]["tpl_seq"]
    _act(qa, "submit", seq2)
    assert _act(qa, "approve", seq2).status_code == 403
    assert _act(qb, "approve", seq2).status_code == 200


def test_revise_obsolete_copy(make_user, login_as, db, make_plant):  # 7.1 개정·폐지·복사
    _, qa, qb = _users(make_user, login_as, db, make_plant)
    seq = _save(qa, _head("TG-V1"), [_a(db, 10)]).json()["key"]["tpl_seq"]
    _act(qa, "submit", seq)
    _act(qb, "approve", seq)
    assert _act(qa, "revise", seq, {}).status_code == 422  # 바뀐 점 필수
    r = _act(qa, "revise", seq, {"change_note": "활동 추가"})
    assert r.status_code == 200
    rev = r.json()["open"]["key"]["tpl_seq"]
    h = _open(qa, rev)["head"]
    assert h["rev_no"] == 1 and h["rev_status_nm"] == "작성" and h["change_note"] == "활동 추가" and h["tpl_cd"] == "TG-V1"
    assert _act(qa, "revise", seq, {"change_note": "또"}).status_code == 409
    assert _open(qa, seq)["head"]["rev_status_nm"] == "유효"  # 개정 중에도 앞 Rev 유효
    assert _act(qa, "copy", seq, {"new_cd": "TG-V2", "new_name": "복사본"}).status_code == 200
    assert _act(qa, "copy", seq, {"new_cd": "TG-V2"}).status_code == 409
    assert _act(qa, "copy", seq, {}).status_code == 422
    assert _act(qa, "obsolete", seq).status_code == 200
    assert _open(qa, seq)["head"]["rev_status_nm"] == "폐지" and _open(qa, rev)["head"]["rev_status_nm"] == "폐지"
    assert _act(qa, "obsolete", seq).status_code == 409
    assert _act(qa, "approve", 99999).status_code == 404


def test_fill_default_appends_rows(make_user, login_as, db, make_plant):  # 5.9 [기본값 채우기]
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    seq = _save(qa, _head("TG-D1", routing_cds="MODULE")).json()["key"]["tpl_seq"]
    r = _act(qa, "fill_default", seq)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]["acts"]
    assert len(rows) == 9 and all(x["_state"] == "A" for x in rows) and rows[6]["act_name"] == "수압시험" and rows[6]["pt_ai_nm"] == "H"
    assert _save(qa, _open(qa, seq)["head"] | {"_state": "U"}, rows).status_code == 200  # 채운 행은 그대로 저장된다
    assert len(_open(qa, seq)["sheets"]["acts"]["rows"]) == 9
    again = _act(qa, "fill_default", seq).json()["rows"]["acts"]
    assert again[0]["sort_no"] == 100  # 있는 행 뒤에 이어 붙인다
    seed = _seed_seq(db)
    assert _act(qa, "fill_default", seed).status_code == 409  # 유효 개정은 고칠 수 없다


def test_jump_to_itp(make_user, login_as, db, make_plant):  # 5.9 Jump [ITP관리](05-02)
    _, qa, _ = _users(make_user, login_as, db, make_plant)
    r = qa.post(f"{P}/jump/to_itp", json={"rows": [{"tpl_cd": "ITPT-CWELD"}]})
    assert r.status_code == 200 and r.json()["program_id"] == "05-02" and r.json()["cond"] == {"tpl_cd": "ITPT-CWELD"}
    assert qa.post(f"{P}/jump/to_itp", json={"rows": []}).status_code == 422


def test_permissions_and_function(make_user, login_as, db, make_plant):  # 8.1: WORKER 열 수 없음, 8.2: INSPECTOR는 화면이 읽기라 저장 403
    ins, qa, _ = _users(make_user, login_as, db, make_plant)
    assert actor(make_user, login_as, db, make_plant, "tq01w", ["WORKER"])[0].get(f"{P}/def").status_code == 403
    assert _save(ins, _head("TG-P1")).status_code == 403
    from mes.modules.sy.models import SyFunc, SyGroupFuncAuth

    with db() as s:  # 기능 권한 행만 지우면 읽고쓰기 화면 권한이 있어도 403
        f = s.query(SyFunc).filter_by(func_cd="QI.ITP.EDIT").one()
        for a in s.query(SyGroupFuncAuth).filter_by(func_seq=f.func_seq):
            s.delete(a)
    r = _save(qa, _head("TG-P2"))
    assert r.status_code == 403 and "QI.ITP.EDIT" in r.json()["message"]
    assert _act(qa, "submit", 1).status_code == 403
