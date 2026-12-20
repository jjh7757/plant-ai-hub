"""바로가기(3.6절), 연동 계정(3.7절), 보관 기간(3.8절).

- 연동 계정은 인증키 없이 넣는다(`key_status` `없음`). 키는 설치 때 발급·입력한다(01-19, 7.14절).
- 보관 기간의 `날짜 칸`은 담당 문서의 기록 테이블 칸이다(02~04 테이블이 만들어진 칸 이름).
- 보관 기간 단위: 설계서의 "1년 / 최소 6개월"처럼 기본과 최소의 단위가 다르면 작은 단위(월·일)로 맞춘다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
import os

from plant_common.codes import code

from ...ifm.models import IfAccount
from ..models import SyRetention, SyShortcut
from .s100_codes import _set, seed_helper

ORDER = 170

def _link(env_name: str, default: str) -> str:
    """바로가기 주소의 설치 초기값. 환경 변수(`GW_ERP_URL`·`GW_PMS_URL`·`GW_MES_URL`)가 있으면 그것, 없으면 견본 주소."""
    return (os.environ.get(env_name) or "").strip() or default


SHORTCUTS = [  # (구분, 버튼 이름, 주소, 순서) — 3.6절. (2차) `경비처리`는 넣지 않는다
    ("시스템", "ERP", _link("GW_ERP_URL", "https://erp.example.local/"), 1),
    ("시스템", "PMS", _link("GW_PMS_URL", "https://pms.example.local/"), 2),
    ("시스템", "MES", _link("GW_MES_URL", "https://mes.example.local/"), 3),
]

IF_ACCOUNTS = [  # (방향, 계정ID, 허용 인터페이스) — 3.7절
    ("받음", "erp-to-gw", "IF-GW-01,IF-GW-02,IF-GW-04,IF-GW-05"),
    ("보냄", "gw-to-erp", "IF-GW-03"),
]

# AI 허브(AI 02 1절): 읽기(운영 요약·계정 상태)와 실행(승인된 잠금 해제·설정 링크 재설정)을 계정으로 나눈다. (방향, 계정ID, 허용 인터페이스)
HUB_ACCOUNTS = [
    ("받음", "hub-to-gw", "IF-AI-01,IF-AI-02,IF-AI-04"),
    ("받음", "hubx-to-gw", "IF-AI-11,IF-AI-12"),
]

# (보관대상(1528), 테이블, 날짜 칸, 담당 문서, 기본값, 단위, 최소, 정리방식(1529))  — 값 없음 = 정리 안 함
RETENTION = [
    ("로그인 기록", "sy_login_log", "login_at", "01", 2, "년", 1, "행 삭제"),
    ("프로그램 사용 기록", "sy_prog_use_log", "used_at", "01", 2, "년", 1, "행 삭제"),
    ("계정 변경 기록", "sy_account_change_log", "work_at", "01", 5, "년", 3, "행 삭제"),
    ("권한 변경 기록", "sy_auth_change_log", "work_at", "01", 5, "년", 3, "행 삭제"),
    ("데이터 변경 기록", "sy_data_change_log", "created_at", "01", 5, "년", 3, "행 삭제"),
    ("첨부 열람 기록", "sy_attach_view_log", "viewed_at", "01", 10, "년", 10, "행 삭제"),
    ("연동 기록", "if_log", "started_at", "01", 1, "년", 1, "행 삭제"),  # 04가 ex_draft_reject를 같은 대상으로 더한다
    ("연동 대기열 본문", "if_outbox", "done_at", "01", 30, "일", 7, "본문 비움"),
    ("알림·메일 기록", "nt_item,nt_mail", "created_at", "01", 12, "월", 6, "행 삭제"),
    ("결재 처리 이력", "ap_action_log", "acted_at", "03", None, "년", None, "정리 안 함"),
    ("문서 열람 이력", "ap_view_log,ap_print_log", "viewed_at", "03", 10, "년", 10, "행 삭제"),
    ("첨부 파일", "sy_attach_file", "retain_until", "01", None, "년", None, "파일 삭제"),
    ("직인 사용 기록", "fm_seal_use_log", "used_at", "02", None, "년", None, "정리 안 함"),
    ("작성 화면 열기 기록", "ex_open_log", "opened_at", "04", 2, "년", 1, "행 삭제"),
]


@seed_helper
def add_shortcut(s, kind: str, label: str, url: str, sort_order: int, *, new_tab: bool = True) -> SyShortcut:
    """바로가기 한 줄. 같은 (구분, 버튼 이름)이 있으면 고친다."""
    k = code("1527", kind, session=s)
    r = s.scalars(select(SyShortcut).where(SyShortcut.kind == k, SyShortcut.label == label)).first()
    if r is None:
        r = SyShortcut(kind=k, label=label, use_yn=True)
        s.add(r)
    _set(r, url=url, sort_order=sort_order, new_tab_yn=new_tab)
    s.flush()
    return r


@seed_helper
def add_retention(s, target: str, table_name: str, date_column: str, owner_doc: str, keep_value: int | None,
                  keep_unit: str, min_value: int | None, purge_kind: str) -> SyRetention:
    """보관 기간 한 줄(1528 이름). 02~04는 자기 기록 테이블을 같은 표에 더한다. 있으면 기간은 그대로 두고 칸 이름만 맞춘다."""
    t = code("1528", target, session=s)
    r = s.scalars(select(SyRetention).where(SyRetention.target_cd == t)).first()
    if r is None:
        r = SyRetention(target_cd=t, keep_value=keep_value, keep_unit=keep_unit, min_value=min_value)
        s.add(r)
    _set(r, table_name=table_name, date_column=date_column, owner_doc=owner_doc, purge_kind=code("1529", purge_kind, session=s))
    s.flush()
    return r


@seed_helper
def add_if_account(s, direction: str, account_id: str, allowed_if: str, *, base_url: str | None = None,
                   peer: str = "ERP") -> IfAccount:
    """연동 계정 한 줄(키 없음). 있으면 그대로 둔다. `peer`는 상대시스템(1516 이름)."""
    a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first()
    if a is None:
        today = clock.today()
        a = IfAccount(peer_system=code("1516", peer, session=s), direction=code("1515", direction, session=s),
                      account_id=account_id, key_status="없음", allowed_if=allowed_if, base_url=base_url,
                      valid_from=today, valid_to=today + timedelta(days=365), use_yn=True)
        s.add(a)
        s.flush()
    return a


def run(s):
    for kind, label, url, order in SHORTCUTS:
        add_shortcut(s, kind, label, url, order)
    for direction, acct, allowed in IF_ACCOUNTS:
        add_if_account(s, direction, acct, allowed)
    for direction, acct, allowed in HUB_ACCOUNTS:
        add_if_account(s, direction, acct, allowed, peer="허브")
    for target, table, col, doc, keep, unit, mn, purge in RETENTION:
        add_retention(s, target, table, col, doc, keep, unit, mn, purge)
