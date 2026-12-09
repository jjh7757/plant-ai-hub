"""계정과목·관리항목·증빙 속성 seed (ERP 05 3.1~3.3절)와 품목자산분류의 처리계정 채우기.

- 계정과목: 3.1절 표 전부. 코드·이름·대분류·잔액방향·비용구분·원가관리계정유형은 표 그대로다.
  표가 정하지 않은 칸은 규칙에서 정했다. [자체]
  · 비용구분이 있는 계정은 코스트센터필수(5.8절 규칙 ②). 집합계정(59100~59300)은 기표가능을 끈다(7.1절 "기표가능").
  · 거래처필수: 외상매출금·미수금·외상매입금·미지급금·선수금.
  · 관리항목: 3.2절 표의 "붙는 계정(예)"에 따른다. 필수 여부는 모두 끈다(거래처는 고정 열과 `need_cust`가 맡는다).
- 증빙 속성: 3.3절 표. 기본부가세계정은 과세 증빙만 부가세대급금.
- 입금구분(3005)·세금계산서종류(3006)의 추가 열 값. 받을어음은 3.1절 표에 계정이 없어(2차) 비워 둔다.
- 품목자산분류(01 3.4절 seed)의 처리계정(`da_item_asset`의 재고자산·매출·매출원가·재료비 계정). 01의 `s200_item_base.py`가
  "05 seed가 채운다"고 비워 둔 칸이다. 어느 계정을 어느 분류에 매다는지는 설계서가 정하지 않아 정했다. [자체]
"""

from sqlalchemy import select

from plant_common.codes import code
from erp.modules.da.models import DaItemAsset
from erp.modules.sy.models import SyMinorCode

from ..models import AcAccount, AcEvidence, AcMgmtItem, AcMgmtItemValue

ORDER = 610

# (코드, 이름, 대분류, 잔액방향, 비용구분, 원가관리계정유형)
ACCOUNTS = [
    ("10100", "현금", "자산", "D", None, None),
    ("10300", "보통예금", "자산", "D", None, None),
    ("10800", "외상매출금", "자산", "D", None, None),
    ("12000", "미수금", "자산", "D", None, None),
    ("13500", "부가세대급금", "자산", "D", None, None),
    ("14600", "상품", "자산", "D", None, None),
    ("15300", "원재료", "자산", "D", None, None),
    ("16200", "부재료", "자산", "D", None, None),
    ("16900", "재공품", "자산", "D", None, None),
    ("15000", "제품", "자산", "D", None, None),
    ("25100", "외상매입금", "부채", "C", None, None),
    ("25300", "미지급금", "부채", "C", None, None),
    ("25500", "부가세예수금", "부채", "C", None, None),
    ("25900", "선수금", "부채", "C", None, None),
    ("26200", "미지급비용", "부채", "C", None, None),
    ("40100", "제품매출", "수익", "C", None, "매출액"),
    ("40400", "용역매출", "수익", "C", None, "매출액"),
    ("45500", "제품매출원가", "비용", "D", None, None),
    ("50100", "원재료비", "비용", "D", "제조", "재료비"),
    ("50200", "부재료비", "비용", "D", "제조", "재료비"),
    ("50300", "(제)급여", "비용", "D", "제조", "노무비"),
    ("50400", "(제)상여금", "비용", "D", "제조", "노무비"),
    ("50450", "(제)잡급", "비용", "D", "제조", "노무비"),
    ("50500", "(제)퇴직급여", "비용", "D", "제조", "노무비"),
    ("51100", "(제)복리후생비", "비용", "D", "제조", "경비"),
    ("51200", "(제)여비교통비", "비용", "D", "제조", "경비"),
    ("51600", "(제)전력비", "비용", "D", "제조", "경비"),
    ("51800", "(제)감가상각비", "비용", "D", "제조", "경비"),
    ("52400", "(제)운반비", "비용", "D", "제조", "경비"),
    ("52500", "(제)지급수수료", "비용", "D", "제조", "경비"),
    ("53000", "(제)소모품비", "비용", "D", "제조", "경비"),
    ("53300", "(제)외주가공비", "비용", "D", "제조", "경비"),
    ("53400", "(제)외주용역비", "비용", "D", "제조", "경비"),
    ("59100", "재료비집합계정", "비용", "C", "제조", None),
    ("59200", "노무비집합계정", "비용", "C", "제조", None),
    ("59300", "경비집합계정", "비용", "C", "제조", None),
    ("59400", "제품제조원가", "비용", "D", "제조", None),
    ("80100", "(판)급여", "비용", "D", "판관", "판매관리비"),
    ("81100", "(판)복리후생비", "비용", "D", "판관", "판매관리비"),
    ("82300", "(판)하자보수비", "비용", "D", "판관", "판매관리비"),
    ("93000", "잡손실", "비용", "D", None, None),
]
NO_POST = {"59100", "59200", "59300"}  # 집합계정: 결산전표 유형만 쓴다
NEED_CUST = {"10800", "12000", "25100", "25300", "25900"}

# 관리항목 (이름, 값원천)
MGMT_ITEMS = [("거래처", "CUST"), ("금융기관지점", "BANKBR"), ("계좌번호", "BANKACCT"), ("복리후생비세목", "DIRECT"),
              ("여비교통비세목", "DIRECT"), ("세금계산서번호", "TEXT"), ("만기일", "DATE")]
MGMT_VALUES = {"복리후생비세목": [("WELF01", "간식대"), ("WELF02", "경조사비")],
               "여비교통비세목": [("TRIP01", "국내출장"), ("TRIP02", "해외출장")]}
# 계정코드 → 관리항목 1~4 (3.2절 표)
ACCOUNT_MGMT = {
    "10300": ["금융기관지점", "계좌번호"],
    "10800": ["거래처", "세금계산서번호"], "12000": ["거래처"], "25100": ["거래처"], "25300": ["거래처"], "25900": ["거래처"],
    "25500": ["세금계산서번호"],
    "51100": ["복리후생비세목"], "81100": ["복리후생비세목"], "51200": ["여비교통비세목"],
}

# 증빙 (이름, 부가세구분, 전자여부, 기본부가세계정, 기본 증빙으로 쓰는 세금계산서종류)
EVIDENCES = [
    ("전자세금계산서(일반과세)", "과세", True, "13500", "세금계산서(일반)"),
    ("전자세금계산서(영세율)", "영세", True, None, "세금계산서(영세)"),
    ("전자계산서(면세)", "면세", True, None, "계산서(면세)"),
    ("신용카드", "과세", False, "13500", None),
    ("현금영수증", "과세", False, "13500", None),
    ("영수증(불공제)", "불공제", False, None, "영수증"),
    ("증빙없음", "없음", False, None, None),
]

# 입금구분 → 계정코드 (3005의 추가 열 `계정과목`은 계정 seq를 담는다)
RECEIPT_ACCOUNTS = {"보통예금": "10300", "현금": "10100"}

# 품목자산분류 → (재고자산, 매출, 매출원가, 재료비) 계정코드
ASSET_ACCOUNTS = {
    "제품": ("15000", "40100", "45500", None),
    "반제품": ("16900", None, None, None),
    "상품": ("14600", "40100", "45500", None),
    "원자재": ("15300", None, None, "50100"),
    "부자재": ("16200", None, None, "50200"),
    "저장품": ("16200", None, None, "50200"),
    "재공품": ("16900", None, None, None),
    "프로젝트제품": ("16900", "40100", "45500", None),
}


def run(s):
    items = {}
    for name, src in MGMT_ITEMS:
        it = AcMgmtItem(mgmt_name=name, value_source=src, use_yn=True)
        s.add(it)
        s.flush()
        items[name] = it
    for name, vals in MGMT_VALUES.items():
        for i, (cd, vname) in enumerate(vals, start=1):
            s.add(AcMgmtItemValue(mgmt_item_seq=items[name].mgmt_item_seq, value_seq=i, value_code=cd, value_name=vname,
                                  use_yn=True, sort_no=i))
    accts = {}
    for i, (cd, name, cls, side, ctype, ckind) in enumerate(ACCOUNTS, start=1):
        a = AcAccount(acct_code=cd, acct_name=name, acct_class=code("3009", cls, session=s), bal_side=side,
                      cost_type=code("3001", ctype, session=s) if ctype else None,
                      cost_acct_kind=code("3010", ckind, session=s) if ckind else None,
                      is_postable=cd not in NO_POST, need_cust=cd in NEED_CUST, need_cc=ctype is not None,
                      need_evidence=False, use_yn=True, sort_no=i)
        for n, mname in enumerate(ACCOUNT_MGMT.get(cd, []), start=1):
            setattr(a, f"mgmt{n}_seq", items[mname].mgmt_item_seq)
            setattr(a, f"mgmt{n}_req", False)
        s.add(a)
        accts[cd] = a
    s.flush()

    for name, vat, electronic, vat_acct, bill in EVIDENCES:
        s.add(AcEvidence(evidence_cd=code("3007", name, session=s), vat_kind=code("3011", vat, session=s),
                         is_electronic=electronic, vat_acct_seq=accts[vat_acct].acct_seq if vat_acct else None,
                         default_for_bill_kind=code("3006", bill, session=s) if bill else None))
    # 3005·3006 추가 열 값
    for name, acct_cd in RECEIPT_ACCOUNTS.items():
        s.get(SyMinorCode, code("3005", name, session=s)).attr1 = str(accts[acct_cd].acct_seq)
    for _, _, _, _, bill in EVIDENCES:
        if bill:
            ev = next(e for e in EVIDENCES if e[4] == bill)
            s.get(SyMinorCode, code("3006", bill, session=s)).attr1 = code("3007", ev[0], session=s)

    for asset_name, (inv, sales, cogs, mat) in ASSET_ACCOUNTS.items():
        asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == asset_name)).first()
        if asset is None:
            raise RuntimeError(f"05 seed: 품목자산분류 '{asset_name}'이 없습니다. 01의 기준정보 seed(da/seed/s200_item_base.py)가 먼저 돌아야 합니다.")
        pick = lambda c: accts[c].acct_seq if c else None  # noqa: E731
        asset.inv_acc_seq, asset.sales_acc_seq, asset.cogs_acc_seq, asset.material_acc_seq = pick(inv), pick(sales), pick(cogs), pick(mat)
    s.flush()
