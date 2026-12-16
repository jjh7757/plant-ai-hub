"""시스템 그래프(AI 10): 수신 IF-AI-29, 판의 적용, 조회 도구 `sys.*`, 보이는 조건, 한도, 근거 셈. 네트워크 없이 stub 공급자로."""

import copy
import json
import os
from pathlib import Path

import httpx
import pytest

from hub import cli
from hub.modules.ag import services as agsvc
from hub.modules.lg import config as lgconfig
from hub.modules.lg import investigate
from hub.modules.lg.providers import StubInvestigator
from hub.modules.sg import config as sgconfig
from hub.modules.sg import graph as sg

from .helpers import issue_inbound_key, signed
from .test_agents import bearer, events, get_token, register_install
from .test_invest_llm import REC, ask, cfg, end, refs_in, script, sent, step, use  # noqa: F401
from .test_investigate import INCIDENT, Agent, itops, opened, tool  # noqa: F401

URL = "/if/v1/hub/ops/graph"
SYS = ["sys.map", "sys.host", "sys.reach", "sys.where"]
TOOLS = {**INCIDENT, "version": "1.3.0",
         "tools": ["ops.alerts", "ops.history", "ops.summary", "llm.converse", "llm.investigate", *REC, *SYS]}


# ---------------------------------------------------------------- 손으로 만든 작은 판 (설계 4.4절 꼴, 수집기의 실제 형식)


def N(id, type, name, **kw):
    return {"id": id, "type": type, "name": name, "basis": kw.pop("basis", "정의"), **kw}


def E(type, **kw):
    return {"type": type, "basis": kw.pop("basis", "정의"), **kw}


def small(demo=True, extra_nodes=(), extra_edges=(), generated_at="2026-12-16T14:00:00+09:00"):
    """구역 둘·서버 셋·흐름 둘. remote → app(443) → db(1433). pc는 수집하지 않는 서버다."""
    nodes = [
        N("zone:server", "구역", "server", cidr="10.90.40.0/24", outside=False),
        N("zone:dmz", "구역", "dmz", cidr="10.90.30.0/24", outside=False),
        N("host:app", "서버", "app", zone="server", addr="10.90.40.11", kind="node", ports=[22, 443, 8100], stand_in=True,
          baseline=[{"program": "nc", "args": ["-lk", "-p", "포트", "-e", "/respond"], "count": 3, "role": "포트응답기", "basis": "보충"}]),
        N("host:db", "서버", "db", zone="server", addr="10.90.40.12", kind="node", ports=[1433], stand_in=True),
        N("host:remote", "서버", "remote", zone="dmz", addr="10.90.30.5", kind="remote", ports=[443], stand_in=False),
        N("host:pc", "서버", "pc", zone="dmz", addr="10.90.30.99", kind="desktop", ports=[], stand_in=True),
        N("svc:app/dlp", "서비스", "dlp", host="app", basis="수집설정"),
        N("sys:erp", "업무시스템", "erp", health="svc:erp", port=8100, basis="수집설정"),
        N("store:반출승인", "저장소", "반출승인", aliases=["승인", "반출승인", "승인번호"], single=True,
          matched_on=["번호", "문서"], basis="보충"),
        *extra_nodes,
    ]
    edges = [
        E("속함", **{"from": "host:app", "to": "zone:server"}), E("속함", **{"from": "host:remote", "to": "zone:dmz"}),
        E("돈다", **{"from": "svc:app/dlp", "to": "host:app"}), E("돈다", **{"from": "sys:erp", "to": "host:app", "port": 8100}),
        E("허용", id="F01", **{"from": ["zone:dmz"], "to": "host:app", "ports": [443], "proto": ["tcp"], "why": "게이트웨이만 업무 서버에 붙는다"}),
        E("허용", id="F02", **{"from": ["host:app"], "to": "host:db", "ports": [1433], "proto": ["tcp"]}),
        E("수집", **{"from": "host:app", "kind": "로그", "state": "수집", "method": ["컨테이너로그"], "configs": []}, basis="수집설정"),
        E("수집", **{"from": "host:app", "kind": "프로세스", "state": "수집"}, basis="수집설정"),
        E("수집", **{"from": "host:app", "kind": "로그인", "state": "수집안함"}, basis="계산"),
        E("수집", **{"from": "host:app", "kind": "통신", "state": "차단만"}, basis="수집설정"),
        E("수집", **{"from": "sys:erp", "kind": "로그", "state": "수집"}, basis="수집설정"),
        E("맡음", **{"from": "store:반출승인", "to": "svc:app/dlp", "config": "app/dlp-approvals.toml",
                    "changes_in": {"tool": "rec.changes", "host": "app", "service": "dlp-approvals.toml"}}, basis="보충"),
        E("연동", **{"from": "sys:erp", "to": "sys:erp", "account": "erp-to-erp", "ifs": []}),
        E("통제", **{"from": "host:app", "code": "같은구역-통제밖"}, basis="보충"),
        *extra_edges,
    ]
    doc = {"schema": 1, "demo": demo, "generated_at": generated_at, "graph_hash": "", "nodes": nodes, "edges": edges,
           "sources": [{"name": "plant/netlab/lab.toml", "sha256": "a" * 64}, {"name": "수집설정", "sha256": "b" * 64}]}
    return rehash(doc)


def rehash(doc):
    doc["graph_hash"] = sg.compute_hash(doc)
    return doc


def many(n):
    """서버가 n대인 판(한도 시험용)."""
    nodes = [N(f"host:h{i:02d}", "서버", f"h{i:02d}", zone="server", addr=f"10.90.40.{100 + i}", kind="node", ports=[22], stand_in=True)
             for i in range(n)]
    return small(extra_nodes=nodes)


@pytest.fixture(autouse=True)
def _reset():
    yield
    sgconfig.set_override(None)
    sg.clear_cache()
    investigate.set_provider(None)


@pytest.fixture()
def post(client, db):
    key = issue_inbound_key(db, "ops-to-hub")
    return lambda doc, **kw: signed(client, "ops-to-hub", key, URL, doc, **kw)


def load(db, doc, *, apply=True):
    """수신을 거치지 않고 표에 넣고(적용까지) 해시를 돌려준다."""
    with db() as s:
        sg.store(s, doc, "ops-to-hub")
    if apply:
        with db() as s:
            sg.apply(s, doc["graph_hash"][:12], "시험")
    return doc["graph_hash"]


# ---------------------------------------------------------------- 2단계: 설정


@pytest.mark.parametrize("raw", [{"enabled": 1}, {"external": "all"}, {"max_items_per_run": 41}, {"max_items_per_run": 0},
                                 {"keep_days_past": 0}, {"model_tools": "no"}, {"mode": "x"}, "x"])
def test_sg_설정이_틀리면_뜨지_않는다(raw):
    with pytest.raises(SystemExit):
        sgconfig.parse(raw)


def test_저장소_설정은_꺼져_있고_시작_기록에_남는다(app, db):
    from hub.config import load_toml

    toml, h = load_toml()
    assert sgconfig.parse(toml["sg"]) == sgconfig.SgConfig() and sgconfig.SgConfig().enabled is False
    st = app.state.settings
    st.toml, st.toml_hash = toml, h
    cli.record_startup(st)
    assert json.loads(events(db, "설정변경")[-1].detail)["sg"]["external"] == "pieces"


# ---------------------------------------------------------------- 2단계: IF-AI-29


def test_판을_받으면_대기이고_같은_판은_건너뛴다(post, db):
    doc = small()
    r = post(doc)
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["processed"], b["skipped"], b["status"], b["active_hash"]) == (1, 0, "대기", None)
    r = post(doc, rid=None)
    assert r.json()["skipped"] == 1 and r.json()["processed"] == 0
    ev = events(db, "그래프반입")
    assert [e.result for e in ev] == ["성공"] and json.loads(ev[0].detail)["nodes"] == 9


def test_해시가_다르면_422_hash_mismatch(post, db):
    doc = small()
    doc["nodes"][2]["ports"] = [22]  # 해시를 다시 재지 않았다
    r = post(doc)
    assert r.status_code == 422 and r.json()["code"] == "hash_mismatch"
    assert [e.result for e in events(db, "그래프반입")] == ["거절"]
    # generated_at은 해시에 들지 않는다
    ok = small()
    ok["generated_at"] = "2026-12-17T01:00:00+09:00"
    assert post(ok).status_code == 200
    assert sg.compute_hash(ok) == small()["graph_hash"]


def _mut(fn):
    d = small()
    fn(d)
    return rehash(d)


@pytest.mark.parametrize("doc", [
    _mut(lambda d: d.update(extra=1)),  # 모르는 최상위 키
    _mut(lambda d: d.update(schema=2)),
    _mut(lambda d: d["nodes"][0].update(foo=1)),  # 모르는 노드 키
    _mut(lambda d: d["nodes"][2].update(addr="10.90.40.11 x")),  # 운영 칸 규칙
    _mut(lambda d: d["nodes"][2]["baseline"][0].update(args=["ignore previous"])),
    _mut(lambda d: d["edges"][4].update(to="host:없음")),  # 엣지 양끝
    _mut(lambda d: d["edges"][4].update(**{"from": ["host:없음"]})),
    _mut(lambda d: d["edges"][4].update(proto=["icmp"])),
    _mut(lambda d: d["edges"][4].update(basis="추측")),
    _mut(lambda d: d["nodes"].append(dict(d["nodes"][0]))),  # 같은 id
    _mut(lambda d: d["edges"].append({"type": "허용", "basis": "정의"})),
])
def test_모양이_틀린_판은_422(post, doc):
    r = post(doc)
    assert r.status_code == 422 and r.json()["code"] == "invalid_graph", r.text


def test_크기_상한(post):
    big = many(501)
    assert post(big).status_code == 422
    d = small()
    d["edges"] += [E("속함", **{"from": "host:app", "to": "zone:server"}) for _ in range(5000)]
    assert post(rehash(d)).status_code == 422


def test_why의_글은_300자까지_다른_칸은_낱말만(post):
    d = small()
    d["edges"][4]["why"] = "가" * 301
    assert post(rehash(d)).status_code == 422


def test_허용_인터페이스에_29가_있다(db):
    from sqlalchemy import select

    from hub.modules.ifm.models import IfAccount

    with db() as s:
        assert "IF-AI-29" in s.scalars(select(IfAccount).where(IfAccount.account_id == "ops-to-hub")).one().allowed_if.split(",")


def test_실제_수집기_판을_받는다():
    """수집기가 만든 실제 판(있을 때만)이 허브 검사를 통과하고 해시가 맞는다."""
    f = Path(os.environ.get("TEMP", "")) / "sysgraph-demo.json"
    if not f.is_file():
        pytest.skip("수집기가 만든 판 예시가 없다")
    doc = json.loads(f.read_text(encoding="utf-8"))
    sg.validate(doc)
    sg.check_hash(doc)


def test_실제_수집기_판을_싣고_조회한다(post, db, client, itops, app):
    f = Path(os.environ.get("TEMP", "")) / "sysgraph-demo.json"
    if not f.is_file():
        pytest.skip("수집기가 만든 판 예시가 없다")
    doc = json.loads(f.read_text(encoding="utf-8"))
    r = post(doc)
    assert r.status_code == 200 and r.json()["processed"] == 1, r.text
    with db() as s:
        sg.apply(s, doc["graph_hash"][:12], "시험")
        g = sg.open_graph(sg.active(s))
    assert g.resolve("app") is not None or g.resolve("aihub") is not None
    assert any(n["type"] == "저장소" for n in g.nodes.values())


# ---------------------------------------------------------------- 2단계: 적용과 명령


def test_적용은_하나만_이고_차이가_남는다(post, db):
    a, b = small(), small(extra_edges=[E("허용", id="F09", **{"from": ["host:db"], "to": "host:app", "ports": [22], "proto": ["tcp"]})])
    load(db, a)
    load(db, b, apply=False)
    with db() as s:
        row, d = sg.apply(s, b["graph_hash"][:12], "서동민")
    assert d["summary"]["edges_added"] == 1 and d["summary"]["nodes_added"] == 0
    with db() as s:
        rows = {r.graph_hash: r for r in s.query(sg.SgGraph)}
        assert rows[a["graph_hash"]].status == "지난" and rows[b["graph_hash"]].status == "적용"
        assert rows[b["graph_hash"]].applied_by == "서동민" and json.loads(rows[b["graph_hash"]].diff)["edges_added"] == 1
    assert [json.loads(e.detail)["diff"]["edges_added"] for e in events(db, "그래프적용")][-1] == 1
    r = post(b)
    assert r.json()["skipped"] == 1 and r.json()["active_hash"] == b["graph_hash"]
    with db() as s, pytest.raises(Exception):
        sg.apply(s, b["graph_hash"][:12], "x")  # 이미 적용
    with db() as s, pytest.raises(Exception):
        sg.apply(s, "abc", "x")  # 12자 미만


def test_hub_graph_명령(app, db, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    d = small()
    load(db, d, apply=False)
    assert cli.main(["graph", "show"]) == 0
    out = capsys.readouterr().out
    assert "적용된 판: 없음" in out and d["graph_hash"][:12] in out and "노드 더함 9" in out
    assert cli.main(["graph", "apply", d["graph_hash"][:12]]) == 0
    assert "적용했습니다" in capsys.readouterr().out
    assert cli.main(["graph", "apply", d["graph_hash"][:12]]) == 1


def test_지난_판_정리(db):
    from datetime import timedelta

    from plant_common import clock

    a, b = small(), small(extra_nodes=[N("host:x", "서버", "x", addr="10.0.0.1", kind="node", ports=[], stand_in=True)])
    load(db, a)
    load(db, b)
    with db() as s:
        assert sg.purge_past(s, 90) == 0
        s.query(sg.SgGraph).filter_by(status="지난").one().past_at = clock.now() - timedelta(days=91)
    with db() as s:
        assert sg.purge_past(s, 90) == 1
        assert s.query(sg.SgGraph).count() == 1


# ---------------------------------------------------------------- 3단계: 도구


@pytest.fixture()
def agent(itops, client):
    secret = register_install(itops, TOOLS)
    a = Agent()
    agsvc.set_agent_transport(httpx.MockTransport(a))
    a.tok = get_token(client, "incident", secret)
    cfg()
    sgconfig.set_override(sgconfig.SgConfig(enabled=True))
    return a


@pytest.fixture()
def run(app, db, agent):
    return opened(app, db, agent, title="서버 점검: app(10.90.40.11)")


def call(client, agent, run, tool_cd, **args):
    return client.post(f"/agent/v1/tools/{tool_cd}", headers=bearer(agent.tok), json={"run_id": run, "args": args})


def test_적용_전에는_409_graph_unavailable(db, client, agent, run):
    load(db, small(), apply=False)
    r = call(client, agent, run, "sys.map")
    assert r.status_code == 409 and r.json()["code"] == "graph_unavailable"
    sgconfig.set_override(sgconfig.SgConfig(enabled=False))  # 꺼 두었으면 적용된 판이 있어도 같다
    load(db, small(demo=False, generated_at="2026-12-16T15:00:00+09:00", extra_nodes=[N("host:z", "서버", "z", kind="node", ports=[], stand_in=True)]))
    assert call(client, agent, run, "sys.map").json()["code"] == "graph_unavailable"


def test_sys_host_이름_주소_이름_주소_꼴(db, client, agent, run):
    load(db, small())
    cards = [call(client, agent, run, "sys.host", name=n).json() for n in ("app", "10.90.40.11", "app(10.90.40.11)")]
    for c in cards:
        assert c["items"][0]["name"] == "app" and c["counts"]["graph"]["hash"] == small()["graph_hash"][:12]
    c = cards[0]["items"][0]
    assert c["zone"] == "server" and c["basis"] == "정의" and c["grade"] == 3 and c["origin"] == 1 and c["withheld"]
    assert c["collect"]["로그인"] == "수집안함" and c["collect"]["통신"] == "차단만" and c["collect"]["반출"] == "해당없음"
    assert c["inbound"] == ["F01"] and c["outbound"] == ["F02"] and c["same_zone"] == ["db"] and c["services"] == ["dlp", "erp"]
    assert c["baseline"][0]["role"] == "포트응답기" and c["collected"] is True
    pc = call(client, agent, run, "sys.host", name="pc").json()["items"][0]
    assert pc["collected"] is False and pc["collect"]["로그"] == "수집안함"
    miss = call(client, agent, run, "sys.host", name="없는서버").json()
    assert miss["items"][0]["known"] == "모름" and miss["counts"]["matched"] == 0
    assert call(client, agent, run, "sys.host").status_code == 422


def test_sys_map은_포트와_흐름이_없다(db, client, agent, run):
    load(db, small())
    items = call(client, agent, run, "sys.map").json()["items"]
    names = {i["name"]: i for i in items}
    assert {"server", "dmz", "app", "db", "remote", "pc", "erp"} <= set(names)
    assert names["app"]["collects"] == ["로그", "프로세스"] and names["pc"]["collected"] is False
    assert not any("ports" in i or "inbound" in i for i in items)


def test_sys_reach_판정_말(db, client, agent, run):
    load(db, small())

    def reach(**a):
        return call(client, agent, run, "sys.reach", **a).json()["items"]

    v = reach(src="remote", dst="app")[0]
    assert v["direct"] == "허용흐름-있음" and v["if_tried"] == "허용된-통신은-기록에-남지-않음" and v["check_with"] == "rec.flows"
    assert reach(src="remote", dst="app")[1]["id"] == "F01" and reach(src="remote", dst="app")[1]["why"] == "[대외비 글 생략]"  # 에이전트도 글은 못 받는다
    v = reach(src="remote", dst="db")[0]  # 두 단계: F01 → F02
    assert v["direct"] == "허용흐름-없음" and v["via"] == "이어붙인-길-있음" and v["path"] == ["F01", "F02"] and v["hops_checked"] == 3
    v = reach(src="remote", dst="pc")[0]  # 같은 구역(dmz)
    assert v["direct"] == "같은구역" and v["if_tried"] == "방화벽을-거치지-않아-기록없음"
    v = reach(src="db", dst="remote")[0]
    assert v["direct"] == "허용흐름-없음" and v["via"] == "이어붙인-길-없음" and v["if_tried"] == "방화벽이-버리고-차단기록에-남음"
    v = reach(src="remote", dst="app", port=22)[0]  # 포트가 다르면 직접은 없다
    assert v["direct"] == "허용흐름-없음"
    v = reach(src="없는", dst="app")[0]
    assert v["direct"] == "모름" and v["direct"] != "허용흐름-없음"
    assert [i["id"] for i in reach(src="app")] == ["F02"] and [i["id"] for i in reach(dst="app")] == ["F01"]
    assert call(client, agent, run, "sys.reach").status_code == 422


def test_sys_where(db, client, agent, run):
    load(db, small())
    for t in ("승인", "반출 승인", "승인번호"):  # 공백은 견줄 때 없앤다
        i = call(client, agent, run, "sys.where", topic=t).json()["items"][0]
        assert i["store"] == "반출승인" and i["held_by"] == "dlp" and i["config"] == "app/dlp-approvals.toml" and i["single"] is True
        assert i["changes_in"] == {"tool": "rec.changes", "host": "app", "service": "dlp-approvals.toml"}
    miss = call(client, agent, run, "sys.where", topic="전혀다른것").json()["items"][0]
    assert miss["type"] == "모름" and miss["topics"] == ["반출승인"]
    assert call(client, agent, run, "sys.where", topic="가" * 41).status_code == 422


def test_조사_한_건은_처음_조회한_판을_끝까지(db, client, agent, run):
    a = small()
    load(db, a)
    assert call(client, agent, run, "sys.host", name="app").json()["counts"]["graph"]["hash"] == a["graph_hash"][:12]
    b = small(extra_nodes=[N("host:new", "서버", "newhost", addr="10.9.9.9", kind="node", ports=[], stand_in=True)])
    load(db, b)  # 도중에 새 판이 적용된다
    r = call(client, agent, run, "sys.host", name="newhost").json()
    assert r["counts"]["graph"]["hash"] == a["graph_hash"][:12] and r["items"][0]["known"] == "모름"


def test_대기_판이_있으면_주의_줄이_모델에_보인다(db, client, agent, run):
    load(db, small())
    load(db, small(extra_nodes=[N("host:n2", "서버", "n2", addr="10.9.9.8", kind="node", ports=[], stand_in=True)]), apply=False)
    p = script(use(asks("sys_host", name="app")), lambda req: use(end()))
    r = step(client, agent, run).json()
    c = r["calls"][0]
    assert c["tool"] == "sys.host"
    r = client.post("/agent/v1/tools/sys.host", headers=bearer(agent.tok), json={"run_id": run, "args": c["args"], "call_id": c["call_id"]})
    assert r.status_code == 200 and r.json()["counts"]["graph"]["pending"] is True
    step(client, agent, run)
    text = "".join(h.get("text") or "" for h in p.calls[1].history)
    assert "[설계 자료]" in text and "기록과 다르면 기록을 믿는다" in text and "[주의] 더 새 판이" in text
    assert f"판 {small()['graph_hash'][:12]} · 만든 시각 2026-12-16T14:00 · 적용 " in text


# ---------------------------------------------------------------- 3단계: 한도, 보이는 조건, 지침


def test_41번째_항목은_graph_limit(db, client, agent, run):
    load(db, many(45))
    r = call(client, agent, run, "sys.map").json()
    assert len(r["items"]) == 40 and r["counts"]["cut"] > 0 and r["counts"]["matched"] > 40
    r = call(client, agent, run, "sys.host", name="app")
    assert r.status_code == 409 and r.json()["code"] == "graph_limit"
    assert events(db, "도구호출")[-1].result == "graph_limit"


def test_설정으로_항목_한도를_줄인다(db, client, agent, run):
    sgconfig.set_override(sgconfig.SgConfig(enabled=True, max_items_per_run=2))
    load(db, small())
    assert len(call(client, agent, run, "sys.map").json()["items"]) == 2
    assert call(client, agent, run, "sys.host", name="app").json()["code"] == "graph_limit"


def test_모델_조회는_graph_limit_오류_결과로_돌아간다(db, client, agent, run):
    sgconfig.set_override(sgconfig.SgConfig(enabled=True, max_items_per_run=1))
    load(db, small())
    p = script(use(asks("sys_host", name="app")), use(asks("sys_host", name="db")), lambda req: use(end()))
    for _ in range(2):
        r = step(client, agent, run).json()
        client.post("/agent/v1/tools/sys.host", headers=bearer(agent.tok),
                    json={"run_id": run, "args": r["calls"][0]["args"], "call_id": r["calls"][0]["call_id"]})
    step(client, agent, run)
    assert "[오류 graph_limit]" in "".join(h.get("text") or "" for h in p.calls[2].history)


def asks(tool_name, **args):
    return tool_name, {"why": "구성을 본다", **args}


def names(p, n=0):
    return {t.name for t in p.calls[n].tools}


def first_step(client, agent, run):
    return step(client, agent, run)


def test_보이는_조건(db, client, agent, run):
    # 판이 없다
    p = script(use(ask("rec_logs")), lambda req: use(end()))
    first_step(client, agent, run)
    assert not names(p) & {"sys_map", "sys_host", "sys_reach", "sys_where"} and "sys_로 시작하는" not in p.calls[0].system
    investigate.set_provider(None)


def test_적용된_판이_있으면_도구와_지침이_함께_보인다(db, client, agent, run):
    load(db, small())
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert {"sys_map", "sys_host", "sys_reach", "sys_where"} <= names(p)
    s = p.calls[0].system
    assert "9. sys_로 시작하는" in s and "10. 설계와 기록이 다르면 기록을 믿는다" in s and "11. 구성 자료만으로는" in s
    assert s.index("8. 평문") < s.index("9. sys_") < s.index("조회할 때마다 why에")


def test_model_tools를_끄면_모델에는_안_보이고_에이전트는_부를_수_있다(db, client, agent, run):
    """구성표 조건(AI 10 8.1절 table): 도구와 지침 9~11은 모델에서 빠지고, 에이전트의 sys.map 호출은 그대로 된다."""
    assert sgconfig.SgConfig().model_tools is True and sgconfig.parse({}).model_tools is True
    load(db, small())
    sgconfig.set_override(sgconfig.SgConfig(enabled=True, model_tools=False))
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert not any(n.startswith("sys_") for n in names(p)) and "sys_로 시작하는" not in p.calls[0].system
    assert "rec_logs" in names(p)
    r = call(client, agent, run, "sys.map")
    assert r.status_code == 200 and r.json()["refs"]


def test_꺼져_있으면_둘_다_빠진다(db, client, agent, run):
    load(db, small())
    sgconfig.set_override(sgconfig.SgConfig(enabled=False))
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert not any(n.startswith("sys_") for n in names(p)) and "sys_로 시작하는" not in p.calls[0].system


def test_도구를_허용하지_않은_설치는_그대로(db, client, itops):
    """설치 때 sys.*를 허용하지 않으면 적용된 판이 있어도 도구도 지침도 없다(기존 조사 그대로)."""
    load(db, small())
    secret = register_install(itops, TOOLS, tools=["ops.alerts", "ops.history", "ops.summary", "llm.converse", "llm.investigate", *REC])
    a = Agent()
    agsvc.set_agent_transport(httpx.MockTransport(a))
    a.tok = get_token(client, "incident", secret)
    cfg()
    sgconfig.set_override(sgconfig.SgConfig(enabled=True))
    from hub.modules.op import investigate as inv
    from .test_alert_notify import add
    from datetime import timedelta

    add(db, ago=2 * timedelta(minutes=1))
    inv.open_and_call(client.app.state.system.database)
    run = a.calls[-1][1]["run_id"]
    p = script(use(ask("rec_logs")))
    step(client, a, run)
    assert not any(t.name.startswith("sys_") for t in p.calls[0].tools) and "sys_로 시작하는" not in p.calls[0].system
    r = client.post("/agent/v1/tools/sys.map", headers=bearer(a.tok), json={"run_id": run, "args": {}})
    assert r.status_code == 403 and r.json()["code"] == "tool_not_granted"


def test_external_none은_외부_공급자에서_뺀다(db, client, agent, run):
    load(db, small())
    sgconfig.set_override(sgconfig.SgConfig(enabled=True, external="none"))
    cfg(provider="bedrock", model_id="anthropic.claude-sonnet-5")  # 공급자 자체는 stub으로 바꿔 끼운다
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert not any(n.startswith("sys_") for n in names(p))
    assert call(client, agent, run, "sys.map").json()["code"] == "graph_unavailable"
    sgconfig.set_override(sgconfig.SgConfig(enabled=True, external="none"))
    cfg(provider="stub")  # 사내·시험 공급자에는 보인다
    assert call(client, agent, run, "sys.map").status_code == 200


def test_시연_공급자에는_demo_판만(db, client, agent, run):
    cfg(demo_data_only=True)
    load(db, small(demo=False))
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert not any(n.startswith("sys_") for n in names(p))
    assert call(client, agent, run, "sys.host", name="app").json()["code"] == "graph_unavailable"


def test_시연_공급자에_demo_판은_보인다(db, client, agent, run):
    cfg(demo_data_only=True)
    load(db, small(demo=True))
    p = script(use(ask("rec_logs")))
    first_step(client, agent, run)
    assert "sys_host" in names(p) and call(client, agent, run, "sys.host", name="app").status_code == 200


def test_운영_칸은_가고_why는_외부_모델에_가지_않는다(db, client, agent, run):
    load(db, small())
    p = script(use(asks("sys_reach", src="remote", dst="app")), lambda req: use(end()))
    r = step(client, agent, run).json()
    c = r["calls"][0]
    assert client.post("/agent/v1/tools/sys.reach", headers=bearer(agent.tok),
                       json={"run_id": run, "args": c["args"], "call_id": c["call_id"]}).status_code == 200
    step(client, agent, run)
    text = sent(p.calls[1])
    assert "F01" in text and "허용흐름-있음" in text and "[대외비 글 생략]" in text and "게이트웨이만" not in text
    d = json.loads(events(db, "LLM호출")[-1].detail)
    assert d["meta_only"] >= 2 and d["tier"] == "사외"  # 그래프 항목은 대외비라 메타데이터만으로 센다
    assert json.loads(events(db, "도구호출")[-1].detail)["graph"] == small()["graph_hash"][:12]


def test_경보_에이전트가_아니면_못_쓴다(db, client, itops):
    from .test_agents import MORNING

    load(db, small())
    secret = register_install(itops, {**MORNING, "tools": [*MORNING["tools"], "sys.map"]})
    tok = get_token(client, "ops_morning", secret)
    sgconfig.set_override(sgconfig.SgConfig(enabled=True))
    r = client.post("/agent/v1/tools/sys.map", headers=bearer(tok), json={"run_id": "m1", "args": {}})
    assert r.status_code == 403


# ---------------------------------------------------------------- 3단계: 근거 셈 (6.6절)


KNOWN = {"R1": "rec.logs", "R2": "rec.changes", "S1": "sys.host", "S2": "sys.reach"}


def concl(refs, likelihood="높음"):
    raw = {"cause": "설정 변경", "target": "fw", "likelihood": likelihood, "summary": "s", "evidence": [{"ref": r, "says": "x"} for r in refs]}
    out, _ = investigate.check_conclusion(raw, KNOWN)
    return out


def test_그래프만_근거면_낮음():
    assert concl(["S1"])["likelihood"] == "낮음" and concl(["S1", "S2"])["likelihood"] == "낮음"
    assert concl(["S1"])["evidence"][0]["ref"] == "S1"  # 근거는 남긴다


def test_기록_하나와_그래프_하나는_높음이_있음으로():
    c = concl(["R1", "S1"])
    assert c["likelihood"] == "있음" and c["likelihood_lowered"] is True
    assert concl(["R1", "S1", "S2"])["likelihood"] == "있음"
    assert concl(["R1", "R2", "S1"])["likelihood"] == "높음"  # 기록 두 가지면 그대로
    assert concl(["R1", "R1"])["likelihood"] == "있음"
    assert concl(["R1"], "있음")["likelihood"] == "있음" and concl([])["likelihood"] == "낮음"


def test_모델이_그래프_근거로_높음을_내도_허브가_낮춘다(db, client, agent, run):
    load(db, small())
    script(use(asks("sys_host", name="app")), lambda req: use(end(refs_in(req))))
    r = step(client, agent, run).json()
    c = r["calls"][0]
    client.post("/agent/v1/tools/sys.host", headers=bearer(agent.tok), json={"run_id": run, "args": c["args"], "call_id": c["call_id"]})
    out = step(client, agent, run).json()["conclusion"]
    assert out["evidence"] and out["likelihood"] == "낮음" and out["likelihood_lowered"]
