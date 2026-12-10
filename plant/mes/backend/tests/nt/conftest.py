"""nt 테스트 도우미: 메일은 `LogMailer`로 보고, 시험용 규칙·이메일·환경설정을 쉽게 만든다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.mail import LogMailer

from mes.modules.md.models import MdWorker
from mes.modules.nt import services as nt
from mes.modules.nt.seed.s170_rules import add_nt_rule
from mes.modules.sy.models import SyEnv


@pytest.fixture()
def mailer():
    """보낸 메일을 모으는 `LogMailer`. SMTP는 꺼져 있다(환경설정 기본). 켜려면 `smtp(db, True)`."""
    m = LogMailer()
    nt.set_sender(m)
    yield m
    nt.set_sender(None)
    clock.set_frozen(None)


@pytest.fixture()
def smtp(db):
    def _set(on: bool = True) -> None:
        with db() as s:
            s.scalars(select(SyEnv).where(SyEnv.env_key == "nt.smtp_enabled")).one().env_value = "1" if on else "0"

    return _set


@pytest.fixture()
def give_email(db):
    def _give(worker_seq: int, addr: str | None) -> None:
        with db() as s:
            s.get(MdWorker, worker_seq).email = addr

    return _give


@pytest.fixture()
def rule(db):
    """시험용 규칙(`TST-…`, 시연 규칙과 겹치지 않는다)을 더한다."""

    def _rule(cd: str = "TST-A", **kw):
        kw.setdefault("rule_name", f"시험 {cd}")
        kw.setdefault("title_tpl", "[시험] {n}")
        kw.setdefault("line_tpl", "{n}번 알림 {who}")
        kw.setdefault("link_tpl", "#/s/01-23?n={n}")
        kw.setdefault("param_desc", "{n} 번호, {who} 이름")
        kw.setdefault("screen_yn", True)
        rn = kw.pop("rule_name")
        with db() as s:
            r = add_nt_rule(s, cd, rn, kw.pop("owner_doc", "01"), **kw)
            return r.rule_seq

    return _rule
