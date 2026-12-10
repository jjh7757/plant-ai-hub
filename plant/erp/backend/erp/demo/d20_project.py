"""시연 1-다. 프로젝트: P1 `HRS-260302-001`, P2 `BLR-260801-002`, 대시보드용 프로젝트 셋, 프로젝트 권한 (대조 문서 3.2절).

프로젝트는 모두 **프로젝트입력 화면(`FrmWPJProject`)의 저장·[호기생성]** 으로 만들고 **프로젝트확정처리(`FrmWPJProjectConfirm`)의 [일괄확정처리]** 로
확정한다(확정 → IF-PMS-02 송신 대기열). 직접 넣는 것은 인적자원(`pj_resource`)뿐이다: 인적자원등록(S07)은 2차 화면이라 처리가 없다
(프로젝트권한은 인적자원에 연결된 사원만 받을 수 있다).

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-03-02 08:50 | admin | 프로젝트 슈퍼 권한(구매·재무·시스템관리자) 등록, 확정권한(프로젝트) 배성훈 |
| 2026-03-02 09:10~09:50 | 김도윤 | P1 입력: 호기 4, 호기 계약금액 12억·12억·8억·8억(합 40억), 납품예정일 |
| 2026-03-02 10:00 | 배성훈 | P1 확정 → IF-PMS-02 |
| 2026-03-03 09:35 | 김도윤 | 정민아(PMO)에게 프로젝트권한 |
| 2026-03-16 09:00 | 김도윤 | 한지우·이하늘·오세훈·박서준·최유진·강태민·윤가람에게 프로젝트권한 |
| 2026-08-01 10:00 | 김도윤 | P2 입력(진행률 유형, 진행률계약금액 4,000,000,000). 2026-08-03 09:30 배성훈 확정 |
| 대시보드용 | 김도윤·배성훈 | 시작 전(2027-01-11 확정), 정상 진행(2026-10-01 확정), 종료(2025-06-02 확정, 2026-06-15 완료처리) |

프로젝트권한자(`pj_auth`)와 슈퍼 권한자는 파일 끝의 표(`PARTICIPANTS`·`SUPERS`)가 기준이다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..modules.hr.models import HrEmp
from ..modules.pj.models import (
    PjBillCond, PjContractItem, PjDelivItem, PjPosition, PjProject, PjResource, PjType, PjUnit,
)
from ..modules.sy.models import SyUser
from . import util as u

ORDER = 20

P1_NO, P1_NAME = "HRS-260302-001", "청솔복합 2단계 HRSG 제작"
P2_NO, P2_NAME = "BLR-260801-002", "발전용 보일러 1기 (진행률 매출 유형, 2차)"
HRSG = "HRSG 제작(납품기준)"
AUX = "보조기기 제작(진행률)"

# 호기별 (계약금액, 납품예정일): 대조 문서 3.2절
P1_UNITS = [(1_200_000_000, "2026-12-15"), (1_200_000_000, "2027-03-31"), (800_000_000, "2027-06-30"), (800_000_000, "2027-09-30")]

# 프로젝트권한(`pj_auth`)을 받는 사람: (사번, 포지션, 권한을 받은 일시). 김도윤(PM)·배성훈(책임자)은 확정 때 자동으로 받는다.
PARTICIPANTS = [
    ("080003", "PM", "2026-03-03 09:35"),       # 정민아: PMO(게이트·Catch-Up 승인)
    ("160021", "설계", "2026-03-16 09:00"),      # 한지우: 설계 STAGE
    ("200031", "구매", "2026-03-16 09:00"),      # 이하늘: 가공품 발주·납기 관리
    ("170031", "제작관리", "2026-03-16 09:00"),  # 오세훈: 생산의뢰·작업지시, 제작 STAGE
    ("190027", "제작관리", "2026-03-16 09:00"),  # 박서준: 2호기 고압 모듈 용접
    ("210044", "품질", "2026-03-16 09:00"),      # 최유진: RT, NCR 발행
    ("090014", "품질", "2026-03-16 09:00"),      # 강태민: 품질책임자, 데이터북
    ("130027", "품질", "2026-03-16 09:00"),      # 윤가람: 용접관리, 이음 일람표
]
# 프로젝트 슈퍼 권한(모든 프로젝트): 프로젝트와 무관하게 모든 프로젝트의 문서를 다루는 담당 (02 8.3절)
SUPERS = [
    ("100009", "구매팀장: 프로젝트 구매요청·발주·검수를 모든 프로젝트에서"),
    ("200031", "구매팀: 프로젝트 구매요청·발주(가공품 발주·납기 관리)"),
    ("090011", "재무팀장: 매출청구·입금·원가 결산(월 결산 마감 권한자)"),
    ("140019", "재무팀: 매출청구·입금·원가 결산(임수빈 부재 중 대결)"),
    ("220018", "재무팀: 회계전표·프로젝트 비용"),
    ("120015", "시스템관리자: 사용자·연동 관리, 프로젝트 문서 열람"),
]


# ---------------------------------------------------------------- 권한 준비

def _confirm_auth(s) -> None:
    """프로젝트 확정·확정취소 권한을 책임자 배성훈에게(02 8.2절: 확정권한등록에 등록된 사람만)."""
    with u.as_user(s, "admin", "2026-03-02 08:50") as p:
        target = code("1020", "프로젝트", session=s)
        user_seq = u.user_by_no(s, "070002").user_seq
        u.screen_save(s, p, "FrmWSYConfirmAuth", head={"confirm_target": target},
                      sheets={"usr": [{"_state": "A", "user_seq": user_seq, "can_confirm": True, "can_cancel": True}]})


def _super_auth(s) -> None:
    with u.as_user(s, "admin", "2026-03-02 08:55") as p:
        rows = [{"_state": "A", "emp_seq": u.emp_by_no(s, no).emp_seq, "note": note} for no, note in SUPERS]
        u.screen_save(s, p, "FrmWPJSuperAuth", sheets={"sheet1": rows})


# ---------------------------------------------------------------- 프로젝트 하나

def make_project(s, *, name: str, type_name: str, no: str | None, write_date: str, plan_from: str, plan_to: str,
                 contract_from: str, contract_to: str, units: list[tuple[int, str]], sec_grade: int, t0: str, confirm_at: str,
                 who: str = "150012", resp: str = "070002", resp_dept: str = "D310", cust: str = "C00001",
                 bills: list[tuple[str, str, int]] | None = None, confirmer: str = "070002") -> int:
    """프로젝트입력(저장 → 납품품목·계약단가 → [호기생성] → 호기별 금액·납품예정일) → 확정. `pjt_seq`를 돌려준다."""
    from datetime import timedelta

    t = u.dt(t0)
    total = sum(price for price, _ in units)
    with u.as_user(s, who, t) as p:
        bu = u.dept_by_cd(s, resp_dept).biz_unit_seq
        head = {"pjt_name": name, "pjt_no": no, "plan_from": plan_from, "plan_to": plan_to, "contract_from": contract_from,
                "contract_to": contract_to, "contract_date": contract_from,
                "type_seq": s.scalars(select(PjType.type_seq).where(PjType.type_name == type_name)).one(),
                "biz_unit_seq": bu, "cust_seq": u.cust_by(s, cust).cust_seq, "dom_exp_cd": code("1103", "국내", session=s),
                "resp_emp_seq": u.emp_by_no(s, resp).emp_seq, "resp_dept_seq": u.dept_by_cd(s, resp_dept).dept_seq,
                "pm_emp_seq": p.emp_seq, "curr_cd": "KRW", "exch_rate": "1", "write_date": write_date, "sec_grade": sec_grade,
                "data_origin": 1}
        key = u.screen_save(s, p, "FrmWPJProject", head=head)["key"]
    pjt_seq = key["pjt_seq"]

    def doc():
        return u.screen_query(s, p_of(), "FrmWPJProject", key={"pjt_seq": pjt_seq})

    def p_of():
        return u.principal_of(s, u.user_by_no(s, who))

    # 계약품목(프로젝트 품목 한 줄)에 총 금액, 납품품목 한 줄
    with u.as_user(s, who, t + timedelta(minutes=20)) as p:
        dc = doc()
        c0 = dict(dc["sheets"]["contract"]["rows"][0]) | {"_state": "U", "qty": "1", "price": str(total)}
        sheets = {"contract": [c0]}
        if type_name != AUX:  # 진행률 유형은 납품품목 탭을 쓰지 않는다
            sheets["deliv"] = [{"_state": "A", "deliv_plan_date": units[0][1], "item_seq": c0["item_seq"], "qty": "1",
                                "price": str(total)}]
        u.screen_save(s, p, "FrmWPJProject", head=dc["head"] | {"unit_count": len(units)}, sheets=sheets)
    # [호기생성]: 계약·납품 행이 호기 수만큼 나뉜다
    with u.as_user(s, who, t + timedelta(minutes=30)) as p:
        u.screen_action(s, p, "FrmWPJProject", "make_units", key={"pjt_seq": pjt_seq}, params={"unit_count": len(units)})
    # 호기별 계약금액·납품예정일(+ 계약기준이면 청구조건)
    with u.as_user(s, who, t + timedelta(minutes=40)) as p:
        dc = doc()
        order = {r["unit_seq"]: r["unit_order"] for r in dc["sheets"]["unit"]["rows"]}
        crows, drows, urows = [], [], []
        for r in dc["sheets"]["contract"]["rows"]:
            price, _ = units[order[r["unit_seq"]] - 1]
            crows.append(dict(r) | {"_state": "U", "qty": "1", "price": str(price)})
        for r in dc["sheets"]["deliv"]["rows"]:
            price, due = units[order[r["unit_seq"]] - 1]
            drows.append(dict(r) | {"_state": "U", "qty": "1", "price": str(price), "deliv_plan_date": due})
        for r in dc["sheets"]["unit"]["rows"]:
            urows.append(dict(r) | {"_state": "U", "deliv_plan_date": units[r["unit_order"] - 1][1]})
        sheets = {"contract": crows, "unit": urows}
        if drows:
            sheets["deliv"] = drows
        if bills:
            serl = crows[0]["serl"]
            sheets["bill"] = [{"_state": "A", "contract_serl": serl, "bill_kind_cd": code("7004", kind, session=s),
                               "bill_plan_date": day, "bill_rate": str(rate)} for kind, day, rate in bills]
        u.screen_save(s, p, "FrmWPJProject", head=dc["head"], sheets=sheets)
    # 확정: 확정권한자가 프로젝트확정처리에서
    with u.as_user(s, confirmer, confirm_at) as p:
        u.screen_action(s, p, "FrmWPJProjectConfirm", "confirm", rows=[{"pjt_seq": pjt_seq}])
    return pjt_seq


# ---------------------------------------------------------------- 인적자원·프로젝트권한

def _resource(s, emp_no: str, position: str) -> None:
    """인적자원(내부자원) 한 줄. 인적자원등록(S07)이 2차 화면이라 처리가 없어 직접 넣는다."""
    emp = u.emp_by_no(s, emp_no)
    if s.scalars(select(PjResource.res_seq).where(PjResource.emp_seq == emp.emp_seq)).first() is not None:
        return
    pos = s.scalars(select(PjPosition).where(PjPosition.position_name == position)).one()
    s.add(PjResource(is_internal=True, emp_seq=emp.emp_seq, res_name=emp.emp_name, res_kind_cd=code("7012", "내부자원", session=s),
                     position_seq=pos.position_seq, mgmt_dept_seq=emp.dept_seq, work_dept_seq=emp.work_dept_seq or emp.dept_seq))
    s.flush()


def _grant_participants(s, pjt_seq: int) -> None:
    by_time: dict[str, list[str]] = {}
    for no, pos, at in PARTICIPANTS:
        by_time.setdefault(at, []).append(no)
        with u.as_user(s, "150012", at):
            _resource(s, no, pos)
    for at, nos in by_time.items():
        with u.as_user(s, "150012", at) as p:
            rows = [{"_state": "A", "emp_seq": u.emp_by_no(s, no).emp_seq} for no in nos]
            u.screen_save(s, p, "FrmWPJAuth", head={"pjt_seq": pjt_seq}, sheets={"auth": rows})


# ---------------------------------------------------------------- 실행

def run(s) -> None:
    _confirm_auth(s)
    _super_auth(s)

    # P1: 호기 4, 호기별 계약금액·납품예정일. 대외비·자사
    p1 = make_project(s, name=P1_NAME, type_name=HRSG, no=None, write_date="2026-03-02", plan_from="2026-03-02",
                      plan_to="2027-09-30", contract_from="2026-03-02", contract_to="2027-12-31", units=P1_UNITS, sec_grade=3,
                      t0="2026-03-02 09:10", confirm_at="2026-03-02 10:00")
    assert s.get(PjProject, (p1, "00")).pjt_no == P1_NO
    _grant_participants(s, p1)

    # P2: 예산투입진행률 유형(진행률계약금액 4,000,000,000), 계약기준 청구조건 30·40·30
    make_project(s, name=P2_NAME, type_name=AUX, no=P2_NO, write_date="2026-08-01", plan_from="2026-08-01", plan_to="2027-07-31",
                 contract_from="2026-08-01", contract_to="2027-07-31", units=[(4_000_000_000, "2027-07-31")], sec_grade=2,
                 t0="2026-08-01 10:00", confirm_at="2026-08-03 09:30",
                 bills=[("계약금", "2026-08-10", 30), ("중도금", "2027-01-29", 40), ("잔금", "2027-07-31", 30)])

    # 대시보드용 프로젝트: 시작 전·정상 진행·종료
    make_project(s, name="서남복합 1단계 HRSG 제작", type_name=HRSG, no=None, write_date="2027-01-11", plan_from="2027-04-01",
                 plan_to="2028-03-31", contract_from="2027-01-11", contract_to="2028-06-30", units=[(900_000_000, "2027-12-31")],
                 sec_grade=2, t0="2027-01-11 09:10", confirm_at="2027-01-11 11:00")
    make_project(s, name="중부열병합 HRSG 보조기기 제작", type_name=HRSG, no=None, write_date="2026-10-01", plan_from="2026-10-01",
                 plan_to="2027-06-30", contract_from="2026-10-01", contract_to="2027-08-31", units=[(700_000_000, "2027-05-31")],
                 sec_grade=2, t0="2026-10-01 09:10", confirm_at="2026-10-01 11:00")
    done = make_project(s, name="남부발전 HRSG 성능개선 제작", type_name=HRSG, no=None, write_date="2025-06-02", plan_from="2025-06-02",
                        plan_to="2026-05-29", contract_from="2025-06-02", contract_to="2026-06-30",
                        units=[(500_000_000, "2026-05-15")], sec_grade=2, t0="2025-06-02 09:10", confirm_at="2025-06-02 11:00")
    # 종료: 완료처리는 PMS에 IF-PMS-03을 바로 보내고 응답을 기다린다 → 대기 건을 먼저 닫고 PMS가 응답하는 것처럼 둔다
    from .util import mark_outbox_sent

    mark_outbox_sent(s)
    with u.fake_peer(s, "PMS"):
        with u.as_user(s, "070002", "2026-06-15 14:00") as p:
            u.screen_action(s, p, "FrmWPJProjectDone", "done", rows=[{"pjt_seq": done}],
                            params={"done_date": "2026-06-15", "done_by": p.emp_seq, "done_note": "납품 완료로 종료", "force": True})
    _ = (HrEmp, SyUser, PjUnit, PjBillCond, PjContractItem, PjDelivItem)
