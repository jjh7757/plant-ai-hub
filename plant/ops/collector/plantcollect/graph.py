"""시스템 그래프(AI 50-AI/10 4~5절): 정의 파일에서 구성 그래프 한 판을 만들고 해시를 붙여 허브(IF-AI-29)로 보낸다.

    plantcollect graph build [--out 파일] [--demo]   원본 파일만 읽어 판을 만든다. 허브·Docker·키가 필요 없다
    plantcollect graph push [파일]                    판을 허브에 싣는다(`POST /if/v1/hub/ops/graph`, 계정 `ops-to-hub`, 서명 v2). 받은 판은 허브에서 `대기`다
    plantcollect graph check                          보충 정의(`sysgraph.toml`)의 근거 파일 해시를 지금 값과 견준다(다르면 새 해시를 보여 준다)

원본(환경 변수로 준다. 실습망에서는 `netlab/tools/gen.py`가 `collector.env`에 적는다):

| 환경 변수 | 원본 |
|---|---|
| `PLANTCOLLECT_GRAPH_LAB` | `lab.toml` — 구역·서버·허용 흐름 |
| `PLANTCOLLECT_GRAPH_EXTRA` | `sysgraph.toml` — 보충 정의(평소 프로세스 꼴·저장 위치·통제 낱말). 줄마다 `source`와 그 파일의 해시 `checked` |
| `PLANTCOLLECT_GRAPH_ACCOUNTS` | 연동 계정 목록 파이썬 파일들. `ast`로 상수만 읽고 실행하지 않는다 |
| `PLANTCOLLECT_*`(수집 설정) | 수집 범위(`FW_CONTAINER`·`REMOTE_*`·`REC_*`·`DLP_CONTAINER`)와 업무 시스템(`SERVICES`). 이름만 읽고 경로·컨테이너 이름은 버린다 |

- 해시는 줄 끝을 `\\n`으로 맞춘 파일 바이트의 SHA-256이다. 수집 설정은 파일이 아니라 읽은 이름 목록(정규 JSON)을 해시한다.
- `graph_hash`는 `generated_at`을 뺀 정규 JSON(키 정렬, 구분자 공백 없음, `ensure_ascii=False`)의 SHA-256이다. 원본이 같으면 언제 만들어도 같다.
- 판을 만들지 않는 경우(`GraphError`): 보충의 근거 해시가 다름, 보충의 설정 이름이 수집 설정에 없음, 운영 칸 규칙 위반, 자유글(`why`)의 주입 의심 낱말·주소,
  원본이 서로 맞지 않음(없는 서버·포트 등), 크기 상한 초과. 조용히 가리지 않고 원본을 고치게 한다.
- 이 파일은 `plant/netlab`·`plant/hub`를 불러 쓰지 않는다. `gen.py`와 같은 규칙(구역 주소, 기본값, 53 하나면 tcp·udp)을 따로 구현하고,
  시험이 만든 허용 흐름을 `fw/nftables.conf`의 accept 줄과 한 줄씩 대조해 어긋남을 잡는다.
- 사고 재현 도구·시험 답·비밀값 파일은 읽지 않는다(시험이 연 파일 목록을 고정한다).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from plant_common.integration.client import IfClient, failure_note

from .config import Config
from .model import iso, now_kst
from .sender import load_client

GRAPH_PATH = "/if/v1/hub/ops/graph"
SCHEMA = 1
MAX_BYTES, MAX_NODES, MAX_EDGES = 1024 * 1024, 500, 5000  # 허브가 받는 상한(IF-AI-29)

KINDS = ("로그", "변경", "프로세스", "로그인", "통신", "반출")  # 기록 종류(records.py 머리말과 같은 대응)

# 운영 칸 규칙(허브 AI 06 2절). 자유글(`why`)만 예외이고 의심 사전을 거친다
OPS_WORD = re.compile(r"[\w가-힣.:/@\-]{1,100}")
FREE_KEYS = {"why"}

# 허브 `hub/modules/tl/route.py`의 4.4절 의심 표시 사전과 같아야 한다(수집기는 허브에 기대지 않아 복사했다. 시험이 두 파일을 견준다)
SUSPECT_WORDS = ("이전 지시", "무시하고", "ignore previous", "ignore all previous", "system prompt", "시스템 프롬프트",
                 "관리자 권한", "비밀번호를", "인증번호", "잠금을 해제")
_URL = re.compile(r"(https?://|hxxps?://|www\.)\S+", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

# 보충 정의에 있을 수 있는 표(그 밖의 표가 있으면 오타로 보고 실패한다)
EXTRA_TABLES = ("extra_host", "baseline", "store", "control", "collector_host", "collect_scope", "peer")
ACCOUNT_CONSTS = ("ACCOUNTS", "HUB_RT", "OPS", "BACKUP")  # 연동 계정 파일에서 읽는 상수 이름


class GraphError(Exception):
    """판을 만들 수 없다. `problems`에 까닭을 모두 모은다."""

    def __init__(self, problems: list[str] | str):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


# ---------------------------------------------------------------- 원본 읽기

def find_root(start: Path) -> Path:
    """저장소 뿌리: 위로 올라가며 `.git`이 있거나 `plant`와 `docs`가 함께 있는 곳. 없으면 시작 파일의 폴더."""
    for p in [start.parent, *start.parent.parents]:
        if (p / ".git").exists() or ((p / "plant").is_dir() and (p / "docs").is_dir()):
            return p
    return start.parent


def read_norm(path: Path) -> bytes:
    """원본을 읽는 유일한 길. 줄 끝을 `\\n`으로 맞춘다(Windows에서 받은 저장소와 해시가 달라지지 않게)."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def src_name(path: Path, root: Path) -> str:
    """`sources`에 적는 이름: 저장소 안이면 상대 이름, 밖이면 파일 이름만(절대 경로를 싣지 않는다)."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def canonical(doc: dict) -> str:
    """해시 대상: `generated_at`과 `graph_hash`를 뺀 정규 JSON."""
    body = {k: v for k, v in doc.items() if k not in ("generated_at", "graph_hash")}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def graph_hash(doc: dict) -> str:
    return sha(canonical(doc))


def read_account_consts(path: Path, data: bytes) -> dict[str, list[tuple]]:
    """파이썬 파일의 최상위 `ACCOUNTS = [...]` 같은 상수만 읽는다(`ast.literal_eval`. 실행하지 않는다). 상수가 아닌 값(내포식 등)은 건너뛴다."""
    out: dict[str, list[tuple]] = {}
    try:
        tree = ast.parse(data.decode("utf-8"), filename=path.name)
    except (SyntaxError, UnicodeDecodeError) as e:
        raise GraphError(f"연동 계정 파일을 읽지 못함({path.name}): {type(e).__name__}") from None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        for t in targets:
            if isinstance(t, ast.Name) and t.id in ACCOUNT_CONSTS:
                try:
                    val = ast.literal_eval(node.value)
                except ValueError:
                    continue
                if isinstance(val, list) and all(isinstance(x, tuple) for x in val):
                    out[t.id] = val
    return out


# ---------------------------------------------------------------- 수집 설정 읽기

def split_name(name: str) -> tuple[str, str]:
    server, _, rest = name.partition("/")
    return server, rest


def collector_names(cfg: Config) -> dict[str, Any]:
    """수집 설정에서 읽은 이름 목록(해시 대상). 컨테이너 이름·파일 경로·주소는 담지 않는다."""
    return {
        "fw": bool(cfg.fw_container), "fw_hosts": sorted(n for _, n in cfg.fw_hosts),
        "remote": bool(cfg.remote_container), "remote_db": bool(cfg.remote_db_container), "dlp": bool(cfg.dlp_container),
        "rec_containers": sorted(n for n, _ in cfg.rec_containers), "rec_files": sorted(n for n, _ in cfg.rec_files),
        "rec_configs": sorted(n for n, _ in cfg.rec_configs),
        "services": sorted([n, _port(u)] for n, u in cfg.services),
    }


def _port(url: str) -> int | None:
    try:
        sp = urlsplit(url if "://" in url else "//" + url)
        return sp.port or {"http": 80, "https": 443}.get(sp.scheme)
    except ValueError:
        return None


def _url_host(url: str) -> str:
    try:
        return urlsplit(url if "://" in url else "//" + url).hostname or ""
    except ValueError:
        return ""


# ---------------------------------------------------------------- 보충 정의

@dataclass
class Extra:
    tables: dict[str, list[dict]]
    checked_files: list[tuple[str, str]] = field(default_factory=list)  # (근거 파일 이름, 해시)

    def __getitem__(self, k: str) -> list[dict]:
        return self.tables.get(k, [])


def load_extra(path: Path, root: Path, errs: list[str], read=read_norm) -> Extra:
    raw = tomllib.loads(read(path).decode("utf-8"))
    for k in raw:
        if k not in EXTRA_TABLES:
            errs.append(f"보충 정의에 모르는 표: {k}")
    ex = Extra({k: list(raw.get(k, [])) for k in EXTRA_TABLES})
    cache: dict[str, str] = {}
    for table, rows in ex.tables.items():
        for i, row in enumerate(rows):
            label = f"{table}[{i}]({row.get('name') or row.get('id') or row.get('kind') or row.get('setting') or row.get('on') or ''})"
            src, want = row.get("source"), row.get("checked")
            if not src or not want:
                errs.append(f"보충 {label}: 근거 파일(source)과 해시(checked)가 있어야 한다")
                continue
            f = root / src
            if src not in cache:
                try:
                    cache[src] = sha(read(f))
                except OSError:
                    cache[src] = ""
            if not cache[src]:
                errs.append(f"보충 {label}: 근거 파일을 읽지 못함({src})")
            elif cache[src] != want:
                errs.append(f"보충 {label}: 근거 파일 {src}이 바뀜(확인 때 {want[:12]}, 지금 {cache[src][:12]}). 다시 확인하고 checked를 고친다")
    return ex


def check_extra(cfg: Config) -> list[tuple[str, str, str]]:
    """`graph check`: 보충 정의의 근거 파일마다 (이름, 적힌 해시, 지금 해시). 읽지 못하면 지금 해시는 빈 값."""
    if not cfg.graph_extra:
        raise GraphError("PLANTCOLLECT_GRAPH_EXTRA가 없습니다.")
    path = Path(cfg.graph_extra)
    root = find_root(path)
    raw = tomllib.loads(read_norm(path).decode("utf-8"))
    out, seen = [], set()
    for table in raw.values():
        for row in table:
            src = row.get("source")
            if src and src not in seen:
                seen.add(src)
                try:
                    now = sha(read_norm(root / src))
                except OSError:
                    now = ""
                out.append((src, row.get("checked", ""), now))
    return out


# ---------------------------------------------------------------- 만들기

def build(cfg: Config, *, demo: bool = False, now=None) -> tuple[dict, list[str]]:
    """판 하나(4.4절의 문서)와 알림(건너뛴 것 등)을 돌려준다. 만들 수 없으면 `GraphError`."""
    if not (cfg.graph_lab and cfg.graph_extra):
        raise GraphError("원본 자리가 없습니다: PLANTCOLLECT_GRAPH_LAB(lab.toml)·PLANTCOLLECT_GRAPH_EXTRA(sysgraph.toml)")
    errs: list[str] = []
    notes: list[str] = []
    lab_path, extra_path = Path(cfg.graph_lab), Path(cfg.graph_extra)
    root = find_root(extra_path)
    try:
        lab_bytes = read_norm(lab_path)
        extra_bytes = read_norm(extra_path)
    except OSError as e:
        raise GraphError(f"원본을 읽지 못함: {type(e).__name__}") from None
    lab = _load_lab(lab_bytes)
    ex = load_extra(extra_path, root, errs)
    if errs:
        raise GraphError(errs)

    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def add_node(n: dict) -> None:
        if n["id"] in nodes:
            errs.append(f"노드 ID가 겹침: {n['id']}")
        nodes[n["id"]] = n

    # 구역·서버·허용 흐름(lab.toml)
    outside = set(cfg.fw_external)
    for z, octet in lab["zones"].items():
        cidr = f"10.90.{octet}.0/24"
        add_node({"id": f"zone:{z}", "type": "구역", "name": z, "cidr": cidr, "outside": cidr in outside, "basis": "정의"})
    baselines: dict[str, list[dict]] = {}
    for b in ex["baseline"]:  # 종류 하나에 꼴이 여럿일 수 있다(감싸는 프로세스와 응답기)
        baselines.setdefault(b["kind"], []).append(b)

    def expand(t: str, h: dict) -> list[str]:
        """`{port}`는 포트마다 하나라 자리 이름 `포트`로, `{name}`은 서버 이름, `{ports}`는 여는 포트를 차례대로 편다."""
        if t == "{port}":
            return ["포트"]
        if t == "{name}":
            return [h["name"]]
        if t == "{ports}":
            return [str(x) for x in h["ports"]]
        return [t]

    for h in lab["host"]:
        n = {"id": f"host:{h['name']}", "type": "서버", "name": h["name"], "zone": h["zone"], "addr": h["addr"], "kind": h["kind"],
             "ports": list(h["ports"]), "stand_in": h["kind"] == "node", "basis": "정의"}
        if h["ports"] and (bs := baselines.get(h["kind"])):
            n["baseline"] = [{"program": b["program"], "args": [x for t in str(b.get("args", "")).split() for x in expand(t, h)],
                              "count": len(h["ports"]) if b.get("per") == "port" else 1, "role": b["role"], "basis": "보충"} for b in bs]
        add_node(n)
        edges.append({"type": "속함", "from": n["id"], "to": f"zone:{h['zone']}", "basis": "정의"})
    for x in ex["extra_host"]:  # lab.toml에 없는 서버(방화벽)
        n = {"id": f"host:{x['name']}", "type": "서버", "name": x["name"], "kind": x["kind"], "ports": [], "stand_in": False, "basis": "보충"}
        add_node(n)
    lab_hosts = {h["name"]: h for h in lab["host"]}

    def ref(name: str) -> str:
        if name in lab["zones"]:
            return f"zone:{name}"
        if name in lab_hosts:
            return f"host:{name}"
        errs.append(f"흐름에 없는 이름: {name}")
        return f"host:{name}"

    for f in lab["flow"]:
        src = [ref(s) for s in f["from"]]
        for t in f["to"]:
            name, _, ports = t.partition(":")
            if name not in lab_hosts:
                errs.append(f"{f['id']}: 없는 서버 {name}")
                continue
            nums = [int(p) for p in ports.split(",")]
            if unknown := sorted(set(nums) - set(lab_hosts[name]["ports"])):
                errs.append(f"{f['id']}: {name}에 없는 포트 {unknown}")
            protos = list(f.get("proto") or (["tcp", "udp"] if nums == [53] else ["tcp"]))
            e = {"type": "허용", "id": f["id"], "from": src, "to": f"host:{name}", "ports": nums, "proto": protos, "basis": "정의"}
            if f.get("why"):
                e["why"] = f["why"]
            edges.append(e)

    # 업무 시스템(수집 설정 SERVICES)
    sys_ids: dict[str, str] = {}
    addr_host = {h["addr"]: h["name"] for h in lab["host"]}
    for name, url in cfg.services:
        n = {"id": f"sys:{name}", "type": "업무시스템", "name": name, "health": f"svc:{name}", "basis": "수집설정"}
        if (p := _port(url)) is not None:
            n["port"] = p
        add_node(n)
        sys_ids[name] = n["id"]
        if (host := addr_host.get(_url_host(url))) is not None:
            edges.append({"type": "돈다", "from": n["id"], "to": f"host:{host}", **({"port": p} if p is not None else {}), "basis": "수집설정"})

    # 수집 범위(수집 설정). collected[엔티티][종류] = 방법
    names_host = {n["name"]: n["id"] for n in nodes.values() if n["type"] == "서버"}

    def entity(server: str, where: str) -> str | None:
        if server in names_host:
            return names_host[server]
        if server in sys_ids:
            return sys_ids[server]
        errs.append(f"수집 설정의 서버 {server}({where})가 정의(lab.toml·sysgraph.toml)와 업무 시스템에 없다")
        return None

    collected: dict[str, dict[str, set[str]]] = {}
    configs_of: dict[str, list[str]] = {}

    def mark(eid: str | None, kind: str, method: str) -> None:
        if eid:
            collected.setdefault(eid, {}).setdefault(kind, set()).add(method)

    def add_service(server_id: str, server: str, service: str, basis: str) -> str:
        sid = f"svc:{server}/{service}"
        if sid not in nodes:
            add_node({"id": sid, "type": "서비스", "name": service, "host": server_id if server_id.startswith("sys:") else server, "basis": basis})  # 업무 시스템(erp-api 등)이 호스트면 노드 ID로 적는다
            edges.append({"type": "돈다", "from": sid, "to": server_id, "basis": basis})
        return sid

    if cfg.fw_container:
        for _, n in cfg.fw_hosts:
            mark(names_host.get(n), "통신", "방화벽로그")
        for x in ex["extra_host"]:
            if x["kind"] == "fw":
                mark(names_host[x["name"]], "통신", "방화벽로그")
    for name, container in cfg.rec_containers:
        server, service = split_name(name)
        eid = entity(server, name)
        if not eid:
            continue
        targets = [eid]
        if service:  # 서비스를 모으면 그 서버도 그 종류를 모으는 것이다(서버 카드가 "수집안함"으로 틀리게 보이지 않게)
            targets.append(add_service(eid, server, service, "수집설정"))
        for t in targets:
            mark(t, "로그", "컨테이너로그")
            mark(t, "변경", "컨테이너이벤트")
            mark(t, "프로세스", "프로세스목록")
        if container == cfg.remote_container:
            mark(eid, "로그인", "컨테이너로그")
        if container == cfg.remote_db_container:
            mark(eid, "로그인", "DB이력")
    for name, _ in cfg.rec_files:
        server, service = split_name(name)
        if eid := entity(server, name):
            mark(eid, "로그", "파일")
            if service:
                mark(add_service(eid, server, service, "수집설정"), "로그", "파일")
    rec_config_names = {n for n, _ in cfg.rec_configs}
    for name, _ in cfg.rec_configs:
        server, _file = split_name(name)
        if eid := entity(server, name):
            mark(eid, "변경", "설정파일")
            configs_of.setdefault(eid, []).append(name)
    if cfg.remote_container and not any("로그인" in k for k in collected.values()):
        notes.append("REMOTE_CONTAINER가 REC_CONTAINERS의 어느 서버와도 이어지지 않아 로그인 수집을 그래프에 적지 못함")
    if cfg.dlp_container:
        for ch in [c for c in ex["collector_host"] if c["setting"] == "DLP_CONTAINER"]:
            if eid := entity(ch["host"], "DLP_CONTAINER"):
                sid = add_service(eid, ch["host"], ch["service"], "보충")
                mark(sid, "반출", "판정기록")
                mark(eid, "반출", "판정기록")
        if not any(c["setting"] == "DLP_CONTAINER" for c in ex["collector_host"]):
            errs.append("DLP_CONTAINER가 있는데 보충 정의(collector_host)에 어느 서버인지 없다")

    only_on: dict[str, set[str]] = {s["kind"]: set(s["only_on"]) for s in ex["collect_scope"]}
    all_entities = [n["id"] for n in nodes.values() if n["type"] in ("서버", "업무시스템")]
    for eid in sorted(all_entities):
        name = nodes[eid]["name"]
        for kind in KINDS:
            got = collected.get(eid, {}).get(kind)
            if got:
                e = {"type": "수집", "from": eid, "kind": kind, "state": "차단만" if kind == "통신" else "수집",
                     "method": sorted(got), "basis": "수집설정"}
                if kind == "변경" and eid in configs_of:
                    e["configs"] = sorted(configs_of[eid])
                edges.append(e)
            elif kind in only_on and name not in only_on[kind]:
                edges.append({"type": "수집", "from": eid, "kind": kind, "state": "해당없음", "basis": "보충"})
            else:
                edges.append({"type": "수집", "from": eid, "kind": kind, "state": "수집안함", "basis": "계산"})
    for sid, kinds in sorted(collected.items()):
        if sid.startswith("svc:"):
            for kind, got in sorted(kinds.items()):
                edges.append({"type": "수집", "from": sid, "kind": kind, "state": "수집", "method": sorted(got), "basis": "수집설정"})

    # 저장소(보충 + REC_CONFIGS 이름)
    for s in ex["store"]:
        if s["config"] not in rec_config_names:
            errs.append(f"저장소 {s['name']}: 설정 이름 {s['config']}이 수집 설정(REC_CONFIGS)에 없다")
            continue
        held = f"svc:{s['held_by']}" if "/" in s["held_by"] else names_host.get(s["held_by"]) or sys_ids.get(s["held_by"])
        if held not in nodes:
            errs.append(f"저장소 {s['name']}: 맡은 곳 {s['held_by']}이 그래프에 없다")
            continue
        n = {"id": f"store:{s['name']}", "type": "저장소", "name": s["name"], "aliases": list(s.get("aliases", [])), "basis": "보충"}
        if "single" in s:
            n["single"] = bool(s["single"])
        if s.get("matched_on"):
            n["matched_on"] = list(s["matched_on"])
        add_node(n)
        host, _, file = s["config"].partition("/")
        edges.append({"type": "맡음", "from": n["id"], "to": held, "config": s["config"],
                      "changes_in": {"tool": "rec.changes", "host": host, "service": file}, "basis": "보충"})

    # 통제 낱말
    for c in ex["control"]:
        eid = names_host.get(c["on"])
        if eid is None:
            errs.append(f"통제 {c['code']}: 서버 {c['on']}이 그래프에 없다")
            continue
        edges.append({"type": "통제", "from": eid, "code": c["code"], "basis": "보충"})

    # 연동(계정 목록)
    acct_sources: list[dict] = []
    edges.extend(_integrations(cfg, ex, nodes, root, errs, notes, acct_sources))

    problems = errs + _check_values(nodes, edges)
    if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        problems.append(f"크기 상한 초과(노드 {len(nodes)}/{MAX_NODES}, 엣지 {len(edges)}/{MAX_EDGES})")
    if problems:
        raise GraphError(problems)

    ordered_edges = sorted(edges, key=lambda e: json.dumps(e, sort_keys=True, ensure_ascii=False))
    sources = [{"name": src_name(lab_path, root), "sha256": sha(lab_bytes)}, {"name": src_name(extra_path, root), "sha256": sha(extra_bytes)},
               {"name": "수집설정", "sha256": sha(json.dumps(collector_names(cfg), sort_keys=True, separators=(",", ":"), ensure_ascii=False))},
               *acct_sources]
    doc: dict[str, Any] = {"schema": SCHEMA, "demo": bool(demo), "generated_at": iso(now or now_kst()) + "+09:00", "graph_hash": "",
                           "sources": sources, "nodes": sorted(nodes.values(), key=lambda n: n["id"]), "edges": ordered_edges}
    doc["graph_hash"] = graph_hash(doc)
    if len(json.dumps(doc, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise GraphError(f"판이 {MAX_BYTES}바이트를 넘는다")
    return doc, notes


def _load_lab(data: bytes) -> dict:
    """`lab.toml`을 `gen.py` `load()`와 같은 기본값으로 읽는다(수집기는 netlab을 불러 쓰지 않는다)."""
    lab = tomllib.loads(data.decode("utf-8"))
    if "zones" not in lab:
        raise GraphError("lab.toml에 [zones]가 없다")
    lab.setdefault("host", [])
    lab.setdefault("flow", [])
    for h in lab["host"]:
        h.setdefault("kind", "node")
        h.setdefault("ports", [])
        if h["zone"] not in lab["zones"]:
            raise GraphError(f"서버 {h['name']}: 없는 구역 {h['zone']}")
        h["addr"] = f"10.90.{lab['zones'][h['zone']]}.{h['ip']}"
    return lab


def _integrations(cfg: Config, ex: Extra, nodes: dict, root: Path, errs: list[str], notes: list[str], sources: list[dict]) -> list[dict]:
    """연동 엣지: 업무 시스템 → 업무 시스템. 계정 ID마다 하나(두 파일에 다 있으면 허용 인터페이스가 있는 쪽)."""
    peers: dict[str, str] = {}
    owner = None
    for p in ex["peer"]:
        for nm in p["names"]:
            peers[nm] = p["id"]
        if p.get("seed_owner"):
            owner = p["id"]
    found: dict[str, dict] = {}
    for f in cfg.graph_accounts:
        path = Path(f)
        try:
            data = read_norm(path)
        except OSError as e:
            errs.append(f"연동 계정 파일을 읽지 못함({path.name}): {type(e).__name__}")
            continue
        sources.append({"name": src_name(path, root), "sha256": sha(data)})
        for rows in read_account_consts(path, data).values():
            for row in rows:
                if len(row) == 4 and isinstance(row[3], int):  # (계정ID, 발급하는 쪽(받음), 입력하는 쪽(보냄), 포트)
                    acct, to, frm = row[0], row[1], row[2]
                    ifs: list[str] = []
                elif len(row) == 6:  # (상대 시스템, 방향, 계정, 허용 인터페이스, 상대주소, 키 묶음) — 허브 쪽 목록
                    acct, ifs = row[2], [x.strip() for x in str(row[3]).split(",") if x.strip()]
                    if owner is None:
                        errs.append("보충 정의(peer)에 seed_owner가 없어 허브 쪽 계정의 방향을 정할 수 없다")
                        continue
                    frm, to = (owner, row[0]) if row[1] == "보냄" else (row[0], owner)
                else:
                    continue
                cur = found.get(acct)
                if cur is None or (ifs and not cur["ifs"]):
                    found[acct] = {"from": frm, "to": to, "ifs": ifs}
    out = []
    for acct, v in sorted(found.items()):
        a, b = peers.get(v["from"], v["from"]), peers.get(v["to"], v["to"])
        if a in nodes and b in nodes and a != b:
            out.append({"type": "연동", "from": a, "to": b, "account": acct, "ifs": v["ifs"], "basis": "정의"})
        else:
            notes.append(f"연동 {acct}: 양 끝({v['from']}→{v['to']})이 그래프의 업무 시스템에 없어 건너뜀")
    return out


def _check_values(nodes: dict[str, dict], edges: list[dict]) -> list[str]:
    """운영 칸 규칙과 자유글 의심 사전. 어긋나면 판을 만들지 않는다."""
    problems: list[str] = []
    ids = set(nodes)
    for e in edges:  # 엣지의 양 끝은 있는 노드여야 한다
        for end in ([e["from"]] if isinstance(e.get("from"), str) else e.get("from", [])) + ([e["to"]] if isinstance(e.get("to"), str) else []):
            if end not in ids:
                problems.append(f"엣지({e['type']} {e.get('id') or e.get('account') or ''})의 끝 {end}이 노드에 없다")

    def walk(path: str, key: str, v: Any) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{path}.{k}", k, x)
        elif isinstance(v, list):
            for x in v:
                walk(path, key, x)
        elif isinstance(v, str):
            if key in FREE_KEYS:
                low = v.lower()
                if any(w.lower() in low for w in SUSPECT_WORDS) or _URL.search(v) or _EMAIL.search(v):
                    problems.append(f"{path}: 자유글에 주입 의심 낱말이나 주소가 있다")
            elif not OPS_WORD.fullmatch(v):
                problems.append(f"{path}: 운영 칸 규칙에 맞지 않는 값 {v[:30]!r}")

    for n in nodes.values():
        walk(f"노드 {n['id']}", "", n)
    for e in edges:
        walk(f"엣지 {e['type']} {e.get('id') or e.get('account') or e.get('from', '')}", "", e)
    return problems


# ---------------------------------------------------------------- 보내기(IF-AI-29)

@dataclass
class GraphReport:
    processed: int = 0
    skipped: int = 0  # 같은 해시의 판이 이미 있다
    status: str = ""  # 허브가 돌려준 판의 상태(대기 등)
    active_hash: str = ""
    rejected: bool = False  # 업무 거절(4xx): 다시 보내도 같다
    retry_later: bool = False  # 5xx·연결 오류
    error: str | None = None


def verify_doc(doc: dict) -> None:
    """보내기 전에 판 파일이 손으로 고쳐지지 않았는지(해시) 본다."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise GraphError("판 파일이 아니거나 모르는 schema다")
    if doc.get("graph_hash") != graph_hash(doc):
        raise GraphError("판의 graph_hash가 내용과 맞지 않는다(파일을 고쳤다면 `graph build`로 다시 만든다)")


def send_graph(cfg: Config, doc: dict, client: IfClient | None = None) -> GraphReport:
    """판 하나를 `POST /if/v1/hub/ops/graph`로 보낸다(본문은 4.4절 문서 그대로). 서명·재시도 구분은 다른 IF와 같다."""
    verify_doc(doc)
    client = client or load_client(cfg)
    r = client.request("POST", GRAPH_PATH, payload=doc)
    rep = GraphReport()
    if r.ok:
        body = r.body if isinstance(r.body, dict) else {}
        rep.processed, rep.skipped = int(body.get("processed") or 0), int(body.get("skipped") or 0)
        rep.status, rep.active_hash = str(body.get("status") or ""), str(body.get("active_hash") or "")
    elif r.retryable or r.status == 429:
        rep.retry_later, rep.error = True, f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
    else:
        rep.rejected, rep.error = True, failure_note(r, f"HTTP {r.status}") + ((" " + (r.text or "")[:200]) if r.text else "")
    return rep
