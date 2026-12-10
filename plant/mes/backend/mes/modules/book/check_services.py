"""06 7.11절 데이터북 점검 `book_check(book, kind)`의 본문 — 점검항목 18개(코드 6514)를 **원본 처리**로 본다(색인 `tr_*`를 쓰지 않는다, 4.2절).

점검은 읽기만 한다(원본을 고치지 않는다). 쓰는 것은 점검 기록(`db_check_run`·`db_check_item`)과 `db_book`의 마지막 점검 칸, 이 문서의 수록 상태(7.10절 다시 계산)뿐이다.

| 점검항목 | 근거 | 아니면 |
|---|---|---|
| 미결부적합 | 05 `open_ncr({unit_no})` | 막음 — **구현 전(`NotImplementedError`)이면 "확인 불가"로 막음**(통과시키지 않는다) |
| 이동표확인 | 생산계획마다 05 `trv_get` | 막음(ITP가 없는 계획도) |
| 작업지시완료 | 02 `wo_siblings`(+`wo_rework_of`) | 막음 |
| 이음판정 | 04 `joint_list`·`joint_get` | 막음 |
| 용해번호대조 | 03 `mt_tag_get`(투입 식별표) | 막음 |
| 자재성적서·용접재료성적서 | 03 `mt_tag_get` + 01 `attach_list` | 막음 |
| H포인트·입회서명본 | 05 `trv_get.missing`, `insp_book_items.hydro_reports` | 막음 |
| 교정유효 | 05 검사의 쓴 계측기 + `cl_calib`·`cl_oot` | 막음 |
| PWHT기록 | 04 `weld_book_items.pwht`, `wd_joint.pwht_req` | 막음(PWHT 요구가 없으면 `해당없음`) |
| 용접사WPQ | 04 `weld_book_items.wpq` | 막음 |
| 첨부가져오기 | `사용` 수록 항목의 01 `attach_list`, 원천이 못 만든 자료 | 막음 |
| 필수목차·해당시목차 | `db_book_sec` | 막음 |
| 수록원천없음·도면개정·색인차이·등급 | `db_book_item`·01 `doc_list`·`tr_diff` | 경고 |

결과 코드(6515): 통과·막음·경고·해당없음. 막음이 하나라도 있으면 실행 결과가 `막음`, 없고 경고가 있으면 `경고`, 아니면 `통과`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import NotFound

from ..cl.models import ClCalib, ClGauge, ClOot, ClOotItem
from ..md.doc_services import doc_list
from ..qi.models import QiInsp, QiInspGauge
from ..sy import services as _sy
from ..sy.attach_services import attach_list
from ..sy.models import SyAttachGroup
from ..tr.models import TrDiff
from .collect import GENERATED_KINDS, gather
from .common import get_book, heat_verdict, hist, secs_of, state, uid, used_items
from .models import DbBook, DbBookItem, DbBookSec, DbCheckItem, DbCheckRun
from .scope import Scope
from .services import BookReject, CHECK_KINDS

CHECK_ORDER = ("미결부적합", "이동표확인", "작업지시완료", "이음판정", "용해번호대조", "자재성적서", "용접재료성적서", "H포인트·입회서명본", "교정유효", "PWHT기록",
               "용접사WPQ", "첨부가져오기", "필수목차", "해당시목차", "수록원천없음", "도면개정", "색인차이", "등급")
BLOCK_DEFAULT = CHECK_ORDER[:14]  # 3.1절 6514 `기본 결과`: 앞 14개 막음, 뒤 4개 경고
MAX_LIST = 12  # 대상 글에 번호를 나열하는 한도(넘으면 "외 n건")


@dataclass
class R:
    result: str  # 통과·막음·경고·해당없음
    targets: list[str]
    detail: str | None = None
    src_call: str = ""
    link: str | None = None

    def item(self) -> dict:
        t = self.targets
        text = ", ".join(t[:MAX_LIST]) + (f" 외 {len(t) - MAX_LIST}건" if len(t) > MAX_LIST else "")
        return {"result_name": self.result, "target_text": text[:1000] or None, "target_cnt": len(t), "detail": (self.detail or "")[:1000] or None,
                "src_call": self.src_call[:60], "link_program": self.link}


def _bad(kind: str, targets: list[str], detail: str, src: str, link: str | None, *, default_warn: bool = False) -> R:
    return R("경고" if default_warn else "막음", targets, detail, src, link)


class Ctx:
    def __init__(self, s: Session, b: DbBook):
        self.s, self.b = s, b
        self.sc = Scope(s, b)
        self.secs = secs_of(s, b.book_seq)
        self.items = used_items(s, b.book_seq)
        self.all_items = list(s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq)))

    def files_ok(self, group_seq: int | None) -> tuple[bool, str]:
        """묶음에 파일이 있고 ERP 사본이 모두 `완료`인가."""
        if not group_seq:
            return False, "묶음 없음"
        files = attach_list(group_seq, session=self.s)
        if not files:
            return False, "파일 없음"
        bad = [f["file_name"] for f in files if f.get("fetch_status") in ("대기", "실패")]
        if bad:
            return False, f"ERP 사본 가져오기 미완료({bad[0]})"
        return True, ""


# ================================================================ 점검항목


def c_open_ncr(c: Ctx) -> R:
    rows, why = c.sc.open_ncrs()
    src = f"open_ncr({{unit_no: {c.b.unit_no}}})"
    if rows is None:
        return R("막음", [], f"확인 불가: {why}. 미결 부적합 여부를 알 수 없어 통과시키지 않습니다.", src, "05-10")
    if rows:
        return R("막음", [r["ncr_no"] for r in rows], f"미결 부적합 {len(rows)}건", src, "05-10")
    return R("통과", [], None, src, "05-10")


def c_trv(c: Ctx) -> R:
    bad = []
    for p in c.sc.plans:
        t = c.sc.trv(p.plan_seq)
        if t is None:
            bad.append(f"{p.erp_plan_no}(ITP 없음)")
        elif t.get("trv_status") != "확인완료":
            bad.append(f"{p.erp_plan_no}({t.get('trv_status')}, 미완료 칸 {len(t.get('missing') or [])})")
    return _bad("이동표확인", bad, f"이동표 미확인 {len(bad)}건", "trv_get(plan_seq)", "05-03") if bad else R("통과", [], None, "trv_get(plan_seq)", "05-03")


def c_wo_done(c: Ctx) -> R:
    bad = [f"{w['erp_wo_no']}({w['status_name']})" for w in c.sc.wos if w.get("status_name") not in ("완료", "취소")]
    return _bad("작업지시완료", bad, f"완료되지 않은 작업지시 {len(bad)}건", "wo_siblings(plan_seq)", "02-03") if bad else R("통과", [], None, "wo_siblings(plan_seq)", "02-03")


def c_joint(c: Ctx) -> R:
    js = c.sc.joints
    if not js:
        ww = c.sc.weld_wos
        if ww:  # 용접 작업지시가 있는데 이음이 하나도 기록되지 않았다: 대상이 없는 것이 아니라 아직 기록되지 않은 것(7.11절 공집합 통과를 좁힌다)
            return _bad("이음판정", [w["erp_wo_no"] for w in ww], f"용접 작업지시 {len(ww)}건에 이음 기록이 없습니다.", "joint_list(wo_seq)", "04-11")
        return R("해당없음", [], "이음 없음", "joint_list(wo_seq)", "04-11")
    bad = []
    for j in js:
        st = j["status_name"]
        if st == "합격" or (st == "용접" and not c.sc.nde_required(j["joint_seq"])):
            continue
        bad.append(f"{j['joint_no']}({st})")
    return _bad("이음판정", bad, f"합격이 아닌 이음 {len(bad)}건 / 전체 {len(js)}", "joint_list(wo_seq)", "04-11") if bad else R("통과", [], f"이음 {len(js)}개", "joint_list(wo_seq)", "04-11")


def _tag_nos(c: Ctx) -> list[str]:
    return list(dict.fromkeys(r["tag_no_resolved"] for r in c.sc.material_inputs if r.get("tag_no_resolved")))


def c_heat(c: Ctx) -> R:
    unresolved = [r.get("piece_no") or r.get("tag_no") or "?" for r in c.sc.material_inputs if not r.get("tag_no_resolved")]
    tags = _tag_nos(c)
    if not tags and not unresolved:
        return R("해당없음", [], "원자재 투입 없음", "mt_tag_get(tag_seq)", "03-07")
    bad = [f"{u}(식별표 없음)" for u in unresolved]
    for tn in tags:
        verdict = heat_verdict(c.sc.tag(tn))
        if verdict in ("일치", "불일치(해제)"):
            continue
        bad.append(f"{tn}({verdict})")
    return _bad("용해번호대조", bad, f"용해번호 대조가 안 된 식별표 {len(bad)}건", "mt_tag_get(tag_seq)", "03-07") if bad else R("통과", [], f"식별표 {len(tags)}개 일치", "mt_tag_get(tag_seq)", "03-07")


def _cert_check(c: Ctx, tags: list[str], what: str) -> R:
    src = "mt_tag_get(tag_seq) + attach_list(묶음)"
    if not tags:
        return R("해당없음", [], f"{what} 대상 없음", src, "03-07")
    bad = []
    for tn in tags:
        t = c.sc.tag(tn) or {}
        ok, why = c.files_ok(((t.get("issue") or {}).get("attach_group_seq")))
        if not ok:
            bad.append(f"{tn}({why})")
    return _bad(what, bad, f"{what} {len(bad)}건 미비", src, "03-07") if bad else R("통과", [], f"식별표 {len(tags)}개", src, "03-07")


def c_mtr(c: Ctx) -> R:
    return _cert_check(c, _tag_nos(c), "자재성적서")


def c_cons(c: Ctx) -> R:
    return _cert_check(c, c.sc.pass_tag_nos, "용접재료성적서")


def c_hold(c: Ctx) -> R:
    bad: list[str] = []
    hydro = c.sc.insp_items.get("hydro_reports", [])  # 수압시험 쪽을 먼저 적는다(대상 글이 길어져도 앞에 보이게)
    if not hydro:
        bad.append("수압시험 기록 없음")
    for h in hydro:
        files_ok = False
        for wno in h.get("witness_insp_nos") or []:
            w = c.s.scalars(select(QiInsp).where(QiInsp.insp_no == wno)).first()
            if w is not None and c.files_ok(w.attach_group_seq)[0]:
                files_ok = True
        if not files_ok:
            bad.append(f"{h['insp_no']}(공인검사원 입회확인 서명본 없음)")
    for p in c.sc.plans:
        t = c.sc.trv(p.plan_seq)
        for m in (t or {}).get("missing") or []:
            if m.get("point_kind_name") == "H":
                bad.append(f"H 미완료 {p.erp_plan_no} {m.get('act_no')} {m.get('act_name')}")
    src = "trv_get.missing + insp_book_items.hydro_reports"
    return _bad("H포인트·입회서명본", bad, f"{len(bad)}건 미비", src, "05-03") if bad else R("통과", [], None, src, "05-03")


def _valid_calib(s: Session, gauge_seq: int, d: date) -> ClCalib | None:
    return s.scalars(select(ClCalib).where(ClCalib.gauge_seq == gauge_seq, ClCalib.approved_at.is_not(None), ClCalib.calib_date <= d, ClCalib.due_date >= d)
                     .order_by(ClCalib.calib_date.desc())).first()


def c_calib(c: Ctx) -> R:
    s, src = c.s, "insp_book_items.calib_certs + cl_oot"
    confirmed = _sy.code("5509", "확정", session=s)
    wit = _sy.code("5511", "입회확인", session=s)
    bad: list[str] = []
    n = 0
    for i in s.scalars(select(QiInsp).where(QiInsp.plan_seq.in_(c.sc.plan_seqs or [-1]), QiInsp.status == confirmed, QiInsp.mode != wit)):
        for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)):
            n += 1
            cal = _valid_calib(s, g.gauge_seq, i.insp_date)
            if cal is None:
                bad.append(f"{g.gauge_no}(검사 {i.insp_no} 때 유효한 교정 없음)")
            elif not c.files_ok(cal.attach_group_seq)[0]:
                bad.append(f"{g.gauge_no}(교정 성적서 {cal.cert_no} 파일 없음)")
    ing = _sy.code("5530", "조사중", session=s)
    q = (select(ClOot, ClGauge).join(ClOotItem, ClOotItem.oot_seq == ClOot.oot_seq).join(ClGauge, ClGauge.gauge_seq == ClOot.gauge_seq)
         .where(ClOot.status == ing, ClOotItem.unit_no == c.b.unit_no).distinct())
    for o, g in s.execute(q):
        bad.append(f"{g.gauge_no}(교정 이탈 영향 조사중 #{o.oot_seq})")
    if not n and not bad:
        return R("해당없음", [], "검사에 쓴 계측기 없음", src, "05-15")
    return _bad("교정유효", sorted(set(bad)), f"교정 미비 {len(set(bad))}건", src, "05-15") if bad else R("통과", [], f"계측기 사용 {n}건", src, "05-15")


def c_pwht(c: Ctx) -> R:
    src = "weld_book_items.pwht + wd_joint.pwht_req"
    req = [r for r in c.sc.joint_rows.values() if r is not None and r.pwht_req]
    charges = c.sc.weld_items.get("pwht", [])
    if not req and not charges:
        return R("해당없음", [], "PWHT 요구 이음 없음", src, "04-14")
    bad = [f"{r.joint_no}(PWHT 미반영)" for r in req if r.pwht_done_at is None]
    for ch in charges:
        if ch.get("judge_name") != "합격":
            bad.append(f"{ch['charge_no']}(판정 {ch.get('judge_name')})")
        elif not c.files_ok(ch.get("chart_bundle"))[0]:
            bad.append(f"{ch['charge_no']}(차트 파일 없음)")
    for m in c.sc.weld_items.get("missing", []):
        if m["kind"] == "pwht":
            bad.append(f"PWHT 자료 못 만듦({m['reason']})")
    return _bad("PWHT기록", bad, f"PWHT 미비 {len(bad)}건", src, "04-14") if bad else R("통과", [], f"차지 {len(charges)}건", src, "04-14")


def c_wpq(c: Ctx) -> R:
    src = "weld_book_items.wpq"
    if not c.sc.joints:
        return R("해당없음", [], "이음 없음", src, "04-04")
    wpqs = c.sc.weld_items.get("wpq", [])
    welded = any(j["status_name"] in ("용접", "검사대기", "합격", "불합격", "보수") for j in c.sc.joints)
    bad = []
    for w in wpqs:
        ok, why = c.files_ok(w.get("bundle"))
        if not ok:
            bad.append(f"{w['wpq_no']}({why})")
    if welded and not wpqs:
        bad.append("용접사 WPQ 기록 없음")
    if not welded and not wpqs:
        return R("해당없음", [], "용접한 이음 없음", src, "04-04")
    return _bad("용접사WPQ", bad, f"WPQ 미비 {len(bad)}건", src, "04-04") if bad else R("통과", [], f"WPQ {len(wpqs)}건", src, "04-04")


def c_attach(c: Ctx) -> R:
    bad: list[str] = []
    for it in c.items:
        kind = _sy.code_name(it.src_kind, session=c.s)
        if kind in GENERATED_KINDS or it.collect_key.startswith("SYS:"):
            continue  # 발행 때 만드는 파일(7.10절)
        ok, why = c.files_ok(it.attach_group_seq)
        if not ok:
            bad.append(f"{it.title}({why})")
    seen = set()
    for sec in c.secs:
        for g in gather(c.sc, sec)[1]:
            if (g.kind, g.ref) not in seen:
                seen.add((g.kind, g.ref))
                bad.append(f"{g.kind} {g.ref}({g.reason})")
    return _bad("첨부가져오기", bad, f"파일이 없거나 못 만든 자료 {len(bad)}건", "attach_list(묶음)", "06-08") if bad else R("통과", [], None, "attach_list(묶음)", "06-08")


def _sec_text(x: DbBookSec) -> str:
    return f"{x.sec_no} {x.sec_name}"


def c_required(c: Ctx) -> R:
    bad = [_sec_text(x) for x in c.secs if _sy.code_name(x.req_kind, session=c.s) == "필수" and _sy.code_name(x.fill_status, session=c.s) == "누락"]
    total = sum(1 for x in c.secs if _sy.code_name(x.req_kind, session=c.s) == "필수")
    return _bad("필수목차", bad, f"필수 목차 {total}개 중 누락 {len(bad)}", "db_book_sec", "06-08") if bad else R("통과", [], f"필수 목차 {total}개", "db_book_sec", "06-08")


def c_when(c: Ctx) -> R:
    bad = [_sec_text(x) for x in c.secs if _sy.code_name(x.req_kind, session=c.s) == "해당시필수" and _sy.code_name(x.fill_status, session=c.s) == "판단대기"]
    return _bad("해당시목차", bad, f"판단대기 {len(bad)}건: 수록하거나 사유와 함께 해당없음을 정하십시오.", "db_book_sec", "06-08") if bad else R("통과", [], None, "db_book_sec", "06-08")


def c_gone(c: Ctx) -> R:
    gone = _sy.code("6521", "원천없음", session=c.s)
    bad = [f"{i.sec_no} {i.title}" for i in c.all_items if i.item_status == gone]
    return R("경고", bad, f"원천이 없어진 수록 항목 {len(bad)}건", "db_book_item", "06-08") if bad else R("통과", [], None, "db_book_item", "06-08")


def c_drawing(c: Ctx) -> R:
    """기준일 뒤 새 유효 개정이 없는가(오늘 유효한 개정 = as-built). 수록한 묶음과 다르면 경고."""
    cur: dict[str, dict] = {}
    for item_seq in c.sc.item_seqs():
        for d in doc_list("도면", item_seq, at=clock.today(), session=c.s):
            cur.setdefault(d["doc_no"], d)
    have = {i.collect_key: i for i in c.items if i.collect_key.startswith("01도면:")}
    bad = []
    for no, d in cur.items():
        it = have.get(f"01도면:{no}")
        if it is None or it.attach_group_seq != d.get("attach_group_seq"):
            bad.append(f"{no} Rev.{d['rev_no']}")
    return R("경고", bad, "as-built 개정 확인: 데이터북 기준일 뒤 새 유효 개정이 있습니다.", "doc_list('도면', 품목, 오늘)", "01-31") if bad else R("통과", [], None, "doc_list('도면', 품목, 오늘)", "01-31")


def c_diff(c: Ctx) -> R:
    rows = list(c.s.scalars(select(TrDiff).where(TrDiff.unit_no == c.b.unit_no, TrDiff.status == _sy.code("6506", "열림", session=c.s))))
    return R("경고", [f"#{r.diff_seq} {r.detail}" for r in rows], f"열린 색인 차이 {len(rows)}건", "tr_diff", "06-06") if rows else R("통과", [], None, "tr_diff", "06-06")


def c_grade(c: Ctx) -> R:
    s, b = c.s, c.b
    top = None
    for i in c.items:
        top = _sy.grade_max(top, i.sec_grade, session=s)
    ctl = _sy.code("1511", "통제기술", session=s)
    ctl_items = [i.title for i in c.items if i.sec_grade == ctl]
    msgs, warn = [], False
    if top and _sy.grade_level(top, session=s) > _sy.grade_level(b.sec_grade, session=s):
        b.sec_grade = top
        msgs.append(f"수록 항목 등급이 높아 데이터북 등급을 {_sy.code_name(top, session=s)}(으)로 올렸습니다.")
        warn = True
    if ctl_items:
        msgs.append("통제기술 항목이 있어 제출 때 반출이 제한됩니다.")
        warn = True
    return R("경고", ctl_items, " ".join(msgs), "db_book_item.sec_grade", "06-08") if warn else R("통과", [], f"등급 {_sy.code_name(b.sec_grade, session=s)}", "db_book_item.sec_grade", "06-08")


FUNCS = {"미결부적합": c_open_ncr, "이동표확인": c_trv, "작업지시완료": c_wo_done, "이음판정": c_joint, "용해번호대조": c_heat, "자재성적서": c_mtr, "용접재료성적서": c_cons,
         "H포인트·입회서명본": c_hold, "교정유효": c_calib, "PWHT기록": c_pwht, "용접사WPQ": c_wpq, "첨부가져오기": c_attach, "필수목차": c_required, "해당시목차": c_when,
         "수록원천없음": c_gone, "도면개정": c_drawing, "색인차이": c_diff, "등급": c_grade}


# ================================================================ 실행


def run_check(book: int | str | DbBook, kind: str, *, by: int | None = None, target_rev: int | None = None, job_run_seq: int | None = None,
              session: Session | None = None) -> dict:
    """점검을 돌리고 기록한다(`db_check_run`·`db_check_item`, `db_book`의 마지막 점검 칸). `services.book_check`의 본문.

    열린 데이터북(조립중·개정중)이면 먼저 수록 상태를 다시 계산한다(7.10절). 발행·무효 데이터북은 상태를 건드리지 않고 지금 값으로만 본다.
    반환: `{check_seq, result, block_cnt, warn_cnt, pass_cnt, items}`. 항목은 `{check_cd, check_name, result, result_name, target_text, target_cnt, detail, src_call, link_program}`
    (코드 칸은 7자리 코드값)이고 6514 순서다. 오류: `BookReject` — `not_found`, `bad_kind`, `void_book`."""
    s = session if session is not None else current_session()
    if kind not in CHECK_KINDS:
        raise BookReject("bad_kind", f"점검 구분은 {'·'.join(CHECK_KINDS)} 중 하나입니다.")
    try:
        b = get_book(s, book)
    except NotFound as e:  # 없는 데이터북만 9.3절의 오류로 바꾼다(DB 오류 같은 것은 그대로 올린다)
        raise BookReject("not_found", "데이터북이 없습니다.") from e
    st = state(s, b)
    if st == "무효":
        raise BookReject("void_book", "무효 데이터북은 점검하지 않습니다.")
    c = Ctx(s, b)
    if st in ("조립중", "개정중"):
        from .collect import recompute_sections

        recompute_sections(s, b, c.sc)
        c.secs = secs_of(s, b.book_seq)
    out = []
    for name in CHECK_ORDER:
        r = FUNCS[name](c)
        d = r.item()
        d.update(check_name=name, check_cd=_sy.code("6514", name, session=s), result=_sy.code("6515", r.result, session=s))
        out.append(d)
    blk = sum(1 for d in out if d["result_name"] == "막음")
    wrn = sum(1 for d in out if d["result_name"] == "경고")
    ok = sum(1 for d in out if d["result_name"] == "통과")
    res = "막음" if blk else ("경고" if wrn else "통과")
    run_by = _sy.system_user("SYSTEM", session=s) if kind == "자동" else uid(s, by)
    run = DbCheckRun(book_seq=b.book_seq, run_kind=_sy.code("6516", kind, session=s), run_at=clock.now(), run_by=run_by, target_rev=target_rev, block_cnt=blk,
                     warn_cnt=wrn, pass_cnt=ok, result=_sy.code("6515", res, session=s), job_run_seq=job_run_seq)
    s.add(run)
    s.flush()
    for n, d in enumerate(out, start=1):
        s.add(DbCheckItem(check_seq=run.check_seq, line_no=n, check_cd=d["check_cd"], result=d["result"], target_text=d["target_text"], target_cnt=d["target_cnt"],
                          detail=d["detail"], src_call=d["src_call"] or "-", link_program=d["link_program"]))
    b.last_check_seq, b.block_cnt, b.warn_cnt = run.check_seq, blk, wrn
    s.flush()
    hist(s, b, "점검", f"{kind} 점검: 막음 {blk}·경고 {wrn}·통과 {ok}", rev_no=target_rev, by=run_by)
    return {"check_seq": run.check_seq, "result": run.result, "result_name": res, "block_cnt": blk, "warn_cnt": wrn, "pass_cnt": ok, "run_at": run.run_at,
            "run_kind": kind, "items": out}


def block_summary(items: list[dict], n: int = 2) -> str:
    """06-09 "막는 항목 요약(앞 두 항목의 글)"(7.11절 끝): 막음 항목을 6514 순서로 앞 `n`개 "항목 대상"으로 잇는다."""
    parts = []
    for d in items:
        if d["result_name"] != "막음":
            continue
        t = d.get("target_text") or ""
        parts.append(f"{d['check_name']} {t}".strip() if d["check_name"] in ("미결부적합", "이동표확인") and t else d["check_name"])
        if len(parts) >= n:
            break
    return " · ".join(parts)
