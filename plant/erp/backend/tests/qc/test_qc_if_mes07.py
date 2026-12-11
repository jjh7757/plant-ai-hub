"""IF-MES-07 검사결과·부적합 수신 (ERP 04 6.5·7.6·7.11절, 9.1절) + IF-PMS-08 품질 송신(9.1절)."""

import json

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JOBS, run_task_now

from erp.modules.ifm.models import IfOutbox
from erp.modules.lg import services as lg
from erp.modules.lg.models import LgLot
from erp.modules.qc import services
from erp.modules.qc.models import QcNcr, QcProcInsp
from erp.modules.sy.models import SyJob, SyJobRun
from tests.hr.orghelp import outbox_rows
from tests.lg.ledgerhelp import new_item
from tests.pj.projectkit import setup_pms

from .qckit import add_insp, proj_wos, sysc, mes_in  # noqa: F401

INSP = "/if/v1/erp/mes/inspections"
NCR = "/if/v1/erp/mes/ncrs"


@pytest.fixture()
def env(admin, db):
    return proj_wos(admin, db, "TM7")


def insp_body(env, proc_cd="P50", no="QI-M-001", seq=1, items=(("VT", "합격", None),), **kw) -> dict:
    wo = env["wo"][proc_cd]
    d = {"insp_no": no, "seq_no": seq, "insp_date": "2027-01-05", "wo_no": wo["wo_no"], "pjt_no": env["pjt"].pjt_no, "unit_no": None,
         "wbs_key": env["wbs"], "proc_cd": proc_cd, "insp_kind": "공정검사", "insp_party": "자체", "witness_kind": None, "judge": "합격",
         "inspector_emp_no": None, "inspector_name": "김검사", "report_no": "RPT-1", "repair_rev": "R0", "ncr_no": None, "link_insp_no": None,
         "sec_grade": 2, "data_origin": 1,
         "items": [{"insp_item_cd": c, "result_value": v, "item_judge": j} for c, j, v in items]}
    d.update(kw)
    return d


def ncr_body(env, ncr_no="NCR-M-001", seq=1, **kw) -> dict:
    wo = env["wo"]["P50"]
    d = {"ncr_no": ncr_no, "seq_no": seq, "issue_date": "2027-01-06", "wo_no": wo["wo_no"], "proc_cd": "P50", "found_insp_no": None,
         "target_desc": "원주 용접부 HPEV-CW-017", "content": "기공 발견", "defect_type_cd": "DT01", "defect_cause_cd": "DC02", "disp_kind": "보수",
         "disp_confirmed": False, "repair_rev": "R0", "status": "발행", "closed_date": None, "close_kind": None, "lot_no": None, "item_no": None,
         "qty": "1", "pjt_no": env["pjt"].pjt_no, "unit_no": None, "wbs_key": env["wbs"], "sec_grade": 2, "data_origin": 1}
    d.update(kw)
    return d


def rows_of(db, no):
    with db() as s:
        return list(s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == no).order_by(QcProcInsp.insp_item_seq)))


def pms(db, env):
    return [o for o in outbox_rows(db, "IF-PMS-08") if o["key"] == f"QC:{env['pjt'].pjt_no}"]


# ---------------------------------------------------------------- 검사 수신

def test_inspection_saved_per_item_row(db, env, mes_in):  # 6.5 한 줄은 검사 하나의 검사항목 하나, 작업지시에서 계획·공정을 찾는다
    r = mes_in(INSP, insp_body(env, "P70", "QI-M-010", items=(("RT", "합격", "OK"), ("UT", "불합격", "결함"))))
    assert r.status_code == 200 and r.json()["processed"] == 1, r.text
    got = rows_of(db, "QI-M-010")
    assert len(got) == 2
    with db() as s:
        a = got[0]
        wo = env["wo"]["P70"]
        assert (a.wo_seq, a.plan_seq, a.proc_seq) == (wo["wo_seq"], wo["plan_seq"], wo["proc_seq"])
        assert (a.pjt_seq, a.unit_seq, a.wbs_key) == (env["pjt"].pjt_seq, wo["unit_seq"], env["wbs"])
        assert a.insp_kind == code("6031", "공정검사", session=s) and a.insp_party == code("6032", "자체", session=s)
        assert a.insp_judge == code("6034", "합격", session=s) and a.repair_rev == "R0" and a.report_no == "RPT-1" and a.inspector_name == "김검사"
        assert (a.mes_seq_no, a.sec_grade, a.data_origin, a.biz_unit_seq) == (1, 2, 1, wo["biz_unit_seq"]) and a.recv_at is not None
        assert {(x.result_value, x.item_judge) for x in got} == {("OK", code("6034", "합격", session=s)), ("결함", code("6034", "불합격", session=s))}


def test_inspection_replaces_all_rows_and_ignores_older_seq(db, env, mes_in):  # 6.5 같은 검사번호는 줄을 모두 지우고 다시 쓴다, 작거나 같은 순번은 무시
    mes_in(INSP, insp_body(env, "P70", "QI-M-020", items=(("RT", "합격", None), ("UT", "합격", None))))
    r = mes_in(INSP, insp_body(env, "P70", "QI-M-020", seq=2, items=(("MT", "합격", None),)))
    assert r.json()["processed"] == 1
    with db() as s:
        assert [s.get(type(rows_of(db, "QI-M-020")[0]), x.proc_insp_seq).mes_seq_no for x in rows_of(db, "QI-M-020")] == [2]
    assert len(rows_of(db, "QI-M-020")) == 1
    r = mes_in(INSP, insp_body(env, "P70", "QI-M-020", seq=2, items=(("RT", "불합격", None),)))  # 같은 순번
    assert r.json()["skipped"] == 1 and len(rows_of(db, "QI-M-020")) == 1
    r = mes_in(INSP, insp_body(env, "P70", "QI-M-020", seq=1, items=(("RT", "불합격", None),)))  # 작은 순번
    assert r.json()["skipped"] == 1 and len(rows_of(db, "QI-M-020")) == 1


def test_inspection_zero_items_cancels_and_recomputes_judge(db, env, mes_in):  # 7.6 항목 줄 0개 = 그 검사번호 취소, 판정을 다시 계산한다
    mes_in(INSP, insp_body(env, "P50", "QI-M-030", items=(("VT", "합격", None),)))
    with db() as s:
        assert services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"]["P50"]) == "합격"
    r = mes_in(INSP, insp_body(env, "P50", "QI-M-030", seq=2, items=()))
    assert r.status_code == 200 and r.json()["processed"] == 1 and rows_of(db, "QI-M-030") == []
    with db() as s:
        assert services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"]["P50"]) == "미완료"


def test_inspection_bad_body_and_unknown_work_order(db, env, mes_in):  # 422 invalid_body, 404 wo_not_found
    r = mes_in(INSP, insp_body(env, items=(("NOPE", "합격", None),)))
    assert r.status_code == 422 and r.json()["code"] == "invalid_body"
    r = mes_in(INSP, insp_body(env, judge="최고"))
    assert r.status_code == 422
    r = mes_in(INSP, insp_body(env, items=(("VT", "합격", None), ("VT", "불합격", None))))
    assert r.status_code == 422  # 같은 검사항목이 두 번
    r = mes_in(INSP, insp_body(env, wo_no="NOPE-WO"))
    assert r.status_code == 404 and r.json()["code"] == "wo_not_found"
    assert rows_of(db, "QI-M-001") == []


def test_inspection_party_witness_and_link(db, env, mes_in):  # 검사 기록 하나 = 검사주체 하나, 입회확인 기록의 연결 검사번호
    r = mes_in(INSP, insp_body(env, "P50", "QI-M-040", insp_party="공인검사원", witness_kind="H", link_insp_no="QI-M-039",
                               inspector_name="입회자(발주처)"))
    assert r.status_code == 200
    a = rows_of(db, "QI-M-040")[0]
    with db() as s:
        assert a.insp_party == code("6032", "공인검사원", session=s) and a.witness_kind == code("6033", "H", session=s)
    assert a.link_insp_no == "QI-M-039" and a.inspector_name == "입회자(발주처)"


def test_inspection_code_value_and_dict_forms_accepted(db, env, mes_in):  # 코드값 7자리·{code, name}도 받는다
    with db() as s:
        fail = code("6034", "불합격", session=s)
    r = mes_in(INSP, insp_body(env, "P50", "QI-M-050", judge={"code": fail, "name": "불합격"}, items=(("VT", fail, None),)))
    assert r.status_code == 200, r.text
    assert rows_of(db, "QI-M-050")[0].insp_judge == fail


def test_inspection_links_ncr_issued_by_it(db, env, mes_in):  # 이 검사에서 발행한 부적합번호(`ncr_no`)가 이미 있으면 잇고, 나중에 오면 부적합 수신이 잇는다
    mes_in(INSP, insp_body(env, "P70", "QI-M-060", judge="불합격", items=(("RT", "불합격", None),), ncr_no="NCR-M-060"))
    assert rows_of(db, "QI-M-060")[0].ncr_seq is None
    assert mes_in(NCR, ncr_body(env, "NCR-M-060", found_insp_no="QI-M-060")).status_code == 200
    with db() as s:
        n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-M-060")).one()
        assert rows_of(db, "QI-M-060")[0].ncr_seq == n.ncr_seq


# ---------------------------------------------------------------- 부적합 수신

def test_ncr_created_then_overwritten_keeps_erp_columns(db, env, mes_in):  # 6.5 MES가 원천인 칸만 덮어쓴다, 순번 규칙
    r = mes_in(NCR, ncr_body(env))
    assert r.status_code == 200 and r.json()["processed"] == 1, r.text
    with db() as s:
        n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-M-001")).one()
        assert (n.status, n.disp_kind) == (code("6036", "발행", session=s), code("6035", "보수"))
        assert (n.disp_confirmed, n.repair_rev, n.mes_seq_no) == (False, "R0", 1) and str(n.qty).startswith("1")
        wo = env["wo"]["P50"]
        assert (n.wo_seq, n.proc_seq, n.pjt_seq, n.unit_seq, n.wbs_key) == (wo["wo_seq"], wo["proc_seq"], env["pjt"].pjt_seq, wo["unit_seq"], env["wbs"])
        assert n.defect_type_seq is not None and n.defect_cause_seq is not None and n.sec_grade == 2 and n.target_desc == "원주 용접부 HPEV-CW-017"
        n.rework_wo_seq, n.scrap_etc_seq = 777, 888  # ERP가 채우는 칸
        s.commit()
    mes_in(NCR, ncr_body(env, seq=2, status="처리중", disp_confirmed=True, disp_kind="재작업", content="수정"))
    with db() as s:
        n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-M-001")).one()
        assert (n.status, n.disp_kind, n.disp_confirmed, n.content) == (code("6036", "처리중", session=s), code("6035", "재작업", session=s), True, "수정")
        assert (n.rework_wo_seq, n.scrap_etc_seq, n.mes_seq_no) == (777, 888, 2)
    assert mes_in(NCR, ncr_body(env, seq=2, content="같은 순번")).json()["skipped"] == 1
    assert mes_in(NCR, ncr_body(env, seq=1, content="옛 순번")).json()["skipped"] == 1
    with db() as s:
        assert s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-M-001")).one().content == "수정"


def test_ncr_bad_body(db, env, mes_in):
    assert mes_in(NCR, ncr_body(env, status="없는상태")).status_code == 422
    assert mes_in(NCR, ncr_body(env, status=None)).status_code == 422  # 상태는 필수
    assert mes_in(NCR, ncr_body(env, wo_no="NOPE")).status_code == 404
    r = mes_in(NCR, ncr_body(env, "NCR-M-002", defect_type_cd="XXXX", lot_no="NOLOT"))
    assert r.status_code == 200 and len(r.json()["warnings"]) == 2  # 없는 불량유형·Lot은 반영하고 경고


def _lot(db, item_no="TM7-MAT", lot_no="L-M-1", heat="H-M-1"):
    with sysc(), db() as s:
        item = new_item(s, item_no, lot=True)
        seq = lg.register_lot(s, item_seq=item.item_seq, lot_no=lot_no, src_kind="PUDELV", src_seq=1, heat_no=heat)
        return item.item_no, seq


def hold(db, lot_seq):
    with db() as s:
        return s.get(LgLot, lot_seq).is_hold


def test_ncr_on_material_lot_holds_and_releases_lot(db, env, mes_in):  # 7.11 미결 부적합이 자재 Lot을 대상으로 들어오면 보류를 켜고, 종결되면 끈다
    item_no, lot_seq = _lot(db)
    assert hold(db, lot_seq) is False
    mes_in(NCR, ncr_body(env, "NCR-M-100", lot_no="L-M-1", item_no=item_no, disp_kind="폐기", qty="2"))
    assert hold(db, lot_seq) is True
    with db() as s:
        assert s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-M-100")).one().lot_seq == lot_seq
    mes_in(NCR, ncr_body(env, "NCR-M-100", seq=2, lot_no="L-M-1", item_no=item_no, status="재검사대기"))
    assert hold(db, lot_seq) is True  # 재검사대기도 미결
    mes_in(NCR, ncr_body(env, "NCR-M-100", seq=3, lot_no="L-M-1", item_no=item_no, status="종결", closed_date="2027-01-09", close_kind="처리완료"))
    assert hold(db, lot_seq) is False


def test_lot_stays_held_while_another_ncr_is_open(db, env, mes_in):  # 7.11 한 Lot에 미결 부적합이 둘이면 하나가 종결돼도 보류가 남는다
    item_no, lot_seq = _lot(db, "TM7-MAT2", "L-M-2", "H-M-2")
    kw = dict(lot_no="L-M-2", item_no=item_no)
    mes_in(NCR, ncr_body(env, "NCR-M-110", **kw))
    mes_in(NCR, ncr_body(env, "NCR-M-111", **kw))
    mes_in(NCR, ncr_body(env, "NCR-M-110", seq=2, status="종결", **kw))
    assert hold(db, lot_seq) is True
    mes_in(NCR, ncr_body(env, "NCR-M-111", seq=2, status="종결", **kw))
    assert hold(db, lot_seq) is False


def test_ncr_lot_found_by_lot_no_alone_when_unique(db, env, mes_in):  # 품번이 없어도 LotNo가 하나뿐이면 잇는다. 둘 이상이면 경고
    _, lot_seq = _lot(db, "TM7-MAT3", "L-M-3", "H-M-3")
    r = mes_in(NCR, ncr_body(env, "NCR-M-120", lot_no="L-M-3"))
    assert r.json()["warnings"] == [] and hold(db, lot_seq) is True
    _lot(db, "TM7-MAT4", "L-M-3", "H-M-4")  # 다른 품목의 같은 LotNo
    r = mes_in(NCR, ncr_body(env, "NCR-M-121", lot_no="L-M-3"))
    assert r.status_code == 200 and any("여러 품목" in w for w in r.json()["warnings"])


def test_ncr_visible_to_open_ncr_of_unit(db, env, mes_in):  # 02가 읽는 호기 미결 부적합 조회에 수신분이 나온다(6.5)
    mes_in(NCR, ncr_body(env, "NCR-M-130"))
    with db() as s:
        r = services.open_ncr_of_unit(s, unit_seq=env["pjt"].unit_seqs[0])
        assert [x.ncr_no for x in r.items] == ["NCR-M-130"] and r.items[0].disp_kind == "보수"


# ---------------------------------------------------------------- IF-PMS-08 품질

def test_pms08_queued_on_ncr_and_failed_inspection_not_on_pass(db, env, mes_in):  # 9.1 불합격·부적합 수신 즉시, 합격 수신은 쌓지 않는다
    mes_in(INSP, insp_body(env, "P50", "QI-P-001", items=(("VT", "합격", None),)))
    assert pms(db, env) == []
    mes_in(INSP, insp_body(env, "P70", "QI-P-002", judge="불합격", items=(("RT", "불합격", "결함"),)))
    msgs = pms(db, env)
    assert len(msgs) == 1 and msgs[0]["key"] == f"QC:{env['pjt'].pjt_no}"
    body = msgs[0]["payload"]
    assert body["kind"] == "quality" and body["pjt_no"] == env["pjt"].pjt_no and body["sec_grade"] == 2 and body["data_origin"] == 1
    assert {x["row_type"] for x in body["rows"]} == {"insp"}
    assert {x["insp_no"] for x in body["rows"]} == {"QI-P-001", "QI-P-002"}  # 본문은 그 프로젝트의 전체 품질 현황
    mes_in(NCR, ncr_body(env, "NCR-P-001"))
    msgs = pms(db, env)
    assert len(msgs) == 2 and msgs[0]["state"] == code("1010", "취소") and msgs[1]["state"] == code("1010", "대기")  # 같은 연동 키의 앞 건은 대체


def test_pms08_body_keys_and_values(db, env, mes_in):  # PMS 05 6.6·6.7절 칸 이름
    mes_in(INSP, insp_body(env, "P70", "QI-P-010", judge="불합격", items=(("RT", "불합격", None), ("UT", "합격", None)), ncr_no="NCR-P-010",
                           unit_no=None))
    mes_in(NCR, ncr_body(env, "NCR-P-010", found_insp_no="QI-P-010", status="처리중", disp_confirmed=True, qty="3"))
    with sysc(), db() as s:
        n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-P-010")).one()
        n.rework_wo_seq = env["wo"]["P50"]["wo_seq"]  # 재작업지시가 채우는 칸. 다음 매일 송신에 실린다
    run_task_now("IF-PMS-08.QC.DAILY")
    body = pms(db, env)[-1]["payload"]
    insp = [x for x in body["rows"] if x["row_type"] == "insp"]
    ncrs = [x for x in body["rows"] if x["row_type"] == "ncr"]
    assert len(insp) == 1 and len(ncrs) == 1  # 검사번호 하나에 한 줄(검사항목 줄을 합친다)
    i = insp[0]
    assert set(i) == {"row_type", "insp_no", "task_key", "unit_no", "proc_name", "judge", "insp_date", "insp_party", "report_no", "repair_rev",
                      "ncr_no", "sec_grade", "data_origin"}
    assert i["insp_no"] == "QI-P-010" and i["task_key"] == env["wbs"] and i["proc_name"] == "비파괴검사"
    assert (i["judge"], i["insp_date"], i["insp_party"], i["report_no"], i["repair_rev"]) == ("불합격", "2027-01-05", "자체", "RPT-1", "R0")
    assert i["ncr_no"] == "NCR-P-010" and i["sec_grade"] == 2 and i["data_origin"] == 1 and i["unit_no"]
    n = ncrs[0]
    assert set(n) == {"row_type", "ncr_no", "found_insp_no", "task_key", "unit_no", "proc_name", "disp_kind", "status", "issue_date", "content", "target_desc",
                      "defect_type", "defect_cause", "repair_rev", "qty", "rework_wo_no", "closed_date", "notice_no", "sec_grade", "data_origin"}
    assert (n["ncr_no"], n["found_insp_no"], n["disp_kind"], n["status"], n["qty"], n["notice_no"]) == ("NCR-P-010", "QI-P-010", "보수", "처리중", "3", 1)
    assert (n["defect_type"], n["defect_cause"], n["proc_name"], n["issue_date"]) == ("기공", "용접재료 관리", "용접", "2027-01-06")
    assert n["rework_wo_no"] == env["wo"]["P50"]["wo_no"]


def test_pms08_body_has_a_batch_id_that_grows(db, env, mes_in):  # 본문 전체의 순번: `QC{쌓은 날}-{대기열 건 순번}`. 즉시 건도 매일 예약 건도 같은 순번을 쓴다
    import re

    mes_in(INSP, insp_body(env, "P70", "QI-P-040", judge="불합격", items=(("RT", "불합격", None),)))
    mes_in(NCR, ncr_body(env, "NCR-P-040"))
    run_task_now("IF-PMS-08.QC.DAILY")
    msgs = [m for m in pms(db, env) if m["state"] != code("1010", "취소")]
    ids = []
    for m in outbox_rows(db, "IF-PMS-08", f"QC:{env['pjt'].pjt_no}"):
        got = m["payload"]["batch_id"]
        assert re.fullmatch(r"QC\d{8}-\d+", got) and got.endswith(f"-{m['seq']}"), got  # 그 대기열 건 자신의 순번(쌓은 직후 적는다)
        ids.append((got[2:10], m["seq"]))
    assert len(ids) == 3 and ids == sorted(ids) and len(set(ids)) == 3  # 건마다 커진다(취소된 앞 건도 자기 번호를 가진다)
    assert len(msgs) == 1 and msgs[0]["payload"]["batch_id"] == f"QC{clock.today():%Y%m%d}-{msgs[0]['seq']}"


def test_pms08_dispatch_path(db, env, mes_in):  # 주소는 03 자재와 같은 procurement-quality
    calls = setup_pms(db)
    mes_in(NCR, ncr_body(env, "NCR-P-020"))
    with sysc(), db() as s:  # 이 시험이 보려는 건 IF-PMS-08뿐이다(프로젝트·계획 만들기가 쌓은 다른 대기 건은 취소)
        for o in s.scalars(select(IfOutbox).where(IfOutbox.state == code("1010", "대기"), IfOutbox.if_no != "IF-PMS-08")):
            o.state = code("1010", "취소")
    assert dispatch_due().failed == 0
    assert [p for p, b in calls if b.get("kind") == "quality"] == ["/if/v1/pms/procurement-quality"]


def test_pms08_daily_job(db, env, mes_in):  # 9.1 매일 예약: 결과가 있는 프로젝트마다 한 건
    assert "IF-PMS-08.QC.DAILY" in JOBS
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-08.QC.DAILY")).one()
        assert str(j.run_time) == "02:40:00"
    mes_in(INSP, insp_body(env, "P50", "QI-P-030", items=(("VT", "합격", None),)))  # 합격 검사는 즉시 건이 없다
    assert pms(db, env) == []
    run = run_task_now("IF-PMS-08.QC.DAILY")
    with db() as s:
        assert s.get(SyJobRun, run).erp_result == "성공"
    msgs = pms(db, env)
    assert len(msgs) == 1 and [x["insp_no"] for x in msgs[0]["payload"]["rows"]] == ["QI-P-030"]
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-08", IfOutbox.if_key == f"QC:{env['pjt'].pjt_no}")).one()
        assert (ob.src_table, ob.src_seq, ob.job_run_seq) == ("pj_project", env["pjt"].pjt_seq, run) and ob.sec_grade == 2


def test_pms08_key_prefix_differs_from_materials(db, env, mes_in):  # 연동 계약 6절: 같은 주소의 03 자재 건(`MAT:`)과 키가 겹치지 않는다
    from erp.modules.pu.interfaces.pms_procure import if_key as mat_key
    from erp.modules.qc.interfaces.pms_quality import if_key as qc_key

    assert mat_key("P-1") == "MAT:P-1" and qc_key("P-1") == "QC:P-1"
