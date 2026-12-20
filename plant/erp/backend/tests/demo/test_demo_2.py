"""시연 seed 2: 재료자원, 구매품의와 결재 B, 발주와 납품예정일 변경, 전표와 결재 C (시나리오 5절 2026-04 ~ 2026-12, 대조 문서 3.4·3.6·3.9절).

시연 seed(`erp.demo.run_all`)는 세션에 한 번만 돌고(`conftest.demo_template`) 이 모듈은 그 사본을 읽는다.
"""

from __future__ import annotations

import json
from datetime import date, datetime

from sqlalchemy import func, select

from plant_common.codes import code, code_name

from erp.demo import util
from erp.modules.ac.models import AcAccount, AcSlip, AcSlipRow
from erp.modules.da.models import DaCust, DaItem
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.pj.models import PjBom, PjBudgetAcct, PjProject, PjUnit
from erp.modules.pu.models import PuAppro, PuApproRow, PuPo, PuPoDueHist, PuPoRow, PuReq
from erp.modules.sy.models import SyApprLink, SyApprLinkEvent, SyUser

P1 = "HRS-260202-001"
HDR = "PUApproReq202610160002"


def _p(s) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.pjt_no == P1, PjProject.is_current == True)).one()  # noqa: E712


def _appro(s, no: str) -> PuAppro:
    return s.scalars(select(PuAppro).where(PuAppro.appro_no == no)).one()


def _po(s, no: str) -> PuPo:
    return s.scalars(select(PuPo).where(PuPo.po_no == no)).one()


def _links(s, doc_no: str) -> list[SyApprLink]:
    return list(s.scalars(select(SyApprLink).where(SyApprLink.erp_doc_no == doc_no).order_by(SyApprLink.appr_round)))


def _events(s, link: SyApprLink) -> list[SyApprLinkEvent]:
    return list(s.scalars(select(SyApprLinkEvent).where(SyApprLinkEvent.link_seq == link.link_seq).order_by(SyApprLinkEvent.event_serl)))


# ---------------------------------------------------------------- 재료자원

def test_bom_rows_match_pms_assumptions(demo_db):
    """재료자원 16행. PMS 시연 seed가 가정한 순번: 2호기 튜브 T22 = 3, 2호기 고압 헤더 가공품 = 7."""
    with demo_db() as s:
        p = _p(s)
        units = {x.unit_seq: x.unit_no for x in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq))}
        bom = {b.serl: b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == p.pjt_seq))}
        assert sorted(bom) == list(range(1, 17))
        no_of = {b.serl: s.get(DaItem, b.item_seq).item_no for b in bom.values()}
        assert no_of[3] == "RM-TB-213T22-3840" and units[bom[3].unit_seq] == f"{P1}-02"
        assert no_of[4] == "RM-TB-210A1-3832"
        assert (no_of[7], no_of[8]) == ("PH-HPHDR-A01", "PH-HPHDR-B01") and units[bom[7].unit_seq] == f"{P1}-02"
        assert {no_of[i] for i in (5, 6, 9)} == {"CM-ER90SB3-24", "CM-ER70S2-24", "CM-E7018-32"}
        assert no_of[1] == "PL-SA516G70-P1" and bom[1].unit_seq is None and int(bom[1].total_qty) == 768  # 공용: 192 × 호기수 4
        assert no_of[2] == "SP-PIPE-SUPPORT-01" and bom[2].unit_seq is None and int(bom[2].total_qty) == 160
        assert code_name(bom[1].proc_cd) == "공용자재" and code_name(bom[3].proc_cd) == "전용자재"
        acct = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "직접재료비", PjBudgetAcct.acct_level == 2)).one()
        assert {b.budget_acct_seq for b in bom.values()} == {acct.budget_acct_seq}
        assert int(bom[7].amt) == 102_000_000 and int(bom[8].amt) == 66_300_000
        assert (int(bom[3].total_qty), int(bom[3].unit_price)) == (1800, 16_250)
        assert s.get(SyUser, bom[3].created_by).user_id == "150012"  # 등록한 사람 김도윤


# ---------------------------------------------------------------- 구매품의: 누계와 번호

PAST_DOCS = [  # (품의번호, 금액(부가세 제외), 결재 문서번호, 발주번호)
    ("PUApproReq202605230001", 1_236_480_000, "PPR-2026-0012", "PUPO202605260001"),
    ("PUApproReq202608150001", 70_750_000, "PPR-2026-0021", "PUPO202608180001"),
    ("PUApproReq202609130001", 70_750_000, "PPR-2026-0025", "PUPO202609160001"),
    ("PUApproReq202609200001", 32_000_000, "PPR-2026-0026", "PUPO202609230001"),
    ("PUApproReq202609260001", 10_550_000, "PPR-2026-0027", "PUPO202609280001"),
    ("PUApproReq202610120001", 52_050_000, "PPR-2026-0029", "PUPO202610200001"),
    ("PUApproReq202610130001", 9_120_000, "PPR-2026-0030", "PUPO202610200002"),
    (HDR, 168_300_000, "PPR-2026-0031", "PUPO202610200003"),
]


def test_confirmed_direct_material_total_is_1650m(demo_db):
    """06 7.9절의 예: P1 직접재료비 품의 단계 누계 1,650,000,000원(예산 1,800,000,000의 91.7%)."""
    with demo_db() as s:
        p = _p(s)
        acct = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "직접재료비", PjBudgetAcct.acct_level == 2)).one()
        total = s.scalar(select(func.sum(PuApproRow.krw_amt)).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
                         .where(PuAppro.is_confirmed == True, PuApproRow.pjt_seq == p.pjt_seq,  # noqa: E712
                                PuApproRow.budget_acct_seq == acct.budget_acct_seq))
        assert int(total) == 1_650_000_000
        assert round(1_650_000_000 / 1_800_000_000 * 100, 1) == 91.7
        assert s.scalar(select(func.count()).select_from(PuAppro)) == 10  # 8건 + 2026-07-18 검사비 연간 단가계약 품의 + 2026-12-12 RT 재검사 용역 품의(검사비, 시연 3나)
        # 06 집계 함수가 같은 값을 낸다(품의일 기준 2026-11까지 누계)
        from erp.modules.co.budget_actual_services import appro_amounts

        month, cum = appro_amounts(s, {p.pjt_seq}, "202611")
        assert cum[(p.pjt_seq, acct.budget_acct_seq)] == 1_650_000_000 and month == {}


def test_appro_numbers_amounts_and_approval_docs(demo_db):
    with demo_db() as s:
        for no, amt, doc_no, _po_no in PAST_DOCS:
            a = _appro(s, no)
            assert a.is_confirmed and code_name(a.appr_status) == "결재완료" and int(a.krw_amt_sum) == amt, no
            assert int(a.krw_vat_sum) == amt // 10
            last = _links(s, no)[-1]
            assert (code_name(last.link_status), last.appr_doc_no, last.confirm_result) == ("결재완료", doc_no, "성공"), no
            assert a.dept_seq == util.dept_by_cd(s, "D500").dept_seq and a.emp_seq == util.emp_by_no(s, "200031").emp_seq
        assert [a.appro_no for a in s.scalars(select(PuAppro).where(PuAppro.appro_date == date(2026, 10, 16)))] == [HDR]  # 같은 날 0001은 채번만


def test_ndt_annual_contract_appro(demo_db):
    """2026-07-18 비파괴검사 용역 연간 단가계약 품의 150,000,000원(검사비, 프로젝트 공통, 한결비파괴검사(주)): 협조 김도윤 → 승인 노은정 → 전결 배성훈, 발주 없음."""
    with demo_db() as s:
        a = _appro(s, "PUApproReq202607180001")
        assert a.is_confirmed and code_name(a.appr_status) == "결재완료" and (int(a.krw_amt_sum), int(a.krw_vat_sum)) == (150_000_000, 15_000_000)
        assert a.dept_seq == util.dept_by_cd(s, "D500").dept_seq and a.emp_seq == util.emp_by_no(s, "200031").emp_seq
        assert a.confirmed_by == util.user_by_no(s, "070002").user_seq
        (row,) = s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq))
        assert s.get(PjBudgetAcct, row.budget_acct_seq).acct_name == "검사비" and row.unit_seq is None
        assert row.cust_seq == util.cust_by(s, "C00004").cust_seq and row.item_seq == util.item_by_no(s, "SV-NDT-01").item_seq
        assert not row.po_qty  # 발주를 만들지 않는다(조달 현황·구매 마감 점검에 걸리지 않게)
        link = _links(s, a.appro_no)[-1]
        assert (code_name(link.link_status), link.appr_doc_id, link.appr_doc_no, link.gw_draft_no, link.final_approver_emp_no, link.confirm_result) == (
            "결재완료", "GW20260718-000001", "PPR-2026-0016", "EX20260718-0001", "070002", "성공")
        assert [(e.event_kind, e.actor_emp_no) for e in _events(s, link)] == [
            ("상신", "200031"), ("협조", "150012"), ("승인", "100009"), ("전결", "070002"), ("완료", "070002")]
        assert [x.appro_no for x in s.scalars(select(PuAppro).where(PuAppro.appro_date == date(2026, 7, 18)))] == [a.appro_no]


def test_request_to_appro_to_po_chain_and_bom_progress(demo_db):
    """요청 → 품의 → 발주가 이어져 재료자원 진행수량이 총소요량과 같다(진행상태 완료)."""
    with demo_db() as s:
        p = _p(s)
        for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == p.pjt_seq)):
            assert b.progress_qty == b.total_qty and code_name(b.progress_cd) == "완료", b.serl
        reqs = list(s.scalars(select(PuReq).order_by(PuReq.req_date, PuReq.req_seq)))
        assert len(reqs) == 8 and all(r.is_confirmed for r in reqs)
        for po in s.scalars(select(PuPo)):
            for row in s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq)):
                assert row.from_kind == "PUAPPRO"
                ar = s.get(PuApproRow, (row.from_seq, row.from_serl))
                assert ar.po_qty == ar.appro_qty and ar.from_kind == "PUREQ"


# ---------------------------------------------------------------- 헤더 가공품 품의 (결재 B)

def test_header_appro_content(demo_db):
    with demo_db() as s:
        a = _appro(s, HDR)
        rows = list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq).order_by(PuApproRow.serl)))
        assert [(util.item_by_no(s, n).item_seq == r.item_seq, int(r.appro_qty), int(r.price)) for n, r in
                zip(("PH-HPHDR-A01", "PH-HPHDR-B01"), rows)] == [(True, 2, 51_000_000), (True, 1, 66_300_000)]
        assert (int(a.krw_amt_sum), int(a.krw_vat_sum), int(a.krw_tot_sum)) == (168_300_000, 16_830_000, 185_130_000)
        assert a.appro_date == date(2026, 10, 16) and a.remark == "견적비교표 첨부(회차 2)"
        unit2 = s.scalars(select(PjUnit).where(PjUnit.unit_no == f"{P1}-02")).one()
        for r in rows:
            assert r.cust_seq == util.cust_by(s, "대성정밀(주)").cust_seq and r.due_req_date == date(2026, 11, 27)
            assert r.unit_seq == unit2.unit_seq and r.wbs_key == util.wbs_key(P1, "4.5.2") and r.pjt_seq == _p(s).pjt_seq
        assert a.created_by == util.user_by_no(s, "200031").user_seq  # 입력한 사람 이하늘
        assert (a.confirmed_by, a.confirmed_at) == (util.user_by_no(s, "070002").user_seq, datetime(2026, 10, 19, 10, 2, 41))


def test_header_appro_approval_rounds(demo_db):
    """회차 1 반려(10-17 노은정), 회차 2 완료(10-19 배성훈 전결). 결재 문서 ID·작성 건 번호·문서번호는 그룹웨어 seed와 같다."""
    with demo_db() as s:
        r1, r2 = _links(s, HDR)
        assert (r1.appr_round, code_name(r1.link_status), r1.gw_draft_no, r1.appr_doc_id, r1.appr_doc_no) == (
            1, "반려", "EX20261016-0001", "GW20261016-000005", None)
        assert (r2.appr_round, code_name(r2.link_status), r2.gw_draft_no, r2.appr_doc_id, r2.appr_doc_no) == (
            2, "결재완료", "EX20261018-0001", "GW20261018-000007", "PPR-2026-0031")
        assert r1.drafter_emp_no == r2.drafter_emp_no == "200031"
        assert (r1.requested_at, r1.submitted_at) == (datetime(2026, 10, 16, 9, 31, 5), datetime(2026, 10, 16, 9, 40, 12))
        assert (r2.requested_at, r2.submitted_at) == (datetime(2026, 10, 18, 9, 12, 0), datetime(2026, 10, 18, 9, 20, 11))
        e1, e2 = _events(s, r1), _events(s, r2)
        assert [(e.event_kind, e.actor_emp_no, e.event_at) for e in e1] == [
            ("상신", "200031", datetime(2026, 10, 16, 9, 40, 12)), ("협조", "150012", datetime(2026, 10, 16, 14, 10, 5)),
            ("반려", "100009", datetime(2026, 10, 17, 10, 20, 30))]
        assert e1[-1].comment == "견적 비교표가 첨부되지 않음"
        assert [(e.event_kind, e.actor_emp_no, e.event_at) for e in e2] == [
            ("상신", "200031", datetime(2026, 10, 18, 9, 20, 11)), ("협조", "150012", datetime(2026, 10, 18, 11, 5, 40)),
            ("승인", "100009", datetime(2026, 10, 18, 15, 40, 2)), ("전결", "070002", datetime(2026, 10, 19, 10, 2, 15)),
            ("완료", "070002", datetime(2026, 10, 19, 10, 2, 15))]
        assert (r2.final_approver_emp_no, r2.final_actor_emp_no, r2.confirm_result) == ("070002", "070002", "성공")
        # IF-GW-02 작성 건 두 번이 연동 기록에 있다
        keys = [x.if_key for x in s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-02", IfLog.if_key.like(f"ApprovalReqPMS|{HDR}|%")))]
        assert sorted(keys) == [f"ApprovalReqPMS|{HDR}|1", f"ApprovalReqPMS|{HDR}|2"]


def test_header_appro_confirm_reply_in_outbox(demo_db):
    """2026-10-19 10:02:41 IF-GW-04 확정성공이 대기열에 쌓였고(그 뒤 보낸 것으로 닫혔다) 본문이 그룹웨어 seed와 같다."""
    with demo_db() as s:
        o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04", IfOutbox.if_key == "GW20261018-000007")).one()
        assert o.created_at == datetime(2026, 10, 19, 10, 2, 41) and code_name(o.state) == "성공" and o.done_at > o.created_at
        b = json.loads(o.payload)
        assert (b["doc_kind_cd"], b["erp_doc_no"], b["appr_round"], b["reply_serl"], b["reply_kind"], b["erp_status"]) == (
            "ApprovalReqPMS", HDR, 2, 1, "확정성공", "결재완료")
        assert (b["confirm_name"], b["confirmer_emp_no"], b["confirmer_name"]) == ("구매품의확정", "070002", "배성훈")
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.if_no == "IF-GW-04", IfOutbox.if_key == "GW20261016-000005")) == 0


# ---------------------------------------------------------------- 발주와 납품예정일 변경

def test_purchase_orders(demo_db):
    with demo_db() as s:
        for _no, amt, _d, po_no in PAST_DOCS:
            po = _po(s, po_no)
            assert int(po.amt_sum) == amt and po.doc_kind == "PJT" and po.emp_seq == util.emp_by_no(s, "200031").emp_seq, po_no
        nov = [(po.po_no, po.po_date, s.get(DaCust, po.cust_seq).cust_name) for po in
               s.scalars(select(PuPo).where(PuPo.po_date == date(2026, 10, 20)).order_by(PuPo.po_no))]
        assert nov == [("PUPO202610200001", date(2026, 10, 20), "한빛강관(주)"), ("PUPO202610200002", date(2026, 10, 20), "한빛강관(주)"),
                       ("PUPO202610200003", date(2026, 10, 20), "대성정밀(주)")]
        # 튜브 발주: 11월 출고(360 M, 480 M)보다 넉넉히, 단가는 16,250·9,500(시연 3가가 06 7.5절의 호기별 재료비에 맞춰 고침)
        tube = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == _po(s, "PUPO202610200001").po_seq).order_by(PuPoRow.serl)))
        assert [(util.item_by_no(s, n).item_seq == r.item_seq, int(r.po_qty), int(r.price), r.due_date) for n, r in
                zip(("RM-TB-213T22-3840", "RM-TB-210A1-3832"), tube)] == [(True, 1800, 16_250, date(2026, 10, 31)), (True, 2400, 9_500, date(2026, 10, 31))]
        assert all(r.po_qty > 480 for r in tube) and all(r.delv_qty == r.po_qty and r.in_qty == r.po_qty for r in tube)  # 2026-10-31 전량 입고(시연 3가)
        weld = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == _po(s, "PUPO202610200002").po_seq).order_by(PuPoRow.serl)))
        assert [util.item_by_no(s, n).item_seq == r.item_seq for n, r in zip(("CM-ER90SB3-24", "CM-ER70S2-24", "CM-E7018-32"), weld)] == [True] * 3
        assert [int(r.price) for r in weld] == [38_000, 12_000, 4_300]


def test_header_po_due_changes_and_history(demo_db):
    with demo_db() as s:
        po = _po(s, "PUPO202610200003")
        rows = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq).order_by(PuPoRow.serl)))
        assert [(r.orig_due_date, r.due_date) for r in rows] == [(date(2026, 11, 27), date(2026, 12, 22))] * 2
        a = _appro(s, HDR)
        assert all(r.from_kind == "PUAPPRO" and r.from_seq == a.appro_seq for r in rows)
        for r in rows:
            hs = list(s.scalars(select(PuPoDueHist).where(PuPoDueHist.po_seq == r.po_seq, PuPoDueHist.po_serl == r.serl).order_by(PuPoDueHist.chg_no)))
            assert [(h.chg_no, h.before_due_date, h.after_due_date, code_name(h.chg_reason), h.created_at) for h in hs] == [
                (1, date(2026, 11, 27), date(2026, 12, 8), "원소재 입고 지연", datetime(2026, 11, 21, 10, 15)),
                (2, date(2026, 12, 8), date(2026, 12, 22), "협력사 생산 지연", datetime(2026, 12, 7, 14, 20))]
            assert hs[0].delay_reason == "협력사 소재 입고 지연"
            assert {h.created_by for h in hs} == {util.user_by_no(s, "200031").user_seq}


def test_if_pms_08_nightly_batches(demo_db):
    """2026-10-20·10-31·11-21·2026-12-07 밤 IF-PMS-08이 대기열에 쌓였다가 보낸 것으로 닫혔다. 본문마다 그날까지의 입고와 납품예정일이 실린다."""
    with demo_db() as s:
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-08", IfOutbox.if_key == f"MAT:{P1}").order_by(IfOutbox.outbox_seq)))
        # 10-31 밤은 튜브가 입고된 날(시연 3가-1), 12-17 밤은 시연 3나(시연 기준일 전날 밤)
        assert [(o.created_at, code_name(o.state)) for o in rows] == [
            (datetime(2026, 10, 20, 23, 10), "성공"), (datetime(2026, 10, 31, 23, 10), "성공"), (datetime(2026, 11, 21, 23, 10), "성공"),
            (datetime(2026, 12, 7, 23, 10), "성공"), (datetime(2026, 12, 17, 23, 10), "성공")]
        cur, tube_in = [], []
        for o in rows:
            b = json.loads(o.payload)
            assert b["kind"] == "materials" and b["pjt_no"] == P1 and b["batch_end"]["row_count"] == len(b["rows"]) == 16
            hdr = [r for r in b["rows"] if r["bom_serl"] == 7]
            assert len(hdr) == 1
            h = hdr[0]
            assert (h["unit_no"], h["item_no"], h["vendor_name"], h["last_po_no"], h["orig_due_date"], h["stage"]) == (
                f"{P1}-02", "PH-HPHDR-A01", "대성정밀(주)", "PUPO202610200003", "2026-11-27", "발주")
            assert h["supply_kind"]["name"] == "전용자재" and (h["need_qty"], h["po_qty"]) == ("2", "2")
            cur.append(h["cur_due_date"])
            tube = [r for r in b["rows"] if r["bom_serl"] == 3][0]
            assert (tube["unit_no"], tube["item_no"], tube["last_po_no"], tube["vendor_name"], tube["orig_due_date"]) == (
                f"{P1}-02", "RM-TB-213T22-3840", "PUPO202610200001", "한빛강관(주)", "2026-10-31")
            tube_in.append((tube["in_qty"], tube["delay_days"]))
        assert cur == ["2026-11-27", "2026-11-27", "2026-12-08", "2026-12-22", "2026-12-22"]  # 납품예정일이 바뀐 그날 밤 본문에 새 값이 실렸다
        assert tube_in == [("0", 0)] + [("1800", 0)] * 4  # 튜브는 10-31에 전량 입고: 그날 밤부터 입고로 실리고 지연으로 보이지 않는다
        # 2026-12-22로 늦춰진 가공품의 납품 지연은 아직 없다(납기 전이다)
        last = json.loads(rows[-1].payload)
        assert [r["delay_days"] for r in last["rows"] if r["bom_serl"] in (7, 8)] == [0, 0]


def test_no_pending_outbox_after_demo_2(demo_db):
    with demo_db() as s:
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.state == code("1010", "대기", session=s))) == 0


# ---------------------------------------------------------------- 전표와 결재 C

def test_slip_c_is_waiting_for_approval(demo_db):
    with demo_db() as s:
        sl = s.scalars(select(AcSlip).where(AcSlip.slip_no == "20261215-0012")).one()
        assert (sl.acct_date, sl.is_approved, code_name(sl.appr_status), sl.dr_total, sl.cr_total) == (date(2026, 12, 15), False, "결재중", 4_620_000, 4_620_000)
        assert sl.dept_seq == util.dept_by_cd(s, "D120").dept_seq and sl.emp_seq == util.emp_by_no(s, "220018").emp_seq
        assert sl.created_by == util.user_by_no(s, "220018").user_seq
        rows = list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq).order_by(AcSlipRow.serl)))
        names = {r.serl: s.get(AcAccount, r.acct_seq).acct_name for r in rows}
        assert names == {1: "(제)소모품비", 2: "부가세대급금", 3: "미지급금"}
        assert [(int(r.dr_amt), int(r.cr_amt)) for r in rows] == [(4_200_000, 0), (420_000, 0), (0, 4_620_000)]
        assert {r.cust_seq for r in rows} == {util.cust_by(s, "C00008").cust_seq} and all(r.pjt_seq is None for r in rows)  # 프로젝트 직접 전표가 아니다
        (link,) = _links(s, "20261215-0012")
        assert (code_name(link.link_status), link.gw_draft_no, link.appr_doc_id, link.appr_round) == ("결재중", "EX20261217-0001", "GW20261217-000003", 1)
        assert link.drafter_emp_no == "220018" and link.requested_at == datetime(2026, 12, 17, 14, 12, 28)  # 전표는 12-15 입력, [결재상신]은 목 12-17
        assert [(e.event_kind, e.event_at) for e in _events(s, link)] == [("상신", datetime(2026, 12, 17, 14, 20, 8))]  # 그 뒤 통지는 없다
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.if_key == "GW20261217-000003")) == 0


def test_january_slips_and_numbering(demo_db):
    """15일 앞 번호는 채번을 맞춰 비웠고(0012), 12월의 일반전표 6건은 결재로 승인됐다."""
    with demo_db() as s:
        jan = list(s.scalars(select(AcSlip).where(AcSlip.acct_date >= date(2026, 12, 1)).order_by(AcSlip.slip_no)))
        assert [x.slip_no for x in jan] == ["20261204-0001", "20261206-0001", "20261208-0001", "20261211-0001", "20261212-0001",
                                            "20261213-0001", "20261215-0012"]
        assert all(x.is_approved and code_name(x.appr_status) == "결재완료" for x in jan[:-1])
        # 12월 전표에는 프로젝트 직접 전표가 없다(12월 잠정 원가는 시연 3이 정한다). 11월 전표는 시연 3가가 만든다
        assert not any(r.pjt_seq for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq.in_([x.slip_seq for x in jan]))))


# ---------------------------------------------------------------- 화면으로 읽기

def _appro_seq(demo_db, no: str) -> int:
    with demo_db() as s:
        return _appro(s, no).appro_seq


def test_screen_appro_as_lee(demo_login, demo_db):
    """이하늘이 구매품의 화면에서 `PUApproReq202610160002`를 본다: 확정, 결재 이력(회차 1 반려, 회차 2 완료)과 문서번호."""
    c = demo_login("200031")
    seq = _appro_seq(demo_db, HDR)
    r = c.post("/api/v1/pu/FrmWPUPjtAppro/query", json={"cond": {}, "key": {"appro_seq": seq}})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["appro_no"], h["appr_status_nm"], h["is_confirmed"], h["emp_nm"], h["dept_nm"]) == (HDR, "결재완료", True, "이하늘", "구매팀")
    assert (h["krw_amt_sum"], h["krw_vat_sum"], h["krw_tot_sum"]) == (168300000, 16830000, 185130000)
    items = j["sheets"]["items"]["rows"]
    assert [(x["item_no"], x["appro_qty"], x["price"], x["cust_nm"], x["due_req_date"]) for x in items] == [
        ("PH-HPHDR-A01", "2", "51000000", "대성정밀(주)", "2026-11-27"), ("PH-HPHDR-B01", "1", "66300000", "대성정밀(주)", "2026-11-27")]
    st1 = c.get(f"/api/v1/sy/appr/ApprovalReqPMS/{seq}/status", params={"round": 1})
    st2 = c.get(f"/api/v1/sy/appr/ApprovalReqPMS/{seq}/status", params={"round": 2})
    assert st1.status_code == 200 and st2.status_code == 200, (st1.text, st2.text)
    s1, s2 = st1.json(), st2.json()
    assert (s1["head"]["round"], s1["head"]["appr_doc_no"]) == (1, "미부여") and s1["rounds"] == [2, 1]
    assert [x["status"] for x in s1["steps"]] == ["상신", "협조", "반려"]
    assert (s2["head"]["round"], s2["head"]["appr_doc_no"], s2["head"]["status"]) == (2, "PPR-2026-0031", "결재완료")
    assert [x["status"] for x in s2["steps"]] == ["상신", "협조", "승인", "전결", "완료"]


def test_screen_po_as_lee(demo_login, demo_db):
    """발주 화면에서 `PUPO202610200003`의 납품예정일 2026-12-22와, 납기정보 화면의 변경 이력 두 줄."""
    c = demo_login("200031")
    with demo_db() as s:
        po = _po(s, "PUPO202610200003")
        biz = po.biz_unit_seq
        po_seq = po.po_seq
    r = c.post("/api/v1/pu/FrmWPUPjtPo/query", json={"cond": {}, "key": {"po_seq": po_seq}})
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["head"]["po_no"], j["head"]["cust_nm"], j["head"]["po_date"]) == ("PUPO202610200003", "대성정밀(주)", "2026-10-20")
    rows = j["sheets"]["items"]["rows"]
    assert [(x["item_no"], x["due_date"], x["orig_due_date"], x["appro_no"]) for x in rows] == [
        ("PH-HPHDR-A01", "2026-12-22", "2026-11-27", HDR), ("PH-HPHDR-B01", "2026-12-22", "2026-11-27", HDR)]
    q = c.post("/api/v1/pu/FrmWPUPjtDue/query", json={"cond": {"biz_unit_seq": biz, "po_no": "PUPO202610200003"}})
    assert q.status_code == 200, q.text
    lst = q.json()["sheets"]["list"]["rows"]
    assert [(x["due_date"], x["chg_count"]) for x in lst] == [("2026-12-22", 2), ("2026-12-22", 2)]
    # 변경 이력(아래 시트): 행을 고르면 두 줄
    h = c.post("/api/v1/pu/FrmWPUPjtDue/query", json={"cond": {"biz_unit_seq": biz}, "key": {"po_seq": po_seq, "serl": 1}})
    assert h.status_code == 200, h.text
    hist = h.json()["sheets"]["hist"]["rows"]
    assert [(x["chg_no"], x["before_due_date"], x["after_due_date"], x["chg_reason_nm"], x["created_by_nm"]) for x in hist] == [
        (1, "2026-11-27", "2026-12-08", "원소재 입고 지연", "이하늘"), (2, "2026-12-08", "2026-12-22", "협력사 생산 지연", "이하늘")]


def test_screen_slip_as_hwang(demo_login, demo_db):
    """황지민이 전표입력 화면에서 `20261215-0012`를 본다: 결재대기(미승인, 결재중)."""
    c = demo_login("220018")
    with demo_db() as s:
        seq = s.scalars(select(AcSlip.slip_seq).where(AcSlip.slip_no == "20261215-0012")).one()
    r = c.post("/api/v1/ac/FrmWACSlip/query", json={"cond": {}, "key": {"slip_seq": seq}})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["slip_no"], h["is_approved"], h["appr_status_nm"], h["emp_nm"], h["dept_nm"]) == ("20261215-0012", False, "결재중", "황지민", "재무팀")
    rows = j["sheets"]["rows"]["rows"]
    assert [(x["acct_nm"], x["dr_amt"], x["cr_amt"], x["cust_nm"]) for x in rows] == [
        ("(제)소모품비", 4200000, 0, "한빛상사"), ("부가세대급금", 420000, 0, "한빛상사"), ("미지급금", 0, 4620000, "한빛상사")]
    st = c.get(f"/api/v1/sy/appr/Slip/{seq}/status")
    assert st.status_code == 200, st.text
    sj = st.json()
    assert (sj["head"]["status"], sj["head"]["appr_doc_no"], sj["head"]["round"]) == ("결재중", "미부여", 1)
    assert [x["status"] for x in sj["steps"]] == ["상신"]
