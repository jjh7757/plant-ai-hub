"""조사 화면의 "가설과 확인" 표(AI 19 6절)를 눈으로 보려고 임시 허브를 띄우는 스크립트. 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.

**화면 확인용이다. 성능이나 조사 결과를 보이는 자료가 아니다.** `kb_preview_serve.py`와 같은 준비에 가설 장치(`hypotheses = "mark"`)를 켜고,
가짜 모델(정해 둔 대본)이 기록 조회 → 지식 검색 → 가설 둘 → 기록 조회 → 결론(채택 하나, 버림 하나)을 내게 한다.

    cd plant/hub/backend; uv run python tests/hypo_preview_serve.py [--port 8791]

화면이 바뀌었으면 먼저 `npm run build -w hub-frontend`(plant 폴더). 끝내려면 Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
PLANT = BACKEND.parents[1]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("HUB_DRILL_PER_DAY", "unlimited")

KB_PACK = PLANT / "tools" / "kb" / "kb-pack"
if not (KB_PACK / "manifest.json").exists():  # kb-pack은 커밋되지 않는 반입 자료라 kb 작업 폴더에만 있을 수 있다
    KB_PACK = PLANT.parent / ".claude" / "worktrees" / "kb" / "plant" / "tools" / "kb" / "kb-pack"
MANIFEST = PLANT / "agents" / "incident" / "manifest.json"
LOADER, APPLIER, VIEWER = "130001", "120015", "150012"
SEARCH = ("lateral movement remote services port scan network service discovery", "보안")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8791)
    p.add_argument("--sysgraph", default=None, help="수집기가 만든 구성 정보 파일(없으면 시험의 작은 판)")
    args = p.parse_args(argv)
    if not (KB_PACK / "manifest.json").exists():
        raise SystemExit(f"{KB_PACK}에 kb-pack이 없습니다(반입 단말에서 만든 자료).")

    import httpx
    import uvicorn
    from fastapi.testclient import TestClient

    from plant_common import clock
    from plant_common.codes import code
    from plant_common.db import Database
    from plant_common.security import hash_password

    from hub.config import Settings
    from hub.db import Base
    from hub.main import create_app
    from hub.modules.ag import services as agsvc
    from hub.modules.kb import config as kbconfig
    from hub.modules.kb import release as kbrel
    from hub.modules.lg import config as lgconfig
    from hub.modules.lg import investigate
    from hub.modules.lg.providers import StubInvestigator
    from hub.modules.op import drill
    from hub.modules.op import investigate as inv
    from hub.modules.sy.models import SyEmp, SyGroup, SyUser
    from hub.modules.sy.services import add_member
    from hub.seed import run_all
    from tests.conftest import PASSWORD

    work = Path(tempfile.mkdtemp(prefix="hypo_preview_"))
    settings = Settings(database_url=f"sqlite:///{(work / 'hub.db').as_posix()}", secret_key="preview-secret", enc_key="preview-enc-key",
                        admin_password="Hub!Admin2026", secure_cookie=False, mail_log=str(work / "mail.log"))
    database = Database(settings.database_url)
    app = create_app(settings, database)
    Base.metadata.create_all(database.engine)
    with database.session() as s:
        run_all(s)

    def make_user(emp_no: str, groups: list[str], name: str) -> None:
        with database.session() as s:
            s.add(SyEmp(emp_no=emp_no, emp_name=name, email=f"{emp_no}@example.invalid", emp_kind=code("2001", "내부사원", session=s),
                        work_status=code("2003", "재직", session=s)))
            s.flush()
            u = SyUser(user_id=emp_no, emp_no=emp_no, login_status=code("1001", "사용", session=s), fail_count=0, pw_hash=hash_password(PASSWORD))
            s.add(u)
            s.flush()
            for g in groups:
                add_member(s, u.user_seq, g, auto=g in ("EMP", "EXT"))

    make_user(APPLIER, ["EMP", "IT-OPS"], "서동민")
    make_user(LOADER, ["EMP", "IT-OPS"], "자료반입자")
    make_user(VIEWER, ["EMP"], "김도윤")
    with database.session() as s:
        for g in s.query(SyGroup).filter(SyGroup.group_cd == "IT-OPS"):
            g.mfa_login = False  # 미리 보기 DB에서만

    # 허브 설정: 단계별 조사 + 가설 장치(mark: 목록과 표기만, 되묻지 않는다) + 지식 검색
    lgconfig.set_override(lgconfig.parse({"investigate": {"enabled": True, "hypotheses": "mark"}}))
    kbconfig.set_override(kbconfig.KbConfig(enabled=True))
    row = kbrel.load(database, KB_PACK, LOADER)
    with database.session() as s:
        kbrel.apply(s, row.pack_hash[:12], APPLIER, via="미리 보기")
    from hub.modules.sg import config as sgconfig
    from hub.modules.sg import graph as sg

    sgconfig.set_override(sgconfig.SgConfig(enabled=True))
    if args.sysgraph:
        doc = json.loads(Path(args.sysgraph).read_text(encoding="utf-8"))
        sg.validate(doc)
        sg.check_hash(doc)
    else:
        from tests.test_sysgraph import E, small

        doc = small(extra_edges=[E("수집", **{"from": "host:app", "kind": "변경", "state": "수집"}, basis="수집설정")])
    with database.session() as s:
        sg.store(s, doc, "ops-to-hub")
        sg.apply(s, doc["graph_hash"][:12], "미리 보기")

    class FakeAgent:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def __call__(self, req: httpx.Request) -> httpx.Response:
            self.calls.append(json.loads(req.content))
            return httpx.Response(200, json={"ok": True})

    fake = FakeAgent()
    agsvc.set_agent_transport(httpx.MockTransport(fake))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    web = TestClient(app, base_url="http://127.0.0.1")
    r = web.post("/api/v1/auth/login", json={"user_id": APPLIER, "password": PASSWORD})
    assert r.status_code == 200 and r.json()["next"] != "mfa", r.text
    web.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert web.post("/api/v1/ag/agents", json={"manifest": manifest}).status_code == 200
    r = web.post(f"/api/v1/ag/agents/{manifest['agent_cd']}/install", json={"tools": manifest["tools"], "audience": manifest["audience"]})
    assert r.status_code == 200, r.text
    r = TestClient(app).post("/agent/v1/token", json={"agent_cd": manifest["agent_cd"], "secret": r.json()["secret"]})
    assert r.status_code == 200, r.text
    head = {"Authorization": f"Bearer {r.json()['access_token']}"}
    agent = TestClient(app)

    with database.session() as s:
        seq = drill._open(s, "planted", APPLIER, False)
    inv.call_one(database, seq)
    run = fake.calls[-1]["run_id"]

    def post(path: str, **body):
        r = agent.post(path, headers=head, json={"run_id": run, **body})
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
        return r.json()

    alerts = post("/agent/v1/tools/ops.alerts", args={"min_severity": "하"})
    seen: dict[str, list[str]] = {}

    def give(out: dict) -> list[dict]:
        res = []
        for c in out.get("calls") or []:
            res.append(post(f"/agent/v1/tools/{c['tool']}", args=c["args"], call_id=c["call_id"]))
            seen[c["tool"]] = res[-1]["refs"]
        return res

    use = StubInvestigator.use

    def hypos(req):
        proc, flow, card = seen["rec.processes"], seen["rec.flows"], seen["kb.search"]
        assert proc and flow and card, (proc, flow, card)
        return use(("hypothesize", {"items": [
            {"name": "app 서버의 낯선 프로그램이 내부를 훑음", "nature": "침해", "host": "app", "card": card[0], "basis": [proc[0], flow[0]]},
            {"name": "점검 도구나 설정 실수로 접속이 늘어남", "nature": "장애·실수", "host": "app", "basis": [flow[0]]}]}))

    def final(req):
        return use(("conclude", {
            "cause": "app 서버에서 낯선 프로그램이 다른 서버를 훑는 내부 탐색", "target": "app", "likelihood": "높음",
            "summary": "미리 보기용 가짜 모델의 결론입니다. 가설과 확인 표가 화면에 어떻게 보이는지 확인하는 용도입니다.",
            "evidence": [{"ref": r, "says": "조사 중에 조회한 기록"} for r in seen["rec.processes"][:1] + seen["rec.flows"][:1]],
            "references": [{"ref": r, "why": "경보의 움직임이 알려진 공격 기법의 설명과 맞는지 견주려고 참고했습니다."} for r in seen["kb.search"][:2]],
            "rejected": [{"name": "점검 도구의 정상 동작", "why": "이름을 속인 프로그램이 같은 시각에 돌고 있었다"}],
            "unknowns": ["누가 프로그램을 넣었는지"], "steps": ["app 서버의 프로그램 목록을 확인한다"],
            "hypotheses": [
                {"id": "H1", "verdict": "채택", "why": "낯선 프로그램이 돌던 시각에 같은 서버가 내부로 접속을 늘렸다."},
                {"id": "H2", "verdict": "버림", "why": "점검 일정이나 설정 변경 기록과 맞지 않았다."}]}))

    investigate.set_provider(StubInvestigator([
        use(("rec_processes", {"why": "경보 시각에 돌던 프로그램을 본다", "host": "app"})),
        use(("rec_flows", {"why": "app이 어디로 접속했는지 본다", "src": "app"})),
        use(("kb_search", {"why": "이 움직임이 알려진 공격 기법인지 찾는다", "query": SEARCH[0], "area": SEARCH[1]})),
        hypos,
        use(("rec_changes", {"why": "점검·설정 변경이 있었는지 본다", "host": "app"})),
        final]))
    out = post("/agent/v1/llm/investigate", data_refs=alerts["refs"], note="규칙: 포트 탐색")
    give(out)
    out = post("/agent/v1/llm/investigate")
    give(out)
    out = post("/agent/v1/llm/investigate")
    cards = give(out)[0]
    assert len(cards["refs"]) >= 2, f"검색 결과가 {len(cards['refs'])}장뿐입니다. SEARCH를 고쳐 주십시오."
    out = post("/agent/v1/llm/investigate")  # hypothesize는 허브 안에서 처리하고 같은 요청에서 모델을 다시 부른다(다음 조회가 온다)
    give(out)
    c = post("/agent/v1/llm/investigate").get("conclusion")
    assert c is not None, "결론이 나오지 않았습니다"
    assert c.get("hypotheses") and c.get("checklist"), c
    print(f"결론: 가설 {len(c['hypotheses'])}개, check_gaps={c['check_gaps']}, likelihood={c['likelihood']}, rejected_unchecked={c['rejected_unchecked']}", flush=True)
    for h in c["hypotheses"]:
        print(f"  {h['id']} {h['nature']} {h['name']} -> {h['verdict']} (card={h['card']}, host={h['host']})", flush=True)
    for i in c["checklist"]:
        print(f"  {i['hypothesis']} {i['id']} {i['record']} {i['host']} {i['state']}", flush=True)

    ev = [e["ref"] for e in c["evidence"]]
    sections = [
        {"title": "사내에서 포트 탐색 의심: app", "lines": ["단계별 조사", "규칙 판정 · 포트 탐색"]},
        {"title": "[모델 의견] 원인", "lines": [f"{c['cause']} (가능성 {c['likelihood']})", f"손댈 대상: {c['target']}", c["summary"],
                                           *[f"· 근거: {e['says']} [{e['ref']}]" for e in c["evidence"]], "(모델이 작성한 의견입니다. 원인 판정과 조치는 담당자가 합니다.)"],
         "model": True},
        {"title": "[모델 의견] 버린 가설", "lines": [f"· {x['name']}: {x['why']}" for x in c["rejected"]], "model": True},
        {"title": "추가 확인 필요", "lines": [f"· {x}" for x in c["unknowns"]]},
    ]
    res = agent.post("/agent/v1/investigations", headers=head, json={
        "run_id": run, "sections": sections, "causes": [{"name": c["cause"], "likelihood": c["likelihood"]}],
        "refs": list(dict.fromkeys([*alerts["refs"], *ev])), "references": c.get("references") or []})
    assert res.status_code == 200, res.text
    inv_seq = res.json()["inv_seq"]
    d = web.get(f"/api/v1/op/investigations/{inv_seq}")
    assert d.status_code == 200, d.text
    body = d.json()
    assert body.get("hypotheses") and body.get("checklist") is not None and "check_gaps" in body, list(body)
    print(f"화면 응답: 가설 {len(body['hypotheses'])}개, 확인 항목 {len(body['checklist'])}개, check_gaps={body['check_gaps']}", flush=True)
    print(f"미리 보기 허브: http://127.0.0.1:{args.port}/investigations/{inv_seq}", flush=True)
    print(f"로그인: 사번 {APPLIER}, 비밀번호는 tests/conftest.py의 PASSWORD. 임시 폴더 {work}", flush=True)
    print("화면 확인용입니다. 성능이나 조사 결과를 보이는 자료가 아닙니다.", flush=True)
    clock.set_frozen(None)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
