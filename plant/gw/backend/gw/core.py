"""01 기본관리가 02~04에 주는 처리 (그룹웨어 01 9.1절). 02~04는 `from gw.core import …`로만 가져온다.

## 세션을 넘기는 규약 (02~04 모두 이대로)

- 처리는 DB 세션을 **위치 인자로 받지 않는다.** 모든 처리가 키워드 인자 `session=`을 받고, 주지 않으면
  `plant_common.db.current_session()`을 쓴다. 공용 패키지의 `code()`·`next_no()`·`env_value()`와 같은 방식이다.
- 화면 API(`@screen` 화면의 `query`·`save`·`action_*`)와 `with db.session() as s:` 블록 안에서는 세션이 이미 열려 있으므로
  `session=`을 생략한다. 다른 세션을 쓸 때만 `session=s`를 준다(예: seed의 `run(s)`, 테스트).
- 처리는 커밋하지 않는다. 부른 쪽의 트랜잭션에서 `flush`만 한다(화면 API는 요청 하나 = 트랜잭션 하나).
- 사용자 인자(`user`)에는 `user_seq`(int) 또는 로그인한 사람(`Principal`, 화면에서는 `ctx.user`)을 넘긴다. 그룹의 2단계 인증 조건은
  `Principal`일 때 그 세션의 인증 상태로, int일 때 지금 요청의 사람과 같으면 그 세션으로, 아니면 구성원만 본다(`services.py` 머리말).

## 어디서 가져오나 (구현은 소유 약칭 폴더에 두고, 이 파일은 다시 내보내기만 한다)

| 묶음 (9.1절) | 처리 | 구현 위치 | 상태 |
|---|---|---|---|
| 권한·세션 | `@screen(program_id)` | `plant_common.screen.screen` (+ `sy.services.GwAuthProvider`) | 됨(공용) |
| 권한·세션 | `auth_current(request)`, `auth_login_url(next_path)`, `auth_safe_next(next)` | `sy.login` · `sy.services` | 됨 |
| 권한·세션 | `has_func(user, func_cd)`, `in_group(user, group_cd)`, `group_members(group_cd)`, `grade_cleared(emp_no, sec_grade, at)`, `system_user(kind)` | `sy.services` | 됨 |
| 사람·조직 | `emp_get`, `user_of_emp`, `emp_of_user`, `emp_label`, `emp_search`, `emp_can_join_line`, `emp_can_draft`, `dept_*`, `emp_by_duty`, `og_status_changes`, `@og_listener` | `og.services` | 됨(읽는 처리·행 반영. `og_receive`·`@if_endpoint`는 연동 수신 단계) |
| 코드·채번·설정 | `code`, `code_name`, `code_list`, `grade_level`, `grade_max`, `next_no`, `env`, `env_int`, `env_bool`, `env_code`, `env_set` | `sy.services` | 됨 |
| 첨부 | `attach_put`, `attach_get`, `attach_bytes`, `attach_list`, `attach_delete`, `attach_raise_grade`, `attach_retain`, `attach_copy`, `attach_import_erp`, `attach_import_status`, `attach_view_list` | `sy.attach_services` | 됨 (+ `attach_response(result)`: 결과로 HTTP 응답 만들기, `attach_refetch`) |
| 알림 | `nt_put`, `nt_close`, `@nt_extractor`, `@nt_remind_check` | `nt.services` | 됨 |
| 연동 | `@if_endpoint`, `if_enqueue`, `if_next_seq`, `if_seq_ok`, `@if_result_listener`, `if_cancel_rest`, `if_dispatch_soon`, `hold_inbound`, `release_hold` | `ifm.services` | 됨 |
| 예약·기록 | `@job` | `plant_common.jobs.job` | 됨(공용) |
| 예약·기록 | `purge(table, date_column, target_cd)` (9.1절 `@purge`. 데코레이터가 아니라 함수로 부른다) | `sy.purge_services` | 됨 |
| 예약·기록 | `@audited` | — | 뒤 단계 |

뒤 에이전트는 자기 처리를 위 위치에 만들고 아래 `from … import`를 한 줄 더한다. 순환 import를 막기 위해 `services.py`들은
`gw.core`를 import하지 않는다(서로 필요하면 그 모듈을 직접 import한다).

seed에서 부를 도우미는 `gw.modules.sy.seed` 아래에 있다: `s100_codes.add_majors`, `s110_menus.add_program`·`add_proc_menu`,
`s120_groups.grant`·`grant_except`·`add_func`·`grant_func`·`add_group`, `s130_numbering.add_rule`, `s140_env.add_env`,
`s160_jobs.add_job`, `s170_misc.add_retention`·`add_shortcut`·`add_if_account`,
알림 규칙은 `gw.modules.nt.seed.s200_rules.add_nt_rule`(ORDER 200, 02~04의 seed보다 먼저 돈다).
"""

from __future__ import annotations

from plant_common.screen import screen

from .modules.sy.login import auth_current
from .modules.sy.services import (
    auth_login_url, auth_safe_next, code, code_list, code_name, env, env_bool, env_code, env_int, env_set, grade_cleared,
    grade_level, grade_max, group_members, has_func, in_group, next_no, system_user,
)
from .modules.og.services import (
    dept_chain, dept_get, dept_head, dept_members, dept_tree, emp_by_duty, emp_can_draft, emp_can_join_line, emp_get, emp_label,
    emp_of_user, emp_search, og_listener, og_status_changes, user_of_emp,
)
from .modules.sy.attach_services import (
    attach_bytes, attach_copy, attach_delete, attach_get, attach_import_erp, attach_import_status, attach_list, attach_put,
    attach_raise_grade, attach_refetch, attach_response, attach_retain, attach_view_list,
)
from .modules.sy.purge_services import purge
from .modules.nt.services import nt_close, nt_extractor, nt_put, nt_remind_check
from .modules.ifm.services import (
    InboundRequest, InboundResult, SyncResult, hold_inbound, if_cancel_rest, if_dispatch_soon, if_enqueue, if_endpoint, if_next_seq,
    if_result_listener, if_seq_ok, release_hold,
)

__all__ = [
    # 권한·세션
    "screen", "auth_current", "auth_login_url", "auth_safe_next", "has_func", "in_group", "group_members",
    "grade_cleared", "system_user",
    # 코드·채번·설정
    "code", "code_name", "code_list", "grade_level", "grade_max", "next_no", "env", "env_int", "env_bool", "env_code",
    "env_set",
    # 사람·조직
    "emp_get", "user_of_emp", "emp_of_user", "emp_label", "emp_search", "emp_can_join_line", "emp_can_draft", "dept_get",
    "dept_tree", "dept_members", "dept_head", "dept_chain", "emp_by_duty", "og_status_changes", "og_listener",
    # 첨부
    "attach_put", "attach_get", "attach_bytes", "attach_list", "attach_delete", "attach_raise_grade", "attach_retain",
    "attach_copy", "attach_import_erp", "attach_import_status", "attach_view_list", "attach_response", "attach_refetch",
    # 연동
    "if_endpoint", "if_enqueue", "if_next_seq", "if_seq_ok", "if_result_listener", "if_cancel_rest", "if_dispatch_soon",
    "hold_inbound", "release_hold", "InboundRequest", "InboundResult", "SyncResult",
    # 예약·기록
    "purge",
    # 알림
    "nt_put", "nt_close", "nt_extractor", "nt_remind_check",
]
