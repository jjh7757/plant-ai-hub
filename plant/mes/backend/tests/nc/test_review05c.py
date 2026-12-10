"""05 부적합 설계서 대조 검토(review-05c) 지적의 재현 시험 — 틀린 결과가 나오는 순서를 진짜 처리로 밟고, 고친 뒤 맞는 결과를 확인한다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.nc import ncr_services as ns
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcNcrTarget
from mes.modules.wd.models import WdRepair

from .helpers import SYS, decide_and_consent, ncr, rework, step
from .test_watch import _linked, _rep, _retest, _weld_r1


def _passed(s, tag: str):
    """보수 R1 → 재검사 합격 → 종결대기까지(진짜 처리)."""
    x, n, rw, t = _linked(s, tag)
    _weld_r1(s, t)
    ns.watch_run(session=s)
    _retest(s, x, t, "합격")
    _rep(s, t, "합격")  # 진짜 04는 재검사 합격 반영 때 보수 차수를 닫는다(`joint_set_inspected`) — 이 시험의 흉내 보수 행도 같게
    assert step(s, n) == ("재검사대기", "종결대기")
    return x, n, rw, t


def test_s1_reopen_clears_old_repair_and_retest(db, d0118):  # 재개 → 보수 재결정 → 재작업지시: 새 차수가 열리고, 새 재검사 없이는 종결대기가 되지 않는다
    with db() as s:
        x, n, rw, t = _passed(s, "R1")
        old_rep = t.repair_seq
        ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        ns.ncr_reopen(n.ncr_seq, "재검사 영상 재판독 요청", SYS, session=s)
        assert step(s, n) == ("처리중", "결정대기")
        assert t.repair_seq is None and t.rework_wo_seq is None and t.retest_insp_seq is None and t.retest_judge is None and n.rework_wo_seq is None
        decide_and_consent(s, n, ai_name="T문해성R1b")
        assert n.repair_rev == 2
        rw2 = rework(s, x, "TWR1RW0002")
        nc.ncr_rework_linked(n.ncr_no, rw2.wo_seq, session=s)
        assert t.repair_seq and t.repair_seq != old_rep and s.get(WdRepair, t.repair_seq).repair_rev == 2  # 04에 새 차수가 열렸다
        ns.watch_run(session=s)
        assert step(s, n) == ("처리중", "보수대기")  # 옛 R1 보수·옛 재검사 합격으로 종결대기가 되지 않는다
        _weld_r1_rev(s, t, 2)
        ns.watch_run(session=s)
        assert step(s, n) == ("재검사대기", "재검사대기") and t.retest_judge is None  # 새 재검사 전까지 대기


def _weld_r1_rev(s, t, rev: int):
    """보수 차수 `rev`의 용접 완료를 흉내(`_weld_r1`의 차수 일반형)."""
    from plant_common.codes import code
    from mes.modules.wd.models import WdJoint, WdWeld

    from ..wd.helpers import make_pass

    j = s.get(WdJoint, t.joint_seq)
    make_pass(s, j, repair_rev=rev)
    w = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == rev)).one()
    w.status = code("4522", "완료")
    j.status = code("4504", "검사대기")
    _rep(s, t, "용접완료")


def test_s2_retest_canceled_after_close_ready(db, d0118):  # 종결대기 뒤 재검사 기록이 취소되면 재검사대기로 돌아가고 [종결]이 막힌다
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi.common import Actor

    with db() as s:
        x, n, rw, t = _passed(s, "S2")
        ri = t.retest_insp_seq
        ins.insp_cancel(ri, "촬영 오류", actor=Actor(who=None, user_seq=1), session=s)
        assert step(s, n) == ("재검사대기", "재검사대기") and t.retest_judge is None and t.retest_insp_seq is None
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert e.value.code == "bad_state"


def test_s2_retest_corrected_to_fail(db, d0118):  # 재검사 기록 정정 중에는 종결 불가, 불합격으로 정정 확정하면 처리중/결정대기
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi import nde_services as nde

    with db() as s:
        x, n, rw, t = _passed(s, "S2b")
        ri = t.retest_insp_seq
        ins.insp_correct(ri, "재판독", actor=x.ra, session=s)
        with pytest.raises(nc.NcReject) as e:  # 정정중 기록은 지금 유효한 합격이 아니다
            ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert e.value.code == "bad_state"
        nde.nde_reads(ri, [{"joint_seq": t.joint_seq, "judge": "불합격", "defect_type_cd": "DT03", "ind_location": "루트"}], actor=x.ra, session=s)
        ins.insp_confirm(ri, actor=x.ra, session=s)
        assert step(s, n) == ("처리중", "결정대기") and t.repair_seq is None and code_name(t.retest_judge) == "불합격"


def test_s3_draft_closed_with_actor_issued_not_closed(db, d0118):  # 발견 검사 정정: 초안은 정정한 사람 이름으로 자동 종결, 발행된(결정대기) 건은 닫지 않고 알림
    from sqlalchemy import select as sel

    from mes.modules.nc.models import NcNcrHist
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi import nde_services as nde

    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "S3", n_joints=3, fail=(0,))
        draft = s.get(ns.NcNcr, x.drafts[0])
        n2 = nc.ncr_create({"channel": "관리화면", "wo_seq": x.sc.wos["P50"].wo_seq, "found_insp_seq": x.insp, "user_seq": 1, "who": None, "src": "MANUAL",
                            "targets": [{"target_kind": "이음", "joint_seq": x.joints[2].joint_seq, "target_no": x.joints[2].joint_no, "defect_rev": 0}]},
                           {"defect_type_cd": "DT03", "content": "추가 발행 건", "found_via": "검사"}, "발행", session=s)
        ins.insp_correct(x.insp, "판독 재검토", actor=x.ra, session=s)
        nde.nde_reads(x.insp, [{"joint_seq": x.joints[0].joint_seq, "judge": "합격"}], actor=x.ra, session=s)
        out = ins.insp_confirm(x.insp, actor=x.ra, session=s)
        res = {r["ncr_seq"]: r["result"] for r in out["ncr_review"]["result"]}
        assert res[draft.ncr_seq] == "closed" and step(s, draft) == (None, "종결")
        h = s.scalars(sel(NcNcrHist).where(NcNcrHist.ncr_seq == draft.ncr_seq).order_by(NcNcrHist.hist_seq.desc())).first()
        assert code_name(h.event) == "종결" and h.by_user == 1  # 행위자(정정한 사람)가 이력에 남는다
        assert n2["ncr_seq"] not in res or res[n2["ncr_seq"]] != "closed"


def test_s3_cancel_blocked_by_any_open_ncr(db, d0118):  # 취소 가드: 그 검사를 발견 검사로 가진 모든 발행된 미결 부적합(검사 기록의 ncr_seq는 첫 건뿐)
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi.common import Actor
    from plant_common.errors import Conflict

    from .helpers import scene

    with db() as s:
        x = scene(s, "S3b", n_joints=3, fail=(0,))
        nc.ncr_create({"channel": "관리화면", "wo_seq": x.sc.wos["P50"].wo_seq, "found_insp_seq": x.insp, "user_seq": 1, "who": None, "src": "MANUAL",
                       "targets": [{"target_kind": "이음", "joint_seq": x.joints[2].joint_seq, "target_no": x.joints[2].joint_no, "defect_rev": 0}]},
                      {"defect_type_cd": "DT03", "content": "추가 발행 건", "found_via": "검사"}, "발행", session=s)
        with pytest.raises(Conflict) as e:
            ins.insp_cancel(x.insp, "촬영 오류", actor=Actor(who=None, user_seq=1), session=s)
        assert e.value.code == "ncr_open"


def _other_plant_joint(s, tag: str):
    """다른 공장의 이음(과 그 작업지시)."""
    from ..qi.helpers import rec_scene

    other = rec_scene(s, tag, n_joints=1, itp=False)
    other.joints[0].plant_seq = 999001
    other.wos["P50"].plant_seq = 999001
    s.flush()
    return other


def test_s4_pop_other_plant_target(db, d0118, pop_worker, pop_login):  # POP: 다른 공장 이음은 창 값(스탬프·WPS)도 저장도 403
    from mes.modules.nc.models import NcNcr

    from .helpers import scene

    with db() as s:
        x = scene(s, "S4", fail=(), confirm=False)
        other = _other_plant_joint(s, "S4O")
        wo = x.sc.wos["P50"].wo_seq
        oj = other.joints[0]
        ctx = {"channel": "POP", "wo_seq": wo, "found_insp_seq": None, "src": "MANUAL",
               "targets": [{"target_kind": "이음", "joint_seq": oj.joint_seq, "target_no": oj.joint_no, "defect_rev": 0, "qty": 1}]}
        before = len(list(s.scalars(select(NcNcr))))
    pop_worker("TNS4I", groups=("INSPECTOR",), name="검사S4")
    c = pop_login("TNS4I")
    r = c.post("/api/v1/pop/nc/ncrs/form", json={"ctx": ctx})
    assert r.status_code == 403 and "stamps" not in r.text and oj.joint_no not in r.text
    r = c.post("/api/v1/pop/nc/ncrs", json={"ctx": ctx, "act": "초안", "defect_type_cd": "DT01", "content": "기공", "found_via": "공정중", "wo_seq": wo})
    assert r.status_code == 403
    with db() as s:
        assert len(list(s.scalars(select(NcNcr)))) == before


def test_s4_m1_m2_screen_scope(d0118, db, make_user, login_as):  # 05-10: 맥락으로 열기(읽기 공장)·신규 저장(쓰기 공장)이 대상의 공장을 본다
    from ..md.helpers import grant_plants
    from .helpers import scene

    with db() as s:
        x = scene(s, "S4S", fail=(), confirm=False)
        other = _other_plant_joint(s, "S4SO")
        plant = x.sc.wos["P70"].plant_seq
        oj = other.joints[0]
        from mes.modules.md.models import MdDefectType

        dt = s.scalars(select(MdDefectType.defect_type_seq).where(MdDefectType.defect_type_cd == "DT01")).one()
    u = make_user("tnc_s4", ["QAMGR"])
    grant_plants(db, u.worker_seq, rw=[plant])
    c = login_as("tnc_s4")
    P10 = "/api/v1/mes/nc/05-10"
    tgt = {"target_kind": "이음", "joint_seq": oj.joint_seq}
    r = c.post(f"{P10}/query", json={"cond": {"plant_seq": plant}, "key": {"ncr_ctx": {"targets": [tgt]}}})  # M2: 읽기 공장 밖
    assert r.status_code == 403 and oj.joint_no not in r.text
    # S4(쓰기): 내 공장 작업지시에 다른 공장 대상. (M1: 작업지시 칸을 비우는 길은 필수 칸 검사가 먼저 422로 막는다 — 처리 쪽 쓰기 공장 검사는 `plant_scope`가 따로 건다)
    with db() as s:
        own_wo_no = s.get(__import__("mes.modules.wo.models", fromlist=["WoWorkorder"]).WoWorkorder, x.sc.wos["P50"].wo_seq).erp_wo_no
    head = {"ncr_seq": None, "wo_no": own_wo_no, "found_via": cd_via(db), "content": "x", "defect_type_seq": dt, "_state": "A"}
    r = c.post(f"{P10}/save", json={"head": head, "sheets": {"targets": [{"_state": "A", "serl": 1, "target_kind": "이음", "target_no": oj.joint_no}]}})
    assert r.status_code == 403, r.text


def cd_via(db) -> str:
    from plant_common.codes import code

    return code("5517", "공정중")


def test_m1_create_scope_blocks_derived_plant(db, d0118):  # 작업지시 없이 대상에서 공장이 정해져도 부른 쪽의 쓰기 공장 밖이면 403
    from .helpers import scene

    with db() as s:
        x = scene(s, "M1", fail=(), confirm=False)
        other = _other_plant_joint(s, "M1O")
        oj = other.joints[0]
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({"channel": "관리화면", "plant_scope": [x.sc.wos["P50"].plant_seq], "src": "MANUAL",
                           "targets": [{"target_kind": "이음", "joint_seq": oj.joint_seq}]},
                          {"defect_type_cd": "DT01", "content": "x", "found_via": "공정중"}, "초안", session=s)
        assert e.value.code == "forbidden" and e.value.status == 403


def test_m4_consent_survives_04_rev_skip(db, d0118):  # 재작업지시 취소 뒤 같은 결정으로 새 재작업지시 → 04는 R2를 열지만 동의는 결정에 묶여 허락이 풀리지 않는다
    with db() as s:
        x, n, rw, t = _linked(s, "M4")
        assert nc.ncr_repair_allowed(n.ncr_seq, session=s)["ok"] is True
        _rep(s, t, "취소")
        ns.watch_run(session=s)
        assert step(s, n) == ("처리중", "재작업지시대기")
        rw2 = rework(s, x, "TWM4RW0002")
        nc.ncr_rework_linked(n.ncr_no, rw2.wo_seq, session=s)
        assert s.get(WdRepair, t.repair_seq).repair_rev == 2 and n.repair_rev == 2
        a = nc.ncr_repair_allowed(n.ncr_seq, session=s)
        assert a["ok"] is True, a["message"]


def test_m5_consent_bound_to_decision(db, d0118):  # 보수 동의 → 특채 → 다시 보수: 옛 동의를 쓰지 않고 새로 받는다. 재개 뒤 같은 결정도 마찬가지
    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "M5")
        n = issued(s, x)
        decide_and_consent(s, n, ai_name="T문해성M5")
        assert step(s, n) == ("처리중", "재작업지시대기")
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "특채", "disp_basis": "기술 검토"}, SYS, session=s)
        assert step(s, n)[1] == "동의대기"
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수", "repair_rev": 1}, SYS, session=s)
        assert step(s, n) == ("처리중", "동의대기") or step(s, n) == ("발행", "동의대기")  # 옛 동의가 재사용되지 않는다
        assert nc.ncr_repair_allowed(n.ncr_seq, session=s)["ok"] is False


def _two_joint_ncr(s, tag: str):
    """이음 둘이 대상인 부적합: 발행 → 보수 결정·동의 → 재작업지시 연결 → 두 보수 용접 완료 → 재검사대기."""
    from .helpers import scene

    x = scene(s, tag, n_joints=3, fail=(0, 1))
    r = nc.ncr_create({"channel": "관리화면", "wo_seq": x.sc.wos["P70"].wo_seq, "found_insp_seq": x.insp, "src": "MANUAL",
                       "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}, {"target_kind": "이음", "joint_seq": x.joints[1].joint_seq}]},
                      {"defect_type_cd": "DT03", "content": "이음 둘 불합격", "found_via": "검사"}, "발행", session=s)
    n = s.get(ns.NcNcr, r["ncr_seq"])
    decide_and_consent(s, n, ai_name=f"T문해성{tag}")
    rw = rework(s, x, f"TW{tag}RW0001")
    nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
    ts = list(s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq).order_by(NcNcrTarget.serl)))
    for t in ts:
        _weld_r1(s, t)
    ns.watch_run(session=s)
    assert step(s, n) == ("재검사대기", "재검사대기")
    return x, n, ts


def test_m3_retest_fail_reopens_only_failed_joint(db, d0118):  # 이음 둘 중 하나만 재검사 불합격: 합격한 이음에는 새 보수 차수가 열리지 않는다
    with db() as s:
        x, n, ts = _two_joint_ncr(s, "M3")
        a, b = ts
        _retest(s, x, a, "합격")
        _rep(s, a, "합격")
        rb = b.repair_seq
        _retest(s, x, b, "불합격")
        s.get(WdRepair, rb).status = ns.cd("4510", "불합격", s)  # 진짜 04는 재검사 반영 때 보수 차수를 닫는다
        assert step(s, n) == ("처리중", "결정대기")
        assert a.repair_seq and a.rework_wo_seq and code_name(a.retest_judge) == "합격"  # 합격한 행은 그대로
        assert b.repair_seq is None and b.rework_wo_seq is None
        decide_and_consent(s, n, ai_name="T문해성M3b")
        assert n.repair_rev == 2
        nc.ncr_rework_linked(n.ncr_no, rework(s, x, "TWM3RW0002").wo_seq, session=s)
        assert len(list(s.scalars(select(WdRepair).where(WdRepair.joint_seq == a.joint_seq)))) == 1  # 합격한 이음 A: R1뿐
        assert len(list(s.scalars(select(WdRepair).where(WdRepair.joint_seq == b.joint_seq)))) == 2  # 불합격한 이음 B: R2가 열림
        assert step(s, n) == ("처리중", "보수대기")


def test_m6_exempt_is_not_pass(db, d0118):  # 재검사 판독이 `면제`면 합격으로 세지 않는다(설계서는 "재검사가 합격") — 종결대기가 되지 않는다
    with db() as s:
        x, n, rw, t = _linked(s, "M6a")
        _weld_r1(s, t)
        ns.watch_run(session=s)
        _retest(s, x, t, "합격")
        assert step(s, n) == ("재검사대기", "종결대기")
        from mes.modules.qi.models import QiNdeJoint

        nj = s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == t.retest_insp_seq)).one()
        nj.judge = ns.cd("5514", "면제", s)  # 그 판독이 면제로 바뀌어 있다
        s.flush()
        ns.watch_run(session=s)
        assert step(s, n) == ("재검사대기", "재검사대기") and t.retest_judge is None  # 면제는 합격이 아니다


def test_m6_non_joint_rework_needs_passed_retest(db, d0118):  # 이음 없는 재작업: 재검사 요청 뒤 확정된 합격 검사가 대상 행에 걸려야 종결대기가 된다
    from datetime import datetime

    from mes.modules.qi.models import QiInsp
    from plant_common import clock

    from ..qi.helpers import make_insp, make_rework_wo
    from .helpers import scene

    with db() as s:
        x = scene(s, "M6b", fail=(), confirm=False)
        p70 = x.sc.wos["P70"]
        r = nc.ncr_create({"channel": "관리화면", "wo_seq": p70.wo_seq, "src": "MANUAL", "targets": [{"target_kind": "품목", "item_seq": p70.item_seq}]},
                          {"defect_type_cd": "DT03", "content": "치수 불량", "found_via": "공정중"}, "발행", session=s)
        n = s.get(ns.NcNcr, r["ncr_seq"])
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "재작업"}, SYS, session=s)
        assert step(s, n) == ("처리중", "재작업지시대기")
        rw = make_rework_wo(s, x.sc.plan, p70, "TWM6bRW0001", proc_cd="P70")
        nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).one()
        ns.ncr_retest_request(n.ncr_seq, SYS, session=s)
        assert step(s, n) == ("재검사대기", "재검사대기")
        with pytest.raises(nc.NcReject):  # 재검사 기록 없이 처리완료로 닫을 수 없다
            ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        ns.watch_run(session=s)
        assert step(s, n) == ("재검사대기", "재검사대기")
        i = make_insp(s, p70, no="TQM6B-1", judge="합격", items=("VT",))
        i.confirmed_at = clock.now()
        s.flush()
        ns.ncr_on_inspected(i.insp_seq, session=s)
        assert step(s, n) == ("재검사대기", "종결대기") and t.retest_insp_seq == i.insp_seq and code_name(t.retest_judge) == "합격"
        i.status = ns.cd("5509", "취소", s)  # 그 검사가 취소되면 종결할 수 없다
        s.flush()
        ns.ncr_on_inspected(i.insp_seq, session=s)
        assert step(s, n) == ("재검사대기", "재검사대기")


def test_m7_condition_on_ai_point_row(db, d0118):  # 조건부동의의 조건이 재작업지시의 보수 활동 공인검사원 실행 행에 덧붙는다(요청 메모와 별개)
    from mes.modules.qi.models import QiItpPointRun

    with db() as s:
        x, n, rw, t = _linked(s, "M7")
        rows = list(s.scalars(select(QiItpPointRun).where(QiItpPointRun.wo_seq == rw.wo_seq)))
        ai = [r for r in rows if r.cond_note]
        assert ai and "공인검사원 R" in ai[0].cond_note and code_name(ai[0].insp_party) == "공인검사원"


def test_m8_itp_row_failure_is_not_swallowed(db, d0118, monkeypatch):  # ITP 보수 활동 행 실패: 연결은 유지하되 경고·이력·알림으로 드러낸다
    from mes.modules.nc.models import NcNcrHist
    from mes.modules.qi import point_services as ps

    from ..qi.helpers import nt_count
    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "M8")
        n = issued(s, x)
        decide_and_consent(s, n, ai_name="T문해성M8")
        rw = rework(s, x, "TWM8RW0001")

        def boom(*a, **k):
            raise RuntimeError("ITP 없음")

        monkeypatch.setattr(ps, "point_add_rework", boom)
        before = nt_count(s, "NC-CONSENT")
        r = nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
        assert any("ITP 보수 활동 실행 행" in w for w in r["warnings"]) and step(s, n) == ("처리중", "보수대기")
        h = s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq.desc())).first()
        assert "ITP 보수 활동 실행 행" in (h.reason or "")
        assert nt_count(s, "NC-CONSENT") > before


def test_m9_watch_isolates_one_failure(db, d0118, monkeypatch):  # 한 건이 실패해도 나머지는 처리하고 실패는 errors로 센다
    with db() as s:
        x1, n1, rw1, t1 = _linked(s, "M9a")
        x2, n2, rw2, t2 = _linked(s, "M9b")
        _weld_r1(s, t2)
        real = ns.watch_one

        def flaky(n, s_, a=None):
            if n.ncr_seq == n1.ncr_seq:
                raise RuntimeError("일부러")
            return real(n, s_, a)

        monkeypatch.setattr(ns, "watch_one", flaky)
        r = ns.watch_run(session=s)
        assert r["errors"] == 1 and step(s, n2) == ("재검사대기", "재검사대기") and step(s, n1) == ("처리중", "보수대기")


def test_m10_no_work_order_material_message(db, d0118):  # 작업지시 없는 대상(품목·식별표)은 분명한 문구로 거절
    from .helpers import scene

    with db() as s:
        x = scene(s, "M10", fail=(), confirm=False)
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({"channel": "관리화면", "src": "MANUAL", "targets": [{"target_kind": "품목", "item_seq": x.sc.wos["P70"].item_seq}]},
                          {"defect_type_cd": "DT01", "content": "수입 불량", "found_via": "자재대조"}, "초안", session=s)
        assert e.value.code == "missing_field" and e.value.message == nc.NO_WO_MSG and "ERP 수입검사" in e.value.message


def test_m11_scrap_requires_lot(db, d0118):  # 폐기 결정은 대상 LotNo가 있어야 한다(IF-MES-07)
    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "M11")
        n = issued(s, x)
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_decide(n.ncr_seq, {"disp_kind": "폐기"}, SYS, session=s)
        assert e.value.code == "missing_field" and e.value.detail["fields"] == ["lot_no"]
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "폐기", "lot_no": "LOT-M11"}, SYS, session=s)
        assert step(s, n) == ("처리중", "폐기처리대기") and n.lot_no == "LOT-M11"


def test_m12_multi_joint_one_draft_and_pop_issue_reuses(db, d0118):  # 이음 여럿 불합격: 검사별·작업지시별 한 초안, POP [발행](전체 묶음)은 그 초안을 발행한다
    from .helpers import scene

    with db() as s:
        x = scene(s, "M12", n_joints=3, fail=(0, 1, 2))
        assert len(set(x.drafts)) == 1 and len(x.drafts) == 3
        d = ncr(s, x.drafts[0])
        assert len(list(s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == d.ncr_seq)))) == 3 and d.target_text.endswith(" 외 2") and d.qty == 3
        r = nc.ncr_create({"channel": "POP", "wo_seq": x.sc.wos["P70"].wo_seq, "found_insp_seq": x.insp, "src": "QI", "actor": SYS,
                           "targets": [{"target_kind": "이음", "joint_seq": j.joint_seq, "defect_rev": 0} for j in x.joints]},
                          {"defect_type_cd": "DT03", "content": "RT 불합격", "found_via": "검사"}, "발행", session=s)
        assert r["existing"] is True and r["ncr_seq"] == d.ncr_seq and r["ncr_no"]
        assert len(list(s.scalars(select(ns.NcNcr).where(ns.NcNcr.found_insp_seq == x.insp)))) == 1


def test_m12_partial_overlap_reuses(db, d0118):  # 대상이 일부만 겹쳐도 새로 만들지 않고 초안에 모자란 대상을 더해 이어 쓴다
    from .helpers import scene

    with db() as s:
        x = scene(s, "M12b", n_joints=3, fail=(0,))
        d = ncr(s, x.drafts[0])
        r = nc.ncr_create({"channel": "관리화면", "wo_seq": x.sc.wos["P70"].wo_seq, "found_insp_seq": x.insp, "src": "MANUAL", "who": None,
                           "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}, {"target_kind": "이음", "joint_seq": x.joints[1].joint_seq}]},
                          {"defect_type_cd": "DT03", "content": "하나 더", "found_via": "검사"}, "초안", session=s)
        assert r["existing"] is True and r["ncr_seq"] == d.ncr_seq and len(r["added"]) == 1


def test_m14_pop_one_respects_crew(db, d0118, pop_worker, pop_login):  # POP 단건 조회도 단말 작업반의 것만(검사원은 예외)
    from mes.modules.wo.models import WoWorkorder

    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "M14", fail=(0,))
        n = issued(s, x)
        seq = n.ncr_seq
        for w in (x.sc.wos["P50"], x.sc.wos["P70"]):
            w.crew_seq = 999002
        s.flush()
    pop_worker("TNM14W", groups=("WORKER",), name="작업M14")
    pop_worker("TNM14I", groups=("INSPECTOR",), name="검사M14")
    c = pop_login("TNM14W")
    r = c.get(f"/api/v1/pop/nc/ncrs/{seq}")
    assert r.status_code == 403 and r.json()["code"] == "other_crew"
    assert pop_login("TNM14I").get(f"/api/v1/pop/nc/ncrs/{seq}").status_code == 200


def test_m15_decide_due_counts_processing_decide_wait(db, d0118):  # 재검사 불합격 뒤 처리중/결정대기도 결정 기한 알림 대상
    from datetime import date

    from mes.modules.nc.jobs import watch as wj

    with db() as s:
        x, n, rw, t = _linked(s, "M15")
        _weld_r1(s, t)
        ns.watch_run(session=s)
        _retest(s, x, t, "불합격")
        assert step(s, n) == ("처리중", "결정대기")
        assert [z.ncr_no for z in wj.due_ncrs(date(2027, 1, 25), s)] == [n.ncr_no] and wj.due_ncrs(date(2027, 1, 19), s) == []


def test_m16_action_ncr_opens_05_10_with_context(d0118, admin, db):  # 05-07 [부적합 발행]의 응답 `open.key.ncr_ctx`로 05-10을 열면 새 문서가 대상·발견 검사로 채워진다
    from .helpers import scene

    with db() as s:
        x = scene(s, "M16", fail=(1,))
        plant, insp = x.sc.wos["P70"].plant_seq, x.insp
        jno = x.joints[1].joint_no
    r = admin.post("/api/v1/mes/qi/05-07/actions/ncr", json={"key": {"insp_seq": insp}, "rows": []})
    assert r.status_code == 200, r.text
    op = r.json()["open"]
    assert op["program_id"] == "05-10" and op["key"]["ncr_ctx"]["found_insp_seq"] == insp
    q = admin.post("/api/v1/mes/nc/05-10/query", json={"cond": {"plant_seq": plant}, "key": op["key"]}).json()
    assert q["head"]["ncr_seq"] is None and q["head"]["found_insp_no"] and q["sheets"]["targets"]["rows"][0]["target_no"] == jno
