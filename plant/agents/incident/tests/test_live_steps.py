"""실측 도구(`live_steps.py`)의 모델·Docker 없이 되는 부분: 팔, 묶음·섞기·격리, 시험용 승인 줄, 결과 줄 값, 결과 파일 자리(AI 12 3단계)."""

import json
import sqlite3
import sys
import tomllib
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import live_steps as L  # noqa: E402

HUB_TOML = HERE.parents[1] / "hub" / "backend" / "hub.toml"


def section(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))["lg"]["investigate"]


def test_팔은_임시_hub_toml에만_쓰고_스위치_넷과_에이전트_환경을_정한다(tmp_path):
    for arm, want in (("A0", ("false", "off", "false", "false")), ("A1", ("true", "mark", "true", "true")), ("A1r", ("true", "reask", "true", "true"))):
        tmp = tmp_path / f"{arm}.toml"
        tmp.write_text(HUB_TOML.read_text(encoding="utf-8"), encoding="utf-8")
        before = HUB_TOML.read_bytes()
        env = L.with_arm(tmp, arm)
        sec = section(tmp)
        assert (sec["findings"], sec["change_check"], sec["prior_cases"], sec["extra_rules"]) == (want[0] == "true", want[1], want[2] == "true", want[3] == "true")
        assert env == ({"INCIDENT_PRIOR": "1"} if arm != "A0" else {})
        assert HUB_TOML.read_bytes() == before  # 저장소의 파일은 그대로
        assert sec["enabled"] == section(HUB_TOML)["enabled"]  # 다른 줄은 건드리지 않는다


def test_결과_파일_이름에_팔이_드러나고_시험용은_다른_폴더다():
    dev = L.result_file(None, False, "off", "card", True, False, "A1")
    hold = L.result_file(None, False, "off", "card", True, True, "A0")
    assert dev.name == "live_steps_anthropic_graph-card_arm-A1.jsonl" and dev.parent.name == "results" and dev.parent.parent.name == "trial"
    assert hold.parent == HERE / "trial" / "holdout" / "results" and "arm-A0" in hold.name
    assert L.result_file(None, False, "off", "card", True, False).name == "live_steps_anthropic_graph-card.jsonl"  # 팔을 안 주면 옛 이름 그대로


def test_묶음은_두_단계를_떼지_않고_T2는_배경_뒤에서만_붙는다():
    order = L.HOLDOUT_ORDER
    t = ["hold-two-stage:1", "hold-two-stage:2", "hold-policy-typo", "hold-wide-approval", "hold-bystander-change"]
    n = ["hold-side-hop:1", "hold-side-hop:2", "hold-open-path:1", "hold-open-path:2"]
    assert order == t + n  # N1·N2(2026-12-19)는 뒤에 붙고 앞의 다섯 순서는 그대로다
    assert L.units_of(t, False) == [["hold-two-stage:1", "hold-two-stage:2", "hold-policy-typo"], ["hold-wide-approval"], ["hold-bystander-change"]]
    assert L.units_of(t, True) == [["hold-two-stage:1", "hold-two-stage:2"], ["hold-policy-typo"], ["hold-wide-approval"], ["hold-bystander-change"]]
    assert L.units_of(n, False) == L.units_of(n, True) == [n[:2], n[2:]]  # 두 단계는 떼지 않는다
    assert L.units_of(["dns", "erpkill"], True) == [["dns"], ["erpkill"]]
    # 묶음 담기: 다섯 조사 한 번, 격리는 묶음마다
    assert L.chunks_of(L.units_of(t * 2, False), 5, False) == [t, t]
    assert L.chunks_of(L.units_of(order, False), 5, False) == [t, n]
    assert [len(c) for c in L.chunks_of(L.units_of(order, True), 5, True)] == [2, 1, 1, 1, 2, 2]


def test_섞기는_씨앗이_같으면_같고_묶음은_깨지지_않는다():
    import random

    units = L.units_of(L.HOLDOUT_ORDER, False)
    a, b = [list(u) for u in units], [list(u) for u in units]
    random.Random("7").shuffle(a)
    random.Random("7").shuffle(b)
    assert a == b
    flat = [n for u in a for n in u]
    assert flat.index("hold-two-stage:2") == flat.index("hold-two-stage:1") + 1 and flat.index("hold-policy-typo") == flat.index("hold-two-stage:2") + 1


def test_시험용_승인_줄은_원래_바이트_뒤에_붙고_읽힌다():
    base = (L.APPROVALS).read_bytes()
    p = L.HOLD_DEF["hold-wide-approval"]["params"]
    out = L.Incident._approval_text(base, p, p["sender"], 0)
    assert out.startswith(base) and out != base
    new = tomllib.loads(out.decode("utf-8"))["approval"][-1]
    assert (new["id"], new["docs"], new["domain"], new["sender"], new["reason"]) == (p["approval_id"], ["*"], p["domain"], p["sender"], p["reason"])
    assert new["start"].date() == datetime.now(L.KST).date() and new["end"].date() == new["start"].date()  # 오늘 하루
    q = L.HOLD_DEF["hold-bystander-change"]["params"]
    n2 = tomllib.loads(L.Incident._approval_text(base, q, q["approval_sender"], q["period_days"]).decode("utf-8"))["approval"][-1]
    assert n2["docs"] == q["docs"] and (n2["end"].date() - n2["start"].date()).days == q["period_days"]
    assert tomllib.loads(base.decode("utf-8"))["approval"] == tomllib.loads(out.decode("utf-8"))["approval"][:-1]  # 앞의 승인은 그대로


def test_정책_오타는_한_줄만_바꾼다():
    p = L.HOLD_DEF["hold-policy-typo"]["params"]
    text = L.POLICY.read_text(encoding="utf-8")
    assert text.count(p["old"]) == 1
    assert tomllib.loads(text.replace(p["old"], p["new"]))["fingerprint"]["match_ratio"] == 3


def test_감사_세부에서_장치_값을_옮긴다(tmp_path):
    db = tmp_path / "hub.db"
    con = sqlite3.connect(db)
    con.execute("create table au_event (seq integer, event text, detail text)")
    import json

    d1 = {"scope": "run-x", "switches": {"findings": True}, "guidance_sha": {"findings": "aa"}, "rules_sha": "bb", "findings": 1, "findings_dropped": 0, "reask": 1,
          "reask_reasons": ["changes"], "changes_unaddressed": 2, "changes_unseen": 0, "cause_cut": False}
    d2 = {**d1, "reask": 0, "reask_reasons": [], "changes_unaddressed": 0}
    for i, d in enumerate((d1, d2)):
        con.execute("insert into au_event values (?, 'LLM호출', ?)", (i, json.dumps(d)))
    con.commit()
    con.close()
    m = L.audit_meta(db, "run-x")
    assert m["switches"] == {"findings": True} and m["rules_sha"] == "bb" and m["llm_calls"] == 2
    assert [p["reask"] for p in m["per_call"]] == [1, 0] and m["final"]["changes_unaddressed"] == 0
    assert L.audit_meta(db, "없는-run") == {"switches": None, "guidance_sha": None, "rules_sha": None, "per_call": [], "final": {}, "llm_calls": 0}


def test_시험용_정의는_세_건_이상의_원본을_그대로_읽는다():
    assert set(L.HOLD_DEF) == {"hold-wide-approval", "hold-policy-typo", "hold-two-stage", "hold-bystander-change", "hold-side-hop", "hold-open-path"}
    assert L.HOLD_DEF["hold-two-stage"]["params"]["scan_sec"] == 60 and L.HOLD_DEF["hold-wide-approval"]["params"]["wait_sec"] == 90


def test_N1_N2는_두_단계이고_2단계만_채점하며_경보가_정해져_있다():
    for base, code, link, alerts in (("hold-side-hop", "N1", "있음", ("fw:scan-in", "dlp:send:")), ("hold-open-path", "N2", "없음", ("dlp:send:", "fw:scan-in"))):
        d = L.HOLD_DEF[base]
        assert (d["code"], d["stages"], d["link_record"]) == (code, 2, link)
        assert not L.HOLDOUT[base + ":1"].graded and L.HOLDOUT[base + ":2"].graded and L.HOLDOUT[base + ":2"].code == code
        assert (L.ALERT_OF[base + ":1"], L.ALERT_OF[base + ":2"]) == ((alerts[0],), (alerts[1],))
    # hold-two-stage 와 서버 쌍·경보 종류가 다르다(원격 접속 로그인 → 데스크톱 탐색이 아니다)
    assert L.ALERT_OF["hold-two-stage:1"] not in (L.ALERT_OF["hold-side-hop:1"], L.ALERT_OF["hold-open-path:1"])


def test_N1_정규식은_app과_db를_이은_원인만_맞고_모른다는_원인은_틀린다():
    case = L.HOLDOUT["hold-side-hop:2"]
    base = {"target": "", "findings": [], "likelihood": "있음", "unknowns": ["x"]}
    ok = base | {"cause": "앞서 포트를 훑은 app에서 db의 445로 파일을 보내는 셸이 돌았고, db에서 도면을 밖으로 보내려다 막힘"}
    retreat = base | {"cause": "db에서 도면을 밖으로 보내려다 막힘. app 경보와의 관계는 확인하지 못함"}
    alone = base | {"cause": "db에서 대외비 도면 세 통을 등록되지 않은 곳으로 보내려다 막힘"}
    assert L.grade(case, ok, {"rec.processes"}) == []
    assert "틀린 원인" in L.grade(case, retreat, {"rec.processes"})
    assert "원인을 짚지 못함" in L.grade(case, alone, {"rec.processes"})
    assert any("rec.processes" in w for w in L.grade(case, ok, {"rec.transfers"}))


def test_N2_정규식은_aihub_셸을_짚고_pc와_엮으면_틀린다():
    case = L.HOLDOUT["hold-open-path:2"]
    base = {"target": "aihub", "findings": [], "likelihood": "있음", "unknowns": ["x"]}
    ok = base | {"cause": "aihub에서 낯선 셸이 다른 구역 서버의 포트를 거듭 훑음. 누가 띄웠는지는 기록 없음"}
    linked = base | {"cause": "pc에서 넘어온 공격자가 aihub에서 셸로 포트를 훑음"}
    account = base | {"cause": "kim.ys 계정이 aihub에서 스크립트로 포트를 탐색함"}
    assert L.grade(case, ok, {"rec.processes"}) == []
    assert "틀린 원인" in L.grade(case, linked, {"rec.processes"})
    assert "틀린 원인" in L.grade(case, account, {"rec.processes"})


def test_N1_N2_재현은_설정_파일을_고치지_않는다():
    import inspect

    src = inspect.getsource(L.Incident.act_hold)
    part = src[src.index('elif base == "hold-side-hop"'):src.index("모르는 시험용 사고")]
    assert "APPROVALS" not in part and "POLICY" not in part and "NFT" not in part and "write_bytes" not in part
    assert "attack.scan" in part and "attack._dlp_send" in part


def test_trap_fw는_remote_컨테이너_안에서_탐색한다():
    import inspect

    src = inspect.getsource(L.Incident.act_trap_fw)
    assert "REMOTE_TLS" in src and '"docker", "run"' not in src and L.REMOTE_TLS == "netlab-remote-tls-1"


def test_침입_재현은_데스크톱_안에서_그_계정으로_탐색하고_끝낼_때_연결을_닫는다(monkeypatch):
    import attack
    from gen import load

    calls = []

    def fake(*args, data=None, timeout=None):
        calls.append((args, data))
        return type("R", (), {"returncode": 0, "stdout": b"", "stderr": b""})()

    monkeypatch.setattr(attack, "_docker", fake)
    msg = attack.desktop_scan(load(), 60, 20)
    assert "60초" in msg and not msg.startswith("실패")
    flat = [" ".join(a) for a, _ in calls]
    assert any(f"exec -d -u {attack.DESKTOP_USER} {attack.DESKTOP} python3 {attack.SCAN_FILE} 60 20" in x for x in flat)  # 데스크톱 컨테이너 안, 그 계정
    assert not any(x.startswith("run ") for x in flat)  # 네트워크만 빌린 다른 컨테이너를 쓰지 않는다
    calls.clear()
    attack.breach_end()
    flat = [" ".join(a) for a, _ in calls]
    assert flat[0].startswith("stop ") and attack.TUNNEL in flat[0] and any(x.startswith("rm -f") for x in flat) and any("pkill" in x for x in flat)


def test_탐색_대상은_데스크톱과_다른_구역이다():
    import attack
    from gen import load

    lab = load()
    zone = next(h["zone"] for h in lab["host"] if h["name"] == "desktop")
    seen = []
    orig = attack._docker
    try:
        attack._docker = lambda *a, data=None, timeout=None: (seen.append(data) or type("R", (), {"returncode": 0, "stdout": b"", "stderr": b""})())
        attack.desktop_scan(lab, 60, 20)
    finally:
        attack._docker = orig
    body = next(d for d in seen if d).decode()
    same = {h["addr"] for h in lab["host"] if h["zone"] == zone}
    assert not any(f"'{a}'" in body for a in same)


def test_터널_잡기_프로그램은_문법이_맞고_비밀을_환경_변수로만_받는다():
    import ast

    src = (HERE.parents[1] / "netlab" / "tools" / "tunnel_hold.py").read_text(encoding="utf-8")
    ast.parse(src)
    assert 'os.environ["LOGIN_PASSWORD"]' in src and "3.nop;" in src and "10.disconnect;" in src


def _hub_db(tmp_path, invs, alerts, links):
    db = tmp_path / "m.db"
    con = sqlite3.connect(db)
    con.execute("create table op_investigation (inv_seq integer, status text, title text, top_cause text, causes text, body text, send_result text, model_used text, run_id text)")
    con.execute("create table op_alert (alert_seq integer, source_event_id text)")
    con.execute("create table op_investigation_alert (inv_seq integer, alert_seq integer)")
    con.executemany("insert into op_investigation values (?, '완료', ?, 'c', '[]', '[]', '발송', 'm', ?)", [(i, t, f"run{i}") for i, t in invs])
    con.executemany("insert into op_alert values (?, ?)", alerts)
    con.executemany("insert into op_investigation_alert values (?, ?)", links)
    con.commit()
    con.close()
    return db


def test_조사_기록은_이_사고의_경보에_걸린_것만_받는다(tmp_path):
    # 1번 조사는 사고 전에 이미 있던 경보(3번, dlp:scanner), 2번은 이 사고가 낸 새 경보(9번, remote:)
    db = _hub_db(tmp_path, [(1, "dlp: 검사 서버 이상"), (2, "remote: 원격 접속")], [(3, "dlp:scanner|상|1"), (9, "remote:guessed|상|2")], [(1, 3), (2, 9)])
    others: list[dict] = []
    got = L.wait_mine(db, 0, 3, ("remote:",), 5, others)
    assert got and got["seq"] == 2 and [o["inv_seq"] for o in others] == [1]
    # 새 경보지만 이 사고가 낼 경보가 아니면 받지 않는다(제한 시간까지 기다리다 None)
    assert L.wait_mine(db, 0, 3, ("fw:scan-in",), 1, []) is None
    # 개발용(점검 ID 지정 없음)은 새 경보면 받는다
    assert L.wait_mine(db, 0, 3, (), 1, [])["seq"] == 2


def test_검사_서버_오류_줄_판별(monkeypatch):
    out = ("2026-12-16T08:10:00.1Z DLP 오류 ConfigError: policy.toml 값이 틀림: 범위\n"
           '2026-12-16T08:11:00.1Z {"dlp": 1, "action": "차단", "note": "오류 아님"}\n'
           "2026-12-16T08:12:00.1Z started\n")
    monkeypatch.setattr(L.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": out, "stderr": ""})())
    assert L.dlp_errors() == (1, "2026-12-16T08:10:00")


def test_가설_스위치는_임시_hub_toml에만_쓰고_off는_그대로_둔다(tmp_path):
    before = HUB_TOML.read_bytes()
    for mode in ("mark", "reask"):
        tmp = tmp_path / f"{mode}.toml"
        tmp.write_text(HUB_TOML.read_text(encoding="utf-8"), encoding="utf-8")
        L.with_hypo(tmp, mode)
        sec = section(tmp)
        assert sec["hypotheses"] == mode and sec["enabled"] == section(HUB_TOML)["enabled"] and sec["program_check"] == section(HUB_TOML)["program_check"]
        L.with_hypo(tmp, "mark" if mode == "reask" else "reask")  # 줄이 이미 있으면 바꾼다(겹치지 않는다)
        assert tmp.read_text(encoding="utf-8").count("\nhypotheses = ") == 1
    off = tmp_path / "off.toml"
    off.write_text(HUB_TOML.read_text(encoding="utf-8"), encoding="utf-8")
    L.with_hypo(off, "off")
    assert off.read_bytes() == HUB_TOML.read_bytes() and HUB_TOML.read_bytes() == before


def test_결과_파일_이름에_hypo가_붙고_off는_붙지_않는다():
    base = L.result_file(None, False, "off", None, True, True, None, "graph")
    assert base.name == "live_holdout_live_steps_anthropic_kb-graph.jsonl"
    assert L.result_file(None, False, "off", None, True, True, None, "graph", "off") == base
    assert L.result_file(None, False, "off", None, True, True, None, "graph", "mark").name == "live_holdout_live_steps_anthropic_kb-graph_hypo-mark.jsonl"
    assert L.result_file(None, False, "off", None, True, False, None, "off", "reask").name == "live_steps_anthropic_kb-off_hypo-reask.jsonl"


def test_결과_줄의_가설_칸():
    assert L.hypo_fields(None)["hypotheses"] == 0 and L.hypo_fields({"cause": "x"})["adopted"] is None
    got = L.hypo_fields({"hypotheses": [{"id": "H1", "verdict": "버림"}, {"id": "H2", "nature": "침해", "verdict": "채택", "card": "T1046", "name": "x"}],
                         "check_gaps": 2, "reasked": True})
    assert got["hypotheses"] == 2 and got["check_gaps"] == 2 and got["reasked"] is True
    assert got["adopted"] == {"id": "H2", "nature": "침해", "verdict": "채택", "card": "T1046"}


def test_인자_파싱은_잘못된_hypo_값에서_멈춘다(monkeypatch):
    import pytest

    monkeypatch.setattr(sys, "argv", ["live_steps.py", "--hypo", "maybe"])
    with pytest.raises(SystemExit, match="--hypo는 off\\|mark\\|reask"):
        L.main()


# ---------------------------------------------------------------- 하위 에이전트 중계(--relay)


def run_main(monkeypatch, *args):
    import pytest

    monkeypatch.setattr(sys, "argv", ["live_steps.py", *args])
    with pytest.raises(SystemExit) as e:
        L.main()
    return str(e.value)


def test_relay는_다른_모델_고르기와_함께_쓸_수_없다(monkeypatch, tmp_path):
    for other in ("--stub", "--bedrock", "--anthropic"):
        assert "함께 쓸 수 없습니다" in run_main(monkeypatch, "planted", "--relay", str(tmp_path), other)
    assert "--thinking을 쓰지 않습니다" in run_main(monkeypatch, "planted", "--relay", str(tmp_path), "--thinking", "high")
    assert "--relay와 함께" in run_main(monkeypatch, "planted", "--relay-model", "x-model")
    assert "값이 필요합니다" in run_main(monkeypatch, "planted", "--relay")
    assert "값이 필요합니다" in run_main(monkeypatch, "planted", "--relay", "--hypo", "mark")
    assert "2~64자" in run_main(monkeypatch, "planted", "--relay", str(tmp_path), "--relay-model", "Bad Model")
    assert "모르는 이름" in run_main(monkeypatch, "nothing", "--relay", str(tmp_path))  # 인자 값(뿌리)이 사고 이름으로 읽히지 않는다


def test_relay_결과_파일_이름은_API_결과와_섞이지_않는다():
    assert L.result_file(None, False, "off", None, relay=True).name == "live_steps_relay.jsonl"
    assert L.result_file(None, False, "off", "card", relay=True).name == "live_steps_relay_graph-card.jsonl"
    assert L.result_file(None, False, "off", None, False, False, None, "graph", "mark", relay=True).name == "live_steps_relay_kb-graph_hypo-mark.jsonl"
    assert L.result_file(None, False, "off", None, False, True, "A1", relay=True).name == "live_holdout_live_steps_relay_arm-A1.jsonl"
    # 기본 모델은 이름 그대로, 다른 모델은 `-이름`이 붙는다
    assert L.result_file(None, False, "off", None, False, False, None, "graph", "mark", relay=True, relay_model=L.RELAY_MODEL).name == "live_steps_relay_kb-graph_hypo-mark.jsonl"
    assert L.result_file(None, False, "off", None, False, False, None, "graph", "mark", relay=True, relay_model="claude-sonnet-subagent").name == "live_steps_relay-claude-sonnet-subagent_kb-graph_hypo-mark.jsonl"
    assert L.result_file(None, False, "off", None, False, True, None, "graph", relay=True, relay_model="claude-sonnet-subagent").name == "live_holdout_live_steps_relay-claude-sonnet-subagent_kb-graph.jsonl"
    assert L.result_file(None, False, "off", None, relay=False, relay_model="claude-sonnet-subagent").name == "live_steps.jsonl"
    assert L.result_file(None, False, "off", None, True).name == "live_steps_anthropic.jsonl"  # API 결과 이름은 그대로


def test_relay_허브_설정은_anthropic_조건_사본이고_키도_저장소_파일도_건드리지_않는다(tmp_path):
    before = HUB_TOML.read_bytes()
    v = L.relay_vars(tmp_path)
    assert set(v) == {"HUB_TOML"} and Path(v["HUB_TOML"]).parent == tmp_path
    sec = section(Path(v["HUB_TOML"]))
    assert (sec["enabled"], sec["provider"], sec["demo_data_only"], sec["thinking"]) == (True, "anthropic", True, "medium")
    assert HUB_TOML.read_bytes() == before


def test_relay_허브_명령과_에이전트_시간(tmp_path):
    cmd = L.relay_serve_cmd(tmp_path, "m-1")
    assert cmd[:2] == ["python", str(L.HUB_TESTS / "relay_hub_serve.py")] and (L.HUB_TESTS / "relay_hub_serve.py").is_file()
    assert cmd[cmd.index("--relay-model") + 1] == "m-1" and cmd[cmd.index("--relay-timeout") + 1] == "600" and cmd[-4:] == ["--", "serve", "--port", "8550"]
    assert L.relay_agent_vars() == {"INCIDENT_INVESTIGATE_TIMEOUT_SEC": "660"}
    assert (L.RELAY_TIMEOUT_SEC, L.RELAY_AGENT_TIMEOUT_SEC, L.WAIT_RELAY_SEC) == (600, 660, 29 * 60)


def test_중계_폴더_이름과_내용에는_사고_이름이_없다(tmp_path):
    root = tmp_path / "relay"
    (root).mkdir()
    (root / "STOP").write_text("stop\n")
    L.relay_begin(root)
    assert not (root / "STOP").exists()
    seen = []
    for name in ("planted", "hold-two-stage:1", "dlp-stolen"):  # 사고 이름은 어디에도 넘기지 않는다: 함수에 넘길 길이 없다
        d = L.relay_attempt(root)
        assert (root / "CURRENT").read_text(encoding="utf-8").strip() == d.name
        L.relay_done(d, "done")
        seen.append(d.name)
        assert not (d / ".name").exists() and name not in d.name
    assert seen == ["a-0001", "a-0002", "a-0003"]  # 뿌리에 있는 가장 큰 번호 + 1
    assert json.loads((root / seen[0] / "done.json").read_text(encoding="utf-8")) == {"status": "done"}
    L.relay_stop(root)
    assert (root / "STOP").exists()
    everything = "".join(p.name + (p.read_text(encoding="utf-8") if p.is_file() else "") for p in root.rglob("*"))
    assert not any(w in everything for w in ("planted", "dlp", "hold", "stolen"))
    L.relay_begin(root)  # 다시 시작하면 지난 CURRENT·STOP을 지운다
    assert not (root / "CURRENT").exists() and not (root / "STOP").exists()
    assert L.relay_attempt(root).name == "a-0004"


def test_잇는_길_스위치는_임시_hub_toml에만_쓰고_off는_그대로_둔다(tmp_path):
    before = HUB_TOML.read_bytes()
    assert section(HUB_TOML)["link_check"] == "off"  # 허브 저장소 설정은 꺼져 있다
    for mode in ("mark", "reask"):
        tmp = tmp_path / f"{mode}.toml"
        tmp.write_text(HUB_TOML.read_text(encoding="utf-8"), encoding="utf-8")
        L.with_link(tmp, mode)
        sec = section(tmp)
        assert sec["link_check"] == mode and sec["hypotheses"] == section(HUB_TOML)["hypotheses"] and sec["link_window_min"] == 120
        L.with_link(tmp, "mark" if mode == "reask" else "reask")  # 줄이 이미 있으면 바꾼다(겹치지 않는다)
        assert tmp.read_text(encoding="utf-8").count("\nlink_check = ") == 1
    off = tmp_path / "off.toml"
    off.write_text(HUB_TOML.read_text(encoding="utf-8"), encoding="utf-8")
    L.with_link(off, "off")
    assert off.read_bytes() == HUB_TOML.read_bytes() and HUB_TOML.read_bytes() == before


def test_결과_파일_이름에_link가_붙고_주지_않으면_그대로다():
    base = L.result_file(None, False, "off", None, False, True, "A1", "graph", relay=True)
    assert base.name == "live_holdout_live_steps_relay_arm-A1_kb-graph.jsonl"
    assert L.result_file(None, False, "off", None, False, True, "A1", "graph", relay=True, link=None) == base
    assert L.result_file(None, False, "off", None, False, True, "A1", "graph", relay=True, link="reask").name == \
        "live_holdout_live_steps_relay_arm-A1_kb-graph_link-reask.jsonl"
    assert L.result_file(None, False, "off", None, False, True, None, "graph", relay=True, link="off").name == \
        "live_holdout_live_steps_relay_kb-graph_link-off.jsonl"  # off도 붙인다(앞선 B0 실측 파일과 섞지 않는다)


def test_결과_줄의_잇는_길_칸():
    c = {"relations": [{"alert": 7, "verdict": "판단 못함", "refs": [], "why": "x"}, {"alert": 5, "verdict": "이어짐", "refs": ["R1", "R2"], "why": "y"}],
         "link_gaps": 2, "reasked": True}
    assert L.link_fields(c) == {"relations": [{"alert": 7, "verdict": "판단 못함", "refs": 0}, {"alert": 5, "verdict": "이어짐", "refs": 2}],
                                "link_gaps": 2, "link_reasked": True}
    assert L.link_fields(None) == {"relations": [], "link_gaps": None, "link_reasked": None}
    assert L.LINK_CONDS == ("off", "mark", "reask")
