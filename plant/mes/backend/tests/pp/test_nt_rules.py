"""03 알림 규칙 seed(7.20절 표 열 개)와 일일 대상 추출 `mt_ext_recv_wait`."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock

from mes.modules.nt.models import NtRule
from mes.modules.nt.services import EXTRACTORS, nt_daily

# 7.20절 표: (규칙코드, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수)
TABLE = [
    ("PP-CALL", "즉시", "긴급", "단독", 0, 1, 1, 1),
    ("PP-CALL-ESC", "즉시", "긴급", "단독", 1, 1, 0, 1),
    ("PP-AUTO-CLOSED", "즉시", "보통", "단독", 0, 1, 1, 0),
    ("PP-FORCE-CLOSED", "즉시", "높음", "단독", 0, 1, 1, 0),
    ("PP-STOP-LONG", "즉시", "보통", "단독", 0, 1, 1, 0),
    ("PP-UNCONFIRMED", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0),
    ("MT-ISSUE-RECV", "즉시", "보통", "단독", 0, 1, 1, 0),
    ("MT-ISSUE-CANCELED", "즉시", "높음", "단독", 1, 1, 1, 1),
    ("MT-HEAT-MISMATCH", "즉시", "높음", "단독", 1, 1, 0, 1),
    ("MT-RECV-WAIT", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0),
]


def test_rules_seeded_as_table(db):  # 03 7.20 규칙 열 개: 시점·중요도·메일·화면·POP·필수가 표 그대로, owner_doc = 03
    from plant_common.codes import code_name

    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "03"))}
        assert set(rules) == {t[0] for t in TABLE}
        for cd, timing, imp, mg, mail, screen, pop, mand in TABLE:
            r = rules[cd]
            assert (code_name(r.timing, session=s), code_name(r.importance, session=s), code_name(r.mail_group, session=s)) == (timing, imp, mg), cd
            assert (int(r.mail_yn), int(r.screen_yn), int(r.pop_yn), int(r.mandatory_yn)) == (mail, screen, pop, mand), cd
            assert r.use_yn and r.line_tpl and r.recipient_desc
        assert rules["MT-RECV-WAIT"].extractor == "mt_ext_recv_wait" and rules["PP-UNCONFIRMED"].extractor == "pp_ext_unconfirmed"
        assert rules["MT-HEAT-MISMATCH"].line_tpl == "{tag_no} 용해번호 불일치 ERP {erp} / 실물 {stamp} / 성적서 {cert}"
        assert rules["MT-ISSUE-RECV"].line_tpl == "{out_no}-{serl} {item_name} {lot_no} {qty}{unit} 출고 — 수령·식별표"
        assert rules["PP-CALL"].line_tpl == "{crew} {term} {call_kind} 호출: {reason} {memo}"
        assert "{out_no}" in rules["MT-ISSUE-CANCELED"].param_desc and "{action}" in rules["MT-ISSUE-CANCELED"].param_desc


def test_extractor_registered():  # `@nt_extractor('MT-RECV-WAIT')`
    import mes.modules.mt.jobs.extractors  # noqa: F401

    assert "MT-RECV-WAIT" in EXTRACTORS and EXTRACTORS["MT-RECV-WAIT"].__name__ == "mt_ext_recv_wait"


def test_recv_wait_extractor_and_daily(erp_call, db, make_user):  # 03 7.20 MT-RECV-WAIT: 수령대기이고 첫 수신 뒤 24시간이 지난 통지만, dedup = 출고번호 + 행
    from mes.modules.mt.models import MtIssue
    from mes.modules.nt.models import NtItem

    from ..mt.util import get_issue, row, send

    u = make_user("t_pc_nt", ["PRODCTL"], plant="P1")
    send(erp_call, db, "TO20260801", [row(1, 1), row(2, 1, lot="TL-LOT-NT2")])
    old, new = get_issue(db, "TO20260801", 1), get_issue(db, "TO20260801", 2)
    now = clock.now()
    with db() as s:
        s.get(MtIssue, old.issue_seq).first_recv_at = now - timedelta(hours=30)
        s.get(MtIssue, new.issue_seq).first_recv_at = now - timedelta(hours=3)
    with db() as s:
        res = nt_daily(now.date(), session=s)
        items = [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "MT-RECV-WAIT"))))]
        mine = [i for i in items if i.recipient_user_seq == u.user_seq]
        assert len(mine) == 1 and "TO20260801-1" in mine[0].message and "수령 대기" in mine[0].message and mine[0].dedup_key == "TO20260801-1"
        assert not any("TO20260801-2" in i.message for i in items)
        again = nt_daily(now.date(), session=s)  # 같은 날 다시 돌려도 중복되지 않는다
        assert len([i for i in s.scalars(select(NtItem).where(NtItem.recipient_user_seq == u.user_seq, NtItem.dedup_key == "TO20260801-1"))]) == 1
    # 수령 확인하면 대상에서 빠진다
    from mes.modules.mt import tag_services as ts

    with db() as s:
        ts.mt_issue_receive(old.issue_seq, worker_seq=1, session=s)
    with db() as s:
        from mes.modules.mt.jobs.extractors import mt_ext_recv_wait
        from plant_common.db.engine import bind_session

        with bind_session(s):
            assert mt_ext_recv_wait(now.date()) == []


def test_recv_wait_hours_setting(erp_call, db, make_user):  # mt.recv_wait_hours를 줄이면 더 빨리 알린다
    from mes.modules.mt.jobs.extractors import mt_ext_recv_wait
    from mes.modules.mt.models import MtIssue
    from mes.modules.sy.models import SyEnv
    from plant_common.db.engine import bind_session

    from ..mt.util import get_issue, row, send

    make_user("t_pc_nt2", ["PRODCTL"], plant="P1")
    send(erp_call, db, "TO20260802", [row(1, 1)])
    i = get_issue(db, "TO20260802")
    with db() as s:
        s.get(MtIssue, i.issue_seq).first_recv_at = clock.now() - timedelta(hours=3)
        with bind_session(s):
            assert mt_ext_recv_wait(clock.today()) == []
        s.scalars(select(SyEnv).where(SyEnv.env_key == "mt.recv_wait_hours")).one().env_value = "2"
        s.flush()
        with bind_session(s):
            out = mt_ext_recv_wait(clock.today())
        assert len(out) == 1 and out[0][2]["hours"] == 3 and out[0][3] == "TO20260802-1"
