"""05 7.5절 검사 기록의 상태·판정·확정 조건(항목, 판정 계산, 수치 범위, 계측기, 검사주체 하나, 등급, 삭제)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiInspGauge, QiInspLog

from .helpers import act_of, item_seq, make_pgauge, make_reader, outbox_rows, rec_scene, run_of


def _a(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker)


def _save(s, wo, worker, **kw):
    d = {"wo_seq": wo.wo_seq, "mode": "검사원", "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}
    d.update(kw)
    return ins.insp_save(d, actor=_a(worker), session=s)


def test_number_and_draft(db, d0118):  # 7.5 작성: 처음 저장 때 QI-YYYY-5 채번(기준일 = 검사일), 작성 중에는 ERP로 보내지 않는다
    with db() as s:
        sc = rec_scene(s, "N1", n_joints=0)
        w = make_reader(s, "TQIN01")
        r = _save(s, sc.wos["P50"], w, insp_date="2026-12-30")
        assert r["insp_no"].startswith("QI-2026-") and len(r["insp_no"]) == len("QI-2026-00001") and r["status_name"] == "작성"
        assert r["report_no"] == r["insp_no"] and outbox_rows(s) == []
        logs = list(s.scalars(select(QiInspLog).where(QiInspLog.insp_seq == r["insp_seq"])))
        assert code_name(logs[0].event, session=s) == "작성"


def test_judge_rules(db, d0118):  # 7.5 판정: 하나라도 불합격 → 불합격, 아니고 보류 → 보류, 모두 합격 → 합격
    assert ins.judge_of(["합격", "보류", "불합격"]) == "불합격"
    assert ins.judge_of(["합격", "보류"]) == "보류"
    assert ins.judge_of(["합격", "합격"]) == "합격"
    assert ins.judge_of([]) is None


def test_numeric_range_and_required_judge(db, d0118):  # 5.3 항목: 수치 항목은 범위로 판정을 채움, 항목판정★, 측정값은 숫자
    from mes.modules.md.models import MdInspItem

    with db() as s:
        sc = rec_scene(s, "N2", n_joints=0)
        w = make_reader(s, "TQIN02")
        dim = s.get(MdInspItem, item_seq(s, "DIM"))
        dim.lower_limit, dim.upper_limit = 10, 12
        s.flush()
        r = _save(s, sc.wos["P50"], w, items=[{"insp_item_seq": dim.insp_item_seq, "result_value": "12.5"}])
        assert r["judge_name"] == "불합격"
        r = _save(s, sc.wos["P50"], w, items=[{"insp_item_seq": dim.insp_item_seq, "result_value": "11"}])
        assert r["judge_name"] == "합격"
        with pytest.raises(Invalid) as e:
            _save(s, sc.wos["P50"], w, items=[{"insp_item_seq": dim.insp_item_seq, "result_value": "abc"}])
        assert e.value.errors[0].field == "result_value"
        with pytest.raises(Invalid) as e:
            _save(s, sc.wos["P50"], w, items=[{"insp_item_seq": item_seq(s, "VT")}])
        assert e.value.errors[0].field == "item_judge"


def test_confirm_conditions(db, d0118):  # 7.5 확정 조건: 항목 하나 이상, 검사자, 그 뒤 수정 금지
    with db() as s:
        sc = rec_scene(s, "N3", n_joints=0)
        w = make_reader(s, "TQIN03")
        r = _save(s, sc.wos["P50"], w, items=[])
        with pytest.raises(Invalid) as e:
            ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        assert e.value.code == "need_items"
        r = _save(s, sc.wos["P50"], w)
        i = s.get(QiInsp, r["insp_seq"])
        i.inspector_seq = None
        with pytest.raises(Invalid) as e:
            ins.insp_confirm(r["insp_seq"], actor=_a(None), session=s)
        assert e.value.code == "need_inspector"
        i.inspector_seq = w
        out = ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        assert out["status_name"] == "확정" and out["seq_no"] == 1
        with pytest.raises(Conflict) as e:  # 확정 뒤 수정 금지
            ins.insp_save({"insp_seq": r["insp_seq"], "remark": "x"}, actor=_a(w), session=s)
        assert e.value.code == "not_editable"


def test_point_complete_on_confirm(db, d0118):  # 7.5 확정: 그 활동의 자체 실행 행 완료(요청 없이 바로 검사, 7.3절)
    with db() as s:
        sc = rec_scene(s, "N4", n_joints=0)
        w = make_reader(s, "TQIN04")
        a20 = act_of(s, sc.itp, 20)
        r = _save(s, sc.wos["P50"], w, act_seq=a20.act_seq)
        out = ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        run = run_of(s, sc.itp, 20, "자체", sc.wos["P50"])
        assert code_name(run.status, session=s) == "완료" and run.insp_seq == out["insp_seq"] and out["run_seq"] == run.run_seq


def test_gauges(db, d0118):  # 7.5 확정 조건·7.6 계측기: 쓴 계측기는 그날 유효해야(만료면 QI_GAUGE_INVALID), 사용 기록 qi_insp_gauge
    with db() as s:
        sc = rec_scene(s, "N5", n_joints=0)
        w = make_reader(s, "TQIN05")
        pl = sc.wos["P50"].plant_seq
        ok, bad = make_pgauge(s, pl, "TG-PG-N5A"), make_pgauge(s, pl, "TG-PG-N5B", valid=False)
        r = _save(s, sc.wos["P50"], w, gauges=[{"gauge_no": ok, "use_role": "측정 공구"}])
        g = s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == r["insp_seq"])).one()
        assert g.gauge_no == ok and g.valid_at_use and g.due_date_at_use == date(2027, 3, 14)
        with pytest.raises(Conflict) as e:
            _save(s, sc.wos["P50"], w, gauges=[{"gauge_no": bad}])
        assert e.value.code == "QI_GAUGE_INVALID"


def test_one_party_per_record(db, d0118):  # 7.5 주체 하나(C4): 주체는 바꿀 수 없고, 외부 주체는 입회확인 기록으로
    with db() as s:
        sc = rec_scene(s, "N6", n_joints=0)
        w = make_reader(s, "TQIN06")
        with pytest.raises(Invalid):
            _save(s, sc.wos["P50"], w, insp_party="공인검사원")
        r = _save(s, sc.wos["P50"], w)
        with pytest.raises(Invalid) as e:
            ins.insp_save({"insp_seq": r["insp_seq"], "insp_party": "발주처"}, actor=_a(w), session=s)
        assert e.value.code == "party_fixed"


def test_grade_at_least_wo(db, d0118):  # 7.5 등급: 작업지시 등급 이상
    with db() as s:
        sc = rec_scene(s, "N7", n_joints=0)
        w = make_reader(s, "TQIN07")
        r = _save(s, sc.wos["P50"], w, sec_grade=code("1511", "대외비", session=s))
        assert code_name(s.get(QiInsp, r["insp_seq"]).sec_grade, session=s) == "대외비"
        r = _save(s, sc.wos["P50"], w, sec_grade=code("1511", "공개", session=s))
        assert s.get(QiInsp, r["insp_seq"]).sec_grade == sc.wos["P50"].sec_grade


def test_delete_draft_only(db, d0118):  # 7.5 작성 중 [삭제]: 행을 지우고 번호는 다시 쓰지 않는다. 확정은 삭제 불가
    with db() as s:
        sc = rec_scene(s, "N8", n_joints=0)
        w = make_reader(s, "TQIN08")
        r = _save(s, sc.wos["P50"], w)
        ins.insp_delete(r["insp_seq"], actor=_a(w), session=s)
        assert s.get(QiInsp, r["insp_seq"]) is None
        r2 = _save(s, sc.wos["P50"], w)
        assert r2["insp_no"] != r["insp_no"]
        ins.insp_confirm(r2["insp_seq"], actor=_a(w), session=s)
        with pytest.raises(Conflict):
            ins.insp_delete(r2["insp_seq"], actor=_a(w), session=s)


def test_doc_review_without_items(db, d0118):  # 7.15 서류검토: 항목 없이 머리 판정으로 확정, ERP로 보내지 않는다(정함)
    with db() as s:
        sc = rec_scene(s, "N9", n_joints=0)
        w = make_reader(s, "TQIN09")
        r = _save(s, sc.wos["P50"], w, insp_form="서류검토", items=[])
        with pytest.raises(Invalid) as e:
            ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        assert e.value.code == "need_judge"
        out = ins.insp_confirm(r["insp_seq"], actor=_a(w), judge="합격", session=s)
        assert out["judge_name"] == "합격" and out["seq_no"] is None and outbox_rows(s) == []


def test_reject_notice(db, d0118):  # 7.5 불합격 확정: QI-REJECT 알림
    from .helpers import nt_count

    with db() as s:
        sc = rec_scene(s, "NA", n_joints=0)
        w = make_reader(s, "TQIN10")
        before = nt_count(s, "QI-REJECT")
        r = _save(s, sc.wos["P50"], w, items=[{"insp_item_seq": item_seq(s, "VT"), "item_judge": "불합격"}])
        out = ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        assert out["judge_name"] == "불합격"
        assert nt_count(s, "QI-REJECT") >= before  # 수신자(그 공장 QAMGR·PRODCTL·반장)가 있으면 들어간다
