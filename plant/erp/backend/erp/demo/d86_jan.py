"""시연 3나-2. 2026년 12월: MES에서 온 실적·검사·부적합, 재작업지시, 12월 출고, 검사비 품의, 밤 작업 (시나리오 5절의 12월, 대조 문서 3.5·3.7절).

날짜순 한 줄거리(`run`의 `steps`)로 돈다: 예약 작업(밤)이 그 시각까지의 값으로 송신 본문을 쌓으므로 사건의 순서가 시각 순서여야 한다.
MES가 보낸 것은 ERP의 **수신 처리 함수**를 그 본문으로 부른다(`util.receive`. 본문 모양은 MES 송신 코드 `pp/outbound.py`·`qi/outbound.py`·`nc/outbound.py`,
값은 MES 시연 seed `wd/seed/s690_demo.py`·`qi/seed/s740_demo_insp.py`·`nc/seed/s750_demo_ncr.py`·`mt/seed/s580_demo.py`와 같다).
IF-MES-07은 주소가 둘(검사 `inspections`·부적합 `ncrs`)이라 부적합은 `_route`로 부적합 주소로 받는다. 직접 INSERT한 곳은 없다.

| 일시 | 일 | 번호·내용 |
|---|---|---|
| 2026-11-29 16:34 | MES 자주검사 VT(0001 공정완료 직전, 박서준) → IF-MES-07 | `QI-2026-01568`(합격) |
| 12-04 ~ 12-16 | MES 작업실적·노무실적(IF-MES-03·04): 증발기 코일 0003(P50 WC150, 박서준·송지호) 작업일마다 한두 번 | 실적번호는 MES 채번(`WR` + 날짜 + 그날 순번) |
| 12-08 14:55 | 과열기 RT 검사 합격(IF-MES-07) | `QI-2026-00087`(RT 48/0/0) |
| 12-08 15:00 | 0002(과열기 코일 RT, P70 WC170) 공정완료 실적(최유진, IF-MES-03) | `WR202612080003` |
| 12-08 15:11 | 오세훈이 생산입고대기조회 → 생산입고입력: 0002는 최종 공정이라 생산입고 누계가 차야 완료된다(04 7.8절) → 완료 → IF-MES-02(MES 15:12)·IF-PMS-06 완료 2 / 전체 5 | |
| 12-08 밤 | IF-PMS-08(품질) | |
| 12-11 | 증발기 RT 촬영(구태오)·판독(최유진), 11:05 검사 불합격(IF-MES-07), 11:19 부적합 발행(IF-MES-07 순번 1) | `WR202612110002`·`0006`, `QI-2026-00118`(RT 29/1/0, `HPEV-CW-017`), `NCR-2026-0031` |
| 12-11 밤 | IF-PMS-08(품질) | |
| 12-12 14:08 | 부적합 처리유형 보수(R1) 확정, 처리중(IF-MES-07 순번 2) | |
| 12-12 15:01 | 오세훈이 부적합조회에서 [재작업지시] → 재작업지시생성 → IF-MES-08 (MES 15:02 접수) | `202612120001`(원작업지시 `202611160003`, 작업예정 12-21) |
| 12-12 16:10 | 이하늘 RT 재검사 용역 구매품의(검사비) 6,000,000원 → 결재(같은 날 17:42 전결) → 확정 | `PUApproReq202612120001`, 문서번호 `PPR-2026-0032` |
| 12-12 밤 | IF-PMS-07.DAILY(2026-12 잠정 비용: 검사비 품의 6,000,000만) | |
| 12-14 | 2호기 후속 모듈용 튜브·용접봉 출고 | `202612140001` |
| 12-15 | 2호기 용접봉 E7018 20 KG 출고(작업지시 없음) → IF-MES-09 | `202612150003`(Lot `HW-7018-2612-031`) |
| 12-16 17:12 | MES 자주검사 VT(0003 공정완료 직전) → IF-MES-07 | `QI-2026-00131`(합격) |
| 12-16 17:20 | 0003 공정완료 실적 `WR202612160007`(13:00~17:20, 박서준·송지호) → ERP 작업지시 완료(P50은 최종 공정이 아니다) → IF-MES-02(완료, MES 17:22)·IF-PMS-06 완료 3 / 전체 5 · 재작업 1 | |
| 12-16 밤 | IF-PMS-08(품질) | |
| 12-17 밤 | IF-PMS-07.DAILY(2026-12 잠정 비용), IF-PMS-10.DAILY(실적공수), IF-PMS-08(조달·품질) | |

## 만들 때 정한 것

- IF-PMS-06(제작 실적)은 실적을 받을 때·작업지시가 완료될 때 쌓는다(`pd/interfaces/pms_actual.py`). 예약 작업이 아니라 받은 때 쌓이고 바로 보낸 것으로 닫는다.
- **2호기 코일 0002의 완료는 생산입고가 해야 한다**: ERP 04 7.8절은 최종 공정 작업지시를 "양품 누계 ≥ 지시수량, 공정 완료, 생산입고 누계 ≥ 지시수량"으로 완료한다.
  입고하려면 그 생산계획 공정마다 공정검사 최종판정이 합격이어야 한다(7.7절). 필수 검사항목은 P50이 VT, P70이 RT다(기준 seed `qc/seed/s695_qc_master.py`).
  VT는 MES의 자주검사 `QI-2026-01568`(11월 29일 것인데 11월분 단계가 보내지 않아 여기서 그 시각으로 받는다), RT는 `QI-2026-00087`이다.
- **2026-12 잠정 직접재료비 31,000,000원**(PMS 시연 seed가 가정한 값): 12월 프로젝트자재출고(12-14 `202612140001`·12-15 `202612150003`)의 수량 × 11월 결산 기말 단가
  (잠정값 = 당월 출고 수량 × 전월 기말 단가, `co/budget_actual_services.py`)다. 튜브 T22 1,000 M(16,250,000) + A1 1,500 M(14,250,000) + 용접봉 ER90S-B3 3 KG(114,000)
  + ER70S-2 25 KG(300,000) + E7018 20 KG(86,000) = 31,000,000. 12-14 출고는 2호기 후속 모듈(고압 증기 드럼 등)용 선출고로 보았다(작업지시 없음, MES 시연 seed에는 없는 출고).
  3호기는 튜브 입고(품의 L3, 납기 2027-02-15)가 아직이라 3호기 축 재고가 없어 2호기 축에서 냈다.
- **검사비 품의 6,000,000원**(PMS 시연 seed가 가정한 값. PMS 종합 대시보드가 12-13 집계에서 "검사비 예산 초과 6,000,000원"을 보이려면 12-12에 품의가 있어야 한다):
  구매품의 한 건(품목 `SV-NDT-RT-01` RT 재검사 용역, 2호기, 거래처 한결비파괴검사(주) `C00004`, 부가세 별도, 예산과목 검사비). 결재는 협조 김도윤 → 전결 노은정
  (5천만 원 미만 구간)이다. 그룹웨어 결재 문서 ID는 같은 날 일반전표(`d68_slip.py`, 16:23 상신)가 먼저 `GW20261212-000001`·`EX20261212-0001`을 쓰므로
  다음인 `GW20261212-000002`, 작성 건 번호 `EX20261212-0002`다(그래서 이 품의는 그 전표 상신 뒤인 16:26에 [결재상신]한다). 그룹웨어 시연 seed에는 이 문서가 없다(ERP만의 문서).
  검사비 예산 150,000,000원은 2026-07-18 연간 단가계약 품의(`d60_purchase.py` `_ndt_annual`)가 다 쓰고, 이 품의가 더해 누계 156,000,000원이 된다.
- 재작업지시는 MES 시연 seed가 받은 한 건(P50 WC150, 순서 10, 작업예정 12-21)만 만든다. 재작업지시 화면의 기본 공정(원작업지시의 공정과 그 뒤 검사 공정)에서 첫 줄만 남겼다.
  납기는 ERP가 정한다: 원작업지시의 납기(2026-12-20)와 작업예정일 중 늦은 날 = 2026-12-21(04 5.4.8절. MES seed의 12-22는 병합 때 고칠 값).
- MES가 12월에 실제로 보내는 값(MES 세션 확인, `plant-mes` 161b681): 생산입고 대상(IF-MES-05 `prod-in-targets`)은 `WR202612080003` 한 건, 자재 식별 확인은
  `MI202612150002` 한 건(출고 `202612150003`)이다. 자재투입(IF-MES-06)은 12월에는 없다(11월 두 건은 `d78_mes.py`가 받는다). 정지 시간은 작업시간에서 뺀다. 식별 확인은 12-15 출고 뒤에 받는다. 생산입고 대상 통지는 그 실적을 받을 때
  (`d78_mes.send`) 견본에서 같이 받는다(15:00:24. 생산입고 대기 표시와 통지 순번 `mes_in_seq_no` 1).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta

from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration import inbound

from ..modules.pd.models import PdProc, PdWorkcenter, PdWorkorder
from ..modules.pj.models import PjMatOut
from ..modules.pu.models import PuAppro
from ..modules.qc.models import QcNcr
from ..modules.sy import appr
from . import peer
from . import pu_flow as gw
from . import util as u
from .d10_master import make_items
from .d60_purchase import APPR_KIND, BUYER, PM, TEAM_LEAD
from .d74_production import PROD
from .d76_matout import out as matout
from .d76_matout import tag_check
from .d78_mes import MES, Res, hours, net_minutes, receive_result, send

ORDER = 86

P1 = "HRS-260202-001"
P, S, YU, GU = "190027", "X250031", "210044", "X260001"  # 박서준, 송지호, 최유진(검사원), 구태오(한결비파괴검사 촬영원)


# ---------------------------------------------------------------- MES 실적

def _res(wo_no: str, result_no: str, day: str, st: str, en: str, people: list, *, done: bool = False, stop_min: int = 0) -> Res:
    """실적 한 건. people의 원소는 사번 또는 (사번, 작업시간(분)) — 중간에 빠진 사람은 분을 직접 준다.
    `stop_min`은 그 실적의 정지 시간(분)이다. MES는 작업시간 = 전체 − 휴게 − 정지로 보낸다(MES 03 7.4절)."""
    a, b = u.dt(f"{day} {st}"), u.dt(f"{day} {en}")
    full = net_minutes(a, b) - stop_min
    out = []
    for p in people:
        emp, m = (p, full) if isinstance(p, str) else p
        out.append((emp, m, hours(m)))
    return Res(wo_no, a, b, out, proc_done=done, result_no=result_no, extra={"work_min": full} if stop_min else {})


def _day(wo: str, day: str, sessions: list[tuple]) -> list[Res]:
    """sessions의 원소: (그날 순번, 시작, 끝, 사람들[, 공정완료[, 정지 분]])."""
    return [_res(wo, f"WR{day.replace('-', '')}{n}", day, st, en, people, done=bool(rest and rest[0]), stop_min=rest[1] if len(rest) > 1 else 0)
            for (n, st, en, people, *rest) in sessions]


def results() -> list[Res]:
    """MES 시연 seed(`wd/seed/s690_demo.py` flow_0003, `qi/seed/s740_demo_insp.py`)의 12월 실적. 번호의 순번은 MES seed가 정한 그날 순번이다."""
    c3 = "202611160003"
    rs: list[Res] = []
    morning, afternoon = ("08:05", "11:58"), ("13:05", "16:55")
    rs += _day(c3, "2026-12-04", [("0001", *morning, [P]), ("0002", *afternoon, [P])])
    rs += _day(c3, "2026-12-05", [("0003", "08:00", "11:58", [P, S]), ("0004", "13:05", "16:50", [P])])
    for d in ("2026-12-06", "2026-12-07", "2026-12-08", "2026-12-12", "2026-12-13"):
        rs += _day(c3, d, [("0001", *morning, [P]), ("0002", *afternoon, [P])])
    rs += _day(c3, "2026-12-09", [("0001", *morning, [P])])
    rs += _day(c3, "2026-12-11", [("0001", *morning, [P]), ("0007", *afternoon, [P])])
    # 12-14 오전: 크레인·운반 대기 09:40 ~ 10:10(30분) 정지를 뺀 205분·3.41667(MES `plant-mes` 161b681이 보내는 값). 오후: 송지호 15:00 자재 정리로 빠짐
    rs += _day(c3, "2026-12-14", [("0002", "08:05", "12:00", [P], False, 30), ("0005", "13:00", "17:00", [P, (S, 120)])])
    rs += _day(c3, "2026-12-16", [("0003", "08:02", "12:00", [P]), ("0007", "13:00", "17:20", [P, (S, 240)], True)])  # 오전 238분·3.96667. 송지호 17:00 퇴근
    rs += _day("202611160002", "2026-12-08", [("0003", "13:10", "15:00", [YU], True)])  # 과열기 RT 후 공정완료
    rs += _day("202611160004", "2026-12-11", [("0002", "08:30", "12:00", [GU]), ("0006", "10:30", "11:10", [YU])])  # 증발기 RT 촬영·판독
    return rs


# ---------------------------------------------------------------- 연동 수신(주소가 둘인 인터페이스)

@contextmanager
def _route(if_no: str, path: str):
    """IF-MES-07은 주소가 둘(검사·부적합)이다. `util.receive`는 첫 번째 주소로 받으므로 부적합 주소로 잠깐 바꾼다."""
    ep = inbound.ENDPOINTS[("POST", path)]
    old = inbound.BY_IF[if_no]
    inbound.BY_IF[if_no] = ep
    try:
        yield
    finally:
        inbound.BY_IF[if_no] = old


def _wo(s, no: str) -> PdWorkorder:
    return s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == no)).one()


def _scope(s, wo: PdWorkorder) -> dict:
    from ..modules.pj.models import PjProject, PjUnit

    pjt = s.scalars(select(PjProject).where(PjProject.pjt_seq == wo.pjt_seq, PjProject.is_current.is_(True))).one()
    return {"pjt_no": pjt.pjt_no, "unit_no": s.get(PjUnit, wo.unit_seq).unit_no, "wbs_key": wo.wbs_key, "sec_grade": wo.sec_grade,
            "data_origin": wo.data_origin}


def inspection(s, insp_no: str, at: str, wo_no: str, proc_cd: str, judge: str, item_cd: str, result_value: str | None, *, inspector: str = YU) -> None:
    """IF-MES-07 검사 한 건(자체 검사, 검사항목 하나). 검사 일시 = 확정 시각. `repair_rev` R0."""
    wo = _wo(s, wo_no)
    t = u.dt(at)
    body = {"insp_no": insp_no, "seq_no": 1, "insp_date": t.date().isoformat(), "wo_no": wo_no, "proc_cd": proc_cd, "insp_kind": "공정검사",
            "insp_party": "자체", "judge": judge, "inspector_emp_no": inspector, "repair_rev": "R0", "ncr_no": None, **_scope(s, wo),
            "items": [{"insp_item_cd": item_cd, "result_value": result_value, "item_judge": judge}]}
    res = u.receive(s, "IF-MES-07", body, account_id=MES, at=t + timedelta(seconds=20))
    assert not res.warnings, res.warnings


def peer_inspection(s, insp_no: str, at: str) -> None:
    """MES가 보낸 검사 한 건(견본 `fixture/mes_outbox.json`)을 이 파일이 지은 본문 없이 그대로 받는다(검사 일시 + 20초)."""
    row = next(r for r in peer.rows("IF-MES-07") if r["payload"].get("insp_no") == insp_no)
    res = u.receive(s, "IF-MES-07", row["payload"], account_id=MES, at=u.dt(at) + timedelta(seconds=20))
    assert not res.warnings, res.warnings


def ncr(s, seq: int, at: str, **kw) -> None:
    """IF-MES-07 부적합 `NCR-2026-0031`(결함을 만든 작업지시 0003). `kw`로 순번마다 달라지는 칸을 준다."""
    wo = _wo(s, "202611160003")
    body = {"ncr_no": "NCR-2026-0031", "seq_no": seq, "issue_date": "2026-12-11", "wo_no": wo.wo_no, "proc_cd": "P50",
            "found_insp_no": "QI-2026-00118", "target_desc": "원주 용접부 HPEV-CW-017",
            "content": "RT 결과 루트부 3시 방향 융합불량 6mm(QI-2026-00118 영상 017-1)", "defect_type_cd": "DT03", "disp_kind": "보수",
            "lot_no": None, "item_no": None, "qty": "1", "closed_date": None, "close_kind": None, **_scope(s, wo), **kw}
    with _route("IF-MES-07", "/erp/mes/ncrs"):
        res = u.receive(s, "IF-MES-07", body, account_id=MES, at=u.dt(at))
    assert not res.warnings, res.warnings


# ---------------------------------------------------------------- 생산입고

def prod_in(s, at: str, wo_no: str) -> None:
    """오세훈이 생산입고대기조회에서 그 작업지시의 실적을 골라 [생산입고입력] → 저장. 최종 공정 작업지시는 생산입고 누계가 지시수량을 채워야 완료된다(04 7.8절)."""
    day = at[:10]
    with u.as_user(s, PROD, at) as p:
        q = u.screen_query(s, p, "FrmWPDProdInWait", cond={"work_date_from": day, "work_date_to": day})
        rows = [r for r in q["sheets"]["list"]["rows"] if r["wo_no"] == wo_no]
        assert len(rows) == 1, [r["wo_no"] for r in q["sheets"]["list"]["rows"]]
        init = u._run(s, p, "FrmWPDProdInWait", lambda scr, ctx: scr.jump_to_prod_in(ctx, rows))["init"]
        head = {k: v for k, v in init["head"].items() if not k.endswith("_nm")}
        items = [{k: v for k, v in r.items() if not k.endswith("_nm")} for r in init["sheets"]["items"]]
        u.screen_save(s, p, "FrmWPDProdIn", head=head, sheets={"items": items})


# ---------------------------------------------------------------- 재작업지시

def rework(s, at: str) -> PdWorkorder:
    """오세훈이 부적합조회에서 `NCR-2026-0031`을 골라 [재작업지시] → 기본 공정에서 MES가 받은 한 줄(P50 WC150)만 남겨 생성."""
    n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-2026-0031")).one()
    with u.as_user(s, PROD, at) as p:
        init = u._run(s, p, "FrmWQCNcrList", lambda scr, ctx: scr.jump_to_rework(ctx, [{"ncr_seq": n.ncr_seq}]))
        head = init["init"]["head"]
        loaded = u.screen_action(s, p, "FrmWPDRework", "load_default", head=head, sheets={"steps": []})
        steps = [r for r in loaded["rows"]["steps"] if r["proc_seq"] == head["proc_seq"]]
        assert len(steps) == 1, [r["proc_seq"] for r in loaded["rows"]["steps"]]
        row = {k: steps[0][k] for k in ("step_no", "proc_seq", "wc_seq", "wo_qty")}
        row.update(_state="A", step_no=10, work_date="2026-12-21", remark=None)  # 순서 10: MES 시연 seed가 받은 재작업지시의 순서
        made = u.screen_action(s, p, "FrmWPDRework", "create", head=head, sheets={"steps": [row]})
    return _wo(s, made["result"]["wo_nos"][0])


def _prime_drafts(s, g, day: str) -> None:
    """그 날 이미 상신한 문서(작성 건 번호가 `EX{날짜}-NNNN`인 결재 연동 건)가 있으면 가짜 그룹웨어가 다음 번호를 내도록 채워 둔다
    (`pu_flow.DateFakeGw`는 자기가 받은 작성 건만 센다. 12월 12일에는 일반전표가 먼저 상신됐다)."""
    from ..modules.sy.models import SyApprLink

    for i, no in enumerate(sorted(x for x in s.scalars(select(SyApprLink.gw_draft_no)) if x and x.startswith(f"EX{day}-"))):
        g.drafts[("먼저 상신한 문서", no, i)] = {"draft_no": no, "expires_at": None}


# ---------------------------------------------------------------- 검사비 품의 (RT 재검사 용역)

def rt_appro(s) -> PuAppro:
    """2026-12-12 구매팀 이하늘: RT 재검사 용역 품의 6,000,000원(검사비) 입력 → 결재상신 → 협조·전결 → 확정."""
    from ..modules.pj.models import PjBudgetAcct
    from ..modules.da.models import DaUnit
    from .slip_flow import pjt_of, unit_of

    make_items(s, [("SV-NDT-RT-01", "RT 비파괴검사 용역(재검사)", "방사선투과검사 RT 재검사 용역", "부자재", "소모품", "EA", None, False, "구매")],
               who=BUYER, at="2026-12-12 16:00")
    it = u.item_by_no(s, "SV-NDT-RT-01")
    pjt, unit = pjt_of(s, P1), unit_of(s, f"{P1}-02")
    acct = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "검사비")).one().budget_acct_seq
    ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one().unit_seq
    emp = u.emp_by_no(s, BUYER)
    with u.as_user(s, BUYER, "2026-12-12 16:10") as p:
        head = {"biz_unit_seq": pjt.biz_unit_seq, "appro_date": "2026-12-12", "dept_seq": emp.dept_seq, "emp_seq": emp.emp_seq,
                "remark": "2호기 HPEV-CW-017 보수 뒤 RT 재검사(재검사 계획 12-25)"}
        row = {"_state": "A", "pjt_seq": pjt.pjt_seq, "unit_seq": unit.unit_seq, "wbs_key": u.wbs_key(P1, "4.5.3"), "item_seq": it.item_seq,
               "pu_unit": ea, "in_out_kind": code("5003", "내수", session=s), "cust_seq": u.cust_by(s, "C00004").cust_seq,
               "due_req_date": "2026-12-25", "appro_qty": 1, "cur_code": "KRW", "ex_rate": 1, "price": 6_000_000, "is_vat_incl": False,
               "vat_rate": 10, "budget_acct_seq": acct}
        res = u.screen_save(s, p, "FrmWPUPjtAppro", head=head, sheets={"items": [row]})
    a = s.get(PuAppro, res["key"]["appro_seq"])
    assert int(a.krw_amt_sum) == 6_000_000, a.krw_amt_sum
    with gw.date_gw() as g:
        _prime_drafts(s, g, "20261212")
        with u.as_user(s, BUYER, "2026-12-12 16:26:10") as p:
            with u.if_log_in_session():
                out = appr.submit(APPR_KIND, a.appro_seq, p, session=s)
        assert out["result"]["draft_no"] == "EX20261212-0002", out["result"]["draft_no"]
        gw.approve_flow(s, doc_kind=APPR_KIND, erp_doc_no=a.appro_no, rnd=1, doc_id="GW20261212-000002", drafter=BUYER, drafter_dept="D500",
                        doc_no="PPR-2026-0032", final=TEAM_LEAD, events=[
                            ("2026-12-12 16:34:30", "상신", None, None, None, None),
                            ("2026-12-12 17:05:00", "협조", PM, 1, "협조", "동의. 재검사 일정(12-25)에 맞춥니다."),
                            ("2026-12-12 17:42:00", "전결", TEAM_LEAD, 2, "결재", "전결합니다.")])
    s.expire_all()
    a = s.get(PuAppro, a.appro_seq)
    assert a.is_confirmed, "RT 재검사 품의가 확정되지 않았습니다"
    return a


# ---------------------------------------------------------------- 12월 출고

def outs_0114(s) -> PjMatOut:
    """12-14 10:30 2호기 후속 모듈용 튜브·용접봉 선출고(이하늘, 작업지시 없음). 잠정 직접재료비 31,000,000원의 대부분(머리말)."""
    o = matout(s, "2026-12-14 10:30", 2, "4.5.3", [
        (None, "RM-TB-213T22-3840", 1000, "HB2611-T22-0391"), (None, "RM-TB-210A1-3832", 1500, "HB2611-A1-0457"),
        (None, "CM-ER90SB3-24", 3, "HW-B3-2610-118"), (None, "CM-ER70S2-24", 25, "HW-70S2-2611-205")])
    assert o.out_no == "202612140001", o.out_no
    u.mark_outbox_sent(s, delay=timedelta(seconds=40), only=("IF-MES-09",))
    return o


def outs_0115(s) -> PjMatOut:
    """12-15 10:04 시나리오의 출고 `202612150003`: 2호기 용접봉 E7018 20 KG(작업지시 없음, Lot `HW-7018-2612-031`). MES가 10:05에 받는다."""
    u.set_next_no(s, "PJ_OUT", date(2026, 12, 15), 3)
    o = matout(s, "2026-12-15 10:04", 2, None, [(None, "CM-E7018-32", 20, "HW-7018-2612-031")])
    assert o.out_no == "202612150003", o.out_no
    u.mark_outbox_sent(s, delay=timedelta(seconds=40), only=("IF-MES-09",))
    # MES 자재 식별 확인(IF-MES-05 `material-ids`): 식별표 `MI202612150002`, 11:30 일치, 확인자 `160022`(MES가 보내는 값)
    tag_check(s, "202612150003", 1, "MI202612150002", "2026-12-15 11:30:00", "E7-12031", "CM-E7018-32", 20, "KG", "HW-7018-2612-031", emp_no="160022")
    return o


# ---------------------------------------------------------------- 권한

# ---------------------------------------------------------------- 밤 작업

def night(s, at: str, *tasks: str) -> None:
    for t in tasks:
        gw.run_job_here(s, t, at)
    u.mark_outbox_sent(s, delay=timedelta(seconds=8))


# ---------------------------------------------------------------- 한 줄거리

def run(s) -> None:
    proc = {w.wo_no: (s.get(PdProc, w.proc_seq).proc_cd, s.get(PdWorkcenter, w.wc_seq).wc_cd) for w in s.scalars(select(PdWorkorder))}
    steps: list[tuple[datetime, int, object]] = []  # (시각, 같은 시각 안의 순서, 처리)

    def add(at: str | datetime, fn) -> None:
        steps.append((u.dt(at) if isinstance(at, str) else at, len(steps), fn))

    for r in results():
        def do(r=r):
            wo = _wo(s, r.wo_no)
            send(s, r, wo, *proc[r.wo_no])
            # 작업지시 완료 통지(IF-MES-02)는 MES가 받은 시각(0003 17:22)에 맞춘다. 0002는 생산입고 때 완료된다(아래)
            lag = {"202611160003": timedelta(minutes=2)}.get(r.wo_no, timedelta(seconds=40))
            u.mark_outbox_sent(s, delay=lag, only=("IF-MES-02",))
            u.mark_outbox_sent(s, delay=timedelta(seconds=30))
        add(r.end + timedelta(seconds=20), do)

    # 위 표에 없는 MES의 12월 실적은 견본 본문 그대로 받는다(실제 연동처럼 MES가 보낸 시각 + 20초). 지금은 D(12-18) 아침 RT 판독 장면의
    # 촬영 실적 `WR202612180001`(증발기 0004 P70, 구태오 08:50~09:15, MES `qi/seed/s950_demo_rt_ai.py`) 한 건이다.
    mine = {r.result_no for r in results()}
    for row in peer.rows("IF-MES-03"):
        p = row["payload"]
        if str(p.get("work_date", "")).startswith("2026-12") and p["result_no"] not in mine:
            add(datetime.fromisoformat(row["created_at"][:19]) + timedelta(seconds=20),
                lambda row=row: (receive_result(s, row), u.mark_outbox_sent(s, delay=timedelta(seconds=30))))

    # 공정완료 직전 자주검사 종물(VT 육안, 박서준): 11-29 0001(QI-2026-01568), 12-16 0003(QI-2026-00131). 2호기 코일의 공정검사 최종판정에 필요하다(04 7.6절)
    add("2026-11-29 16:34", lambda: (inspection(s, "QI-2026-01568", "2026-11-29 16:34", "202611160001", "P50", "합격", "VT", None, inspector=P),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))
    add("2026-12-16 17:12", lambda: (inspection(s, "QI-2026-00131", "2026-12-16 17:12", "202611160003", "P50", "합격", "VT", None, inspector=P),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))
    add("2026-12-08 14:55", lambda: (inspection(s, "QI-2026-00087", "2026-12-08 14:55", "202611160002", "P70", "합격", "RT", "48/0/0"),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))
    # 같은 14:58 MES가 보낸 과열기 비파괴검사 묶음(RT·UT·MT·PT 합격, `QI-2026-00088`). 이 파일이 지어내지 않고 견본으로 받는다
    add("2026-12-08 14:58", lambda: (peer_inspection(s, "QI-2026-00088", "2026-12-08 14:58"),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))

    def do_prod_in():
        prod_in(s, "2026-12-08 15:11:40", "202611160002")
        assert code_of_status(s, "202611160002") == "완료"
        u.mark_outbox_sent(s, delay=timedelta(seconds=20), only=("IF-MES-02",))  # MES가 15:12에 받는다
        u.mark_outbox_sent(s, delay=timedelta(seconds=30))
    add("2026-12-08 15:11:40", do_prod_in)
    add("2026-12-08 23:10", lambda: night(s, "2026-12-08 23:10", "IF-PMS-08.QC.DAILY"))
    add("2026-12-11 11:05", lambda: (inspection(s, "QI-2026-00118", "2026-12-11 11:05", "202611160004", "P70", "불합격", "RT", "29/1/0"),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))
    add("2026-12-11 11:19", lambda: (ncr(s, 1, "2026-12-11 11:19:05", status="발행", disp_confirmed=0, repair_rev=None, defect_cause_cd=None),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))
    add("2026-12-11 23:10", lambda: night(s, "2026-12-11 23:10", "IF-PMS-08.QC.DAILY"))
    add("2026-12-12 14:08", lambda: (ncr(s, 2, "2026-12-12 14:08:05", status="처리중", disp_confirmed=1, repair_rev="R1", defect_cause_cd="DC01"),
                                     u.mark_outbox_sent(s, delay=timedelta(seconds=30))))

    def do_rework():
        w = rework(s, "2026-12-12 15:01:40")
        assert w.wo_no == "202612120001", w.wo_no
        u.mark_outbox_sent(s, delay=timedelta(seconds=20))
    add("2026-12-12 15:01:40", do_rework)
    add("2026-12-12 16:10", lambda: (rt_appro(s), u.mark_outbox_sent(s, delay=timedelta(seconds=57), only=("IF-GW-04",))))
    # 재검사 품의가 확정된 날 밤의 잠정 비용: PMS가 12-13 집계에서 검사비 예산 초과 경보를 낸다(PMS 06 4.7절)
    add("2026-12-12 23:30", lambda: night(s, "2026-12-12 23:30", "IF-PMS-07.DAILY"))
    add("2026-12-14 10:30", lambda: outs_0114(s))
    add("2026-12-15 10:04", lambda: outs_0115(s))
    add("2026-12-16 23:10", lambda: night(s, "2026-12-16 23:10", "IF-PMS-08.QC.DAILY"))
    add("2026-12-17 23:10", lambda: night(s, "2026-12-17 23:10", "IF-PMS-08.QC.DAILY", "IF-PMS-08.PROCURE"))
    add("2026-12-17 23:30", lambda: night(s, "2026-12-17 23:30", "IF-PMS-07.DAILY", "IF-PMS-10.DAILY"))

    for _at, _n, fn in sorted(steps, key=lambda x: (x[0], x[1])):
        fn()
    s.flush()


def code_of_status(s, wo_no: str) -> str:
    from plant_common.codes import code_name

    return code_name(_wo(s, wo_no).status, session=s)
