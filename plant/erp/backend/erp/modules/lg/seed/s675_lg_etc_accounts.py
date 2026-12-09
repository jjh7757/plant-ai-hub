"""기타출고구분(6023)의 추가 열 `처리계정` 값 (ERP 04 3.7절, 05 7.2절 5번). 05의 계정과목 seed(610)와 물류 코드 seed(642) 뒤에 돈다.

06 결산 단계의 기타입출고전표처리가 이 열을 읽어 차변 계정으로 쓴다. 값은 계정과목 키(`ac_account.acct_seq`)의 글자다(05의 3005 입금구분 열과 같은 형식).

설계서가 값을 준 것만 넣는다.
- 불량폐기 → 잡손실(93000): 04 3.7절 예시, 05 3.1절·7.2절.
- A/S무상출고 → (판)하자보수비(82300): 같은 곳.
- 연구개발·A/S유상출고: 설계서가 처리계정을 정하지 않아 비워 둔다. 비어 있으면 기타입출고전표처리가 계정을 못 정하므로 06 결산 전에
  원가 담당이 코드값등록에서 채워야 한다(유상출고는 매출로 잡히는지 비용으로 잡히는지부터 정해야 한다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...ac.models import AcAccount
from ...sy.models import SyMinorCode

ORDER = 675

PROCESS_ACCOUNTS = {"불량폐기": "93000", "A/S무상출고": "82300"}


def run(s) -> None:
    for name, acct_code in PROCESS_ACCOUNTS.items():
        acct = s.scalars(select(AcAccount).where(AcAccount.acct_code == acct_code)).first()
        if acct is None:
            raise RuntimeError(f"04 seed: 05의 계정과목 {acct_code}가 없습니다(기타출고구분 '{name}'의 처리계정). 05의 계정 seed(ac/seed/s610…)가 먼저 돌아야 합니다.")
        minor = s.get(SyMinorCode, code("6023", name, session=s))
        minor.attr1 = str(acct.acct_seq)
    s.flush()
