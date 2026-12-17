"""장비 묶음(gear/)의 짜임새와 안전장치, `docker` 대신 스크립트(gear/shim/docker), 일으키기·되돌리기(gear/acts.py). 컨테이너 없이 본다.
살아 있는 장비로 경보가 나는지는 gear/합치기.md 의 "로컬 확인"으로 잰다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests/test_gear.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
GEAR = SHOW / "gear"
SHIM = GEAR / "shim" / "docker"
COMPOSE = (GEAR / "compose.yaml").read_text(encoding="utf-8")


def blocks(text: str, top: str) -> dict[str, str]:
    """`top:` 아래 두 칸 들여 쓴 이름마다의 글."""
    body = text.split(f"\n{top}:\n", 1)[1].split("\n\n" + "networks:", 1)[0] if top == "services" else text.split(f"\n{top}:\n", 1)[1]
    out, name = {}, None
    for line in body.splitlines():
        if m := re.match(r"^  ([a-z0-9-]+):", line):
            name = m[1]
            out[name] = line + "\n"
        elif re.match(r"^\S", line):
            break
        elif name:
            out[name] += line + "\n"
    return out


SERVICES = {k: v for k, v in blocks(COMPOSE, "services").items() if "profiles: [test]" not in v}


# ---------------------------------------------------------------- 짜임새


def test_hosts_match_netlab():
    lab = tomllib.loads((SHOW.parent / "netlab" / "lab.toml").read_text(encoding="utf-8"))
    want = {(h["name"], lab["zones"][h["zone"]], h["ip"]) for h in lab["host"]}
    rows = [ln.split() for ln in (GEAR / "hosts").read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert {(n, int(z), int(i)) for n, z, i in rows} == want


def test_no_socket_no_ports_no_privileged():
    for bad in ("docker.sock", "/var/run/docker", "privileged", "\n    ports:", "network_mode: host", "pid: host", "SYS_ADMIN"):
        assert bad not in COMPOSE, bad


def test_every_service_is_locked_down():
    for name, b in SERVICES.items():
        assert "<<: *box" in b or "<<: *netns" in b or "cap_drop: [ALL]" in b, name
        assert "mem_limit:" in b or "<<: *netns" in b, name
        assert "<<: *box" in b or "<<: *netns" in b or "logging:" in b, name
        caps = re.search(r"cap_add: (\[[^\]]*\]|\*\S+)", b)
        if name.endswith("-net"):
            assert caps is None  # 앵커가 NET_ADMIN 만 준다
        elif name == "gear-fw":
            assert caps[1] == "[NET_ADMIN, NET_RAW]"
        elif caps:
            assert "NET_ADMIN" not in caps[1] and "NET_RAW" not in caps[1], name
    for anchor in ("x-box", "x-net"):
        part = COMPOSE.split(f"\n{anchor}:", 1)[1].split("\n\n", 1)[0]
        assert "cap_drop: [ALL]" in part and "no-new-privileges:true" in part and "max-size" in part


def test_namespaces_use_lab_dns():
    """Docker 내장 DNS 가 바깥 이름을 대신 묻지 않게 모든 이름공간이 사내 DNS 를 쓴다(DNS 로 새는 길)."""
    netns = COMPOSE.split("\nx-net:", 1)[1].split("\n\n", 1)[0]
    assert 'dns: ["${GEAR_NET:-10.90}.40.53"]' in netns
    assert 'dns: ["${GEAR_NET:-10.90}.40.53"]' in SERVICES["gear-ns"]
    for name, b in SERVICES.items():
        assert "\n    networks:" not in b or name == "gear-ns" or "<<: *netns" in b, name  # 망에 직접 붙는 것은 방화벽·조치 서버의 이름공간과 -net 뿐
        assert "network_mode:" in b or "\n    networks:" in b or "<<: *netns" in b, name  # 기본 망(인터넷으로 나가는 bridge)에 붙는 것이 없다
    assert SERVICES["gear-init"].count("network_mode: none") == 1


def test_zones_have_no_host_address_and_no_nat():
    zone = COMPOSE.split("\nx-zone:", 1)[1].split("\n\n", 1)[0]
    assert 'com.docker.network.bridge.inhibit_ipv4: "true"' in zone
    assert 'com.docker.network.bridge.enable_ip_masquerade: "false"' in zone
    nets = blocks(COMPOSE, "networks")
    zones = {k: v for k, v in nets.items() if k != "pod"}
    assert len(zones) == 10 and all("<<: *zone" in v for v in zones.values())
    assert nets["pod"].strip() == "pod: { internal: true }  # docker-compose.yml 의 파드 망과 같다(함께 읽으면 하나). gear-ns 만 붙는다"
    assert [n for n, b in SERVICES.items() if "pod:" in b] == ["gear-ns"]
    fw = (GEAR / "fw" / "run.sh").read_text(encoding="utf-8")
    assert "policy drop" in fw and 'ip daddr $N.0.0/16 accept' in fw and "flush ruleset" in fw  # 원본의 flush 는 지운다(sed)
    assert "/^flush ruleset/d" in fw


def test_read_only_where_possible():
    writable = {"gear-relay", "gear-mx", "gear-remote", "gear-desktop"}  # 켤 때 설정을 쓴다: boky/postfix, Guacamole(/tmp 에 WAR 를 푼다), xrdp(계정을 만든다)
    for name, b in SERVICES.items():
        if not name.endswith("-net") and name not in writable:
            assert "read_only: true" in b, name


def test_no_secret_in_repo_files():
    for p in GEAR.rglob("*"):
        if p.is_file() and p.suffix not in (".md",) and "remote" not in p.parts and "desktop" not in p.parts:
            t = p.read_text(encoding="utf-8", errors="ignore")
            assert "BEGIN RSA PRIVATE KEY" not in t and "BEGIN PRIVATE KEY" not in t, p
            assert ".secrets" not in t or p.name == "compose.yaml" and ".secrets" not in t, p


def test_box_job_names_are_fixed():
    box = (GEAR / "box" / "box.sh").read_text(encoding="utf-8")
    assert "*[!a-z0-9-]*) return" in box and '-le 32' in box
    assert 'sh "$JOBS/$2"' in box and "eval" not in box
    for jobs in (GEAR / "app" / "jobs", GEAR / "client" / "jobs", GEAR / "fw" / "jobs", GEAR / "mail" / "desktop-jobs"):
        for j in jobs.iterdir():
            assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", j.name), j
            assert "$1" not in j.read_text(encoding="utf-8")  # 부탁에서 값을 받지 않는다


# ---------------------------------------------------------------- docker 대신 스크립트


@pytest.fixture()
def out(tmp_path):
    for b in ("fw", "dlp", "remote"):
        (tmp_path / b).mkdir()
    (tmp_path / "dlp" / "out.log.1").write_text("2026-12-17T01:00:00Z 옛 줄\n", encoding="utf-8")
    (tmp_path / "dlp" / "out.log").write_text("2026-12-17T02:00:00Z 가\n2026-12-17T02:00:05Z 나\n2026-12-17T02:00:09Z 다\n", encoding="utf-8")
    (tmp_path / "fw" / "drops.log").write_text("2026-12-17 02:00:00.5 IP a\n2026-12-17 02:00:10.1 IP b\n2026-12-17 02:00:20.0 IP c\n", encoding="utf-8")
    st = {"Status": "running", "Running": True, "Pid": 5, "ExitCode": 0, "StartedAt": "2026-12-17T01:00:00Z", "FinishedAt": "0001-01-01T00:00:00Z"}
    for b in ("fw", "dlp"):
        (tmp_path / b / "state.json").write_text(json.dumps(st), encoding="utf-8")
        (tmp_path / b / "top.txt").write_text("PID USER ELAPSED %CPU COMMAND\n5 root 9 0.0 x\n", encoding="utf-8")
    return tmp_path


def shim(out: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SHIM), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "GEAR_OUT": str(out), "PATH": "", "PYTHONIOENCODING": "utf-8"})


def test_logs_window(out):
    r = shim(out, "logs", "--since", "2026-12-17T11:00:04.5+09:00", "--until", "2026-12-17T02:00:09+00:00", "dlp")
    assert r.returncode == 0 and r.stdout == "나\n"  # 경계의 초는 앞(04.5 → 04)을 넣고 끝(09.0)은 뺀다
    r = shim(out, "logs", "--timestamps", "--since", "2026-12-17T00:00:00Z", "--until", "2026-12-17T02:00:09.2Z", "dlp")
    assert r.stdout.splitlines() == ["2026-12-17T01:00:00.000000000Z 옛 줄", "2026-12-17T02:00:00.000000000Z 가",
                                     "2026-12-17T02:00:05.000000000Z 나", "2026-12-17T02:00:09.000000000Z 다"]


def test_inspect_and_top(out):
    assert json.loads(shim(out, "inspect", "--format", "{{json .State}}", "dlp").stdout)["Running"] is True
    assert shim(out, "top", "dlp", "-eo", "pid,user,etimes,pcpu,args").stdout.startswith("PID USER ELAPSED %CPU COMMAND")
    old = time.time() - 120
    os.utime(out / "dlp" / "top.txt", (old, old))
    st = json.loads(shim(out, "inspect", "--format", "{{json .State}}", "dlp").stdout)
    assert st["Running"] is False and st["Status"] == "exited" and st["ExitCode"] == 137
    assert shim(out, "top", "dlp", "-eo", "pid,user,etimes,pcpu,args").returncode == 1


def test_fw_awk(out):
    prog = '{t=$1" "$2} t>=s && t<u && n++<max'
    r = shim(out, "exec", "fw", "awk", "-v", "s=2026-12-17 02:00:00", "-v", "u=2026-12-17 02:00:20", "-v", "max=200000", prog, "/var/log/fw/drops.log")
    assert r.returncode == 0 and r.stdout.splitlines() == ["2026-12-17 02:00:00.5 IP a", "2026-12-17 02:00:10.1 IP b"]
    r = shim(out, "exec", "fw", "awk", "-v", "s=2026-12-17 02:00:00", "-v", "u=2026-12-17 03:00:00", "-v", "max=1", prog, "/var/log/fw/drops.log")
    assert r.stdout.splitlines() == ["2026-12-17 02:00:00.5 IP a"]


@pytest.mark.parametrize("args", [
    ["ps"], ["run", "alpine"], ["exec", "fw", "sh", "-c", "id"], ["exec", "-i", "fw", "nft", "list", "ruleset"],
    ["exec", "fw", "awk", "-v", "s=2026-12-17 02:00:00", "-v", "u=2026-12-17 02:00:20", "-v", "max=9", "{print}", "/var/log/fw/drops.log"],
    ["exec", "fw", "awk", "-v", "s=2026-12-17 02:00:00", "-v", "u=2026-12-17 02:00:20", "-v", "max=9", '{t=$1" "$2} t>=s && t<u && n++<max', "/etc/passwd"],
    ["exec", "fw", "awk", "-v", "s=x;system(1)", "-v", "u=2026-12-17 02:00:20", "-v", "max=9", '{t=$1" "$2} t>=s && t<u && n++<max', "/var/log/fw/drops.log"],
    ["exec", "remote", "psql", "-U", "guacamole", "-d", "guacamole", "-At", "-F", "\t", "-c", "SELECT * FROM guacamole_user"],
    ["exec", "remote", "psql", "-U", "guacamole", "-d", "guacamole", "-At", "-F", "\t", "-c",
     "SELECT username, coalesce(remote_host, ''), floor(extract(epoch FROM start_date))::bigint FROM guacamole_user_history "
     "WHERE start_date >= to_timestamp(1) AND start_date < to_timestamp(2) ORDER BY start_date; DROP TABLE guacamole_user"],
    ["exec", "remote", "postqueue", "-p"], ["logs", "-f", "dlp"], ["logs", "--since", "x", "--until", "y", "dlp"],
    ["logs", "--since", "2026-12-17T00:00:00Z", "--until", "2026-12-17T01:00:00Z", "../dlp"],
    ["logs", "--since", "2026-12-17T00:00:00Z", "--until", "2026-12-17T01:00:00Z", "nobox"],
    ["inspect", "dlp"], ["top", "dlp"], ["top", "dlp", "-ef"], [],
])
def test_refuses(out, args):
    r = shim(out, *args)
    assert r.returncode == 2 and r.stdout == "", (args, r.stdout, r.stderr)


def test_collector_forms_are_the_ones_allowed():
    """수집기 코드가 부르는 docker 인자가 바뀌면 이 시험이 먼저 깨진다(스크립트도 같이 고친다)."""
    col = SHOW.parent / "ops" / "collector" / "plantcollect"
    calls = re.findall(r"_docker\(\[([^\]]*)\]", "".join(p.read_text(encoding="utf-8") for p in col.rglob("*.py")))
    heads = sorted({re.sub(r"\s+", " ", c.split(",")[0].strip()) for c in calls})
    assert heads == ['"exec"', '"inspect"', '"logs"', '"top"', 'args'] or heads == ['"exec"', '"inspect"', '"logs"', '"top"']
    text = (SHIM).read_text(encoding="utf-8")
    fw = (col / "checks" / "firewall.py").read_text(encoding="utf-8")
    assert """'{t=$1" "$2} t>=s && t<u && n++<max'""" in fw and """AWK = '{t=$1" "$2} t>=s && t<u && n++<max'""" in text
    rem = (col / "checks" / "remote.py").read_text(encoding="utf-8")
    assert '"psql", "-U", "guacamole", "-d", "guacamole", "-At", "-F", "\\t", "-c", sql' in rem
    assert '"top", container, "-eo", "pid,user,etimes,pcpu,args"' in (col / "records.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 일으키기·되돌리기


@pytest.fixture()
def acts(tmp_path, monkeypatch):
    for d in ("in", "out", "dns"):
        (tmp_path / d).mkdir()
    for b in ("app", "dns", "rspamd", "dlp", "fw", "pc"):
        (tmp_path / "out" / b).mkdir()
    monkeypatch.setenv("GEAR_IN", str(tmp_path / "in"))
    monkeypatch.setenv("GEAR_OUT", str(tmp_path / "out"))
    monkeypatch.setenv("GEAR_DNS_DIR", str(tmp_path / "dns"))
    monkeypatch.setenv("GEAR_NET", "10.92")
    spec = importlib.util.spec_from_file_location("gear_acts", GEAR / "acts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    good = 'txt-record=garampower.example,"v=spf1 ip4:10.92.40.25 -all"\ntxt-record=mail._domainkey.garampower.example,"v=DKIM1; k=rsa; p=AB"\n'
    (tmp_path / "dns" / "dnsmasq.conf.good").write_text(good, encoding="utf-8")
    (tmp_path / "dns" / "dnsmasq.conf").write_text(good, encoding="utf-8")
    mod.dns_ok = lambda: True  # 시험에는 사내 DNS 가 없다(묻는 시험은 따로 바꾼다)
    mod.asked = []
    return mod


def fake_box(mod, code="0"):
    """부탁을 받으면 곧 ack 를 쓰는 상자 흉내."""
    stop = threading.Event()

    def run():
        seen = {}
        while not stop.is_set():
            for w in Path(mod.IN).glob("*.want"):
                n, job = w.read_text().split()
                if seen.get(w.stem) != n:
                    seen[w.stem] = n
                    mod.asked.append((w.stem, job))
                    (Path(mod.OUT) / w.stem / "ack").write_text(f"{n} {job} {code}")
            time.sleep(0.02)

    threading.Thread(target=run, daemon=True).start()
    return stop


def test_ask_waits_for_matching_ack(acts):
    stop = fake_box(acts)
    try:
        acts.ask("app", "plant", 5)
        assert acts.asked == [("app", "plant")]
        assert (Path(acts.IN) / "app.want").read_text().split()[1] == "plant"
    finally:
        stop.set()
    with pytest.raises(acts.ActError):
        acts.ask("app", "plant", 0.3)  # 아무도 답하지 않는다


def test_ask_reports_failed_job(acts):
    stop = fake_box(acts, code="1")
    try:
        with pytest.raises(acts.ActError, match="실패"):
            acts.ask("pc", "mistake", 5)
    finally:
        stop.set()


def test_dns_start_and_undo_are_idempotent(acts, monkeypatch):
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: True)
    monkeypatch.setattr(acts, "dns_ok", lambda: not acts.dns_text("dnsmasq.conf").count("mail-old"))  # 사내 DNS 가 지금 파일대로 답한다
    calls = []
    monkeypatch.setattr(acts, "restarted", lambda box, job="restart", wait=40: calls.append(("restart", box)))
    monkeypatch.setattr(acts, "ask", lambda box, job, wait=60: calls.append((box, job)))
    monkeypatch.setattr(acts, "fresh_mailauth", lambda: False)
    monkeypatch.setattr(acts.time, "sleep", lambda s: None)
    acts.start("dns", sleep=lambda s: None)
    conf = (Path(acts.DNS_DIR) / "dnsmasq.conf").read_text()
    assert "ip4:10.92.40.99 -all" in conf and "mail-old._domainkey" in conf and acts.dirty("dns")
    assert calls[-3:] == [("restart", "dns"), ("restart", "rspamd"), ("app", "notify")]
    assert acts.undo("dns") is True and not acts.dirty("dns") and acts.undo("dns") is False


def test_start_waits_only_when_same_case_was_dirty(acts, monkeypatch):
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: True)
    slept, calls = [], []
    monkeypatch.setattr(acts, "ask", lambda box, job, wait=60: calls.append((box, job)))
    monkeypatch.setattr(acts, "fresh_fw", lambda: False)
    monkeypatch.setattr(acts, "planted_on", lambda: True)
    acts.start("planted", sleep=slept.append)
    assert slept == [acts.SEEN_SEC] and calls[-1] == ("app", "plant") and ("app", "unplant") in calls
    slept.clear()
    monkeypatch.setattr(acts, "planted_on", lambda: False)
    acts.start("planted", sleep=slept.append)
    assert slept == []


def test_dlp_and_fw_windows(acts):
    now = time.time()
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30))
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 7200))
    dlp = Path(acts.OUT) / "dlp" / "out.log"
    dlp.write_text(f'{old} {{"dlp": 1, "internal": false}}\n{ts} DLP 시작\n', encoding="utf-8")
    assert not acts.dlp_recent()
    dlp.write_text(f'{ts} {{"dlp": 1, "internal": false}}\n', encoding="utf-8")
    assert acts.dlp_recent()
    fw = Path(acts.OUT) / "fw" / "drops.log"
    fw.write_text(time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - 30)) + ".1 IP x\n", encoding="utf-8")
    assert acts.lines_since("fw", "drops.log", 300, " ")
    assert not acts.lines_since("fw", "drops.log", 10, " ")


def test_unknown_case_refused(acts):
    with pytest.raises(acts.ActError):
        acts.start("rm -rf")
    assert acts.main(["start", "x"]) == 2 and acts.main(["restart", "relay"]) == 2


# ---------------------------------------------------------------- 서버 쪽 막기(host-guard)


def test_zone_bridges_have_fixed_gear_names():
    names = re.findall(r"com\.docker\.network\.bridge\.name: (\S+) \}", COMPOSE)
    assert len(names) == 10 and len(set(names)) == 10
    assert all(n.startswith("gear-") and len(n) <= 15 for n in names)  # 리눅스 인터페이스 이름은 15자까지, host-guard 는 `gear+` 로 잡는다
    assert "driver_opts: &zone-opts" in COMPOSE and COMPOSE.count("<<: *zone-opts") == 10  # inhibit_ipv4·NAT 끔을 잃지 않는다


def test_guard_label_on_everything_on_the_bridges():
    for anchor in ("x-box", "x-net"):
        part = COMPOSE.split(f"\n{anchor}:", 1)[1].split("\n\n", 1)[0]
        assert "labels: [gear.guard=required]" in part
    for name, b in SERVICES.items():
        # gear-init(망 없음, 한 번 돈다)과 gear-ns(잠만 잔다, 권한 없음)만 표가 없다: 막기가 걸리지 않아 장비를 멈출 때도 조치 서버의 망은 남는다
        assert "<<: *box" in b or "<<: *netns" in b or name in ("gear-init", "gear-ns"), name
        assert "\n    labels:" not in b, name  # 덮어쓰면 표가 사라진다
        assert "profiles: [gear]" in b or "<<: *box" in b or "<<: *netns" in b or name == "gear-ns", name  # 장비는 프로필 gear
    ns = SERVICES["gear-ns"]
    assert "cap_drop: [ALL]" in ns and "cap_add" not in ns and 'command: ["sleep", "infinity"]' in ns and "profiles" not in ns


def test_host_guard_rules():
    g = (GEAR / "host-guard.sh").read_text(encoding="utf-8")
    for rule in ("4 raw PREROUTING raw -i $IF ! -d $N.0.0/16", "4 filter INPUT in -i $IF", "4 filter DOCKER-USER out -i $IF ! -o $IF",
                 "4 filter DOCKER-USER into ! -i $IF -o $IF", "6 raw PREROUTING raw6 -i $IF", "6 filter INPUT in6 -i $IF"):
        assert rule in g
    assert "IF=gear+" in g and '-I "$ch" 1' in g and "eval" not in g
    assert '"-A FORWARD -j DOCKER-USER"' in g  # 도커가 맨 앞에서 보내지 않으면 --check 가 실패한다
    conf = (GEAR / "host-guard.conf").read_text(encoding="utf-8")
    assert "ExecStartPre=-/usr/local/sbin/gear-host-guard --apply" in conf
    assert "ExecStartPost=-/usr/local/sbin/gear-host-guard --after-docker" in conf  # 앞의 - : 실패해도 도커(시연 서버 전체)는 살아 있다
    assert not re.search(r"^Exec\w+=[^-]", conf, re.M)  # 모든 Exec 줄이 실패해도 도커를 멈추지 않는다
    assert "docker kill" in g and "docker stop -t" in g  # 멈추기에 실패하면 강제로 끈다
    assert "label=gear.guard=required" in g


def test_gear_down_fails_only_its_case_and_undo_does_not_wait(acts, monkeypatch):
    """장비가 꺼져 있으면 그 문제만 곧바로 실패하고, 되돌리기는 아무도 답하지 않을 부탁을 하지 않는다(다른 문제를 늦추지 않는다)."""
    asked = []
    monkeypatch.setattr(acts, "ask", lambda box, job, wait=60: asked.append((box, job)))
    for b in ("app", "attacker", "desktop"):
        (Path(acts.OUT) / b).mkdir(exist_ok=True)
        (Path(acts.OUT) / b / "top.txt").write_text("PID USER ELAPSED %CPU COMMAND\n9 root 1 0 /bin/sh /tmp/.cache/kworker-upd\n")
        old = time.time() - 300
        os.utime(Path(acts.OUT) / b / "top.txt", (old, old))
    with pytest.raises(acts.ActError, match="떠 있지 않습니다"):
        acts.start("planted")
    acts.undo_all()
    assert asked == []
    (Path(acts.OUT) / "app" / "top.txt").touch()
    acts.undo("planted")
    assert asked == [("app", "unplant")]


# ---------------------------------------------------------------- 이미지(images.sh)와 판 고정

IMAGES = (GEAR / "images.sh").read_text(encoding="utf-8")
TABLE = [ln.split("|") for ln in IMAGES.split("IMAGES='", 1)[1].split("'", 1)[0].splitlines() if "|" in ln]
PIN = re.compile(r"@sha256:[0-9a-f]{64}$")


def test_compose_has_no_build_and_every_image_is_ours_or_pinned():
    assert "\n    build:" not in COMPOSE  # 서버에서 짓지 않는다
    names = {n for n, *_ in TABLE}
    for svc, img in re.findall(r"^  ([a-z0-9-]+):\n(?:    .*\n)*?    image: (\S+)", COMPOSE, re.M):
        if m := re.fullmatch(r"\$\{GEAR_REPO:-plant-gear\}:\$\{GEAR_TAG_([A-Z]+):-([a-z]+)-local\}", img):
            assert m[1].lower() == m[2] and m[2] in names, (svc, img)
        else:
            assert PIN.search(img) or img in ("*alpine",), (svc, img)
    assert PIN.search(re.search(r"image: &alpine (\S+)", COMPOSE)[1])


def test_every_dockerfile_is_pinned_and_its_copies_are_hashed():
    plant = SHOW.parent
    for name, df, ctx, inputs in TABLE:
        text = (plant / df).read_text(encoding="utf-8")
        for base in re.findall(r"^FROM (\S+)", text, re.M):
            assert PIN.search(base), (name, base)
        cover = inputs.split()
        assert df in cover or any(df.startswith(c + "/") for c in cover), (name, "Dockerfile 이 해시에 없다")
        for line in re.findall(r"^COPY (?!--from)(.+)$", text, re.M):
            for src in line.split()[:-1]:
                path = str(Path(ctx) / src).replace("\\", "/").rstrip("/").removeprefix("./")
                assert any(path == c or path.startswith(c + "/") for c in cover), (name, path)


def test_shim_grace_then_fails_for_dead_box(out, tmp_path):
    """상자가 멈추면 처음에는(다시 만드는 동안) 빈 답으로 넘기고, GEAR_GRACE_SEC 가 지나도 멈춰 있으면 docker 처럼 실패한다."""
    old = time.time() - 120
    os.utime(out / "fw" / "top.txt", (old, old))
    prog = '{t=$1" "$2} t>=s && t<u && n++<max'
    args = ["exec", "fw", "awk", "-v", "s=2026-12-17 02:00:00", "-v", "u=2026-12-17 02:00:20", "-v", "max=9", prog, "/var/log/fw/drops.log"]
    env = {**os.environ, "GEAR_OUT": str(out), "PATH": "", "PYTHONIOENCODING": "utf-8", "GEAR_SHIM_STATE": str(tmp_path / "st")}
    run = lambda grace: subprocess.run([sys.executable, str(SHIM), *args], capture_output=True, text=True, encoding="utf-8", env={**env, "GEAR_GRACE_SEC": grace})  # noqa: E731
    r = run("180")
    assert r.returncode == 0 and r.stdout == ""
    r = run("0")
    assert r.returncode == 1 and "is not running" in r.stderr
    (out / "fw" / "top.txt").touch()
    r = run("0")
    assert r.returncode == 0 and r.stdout.startswith("2026-12-17 02:00:00.5") and not (tmp_path / "st" / "fw.exec").exists()


# ---------------------------------------------------------------- 시연 서버 구성(docker-compose.yml)과 함께

MAIN = (SHOW / "docker-compose.yml").read_text(encoding="utf-8").replace("\r\n", "\n")


def main_block(name: str) -> str:
    return re.split(rf"^  {name}:\s*$", MAIN, flags=re.M)[1].split("\n  # ----", 1)[0]


def test_main_compose_uses_gear():
    assert not re.search(r"^  lab-(attacker|desktop|remote|app|svc|accounts|outside|dmz|vdi|server|conf|pg):", MAIN, re.M)
    assert "lab.nft" not in MAIN and not (SHOW / "respond" / "lab.nft").exists()
    r = main_block("respond").split("\n  lab-relay:", 1)[0]
    assert 'network_mode: "service:gear-ns"' in r and "gear-ns: { condition: service_started }" in r and "\n    networks:" not in r
    assert "PLANTRESPOND_REMOTE_DB: socket:/run/gear-pg" in r and "remote-pg:/run/gear-pg" in r and "remote-pg-ro" not in r
    assert "dns=dns@http://127.0.0.1:8053/dns" in r and "dns=/run/gear-dns/dnsmasq.conf|/run/gear-dns/dnsmasq.conf.good" in r
    assert all(f"{z}.254/32" in r for z in ("90", "15", "20", "10", "30", "40", "50", "60", "70", "80"))
    c = re.split(r"^  collector:\s*$", MAIN, flags=re.M)[1].split("\n  # ----", 1)[0]
    assert "PATH: /app/plant/showcase/gear/shim:" in c and "GEAR_PG_USER: collector_ro" in c and "remote-pg-ro:/run/gear-pg:ro" in c
    assert "remote-pg:" not in c.replace("remote-pg-ro:", "") and "gear-in" not in c and "gear-dns:" not in c  # 수집기는 읽기만
    # 장비가 켜진 서버(guard-env.sh 가 GEAR_ON=1)에서만 장비의 네 문제를 실제로 하고 수집기가 장비를 읽는다
    assert "HUB_DRILL_LIVE: erpconf,dblog,disklog${GEAR_ON:+,planted,dns,dlp-mistake,dlp-stolen}" in MAIN
    for k in ("FW_CONTAINER", "FW_EXTERNAL", "FW_HOSTS", "MAILAUTH_CONTAINER", "MAILAUTH_OWN", "DLP_CONTAINER", "REMOTE_CONTAINER", "REMOTE_DB_CONTAINER", "REC_CONTAINERS"):
        v = re.search(rf"^      PLANTCOLLECT_{k}: (.*)$", c, re.M)[1]
        assert v.startswith("${GEAR_ON:+") and v.endswith("}"), k
    rec = re.search(r"^      PLANTCOLLECT_REC_CONFIGS: (.*)$", c, re.M)[1]
    assert rec.startswith("erp/erp.env=/run/erp-conf/erp.env${GEAR_ON:+,") and "gear-out" not in rec.split("${GEAR_ON", 1)[0]
    assert "${GEAR_ON:+,dns=dns@" in r and "${GEAR_ON:+;dns=/run/gear-dns/" in r
    hosts = re.search(r"PLANTCOLLECT_FW_HOSTS: (\S+)", c)[1]
    assert "${GEAR_NET:-10.90}.40.11=app" in hosts and "${GEAR_NET:-10.90}.20.11=desktop" in hosts  # 허브가 기다리는 경보의 자산 이름
    dockerfile = (SHOW / "Dockerfile").read_text(encoding="utf-8")
    assert "chmod 0755 showcase/gear/shim/docker" in dockerfile


# ---------------------------------------------------------------- 프로필 줄(server/profiles.sh): 장비와 외부 AI 를 서로 지우지 않는다

FAKE_BIN = {
    # 가짜 docker: health.sh 가 부르는 것만 흉내 낸다(caddy 의 wget 은 통과, 상자 수 FAKE_BOXES, 중계 FAKE_PROXY, pc 에서 망 안 587 만 닿음)
    "docker": """#!/usr/bin/env bash
a="$*"
case "$a" in
*" ps --status running -q bedrock-proxy"*) [ "${FAKE_PROXY:-}" = 1 ] && echo c0ffee; exit 0 ;;
*" exec -T caddy "*) exit 0 ;;
*" exec -T respond "*) echo "${FAKE_BOXES:-13}"; exit 0 ;;
*" exec -T gear-pc "*) case "$a" in *".40.25 587") exit 0 ;; *) exit 1 ;; esac ;;
esac
exit 0
""",
    "gear-host-guard": '#!/usr/bin/env bash\nexit "${FAKE_GUARD:-0}"\n',
    "install": "#!/usr/bin/env bash\nexit 0\n",  # llm.sh 의 -o 10500(root 만 된다)
    "sleep": "#!/usr/bin/env bash\nexit 0\n",
    "curl": "#!/usr/bin/env bash\necho 200\n",
}


@pytest.fixture()
def server(tmp_path):
    """서버의 폴더 모양(app/gear·app/server, base/runtime.env)에 실제 스크립트를 두고 가짜 명령으로 돌린다."""
    import shutil

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash 없음")
    app, base, fake = tmp_path / "app", tmp_path / "base", tmp_path / "fake"
    for d in (app / "gear", app / "server", base / "secrets", fake):
        d.mkdir(parents=True)
    shutil.copy(GEAR / "guard-env.sh", app / "gear")
    for f in ("profiles.sh", "llm.sh", "dayenv.sh", "health.sh"):
        shutil.copy(SHOW / "server" / f, app / "server")
    for n, body in FAKE_BIN.items():
        (fake / n).write_text(body, encoding="utf-8", newline="\n")
    (base / "secrets" / "showcase.env").write_text("X=1\n", encoding="utf-8")
    rt = base / "runtime.env"

    def run(script: str, **env) -> subprocess.CompletedProcess:
        e = {**os.environ, **env, "SHOWCASE_BASE": base.as_posix(), "SHOWCASE_APPDIR": app.as_posix(),
             "SHOWCASE_RUNTIME_ENV": rt.as_posix(), "SHOWCASE_SECRETS_ENV": (base / "secrets" / "showcase.env").as_posix()}
        cmd = f'export PATH="$(cygpath -u "{fake.as_posix()}" 2>/dev/null || echo "{fake.as_posix()}"):$PATH"; chmod +x "{fake.as_posix()}"/*; {script}'
        return subprocess.run([bash, "-c", cmd], capture_output=True, text=True, encoding="utf-8", env=e)

    def lines() -> dict[str, str]:
        return dict(ln.split("=", 1) for ln in rt.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.startswith("#"))

    return type("S", (), {"app": app, "base": base, "rt": rt, "run": staticmethod(run), "lines": staticmethod(lines)})


@pytest.mark.parametrize("gear", ["on", "guard-fails", "no-images"])
@pytest.mark.parametrize("mode", ["local", "api", "bedrock"])
@pytest.mark.parametrize("order", ["guard-then-llm", "llm-then-guard"])
def test_profiles_keep_both_gear_and_external_ai_whatever_the_order(server, gear, mode, order):
    """deploy.sh 는 guard-env → llm.sh write-env, reseed.sh 는 그 뒤 guard-env 를 다시 부른다. 2026-12-17 배포에서 llm.sh 가 gear 를 지웠다.
    어느 순서로, 두 번씩 불러도 프로필은 runtime.env 의 사실(GEAR_ON·외부 AI 의 중계 주소)대로다. 옛 줄(COMPOSE_PROFILES=bedrock)이 남아 있어도 다시 계산한다."""
    server.rt.write_text("APP_IMAGE=repo/app:t1\nSHOWCASE_DOMAIN=x\nCOMPOSE_PROFILES=bedrock\nGEAR_ON=1\n", encoding="utf-8", newline="\n")
    if gear != "no-images":
        (server.app / "gear" / "images.env").write_text("GEAR_TAG_FW=gear-fw-0123456789ab\n", encoding="utf-8", newline="\n")
    (server.base / "llm-mode").write_text(mode + "\n", encoding="utf-8")
    guard = f'bash "{(server.app / "gear" / "guard-env.sh").as_posix()}" "{server.rt.as_posix()}"'
    llm = f'bash "{(server.app / "server" / "llm.sh").as_posix()}" write-env'
    steps = [guard, llm] if order == "guard-then-llm" else [llm, guard]
    r = server.run(" && ".join(steps + steps), FAKE_GUARD="1" if gear == "guard-fails" else "0")
    assert r.returncode == 0, r.stderr
    got = server.lines()
    want = [p for p, on in (("gear", gear == "on"), ("bedrock", mode != "local")) if on]
    assert got.get("COMPOSE_PROFILES") == (",".join(want) or None), (got, r.stderr)
    assert (got.get("GEAR_ON") == "1") is (gear == "on")
    assert bool(got.get("HUB_HTTPS_PROXY")) is (mode != "local")
    text = server.rt.read_text(encoding="utf-8")
    assert text.count("COMPOSE_PROFILES=") <= 1 and text.count("GEAR_ON=") <= 1 and text.count("HUB_HTTPS_PROXY=") <= 1


def test_only_profiles_sh_writes_the_profiles_line():
    for f in (GEAR / "guard-env.sh", SHOW / "server" / "llm.sh", SHOW / "server" / "deploy.sh", SHOW / "server" / "reseed.sh"):
        body = "\n".join(ln for ln in f.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
        assert not re.search(r"COMPOSE_PROFILES=[a-z]", body), f.name
    assert "profiles.sh" in (GEAR / "guard-env.sh").read_text(encoding="utf-8")
    assert "profiles.sh" in (SHOW / "server" / "llm.sh").read_text(encoding="utf-8")


@pytest.mark.parametrize("rt, env, ok, says", [
    ("GEAR_ON=1\nCOMPOSE_PROFILES=bedrock\nHUB_HTTPS_PROXY=http://bedrock-proxy:3128\n", {"FAKE_PROXY": "1"}, False, "gear가 없어"),  # 2026-12-17 실서버
    ("GEAR_ON=1\nCOMPOSE_PROFILES=gear\n", {"FAKE_BOXES": "12"}, False, "살아 있는 것 12/13"),
    ("GEAR_ON=1\nCOMPOSE_PROFILES=gear,bedrock\nHUB_HTTPS_PROXY=http://bedrock-proxy:3128\n", {}, False, "중계(bedrock-proxy)가 떠 있지 않습니다"),
    ("COMPOSE_PROFILES=gear\nHUB_HTTPS_PROXY=http://bedrock-proxy:3128\n", {"FAKE_PROXY": "1"}, False, "bedrock이 없습니다"),
    ("GEAR_ON=1\nCOMPOSE_PROFILES=gear,bedrock\nHUB_HTTPS_PROXY=http://bedrock-proxy:3128\n", {"FAKE_PROXY": "1"}, True, "[통과] 장비 상자 13개"),
    ("SHOWCASE_DOMAIN=x\n", {}, True, "[통과] 파드 안 hub"),  # 장비도 외부 AI 도 없는 서버
])
def test_health_fails_when_gear_or_relay_should_be_up_but_is_not(server, rt, env, ok, says):
    server.rt.write_text("SHOWCASE_DOMAIN=x\nSHOWCASE_SCHEME=http\n" + rt, encoding="utf-8", newline="\n")
    r = server.run(f'bash "{(server.app / "server" / "health.sh").as_posix()}"', **env)
    assert (r.returncode == 0) is ok and says in r.stdout, r.stdout + r.stderr


def test_server_scripts_turn_gear_on_only_behind_the_guard():
    ge = (GEAR / "guard-env.sh").read_text(encoding="utf-8")
    assert "GEAR_ON|" in ge.split("sed -i -E", 1)[1].split("\n", 1)[0]  # 다시 쓸 때 옛 GEAR_ON 을 지운다
    on = ge.split("elif GEAR_NET=$N gear-host-guard --after-docker; then", 1)
    assert len(on) == 2 and "GEAR_ON=1" not in on[0].split("{", 1)[1] and 'echo "GEAR_ON=1"' in on[1].split("else", 1)[0]
    deploy = (SHOW / "server" / "deploy.sh").read_text(encoding="utf-8")
    assert deploy.index("guard-env.sh") < deploy.index('up -d --remove-orphans --wait')
    reseed = (SHOW / "server" / "reseed.sh").read_text(encoding="utf-8")
    assert reseed.index("--profile gear stop") < reseed.index("--profile reseed run --rm seeder") < reseed.index("guard-env.sh")
    main = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")
    assert re.search(r"^  llama:\n(?:    .*\n)*?    mem_limit: 5632m", main.replace("\r\n", "\n"), re.M)


def test_health_checks_reach_inside_before_trusting_blocked():
    h = (SHOW / "server" / "health.sh").read_text(encoding="utf-8")
    part = h.split("장비에서 바깥", 1)[1]
    assert part.index('tcp "$N.40.25" 587') < part.index("169.254.169.254") and "fail=1\n  else" in part
    assert "wget" not in part  # 없는 도구가 '막힘'으로 보이지 않게 같은 방법(python 소켓)으로 잰다


# ---------------------------------------------------------------- 옛 실습망 지우기(drop-old-lab.sh)

FAKE_DOCKER = r"""#!/usr/bin/env bash
# 가짜 docker: 망 둘(이 프로젝트의 lab-dmz, 다른 프로젝트의 lab-dmz)과 컨테이너를 흉내 내고 부른 것을 적는다
echo "$*" >> "$LOG"
case "$1 $2" in
"network ls")
	case "$*" in *"project=$PROJ"*"network=lab-dmz"*) echo n1 ;; *"project=other"*"network=lab-dmz"*) echo n2 ;; esac ;;
"network inspect") echo "$CONTAINERS" ;;
"inspect -f")
	case "$3" in *project*) echo "${4%%/*}" ;; *) echo "${4#*/}" ;; esac ;;
esac
exit 0
"""


def drop(tmp_path, proj, containers):
    import shutil

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash 없음")
    (tmp_path / "docker").write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    log = tmp_path / "log"
    log.write_text("")
    env = {**os.environ, "LOG": str(log).replace("\\", "/"), "PROJ": "ps", "CONTAINERS": containers,
           "PATH": str(tmp_path).replace("\\", "/") + os.pathsep + os.environ["PATH"]}
    # Git Bash 는 Windows PATH 를 바꿔 읽으므로 가짜 docker 를 맨 앞에 두려고 명령 안에서 PATH 를 다시 잡는다
    cmd = f'export PATH="$(cygpath -u "{tmp_path}" 2>/dev/null || echo "{tmp_path}"):$PATH"; chmod +x "$(command -v docker)"; bash "{GEAR / "drop-old-lab.sh"}" {proj}'
    r = subprocess.run([bash, "-c", cmd.replace("\\", "/")], capture_output=True, text=True, encoding="utf-8", env=env)
    return r, log.read_text(encoding="utf-8").splitlines()


def test_drop_old_lab_removes_only_this_projects_old_nets_and_their_lab_containers(tmp_path):
    r, calls = drop(tmp_path, "ps", "ps/respond ps/lab-app")
    assert r.returncode == 0, r.stderr
    assert "rm -f ps/respond" in calls and "rm -f ps/lab-app" in calls and "network rm n1" in calls
    assert sum(c.startswith("network ls") for c in calls) == 4 and not any("n2" in c for c in calls)


def test_drop_old_lab_stops_on_unknown_container_and_does_nothing_when_absent(tmp_path):
    r, calls = drop(tmp_path, "ps", "ps/respond other/web")
    assert r.returncode == 1 and not any(c.startswith(("rm", "network rm")) for c in calls)  # 우리 것(ps/respond)도 지우지 않는다
    r, calls = drop(tmp_path, "none", "")
    assert r.returncode == 0 and not any(c.startswith(("rm", "network rm")) for c in calls)


def test_deploy_drops_old_lab_before_any_up():
    deploy = (SHOW / "server" / "deploy.sh").read_text(encoding="utf-8")
    assert deploy.index('gear/drop-old-lab.sh" plant-showcase') < deploy.index('"${C[@]}" up')


def test_stolen_waits_for_the_desktop_session_while_the_connection_is_open(acts, monkeypatch):
    """접속 이력에 연결이 찍힌 직후에는 데스크톱 세션이 아직 없다(2026-12-17 실측: scan 이 1초 만에 실패). 연결이 살아 있으면 다시 묻는다."""
    calls, fails = [], [1]

    def ask(box, job, wait=60):
        calls.append((box, job))
        if job == "scan" and fails[0]:
            fails[0] -= 1
            raise acts.ActError("desktop의 일 scan이(가) 실패했습니다(종료 코드 1).")
    monkeypatch.setattr(acts, "ask", ask)
    monkeypatch.setattr(acts, "remote_sessions", lambda: 1)
    acts.start_stolen(sleep=lambda _: None)
    assert calls == [("attacker", "breach"), ("desktop", "scan"), ("desktop", "scan"), ("desktop", "send-drawings")]
    calls.clear(); fails[0] = 1
    monkeypatch.setattr(acts, "remote_sessions", lambda: 0)  # 연결이 닫혔으면 기다리지 않는다
    with pytest.raises(acts.ActError):
        acts.start_stolen(wait=0, sleep=lambda _: None)


def test_reset_undoes_and_starts_records_fresh_on_live_boxes(acts, monkeypatch):
    """재시드 전: 네 문제를 되돌리고, 창 안에 기록이 없어도 살아 있는 상자의 기록을 새로 시작한다.
    꺼진 상자는 건너뛰고(장비가 꺼진 서버), 한 곳의 실패가 나머지를 막지 않으며 오류는 모아 돌려준다."""
    undone, asked = [], []
    monkeypatch.setattr(acts, "undo", lambda c: undone.append(c))
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: box != "remote")

    def ask(box, job, wait=60):
        asked.append((box, job))
        if box == "dlp":
            raise acts.ActError("dlp 실패")
    monkeypatch.setattr(acts, "ask", ask)
    errors = acts.reset()
    assert undone == list(acts.CASES)
    assert asked == [("fw", "fresh"), ("dlp", "newlog"), ("rspamd", "newlog")]
    assert len(errors) == 1 and "dlp" in errors[0]
    asked.clear()
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: False)
    monkeypatch.setattr(acts, "undo", lambda c: (_ for _ in ()).throw(OSError("x")))
    assert acts.reset() and asked == []  # 장비가 없으면 부탁하지 않고 오류만 돌려준다
    assert acts.main(["reset"]) == 1
    monkeypatch.setattr(acts, "undo", lambda c: False)
    assert acts.reset() == [] and acts.main(["reset"]) == 0


def test_reseed_resets_gear_after_collector_stops_and_before_gear_stops():
    """재시드는 수집기를 먼저 멈춘 뒤(새 경보를 만들지 않게) 조치 서버 안에서 장비를 되돌리고, 그다음 조치 서버와 장비를 멈춘다.
    장비가 꺼진 서버·조치 서버가 없는 때는 지나가고, 실패해도 재시드를 막지 않는다."""
    sh = (SHOW / "server" / "reseed.sh").read_text(encoding="utf-8").split("== 1.", 1)[1]  # 머리 주석 말고 실제 단계
    i_col, i_reset = sh.index('stop collector'), sh.index("acts.py reset")
    i_apps, i_gear = sh.index('stop "${APPS[@]}"'), sh.index('--profile gear stop')
    assert i_col < i_reset < i_apps < i_gear
    line = sh[sh.rindex("\n", 0, i_reset):sh.index("\n", i_reset)]
    assert "|| echo" in line
    block = sh[i_col:i_apps]
    assert "GEAR_ON=1" in block and "ps --status running -q respond" in block


def test_dns_that_loaded_a_bad_file_before_reboot_is_dirty_and_restarted(acts, monkeypatch):
    """재부팅 때 순서가 어긋나면(조치 서버가 파일을 정상본으로 돌렸는데 DNS 상자는 그 전에 틀린 파일로 떴다) 파일은 같아도 답이 틀리다.
    살아 있는 DNS 가 틀리게 답하면 바뀐 것으로 보고 다시 띄운다. 꺼져 있으면 묻지 않는다."""
    calls = []
    monkeypatch.setattr(acts, "restarted", lambda box, job="restart", wait=40: calls.append(box))
    monkeypatch.setattr(acts, "dns_ok", lambda: False)
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: False)
    assert not acts.dirty("dns") and acts.undo("dns") is False and calls == []
    monkeypatch.setattr(acts, "alive", lambda box, stale=30: True)
    assert acts.dirty("dns") and acts.undo("dns") is True and calls == ["dns", "rspamd"]


# ---------------------------------------------------------------- 정상 프로그램은 정상으로 보인다

HUB_ODD = r"(^|\s)/(tmp|var/tmp|dev/shm)/"  # 허브가 의심 프로그램으로 보는 조건(hub/backend/hub/modules/op/todo.py _odd)


def test_hub_odd_rule_is_what_we_check():
    todo = (SHOW.parent / "hub" / "backend" / "hub" / "modules" / "op" / "todo.py").read_text(encoding="utf-8")
    assert f're.search(r"{HUB_ODD}", r.s("text"))' in todo


def looks_odd(line: str) -> bool:
    return bool(re.search(HUB_ODD, line)) or " -e " in f" {line} " or bool(re.search(r"(^|/)sh -c ", line))


def test_app_before_planting_has_no_odd_program_and_after_only_the_planted_one():
    """정상 서비스(포트 응답)는 임시 폴더·nc -e 없이 이미지에 넣은 웹 서버로 돈다. 심은 것만 의심 조건에 걸린다."""
    run = (GEAR / "app" / "run.sh").read_text(encoding="utf-8")
    df = (GEAR / "app" / "Dockerfile").read_text(encoding="utf-8")
    body = "\\n".join(ln for ln in run.splitlines() if not ln.startswith("#"))
    assert "/tmp" not in body and "nc " not in body and 'httpd -f -p "$port" -h /srv/www &' in body
    assert "busybox-extras" in df and "/srv/www/index.html" in df
    ports = re.search(r'CMD \["sh", "/gear/run.sh", "app", "([0-9 ]+)"\]', df)[1].split()
    before = ["sh /gear/run.sh app " + " ".join(ports)] + [f"httpd -f -p {p} -h /srv/www" for p in ports]
    assert ports == ["22", "443", "8100", "8200", "8300", "8400"] and not [ln for ln in before if looks_odd(ln)]
    plant = (GEAR / "app" / "jobs" / "plant").read_text(encoding="utf-8")
    planted = "/bin/sh " + re.search(r"^P=(\S+)$", plant, re.M)[1]
    assert [ln for ln in before + [planted] if looks_odd(ln)] == [planted] == ["/bin/sh /tmp/.cache/kworker-upd"]


def test_other_boxes_do_not_show_temp_paths_or_inline_shell():
    run = (GEAR / "fw" / "run.sh").read_text(encoding="utf-8")
    tee = [ln for ln in run.splitlines() if "box.sh tee" in ln]
    assert tee and not any("BOX_RUN" in ln or "/tmp/box" in ln for ln in tee)  # 표시 파일은 이름만 넘긴다
    box = (GEAR / "box" / "box.sh").read_text(encoding="utf-8")
    assert 'ctl = ENVIRON["CTL"]' in box and "-v ctl=" not in box
    assert "s#/tmp/rsyslog.conf#/run/rsyslog.conf#g" in (GEAR / "postfix" / "Dockerfile").read_text(encoding="utf-8")
    assert "\n    entrypoint:" not in SERVICES["gear-remote"] and "export POSTGRESQL_PASSWORD" not in SERVICES["gear-remote"]
    start = (GEAR / "remote" / "start-guacamole.sh").read_text(encoding="utf-8")
    assert "exec sh /box/box.sh run /opt/guacamole/bin/entrypoint.sh" in start and "/run/db-secret/pgpw" in start


def test_postfix_runs_its_scripts_without_inline_shell():
    df = (GEAR / "postfix" / "Dockerfile").read_text(encoding="utf-8")
    assert 'CMD ["/scripts/run.sh"]' in df and 'CMD ["/scripts/healthcheck.sh"]' in df and '"-c"' not in df
