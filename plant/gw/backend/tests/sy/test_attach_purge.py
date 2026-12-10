"""첨부 정리 작업 `SY.ATTACH.PURGE` (01 4.7절, 7.11절 `삭제`, 12절 "첨부 정리의 경계")."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_job

from gw import core
from gw.modules.sy import attach_services as at
from gw.modules.sy.models import SyAttachFile, SyAttachGroup, SyJob, SyJobRun, SyRetention


def _put(name="a.pdf", data=b"x", gseq=None):
    return core.attach_put(gseq, [{"file_name": name, "data": data}], "사내", "자사", "03", "ap_doc", 7)


def _expire(s, gseq, days_ago=1):
    s.get(SyAttachGroup, gseq).retain_until = clock.today() - timedelta(days=days_ago)
    s.flush()


def _path(app, s, gseq, serl=1) -> Path:
    return Path(app.state.settings.attach_dir) / s.get(SyAttachFile, (gseq, serl)).storage_key


def test_purges_deleted_file_past_retention(db, app):  # 7.11 삭제: 삭제 표시 + 보존 기한 지남 → 저장소 파일을 지운다(행은 남는다)
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        core.attach_delete(gseq, 1, "잘못 올림")
        _expire(s, gseq)
        assert p.is_file()
        st = at.attach_purge_due()
        assert st.purged == 1 and not p.exists()
        f = s.get(SyAttachFile, (gseq, 1))
        assert f.storage_key is None and f.is_deleted and f.delete_reason == "잘못 올림" and f.file_hash  # 행과 기록은 남는다


def test_keeps_file_without_delete_mark(db, app):  # 삭제 표시가 없으면 보존 기한이 지나도 지우지 않는다(지금은 표시만)
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        _expire(s, gseq, 400)
        assert at.attach_purge_due().purged == 0
        assert p.is_file() and s.get(SyAttachFile, (gseq, 1)).storage_key


def test_keeps_deleted_file_within_retention(db, app):  # 삭제 표시가 있어도 보존 기한 안(기한 당일 포함)이면 지우지 않는다
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        core.attach_delete(gseq, 1, "x")
        assert at.attach_purge_due().purged == 0 and p.is_file()  # 만든 날 + 10년
        s.get(SyAttachGroup, gseq).retain_until = clock.today()
        s.flush()
        assert at.attach_purge_due().purged == 0 and p.is_file()  # 기한 당일은 아직 지나지 않았다
        assert at.attach_purge_due(today=clock.today() + timedelta(days=1)).purged == 1 and not p.exists()


def test_keeps_when_group_has_no_retention(db, app):  # 묶음의 보존 기한이 비어 있으면 지우지 않는다(덜 지우는 쪽)
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        core.attach_delete(gseq, 1, "x")
        s.get(SyAttachGroup, gseq).retain_until = None
        s.flush()
        assert at.attach_purge_due().purged == 0 and p.is_file()


def test_only_deleted_files_of_the_group_go(db, app):  # 같은 묶음의 삭제 표시 없는 파일은 그대로 둔다
    with db() as s:
        gseq, _ = _put("a.pdf", b"1")
        _put("b.pdf", b"2", gseq=gseq)
        a, b = _path(app, s, gseq, 1), _path(app, s, gseq, 2)
        core.attach_delete(gseq, 1, "x")
        _expire(s, gseq)
        assert at.attach_purge_due().purged == 1
        assert not a.exists() and b.is_file() and s.get(SyAttachFile, (gseq, 2)).storage_key


def test_second_run_is_idempotent_and_missing_file_is_ok(db, app):  # 되풀이해 돌려도 같다. 저장소에 파일이 이미 없어도 죽지 않는다
    with db() as s:
        g1, _ = _put("a.pdf", b"1")
        g2, _ = _put("b.pdf", b"2")
        for g in (g1, g2):
            core.attach_delete(g, 1, "x")
            _expire(s, g)
        _path(app, s, g2).unlink()
        st = at.attach_purge_due()
        assert st.purged == 2 and st.missing == 1
        assert at.attach_purge_due().purged == 0


def test_erp_copy_without_bytes_and_shared_key(db, app):  # 받기 전 ERP 사본(키 없음)은 건드릴 것이 없고, 같은 키를 쓰는 살아 있는 행의 파일은 둔다
    with db() as s:
        g1, _ = _put("a.pdf", b"1")
        g2, _ = _put("b.pdf", b"2")
        shared = s.get(SyAttachFile, (g2, 1))
        s.get(SyAttachFile, (g1, 1)).storage_key = shared.storage_key  # 있어서는 안 되는 공유를 만든다
        s.flush()
        p = _path(app, s, g2)
        core.attach_delete(g1, 1, "x")
        _expire(s, g1)
        st = at.attach_purge_due()
        assert st.purged == 1 and st.kept_shared == 1 and p.is_file()
        assert s.get(SyAttachFile, (g1, 1)).storage_key is None and s.get(SyAttachFile, (g2, 1)).storage_key


def test_skipped_unless_retention_row_says_file_delete(db, app):  # 보관대상 `첨부 파일`의 정리방식이 `파일 삭제`가 아니면 건너뛴다
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        core.attach_delete(gseq, 1, "x")
        _expire(s, gseq)
        r = s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", "첨부 파일", session=s))).one()
        r.purge_kind = code("1529", "정리 안 함", session=s)
        s.flush()
        st = at.attach_purge_due()
        assert st.skipped and "정리 안 함" in st.skipped and p.is_file()


def test_records_last_purge_on_retention_row(db, app):  # 정리 결과는 sy_retention에 남는다
    with db() as s:
        gseq, _ = _put()
        core.attach_delete(gseq, 1, "x")
        _expire(s, gseq)
        at.attach_purge_due()
        r = s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", "첨부 파일", session=s))).one()
        assert r.last_purge_count == 1 and r.last_purge_at is not None


def test_job_runs_and_log_purge_leaves_files_alone(app, db):  # 4.7절: 작업 실행 기록, SY.LOG.PURGE는 첨부 파일을 건드리지 않는다
    with db() as s:
        gseq, _ = _put()
        p = _path(app, s, gseq)
        core.attach_delete(gseq, 1, "x")
        _expire(s, gseq)
        seqs = {j.task_name: j.job_seq for j in s.scalars(select(SyJob))}
        s.commit()
    run_job(seqs["SY.LOG.PURGE"])
    assert p.is_file()
    run_seq = run_job(seqs["SY.ATTACH.PURGE"])
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert "지운 파일 1" in run.gw_detail and run.processed_count == 1
    assert not p.exists()
