"""복구 시험 사본을 `docker cp` 대신 나눠 쓰는 폴더로 옮기는 길(`PLANTBACKUP_RT_SHARE_DIR`, 시연 서버 plant/showcase)."""

from __future__ import annotations

import os

from plantbackup import mssql_engine
from plantbackup.config import Config


def test_share_dir_stage_and_unstage_without_docker(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(mssql_engine, "_docker", lambda *a, **k: calls.append(a))
    share = tmp_path / "rtin"
    cfg = Config.from_env({"PLANTBACKUP_DATA_DIR": str(tmp_path / "data"), "PLANTBACKUP_RT_SHARE_DIR": str(share),
                           "PLANTBACKUP_RT_SHARE_PATH": "/var/opt/mssql/rtin-share/"})
    assert mssql_engine.rt_in(cfg) == "/var/opt/mssql/rtin-share"
    a, b = tmp_path / "a.bak", tmp_path / "b.bak"
    a.write_bytes(b"full")
    b.write_bytes(b"log")
    (share).mkdir()
    (share / "old.bak").write_bytes(b"old")  # 앞 시험이 남긴 것은 지운다
    mssql_engine._stage(cfg, [(a, "erp_full.bak"), (b, "erp_log.bak")])
    assert sorted(p.name for p in share.iterdir()) == ["erp_full.bak", "erp_log.bak"]
    assert (share / "erp_full.bak").read_bytes() == b"full"
    if os.name == "posix":
        assert (share / "erp_log.bak").stat().st_mode & 0o777 == 0o644
    mssql_engine._unstage(cfg)
    assert list(share.iterdir()) == []
    assert calls == []  # docker 명령을 부르지 않는다


def test_without_share_dir_uses_container_path(tmp_path):
    cfg = Config.from_env({"PLANTBACKUP_DATA_DIR": str(tmp_path)})
    assert cfg.rt_share_dir == ""
    assert mssql_engine.rt_in(cfg) == mssql_engine.RT_IN
