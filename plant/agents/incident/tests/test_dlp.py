"""자료 반출 경보(AI 07 5절): 규칙은 무엇이 막혔나까지만 말하고 원인은 조사로 넘긴다. 같은 계정만 근거로 삼는 신호 `bad_user`와 도구 `rec.transfers`."""

import json
from fnmatch import fnmatchcase
from pathlib import Path

from incident import compose
from incident.investigate import needed
from incident.judge import HIGH, evaluate

from .test_incident import RULES, VOLUME, XFER, FakeHub, alert, checks, go, sec
from .test_investigate_loop import InvHub, asks, call, concludes
from .test_investigate_loop import go as inv_go

BOOKS = {pb["key"]: pb for pb in RULES["playbook"] if pb["key"].startswith("dlp-")}
GUESSED = alert(2, "remote:guessed", ago=40, user="P001", metrics={"failed": 14, "off_hours": 1})
STOLEN = [alert(1, "dlp:send:kim.ys", user="P001", asset="desktop", metrics=dict(XFER, mails=4, blocked=4)), GUESSED]


def test_반출_표_셋은_모두_원인마다_dig이고_규칙만으로_단정하지_않는다():
    assert set(BOOKS) == {"dlp-send", "dlp-volume", "dlp-scanner"}
    assert [pb["match"] for pb in BOOKS.values()] == [["dlp:send:*"], ["dlp:volume:*"], ["dlp:scanner"]]
    assert all(x.get("dig") for pb in BOOKS.values() for x in pb["cause"])
    assert fnmatchcase("dlp:send:kim.ys", "dlp:send:*") and fnmatchcase("dlp:volume:10.90.10.11", "dlp:volume:*")
    # 이름이 단정이 아니라 의심·가능성의 꼴이어야 한다: 확인 순서는 전화로 확인하는 것부터 시작한다
    assert "전화" in " ".join(BOOKS["dlp-send"]["steps"][:2]) and "계정을 잠그지 못합니다" in " ".join(BOOKS["dlp-send"]["steps"])


def test_가능성이_높음이어도_단계별_조사를_한다():
    hub = InvHub(STOLEN, [asks(call(1, "rec.transfers", why="같은 사람이 이어 보냈는지", user="P001", action="차단")), concludes()], history=checks())
    out = inv_go(hub)
    top = out.findings[0].causes[0]
    assert (top.name, top.likelihood, top.dig) == ("계정 도용 의심", HIGH, True) and needed(out.findings)
    assert hub.n("investigate") == 2 and hub.tools[0]["tool"] == "rec.transfers" and hub.tools[0]["args"] == {"user": "P001", "action": "차단"}
    rows = out.sections[2]["table"]["rows"]
    assert rows[0][2] == "반출 기록 · 계정 P001 · 차단" and rows[0][3] == "42건"


def test_반출_조회를_사람이_읽을_말로_옮긴다():
    t = compose.tool_text
    assert t("rec.transfers", {}) == "반출 기록"
    assert t("rec.transfers", {"src": "desktop", "dst": "한빛중공업", "action": "보류", "contains": "GP-HRSG"}) \
        == "반출 기록 · 보낸 컴퓨터 desktop · 받는 곳 한빛중공업 · 보류 · 내용 'GP-HRSG'"
    assert t("rec.flows", {"src": "app", "dst": "db"}) == "통신 기록 · 출발지 app · 목적지 db"  # 다른 도구의 말은 그대로
    assert "DLP" in compose.SLOW_SOURCES


def test_같은_계정의_원격_접속만_근거다():
    def top(alerts):
        out = go(FakeHub(alerts, checks()))
        return {x.name: x for x in out.findings[0].causes}

    mine = top(STOLEN)["계정 도용 의심"]
    assert mine.likelihood == HIGH and "같은 계정이 반복 실패 뒤 원격 접속에 성공했습니다." in mine.pros and "RA2" in mine.refs
    other = top([STOLEN[0], alert(2, "remote:guessed", ago=40, user="P002")])["계정 도용 의심"]
    assert "같은 계정이 반복 실패 뒤 원격 접속에 성공했습니다." not in other.pros and other.likelihood != HIGH
    old = top([STOLEN[0], alert(2, "remote:guessed", ago=500, user="P001")])["계정 도용 의심"]  # 6시간보다 오래된 일
    assert "같은 계정이 반복 실패 뒤 원격 접속에 성공했습니다." not in old.pros
    recovered = top([STOLEN[0], GUESSED, alert(3, "remote:guessed", "정상", ago=30, user="P001")])["계정 도용 의심"]
    assert "같은 계정이 반복 실패 뒤 원격 접속에 성공했습니다." in recovered.pros  # 복구 알림이 뒤따라도 앞의 상 경보가 근거다(성공했던 접속은 사라지지 않는다). 복구 알림 자체는 근거로 세지 않는다


def test_경보에_계정이_없으면_모른다고_적고_근거로_세지_않는다():
    out = go(FakeHub([alert(1, "dlp:send:10.90.10.11", asset="pc-kim", metrics=XFER), GUESSED], checks()))
    f = out.findings[0]
    names = {x.name: x for x in f.causes}
    assert "같은 계정이 반복 실패 뒤 원격 접속에 성공했습니다." not in names["계정 도용 의심"].pros
    assert "- 같은 계정의 원격 접속 실패 뒤 성공 여부: 이 경보에 계정이 없습니다." in sec(out, "추가 확인 필요")["lines"]
    assert "보낸 사람: 실습 중계에는 사용자 로그인이 없어" in " ".join(sec(out, "추가 확인 필요")["lines"])


def test_이력이_없으면_같은_계정의_근거가_아니라_모름이다():
    out = go(FakeHub([STOLEN[0]], [r for r in checks() if r["check_id"] != "remote:guessed"]))
    assert any("원격 접속 실패 뒤 성공 여부: 점검 기록이 없습니다." in x for x in sec(out, "추가 확인 필요")["lines"])


def test_조사_기록의_머리는_보낸_컴퓨터와_무엇이_막혔는지다():
    out = go(FakeHub([alert(1, "dlp:send:kim.ys", user="P001", asset="pc-kim", title="kim.ys의 회사 밖 메일 차단·보류 1통", metrics=XFER)], checks()))
    assert out.sections[0]["title"] == "pc-kim: 회사 밖으로 나가려던 메일 차단"
    assert any("보낸 컴퓨터로 확인" in x for x in sec(out, "추가 확인 필요")["lines"]) or any("보낸 컴퓨터" in x for x in sec(out, "확인 순서")["lines"])


def test_큰_반출과_검사_서버의_확인_순서():
    out = go(FakeHub([alert(1, "dlp:volume:kim.ys", user="P001", asset="pc-kim", metrics=VOLUME)], checks()))
    assert out.sections[0]["title"] == "pc-kim: 허용된 반출이 많음" and any("승인 번호" in x for x in sec(out, "확인 순서")["lines"])
    out = go(FakeHub([alert(1, "dlp:scanner", asset="dlp", metrics={"errors": 1})], checks()))
    assert any("tempfail" in x for x in sec(out, "확인 순서")["lines"]) and out.findings[0].playbook["key"] == "dlp-scanner"


def test_매니페스트에_반출_도구가_있고_버전을_올렸다():
    m = json.loads((Path(__file__).resolve().parent.parent / "manifest.json").read_text(encoding="utf-8"))
    assert "rec.transfers" in m["tools"] and m["version"] == "1.6.0" and len(m["tools"]) == len(set(m["tools"])) == 20  # AI 22: ops.backups를 더해 19 → 20
    assert callable(evaluate)
