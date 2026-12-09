"""전표유형(3.5절)·자동전표계정설정(7.2절 표)·자동전표환경설정(5.14절) 기준 seed.

- 전표유형 20개. 2차 유형(10~20번째)은 원천 화면이 2차라 사용여부를 끈다. 원천 화면 `origin_program`은 05 안의 화면만
  채운다(02·03·04·06의 프로그램 ID는 그 모듈이 정하므로 그 모듈 seed가 뒤 ORDER 파일에서 채운다).
- 통제 체크 `계정금액 변경불가`·`회계일 변경불가`·`전표에서 변경불가`는 3.5절 표에 열이 없다. 분개방법으로 정했다. [자체]
  수기분개: 모두 끔 / 자동분개: 계정금액·회계일 변경불가 / 시스템분개: 거기에 전표에서 변경불가.
- 자동전표계정설정은 7.2절의 분개 표를 그대로 옮겼다. 차변 금액원천 합과 대변 금액원천 합이 같은 구조여야 한다(5.13절 규칙,
  `services.check_auto_slip_balance`가 검사하고 테스트가 모든 유형에 건다). 계정결정방식·집계단위 값은 `constants.py`.
- 자동전표환경설정: 회계단위마다 공통(전표유형 비움) 행을 넣는다. 비용계정 범위는 비용 계정 가운데 집합계정·매출원가·
  제품제조원가를 뺀 것, 부가세계정 범위는 부가세대급금·부가세예수금이다.
"""

from sqlalchemy import select

from plant_common.codes import code
from erp.modules.da.models import DaAccUnit

from ..models import AcAccount, AcAutoSlipAcct, AcAutoSlipCfg, AcSlipType

ORDER = 620

PROGRAM_SLIP = "FrmWACSlip"
PROGRAM_SERVICE = "FrmWSLServiceProc"

# (이름, 종류, 분개방법, 원천 화면ID, 자동승인, 결재연동, 전표에서 삭제불가, 결산전표, 시스템, 사용)
SLIP_TYPES = [
    ("일반전표", "일반관리", "수기분개", PROGRAM_SLIP, False, True, False, False, False, True),
    ("기초잔액", "결산관리", "수기분개", PROGRAM_SLIP, False, False, False, False, False, True),
    ("구매매입정산처리", "구매관리", "자동분개", None, True, False, False, False, True, True),
    ("세금계산서매출", "영업관리", "자동분개", None, True, False, True, False, True, True),
    ("입금", "영업관리", "자동분개", None, True, False, True, False, True, True),
    ("기타입출고전표_자재", "원가관리", "시스템분개", None, False, False, True, True, True, True),
    ("프로젝트재료비대체", "원가관리", "시스템분개", None, False, False, True, True, True, True),
    ("프로젝트원가전표", "원가관리", "시스템분개", None, False, False, True, True, True, True),
    ("프로젝트매출원가전표", "원가관리", "시스템분개", None, False, False, True, True, True, True),
    # ---- 2차
    ("프로젝트비용입력", "프로젝트관리", "자동분개", None, False, True, True, False, True, False),
    ("출고매출", "영업관리", "자동분개", None, True, False, True, False, True, False),
    ("세금계산서청구", "영업관리", "자동분개", None, True, False, True, False, True, False),
    ("진행률매출", "영업관리", "자동분개", None, True, False, True, False, True, False),
    ("외주정산처리", "구매관리", "자동분개", None, True, False, False, False, True, False),
    ("외주용역비전표처리", "구매관리", "자동분개", None, True, False, True, False, True, False),
    ("서비스매출", "영업관리", "자동분개", PROGRAM_SERVICE, True, False, True, False, False, False),
    ("재공대체전표", "원가관리", "시스템분개", None, False, False, True, True, True, False),
    ("제조원가재료비대체", "원가관리", "시스템분개", None, False, False, True, True, True, False),
    ("제조원가대체전표", "원가관리", "시스템분개", None, False, False, True, True, True, False),
    ("제품상품매출원가전표", "원가관리", "시스템분개", None, False, False, True, True, True, False),
]

# 행: (차대, 금액원천, 계정결정방식, 고정계정코드, cfg_kind, 적요형식, 거래처원천, 코스트센터원천, 원가항목원천, 증빙원천, 집계단위)
S_PUR = "{원천일} {거래처} 매입정산"
S_SALE = "{원천일} {거래처} {프로젝트번호}"
S_COST = "{원천일} {프로젝트번호} {호기}"
AUTO_ROWS: dict[str, list[tuple]] = {
    "구매매입정산처리": [
        ("D", "SUPPLY", "ITEMASSET", None, "inv_acc", S_PUR, "ORIGIN", "NONE", "NONE", "NONE", "ROW"),
        ("D", "VAT", "FIXED", "13500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "ORIGIN", "CASE"),
        ("C", "TOTAL", "CONFIG", None, "PAY_ACCT", S_PUR, "ORIGIN", "NONE", "NONE", "ORIGIN", "CUST"),
    ],
    "세금계산서매출": [
        ("D", "TOTAL", "CONFIG", None, "RECV_ACCT", S_SALE, "ORIGIN", "NONE", "PROJECT", "ORIGIN", "CASE"),
        ("C", "SUPPLY", "ITEMASSET", None, "sales_acc", S_SALE, "ORIGIN", "NONE", "UNIT", "ORIGIN", "ROW"),
        ("C", "VAT", "FIXED", "25500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "ORIGIN", "CASE"),
    ],
    "입금": [
        ("D", "RECEIPT", "RECVKIND", None, None, "{원천일} {거래처} 입금", "ORIGIN", "NONE", "NONE", "NONE", "CASE"),
        ("C", "RECEIPT", "CONFIG", None, "RECV_ACCT", "{원천일} {거래처} 입금", "ORIGIN", "NONE", "PROJECT", "NONE", "ROW"),
    ],
    "기타입출고전표_자재": [
        ("D", "COST", "COSTITEM", None, None, "{원천일} {입출고구분}", "NONE", "USEDEPT", "PROJECT", "NONE", "ROW"),
        ("C", "COST", "ITEMASSET", None, "inv_acc", "{원천일} {입출고구분}", "NONE", "NONE", "NONE", "NONE", "ROW"),
    ],
    "프로젝트재료비대체": [
        ("D", "COST", "ITEMASSET", None, "material_acc", S_COST, "NONE", "PJTCC", "UNIT", "NONE", "ROW"),
        ("C", "COST", "ITEMASSET", None, "inv_acc", S_COST, "NONE", "NONE", "NONE", "NONE", "ROW"),
    ],
    "프로젝트원가전표": [
        ("D", "COST", "FIXED", "16900", None, S_COST, "NONE", "PJTCC", "PROJECT", "NONE", "CASE"),
        ("C", "COST", "COSTITEM", None, None, S_COST, "NONE", "PJTCC", "PROJECT", "NONE", "ROW"),
    ],
    "프로젝트매출원가전표": [
        ("D", "COST", "FIXED", "45500", None, S_COST, "NONE", "PJTCC", "UNIT", "NONE", "ROW"),
        ("C", "COST", "FIXED", "16900", None, S_COST, "NONE", "PJTCC", "UNIT", "NONE", "ROW"),
    ],
    "프로젝트비용입력": [
        ("D", "SUPPLY", "COSTITEM", None, None, "{원천일} {비용항목} {프로젝트번호}", "NONE", "PJTCC", "UNIT", "ORIGIN", "ROW"),
        ("D", "VAT", "FIXED", "13500", None, "{원천일} 부가세", "NONE", "NONE", "NONE", "ORIGIN", "CASE"),
        ("C", "TOTAL", "CONFIG", None, "DEFAULT_COUNTER", "{원천일} {비용항목} {프로젝트번호}", "NONE", "NONE", "NONE", "ORIGIN", "CASE"),
    ],
    "출고매출": [
        ("D", "SUPPLY", "CONFIG", None, "ADVANCE_ACCT", S_SALE, "ORIGIN", "NONE", "UNIT", "NONE", "ROW"),
        ("C", "SUPPLY", "ITEMASSET", None, "sales_acc", S_SALE, "ORIGIN", "NONE", "UNIT", "NONE", "ROW"),
    ],
    "세금계산서청구": [
        ("D", "TOTAL", "CONFIG", None, "RECV_ACCT", S_SALE, "ORIGIN", "NONE", "PROJECT", "ORIGIN", "CASE"),
        ("C", "SUPPLY", "CONFIG", None, "ADVANCE_ACCT", S_SALE, "ORIGIN", "NONE", "PROJECT", "ORIGIN", "CASE"),  # 진행률이면 PROG_RECV_ACCT(`settle_kind`)
        ("C", "VAT", "FIXED", "25500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "ORIGIN", "CASE"),
    ],
    "진행률매출": [
        ("D", "SUPPLY", "CONFIG", None, "PROG_RECV_ACCT", S_SALE, "ORIGIN", "NONE", "PROJECT", "NONE", "ROW"),
        ("C", "SUPPLY", "ITEMASSET", None, "sales_acc", S_SALE, "ORIGIN", "NONE", "PROJECT", "NONE", "ROW"),
    ],
    "외주정산처리": [
        ("D", "SUPPLY", "COSTITEM", None, None, "{원천일} {거래처} {프로젝트번호}", "ORIGIN", "ORIGIN", "UNIT", "ORIGIN", "ROW"),
        ("D", "VAT", "FIXED", "13500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "ORIGIN", "CASE"),
        ("C", "TOTAL", "CONFIG", None, "PAY_ACCT", "{원천일} {거래처} {프로젝트번호}", "ORIGIN", "NONE", "NONE", "ORIGIN", "CUST"),
    ],
    "외주용역비전표처리": [
        ("D", "SUPPLY", "FIXED", "53400", None, "{원천일} {거래처} {프로젝트번호}", "ORIGIN", "PJTCC", "UNIT", "ORIGIN", "ROW"),
        ("D", "VAT", "FIXED", "13500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "ORIGIN", "CASE"),
        ("C", "TOTAL", "CONFIG", None, "PAY_ACCT", "{원천일} {거래처} {프로젝트번호}", "ORIGIN", "NONE", "NONE", "ORIGIN", "CUST"),
    ],
    "서비스매출": [
        ("D", "TOTAL", "CONFIG", None, "RECV_ACCT", "{원천일} {거래처} A/S {프로젝트번호}", "ORIGIN", "NONE", "PROJECT", "NONE", "CASE"),
        ("C", "SUPPLY", "FIXED", "40400", None, "{원천일} {거래처} A/S {프로젝트번호}", "ORIGIN", "NONE", "PROJECT", "NONE", "ROW"),
        ("C", "VAT", "FIXED", "25500", None, "{원천일} {거래처} 부가세", "ORIGIN", "NONE", "NONE", "NONE", "CASE"),
    ],
    "재공대체전표": [
        ("D", "COST", "COSTITEM", None, None, S_COST, "NONE", "NONE", "PROJECT", "NONE", "ROW"),  # 대체계정(기본 잡손실)은 06이 행에 준다
        ("C", "COST", "FIXED", "16900", None, S_COST, "NONE", "NONE", "PROJECT", "NONE", "ROW"),
    ],
    "제조원가재료비대체": [
        ("D", "COST", "ITEMASSET", None, "material_acc", "{원천일} 재료비 대체", "NONE", "NONE", "NONE", "NONE", "ROW"),
        ("C", "COST", "ITEMASSET", None, "inv_acc", "{원천일} 재료비 대체", "NONE", "NONE", "NONE", "NONE", "ROW"),
    ],
    "제조원가대체전표": [
        ("D", "COST", "FIXED", "16900", None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "CASE"),
        ("C", "COST", "COSTITEM", None, None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "ROW"),
        ("D", "COST", "FIXED", "59400", None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "CASE"),
        ("C", "COST", "FIXED", "16900", None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "CASE"),
        ("D", "COST", "FIXED", "15000", None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "CASE"),
        ("C", "COST", "FIXED", "59400", None, "{원천일} 제조원가 대체", "NONE", "NONE", "NONE", "NONE", "CASE"),
    ],
    "제품상품매출원가전표": [
        ("D", "COST", "FIXED", "45500", None, "{원천일} 매출원가", "NONE", "NONE", "NONE", "NONE", "ROW"),
        ("C", "COST", "FIXED", "15000", None, "{원천일} 매출원가", "NONE", "NONE", "NONE", "NONE", "ROW"),
    ],
}

NOT_EXPENSE_RANGE = {"45500", "59100", "59200", "59300", "59400"}
EXPENSE_RANGE_EXTRA = {"93000"}


def run(s):
    types = {}
    for name, kind, method, program, auto, appr, no_del, close, system, use in SLIP_TYPES:
        auto_slip = method != "수기분개"
        t = AcSlipType(slip_type_name=name, type_kind=code("3002", kind, session=s), journal_method=code("3003", method, session=s),
                       origin_program=program, ctl_no_amt_change=auto_slip, ctl_no_date_change=auto_slip,
                       auto_approve=auto, ctl_no_edit=method == "시스템분개", ctl_no_delete=no_del, need_appr=appr,
                       is_close_slip=close, is_system=system, use_yn=use)
        s.add(t)
        s.flush()
        types[name] = t
    accts = {a.acct_code: a for a in s.scalars(select(AcAccount))}
    for name, rows in AUTO_ROWS.items():
        for serl, (dc, amt, rule, fixed, cfg, fmt, cust, cc, item, evid, grp) in enumerate(rows, start=1):
            s.add(AcAutoSlipAcct(slip_type_seq=types[name].slip_type_seq, serl=serl, dr_cr=dc, amt_source=amt, acct_rule=rule,
                                 acct_seq=accts[fixed].acct_seq if fixed else None, cfg_kind=cfg, summary_fmt=fmt,
                                 cust_source=cust, cc_source=cc, cost_item_source=item, evidence_source=evid, group_rule=grp))
    s.flush()

    expense = [a for a in accts.values() if code("3009", "비용", session=s) == a.acct_class and a.is_postable
               and a.acct_code not in NOT_EXPENSE_RANGE]
    expense.sort(key=lambda a: a.acct_code)
    for unit in s.scalars(select(DaAccUnit).order_by(DaAccUnit.acc_unit_seq)):
        def cfg(kind, acct_cd=None, value=None, remark=None):
            s.add(AcAutoSlipCfg(acc_unit_seq=unit.acc_unit_seq, slip_type_seq=None, cfg_kind=kind,
                                acct_seq=accts[acct_cd].acct_seq if acct_cd else None, cfg_value=value, remark=remark))

        for a in expense:
            cfg("EXP_ACCT_RANGE", a.acct_code)
        for c in ("13500", "25500"):
            cfg("VAT_ACCT_RANGE", c)
        cfg("VAT_RATE", value="10", remark="부가세율(%)")
        cfg("DEFAULT_COUNTER", "10100", remark="기본 상대계정 1순위")
        cfg("DEFAULT_COUNTER", "25300", remark="기본 상대계정 2순위")
        cfg("RECV_ACCT", "10800")
        cfg("PAY_ACCT", "25100")
        cfg("ADVANCE_ACCT", "25900")
        cfg("PROG_RECV_ACCT", "12000")
        cfg("SLIP_NO_GEN", value="예")
    s.flush()
