"""참조문서 고르기(03-09, 5.9절)와 문서연동맵(03-07, 5.7절).

두 처리 모두 **각 문서마다 `ap_can_view`를 따로 거친다.** 참조·연동맵으로 이어졌다고 열람 권한이 넘어가지 않는다(8.4절 "참조·연동맵으로 권한 넓히기"):
볼 수 없는 문서는 양식 이름표와 관계 종류만 보이는 잠금 상자("열람 권한 없는 문서")이고 결재 문서 ID·제목·번호·상태는 내지 않는다.
ERP 회차 관계는 저장하지 않고 열 때 04 `ex_rounds_of(doc_seq)`로 읽는다(5.7절 ④). ERP 쪽의 다음 문서는 그룹웨어가 알지 못한다(5.7절 ③).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.errors import Invalid

from gw.core import emp_of_user, env_int

from . import hooks
from .boxes import BOXES, Entry, _entries, _filter, _page_sizes, _row
from .models import ApDoc, ApDocRel
from .util import C, ST_DRAFT, N, S, today
from .view import _judge, require_view

LOCK_TEXT = "열람 권한 없는 문서"
REF_LOCK_TEXT = "참조문서 (열람 권한 없음)"
MAX_REFS = 10


def _viewable(s: Session, doc: ApDoc, emp: str | None, day: date) -> bool:
    return bool(_judge(s, doc, emp, day)["ok"])


def refs_of_doc(s: Session, doc: ApDoc, emp: str, day: date) -> list[dict]:
    """03-04 `상신내용` 아래·03-03의 참조문서 목록(5.9절 ②). 볼 수 있는 것만 문서 정보, 나머지는 `참조문서 (열람 권한 없음)`과 양식 이름표."""
    kind = C("3509", "참조문서", s)
    out = []
    for rel in s.scalars(select(ApDocRel).where(ApDocRel.from_doc_seq == doc.doc_seq, ApDocRel.rel_kind == kind).order_by(ApDocRel.rel_seq)):
        t = s.get(ApDoc, rel.to_doc_seq)
        if t is None:
            continue
        if _viewable(s, t, emp, day):
            out.append({"viewable": True, "doc_id": t.doc_id, "form_name": t.form_name, "title": t.title, "status": N(t.status, s),
                        "doc_no": t.doc_no})
        else:
            out.append({"viewable": False, "label": REF_LOCK_TEXT, "form_name": t.form_name})
    return out


def ap_ref_candidates(user_seq: int, box: str = "완료상신", q: str | None = None, form_seq: int | None = None, period: Any = None,
                      page: int = 1, size: int | None = None, *, session: Session | None = None) -> dict:
    """03-09 후보. 내 결재함의 함(`임시저장` 뺀 열 개, 기본 `완료상신`)에서 **지금 내가 볼 수 있는 문서만**(7.6절) 나온다. 임시저장 문서는 참조할 수 없다.
    거르기: 양식(`form_seq`), 기간, 검색(제목·문서번호·결재 문서 ID, 두 글자 이상). `{box, total, page, size, pages, items}`(줄 모양은 `ap_box_list`).
    새 문서에 참조문서로 이어도 새 문서를 보는 사람에게 열람 권한이 생기지 않는다(8.4절)."""
    s = S(session)
    if box == "임시저장" or box not in BOXES:
        raise Invalid("참조문서는 임시저장을 뺀 결재함에서 고릅니다.")
    emp, day = emp_of_user(user_seq, session=s), today()
    if emp is None:
        return {"box": box, "total": 0, "page": 1, "size": 15, "pages": 1, "items": []}
    es = _entries(s, emp, box, day)
    qq = (q or "").strip().lower()
    if qq and len(qq) < 2:
        raise Invalid("검색어는 두 글자 이상 입력하십시오.")
    es = _filter(s, es, user_seq, box, period, None, None, form_seq, day)
    if qq:
        es = [e for e in es if any(qq in (h or "").lower() for h in (e.doc.title, e.doc.doc_no, e.doc.doc_id))]
    st_draft = C("3501", ST_DRAFT, s)
    es = [e for e in es if e.doc.status != st_draft and e.doc.doc_id and _viewable(s, e.doc, emp, day)]
    sizes = _page_sizes(s)
    size = max(1, min(int(size or sizes[0]), 200))
    page = max(1, int(page or 1))
    cleared: dict = {}
    depts: dict = {}
    items = [_row(s, e, emp, cleared, depts, day) for e in es[(page - 1) * size: page * size]]
    return {"box": box, "total": len(es), "page": page, "size": size, "pages": max(1, -(-len(es) // size)), "items": items}


# ---------------------------------------------------------------- 03-07 문서연동맵


def _neighbors(s: Session, d: ApDoc) -> list[tuple[ApDoc, str, int, int]]:
    """`(이웃 문서, 관계 종류, 화살표 시작 doc_seq, 화살표 끝 doc_seq)`. 참조문서는 참조한 쪽 → 참조된 쪽, 복사원본은 원본 → 사본,
    ERP 회차는 회차 n → n+1."""
    out: list[tuple[ApDoc, str, int, int]] = []
    ref, cp = C("3509", "참조문서", s), C("3509", "복사원본", s)
    for rel in s.scalars(select(ApDocRel).where(or_(ApDocRel.from_doc_seq == d.doc_seq, ApDocRel.to_doc_seq == d.doc_seq))
                         .order_by(ApDocRel.rel_seq)):
        other_seq = rel.to_doc_seq if rel.from_doc_seq == d.doc_seq else rel.from_doc_seq
        o = s.get(ApDoc, other_seq)
        if o is None:
            continue
        if rel.rel_kind == ref:
            out.append((o, "참조문서", rel.from_doc_seq, rel.to_doc_seq))
        elif rel.rel_kind == cp:  # from = 사본, to = 원본 → 선은 원본에서 사본으로
            out.append((o, "복사원본", rel.to_doc_seq, rel.from_doc_seq))
    if N(d.origin_kind, s) == "연동":
        rounds = sorted(hooks.call_ex("ex_rounds_of", d.doc_seq) or [], key=lambda r: r.get("appr_round") or 0)
        for a, b in zip(rounds, rounds[1:]):
            if d.doc_seq not in (a.get("doc_seq"), b.get("doc_seq")):
                continue
            other = b if a.get("doc_seq") == d.doc_seq else a
            o = s.get(ApDoc, other.get("doc_seq")) if other.get("doc_seq") else None
            if o is not None:
                out.append((o, "ERP 회차", a["doc_seq"], b["doc_seq"]))
    return out


def _erp_box(s: Session, d: ApDoc) -> dict | None:
    """연동 문서 오른쪽의 회색 ERP 상자(누를 수 없다). 04가 IF-GW-04로 받은 값(확정 결과·전표번호·확정취소)만."""
    if N(d.origin_kind, s) != "연동":
        return None
    src = hooks.call_ex("ex_source_of", d.doc_seq)
    res = hooks.call_ex("ex_result_of", d.doc_seq) or []
    last = res[-1] if res else None
    cancel = next((r for r in reversed(res) if r.get("kind") == "확정취소"), None)
    if src is None and not res:
        return {"doc_kind_name": None, "erp_doc_no": None, "result": None, "slip_no": None, "replied_at": None, "canceled": None}
    return {"doc_kind_name": (src or {}).get("doc_kind_name"), "erp_doc_no": (src or {}).get("erp_doc_no"),
            "appr_round": (src or {}).get("appr_round"), "result": last.get("kind") if last else None,
            "slip_no": (last or {}).get("slip_no"), "replied_at": (last or {}).get("replied_at"),
            "canceled": ({"at": cancel.get("canceled_at"), "by": cancel.get("canceled_by_name")} if cancel else None)}


def _node(s: Session, d: ApDoc, level: int, key: str, self_seq: int) -> dict:
    done = d.status == C("3501", "완료", s)
    return {"key": key, "locked": False, "level": level, "doc_id": d.doc_id, "form_name": d.form_name, "title": d.title,
            "doc_no": d.doc_no, "doc_no_label": d.doc_no or "미부여", "status": N(d.status, s), "badge": N(d.badge, s),
            "submitted_at": d.submitted_at, "ended_at": d.ended_at, "done_at": d.ended_at if done else None,
            "is_self": d.doc_seq == self_seq, "erp": _erp_box(s, d)}


def ap_doc_map(doc_id: str, user_seq: int, depth: int | None = None, *, session: Session | None = None) -> dict:
    """03-07 문서연동맵. 그 문서를 **볼 수 있는 사람만** 연다(아니면 `NotFound`). 관계: 참조문서(참조한 쪽 → 참조된 쪽)·복사원본(원본 → 사본)·ERP 회차(회차 n → n+1).
    `ap.map_depth`(2)번 건너뛴 문서까지. 이어진 문서 중 보는 사람이 볼 수 없는 문서는 잠금 상자(`locked`, 양식 이름표 없음 — 관계 종류만)이고, **잠금 상자 너머는
    따라가지 않는다**(관계를 따라 열람 권한이 넘어가지 않는다). 남의 임시저장 문서는 있는지도 알리지 않는다.

    `{doc_id, depth, nodes[{key, locked, level, doc_id, form_name, title, doc_no, doc_no_label, status, badge, ended_at, is_self, erp}],
    edges[{from, to, kind, label}], items[{relation, level, form_name, doc_id, doc_no, title, status, ended_at}]}`. `key`는 보이는 문서는 결재 문서 ID,
    잠금 상자는 `locked-N`(내부 키를 내지 않는다)."""
    s = S(session)
    doc, emp, _r = require_view(s, doc_id, user_seq)
    day = today()
    depth = depth if depth is not None else env_int("ap.map_depth", 2, session=s)
    keys: dict[int, str] = {doc.doc_seq: doc.doc_id or str(doc.doc_seq)}
    nodes: dict[int, dict] = {doc.doc_seq: _node(s, doc, 0, keys[doc.doc_seq], doc.doc_seq)}
    reached_by: dict[int, str] = {}
    edges: list[tuple[int, int, str]] = []
    seen_edges: set[tuple[int, int, str]] = set()
    n_lock = 0
    frontier = [doc]
    for lvl in range(1, depth + 1):
        nxt: list[ApDoc] = []
        for d in frontier:
            for o, kind, a, b in _neighbors(s, d):
                if o.doc_seq not in nodes:
                    if _viewable(s, o, emp, day):
                        keys[o.doc_seq] = o.doc_id or str(o.doc_seq)
                        nodes[o.doc_seq] = _node(s, o, lvl, keys[o.doc_seq], doc.doc_seq)
                        nxt.append(o)
                    elif o.status == C("3501", ST_DRAFT, s):
                        continue  # 남의 임시저장 문서는 잠금 상자로도 내지 않는다
                    else:
                        n_lock += 1
                        keys[o.doc_seq] = f"locked-{n_lock}"
                        nodes[o.doc_seq] = {"key": keys[o.doc_seq], "locked": True, "level": lvl, "label": LOCK_TEXT}
                    reached_by[o.doc_seq] = kind
                e = (a, b, kind)
                if e not in seen_edges and a in nodes and b in nodes:
                    seen_edges.add(e)
                    edges.append(e)
        frontier = nxt
    rounds = {}
    out_edges = []
    for a, b, kind in edges:
        label = None
        if kind == "ERP 회차":
            ra = {x["doc_seq"]: x.get("appr_round") for x in (hooks.call_ex("ex_rounds_of", doc.doc_seq) or [])}
            label = f"회차 {ra.get(a)} → {ra.get(b)}" if ra.get(a) and ra.get(b) else "회차"
        out_edges.append({"from": keys[a], "to": keys[b], "kind": kind, "label": label})
    items = []
    for seq, n in sorted(nodes.items(), key=lambda kv: (kv[1]["level"], kv[0])):
        if seq == doc.doc_seq:
            continue
        if n["locked"]:
            items.append({"relation": reached_by.get(seq), "level": n["level"], "locked": True, "label": LOCK_TEXT})
        else:
            items.append({"relation": reached_by.get(seq), "level": n["level"], "locked": False, "form_name": n["form_name"],
                          "doc_id": n["doc_id"], "doc_no": n["doc_no"], "title": n["title"], "status": n["status"],
                          "ended_at": n["ended_at"]})
    return {"doc_id": doc.doc_id, "depth": depth, "nodes": list(nodes.values()), "edges": out_edges, "items": items}
