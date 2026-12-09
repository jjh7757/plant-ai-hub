"""01 몫 예약 작업: `SY.ATTACH.FETCH`·`MD.DOC.EFFECTIVE`·`SY.ATTACH.PURGE` (MES 01 4.8절, 7.10·7.11절)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from plant_common import clock

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.sy import attach_services as att
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyAttachFile, SyAttachGroup, SyJobRun


def _run(db, seq):
    with db() as s:
        r = s.get(SyJobRun, seq)
        s.expunge(r)
        return r


def test_registered():  # 4.8절 01 몫 작업이 모두 @job으로 이어져 있다
    for t in ("SY.ATTACH.FETCH", "MD.DOC.EFFECTIVE", "SY.ATTACH.PURGE", "SY.MD.CHECK"):
        assert t in JOBS


def test_doc_effective_job(db, monkeypatch):  # 4.8 MD.DOC.EFFECTIVE: doc_effective_due를 부른다
    import mes.modules.md.jobs.doc_jobs as dj

    called = {}
    monkeypatch.setattr(dj, "doc_effective_due", lambda d, **kw: called.setdefault("d", d) and [("작업표준서", 5), ("도면", 2)])
    r = _run(db, run_task_now("MD.DOC.EFFECTIVE"))
    assert r.processed_count == 2 and called["d"] == clock.today()


def test_attach_fetch_job_failure_notifies(db, make_user, monkeypatch):  # 4.8 SY.ATTACH.FETCH: 실패가 있으면 IF-FAILED
    import mes.modules.sy.jobs.attach_jobs as aj

    u = make_user("tafetch", ["PRODCTL"])
    monkeypatch.setattr(aj, "attach_fetch_pending", lambda **kw: {"done": 1, "failed": 1, "retry": 0, "waiting": 2})
    r = _run(db, run_task_now("SY.ATTACH.FETCH"))
    assert r.processed_count == 1 and r.error_count == 1
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-FAILED")).one()
        assert s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == u.user_seq)).first()
    monkeypatch.setattr(aj, "attach_fetch_pending", lambda **kw: {"done": 0, "failed": 0, "retry": 1, "waiting": 0})
    assert _run(db, run_task_now("SY.ATTACH.FETCH")).error_count == 0


def test_attach_purge_only_expired_deleted(app, db):  # 7.11 삭제·보존: 삭제 표시 + 보존 기한 지난 파일만 실제로 지운다
    root = Path(app.state.settings.attach_dir)
    with db() as s:
        gseq, _ = att.attach_put(None, [("a.txt", b"aaa"), ("b.txt", b"bbb"), ("c.txt", b"ccc")], "사내", "자사", "01", "t", None,
                                 session=s)
        att.attach_delete(gseq, 1, "잘못", session=s)
        att.attach_delete(gseq, 2, "잘못", session=s)
        keys = {f.serl: f.storage_key for f in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == gseq))}
    assert all((root / k).is_file() for k in keys.values())
    r = _run(db, run_task_now("SY.ATTACH.PURGE"))  # 보존 기한 전: 아무것도 지우지 않는다
    assert (root / keys[1]).is_file()
    with db() as s:
        s.get(SyAttachGroup, gseq).retain_until = clock.today() - timedelta(days=1)
    r = _run(db, run_task_now("SY.ATTACH.PURGE"))
    assert r.processed_count == 2
    assert not (root / keys[1]).is_file() and not (root / keys[2]).is_file() and (root / keys[3]).is_file()  # 삭제 표시 안 한 파일은 남는다
    assert _run(db, run_task_now("SY.ATTACH.PURGE")).processed_count == 0
