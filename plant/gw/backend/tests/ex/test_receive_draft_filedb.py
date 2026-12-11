"""IF-GW-02 거절 기록(`ex_draft_reject`)을 파일 기반 SQLite에서 (04 7.2절 첫머리 "거절 기록은 따로 커밋한다").

받는 처리는 ⑦ 같은 키 검사 뒤 매핑의 `erp_seen_*`를 UPDATE로 쓴다(`_note_received`). 그 뒤의 거절(재발급인데 본문이 다름 → 422 `본문형식`)에서
거절 기록을 따로 연 세션으로 커밋하면, 메모리 DB 시험에서는 연결 하나를 같이 써 보이지 않지만 SQLite 파일 DB에서는 요청 세션의
쓰기 잠금에 막혀 5초 기다린 뒤 실패하고 거절 기록이 남지 않았다(실패는 삼켜진다). 요청 세션을 먼저 되돌린 뒤 기록한다.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import codes
from plant_common.codes import code_name
from plant_common.db import Database

from gw.main import create_app
from gw.modules.ex.models import ExDraftReject
from tests.conftest import _settings
from tests.ifhelp import issue_key, remember_key, signed_post

SAMPLES = json.loads((Path(__file__).parent / "fixture" / "erp_drafts.json").read_text(encoding="utf-8"))["drafts"]


def _file_app(mem_app, tmp_path):
    raw_key = issue_key(mem_app)  # 받음 계정 키를 메모리 DB에 만든 뒤 옮긴다
    src = mem_app.state.system.database.engine.raw_connection().driver_connection
    path = tmp_path / "gw_file.db"
    dst = sqlite3.connect(str(path))
    src.backup(dst)
    dst.close()
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach_file")
    application = create_app(settings, Database(f"sqlite:///{path.as_posix()}"))
    codes.invalidate()
    remember_key(application, "erp-to-gw", raw_key)
    return application


def test_reject_after_mapping_update_is_recorded_on_file_db(app, tmp_path):
    fapp = _file_app(app, tmp_path)
    c = TestClient(fapp, raise_server_exceptions=False)
    p = json.loads(json.dumps(SAMPLES[2]))  # 회계전표
    r = signed_post(c, "/gw/drafts", p, request_id=str(uuid.uuid4()))
    assert r.status_code == 200, r.text
    p["title"] = p["title"] + "(고침)"
    p["body"]["head"][0]["label"] = "전표 번호"  # 같은 키·같은 기안자의 재발급인데 본문이 다르다 → 422 본문형식(매핑 갱신 뒤)
    t0 = time.monotonic()
    r = signed_post(c, "/gw/drafts", p, request_id=str(uuid.uuid4()))
    took = time.monotonic() - t0
    assert r.status_code == 422 and r.json()["code"] == "본문형식", r.text
    assert took < 4, f"거절 기록이 잠김을 기다렸습니다({took:.1f}초)"
    with fapp.state.system.database.session() as s:
        rows = [(code_name(x.reason_cd, session=s), x.erp_doc_no) for x in s.scalars(select(ExDraftReject))]
    assert rows == [("본문형식", p["erp_doc_no"])]
