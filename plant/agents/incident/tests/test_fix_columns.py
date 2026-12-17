"""조사 오답 보완(AI 12 5절)의 에이전트 쪽: 허브가 준 새 칸을 조사 기록에 옮기고, 앞 조사의 경보 ref를 첫 자료에 더한다.

허브는 가짜다. 새 칸이 없는 응답(스위치가 꺼진 허브)에서는 기록이 지금과 같다는 것도 본다. 실제 허브와의 맞물림은 허브 쪽 시험이 맡는다.
"""

from datetime import timedelta

import httpx

from incident import compose, config
from incident.hubclient import HubClient
from incident.investigate import _conclusion, prior_refs
from incident.judge import parse_time
from incident.run import run

from .test_incident import RULES, T0, alert
from .test_investigate_loop import PMS, asks, call, concludes, InvHub, titles, within_hub_limits

NEW = {"findings": [{"ref": "RC1", "what": "누가 더했는지 모르는 설정 변경"}, {"ref": "RC2", "what": "평소 목록에 없는 프로그램"}], "findings_dropped": 1,
       "changes_unaddressed": [{"host": "fw", "service": "nft", "count": 2, "last_at": "2027-01-19T13:59:00", "ref": "RC1"}],
       "changes_unseen": [{"host": "web", "service": "nginx", "count": 1}], "reasked": True, "cause_cut": True}
OLD_KEYS = {"cause", "target", "summary", "likelihood", "evidence", "rejected", "unknowns", "steps", "evidence_dropped", "likelihood_lowered"}


def go(hub, prior=False):
    job = {"run_id": "a1", "alert_seqs": [1], "first_at": T0.isoformat(), "requested_at": (T0 + timedelta(minutes=2)).isoformat()}
    return run(HubClient("http://hub", "incident", "s", transport=httpx.MockTransport(hub)), RULES, job, prior=prior)


def old_alert(seq, **kw):
    return alert(seq, "svc:erp", level="하", ago=90, **{"ref": f"RA{seq}", "inv_seq": seq, "inv_status": "완료", "inv_this": False,
                                                    "inv_done_at": (T0 - timedelta(minutes=20)).isoformat(), "inv_actions": [], **kw})


def test_새_칸이_없는_응답은_결론도_기록도_지금과_같다():
    got = _conclusion(concludes()["conclusion"])
    assert set(got) == OLD_KEYS
    out = go(InvHub(PMS, [asks(call(1)), concludes()]))
    head, cause = out.sections[0]["lines"], out.sections[1]["lines"]
    assert len(head) == 2 and not any("따로 확인할 것" in x or "허브 확인" in x for x in head)
    assert "원인과 별개로 확인할 것:" not in cause and not any("되물" in x or "잘랐" in x for x in cause)


def test_새_칸은_허브가_준_것만_옮기고_모양을_맞춘다():
    got = _conclusion(concludes(**NEW)["conclusion"])
    assert got["findings"] == NEW["findings"] and got["findings_dropped"] == 1
    assert got["changes_unaddressed"] == [{k: v for k, v in NEW["changes_unaddressed"][0].items() if k != "ref"}]
    assert got["changes_unseen"] == [{**NEW["changes_unseen"][0], "last_at": ""}]
    assert got["reasked"] is True and got["cause_cut"] is True
    bad = _conclusion(concludes(findings=["글", {"ref": "", "what": "x"}, {"ref": "R1"}], changes_unseen="없음", reasked="네")["conclusion"])
    assert bad["findings"] == [] and "changes_unseen" not in bad and "reasked" not in bad


def test_별개의_발견은_원인_구역에_따로_확인할_것_건수는_머리에_적는다():
    hub = InvHub(PMS, [asks(call(1)), concludes(**NEW)])
    out = go(hub)
    assert titles(out)[:2] == ["pms: 서비스 응답 중단", "[모델 의견] 원인"]
    head = out.sections[0]["lines"]
    assert "따로 확인할 것 2건(원인과 별개로 모델이 짚은 것, 아래 [모델 의견] 원인)" in head
    assert "허브 확인: 경보 앞뒤 변경 가운데 결론이 다루지 않은 것 fw/nft 2건, 조사에서 보지 않은 것 web/nginx 1건." in head
    cause = out.sections[1]["lines"]
    i = cause.index("원인과 별개로 확인할 것:")
    assert cause[i + 1] == "· 누가 더했는지 모르는 설정 변경 [RC1]" and cause[i + 2] == "· 평소 목록에 없는 프로그램 [RC2]"
    note = next(x for x in cause if "별개의 발견 1개를 뺐습니다" in x)
    assert "원인 글이 100자를 넘었습니다." in note and "한 번 되물은 뒤 받았습니다." in note
    within_hub_limits(hub.posted)


def test_근거가_없는_결론이어도_허브가_센_변경은_머리에_알린다():
    hub = InvHub(PMS, [asks(call(1)), concludes(evidence=[], **NEW)])
    out = go(hub)
    head = out.sections[0]["lines"]
    assert any(x.startswith("허브 확인:") for x in head)  # 결론에 근거가 없어 원인은 규칙 것을 쓰지만 허브가 센 값은 남는다
    assert out.sections[1]["lines"][-2].startswith("남은 근거가 없어")


def test_허브_확인은_변경_묶음이_없어도_센_값이면_적는다():
    hub = InvHub(PMS, [asks(call(1)), concludes(changes_unaddressed=[], changes_unseen=[])])
    head = go(hub).sections[0]["lines"]
    assert head[-1] == "허브 확인: 경보 앞뒤 변경 가운데 결론이 다루지 않은 것과 조사에서 보지 않은 것이 없습니다."


def test_변경_묶음이_많으면_다섯까지만_적는다():
    groups = [{"host": f"h{i}", "service": "s", "count": 1, "last_at": ""} for i in range(7)]
    assert compose._changes_text(groups) == "h0/s 1건, h1/s 1건, h2/s 1건, h3/s 1건, h4/s 1건 외 2묶음"


# ---------------------------------------------------------------- 앞 조사의 경보 ref (5.3절)


def test_앞서_끝난_다른_조사의_경보_ref만_다섯까지_가장_최근부터_고른다():
    now = T0 + timedelta(minutes=2)
    mk = lambda seq, ago, **kw: {**old_alert(seq), "inv_done_at": (now - timedelta(minutes=ago)).isoformat(), **kw}  # noqa: E731
    items = [mk(2, 30), mk(3, 10), mk(4, 150), mk(5, 5, inv_this=True), mk(6, 20, inv_status="조사중"), mk(7, 40, ref=None),
             mk(8, 10, inv_seq=3, ref="RA8"), *[mk(20 + i, 50 + i) for i in range(6)], {"alert_seq": 99, "ref": "RA99"}]
    got = prior_refs(items, now)
    assert got == ["RA3", "RA2", "RA20", "RA21", "RA22"]  # 조사 건마다 하나(3번은 더 최근인 RA3), 두 시간 밖·같은 조사·진행 중은 뺀다
    assert prior_refs([], now) == [] and parse_time(items[0]["inv_done_at"])


def test_prior를_켜야_첫_자료에_앞_조사의_ref가_들어간다():
    alerts = [*PMS, old_alert(2), old_alert(3, inv_seq=2)]
    hub = InvHub(alerts, [asks(call(1)), concludes()])
    go(hub, prior=True)
    assert hub.invs[0]["data_refs"][0] == "RA1" and hub.invs[0]["data_refs"][-1] == "RA2" and len(hub.invs[0]["data_refs"]) == len(set(hub.invs[0]["data_refs"]))
    assert "RA3" not in hub.invs[0]["data_refs"]  # 같은 조사 건(inv_seq)은 하나만
    hub = InvHub(alerts, [asks(call(1)), concludes()])
    go(hub)
    assert not {"RA2", "RA3"} & set(hub.invs[0]["data_refs"])
    assert hub.posted is not None


def test_설정은_INCIDENT_PRIOR로_켠다(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda path: None)
    monkeypatch.delenv("INCIDENT_PRIOR", raising=False)
    assert config.load_settings().prior is False
    monkeypatch.setenv("INCIDENT_PRIOR", "1")
    assert config.load_settings().prior is True


# ---------------------------------------------------------------- AI 17 승인된 작업: 허브가 준 칸을 잃지 않고 넘긴다


def test_승인된_작업_칸은_허브가_준_것만_옮긴다():
    claim = {"state": "미등록", "works": [], "uncovered": ["사내에서 포트 탐색 의심: app"]}
    got = _conclusion(concludes(nature="승인된 작업", work_claim=claim, likelihood="낮음", likelihood_lowered=True)["conclusion"])
    assert got["nature"] == "승인된 작업" and got["work_claim"] == claim
    assert _conclusion(concludes(nature="침해", work_claim=None)["conclusion"])["work_claim"] is None
    assert "work_claim" not in _conclusion(concludes()["conclusion"]) and "nature" not in _conclusion(concludes()["conclusion"])
    assert _conclusion(concludes(work_claim="확인")["conclusion"])["work_claim"] is None  # 모양이 틀리면 확인으로 읽지 않는다


def test_확인되지_않은_주장은_원인_구역에_까닭을_적는다():
    claim = {"state": "미등록", "works": [], "uncovered": []}
    hub = InvHub(PMS, [asks(call(1)), concludes(nature="승인된 작업", work_claim=claim, likelihood="낮음", likelihood_lowered=True)])
    cause = go(hub).sections[1]["lines"]
    assert any("등록된 작업 목록으로 확인하지 못해 가능성을 낮췄습니다" in x for x in cause)
    assert not any("근거가 부족해" in x for x in cause)
    within_hub_limits(hub.posted)


# ---------------------------------------------------------------- AI 18 프로그램 대조: 허브가 준 칸을 잃지 않고 넘기고 메일에 쓴다

PC = {"hosts": [{"host": "app", "state": "밖 있음", "outside": ["/tmp/.cache/healthcheck.sh", "sleep"], "count": 3},
                {"host": "relay", "state": "견줄 자료 없음", "outside": [], "count": 0}], "lowered": True}


def test_프로그램_대조_칸은_허브가_준_것만_옮긴다():
    got = _conclusion(concludes(nature="장애·실수", program_check=PC, likelihood="낮음", likelihood_lowered=True)["conclusion"])
    assert got["program_check"] == PC
    assert "program_check" not in _conclusion(concludes()["conclusion"])
    assert _conclusion(concludes(program_check="낮춤")["conclusion"])["program_check"] is None  # 모양이 틀리면 버린다
    odd = _conclusion(concludes(program_check={"hosts": [{"host": "app", "state": "밖 있음", "count": True}], "lowered": "yes"})["conclusion"])
    assert odd["program_check"] == {"hosts": [{"host": "app", "state": "밖 있음", "outside": [], "count": 0}], "lowered": False}


def test_허브가_낮춘_까닭과_대조_결과를_원인_구역에_적는다():
    hub = InvHub(PMS, [asks(call(1)), concludes(nature="장애·실수", program_check=PC, likelihood="낮음", likelihood_lowered=True)])
    cause = " ".join(go(hub).sections[1]["lines"])
    assert "시스템 구성에 없는 프로그램이 있는데 장애나 오탐으로 결론 내 허브가 가능성을 낮췄습니다." in cause
    assert "허브의 프로그램 대조: app에서 시스템 구성에 없는 프로그램 3개(/tmp/.cache/healthcheck.sh, sleep 외 1개)를 보았습니다." in cause
    assert "근거가 부족해" not in cause and "relay" not in cause
    within_hub_limits(hub.posted)


def test_낮추지_않았으면_결과만_적는다():
    pc = {**PC, "lowered": False}
    hub = InvHub(PMS, [asks(call(1)), concludes(nature="침해", program_check=pc)])
    cause = " ".join(go(hub).sections[1]["lines"])
    assert "허브의 프로그램 대조: app에서" in cause and "허브가 가능성을 낮췄습니다" not in cause
