"""시스템 그래프의 판: 검사·해시·보관·적용·차이 (AI 10 4.4·5.2·5.3절).

판 하나는 JSON 문서 하나다(4.4절). 허브는 받은 문서를 **그대로 믿지 않고** 모양·크기·칸 규칙·엣지 양끝을 확인하고,
`graph_hash`를 직접 다시 계산해 견준다. 받은 판은 `대기`이고, 사람이 차이를 보고 적용해야 조회 도구가 쓴다.

정규 JSON(해시를 재는 글): 문서에서 `generated_at`과 `graph_hash`를 뺀 나머지를 키 정렬, 구분자 `(",", ":")`, `ensure_ascii=False`로 직렬화한
UTF-8의 SHA-256. 해시가 자기 자신을 품을 수 없으므로 `graph_hash`도 뺀다(설계서 문구는 `generated_at`만 적었다).

칸 규칙: 이름·낱말 칸은 운영 칸 규칙(`^[\\w가-힣.:/@\\-]{1,100}$`, AI 06 2절)에 맞는 값만 받는다. 예외는 둘이다: 흐름의 사유 `why`(자유글,
300자 이내)와 평소 프로세스의 명령줄 `args`(`-lk -p <포트> -e /respond`처럼 공백·`<>=,`가 든다. 그 글자만 더 받고 100자 이내, 의심 낱말·주소 꼴은 거절).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.integration.ai_read import parse_time
from plant_common.security import Cipher
from plant_common.system import cfg

from ..tl.route import is_suspect
from .models import ST_ACTIVE, ST_PAST, ST_PENDING, SgGraph

SCHEMA = 1
MAX_BYTES, MAX_NODES, MAX_EDGES = 1_048_576, 500, 5000
MAX_WHY, MAX_SOURCES, MAX_LIST = 300, 20, 200
OP_WORD = re.compile(r"[\w가-힣.:/@\-]{1,100}")
ARGS_WORD = re.compile(r"[\w가-힣.:/@\-<>=, ]{1,100}")
HEX64 = re.compile(r"[0-9a-f]{64}")
BASIS = ("정의", "수집설정", "계산", "보충")
RECORD_KINDS = ("통신", "로그인", "로그", "변경", "프로세스", "반출")
COLLECT_STATES = ("수집", "수집안함", "차단만", "해당없음")
PROTOS = ("tcp", "udp")
TOP_KEYS = ("schema", "demo", "generated_at", "graph_hash", "sources", "nodes", "edges")

# 노드 종류 → (필수 칸, 고를 수 있는 칸). 모든 노드에 id·type·name·basis가 있다
NODE_TYPES = {
    "구역": (("cidr",), ("outside",)),
    "서버": ((), ("zone", "addr", "kind", "ports", "stand_in", "baseline")),  # fw처럼 구역·주소가 없는 서버도 있다
    "서비스": (("host",), ("port",)),
    "업무시스템": ((), ("host", "port", "health", "check_id")),
    "저장소": ((), ("aliases", "single", "matched_on")),
}
# 엣지 종류 → (필수 칸, 고를 수 있는 칸). 모든 엣지에 type·basis가 있다
EDGE_TYPES = {
    "속함": (("from", "to"), ()),
    "돈다": (("from", "to"), ("port",)),
    "허용": (("id", "from", "to", "ports", "proto"), ("why",)),
    "수집": (("from", "kind", "state"), ("method", "configs")),
    "맡음": (("from", "to", "config"), ("changes_in",)),
    "연동": (("from", "to", "account"), ("ifs",)),
    "통제": (("from", "code"), ()),
}


# ---------------------------------------------------------------- 해시


def canonical(doc: dict) -> str:
    return json.dumps({k: v for k, v in doc.items() if k not in ("generated_at", "graph_hash")}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)


def compute_hash(doc: dict) -> str:
    return hashlib.sha256(canonical(doc).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 검사 (5.2절)


def _bad(path: str, why: str) -> Invalid:
    return Invalid(f"{path}: {why}", code="invalid_graph")  # 값을 되돌려 쓰지 않는다


def _word(v: Any, path: str) -> str:
    if not isinstance(v, str) or not OP_WORD.fullmatch(v):
        raise _bad(path, "글자·숫자·. : / @ - 만 쓰는 100자 이내 글입니다.")
    return v


def _int(v: Any, path: str, lo: int = 0, hi: int = 65535) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise _bad(path, f"{lo}~{hi} 정수입니다.")
    return v


def _bool(v: Any, path: str) -> bool:
    if not isinstance(v, bool):
        raise _bad(path, "참·거짓입니다.")
    return v


def _list(v: Any, path: str, n: int = MAX_LIST) -> list:
    if not isinstance(v, list) or len(v) > n:
        raise _bad(path, f"{n}개 이내 목록입니다.")
    return v


def _keys(d: dict, path: str, required: tuple[str, ...], optional: tuple[str, ...]) -> None:
    allowed = set(required) | set(optional)
    extra = [k for k in d if k not in allowed]
    if extra:
        raise _bad(path, f"모르는 키: {', '.join(str(k)[:30] for k in extra[:3])}")
    missing = [k for k in required if k not in d]
    if missing:
        raise _bad(path, f"없는 키: {', '.join(missing)}")


def _baseline(v: Any, path: str) -> None:
    for i, b in enumerate(_list(v, path, 20)):
        p = f"{path}[{i}]"
        if not isinstance(b, dict):
            raise _bad(p, "객체입니다.")
        _keys(b, p, ("program", "args", "count", "role", "basis"), ())
        _word(b["program"], f"{p}.program")
        a = b["args"]
        if isinstance(a, list):  # 수집기의 실제 꼴: 낱말 목록(포트 자리는 "포트")
            for j, w in enumerate(_list(a, f"{p}.args", 30)):
                _word(w, f"{p}.args[{j}]")
        elif not isinstance(a, str) or not ARGS_WORD.fullmatch(a) or is_suspect(a):
            raise _bad(f"{p}.args", "낱말 목록이거나 명령줄 꼴이어야 합니다(글자·숫자·공백·. : / @ - < > = , 100자 이내, 주소·지시문 꼴 금지).")
        _int(b["count"], f"{p}.count", 0, 1000)
        _word(b["role"], f"{p}.role")
        if b["basis"] not in BASIS:
            raise _bad(f"{p}.basis", f"{'·'.join(BASIS)} 중 하나입니다.")


NODE_CHECKS = {
    "cidr": lambda v, p: _word(v, p), "outside": _bool, "addr": lambda v, p: _word(v, p), "kind": lambda v, p: _word(v, p),
    "ports": lambda v, p: [_int(x, f"{p}[]") for x in _list(v, p, 100)], "stand_in": _bool, "baseline": _baseline,
    "host": lambda v, p: _word(v, p), "health": lambda v, p: _word(v, p), "port": lambda v, p: _int(v, p), "check_id": lambda v, p: _word(v, p),
    "aliases": lambda v, p: [_word(x, f"{p}[]") for x in _list(v, p, 20)], "single": _bool,
    "matched_on": lambda v, p: [_word(x, f"{p}[]") for x in _list(v, p, 20)], "zone": lambda v, p: _word(v, p),
}


def _ends(v: Any, path: str, *, many: bool) -> list[str]:
    """엣지의 끝: 노드 ID 하나, 또는(허용 흐름은) 노드 ID 목록."""
    if isinstance(v, str):
        return [_word(v, path)]
    if many and isinstance(v, list) and v:
        return [_word(x, f"{path}[]") for x in _list(v, path, 100)]
    raise _bad(path, "노드 ID" + (" 또는 목록" if many else "") + "입니다.")


def validate(payload: Any) -> dict:
    """모양·크기·칸 규칙·엣지 양끝을 본다(5.2절 표). 틀리면 422 `invalid_graph`. 해시는 `check_hash`가 따로 본다."""
    if not isinstance(payload, dict):
        raise _bad("본문", "JSON 객체입니다.")
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise Invalid("판이 너무 큽니다(1MiB 이하).", code="invalid_graph")
    extra = [k for k in payload if k not in TOP_KEYS]
    if extra:
        raise _bad("본문", f"모르는 키: {', '.join(str(k)[:30] for k in extra[:3])}")
    missing = [k for k in TOP_KEYS if k not in payload]
    if missing:
        raise _bad("본문", f"없는 키: {', '.join(missing)}")
    if payload["schema"] != SCHEMA or isinstance(payload["schema"], bool):
        raise _bad("schema", f"아는 값은 {SCHEMA}입니다.")
    _bool(payload["demo"], "demo")
    if not isinstance(payload["generated_at"], str):
        raise _bad("generated_at", "ISO 시각입니다.")
    parse_time(payload["generated_at"], "generated_at")
    if not isinstance(payload["graph_hash"], str) or not HEX64.fullmatch(payload["graph_hash"]):
        raise _bad("graph_hash", "소문자 16진 64자리입니다.")
    for i, src in enumerate(_list(payload["sources"], "sources", MAX_SOURCES)):
        if not isinstance(src, dict):
            raise _bad(f"sources[{i}]", "객체입니다.")
        _keys(src, f"sources[{i}]", ("name", "sha256"), ())
        _word(src["name"], f"sources[{i}].name")
        if not isinstance(src["sha256"], str) or not HEX64.fullmatch(src["sha256"]):
            raise _bad(f"sources[{i}].sha256", "소문자 16진 64자리입니다.")
    nodes, edges = payload["nodes"], payload["edges"]
    if not isinstance(nodes, list) or len(nodes) > MAX_NODES:
        raise Invalid(f"nodes는 {MAX_NODES}개 이내 목록입니다.", code="invalid_graph")
    if not isinstance(edges, list) or len(edges) > MAX_EDGES:
        raise Invalid(f"edges는 {MAX_EDGES}개 이내 목록입니다.", code="invalid_graph")
    ids: dict[str, str] = {}
    for i, n in enumerate(nodes):
        p = f"nodes[{i}]"
        if not isinstance(n, dict):
            raise _bad(p, "객체입니다.")
        t = n.get("type")
        if t not in NODE_TYPES:
            raise _bad(f"{p}.type", f"{'·'.join(NODE_TYPES)} 중 하나입니다.")
        req, opt = NODE_TYPES[t]
        _keys(n, p, ("id", "type", "name", "basis", *req), opt)
        nid = _word(n["id"], f"{p}.id")
        if nid in ids:
            raise _bad(f"{p}.id", "겹칩니다.")
        ids[nid] = t
        _word(n["name"], f"{p}.name")
        if n["basis"] not in BASIS:
            raise _bad(f"{p}.basis", f"{'·'.join(BASIS)} 중 하나입니다.")
        for k, v in n.items():
            if k in NODE_CHECKS:
                NODE_CHECKS[k](v, f"{p}.{k}")
    for i, n in enumerate(nodes):  # 노드가 가리키는 노드
        for k in ("zone", "host"):
            if k in n:
                pre = "zone:" if k == "zone" else "host:"
                ref = n[k] if ":" in n[k] else pre + n[k]
                if ref not in ids:
                    raise _bad(f"nodes[{i}].{k}", "그런 노드가 없습니다.")
    for i, e in enumerate(edges):
        p = f"edges[{i}]"
        if not isinstance(e, dict):
            raise _bad(p, "객체입니다.")
        t = e.get("type")
        if t not in EDGE_TYPES:
            raise _bad(f"{p}.type", f"{'·'.join(EDGE_TYPES)} 중 하나입니다.")
        req, opt = EDGE_TYPES[t]
        _keys(e, p, ("type", "basis", *req), opt)
        if e["basis"] not in BASIS:
            raise _bad(f"{p}.basis", f"{'·'.join(BASIS)} 중 하나입니다.")
        for end in ("from", "to"):
            if end in e:
                for nid in _ends(e[end], f"{p}.{end}", many=t == "허용"):
                    if nid not in ids:
                        raise _bad(f"{p}.{end}", "양 끝은 판 안에 있는 노드여야 합니다.")
        if "id" in e:
            _word(e["id"], f"{p}.id")
        if "ports" in e:
            if not _list(e["ports"], f"{p}.ports", 100):
                raise _bad(f"{p}.ports", "비어 있습니다.")
            for x in e["ports"]:
                _int(x, f"{p}.ports[]")
        if "proto" in e:
            if not _list(e["proto"], f"{p}.proto", 2) or any(x not in PROTOS for x in e["proto"]):
                raise _bad(f"{p}.proto", "tcp·udp의 목록입니다.")
        if "port" in e:
            _int(e["port"], f"{p}.port")
        if "why" in e and (not isinstance(e["why"], str) or not 1 <= len(e["why"]) <= MAX_WHY):
            raise _bad(f"{p}.why", f"1~{MAX_WHY}자 글입니다.")
        if "kind" in e and e["kind"] not in RECORD_KINDS:
            raise _bad(f"{p}.kind", f"{'·'.join(RECORD_KINDS)} 중 하나입니다.")
        if "state" in e and e["state"] not in COLLECT_STATES:
            raise _bad(f"{p}.state", f"{'·'.join(COLLECT_STATES)} 중 하나입니다.")
        for k in ("method", "config", "account", "code", "configs"):
            if k in e:
                for w in (e[k] if isinstance(e[k], list) else [e[k]]):
                    _word(w, f"{p}.{k}")
        if "ifs" in e:
            for x in _list(e["ifs"], f"{p}.ifs", 100):
                _word(x, f"{p}.ifs[]")
        if "changes_in" in e:
            ci = e["changes_in"]
            if not isinstance(ci, dict):
                raise _bad(f"{p}.changes_in", "객체입니다.")
            _keys(ci, f"{p}.changes_in", ("tool",), ("host", "service"))
            for k, v in ci.items():
                _word(v, f"{p}.changes_in.{k}")
    return payload


def check_hash(doc: dict) -> None:
    if compute_hash(doc) != doc["graph_hash"]:
        raise Invalid("graph_hash가 본문과 맞지 않습니다(generated_at·graph_hash를 뺀 정규 JSON의 SHA-256을 다시 계산한 값과 다릅니다).",
                      code="hash_mismatch")


# ---------------------------------------------------------------- 보관


def _cipher() -> Cipher:
    return Cipher(cfg().enc_key)


def seal(nodes: list, edges: list) -> str:
    return _cipher().encrypt(json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False).encode("utf-8")).decode("ascii")


def store(s: Session, doc: dict, account_id: str | None) -> SgGraph:
    row = SgGraph(graph_hash=doc["graph_hash"], schema_ver=doc["schema"], generated_at=parse_time(doc["generated_at"], "generated_at"),
                  received_at=clock.now(), demo=doc["demo"], sources=json.dumps(doc["sources"], ensure_ascii=False),
                  node_count=len(doc["nodes"]), edge_count=len(doc["edges"]), body_enc=seal(doc["nodes"], doc["edges"]),
                  status=ST_PENDING, account_id=account_id)
    s.add(row)
    s.flush()
    return row


def by_hash(s: Session, graph_hash: str) -> SgGraph | None:
    return s.scalars(select(SgGraph).where(SgGraph.graph_hash == graph_hash)).first()


def by_prefix(s: Session, prefix: str) -> SgGraph:
    p = (prefix or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{12,64}", p):
        raise Invalid("해시 앞 12자 이상(소문자 16진)을 주십시오.", code="invalid_args")
    rows = [r for r in s.scalars(select(SgGraph).where(SgGraph.graph_hash.like(p + "%")))]
    if not rows:
        raise NotFound("그 해시의 판이 없습니다.")
    if len(rows) > 1:
        raise Conflict("앞부분이 같은 판이 여럿입니다. 더 길게 주십시오.", code="ambiguous")
    return rows[0]


def active(s: Session) -> SgGraph | None:
    return s.scalars(select(SgGraph).where(SgGraph.status == ST_ACTIVE).order_by(SgGraph.graph_seq.desc())).first()


def pending(s: Session) -> list[SgGraph]:
    return list(s.scalars(select(SgGraph).where(SgGraph.status == ST_PENDING).order_by(SgGraph.graph_seq.desc())))


# ---------------------------------------------------------------- 읽는 모양


@dataclass
class Graph:
    """푼 판: 조회 도구가 쓴다. 노드는 ID로, 서버·업무시스템·구역은 이름·주소로 찾는다."""

    row_hash: str
    nodes: dict[str, dict]
    edges: list[dict]
    by_key: dict[str, list[dict]] = field(default_factory=dict)
    flows: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        for n in self.nodes.values():  # 서비스의 `host`는 서버 이름일 수도 있다
            h = n.get("host")
            if isinstance(h, str) and ":" not in h:
                n["host"] = "host:" + h
        for n in self.nodes.values():
            if n["type"] in ("서버", "업무시스템", "구역", "서비스"):
                for k in (n["name"], n.get("addr")):
                    if k:
                        self.by_key.setdefault(k.lower(), []).append(n)
        for e in self.edges:
            if e["type"] == "허용":
                self.flows.append({**e, "from": _as_list(e["from"]), "to": _as_list(e["to"])})

    # ---- 노드 찾기
    def resolve(self, text: str) -> dict | None:
        """이름·주소, 또는 경보에 적힌 `이름(주소)` 꼴. 서버 → 업무시스템 → 구역 → 서비스 순으로 본다."""
        t = (text or "").strip()
        cands = [t]
        m = re.fullmatch(r"(.+?)\s*\((.+?)\)", t)
        if m:
            cands = [m.group(1).strip(), m.group(2).strip(), t]
        for c in cands:
            hits = self.by_key.get(c.lower(), [])
            for typ in ("서버", "업무시스템", "구역", "서비스"):
                for n in hits:
                    if n["type"] == typ:
                        return n
        return None

    def zone_of(self, n: dict) -> str | None:
        if n["type"] == "구역":
            return n["id"]
        if n["type"] == "서버":
            z = n.get("zone")
            if not z:  # 구역이 없는 서버(fw)는 속함 엣지가 있으면 그것을 따른다
                z = next((e["to"] for e in self.edges if e["type"] == "속함" and e["from"] == n["id"]), None)
            return None if not z else (z if z.startswith("zone:") else "zone:" + z)
        host = n.get("host")
        if host and host in self.nodes:
            return self.zone_of(self.nodes[host])
        for e in self.edges:  # 돈다 엣지로 도는 서버를 찾는다
            if e["type"] == "돈다" and e["from"] == n["id"] and e["to"] in self.nodes:
                return self.zone_of(self.nodes[e["to"]])
        return None

    def label(self, nid: str) -> str:
        n = self.nodes.get(nid)
        return n["name"] if n else nid

    def covers(self, ends: list[str], n: dict) -> bool:
        """허용 흐름의 끝(노드 ID 목록)이 이 노드에 닿는가: 노드 자신이거나, 노드가 속한 구역이 끝에 든 경우."""
        if n["id"] in ends:
            return True
        z = self.zone_of(n)
        if n["type"] == "구역":
            return any(self.nodes.get(i, {}).get("type") == "서버" and self.zone_of(self.nodes[i]) == z for i in ends)
        return z in ends

    # ---- 서버에 딸린 것
    def hosted(self, host: dict) -> list[dict]:
        """이 서버에서 도는 서비스·업무 시스템."""
        out = [self.nodes[e["from"]] for e in self.edges if e["type"] == "돈다" and e["to"] == host["id"] and e["from"] in self.nodes]
        out += [n for n in self.nodes.values() if n["type"] in ("서비스", "업무시스템") and n.get("host") == host["id"] and n not in out]
        return out

    def collect_edges(self, n: dict) -> list[dict]:
        ids = {n["id"], *(x["id"] for x in self.hosted(n))} if n["type"] == "서버" else {n["id"]}
        return [e for e in self.edges if e["type"] == "수집" and e["from"] in ids]

    def global_comm(self) -> str | None:
        """통신 기록은 방화벽이 한 곳에서 모은다(수집 엣지의 통신 칸이 서버마다 따로 없을 때 쓰는 값)."""
        states = {e["state"] for e in self.edges if e["type"] == "수집" and e["kind"] == "통신"}
        return "차단만" if "차단만" in states else (sorted(states)[0] if states else None)

    def collect_states(self, n: dict) -> tuple[dict[str, str], bool]:
        mine = self.collect_edges(n)
        rank = {"수집": 3, "차단만": 2, "수집안함": 1, "해당없음": 0}
        got: dict[str, str] = {}
        for e in mine:
            if rank[e["state"]] >= rank.get(got.get(e["kind"], ""), -1):
                got[e["kind"]] = e["state"]
        any_collected = any(e["state"] == "수집" and e["kind"] != "통신" for e in mine)
        out = {}
        for k in RECORD_KINDS:
            if k in got:
                out[k] = got[k]
            elif k == "통신" and self.global_comm():
                out[k] = self.global_comm()
            elif k == "반출":
                out[k] = "해당없음"
            else:
                out[k] = "수집안함"
        return out, any_collected

    def flow_ids(self, n: dict) -> tuple[list[str], list[str]]:
        inbound = [f["id"] for f in self.flows if self.covers(f["to"], n)]
        outbound = [f["id"] for f in self.flows if self.covers(f["from"], n)]
        return inbound, outbound


def _as_list(v: Any) -> list[str]:
    return [v] if isinstance(v, str) else list(v)


_CACHE: OrderedDict[str, Graph] = OrderedDict()


def open_graph(row: SgGraph) -> Graph:
    g = _CACHE.get(row.graph_hash)
    if g is not None:
        _CACHE.move_to_end(row.graph_hash)
        return g
    body = json.loads(_cipher().decrypt(row.body_enc.encode("ascii")).decode("utf-8"))
    g = Graph(row.graph_hash, {n["id"]: n for n in body["nodes"]}, body["edges"])
    _CACHE[row.graph_hash] = g
    while len(_CACHE) > 4:
        _CACHE.popitem(last=False)
    return g


def clear_cache() -> None:
    _CACHE.clear()


# ---------------------------------------------------------------- 차이 (적용 전에 사람이 본다)


def edge_key(e: dict) -> str:
    ends = lambda v: "|".join(sorted(_as_list(v))) if v is not None else ""  # noqa: E731
    parts = [e["type"], e.get("id", ""), ends(e.get("from")), ends(e.get("to")), e.get("kind", ""), e.get("code", ""),
             e.get("config", ""), str(e.get("port", "")), e.get("account", "")]
    return "/".join(parts)


def diff(old: Graph | None, new: Graph) -> dict:
    """앞 판(없으면 빈 판)과 견준 더한·뺀·바뀐 노드와 엣지. 이름 목록은 사람이 읽는 `show`용이다."""
    on = old.nodes if old else {}
    oe = {edge_key(e): e for e in old.edges} if old else {}
    ne = {edge_key(e): e for e in new.edges}
    out = {"nodes": {"added": sorted(set(new.nodes) - set(on)), "removed": sorted(set(on) - set(new.nodes)),
                     "changed": sorted(i for i in set(on) & set(new.nodes) if on[i] != new.nodes[i])},
           "edges": {"added": sorted(set(ne) - set(oe)), "removed": sorted(set(oe) - set(ne)),
                     "changed": sorted(k for k in set(oe) & set(ne) if oe[k] != ne[k])}}
    out["summary"] = {f"{kind}_{how}": len(v) for kind in ("nodes", "edges") for how, v in out[kind].items()}
    return out


def diff_text(d: dict, *, limit: int = 12) -> list[str]:
    lines = []
    for kind, title in (("nodes", "노드"), ("edges", "엣지")):
        for how, name in (("added", "더함"), ("removed", "뺌"), ("changed", "바뀜")):
            v = d[kind][how]
            if v:
                more = f" …외 {len(v) - limit}개" if len(v) > limit else ""
                lines.append(f"  {title} {name} {len(v)}: {', '.join(v[:limit])}{more}")
    return lines or ["  (앞 판과 같다)"]


# ---------------------------------------------------------------- 적용


def apply(s: Session, prefix: str, by: str) -> tuple[SgGraph, dict]:
    """`대기`(또는 되돌릴 `지난`) 판을 적용한다. 적용된 판은 늘 하나다. (적용한 판, 차이)."""
    from ..au import services as au

    row = by_prefix(s, prefix)
    if row.status == ST_ACTIVE:
        raise Conflict("이미 적용된 판입니다.", code="already_active")
    prev = active(s)
    d = diff(open_graph(prev) if prev else None, open_graph(row))
    now = clock.now()
    if prev is not None:
        prev.status, prev.past_at = ST_PAST, now
        s.flush()  # 적용은 늘 하나: 앞 판을 먼저 내린다
    row.status, row.applied_by, row.applied_at, row.past_at = ST_ACTIVE, by[:50], now, None
    row.diff = json.dumps(d["summary"], ensure_ascii=False)
    au.record("그래프적용", actor_kind=au.HUB, actor_id=by[:50], target=f"sg_graph {row.graph_hash[:12]}", result="성공",
              detail={"graph_hash": row.graph_hash, "prev_hash": prev.graph_hash if prev else None, "diff": d["summary"],
                      "demo": bool(row.demo)}, session=s)
    s.flush()
    return row, d


def purge_past(s: Session, keep_days: int) -> int:
    from sqlalchemy import delete

    cut = clock.now() - timedelta(days=keep_days)
    n = s.execute(delete(SgGraph).where(SgGraph.status == ST_PAST, SgGraph.past_at < cut)).rowcount or 0
    clear_cache()
    return n


def fmt_time(t: datetime | None) -> str | None:
    return t.strftime("%Y-%m-%dT%H:%M") if t else None
