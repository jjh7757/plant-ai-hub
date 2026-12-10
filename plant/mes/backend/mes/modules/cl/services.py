"""05 계측기가 다른 문서에 주는 처리 — MES 05 9.4절 "다른 문서에 주는 처리" 중 `cl`이 소유하는 것. 이 표가 원본이고 개요 7.1절의 05 행은 옮긴 것이다.

04·05는 `from mes.modules.cl.services import gauge_valid`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 출력은 dict다. 키 이름은 설계서 그대로다.

## 상태

| 처리 | 상태 |
|---|---|
| `gauge_valid` | 구현함(2026-12-09). 본문은 `calib_services.gauge_valid_check`, 읽기만 하고 거절하지 않는다. 선택 인자 `notify_ctx`를 주면 `block`일 때 `CL-BLOCKED`도 낸다 |
| `cl_notify_blocked` | 구현함(2026-12-09). 막은 쪽이 부르는 `CL-BLOCKED` 알림 |

## 05가 부르는 다른 문서의 처리(9.5절)

01 `mes.core`(`code`, `env_bool('cl.block_expired')`, `nt_put`, `group_members`, `crew_leader`), 04 `ht_charge`의 `furnace_gauge_no`·`recorder_gauge_no`·장입·출로일 읽기(영향 조회, 7.16절).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

from .calib_services import cl_notify_blocked, gauge_valid_check

__all__ = ["gauge_valid", "cl_notify_blocked"]


def gauge_valid(gauge_no: str, d: date | datetime, *, session: Session | None = None, notify_ctx: dict | None = None) -> dict:
    """계측기가 그날 쓸 수 있는지(9.4절 `gauge_valid(gauge_no, d)`, 7.16절). 읽기만 하고 거절하지 않는다.

    입력: `gauge_no` = 계측기번호(`cl_gauge.gauge_no`), `d` = 쓴 날(04는 장입일·출로일, 05는 검사일·시험일). `datetime`이면 날짜만 본다.
    출력(dict, 키는 설계서 그대로): `{valid, gauge_name, calib_date, due_date, cert_no, message, block}`.
    값(정함): `valid` = bool, `gauge_name`·`cert_no` = 문자열(계측기가 없으면 None), `calib_date`·`due_date` = `date`(그날 유효했던 교정 기록의 값, 없으면 None),
    `message` = 참이면 "", 거짓이면 아래 표의 문구, `block` = bool.

    판정 순서(7.16절). 처음 걸린 것을 `message`로 돌려준다:

    | 순서 | 조건 | 거짓의 message |
    |---|---|---|
    | 1 | 계측기가 있다 | "등록되지 않은 계측기 {번호}" |
    | 2 | 상태가 `사용`(교정중·사용중지·폐기가 아님) | "{상태} 계측기" |
    | 3 | 승인된 교정 기록이 있고 그 판정이 `합격`·`조정후합격` | "교정 기록 없음" 또는 "교정 불합격" |
    | 4 | `calib_date` ≤ d ≤ `due_date` | "교정 만료 {due_date}" |

    - 과거 날짜로 물으면 그날 유효했던 교정 기록으로 판정한다(교정 기록을 날짜로 찾는다).
    - `block`은 막는 쪽이 저장을 막을지의 권고다: `valid`가 거짓이고 `cl.block_expired`가 켜져 있으면 참, 꺼져 있으면 `valid`는 그대로 거짓이고
      `block` = 거짓(경고만). `valid`가 참이면 `block` = 거짓.
    - 거짓이고 막았으면 `CL-BLOCKED` 알림(품질책임자, 그 작업반 POP 띠, 7.16절). **알림은 막은 쪽의 뜻이다**: 기본으로는 이 처리가 알림을 내지 않는다(읽기만).
      막는 쪽이 저장을 막기로 했을 때 `notify_ctx={"where": "PWHT 장입", "plant_seq": …, "crew_seq": …}`를 함께 주면 `block`이 참인 경우에 한해
      `calib_services.cl_notify_blocked`로 알린다(`where` 필수, `plant_seq`·`crew_seq` 선택 — 기본은 계측기의 공장·작업반 없음). 같은 계측기·같은 날·같은 자리는 한 번.
      막는 쪽이 `block`을 쓰지 않고 자기 설정(예: 04 `ht.gauge_check`)으로 막을 때는 `notify_ctx`를 주지 말고 막은 다음 `cl_notify_blocked(gauge_no, d, 결과, where=…)`를 직접 부른다.

    부르는 문서: 04 PWHT 장입·판정(막음), 04-09 건조 기록의 오븐 온도계(경고만, 04 5.17절), 05 검사(`QI_NDE`·`QI_HYDRO`·공정검사 확정). 근거: 05 7.16절, 9.4절.
    """
    out = gauge_valid_check(gauge_no, d, session=session)
    if notify_ctx and out["block"]:
        cl_notify_blocked(gauge_no, d, out, where=notify_ctx.get("where") or "저장", plant_seq=notify_ctx.get("plant_seq"),
                          crew_seq=notify_ctx.get("crew_seq"), session=session)
    return out
