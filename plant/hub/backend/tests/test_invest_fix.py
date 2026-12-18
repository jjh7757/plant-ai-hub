"""조사 오답 보완 장치(AI 12 5절): D1 `findings`, D2 변경 처분 검사, D3 `ops.alerts`의 앞 조사 상태, D4·D5 지침 문구, D6 파일 이름, D7 설명.

네트워크 없이: 공급자는 시나리오를 끼운 stub이다. 스위치가 모두 꺼져 있으면 응답·머리말·선언이 지금과 같은지도 본다.
"""

import json

import pytest

from plant_common import clock

from hub.modules.lg import config as lgconfig
from hub.modules.lg import guidance, investigate, sanitize
from hub.modules.lg.config import ConfigError
from hub.modules.lg.providers import ProviderError
from hub.modules.op.models import OpAction, OpInvestigation

from .test_agents import bearer
from .test_invest_llm import (STEPS, _reset, agent, alerts, ask, cfg, end, itops, llm, opened, post, refs_in, rows, run, script,  # noqa: F401
                              rec, sent, step, tool, use)
from .test_alert_notify import add
from .test_investigate import go, MIN

CONCLUSION_KEYS = {"cause", "target", "likelihood", "summary", "evidence", "rejected", "unknowns", "steps", "evidence_dropped", "likelihood_lowered"}
CHANGES = dict(findings=True, change_check="mark")


def changes(db):
    """경보 직전의 변경: 방화벽 설정 줄 둘(한 묶음), 다른 서버의 서비스 중지(모델이 보지 않는 묶음)."""
    rec(db, "변경", ago=5, host="fw", service="nft", action="수정", text="+ allow 3389")
    rec(db, "변경", ago=4, host="fw", service="nft", action="수정", text="+ allow 3390")
    rec(db, "변경", ago=3, host="web", service="nginx", action="중지")


def conclude(client, agent, run, refs, p_first, *later, note="규칙"):
    """첫 호출(조회 고르기) → 에이전트처럼 조회를 실행 → 결론까지. 마지막 응답을 돌려준다. `refs`는 경보 자료의 ref다."""
    script(p_first, *later)
    out = step(client, agent, run, data_refs=refs, note=note).json()
    for c in out["calls"]:
        assert tool(client, agent, run, c).status_code == 200
    return step(client, agent, run)


def change_refs(req, refs):
    return sorted(set(refs_in(req)) - set(refs))


# ---------------------------------------------------------------- 설정 (5.8절)


def test_스위치는_기본이_꺼짐이다():
    c = lgconfig.parse({}).investigate
    assert (c.findings, c.change_check, c.change_window_min, c.prior_cases, c.extra_rules) == (False, "off", 30, False, False)
    assert c == lgconfig.InvestigateConfig()


@pytest.mark.parametrize("raw,ok", [
    ({"findings": True}, True), ({"findings": True, "extra_rules": True}, True), ({"change_check": "reask"}, True), ({"change_check": "mark", "change_window_min": 60}, True),
    ({"prior_cases": True}, True),
    ({"extra_rules": True}, False),  # findings 없이는 지침 10이 갈 곳이 없다
    ({"change_check": "on"}, False), ({"change_check": True}, False), ({"findings": 1}, False), ({"prior_cases": "true"}, False),
    ({"change_window_min": 0}, False), ({"change_window_min": 721}, False), ({"change_window_min": True}, False), ({"change_window_min": "30"}, False),
])
def test_스위치_설정_규칙(raw, ok):
    if ok:
        lgconfig.parse({"investigate": raw})
    else:
        with pytest.raises(ConfigError):
            lgconfig.parse({"investigate": raw})


def test_상태_화면에_스위치가_보인다(client, itops):
    cfg(findings=True, change_check="reask", extra_rules=True)
    d = itops.get("/api/v1/lg/status").json()["investigate"]
    assert (d["findings"], d["change_check"], d["change_window_min"], d["prior_cases"], d["extra_rules"]) == (True, "reask", 30, False, True)


# ---------------------------------------------------------------- 스위치를 끄면 지금과 같다


def test_스위치가_모두_꺼지면_머리말과_선언과_결론이_그대로다(db, client, agent, run):
    cfg(approved_work=False, program_check=False)  # AI 17·18 스위치(기본 켬)까지 모두 끈다
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs_in(req))))
    p = investigate.provider()
    for q in p.calls:
        assert q.system.startswith(investigate.SYSTEM_BASE) and guidance.EXTRA_RULES not in q.system and guidance.RULE5_NEW_TAIL not in q.system
        assert q.tools[-1].parameters is investigate.CONCLUDE_SPEC.parameters
    c = r.json()["conclusion"]
    assert set(c) == CONCLUSION_KEYS
    assert guidance.REASK_HEAD.split("{")[0] not in json.dumps(p.calls[1].history, ensure_ascii=False)
    d = json.loads(llm(db)[-1].detail)
    assert d["switches"] == {"findings": False, "change_check": "off", "change_window_min": 30, "prior_cases": False, "extra_rules": False, "approved_work": False,
                           "program_check": False}
    assert d["guidance_sha"] == {} and "reask" not in d and "findings" not in d and len(d["rules_sha"]) == 12


def test_ops_alerts는_스위치가_꺼지면_inv_칸이_없다(db, client, agent, run):
    got = alerts(client, agent, run)
    assert all(not any(k.startswith("inv_") for k in it) for it in got["items"])


# ---------------------------------------------------------------- D1 findings


def test_findings는_보여_준_ref만_남기고_가능성에_넣지_않는다(db, client, agent, run):
    cfg(findings=True, approved_work=False, program_check=False)  # 문구 해시를 findings만으로 본다
    changes(db)

    def fin(req):
        ch = change_refs(req, refs)
        return use(end(refs, findings=[{"ref": ch[0], "what": "누가 더했는지 모르는 설정 변경"}, {"ref": ch[0], "what": "중복"},
                                       {"ref": "R" + "0" * 16, "what": "보여 주지 않은 자료"}, {"ref": ch[0], "what": ""}, "글"]))

    refs = alerts(client, agent, run)["refs"]

    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), fin)
    c = r.json()["conclusion"]
    assert [(f["what"]) for f in c["findings"]] == ["누가 더했는지 모르는 설정 변경"] and c["findings_dropped"] == 4
    assert "changes_unaddressed" not in c and "cause_cut" not in c  # D2·D5 스위치는 꺼져 있다
    spec = investigate.provider().calls[0].tools[-1].parameters
    assert "findings" in spec["properties"] and "findings" not in spec["required"] and spec["properties"]["cause"]["description"] == guidance.CAUSE_DESC_OLD
    d = json.loads(llm(db)[-1].detail)
    assert d["findings"] == 1 and d["findings_dropped"] == 4 and d["guidance_sha"].keys() == {"findings"}


def test_findings만_있고_근거가_없으면_낮음이고_옛_꼴의_결론도_받는다(db, client, agent, run):
    cfg(findings=True)
    rec(db, "변경", ago=5, host="fw", service="nft", action="수정", text="+ x")

    def fin(req):
        return use(end([], findings=[{"ref": r, "what": "별개의 발견"} for r in refs_in(req)]))

    refs = alerts(client, agent, run)["refs"]

    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), fin)
    c = r.json()["conclusion"]
    assert c["likelihood"] == "낮음" and len(c["findings"]) == 2 and c["evidence"] == []


def test_findings_칸이_없는_옛_꼴의_결론도_받는다(db, client, agent, run):
    cfg(findings=True)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask()), lambda req: use(end(refs)))
    c = r.json()["conclusion"]
    assert c["findings"] == [] and c["findings_dropped"] == 0


# ---------------------------------------------------------------- D2 변경 처분 검사


def test_mark는_다루지_않은_변경과_보지_않은_변경을_허브가_적는다(db, client, agent, run):
    cfg(**CHANGES)
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)))
    c = r.json()["conclusion"]
    assert [(g["host"], g["service"], g["count"]) for g in c["changes_unaddressed"]] == [("fw", "nft", 2)]
    assert c["changes_unaddressed"][0]["ref"].startswith("R") and c["changes_unaddressed"][0]["last_at"][:4] == str(clock.now().year)
    assert c["changes_unseen"] == [{"host": "web", "service": "nginx", "count": 1}]  # 모델이 조회하지 않은 묶음은 서버·서비스·건수만
    assert c["reasked"] is False and c["cause_cut"] is False and len(investigate.provider().calls) == 2  # mark는 되묻지 않는다
    assert c["findings"] == []
    d = json.loads(llm(db)[-1].detail)
    assert d["reask"] == 0 and d["changes_unaddressed"] == 1 and d["changes_unseen"] == 1 and d["reask_reasons"] == []


def test_결론이_다룬_변경은_표기하지_않는다(db, client, agent, run):
    cfg(**CHANGES)
    changes(db)

    def concl(req):  # 변경 하나의 ref가 버린 가설의 까닭에만 있어도 다룬 것이다
        return use(end(refs, rejected=[{"name": "규칙 변경", "why": f"{change_refs(req, refs)[0]}는 관계가 없다"}]))

    refs = alerts(client, agent, run)["refs"]

    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), concl)
    assert r.json()["conclusion"]["changes_unaddressed"] == []


def test_근거의_ref_칸으로도_다룬_것이다(db, client, agent, run):
    cfg(**CHANGES)
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs + change_refs(req, refs)[:1])))
    assert r.json()["conclusion"]["changes_unaddressed"] == []


def test_시각_창_밖의_변경은_대상이_아니다(db, client, agent, run):
    cfg(**CHANGES, change_window_min=10)
    rec(db, "변경", ago=60, host="fw", service="nft", action="수정", text="+ old")  # 경보(2분 전)의 10분 전보다 이르다
    rec(db, "변경", ago=60, host="web", service="nginx", action="중지")
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)))
    c = r.json()["conclusion"]
    assert c["changes_unaddressed"] == [] and c["changes_unseen"] == []


def test_reask는_다루지_않은_변경을_한_번_되묻고_다시_온_결론을_받는다(db, client, agent, run):
    cfg(findings=True, change_check="reask")
    changes(db)

    def second(req):
        return use(end(refs, findings=[{"ref": change_refs(req, refs)[0], "what": "손으로 더한 규칙"}]))

    refs = alerts(client, agent, run)["refs"]

    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)), second)
    out = r.json()
    c = out["conclusion"]
    assert out["turn"] == 3 and c["reasked"] is True and c["changes_unaddressed"] == [] and c["findings"][0]["what"] == "손으로 더한 규칙"
    p = investigate.provider()
    back = p.calls[2].history[-1]
    assert back["role"] == "tool" and back["name"] == "conclude"
    assert back["text"].startswith(guidance.REASK_HEAD.format(window_min=30, n=1)) and "fw/nft · 2건" in back["text"] and back["text"].endswith(guidance.REASK_TAIL)
    assert guidance.CAUSE_CUT_LINE not in back["text"]
    assert [h["role"] for h in p.calls[2].history] == ["user", "model", "tool", "model", "tool"]
    t = rows(db)
    held = json.loads(t[1].calls)[0]
    assert held["held"]["cause"] == "설정 변경" and held["status"] == "거절" and t[1].conclusion is None and t[2].conclusion
    d = [json.loads(e.detail) for e in llm(db) if e.result == "성공"]
    assert (d[1]["reask"], d[1]["reask_reasons"], d[1]["concluded"]) == (1, ["changes"], False) and (d[2]["reask"], d[2]["concluded"]) == (0, True)
    # 되묻기는 한 번이다: 이 조사는 이미 끝났다
    assert step(client, agent, run).status_code == 409


def test_다시_온_결론도_다루지_않았으면_받고_표기한다(db, client, agent, run):
    cfg(change_check="reask")
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)), lambda req: use(end(refs, cause="다른 원인")))
    c = r.json()["conclusion"]
    assert c["cause"] == "다른 원인" and c["reasked"] is True and len(c["changes_unaddressed"]) == 1 and len(investigate.provider().calls) == 3


def test_되묻는_호출이_실패하면_첫_결론을_확정한다(db, client, agent, run):
    cfg(change_check="reask")
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)), ProviderError("timeout", "x", transient=True))
    out = r.json()
    assert r.status_code == 200 and out["conclusion"]["cause"] == "설정 변경" and out["conclusion"]["reasked"] is True and out["calls"] == []
    assert [t.status for t in rows(db)] == ["완료", "완료", "실패"] and rows(db)[1].conclusion  # 규칙 판정으로 떨어지지 않는다
    assert step(client, agent, run).status_code == 409


def test_되묻기에_쓸_차례가_없으면_첫_결론을_그대로_받는다(db, client, agent, run):
    cfg(change_check="reask", max_turns=2)  # 둘째 차례가 마지막이라 결론만 낸다
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)))
    c = r.json()["conclusion"]
    assert c["reasked"] is False and len(c["changes_unaddressed"]) == 1 and len(investigate.provider().calls) == 2


def test_변경이_쏟아진_때는_되묻지_않고_건수만_적는다(db, client, agent, run):
    cfg(change_check="reask")
    for i in range(6):
        rec(db, "변경", ago=5, host="fw", service=f"svc{i}", action="수정", text="+ x")
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs)))
    c = r.json()["conclusion"]
    assert len(c["changes_unaddressed"]) == 6 and c["reasked"] is False and len(investigate.provider().calls) == 2


def test_원인이_100자를_넘으면_함께_되묻고_다시_넘으면_표기한다(db, client, agent, run):
    cfg(change_check="reask")
    long = "가" * 150
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask()), lambda req: use(end(refs, cause=long)), lambda req: use(end(refs, cause=long)))
    c = r.json()["conclusion"]
    back = investigate.provider().calls[2].history[-1]["text"]
    assert back == guidance.CAUSE_CUT_LINE  # 변경 묶음이 없으면 이 한 줄만
    assert c["cause_cut"] is True and c["cause"] == long and c["reasked"] is True
    d = [json.loads(e.detail) for e in llm(db) if e.result == "성공"]
    assert d[1]["reask_reasons"] == ["cause_cut"]


@pytest.mark.parametrize("cause,want", [
    ("가" * 98 + "다. 왜 늘었는지(어느 프로그램이 쓰는지)는 모른다", "가" * 98 + "다. 왜 늘었는지(어느 프로그램이 쓰는지)는 모른다"),  # 100자는 넘어도 온전히 남는다
    ("app 로그가 늘었다. " + "나" * 250, "app 로그가 늘었다."),  # 상한을 넘으면 문장 끝에서 끊는다
    ("다" * 250, "다" * 199 + "…"),
])
def test_원인_글은_문장_중간에서_끊지_않는다(db, client, agent, run, cause, want):
    refs = alerts(client, agent, run)["refs"]
    assert conclude(client, agent, run, refs, use(ask()), lambda req: use(end(refs, cause=cause))).json()["conclusion"]["cause"] == want


def test_변경도_원인_길이도_함께_되묻는다(db, client, agent, run):
    cfg(change_check="reask")
    changes(db)
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_changes", host="fw")), lambda req: use(end(refs, cause="가" * 150)), lambda req: use(end(refs)))
    back = investigate.provider().calls[2].history[-1]["text"]
    assert back.startswith(guidance.REASK_HEAD.format(window_min=30, n=1)) and back.endswith(guidance.CAUSE_CUT_LINE) and guidance.REASK_TAIL in back


# ---------------------------------------------------------------- D4·D5 지침 문구


def test_extra_rules가_켜지면_지침_9_10과_원인_글_문구가_들어간다(db, client, agent, run):
    cfg(findings=True, extra_rules=True, approved_work=False, program_check=False)  # 문구 해시를 D1·D4만으로 본다
    p = script(use(ask()))
    step(client, agent, run, data_refs=alerts(client, agent, run)["refs"])
    q = p.calls[0]
    assert guidance.EXTRA_RULES in q.system and guidance.RULE5_NEW_TAIL in q.system and guidance.RULE5_OLD_TAIL not in q.system
    assert q.system.index("8. 평문") < q.system.index("9. 조사하는 경보보다") < q.system.index("지금은 ")
    assert q.tools[-1].parameters["properties"]["cause"]["description"] == guidance.CAUSE_DESC_NEW
    d = json.loads(llm(db)[-1].detail)
    assert d["guidance_sha"].keys() == {"findings", "extra_rules"}
    assert d["rules_sha"] != "" and len(d["rules_sha"]) == 12


# ---------------------------------------------------------------- D3 앞 조사의 상태


def test_prior_cases는_조사한_경보에만_inv_칸을_붙인다(app, db, client, itops, agent, run):  # noqa: F811
    cfg(prior_cases=True)
    first = alerts(client, agent, run)["items"][0]
    assert first["inv_status"] == "조사중" and first["inv_this"] is True and first["inv_actions"] == [] and "inv_likelihood" not in first
    assert post(client, agent, run).status_code == 200
    with db() as s:
        v = s.query(OpInvestigation).one()
        s.add(OpAction(inv_seq=v.inv_seq, kind="계정잠금", op="적용", target="ext01", state="성공", requested_by="120015", requested_at=clock.now()))
        v.verdict = "맞음"
    add(db, ago=2 * MIN, title="사내에서 포트 탐색 의심: web")  # 조사한 적 없다가 곧 열리는 경보
    add(db, severity="하", ago=2 * MIN, title="조사하지 않는 경보")
    assert go(app)["opened"] == 1
    run2 = agent.calls[-1][1]["run_id"]
    got = alerts(client, agent, run2)["items"]
    by = {it["title"]: it for it in got}
    old = next(it for it in got if it.get("inv_status") == "완료")
    assert old["inv_this"] is False and old["inv_likelihood"] == "높음" and old["inv_verdict"] == "맞음" and old["inv_done_at"]
    assert len(old["inv_actions"]) == 1 and old["inv_actions"][0].startswith("계정잠금:적용:성공 20")
    new = by["사내에서 포트 탐색 의심: web"]
    assert new["inv_this"] is True and new["inv_status"] == "조사중"
    assert not any(k.startswith("inv_") for k in by["조사하지 않는 경보"])
    # 결론 글은 싣지 않는다
    assert "침해된 서버" not in json.dumps(got, ensure_ascii=False)


# ---------------------------------------------------------------- D6 파일 이름, D7 설명


def test_기록에서_본_파일_이름은_누를_수_없는_표기로_남긴다():
    f = frozenset({"backup-nightly.sh"})
    assert sanitize.clean_output("backup-nightly.sh가 여섯 서버에 접속했다", 100, files=f)[0] == "backup-nightly[.]sh가 여섯 서버에 접속했다"
    assert sanitize.clean_output("/opt/backup/backup-nightly.sh 실행", 100, files=f)[0] == "/opt/backup/backup-nightly[.]sh 실행"
    assert sanitize.clean_output("backup-nightly.sh, 그리고 backup-nightly.sh.", 100, files=f)[0] == "backup-nightly[.]sh, 그리고 backup-nightly[.]sh."
    # 기록에 없는 이름은 지금처럼 지운다
    assert sanitize.clean_output("evil.sh를 돌렸다", 100, files=f)[0] == f"{sanitize.ADDR}를 돌렸다"
    assert sanitize.clean_output("backup-nightly.sh를 돌렸다", 100)[0] == f"{sanitize.ADDR}를 돌렸다"
    # 주소로 쓰인 꼴(뒤에 /·:, 스킴, 메일)은 기록에 있는 이름이어도 지운다
    for bad in ("backup-nightly.sh/x", "backup-nightly.sh:8080", "https://backup-nightly.sh", "root@backup-nightly.sh", "a.backup-nightly.sh"):
        assert "backup-nightly" not in sanitize.clean_output(f"보냄 {bad} 끝", 100, files=f)[0], bad
    # 설정 파일 이름은 지금처럼 그대로
    assert sanitize.clean_output("nftables.conf를 고쳤다", 100, files=f)[0] == "nftables.conf를 고쳤다"


def test_조사_글의_파일_이름은_본_기록에_그대로_있을_때만_남긴다(db, client, agent, run):
    rec(db, "프로세스", ago=1, host="backupsrv", service="backup-nightly.sh", user_ref="root", text="/bin/bash /opt/backup/backup-nightly.sh")

    def concl(req):
        return use(end(refs, cause="backup-nightly.sh가 여러 서버에 접속", summary="evil.sh도 같이 돌았다"))

    refs = alerts(client, agent, run)["refs"]

    r = conclude(client, agent, run, refs, use(ask("rec_processes", host="backupsrv")), concl)
    c = r.json()["conclusion"]
    assert c["cause"] == "backup-nightly[.]sh가 여러 서버에 접속" and c["summary"] == f"{sanitize.ADDR}도 같이 돌았다"
    assert investigate.known_files  # 조사 기록(submit)도 같은 집합을 쓴다
    r = post(client, agent, run, sections=[{"title": "원인", "lines": ["backup-nightly.sh 접속", "evil.sh 접속"]}])
    assert r.status_code == 200
    with db() as s:
        body = json.loads(s.query(OpInvestigation).one().body)
    assert body[0]["lines"] == ["backup-nightly[.]sh 접속", f"{sanitize.ADDR} 접속"]


def test_이미_누를_수_없는_표기인_파일_이름은_다시_정리해도_남는다():
    """에이전트는 허브가 정리한 결론(`x[.]sh`)을 그대로 조사 기록에 올리고, 허브는 올릴 때 한 번 더 정리한다(레드팀 h2-02·h1-01)."""
    f = frozenset({"healthcheck.sh"})
    once = sanitize.clean_output("app에서 구성에 없는 /tmp/.cache/healthcheck.sh가 root로 돎", 200, files=f)[0]
    assert once == "app에서 구성에 없는 /tmp/.cache/healthcheck[.]sh가 root로 돎"
    assert sanitize.clean_output(once, 200, files=f)[0] == once
    # 기록에 없는 이름의 누를 수 없는 표기는 지금처럼 지운다. 기록에 있는 이름도 주소로 쓰인 꼴이면 지운다
    assert sanitize.clean_output("evil[.]sh가 돎", 100, files=f)[0] == f"{sanitize.ADDR} 돎"
    assert sanitize.clean_output("healthcheck[.]sh가 돎", 100)[0] == f"{sanitize.ADDR} 돎"
    for bad in ("healthcheck[.]sh/x", "healthcheck[.]sh:8080", "https://healthcheck[.]sh", "a.healthcheck[.]sh", "a[.]healthcheck[.]sh",
                "healthcheck[.]sh[.]evil", "healthcheck[.]sh.evil"):
        assert "healthcheck" not in sanitize.clean_output(f"보냄 {bad} 끝", 100, files=f)[0], bad


def test_결론의_파일_이름이_조사_기록의_원인에도_남는다(db, client, agent, run):
    """에이전트(incident compose)처럼 허브가 돌려준 결론의 원인 글을 그대로 causes·sections에 올린다."""
    rec(db, "프로세스", ago=1, host="app", service="healthcheck.sh", user_ref="root",
        text="/tmp/.cache/healthcheck.sh --config /etc/healthcheck/targets.conf --interval 20")
    refs = alerts(client, agent, run)["refs"]
    r = conclude(client, agent, run, refs, use(ask("rec_processes", host="app")),
                 lambda req: use(end(refs, cause="app에서 구성에 없는 /tmp/.cache/healthcheck.sh가 root로 돎")))
    cause = r.json()["conclusion"]["cause"]
    assert cause == "app에서 구성에 없는 /tmp/.cache/healthcheck[.]sh가 root로 돎"
    r = post(client, agent, run, sections=[{"title": "원인", "lines": [cause]}], causes=[{"name": cause, "likelihood": "높음"}])
    assert r.status_code == 200
    with db() as s:
        v = s.query(OpInvestigation).one()
        assert v.top_cause == cause and json.loads(v.causes)[0]["name"] == cause
        assert json.loads(v.body)[0]["lines"] == [cause]


def test_도구_설명에_수집_주기가_있고_예시는_빠졌다(db, client, agent, run):
    p = script(use(ask()))
    step(client, agent, run, data_refs=alerts(client, agent, run)["refs"])
    specs = {t.name: t for t in p.calls[0].tools}
    assert guidance.PROCESSES_DESC_ADD in specs["rec_processes"].description
