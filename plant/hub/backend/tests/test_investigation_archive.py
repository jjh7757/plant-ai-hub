"""옮겨 실은 조사 기록(AI 02 9.7절): 싣는 명령, 화면 API의 archive 칸, 판정, 감사."""

import copy
import json

import pytest
from sqlalchemy import select

from hub import cli
from hub.modules.au import services as au
from hub.modules.au.models import AuEvent
from hub.modules.op.models import OpAlert, OpInvestigation, OpInvestigationArchive

SHOWN = [{"title": "경보 조사: 반출 의심", "lines": ["발생 · 서버 · 조사 시점 상태 · 한 줄"]},
         {"title": "[모델 의견] 원인", "lines": ["도난 단말로 보임"]}, {"title": "시간 순서", "lines": ["10:00 경보"]}]
VIEW = {
    "inv_seq": 77, "run_id": "a20261216-102030-abcd", "agent_cd": "incident", "status": "완료", "title": "반출 의심 조사",
    "top_cause": "계정 탈취", "causes": [{"name": "계정 탈취", "likelihood": "높음"}], "opened_at": "2026-12-16T10:20:30",
    "done_at": "2026-12-16T10:21:30", "model_used": True, "send_result": "발송", "verdict": "맞음", "verdict_note": "x",
    "verdict_by": "999", "verdict_at": "2026-12-16T11:00:00", "sections": SHOWN, "shown": SHOWN, "model_note": "gemini-3.8-flash",
    "recipients": ["120015"],
    "alerts": [{"alert_seq": 5, "source": "dlp", "source_event_id": "e1", "severity": "상", "category": None, "title": "메일 반출", "detail": "d",
                "asset": "pc-1", "user": "u", "occurred_at": "2026-12-16T10:00:00", "metrics": None, "grade": 2, "sample": False,
                "received_at": "2026-12-16T10:01:00", "suspect": False}],
    "evidence": [], "turns": [], "turn_items": [],
}


def sample(**over) -> dict:
    v = {**copy.deepcopy(VIEW), **over.pop("view", {})}
    return {"meta": {"case": "dlp-stolen", "captured_at": "2026-12-16T10:20:30", "source": "실습망에서 gemini-3.8-flash로 조사한 기록",
                     "note": "시험용", **over}, "view": v}


def write(tmp_path, name, data):
    (tmp_path / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def itops(make_user, login):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    make_user("150012", ["EMP"], name="김도윤")
    return login("120015")


@pytest.fixture()
def run_cli(app, monkeypatch):
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)

    def _run(folder):
        return cli._demo_load_investigations(str(folder))
    return _run


def test_실은_기록은_목록과_상세에_archive_칸과_view_그대로(tmp_path, run_cli, itops, capsys):
    write(tmp_path, "a.json", sample())
    assert run_cli(tmp_path) == 0
    out = capsys.readouterr().out
    assert "실음 inv_seq=" in out and "case=dlp-stolen" in out and "합계 실음 1건 · 건너뜀 0건" in out
    rows = itops.get("/api/v1/op/investigations").json()["investigations"]
    assert len(rows) == 1 and rows[0]["archive"] is True and rows[0]["alerts"] == 1 and rows[0]["title"] == "반출 의심 조사"
    assert rows[0]["verdict"] is None  # 판정 칸은 비운다
    d = itops.get(f"/api/v1/op/investigations/{rows[0]['inv_seq']}").json()
    assert d["shown"] == SHOWN and d["sections"] == SHOWN and d["model_note"] == "gemini-3.8-flash" and d["alerts"] == VIEW["alerts"]
    assert d["recipients"] == ["120015"] and d["evidence"] == [] and d["turns"] == [] and d["turn_items"] == []
    assert d["archive"]["case"] == "dlp-stolen" and d["archive"]["note"] == "시험용" and d["archive"]["captured_at"] == "2026-12-16T10:20:30"
    assert d["opened_at"] == "2026-12-16T10:20:30" and d["done_at"] == "2026-12-16T10:21:30"
    assert d["status"] == "완료" and d["send_result"] is None and d["verdict"] is None
    assert d["run_id"] == "demo-a20261216-102030-abcd"
    assert itops.get("/api/v1/op/investigations").json()["verdicts"] == [{"cause": "계정 탈취", "total": 1, "맞음": 0, "다름": 0, "모름": 0}]


def test_두_번_실으면_두_번째는_이미_있음(tmp_path, run_cli, db, capsys):
    write(tmp_path, "a.json", sample())
    assert run_cli(tmp_path) == 0
    capsys.readouterr()
    assert run_cli(tmp_path) == 0
    out = capsys.readouterr().out
    assert "이미 있음" in out and "합계 실음 0건 · 건너뜀 1건" in out
    with db() as s:
        assert len(s.scalars(select(OpInvestigation)).all()) == 1 and len(s.scalars(select(OpInvestigationArchive)).all()) == 1


def test_다른_표에는_넣지_않는다(tmp_path, run_cli, db):
    write(tmp_path, "a.json", sample())
    run_cli(tmp_path)
    with db() as s:
        assert s.scalars(select(OpAlert)).first() is None


def test_완료가_아니거나_모양이_틀린_파일은_거절(tmp_path, run_cli, db, capsys):
    write(tmp_path, "a-running.json", sample(view={"status": "조사중"}))
    write(tmp_path, "b-nosections.json", sample(view={"shown": "글"}))
    bad_meta = sample()
    bad_meta["meta"] = []
    write(tmp_path, "c-meta.json", bad_meta)
    (tmp_path / "d-broken.json").write_text("{", encoding="utf-8")
    write(tmp_path, "e-ok.json", sample())
    assert run_cli(tmp_path) == 1
    out = capsys.readouterr().out
    assert out.count("거절") == 4 and "합계 실음 1건 · 건너뜀 4건" in out
    with db() as s:
        assert len(s.scalars(select(OpInvestigation)).all()) == 1


def test_파일이_2MB를_넘으면_거절(tmp_path, run_cli, capsys):
    write(tmp_path, "big.json", sample(view={"shown": [{"title": "t", "lines": ["가" * 2_200_000]}]}))
    assert run_cli(tmp_path) == 1 and "2MB" in capsys.readouterr().out


def test_폴더가_없거나_비면_실을_기록이_없다(tmp_path, run_cli, capsys):
    assert run_cli(tmp_path / "없음") == 0 and "실을 기록이 없습니다" in capsys.readouterr().out
    assert run_cli(tmp_path) == 0


def test_실은_기록에도_판정을_남긴다(tmp_path, run_cli, itops, db):
    write(tmp_path, "a.json", sample())
    run_cli(tmp_path)
    r = itops.post("/api/v1/op/investigations/1/verdict", json={"verdict": "맞음", "note": "실제로 도난"})
    assert r.status_code == 200 and r.json()["verdict"] == "맞음" and r.json()["verdict_by"] == "120015"
    d = itops.get("/api/v1/op/investigations/1").json()
    assert d["verdict"] == "맞음" and d["verdict_note"] == "실제로 도난" and d["archive"]["case"] == "dlp-stolen"
    assert itops.get("/api/v1/op/investigations").json()["verdicts"][0]["맞음"] == 1


def test_보통_조사_기록은_archive가_null(app, db, itops):
    from plant_common import clock
    with db() as s:
        now = clock.now()
        s.add(OpInvestigation(run_id="r1", agent_cd="incident", status="완료", tries=0, opened_at=now, expires_at=now, done_at=now,
                              title="제목", top_cause="원인", causes="[]", body=json.dumps(SHOWN), refs="[]"))
    d = itops.get("/api/v1/op/investigations/1").json()
    assert d["archive"] is None and d["title"] == "제목" and d["shown"] == SHOWN and d["turns"] == [] and d["alerts"] == []
    assert itops.get("/api/v1/op/investigations").json()["investigations"][0]["archive"] is False


def test_감사_기록과_무결성(tmp_path, run_cli, db):
    write(tmp_path, "a.json", sample())
    run_cli(tmp_path)
    with db() as s:
        ev = s.scalars(select(AuEvent).where(AuEvent.event == "시연자료적재")).all()
        assert len(ev) == 1 and ev[0].actor_kind == au.HUB and ev[0].target == "investigation:1"
        assert json.loads(ev[0].detail) == {"captured_at": "2026-12-16T10:20:30", "case": "dlp-stolen",
                                            "source": "실습망에서 gemini-3.8-flash로 조사한 기록"}
        assert au.verify(s).ok
