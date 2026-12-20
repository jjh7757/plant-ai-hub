"""메일 왕복 점검: 시험 안에서 띄운 가짜 SMTP 서버와 가짜 메일함 API(mailpit 꼴)로 닿음·못 닿음·보내기 실패·닿은 메일 지움을 본다."""

import json
import re
import socket
import socketserver
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from plantcollect.checks import mailprobe
from plantcollect.config import Config, ConfigError, MailProbeSpec, parse_mail_probe
from plantcollect.runner import INTERVALS, Hooks, enabled, every, run_cycle, status_report

from .conftest import at

TO = "monitor-probe@garampower.example"


class Mailbox:
    """가짜 SMTP 서버(받은 메일을 mailbox에 넣거나 버리거나 거절한다)와 가짜 메일함 API."""

    def __init__(self) -> None:
        self.mode = "deliver"  # deliver | drop | refuse
        self.messages: list[dict] = [{"ID": "foreign-1", "Subject": "다른 메일(지우면 안 된다)"}]
        self.deleted: list[list[str]] = []
        self.searches: list[str] = []
        self.api_status = 200
        self.count = 0
        box = self

        class Smtp(socketserver.StreamRequestHandler):
            def reply(self, line: str) -> None:
                self.wfile.write((line + "\r\n").encode())

            def handle(self) -> None:
                self.reply("220 fake")
                subject, in_data = "", False
                for raw in self.rfile:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if in_data:
                        if line == ".":
                            in_data = False
                            if box.mode == "deliver":
                                box.count += 1
                                box.messages.append({"ID": f"m{box.count}", "Subject": subject})
                            self.reply("250 queued")
                        elif line.lower().startswith("subject:"):
                            subject = line.partition(":")[2].strip()
                        continue
                    cmd = line.upper()
                    if cmd.startswith(("EHLO", "HELO")):
                        self.reply("250 fake")
                    elif cmd.startswith("RCPT") and box.mode == "refuse":
                        self.reply("550 no such user")
                    elif cmd.startswith(("MAIL", "RCPT")):
                        self.reply("250 ok")
                    elif cmd.startswith("DATA"):
                        in_data = True
                        self.reply("354 go")
                    elif cmd.startswith("QUIT"):
                        self.reply("221 bye")
                        return
                    else:
                        self.reply("250 ok")

        class Api(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:  # noqa: D401 - 조용히
                pass

            def send(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                u = urlparse(self.path)
                if self.headers.get("Authorization"):
                    box.searches.append("auth")
                if box.api_status != 200:
                    return self.send(box.api_status, {})
                assert u.path == "/api/v1/search"
                q = parse_qs(u.query)["query"][0]
                box.searches.append(q)
                token = re.fullmatch(r'subject:"(.*)"', q)[1]
                hit = [m for m in box.messages if token in m["Subject"]]
                self.send(200, {"messages": hit, "messages_count": len(hit)})

            def do_DELETE(self) -> None:
                assert urlparse(self.path).path == "/api/v1/messages"
                ids = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["IDs"]
                box.deleted.append(ids)
                box.messages = [m for m in box.messages if m["ID"] not in ids]
                self.send(200, {})

        self.smtp = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Smtp)
        self.smtp.daemon_threads = True
        self.api = HTTPServer(("127.0.0.1", 0), Api)
        for srv in (self.smtp, self.api):
            threading.Thread(target=srv.serve_forever, daemon=True).start()

    @property
    def spec(self) -> MailProbeSpec:
        return MailProbeSpec("127.0.0.1", self.smtp.server_address[1], TO, f"http://127.0.0.1:{self.api.server_address[1]}")

    def close(self) -> None:
        for srv in (self.smtp, self.api):
            srv.shutdown()
            srv.server_close()


@pytest.fixture
def box():
    b = Mailbox()
    yield b
    b.close()


T0 = 1_000_000.0


def step(cfg: Config, st: dict, t: float, **kw):
    """시계를 `t`(초)로 두고 한 주기. 실제로 기다리지 않는다."""
    return {r.check_id: r for r in mailprobe.check_mailprobe(cfg, st, wall=lambda: t, **kw)}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_보내는_주기에는_보내고_바로_돌아온다(box):
    cfg, st = Config(mail_probe=box.spec), {}
    res = step(cfg, st, T0, token="abc123")
    assert list(res) == ["mail:probe:send"] and res["mail:probe:send"].level == "정상"
    assert box.searches == []  # 기다리며 찾지 않는다
    assert st["token"] == "abc123" and st["sent_at"] == T0 and st["last_sent"] == T0
    assert [m["Subject"] for m in box.messages][-1] == "[plantcollect-probe] abc123"


def test_다음_주기에_한_번만_찾아_닿으면_정상이고_지운다(box):
    cfg, st = Config(mail_probe=box.spec), {}
    step(cfg, st, T0, token="abc123")
    res = step(cfg, st, T0 + 5)
    p = res["mail:probe"]
    assert p.level == "정상" and not p.failed and p.source == "메일중계" and p.metrics == {"seconds": 5.0}
    assert len(box.searches) == 1 and 'subject:"abc123"' in box.searches[0]
    assert [m["ID"] for m in box.messages] == ["foreign-1"]  # 시험 메일은 지워졌고 다른 메일은 그대로다
    assert box.deleted == [["m1"]] and "token" not in st and "sent_at" not in st


def test_60초_안에는_기다리고_지나면_못_닿음(box):
    box.mode = "drop"
    cfg, st = Config(mail_probe=box.spec), {}
    step(cfg, st, T0, token="t1")
    assert step(cfg, st, T0 + 30) == {} and st["token"] == "t1"  # 아직 기다린다
    assert step(cfg, st, T0 + 60) == {}  # 60초 정각까지는 기다린다
    res = step(cfg, st, T0 + 61)
    p = res["mail:probe"]
    assert p.level == "상" and p.failed and p.fail_threshold == 2 and "60초" in p.detail and "token" not in st
    assert box.deleted == []


def test_보낸_간격_전에는_다시_보내지_않는다(box):
    cfg, st = Config(mail_probe=box.spec, mail_probe_every_sec=900), {}
    step(cfg, st, T0, token="a")
    step(cfg, st, T0 + 5)  # 닿음
    assert step(cfg, st, T0 + 100, token="b") == {} and box.count == 1  # 간격 전: 보내지 않는다
    assert step(cfg, st, T0 + 899, token="b") == {} and box.count == 1
    res = step(cfg, st, T0 + 900, token="b")
    assert list(res) == ["mail:probe:send"] and box.count == 2 and st["token"] == "b"


def test_못_닿은_뒤에도_간격을_지킨다(box):
    box.mode = "drop"
    cfg, st = Config(mail_probe=box.spec, mail_probe_every_sec=120), {}
    step(cfg, st, T0, token="a")
    step(cfg, st, T0 + 61)  # 못 닿음 판정. 간격(120초) 전이라 새로 보내지 않는다
    assert "token" not in st
    assert step(cfg, st, T0 + 119, token="b") == {}
    assert list(step(cfg, st, T0 + 120, token="b")) == ["mail:probe:send"]


def test_다시_시작해도_상태의_표식을_이어서_찾는다(box):
    cfg, st = Config(mail_probe=box.spec), {}
    step(cfg, st, T0, token="keep")
    st2 = json.loads(json.dumps(st))  # 상태 파일을 거쳐 새 프로세스가 읽은 것
    res = step(cfg, st2, T0 + 20)
    assert res["mail:probe"].level == "정상" and res["mail:probe"].metrics == {"seconds": 20.0}


def test_오래된_표식은_판정하지_않고_남은_시험_메일을_지운다(box):
    box.messages.append({"ID": "old-1", "Subject": "[plantcollect-probe] old"})
    cfg = Config(mail_probe=box.spec, mail_probe_every_sec=900)
    st = {"token": "old", "sent_at": T0 - 4000, "last_sent": T0}  # 간격은 지나지 않음
    assert step(cfg, st, T0 + 10) == {}  # 판정 없음
    assert box.deleted == [["old-1"]] and "token" not in st
    st = {"token": "old", "sent_at": T0 - 4000, "last_sent": T0 - 4000}  # 간격이 지났으면 지운 뒤 새로 보낸다
    res = step(cfg, st, T0 + 10, token="new")
    assert list(res) == ["mail:probe:send"] and st["token"] == "new"


def test_보내기가_실패하면_보내기_점검만_상이고_표식을_두지_않는다(box):
    cfg, st = Config(mail_probe=MailProbeSpec("127.0.0.1", free_port(), TO, box.spec.api)), {}  # 아무도 듣지 않는 포트
    res = step(cfg, st, T0)
    assert list(res) == ["mail:probe:send"]  # 닿는지는 알 수 없으므로 판정하지 않는다
    s = res["mail:probe:send"]
    assert s.level == "상" and s.failed and s.fail_threshold == 2
    assert "token" not in st and box.searches == []


def test_받는_서버가_거절해도_보내기_실패(box):
    box.mode = "refuse"
    s = step(Config(mail_probe=box.spec), {}, T0)["mail:probe:send"]
    assert s.level == "상" and s.failed


def test_메일함_API가_죽어_있으면_60초_뒤_못_닿음으로_알린다(box):
    cfg, st = Config(mail_probe=box.spec), {}
    step(cfg, st, T0)
    box.api_status = 500
    assert step(cfg, st, T0 + 30) == {}  # 60초 안에는 기다린다
    p = step(cfg, st, T0 + 61)["mail:probe"]
    assert p.level == "상" and p.failed and "API 응답 실패" in p.detail


def test_받는_주소와_메일_내용은_싣지_않는다(box):
    box.mode = "drop"
    cfg, st = Config(mail_probe=box.spec), {}
    out = list(mailprobe.check_mailprobe(cfg, st, wall=lambda: T0)) + list(mailprobe.check_mailprobe(cfg, st, wall=lambda: T0 + 61))
    assert out
    for r in out:
        blob = repr((r.title, r.ok_title, r.detail, r.metrics, r.asset, r.user))
        assert "monitor-probe" not in blob and "garampower" not in blob and "자동으로 지워" not in blob


def test_꺼져_있으면_아무것도_하지_않는다():
    assert mailprobe.check_mailprobe(Config(), {}) == []


def test_두_번_이어서_못_닿으면_알리고_닿으면_복구(cfg, state, box):
    cfg.mail_probe, cfg.mail_probe_every_sec = box.spec, 60
    clock = {"t": T0}
    hooks = Hooks(mailprobe=lambda c, st: mailprobe.check_mailprobe(c, st, wall=lambda: clock["t"]))

    def cycle(dt: float):
        clock["t"] = T0 + dt
        return run_cycle(cfg, state, now=at(0) + timedelta(seconds=dt), only={"mailprobe"}, send=False, hooks=hooks, force=True)

    box.mode = "drop"
    assert cycle(0).new_events == []  # 보냄
    assert cycle(61).new_events == []  # 못 닿음 한 번: 알리지 않는다(이 주기에 다시 보낸다)
    ev = [e for e in cycle(122).new_events if e["source_event_id"].startswith("mail:probe|")]
    assert len(ev) == 1 and ev[0]["severity"] == "상" and "monitor-probe" not in json.dumps(ev, ensure_ascii=False)
    box.mode = "deliver"
    assert cycle(183).new_events == []  # 앞서 보낸 것의 세 번째 판정(여전히 상, 알림 없음). 이 주기에 닿는 메일을 보낸다
    r = cycle(190)
    assert [(e["severity"], e["source_event_id"].split("|")[0]) for e in r.new_events] == [("정보", "mail:probe")]
    ids = {c["check_id"]: c for c in status_report(cfg, state, at(0))["checks"]}
    assert ids["mail:probe"]["level"] == "정상" and set(ids["mail:probe"]["metrics"]) == {"seconds"} and ids["mail:probe"]["every_sec"] == 60


def test_주기와_켜기와_EVERY_SEC와의_분리(cfg, state):
    assert INTERVALS["mailprobe"] == 900 and every(cfg, "mailprobe") == 900 and not enabled(cfg, "mailprobe")
    cfg.mail_probe = MailProbeSpec("127.0.0.1", 1025, TO, "http://127.0.0.1:8025")
    assert enabled(cfg, "mailprobe")
    cfg.every_sec = 10
    assert every(cfg, "mailprobe") == 900  # 시험 메일 간격은 EVERY_SEC를 따르지 않는다
    cfg.mail_probe_every_sec = 120
    assert every(cfg, "mailprobe") == 120
    calls = []
    hooks = Hooks(mailprobe=lambda c, st: calls.append(1) or [])
    base = at(0)
    for sec in (0, 5, 10, 14, 20):  # 찾기는 EVERY_SEC(10초)마다 부른다
        run_cycle(cfg, state, now=base + timedelta(seconds=sec), only={"mailprobe"}, send=False, hooks=hooks)
    assert len(calls) == 3
    cfg.every_sec = None  # 없으면 30초
    calls.clear()
    state.last_run.clear()
    for sec in (0, 10, 29, 30):
        run_cycle(cfg, state, now=base + timedelta(seconds=sec), only={"mailprobe"}, send=False, hooks=hooks)
    assert len(calls) == 2


def test_설정을_읽는다():
    s = parse_mail_probe(f"smtp=127.0.0.1:1025,to={TO},api=http://127.0.0.1:8025/")
    assert s == MailProbeSpec("127.0.0.1", 1025, TO, "http://127.0.0.1:8025")
    assert parse_mail_probe("  ") is None and Config.from_env({}).mail_probe is None and Config.from_env({}).mail_probe_every_sec == 900
    assert Config.from_env({"PLANTCOLLECT_MAIL_PROBE": f"smtp=mx:25,to={TO},api=https://mail.test"}).mail_probe.smtp_host == "mx"
    assert Config.from_env({"PLANTCOLLECT_MAIL_PROBE_EVERY_SEC": "60"}).mail_probe_every_sec == 60


@pytest.mark.parametrize("text", ["59", "0", "abc", "-5", "1.5"])
def test_보내기_간격이_틀리면_멈춘다(text):
    with pytest.raises(ConfigError):
        Config.from_env({"PLANTCOLLECT_MAIL_PROBE_EVERY_SEC": text})


@pytest.mark.parametrize("text", [
    "smtp=127.0.0.1:1025,to=" + TO,  # api 없음
    f"smtp=127.0.0.1,to={TO},api=http://x:1",  # 포트 없음
    f"smtp=127.0.0.1:99999,to={TO},api=http://x:1",
    f"smtp=127.0.0.1:abc,to={TO},api=http://x:1",
    "smtp=127.0.0.1:1025,to=받는사람,api=http://x:1",  # @ 없음
    "smtp=127.0.0.1:1025,to=a@b@c,api=http://x:1",
    "smtp=127.0.0.1:1025,to=a@b.example,api=ftp://x",
    "smtp=127.0.0.1:1025,to=a@b.example,api=x:8025",
    f"smtp=127.0.0.1:1025,to={TO},api=http://x:1,extra=1",
    f"smtp=127.0.0.1:1025,smtp=127.0.0.1:2,to={TO},api=http://x:1",
    f"smtp=127.0.0.1:1025,to=,api=http://x:1",
    "127.0.0.1:1025",
])
def test_설정_형식이_틀리면_멈춘다(text):
    with pytest.raises(ConfigError):
        Config.from_env({"PLANTCOLLECT_MAIL_PROBE": text})
