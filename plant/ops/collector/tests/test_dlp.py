"""자료 유출 방지(DLP) 판정 기록(AI 07 4절): 경보 점검 `dlp:*`와 기록 종류 `반출`. 판정 줄은 설계 07 3절의 JSON 한 줄이다."""

import json
import re
from datetime import datetime, timedelta

import pytest

from plantcollect import runner
from plantcollect.checks import dlp
from plantcollect.checks.mail import ReadError
from plantcollect.config import Config
from plantcollect.model import KST
from plantcollect.records import IO, collect
from plantcollect.runner import Hooks, run_cycle

from .conftest import at
from .test_records import HUB_WORD, check_hub_rules, fake_io

T = datetime(2026, 12, 14, 10, 30, tzinfo=KST)
W = (T - timedelta(hours=1), T)
HOSTS = [("10.90.10.11", "pc-kim"), ("10.90.30.11", "desktop")]


def line(n=1, **kw) -> dict:
    """판정 줄(07 3절의 예)에 덮어쓴 것. `n`은 같은 메일을 가리키는 번호(id)."""
    d = {"dlp": 1, "at": "2026-12-14T10:21:05+09:00", "id": f"m{n:011d}", "action": "차단", "src": "10.90.10.11", "sender": "kim.ys",
         "sender_known": True, "rcpt_domain": "hanbit-heavy.example", "rcpt_count": 1, "partner": "한빛중공업", "internal": False,
         "grade": "대외비", "rules": ["대외비"], "docs": ["GP-HRSG-0412"],
         "files": [{"name": "GP-HRSG-0412-RevC.pdf", "bytes": 48213, "type": "pdf"}], "bytes": 48213, "approval": None,
         "approval_near": "EX-2026-014 기간 지남", "subject_len": 14}
    d.update(kw)
    return d


def log(*rows, extra="") -> str:
    return "\n".join([*(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in rows), extra])


def run(cfg, *rows, extra="", prev=()):
    cfg.fw_hosts = HOSTS
    res, counts = dlp.check_dlp(cfg, *W, reader=lambda a, b: log(*rows, extra=extra), prev=prev)
    return {r.check_id: r for r in res}, counts


def test_차단_하나는_중이고_통제기술이면_상이다(cfg):
    by, counts = run(cfg, line())
    r = by["dlp:send:kim.ys"]
    assert r.level == "중" and r.user == "kim.ys" and r.asset == "pc-kim" and r.source == "DLP"
    assert counts == {"verdicts": 1, "outgoing": 1, "blocked": 1, "held": 0}
    assert by["dlp:scanner"].level == "정상"
    by, _ = run(cfg, line(grade="통제기술", rules=["통제기술"]))
    assert by["dlp:send:kim.ys"].level == "상" and by["dlp:send:kim.ys"].metrics["control_blocked"] == 1
    by, _ = run(cfg, line(grade="통제기술", rules=[], action="허용"))  # 허용된 것은 통제기술이어도 차단이 아니다(규칙이 막지 못한 일은 조사가 본다)
    assert "dlp:send:kim.ys" not in by


def test_차단과_보류는_메일_세_통부터_상이고_같은_메일의_여러_도메인은_한_통이다(cfg):
    two = [line(1), line(2, rcpt_domain="other.example", docs=[])]
    assert run(cfg, *two)[0]["dlp:send:kim.ys"].level == "중"
    r = run(cfg, *two, line(3, action="보류", rules=["검사불가"], docs=[]))[0]["dlp:send:kim.ys"]
    assert r.level == "상" and r.metrics["mails"] == 3 and r.metrics["blocked"] == 2 and r.metrics["held"] == 1
    r = run(cfg, *two, line(3, docs=[]))[0]["dlp:send:kim.ys"]  # 우회 조건이 없어도 세 통이면 상
    assert r.level == "상" and r.metrics["evasion"] == 0
    # 한 통(id가 같다)이 두 도메인으로 갔으면 세 줄이어도 한 통
    r = run(cfg, line(1), line(1, rcpt_domain="other.example", partner=None), line(1, rcpt_domain="third.example", partner=None))[0]["dlp:send:kim.ys"]
    assert r.level == "중" and r.metrics["mails"] == 1 and r.metrics["domains"] == 3 and r.metrics["unregistered_domains"] == 2


def test_사내_메일과_허용은_보내기_경보가_아니다(cfg):
    by, _ = run(cfg, line(internal=True, action="허용", grade="없음", rules=[]), line(2, internal=True), line(3, action="허용"))
    assert not [k for k in by if k.startswith("dlp:send")]


def test_차단_뒤_보류나_승인_없이_같은_문서가_허용되면_우회로_본다(cfg):
    t = lambda m: f"2026-12-14T10:{m:02d}:00+09:00"  # noqa: E731
    # 차단 뒤 보류(위장)
    by, _ = run(cfg, line(1, at=t(10)), line(2, at=t(12), action="보류", rules=["위장"], docs=[], approval_near=None))
    r = by["dlp:send:kim.ys"]
    assert r.level == "상" and r.metrics["evasion"] == 1 and "우회" in r.title and "보류 1" in r.detail
    # 차단 뒤 같은 문서 허용, 승인 없음
    by, _ = run(cfg, line(1, at=t(10)), line(2, at=t(15), action="허용", rules=[], grade="없음", approval_near=None))
    assert by["dlp:send:kim.ys"].level == "상" and by["dlp:send:kim.ys"].metrics["evasion"] == 1
    # 차단 뒤 같은 문서 허용, 승인 있음(받는 곳을 바로잡아 다시 보냄): 우회가 아니다
    by, _ = run(cfg, line(1, at=t(10), approval_near="EX-2026-014 받는 곳 다름"),
                line(2, at=t(15), action="허용", rules=[], approval="EX-2026-014", approval_near=None, rcpt_domain="hanbit-heavy.co.example"))
    r = by["dlp:send:kim.ys"]
    assert r.level == "중" and r.metrics["evasion"] == 0 and r.metrics["wrong_target"] == 1 and r.metrics["resent_approved"] == 1
    # 다른 문서의 허용이나 보류가 차단보다 앞이면 우회가 아니다
    by, _ = run(cfg, line(1, at=t(10)), line(2, at=t(15), action="허용", rules=[], docs=["GP-OTHER-1"], approval_near=None))
    assert by["dlp:send:kim.ys"].level == "중"
    by, _ = run(cfg, line(2, at=t(5), action="보류", rules=["검사불가"]), line(1, at=t(10)))
    assert by["dlp:send:kim.ys"].level == "중" and by["dlp:send:kim.ys"].metrics["evasion"] == 0


def test_허용된_반출도_파일_20개나_50MB_이상이면_상(cfg):
    ok = dict(action="허용", rules=[], grade="없음", approval="EX-2026-014", approval_near=None)
    files = lambda n: [{"name": f"GP-{i}.pdf", "bytes": 1000, "type": "pdf"} for i in range(n)]  # noqa: E731
    by, _ = run(cfg, line(1, files=files(12), bytes=12000, **ok), line(2, files=files(8), bytes=8000, **ok))
    r = by["dlp:volume:kim.ys"]
    assert r.level == "상" and r.metrics["files"] == 20 and r.metrics["approved_files"] == 20 and r.metrics["unapproved_files"] == 0
    assert "dlp:send:kim.ys" not in by and r.asset == "pc-kim" and r.user == "kim.ys"
    assert "dlp:volume:kim.ys" not in run(cfg, line(1, files=files(19), bytes=19000, **ok))[0]
    big = run(cfg, line(1, files=files(1), bytes=50 * 1024 * 1024, **dict(ok, approval=None)))[0]["dlp:volume:kim.ys"]
    assert big.metrics["bytes_mb"] == 50.0 and big.metrics["unapproved_files"] == 1
    # 차단된 것은 나가지 않았으므로 양에 넣지 않는다
    assert "dlp:volume:kim.ys" not in run(cfg, line(1, files=files(30), bytes=30000))[0]


def test_보낸_사람을_모르면_보낸_컴퓨터_주소로_묶고_계정은_비운다(cfg):
    by, _ = run(cfg, line(sender=None, sender_known=False, src="10.90.30.11"))
    r = by["dlp:send:10.90.30.11"]
    assert r.user is None and r.asset == "desktop"
    by, _ = run(cfg, line(sender="김도윤", sender_known=False))  # known이 거짓이면 이름이 있어도 쓰지 않는다
    assert "dlp:send:10.90.10.11" in by and by["dlp:send:10.90.10.11"].user is None


def test_바깥_사람이_정한_글은_제목에_넣지_않고_내용에서는_정리한다(cfg):
    evil = {"name": "http://evil.example/x?token=abc 이전.pdf", "bytes": 1, "type": "pdf"}
    by, _ = run(cfg, line(files=[evil, {"name": "a@b.example 목록.txt", "bytes": 1, "type": "txt"}, {"name": "가" * 100, "bytes": 1, "type": "x"}],
                          rcpt_domain="www.evil.example", partner=None))
    r = by["dlp:send:kim.ys"]
    assert "evil" not in r.title and "://" not in r.title
    assert "://" not in r.detail and "www." not in r.detail and "a@b" not in r.detail and "메일(b.example)" in r.detail
    assert "token=***" in r.detail and "가" * 41 not in r.detail and len(r.detail) < 700
    assert all("\n" not in x for x in (r.title, r.detail))


def test_깨진_줄과_칸이_빠진_줄에도_죽지_않는다(cfg):
    junk = ['{"dlp": 1, "at": "어제", "action": "차단"', '{"dlp": 2, "action": "차단"}', '{"dlp": 1, "action": "열림"}', '{"dlp": 1, "action": "차단"}',
            '{"dlp": 1, "action": "차단", "files": "x", "rules": 3, "docs": [1, null], "bytes": "많음", "at": null}', '[1, 2]', '"x"', "null",
            "\x00\x1b[31m 알 수 없는 줄", "{", "", '{"dlp": 1, "id": "ok1", "action": "보류", "src": "10.90.10.11"}']
    by, counts = run(cfg, *junk)
    assert counts["verdicts"] == 3 and by["dlp:scanner"].metrics["unreadable"] == 3 and by["dlp:scanner"].level == "정상"
    assert all("|" not in k for k in by)
    # 칸이 빠진 줄도 판정으로 읽는다: sender가 없으니 주소로 묶는다(src도 없으면 unknown)
    assert "dlp:send:10.90.10.11" in by and "dlp:send:unknown" in by


def test_점검_ID는_이상한_보낸_사람에도_안전하다(cfg):
    for bad in ("a|b", "x" * 80, "a b:c", "../x", "김도윤"):
        by, _ = run(cfg, line(sender=bad, src=bad))
        cid = next(k for k in by if k.startswith("dlp:send:"))
        assert re.fullmatch(r"dlp:send:[A-Za-z0-9._@\-]{1,40}", cid), cid
        assert len(f"{cid}|상|1781400000") < 100


def test_점검_수에는_상한이_있다(cfg):
    rows = [line(i, sender=f"user{i}", sender_known=True) for i in range(80)] + [line(900, sender="boss", action="차단", grade="통제기술", rules=["통제기술"])]
    by, _ = run(cfg, *rows)
    sends = [k for k in by if k.startswith("dlp:send:")]
    assert len(sends) == dlp.MAX_KEYS and "dlp:send:boss" in sends  # 상이 먼저 남는다
    assert len(by) == dlp.MAX_KEYS + 1


def test_검사_서버_오류_줄은_상이고_시작_줄은_아니다(cfg):
    by, _ = run(cfg, line(action="허용", rules=[], grade="없음"), extra="dlp 검사기 시작 (policy.toml)\n2026-12-14 10:00:01 ERROR milter: 압축 해제 실패\n"
                '{"level": "error", "msg": "x"}\n{"level": "info"}')
    s = by["dlp:scanner"]
    assert s.level == "상" and s.metrics["errors"] == 2 and "ERROR milter" in s.detail and s.asset == "dlp" and not s.failed
    assert run(cfg, line(), extra="dlp 검사기 시작")[0]["dlp:scanner"].level == "정상"
    assert run(cfg, extra="Traceback (most recent call last):")[0]["dlp:scanner"].level == "상"


def test_판정_기록을_읽지_못하면_두_번_연속일_때_상(cfg):
    def boom(a, b):
        raise ReadError("docker 종료 코드 1")

    cfg.dlp_container = "plant-dlp"
    res, counts = dlp.check_dlp(cfg, *W, reader=boom)
    assert counts is None and len(res) == 1
    r = res[0]
    assert r.check_id == "dlp:scanner" and r.failed and r.fail_threshold == 2 and r.level == "상" and "plant-dlp" in r.detail


def test_창이_지나면_정상으로_돌아가고_복구를_알린다(cfg):
    prev = {"dlp:send:kim.ys", "dlp:volume:kim.ys", "dlp:send:lee"}
    by, _ = run(cfg, line(2, sender="lee"), prev=prev)
    assert by["dlp:send:lee"].level == "중"  # 아직 이어진다
    assert by["dlp:send:kim.ys"].level == "정상" and by["dlp:volume:kim.ys"].level == "정상" and by["dlp:send:kim.ys"].ok_title
    assert not run(cfg, prev={"dlp:scanner", "x:y"})[0].keys() - {"dlp:scanner"}  # 모르는 점검은 만들지 않는다


# ---------------------------------------------------------------- 수집 주기

@pytest.fixture
def dcfg(cfg):
    cfg.dlp_container, cfg.fw_hosts = "plant-dlp", HOSTS
    return cfg


def cycle(cfg, state, now, rows, extra=""):
    h = Hooks(dlp=lambda c, s, u, **kw: dlp.check_dlp(c, s, u, reader=lambda a, b: log(*rows, extra=extra), **kw))
    return run_cycle(cfg, state, now=now, only={"dlp"}, force=True, send=False, hooks=h)


def test_주기마다_최근_1시간을_읽고_상태_변화만_사건이_된다(dcfg, state):
    seen = []
    h = Hooks(dlp=lambda c, s, u, **kw: seen.append((s, u)) or dlp.check_dlp(c, s, u, reader=lambda a, b: log(line()), **kw))
    run_cycle(dcfg, state, now=at(0), only={"dlp"}, force=True, send=False, hooks=h)
    rep = run_cycle(dcfg, state, now=at(15), only={"dlp"}, force=True, send=False, hooks=h)
    assert seen == [(at(0) - timedelta(hours=1), at(0)), (at(15) - timedelta(hours=1), at(15))]  # 커서가 아니라 늘 1시간
    assert rep.new_events == [] and state.levels["dlp:send:kim.ys"]["level"] == "중"  # 같은 단계는 다시 알리지 않는다
    ev = next(e for e in state.pending if e["title"].startswith("kim.ys"))
    assert ev["source"] == "DLP" and ev["severity"] == "중" and ev["user"] == "kim.ys" and ev["asset"] == "pc-kim"
    assert ev["source_event_id"].startswith("dlp:send:kim.ys|중|") and len(ev["source_event_id"].split("|")) == 3


def test_조건이_사라지면_복구_사건을_내고_동적_점검을_상태에서_지운다(dcfg, state):
    cycle(dcfg, state, at(0), [line(), line(2, sender="lee")])
    assert {"dlp:send:kim.ys", "dlp:send:lee", "dlp:scanner"} <= set(state.levels) and "dlp:send:lee" in state.latest
    rep = cycle(dcfg, state, at(15), [line(2, sender="lee")])
    assert [e["severity"] for e in rep.new_events] == ["정보"] and rep.new_events[0]["title"].endswith("(복구)")
    assert "dlp:send:kim.ys" not in state.levels and "dlp:send:kim.ys" not in state.latest  # 정상이 된 동적 점검은 지운다
    rep = cycle(dcfg, state, at(30), [])
    assert [e["severity"] for e in rep.new_events] == ["정보"] and not [k for k in state.levels if k.startswith("dlp:send")]
    assert "dlp:scanner" in state.levels  # 고정 점검은 남는다
    assert cycle(dcfg, state, at(45), []).new_events == []


def test_읽지_못한_주기에는_지난_상태를_그대로_둔다(dcfg, state):
    cycle(dcfg, state, at(0), [line()])

    def boom(a, b):
        raise ReadError("x")

    h = Hooks(dlp=lambda c, s, u, **kw: dlp.check_dlp(c, s, u, reader=boom, **kw))
    for m in (15, 30):
        rep = run_cycle(dcfg, state, now=at(m), only={"dlp"}, force=True, send=False, hooks=h)
    assert state.levels["dlp:send:kim.ys"]["level"] == "중" and "dlp:send:kim.ys" in state.latest  # 복구로 오인하지 않는다
    assert state.levels["dlp:scanner"]["level"] == "상" and [e["severity"] for e in rep.new_events] == ["상"]  # 두 번째 실패에서 알린다


def test_컨테이너를_정하지_않으면_건너뛴다(cfg, state):
    rep = run_cycle(cfg, state, now=at(0), force=True, send=False, hooks=Hooks(services=lambda c: [], disk=lambda c: []))
    assert "dlp" not in rep.ran and not runner.enabled(cfg, "dlp")
    assert Config.from_env({"PLANTCOLLECT_DLP_CONTAINER": "plant-dlp"}).dlp_container == "plant-dlp"
    assert Config.from_env({}).dlp_container == ""


def test_지금_상태_보고에_동적_점검도_들어간다(dcfg, state):
    cycle(dcfg, state, at(0), [line()])
    rep = runner.status_report(dcfg, state, at(1))
    c = next(x for x in rep["checks"] if x["check_id"] == "dlp:send:kim.ys")
    assert c["source"] == "DLP" and c["level"] == "중" and c["every_sec"] == 900 and c["asset"] == "pc-kim"


# ---------------------------------------------------------------- 기록 `반출`

NOW = datetime(2026, 12, 14, 10, 30, 30, tzinfo=KST)


def docker(*rows, extra=""):
    """`docker logs --timestamps`: 앞에 UTC 시각이 붙는다."""
    return "\n".join(f"2026-12-14T01:2{i % 10}:05.123456789Z {r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)}" for i, r in enumerate(rows)) \
        + ("\n" + extra if extra else "")


def collect_dlp(cfg, text, cur=None):
    cfg.dlp_container, cfg.fw_hosts = "plant-dlp", HOSTS
    return collect(cfg, cur or {}, NOW, fake_io(docker_logs=lambda c, a, b: text))


def test_반출_기록의_칸(cfg):
    b = collect_dlp(cfg, docker(line(1), line(2, sender=None, sender_known=False, src="10.90.30.11", partner=None, action="보류", rules=["위장"],
                                          docs=[], approval=None, approval_near=None, internal=False,
                                          files=[{"name": "a.jpg", "bytes": 5, "type": "jpg"}, {"name": "b.jpg", "bytes": 6, "type": "jpg"}], bytes=11)))
    assert b.counts() == {"반출": 2} and not b.notes and b.commit["dlp"]
    r1, r2 = b.records
    assert r1["kind"] == "반출" and r1["source_id"].startswith("xfer-") and r1["host"] == "relay" and r1["service"] == "mail"
    assert (r1["src"], r1["src_name"], r1["dst"], r1["dst_name"], r1["user"], r1["action"]) == \
           ("10.90.10.11", "pc-kim", "hanbit-heavy.example", "한빛중공업", "kim.ys", "차단")
    assert r1["text"] == "첨부 GP-HRSG-0412-RevC.pdf · 걸린 규칙 대외비 · 문서 GP-HRSG-0412 · 승인 EX-2026-014 기간 지남"
    assert r1["values"] == {"files": 1, "bytes": 48213, "grade": "대외비", "rcpt_count": 1, "internal": 0, "registered": 1, "id": "m00000000001"}
    assert r1["at"] == "2026-12-14T10:21:05"  # 판정 줄의 at(한국 시각)
    assert "user" not in r2 and "dst_name" not in r2 and r2["src_name"] == "desktop" and r2["action"] == "보류"
    assert r2["text"] == "첨부 a.jpg, b.jpg · 걸린 규칙 위장 · 문서 없음 · 승인 없음" and r2["values"]["registered"] == 0 and r2["values"]["files"] == 2
    check_hub_rules([{**r, "kind": "통신"} for r in b.records])  # 허브의 글 칸 규칙(종류만 바꿔 같은 검사를 쓴다)


def test_반출_기록의_source_id는_메일_id와_받는_도메인으로_정해진다(cfg):
    a = collect_dlp(cfg, docker(line(1), line(1, rcpt_domain="other.example", partner=None), line(2))).records
    assert len({r["source_id"] for r in a}) == 3
    again = collect_dlp(cfg, docker(line(1, action="보류"), line(1, rcpt_domain="other.example", partner=None), line(2))).records  # 처리가 달라도 같은 메일·도메인
    assert [r["source_id"] for r in again] == [r["source_id"] for r in a]
    dup = collect_dlp(cfg, docker(line(1), line(1))).records  # 같은 줄이 두 번 나와도 한 줄
    assert len(dup) == 1


def test_반출_기록은_바깥_글을_가리고_허브_글_칸에_맞춘다(cfg):
    evil = line(files=[{"name": "https://evil.example/x?password=hunter2 a@b.example.pdf", "bytes": 1, "type": "pdf"}],
                rcpt_domain="a b;c.example", partner="한빛 중공업", sender="kim.ys")
    r = collect_dlp(cfg, docker(evil)).records[0]
    assert "://" not in r["text"] and "hunter2" not in r["text"] and "a@b" not in r["text"] and HUB_WORD.fullmatch(r["dst"])
    assert HUB_WORD.fullmatch(r["dst_name"]) and r["dst_name"] == "한빛_중공업"
    ok = collect_dlp(cfg, docker(line(sender="한 글 이름", sender_known=True))).records[0]
    assert "user" not in ok  # 글 칸 규칙에 맞지 않는 계정은 바꾸지 않고 뺀다


def test_반출_기록은_깨진_줄과_판정이_아닌_줄을_건너뛴다(cfg):
    b = collect_dlp(cfg, docker('{"dlp": 1, "action": "차단"', "dlp 시작", "{}", line(3, files="x", bytes="큰", rules=7), "", extra="not json"))
    assert b.counts() == {"반출": 1} and not b.notes and b.records[0]["values"]["files"] == 0


def test_반출_기록은_300줄을_넘으면_차단과_보류를_먼저_남기고_알린다(cfg):
    rows = [line(i, action="허용", rules=[], grade="없음", at=f"2026-12-14T10:{i // 60:02d}:{i % 60:02d}+09:00") for i in range(310)]
    rows += [line(900 + i, action="차단") for i in range(3)]
    b = collect_dlp(cfg, docker(*rows))
    kinds = [r for r in b.records if r["service"] == "mail"]
    assert len(kinds) == 300 and sum(r["action"] == "차단" for r in kinds) == 3
    cut = next(r for r in b.records if r.get("service") == "plantcollect")
    assert cut["kind"] == "로그" and cut["values"] == {"total": 313, "kept": 300}


def test_반출_기록_읽기_오류는_그_곳만_건너뛰고_커서를_옮기지_않는다(cfg):
    def boom(c, a, b):
        raise ReadError("docker 종료 코드 1")

    cfg.dlp_container = "plant-dlp"
    b = collect(cfg, {}, NOW, fake_io(docker_logs=boom))
    assert b.records == [] and "dlp" not in b.commit and any("반출" in n for n in b.notes)


def test_반출_기록은_컨테이너를_정해야_모은다(cfg):
    from plantcollect import records

    assert not records.enabled(cfg)
    cfg.dlp_container = "plant-dlp"
    assert records.enabled(cfg)
    assert collect(Config(data_dir=cfg.data_dir), {}, NOW, fake_io()).records == []  # 설정이 없으면 읽지도 않는다(읽으면 fake_io가 실패한다)


def test_반출_기록의_창은_커서부터다(cfg):
    seen = []
    cfg.dlp_container = "plant-dlp"
    collect(cfg, {"dlp": "2026-12-14T10:20:00"}, NOW, fake_io(docker_logs=lambda c, a, b: seen.append((a, b)) or ""))
    assert seen == [(datetime(2026, 12, 14, 10, 20, tzinfo=KST), NOW.replace(microsecond=0))]
