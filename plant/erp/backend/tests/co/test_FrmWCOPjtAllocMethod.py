"""프로젝트제조배부방법등록 (ERP 06 5.9절, 3.7절, 7.4·7.11절)."""

import json

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.co.models import CoAllocBasis, CoAllocMethod, CoAllocMethodRow, CoClose, CoCloseRun, CoCostAcct, CoCostCenter
from erp.modules.da.models import DaAccUnit

from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/co/FrmWCOPjtAllocMethod"
YM = "202612"


@pytest.fixture()
def env(admin, db):
    with db() as s:
        acc = s.scalars(select(DaAccUnit).order_by(DaAccUnit.acc_unit_seq)).first().acc_unit_seq

        def ccs(cls):
            return [c.cc_seq for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_class == code("8001", cls, session=s),
                                                                          CoCostCenter.use_yn == True).order_by(CoCostCenter.cc_code))]  # noqa: E712

        common, indirect = ccs("프로젝트공통"), ccs("프로젝트간접")
        assert len(common) >= 2 and len(indirect) >= 3
        basis = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one().basis_seq
        acct = s.scalars(select(CoCostAcct).order_by(CoCostAcct.cost_acct_name)).all()
        kinds = {k: code("8008", k, session=s) for k in ("자원동인법", "직접원가법", "지정법", "정율법")}
        scopes = {k: code("8009", k, session=s) for k in ("분류전체", "지정목록")}
    pjt = make_confirmed_project(admin, db, units=2)
    with db() as s:
        act = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == pjt.pjt_seq)).one().cc_seq
    return {"acc": acc, "common": common, "indirect": indirect, "act": act, "basis": basis, "accts": [a.cost_acct_seq for a in acct[:3]],
            "kinds": kinds, "scopes": scopes, "pjt": pjt}


def _cond(env, ym=YM):
    return {"acc_unit_seq": env["acc"], "yyyymm": ym}


def _tree(c, env, ym=YM):
    r = c.post(f"{P}/query", json={"cond": _cond(env, ym)})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["tree"]["rows"]


def _doc(c, env, mseq, ym=YM):
    r = c.post(f"{P}/query", json={"cond": _cond(env, ym), "key": {"method_seq": mseq}})
    assert r.status_code == 200, r.text
    return r.json()


def _head(env, name, method, step=1, ym=YM, **kw):
    return {"_state": "A", "acc_unit_seq": env["acc"], "yyyymm": ym, "step_no": step, "alloc_name": name, "method": env["kinds"][method], **kw}


def _rate(env, from_cc, to_cc, rate, acct=None):
    return {"_state": "A", "from_cc_seq": from_cc, "to_cc_seq": to_cc, "rate": rate, "cost_acct_seq": acct}


def _res(env, from_cc, scope="분류전체", basis=None, acct=None, to_cc=None):
    return {"_state": "A", "from_cc_seq": from_cc, "cost_acct_seq": acct, "basis_seq": basis, "to_scope": env["scopes"][scope], "to_cc_seq": to_cc}


def _save(c, head, rows=None, rates=None):
    sheets = {}
    if rows is not None:
        sheets["rows"] = rows
    if rates is not None:
        sheets["rates"] = rates
    return c.post(f"{P}/save", json={"head": head, "sheets": sheets})


def _make(c, env, name="공통배부", method="지정법", step=1, ym=YM, rows=None, rates=None):
    if method == "지정법" and rates is None:
        rates = [_rate(env, env["common"][0], env["indirect"][0], "60"), _rate(env, env["common"][0], env["act"], "40")]
    r = _save(c, _head(env, name, method, step, ym), rows, rates)
    assert r.status_code == 200, r.text
    return r.json()["key"]["method_seq"]


def test_def(admin):  # 5.9 조회조건·머리·시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월"]
    assert [c["label"] for c in d["head"]["fields"] if not c.get("hidden")] == ["배부단계", "배부처리명", "배부방법"]
    sheets = {x["id"]: x for x in d["sheets"]}
    assert [c["label"] for c in sheets["rows"]["columns"] if not c.get("hidden")] == [
        "보내는 코스트센터", "원가계정과목", "배부기준", "받는 대상범위", "받는 코스트센터"]
    assert [c["label"] for c in sheets["rates"]["columns"] if not c.get("hidden")] == ["보내는 코스트센터", "원가계정과목", "받는 코스트센터", "비율"]
    assert d["layout"]["left"] == ["tree"] and sheets["tree"]["select_query"]
    assert [a["label"] for a in d["actions"]] == ["전월데이터복사", "↑", "↓"]


def test_tree_has_both_steps_and_unregistered_nodes(admin, env):  # 5.9 왼쪽 트리: 단계 + 미등록 노드
    rows = _tree(admin, env)
    labels = [r["node_label"] for r in rows]
    assert labels == ["1. 프로젝트공통 → 프로젝트간접/직접 배부방법등록", "미등록 프로젝트공통 코스트센터",
                      "2. 프로젝트간접 → 프로젝트직접 배부방법등록", "미등록 프로젝트간접 코스트센터"]
    assert rows[1]["unreg_cnt"] >= 2 and rows[3]["unreg_cnt"] >= 3
    r = admin.post(f"{P}/query", json={"cond": _cond(env), "key": {"node_id": "U1"}, "from": "tree"})
    cc = {x["cc_seq"] for x in r.json()["sheets"]["unreg"]["rows"]}
    assert set(env["common"]) <= cc and r.json()["head"] is None


def test_save_specified_rates_and_open_doc(admin, env):  # 5.9 지정법: 계정비율등록, 트리에 노드가 생기고 미등록에서 빠진다
    mseq = _make(admin, env, "생산관리 지정배부", "지정법")
    d = _doc(admin, env, mseq)
    assert d["head"]["alloc_name"] == "생산관리 지정배부" and d["head"]["step_no"] == 1
    rates = d["sheets"]["rates"]["rows"]
    assert {(r["to_cc_seq"], r["rate"]) for r in rates} == {(env["indirect"][0], "60"), (env["act"], "40")}
    assert rates[0]["from_cc_nm"] and rates[0]["cost_acct_nm"] == "모든 계정과목에 일괄적용" and d["sheets"]["rows"]["rows"] == []
    nodes = _tree(admin, env)
    assert any(n["node_id"] == f"M{mseq}" and n["node_label"] == "생산관리 지정배부" and n["depth"] == 1 for n in nodes)
    assert next(n for n in nodes if n["node_id"] == "U1")["unreg_cnt"] == len(env["common"]) - 1
    # 트리 행 키(node_id)로도 같은 문서가 열린다
    r = admin.post(f"{P}/query", json={"cond": _cond(env), "key": {"node_id": f"M{mseq}"}, "from": "tree"})
    assert r.json()["head"]["method_seq"] == mseq


def test_specified_rate_sum_must_be_100(admin, env):  # 5.9 규칙 ①
    r = _save(admin, _head(env, "합이 모자란 지정", "지정법"), rates=[_rate(env, env["common"][0], env["indirect"][0], "60"),
                                                          _rate(env, env["common"][0], env["act"], "39.99999")])
    assert r.status_code == 422 and "100" in r.json()["message"]
    assert not [n for n in _tree(admin, env) if n["node_kind"] == "배부방법"]  # 거절되면 하나도 저장되지 않는다
    # 원가계정마다 따로 100이어야 한다
    a1, a2 = env["accts"][:2]
    ok = [_rate(env, env["common"][0], env["indirect"][0], "100", a1), _rate(env, env["common"][0], env["indirect"][1], "70", a2),
          _rate(env, env["common"][0], env["act"], "30", a2)]
    assert _save(admin, _head(env, "계정별 지정", "지정법"), rates=ok).status_code == 200
    bad = [_rate(env, env["common"][1], env["indirect"][0], "100", a1), _rate(env, env["common"][1], env["indirect"][1], "70", a2)]
    assert _save(admin, _head(env, "계정별 지정 2", "지정법"), rates=bad).status_code == 422
    # 5자리 소수까지 합이 정확히 100
    assert _save(admin, _head(env, "소수 지정", "지정법"),
                 rates=[_rate(env, env["common"][1], env["indirect"][0], "33.33333"), _rate(env, env["common"][1], env["indirect"][1], "33.33333"),
                        _rate(env, env["common"][1], env["act"], "33.33334")]).status_code == 200


def test_resource_driver_and_direct_cost_methods(admin, env):  # 5.9 시트 (자원동인법·직접원가법)
    ind = env["indirect"]
    rows = [_res(env, ind[0], "분류전체", env["basis"]), _res(env, ind[1], "지정목록", env["basis"], to_cc=env["act"], acct=env["accts"][0])]
    m1 = _make(admin, env, "간접 자원동인", "자원동인법", step=2, rows=rows)
    got = _doc(admin, env, m1)["sheets"]["rows"]["rows"]
    assert len(got) == 2 and got[0]["basis_nm"] == "프로젝트 공수" and got[0]["to_scope_nm"] == "분류전체" and got[0]["to_cc_seq"] is None
    assert got[1]["to_cc_seq"] == env["act"] and got[1]["cost_acct_seq"] == env["accts"][0]
    m2 = _make(admin, env, "간접 직접원가", "직접원가법", step=2, rows=[_res(env, ind[2], "분류전체", env["basis"])])
    assert _doc(admin, env, m2)["sheets"]["rows"]["rows"][0]["basis_seq"] is None  # 직접원가법은 배부기준을 쓰지 않는다
    # 자원동인법은 배부기준이 필요하다
    r = _save(admin, _head(env, "기준 없음", "자원동인법", step=2), rows=[_res(env, ind[0], "분류전체", None)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "basis_seq"
    # 지정목록이면 받는 코스트센터가, 분류전체면 비워야
    r = _save(admin, _head(env, "목록 비음", "직접원가법", step=2), rows=[_res(env, ind[0], "지정목록")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "to_cc_seq"
    r = _save(admin, _head(env, "전체인데 지정", "직접원가법", step=2), rows=[_res(env, ind[0], "분류전체", to_cc=env["act"])])
    assert r.status_code == 422
    # 수기 기준도 프로젝트배부사용이면 된다. 프로젝트배부를 안 쓰는 기준은 안 된다
    with_db = admin.get("/api/v1/sy/codehelp/co_alloc_basis").json()["rows"]
    names = {x["co_alloc_basis_nm"] for x in with_db}
    assert {"프로젝트 공수", "정률법"} <= names and "작업공수" not in names


def test_same_sender_account_once_per_step(admin, env):  # 5.9 규칙 ②
    ind = env["indirect"]
    _make(admin, env, "첫 방법", "직접원가법", step=2, rows=[_res(env, ind[0], "분류전체")])
    r = _save(admin, _head(env, "둘째 방법", "직접원가법", step=2), rows=[_res(env, ind[0], "분류전체")])
    assert r.status_code == 422 and "한 번만" in r.json()["message"]
    # 원가계정이 다르면 된다. 같은 방법 안에서 받는 코스트센터를 나열하는 지정목록은 된다
    a = env["accts"][1]
    assert _save(admin, _head(env, "계정 지정", "직접원가법", step=2),
                 rows=[_res(env, ind[0], "지정목록", acct=a, to_cc=env["act"])]).status_code == 200
    # 같은 방법 안에서 같은 (보내는, 계정)을 분류전체로 두 번 쓰면 안 된다
    r = _save(admin, _head(env, "중복 행", "직접원가법", step=2), rows=[_res(env, ind[1], "분류전체"), _res(env, ind[1], "분류전체")])
    assert r.status_code == 422
    # 지정법도 같은 단계 안에서 (보내는, 계정)이 다른 방법과 겹치면 안 된다
    _make(admin, env, "공통 지정", "지정법", step=1)
    r = _save(admin, _head(env, "공통 지정 2", "지정법"), rates=[_rate(env, env["common"][0], env["indirect"][1], "100")])
    assert r.status_code == 422
    # 다른 달에는 된다
    _make(admin, env, "공통 지정", "지정법", step=1, ym="202701")


def test_center_classes_follow_the_step_table(admin, env):  # 3.7절 단계 표
    ind, com = env["indirect"], env["common"]
    # 1단계 보내는 쪽은 프로젝트공통이어야 한다
    r = _save(admin, _head(env, "잘못된 보내는 쪽", "지정법"), rates=[_rate(env, ind[0], env["act"], "100")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "from_cc_seq"
    # 2단계 받는 쪽은 프로젝트직접(활동센터)만
    r = _save(admin, _head(env, "잘못된 받는 쪽", "지정법", step=2), rates=[_rate(env, ind[0], ind[1], "100")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "to_cc_seq"
    # 2단계 직접원가법의 보내는 쪽에 공통은 안 된다
    r = _save(admin, _head(env, "2단계 공통", "직접원가법", step=2), rows=[_res(env, com[0], "분류전체")])
    assert r.status_code == 422
    # 정율법은 표준 제조원가(2차)라 프로젝트 배부에 쓰지 못한다
    r = admin.post(f"{P}/save", json={"head": {**_head(env, "정율", "지정법"), "method": env["kinds"]["정율법"]}, "sheets": {}})
    assert r.status_code == 422


def test_head_rules(admin, env):
    _make(admin, env, "이름 겹침")
    r = _save(admin, _head(env, "이름 겹침", "지정법", step=2), rates=[_rate(env, env["indirect"][0], env["act"], "100")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "alloc_name"
    r = _save(admin, _head(env, "단계 없음", "지정법", step=None))
    assert r.status_code == 422
    r = _save(admin, _head(env, "지정법 잘못된 시트", "지정법"), rows=[_res(env, env["common"][0], "분류전체")])
    assert r.status_code == 422 and "지정법은" in r.json()["message"]


def test_edit_existing_and_change_log(admin, env, db):  # 수정: 행 수정·추가·삭제, 방법을 바꾸면 명세를 다시 입력
    mseq = _make(admin, env, "수정 대상")
    d = _doc(admin, env, mseq)
    rates = d["sheets"]["rates"]["rows"]
    head = {**d["head"], "_state": "U", "alloc_name": "수정 뒤 이름"}
    r = _save(admin, head, rates=[{**rates[0], "_state": "U", "rate": "70"}, {**rates[1], "_state": "U", "rate": "30"}])
    assert r.status_code == 200 and r.json()["key"] == {"method_seq": mseq}
    d2 = _doc(admin, env, mseq)
    assert d2["head"]["alloc_name"] == "수정 뒤 이름" and {x["rate"] for x in d2["sheets"]["rates"]["rows"]} == {"70", "30"}
    # 합이 깨지는 수정은 거절되고 원래대로
    r = _save(admin, {**d2["head"], "_state": "U"}, rates=[{**d2["sheets"]["rates"]["rows"][0], "_state": "U", "rate": "10"}])
    assert r.status_code == 422
    assert {x["rate"] for x in _doc(admin, env, mseq)["sheets"]["rates"]["rows"]} == {"70", "30"}
    # 단계는 바꿀 수 없다
    r = _save(admin, {**d2["head"], "_state": "U", "step_no": 2})
    assert r.status_code == 422 and "단계" in r.json()["message"]
    # 방법을 바꾸면 남은 비율 행이 자원동인법 명세가 아니다
    r = _save(admin, {**d2["head"], "_state": "U", "method": env["kinds"]["직접원가법"]})
    assert r.status_code == 422
    # 비율 행을 지우고 방법을 바꾸며 새 명세를 넣는다
    r = _save(admin, {**d2["head"], "_state": "U", "method": env["kinds"]["직접원가법"]},
              rows=[_res(env, env["common"][0], "분류전체")], rates=[{**x, "_state": "D"} for x in _doc(admin, env, mseq)["sheets"]["rates"]["rows"]])
    assert r.status_code == 200, r.text
    assert len(_doc(admin, env, mseq)["sheets"]["rows"]["rows"]) == 1
    # 낙관적 잠금: 오래된 updated_at
    stale = {**_doc(admin, env, mseq)["head"], "_state": "U", "updated_at": "2020-01-01T00:00:00"}
    assert _save(admin, stale).status_code == 409
    with db() as s:  # 변경 이력이 쌓인다(모델 `__change_log__`)
        from erp.modules.sy.models import SyDataChangeLog

        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "co_alloc_method",
                                                       SyDataChangeLog.row_key == str(mseq))).first() is not None


def test_delete(admin, env, db):
    mseq = _make(admin, env, "지울 방법")
    r = admin.post(f"{P}/delete", json={"key": {"method_seq": mseq}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(CoAllocMethod, mseq) is None
        assert s.scalars(select(CoAllocMethodRow).where(CoAllocMethodRow.method_seq == mseq)).first() is None
    assert admin.post(f"{P}/delete", json={"key": {"method_seq": mseq}}).status_code == 404
    assert next(n for n in _tree(admin, env) if n["node_id"] == "U1")["unreg_cnt"] == len(env["common"])


def test_move_up_down_within_a_step(admin, env):  # 5.9 ↑ ↓ 같은 단계 안 순서
    ind = env["indirect"]
    a = _make(admin, env, "순서 A", "직접원가법", 2, rows=[_res(env, ind[0])])
    b = _make(admin, env, "순서 B", "직접원가법", 2, rows=[_res(env, ind[1])])
    c = _make(admin, env, "순서 C", "직접원가법", 2, rows=[_res(env, ind[2])])
    other = _make(admin, env, "1단계 방법", "지정법", 1)

    def order():
        return [n["method_seq"] for n in _tree(admin, env) if n["node_kind"] == "배부방법"]

    assert order() == [other, a, b, c]  # 단계 → 순서
    r = admin.post(f"{P}/actions/move_up", json={"key": {"method_seq": c}})
    assert r.status_code == 200, r.text
    assert order() == [other, a, c, b]
    admin.post(f"{P}/actions/move_down", json={"key": {"method_seq": a}})
    assert order() == [other, c, a, b]
    r = admin.post(f"{P}/actions/move_up", json={"key": {"method_seq": c}})  # 맨 위에서 더 올리면 그대로
    assert r.status_code == 200 and "맨 위" in r.json()["message"] and order() == [other, c, a, b]
    r = admin.post(f"{P}/actions/move_down", json={"key": {"method_seq": b}})
    assert "맨 아래" in r.json()["message"]
    assert order()[0] == other  # 다른 단계는 건드리지 않는다
    assert admin.post(f"{P}/actions/move_up", json={"key": {}}).status_code == 422


def test_copy_prev_month(admin, env, db):  # 5.9 [전월데이터복사]
    ind = env["indirect"]
    r = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env, "202701")})
    assert r.status_code == 422 and "등록한 배부방법이 없습니다" in r.json()["message"]
    g = _make(admin, env, "공통 지정", "지정법", 1, ym="202612")
    d = _make(admin, env, "간접 직접", "직접원가법", 2, ym="202612", rows=[_res(env, ind[0], "분류전체")])
    r = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env, "202701")})
    assert r.status_code == 200 and "2건" in r.json()["message"], r.text
    nodes = [n for n in _tree(admin, env, "202701") if n["node_kind"] == "배부방법"]
    assert [n["node_label"] for n in nodes] == ["공통 지정", "간접 직접"] and {n["method_seq"] for n in nodes}.isdisjoint({g, d})
    new_g = next(n["method_seq"] for n in nodes if n["node_label"] == "공통 지정")
    assert {x["rate"] for x in _doc(admin, env, new_g, "202701")["sheets"]["rates"]["rows"]} == {"60", "40"}
    assert admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env, "202701")}).status_code == 409  # 이미 있다
    # 연도가 바뀌어도 전월(202612 → 202701)을 찾았고, 2월은 1월을 전월로 삼는다
    assert admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env, "202702")}).status_code == 200
    assert admin.post(f"{P}/actions/copy_prev", json={"cond": {}}).status_code == 422


def test_closed_month_blocks_everything(admin, env, db):  # 5.9 규칙 ⑤·7.11
    ind = env["indirect"]
    mseq = _make(admin, env, "마감 전 방법")
    d = _doc(admin, env, mseq)
    with db() as s:
        s.add(CoClose(acc_unit_seq=env["acc"], yyyymm=YM, close_kind=code("8004", "PJT", session=s), is_closed=True, closed_at=clock.now()))
    for r in (_save(admin, _head(env, "마감 뒤 새 방법", "직접원가법", 2), rows=[_res(env, ind[0])]),
              _save(admin, {**d["head"], "_state": "U", "alloc_name": "고침"}),
              admin.post(f"{P}/delete", json={"key": {"method_seq": mseq}}),
              admin.post(f"{P}/actions/move_down", json={"key": {"method_seq": mseq}}),
              admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)})):
        assert r.status_code == 409 and "마감" in r.json()["message"], r.text
    assert _doc(admin, env, mseq)["head"]["alloc_name"] == "마감 전 방법"  # 조회는 된다
    _make(admin, env, "다른 달은 된다", ym="202701")


def test_run_note_when_close_already_ran(admin, env, db):  # 7.11: 결산이 이미 실행된 달은 막지 않고 알린다
    with db() as s:
        s.add(CoCloseRun(acc_unit_seq=env["acc"], yyyymm=YM, close_kind=code("8004", "PJT", session=s), status=code("8005", "완료", session=s)))
    r = _save(admin, _head(env, "결산 뒤 입력", "지정법"), rates=[_rate(env, env["common"][0], env["act"], "100")])
    assert r.status_code == 200 and "결산이 이미 완료" in r.json()["message"]
    r = _save(admin, _head(env, "다른 달", "지정법", ym="202701"), rates=[_rate(env, env["common"][0], env["act"], "100")])
    assert "결산" not in r.json()["message"]


def test_wrong_month_or_account_unit_doc_is_rejected(admin, env):
    mseq = _make(admin, env, "달 확인")
    r = admin.post(f"{P}/query", json={"cond": _cond(env, "202701"), "key": {"method_seq": mseq}})
    assert r.status_code == 422


def test_permissions(make_user, login_as, env):  # 8절: 원가 읽고쓰기, 회계 읽기
    make_user("co_acc9", ["회계"])
    c = login_as("co_acc9")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c, _head(env, "권한 없음", "지정법"), rates=[_rate(env, env["common"][0], env["act"], "100")]).status_code == 403
    assert c.post(f"{P}/query", json={"cond": _cond(env)}).status_code == 200
    assert c.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)}).status_code == 403
    make_user("co_cost9", ["원가"])
    w = login_as("co_cost9")
    assert w.get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert _save(w, _head(env, "원가 담당", "지정법"), rates=[_rate(env, env["common"][0], env["act"], "100")]).status_code == 200


def test_cost_acct_codehelp(admin):
    r = admin.get("/api/v1/sy/codehelp/co_cost_acct", params={"q": "급여", "ctx": json.dumps({"cost_elem": "노무비"})})
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert rows and all("급여" in x["co_cost_acct_nm"] and x["cost_elem_nm"] == "노무비" for x in rows)


def test_change_log_button(admin, env):  # 변경내역 버튼: 배부방법 머리·명세 둘 다 그 방법의 키로 찾는다
    mseq = _make(admin, env, "이력 방법")
    r = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWCOPjtAllocMethod", "table": "co_alloc_method,co_alloc_method_row", "key": str(mseq)})
    assert r.status_code == 200, r.text
    assert {x["table"] for x in r.json()["rows"]} == {"co_alloc_method", "co_alloc_method_row"}
