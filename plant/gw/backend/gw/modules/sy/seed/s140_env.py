"""환경설정 항목 (그룹웨어 01 3.4절, 01의 노드 전부).

값 형식: 체크 `check`(`1`/`0`), 숫자 `number`, 글 `text`, 코드 `code`(코드값 7자리), 비밀 `secret`(암호화해 저장, 변경 기록에 값이 남지 않는다).
설계서의 `선택(요약·전체)`은 형식 목록에 없어 `text`로 둔다(값 `요약`·`전체`).
다른 문서는 자기 노드(`양식·결재선` `fm.`·`al.`, `결재문서` `ap.`, `ERP 연동` `ex.`)로 `add_env`를 부른다.
"""

from __future__ import annotations

import os

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyEnv
from .s100_codes import _set, seed_helper

ORDER = 140

# 회사 표시 이름은 이 한 곳에서만 정한다. 실제 회사 이름이 아니라 ERP seed와 같은 가칭이다.
COMPANY_NAME = "(가칭) 발전기자재 주식회사"


@seed_helper
def add_env(s, node: str, key: str, name: str, value_type: str, value: str | None, *, description: str = "",
            owner_doc: str = "01", sort_order: int | None = None) -> SyEnv:
    """환경설정 항목 한 줄. `value_type` `check`·`number`·`text`·`code`·`time`·`secret`.
    이미 있으면 이름·형식·설명만 고치고 값은 그대로 둔다(화면에서 바꾼 값을 seed가 덮지 않게)."""
    e = s.scalars(select(SyEnv).where(SyEnv.env_key == key)).first()
    if e is None:
        e = SyEnv(env_key=key, env_value=value or "")
        s.add(e)
    _set(e, env_node=node, env_name=name, value_type=value_type, description=description or "", owner_doc=owner_doc,
         sort_order=sort_order or 0)
    s.flush()
    return e


def items(s) -> list[tuple[str, str, str, str, str, str]]:
    g = lambda n: code("1508", n, session=s)  # noqa: E731
    return [
        ("운영공통", "sy.company_name", "회사 표시 이름", "text", COMPANY_NAME, "화면 머리, 메일 머리"),
        # 설치 때의 초기값은 환경 변수 `GW_BASE_URL`(예: 한 PC 시연 `http://localhost:8400`). 그 뒤에는 환경설정 화면에서 바꾼다.
        ("운영공통", "sy.base_url", "사이트 주소", "text", (os.environ.get("GW_BASE_URL") or "").strip() or "https://gw.example.local",
         "알림 링크·ERP 결재상신 작성 화면 주소의 앞부분"),
        ("운영공통", "sy.doc_retain_years", "결재 문서 보존 기간(년)", "number", "10", "01-25. 03이 완료 문서의 보존 기한을 매긴다"),
        ("계정", "acct.auto_create", "사원 수신 때 계정 자동 생성", "check", "1", "7.4절"),
        ("계정", "acct.setup_link_valid_min", "비밀번호 설정 링크 유효(분)", "number", "30", "한 번 쓰면 무효"),
        ("계정", "acct.setup_link_daily_limit", "설정 링크 하루 요청 한도(사람별)", "number", "3", "메일 폭주와 사번 넘겨짚기 막기"),
        ("계정", "acct.login_next_prefixes", "로그인 뒤 돌아갈 수 있는 경로 머리", "text",
         "/dashboard,/org,/approval/,/approval/compose/erp/,/settings/,/me", "7.3절"),
        ("조직도", "og.root_name", "트리 맨 위 이름", "text", "전사", ""),
        ("조직도", "og.show_external", "외부직원 표시", "check", "1", "끄면 조직도·검색에서 외부직원을 숨긴다"),
        ("조직도", "og.missing_hours", "조직 미수신 경고(시간)", "number", "26", "ERP 매일 송신 02:00 + 여유"),
        ("조직도", "og.page_size", "사원목록 한 쪽 건수", "number", "50", ""),
        ("대시보드", "db.widget_rows", "전자결재 위젯 줄 수", "number", "5", ""),
        ("대시보드", "db.count_refresh_sec", "건수 다시 읽기(초)", "number", "60", "창이 열려 있을 때"),
        ("첨부", "att.retain_years", "기본 보존 기간(년)", "number", "10", "7.11절. 결재 문서와 같게 둔다"),
        ("첨부", "att.block_download_grade", "내려받기를 막는 등급", "code", g("대외비"), "1508. 이 등급 이상은 화면 보기만"),
        ("첨부", "att.max_file_mb", "파일 하나 최대 크기(MB)", "number", "100", ""),
        ("첨부", "att.allowed_ext", "허용 확장자", "text", "pdf,png,jpg,jpeg,xlsx,xls,docx,doc,pptx,hwp,hwpx,csv,txt",
         "실행 파일·압축 파일은 받지 않는다"),
        ("알림", "nt.smtp_enabled", "메일 발송 사용", "check", "0", "끄면 메일은 `기록만`(7.12절)"),
        ("알림", "nt.smtp_host", "SMTP 서버", "text", "", "SMTP 설정"),
        ("알림", "nt.smtp_user", "SMTP 사용자", "text", "", "SMTP 설정"),
        ("알림", "nt.smtp_password", "SMTP 비밀번호", "secret", "", "SMTP 설정. 가려 보인다"),
        ("알림", "nt.mail_from", "보내는 주소", "text", "", "SMTP 설정"),
        ("알림", "nt.remind_biz_days", "리마인더 첫 기준(영업일)", "number", "2", "결재대기가 이 영업일을 넘으면 다시 알린다"),
        ("알림", "nt.remind_interval_biz_days", "리마인더 간격(영업일)", "number", "1", ""),
        ("알림", "nt.remind_max", "리마인더 최대 횟수", "number", "3", "다 쓰면 결재관리자에게 한 번 알린다"),
        ("알림", "nt.prereq_wait_min", "일일 알림의 선행 작업 대기(분)", "number", "30", "4.7절"),
        ("알림", "nt.inbox_hide_read_days", "읽은 알림을 알림함에서 숨기는 날", "number", "30", "기록은 남는다"),
        ("연동", "if.erp_base_url", "ERP 연동 주소", "text", "", "`gw-to-erp` 계정의 상대주소와 같은 값(설치 때)"),
        ("연동", "if.retry_max", "재시도 최대 횟수", "number", "6", "ERP 01 3.6절과 같은 값"),
        ("연동", "if.retry_first_min", "첫 재시도 간격(분)", "number", "1", ""),
        ("연동", "if.sig_skew_sec", "서명 허용 시각 차(초)", "number", "300", "연동 계약 6절"),
        ("연동", "if.http_timeout_sec", "송신 시간 초과(초)", "number", "30", ""),
        ("연동", "if.body_log_mode", "대외비 이상 본문 기록 방식", "text", "요약", "요약·전체(7.13절)"),
        ("연동", "if.hold_aged_hours", "오래된 보류 경고(시간)", "number", "24", ""),
        ("연동", "if.key_valid_days", "인증키 기본 유효(일)", "number", "365", "발급 때 유효종료일 기본값"),
        ("연동", "if.key_expire_warn_days", "인증키 만료 예고(일)", "number", "30", "`IF-KEY-EXPIRE`"),
        ("연동", "if.key_overlap_max_min", "재발급 때 옛 키를 함께 받는 최대 시간(분)", "number", "60", "7.14절"),
    ]


def run(s):
    for i, (node, key, name, vt, val, desc) in enumerate(items(s), start=1):
        add_env(s, node, key, name, vt, val, description=desc, sort_order=i)
