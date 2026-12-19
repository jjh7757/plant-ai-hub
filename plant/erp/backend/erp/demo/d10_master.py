"""시연 1-가. 기준정보 보충: 외부직원 둘, 거래처 둘(`한빛상사`는 12월), 프로젝트에 묶이지 않는 품목 (대조 문서 3.1·3.4절).

모두 화면이 부르는 처리를 그 사람의 문맥으로 부른다(외부직원·거래처는 화면 `save`, 품목은 `create_item`).
직접 넣는 곳은 없다. 사원 사용자 계정은 만들지 않는다(구태오·정민규는 ERP에 로그인하지 않는 외부직원).

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-02-28 09:30 | admin | 외부직원 `X260001` 구태오(한결비파괴검사(주), 품질보증팀 NDE팀, 2026-03-01 ~ 2027-02-28). MES 01이 정함 |
| 2026-02-17 | 이하늘 | 구매 품목: 튜브 둘, 용접재료 셋 |
| 2026-02-17 | 노은정 | 헤더 가공품 둘(대성정밀(주) 가공, 발주는 시연 2) |
| 2026-10-31 | 이하늘 | 강판(SA-516 Gr.70, 단위 TON), 배관 서포트(06 계산 예의 11월 출고 품목) |
| 2026-11-21 14:10 | 노은정 | 거래처 `다온비파괴검사(주)`(정민규의 소속업체) |
| 2026-11-24 09:30 | admin | 외부직원 `X260012` 정민규(다온비파괴검사(주), NDE팀, 2026-11-24 ~ 2027-11-23. PMS 01이 정함) |
| 2026-12-14 | 황지민 | 거래처 `한빛상사`(전표 `20261215-0012`의 거래처) |

외부직원번호는 채번이 준다: 구태오가 `X26` 줄기의 1번, 정민규는 `util.set_next_no`로 다음 순번을 12로 맞춘 뒤 저장해 `X260012`다
(그 사이 열 명은 시연에 나오지 않는 외부직원이라 만들지 않았다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Forbidden

from ..modules.da.models import DaCust, DaItemAsset, DaItemClass, DaUnit
from ..modules.da.screens.FrmWDACust import valid_biz_reg_no
from ..modules.da.services import create_item
from ..modules.hr.models import HrEmp
from . import util as u

ORDER = 10


def _biz_no(prefix9: str) -> str:
    for dgt in range(10):
        if valid_biz_reg_no(prefix9 + str(dgt)):
            return prefix9 + str(dgt)
    raise ValueError(prefix9)


def _require_rw(s, p, program_id: str) -> None:
    """서비스 함수를 직접 부르는 곳도 화면의 읽고쓰기 권한은 확인한다."""
    a = u._PROVIDER.screen_auth(s, p, program_id)
    if not a.can_rw:
        raise Forbidden(f"{p.user_id}에게 {program_id} 읽고쓰기 권한이 없습니다.")


# ---------------------------------------------------------------- 외부직원

def _ext_emp(s, *, at: str, name: str, cust_name: str, dept_cd: str, c_from: str, c_to: str, mail: str) -> HrEmp:
    dept = u.dept_by_cd(s, dept_cd)
    with u.as_user(s, "admin", at) as p:
        r = u.screen_save(s, p, "FrmWHRExtEmp", head={
            "emp_name": name, "cust_seq": u.cust_by(s, cust_name).cust_seq, "contract_from": c_from, "contract_to": c_to,
            "biz_unit_seq": dept.biz_unit_seq, "work_dept_seq": dept.dept_seq, "job": code("2006", "NDE", session=s),
            "work_status": code("2003", "재직", session=s), "email": mail})
    return s.get(HrEmp, r["key"]["emp_seq"])


# ---------------------------------------------------------------- 거래처

def _cust(s, *, at: str, who: str, name: str, short: str, bizno9: str, ceo: str, klass: str | None, kinds: list[str],
          dept_cd: str, person: tuple[str, str, str]) -> DaCust:
    dept = u.dept_by_cd(s, dept_cd)
    with u.as_user(s, who, at) as p:
        r = u.screen_save(s, p, "FrmWDACust", head={
            "cust_name": name, "cust_short": short, "biz_reg_no": _biz_no(bizno9), "ceo_name": ceo,
            "domestic_kind": code("1103", "국내", session=s), "country": "KR", "currency": "KRW",
            "cust_class": code("1102", klass, session=s) if klass else None, "trade_status": code("1104", "거래중", session=s),
            "charge_dept_seq": dept.dept_seq, "address": "(가상) 시연용 주소", "tel": "000-0000-0000",
            "email": f"contact@{bizno9}.example.invalid"},
            sheets={"kind": [{"_state": "A", "cust_kind": code("1101", k, session=s)} for k in kinds],
                    "person": [{"_state": "A", "person_name": person[0], "position": person[1], "dept_name": person[2],
                                "is_main": True, "use_yn": True}]})
    return s.get(DaCust, r["key"]["cust_seq"])


# ---------------------------------------------------------------- 품목

# (품번, 품명, 규격, 자산분류, 소분류, 단위, 재질, Lot, 조달구분). 튜브·용접재료는 MES seed(`s210_items`)의 값 그대로(대조 문서 3.4절)
MATERIALS = [
    ("RM-TB-213T22-3840", "보일러 튜브", "SA-213 T22 Ø38.1×4.0t×12,000L", "원자재", "구매품(전용)", "M", "SA-213 T22", True, "구매"),
    ("RM-TB-210A1-3832", "보일러 튜브", "SA-210 Gr.A1 Ø38.1×3.2t×12,000L", "원자재", "구매품(전용)", "M", "SA-210 Gr.A1", True, "구매"),
    ("CM-ER90SB3-24", "용접봉 ER90S-B3", "ER90S-B3 Ø2.4×1000", "부자재", "구매품(공용)", "KG", "ER90S-B3", True, "구매"),
    ("CM-ER70S2-24", "용접봉 ER70S-2", "ER70S-2 Ø2.4×1000", "부자재", "구매품(공용)", "KG", "ER70S-2", True, "구매"),
    ("CM-E7018-32", "용접봉 E7018", "E7018 Ø3.2×350", "부자재", "구매품(공용)", "KG", "E7018", True, "구매"),
]
# 고압 헤더 가공품(대성정밀(주) 가공, 설계서 GW 04 7.13절의 이름·규격). 품의 168,300,000 = 51,000,000 × 2 + 66,300,000
HEADERS = [
    ("PH-HPHDR-A01", "고압 헤더 가공품(HP 헤더 A)", "SA-335 P91 가공", "원자재", "가공품", "EA", "SA-335 P91", True, "구매"),
    ("PH-HPHDR-B01", "고압 헤더 가공품(HP 헤더 B)", "SA-335 P91 가공", "원자재", "가공품", "EA", "SA-335 P91", True, "구매"),
]
# 06 7절 계산 예의 11월 출고 품목(시연 3이 출고에 쓴다). 품번은 이 seed가 정했다.
COST_ITEMS = [
    ("PL-SA516G70-P1", "강판 SA-516 Gr.70", "SA-516 Gr.70", "원자재", "강판", "TON", "SA-516 Gr.70", True, "구매"),
    ("SP-PIPE-SUPPORT-01", "배관 서포트", "표준 배관 서포트", "원자재", "구매품(공용)", "EA", None, False, "구매"),
]


def make_items(s, rows, *, who: str, at: str, program_id: str = "FrmWDAItem") -> None:
    with u.as_user(s, who, at) as p:
        _require_rw(s, p, program_id)
        for no, name, spec, asset, klass, unit, material, lot, proc in rows:
            a = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == asset)).one()
            c = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == klass)).one()
            un = s.scalars(select(DaUnit).where(DaUnit.unit_cd == unit)).one()
            create_item(s, asset_seq=a.asset_seq, class_s_seq=c.class_seq, item_name=name, item_no=no, spec=spec, proc_type=proc,
                        base_unit_seq=un.unit_seq, item_status="사용", dom_imp="내자", vat_kind="일반과세율", vat_type="과세",
                        is_lot=lot, material=material, sec_grade=2, data_origin=1)


def run(s) -> None:
    # 구태오: X26 줄기의 첫 번호(채번이 X260001을 준다)
    gu = _ext_emp(s, at="2026-02-28 09:30", name="구태오", cust_name="한결비파괴검사(주)", dept_cd="D720",
                  c_from="2026-03-01", c_to="2027-02-28", mail="taeo.gu@example.local")
    assert gu.emp_no == "X260001", gu.emp_no

    make_items(s, MATERIALS, who="200031", at="2026-02-17 09:20")
    make_items(s, HEADERS, who="100009", at="2026-02-17 10:05")
    make_items(s, COST_ITEMS, who="200031", at="2026-10-31 11:00")

    daon = _cust(s, at="2026-11-21 14:10", who="100009", name="다온비파괴검사(주)", short="다온검사", bizno9="999990087", ceo="방기태",
                 klass="검사용역", kinds=["외주처"], dept_cd="D710", person=("정민규", "검사원", "검사부"))
    u.set_next_no(s, "HR_EXT_EMP", date(2026, 11, 24), 12)
    jung = _ext_emp(s, at="2026-11-24 09:30", name="정민규", cust_name="다온비파괴검사(주)", dept_cd="D720",
                    c_from="2026-11-24", c_to="2027-11-23", mail="mingyu.jung@example.local")
    assert jung.emp_no == "X260012", jung.emp_no
    assert daon.cust_cd == "C00007", daon.cust_cd

    han = _cust(s, at="2026-12-14 10:20", who="220018", name="한빛상사", short="한빛상사", bizno9="999990098", ceo="유하준",
                klass=None, kinds=["구매처"], dept_cd="D120", person=("유서연", "영업", "영업부"))
    assert han.cust_cd == "C00008", han.cust_cd
