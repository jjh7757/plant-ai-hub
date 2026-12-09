"""기타출고구분(6023) 추가 열 `처리계정` 값 seed (04 3.7절, 05 7.2절 5번)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcAccount
from erp.modules.sy.models import SyMajorCode, SyMinorCode


def test_etc_out_process_accounts_from_design_examples(db):  # 04 3.7: 불량폐기 → 잡손실, A/S무상출고 → (판)하자보수비. 나머지는 설계서에 값이 없어 비어 있다
    with db() as s:
        assert s.get(SyMajorCode, "6023").attr1_name == "처리계정"
        accts = {a.acct_seq: (a.acct_code, a.acct_name) for a in s.scalars(select(AcAccount))}
        value = lambda name: s.get(SyMinorCode, code("6023", name, session=s)).attr1  # noqa: E731
        assert accts[int(value("불량폐기"))] == ("93000", "잡손실")
        assert accts[int(value("A/S무상출고"))] == ("82300", "(판)하자보수비")
        assert value("연구개발") is None and value("A/S유상출고") is None
