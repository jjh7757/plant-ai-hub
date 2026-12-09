"""05 계측기가 다른 문서에 주는 처리 — MES 05 9.4절 "다른 문서에 주는 처리" 중 `cl`이 소유하는 것. 이 표가 원본이고 개요 7.1절의 05 행은 옮긴 것이다.

04·05는 `from mes.modules.cl.services import gauge_valid`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 출력은 dict다. 키 이름은 설계서 그대로다.

## 상태

| 처리 | 상태 |
|---|---|
| `gauge_valid` | 서명만(`NotImplementedError`). 뒤 에이전트가 구현하며 이 파일의 테스트를 바꾼다 |

## 05가 부르는 다른 문서의 처리(9.5절)

01 `mes.core`(`code`, `env_bool('cl.block_expired')`, `nt_put`, `group_members`, `crew_leader`), 04 `ht_charge`의 `furnace_gauge_no`·`recorder_gauge_no`·장입·출로일 읽기(영향 조회, 7.16절).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

__all__ = ["gauge_valid"]


def gauge_valid(gauge_no: str, d: date | datetime, *, session: Session | None = None) -> dict:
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
    - 거짓이고 막았으면 `CL-BLOCKED` 알림(품질책임자, 그 작업반 POP 띠)은 **막은 쪽**이 아니라 이 문서의 막는 처리(`QI_HYDRO`·`QI_NDE` 저장)가 낸다. 이 처리는 알림을 내지 않는다(정함).

    부르는 문서: 04 PWHT 장입·판정(막음), 04-09 건조 기록의 오븐 온도계(경고만, 04 5.17절), 05 검사(`QI_NDE`·`QI_HYDRO`·공정검사 확정). 근거: 05 7.16절, 9.4절.
    """
    raise NotImplementedError("05 gauge_valid: 아직 구현 전")
