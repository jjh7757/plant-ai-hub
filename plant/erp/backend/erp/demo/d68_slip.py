"""시연 2-다. 일반전표와 결재 문서 C (시나리오 5절 2026-12-15·12-17, 05 설계서 5.15절·7.4절, 대조 문서 3.9절).

일반전표(`FrmWACSlip`)는 결재연동 유형이라 [결재상신]으로 결재가 끝나야 승인된다(05 5.15절 ④, `ac/seed/s645_ac_slip_appr.py`).

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-12-04 ~ 12-13 | 황지민·조현우 | 12월의 일반전표 6건(복리후생비·급여·잡손실). 임수빈 결재로 승인 |
| 2026-12-15 14:12 | 황지민(재무팀 `D120`) | 일반전표 `20261215-0012`: 차변 (제)소모품비 4,200,000 + 부가세대급금 420,000 / 대변 미지급금 4,620,000, 거래처 한빛상사 |
| 2026-12-17 14:12:28 | 황지민 | [결재상신] → IF-GW-02 → 작성 건 `EX20261217-0001` |
| 2026-12-17 14:20 | 그룹웨어 | 상신 통지(IF-GW-03, 결재 문서 ID `GW20261217-000003`). 그 뒤 통지 없음 = 시연 기준일에 결재대기(결재자 임수빈 부재, 대결자 조현우) |

2026-12-15 전표 번호 0012 앞의 11건 가운데 실제 전표는 앞의 날들에 만든 6건뿐이고, 15일 안의 앞 번호는 채번을 맞춰 비웠다
(`set_next_no`로 다음 번호를 12로. 번호를 전표에 직접 쓰지 않았다). [결재상신]이 입력 이틀 뒤(목 12-17)인 것은 그룹웨어의 영업일 이야기
(준비일 D 금 12-18에 결재대기 1영업일이라 리마인더 전) 때문이다(대조 문서 2절). 이 전표들은 프로젝트·원가항목이 없어 2026-12 잠정 원가에 닿지 않는다
((제)소모품비는 코스트센터 재무팀으로 잡혔고 ERP 전표는 미승인이다. 06 7.9절의 잠정 원가는 승인된 프로젝트 직접 전표만 센다).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from ..modules.ac.models import AcAccount, AcSlip, AcSlipType
from ..modules.co.models import CoCostCenter
from ..modules.da.models import DaAccUnit, DaSlipUnit
from ..modules.sy import appr
from . import pu_flow as gw
from . import util as u

ORDER = 68

DRAFT, APPROVER = "220018", "090011"  # 황지민, 임수빈
C_DOC_ID, C_SLIP_NO = "GW20261217-000003", "20261215-0012"

# 12월의 일반전표 6건: (회계일, 입력 시각, 기표자, 차변 행, 대변 행, 결재 상신 시각)
# 행: (계정코드, 금액, 적요, 거래처 코드|None, 귀속 부서 코드|None)
EARLIER = [
    ("2026-12-04", "2026-12-04 10:12", "220018", [("81100", 330_000, "신년 시무식 다과", None, "D110")], [("10100", 330_000, "현금 지급", None, None)]),
    ("2026-12-06", "2026-12-06 15:40", "140019", [("81100", 1_150_000, "직원 건강검진 대행비", None, "D110")], [("25300", 1_150_000, "건강검진 대행비 미지급", "C00008", None)]),
    ("2026-12-08", "2026-12-08 11:05", "220018", [("93000", 85_000, "분실 비품 정산", None, None)], [("10100", 85_000, "현금 지급", None, None)]),
    ("2026-12-11", "2026-12-11 09:48", "140019", [("81100", 2_480_000, "사내 동호회 지원금", None, "D110")], [("10300", 2_480_000, "보통예금 이체", None, None)]),
    ("2026-12-12", "2026-12-12 16:20", "220018", [("80100", 12_400_000, "연말정산 추가 지급분", None, "D110")], [("10300", 12_400_000, "보통예금 이체", None, None)]),
    ("2026-12-13", "2026-12-13 13:30", "140019", [("81100", 640_000, "간식 구입", None, "D110")], [("25300", 640_000, "간식 대금 미지급", "C00008", None)]),
]


def _ids(s) -> dict:
    unit = s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one()
    su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == unit.acc_unit_seq)).one()
    st = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == "일반전표")).one()
    return {"unit": unit.acc_unit_seq, "su": su.slip_unit_seq, "type": st.slip_type_seq}


def _acct(s, cd: str) -> AcAccount:
    return s.scalars(select(AcAccount).where(AcAccount.acct_code == cd)).one()


def _cc(s, dept_cd: str) -> int:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == dept_cd)).one().cc_seq


def _row(s, serl: int, dr: bool, spec: tuple) -> dict:
    cd, amt, summary, cust, dept = spec
    a = _acct(s, cd)
    row = {"_state": "A", "serl": serl, "acct_seq": a.acct_seq, "dr_amt": amt if dr else 0, "cr_amt": 0 if dr else amt, "summary": summary}
    if cust:
        row["cust_seq"] = u.cust_by(s, cust).cust_seq
    if dept:
        row["cc_seq"] = _cc(s, dept)
    return row


def enter_slip(s, who: str, at: str, acct_date: str, debits: list, credits: list, ids: dict) -> AcSlip:
    """전표입력 저장. 기표부서·기표자는 저장한 사람이다."""
    rows = [_row(s, n, True, d) for n, d in enumerate(debits, start=1)]
    rows += [_row(s, len(debits) + n, False, c) for n, c in enumerate(credits, start=1)]
    with u.as_user(s, who, at) as p:
        head = {"acc_unit_seq": ids["unit"], "slip_unit_seq": ids["su"], "slip_type_seq": ids["type"], "acct_date": acct_date,
                "dept_seq": p.dept_seq, "emp_seq": p.emp_seq}
        r = u.screen_save(s, p, "FrmWACSlip", head=head, sheets={"rows": rows})
    return s.get(AcSlip, r["key"]["slip_seq"])


def run(s) -> None:
    ids = _ids(s)
    with gw.date_gw():
        # 12월의 일반전표 6건: 입력 → [결재상신] → 임수빈 결재 → 완료(전표 승인)
        for n, (acct_date, at, who, debits, credits) in enumerate(EARLIER, start=1):
            slip = enter_slip(s, who, at, acct_date, debits, credits, ids)
            submit_at = u.dt(at) + timedelta(minutes=3)
            with u.as_user(s, who, submit_at) as p:
                with u.if_log_in_session():
                    appr.submit("Slip", slip.slip_seq, p, session=s)
            day = acct_date.replace("-", "")
            approve_day = (submit_at + timedelta(days=1)).strftime("%Y-%m-%d")
            gw.approve_flow(
                s, doc_kind="Slip", erp_doc_no=slip.slip_no, rnd=1, doc_id=f"GW{day}-000001", drafter=who, drafter_dept="D120",
                doc_no=f"SLP-2026-{434 + n:04d}", final=APPROVER,
                events=[((submit_at + timedelta(minutes=8)).strftime("%Y-%m-%d %H:%M:%S"), "상신", None, None, None, None),
                        (f"{approve_day} 09:40:10", "승인", APPROVER, 1, "결재", "해당 기안을 승인합니다.")])
            s.expire_all()
            slip = s.get(AcSlip, slip.slip_seq)
            assert slip.is_approved, f"{slip.slip_no} 전표가 승인되지 않았습니다"

        # 문서 C: 전표는 2026-12-15 입력, [결재상신]은 12-17. 앞 번호 11건 = 위 6건 + 채번 맞춤
        u.set_next_no(s, "AC_SLIP", date(2026, 12, 15), 12, c=ids["unit"], d=ids["su"])
        slip = enter_slip(
            s, DRAFT, "2026-12-15 14:09", "2026-12-15",
            [("53000", 4_200_000, "사무용품", "C00008", "D120"), ("13500", 420_000, "부가세", "C00008", None)],
            [("25300", 4_620_000, "사무용품 대금", "C00008", None)], ids)
        assert slip.slip_no == C_SLIP_NO, slip.slip_no
        with u.as_user(s, DRAFT, "2026-12-17 14:12:28") as p:
            with u.if_log_in_session():
                out = appr.submit("Slip", slip.slip_seq, p, session=s)
        assert out["result"]["draft_no"] == "EX20261217-0001", out
        gw.receive_gw(s, gw.gw_event(s, doc_id=C_DOC_ID, doc_kind="Slip", erp_doc_no=slip.slip_no, rnd=1, serl=1, kind="상신",
                                     at="2026-12-17 14:20:08", who=DRAFT, drafter_emp_no=DRAFT, draft_dept_cd="D120"))
    s.expire_all()
    slip = s.get(AcSlip, slip.slip_seq)
    assert not slip.is_approved and slip.dr_total == 4_620_000 and slip.cr_total == 4_620_000
