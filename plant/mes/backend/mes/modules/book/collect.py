"""06 7.9절 자동 모으기 — 목차 항목의 수집원천마다 원천 처리를 불러 수록 항목을 만들거나 고친다. 7.10절 수록 상태 계산.

## 원천 대응 (7.9절 표) — `HANDLERS`

| 수집원천 | 부르는 처리 | 수록 항목 하나 | 같은 항목 판정 키 |
|---|---|---|---|
| 01도면 | 01 `doc_list('도면', 품목, at=데이터북 기준일)` | 도면번호·Rev 하나(묶음 = 그 개정의 묶음) | `01도면:{도면번호}` |
| 03자재목록 | 03 `mt_lineage_input` + `mt_tag_get` | 발행 때 만드는 PDF(조립 중에는 빈 묶음만 둔다) | `03자재목록:{호기번호}` |
| 03자재성적서 | 투입(취소 제외)의 식별표 → `mt_tag_get`의 출고 통지 성적서 묶음 | 출고 행 하나 | `03자재성적서:{출고번호}-{행}` |
| 03용접재료성적서 | 패스 재료 식별표 → `mt_tag_get` | 재료 출고 행 하나 | `03용접재료성적서:{출고번호}-{행}` |
| 04weldmap·04WPS·04PQR·04WPQ·04보수·04PWHT | 04 `weld_book_items(호기번호)` | 일람표의 작업지시 / WPS·Rev / PQR / WPQ / 보수 이음·차수 / PWHT 차지 | `04weldmap:{작업지시}`, `04WPS:{WPS}R{Rev}`, `04PQR:{번호}`, `04WPQ:{번호}`, `04보수:{이음}R{차수}`, `04PWHT:{차지}` |
| 05ITP·05이동표·05NDE·05공정검사·05도장검사·05수압·05부적합·05교정 | 05 `insp_book_items({unit_no})` | ITP / 이동표 / 검사번호 / 부적합 / 계측기·교정일 | `05NDE:{검사번호}`, `05수압:{검사번호}`, `05수압서명:{입회확인 검사번호}`, `05부적합:{부적합번호}`, `05교정:{계측기}@{교정일}` 등 |
| 사람·시스템생성·01표준류 | 없음(사람이 [항목 추가]로, 표지는 발행 때) | — | `MAN:{일련번호}`, `SYS:TOC:{Rev}` |

구현이 정한 것(12절): 04보수는 보수 기록 요약 PDF(`04보수:…`, 만든 파일)와 결함 제거 묶음(`04보수결함제거:…`, 있을 때)을 따로 둔다. 03자재목록은 조립 중에 빈 묶음만 만들고
발행 때 PDF를 채운다. 원천이 묶음을 못 주는 것(출력 실패·묶음 없음)은 항목을 만들지 않는다 — 목차 수록 상태가 `누락`·`판단대기`로 남아 점검이 막는다(조용히 통과시키지 않는다).
04가 일람표·PWHT 자료를 못 만든 사실(`missing`)은 `Gap`으로 점검의 첨부가져오기에 막음으로 오른다.

## 같은 항목·사라진 원천 (7.9절 규칙)

같은 판정 키가 있으면 묶음·제목·등급·파일 수만 고치고 새 항목을 만들지 않는다(`제외`한 항목은 `제외` 그대로). 앞 수집에 있었는데 이번에 없는 자동 항목은 지우지 않고
`원천없음`으로 두고(점검 경고), 다시 나타나면 `사용`으로 돌린다. 파일은 복사하지 않는다 — 수록 항목은 원본 문서의 첨부 묶음을 가리킨다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.doc_services import doc_list
from ..qi.models import QiInsp
from ..sy import services as _sy
from ..sy.attach_services import attach_list, attach_new_group, attach_put
from ..sy.models import SyAttachGroup
from ..wd.models import WdWeldmap
from . import render
from .common import get_book, hist, need_open, secs_of, uid
from .models import DbBook, DbBookItem, DbBookSec
from .scope import Scope, extra_kinds, filter_procs

log = logging.getLogger("mes.book")

NO_HANDLER_OK = ("사람", "시스템생성", "01표준류")  # 모으는 처리 없이 사람이 [항목 추가]로 넣거나 발행 때 만든다(7.9절 처리표)
KNOWN_UNHANDLED = ("시스템생성 목록",)  # 3.3절 순번 10 `함께: 시스템생성 목록`(용접사 자격 목록 PDF): 7.9절 처리표에 처리가 없어 만들지 않는다(12절). 로그만 남긴다
GENERATED_KINDS = ("시스템생성", "03자재목록")  # 발행 때 만드는 항목(7.10절)


@dataclass
class Entry:
    """원천이 준 수록 항목 후보 하나."""

    key: str
    title: str
    kind: str  # 6513 이름
    src_table: str | None = None
    src_seq: int | None = None
    src_no: str | None = None
    plan_seq: int | None = None
    item_seq: int | None = None
    group_seq: int | None = None  # 원본 문서의 첨부 묶음
    file: tuple[str, bytes] | None = None  # 이 문서가 만드는 파일(일람표·보수 기록): 이름, 바이트
    generated: bool = False  # 발행 때 파일을 채우는 항목(빈 묶음만 둔다)
    stamp: datetime | None = None  # 만든 파일의 원천이 마지막으로 바뀐 때(이보다 앞서 만든 파일이면 다시 만든다)


@dataclass
class Gap:
    """원천이 만들지 못한 것(점검의 첨부가져오기가 막음으로 보인다)."""

    kind: str
    ref: str
    reason: str


Handler = Callable[[Scope, "str | None"], "tuple[list[Entry], list[Gap]]"]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


def _nofile(kind: str, ref) -> Gap:
    """원천 행은 있는데 첨부 묶음이 없다: 말없이 건너뛰지 않고 못 만든 것으로 올린다(점검 `첨부가져오기`가 막는다, 7.9절 "사라진 원천"·12절)."""
    return Gap(kind, str(ref), "첨부 묶음 없음")


# ================================================================ 01 · 03


@handler("01도면")
def _drawings(sc: Scope, flt):
    out: dict[str, Entry] = {}
    gaps: list[Gap] = []
    for item_seq in sc.item_seqs():
        for d in doc_list("도면", item_seq, at=sc.book.base_date, session=sc.s):
            key = f"01도면:{d['doc_no']}"
            if key in out:
                continue
            if not d.get("attach_group_seq"):
                gaps.append(Gap("01도면", d["doc_no"], "도면 개정에 첨부 묶음이 없음"))
                continue
            out[key] = Entry(key, f"도면 {d['doc_no']} Rev.{d['rev_no']}", "01도면", "md_drawing_rev", d["rev_seq"], d["doc_no"], item_seq=item_seq,
                             group_seq=d["attach_group_seq"])
    return list(out.values()), gaps


@handler("03자재목록")
def _material_list(sc: Scope, flt):
    if not sc.has_material():
        return [], []
    return [Entry(f"03자재목록:{sc.unit_no}", f"자재 목록 {sc.unit_no}", "03자재목록", src_no=sc.unit_no, generated=True)], []


def _cert_entries(sc: Scope, tag_nos, kind: str, plan_of: dict | None = None):
    out: dict[str, Entry] = {}
    gaps: list[Gap] = []
    for tn in tag_nos:
        t = sc.tag(tn)
        iss = (t or {}).get("issue")
        if not t or not iss:
            gaps.append(Gap(kind, tn, "식별표의 출고 통지를 찾을 수 없음"))
            continue
        key = f"{kind}:{iss['erp_out_no']}-{iss['erp_out_serl']}"
        if key in out:
            continue
        if not iss.get("attach_group_seq"):
            gaps.append(Gap(kind, tn, "성적서 묶음이 없음"))
            continue
        label = iss.get("mill_cert_no") or t.get("mill_cert_no") or ""
        out[key] = Entry(key, f"{'자재' if kind == '03자재성적서' else '용접재료'} 성적서 {label} {t.get('item_no') or ''}".strip(), kind, "mt_issue",
                         iss["issue_seq"], f"{iss['erp_out_no']}-{iss['erp_out_serl']}", plan_seq=(plan_of or {}).get(tn),
                         item_seq=t.get("item_seq"), group_seq=iss["attach_group_seq"])
    return list(out.values()), gaps


@handler("03자재성적서")
def _mtr(sc: Scope, flt):
    plan_of = {}
    for r in sc.material_inputs:
        tn = r.get("tag_no_resolved")
        if tn:
            plan_of.setdefault(tn, next((w["plan_seq"] for w in sc.wos if w["wo_seq"] == r["wo_seq"]), None))
    tags = list(dict.fromkeys(r["tag_no_resolved"] for r in sc.material_inputs if r.get("tag_no_resolved")))
    return _cert_entries(sc, tags, "03자재성적서", plan_of)


@handler("03용접재료성적서")
def _cons_cert(sc: Scope, flt):
    return _cert_entries(sc, sc.pass_tag_nos, "03용접재료성적서")


# ================================================================ 04


def _weld_gaps(sc: Scope, *kinds: str) -> list[Gap]:
    return [Gap(m["kind"], str(m["ref"]), m["reason"]) for m in sc.weld_items.get("missing", []) if m["kind"] in kinds]


@handler("04weldmap")
def _weldmaps(sc: Scope, flt):
    out = []
    for m in sc.weld_items.get("weld_maps", []):
        f = m.get("map_file") or {}
        if not f.get("content"):
            continue  # 못 만든 일람표는 `missing`이 Gap으로 오른다
        mp = sc.s.get(WdWeldmap, m["map_seq"])
        wo = next((w for w in sc.wos if w["wo_seq"] == m.get("wo_seq")), None)
        out.append(Entry(f"04weldmap:{m['wo']}", f"이음 일람표 {m['wo']}", "04weldmap", "wd_weldmap", m["map_seq"], m["wo"],
                         plan_seq=wo["plan_seq"] if wo else None, file=(f["name"], f["content"]), stamp=mp.updated_at if mp else None))
    return out, _weld_gaps(sc, "weld_map")


@handler("04WPS")
def _wps(sc: Scope, flt):
    out = [Entry(f"04WPS:{w['wps_no']}R{w['rev']}", f"{w['wps_no']} Rev.{w['rev']}", "04WPS", "wd_wps_rev", w.get("wps_rev_seq"), w["wps_no"],
                 group_seq=w.get("bundle")) for w in sc.weld_items.get("wps", []) if w.get("bundle")]
    return out, [_nofile("04WPS", f"{w['wps_no']} Rev.{w['rev']}") for w in sc.weld_items.get("wps", []) if not w.get("bundle")]


@handler("04PQR")
def _pqr(sc: Scope, flt):
    out = [Entry(f"04PQR:{p['pqr_no']}", f"{p['pqr_no']}", "04PQR", "wd_pqr", p.get("pqr_seq"), p["pqr_no"], group_seq=p.get("bundle"))
           for p in sc.weld_items.get("pqr", []) if p.get("bundle")]
    return out, [_nofile("04PQR", p["pqr_no"]) for p in sc.weld_items.get("pqr", []) if not p.get("bundle")]


@handler("04WPQ")
def _wpq(sc: Scope, flt):
    out = [Entry(f"04WPQ:{w['wpq_no']}", f"WPQ {w['wpq_no']} {w.get('welder') or ''}".strip(), "04WPQ", "wd_wpq", None, w["wpq_no"], group_seq=w.get("bundle"))
           for w in sc.weld_items.get("wpq", []) if w.get("bundle")]
    return out, []


@handler("04보수")
def _repairs(sc: Scope, flt):
    out: list[Entry] = []
    for r in sc.weld_items.get("repairs", []):
        rec = r.get("record") or {}
        ref = f"{r['joint_no']}R{r['repair_rev']}"
        rows = [[k, rec.get(k)] for k in ("repair_rev", "ncr_no", "rework_wo_no", "status_name", "opened_at", "closed_at", "weld_done_at", "over_limit",
                                          "exc_method", "exc_depth_mm", "exc_check", "exc_judge_name", "exc_at", "pwht_reset", "cancel_reason")]
        pdf = render.render_simple(f"보수 기록 {r['joint_no']} R{r['repair_rev']}", f"데이터북 {sc.book.book_no} · 보수 기록 요약", [f"이음 {r['joint_no']}", f"부적합 {r.get('ncr_no') or '-'}"],
                                   ["항목", "값"], rows, [120, 400])
        out.append(Entry(f"04보수:{ref}", f"보수 기록 {r['joint_no']} R{r['repair_rev']}", "04보수", "wd_repair", rec.get("repair_seq"), r.get("ncr_no") or ref,
                         file=(f"repair_{r['joint_no']}_R{r['repair_rev']}.pdf", pdf), stamp=rec.get("closed_at") or rec.get("opened_at")))
        if rec.get("exc_bundle"):
            out.append(Entry(f"04보수결함제거:{ref}", f"결함 제거 기록 {r['joint_no']} R{r['repair_rev']}", "04보수", "wd_repair", rec.get("repair_seq"),
                             r.get("ncr_no") or ref, group_seq=rec["exc_bundle"]))
    return out, []


@handler("04PWHT")
def _pwht(sc: Scope, flt):
    out = [Entry(f"04PWHT:{c['charge_no']}", f"PWHT {c['charge_no']} {c.get('judge_name') or ''}".strip(), "04PWHT", "ht_charge", c.get("charge_seq"),
                 c["charge_no"], group_seq=c.get("chart_bundle")) for c in sc.weld_items.get("pwht", []) if c.get("chart_bundle")]
    return out, _weld_gaps(sc, "pwht")


# ================================================================ 05


@handler("05ITP")
def _itps(sc: Scope, flt):
    rows = sc.insp_items.get("itps", [])
    return ([Entry(f"05ITP:{i['itp_no']}", f"ITP {i['itp_no']} Rev.{i['rev']} 서명본", "05ITP", "qi_itp", None, i["itp_no"], group_seq=i["signed_attach_group_seq"])
             for i in rows if i.get("signed_attach_group_seq")],
            [_nofile("05ITP", f"{i['itp_no']} Rev.{i['rev']} 서명본") for i in rows if not i.get("signed_attach_group_seq")])


@handler("05이동표")
def _travelers(sc: Scope, flt):
    rows = sc.insp_items.get("travelers", [])
    return ([Entry(f"05이동표:{t['itp_no']}", f"공정 이동표 {t['itp_no']} Rev.{t['rev']}", "05이동표", "qi_trv", None, t["itp_no"],
                   group_seq=t["print_attach_group_seq"]) for t in rows if t.get("print_attach_group_seq")],
            [_nofile("05이동표", t["itp_no"]) for t in rows if not t.get("print_attach_group_seq") and t.get("trv_status") == "확인완료"])  # 확인 전 이동표는 `이동표확인` 점검이 막는다


@handler("05NDE")
def _nde(sc: Scope, flt):
    rows = sc.insp_items.get("nde_reports", [])
    return ([Entry(f"05NDE:{r['insp_no']}", f"{r.get('method') or 'NDE'} 보고서 {r['insp_no']}", "05NDE", "qi_insp", None, r["insp_no"],
                   group_seq=r["print_attach_group_seq"]) for r in rows if r.get("print_attach_group_seq")],
            [_nofile("05NDE", r["insp_no"]) for r in rows if not r.get("print_attach_group_seq")])


def _proc_entries(sc: Scope, flt, kind: str, only: bool):
    procs, exclude = filter_procs(flt)
    out, gaps = [], []
    for r in sc.insp_items.get("proc_reports", []):
        hit = r.get("proc_cd") in procs
        if procs and ((exclude and hit) or (not exclude and not hit)):
            continue  # 이 목차의 대상이 아니다
        if not r.get("print_attach_group_seq"):
            gaps.append(_nofile(kind, r["insp_no"]))
            continue
        out.append(Entry(f"{kind}:{r['insp_no']}", f"{'도장 검사' if kind == '05도장검사' else '공정검사'} 성적서 {r['insp_no']}", kind, "qi_insp", None,
                         r["insp_no"], group_seq=r["print_attach_group_seq"]))
    return out, gaps


@handler("05공정검사")
def _proc(sc: Scope, flt):
    # 수집 조건이 비어 있어도 도장 공정(P90)은 05도장검사가 맡는다(3.3절 표의 16·20). 조건이 있으면 그 조건을 따른다
    return _proc_entries(sc, flt if (flt or "").split("함께:")[0].strip() else "P90 제외", "05공정검사", False)


@handler("05도장검사")
def _paint(sc: Scope, flt):
    return _proc_entries(sc, flt if (flt or "").split("함께:")[0].strip() else "P90", "05도장검사", True)


@handler("05수압")
def _hydro(sc: Scope, flt):
    out, gaps = [], []
    for r in sc.insp_items.get("hydro_reports", []):
        if r.get("print_attach_group_seq"):
            out.append(Entry(f"05수압:{r['insp_no']}", f"수압시험 기록 {r['insp_no']}", "05수압", "qi_insp", None, r["insp_no"],
                             group_seq=r["print_attach_group_seq"]))
        else:
            gaps.append(_nofile("05수압", r["insp_no"]))
        for wno in r.get("witness_insp_nos", []):
            w = sc.s.scalars(select(QiInsp).where(QiInsp.insp_no == wno)).first()
            if w is not None and w.attach_group_seq:
                out.append(Entry(f"05수압서명:{wno}", f"수압시험 입회 서명본 {wno}", "05수압", "qi_insp", w.insp_seq, wno, group_seq=w.attach_group_seq))
            else:
                gaps.append(_nofile("05수압", f"{wno} 입회 서명본"))
    return out, gaps


@handler("05부적합")
def _ncr(sc: Scope, flt):
    rows = sc.insp_items.get("ncr_reports", [])
    return ([Entry(f"05부적합:{n['ncr_no']}", f"부적합 보고서 {n['ncr_no']} {n.get('status_name') or ''}".strip(), "05부적합", "nc_ncr", None, n["ncr_no"],
                   group_seq=n["print_attach_group_seq"]) for n in rows if n.get("print_attach_group_seq")],
            [_nofile("05부적합", n["ncr_no"]) for n in rows if not n.get("print_attach_group_seq")])


@handler("05교정")
def _calib(sc: Scope, flt):
    rows = sc.insp_items.get("calib_certs", [])
    return ([Entry(f"05교정:{c['gauge_no']}@{c['calib_date']}", f"교정 성적서 {c['gauge_no']} {c.get('cert_no') or ''}".strip(), "05교정", "cl_calib", None,
                   c["gauge_no"], group_seq=c["cert_attach_group_seq"]) for c in rows if c.get("cert_attach_group_seq")],
            [_nofile("05교정", f"{c['gauge_no']} {c['calib_date']}") for c in rows if not c.get("cert_attach_group_seq")])


# ================================================================ 모으기 (쓰기)


def kinds_of(sec: DbBookSec, s: Session) -> list[str]:
    """목차 항목이 모으는 수집원천 이름들: 자기 원천 + 수집 조건의 `함께: …`."""
    return [_sy.code_name(sec.src_kind, session=s)] + extra_kinds(sec.src_filter)


def gather(sc: Scope, sec: DbBookSec) -> tuple[list[Entry], list[Gap]]:
    """목차 항목 하나의 후보 항목과 못 만든 것. 원천 처리만 부르고 아무것도 쓰지 않는다(05가 출력 묶음을 만드는 것은 05의 일이다)."""
    entries: dict[str, Entry] = {}
    gaps: list[Gap] = []
    for k in kinds_of(sec, sc.s):
        h = HANDLERS.get(k)
        if h is None:
            if k in KNOWN_UNHANDLED:
                log.warning("데이터북 목차 %s: 수집원천 '%s'는 만들지 않습니다(7.9절 처리 없음)", sec.sec_no, k)
            elif k not in NO_HANDLER_OK:  # 말없이 건너뛰지 않는다: 모으는 처리가 없는 원천 이름은 못 만든 것으로 올린다
                gaps.append(Gap(k, sec.sec_no, "수집원천 처리가 없음"))
            continue
        es, gs = h(sc, sec.src_filter)
        for e in es:
            entries.setdefault(e.key, e)
        gaps += gs
    return list(entries.values()), gaps


def _put_file(s: Session, book: DbBook, name: str, data: bytes) -> int:
    g, _ = attach_put(None, [(name, data, "application/pdf")], book.sec_grade, "자사", "06", "db_book_item", None, "시스템생성", session=s)
    return g


def _empty_group(s: Session, book: DbBook) -> int:
    return attach_new_group("06", "db_book_item", None, book.sec_grade, "자사", session=s)


def _grade(s: Session, group_seq: int | None) -> str | None:
    g = s.get(SyAttachGroup, group_seq) if group_seq else None
    return g.sec_grade if g else None


def _next_line(s: Session, book_seq: int, sec_no: str) -> int:
    return int(s.scalar(select(func.coalesce(func.max(DbBookItem.line_no), 0)).where(DbBookItem.book_seq == book_seq, DbBookItem.sec_no == sec_no)) or 0) + 1


def refresh_header(s: Session, b: DbBook, sc: Scope) -> None:
    """머리 값을 02 `wo_plan_get`의 가장 최근 값으로(7.8절). 등급은 호기 등급과 수록 항목 등급 중 높은 것(낮추지 않는다)."""
    p = sc.latest_plan()
    if p is not None:
        b.pjt_no = p.pjt_no or b.pjt_no
        b.pjt_name = p.pjt_name or b.pjt_name
        b.cust_name = p.cust_name or b.cust_name
        b.unit_name = p.unit_name or b.unit_name
        b.deliv_plan_date = p.unit_due_date
        b.deliv_date_src = "연동" if p.unit_due_date else "없음"
    g = _sy.grade_max(b.sec_grade, sc.grade_of_plans(), session=s)
    if g:
        b.sec_grade = g
    s.flush()


def collect_book(book: int | str | DbBook, *, by: int | None = None, refresh_generated: bool = False, session: Session | None = None) -> dict:
    """[자동 모으기](7.9절). 조립중·개정중만. 결과 `{added, updated, missing, gaps, sections}`.

    `refresh_generated`가 참이면 이 문서가 만드는 파일(일람표·보수 기록)을 다시 만든다(발행 때, 7.12절 2).
    """
    from plant_common.db import current_session

    s = session if session is not None else current_session()
    b = get_book(s, book)
    need_open(s, b, "자동으로 모을")
    sc = Scope(s, b)
    refresh_header(s, b, sc)
    who = uid(s, by)
    now = clock.now()
    used, gone = _sy.code("6521", "사용", session=s), _sy.code("6521", "원천없음", session=s)
    out_sec = _sy.code("6521", "제외", session=s)
    items = {i.collect_key: i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq))}
    added = updated = missing = 0
    all_gaps: list[Gap] = []
    sec_rows = []
    for sec in secs_of(s, b.book_seq):
        entries, gaps = gather(sc, sec)
        all_gaps += gaps
        kind_names = set(kinds_of(sec, s))
        seen_keys = set()
        for e in entries:
            seen_keys.add(e.key)
            it = items.get(e.key)
            group = e.group_seq
            if e.generated:
                group = it.attach_group_seq if it is not None and it.attach_group_seq else _empty_group(s, b)
            elif e.file is not None:
                fresh = (it is None or refresh_generated or (it.file_cnt or 0) == 0 or (e.stamp is not None and it.updated_at is not None and it.updated_at < e.stamp))
                group = _put_file(s, b, e.file[0], e.file[1]) if fresh else it.attach_group_seq
            if not group:
                continue
            files = len(attach_list(group, session=s))
            grade = _grade(s, group) or b.sec_grade
            if it is None:
                it = DbBookItem(book_seq=b.book_seq, sec_no=sec.sec_no, line_no=_next_line(s, b.book_seq, sec.sec_no), title=e.title[:200],
                                src_kind=_sy.code("6513", e.kind, session=s), src_table=e.src_table, src_seq=e.src_seq, src_no=e.src_no,
                                collect_key=e.key[:100], plan_seq=e.plan_seq, item_seq=e.item_seq, attach_group_seq=group, file_cnt=files,
                                sec_grade=grade, item_status=used, add_kind="자동", added_by=who, added_at=now, last_seen_at=now)
                s.add(it)
                s.flush()
                items[e.key] = it
                added += 1
                continue
            old_group, old_status = it.attach_group_seq, it.item_status
            it.sec_no, it.title, it.src_no, it.src_table, it.src_seq = sec.sec_no, e.title[:200], e.src_no, e.src_table, e.src_seq
            it.plan_seq, it.item_seq = e.plan_seq or it.plan_seq, e.item_seq or it.item_seq
            it.attach_group_seq, it.file_cnt, it.sec_grade, it.last_seen_at = group, files, grade, now
            if old_status == gone:  # 다시 나타났다
                it.item_status = used
            if old_group != group and e.kind == "01도면":
                hist(s, b, "자동수집", f"도면 {e.src_no} 개정 변경: 묶음 {old_group} → {group}", sec_no=sec.sec_no, by=who)
            updated += 1
        for key, it in items.items():  # 사라진 원천
            if (it.sec_no == sec.sec_no and it.add_kind == "자동" and it.item_status == used and key not in seen_keys
                    and not key.startswith("SYS:") and _sy.code_name(it.src_kind, session=s) in kind_names):
                it.item_status = gone
                missing += 1
        s.flush()
        sec.last_collect_at = now
        sec_rows.append(sec.sec_no)
    # 등급: 수록 항목 등급 중 높은 것
    for it in items.values():
        if it.item_status == used:
            b.sec_grade = _sy.grade_max(b.sec_grade, it.sec_grade, session=s) or b.sec_grade
    s.flush()
    recompute_sections(s, b, sc)
    hist(s, b, "자동수집", f"추가 {added}·갱신 {updated}·원천없음 {missing}" + (f"·못 만든 자료 {len(all_gaps)}" if all_gaps else ""), by=who)
    return {"added": added, "updated": updated, "missing": missing, "gaps": [g.__dict__ for g in all_gaps], "sections": sec_rows}


# ================================================================ 수록 상태 계산 (7.10절)


def _excluded_generated(s: Session, sec: DbBookSec) -> bool:
    """이 목차에 `제외`된 자재 목록 항목이 있다(제외 막음 이전 자료의 방어): 발행 때 PDF를 만들 항목이 없다."""
    return bool(s.scalar(select(func.count()).select_from(DbBookItem).where(
        DbBookItem.book_seq == sec.book_seq, DbBookItem.sec_no == sec.sec_no, DbBookItem.collect_key.like("03자재목록:%"),
        DbBookItem.item_status == _sy.code("6521", "제외", session=s))))


def decide_fill(s: Session, sec: DbBookSec, n_items: int, sc: Scope | None) -> tuple[str, bool, str | None]:
    """수록 상태 하나: `(상태 이름, 자동 해당없음 여부, 사유)`. 순서: ① 사람이 정한 해당없음 ② `사용` 항목 ≥ 1(또는 발행 때 만드는 항목의 재료) → 수록
    ③ 자동 판정 → 해당없음(자동) ④ 필수 → 누락, 해당시필수 → 판단대기, 선택 → 해당없음(자동, "선택 항목 비어 있음")."""
    req = _sy.code_name(sec.req_kind, session=s)
    src = _sy.code_name(sec.src_kind, session=s)
    if sec.na_by is not None and not sec.na_auto and req != "필수":
        return "해당없음", False, sec.na_reason
    if n_items > 0:
        return "수록", False, None
    if src == "시스템생성":
        return "수록", False, None  # 만들 재료가 있다(7.10절): 표지는 늘
    if src == "03자재목록" and sc is not None and sc.has_material() and not _excluded_generated(s, sec):
        return "수록", False, None  # 자재 목록은 투입이 있으면. 제외된 자재 목록 항목만 남았다면 발행 때 만들어지지 않으니 수록이 아니다(4.4절)
    if sc is not None and sec.na_rule and sec.na_rule != "없음" and sc.na_holds(sec.na_rule, sec.src_filter):
        return "해당없음", True, f"자동 판정: {sec.na_rule}"
    if req == "필수":
        return "누락", False, None
    if req == "해당시필수":
        return "판단대기", False, None
    return "해당없음", True, "선택 항목 비어 있음"


def recompute_section(s: Session, b: DbBook, sec: DbBookSec, sc: Scope | None = None) -> str:
    """목차 항목 하나의 수록 상태·수록 수를 다시 계산해 쓴다. 새 상태 이름을 돌려준다."""
    n = int(s.scalar(select(func.count()).select_from(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.sec_no == sec.sec_no,
                                                                         DbBookItem.item_status == _sy.code("6521", "사용", session=s))) or 0)
    sc = sc or Scope(s, b)
    name, auto, reason = decide_fill(s, sec, n, sc)
    sec.item_cnt = n
    sec.fill_status = _sy.code("6512", name, session=s)
    if name == "해당없음" and auto:
        sec.na_auto, sec.na_reason = True, reason
        sec.na_by, sec.na_at = _sy.system_user("SYSTEM", session=s), clock.now()
    elif name == "해당없음":
        pass  # 사람이 정한 해당없음은 그대로
    else:
        sec.na_auto, sec.na_reason, sec.na_by, sec.na_at = False, None, None, None
    s.flush()
    return name


def recompute_sections(s: Session, b: DbBook, sc: Scope | None = None) -> dict[str, str]:
    sc = sc or Scope(s, b)
    return {sec.sec_no: recompute_section(s, b, sec, sc) for sec in secs_of(s, b.book_seq)}
