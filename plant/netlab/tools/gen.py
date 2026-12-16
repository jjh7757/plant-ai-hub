"""lab.toml 에서 compose.yaml, fw/nftables.conf, DNS·비밀값 파일을 만든다. 표준 라이브러리와 openssl 만 쓴다.

    python tools/gen.py

compose.yaml·fw/nftables.conf 는 저장소에 두어 검토한다. .secrets/ 와 .generated/ 는 저장소에서 무시한다.
"""

from __future__ import annotations

import hashlib
import secrets
import shutil
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / ".secrets"
GEN = ROOT / ".generated"
MAIL_DOMAIN = "garampower.example"
AD_DOMAIN = "corp.garampower.internal"  # plant/adlab 의 도메인
DKIM_SELECTOR = "mail"
GUAC_USER = "ext01"
DESKTOP_USER = "extworker"

# 같은 결과가 다시 나오도록 버전을 고정한다
POSTFIX_IMAGE = "boky/postfix:v5.2.1"
RSPAMD_IMAGE = "rspamd/rspamd:4.3.3"
MAILPIT_IMAGE = "axllent/mailpit:v1.35.0"
CADDY_IMAGE = "caddy:2.11.9-alpine"
DLP_PORT = 11331  # dlp(검사 서버)가 127.0.0.1 에서 듣는 포트. rspamd 는 11332


def load() -> dict:
    lab = tomllib.loads((ROOT / "lab.toml").read_text(encoding="utf-8"))
    for h in lab["host"]:
        h.setdefault("kind", "node")
        h.setdefault("ports", [])
        h["addr"] = f"10.90.{lab['zones'][h['zone']]}.{h['ip']}"
    return lab


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


# ---------------------------------------------------------------- 방화벽 규칙

def sources(lab: dict, name: str) -> str:
    """흐름의 from 항목(구역 이름 또는 서버 이름)을 주소로."""
    if name in lab["zones"]:
        return f"10.90.{lab['zones'][name]}.0/24"
    return next(h["addr"] for h in lab["host"] if h["name"] == name)


def flow_targets(lab: dict, flow: dict) -> list[tuple[dict, list[int]]]:
    out = []
    for t in flow["to"]:
        name, ports = t.split(":")
        host = next(h for h in lab["host"] if h["name"] == name)
        nums = [int(p) for p in ports.split(",")]
        unknown = set(nums) - set(host["ports"])
        if unknown:
            raise SystemExit(f"{flow['id']}: {name} 에 없는 포트 {sorted(unknown)}")
        out.append((host, nums))
    return out


def nftables(lab: dict) -> str:
    rules = []
    for f in lab["flow"]:
        src = ", ".join(sources(lab, s) for s in f["from"])
        for host, ports in flow_targets(lab, f):
            dport = ", ".join(map(str, ports))
            protos = f.get("proto") or (["tcp", "udp"] if ports == [53] else ["tcp"])
            for proto in protos:
                rules.append(f'        ip saddr {{ {src} }} ip daddr {host["addr"]} {proto} dport {{ {dport} }} '
                             f'counter accept comment "{f["id"]}"')
    body = "\n".join(rules)
    return f"""#!/usr/sbin/nft -f
# tools/gen.py 가 lab.toml 에서 만든 파일. 손으로 고치지 않는다.
flush ruleset

table inet lab {{
    chain forward {{
        type filter hook forward priority filter; policy drop;

        # 출발지 위조: 그 주소로 돌아가는 길이 들어온 인터페이스와 다르면 버린다.
        # 기록의 출발지가 거짓이라 다른 차단과 섞지 않는다(그룹 2 → spoof.log)
        fib saddr . iif oif missing log group 2 counter drop comment "spoof"
        ct state invalid log group 1 counter drop comment "invalid"
        ct state established,related accept

{body}

        # 나머지는 모두 막고 기록한다
        log group 1 counter drop comment "default-deny"
    }}

    chain input {{
        # 방화벽 자체에는 어느 구역에서도 붙지 못한다
        type filter hook input priority filter; policy drop;
        iif "lo" accept
        ct state established,related accept
        log group 1 counter drop comment "to-firewall"
    }}
}}
"""


# ---------------------------------------------------------------- compose

def netns(lab: dict, host: dict, extra: str = "") -> str:
    """서버의 네트워크 이름공간을 가진 작은 컨테이너. 기본 경로를 방화벽으로 바꾼다.
    서비스 컨테이너는 이 이름공간을 빌려 쓰며 NET_ADMIN 이 없어 경로를 바꿀 수 없다."""
    octet = lab["zones"][host["zone"]]
    dns = "" if host["kind"] == "dns" else "\n    dns: [10.90.40.53]"
    return f"""  {host['name']}-net:
    image: alpine:3.22
    command: ["sh", "-c", "ip route replace default via 10.90.{octet}.254 && exec sleep infinity"]
    cap_add: [NET_ADMIN]
    init: true{dns}
    networks:
      {host['zone']}: {{ipv4_address: {host['addr']}}}{extra}
    healthcheck:
      test: ["CMD-SHELL", "ip route | grep -q 'default via 10.90.{octet}.254'"]
      interval: 2s
      retries: 15
"""


def shared(name: str, host: str) -> str:
    """서비스 컨테이너의 공통 부분. NET_RAW 도 뺀다: 이 권한이 있으면 방화벽(.254) 대신 도커 브리지(.1)로
    패킷을 직접 보내 다른 구역에 닿을 수 있다."""
    return f"""  {name}:
    network_mode: "service:{host}-net"
    cap_drop: [NET_RAW]
    depends_on:
      {host}-net: {{condition: service_healthy}}
"""


def services(lab: dict, host: dict) -> str:
    name, kind = host["name"], host["kind"]
    if kind == "vm":
        return ""
    if kind == "node":
        out = netns(lab, host)
        if host["ports"]:
            out += shared(name, name) + f"""    image: alpine:3.22
    init: true
    volumes: ["./node:/node:ro"]
    command: ["sh", "/node/serve.sh", "{name}", "{' '.join(map(str, host['ports']))}"]
"""
        return out
    if kind == "dns":
        return netns(lab, host) + shared(name, name) + """    build: ./dns
    volumes: ["./.generated/dnsmasq.conf:/etc/dnsmasq.conf:ro"]
"""
    if kind == "relay":
        trusted = ",".join(f"10.90.{lab['zones'][z]}.0/24" for z in ("server", "hub", "backup", "user", "vdi"))
        mx = next(h["addr"] for h in lab["host"] if h["kind"] == "mx")
        partner = next(h["addr"] for h in lab["host"] if h["kind"] == "partner")
        # DLP 를 앞에 두고 DLP 만 default_action=tempfail(검사하지 못하면 내보내지 않는다). rspamd(DKIM 서명)는 기존대로 accept
        milters = (f"{{ inet:127.0.0.1:{DLP_PORT}, default_action=tempfail, connect_timeout=10s, command_timeout=60s, "
                   f"content_timeout=180s }}, inet:localhost:11332")
        # 안쪽 도메인은 mx 로, 그 밖은 모두 partner(밖의 메일 서버 흉내)로
        transport = f"inline:{{ {MAIL_DOMAIN}=smtp:[{mx}]:25, *=smtp:[{partner}]:25 }}"
        return netns(lab, host) + shared(name, name) + "      dlp: {condition: service_healthy}\n" + f"""    image: {POSTFIX_IMAGE}
    environment:
      ALLOWED_SENDER_DOMAINS: {MAIL_DOMAIN}
      RELAYHOST: "[10.90.15.25]:25"
      DKIM_SELECTOR: {DKIM_SELECTOR}
      POSTFIX_myhostname: relay.{MAIL_DOMAIN}
      POSTFIX_mynetworks: "127.0.0.0/8,{trusted}"
      POSTFIX_smtpd_relay_restrictions: "permit_mynetworks, reject"
      POSTFIX_smtpd_recipient_restrictions: "permit_mynetworks, reject"
      POSTFIX_smtp_tls_security_level: encrypt
      POSTFIX_smtpd_milters: "{milters}"
      POSTFIX_transport_maps: "{transport}"
      TZ: Asia/Seoul
    volumes: ["./.secrets/dkim:/etc/opendkim/keys"]
  dlp:
    # 메일 검사 서버. relay 의 네트워크 이름공간을 빌려 127.0.0.1:{DLP_PORT} 에서만 듣는다. 판정 기록은 이 컨테이너의 표준 출력뿐이다
    build: ./dlp
    network_mode: "service:{name}-net"
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    read_only: true
    tmpfs: ["/tmp:size=512m,mode=1777"]
    init: true
    restart: unless-stopped
    depends_on:
      {name}-net: {{condition: service_healthy}}
    volumes: ["./dlp:/etc/dlp:ro"]
    healthcheck:
      test: ["CMD", "python3", "-c", "import socket; socket.create_connection(('127.0.0.1', {DLP_PORT}), 2)"]
      interval: 3s
      retries: 20
"""
    if kind == "mx":
        ports = '\n    ports: ["127.0.0.1:8026:8025"]'
        return netns(lab, host, ports) + shared(name, name) + f"""    image: {POSTFIX_IMAGE}
    environment:
      ALLOW_EMPTY_SENDER_DOMAINS: "true"
      RELAYHOST: "[127.0.0.1]:1025"
      POSTFIX_myhostname: mx.{MAIL_DOMAIN}
      POSTFIX_mynetworks: "127.0.0.0/8"
      POSTFIX_relay_domains: {MAIL_DOMAIN}
      # 이미지 기본값은 mynetworks 밖을 모두 거절한다. 수신 서버는 누구의 접속이든 받되 자기 도메인만 받는다
      POSTFIX_smtpd_client_restrictions: permit
      POSTFIX_smtpd_sender_restrictions: permit
      POSTFIX_smtpd_relay_restrictions: "permit_mynetworks, reject_unauth_destination"
      POSTFIX_smtpd_recipient_restrictions: "permit_mynetworks, reject_unauth_destination"
      POSTFIX_smtpd_milters: "inet:127.0.0.1:11332"
      POSTFIX_milter_default_action: tempfail
      POSTFIX_milter_protocol: "6"
      POSTFIX_smtpd_tls_security_level: may
      POSTFIX_smtpd_tls_cert_file: /certs/mx.crt
      POSTFIX_smtpd_tls_key_file: /certs/mx.key
      TZ: Asia/Seoul
    volumes: ["./.secrets/mx:/certs:ro"]
""" + shared("rspamd", name) + f"""    image: {RSPAMD_IMAGE}
    volumes:
      - ./rspamd:/etc/rspamd/local.d:ro
      - ./rspamd/override.d:/etc/rspamd/override.d:ro
""" + shared("mailbox", name) + f"""    image: {MAILPIT_IMAGE}
    environment:
      MP_SMTP_BIND_ADDR: 127.0.0.1:1025
      MP_UI_BIND_ADDR: 0.0.0.0:8025
      TZ: Asia/Seoul
"""
    if kind == "partner":
        # 밖의 협력사 메일 서버 흉내: 어떤 도메인의 메일이든 받아 둔다(나갔는지 눈으로 보려고). 화면은 이 PC 에서만(127.0.0.1:8027)
        ports = '\n    ports: ["127.0.0.1:8027:8025"]'
        return netns(lab, host, ports) + shared(name, name) + """    image: """ + MAILPIT_IMAGE + """
    environment:
      MP_SMTP_BIND_ADDR: 0.0.0.0:25
      MP_UI_BIND_ADDR: 0.0.0.0:8025
      MP_SMTP_TLS_CERT: /certs/partner.crt
      MP_SMTP_TLS_KEY: /certs/partner.key
      MP_MAX_MESSAGES: "2000"
      TZ: Asia/Seoul
    volumes: ["./.secrets/partner:/certs:ro"]
"""
    if kind == "remote":
        ports = '\n    ports: ["127.0.0.1:8443:443"]'
        return netns(lab, host, ports) + shared("guac-db", name) + """    image: postgres:16-alpine
    environment:
      POSTGRES_DB: guacamole
      POSTGRES_USER: guacamole
      POSTGRES_PASSWORD: ${GUAC_DB_PASSWORD}
    volumes: ["./.secrets/guac-init:/docker-entrypoint-initdb.d:ro"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U guacamole -d guacamole"]
      interval: 3s
      retries: 30
""" + shared("guacd", name) + """    image: guacamole/guacd:1.6.0
    user: "0:0"
    volumes: ["recordings:/recordings"]
""" + f"""  {name}:
    image: guacamole/guacamole:1.6.0
    network_mode: "service:{name}-net"
    cap_drop: [NET_RAW]
    depends_on:
      {name}-net: {{condition: service_healthy}}
      guac-db: {{condition: service_healthy}}
    environment:
      GUACD_HOSTNAME: 127.0.0.1
      POSTGRESQL_HOSTNAME: 127.0.0.1
      POSTGRESQL_DATABASE: guacamole
      POSTGRESQL_USERNAME: guacamole
      POSTGRESQL_PASSWORD: ${{GUAC_DB_PASSWORD}}
      TOTP_ENABLED: "true"
      WEBAPP_CONTEXT: ROOT
      # 접속 기록에 프록시가 아니라 실제 접속자 주소를 남긴다
      REMOTE_IP_VALVE_ENABLED: "true"
      TZ: Asia/Seoul
""" + shared("remote-tls", name) + f"""    image: {CADDY_IMAGE}
    volumes:
      - ./remote/Caddyfile:/etc/caddy/Caddyfile:ro
      - ./.secrets/remote:/certs:ro
"""
    if kind == "desktop":
        return netns(lab, host) + shared(name, name) + f"""    build: ./desktop
    environment:
      DESKTOP_USER: {DESKTOP_USER}
      DESKTOP_PASSWORD: ${{DESKTOP_PASSWORD}}
      TZ: Asia/Seoul
    shm_size: 512m
"""
    raise SystemExit(f"모르는 kind: {kind}")


def compose(lab: dict) -> str:
    fw_nets = "\n".join(f"      {z}: {{ipv4_address: 10.90.{n}.254}}" for z, n in lab["zones"].items())
    nets = "\n".join(
        f"""  {z}:
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: nat-unprotected
      com.docker.network.bridge.enable_ip_masquerade: "false"
    ipam: {{config: [{{subnet: 10.90.{n}.0/24}}]}}""" for z, n in lab["zones"].items())
    hosts = "".join(services(lab, h) for h in lab["host"])
    return f"""# tools/gen.py 가 lab.toml 에서 만든 파일. 손으로 고치지 않는다.
# 실행: docker compose --env-file .secrets/lab.env up -d --build --wait
name: netlab
services:
  fw:
    build: ./fw
    cap_add: [NET_ADMIN, NET_RAW]
    sysctls: {{net.ipv4.ip_forward: "1"}}
    volumes:
      - ./fw/nftables.conf:/etc/nftables.lab.conf:ro
      - fwlog:/var/log/fw
    networks:
{fw_nets}
{hosts}
networks:
{nets}

volumes:
  fwlog:
  recordings:
"""


# ---------------------------------------------------------------- 비밀값·DNS

def openssl(*args: str) -> str:
    exe = shutil.which("openssl") or r"C:\Program Files\Git\mingw64\bin\openssl.exe"
    return subprocess.run([exe, *args], check=True, capture_output=True, text=True).stdout


def lab_env() -> dict[str, str]:
    path = SECRETS / "lab.env"
    if path.exists():
        return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    env = {k: secrets.token_urlsafe(18) for k in ("GUAC_DB_PASSWORD", "GUAC_USER_PASSWORD", "DESKTOP_PASSWORD")}
    write(path, "".join(f"{k}={v}\n" for k, v in env.items()))
    return env


def keys() -> str:
    """DKIM 키와 MX·원격 접속 인증서(자체 서명)를 한 번 만들고, DNS 에 올릴 DKIM 공개키를 돌려준다."""
    dkim = SECRETS / "dkim" / f"{MAIL_DOMAIN}.private"
    if not dkim.exists():
        dkim.parent.mkdir(parents=True, exist_ok=True)
        openssl("genrsa", "-traditional", "-out", str(dkim), "2048")
    crt, key = SECRETS / "mx" / "mx.crt", SECRETS / "mx" / "mx.key"
    if not crt.exists():
        crt.parent.mkdir(parents=True, exist_ok=True)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-subj", f"/CN=mx.{MAIL_DOMAIN}",
                "-keyout", str(key), "-out", str(crt))
    crt, key = SECRETS / "partner" / "partner.crt", SECRETS / "partner" / "partner.key"
    if not crt.exists():  # 협력사 메일 서버의 인증서(자체 서명). relay 는 밖으로 나갈 때 TLS 를 요구한다
        crt.parent.mkdir(parents=True, exist_ok=True)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-subj", "/CN=mail.hanbit-heavy.example",
                "-keyout", str(key), "-out", str(crt))
    crt, key = SECRETS / "remote" / "remote.crt", SECRETS / "remote" / "remote.key"
    if not crt.exists():
        crt.parent.mkdir(parents=True, exist_ok=True)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-subj", f"/CN=remote.{MAIL_DOMAIN}",
                "-addext", f"subjectAltName=DNS:remote.{MAIL_DOMAIN},DNS:localhost,IP:127.0.0.1",
                "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
                "-addext", "extendedKeyUsage=serverAuth",
                "-keyout", str(key), "-out", str(crt))
    pem = openssl("rsa", "-in", str(dkim), "-pubout")
    return "".join(line for line in pem.splitlines() if "-----" not in line)


def dnsmasq(lab: dict, dkim_pub: str) -> str:
    relay = next(h["addr"] for h in lab["host"] if h["name"] == "relay")

    def txt(name: str, value: str) -> str:
        chunks = ",".join(f'"{value[i:i + 250]}"' for i in range(0, len(value), 250))
        return f"txt-record={name},{chunks}"

    lines = ["# 사내 DNS. 바깥으로 묻지 않는다.", "no-resolv", "no-hosts", "log-queries", "log-facility=-",
             "local=/example/", "local=/in-addr.arpa/"]
    for h in lab["host"]:
        fqdn = f"{h['name']}.{MAIL_DOMAIN}"
        lines.append(f"host-record={fqdn},{h['name']},{h['addr']}")
    lines += [f"server=/{AD_DOMAIN}/{h['addr']}" for h in lab["host"] if h["name"] == "dc01"]  # AD 이름은 도메인 컨트롤러가 답한다
    lines += [
        f"mx-host={MAIL_DOMAIN},mx.{MAIL_DOMAIN},10",
        # SPF: 사내 중계만 이 도메인으로 보낼 수 있다
        txt(MAIL_DOMAIN, f"v=spf1 ip4:{relay} -all"),
        txt(f"{DKIM_SELECTOR}._domainkey.{MAIL_DOMAIN}", f"v=DKIM1; k=rsa; p={dkim_pub}"),
        # DMARC: 둘 다 어긋나면 거절. 운영에서는 none → quarantine → reject 순으로 올린다
        txt(f"_dmarc.{MAIL_DOMAIN}", f"v=DMARC1; p=reject; rua=mailto:dmarc@{MAIL_DOMAIN}; adkim=s; aspf=s"),
    ]
    return "\n".join(lines) + "\n"


def guac_seed(lab: dict, env: dict[str, str]) -> str:
    """원격 접속 계정 하나와 가상 데스크톱 연결 하나. 기본 계정 guacadmin 은 지운다."""
    desktop = next(h["addr"] for h in lab["host"] if h["name"] == "desktop")
    salt = secrets.token_bytes(32)
    digest = hashlib.sha256((env["GUAC_USER_PASSWORD"] + salt.hex().upper()).encode()).hexdigest()
    params = {
        "hostname": desktop, "port": "3389", "username": DESKTOP_USER, "password": env["DESKTOP_PASSWORD"],
        "security": "any", "ignore-cert": "true",
        # 데스크톱 밖으로 자료를 옮기는 길을 닫는다
        "disable-copy": "true", "disable-paste": "true", "enable-drive": "false", "enable-printing": "false",
        # 화면 녹화
        "recording-path": "/recordings", "create-recording-path": "true",
        "recording-name": "${GUAC_USERNAME}-${GUAC_DATE}-${GUAC_TIME}",
    }
    values = ",\n".join(f"  ((SELECT connection_id FROM guacamole_connection WHERE connection_name='vdi'), '{k}', '{v}')"
                        for k, v in params.items())
    return f"""DELETE FROM guacamole_entity WHERE name = 'guacadmin';
INSERT INTO guacamole_entity (name, type) VALUES ('{GUAC_USER}', 'USER');
INSERT INTO guacamole_user (entity_id, password_hash, password_salt, password_date)
  SELECT entity_id, decode('{digest}', 'hex'), decode('{salt.hex()}', 'hex'), now()
  FROM guacamole_entity WHERE name = '{GUAC_USER}';
INSERT INTO guacamole_connection (connection_name, protocol, max_connections_per_user) VALUES ('vdi', 'rdp', 1);
INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES
{values};
INSERT INTO guacamole_connection_permission (entity_id, connection_id, permission)
  SELECT e.entity_id, c.connection_id, 'READ' FROM guacamole_entity e, guacamole_connection c
  WHERE e.name = '{GUAC_USER}' AND c.connection_name = 'vdi';
"""


def collector_containers(lab: dict) -> list[str]:
    """`서버/서비스=컨테이너`. 컨테이너 이름은 compose 프로젝트 이름(netlab)과 서비스 이름이 정한다(`services()`와 맞춘다)."""
    out = ["fw=netlab-fw-1"]
    for h in lab["host"]:
        n, kind = h["name"], h["kind"]
        if kind == "vm" or h["zone"] == "outside" or kind == "node" and not h["ports"]:  # 포트를 안 여는 대역은 컨테이너가 없다
            continue
        if kind == "mx":
            out += [f"{n}=netlab-{n}-1", f"{n}/rspamd=netlab-rspamd-1", f"{n}/mailbox=netlab-mailbox-1"]
        elif kind == "remote":
            out += [f"{n}/guacamole=netlab-{n}-1", f"{n}/guac-db=netlab-guac-db-1", f"{n}/guacd=netlab-guacd-1",
                    f"{n}/caddy=netlab-{n}-tls-1"]
        else:
            out.append(f"{n}=netlab-{n}-1")
    return out


def collector_configs(lab: dict) -> list[tuple[str, str]]:
    """바뀐 줄을 기록으로 보낼 설정 파일(`서버/이름`, 절대 경로). 비밀값이 든 파일(.secrets, lab.env)은 넣지 않는다."""
    named = {h["kind"]: h["name"] for h in lab["host"]}
    return [("fw/nftables.conf", (ROOT / "fw" / "nftables.conf").as_posix()),
            (f"{named['dns']}/dnsmasq.conf", (GEN / "dnsmasq.conf").as_posix()),
            (f"{named['remote']}/Caddyfile", (ROOT / "remote" / "Caddyfile").as_posix()),
            (f"{named['mx']}/rspamd-options.inc", (ROOT / "rspamd" / "options.inc").as_posix()),
            # DLP 정책과 반출 승인의 바뀐 줄(누가 승인을 늘렸나). 등록부(registry.toml)는 지문뿐이고 커서 뺀다
            (f"{named['relay']}/dlp-policy.toml", (ROOT / "dlp" / "policy.toml").as_posix()),
            (f"{named['relay']}/dlp-approvals.toml", (ROOT / "dlp" / "approvals.toml").as_posix())]


def graph_accounts() -> list[str]:
    """시스템 그래프의 연동 계정 목록 원본(파이썬 파일. 수집기가 `ast`로 상수만 읽고 실행하지 않는다). 절대 경로."""
    plant = ROOT.parent
    return [(plant / "tools" / "pair_systems.py").as_posix(),
            (plant / "hub" / "backend" / "hub" / "modules" / "ifm" / "seed" / "s170_if_accounts.py").as_posix()]


def collector_env(lab: dict) -> str:
    """운영 수집기(plant/ops/collector)가 이 실습 환경의 기록을 읽는 설정. 비밀값은 없다."""
    addr = {h["name"]: h["addr"] for h in lab["host"]}
    return f"""# tools/gen.py 가 lab.toml 에서 만든 파일. plantcollect 에 --env-file 로 함께 준다.
PLANTCOLLECT_FW_CONTAINER=netlab-fw-1
PLANTCOLLECT_FW_EXTERNAL=10.90.{lab['zones']['outside']}.0/24
PLANTCOLLECT_FW_HOSTS={','.join(f'{a}={n}' for n, a in addr.items())}
PLANTCOLLECT_MAILAUTH_CONTAINER=netlab-rspamd-1
PLANTCOLLECT_MAILAUTH_OWN={addr['relay']}
PLANTCOLLECT_REMOTE_CONTAINER=netlab-remote-1
PLANTCOLLECT_REMOTE_DB_CONTAINER=netlab-guac-db-1
# 자료 유출 방지(DLP) 판정 기록(JSON 한 줄). 이 컨테이너는 아래 REC_CONTAINERS 에 넣지 않는다(같은 줄이 일반 로그로 이중으로 들어가지 않게)
PLANTCOLLECT_DLP_CONTAINER=netlab-dlp-1
# 기록 보내기(IF-AI-25): 업무 컨테이너(공격자 흉내는 뺀다)의 로그·시작·중지·프로그램 목록, 비밀값이 없는 설정 파일의 바뀐 줄
PLANTCOLLECT_REC_CONTAINERS={','.join(collector_containers(lab))}
PLANTCOLLECT_REC_CONFIGS={','.join(f'{k}={v}' for k, v in collector_configs(lab))}
# 시스템 그래프(AI 50-AI/10 5.1절): `plantcollect graph build`가 읽는 원본의 자리. 보충 정의와 연동 계정 목록은 저장소의 파일이다
PLANTCOLLECT_GRAPH_LAB={(ROOT / 'lab.toml').as_posix()}
PLANTCOLLECT_GRAPH_EXTRA={(ROOT / 'sysgraph.toml').as_posix()}
PLANTCOLLECT_GRAPH_ACCOUNTS={','.join(graph_accounts())}
"""


def main() -> None:
    lab = load()
    env = lab_env()
    dkim_pub = keys()
    write(ROOT / "fw" / "nftables.conf", nftables(lab))
    write(ROOT / "compose.yaml", compose(lab))
    write(GEN / "dnsmasq.conf", dnsmasq(lab, dkim_pub))
    write(GEN / "collector.env", collector_env(lab))
    schema = SECRETS / "guac-init" / "01-schema.sql"
    if not schema.exists():
        out = subprocess.run(["docker", "run", "--rm", "guacamole/guacamole:1.6.0",
                              "/opt/guacamole/bin/initdb.sh", "--postgresql"],
                             check=True, capture_output=True, text=True, encoding="utf-8").stdout
        write(schema, out)
    seed = SECRETS / "guac-init" / "02-seed.sql"
    if not seed.exists():
        write(seed, guac_seed(lab, env))
    print(f"만듦: compose.yaml, fw/nftables.conf, .generated/dnsmasq.conf (흐름 {len(lab['flow'])}개, 서버 {len(lab['host'])}대)")


if __name__ == "__main__":
    main()
