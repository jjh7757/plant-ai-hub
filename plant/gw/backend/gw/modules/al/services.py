"""결재선 처리 (그룹웨어 02 9.2절 "결재선" 묶음). 03·04·02 화면은 `from gw.modules.al.services import …`로 가져온다.

세션 규약(`gw/core.py` 머리말과 같다): 모든 처리가 키워드 인자 `session=`을 받고 없으면 `current_session()`을 쓴다. 커밋하지 않는다.
`user` 인자는 `user_seq`(int) 또는 로그인한 사람(`Principal`).

## 다른 문서가 부르는 처리 (9.2절)

`line_suggest`, `line_validate`, `can_final_approve`, `delegate_of`, `delegators_of`, `absence_of`, `delegate_problem`, `reg_for`,
`al_on_org_change`(`@og_listener`), `AL.DAILY`(`jobs/daily.py`).

## 02 화면이 부르는 저장 함수

- 부재(02-05·02-06): `absence_save`·`absence_preview`·`absence_cancel`·`absence_end_today`·`absence_decline`·`absence_candidates`·
  `absence_check`·`absence_list`
- 즐겨찾는 결재선(02-07): `fav_save`·`fav_load`·`fav_list`·`fav_rename`·`fav_delete`
- 결재선 규칙(02-03): `rule_save`·`rule_delete`·`rule_copy`·`rule_list`·`rule_get`·`rule_try`([추천 시험])·`rule_problems`
- 전결 규정(02-04): `reg_get`·`reg_list`·`reg_new_draft`·`reg_save`·`reg_delete_draft`·`reg_compare`·`reg_confirm`·`reg_unconfirm`
- 점검 항목(02-08): `check_list`·`check_close`

## 03이 등록하는 자리와 알림 자리

`register_ap_hook(이름, 함수)`(`hooks.py`), `NOTIFY_HOOKS`(`notify.py`).
"""

from __future__ import annotations

from .absence import (  # noqa: F401
    absence_cancel, absence_candidates, absence_check, absence_decline, absence_end_today, absence_list, absence_of,
    absence_preview, absence_save, delegate_of, delegate_problem, delegators_of,
)
from .checks import check_close, check_list, check_problem  # noqa: F401
from .fav import fav_delete, fav_list, fav_load, fav_rename, fav_save  # noqa: F401
from .hooks import register_ap_hook  # noqa: F401
from .org_change import al_on_org_change, apply_org_event  # noqa: F401
from .regs import (  # noqa: F401
    can_final_approve, reg_compare, reg_confirm, reg_delete_draft, reg_for, reg_get, reg_list, reg_new_draft, reg_save,
    reg_unconfirm,
)
from .rules import rule_copy, rule_delete, rule_get, rule_list, rule_problems, rule_save, rule_try  # noqa: F401
from .suggest import line_suggest  # noqa: F401
from .validate import line_validate  # noqa: F401
