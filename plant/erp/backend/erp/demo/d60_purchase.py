"""시연 2-나. 구매요청 → 구매품의(결재) → 품의확정 → 발주 → 납품예정일 변경 (03 설계서 5.3~5.10절, 시나리오 5절 2026-06 ~ 2027-01).

모두 구매팀 이하늘(`200031`)이 화면의 저장(`FrmWPUPjtReq`·`FrmWPUPjtAppro`·`FrmWPUPjtPo`·`FrmWPUPjtDue`)으로 만든다. 요청 → 품의 → 발주는
Jump가 하는 일(`appro_services.init_from_requests`·`po_bulk.init_po_from_appro`)을 불러 그 값으로 저장한다. 결재는 ERP의 [결재상신]
(`sy/appr.py` `submit`)과 그룹웨어가 보내는 IF-GW-03 통지의 수신 처리로 밟는다(`pu_flow`).

## 직접재료비 품의 누계 = 1,650,000,000원 (06 7.9절 예)

| 품의 | 품의일 | 내용 | 금액(부가세 제외) | 문서번호 | 발주 |
|---|---|---|---|---|---|
| L1 | 2026-06-23 | 강판 768 TON (공용) | 1,236,480,000 | PPR-2026-0012 | 2026-06-26 |
| L3 | 2026-09-15 | 3호기 튜브 T22 2,600 M + A1 3,000 M | 70,750,000 | PPR-2026-0021 | 2026-09-18 |
| L4 | 2026-10-13 | 4호기 튜브 T22 2,600 M + A1 3,000 M | 70,750,000 | PPR-2026-0025 | 2026-10-16 |
| L2 | 2026-10-20 | 배관 서포트 160 EA (공용) | 32,000,000 | PPR-2026-0026 | 2026-10-23 |
| L5 | 2026-10-27 | 3호기 용접재료 3종 | 10,550,000 | PPR-2026-0027 | 2026-10-29 |
| L6 | 2026-11-12 | 2호기 튜브 T22 1,800 M + A1 2,400 M | 52,050,000 | PPR-2026-0029 | 2026-11-20 (`PUPO202611200001`) |
| L7 | 2026-11-13 | 2호기 용접재료 3종 | 9,120,000 | PPR-2026-0030 | 2026-11-20 (`PUPO202611200002`) |
| B | 2026-11-16 | 2호기 고압 헤더 가공품(대성정밀) | 168,300,000 | PPR-2026-0031 | 2026-11-20 (`PUPO202611200003`) |
| 합계 | | | **1,650,000,000** | | |

직접재료비가 아닌 품의가 둘 더 있다(검사비 예산과목, 발주 없음): 2026-08-18 비파괴검사 용역 연간 단가계약 150,000,000원(`PPR-2026-0016`, 이 파일의
`_ndt_annual`)과 2027-01-12 RT 재검사 용역 6,000,000원(`d86_jan.py`). 위 직접재료비 누계에는 들어가지 않는다.

L1은 5억 원 이상이라 전결 없이 대표(강태호)까지 결재한다(그룹웨어 개요 10.3절의 위임전결 구간). 나머지는 5천만 원 이상 5억 원 미만(본부장 전결)
또는 5천만 원 미만(구매팀장 전결)이다.

품의 L1~L5의 발주 납기는 모두 2027-01-18 이후다. 강판(L1)·서포트(L2)는 12월에 일부만 납품되고(시연 3가 `d70_receipt.py`) 나머지는 납기 전이라
지연일수가 생기지 않는다(시나리오 6절의 "경고 자재 1건"만 남는다).

## 단가 (구매단가등록, 2026-05-18 이하늘)

튜브 T22 16,250원/M, A1 9,500원/M, 용접재료 ER90SB3 38,000·ER70S2 12,000·E7018 4,300원/KG, 강판 1,610,000원/TON, 서포트 200,000원/EA,
헤더 A01 51,000,000·B01 66,300,000원/EA. 12월 원가(06 7.5절)의 2호기 재료비 18,377,143원 = 튜브 360 M·480 M와 용접재료 5 KG·10 KG
(360×16,250 + 480×9,500 + 5×38,000 + 10×12,000 = 10,720,000) + 강판 5 TON(7,657,143, 강판 풀의 마지막 출고 행)이 되게 정했다.
강판 단가 1,610,000원은 12월 강판 풀(기초 25 TON × 1,500,000 + 12월 입고 10 TON × 1,610,000 = 35 TON 53,600,000원)의 출고단가가
06 7.1절 예와 같은 1,531,428.5714원이 되게 한 값이다(시연 3가 `d76_matout.py` 머리말).
(시연 2가 처음 잡은 단가는 튜브·용접재료 출고 합이 52,880,000원이었는데, 이 출고는 모두 2호기 작업지시로 가서 06 7.5절의 호기별 금액과
맞지 않아 시연 3가 고쳤다. 품의 누계 1,650,000,000원은 강판·서포트의 수량과 단가로 유지했다.)

## 헤더 가공품 품의 (시나리오 5절 2026-11-16 ~ 11-20, 대조 문서 3.6·3.9절)

`PUApproReq202611160002`(같은 날 0001이 먼저 있어야 하므로 채번을 맞췄다: 0001은 작성하다 지운 것으로 본다. 그룹웨어 작성 건 번호가
`EX20261116-0001`이어야 해서 같은 날 상신한 다른 품의를 둘 수 없다). 회차 1 반려 → 회차 2(특이사항에 "견적비교표 첨부(회차 2)") 결재완료·확정.
견적비교표 파일(`견적비교표_대성정밀.pdf`)은 회차 2 상신 전에 이하늘이 구매품의입력의 첨부 탭으로 올린다(03 5.5절, 2026-12-11 반영).
그 파일이 IF-GW-02 `attachments`로 그룹웨어에 가고, 그룹웨어는 ERP 파일 조회로 받아 간다(그룹웨어 시연 seed가 지어 붙이지 않는다).

## IF-PMS-08

밤 23:10에 예약 작업 `IF-PMS-08.PROCURE`를 그 시각으로 돌려 대기열에 쌓고(다음 날 02:30 예약을 앞당겼다고 본다)
바로 보낸 것으로 닫는다. 작업은 같은 세션에서 부르는 `pu_flow.run_job_here`(별도 세션을 여는 `run_job`은 파일 DB에서 잠긴다).
이 파일은 2026-11-20 밤 것만 보낸다. 2026-11-30(튜브 입고)·12-21·2027-01-07(납품예정일 변경) 밤 것은 입고와 날짜순이 되도록
`d70_receipt.py`가 `header_due_change`·`_procure_job`을 불러 보낸다(본문마다 그날까지의 입고가 실린다).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import textpdf
from plant_common.codes import code

from ..modules.da.models import DaWh
from ..modules.pj.models import PjProject
from ..modules.pu import appro_services, po_bulk
from ..modules.pu.models import PuAppro, PuApproRow, PuPo, PuReq
from ..modules.sy import appr
from . import pu_flow as gw
from . import util as u
from .d50_bom import BOM_ROWS, PJT_NO

ORDER = 60

BUYER = "200031"  # 이하늘(구매팀)
PM, TEAM_LEAD, HEAD, KANG = "150012", "100009", "070002", "050001"  # 김도윤(협조)·노은정(결재)·배성훈(전결)

# 품의 하나 = 구매요청 하나 = 발주 하나. boms: (재료자원 순번, 요청수량 = 재료자원 총소요량)
# events: (일시, 종류, 사람, 줄번호, 줄종류, 의견). 완료 통지는 마지막 이벤트 25초 뒤에 자동으로 붙인다
PAST = [
    dict(key="L1", boms=[1], cust="C00003", due="2027-01-29", req_at="2026-06-22 09:40", appro_at="2026-06-23 10:05",
         submit_at="2026-06-23 10:20:10", gw_id="GW20260623-000001", doc_no="PPR-2026-0012", po_at="2026-06-26 10:30",
         events=[("2026-06-23 10:28:30", "상신", None, None, None, None),
                 ("2026-06-23 15:10:00", "협조", PM, 1, "협조", "동의. 강판 소요량을 확인하였습니다."),
                 ("2026-06-24 09:40:00", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
                 ("2026-06-25 11:20:00", "승인", HEAD, 3, "결재", "해당 기안을 승인합니다."),
                 ("2026-06-25 16:05:00", "승인", KANG, 4, "결재", "승인합니다.")], final=KANG),
    dict(key="L3", boms=[10, 11], cust="C00003", due="2027-03-15", req_at="2026-09-14 11:00", appro_at="2026-09-15 09:50",
         submit_at="2026-09-15 10:05:10", gw_id="GW20260915-000001", doc_no="PPR-2026-0021", po_at="2026-09-18 10:00",
         events=[("2026-09-15 10:12:30", "상신", None, None, None, None),
                 ("2026-09-15 16:20:00", "협조", PM, 1, "협조", "동의. 3호기 일정에 맞습니다."),
                 ("2026-09-16 10:05:00", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
                 ("2026-09-17 09:30:00", "전결", HEAD, 3, "결재", "전결합니다.")], final=HEAD),
    dict(key="L4", boms=[12, 13], cust="C00003", due="2027-05-14", req_at="2026-10-12 10:30", appro_at="2026-10-13 09:40",
         submit_at="2026-10-13 09:55:10", gw_id="GW20261013-000001", doc_no="PPR-2026-0025", po_at="2026-10-16 10:00",
         events=[("2026-10-13 10:03:30", "상신", None, None, None, None),
                 ("2026-10-13 14:30:00", "협조", PM, 1, "협조", "동의. 4호기 일정에 맞습니다."),
                 ("2026-10-14 11:00:00", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
                 ("2026-10-15 10:10:00", "전결", HEAD, 3, "결재", "전결합니다.")], final=HEAD),
    dict(key="L2", boms=[2], cust="C00003", due="2027-03-31", req_at="2026-10-19 14:00", appro_at="2026-10-20 10:30",
         submit_at="2026-10-20 10:45:10", gw_id="GW20261020-000001", doc_no="PPR-2026-0026", po_at="2026-10-23 10:15",
         events=[("2026-10-20 10:52:30", "상신", None, None, None, None),
                 ("2026-10-20 15:30:00", "협조", PM, 1, "협조", "동의."),
                 ("2026-10-21 09:50:00", "전결", TEAM_LEAD, 2, "결재", "전결합니다.")], final=TEAM_LEAD),
    dict(key="L5", boms=[14, 15, 16], cust="C00003", due="2027-04-30", req_at="2026-10-26 09:30", appro_at="2026-10-27 09:40",
         submit_at="2026-10-27 09:50:10", gw_id="GW20261027-000001", doc_no="PPR-2026-0027", po_at="2026-10-29 10:00",
         events=[("2026-10-27 09:58:30", "상신", None, None, None, None),
                 ("2026-10-27 14:00:00", "협조", PM, 1, "협조", "동의."),
                 ("2026-10-28 10:25:00", "전결", TEAM_LEAD, 2, "결재", "전결합니다.")], final=TEAM_LEAD),
]
# 11월: 2호기 튜브·용접재료(발주는 11-20에 헤더 가공품과 같이), 헤더 가공품
NOV = [
    dict(key="L6", boms=[3, 4], cust="C00003", due="2026-11-30", req_at="2026-11-10 10:00", appro_at="2026-11-12 09:30",
         submit_at="2026-11-12 09:44:10", gw_id="GW20261112-000001", doc_no="PPR-2026-0029", po_at=None,
         events=[("2026-11-12 09:52:30", "상신", None, None, None, None),
                 ("2026-11-12 15:40:00", "협조", PM, 1, "협조", "동의. 2호기 일정에 맞습니다."),
                 ("2026-11-13 10:15:00", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
                 ("2026-11-13 16:05:00", "전결", HEAD, 3, "결재", "전결합니다.")], final=HEAD),
    dict(key="L7", boms=[5, 6, 9], cust="C00003", due="2026-11-27", req_at="2026-11-10 10:05", appro_at="2026-11-13 10:10",
         submit_at="2026-11-13 10:25:10", gw_id="GW20261113-000001", doc_no="PPR-2026-0030", po_at=None,
         events=[("2026-11-13 10:33:30", "상신", None, None, None, None),
                 ("2026-11-13 15:00:00", "협조", PM, 1, "협조", "동의."),
                 ("2026-11-16 09:20:00", "전결", TEAM_LEAD, 2, "결재", "전결합니다.")], final=TEAM_LEAD),
]

PRICE_AT = "2026-05-18 10:00"
APPR_KIND = "ApprovalReqPMS"
QUOTE_FILE = "견적비교표_대성정밀.pdf"  # 문서 B-2의 첨부(그룹웨어 04 7.13절)
# 견적비교표의 다른 두 업체 견적: (업체, [품의 행 순서대로 단가], 납기). 선정 업체(대성정밀)의 값은 품의 본문에서 읽는다.
# 그룹웨어 시연 seed(`s950_demo_docs.py`의 `QUOTE_OTHERS`)와 같아야 한다: 그룹웨어가 같은 입력으로 다시 만들어 크기·해시를 대조한다
QUOTE_OTHERS = [("세진정밀(주)", [53_500_000, 69_000_000], "2027-01-08"), ("동우기계(주)", [55_200_000, 71_500_000], "2027-01-15")]


def quote_pdf(head: list[dict], rows: list[dict]) -> bytes:
    """구매품의 결재 본문(IF-GW-02 `body`의 머리표·명세 행)으로 견적비교표 PDF를 만든다(`plant_common.textpdf`, 같은 입력이면 같은 바이트).
    그룹웨어 시연 seed가 받은 본문으로 같은 함수를 부른다."""
    h = {x["key"]: x["value"] for x in head}
    items = [(r["item_name"], r["spec"], int(r["qty"])) for r in rows]
    best = (rows[0]["vendor"], [int(r["price"]) for r in rows], rows[0]["due_date"])
    return textpdf.quote_sheet_pdf(str(h["appr_no"]), items, [best, *QUOTE_OTHERS], writer=f"{h['appr_dept']} {h['appr_emp']}")


def a_grade(s, a: PuAppro) -> int | None:
    """품의 문서의 등급(행의 프로젝트·품목 중 높은 값, 03 7.13절). 첨부 파일 등급은 이보다 낮게 둘 수 없다."""
    rows = list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq)))
    return appro_services.doc_attributes(s, rows)[0]


# ---------------------------------------------------------------- 도우미

def _pjt(s) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.pjt_no == PJT_NO, PjProject.is_current == True)).one()  # noqa: E712


def _head_of(s, p, pjt: PjProject, **extra) -> dict:
    emp = u.emp_by_no(s, BUYER)
    return {"biz_unit_seq": pjt.biz_unit_seq, "dept_seq": emp.dept_seq, "emp_seq": emp.emp_seq, **extra}


def _price_master(s, pjt: PjProject) -> None:
    """구매단가등록: 품목마다 기본거래처 단가 한 줄(2026-05-01부터, 확정)."""
    price_of = {item_no: price for _serl, item_no, _unit, _base, price, _proc in BOM_ROWS}
    vendor = {"PH-HPHDR-A01": "C00002", "PH-HPHDR-B01": "C00002"}
    rows = []
    for item_no, price in price_of.items():
        it = u.item_by_no(s, item_no)
        rows.append({"_state": "A", "biz_unit_seq": pjt.biz_unit_seq, "item_seq": it.item_seq, "pu_unit": it.base_unit_seq,
                     "cust_seq": u.cust_by(s, vendor.get(item_no, "C00003")).cust_seq, "cur_code": "KRW", "price": price,
                     "is_vat_incl": False, "valid_from": "2026-05-01", "is_default": True, "is_confirmed": True,
                     "remark": "시연 seed 기준 단가"})
    with u.as_user(s, BUYER, PRICE_AT) as p:
        u.screen_save(s, p, "FrmWPUPrice", sheets={"sheet1": rows})


def _wh_p1_mat(s) -> int | None:
    w = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-MAT")).first()
    return w.wh_seq if w else None


def make_request(s, pjt: PjProject, doc: dict, *, wbs: str | None = None) -> PuReq:
    """구매요청입력: 재료자원 행(`PJBOM`)을 그대로 요청한다(요청수량 = 총소요량)."""
    from ..modules.pj.models import PjBom

    bom = {b.serl: b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt.pjt_seq))}
    rows = []
    for n in doc["boms"]:
        b = bom[n]
        row = {"_state": "A", "from_kind": "PJBOM", "from_seq": pjt.pjt_seq, "from_serl": n, "pjt_seq": pjt.pjt_seq,
               "unit_seq": b.unit_seq, "item_seq": b.item_seq, "unit_code": b.pur_unit_seq, "req_qty": b.total_qty,
               "due_req_date": doc["due"], "in_out_kind": code("5003", "내수", session=s), "cust_seq": u.cust_by(s, doc["cust"]).cust_seq,
               "wh_seq": _wh_p1_mat(s)}
        if wbs:
            row["wbs_key"] = u.wbs_key(PJT_NO, wbs)
        rows.append(row)
    with u.as_user(s, BUYER, doc["req_at"]) as p:
        head = _head_of(s, p, pjt, req_date=doc["req_at"][:10])
        r = u.screen_save(s, p, "FrmWPUPjtReq", head=head, sheets={"items": rows})
    return s.get(PuReq, r["key"]["req_seq"])


def make_appro(s, pjt: PjProject, doc: dict, req: PuReq) -> PuAppro:
    """구매품의입력: 요청 행을 품의로 넘긴 값(Jump)으로 저장한다. 단가는 구매단가에서 들어오고 거래처는 요청의 것이다."""
    keys = [(req.req_seq, n) for n in range(1, len(doc["boms"]) + 1)]
    with u.as_user(s, BUYER, doc["appro_at"]) as p:
        init = appro_services.init_from_requests(s, p, keys)
        rows = []
        for r in init["sheets"]["items"]:
            rows.append({k: r[k] for k in ("_state", "pjt_seq", "unit_seq", "wbs_key", "item_seq", "pu_unit", "in_out_kind", "cust_seq",
                                            "maker", "due_req_date", "appro_qty", "cur_code", "ex_rate", "price", "is_vat_incl",
                                            "vat_rate", "wh_seq", "budget_acct_seq", "from_kind", "from_seq", "from_serl") if k in r})
        h = init["head"]
        head = {"biz_unit_seq": h["biz_unit_seq"], "appro_date": doc["appro_at"][:10], "dept_seq": h["dept_seq"], "emp_seq": h["emp_seq"]}
        r = u.screen_save(s, p, "FrmWPUPjtAppro", head=head, sheets={"items": rows})
    a = s.get(PuAppro, r["key"]["appro_seq"])
    return a


def submit_appro(s, a: PuAppro, at: str) -> str:
    """[결재상신]: IF-GW-02(그룹웨어 가짜 응답)을 지나 작성 건 번호를 받는다."""
    with u.as_user(s, BUYER, at) as p:
        with u.if_log_in_session():
            out = appr.submit(APPR_KIND, a.appro_seq, p, session=s)
    return out["result"]["draft_no"]


def approve_flow(s, a: PuAppro, rnd: int, doc_id: str, events: list[tuple], *, doc_no: str, final: str) -> None:
    """그룹웨어가 보내는 IF-GW-03 통지(상신 → 협조·승인·전결 → 완료)를 수신 처리로 받는다. 완료되면 ERP가 구매품의를 확정한다."""
    gw.approve_flow(s, doc_kind=APPR_KIND, erp_doc_no=a.appro_no, rnd=rnd, doc_id=doc_id, events=events, drafter=BUYER, drafter_dept="D500",
                    doc_no=doc_no, final=final)


def make_po(s, pjt: PjProject, a: PuAppro, at: str) -> PuPo:
    """구매발주입력: 확정된 품의의 행을 발주로 넘긴 값(Jump)으로 저장한다. 납품예정일은 요청납기일이다."""
    n = len(list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq))))
    keys = [(a.appro_seq, i) for i in range(1, n + 1)]
    with u.as_user(s, BUYER, at) as p:
        init = po_bulk.init_po_from_appro(s, p, keys)
        h = init["head"]
        head = {k: h[k] for k in ("biz_unit_seq", "dept_seq", "emp_seq", "in_out_kind", "cust_seq", "cur_code", "ex_rate")}
        head["po_date"] = at[:10]
        rows = []
        for r in init["sheets"]["items"]:
            rows.append({k: r[k] for k in ("_state", "pjt_seq", "unit_seq", "wbs_key", "item_seq", "unit_code", "maker", "due_date", "po_qty",
                                            "price", "is_vat_incl", "vat_rate", "wh_seq", "budget_acct_seq", "from_kind", "from_seq",
                                            "from_serl") if k in r})
        r = u.screen_save(s, p, "FrmWPUPjtPo", head=head, sheets={"items": rows})
    return s.get(PuPo, r["key"]["po_seq"])


def _do_doc(s, pjt: PjProject, doc: dict, out: dict) -> PuAppro:
    req = make_request(s, pjt, doc)
    a = make_appro(s, pjt, doc, req)
    draft = submit_appro(s, a, doc["submit_at"])
    assert draft.startswith(f"EX{doc['submit_at'][:10].replace('-', '')}-"), draft
    approve_flow(s, a, 1, doc["gw_id"], doc["events"], doc_no=doc["doc_no"], final=doc["final"])
    a = s.get(PuAppro, a.appro_seq)
    assert a.is_confirmed, f"{doc['key']} 품의확정이 되지 않았습니다"
    out[doc["key"]] = a
    if doc["po_at"]:
        out["PO_" + doc["key"]] = make_po(s, pjt, a, doc["po_at"])
    return a


def _headers(s, pjt: PjProject, out: dict) -> None:
    """헤더 가공품: 2026-11-16 ~ 11-20 (시나리오 5절)."""
    doc = dict(key="B", boms=[7, 8], cust="C00002", due="2026-12-28", req_at="2026-11-12 13:30")
    req = make_request(s, pjt, doc, wbs="4.5.2")
    # 같은 날 0001이 먼저 있어야 한다: 채번을 맞춘다(0001은 작성하다 지운 것)
    u.set_next_no(s, "PU_APPRO", date(2026, 11, 16), 2)
    doc["appro_at"] = "2026-11-16 09:26"
    a = make_appro(s, pjt, doc, req)
    assert a.appro_no == "PUApproReq202611160002", a.appro_no
    assert int(a.krw_amt_sum) == 168_300_000 and int(a.krw_vat_sum) == 16_830_000, (a.krw_amt_sum, a.krw_vat_sum)

    # 11-16 09:31 [결재상신] → 회차 1. 09:40 상신(문서 B-1), 14:10 김도윤 협조
    d1 = submit_appro(s, a, "2026-11-16 09:31:05")
    assert d1 == "EX20261116-0001", d1
    for serl, (at, kind, who, line_no, line_kind, comment) in enumerate([
            ("2026-11-16 09:40:12", "상신", None, None, None, None),
            ("2026-11-16 14:10:05", "협조", PM, 1, "협조", "동의. 2호기 일정에 맞습니다."),
            ("2026-11-17 10:20:30", "반려", TEAM_LEAD, 2, "결재", "견적 비교표가 첨부되지 않음")], start=1):
        extra = {"drafter_emp_no": BUYER, "draft_dept_cd": "D500"} if kind == "상신" else {}
        gw.receive_gw(s, gw.gw_event(s, doc_id="GW20261116-000005", doc_kind=APPR_KIND, erp_doc_no=a.appro_no, rnd=1, serl=serl,
                                     kind=kind, at=at, who=who or BUYER, line_no=line_no, line_kind=line_kind, comment=comment, **extra))
    s.expire_all()
    a = s.get(PuAppro, a.appro_seq)
    assert code_name_of(a.appr_status) == "반려", code_name_of(a.appr_status)

    # 11-18 09:12 이하늘이 견적비교표를 붙여 다시 [결재상신](회차 2). 첨부 탭으로 올리고(09:05) 특이사항에 적어 저장한다(09:06).
    # 파일은 IF-GW-02 `attachments`(이름·크기·해시·`/if/v1/erp/files/{묶음}-{순번}`)로 그룹웨어에 가고 그룹웨어가 파일 조회로 받아 간다.
    # 내용은 품의 본문으로 만든 견적비교표(`quote_pdf`: 업체 셋의 금액·합계·납기)다. 그룹웨어 시연 seed가 받은 본문으로 같은 함수를 불러
    # ERP가 알려 준 크기·해시와 대조한다.
    from ..modules.pu.services import build_appro_body

    ab = build_appro_body(s, a.appro_seq)
    with u.as_user(s, BUYER, "2026-11-18 09:05") as p:
        from plant_common import attach as attachmod

        gseq, _serl = attachmod.add_file(None, QUOTE_FILE, quote_pdf(ab.head, ab.spec["rows"]), src=("pu_appro", None), sec_grade=a_grade(s, a),
                                         data_origin=1, content_type="application/pdf", session=s)
    with u.as_user(s, BUYER, "2026-11-18 09:06") as p:
        h = {"appro_seq": a.appro_seq, "biz_unit_seq": a.biz_unit_seq, "appro_date": a.appro_date, "appro_no": a.appro_no,
             "dept_seq": a.dept_seq, "emp_seq": a.emp_seq, "remark": "견적비교표 첨부(회차 2)", "attach_group_seq": gseq,
             "updated_at": a.updated_at}
        u.screen_save(s, p, "FrmWPUPjtAppro", head=h, sheets={})
    assert s.get(PuAppro, a.appro_seq).attach_group_seq == gseq
    d2 = submit_appro(s, a, "2026-11-18 09:12:00")
    assert d2 == "EX20261118-0001", d2
    approve_flow(s, a, 2, "GW20261118-000007", [
        ("2026-11-18 09:20:11", "상신", None, None, None, None),
        ("2026-11-18 11:05:40", "협조", PM, 1, "협조", "동의. 견적 비교표 확인했습니다."),
        ("2026-11-18 15:40:02", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
        ("2026-11-19 10:02:15", "전결", HEAD, 3, "결재", "전결합니다.")], doc_no="PPR-2026-0031", final=HEAD)
    s.expire_all()
    a = s.get(PuAppro, a.appro_seq)
    assert a.is_confirmed and a.confirmed_by == u.user_by_no(s, HEAD).user_seq, "구매품의확정(확정자 070002)이 아닙니다"
    out["B"] = a


def _ndt_annual(s, pjt: PjProject) -> PuAppro:
    """2026-08-18 비파괴검사 용역 연간 단가계약 품의 150,000,000원(검사비 예산과목, 프로젝트 공통 = 호기 없음, 거래처 한결비파괴검사(주)).

    PMS 종합 대시보드의 조기 경보(검사비 예산 초과 6,000,000원)가 ERP의 실제 품의 누계에서 나오게 한다: 검사비 예산 150,000,000원을 이 품의가
    다 쓰고, 2027-01-12 재검사 용역 품의(6,000,000원, `d86_jan.py`)가 더해져 156,000,000원이 된다. 2026-12 비파괴검사 용역비 50,000,000원은
    일반전표(`d82_slips.py`)로 원가에 들어간 것이라 이 품의와 따로 센다.

    품의까지만 만든다(발주 없음). 발주를 만들면 조달 현황(IF-PMS-08 `procurement_status_rows`)에 납기가 있는 줄이 생겨 시나리오가 정한 "경고 자재 1건"이
    흔들리고, 구매/외주 마감 점검의 입고·정산 대상이 된다. 재검사 품의도 품의 확정까지만이라 같은 방식이다.
    결재: 협조 김도윤 → 승인 노은정 → 전결 배성훈(5천만 원 이상 5억 원 미만). 그룹웨어 문서번호는 같은 해 `PPR-2026-0012`(06-23)와 `0021`(09-15) 사이 번호다.
    """
    from ..modules.da.models import DaUnit
    from ..modules.pj.models import PjBudgetAcct
    from .d10_master import make_items

    make_items(s, [("SV-NDT-01", "비파괴검사 용역(RT·UT·MT·PT)", "비파괴검사 연간 단가계약 용역(RT·UT·MT·PT)", "부자재", "소모품", "EA", None, False, "구매")],
               who=BUYER, at="2026-08-18 09:00")
    it = u.item_by_no(s, "SV-NDT-01")
    acct = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "검사비")).one().budget_acct_seq
    ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one().unit_seq
    emp = u.emp_by_no(s, BUYER)
    with u.as_user(s, BUYER, "2026-08-18 10:00") as p:
        head = {"biz_unit_seq": pjt.biz_unit_seq, "appro_date": "2026-08-18", "dept_seq": emp.dept_seq, "emp_seq": emp.emp_seq,
                "remark": "비파괴검사 용역 연간 단가계약(RT·UT·MT·PT, 한결비파괴검사(주))"}
        row = {"_state": "A", "pjt_seq": pjt.pjt_seq, "item_seq": it.item_seq, "pu_unit": ea, "in_out_kind": code("5003", "내수", session=s),
               "cust_seq": u.cust_by(s, "C00004").cust_seq, "due_req_date": "2027-03-31", "appro_qty": 1, "cur_code": "KRW", "ex_rate": 1,
               "price": 150_000_000, "is_vat_incl": False, "vat_rate": 10, "budget_acct_seq": acct}
        res = u.screen_save(s, p, "FrmWPUPjtAppro", head=head, sheets={"items": [row]})
    a = s.get(PuAppro, res["key"]["appro_seq"])
    assert a.appro_no == "PUApproReq202608180001", a.appro_no
    assert int(a.krw_amt_sum) == 150_000_000 and int(a.krw_vat_sum) == 15_000_000, (a.krw_amt_sum, a.krw_vat_sum)
    draft = submit_appro(s, a, "2026-08-18 10:15:10")
    assert draft == "EX20260818-0001", draft
    approve_flow(s, a, 1, "GW20260818-000001", [
        ("2026-08-18 10:23:30", "상신", None, None, None, None),
        ("2026-08-18 15:10:00", "협조", PM, 1, "협조", "동의. 검사비 예산(1.5억) 범위의 연간 단가계약입니다."),
        ("2026-08-19 10:20:00", "승인", TEAM_LEAD, 2, "결재", "해당 기안을 승인합니다."),
        ("2026-08-20 09:35:00", "전결", HEAD, 3, "결재", "전결합니다.")], doc_no="PPR-2026-0016", final=HEAD)
    a = s.get(PuAppro, a.appro_seq)
    assert a.is_confirmed, "검사비 연간 단가계약 품의가 확정되지 않았습니다"
    return a


def code_name_of(v) -> str | None:
    from plant_common.codes import code_name

    return code_name(v) if v else None


def _due_change(s, pjt: PjProject, po: PuPo, at: str, new_due: str, reason: str, text: str) -> None:
    """프로젝트구매납기정보등록: 발주 행의 납품예정일을 바꾸고 이력이 한 줄씩 쌓인다(03 5.10절)."""
    with u.as_user(s, BUYER, at) as p:
        q = u.screen_query(s, p, "FrmWPUPjtDue", cond={"biz_unit_seq": pjt.biz_unit_seq, "po_no": po.po_no})
        rows = []
        for r in q["sheets"]["list"]["rows"]:
            rows.append({"_state": "U", "po_seq": r["po_seq"], "serl": r["serl"], "updated_at": r["updated_at"], "new_due_date": new_due,
                         "chg_reason": code("5009", reason, session=s), "vendor_reply_date": at[:10], "delay_reason": text})
        assert rows
        u.screen_save(s, p, "FrmWPUPjtDue", head=None, sheets={"list": rows})


HEADER_PO = "PUPO202611200003"
# (변경 일시, 새 납품예정일, 변경사유, 지연 사유) — 그날 밤 23:10에 IF-PMS-08을 보낸다
HEADER_DUE_CHANGES = [("2026-12-21 10:15", "2027-01-08", "원소재 입고 지연", "협력사 소재 입고 지연"),
                      ("2027-01-07 14:20", "2027-01-22", "협력사 생산 지연", "협력사 가공 일정 지연")]


def header_due_change(s, i: int) -> None:
    """헤더 가공품 발주의 납품예정일 변경 `i`번째(0부터)와 그날 밤 IF-PMS-08. 입고와 날짜순으로 섞이게 d70이 부른다."""
    at, new_due, reason, text = HEADER_DUE_CHANGES[i]
    po = s.scalars(select(PuPo).where(PuPo.po_no == HEADER_PO)).one()
    _due_change(s, _pjt(s), po, at, new_due, reason, text)
    _procure_job(s, f"{at[:10]} 23:10")


def _procure_job(s, at: str) -> int:
    """그날 밤 IF-PMS-08(조달 현황)을 대기열에 쌓고 바로 보낸 것으로 닫는다. 쌓은 본문의 행 수를 돌려준다."""
    run = gw.run_job_here(s, "IF-PMS-08.PROCURE", at)
    u.mark_outbox_sent(s, delay=timedelta(seconds=8), only=("IF-PMS-08",))
    return run


def run(s) -> None:
    pjt = _pjt(s)
    out: dict = {}
    _price_master(s, pjt)
    with gw.date_gw():
        for doc in PAST:
            _do_doc(s, pjt, doc, out)
            if doc["key"] == "L1":  # 날짜순: 06-23 강판 다음이 08-18 검사 용역 연간 단가계약
                out["NDT"] = _ndt_annual(s, pjt)
        for doc in NOV:
            _do_doc(s, pjt, doc, out)
        _headers(s, pjt, out)

    # 11-20 발주: 튜브(0001) → 용접재료(0002) → 헤더 가공품(0003)
    out["PO_L6"] = make_po(s, pjt, out["L6"], "2026-11-20 09:30")
    out["PO_L7"] = make_po(s, pjt, out["L7"], "2026-11-20 09:50")
    out["PO_B"] = make_po(s, pjt, out["B"], "2026-11-20 10:20")
    assert [out[k].po_no for k in ("PO_L6", "PO_L7", "PO_B")] == ["PUPO202611200001", "PUPO202611200002", "PUPO202611200003"]
    assert out["PO_L6"].cust_seq == u.cust_by(s, "C00003").cust_seq and out["PO_B"].cust_seq == u.cust_by(s, "C00002").cust_seq
    _procure_job(s, "2026-11-20 23:10")
    # 그 뒤의 납품예정일 변경(12-21, 01-07)과 그날 밤 IF-PMS-08은 입고(11-27 ~ 12-08)와 날짜순이 되도록 d70_receipt.py가 한다(`header_due_changes`)

    # 확정된 P1 직접재료비 품의 누계 점검 (06 7.9절 예)
    from ..modules.pj.models import PjBudgetAcct

    mat = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "직접재료비", PjBudgetAcct.acct_level == 2)).one().budget_acct_seq
    total = sum(int(r.krw_amt or 0) for r in s.scalars(select(PuApproRow).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
                                                       .where(PuAppro.is_confirmed == True, PuApproRow.pjt_seq == pjt.pjt_seq,  # noqa: E712
                                                              PuApproRow.budget_acct_seq == mat)))
    assert total == 1_650_000_000, f"확정된 P1 직접재료비 품의 누계가 {total:,}원입니다"
