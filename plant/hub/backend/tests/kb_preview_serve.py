"""조사 화면의 "참고한 자료" 칸을 눈으로 보려고 임시 허브를 띄우는 스크립트. 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.

**화면 확인용이다. 성능이나 조사 결과를 보이는 자료가 아니다.**

    cd plant/hub/backend; uv run python tests/kb_preview_serve.py [--port 8790]

하는 일(모두 이 프로세스 안, 임시 폴더의 SQLite. 요금·외부 호출 없음):
1. 허브 시드와 시험용 직원을 만든다: IT-OPS `120015`(화면에 로그인), `130001`(자료를 싣는 사람), 일반 직원 `150012`.
   비밀번호는 `tests/conftest.py`의 `PASSWORD`다. 미리 보기 DB에서만 IT-OPS 그룹의 로그인 2단계 인증을 꺼 둔다(메일 인증번호를 읽지 않고 들어가려고).
2. `[kb]`를 켜고 실제 자료 묶음 `plant/tools/kb/kb-pack`을 `130001`이 싣고 `120015`가 적용한다(문턱은 `hub.toml` 기본 9.0 그대로).
3. 경보 에이전트(`agents/incident/manifest.json`)를 등록·설치한다(에이전트 호출은 가짜 전송으로 받는다).
4. 허브가 가진 조사 체험 자료 `demo/drills/planted.json`의 경보·기록을 지금 시각으로 옮겨 조사 한 건을 연다(새 사고를 꾸미지 않는다).
5. 가짜 모델(정해 둔 대본)이 기록 조회 → `kb.search` → `kb.related`(첫 카드의 번호, `host` app) → 기록 조회 → 결론을 낸다. 결론에는 검색에서 나오지 않은 기법 번호를 일부러 하나 적어
   허브가 지우는 것을 보인다. 에이전트가 올리는 것과 같은 길(`POST /agent/v1/investigations`)로 조사 기록을 제출한다.
   구성 정보(`[sg]`)를 켜고 판 하나를 싣는다: `--sysgraph 파일`(수집기 `plantcollect graph build --demo --out`)을 주면 그 판, 없으면 허브 시험의 작은 판
   (`tests/test_sysgraph.py`의 `small()`에 app의 변경 수집을 더한 것). 그래서 `kb.related`의 수집 상태가 `모름`이 아니라 그 판의 값으로 나온다.
6. 빌드한 화면(`plant/hub/frontend/dist`)과 함께 `127.0.0.1`에서 허브를 띄운다. 화면이 바뀌었으면 먼저 `npm run build -w hub-frontend`(plant 폴더).

모델 이름은 조사 과정 탭에 `stub.investigate-1`로 나온다(가짜 모델로 만든 것). 끝내려면 Ctrl+C.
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
os.environ.setdefault("HUB_DRILL_PER_DAY", "unlimited")  # 조사 체험 자료를 여는 함수가 쓴다(서버 환경 변수)

KB_PACK = PLANT / "tools" / "kb" / "kb-pack"
MANIFEST = PLANT / "agents" / "incident" / "manifest.json"
LOADER, APPLIER, VIEWER = "130001", "120015", "150012"
SEARCH = ("lateral movement remote services port scan network service discovery", "보안")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8790)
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

    work = Path(tempfile.mkdtemp(prefix="kb_preview_"))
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

    # 허브 설정: 단계별 조사와 지식 검색을 켠다(공급자는 아래에서 가짜 모델로 고정)
    lgconfig.set_override(lgconfig.parse({"investigate": {"enabled": True}}))
    kbconfig.set_override(kbconfig.KbConfig(enabled=True))
    row = kbrel.load(database, KB_PACK, LOADER)
    with database.session() as s:
        kbrel.apply(s, row.pack_hash[:12], APPLIER, via="미리 보기")
    # 구성 정보: kb.related의 수집 상태가 읽을 판(AI 10). 꺼 두면 상태는 `모름`이다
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

    # 조사 한 건을 연다(조사 체험 자료 planted의 경보·기록을 지금 시각으로 옮긴다)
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
        for c in out["calls"]:
            res.append(post(f"/agent/v1/tools/{c['tool']}", args=c["args"], call_id=c["call_id"]))
            seen[c["tool"]] = res[-1]["refs"]
        return res

    use = StubInvestigator.use
    holder: dict = {}

    def final(req):
        shown = " ".join(h.get("text") or "" for h in req.history)
        extra = next(t for t in ("T1021", "T1078", "T1190", "T1133") if t not in shown)  # 검색에서 나오지 않은 기법 번호
        holder["extra"] = extra
        return use(("conclude", {
            "cause": f"app 서버에서 낯선 프로그램이 다른 서버를 훑는 내부 탐색({extra})", "target": "app", "likelihood": "있음",
            "summary": "미리 보기용 가짜 모델의 결론입니다. 조회한 기록과 참고한 자료가 화면에 어떻게 보이는지 확인하는 용도입니다.",
            "evidence": [{"ref": r, "says": "조사 중에 조회한 기록"} for r in (seen.get("rec.processes") or [])[:1] + (seen.get("rec.flows") or [])[:1]],
            "references": [{"ref": r, "why": "경보의 움직임이 알려진 공격 기법의 설명과 맞는지 견주려고 참고했습니다."} for r in seen["kb.search"][:2]],
            "rejected": [{"name": "점검 도구의 정상 동작", "why": "이름을 속인 프로그램이 같은 시각에 돌고 있었다"}],
            "unknowns": ["누가 프로그램을 넣었는지"], "steps": ["app 서버의 프로그램 목록을 확인한다"]}))

    def related(req):  # 직전 검색 결과의 첫 카드 번호로 그 서버에서 볼 기록을 묻는다
        import re

        tid = re.search(r'"id":"(T\d{4}(?:\.\d{3})?)"', [h for h in req.history if h["role"] == "tool"][-1]["text"]).group(1)
        holder["related"] = tid
        return use(("kb_related", {"why": "이 수법을 app에서 확인할 기록을 찾는다", "id": tid, "host": "app"}))

    investigate.set_provider(StubInvestigator([
        use(("rec_processes", {"why": "경보 시각에 돌던 프로그램을 본다", "host": "app"})),
        use(("kb_search", {"why": "이 움직임이 알려진 공격 기법인지 찾는다", "query": SEARCH[0], "area": SEARCH[1]})),
        related,
        use(("rec_flows", {"why": "app이 어디로 접속했는지 본다", "src": "app"})),
        final]))
    out = post("/agent/v1/llm/investigate", data_refs=alerts["refs"], note="규칙: 포트 탐색")
    give(out)
    out = post("/agent/v1/llm/investigate")
    cards = give(out)[0]
    assert len(cards["refs"]) >= 2, f"검색 결과가 {len(cards['refs'])}장뿐입니다. SEARCH를 고쳐 주십시오."
    rel = give(post("/agent/v1/llm/investigate"))[0]
    print("kb.related", holder["related"], json.dumps(rel["items"][0], ensure_ascii=False), flush=True)
    give(post("/agent/v1/llm/investigate"))
    c = post("/agent/v1/llm/investigate")["conclusion"]
    assert len(c["references"]) == 2 and c["kb_ids_removed"] == 1, (c["references"], c["kb_ids_removed"])

    # 에이전트가 올리는 꼴(agents/incident/incident/compose.py의 구역)로 조사 기록을 제출한다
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
        "refs": list(dict.fromkeys([*alerts["refs"], *ev])), "references": c["references"]})
    assert res.status_code == 200, res.text
    inv_seq = res.json()["inv_seq"]
    print(f"미리 보기 허브: http://127.0.0.1:{args.port}/investigations/{inv_seq}  (근거 자료 탭)", flush=True)
    print(f"로그인: 사번 {APPLIER}, 비밀번호는 tests/conftest.py의 PASSWORD. 임시 폴더 {work}", flush=True)
    print("화면 확인용입니다. 성능이나 조사 결과를 보이는 자료가 아닙니다.", flush=True)
    clock.set_frozen(None)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
