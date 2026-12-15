"""RT 영상 AI 선판독 시연 설정(AI 09 5.1·10절): 시연 DB에서는 선판독을 켠다. `uv run mes reset`에만 들어간다(테스트의 바탕 DB는 끈 채로 둔다).

시연 거래 자료(`s740_demo_insp.py` 등)를 모두 넣은 **뒤**에 켠다 — 그 자료의 영상은 자리표시 그림이라 판독 요청을 쌓지 않는다.
시연용 꾸민 영상 8장(2027-01-18 아침, `s950_demo_rt_ai.py`)은 그 장면이 **저장하기 직전에 스스로 켜고** 진짜 처리 경로로 선판독 행·IF-AI-26 대기열 건을 만든다.
이 파일은 그 장면 뒤에 한 번 더 켜 둘 뿐이다(이미 켜져 있으면 아무것도 바꾸지 않는다). 시연 서버를 띄운 뒤 새로 찍는 RT 영상부터도 요청이 생긴다.
"""

from __future__ import annotations

from sqlalchemy import select

from mes.modules.sy.models import SyEnv

ORDER = 990
DEMO = True


def run(s):
    e = s.scalars(select(SyEnv).where(SyEnv.env_key == "qi.ai_rt_enabled")).one()
    e.env_value = "1"
    s.flush()
