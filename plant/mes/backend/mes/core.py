"""01 기본관리가 02~06에 주는 처리 (MES 01 9.5절). 02~06은 `from mes.core import …`로만 가져온다.

## 세션을 넘기는 규약 (02~06 모두 이대로)

- 처리는 DB 세션을 **위치 인자로 받지 않는다.** 모든 처리가 키워드 인자 `session=`을 받고, 주지 않으면
  `plant_common.db.current_session()`을 쓴다. 공용 패키지의 `code()`·`next_no()`·`env_value()`와 같은 방식이다.
- 화면 API(`@screen` 화면의 `query`·`save`·`action_*`)와 `with db.session() as s:` 블록 안에서는 세션이 이미 열려 있으므로
  `session=`을 생략한다. 다른 세션을 쓸 때만 `session=s`를 준다(예: seed의 `run(s)`, 테스트).
- 처리는 커밋하지 않는다. 부른 쪽의 트랜잭션에서 `flush`만 한다(화면 API는 요청 하나 = 트랜잭션 하나).
- 권한 처리(`has_func`, `data_scope`, `grade_ceiling`, `can_view_doc`)의 첫 인자 `worker_seq`에는 작업자 키(int) 또는
  로그인한 사람(`Principal`, 관리 화면에서는 `ctx.user`)을 넘긴다. 설치 관리자(`mesadmin`)는 작업자가 없으므로 `ctx.user`를
  넘겨야 모든 권한을 받는다. 관리 화면에서 작업자 키는 `ctx.user.emp_seq`(= `worker_seq`, 없으면 None)다.

## 어디서 가져오나 (각 처리의 구현은 소유 약칭 폴더의 `services.py`에 두고, 이 파일은 다시 내보내기만 한다)

| 묶음 (9.5절) | 처리 | 구현 위치 | 상태 |
|---|---|---|---|
| 권한·세션 | `has_func`, `data_scope`, `grade_ceiling`, `can_view_doc`(→ `DocView`), `system_user` | `mes.modules.sy.services` | 됨 |
| 권한·세션 | `@screen(program_id)` | `plant_common.screen.screen` (+ `sy.services.MesAuthProvider`) | 됨(공용) |
| 권한·세션 | `@pop_api(func_cd)`, `pop_ctx`(→ `PopCtx`), 반장 확인 검증 `foreman_verify`, 퇴직·휴직 `pop_on_leave`·`pop_end_sessions` | `mes.modules.sy.pop_services` | 됨 |
| 작업자·작업반·조업 | `worker_get`, `worker_active`, `crew_get`, `crews_of_wc`, `crew_members`, `crew_leader`, `shift_of` | `mes.modules.md.services` | 됨 |
| 기준정보 조회 | `md_item`, `md_routing`, `md_routing_by_cd`, `md_proc`, `md_wc`, `md_item_proc_wc`, `md_bom`, `md_proc_insp_items`, `md_insp_item`, `md_defect_type`, `md_defect_cause`, `md_wh`, `md_cust`, `md_plant_of` | `mes.modules.md.services` | 됨 |
| 코드·채번·설정 | `code`, `code_name`, `code_list`, `grade_level`, `grade_max`, `next_no`, `env`, `env_int`, `env_bool`, `env_code` | `mes.modules.sy.services` | 됨 |
| 표준류·도면·첨부 | `doc_for_pop`, `doc_open_url`, `doc_list`, `doc_rev_get` | `mes.modules.md.doc_services` | 됨 |
| 표준류·도면·첨부 | `attach_put`, `attach_get`, `attach_list`, `attach_delete`, `attach_import_erp`, `attach_retain`, `attach_raise_grade`, `attach_export` | `mes.modules.sy.attach_services` | 됨 |
| 알림 | `nt_put`, `@nt_extractor`, `nt_crew_unread` | `mes.modules.nt.services` | 됨 |
| 알림 수신자 | `group_members`, `user_of_worker` | `mes.modules.sy.services` | 됨 |
| 연동 | `@if_endpoint`, `if_enqueue`, `if_next_seq`, `if_seq_ok`, `hold_inbound`, `release_hold` (+ 받는 처리의 `InboundRequest`·`InboundResult`·`IfReject`, 보내는 경로 `if_route`) | `mes.modules.ifm.services` | 됨 |
| 예약·기록 | `@job`, `@audited`, `@purge` (+ `JobContext`·`JobResult`) | `mes.modules.sy.job_services` | 됨 |

뒤 에이전트는 자기 처리를 위 위치에 만들고 아래 `from … import`를 한 줄 더한다. 순환 import를 막기 위해 `services.py`들은
`mes.core`를 import하지 않는다(서로 필요하면 그 모듈을 직접 import한다).
"""

from __future__ import annotations

from plant_common.screen import screen

from .modules.sy.services import (
    DocView, can_view_doc, code, code_list, code_name, data_scope, env, env_bool, env_code, env_int, grade_ceiling,
    grade_level, grade_max, group_members, has_func, next_no, system_user, user_of_worker,
)
from .modules.md.services import (
    crew_get, crew_leader, crew_members, crews_of_wc, md_bom, md_defect_cause, md_defect_type, md_insp_item, md_item,
    md_item_proc_wc, md_plant_of, md_proc, md_proc_insp_items, md_routing, md_routing_by_cd, md_cust, md_wc, md_wh,
    shift_of, worker_active, worker_get,
)
from .modules.md.doc_services import doc_for_pop, doc_list, doc_open_url, doc_rev_get
from .modules.ifm.services import (
    IfReject, InboundData, InboundRequest, InboundResult, hold_inbound, if_endpoint, if_enqueue, if_next_seq, if_route, if_seq_ok,
    release_hold,
)
from .modules.nt.services import nt_crew_unread, nt_extractor, nt_put
from .modules.sy.job_services import JobContext, JobResult, audited, job, purge
from .modules.sy.pop_services import PopCtx, foreman_verify, pop_api, pop_ctx, pop_end_sessions, pop_on_leave
from .modules.sy.attach_services import (
    attach_delete, attach_export, attach_get, attach_import_erp, attach_list, attach_put, attach_raise_grade,
    attach_retain,
)

__all__ = [
    # 권한·세션
    "screen", "has_func", "data_scope", "grade_ceiling", "can_view_doc", "DocView", "system_user",
    "pop_api", "pop_ctx", "PopCtx", "foreman_verify", "pop_end_sessions", "pop_on_leave",
    # 코드·채번·설정
    "code", "code_name", "code_list", "grade_level", "grade_max", "next_no", "env", "env_int", "env_bool", "env_code",
    # 알림 수신자
    "group_members", "user_of_worker",
    # 알림
    "nt_put", "nt_extractor", "nt_crew_unread",
    # 작업자·작업반·조업
    "worker_get", "worker_active", "crew_get", "crews_of_wc", "crew_members", "crew_leader", "shift_of",
    # 기준정보 조회
    "md_item", "md_routing", "md_routing_by_cd", "md_proc", "md_wc", "md_item_proc_wc", "md_bom", "md_proc_insp_items",
    "md_insp_item", "md_defect_type", "md_defect_cause", "md_wh", "md_cust", "md_plant_of",
    # 표준류·도면·첨부
    "doc_for_pop", "doc_open_url", "doc_list", "doc_rev_get", "attach_put", "attach_get", "attach_list", "attach_delete",
    "attach_import_erp", "attach_retain", "attach_raise_grade", "attach_export",
    # 연동
    "if_endpoint", "if_enqueue", "if_next_seq", "if_seq_ok", "hold_inbound", "release_hold", "if_route",
    "InboundData", "InboundRequest", "InboundResult", "IfReject",
    # 예약·기록
    "job", "JobContext", "JobResult", "audited", "purge",
]
