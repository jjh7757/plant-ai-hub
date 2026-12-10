"""선택형 환경설정의 선택지를 한곳에 모아 등록한다(01-14가 선택 칸으로 그리고, 저장 때 선택지 밖의 값을 422로 거절한다).

등록은 원래 각 소유 모듈이 하는 것이 맞지만, 02~06 폴더를 여러 사람이 고치는 동안 01의 이 파일에서 모아 한다.
소유 모듈이 직접 `register_env_choices`를 부르도록 옮기면 여기서 그 줄을 지운다(같은 값의 재등록은 오류가 아니다).
설계서 3절 환경설정 표에서 형식이 `선택(…)`인 키와 seed의 `text` 값을 맞춘 것이다.

| 소유 문서 | 키 | 선택지 | 기본 |
|---|---|---|---|
| 01 (`admin_services.ENV_CHOICES`) | `if.body_log_mode` | 요약·전체 | 요약 |
| 03 POP실적과자재 | `mt.other_wo_input` | 막기·경고 | 경고 |
| 06 추적과데이터북 | `rp.pass_basis` | 첫판정·최종 | 첫판정 |

02·04·05의 환경설정 표에는 `선택(…)` 형식의 키가 없다.
"""

from __future__ import annotations

from .admin_services import register_env_choices

ENV_CHOICE_TABLE: dict[str, tuple[str, ...]] = {
    "mt.other_wo_input": ("막기", "경고"),
    "rp.pass_basis": ("첫판정", "최종"),
}

for _key, _choices in ENV_CHOICE_TABLE.items():
    register_env_choices(_key, _choices)
