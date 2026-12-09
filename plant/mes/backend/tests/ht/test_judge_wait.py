"""`HT-JUDGE-WAIT` 일일 대상 추출(04 7.17절): `판정대기`로 `ht.judge_wait_hours`가 지난 차지를 용접관리·품질책임자에게. 경과는 받은 기준일로 잰다."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.db.engine import bind_session

from mes.modules.ht.jobs.judge_wait import ht_ext_judge_wait
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.nt.services import nt_daily
from mes.modules.sy.models import SyEnv

from .helpers import fake_open, plan_charge, ready_for_judge, scene


def _waiting(db, monkeypatch, tag: str, wo_result: int):
    with db() as s:
        sc = scene(s, tag)
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: wo_result})
        ready_for_judge(s, sc, ch, by_user=7)  # 판독 저장 시각 2027-01-19 10:10
        return ch.charge_no, ch.charge_seq


def test_extract_uses_base_date_not_clock(db, monkeypatch, make_user):  # 기준일이 오늘이 아니면 그날 끝 시각으로 경과를 잰다
    eng, qa = make_user("t_jw_eng", ["WELDENG"], plant="P1"), make_user("t_jw_qa", ["QAMGR"], plant="P1")
    no, seq = _waiting(db, monkeypatch, "W1", 9201)
    with db() as s:
        with bind_session(s):
            assert ht_ext_judge_wait(date(2027, 1, 19)) == []  # 그날 23:59:59 − 10:10 = 13시간 < 24
            out = [x for x in ht_ext_judge_wait(date(2027, 1, 20)) if x[3] == no]  # 37시간
        assert len(out) == 1
        recips, key, vals, dedup, _imp, _merge = out[0]
        assert {u for _, u in recips} >= {eng.user_seq, qa.user_seq}
        assert key["ref_table"] == "ht_charge" and key["ref_seq"] == seq and vals == {"charge_no": no, "hours": 37} and dedup == no
        s.scalars(select(SyEnv).where(SyEnv.env_key == "ht.judge_wait_hours")).one().env_value = "12"
        s.flush()
        with bind_session(s):
            assert [x[2]["hours"] for x in ht_ext_judge_wait(date(2027, 1, 19)) if x[3] == no] == [13]  # 설정을 줄이면 더 빨리 알린다


def test_daily_puts_notes_once(db, monkeypatch, make_user):  # 일일 알림: 수신자에게 한 건씩, 같은 날 다시 돌려도 중복되지 않는다. 판정하면 대상에서 빠진다
    from mes.modules.ht import charge_services as cs

    eng = make_user("t_jw_eng2", ["WELDENG"], plant="P1")
    no, seq = _waiting(db, monkeypatch, "W2", 9202)
    with db() as s:
        nt_daily(date(2027, 1, 20), session=s)
        nt_daily(date(2027, 1, 20), session=s)
        rule = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "HT-JUDGE-WAIT"))
        mine = [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule, NtItem.recipient_user_seq == eng.user_seq)) if i.dedup_key == no]
        assert len(mine) == 1 and no in mine[0].message and "37" in mine[0].message
        cs.charge_judge(seq, "합격", by_user=8, session=s)
        with bind_session(s):
            assert [x for x in ht_ext_judge_wait(date(2027, 1, 21)) if x[3] == no] == []
