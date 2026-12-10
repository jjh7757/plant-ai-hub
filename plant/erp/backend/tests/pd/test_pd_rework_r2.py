"""같은 부적합의 2차 재작업지시(R2) (ERP 04 5.4.8절, 6.5절 `qc_ncr_rework`).

재검사에서 다시 불합격하면 MES가 부적합을 `처리중`·처리유형확정 0으로 돌리고, 다시 확정하면 새 보수차수(`repair_rev`)로 통지한다(IF-MES-07).
앞 재작업지시가 끝났고 보수차수가 커졌으며 확정이면 새 재작업지시를 연다. 그 밖에는 막는다.
"""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pd.models import PdWorkorder
from erp.modules.qc.models import QcNcr, QcNcrRework

from .plankit import mes_in, sys_ctx  # noqa: F401
from .test_FrmWPDRework import QC_NCR, act, env, make_ncr, ncr_head, reworks_of, step  # noqa: F401

NCR = "/if/v1/erp/mes/ncrs"
WOL = "/api/v1/pd/FrmWPDWorkOrderList"


def mes_ncr(mes_in, wo, no, seq, *, rev, confirmed, status="처리중"):
    body = {"ncr_no": no, "seq_no": seq, "issue_date": "2027-01-06", "wo_no": wo["wo_no"], "proc_cd": "P50", "found_insp_no": None,
            "target_desc": "이음", "content": "기공", "defect_type_cd": None, "defect_cause_cd": None, "disp_kind": "재작업",
            "disp_confirmed": confirmed, "repair_rev": rev, "status": status, "closed_date": None, "close_kind": None, "lot_no": None,
            "item_no": None, "qty": "2", "pjt_no": None, "unit_no": None, "wbs_key": None, "sec_grade": 2, "data_origin": 1}
    r = mes_in(NCR, body)
    assert r.status_code == 200, r.text


def jump(c, ncr_seq):
    return c.post(f"{QC_NCR}/jump/to_rework", json={"rows": [{"ncr_seq": ncr_seq}]})


def finish(db, wo_seq):
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, wo_seq).status = code("6012", "완료", session=s)


def history(db, ncr_seq):
    with db() as s:
        return [(h.repair_rev, h.wo_seq) for h in s.scalars(select(QcNcrRework).where(QcNcrRework.ncr_seq == ncr_seq).order_by(QcNcrRework.repair_rev))]


def link(db, ncr_seq):
    with db() as s:
        return s.get(QcNcr, ncr_seq).rework_wo_seq


def open_r1(admin, db, env, mes_in, no):
    """부적합을 MES 통지(R1, 확정)로 만들고 R1 재작업지시를 연다. (부적합 seq, R1 첫 작업지시 seq)."""
    w1 = env["w1"]
    mes_ncr(mes_in, w1, no, 1, rev="R1", confirmed=True)
    with db() as s:
        ncr = s.scalars(select(QcNcr).where(QcNcr.ncr_no == no)).one().ncr_seq
    head = ncr_head(admin, ncr)
    out = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    return ncr, out["result"]["wo_seqs"][0]


def test_r2_opens_after_r1_done_and_new_confirmed_rev(admin, db, env, mes_in):  # 5.4.8 R1 완료 → 재검사 불합격(확정 0) → 새 차수 확정이면 R2를 연다
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-A")
    assert history(db, ncr) == [(1, r1)] and link(db, ncr) == r1
    finish(db, r1)
    mes_ncr(mes_in, w1, "NCR-R2-A", 2, rev="R1", confirmed=False)  # 재검사 불합격: 처리중·확정 0으로 돌아온다
    assert jump(admin, ncr).status_code == 409
    mes_ncr(mes_in, w1, "NCR-R2-A", 3, rev="R2", confirmed=True)  # 다시 결정·동의: 새 보수차수
    assert link(db, ncr) == r1  # MES 수신이 ERP 칸을 덮어쓰지 않는다
    head = ncr_head(admin, ncr)
    out = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    r2 = out["result"]["wo_seqs"][0]
    assert r2 != r1 and link(db, ncr) == r2
    assert history(db, ncr) == [(1, r1), (2, r2)]
    assert len([w for w in reworks_of(db, w1["wo_seq"]) if w["ncr_seq"] == ncr]) == 2


def test_r2_blocked_while_r1_in_progress(admin, db, env, mes_in):  # 5.4.8 앞 재작업지시가 끝나지 않았으면 새 차수가 와도 막는다
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-B")
    mes_ncr(mes_in, w1, "NCR-R2-B", 2, rev="R2", confirmed=True)
    r = jump(admin, ncr)
    assert r.status_code == 409 and "아직 끝나지 않았습니다" in r.json()["message"]
    head = {"orig_wo_seq": w1["wo_seq"], "ncr_seq": ncr}
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)
    assert history(db, ncr) == [(1, r1)]


def test_r2_blocked_when_rev_unchanged_or_not_confirmed(admin, db, env, mes_in):  # 5.4.8 R1이 완료여도 보수차수가 그대로면, 확정이 0이면 막는다
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-C")
    finish(db, r1)
    r = jump(admin, ncr)  # 차수 그대로(R1), 확정
    assert r.status_code == 409 and "새 보수 차수" in r.json()["message"]
    act(admin, "create", {"orig_wo_seq": w1["wo_seq"], "ncr_seq": ncr}, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)
    mes_ncr(mes_in, w1, "NCR-R2-C", 2, rev="R2", confirmed=False)  # 차수는 올랐지만 확정 전
    assert jump(admin, ncr).status_code == 409
    act(admin, "create", {"orig_wo_seq": w1["wo_seq"], "ncr_seq": ncr}, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)
    assert history(db, ncr) == [(1, r1)] and link(db, ncr) == r1


def test_r2_opens_after_r1_canceled_status(admin, db, env, mes_in):  # 5.4.8 앞 재작업지시가 `취소` 상태여도 새 차수가 확정되면 연다
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-D")
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, r1).status = code("6012", "취소", session=s)
    mes_ncr(mes_in, w1, "NCR-R2-D", 2, rev="R2", confirmed=True)
    act(admin, "create", ncr_head(admin, ncr), [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    assert [h[0] for h in history(db, ncr)] == [1, 2]


def test_deleting_r2_restores_link_to_r1_and_r2_can_reopen(admin, db, env, mes_in):  # 5.4.8 R2를 지우면 rework_wo_seq가 R1로 돌아가고 다시 R2를 열 수 있다
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-E")
    finish(db, r1)
    mes_ncr(mes_in, w1, "NCR-R2-E", 2, rev="R2", confirmed=True)
    r2 = act(admin, "create", ncr_head(admin, ncr), [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])["result"]["wo_seqs"][0]
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, r2).mes_status = code("6014", "오류", session=s)  # MES가 거절한 재작업지시는 취소해 지울 수 있다
    r = admin.post(f"{WOL}/actions/cancel_rework", json={"rows": [{"wo_seq": r2}]})
    assert r.json()["result"]["done"] == 1, r.text
    assert link(db, ncr) == r1 and history(db, ncr) == [(1, r1)]
    r2b = act(admin, "create", ncr_head(admin, ncr), [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])["result"]["wo_seqs"][0]
    assert link(db, ncr) == r2b and history(db, ncr) == [(1, r1), (2, r2b)]


def test_deleting_only_rework_clears_link_and_history(admin, db, env, mes_in):  # R1뿐일 때 지우면 연결도 이력도 비고 다시 연다
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-F")
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, r1).mes_status = code("6014", "오류", session=s)
    assert admin.post(f"{WOL}/actions/cancel_rework", json={"rows": [{"wo_seq": r1}]}).json()["result"]["done"] == 1
    assert link(db, ncr) is None and history(db, ncr) == []
    assert jump(admin, ncr).status_code == 200


def test_r2_needs_project_permission_and_rw(admin, db, env, mes_in, make_user, login_as):  # 권한 없는 사용자는 R2도 못 연다(403)
    w1 = env["w1"]
    ncr, r1 = open_r1(admin, db, env, mes_in, "NCR-R2-G")
    finish(db, r1)
    mes_ncr(mes_in, w1, "NCR-R2-G", 2, rev="R2", confirmed=True)
    make_user("viewer_r2", ["품질"])
    c = login_as("viewer_r2")
    head = {"orig_wo_seq": w1["wo_seq"], "ncr_seq": ncr}
    assert act(c, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=403)
    assert history(db, ncr) == [(1, r1)]


def test_rework_due_date_is_not_before_work_date(admin, db, env, mes_in):
    """5.4.8 재작업 작업지시의 납기: 원작업지시의 납기를 잇되, 작업예정일이 그보다 늦으면 작업예정일이다(납기가 작업예정일보다 앞서지 않는다)."""
    from datetime import date, timedelta

    w1 = env["w1"]
    with db() as s:
        orig_due = s.get(PdWorkorder, w1["wo_seq"]).due_date
    assert orig_due is not None
    late, early = orig_due + timedelta(days=3), orig_due - timedelta(days=2)
    mes_ncr(mes_in, w1, "NCR-DUE-A", 1, rev="R1", confirmed=True)
    with db() as s:
        ncr = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-DUE-A")).one().ncr_seq
    out = act(admin, "create", ncr_head(admin, ncr), [step(w1["proc_seq"], w1["wc_seq"], "1", 1, work_date=late.isoformat())])
    with db() as s:
        assert s.get(PdWorkorder, out["result"]["wo_seqs"][0]).due_date == late
    mes_ncr(mes_in, w1, "NCR-DUE-B", 1, rev="R1", confirmed=True)
    with db() as s:
        ncr2 = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-DUE-B")).one().ncr_seq
    out = act(admin, "create", ncr_head(admin, ncr2), [step(w1["proc_seq"], w1["wc_seq"], "1", 1, work_date=early.isoformat())])
    with db() as s:
        assert s.get(PdWorkorder, out["result"]["wo_seqs"][0]).due_date == orig_due
