"""조치 서버: 서명과 계정, 거절하는 대상, 장비에서 다시 읽어 확인하기. 장비는 명령을 흉내 내는 가짜다(실제 nft는 `tools/live_respond.py`)."""

import json
import re
from ipaddress import ip_network

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from plant_common.integration.signing import derive_sign_key, sign_headers
from plantrespond import keys
from plantrespond.app import Refused, Responder, build_app
from plantrespond.config import Config, parse_configs
from plantrespond.devices import Firewall, RemoteAccounts, Services


class Fw:
    """`nft` 흉내: 표, 집합 둘, 원소."""

    def __init__(self):
        self.table, self.sets, self.deaf, self.down = False, {"blocked": {}, "isolated": {}}, False, False

    def __call__(self, args, stdin):
        assert args[:5] == ["docker", "exec", "-i", "fw", "nft"]
        a = args[5:]
        if self.down:
            return 1, "", "Error: No such container: fw"
        if a == ["list", "table", "inet", "hubctl"]:
            return (0, "", "") if self.table else (1, "", "No such file or directory")
        if a[:1] == ["-j"]:
            el = [{"elem": {"val": k, "timeout": v, "expires": v - 1, "counter": {"packets": 7, "bytes": 420}}} for k, v in self.sets[a[-1]].items()]
            return 0, json.dumps({"nftables": [{"metainfo": {}}, {"set": {"name": a[-1], **({"elem": el} if el else {})}}]}), ""
        for ln in stdin.splitlines():
            if ln.startswith("table inet hubctl"):
                self.table = True
                break
            m = re.fullmatch(r"(add|delete) element inet hubctl (\w+) \{ ([\d.]+)(?: timeout (\d+)m)? \}", ln)
            assert m, ln
            if self.deaf:
                continue
            if m[1] == "add":
                self.sets[m[2]][m[3]] = int(m[4]) * 60
            else:
                del self.sets[m[2]][m[3]]
        return 0, "", ""


class Db:
    def __init__(self):
        self.users = {"ext01": False}

    def __call__(self, args, stdin):
        if "UPDATE" in stdin:
            acct = next(a[5:] for a in args if a.startswith("acct="))
            assert ":'acct'" in stdin and acct not in stdin  # 값은 SQL 글에 섞지 않는다
            if acct not in self.users:
                return 0, "", ""
            self.users[acct] = "disabled = true" in stdin
            return 0, acct + "\n", ""
        if "connection_history" in stdin:
            return 0, "ext01\t10.90.90.66\t2026-12-15T17:29:31\n", ""
        return 0, "".join(u + "\n" for u, off in self.users.items() if off), ""


@pytest.fixture()
def lab(tmp_path):
    cfg = Config(protect=(ip_network("10.90.40.53/32"), ip_network("10.90.50.0/24")), label="시험 방화벽", enc_key=Fernet.generate_key().decode(), data_dir=tmp_path)
    fw, db = Fw(), Db()
    raw = {a: keys.issue(cfg, a) for a in keys.ACCOUNTS}
    client = TestClient(build_app(Responder(cfg, Firewall("docker:fw", fw), RemoteAccounts("db", db))))

    def call(method, path, body=None, account=None, key=None, headers=None):
        account = account or (keys.EXEC if method == "POST" else keys.READ)
        data = b"" if body is None else json.dumps(body).encode()
        h = headers or sign_headers(account, derive_sign_key(key or raw.get(account, "x" * 20)), data, method=method, url=path)
        return client.request(method, path, content=data or None, headers=h)

    call.fw, call.db, call.raw, call.cfg = fw, db, raw, cfg
    return call


ACT, STATE = "/if/v1/ops/act", "/if/v1/ops/state"


def act(kind="주소차단", target="10.90.90.66", op="적용", **kw):
    return {"action_no": 1, "kind": kind, "op": op, "target": target, "minutes": 60, "requested_by": "120015", **kw}


def test_막고_상태에_보이고_푼다(lab):
    r = lab("POST", ACT, act())
    assert r.status_code == 200 and r.json() == {"result": "ok", "verified": True}
    d = lab("GET", STATE).json()
    assert d["active"] == [{"kind": "주소차단", "target": "10.90.90.66", "left_sec": 3599, "hits": 7}] and d["can"] == ["주소차단", "서버분리", "계정잠금"]
    assert d["label"] == "시험 방화벽" and d["sessions"][0]["user"] == "ext01"
    assert lab("POST", ACT, act(minutes=5)).status_code == 200 and lab.fw.sets["blocked"] == {"10.90.90.66": 300}  # 또 막으면 시간을 새로 준다
    assert lab("POST", ACT, act(op="해제")).status_code == 200 and lab("GET", STATE).json()["active"] == []
    assert lab("POST", ACT, act(op="해제")).status_code == 200  # 이미 풀려 있어도 된다


def test_서버_분리와_계정_잠금(lab):
    assert lab("POST", ACT, act("서버분리", "10.90.20.11")).status_code == 200 and "10.90.20.11" in lab.fw.sets["isolated"]
    assert lab("POST", ACT, act("계정잠금", "ext01")).status_code == 200 and lab.db.users == {"ext01": True}
    r = lab("POST", ACT, act("계정잠금", "nobody"))
    assert r.status_code == 502 and "계정이 없습니다" in r.json()["message"]
    assert lab("POST", ACT, act("계정잠금", "ext01", "해제")).status_code == 200 and lab.db.users == {"ext01": False}


@pytest.mark.parametrize(("kind", "target", "status"), [
    ("주소차단", "10.90.40.53", 409), ("서버분리", "10.90.50.11", 409), ("주소차단", "127.0.0.1", 422), ("주소차단", "0.0.0.0", 422),
    ("주소차단", "224.0.0.1", 422), ("주소차단", "10.90.90.0/24", 422), ("주소차단", "1.1.1.1 }; flush ruleset", 422), ("주소차단", "::1", 422),
    ("계정잠금", "x'; DROP TABLE guacamole_user;--", 422), ("계정잠금", "", 422), ("전원끄기", "10.90.90.66", 422)])
def test_막으면_안_되는_대상은_거절한다(lab, kind, target, status):
    assert lab("POST", ACT, act(kind, target)).status_code == status
    assert lab.fw.sets == {"blocked": {}, "isolated": {}} and lab.db.users == {"ext01": False}


@pytest.mark.parametrize("minutes", [0, -1, 1441, True, "60", None])
def test_하루를_넘기거나_끝없이_막을_수_없다(lab, minutes):
    assert lab("POST", ACT, act(minutes=minutes)).status_code == 422


def test_서명과_계정(lab):
    assert lab("POST", ACT, act(), key="wrong-key-wrong-key").status_code == 401
    assert lab("POST", ACT, act(), account="ops-to-hub").status_code == 401
    assert lab("POST", ACT, act(), account=keys.READ).status_code == 403  # 허브 서버의 읽기 계정으로는 조치하지 못한다
    assert lab("GET", STATE, account=keys.EXEC).status_code == 403
    body = act()
    h = sign_headers(keys.EXEC, derive_sign_key(lab.raw[keys.EXEC]), json.dumps(body).encode(), method="POST", url=ACT)
    assert lab("POST", ACT, body, headers=h).status_code == 200
    assert lab("POST", ACT, body, headers=h).status_code == 409  # 엿들은 요청을 다시 보내도 듣지 않는다
    assert lab("POST", ACT, act(target="10.90.90.67"), headers=h).status_code == 401
    text = (lab.cfg.data_dir / "ifkeys.json").read_text()
    assert all(k not in text for k in lab.raw.values())


def test_장비가_말을_듣지_않으면_됐다고_하지_않는다(lab):
    lab.fw.deaf = True
    r = lab("POST", ACT, act())
    assert r.status_code == 502 and r.json()["code"] == "not_verified"
    lab.fw.down = True
    assert lab("POST", ACT, act()).json()["code"] == "device_error"
    d = lab("GET", STATE).json()
    assert d["can"] == ["계정잠금"] and len(d["errors"]) == 1  # 방화벽이 죽어도 계정은 본다


def test_연결하지_않은_장비(tmp_path):
    r = Responder(Config(data_dir=tmp_path))
    assert r.state()["can"] == []
    for kind, target in (("주소차단", "10.0.0.1"), ("계정잠금", "a")):
        with pytest.raises(Exception, match="연결되어 있지 않습니다"):
            r.act(act(kind, target))


def test_정해_둔_서비스만_다시_시작하고_답할_때까지_본다(tmp_path):
    calls, up = [], [False]

    def run(args, stdin):
        calls.append(args)
        up[0] = args[-1] == "erp-box"
        return 0, "", ""

    rows = (("erp", "erp-box", "http://erp/health"), ("mes", "mes-box", "http://mes/health"))
    r = Responder(Config(data_dir=tmp_path), services=Services(rows, run, lambda url: up[0], wait_sec=0))
    assert r.state()["can"] == ["서비스재시작"] and r.state()["services"][0] == {"name": "erp", "up": False}
    assert r.act(act("서비스재시작", "erp"))["verified"] and calls == [["docker", "restart", "-t", "10", "erp-box"]]
    with pytest.raises(Exception, match="아직 답하지 않습니다"):
        r.act(act("서비스재시작", "mes"))
    for target, op in (("hub", "적용"), ("erp; rm -rf /", "적용"), ("erp", "해제")):
        with pytest.raises(Exception, match="정해 두지|되돌릴 수"):
            r.act(act("서비스재시작", target, op))
    assert len(calls) == 2


# ---------------------------------------------------------------- 설정 되돌리기


@pytest.fixture()
def conf(tmp_path):
    """`erp.env`에 한 줄이 더 들어가 서비스가 뜨지 않는 자리. 정상본과 같아야만 답한다."""
    now, good = tmp_path / "erp.env", tmp_path / "erp.env.good"
    good.write_text("A=1\n")
    now.write_text("A=1\nERP_ENV=prod\n")
    calls = []
    cfg = parse_configs(f"erp={now}|{good}", {"erp"})
    s = Services((("erp", "box", "http://x/health"),), lambda a, i: (calls.append(a), (0, "", ""))[1], lambda url: now.read_text() == good.read_text(),
                 wait_sec=0, cmd=("svc", "restart"), configs=cfg)
    return Responder(Config(data_dir=tmp_path), services=s), now, calls


def test_설정을_바뀌기_전으로_되돌리고_다시_시작한다(conf):
    r, now, calls = conf
    assert r.state()["configs"] == [{"name": "erp", "changed": True}] and "설정복구" in r.state()["can"]
    with pytest.raises(Refused) as e:  # 다시 시작만 해서는 살아나지 않고, 까닭을 알린다
        r.act(act("서비스재시작", "erp"))
    assert "설정 파일이 바뀌어" in e.value.message
    got = r.act(act("설정복구", "erp"))
    assert got["verified"] and "설정(erp.env)을 바뀌기 전으로 되돌리고" in got["message"] and calls[-1] == ["svc", "restart", "box"]
    assert now.read_text() == "A=1\n" and "ERP_ENV=prod" in (now.parent / "erp.env.replaced").read_text()
    assert r.state()["configs"] == [{"name": "erp", "changed": False}] and "다시 시작만" in r.act(act("설정복구", "erp"))["message"]


def test_되돌려도_답하지_않으면_됐다고_하지_않는다(conf):
    r, _, _ = conf
    r.services.up = lambda url: False
    with pytest.raises(Refused) as e:
        r.act(act("설정복구", "erp"))
    assert e.value.status == 502 and "아직 답하지 않습니다" in e.value.message
    for bad, status in ((act("설정복구", "pms"), 409), (act("설정복구", "erp", "해제"), 422)):
        with pytest.raises(Refused) as e:
            r.act(bad)
        assert e.value.status == status


@pytest.mark.parametrize("text", ["erp=/a", "erp=/a|/a", "erp=a|/b", "pms=/a|/b", "erp=/a|/b;erp=/c|/d"])
def test_되돌릴_설정의_형식이_틀리면_시작하지_않는다(text):
    with pytest.raises(SystemExit):
        parse_configs(text, {"erp"})


def test_계정_DB는_소켓으로도_붙는다(tmp_path):
    assert RemoteAccounts("socket:/run/pg").cmd[:3] == ["psql", "-h", "/run/pg"] and RemoteAccounts("guac").cmd[:4] == ["docker", "exec", "-i", "guac"]
