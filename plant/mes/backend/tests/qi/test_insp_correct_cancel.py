"""05 7.5절 정정·취소: 정정은 같은 번호·correct_cnt + 1, 검사자 본인은 qi.correct_days 안, 그 뒤는 QI.CORRECT. 취소는 품질책임자·사유★·포인트 되돌림.
7.17절 정정 확정 때 확인한 이동표 풀기(`trv_reopen_for_insp`)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Forbidden, Invalid

from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiTrv

from .helpers import act_of, item_seq, rec_scene, run_of


def _confirmed(s, tag, worker, act=None):
    sc = rec_scene(s, tag, n_joints=0)
    a = Actor(who=None, user_seq=1, worker_seq=worker)
    r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원", "act_seq": act_of(s, sc.itp, 20).act_seq if act else None,
                       "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=a, session=s)
    ins.insp_confirm(r["insp_seq"], actor=a, session=s)
    return sc, r


def test_correct_own_within_days(db, d0118, make_user):  # 7.5 정정: 본인은 qi.correct_days(7) 안이면 입력 기능으로, 지나면 QI.CORRECT
    insp = make_user("tqcc1", ["INSPECTOR"])
    other = make_user("tqcc2", ["INSPECTOR"])
    qa = make_user("tqcc3", ["QAMGR"])
    with db() as s:
        sc, r = _confirmed(s, "C1", insp.worker_seq)
        me = Actor(who=insp.worker_seq, user_seq=insp.user_seq, worker_seq=insp.worker_seq)
        with pytest.raises(Forbidden):  # 남의 기록
            ins.insp_correct(r["insp_seq"], actor=Actor(who=other.worker_seq, worker_seq=other.worker_seq), session=s)
        clock.set_frozen(datetime(2027, 1, 30, 9, 0))  # 7일 지남
        with pytest.raises(Forbidden):
            ins.insp_correct(r["insp_seq"], actor=me, session=s)
        out = ins.insp_correct(r["insp_seq"], actor=Actor(who=qa.worker_seq, worker_seq=qa.worker_seq), session=s)
        assert out["status_name"] == "정정중"
        clock.set_frozen(datetime(2027, 1, 18, 9, 0))


def test_correct_own_ok(db, d0118, make_user):
    insp = make_user("tqcc4", ["INSPECTOR"])
    with db() as s:
        sc, r = _confirmed(s, "C2", insp.worker_seq)
        me = Actor(who=insp.worker_seq, user_seq=insp.user_seq, worker_seq=insp.worker_seq)
        ins.insp_correct(r["insp_seq"], "판정 정정", actor=me, session=s)
        out = ins.insp_confirm(r["insp_seq"], actor=me, session=s)
        assert out["insp_no"] == r["insp_no"] and out["correct_cnt"] == 1 and out["seq_no"] == 2


def test_cancel_rules(db, d0118, make_user):  # 7.5 취소: QI.CORRECT(품질책임자), 사유★, 포인트 실행 되돌림
    insp = make_user("tqcc5", ["INSPECTOR"])
    qa = make_user("tqcc6", ["QAMGR"])
    with db() as s:
        sc, r = _confirmed(s, "C3", insp.worker_seq, act=True)
        assert code_name(run_of(s, sc.itp, 20, "자체", sc.wos["P50"]).status, session=s) == "완료"
        with pytest.raises(Forbidden):
            ins.insp_cancel(r["insp_seq"], "x", actor=Actor(who=insp.worker_seq, worker_seq=insp.worker_seq), session=s)
        qa_a = Actor(who=qa.worker_seq, worker_seq=qa.worker_seq)
        with pytest.raises(Invalid):
            ins.insp_cancel(r["insp_seq"], " ", actor=qa_a, session=s)
        out = ins.insp_cancel(r["insp_seq"], "작업지시 잘못", actor=qa_a, session=s)
        assert out["status_name"] == "취소"
        assert code_name(run_of(s, sc.itp, 20, "자체", sc.wos["P50"]).status, session=s) == "미도래"


def test_correct_reopens_traveler(db, d0118):  # 7.17: 확인한 이동표의 기록이 정정되면 확인완료를 푼다
    with db() as s:
        from .helpers import make_reader

        sc, r = _confirmed(s, "C4", make_reader(s, "TQCC07"))
        i = s.get(QiInsp, r["insp_seq"])
        t = s.get(QiTrv, sc.itp.itp_seq)
        if t is None:
            t = QiTrv(itp_seq=sc.itp.itp_seq, trv_status="확인완료")
            s.add(t)
        t.trv_status = "확인완료"
        s.flush()
        a = Actor(who=None, user_seq=1, worker_seq=i.inspector_seq)
        ins.insp_correct(r["insp_seq"], actor=a, session=s)
        ins.insp_confirm(r["insp_seq"], actor=a, session=s)
        assert s.get(QiTrv, sc.itp.itp_seq).trv_status == "진행"
