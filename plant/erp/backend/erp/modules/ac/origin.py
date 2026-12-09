"""전표유형의 원천 화면 채우기 (ERP 05 3.5절 표 "원천 화면", ac/NEEDS.md 5절).

05의 seed(`s620_ac_slip_base.py`)는 05 안의 화면(`FrmWACSlip`·`FrmWSLServiceProc`)만 채우고 나머지 전표유형의 `origin_program`은
비워 둔다. 그 화면을 만든 모듈(02·03·04·06)이 **자기 seed 파일에서** 이 함수로 채운다(그 모듈의 메뉴 seed와 05의 전표유형 seed 뒤).

전표유형이나 프로그램이 없으면 조용히 넘어가지 않고 `RuntimeError`를 낸다. seed 파일 이름·ORDER가 바뀌어 순서가 틀어졌을 때
빈 칸으로 남지 않게 하기 위해서다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..sy.models import SyProgram
from .models import AcSlipType


def set_origin_programs(s: Session, mapping: dict[str, str], *, who: str) -> None:
    """`mapping` = {전표유형 이름: 프로그램ID}. `who`는 오류 문구에 쓸 모듈 이름(예: `02 프로젝트`)."""
    for slip_type, program_id in mapping.items():
        t = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == slip_type)).first()
        if t is None:
            raise RuntimeError(f"{who} seed: 전표유형 '{slip_type}'이 없습니다. 05의 전표유형 seed(ac/seed/s620…)가 먼저 돌아야 합니다.")
        if s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first() is None:
            raise RuntimeError(f"{who} seed: 프로그램 '{program_id}'가 없습니다. {who}의 메뉴 seed가 먼저 돌아야 합니다.")
        t.origin_program = program_id
    s.flush()
