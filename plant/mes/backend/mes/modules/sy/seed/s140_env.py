"""환경설정 항목 (MES 01 3.4절, 01의 노드 전부).

값 형식 `check`는 `1`/`0`, `code`는 코드값 7자리, `secret`은 비워 둔다(설치 때 화면에서 넣는다).
다른 문서는 자기 노드(`현장공정`, `POP실적·자재`, `용접`, `현장검사`, `추적·데이터북`)와 키 머리(`wo.` …)로 `add_env`를 부른다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyEnv
from .s100_codes import _set, seed_helper

ORDER = 140

# 회사 표시 이름은 이 한 곳에서만 정한다. 실제 회사 이름이 아니라 ERP seed와 같은 가칭이다(구현 공통 지시 4절 8).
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
    g = lambda n: code("1511", n, session=s)  # noqa: E731
    return [
        ("운영공통", "sy.company_name", "회사 표시 이름", "text", COMPANY_NAME, "화면 머리와 워터마크"),
        ("운영공통", "sy.base_url", "사이트 주소", "text", "", "알림 바로가기 링크 앞부분(설치 때)"),
        ("POP", "pop.idle_logout_min", "자동 로그아웃(분)", "number", "5", "개요 3.3절"),
        ("POP", "pop.pin_len", "PIN 자리수", "number", "6", "7.5절"),
        ("POP", "pop.pin_fail_limit", "PIN 실패 허용 횟수", "number", "5", "넘으면 PIN 잠김"),
        ("POP", "pop.pin_reuse_limit", "최근 PIN 재사용 제한", "number", "3", ""),
        ("POP", "pop.allow_other_crew", "다른 작업반 작업자 로그인 허용", "check", "1", "확인 창을 거쳐 허용(7.5절)"),
        ("POP", "pop.enroll_code_valid_min", "단말 등록 코드 유효(분)", "number", "30", ""),
        ("POP", "pop.term_key_valid_days", "단말 키 유효(일)", "number", "365", ""),
        ("POP", "pop.ip_check", "단말 IP 대역 확인", "check", "0", "켜면 단말의 IP 대역도 본다(7.4절)"),
        ("문서", "doc.watermark_fmt", "워터마크 문구", "text", "{회사} {사번} {성명} {일시} {단말}", "7.10절"),
        ("문서", "doc.default_max_grade", "내부 직원 기본 열람 상한", "code", g("대외비"), "1511. 데이터 권한 행이 없을 때"),
        ("문서", "doc.ext_max_grade", "외부직원 열람 상한", "code", g("사내"), "1511. 개요 8절"),
        ("문서", "doc.render_dpi", "쪽 이미지 해상도", "number", "150", "뷰어"),
        ("첨부", "att.retain_years", "기본 보존 기간(년)", "number", "10", "개요 5.6절"),
        ("첨부", "att.block_download_grade", "내려받기를 막는 등급", "code", g("대외비"), "1511. 이 등급 이상은 화면 보기만"),
        ("첨부", "att.max_file_mb", "파일 하나 최대 크기(MB)", "number", "200", "디지털 방사선 영상을 담을 크기"),
        ("첨부", "att.allowed_ext", "허용 확장자", "text", "pdf,png,jpg,tif,dcm,xlsx,docx,csv,txt", ""),
        ("알림", "nt.prereq_wait_min", "일일 알림의 선행 작업 대기(분)", "number", "30", "7.14절"),
        ("알림", "nt.smtp_enabled", "메일 발송 사용", "check", "0", "끄면 메일은 `기록만`(7.12절)"),
        ("알림", "nt.smtp_host", "SMTP 서버", "text", "", "SMTP 설정"),
        ("알림", "nt.smtp_user", "SMTP 사용자", "text", "", "SMTP 설정"),
        ("알림", "nt.smtp_password", "SMTP 비밀번호", "secret", "", "SMTP 설정. 가려 보인다"),
        ("알림", "nt.mail_from", "보내는 주소", "text", "", "SMTP 설정"),
        ("연동", "if.erp_base_url", "ERP 연동 주소", "text", "", "`/if/v1/erp/…`의 앞부분(설치 때)"),
        ("연동", "if.retry_max", "재시도 최대 횟수", "number", "6", "ERP 01 3.6절과 같은 값"),
        ("연동", "if.retry_first_min", "첫 재시도 간격(분)", "number", "1", ""),
        ("연동", "if.sig_skew_sec", "서명 허용 시각 차(초)", "number", "300", "연동 계약 6절"),
        ("연동", "if.body_log_mode", "대외비 이상 본문 기록 방식", "text", "요약", "요약·전체(7.13절)"),
        ("연동", "if.md_missing_hours", "기준정보 미수신 경고(시간)", "number", "26", "ERP 매일 송신 02:20 + 여유"),
        ("연동", "if.hold_aged_hours", "오래된 보류 경고(시간)", "number", "24", ""),
        ("기록 보관", "log.login_years", "로그인·POP 로그인 기록 보관(년)", "number", "2", ""),
        ("기록 보관", "log.prog_use_years", "프로그램 사용 기록 보관(년)", "number", "2", ""),
        ("기록 보관", "log.audit_years", "계정·권한·데이터 변경 기록 보관(년)", "number", "5", ""),
        ("기록 보관", "log.doc_view_years", "문서 열람 기록 보관(년)", "number", "10", "첨부 보존 기간과 같게"),
        ("기록 보관", "log.if_years", "연동 기록 보관(년)", "number", "1", ""),
        ("기록 보관", "log.payload_days", "성공한 대기열 본문 보관(일)", "number", "30", ""),
        ("기록 보관", "log.nt_years", "알림·메일 기록 보관(년)", "number", "1", ""),
    ]


def run(s):
    for i, (node, key, name, vt, val, desc) in enumerate(items(s), start=1):
        add_env(s, node, key, name, vt, val, description=desc, sort_order=i)
