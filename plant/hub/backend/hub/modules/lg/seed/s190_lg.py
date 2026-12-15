"""게이트웨이 한도(AI 01 4.3절 "바꿀 수 있다" 항목)를 환경설정 `sy_env`에 넣는다.

키는 `LG_IN.{에이전트}`(일일 입력 토큰), `LG_OUT.{에이전트}`(일일 출력 토큰), `LG_CALLS.{에이전트}`(일일 호출),
`HD_TURNS_PER_HOUR`(직원 시간당 모델 호출). 에이전트 키가 없으면 `LG_*.*`(기본값)를 쓴다.
경보 조사는 한 건에 모델을 12번까지 부르므로(AI 06 4절) 크게 둔다.
차단 스위치는 `lg_switch`(줄이 없으면 켬), 회로 차단기는 `lg_breaker`(줄이 없으면 닫힘)라 여기서 넣지 않는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from ...sy.models import SyEnv

ORDER = 190

ENV = [
    ("LG_IN.ops_morning", "아침 점검 일일 입력 토큰", "60000"),
    ("LG_OUT.ops_morning", "아침 점검 일일 출력 토큰", "6000"),
    ("LG_CALLS.ops_morning", "아침 점검 일일 모델 호출", "30"),
    ("LG_IN.helpdesk", "헬프데스크 일일 입력 토큰", "300000"),
    ("LG_OUT.helpdesk", "헬프데스크 일일 출력 토큰", "30000"),
    ("LG_CALLS.helpdesk", "헬프데스크 일일 모델 호출", "400"),
    ("LG_IN.incident", "경보 조사 일일 입력 토큰", "600000"),
    ("LG_OUT.incident", "경보 조사 일일 출력 토큰", "60000"),
    ("LG_CALLS.incident", "경보 조사 일일 모델 호출", "150"),
    ("LG_IN.*", "그 밖의 에이전트 일일 입력 토큰", "60000"),
    ("LG_OUT.*", "그 밖의 에이전트 일일 출력 토큰", "6000"),
    ("LG_CALLS.*", "그 밖의 에이전트 일일 모델 호출", "30"),
    ("HD_TURNS_PER_HOUR", "직원 시간당 모델 호출(헬프데스크 턴)", "20"),
]


def run(s):
    base = int(s.scalar(select(func.max(SyEnv.sort_order))) or 0)
    for i, (key, name, value) in enumerate(ENV, start=1):
        s.add(SyEnv(env_key=key, env_name=name, value_type="int", env_value=value,
                    description="AI 01 4.3절. 넘으면 llm.converse가 429 quota_exceeded(fallback)", sort_order=base + i))
