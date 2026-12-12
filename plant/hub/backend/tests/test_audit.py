"""감사 기록: 해시 사슬과 변조 감지, 매시 앵커, 무결성 검사 (AI 01 6절)."""

import json

import pytest
from sqlalchemy import delete, select, text

from plant_common.codes import code
from plant_common.jobs import run_task_now

from hub import cli
from hub.modules.au import services as au
from hub.modules.au.models import AuAnchor, AuEvent
from hub.modules.op.models import OpBackupRun
from hub.modules.sy.models import SyJobRun


def fill(n=6):
    for i in range(n):
        au.record("설정변경", actor_kind=au.HUB, actor_id="t", target=f"키{i}", args={"i": i}, detail={"i": i})


def check(db, **kw):
    with db() as s:
        return au.verify(s, **kw)


def test_chain_links_and_verifies(db):
    fill()
    with db() as s:
        rows = list(s.scalars(select(AuEvent).order_by(AuEvent.seq)))
    assert [r.seq for r in rows] == list(range(1, 7)) and rows[0].prev_hash == au.GENESIS
    assert all(b.prev_hash == a.row_hash for a, b in zip(rows, rows[1:]))
    assert rows[0].args_hash and "i" not in (rows[0].args_hash or "")  # 인자는 해시만
    r = check(db)
    assert r.ok and r.checked == 6


def test_unknown_event_name_rejected():
    with pytest.raises(ValueError):
        au.record("마음대로", actor_kind=au.HUB)


def test_tampered_row_detected(db):
    fill()
    with db() as s:
        s.execute(text("UPDATE au_event SET result = '실패' WHERE seq = 3"))
    r = check(db)
    assert not r.ok and r.problems[0]["seq"] == 3 and "내용이 바뀌었" in r.problems[0]["reason"]


def test_deleted_middle_row_detected(db):
    fill()
    with db() as s:
        s.execute(delete(AuEvent).where(AuEvent.seq == 4))
    r = check(db)
    assert not r.ok and any("없습니다" in p["reason"] for p in r.problems)


def test_truncated_tail_detected_by_anchor(db):
    fill()
    with db() as s:
        a = au.make_anchor(s)  # 사건 6까지 + 사건 7(앵커)
    with db() as s:
        s.execute(delete(AuEvent).where(AuEvent.seq >= a.last_event_seq))
    r = check(db)
    assert not r.ok and any("꼬리" in p["reason"] for p in r.problems)


def _external(db, anchors):
    from plant_common import clock

    with db() as s:
        s.add(OpBackupRun(run_id=f"anchor-{len(anchors)}", kind=code("1042", "앵커"), target="hub",
                          result=code("1028", "성공"), anchors=json.dumps(anchors), received_at=clock.now()))


def test_full_recompute_detected_by_backup_zone_copy(db):
    fill()
    with db() as s:
        a = au.make_anchor(s)
        copy = [{"anchor_seq": a.anchor_seq, "last_event_seq": a.last_event_seq, "hash": a.last_hash}]
    _external(db, copy)
    assert check(db).ok and check(db).external_checked == 1
    # 공격자가 3번 줄을 고치고 그 뒤 사슬과 허브의 앵커까지 통째로 다시 계산한다
    with db() as s:
        rows = list(s.scalars(select(AuEvent).order_by(AuEvent.seq)))
        prev = au.GENESIS
        for ev in rows:
            if ev.seq == 3:
                ev.detail = json.dumps({"i": 99})
            ev.prev_hash = prev
            ev.row_hash = au.compute_hash(prev, au.row_fields(ev))
            prev = ev.row_hash
        for anc in s.scalars(select(AuAnchor)):
            anc.last_hash = next(e.row_hash for e in rows if e.seq == anc.last_event_seq)
    r = check(db)
    assert not r.ok and any("백업 구역" in p["reason"] for p in r.problems)


def test_verify_from_date_joins_previous_hash(db):
    from datetime import timedelta

    from plant_common import clock

    t0 = clock.now()
    with clock.freeze(t0 - timedelta(days=3)):
        fill(3)
    with clock.freeze(t0):
        fill(3)
    assert check(db, from_at=t0 - timedelta(hours=1)).checked == 3
    with db() as s:
        s.execute(text("UPDATE au_event SET row_hash = (CASE substr(row_hash, 1, 1) WHEN 'f' THEN '0' ELSE 'f' END) || substr(row_hash, 2) WHERE seq = 3"))
    r = check(db, from_at=t0 - timedelta(hours=1))
    assert not r.ok  # 앞 구간의 마지막 줄과 이어지지 않는다


def test_anchor_and_verify_jobs(db):
    fill(2)
    seq = run_task_now("AU.ANCHOR")
    with db() as s:
        assert s.get(SyJobRun, seq).hub_result == "성공"
        assert s.scalars(select(AuAnchor)).one().last_event_seq == 2
        assert s.scalars(select(AuEvent).where(AuEvent.event == "앵커")).one().seq == 3
    seq = run_task_now("AU.VERIFY")
    with db() as s:
        assert s.get(SyJobRun, seq).hub_result == "성공"
        assert s.scalars(select(AuEvent).where(AuEvent.event == "무결성검사")).one().result == "통과"


def test_uncollected_anchor_warns(db):
    from datetime import timedelta

    from plant_common import clock

    fill(1)
    with clock.freeze(clock.now() - timedelta(hours=2)):
        with db() as s:
            au.make_anchor(s)
    r = check(db)
    assert r.ok and any("가져가지 않았" in w for w in r.warnings)


def test_cli_audit_verify(app, db, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    fill(3)
    assert cli.main(["audit", "verify"]) == 0
    assert "통과" in capsys.readouterr().out
    with db() as s:
        s.execute(text("UPDATE au_event SET target = '고침' WHERE seq = 2"))
    assert cli.main(["audit", "verify"]) == 1
    out = capsys.readouterr().out
    assert "실패" in out and "순번 2" in out


def test_align_hourly(app, db):
    from datetime import datetime

    from hub.modules.sy.models import SyJob

    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "AU.ANCHOR")).one()
        j.next_run_at = datetime(2027, 1, 19, 10, 0, 37)
    cli.align_hourly(datetime(2027, 1, 19, 9, 0, 37))
    with db() as s:
        assert s.scalars(select(SyJob).where(SyJob.task_name == "AU.ANCHOR")).one().next_run_at == datetime(2027, 1, 19, 10, 0)


def test_startup_records_toml_hash(app, db):
    # 01 4.3절: 시작 때 hub.toml의 해시를 설정변경(행위자 허브)으로 남긴다
    from hub.config import load_toml

    toml, digest = load_toml()
    settings = app.state.settings
    settings.toml, settings.toml_hash = toml, digest
    cli.record_startup(settings)
    with db() as s:
        ev = s.scalars(select(AuEvent).where(AuEvent.event == "설정변경")).one()
    assert ev.actor_kind == au.HUB and json.loads(ev.detail)["toml_sha256"] == digest and len(digest) == 64
