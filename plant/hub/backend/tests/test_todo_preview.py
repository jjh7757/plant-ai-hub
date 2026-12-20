"""`tests/todo_preview.py`(AI 27 지표 3): 같은 입력이면 같은 조치, 갈아 끼운 기록·근거로도 허브 화면과 같은 함수를 지난다."""

import json
import sqlite3

from plant_common import clock
from plant_common.codes import code

from hub.modules.op.models import OpAlert, OpInvestigation, OpInvestigationAlert

from . import todo_preview

SECTIONS = [{"title": "app: 포트 탐색", "lines": ["경보 1건"]}, {"title": "확인 순서", "lines": ["1. 해당 서버를 네트워크에서 분리하십시오. 전원은 끄지 마십시오."]}]


def seed(db) -> int:
    with db() as s:
        now = clock.now()
        a = OpAlert(source=code("1041", "방화벽", session=s), source_event_id="fw:scan-in|상|1", severity=code("1040", "상", session=s), category="fw:scan-in",
                    title="사내에서 포트 탐색 의심", asset="app(10.90.40.11)", occurred_at=now, received_at=now, metrics="{}", sample=False, grade=2)
        v = OpInvestigation(run_id="r1", agent_cd="incident", status="완료", opened_at=now, expires_at=now, done_at=now, title="t", top_cause="c", causes="[]",
                            body=json.dumps(SECTIONS, ensure_ascii=False), refs="[]")
        s.add_all([a, v])
        s.flush()
        s.add(OpInvestigationAlert(alert_seq=a.alert_seq, inv_seq=v.inv_seq))
        return v.inv_seq


def test_같은_입력이면_같은_조치(db):
    seq = seed(db)
    with db() as s:
        a = todo_preview.preview(s, seq)
        b = todo_preview.preview(s, seq)
        r = todo_preview.preview(s, seq, sections=SECTIONS, refs=[], turns=False)  # 규칙만 쓴 기록(R)을 같은 함수로
    assert a == b == r
    assert [(x["kind"], x["target"], x["name"], x["topic"]) for x in a["acts"]] == [("서버분리", "10.90.40.11", "app", "isolate")]


def test_갈아_끼운_구역으로도_허브_화면과_같은_함수를_지난다(db):
    seq = seed(db)
    with db() as s:
        quiet = todo_preview.preview(s, seq, sections=[{"title": "x", "lines": ["y"]}], refs=[])
    assert quiet["acts"][0]["kind"] == "서버분리"  # 포트 탐색 경보가 묶였고 대상이 있으면 글에 없어도 보인다(`todo.scan_isolate`)
    with db() as s:
        none_alert = todo_preview.preview(s, seq, sections=[{"title": "확인 순서", "lines": ["1. 전화로 확인하십시오."]}], refs=[])
    assert "call" in none_alert["keys"]


def test_명령줄은_파일_DB와_JSON으로_같은_결과를_낸다(db, tmp_path, capsys):
    seq = seed(db)
    with db() as s:
        want = todo_preview.preview(s, seq)
        mem = s.get_bind().raw_connection().driver_connection
    path = tmp_path / "hub.db"
    out = sqlite3.connect(path)
    mem.backup(out)
    out.close()
    (tmp_path / "sec.json").write_text(json.dumps({"sections": SECTIONS}, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "refs.json").write_text(json.dumps({"evidence": []}), encoding="utf-8")
    assert todo_preview.main(["--db", str(path), "--inv-seq", str(seq), "--sections", str(tmp_path / "sec.json"), "--refs", str(tmp_path / "refs.json"), "--no-turns"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got == want
