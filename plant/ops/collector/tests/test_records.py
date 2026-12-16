"""기록 보내기(IF-AI-25, AI 06 2절): 비밀값 가림, 상한, 커서, 첫 실행 기준, 자정 넘김, 보내는 순서, 허브 거절. Docker 없이 가짜 읽기 함수를 쓴다."""

import json
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from plant_common.integration import signing
from plant_common.integration.client import IfClient, set_transport

from plantcollect import records
from plantcollect.checks.mail import ReadError
from plantcollect.config import Config
from plantcollect.model import KST, SRC_SERVER, CheckResult, iso
from plantcollect.records import IO, collect
from plantcollect.runner import Hooks, run_cycle
from plantcollect.sender import ALERTS_PATH, RECORDS_PATH, send_records

from .conftest import at

RAW_KEY = "k" * 43
HUB_WORD = re.compile(r"[\w가-힣.:/@\-]{1,100}")  # 허브 IF-AI-25의 글 칸 규칙
NOW = datetime(2026, 12, 14, 10, 0, 30, tzinfo=KST)
UNTIL = NOW  # 창은 지금까지: 경보가 난 바로 그때의 기록이 빠지면 안 된다


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    set_transport(None)


def fake_io(**kw) -> IO:
    def no(*_):
        raise AssertionError("부르면 안 되는 읽기")
    base = dict(fw=no, remote_log=no, remote_history=no, docker_logs=no, inspect=no, top=no, read_file=no, read_config=no)
    return IO(**{**base, **kw})


def check_hub_rules(rows):
    """허브가 한 줄이라도 틀리면 묶음 전체를 422로 거절한다. 같은 규칙으로 모든 줄을 본다."""
    ids = [r["source_id"] for r in rows]
    assert len(ids) == len(set(ids)), "같은 묶음 안에 같은 source_id"
    for r in rows:
        assert r["kind"] in ("통신", "로그인", "로그", "변경", "프로세스")
        for k in ("source_id", "host", "src", "src_name", "dst", "dst_name", "action", "user", "service", "level"):
            if k in r:
                assert HUB_WORD.fullmatch(r[k]), (k, r[k])
        datetime.fromisoformat(r["at"])
        assert len(r.get("text", "")) <= 1000 and "://" not in r.get("text", "")
        if "port" in r:
            assert isinstance(r["port"], int) and 0 <= r["port"] <= 65535
        v = r.get("values", {})
        assert len(json.dumps(v, ensure_ascii=False)) <= 500
        assert all(isinstance(x, (int, float)) and not isinstance(x, bool) or isinstance(x, str) and len(x) <= 60 for x in v.values())


def fw_line(ts, src, sp, dst, dp, rest="Flags [S], seq 1, win 64240, length 0"):
    return f"{ts} IP {src}.{sp} > {dst}.{dp}: {rest}"


# ---------------------------------------------------------------- 글 다듬기

def test_비밀값은_가리고_링크는_뗀다():
    m = records.mask
    assert m("login password=hunter2 ok") == "login password=*** ok"
    assert m("DB_PASSWORD=abc123 MSSQL_SA_PASSWORD='s e c'") == "DB_PASSWORD=*** MSSQL_SA_PASSWORD=***"
    assert m("run --token abcdef --name x") == "run --token *** --name x"
    assert m("run --password=abc --api-key zzz") == "run --password=*** --api-key ***"
    assert m("PASS: topsecret") == "PASS: ***"
    assert m("Authorization: Bearer eyJhbGciOi.abc.def") == "Authorization: Bearer ***"
    assert m("curl -H 'x' Bearer abcdef123456") == "curl -H 'x' Bearer ***"
    assert "abc" not in m('{"password": "abc", "user": "kim"}') and '"user": "kim"' in m('{"password": "abc", "user": "kim"}')
    assert m("GET https://user:pw123@host.example/path?x=1") == "GET user:***@host.example/path?x=1"
    assert m("see http://a.example/x and https://b.example") == "see a.example/x and b.example"
    assert m("-----BEGIN RSA PRIVATE KEY----- MIIEow") == "-----BEGIN PRIVATE KEY----- ***"
    assert "\x1b" not in m("\x1b[31mERROR\x1b[0m boom\tx\r")
    assert len(m("가" * 5000)) == 1000
    assert m("토큰 없는 평범한 줄 token count 3") == "토큰 없는 평범한 줄 token count 3"  # `=`·`:`가 없으면 그대로


def test_허브_칸_규칙에_맞지_않는_값은_바꾸거나_뺀다():
    cfg = Config(fw_hosts=[("10.0.0.1", "서버 이름!")])
    mk = records.Maker(cfg, NOW)
    r = mk.make("로그", ("k",), NOW, "my host/이상한 서버", src="10.0.0.1", port=70000, service="a b;c", level="매우나쁨",
                user="kim; DROP", text="x", values={"ok": 1, "long": "가" * 100, "bool": True, "none": None, "obj": {"a": 1}})
    check_hub_rules([r])
    assert r["host"] == "my_host/이상한_서버" and r["src_name"] == "서버_이름_" and "port" not in r and "level" not in r
    assert "user" not in r  # 계정은 바꾸지 않고 뺀다
    assert r["service"] == "a_b_c" and r["values"]["bool"] == 1 and len(r["values"]["long"]) == 60 and "obj" not in r["values"]
    big = mk.make("로그", ("k2",), NOW, "h", values={f"key{i}": "x" * 50 for i in range(30)})
    assert len(json.dumps(big["values"], ensure_ascii=False)) <= 500


def test_source_id는_내용으로_정해져_다시_보내도_같다():
    cfg = Config()
    a = records.Maker(cfg, NOW).make("통신", ("fw", "m", "1.1.1.1"), NOW, "fw")
    b = records.Maker(cfg, NOW + timedelta(hours=1)).make("통신", ("fw", "m", "1.1.1.1"), NOW, "fw")
    assert a["source_id"] == b["source_id"] and a["source_id"].startswith("net-")


# ---------------------------------------------------------------- 통신

def fw_cfg():
    return Config(fw_container="fw", fw_hosts=[("10.90.40.11", "app"), ("10.90.20.20", "vdi-host")])


def test_통신은_분_출발지_목적지_포트로_묶고_재전송은_한_번():
    cfg = fw_cfg()
    drops = [fw_line("2026-12-14 00:55:01.1", "10.90.40.11", 40000 + i, "10.90.20.20", 3389) for i in range(3)]  # 00:55 UTC = 09:55 KST
    drops += [fw_line("2026-12-14 00:55:02.1", "10.90.40.11", 40000, "10.90.20.20", 3389)]  # 같은 출발 포트: 재전송
    drops += [fw_line("2026-12-14 00:55:50.1", "10.90.40.11", 50000, "10.90.20.20", 1433, "Flags [S.], seq 1, ack 2")]  # 응답 패킷
    drops += [fw_line("2026-12-14 00:56:01.1", "10.90.40.11", 40000, "10.90.20.20", 3389), "깨진 줄", ""]  # 다음 분
    drops += [fw_line("2026-12-14 00:55:09.1", "10.90.40.11", 5000, "10.90.40.53", 53, "4660+ A? x.example. (30)")]
    spoof = [fw_line("2026-12-14 00:55:30.1", "10.90.70.11", 1, "10.90.40.12", 22)]
    seen = []
    io = fake_io(fw=lambda name, s, u: seen.append((name, s, u)) or "\n".join(drops if name == "drops.log" else spoof))
    b = collect(cfg, {}, NOW, io)
    rows = b.records
    check_hub_rules(rows)
    assert seen[0][1:] == (UNTIL - timedelta(minutes=15), UNTIL)  # 첫 실행은 15분 전부터, 지금까지
    by = {(r["service"], r["port"], r["at"][:16]): r for r in rows if r["kind"] == "통신"}
    r = by[("drops", 3389, "2026-12-14T09:55")]
    assert r["values"] == {"count": 3, "proto": "tcp"} and r["src_name"] == "app" and r["dst_name"] == "vdi-host" and r["action"] == "차단"
    assert by[("drops", 3389, "2026-12-14T09:56")]["values"]["count"] == 1
    assert ("drops", 1433, "2026-12-14T09:55") not in by
    assert by[("drops", 53, "2026-12-14T09:55")]["values"]["proto"] == "udp"
    assert by[("spoof", 22, "2026-12-14T09:55")]["host"] == "fw"
    assert b.commit == {"net": "2026-12-14T10:00:30"} and b.notes == []


def test_통신은_종류별_상한을_넘으면_잘랐다고_알린다():
    cfg = fw_cfg()
    drops = [fw_line("2026-12-14 00:55:01.1", "10.90.40.11", 40000, "10.90.20.20", 1000 + i) for i in range(1500)]
    drops += [fw_line("2026-12-14 00:55:02.1", "10.90.40.11", 40000 + j, "10.90.20.20", 9) for j in range(5)]  # 많이 반복된 묶음은 남는다
    b = collect(cfg, {}, NOW, fake_io(fw=lambda n, s, u: "\n".join(drops) if n == "drops.log" else ""))
    flows = [r for r in b.records if r["kind"] == "통신"]
    cut = [r for r in b.records if r["kind"] == "로그"]
    assert len(flows) == records.FLOW_CAP and any(r["port"] == 9 and r["values"]["count"] == 5 for r in flows)
    assert len(cut) == 1 and cut[0]["service"] == "plantcollect" and cut[0]["level"] == "경고" and cut[0]["values"] == {"total": 1501, "kept": 300}
    check_hub_rules(b.records)


# ---------------------------------------------------------------- 로그인

def remote_cfg():
    return Config(remote_container="remote", remote_db_container="db", fw_hosts=[("10.90.90.66", "attacker"), ("10.90.15.80", "remote")])


GFAIL = '{} [http-nio-8080-exec-1] WARN  o.a.g.r.auth.AuthenticationService - Authentication attempt from {} for user "{}" failed.'
GBLOCK = '{} [http-nio-8080-exec-2] WARN  o.a.g.r.auth.AuthenticationService - Blocking authentication attempt from address "{}"'


def test_로그인_실패는_분과_주소로_묶고_계정은_보내지_않는다():
    log = "\n".join([
        "2026-12-14T00:55:01.100000000Z " + GFAIL.format("00:55:01.100", "10.90.90.66", "admin\" 가짜 계정"),
        "2026-12-14T00:55:20.100000000Z " + GFAIL.format("00:55:20.100", "10.90.90.66", "root"),
        "2026-12-14T00:55:40.100000000Z " + GBLOCK.format("00:55:40.100", "10.90.90.66"),
        "2026-12-14T00:56:05.100000000Z " + GFAIL.format("00:56:05.100", "10.90.90.77", "x"),
        "2026-12-14T00:56:06.100000000Z 평범한 줄",
    ])
    hist = "ext01\t10.90.90.66\t1797209700\n이상한 계정!\t10.90.90.66\t1797209760\nbroken\n"  # 1797209700 = 00:55:00 UTC
    b = collect(remote_cfg(), {}, NOW, fake_io(remote_log=lambda s, u: log, remote_history=lambda s, u: hist))
    check_hub_rules(b.records)
    fails = [r for r in b.records if r.get("action") == "실패"]
    assert [r["values"] for r in fails] == [{"count": 3, "blocked": 1}, {"count": 1, "blocked": 0}]
    assert fails[0]["src_name"] == "attacker" and fails[0]["dst_name"] == "remote" and "user" not in fails[0]
    assert "admin" not in json.dumps(b.records, ensure_ascii=False)
    oks = [r for r in b.records if r.get("action") == "성공"]
    assert oks[0]["user"] == "ext01" and oks[0]["at"] == "2026-12-14T09:55:00" and "user" not in oks[1]
    assert set(b.commit) == {"login-fail", "login-ok"}


def test_날짜_없는_로그는_창으로_날짜를_정하고_자정을_넘는_창도_맞는다():
    since, until = datetime(2026, 12, 14, 23, 50, tzinfo=KST), datetime(2026, 12, 15, 0, 10, tzinfo=KST)
    got = lambda s: records.stamp(s, since, until, until)[0]  # noqa: E731
    assert got("23:55:00.500 [t] WARN x") == datetime(2026, 12, 14, 23, 55, 0, tzinfo=KST)  # 어제 날짜
    assert got("00:05:00.500 [t] WARN x") == datetime(2026, 12, 15, 0, 5, 0, tzinfo=KST)  # 오늘 날짜
    assert got("시각 없는 줄") == until  # 읽은 시각
    t, rest, key = records.stamp("2026-12-14T15:00:00.123456789Z 본문", since, until, until)
    assert t == datetime(2026, 12, 15, 0, 0, 0, 123456, tzinfo=KST) and rest == "본문" and key.endswith("789")
    # 창 안에서 못 찾으면 창 시작으로
    assert got("12:00:00.0 [t] x") >= since
    # 실제 읽기 경로: 날짜 없는 줄도 묶는다
    cfg = remote_cfg()
    log = "\n".join([GFAIL.format("23:57:10.000", "10.90.90.66", "a"), GFAIL.format("00:03:10.000", "10.90.90.66", "a")])
    c = records.Ctx(cfg, {"login-fail": iso(since)}, datetime(2026, 12, 15, 0, 10, 20, tzinfo=KST), fake_io(remote_log=lambda s, u: log))
    cfg.remote_db_container = ""
    records.logins(c)
    assert sorted(r["at"] for r in c.batch.records) == ["2026-12-14T23:57:10", "2026-12-15T00:03:10"]


# ---------------------------------------------------------------- 로그

def test_컨테이너_로그_상한과_단계와_시각():
    cfg = Config(rec_containers=[("app", "c-app"), ("mx/rspamd", "c-rspamd")])
    lines = [f"2026-12-14T00:{50 + i // 60:02d}:{i % 60:02d}.000000000Z INFO ok {i}" for i in range(80)]
    lines += [f"2026-12-14T00:58:{i % 60:02d}.5Z ERROR boom {i}" for i in range(200)]
    lines += ["2026-12-14T00:59:01.0Z WARN  something password=hunter2 https://x.example/a", "시각 없는 줄은 건너뛰지 않는다"]
    io = fake_io(docker_logs=lambda c, s, u: "\n".join(lines) if c == "c-app" else "", inspect=lambda c: {}, top=lambda c: "")
    b = collect(cfg, {}, NOW, io)
    rows = [r for r in b.records if r["kind"] == "로그"]
    check_hub_rules(b.records)
    app = [r for r in rows if r["host"] == "app" and r["service"] == "app"]
    cut = [r for r in rows if r["service"] == "plantcollect"]
    levels = [r["level"] for r in app]
    assert levels.count("오류") + levels.count("경고") == 150  # 오류·경고는 최근 150줄
    assert levels.count("정보") <= 50 and len(cut) == 1 and cut[0]["host"] == "app"
    assert not any("hunter2" in r["text"] or "://" in r["text"] for r in rows)
    assert [r["at"] for r in app] == sorted(r["at"] for r in app)
    assert "log:app" in b.commit and "log:mx/rspamd" in b.commit
    # 그 곳이 있어도 읽은 것이 없으면 기록은 없다
    assert not [r for r in rows if r["host"] == "mx"]


def test_로그_상한_안이면_자르지_않고_오류와_경고를_가린다():
    cfg = Config(rec_containers=[("app", "c")])
    lines = ["2026-12-14T00:58:00Z INFO 시작", "2026-12-14T00:58:01Z WARN 느림", "2026-12-14T00:58:02Z java.lang.NullPointerException: x",
             "2026-12-14T00:58:03Z connection refused", "2026-12-14T00:58:04Z 정상 응답 errors=0"]
    b = collect(cfg, {}, NOW, fake_io(docker_logs=lambda c, s, u: "\n".join(lines), inspect=lambda c: {}, top=lambda c: ""))
    got = {r["text"]: r["level"] for r in b.records if r["kind"] == "로그"}
    assert got == {"INFO 시작": "정보", "WARN 느림": "경고", "java.lang.NullPointerException: x": "오류", "connection refused": "경고", "정상 응답 errors=0": "정보"}


def test_로그_파일은_처음엔_끝_64KB만_읽고_위치를_이어서_읽는다(tmp_path):
    p = tmp_path / "erp.log"
    p.write_bytes("".join(f"가나다 {i:04d} " + "x" * 100 + "\n" for i in range(3000)).encode())  # 64KB보다 크다
    cfg = Config(rec_files=[("erp/erp-api", str(p))])
    b = collect(cfg, {}, NOW, fake_io(read_file=records.read_from))
    first = [r for r in b.records if r["kind"] == "로그" and r["service"] != "plantcollect"]
    pos = b.commit["file:erp/erp-api"]["pos"]
    assert pos == p.stat().st_size and len(first) == records.LOG_OK_CAP and len(b.records) == len(first) + 1  # 50줄과 자른 알림
    assert all(r["host"] == "erp" and r["service"] == "erp-api" and r["at"] == "2026-12-14T10:00:30" for r in first)  # 시각이 없으면 읽은 시각
    assert first[0]["text"].startswith("가나다")  # 잘린 첫 줄은 버렸다
    with open(p, "ab") as f:
        f.write("2026-12-14 09:59:10 ERROR 결재 실패 password=pw1\n다 쓰지 않은 줄".encode())
    b2 = collect(cfg, {"file:erp/erp-api": {"pos": pos}}, NOW, fake_io(read_file=records.read_from))
    rows = [r for r in b2.records if r["kind"] == "로그"]
    assert len(rows) == 1 and rows[0]["level"] == "오류" and rows[0]["at"] == "2026-12-14T09:59:10" and "pw1" not in rows[0]["text"]
    pos2 = b2.commit["file:erp/erp-api"]["pos"]
    assert pos2 == p.stat().st_size - len("다 쓰지 않은 줄".encode())  # 다 쓴 줄까지만
    with open(p, "ab") as f:
        f.write(b"\n")
    b3 = collect(cfg, {"file:erp/erp-api": {"pos": pos2}}, NOW, fake_io(read_file=records.read_from))
    assert [r["text"] for r in b3.records] == ["다 쓰지 않은 줄"]
    # 파일이 교체돼 줄었으면 처음부터(끝 64KB)
    p.write_bytes("새 파일\n".encode())
    b4 = collect(cfg, {"file:erp/erp-api": {"pos": 99999}}, NOW, fake_io(read_file=records.read_from))
    assert [r["text"] for r in b4.records] == ["새 파일"]


def test_로그_파일을_못_읽어도_다른_곳은_읽고_커서는_옮기지_않는다(tmp_path):
    ok = tmp_path / "a.log"
    ok.write_text("한 줄\n", encoding="utf-8")
    cfg = Config(rec_files=[("a/x", str(ok)), ("b/y", str(tmp_path / "없음.log"))])
    b = collect(cfg, {}, NOW, fake_io(read_file=records.read_from))
    assert "file:a/x" in b.commit and "file:b/y" not in b.commit and any("b/y" in n for n in b.notes)


# ---------------------------------------------------------------- 변경

def test_설정_파일은_첫_실행에_기준만_저장하고_다음에_바뀐_줄만_보낸다(tmp_path):
    p = tmp_path / "nft.conf"
    old = "accept A\naccept B\n\n  accept C  \nsecret_token=abc123\nurl http://x.example/a\n"
    p.write_text(old, encoding="utf-8")
    cfg = Config(rec_configs=[("fw/nftables.conf", str(p))])
    b = collect(cfg, {}, NOW, fake_io(read_config=records.read_config))
    assert b.records == []
    base = b.commit["cfg:fw/nftables.conf"]
    assert base["lines"] == ["accept A", "accept B", "accept C", "secret_token=***", "url x.example/a"]  # 상태에는 가린 줄만
    p.write_text("accept A\naccept C\naccept D\nsecret_token=zzz\nurl x.example/a\n", encoding="utf-8")
    b2 = collect(cfg, {"cfg:fw/nftables.conf": base}, NOW, fake_io(read_config=records.read_config))
    check_hub_rules(b2.records)
    got = [(r["action"], r["text"]) for r in b2.records]
    assert got == [("삭제", "accept B"), ("추가", "accept D")] and all(r["host"] == "fw" and r["service"] == "nftables.conf" for r in b2.records)
    mtime = datetime.fromtimestamp(p.stat().st_mtime, KST).replace(microsecond=0)
    assert b2.records[0]["at"] == iso(mtime)
    assert "abc123" not in json.dumps(b.commit) and "zzz" not in json.dumps(b2.records)  # 값이 바뀌어도 가린 줄은 같다
    # 같은 파일이면 아무것도 보내지 않는다
    b3 = collect(cfg, {"cfg:fw/nftables.conf": b2.commit["cfg:fw/nftables.conf"]}, NOW, fake_io(read_config=records.read_config))
    assert b3.records == []


def test_설정_파일의_줄_순서가_바뀌어도_폭증하지_않고_상한이_있다(tmp_path):
    lines = [f"rule {i} accept" for i in range(400)]
    moved = lines[:100] + lines[300:310] + lines[100:300] + lines[310:]  # 열 줄을 앞으로 옮김
    ops = records.diff_lines(lines, moved)
    assert len(ops) == 20  # 지우고 다시 넣은 열 줄씩. 인덱스 비교였다면 수백 줄
    p = tmp_path / "big.conf"
    p.write_text("\n".join(f"new line {i}" for i in range(100)), encoding="utf-8")
    cfg = Config(rec_configs=[("db/big.conf", str(p))])
    b = collect(cfg, {"cfg:db/big.conf": {"lines": [f"old line {i}" for i in range(100)]}}, NOW, fake_io(read_config=records.read_config))
    changes = [r for r in b.records if r["kind"] == "변경"]
    assert len(changes) == records.CONFIG_CAP + 1 and changes[-1]["values"] == {"total": 200, "kept": 40}
    ids = [r["source_id"] for r in changes]
    assert len(set(ids)) == len(ids)


def test_컨테이너_시작과_중지는_창_안의_것만():
    cfg = Config(rec_containers=[("app", "c-app"), ("db", "c-db")])
    states = {"c-app": {"StartedAt": "2026-12-14T00:58:00.5Z", "FinishedAt": "2026-12-14T00:57:00Z", "ExitCode": 137, "OOMKilled": True},
              "c-db": {"StartedAt": "2026-12-13T01:00:00Z", "FinishedAt": "0001-01-01T00:00:00Z", "ExitCode": 0}}
    b = collect(cfg, {}, NOW, fake_io(docker_logs=lambda c, s, u: "", inspect=lambda c: states[c], top=lambda c: ""))
    ev = [r for r in b.records if r["kind"] == "변경"]
    assert [(r["host"], r["action"], r["at"]) for r in ev] == [("app", "시작", "2026-12-14T09:58:00"), ("app", "중지", "2026-12-14T09:57:00")]
    assert ev[1]["values"] == {"exit_code": 137, "oom": 1} and "137" in ev[1]["text"]
    check_hub_rules(b.records)


# ---------------------------------------------------------------- 프로세스

TOP = """PID                 USER                ELAPSED             %CPU                COMMAND
13856               root                629                 0.0                 tcpdump -l -n -tttt -i nflog:1
16248               1001                04:40               3.3                 bad row
16249               1001                280                 3.3                 /opt/java/openjdk/bin/java -Dpass=abc --password hunter2 -classpath http://x.example/a.jar
"""


def test_프로세스는_주기마다_같은_시각의_새_묶음():
    cfg = Config(rec_containers=[("remote/guacamole", "c-remote")])
    io = fake_io(docker_logs=lambda c, s, u: "", inspect=lambda c: {}, top=lambda c: TOP)
    b1 = collect(cfg, {}, NOW, io)
    b2 = collect(cfg, {}, NOW + timedelta(minutes=1), io)
    p1 = [r for r in b1.records if r["kind"] == "프로세스"]
    check_hub_rules(b1.records)
    assert [r["service"] for r in p1] == ["tcpdump", "java"] and len({r["at"] for r in p1}) == 1 and p1[0]["host"] == "remote"
    assert p1[0]["values"] == {"pid": 13856, "run_as": "root", "up_sec": 629, "cpu": 0.0} and p1[1]["values"]["run_as"] == "1001"
    assert "hunter2" not in p1[1]["text"] and "://" not in p1[1]["text"]
    p2 = [r for r in b2.records if r["kind"] == "프로세스"]
    assert not {r["source_id"] for r in p1} & {r["source_id"] for r in p2}  # 매번 새 묶음
    assert p1[0]["at"] != p2[0]["at"]
    with pytest.raises(ReadError):
        records.parse_top("UID PID\n1 2")


def test_docker_top_읽기_명령():
    seen = []
    import plantcollect.records as r

    orig = r._docker
    r._docker = lambda a: seen.append(a) or ""
    try:
        r.docker_top("c1")
    finally:
        r._docker = orig
    assert seen == [["top", "c1", "-eo", "pid,user,etimes,pcpu,args"]]


# ---------------------------------------------------------------- 창과 커서

def test_창은_커서부터이고_6시간보다_오래_끊겨도_6시간_전부터():
    cfg = fw_cfg()
    seen = []
    io = fake_io(fw=lambda n, s, u: seen.append((s, u)) or "")
    collect(cfg, {"net": "2026-12-14T09:30:00"}, NOW, io)
    assert seen[0] == (datetime(2026, 12, 14, 9, 30, tzinfo=KST), UNTIL)
    seen.clear()
    b = collect(cfg, {"net": "2026-12-10T00:00:00"}, NOW, io)
    assert seen[0] == (UNTIL - timedelta(hours=6), UNTIL) and b.commit["net"] == "2026-12-14T10:00:30"
    seen.clear()
    assert collect(cfg, {"net": "2026-12-14T10:00:30"}, NOW, io).commit == {} and seen == []  # 같은 초에 또 부르면 읽을 것이 없다


def test_설정이_하나도_없으면_아무것도_하지_않는다():
    assert not records.enabled(Config())
    assert collect(Config(), {}, NOW, fake_io()).records == []


def test_읽기_오류는_그_곳만_건너뛰고_커서를_옮기지_않는다():
    cfg = Config(rec_containers=[("a", "ca"), ("b", "cb")])

    def logs(c, s, u):
        if c == "ca":
            raise ReadError("docker 종료 코드 1")
        return "2026-12-14T00:58:00Z hello"

    b = collect(cfg, {}, NOW, fake_io(docker_logs=logs, inspect=lambda c: {}, top=lambda c: ""))
    assert "log:a" not in b.commit and "log:b" in b.commit and any("a" in n and "docker 종료 코드 1" in n for n in b.notes)
    assert [r["host"] for r in b.records if r["kind"] == "로그"] == ["b"]


def test_예상하지_못한_오류도_다른_기록을_막지_않는다():
    cfg = Config(fw_container="fw", rec_containers=[("b", "cb")])
    io = fake_io(fw=lambda n, s, u: 1 / 0, docker_logs=lambda c, s, u: "2026-12-14T00:58:00Z hi", inspect=lambda c: {}, top=lambda c: "")
    b = collect(cfg, {}, NOW, io)
    assert any("ZeroDivisionError" in n for n in b.notes) and any(r["kind"] == "로그" for r in b.records)


def test_시연_날짜는_at도_같은_날로_옮긴다():
    cfg = fw_cfg()
    cfg.demo_today = date(2027, 1, 20)
    drops = [fw_line("2026-12-14 00:55:01.1", "10.90.40.11", 1, "10.90.20.20", 22)]
    b = collect(cfg, {}, NOW, fake_io(fw=lambda n, s, u: "\n".join(drops) if n == "drops.log" else ""))
    assert b.records[0]["at"] == "2027-01-20T09:55:01"


# ---------------------------------------------------------------- 보내기와 주기

def hub(handler_log, records_status=200, alerts_status=200):
    def handler(req: httpx.Request) -> httpx.Response:
        handler_log.append((req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path == RECORDS_PATH:
            body = json.loads(req.content)
            return httpx.Response(records_status, json={"result": "ok", "processed": len(body["records"]), "skipped": 0})
        return httpx.Response(alerts_status, json={"result": "ok", "processed": 1})
    set_transport(httpx.MockTransport(handler))
    return IfClient(base_url="http://hub.test", account_id="ops-to-hub", sign_key=signing.derive_sign_key(RAW_KEY))


def rec_row(i):
    return {"kind": "로그", "source_id": f"log-{i}", "at": "2026-12-14T09:00:00", "host": "app", "text": "x"}


def bad_result():
    return CheckResult(check_id="svc:erp", source=SRC_SERVER, category="서비스", level="상", title="ERP 응답 없음", ok_title="ERP 응답", asset="erp")


def cycle_hooks(client, batch_fn, services=lambda c: []):
    return Hooks(services=services, disk=lambda c: [], sql=lambda c: [], mail=lambda c, s, u: ([], None), records=batch_fn, client=client)


def batch_of(n, commit=None):
    return lambda cfg, rec, now: records.Batch(records=[rec_row(i) for i in range(n)], commit=commit or {"net": "다음 커서"})


def rcfg(cfg):
    cfg.rec_containers = [("app", "c-app")]
    return cfg


def test_기록은_500건씩_나눠_보낸다():
    sent = []
    r = send_records(Config(), [rec_row(i) for i in range(1203)], hub(sent))
    assert [len(b["records"]) for _, b in sent] == [500, 500, 203] and r.sent == 1203 and r.advance


def test_경보보다_기록을_먼저_보내고_받은_뒤에_커서를_옮긴다(cfg, state):
    cfg = rcfg(cfg)
    sent = []
    h = cycle_hooks(hub(sent), batch_of(3), services=lambda c: [bad_result()])
    rep = run_cycle(cfg, state, now=at(0), force=True, hooks=h)
    paths = [p for p, _ in sent]
    assert paths.index(RECORDS_PATH) < paths.index(ALERTS_PATH)
    assert rep.rec_send.sent == 3 and state.data["rec"] == {"net": "다음 커서"}


def test_허브가_기록을_거절해도_경보는_가고_한동안_쉰다(cfg, state):
    cfg = rcfg(cfg)
    for status in (403, 404, 422):
        state.data["rec"], state.data["rec_pause"] = {}, None
        sent, calls = [], []
        h = cycle_hooks(hub(sent, records_status=status), lambda c, r, n: calls.append(1) or batch_of(2)(c, r, n),
                        services=lambda c: [bad_result()])
        state.levels.clear(), state.pending.clear(), state.latest.clear()
        rep = run_cycle(cfg, state, now=at(0), force=True, hooks=h)
        assert [p for p, _ in sent].count(ALERTS_PATH) == 1 and rep.send.sent == 1, status  # 경보는 그대로
        assert rep.rec_send.rejected == 2 and not rep.rec_send.retry_later
        assert state.data["rec"] == {"net": "다음 커서"}  # 다시 보내도 같으니 옮긴다
        if status in (403, 404):
            assert state.data["rec_pause"]  # 예전 판이면 쉰다
            run_cycle(cfg, state, now=at(1), hooks=h)  # 쉬는 동안은 모으지도 않는다
            assert len(calls) == 1


def test_기록_보내기가_5xx면_커서를_옮기지_않고_경보는_간다(cfg, state):
    cfg = rcfg(cfg)
    sent = []
    h = cycle_hooks(hub(sent, records_status=503), batch_of(2), services=lambda c: [bad_result()])
    rep = run_cycle(cfg, state, now=at(0), force=True, hooks=h)
    assert rep.rec_send.retry_later and state.data["rec"] == {} and rep.send.sent == 1
    assert state.data["rec_pause"] is None


def test_기록을_모으다_죽어도_경보는_간다(cfg, state):
    cfg = rcfg(cfg)
    sent = []

    def boom(cfg, rec, now):
        raise RuntimeError("읽기 실패")

    rep = run_cycle(cfg, state, now=at(0), force=True, hooks=cycle_hooks(hub(sent), boom, services=lambda c: [bad_result()]))
    assert any("기록 모으기 오류" in n for n in rep.notes) and rep.send.sent == 1 and rep.rec is None


def test_기록은_1분마다이고_새_경보가_생긴_주기에는_바로(cfg, state):
    cfg = rcfg(cfg)
    calls = []
    sent = []
    results = []
    h = cycle_hooks(hub(sent), lambda c, r, n: calls.append(n) or batch_of(1)(c, r, n), services=lambda c: results)
    run_cycle(cfg, state, now=at(0), hooks=h)
    run_cycle(cfg, state, now=at(0) + timedelta(seconds=30), hooks=h)  # 30초 뒤: 아직
    assert len(calls) == 1
    results.append(bad_result())  # 5분 점검이 아직이라 서비스 점검은 안 돈다. 돌 때가 되면 새 사건
    run_cycle(cfg, state, now=at(0) + timedelta(seconds=61), hooks=h)  # 1분 지남
    assert len(calls) == 2
    run_cycle(cfg, state, now=at(5), hooks=h)  # 5분: 서비스 점검이 돌아 새 사건 → 1분이 안 지났어도 바로
    assert len(calls) == 3
    state.last_run["records"] = iso(at(5) + timedelta(minutes=10))
    results[:] = [CheckResult(check_id="svc:pms", source=SRC_SERVER, category="서비스", level="상", title="PMS 응답 없음", ok_title="PMS", asset="pms")]
    run_cycle(cfg, state, now=at(10), hooks=h)  # 마지막이 미래여도 새 사건이면 모은다
    assert len(calls) == 4


def test_기록_설정이_없으면_기록을_부르지도_않는다(cfg, state):
    sent = []
    calls = []
    h = cycle_hooks(hub(sent), lambda c, r, n: calls.append(1) or batch_of(1)(c, r, n), services=lambda c: [bad_result()])
    rep = run_cycle(cfg, state, now=at(0), force=True, hooks=h)
    assert calls == [] and RECORDS_PATH not in [p for p, _ in sent] and rep.send.sent == 1 and rep.rec is None


def test_once_only는_records를_고르지_않으면_기록을_모으지_않는다(cfg, state):
    cfg = rcfg(cfg)
    calls = []
    h = cycle_hooks(hub([]), lambda c, r, n: calls.append(1) or batch_of(1)(c, r, n))
    run_cycle(cfg, state, now=at(0), force=True, only={"services"}, hooks=h)
    assert calls == []
    run_cycle(cfg, state, now=at(0), force=True, only={"records"}, hooks=h)
    assert calls == [1]


def test_보내지_않는_실행은_커서를_옮기지_않는다(cfg, state):
    cfg = rcfg(cfg)
    h = cycle_hooks(hub([]), batch_of(2))
    rep = run_cycle(cfg, state, now=at(0), force=True, send=False, hooks=h)
    assert len(rep.rec.records) == 2 and state.data["rec"] == {}


# ---------------------------------------------------------------- 묶기와 조사에 쓸 수 있는 글

def test_메일_주소는_도메인만_남긴다():
    # 허브는 메일 주소가 든 글을 주입 의심으로 보고 모델에 본문을 주지 않는다
    s = records.mask("to=<kim.ys+a@garampower.example>, relay=mx.partner.co.kr[10.1.1.1]:25, status=sent")
    assert s == "to=<메일(garampower.example)>, relay=mx.partner.co.kr[10.1.1.1]:25, status=sent"


def test_같은_로그는_한_줄로_묶고_횟수와_처음_시각을_적는다():
    cfg = Config(rec_containers=[("dns", "c")])
    lines = [f"2026-12-14T00:5{i}:00Z 2026-12-14 00:5{i}:00 dnsmasq: config error is REFUSED" for i in range(5)] + ["2026-12-14T00:58:00Z started"]
    b = collect(cfg, {}, NOW, fake_io(docker_logs=lambda c, s, u: "\n".join(lines), inspect=lambda c: {}, top=lambda c: TOP))
    rows = [r for r in b.records if r["kind"] == "로그"]
    check_hub_rules(b.records)
    assert len(rows) == 2 and rows[0]["at"] == "2026-12-14T09:54:00"
    assert rows[0]["values"] == {"count": 5, "first": "2026-12-14T09:50:00"} and "values" not in rows[1]


def test_한_분이_두_주기에_걸쳐도_통신이_사라지지_않는다():
    cfg = fw_cfg()
    line = lambda sec, sp: fw_line(f"2026-12-14 01:00:{sec:02d}.1", "10.90.40.11", sp, "10.90.90.66", 443)  # noqa: E731
    first = collect(cfg, {}, NOW, fake_io(fw=lambda n, s, u: line(10, 1) if n == "drops.log" else ""))
    later = collect(cfg, first.commit, NOW + timedelta(seconds=25), fake_io(fw=lambda n, s, u: line(40, 2) if n == "drops.log" else ""))
    ids = [r["source_id"] for r in first.records + later.records]
    assert len(ids) == 2 and len(set(ids)) == 2  # 같으면 허브가 뒤의 것을 건너뛴다


def test_프로세스_목록이_그대로면_10분마다만_보내고_바뀌면_바로_보낸다():
    cfg = Config(rec_containers=[("mx/postfix", "c1"), ("mx/rspamd", "c2")])
    tops = {"c1": TOP, "c2": TOP.replace("13856", "20001").replace("16249", "20002")}
    io = fake_io(docker_logs=lambda c, s, u: "", inspect=lambda c: {}, top=lambda c: tops[c])
    procs = lambda b: [r for r in b.records if r["kind"] == "프로세스"]  # noqa: E731
    b = collect(cfg, {}, NOW, io)
    assert len({r["at"] for r in procs(b)}) == 1 and {r["host"] for r in procs(b)} == {"mx"}
    n = len(procs(b))
    assert not procs(collect(cfg, b.commit, NOW + timedelta(minutes=1), io))
    assert len(procs(collect(cfg, b.commit, NOW + timedelta(minutes=10), io))) == n
    tops["c2"] += "\n30001 root 3 0.0 python3 /tmp/.x/scan.py"
    got = procs(collect(cfg, b.commit, NOW + timedelta(minutes=1), io))
    assert len(got) == n + 1  # 한 서버는 언제나 전체 목록으로 보낸다
    check_hub_rules(got)
    tops["c1"] = "깨진 머리글"
    b2 = collect(cfg, {}, NOW, io)
    assert not procs(b2) and "proc:mx" not in b2.commit and b2.notes


def test_첫_창_폭은_기본_15분이고_설정으로만_줄인다():
    from plantcollect.records import Ctx

    now = at(0)
    base = Ctx(Config(), {}, now, fake_io())
    assert base.window("x") == (now - timedelta(minutes=15), now)
    assert Config.from_env({}).first_back_sec == 900
    cfg = Config.from_env({"PLANTCOLLECT_FIRST_BACK_SEC": "1"})
    assert cfg.first_back_sec == 1
    assert Ctx(cfg, {}, now, fake_io()).window("x") == (now - timedelta(seconds=1), now)
    cur = {"x": iso(now - timedelta(minutes=3))}
    assert Ctx(cfg, cur, now, fake_io()).window("x")[0] == now - timedelta(minutes=3)  # 커서가 있으면 그대로


def test_이_시각_전은_보지_않음_설정은_창의_시작을_민다():
    from plantcollect.records import Ctx
    from plantcollect.runner import _window

    now = at(0)
    assert Config.from_env({}).ignore_before is None
    cfg = Config.from_env({"PLANTCOLLECT_IGNORE_BEFORE": "2027-01-18T05:55:00"})  # 시간대가 없으면 한국 표준시
    assert cfg.ignore_before == at(-5)
    assert Ctx(cfg, {}, now, fake_io()).window("x") == (at(-5), now)  # 처음 창(15분)을 더 줄인다
    assert Ctx(cfg, {"x": iso(at(-1))}, now, fake_io()).window("x")[0] == at(-1)  # 커서가 더 늦으면 커서
    assert _window(None, now, cfg.ignore_before)[0] == at(-5) and _window(None, now)[0] == at(-15)
    with pytest.raises(Exception):
        Config.from_env({"PLANTCOLLECT_IGNORE_BEFORE": "어제"})
