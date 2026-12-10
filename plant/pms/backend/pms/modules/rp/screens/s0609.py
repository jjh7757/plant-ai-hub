"""06-09 사용자 리스트 (설계서 06 5.3절, 5.0절, 7.12절, 8.1절) — 사용자현황 목록. 메뉴 `USR01`(SYSADMIN·EXEC·PMO·PM·GENERAL). 실시간.

- 조회조건: 부서(하위 포함), 조직 기준(`현재 조직` 기본), 이름, 사용자구분(`사내`·`협력업체`·`전체`(기본)), 재직 여부(`재직`(기본)·`휴직`·`퇴직`·`전체`).
  사람 목록은 01 `users_in_dept`로 고른다. 이 화면에는 기간 조건이 없어 `당시 조직`은 오늘 날짜의 소속 이력으로 본다.
- 열: 이름 · 부서 · 직급 · 사용자구분(협력업체면 소속업체 `partner_name`) · 재직 구분(재직·휴직·퇴직 배지) · 이메일 · 최종접속일 · 참여 프로젝트 수 · 진행 중 작업 · 지연 작업 ·
  이번 달 실적공수. 휴대폰·전화번호 열은 없다(ERP에서 받는 사원 정보에 개인 연락처가 없다).
- 참여 프로젝트 수·작업 수·공수는 조회자가 볼 수 있는 프로젝트만 센다(7.12절). 계산은 `users.user_list`.
- 이름을 누르면(행을 두 번 누르면) Jump `open_assign`이 06-10을 그 사람으로 거르고 연다.
- 엑셀 다운로드: 이 화면은 프로젝트 행이 아니므로 `check_excel_download`의 프로젝트 목록이 비어 있다(`excel_pjt_field = None`).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from .. import users as ul
from ..uikit import org_basis_cond

KIND_OPTIONS = [{"value": "전체", "label": "전체"}, {"value": "사내", "label": "사내"}, {"value": "협력업체", "label": "협력업체"}]
STATUS_OPTIONS = [{"value": "재직", "label": "재직"}, {"value": "휴직", "label": "휴직"}, {"value": "퇴직", "label": "퇴직"}, {"value": "전체", "label": "전체"}]
COLS = [
    F("user_seq", "사용자", "int", hidden=True), F("dept_seq", "부서", "int", hidden=True),
    F("user_name", "이름", readonly=True, width=90), F("dept_name", "부서", readonly=True, width=130), F("grade_name", "직급", readonly=True, width=70),
    F("kind_name", "사용자구분", readonly=True, width=80), F("partner_name", "소속업체", readonly=True, width=120),
    F("status_name", "재직 구분", readonly=True, width=70), F("email", "이메일", readonly=True, width=170),
    F("last_login_at", "최종접속일", "datetime", readonly=True, width=140),
    F("project_cnt", "참여 프로젝트 수", "int", readonly=True, width=100), F("open_task_cnt", "진행 중 작업", "int", readonly=True, width=90),
    F("delay_task_cnt", "지연 작업", "int", readonly=True, width=80), F("mh_month", "이번 달 실적공수", "qty", readonly=True, width=110),
]


@screen("06-09")
class UserListScreen(PmsScreen):
    module = "rp"
    menu_cd = "USR01"
    in_menu = True
    name = "사용자 리스트"
    kind = "조회"
    buttons = ["query"]
    excel_pjt_field = None
    cond = [F("dept_seq", "부서", "help", help="dept"), org_basis_cond(), F("user_name", "이름"),
            F("user_kind", "사용자구분", "select", options=KIND_OPTIONS, default="전체"),
            F("emp_status", "재직 여부", "select", options=STATUS_OPTIONS, default="재직")]
    jumps = [Jump(id="open_assign", label="사용자 배정현황", target="06-10", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="사용자", key=["user_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_assign")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = ul.user_list(ctx.session, viewer_user_seq=ctx.user.user_seq, dept_seq=cond.get("dept_seq") or None, org_basis=cond.get("org_basis") or "현재",
                            name=cond.get("user_name") or None, kind=cond.get("user_kind") or ul.KIND_ALL, status=cond.get("emp_status") or "재직")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def jump_open_assign(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("user_seq") is None:
            raise Invalid("사용자를 고르십시오.")
        r = rows[0]
        return {"program_id": "06-10", "cond": {"dept_seq": r.get("dept_seq"), "user_name": r.get("user_name")}}
