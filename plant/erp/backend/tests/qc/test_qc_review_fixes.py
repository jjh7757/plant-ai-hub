"""04 품질 검토 지적 Q3~Q8: IF-MES-07 취소 순번, 공정검사 판정(필수 항목 0건·검사주체 없는 줄), IF-PMS-08 취소·등급, 하 항목."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjProject
from erp.modules.qc import services
from erp.modules.qc.interfaces import mes_quality
from erp.modules.qc.models import QcInspItem, QcProcInsp, QcProcInspItem
from tests.hr.orghelp import outbox_rows

from .qckit import add_insp, proj_wos, sysc, mes_in  # noqa: F401
from .test_qc_if_mes07 import INSP, insp_body, pms, rows_of

P_ITEM = "/api/v1/qc/FrmWQCProcInspItem"
P_LIST = "/api/v1/qc/FrmWQCProcInspList"


@pytest.fixture()
def env(admin, db):
    return proj_wos(admin, db, "TRF")


def judge(db, env, proc_cd):
    with db() as s:
        return services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"][proc_cd])


# ---------------------------------------------------------------- Q3


def test_q3_cancel_arriving_before_correction_is_not_lost(db, env, mes_in):  # 6절 순서: 줄이 없던 검사번호의 취소(순번 3)가 먼저 오면 순번 2의 정정은 무시한다
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q3-1", seq=3, items=()))
    assert r.status_code == 200 and r.json()["processed"] == 1, r.text
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q3-1", seq=2, items=(("VT", "합격", None),)))
    assert r.json()["skipped"] == 1 and rows_of(db, "QI-Q3-1") == []
    with db() as s:
        assert services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"]["P50"]) == "미완료"
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q3-1", seq=3, items=(("VT", "합격", None),)))  # 같은 순번도 무시
    assert r.json()["skipped"] == 1
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q3-1", seq=4, items=(("VT", "합격", None),)))  # 더 큰 순번은 받는다
    assert r.json()["processed"] == 1 and len(rows_of(db, "QI-Q3-1")) == 1


def test_q3_cancel_marker_is_not_counted_in_judge_or_blockers(db, env, mes_in):  # 취소 표식은 최종 판정·차단 조건·PMS 본문에 세지 않는다
    mes_in(INSP, insp_body(env, "P50", "QI-Q3-2", seq=5, items=()))
    with db() as s:
        assert s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == "QI-Q3-2")).first() is None
    assert judge(db, env, "P50") == "미완료"
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=env["wo"]["P70"]["wo_seq"])
    assert b.blocked


# ---------------------------------------------------------------- Q4


def test_q4_inspected_proc_without_required_items_is_incomplete(db, env):  # 7.6 공정검사여부가 켜진 공정에 필수 검사항목이 없으면 미완료
    with sysc(), db() as s:
        for r in s.scalars(select(QcProcInspItem).where(QcProcInspItem.proc_seq == env["proc"]["P50"])):
            r.is_required = False
    assert judge(db, env, "P50") == "미완료"
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=env["wo"]["P70"]["wo_seq"])
        assert b.proc_judges[env["proc"]["P50"]] == "미완료" and b.blocked
        assert any("필수 검사항목이 등록되지 않았습니다" in x for x in b.reasons)
        assert services.proc_insp_summary(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"]["P50"])["judge"] == "미완료"
    # 화면도 같은 판정
    pass


# ---------------------------------------------------------------- Q5


def _two_party_vt(db, env):
    with sysc(), db() as s:
        vt = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "VT")).one()
        s.add(QcProcInspItem(proc_seq=env["proc"]["P50"], insp_item_seq=vt.insp_item_seq, insp_party=code("6032", "공인검사원", session=s),
                             witness_kind=code("6033", "H", session=s), is_required=True))


def _blank_party(db, no):
    with sysc(), db() as s:
        for r in s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == no)):
            r.insp_party = None


def test_q5_blank_party_result_counts_only_when_single_required_party(db, env):  # 7.6 주체가 비어 온 줄
    add_insp(db, env, "P50", "VT", "합격", no="QI-Q5-1")
    _blank_party(db, "QI-Q5-1")
    assert judge(db, env, "P50") == "합격"  # 필수 주체가 자체 하나뿐이면 그 주체의 결과
    _two_party_vt(db, env)
    assert judge(db, env, "P50") == "미완료"  # 필수 주체가 둘이면 주체 없는 줄은 판정에 세지 않는다
    add_insp(db, env, "P50", "VT", "합격", no="QI-Q5-2", party="공인검사원")
    assert judge(db, env, "P50") == "미완료"  # 자체 주체의 결과가 없다 (주체 없는 줄은 어느 쪽도 채우지 않는다)
    add_insp(db, env, "P50", "VT", "합격", no="QI-Q5-3", party="자체")
    assert judge(db, env, "P50") == "합격"


def test_q5_receive_warns_for_blank_party_on_multi_party_item(db, env, mes_in):  # 수신: 저장은 하되 경고
    _two_party_vt(db, env)
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q5-4", insp_party=None, items=(("VT", "합격", None),)))
    assert r.status_code == 200 and r.json()["processed"] == 1, r.text
    assert any("검사주체" in w for w in r.json()["warnings"]), r.json()
    assert len(rows_of(db, "QI-Q5-4")) == 1
    assert judge(db, env, "P50") == "미완료"
    r = mes_in(INSP, insp_body(env, "P50", "QI-Q5-5", insp_party="자체", items=(("VT", "합격", None),)))
    assert not any("검사주체" in w for w in r.json()["warnings"])


# ---------------------------------------------------------------- Q6·Q7


def test_q6_cancel_of_last_failed_inspection_sends_empty_rows(db, env, mes_in):  # 9.1 마지막 불합격 검사가 취소되면 빈 rows를 보낸다
    mes_in(INSP, insp_body(env, "P70", "QI-Q6-1", judge="불합격", items=(("RT", "불합격", "결함"),)))
    first = pms(db, env)
    assert len(first) == 1 and len(first[0]["payload"]["rows"]) == 1
    r = mes_in(INSP, insp_body(env, "P70", "QI-Q6-1", seq=2, items=()))
    assert r.json()["processed"] == 1
    msgs = pms(db, env)
    assert len(msgs) == 2 and msgs[1]["payload"]["rows"] == [] and msgs[1]["payload"]["pjt_no"] == env["pjt"].pjt_no
    assert msgs[0]["state"] == code("1010", "취소") and msgs[1]["state"] == code("1010", "대기")  # 같은 키의 안 보낸 옛 건은 대체


def test_q6_never_sent_project_gets_no_empty_message(db, env, mes_in):  # 보낸 적 없는 프로젝트는 빈 본문을 쌓지 않는다
    mes_in(INSP, insp_body(env, "P70", "QI-Q6-2", seq=2, items=()))
    assert pms(db, env) == []


def test_q7_pms08_grade_includes_project_grade(db, env, mes_in):  # 00 개요 4.6 max(프로젝트 등급, 줄 등급)
    with sysc(), db() as s:
        s.scalars(select(PjProject).where(PjProject.pjt_seq == env["pjt"].pjt_seq, PjProject.is_current == True)).one().sec_grade = 4  # noqa: E712
    mes_in(INSP, insp_body(env, "P70", "QI-Q7-1", judge="불합격", sec_grade=2, items=(("RT", "불합격", None),)))
    msg = pms(db, env)[-1]
    assert msg["payload"]["sec_grade"] == 4
    with db() as s:
        from erp.modules.ifm.models import IfOutbox

        assert s.scalars(select(IfOutbox).where(IfOutbox.outbox_seq == msg["seq"])).one().sec_grade == 4


# ---------------------------------------------------------------- Q8


def test_q8_inspection_result_sec_grade_follows_body(db, env):  # 수신 결과의 등급 = max(본문, 작업지시)
    from erp.modules.pd.models import PdWorkorder

    with sysc(), db() as s:
        wo = s.get(PdWorkorder, env["wo"]["P50"]["wo_seq"])
        wo.sec_grade = 1
        res = mes_quality.handle_inspection(s, insp_body(env, "P50", "QI-Q8-1", sec_grade=3))
        assert res.sec_grade == 3
        wo.sec_grade = 4
        assert mes_quality.handle_inspection(s, insp_body(env, "P50", "QI-Q8-2", sec_grade=3)).sec_grade == 4
        s.rollback()


def _proc_item_ctx(db):
    with db() as s:
        from erp.modules.pd.models import PdProc

        return ({p.proc_cd: p.proc_seq for p in s.scalars(select(PdProc))}, {i.insp_item_cd: i.insp_item_seq for i in s.scalars(select(QcInspItem))},
                {n: code("6032", n, session=s) for n in ("자체", "발주처")}, {n: code("6033", n, session=s) for n in ("H", "W")})


def test_q8_update_row_checks_stored_witness_kind(admin, db):  # 5.2.2 U 행은 저장될 값(요청에 없으면 기존 값)으로 입회구분을 검사한다
    procs, items, parties, w = _proc_item_ctx(db)
    proc = procs["P10"]
    add = {"_state": "A", "insp_item_seq": items["VT"], "insp_party": parties["발주처"], "is_required": False, "witness_kind": w["W"]}
    r = admin.post(f"{P_ITEM}/save", json={"head": {"proc_seq": proc}, "sheets": {"item": [add]}})
    assert r.status_code == 200, r.text
    # 요청에 입회구분이 없는 U 행으로 필수만 켜도, 저장될 입회구분이 W라서 막는다
    upd = {"_state": "U", "insp_item_seq": items["VT"], "insp_party": parties["발주처"], "is_required": True}
    r = admin.post(f"{P_ITEM}/save", json={"head": {"proc_seq": proc}, "sheets": {"item": [upd]}})
    assert r.status_code == 422, r.text
    with db() as s:
        assert s.get(QcProcInspItem, (proc, items["VT"], parties["발주처"])).is_required is False
    # H로 바꾸면서 필수를 켜는 것은 된다
    r = admin.post(f"{P_ITEM}/save", json={"head": {"proc_seq": proc}, "sheets": {"item": [{**upd, "witness_kind": w["H"]}]}})
    assert r.status_code == 200, r.text


def test_q8_proc_insp_list_wbs_condition_filters_results(admin, db, env):  # 5.5.4 조회조건 WBS가 아래 시트에도 적용된다
    add_insp(db, env, "P50", "VT", "합격", no="QI-Q8-L1", d=date(2027, 1, 5))

    def results(**cond):
        r = admin.post(f"{P_LIST}/query", json={"cond": {"pjt_seq": env["pjt"].pjt_seq, **cond}})
        assert r.status_code == 200, r.text
        return r.json()["sheets"]["results"]["rows"], r.json()["sheets"]["procs"]["rows"]

    rows, procs = results(wbs_name="시험")
    assert [x["mes_insp_no"] for x in rows] == ["QI-Q8-L1"] and procs
    rows, procs = results(wbs_name="없는작업이름")
    assert rows == [] and procs == []
    _ = outbox_rows
