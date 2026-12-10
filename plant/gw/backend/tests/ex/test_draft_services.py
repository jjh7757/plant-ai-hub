"""04 7.5 `ex_draft_check`, 9.3 `ex_draft_get`·`ex_form_open_drafts`·`ex_is_erp_form`, 4.2 작성 건을 닫는 처리, 7.10 `EX.DRAFT.EXPIRE`,
7.13 시험 seed 사례 (1) 유효 시각이 지나 만료된 작성 건."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.jobs import JOBS, run_task_now

from gw.modules.ap import hooks
from gw.modules.ap.models import ApDoc
from gw.modules.ap.submit import ap_submit
from gw.modules.ex import drafts as ex
from gw.modules.ex.models import ExDraft
from gw.modules.fm.services import form_get, form_set_use, form_usage
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyAttachFile, SyJobRun, SyUser

from . import samples as sm
from .conftest import token_of
from .test_compose_open import alerts, draft, logs, make_draft, opn

NOW = datetime(2026, 11, 18, 9, 12, 4)


def seq_of(db, draft_no) -> int:
    with db() as s:
        return s.scalars(select(ExDraft.draft_seq).where(ExDraft.draft_no == draft_no)).one()


def user_of(db, emp) -> int:
    with db() as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.user_id == emp)).one()


# ---------------------------------------------------------------- 9.3 등록과 출력


def test_93_hooks_registered_for_03_and_02(post, db):  # 9.3절: 03이 부르는 ex_draft_get·ex_draft_check, 02가 부르는 open_drafts·is_erp를 등록했다
    assert hooks.EX_HOOKS["ex_draft_get"] is ex.ex_draft_get and hooks.EX_HOOKS["ex_draft_check"] is ex.ex_draft_check
    post(sm.pur_pms())
    with db() as s:
        f = form_get("ERP_PJT_PUR", session=s)["form_seq"]
        u = form_usage(f)
    assert u["drafts"] == 1 and u["is_erp"] is True and u["doc_kind_cd"] == "ApprovalReqPMS" and u["map_use"] is True
    assert JOBS["EX.DRAFT.EXPIRE"] is not None  # 예약 작업 처리도 등록되어 있다


def test_93_draft_get_output(post, db):  # 9.3절 ex_draft_get 출력: 이름·값(03 doc_create_from_draft가 읽는 키)
    clock.set_frozen(NOW)
    b = post(sm.pur_pms()).json()
    with db() as s:
        g = ex.ex_draft_get(seq_of(db, b["draft_no"]), session=s)
        assert set(g) >= {"draft_seq", "status", "drafter_emp_no", "form_cd", "doc_kind_cd", "erp_doc_no", "appr_round", "title", "body",
                          "body_hash", "amount", "pjt_no", "pjt_pm_emp_no", "sec_grade", "data_origin", "draft_dept_cd",
                          "attach_group_seq", "suggested", "expires_at", "draft_no", "doc_kind_name", "submit_deadline"}
        assert (g["status"], g["drafter_emp_no"], g["form_cd"], g["doc_kind_cd"], g["appr_round"]) == (
            "작성중", sm.LEE, "ERP_PJT_PUR", "ApprovalReqPMS", 2)
        assert g["sec_grade"] == "대외비" and g["data_origin"] == "자사" and g["doc_kind_name"] == "(PMS)구매품의"
        assert g["expires_at"] == datetime(2026, 11, 18, 9, 42, 4) and g["submit_deadline"] == datetime(2026, 11, 18, 9, 40, 4)  # 유효 시각 − 2분
        assert g["suggested"]["steps"] and isinstance(g["body"], dict) and ex.ex_draft_get(999999, session=s) is None
        assert str(g["amount"]) in ("168300000", "168300000.00000")


def test_93_form_open_drafts_and_is_erp(post, db):  # 9.3절 02가 부르는 처리·7.1 양식이 꺼질 때: 작성중 건 수, 연동 양식 여부
    with db() as s:
        pur, slip, gen = (form_get(c, session=s)["form_seq"] for c in ("ERP_PJT_PUR", "ERP_SLIP", "GEN_DRAFT"))
        assert ex.ex_form_open_drafts(pur, session=s) == {"drafts": 0, "doc_kind_cd": "ApprovalReqPMS"}
        assert ex.ex_is_erp_form(slip, session=s) == {"is_erp": True, "doc_kind_cd": "Slip", "map_use": True}
        assert ex.ex_is_erp_form(gen, session=s) == {"is_erp": False, "doc_kind_cd": None, "map_use": None}
    post(sm.pur_pms())
    with db() as s:
        assert ex.ex_form_open_drafts(pur, session=s)["drafts"] == 1
        with pytest.raises(Conflict, match="연동 작성 건"):  # 02 7.1의 진행 중 잠금에 작성 건을 더했다
            form_set_use(pur, False, session=s)
        form_set_use(slip, False, session=s)  # 작성 건이 없는 연동 양식은 끌 수 있다


# ---------------------------------------------------------------- 7.5 ex_draft_check


def test_75_check_ok_and_deadline(post, db):  # 7.5: 모두 통과하면 ok, submit_deadline = 유효 시각 − ex.submit_margin_min
    clock.set_frozen(NOW)
    n = seq_of(db, post(sm.pur_pms()).json()["draft_no"])
    with db() as s:
        r = ex.ex_draft_check(n, user_of(db, sm.LEE), session=s)
        assert r == {"ok": True, "reason": None, "submit_deadline": datetime(2026, 11, 18, 9, 40, 4)}
        assert ex.ex_draft_check(n, session=s)["ok"]  # user_seq 없음(AP.DAILY): 기안자 검사를 건너뛴다


def test_75_check_3_expired_by_margin_boundary(post, db):  # 7.5 #3: at ≥ 유효 시각 − 여유 → 만료(경계는 만료). 7.13 사례(1)의 14:33:12
    clock.set_frozen(NOW)
    n = seq_of(db, post(sm.pur_pms()).json()["draft_no"])
    dl = datetime(2026, 11, 18, 9, 40, 4)
    with db() as s:
        assert ex.ex_draft_check(n, session=s, at=dl - timedelta(seconds=1))["ok"]
        r = ex.ex_draft_check(n, session=s, at=dl)
        assert (r["ok"], r["reason"], r["submit_deadline"]) == (False, "만료", dl)
        clock.set_frozen(dl)  # at을 안 주면 지금
        assert ex.ex_draft_check(n, session=s)["reason"] == "만료"
        s.get(ExDraft, n).status = code("4501", "만료")
        assert ex.ex_draft_check(n, session=s, at=NOW)["reason"] == "만료"  # 상태가 만료면 시각과 상관없이


def test_75_check_order_canceled_submitted_other_drafter(post, db):  # 7.5 #1·#2·#4: 취소 → 이미 상신 → (만료) → 다른 기안자. 위에서부터 처음 걸리는 것
    n = seq_of(db, post(sm.pur_pms()).json()["draft_no"])
    with db() as s:
        assert ex.ex_draft_check(n, user_of(db, sm.JO), session=s)["reason"] == "다른 기안자"
        ex.draft_mark_submitted(n, 5, session=s)
        assert ex.ex_draft_check(n, user_of(db, sm.JO), session=s)["reason"] == "이미 상신"  # 다른 기안자보다 앞
    m = seq_of(db, post(sm.slip()).json()["draft_no"])
    with db() as s:
        ex.draft_cancel(m, "신고", None, session=s)
        assert ex.ex_draft_check(m, user_of(db, sm.JO), session=s)["reason"] == "취소"
        assert ex.ex_draft_check(98765, session=s)["ok"] is False


def test_75_check_5_mapping_or_form_off(post, db):  # 7.5 #5: 매핑 사용 꺼짐 또는 양식 사용 안 함 → 매핑 사용 안 함
    from gw.modules.ex.models import ExDocMap
    from gw.modules.fm.models import FmForm

    n = seq_of(db, post(sm.slip()).json()["draft_no"])
    with db() as s:
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "Slip")).one().use_yn = False
        assert ex.ex_draft_check(n, session=s)["reason"] == "매핑 사용 안 함"
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "Slip")).one().use_yn = True
        assert ex.ex_draft_check(n, session=s)["ok"]
        s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_SLIP")).one().use_yn = False
        assert ex.ex_draft_check(n, session=s)["reason"] == "매핑 사용 안 함"


def test_75_check_6_7_attachments(post, db, put_env):  # 7.5 #6·#7: 첨부 가져오기 대기 → 첨부 받는 중, 실패 → 첨부 실패, 모두 끝나면 통과
    put_env("if.erp_base_url", "http://erp.test")
    p = sm.pur_pms()
    p["attachments"] = [sm.attachment()]
    n = seq_of(db, post(p).json()["draft_no"])
    with db() as s:
        assert ex.ex_draft_check(n, session=s)["reason"] == "첨부 받는 중"
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.erp_file_ref.is_not(None))).one()
        f.fetch_status = "실패"
        assert ex.ex_draft_check(n, session=s)["reason"] == "첨부 실패"
        f.fetch_status = "완료"
        assert ex.ex_draft_check(n, session=s)["ok"]


# ---------------------------------------------------------------- 4.2 닫는 처리


def test_42_mark_submitted_and_cancel_rules(post, db):  # 4.2: 상신됨으로 닫기(작성중만, doc_seq·상신 일시 저장, 토큰 지움), 취소(작성중만, 사유 필수 200자, 토큰 지움)
    clock.set_frozen(NOW)
    n = seq_of(db, post(sm.pur_pms()).json()["draft_no"])
    with db() as s:
        d = ex.draft_mark_submitted(n, 42, session=s)
        assert code_name(d.status) == "상신됨" and d.doc_seq == 42 and d.submitted_at == NOW and d.token_hash is None
        with pytest.raises(Conflict):
            ex.draft_mark_submitted(n, 42, session=s)
        with pytest.raises(Conflict):
            ex.draft_cancel(n, "사유", None, session=s)
        with pytest.raises(NotFound):
            ex.draft_mark_submitted(98765, 1, session=s)
    m = seq_of(db, post(sm.slip()).json()["draft_no"])
    with db() as s:
        for bad in ("", "  ", "가" * 201):
            with pytest.raises(Invalid):
                ex.draft_cancel(m, bad, None, session=s)
        d = ex.draft_cancel(m, "주소가 새었다는 신고", user_of(db, "110008"), session=s)
        assert code_name(d.status) == "취소" and d.token_hash is None and d.token_void_reason == "취소"
        assert d.closed_at == NOW and d.close_reason == "주소가 새었다는 신고"


def test_42_cancel_alert_to_drafter_and_audit(post, db):  # 7.11 EX-DRAFT-CANCELED: 기안자·보안감사. 카드에 취소한 사람·사유, 토큰 없음
    b = post(sm.slip()).json()
    with db() as s:
        ex.draft_cancel(seq_of(db, b["draft_no"]), "기안자 휴직", user_of(db, "090011"), session=s)  # 임수빈(결재관리자)이 취소
    a = alerts(db, "EX-DRAFT-CANCELED")
    assert [x[0] for x in a] == [sm.HWANG, sm.YUN]
    assert "임수빈" in a[0][1] and "기안자 휴직" in a[0][1] and b["draft_no"] in a[0][1] and token_of(b) not in a[0][1]


# ---------------------------------------------------------------- 7.10 EX.DRAFT.EXPIRE


def test_710_expire_job_marks_expired_and_alerts_only_opened(post, db, demo_client):  # 7.10 1·2번: 유효 시각이 지난 작성중 → 만료(토큰 지움, closed_at). 03 문서가 만들어진 건만 기안자에게 EX-DRAFT-EXPIRED(열어 보지도 않은 건은 알리지 않는다)
    clock.set_frozen(NOW)
    a, ta = make_draft(post)
    b, _ = make_draft(post, sm.slip)  # 황지민: 열지 않는다
    assert opn(demo_client(sm.LEE), a, ta).status_code == 200
    clock.set_frozen(NOW + timedelta(minutes=29))
    c = post(sm.budget()).json()["draft_no"]  # 아직 유효한 건
    clock.set_frozen(NOW + timedelta(minutes=31))
    run = run_task_now("EX.DRAFT.EXPIRE")
    assert [code_name(draft(db, x)["status"]) for x in (a, b, c)] == ["만료", "만료", "작성중"]
    assert draft(db, a)["token_hash"] is None and draft(db, a)["token_void_reason"] == "만료" and draft(db, a)["closed_at"] == clock.now().replace(microsecond=0)
    al = alerts(db, "EX-DRAFT-EXPIRED")
    assert [x[0] for x in al] == [sm.LEE] and f"DRAFT:{a}" == al[0][2]
    assert "PUApproReq202611160002" in al[0][1] and "ERP에서 [결재상신]을 다시 누르십시오" in al[0][1]
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 2 and "2건" in r.gw_detail  # 실행 기록에 만료 건수
    assert run_task_now("EX.DRAFT.EXPIRE") and len(alerts(db, "EX-DRAFT-EXPIRED")) == 1  # 다시 돌려도 겹치지 않는다


def test_710_sample_case_1_expired_draft(post, db, demo_client):  # 7.13 시험 seed (1): 이하늘 12,600,000원 → 14:05:30 열기 → 14:33:12 마감 뒤 상신은 03이 만료로 막고 → 14:35 배치가 만료로, EX-DRAFT-EXPIRED
    p = sm.pur_pms()
    p["erp_doc_no"], p["appr_round"], p["amount"] = "PUApproReq202612030004", 1, 12600000
    h = {i["key"]: i for i in p["body"]["head"]}
    h["appr_no"]["value"], h["total_krw"]["value"], h["total_amt"]["value"] = p["erp_doc_no"], 12600000, 13860000
    h["total_vat"]["value"], h["total_qty"]["value"] = 1260000, "1"
    p["body"]["spec"]["rows"] = [dict(p["body"]["spec"]["rows"][0], qty="1", price="12600000", amount="12600000")]
    p["body"]["spec"]["total"] = {"qty": "1", "amount": "12600000"}
    clock.set_frozen(datetime(2026, 12, 3, 14, 5, 12))
    r = post(p).json()
    assert r["draft_no"] == "EX20261203-0001" and r["expires_at"] == "2026-12-03T14:35:12+09:00"
    clock.set_frozen(datetime(2026, 12, 3, 14, 5, 30))
    assert opn(demo_client(sm.LEE), r["draft_no"], token_of(r)).status_code == 200
    clock.set_frozen(datetime(2026, 12, 3, 14, 33, 12))  # 상신 마감(유효 − 2분) 지남
    d = draft(db, r["draft_no"])
    with db() as s:
        doc = s.get(ApDoc, d["doc_seq"])
        with pytest.raises(Invalid, match="작성 유효 시각이 지났습니다"):
            ap_submit(doc.doc_seq, user_of(db, sm.LEE), "상신", doc.row_ver, session=s)
        assert ex.ex_draft_check(d["draft_seq"], user_of(db, sm.LEE), session=s)["reason"] == "만료"
        assert code_name(s.get(ExDraft, d["draft_seq"]).status) == "작성중"  # 배치가 아직 안 돌았다
    clock.set_frozen(datetime(2026, 12, 3, 14, 35, 30))
    run_task_now("EX.DRAFT.EXPIRE")
    assert code_name(draft(db, r["draft_no"])["status"]) == "만료"
    assert [x[0] for x in alerts(db, "EX-DRAFT-EXPIRED")] == [sm.LEE]
    with db() as s:  # 03 임시저장(연동) 문서는 배지 `만료`
        from gw.modules.ap.boxes import _draft_badge

        assert _draft_badge(s, s.get(ApDoc, d["doc_seq"])) == "만료"
