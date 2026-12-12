import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from plantbackup.checks import GENESIS, event_hash
from plantbackup.config import Config


@pytest.fixture
def cfg(tmp_path):
    attach = tmp_path / "attach_erp"
    attach.mkdir()
    for i in range(5):
        (attach / f"f{i}.txt").write_text(f"내용 {i}", encoding="utf-8")
    (attach / "sub").mkdir()
    (attach / "sub" / "g.bin").write_bytes(b"\x00\x01\x02")
    return Config(engine="sqlite", data_dir=tmp_path / "data", targets=("erp", "hub"), enc_key=Fernet.generate_key().decode(),
                  attach={"erp": str(attach)}, sqlite={"erp": str(tmp_path / "erp.db"), "hub": str(tmp_path / "hub.db")})


def make_erp(path, rows=3, attach_hashes=()):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE hr_emp (emp_id INTEGER PRIMARY KEY, name TEXT)")
    c.executemany("INSERT INTO hr_emp (name) VALUES (?)", [(f"사원{i}",) for i in range(rows)])
    c.execute("CREATE TABLE sy_attach_file (serl INTEGER PRIMARY KEY, file_hash TEXT, is_deleted INTEGER)")
    c.executemany("INSERT INTO sy_attach_file (file_hash, is_deleted) VALUES (?, 0)", [(h,) for h in attach_hashes])
    c.commit()
    c.close()


def make_hub(path, n=6, anchor_at=(3, 6)):
    """허브 au_event 사슬을 만든다. 반환: 앵커 목록(허브가 IF-AI-23로 주는 모양)."""
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE au_event (seq INTEGER PRIMARY KEY, at TEXT, actor_kind TEXT, actor_id TEXT, on_behalf TEXT, agent_cd TEXT, "
              "event TEXT, target TEXT, args_hash TEXT, result TEXT, detail TEXT, prev_hash TEXT, row_hash TEXT)")
    prev, t0, hashes = GENESIS, datetime(2027, 1, 18, 9, 0, 0), {}
    for seq in range(1, n + 1):
        row = {"seq": seq, "at": (t0 + timedelta(seconds=seq)).isoformat(sep=" ", timespec="milliseconds"), "actor_kind": "허브",
               "actor_id": "AU", "on_behalf": None, "agent_cd": None, "event": "설정변경", "target": f"t{seq}", "args_hash": None,
               "result": "성공", "detail": json.dumps({"n": seq}, ensure_ascii=False)}
        h = event_hash(prev, row)
        c.execute("INSERT INTO au_event VALUES (:seq,:at,:actor_kind,:actor_id,:on_behalf,:agent_cd,:event,:target,:args_hash,:result,:detail,:p,:h)",
                  {**row, "p": prev, "h": h})
        hashes[seq] = h
        prev = h
    c.commit()
    c.close()
    return [{"anchor_seq": i + 1, "last_event_seq": s, "hash": hashes[s], "event_count": s, "anchored_at": "2027-01-18T10:00:00"}
            for i, s in enumerate(anchor_at)]
