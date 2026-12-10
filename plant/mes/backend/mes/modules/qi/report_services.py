"""05-17 검사성적서 PDF와 06 데이터북의 수록 목록 `insp_book_items` — MES 05 5.25절, 9.4절, 7.16·7.17절, B-4-4.

## 성적서 (5.25절)

양식 셋: ① 공정검사 성적서(검사번호, 작업지시, 항목별 측정값·판정, 검사자, 계측기, 입회확인 기록의 입회자·서명본 표시) ② NDE 보고서(방법, 절차서, 기법, 장비,
매체, 촬영자·협력사, 판독자·레벨·인증번호, 이음별 결과·지시·불량유형, 범위·면제 이음) ③ 수압시험 성적서(대상, MAWP·계수·시험 압력, 매체·수온, 압력계 번호·범위·
차기 교정일, 승압 단계, 유지 시간, 누설, 입회자). **확정된 기록만**(작성·정정중·취소는 409 `not_confirmed`). 정정된 기록은 표지에 정정 차수(통지 순번)를 적는다.
등급은 검사 기록의 등급(출력 주소가 열람 상한을 넘으면 403 — `print_api`). PDF는 PyMuPDF 내장 한글 글꼴(`korea`)로 그린다(05-03·02-08과 같다).

## `insp_book_items(scope)` (9.4절 — `services.insp_book_items`의 본문)

범위 `{unit_no | plan_seq | item_seq}`의 **확정** 검사 기록(입회확인 기록 제외)을 양식별로 나누고, 출력 묶음이 없으면 이 처리가 PDF를 만들어 01 `attach_put`
(출처 `시스템생성`, 등급 = 검사 기록 등급)에 두고 묶음 키를 돌려준다. 같은 기록·같은 통지 순번의 출력은 다시 만들지 않는다(묶음의 `src_table` = `qi_insp_report`,
`src_seq` = 검사 키, 파일 이름에 순번). 부적합 보고서(05-12)는 부적합 에이전트의 출력이라 부적합 행만 주고 `print_attach_group_seq`는 그 쪽이 있으면 채운다.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, NotFound

from ..md.models import MdCust, MdInspItem, MdItem, MdWorker
from ..sy.services import code_name
from ..wo.models import WoPlan, WoWorkorder
from .common import nm, sess, user_name, worker_name
from .models import QiInsp, QiInspGauge, QiItp, QiTrv, QiWitness

log = logging.getLogger("mes.qi")

PAGE_W, PAGE_H = 595.0, 842.0
M = 36.0
FONT = "korea"
REPORT_TABLE = "qi_insp_report"

__all__ = ["render_report_pdf", "report_kind", "book_items_impl", "report_group"]


def report_kind(i: QiInsp, s: Session) -> str:
    form = nm(i.insp_form, s)
    return {"비파괴검사": "NDE 보고서", "수압시험": "수압시험 성적서"}.get(form, "공정검사 성적서")


def _t(v) -> str:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "hour") else v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "예" if v else "아니오"
    return str(v)


class _Pdf:
    def __init__(self, title: str, foot: str):
        self.doc = pymupdf.open()
        self.title, self.foot = title, foot
        self.page = None
        self.y = 0.0
        self._new()

    def _new(self):
        self.page = self.doc.new_page(width=PAGE_W, height=PAGE_H)
        self.page.insert_text((M, 40), self.title, fontname=FONT, fontsize=14)
        self.page.insert_text((M, PAGE_H - 20), self.foot, fontname=FONT, fontsize=7)
        self.y = 62.0

    def line(self, text: str, size: float = 8.5, gap: float = 13.0):
        if self.y > PAGE_H - 40:
            self._new()
        t = text
        while t and pymupdf.get_text_length(t, fontname=FONT, fontsize=size) > PAGE_W - 2 * M:
            t = t[:-1]
        self.page.insert_text((M, self.y), t, fontname=FONT, fontsize=size)
        self.y += gap

    def table(self, cols: list[tuple[str, float]], rows: list[list[str]], size: float = 7.5):
        total = sum(w for _, w in cols)
        scale = (PAGE_W - 2 * M) / total
        def _row(vals, fill=None):
            if self.y > PAGE_H - 40:
                self._new()
            x = M
            for (label, w), v in zip(cols, vals):
                cw = w * scale
                self.page.draw_rect(pymupdf.Rect(x, self.y - 10, x + cw, self.y + 4), color=(0, 0, 0), fill=fill, width=0.3)
                t = str(v or "")
                while t and pymupdf.get_text_length(t, fontname=FONT, fontsize=size) > cw - 3:
                    t = t[:-1]
                self.page.insert_text((x + 1.5, self.y), t, fontname=FONT, fontsize=size)
                x += cw
            self.y += 14
        _row([c for c, _ in cols], fill=(0.9, 0.9, 0.9))
        for r in rows:
            _row(r)
        self.y += 6

    def bytes(self) -> bytes:
        try:
            return self.doc.tobytes()
        finally:
            self.doc.close()


def render_report_pdf(insp_seq: int, *, printer: str = "시스템", session: Session | None = None) -> bytes:
    """검사 기록 하나의 성적서 PDF(5.25절 양식 셋 중 그 기록의 것). 확정된 기록만."""
    from .services import insp_get

    s = sess(session)
    g = insp_get(int(insp_seq), session=s)
    if g is None:
        raise NotFound("없는 검사 기록입니다.")
    if g["status_name"] != "확정":
        raise Conflict(f"확정된 기록만 출력합니다(지금 {g['status_name']}).", code="not_confirmed")
    i = s.get(QiInsp, g["insp_seq"])
    kind = report_kind(i, s)
    w = s.get(WoWorkorder, i.wo_seq)
    plan = s.get(WoPlan, i.plan_seq)
    item = s.get(MdItem, w.item_seq) if w else None
    rev = f" · 정정 {i.correct_cnt}차(통지 순번 {i.last_seq_no})" if i.correct_cnt else (f" · 통지 순번 {i.last_seq_no}" if i.last_seq_no else "")
    foot = f"등급 {code_name(i.sec_grade, session=s) or '-'} · 출력 {printer} {clock.now():%Y-%m-%d %H:%M}"
    p = _Pdf(f"{kind} {i.insp_no}", foot)
    p.line(f"검사번호 {i.insp_no}{rev} · 성적서번호 {i.report_no} · 검사일 {_t(i.insp_date)} · 판정 {g['judge_name'] or ''}", 9)
    p.line(f"작업지시 {g['wo_no'] or ''} · 공정 {g['proc_cd'] or ''} {g['proc_name'] or ''} · 생산계획 {g['erp_plan_no'] or ''} · "
           f"품번 {item.item_no if item else ''} {item.item_name if item else ''}")
    p.line(f"프로젝트 {i.pjt_no or ''} · 호기 {i.unit_no or ''} · {plan.unit_name if plan and plan.unit_name else ''} · 검사주체 {g['insp_party_name']} · "
           f"검사방식 {g['mode_name']} · 시점 {g['stage_name']} · 보수 차수 R{i.repair_rev}")
    p.line(f"검사자 {g['inspector_name'] or ''} · 확정 {user_name(i.confirmed_by, s) or ''} {_t(i.confirmed_at)}")
    p.y += 4
    if kind == "NDE 보고서" and g["nde"]:
        n = g["nde"]
        m = s.get(MdInspItem, n["insp_item_seq"])
        reader = s.get(MdWorker, n["reader_seq"]) if n.get("reader_seq") else None
        from .models import QiInspectorCert

        cert = s.get(QiInspectorCert, n["reader_cert_seq"]) if n.get("reader_cert_seq") else None
        cust = s.get(MdCust, n["shoot_cust_seq"]) if n.get("shoot_cust_seq") else None
        p.line(f"방법 {m.insp_item_name if m else ''} · 절차서 {n.get('std_text') or (n.get('std_doc_rev_seq') or '')} · 기법 {n.get('technique') or ''} · "
               f"매체 {n.get('media_kind_name') or ''} · 범위 {_t(n.get('extent_pct'))}%")
        eq = ", ".join(f"{x['gauge_no']}(차기 교정 {_t(x['due_date_at_use'])})" for x in g["gauges"])
        p.line(f"장비 {eq} · 촬영 {cust.cust_name if cust else ''} {_t(n.get('shoot_from'))} ~ {_t(n.get('shoot_to'))}")
        p.line(f"판독 {reader.worker_name if reader else ''} · {n.get('reader_level_name') or ''} · 인증번호 {cert.cert_no if cert else ''}")
        p.table([("이음", 90), ("차수", 30), ("시점", 45), ("영상", 70), ("판독결과", 45), ("불량유형", 55), ("지시 위치", 80), ("크기(mm)", 40),
                 ("판독자", 50)],
                [[j["joint_no"], f"R{j['repair_rev']}", j.get("stage_name"), j.get("media_no"), j.get("judge_name"), j.get("defect_type_name"),
                  j.get("ind_location"), _t(j.get("ind_size_mm")), worker_name(j.get("read_by"), s)] for j in g["nde_joints"]])
        ex = [j["joint_no"] for j in g["nde_joints"] if j.get("judge_name") == "면제"]
        if ex:
            p.line("면제 이음(일부 검사): " + ", ".join(ex))
    elif kind == "수압시험 성적서" and g["hydro"]:
        h = g["hydro"]
        tgt = s.get(MdItem, h["target_item_seq"])
        p.line(f"대상 {tgt.item_no if tgt else ''} {tgt.item_name if tgt else ''} · 생산 Lot {h.get('prod_lot_no') or ''}")
        p.line(f"설계압력(MAWP) {_t(h['mawp_mpa'])} MPa × 계수 {_t(h['factor'])} = 시험 압력 {_t(h['test_mpa'])} MPa"
               + (f" (고친 사유: {h['test_mpa_reason']})" if h.get("test_mpa_reason") else "") + f" · 매체 {h['medium']} · 수온 {h.get('water_temp_c')}°C")
        from ..cl.models import ClGauge

        rows = []
        for x in g["gauges"]:
            cg = s.get(ClGauge, x["gauge_seq"])
            rows.append([x["gauge_no"], x["use_role"], f"{_t(cg.range_min) if cg else ''} ~ {_t(cg.range_max) if cg else ''} {cg.unit_name if cg else ''}",
                         _t(x["due_date_at_use"]), "유효" if x["valid_at_use"] else "무효"])
        p.table([("압력계", 80), ("쓰임", 60), ("범위", 90), ("차기 교정일", 70), ("교정", 40)], rows)
        p.line(f"눈금 비율 {_t(h.get('gauge_ratio_pct'))}% · 유지 {_t(h.get('hold_from'))} ~ {_t(h.get('hold_to'))} ({h.get('hold_min') or 0}분) · "
               f"강하 {_t(h.get('drop_mpa'))} MPa · 누설 {_t(h.get('leak_yn'))} {h.get('leak_location') or ''} · 육안 {_t(h.get('visual_ok'))}")
        p.table([("단계", 30), ("시각", 90), ("압력(MPa)", 60), ("압력계 1", 60), ("압력계 2", 60), ("메모", 120)],
                [[st["step_no"], _t(st["at"]), _t(st["pressure_mpa"]), _t(st.get("gauge1_mpa")), _t(st.get("gauge2_mpa")), st.get("note")]
                 for st in g["hydro_steps"]])
    p.table([("검사항목", 120), ("측정값", 90), ("항목판정", 50), ("메모", 160)],
            [[it["insp_item_name"], it.get("result_value"), it.get("item_judge_name"), it.get("note")] for it in g["items"]])
    if kind == "공정검사 성적서" and g["gauges"]:
        p.line("계측기: " + ", ".join(f"{x['gauge_no']}(차기 교정 {_t(x['due_date_at_use'])})" for x in g["gauges"]))
    wit = [x for x in g["linked"] if x["relation"] == "입회확인"]
    if wit:
        rows = []
        for x in wit:
            wi = s.get(QiInsp, x["insp_seq"])
            ww = s.get(QiWitness, wi.witness_seq) if wi.witness_seq else None
            from .common import files_in

            rows.append([x["insp_no"], x["insp_party_name"], (ww.witness_name if ww else (wi.remark or "")[:30]), x["status_name"], x["judge_name"],
                         f"서명본 {files_in(wi.attach_group_seq, s)}건" + (f" (대리 {user_name(wi.proxy_by, s)})" if wi.proxy_by else "")])
        p.line("입회확인 기록", 9)
        p.table([("검사번호", 80), ("주체", 60), ("입회자", 80), ("상태", 40), ("판정", 40), ("서명본", 110)], rows)
    return p.bytes()


# ================================================================ insp_book_items


def report_group(i: QiInsp, s: Session) -> int:
    """그 기록·그 통지 순번의 출력 묶음(없으면 만든다 — 9.4절 "출력 묶음은 부를 때 없으면 만든다")."""
    from ..sy.attach_services import attach_list, attach_put
    from ..sy.models import SyAttachGroup

    name = f"{report_kind(i, s)}-{i.insp_no}-{i.last_seq_no or 0}.pdf"
    for g in s.scalars(select(SyAttachGroup).where(SyAttachGroup.src_table == REPORT_TABLE, SyAttachGroup.src_seq == i.insp_seq)
                       .order_by(SyAttachGroup.attach_group_seq.desc())):
        if any(f.get("file_name") == name or f.get("name") == name for f in attach_list(g.attach_group_seq, session=s)):
            return g.attach_group_seq
    pdf = render_report_pdf(i.insp_seq, printer="데이터북", session=s)
    grp, _ = attach_put(None, [(name, pdf)], i.sec_grade, "자사", "05", REPORT_TABLE, i.insp_seq, "시스템생성", session=s)
    return grp


def _scope_insps(scope: dict, s: Session) -> list[QiInsp]:
    q = select(QiInsp).where(QiInsp.status == _cd("5509", "확정", s))
    if scope.get("unit_no"):
        q = q.where(QiInsp.unit_no == str(scope["unit_no"]))
    elif scope.get("plan_seq"):
        q = q.where(QiInsp.plan_seq == int(scope["plan_seq"]))
    elif scope.get("item_seq"):
        plans = list(s.scalars(select(WoPlan.plan_seq).where(WoPlan.item_seq == int(scope["item_seq"]))))
        q = q.where(QiInsp.plan_seq.in_(plans or [-1]))
    else:
        return []
    return list(s.scalars(q.order_by(QiInsp.insp_date, QiInsp.insp_no)))


def _cd(major: str, name: str, s: Session) -> str:
    from .common import cd

    return cd(major, name, s)


def book_items_impl(scope: dict, s: Session) -> dict:
    """`services.insp_book_items`의 본문(그 docstring이 계약이다)."""
    from .nde_services import joint_range

    out: dict[str, list] = {"nde_reports": [], "hydro_reports": [], "proc_reports": [], "ncr_reports": [], "calib_certs": [], "travelers": [],
                            "itps": []}
    keys = [k for k in ("unit_no", "plan_seq", "item_seq") if (scope or {}).get(k) not in (None, "")]
    if len(keys) != 1:
        return out
    rows = _scope_insps(scope, s)
    witness_mode = _cd("5511", "입회확인", s)
    from ..md.models import MdProc
    from .models import QiNde, QiNdeJoint

    for i in rows:
        if i.mode == witness_mode:
            continue
        kind = report_kind(i, s)
        try:
            grp = report_group(i, s)
        except Exception:  # noqa: BLE001 — 한 건의 출력 실패로 목록 전체를 막지 않는다
            log.warning("성적서 출력 실패 %s", i.insp_no, exc_info=True)
            grp = None
        if kind == "NDE 보고서":
            n = s.get(QiNde, i.insp_seq)
            m = s.get(MdInspItem, n.insp_item_seq) if n else None
            nos = list(s.scalars(select(QiNdeJoint.joint_no).where(QiNdeJoint.insp_seq == i.insp_seq)))
            out["nde_reports"].append({"insp_no": i.insp_no, "method": m.insp_item_name if m else None, "joint_range": joint_range(nos),
                                       "print_attach_group_seq": grp})
        elif kind == "수압시험 성적서":
            wits = list(s.scalars(select(QiInsp).where(QiInsp.link_insp_seq == i.insp_seq, QiInsp.status == _cd("5509", "확정", s))
                                  .order_by(QiInsp.insp_no)))
            out["hydro_reports"].append({"insp_no": i.insp_no, "witness_insp_nos": [w.insp_no for w in wits],
                                         "signed_attach_group_seqs": [w.attach_group_seq for w in wits if w.attach_group_seq],
                                         "signed_attach_group_seq": next((w.attach_group_seq for w in wits if w.attach_group_seq), None),
                                         "print_attach_group_seq": grp})
        else:
            p = s.get(MdProc, i.proc_seq)
            out["proc_reports"].append({"insp_no": i.insp_no, "proc_cd": p.proc_cd if p else None, "print_attach_group_seq": grp})
    # 교정 성적서: 그 범위의 기록에 쓴 계측기의 그때 유효했던 교정(7.16절)
    from ..cl.models import ClCalib, ClGauge

    seen = set()
    for i in rows:
        for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)):
            c = s.scalars(select(ClCalib).where(ClCalib.gauge_seq == g.gauge_seq, ClCalib.approved_at.is_not(None),
                                                ClCalib.calib_date <= i.insp_date, ClCalib.due_date >= i.insp_date)
                          .order_by(ClCalib.calib_date.desc())).first()
            if c is None or c.calib_seq in seen:
                continue
            seen.add(c.calib_seq)
            out["calib_certs"].append({"gauge_no": g.gauge_no, "calib_date": c.calib_date, "cert_no": c.cert_no,
                                       "cert_attach_group_seq": c.attach_group_seq})
    # 부적합(05-12 출력은 부적합 에이전트), 이동표·ITP
    plans = _plans(scope, s)
    try:
        from ..nc.models import NcNcr

        q = select(NcNcr).where(NcNcr.ncr_no.is_not(None))
        if scope.get("unit_no"):
            q = q.where(NcNcr.unit_no == str(scope["unit_no"]))
        else:
            wos = list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq.in_(plans or [-1]))))
            q = q.where(NcNcr.wo_seq.in_(wos or [-1]))
        for n in s.scalars(q.order_by(NcNcr.ncr_no)):
            out["ncr_reports"].append({"ncr_no": n.ncr_no, "status": n.status, "status_name": code_name(n.status, session=s) if n.status else None,
                                       "print_attach_group_seq": _ncr_print(n, s)})
    except Exception:  # noqa: BLE001
        log.warning("부적합 목록 실패", exc_info=True)
    for itp in s.scalars(select(QiItp).where(QiItp.plan_seq.in_(plans or [-1])).order_by(QiItp.itp_no)):
        t = s.get(QiTrv, itp.itp_seq)
        out["travelers"].append({"itp_no": itp.itp_no, "rev": itp.rev_no, "trv_status": t.trv_status if t else "진행",
                                 "print_attach_group_seq": t.print_attach_group_seq if t else None})
        out["itps"].append({"itp_no": itp.itp_no, "rev": itp.rev_no,
                            "signed_attach_group_seq": itp.owner_attach_group_seq or itp.ai_attach_group_seq})
    return out


def _plans(scope: dict, s: Session) -> list[int]:
    if scope.get("plan_seq"):
        return [int(scope["plan_seq"])]
    if scope.get("unit_no"):
        return list(s.scalars(select(WoPlan.plan_seq).where(WoPlan.unit_no == str(scope["unit_no"]))))
    if scope.get("item_seq"):
        return list(s.scalars(select(WoPlan.plan_seq).where(WoPlan.item_seq == int(scope["item_seq"]))))
    return []


def _ncr_print(n, s: Session) -> int | None:
    """부적합 보고서(05-12) 출력 묶음 — 부적합 에이전트가 `nc.services.ncr_report_group(ncr_seq)`을 두면 그것을 부른다(없으면 None)."""
    try:
        from ..nc import services as nc_s

        fn = getattr(nc_s, "ncr_report_group", None)
        return fn(n.ncr_seq, session=s) if fn else None
    except NotImplementedError:
        return None
