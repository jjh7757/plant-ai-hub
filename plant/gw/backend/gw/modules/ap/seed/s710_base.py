"""03 환경설정(`ap.`, 3.2절)·화면 03-01~03-12(2절, 1차만)·화면 예외(8.1절)·기능 권한(8.2절).
03-01~03-10은 `all_staff`, 03-11은 묶음 `SY-ORGFORM`, 03-12는 메뉴 밖 화면(묶음 없음. 03-11의 창이라 `설정` 탭 메뉴에 싣지 않는다).
03-12의 화면 권한은 묶음에 기대지 않고 화면 예외로 결재관리자 `RW`만 준다(8.1절 "화면 권한은 APPRADMIN만 RW"). 03-13(결재통계)은 2차라 넣지 않는다.
8.1절 화면 예외(03-11 SYSADMIN `-`·AUDIT `r`)와 8.2절 기능은 `sy/seed/s900_cross_auth.py`도 넣는다. 같은 값이라 겹쳐도 그대로다."""

from __future__ import annotations

from ...sy.seed.s110_menus import add_program
from ...sy.seed.s120_groups import add_func, grant_except, grant_func
from ...sy.seed.s140_env import add_env
from ...sy.services import code

ORDER = 710
NODE = "결재문서"

ENV = [
    ("ap.submit_comment_default", "상신 의견 기본 문구", "text", "상신합니다. 재가 바랍니다.", "03-05"),
    ("ap.approve_comment_default", "승인 의견 기본 문구", "text", "해당 기안을 승인합니다.", "03-05"),
    ("ap.final_comment_default", "전결 의견 기본 문구", "text", "전결합니다.", "03-05"),
    ("ap.coop_comment_default", "협조 의견 기본 문구", "text", "검토하였습니다.", "03-05"),
    ("ap.list_page_sizes", "목록 한 쪽 건수 고르기", "text", "15,30,50", "03-02 n개씩 보기"),
    ("ap.home_rows", "결재 진행 현황 목록 줄 수", "number", "10", "03-01"),
    ("ap.comment_max_len", "의견·댓글 최대 글자", "number", "1000", "03-04, 03-05"),
    ("ap.hold_aged_biz_days", "오래된 보류 기준(영업일)", "number", "3", "AP.DAILY"),
    ("ap.erp_reply_wait_hours", "완료 뒤 ERP 회신 기다림(시간)", "number", "2", "AP.DAILY"),
    ("ap.expired_draft_keep_days", "만료된 연동 임시저장 문서를 남기는 날", "number", "7", "7.1절"),
    ("ap.print_block_grade", "인쇄를 막는 등급", "code:통제기술", "통제기술", "7.8절"),
    ("ap.screen_watermark_grade", "화면 워터마크를 넣는 등급", "code:대외비", "대외비", "7.8절"),
    ("ap.map_depth", "문서연동맵 단계", "number", "2", "03-07"),
    ("ap.recv_dept_include_sub", "부서 수신을 아래 부서까지 펼침", "check", "0", "7.3절 완료 때"),
]

# (화면 ID, 이름, 묶음, 종류, all_staff, 주소(api_prefix 또는 약칭), 화면 앱 경로). 사원 화면의 주소는 03 9.3절의 `/api/v1/gw/` 아래 꼴(2026-12-09 API 묶음에서 맞춤)
PROGRAMS = [
    ("03-01", "결재 진행 현황", None, "조회", True, "ap/home", "/approval"),
    ("03-02", "결재함", None, "조회", True, "ap/boxes", "/approval/box/결재할문서"),
    ("03-03", "새 결재 작성", None, "입력", True, "ap/drafts", "/approval/compose"),
    ("03-04", "문서 보기", None, "조회", True, "ap/docs", "/approval/docs"),
    ("03-05", "처리 의견 창", None, "처리", True, "ap/docs/{doc_id}/actions", "/approval/docs/opinion"),
    ("03-06", "열람이력", None, "조회", True, "ap/docs/{doc_id}/view-log", "/approval/docs/view-log"),
    ("03-07", "문서연동맵", None, "조회", True, "ap/docs/{doc_id}/map", "/approval/docs/map"),
    ("03-08", "인쇄", None, "처리", True, "ap/docs/{doc_id}/print", "/approval/docs/print"),
    ("03-09", "참조문서 고르기", None, "조회", True, "ap/ref-candidates", "/approval/compose/refs"),
    ("03-10", "개인문서함", None, "설정", True, "ap/folders", "/approval/settings/folders"),
    ("03-11", "결재진행조회", "SY-ORGFORM", "조회", False, "ap", None),
    ("03-12", "결재선 변경", None, "처리", False, "ap", None),  # 메뉴 밖 화면: 03-11의 [결재선 변경]이 여는 창이다(개요 2.1절 "메뉴 밖에서 여는 화면", 03 2절)
]

FUNCS = [
    ("AP.LINE.CHANGE", "진행 문서의 결재선 사람 바꾸기", "03-12", ["APPRADMIN"]),
    ("AP.PROGRESS.EXPORT", "결재진행조회 엑셀", "03-11", ["APPRADMIN"]),
]


def run(s):
    for i, (key, name, typ, value, desc) in enumerate(ENV, start=1):
        if typ.startswith("code:"):
            typ, value = "code", code("1508", value, session=s)
        add_env(s, NODE, key, name, typ, value, description=desc, owner_doc="03", sort_order=i)
    for pid, name, menu, kind, all_staff, module, route in PROGRAMS:
        add_program(s, pid, name, menu, kind, all_staff=all_staff, owner_doc="03", route=route,
                    module=None if all_staff else module, api_prefix=module if all_staff else None)
    grant_except(s, "03-12", "RW", group_cd="APPRADMIN")  # 메뉴 밖이라 묶음 권한이 없다: 결재관리자만(기능 `AP.LINE.CHANGE`와 처리 안의 `in_group`이 다시 본다)
    grant_except(s, "03-11", "-", group_cd="SYSADMIN")
    grant_except(s, "03-11", "r", group_cd="AUDIT")
    for cd, name, pid, groups in FUNCS:
        add_func(s, cd, name, "03", program_id=pid)
        for g in groups:
            grant_func(s, g, cd)
