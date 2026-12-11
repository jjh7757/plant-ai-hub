"""시연 seed: IT-OPS 시연 사용자는 정보보안팀 서동민(사번 120015, AI 01 2.2절). 사용자는 사원 동기화가 만들고,
이 환경설정 값이 있으면 그때 IT-OPS에 넣는다. 비밀번호는 동기화가 보내는 설정 링크로 본인이 정한다."""

from __future__ import annotations

from sqlalchemy import select

from ..models import SyEnv

ORDER = 900
DEMO = True


def run(s):
    row = s.scalars(select(SyEnv).where(SyEnv.env_key == "SY_ITOPS_EMP_NOS")).one()
    row.env_value = "120015"
