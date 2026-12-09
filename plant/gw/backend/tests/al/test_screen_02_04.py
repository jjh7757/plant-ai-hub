"""02-04 전결규정 (02 5.4절, 4.4절, 7.5절 개정, 8.1·8.2절): 화면 권한, 판 목록·행·직책 서열·판 비교, [새 판 만들기]·저장·[확정]·[확정 취소]·[작성중 판 지우기],
기능 권한 `AL.REG.CONFIRM`과 2단계 인증 세션, `AL-REG-CHANGE` 알림, 엑셀."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.models import AlFinalReg
from gw.modules.fm.models import FmForm
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyFunc, SyGroupFuncAuth, SyUserGroup

URL = "/api/v1/gw/al/02-04"


@pytest.fixture()
def adm(make_user, login_as):
    make_user("t024adm", ["APPRADMIN"], emp_no="T024ADM")
    return login_as("t024adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t024aud", ["AUDIT"])
    return login_as("t024aud")


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t024sys", ["SYSADMIN"])
    return login_as("t024sys")


def q(c, key=None, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}, "key": key, "from": "regs" if key else None})
    assert r.status_code == 200, r.text
    return r.json()


def new_draft(c):
    r = c.post(URL + "/actions/new_draft", json={})
    assert r.status_code == 200, r.text
    return r.json()["result"]["reg_rev"]


def form_seq(db, cd):
    with db() as s:
        return s.scalar(select(FmForm.form_seq).where(FmForm.form_cd == cd))


def fill_for_confirm(c, rev, db, ap, *, days=3):
    """작성중 판에 개정 사유·근거 문서·적용 시작일을 채운다(근거 문서는 03의 완료된 일반 양식 문서)."""
    ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq(db, "GEN_DRAFT"), "status": "완료"}
    d = q(c, {"reg_rev": rev})
    h = dict(d["head"], change_reason="결재 한도 조정", basis_doc_id="DOC-1", effective_from=(clock.today() + timedelta(days=days)).isoformat())
    r = c.post(URL + "/save", json={"head": h, "sheets": {}})
    assert r.status_code == 200, r.text


def change_notices(db):
    with db() as s:
        return s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "AL-REG-CHANGE")).all()


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth(adm, auditor, sysadm, make_user, login_as):  # 8.1: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기, 일반 사원 불가
    d = adm.get(URL + "/def").json()
    assert d["auth"]["can_rw"] and [a["label"] for a in d["def"]["actions"]] == ["새 판 만들기", "확정", "확정 취소", "작성중 판 지우기"]
    for c in (auditor, sysadm):
        r = c.get(URL + "/def").json()
        assert r["auth"]["can_read"] and not r["auth"]["can_rw"] and r["def"]["actions"] == []
        assert not ({"delete_row"} & set(r["def"]["buttons"]))
        assert c.post(URL + "/actions/new_draft", json={}).status_code == 403
        assert c.post(URL + "/save", json={"head": {"reg_rev": 1}, "sheets": {}}).status_code == 403
    make_user("t024gen", [])
    assert login_as("t024gen").get(URL + "/def").status_code == 403


# ---------------------------------------------------------------- 5.4 조회

def test_54_definition(adm):  # 5.4: 탭·시트 열·조회조건
    d = adm.get(URL + "/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["행", "직책 서열", "판 비교"]
    assert [f["label"] for f in d["cond"]] == ["오늘 적용 판", "비교 판 A", "비교 판 B"]
    vis = lambda sid: [c["label"] for sh in d["sheets"] if sh["id"] == sid for c in sh["columns"] if not c.get("hidden")]  # noqa: E731
    assert vis("rows") == ["행", "양식", "금액 없음", "금액 이상(원)", "금액 미만(원)", "전결 최소 직책", "대결자 전결", "뜻"]
    assert vis("ranks") == ["직책", "서열", "쓰는 행 수"] and vis("regs") == ["판 번호", "규정 이름", "상태", "적용 시작일", "오늘 적용"]
    hl = [f["label"] for f in d["head"]["fields"]]
    assert hl == ["판 번호", "규정 이름", "상태", "적용 시작일", "개정 사유", "근거 결재 문서 ID", "근거 문서 요약", "확정자", "확정일시", "확정 취소 사유",
                  "대체된 날", "최종작업일시"]


def test_54_list_and_detail(adm):  # 판 목록(판 번호·상태·적용 시작일·오늘 적용), 1판의 행 15·서열 6
    r = q(adm)
    [x] = r["sheets"]["regs"]["rows"]
    assert (x["reg_rev"], x["status_nm"], x["today_applied"]) == (1, "확정", True) and r["head"] is None
    d = q(adm, {"reg_rev": 1})
    h = d["head"]
    assert (h["reg_rev"], h["status_nm"], h["reg_name"]) == (1, "확정", x["reg_name"]) and h["confirmed_at"]
    assert len(d["sheets"]["rows"]["rows"]) == 15 and len(d["sheets"]["ranks"]["rows"]) == 6
    r2 = d["sheets"]["rows"]["rows"][1]
    assert r2["form_cd"] and r2["min_duty_cd_nm"] == "본부장" and r2["amount_from"] == "50000000"
    ranks = {k["duty_cd_nm"]: k for k in d["sheets"]["ranks"]["rows"]}
    assert ranks["대표"]["rank_no"] > ranks["본부장"]["rank_no"] and ranks["본부장"]["used_rows"] >= 1


def test_54_today_only_filter(adm):  # 조회조건 ☐오늘 적용 판
    new_draft(adm)
    assert len(q(adm)["sheets"]["regs"]["rows"]) == 2
    only = q(adm, cond={"today_only": True})["sheets"]["regs"]["rows"]
    assert [x["reg_rev"] for x in only] == [1]


# ---------------------------------------------------------------- 4.4·7.5 개정

def test_44_new_draft_copies_and_opens(adm):  # [새 판 만들기]: 지금 판 복사, 작성중, 적용 시작일 = 오늘 + 최소 일수
    r = adm.post(URL + "/actions/new_draft", json={})
    b = r.json()
    assert b["result"]["reg_rev"] == 2 and b["open"] == {"program_id": "02-04", "key": {"reg_rev": 2}}
    d = q(adm, {"reg_rev": 2})
    assert d["head"]["status_nm"] == "작성중" and len(d["sheets"]["rows"]["rows"]) == 15 and len(d["sheets"]["ranks"]["rows"]) == 6
    assert d["head"]["effective_from"] == (clock.today() + timedelta(days=1)).isoformat()


def test_54_rule1_confirmed_rev_cannot_be_edited(adm):  # 5.4 ①: 확정 판은 고칠 수 없다(저장·지우기 모두 409)
    d = q(adm, {"reg_rev": 1})
    r = adm.post(URL + "/save", json={"head": dict(d["head"], reg_name="몰래 바꿈"), "sheets": {}})
    assert r.status_code == 409
    assert adm.post(URL + "/actions/delete_draft", json={"key": {"reg_rev": 1}}).status_code == 409


def test_54_save_head_rows_ranks(adm, db):  # 작성중 판 고치기: 머리, 행(U·D·A), 직책 서열(U·A)
    rev = new_draft(adm)
    d = q(adm, {"reg_rev": rev})
    h = dict(d["head"], reg_name="개정안", change_reason="사유")
    rows = d["sheets"]["rows"]["rows"]
    gen = form_seq(db, "GEN_DRAFT")
    changes = [dict(rows[0], _state="D"), dict(rows[1], _state="U", remark="바꾼 뜻", delegate_final_yn=False),
               {"_state": "A", "form_seq": gen, "no_amount_yn": True, "min_duty_cd": code("2005", "대표"), "delegate_final_yn": True,
                "remark": "새 행"}]
    ranks = d["sheets"]["ranks"]["rows"]
    rk = [dict(ranks[0], _state="U", rank_no=ranks[0]["rank_no"] + 100)]
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"rows": changes, "ranks": rk}})
    assert r.status_code == 200, r.text
    d2 = q(adm, {"reg_rev": rev})
    assert d2["head"]["reg_name"] == "개정안" and len(d2["sheets"]["rows"]["rows"]) == 15  # 15 - 1 + 1
    assert any(x["remark"] == "새 행" for x in d2["sheets"]["rows"]["rows"]) and any(x["remark"] == "바꾼 뜻" for x in d2["sheets"]["rows"]["rows"])
    assert ranks[0]["duty_cd"] in {x["duty_cd"] for x in d2["sheets"]["ranks"]["rows"]}
    assert {x["rank_no"] for x in d2["sheets"]["ranks"]["rows"]} >= {ranks[0]["rank_no"] + 100}
    assert len(q(adm, {"reg_rev": 1})["sheets"]["rows"]["rows"]) == 15  # 1판은 그대로


def test_54_save_row_error_points_to_request_row(adm, db):  # 422의 행 번호는 요청의 행 순서
    rev = new_draft(adm)
    d = q(adm, {"reg_rev": rev})
    bad = {"_state": "A", "form_seq": 987654, "no_amount_yn": True, "min_duty_cd": code("2005", "대표")}
    h = dict(d["head"], change_reason="사유")
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"rows": [dict(d["sheets"]["rows"]["rows"][0], _state="U"), bad]}})
    assert r.status_code == 422
    e = [x for x in r.json()["errors"] if x["block"] == "rows"]
    assert e and e[0]["row"] == 1 and e[0]["field"] == "form_seq"


def test_54_optimistic_lock(adm, db):  # 다른 사람이 먼저 고쳤으면 409
    from datetime import datetime
    rev = new_draft(adm)
    with db() as s:
        s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == rev)).one().updated_at = datetime(2029, 1, 1)
        s.commit()
    h = dict(q(adm, {"reg_rev": rev})["head"], change_reason="사유")
    with db() as s, clock.freeze(datetime(2030, 1, 1)):  # 그 사이 다른 사람이 고쳤다
        s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == rev)).one().reg_name = "먼저 고침"
        s.commit()
    assert adm.post(URL + "/save", json={"head": dict(h, reg_name="늦은 저장"), "sheets": {}}).status_code == 409


def test_54_delete_draft(adm, db):  # [작성중 판 지우기]: 행·서열까지 지운다
    rev = new_draft(adm)
    assert adm.post(URL + "/actions/delete_draft", json={"key": {"reg_rev": rev}}).status_code == 200
    assert [x["reg_rev"] for x in q(adm)["sheets"]["regs"]["rows"]] == [1]
    assert adm.post(URL + "/actions/delete_draft", json={"key": {}}).status_code == 422


def test_54_rule2_confirm_checks(adm, db, ap):  # 5.4 ②: 개정 사유·근거 문서가 없으면 확정이 막힌다(422, 한 줄씩)
    rev = new_draft(adm)
    r = adm.post(URL + "/actions/confirm", json={"key": {"reg_rev": rev}})
    assert r.status_code == 422
    msgs = " ".join(e["message"] for e in r.json()["errors"])
    assert "개정 사유" in msgs and "근거 결재 문서 ID" in msgs
    h = q(adm, {"reg_rev": rev})["head"]
    adm.post(URL + "/save", json={"head": dict(h, change_reason="사유", basis_doc_id="NONE", effective_from=clock.today().isoformat()), "sheets": {}})
    r = adm.post(URL + "/actions/confirm", json={"key": {"reg_rev": rev}})
    assert r.status_code == 422 and "소급" in " ".join(e["message"] for e in r.json()["errors"])  # 적용 시작일 < 오늘 + 1


def test_54_confirm_and_unconfirm(adm, db, ap):  # [확정]: 판이 확정되고 확정자·일시가 남고 AL-REG-CHANGE가 간다. [확정 취소]: 적용 시작일 전에만, 사유 필수
    rev = new_draft(adm)
    fill_for_confirm(adm, rev, db, ap)
    ap.briefs["DOC-1"]["title"] = "전결 규정 개정 품의"
    n0 = len(change_notices(db))
    r = adm.post(URL + "/actions/confirm", json={"key": {"reg_rev": rev}})
    assert r.status_code == 200, r.text
    h = q(adm, {"reg_rev": rev})["head"]
    assert h["status_nm"] == "확정" and h["confirmed_at"] and h["confirmed_by_nm"] and "전결 규정 개정 품의" in h["basis_doc_text"]
    assert len(change_notices(db)) > n0  # ③ 보안감사·결재관리자에게 필수 알림
    assert adm.post(URL + "/actions/confirm", json={"key": {"reg_rev": rev}}).status_code == 409  # 이미 확정
    assert adm.post(URL + "/save", json={"head": dict(h, reg_name="x"), "sheets": {}}).status_code == 409  # ① 확정 판은 고칠 수 없다
    # 확정 취소: 사유 필수
    assert adm.post(URL + "/actions/unconfirm", json={"key": {"reg_rev": rev}, "params": {}}).status_code == 422
    r = adm.post(URL + "/actions/unconfirm", json={"key": {"reg_rev": rev}, "params": {"reason": "근거 문서 오류"}})
    assert r.status_code == 200, r.text
    h = q(adm, {"reg_rev": rev})["head"]
    assert h["status_nm"] == "작성중" and h["unconfirm_reason"] == "근거 문서 오류" and h["confirmed_at"] is None


def test_54_unconfirm_blocked_after_effective(adm, db):  # 적용이 시작된 판(1판)은 확정 취소를 할 수 없다
    r = adm.post(URL + "/actions/unconfirm", json={"key": {"reg_rev": 1}, "params": {"reason": "x"}})
    assert r.status_code == 409


def test_82_confirm_needs_function_authority(adm, db, ap, make_user, login_as):  # 8.2: 기능 권한 AL.REG.CONFIRM이 없으면 버튼이 숨고 API가 거절한다
    rev = new_draft(adm)
    fill_for_confirm(adm, rev, db, ap)
    with db() as s:
        func = s.scalars(select(SyFunc).where(SyFunc.func_cd == "AL.REG.CONFIRM")).one()
        grp = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.query(SyGroupFuncAuth).filter(SyGroupFuncAuth.func_seq == func.func_seq, SyGroupFuncAuth.group_seq == grp.group_seq).delete()
        s.commit()
    d = adm.get(URL + "/def").json()["def"]
    assert [a["label"] for a in d["actions"]] == ["새 판 만들기", "작성중 판 지우기"]  # 확정·확정 취소 버튼이 숨는다
    assert adm.post(URL + "/actions/confirm", json={"key": {"reg_rev": rev}}).status_code == 403
    assert adm.post(URL + "/actions/unconfirm", json={"key": {"reg_rev": rev}, "params": {"reason": "x"}}).status_code == 403


def test_82_confirm_needs_2fa_session(adm, db, ap, make_user, login_as, app):  # 8.2·8.4: 2단계 인증을 마치지 않은 세션은 결재관리자여도 확정할 수 없다
    from fastapi.testclient import TestClient
    from tests.conftest import PASSWORD
    make_user("t024weak", ["APPRADMIN"], emp_no="T024WEAK")
    c = TestClient(app)
    r = c.post("/api/v1/gw/auth/login", json={"user_id": "t024weak", "password": PASSWORD})
    assert r.json()["next"] == "mfa"  # 인증번호를 넣지 않는다: 2단계 인증 전의 세션
    # 2단계 인증 전에는 일반 업무 API를 쓸 수 없다(세션이 열리지 않는다)
    assert c.get(URL + "/def").status_code in (401, 403)


# ---------------------------------------------------------------- 판 비교

def test_54_compare_tab(adm, db):  # [판 비교]: 두 판의 행·직책 서열 차이(더함·뺌·바뀜)
    rev = new_draft(adm)
    d = q(adm, {"reg_rev": rev})
    rows = d["sheets"]["rows"]["rows"]
    r = adm.post(URL + "/save", json={"head": dict(d["head"], change_reason="사유"),
                                      "sheets": {"rows": [dict(rows[1], _state="U", min_duty_cd=code("2005", "대표")), dict(rows[0], _state="D")]}})
    assert r.status_code == 200, r.text
    r = q(adm, cond={"cmp_a": 1, "cmp_b": rev})
    diff = r["sheets"]["diff"]["rows"]
    assert {x["change"] for x in diff} >= {"뺌", "바뀜"} and any("전결 최소 직책" in x["detail"] for x in diff)
    both = q(adm, {"reg_rev": rev}, cond={"cmp_a": 1, "cmp_b": rev})
    assert len(both["sheets"]["diff"]["rows"]) == len(diff)  # 판을 고르고 있어도 같은 차이가 온다
    assert q(adm, cond={"cmp_a": 1})["sheets"]["diff"]["rows"] == []
    assert q(adm, cond={"cmp_a": 1, "cmp_b": 1})["sheets"]["diff"]["rows"] == []  # 같은 판은 차이가 없다
    assert adm.post(URL + "/query", json={"cond": {"cmp_a": 1, "cmp_b": 99}}).status_code == 404


# ---------------------------------------------------------------- 엑셀

def test_54_excel_today_rev(adm):  # ④ 엑셀은 오늘 적용되는 판을 낸다
    r = adm.get(URL + "/excel")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert len(r.content) > 1000
