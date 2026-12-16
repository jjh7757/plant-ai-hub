"""용량 부족 조사와 조치(AI 11): 기록 `용량`(IF-AI-25), 도구 `rec.space`, 중 경보 조사, 조치 `로그백업`·`파일정리`, 할 일, 그림."""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from hub.modules.ag import services as agsvc
from hub.modules.ap import executor
from hub.modules.op import actions, path, todo
from hub.modules.op import investigate as inv
from hub.modules.op.models import OpAlert, OpAlertNotice, OpRecord
from hub.modules.tl.registry import INVESTIGATE_TOOLS, TOOLS
from hub.modules.tl import tools as tl_tools

from .helpers import EXEC_KEY
from .test_actions import ops, url as _url  # noqa: F401  (픽스처)
from .test_agents import MORNING, bearer, events, get_token, register_install
from .test_investigate import INCIDENT, Agent, go, opened, tool
from .test_investigate_todo import AT, alert, rec, steps
from .test_investigation_archive import itops, run_cli, sample, write  # noqa: F401
from .test_records import HOUR, MIN, URL, REC_TOOLS, iso, put, row, send  # noqa: F401
from .test_records import rec as wire

SPACE_TOOLS = [*REC_TOOLS, "rec.space"]
LOGUSED = "sql:erp:logused|중|2026-12-16T10:00:00"


def space(ago=5 * MIN, service="db-log", host="erp", level="오류", text="", **values):
    return row("용량", ago=ago, host=host, service=service, level=level, body=text, vals=json.dumps(values, ensure_ascii=False) if values else None)


def dblog(wait="LOG_BACKUP", ago=5 * MIN, **kw):
    return space(ago, "db-log", text="로그 1024MB 중 92% 사용", used_pct=92, log_mb=1024, wait=wait, wait_raw="NOTHING", last_log_min_ago=310, **kw)


def add_alert(db, event_id, severity="중", asset="erp", source="서버점검", category="SQL Server", ago=2 * MIN, **kw):
    now = clock.now() - ago
    with db() as s:
        s.add(OpAlert(source=code("1041", source, session=s), source_event_id=event_id, severity=code("1040", severity, session=s), category=category,
                      title=kw.pop("title", "DB erp 로그 사용률 92% (80% 이상)"), asset=asset, occurred_at=now, received_at=now, **{"sample": False, "grade": 2, **kw}))


@pytest.fixture()
def agent(itops, client):
    secret = register_install(itops, dict(INCIDENT, tools=[*INCIDENT["tools"], *SPACE_TOOLS]))
    a = Agent()
    agsvc.set_agent_transport(httpx.MockTransport(a))
    a.tok = get_token(client, "incident", secret)
    return a


# ---------------------------------------------------------------- 받기

def test_용량_기록을_받는다(send, db):
    r = send(wire("용량", "c1", host="erp", service="db-log", level="오류", text="로그 1024MB 중 92% 사용 · 비우지 못하는 이유 LOG_BACKUP",
                  values={"used_pct": 92, "log_mb": 1024, "wait": "LOG_BACKUP", "wait_raw": "NOTHING", "last_log_min_ago": 310}),
             wire("용량", "c2", host="erp", service="db-tran", level="경고", values={"session_id": 57, "open_min": 95, "login": "erp_app"}),
             wire("용량", "c3", host="data", service="folder", level="정보", values={"folder": "applog", "gb": 12.3}))
    assert r.status_code == 200 and r.json()["processed"] == 3, r.text
    assert send(wire("용량", "c4", level="치명")).status_code == 422
    assert send(wire("용량", "c1", host="erp")).json()["skipped"] == 1  # 같은 source_id는 건너뛴다
    with db() as s:
        assert s.query(OpRecord).filter(OpRecord.kind == "용량").count() == 3


# ---------------------------------------------------------------- 도구

def test_도구_정의와_조사_도구_목록():
    assert "rec.space" in INVESTIGATE_TOOLS and "rec.space" in TOOLS
    t = TOOLS["rec.space"]
    assert not t.need_delegation and set(t.schema["properties"]) == {"host", "service", "level", "since", "until"}
    assert "LOG_BACKUP" in t.description and "ACTIVE_TRANSACTION" in t.description and "db-tran" in t.description and "folder" in t.description
    assert "wait_raw" in t.description and "근거로 삼지 않는다" in t.description
    assert [n for n, _, _ in tl_tools._rec_group_defs("용량")] == ["host", "service", "level"]


def test_도구는_열린_조사_건에서만_허용한_에이전트만_48시간_안에서(client, db, app, agent, itops):
    r = tool(client, agent, "rec.space", "a-made-up")
    assert r.status_code == 403 and r.json()["code"] == "run_not_open"
    put(db, dblog(), dblog("ACTIVE_TRANSACTION", ago=30 * MIN), dblog(ago=49 * HOUR), space(3 * MIN, "db-tran", level="경고", text="세션 57", session_id=57, open_min=95),
        space(2 * MIN, "folder", host="data", level="경고", folder="applog", old_files=80), row("로그", ago=MIN, service="erp"))
    run = opened(app, db, agent)
    d = tool(client, agent, "rec.space", run).json()
    assert d["counts"]["matched"] == 4 and len(d["items"]) == 4  # 49시간 전과 다른 종류는 안 나온다
    assert any(set(x) >= {"at", "host", "service", "level", "text", "values", "ref"} for x in d["items"])
    assert {"host": "erp", "service": "db-log", "level": "오류", "count": 2} in d["counts"]["groups"]
    assert tool(client, agent, "rec.space", run, service="db-tran").json()["counts"]["matched"] == 1
    assert tool(client, agent, "rec.space", run, host="DATA").json()["counts"]["matched"] == 1
    assert tool(client, agent, "rec.space", run, level="경고").json()["counts"]["matched"] == 2
    assert tool(client, agent, "rec.space", run, service="db-x").status_code == 422
    assert tool(client, agent, "rec.space", run, contains="x").status_code == 422  # 정의에 없는 인자
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    r = client.post("/agent/v1/tools/rec.space", headers=bearer(tok), json={"run_id": run, "args": {}})
    assert r.status_code == 403 and r.json()["code"] == "tool_not_granted"


# ---------------------------------------------------------------- 조사할 경보

def test_로그와_디스크의_중_경보만_조사한다(app, db, agent):
    add_alert(db, "sql:erp:logused|중|1")
    add_alert(db, "disk:data|중|1", asset="data", category="디스크")
    add_alert(db, "sql:erp:logbackup|중|1")  # 로그 백업 초과는 조사하지 않는다
    add_alert(db, "sql:conn|중|1", asset="mssql")
    add_alert(db, "host:app:mem|중|1", asset="app")
    add_alert(db, "sql:erp:logused|정상|1", severity="정보")  # 복구
    add_alert(db, "sql:erp:logused|중|2", ago=timedelta(hours=7))
    add_alert(db, "sql_erp_logused|중|1")  # LIKE의 _가 아무 글자로 읽히면 안 된다
    add_alert(db, "xsql:erp:logused|중|1")
    add_alert(db, "sql:pms:logused|중|1", severity="하")
    add_alert(db, "disk:data|중|9", asset="data", category="디스크", sample=True)
    add_alert(db, "e5", severity="상", asset="app")
    assert go(app)["opened"] == 1
    with app.state.system.database.session() as s:
        got = sorted(a.source_event_id for a in inv._pending(s, clock.now()))
    assert agent.calls[0][1]["alert_seqs"] == [1, 2, 12]
    assert got == []  # 이미 조사 건에 묶였다


def test_심각도_상의_즉시_알림은_그대로다(db):
    from hub.modules.op import services as op

    add_alert(db, "sql:erp:logused|중|1")
    with db() as s:
        op.notify_high(s)
        assert s.query(OpAlertNotice).count() == 0  # 용량 중 경보는 조사만 하고 즉시 알리지 않는다


# ---------------------------------------------------------------- 할 일

def case(*lines):
    return steps(*lines)


BACKUP = "이유가 로그 백업이면 로그 백업을 실행하십시오. 로그 파일을 잘라내거나 복구 모델을 SIMPLE로 바꾸지 마십시오. 시점 복구를 할 수 없게 됩니다."
TRAN = "이유가 끝나지 않은 작업이면 그 작업의 로그인과 프로그램, 열린 시간을 확인하고 담당자와 상의해 끝내십시오. 월 마감 같은 긴 작업은 끊으면 되돌리는 데 더 오래 걸리므로 담당자에게 먼저 물으십시오."
CHECK = "로그 사용률과 로그가 비워지지 않는 이유, 마지막 로그 백업 시각을 확인하십시오."
DBALERT = {"asset": "erp", "source": "서버점검", "category": "SQL Server", "source_event_id": LOGUSED, "occurred_at": AT + "40"}


def log_rec(ref, at, wait, **kw):
    return rec("rec.space", ref, at=AT + at, host="erp", service="db-log", level="오류", text="로그 1024MB 중 92% 사용",
               values=json.dumps({"used_pct": 92, "log_mb": 1024, "wait": wait, "wait_raw": "NOTHING", "last_log_min_ago": 310, **kw}))


def tran_rec(ref, at, sid, mb, **kw):
    return rec("rec.space", ref, at=AT + at, host="erp", service="db-tran", level="경고", text="세션 %d" % sid,
               values=json.dumps({"session_id": sid, "open_min": 95, "log_mb": mb, "login": "erp_app", "program": "batch", "status": "sleeping", **kw}))


def by(items):
    return {x["key"]: x for x in items}


def test_로그_백업이_이유면_백업_단추가_붙고_사실은_뜻으로_적는다():
    d = by(todo.build(steps(CHECK, BACKUP), [DBALERT], [log_rec("R1", "10", "LOG_BACKUP")]))
    assert {k for k in d if not k.startswith("x:")} == {"logbackup"} and d["logbackup"]["kind"] == "조치" and d["logbackup"]["title"] == "로그 백업을 실행해 주세요."
    assert d["logbackup"]["acts"] == [{"kind": "로그백업", "target": "erp", "name": ""}]
    assert [(f["label"], f["text"]) for f in d["logbackup"]["facts"]] == [("DB", "erp"), ("로그 사용률", "92%"), ("마지막 로그 백업", "5시간 10분 전"),
                                                                   ("비워지지 않는 이유", "로그 백업이 오지 않았습니다.")]
    assert "SIMPLE" in " ".join(d["logbackup"]["notes"]) and "·" not in json.dumps(d["logbackup"]["facts"], ensure_ascii=False)
    assert "LOG_BACKUP" not in json.dumps(d["logbackup"]["facts"])  # 영문 코드가 아니라 뜻으로


def test_끝나지_않은_작업이_이유면_단추를_붙이지_않고_작업과_담당자를_보인다():
    recs = [log_rec("R1", "10", "ACTIVE_TRANSACTION"), tran_rec("R2", "10", 57, 410), tran_rec("R3", "10", 61, 12, login="hr_app")]
    d = by(todo.build(steps(CHECK, BACKUP, TRAN), [DBALERT], recs))
    assert d["logbackup"]["acts"] == [] and any("붙잡고 있어" in n for n in d["logbackup"]["notes"])
    s = d["session"]
    assert s["kind"] == "사람" and s["title"] == "끝나지 않은 작업을 확인하고 끝내 주세요." and s["acts"] == []
    assert [(f["label"], f["text"]) for f in s["facts"]][:6] == [("DB", "erp"), ("세션", "57"), ("로그인", "erp_app"), ("프로그램", "batch"), ("열린 시간", "95분"), ("로그 크기", "410MB")]
    assert s["people"][0]["id"] == "erp" and s["people"][0]["name"]  # contacts.toml의 hosts
    assert any("월 마감" in n for n in s["notes"])
    assert "lock" not in d and "kill" not in d  # 작업을 끝내라는 줄이 계정 잠금으로 가지 않는다


def test_가장_최근_기록으로_판단한다():
    old_tran = [log_rec("R1", "01", "ACTIVE_TRANSACTION"), log_rec("R2", "20", "LOG_BACKUP")]
    assert by(todo.build(steps(BACKUP), [DBALERT], old_tran))["logbackup"]["acts"][0]["target"] == "erp"
    new_tran = [log_rec("R1", "01", "LOG_BACKUP"), log_rec("R2", "20", "ACTIVE_TRANSACTION")]
    assert by(todo.build(steps(BACKUP), [DBALERT], new_tran))["logbackup"]["acts"] == []
    assert by(todo.build(steps(BACKUP), [DBALERT], new_tran[::-1]))["logbackup"]["acts"] == []  # 줄 순서와 상관없다


def test_모델이_쓴_글과_의심_기록에서는_대상을_가져오지_않는다():
    lines = ["(모델 의견) 1. pms 데이터베이스의 로그 백업을 실행한다", "(모델 의견) 2. 트랜잭션의 세션을 강제 종료한다"]
    d = by(todo.build(steps(*lines), [DBALERT], [log_rec("R1", "10", "LOG_BACKUP")]))
    assert d["logbackup"]["acts"] == [{"kind": "로그백업", "target": "erp", "name": ""}] and d["session"]["acts"] == [] and "lock" not in d
    bad = [{**log_rec("R1", "10", "LOG_BACKUP"), "suspect": True}]
    assert by(todo.build(steps(BACKUP), [DBALERT], bad))["logbackup"]["acts"] == []


def test_다른_DB의_기록이나_이름이_길면_대상이_아니다():
    other = rec("rec.space", "R9", at=AT + "10", host="pms", service="db-log", values=json.dumps({"wait": "LOG_BACKUP"}))
    assert by(todo.build(steps(BACKUP), [DBALERT], [other]))["logbackup"]["acts"] == []
    name = "d" * 65
    r = rec("rec.space", "R9", at=AT + "10", host=name, service="db-log", values=json.dumps({"wait": "LOG_BACKUP"}))
    assert by(todo.build(steps(BACKUP), [{**DBALERT, "asset": name}], [r]))["logbackup"]["acts"] == []


def test_용량_경보로_서비스_다시_시작을_권하지_않는다():
    lines = ["서비스를 재시작하십시오.", BACKUP]
    d = by(todo.build(steps(*lines), [DBALERT], [log_rec("R1", "10", "LOG_BACKUP")]))
    assert d["restart"]["acts"] == []
    assert by(todo.build(steps(*lines), [{**DBALERT, "source_event_id": None}], [log_rec("R1", "10", "LOG_BACKUP")]))["restart"]["acts"] == []  # ID가 없어도 기록으로 안다
    down = {"asset": "erp", "source": "서버점검", "source_event_id": "svc:erp|상|1", "occurred_at": AT + "40"}
    assert by(todo.build(steps("서비스를 재시작하십시오."), [down], []))["restart"]["acts"] == [{"kind": "서비스재시작", "target": "erp", "name": ""}]


def folder(ref, at, name, old, gb=12.3, **kw):
    return rec("rec.space", ref, at=AT + at, host="data", service="folder", level="경고" if old else "정보",
               values=json.dumps({"folder": name, "gb": gb, "files": 120, "keep_days": 7, "old_files": old, "old_gb": 9.4 if old else 0, **kw}))


def test_보관_기간이_지난_파일이_있는_폴더만_정리_대상이다():
    disk = {"asset": "data", "source": "서버점검", "category": "디스크", "source_event_id": "disk:data|중|1", "occurred_at": AT + "40"}
    d = by(todo.build(steps("보관 기간이 지난 파일을 정리하십시오."), [disk],
                      [folder("R1", "05", "applog", 80), folder("R2", "05", "dump", 0), folder("R3", "01", "applog", 0)]))
    c = d["clean"]
    assert c["kind"] == "조치" and c["title"] == "보관 기간이 지난 파일을 정리해 주세요." and c["acts"] == [{"kind": "파일정리", "target": "applog", "name": ""}]
    assert ("보관 기간이 지난 파일", "80개, 9.4GB(보관 7일)") in [(f["label"], f["text"]) for f in c["facts"]]
    assert ("보관 기간이 지난 파일", "없습니다.") in [(f["label"], f["text"]) for f in c["facts"]]
    assert any("되돌릴 수 없습니다" in n for n in c["notes"])
    none = by(todo.build(steps("보관 기간이 지난 파일을 정리하십시오."), [disk], [folder("R1", "05", "dump", 0)]))["clean"]
    assert none["acts"] == [] and not any("되돌릴" in n for n in none["notes"])


def test_기존_할_일과_겹치지_않는다():
    cases = {"계정 ext01의 원격 접속 권한을 비활성화하고 활성 세션을 강제 종료한다": "lock", "마지막 오류 로그를 확인하십시오.": "log",
             "DB 로그 파일이 크면 로그 백업이 정상으로 오고 있는지 확인하십시오.": None, "삭제하기 전에 백업 보관 기간을 확인하십시오.": None,
             "백업·로그·덤프 폴더에서 큰 파일을 찾으십시오.": None}
    for line, key in cases.items():
        got = {x["key"] for x in todo.build(steps(line), [alert("app")], []) if not x["key"].startswith("x:")}
        assert got == ({key} if key else set()), line
    assert all(x["key"].startswith("x:") for x in todo.build(steps(CHECK), [DBALERT], []))  # 확인하라는 첫 줄은 어느 조치로도 가지 않는다


def test_확인_순서의_문장은_중간점을_쓰지_않는다():
    items = todo.build(steps(CHECK, BACKUP, TRAN), [DBALERT], [log_rec("R1", "10", "ACTIVE_TRANSACTION"), tran_rec("R2", "10", 57, 410)])
    assert "·" not in json.dumps([{k: v for k, v in x.items() if k not in ("asks",)} for x in items], ensure_ascii=False)


# ---------------------------------------------------------------- 그림

def test_로그_백업이_이유면_백업_칸을_표시하고_DB로_잇는다():
    p = path.build([DBALERT], [log_rec("R1", "10", "LOG_BACKUP")])
    marks = {m["id"]: m for m in p["marks"]}
    assert marks["db"]["level"] == "이상" and marks["backupsrv"]["level"] == "주의" and "erp" not in marks
    assert [(h["from"], h["to"], h["state"]) for h in p["hops"]] == [("backupsrv", ["db"], "차단")]
    assert "응답" not in json.dumps(p, ensure_ascii=False) and p["hops"][0]["refs"] == ["R1"]


def test_끝나지_않은_작업이_이유면_업무_시스템_칸을_표시하고_DB로_잇는다():
    p = path.build([DBALERT], [log_rec("R1", "10", "ACTIVE_TRANSACTION"), tran_rec("R2", "10", 57, 410)])
    marks = {m["id"]: m for m in p["marks"]}
    assert marks["db"]["level"] == "이상" and marks["erp"]["level"] == "주의" and "backupsrv" not in marks
    assert [(h["from"], h["to"], h["state"]) for h in p["hops"]] == [("erp", ["db"], "통과")] and p["hops"][0]["refs"] == ["R1", "R2"]
    assert "응답" not in json.dumps(p, ensure_ascii=False)


def test_기록이_없어도_용량_경보를_응답_중단으로_그리지_않는다():
    p = path.build([DBALERT, {**DBALERT, "source_event_id": None, "title": "DB erp 로그 사용률 92% (80% 이상)"}], [])
    assert [m["id"] for m in p["marks"]] == ["db"] and p["hops"] == []


def test_디스크_경보는_라벨이_그림의_서버_이름일_때만_그린다():
    base = {"source": "서버점검", "category": "디스크", "occurred_at": AT + "40"}
    p = path.build([{**base, "asset": "backupsrv", "source_event_id": "disk:backupsrv|중|1"}], [])
    assert [(m["id"], m["level"]) for m in p["marks"]] == [("backupsrv", "이상")] and p["hops"] == []
    assert path.build([{**base, "asset": "C:", "source_event_id": "disk:C:|중|1"}], [])["marks"] == []


def test_예전_서비스_중단_그림은_그대로다():
    down = {"asset": "erp", "source": "서버점검", "category": "서비스", "source_event_id": "svc:erp|상|1", "occurred_at": AT + "40", "title": "x"}
    p = path.build([down], [])
    assert [m["text"] for m in p["marks"]] == ["응답 중단"] and "응답하지 않았습니다" in p["hops"][0]["text"]


# ---------------------------------------------------------------- 조치

@pytest.fixture()
def acturl(tmp_path, run_cli, itops):  # noqa: F811
    recs = [log_rec("R1", "10", "LOG_BACKUP"), folder("R2", "05", "applog", 80)]
    view = {"shown": steps(CHECK, BACKUP, "보관 기간이 지난 파일을 정리하십시오."), "alerts": [DBALERT, {"asset": "data", "source": "서버점검", "source_event_id": "disk:data|중|1"}],
            "turn_items": [], "evidence": recs}
    write(tmp_path, "a.json", sample(view=view))
    assert run_cli(tmp_path) == 0
    return f"/api/v1/op/investigations/{itops.get('/api/v1/op/investigations').json()['investigations'][0]['inv_seq']}/actions"


BACKUP_ACT = {"kind": "로그백업", "op": "적용", "target": "erp"}
CLEAN_ACT = {"kind": "파일정리", "op": "적용", "target": "applog"}


def test_로그_백업을_요청하고_조치_서버의_문장이_결과로_남는다(ops, acturl, itops, db, monkeypatch):  # noqa: F811
    seen = []
    real = executor.IfClient

    class Spy(real):
        def __init__(self, *a, **kw):
            seen.append(kw.get("timeout"))
            super().__init__(*a, **kw)
    monkeypatch.setattr(executor, "IfClient", Spy)
    ops.fail = httpx.Response(200, json={"result": "ok", "message": "로그 사용률이 92%에서 4%로 내려갔습니다."})
    a = itops.post(acturl, json={**BACKUP_ACT, "minutes": 60}).json()  # 분은 받아도 쓰지 않는다
    assert (a["kind"], a["target"], a["minutes"], a["state"]) == ("로그백업", "erp", None, "대기")
    assert executor.run_once(EXEC_KEY) == [(f"action:{a['action_seq']}", "성공")]
    assert seen[-1] == 150.0 and ops.calls[-1] == {"action_no": a["action_seq"], "kind": "로그백업", "op": "적용", "target": "erp", "minutes": None, "requested_by": "120015"}
    got = itops.get(f"/api/v1/op/actions/{a['action_seq']}").json()
    assert got["state"] == "성공" and got["message"] == "로그 사용률이 92%에서 4%로 내려갔습니다."
    assert [e.result for e in events(db, "조치요청")] == ["성공"]


def test_파일_정리는_한_번만_하고_일반_조치는_60초다(ops, acturl, itops, monkeypatch):  # noqa: F811
    seen = []
    real = executor.IfClient

    class Spy(real):
        def __init__(self, *a, **kw):
            seen.append(kw.get("timeout"))
            super().__init__(*a, **kw)
    monkeypatch.setattr(executor, "IfClient", Spy)
    ops.fail = httpx.Response(200, json={"result": "ok", "message": "파일 80개, 9.4GB를 지웠습니다."})
    a = itops.post(acturl, json=CLEAN_ACT).json()
    assert executor.run_once(EXEC_KEY)[0][1] == "성공" and seen[-1] == 60.0
    assert itops.get(f"/api/v1/op/actions/{a['action_seq']}").json()["message"] == "파일 80개, 9.4GB를 지웠습니다."


def test_해제와_조사에_없는_대상은_거절한다(ops, acturl, itops):  # noqa: F811
    for kind in (BACKUP_ACT, CLEAN_ACT):
        r = itops.post(acturl, json={**kind, "op": "해제"})
        assert r.status_code == 422, kind
    for bad in ({**BACKUP_ACT, "target": "pms"}, {**CLEAN_ACT, "target": "dump"}, {**BACKUP_ACT, "kind": "파일정리"}, {**BACKUP_ACT, "op": "삭제"}):
        assert itops.post(acturl, json=bad).status_code == 422, bad
    assert ops.calls == []


def test_끝나지_않은_작업이_이유면_로그_백업을_요청할_수_없다(ops, tmp_path, run_cli, itops):  # noqa: F811
    view = {"shown": steps(BACKUP), "alerts": [DBALERT], "turn_items": [], "evidence": [log_rec("R1", "10", "ACTIVE_TRANSACTION")]}
    write(tmp_path, "b.json", sample(view=view))
    assert run_cli(tmp_path) == 0
    seq = itops.get("/api/v1/op/investigations").json()["investigations"][0]["inv_seq"]
    assert itops.post(f"/api/v1/op/investigations/{seq}/actions", json=BACKUP_ACT).status_code == 422


def test_조치_서버_상태에_db_logs와_folders가_있고_예전_서버면_빈_목록이다(ops, acturl, itops):  # noqa: F811
    d = itops.get(acturl).json()["device"]
    assert d["connected"] and d["db_logs"] == [] and d["folders"] == []
    new = {"db_logs": [{"name": "erp", "used_pct": 92, "log_mb": 1024, "wait": "LOG_BACKUP"}], "folders": [{"name": "applog", "old_files": 80, "old_mb": 9625.6, "keep_days": 7}]}
    orig = ops.__call__

    def with_state(req):
        r = orig(req)
        return httpx.Response(200, json={**r.json(), "can": ["로그백업", "파일정리"], **new}) if req.url.path.endswith("/state") else r
    from plant_common.integration import client as ifclient
    ifclient.set_transport(httpx.MockTransport(with_state))
    d = itops.get(acturl).json()["device"]
    assert d["db_logs"] == new["db_logs"] and d["folders"] == new["folders"] and d["can"] == ["로그백업", "파일정리"]


def test_조치_칸_길이를_넘지_않는다():
    from hub.modules.op.models import OpAction

    assert OpAction.kind.type.length >= max(len(actions.LOGBACKUP), len(actions.CLEAN)) and OpAction.target.type.length == todo.MAX_TARGET
