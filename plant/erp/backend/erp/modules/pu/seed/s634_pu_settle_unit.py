"""정산단위 대분류 5014 (ERP 03 3.2절, 2026-12-09에 더함). `pu_settle.settle_unit`의 값이다.

화면(구매외주입고정산처리·프로젝트구매입고정산처리)은 다음 묶음이 만든다.
"""

from erp.modules.sy.seed.s100_codes import add_majors

ORDER = 634

# (대분류, 대분류명, [소분류], 콤보고정, 시스템)
MAJORS = [("5014", "정산단위", ["건별", "구매처별"], True, True)]


def run(s):
    add_majors(s, MAJORS, variant_of=lambda major: "구매")
