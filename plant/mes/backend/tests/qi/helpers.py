"""05 검사 기준(템플릿·자격·입회자) 테스트 도우미. 시연 자료(10.1절 최유진 등)와 겹치지 않게 번호는 `TG-…`·`TW…`, 공장은 시험용 `TP1`을 쓴다."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdInspItem
from mes.modules.qi import cert_services as cert
from mes.modules.qi import tpl_services as ts
from mes.modules.qi.models import QiInspectorCert, QiItpTpl
from mes.modules.sy import attach_services as att

PDF = b"%PDF-1.4 test"


def item_seq(s, cd: str) -> int:
    """01 검사항목 키(`RT`·`UT`·`VT`·`PT`·`MT`·`DIM`·`HYDRO`·`MTR` …)."""
    return s.scalars(select(MdInspItem.insp_item_seq).where(MdInspItem.insp_item_cd == cd)).one()


def make_attach(s, table: str = "qi_inspector_cert", *, files: int = 1) -> int:
    group = None
    for i in range(files):
        group, _ = att.attach_put(group, [(f"proof{i}.pdf", PDF + bytes([i]))], "사내", "자사", "05", table, None, session=s)
    if not files:
        group = att.attach_new_group("05", table, None, "사내", "자사", session=s)
    return group


def cert_row(s, method: str = "RT", level: str = "Level II", *, frm=date(2026, 1, 1), to=date(2028, 12, 31), eye=date(2026, 12, 1),
             no: str | None = None, **more) -> dict:
    """`cert_save`에 넣는 새 자격 행(시력 검사 다음 일자는 비우면 검사일 + 12개월)."""
    return {"_state": "A", "insp_item_seq": item_seq(s, method), "level": code("5523", level, session=s),
            "cert_no": no or f"TC-{method}-{level[-1]}", "valid_from": frm, "valid_to": to, "eye_exam_date": eye, **more}


def make_cert(s, worker_seq: int, method: str = "RT", level: str = "Level II", *, group: int | None = None, **kw) -> QiInspectorCert:
    rows = cert.cert_save(worker_seq, [cert_row(s, method, level, **kw)], attach_group_seq=group or cert.worker_cert_group(worker_seq, session=s)
                          or make_attach(s), session=s)
    return rows[0]


def act(s, no: int, name: str, kind: str, *, proc: str | None = "P50", item: str | None = None, block: str = "없음", self_: str | None = None,
        ai: str | None = None, owner: str | None = None, **more) -> dict:
    """`tpl_save`에 넣는 새 활동 행."""
    pt = lambda v: code("5502", v, session=s) if v else None  # noqa: E731
    return {"_state": "A", "sort_no": no, "act_name": name, "act_kind": code("5503", kind, session=s), "proc_cd": proc,
            "insp_item_seq": item_seq(s, item) if item else None, "block_target": code("5504", block, session=s), "pt_self": pt(self_),
            "pt_ai": pt(ai), "pt_owner": pt(owner), **more}


def make_tpl(s, cd: str, routing: str = "CWELD", acts: list[dict] | None = None, *, name: str | None = None) -> QiItpTpl:
    """작성 상태 템플릿 Rev 0(활동은 기본으로 육안 하나)."""
    acts = acts if acts is not None else [act(s, 10, "용접부 육안", "공정검사", item="VT", block="이음 단위", self_="H", ai="R")]
    return ts.tpl_save(None, {"tpl_name": name or f"시험 템플릿 {cd}", "routing_cds": routing}, acts, tpl_cd=cd, session=s)


def make_valid_tpl(s, cd: str, routing: str = "CWELD", acts=None, *, by: int = 2, name: str | None = None) -> QiItpTpl:
    """검토·승인까지 마친 유효 템플릿(작성자 user_seq 1, 승인자 `by`)."""
    t = make_tpl(s, cd, routing, acts, name=name)
    t.created_by = 1
    ts.tpl_submit(t.tpl_seq, session=s)
    return ts.tpl_approve(t.tpl_seq, by=by, session=s)


def actor(make_user, login_as, db, make_plant, uid: str, groups, *, rw=("TP1",), r=()):
    """그룹 권한 + 시험용 공장의 데이터 권한을 가진 사용자와 로그인한 클라이언트. 돌려주는 것: (클라이언트, 사용자)."""
    from ..md.helpers import grant_plants

    u = make_user(uid, list(groups))
    grant_plants(db, u.worker_seq, rw=[make_plant(p) for p in rw], r=[make_plant(p) for p in r])
    return login_as(uid), u


def err_fields(resp) -> set[tuple]:
    return {(e["block"], e["row"], e["field"]) for e in resp.json()["errors"]}


def make_cust(s, cd: str = "TCUSTQ", name: str | None = None) -> int:
    from mes.modules.md.models import MdCust
    from mes.modules.sy.models import SyCode

    c = s.scalars(select(MdCust).where(MdCust.cust_cd == cd)).first()
    if c is None:
        ts_ = s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == "1104").order_by(SyCode.code_cd)).first()
        c = MdCust(cust_cd=cd, cust_name=name or f"시험거래처 {cd}", biz_reg_no="9999900000", cust_kinds="1101003", trade_status=ts_)
        s.add(c)
        s.flush()
    return c.cust_seq


# ---------------------------------------------------------------- 검사 계획·흐름(ITP·포인트·요청·입회·이동표) 시험 도우미 (2026-12-09)
# 생산계획·작업지시는 시험용 `T-…` 번호, 공장은 작업반 WC150-A의 공장(POP 시험과 같게), 공정흐름 CWELD(P50 → P70).


def plant_of_crew(s, crew_cd: str = "WC150-A") -> int:
    from mes.modules.md.models import MdCrew

    return s.scalars(select(MdCrew.plant_seq).where(MdCrew.crew_cd == crew_cd)).one()


def make_flow_plan(s, plan_no: str = "T-QPLAN-01", routing: str = "CWELD", procs=(("P50", 10), ("P70", 20)), *, status: str = "배분",
                   crew: str = "WC150-A", wo_prefix: str | None = None, plan_start=date(2027, 1, 19)):
    """생산계획 하나와 공정 순서의 작업지시들. 반환 (plan, {공정코드: wo})."""
    from mes.modules.md.models import MdCrew, MdRouting
    from ..wo.helpers import make_plan, make_wo

    r = s.scalars(select(MdRouting).where(MdRouting.routing_cd == routing).order_by(MdRouting.routing_rev.desc())).first()
    pl = plant_of_crew(s, crew)
    plan = make_plan(s, plan_no, routing_seq=r.routing_seq, plant_seq=pl)
    c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew)).one()
    wos = {}
    for i, (pc, step) in enumerate(procs, start=1):
        no = f"{wo_prefix or plan_no[-6:].replace('-', '')}{i:02d}"
        wos[pc] = make_wo(s, plan, f"TW{no}"[:20], pc, status, step_no=step, crew_seq=c.crew_seq, plan_start=plan_start,
                          plan_end=plan_start)
    return plan, wos


def make_rework_wo(s, plan, orig, no: str, proc_cd: str = "P50", status: str = "배분"):
    from mes.modules.md.models import MdCrew
    from ..wo.helpers import make_wo

    c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    return make_wo(s, plan, no, proc_cd, status, step_no=None, rework_step=1, orig_wo_seq=orig.wo_seq,
                   work_kind=code("6011", "재작업", session=s), crew_seq=c.crew_seq, plan_start=date(2027, 1, 19))


def flow_acts(s, *, a10=("이 공정 시작", "H", "R", None), a20=("이음 단위", "H", "R", None), a30=("다음 공정 시작", "H", "W", "R"),
              a40=("이 공정 시작", None, "H", None)) -> list[dict]:
    """시험 템플릿 활동: 10 착수 서류 검토(P50), 20 용접부 육안(P50, VT), 30 방사선투과(P70, RT), 40 보수(발생 시)(P50). 각 (막는대상, 자체, 공인검사원, 발주처)."""
    rows = []
    for no, name, kind, proc, item, spec in ((10, "착수 서류 검토", "서류검토", "P50", None, a10), (20, "용접부 육안", "공정검사", "P50", "VT", a20),
                                             (30, "방사선투과검사", "비파괴검사", "P70", "RT", a30), (40, "보수 용접(발생 시)", "보수(발생 시)", "P50", None, a40)):
        if spec is None:
            continue
        rows.append(act(s, no, name, kind, proc=proc, item=item, block=spec[0], self_=spec[1], ai=spec[2], owner=spec[3]))
    return rows


def make_witness(s, name: str = "T문검사", party: str = "공인검사원", pjt_no: str | None = None) -> int:
    from mes.modules.qi.models import QiWitness

    w = QiWitness(witness_name=name, cust_seq=make_cust(s), insp_party=code("6032", party, session=s), pjt_no=pjt_no, use_yn=True,
                  cert_text="시험")
    s.add(w)
    s.flush()
    return w.witness_seq


def make_flow_itp(s, plan, acts=None, *, tpl_cd: str = "TT-QFLOW", confirm: bool = True):
    """시험 템플릿(유효)으로 ITP를 만들고(`confirm`이면) 확정까지: 검토 요청 → 승인 → 공인검사원 검토 기록 → (A가 있으면) 발주처 승인 기록."""
    from mes.modules.qi import itp_services as its

    t = s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == tpl_cd)).first()
    if t is None:
        t = make_valid_tpl(s, tpl_cd, "CWELD", acts if acts is not None else flow_acts(s))
    itp = its.itp_create(plan.plan_seq, t.tpl_seq, session=s)
    if confirm:
        confirm_itp(s, itp)
    return itp


def confirm_itp(s, itp):
    from mes.modules.qi import itp_services as its

    its.itp_submit(itp.itp_seq, session=s)
    its.itp_approve(itp.itp_seq, session=s)
    if its.status_name(itp, s) == "공인검사원검토":
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T문검사A", "공인검사원"), date(2027, 1, 10), "hold 지정", make_attach(s, "qi_itp"), session=s)
    if its.status_name(itp, s) == "발주처승인대기":
        its.itp_owner_approve(itp.itp_seq, make_witness(s, "T한발주", "발주처"), date(2027, 1, 10), make_attach(s, "qi_itp"), session=s)
    return itp


def act_of(s, itp, sort_no: int):
    from mes.modules.qi.models import QiItpAct

    return s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.sort_no == sort_no)).one()


def run_of(s, itp, sort_no: int, party: str, wo=None):
    from mes.modules.qi import point_services as ps

    a = act_of(s, itp, sort_no)
    return ps.ensure_run(a.act_seq, party, wo.wo_seq if wo is not None else None, session=s)


def make_insp(s, wo, act=None, *, no: str, party: str = "자체", mode: str = "검사원", stage: str = "해당없음", status: str = "확정",
              judge: str = "합격", items=("VT",), d=date(2027, 1, 17), run=None, req_seq=None, result_seq=None, confirmed_by=None,
              witness_seq=None, link=None):
    """검사 기록 행(검사 기록 에이전트가 만들 것을 시험 자료로). `items`는 검사항목 코드."""
    from mes.modules.qi.models import QiInsp, QiInspItem

    i = QiInsp(insp_no=no, plant_seq=wo.plant_seq, insp_date=d, insp_form=code("5512", "공정검사", session=s), mode=code("5511", mode, session=s),
               stage=code("5510", stage, session=s), wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
               act_seq=act.act_seq if act is not None else None, run_seq=run.run_seq if run is not None else None, req_seq=req_seq,
               insp_party=code("6032", party, session=s), report_no=no, repair_rev=0, judge=code("6034", judge, session=s) if judge else None,
               status=code("5509", status, session=s), correct_cnt=0, sec_grade=wo.sec_grade, data_origin=wo.data_origin,
               result_seq=result_seq, confirmed_by=confirmed_by, witness_seq=witness_seq, link_insp_seq=link.insp_seq if link is not None else None)
    s.add(i)
    s.flush()
    for n, cd in enumerate(items, start=1):
        s.add(QiInspItem(insp_seq=i.insp_seq, insp_item_seq=item_seq(s, cd), sort_no=n, item_judge=code("6034", judge or "합격", session=s)))
    s.flush()
    return i


def nt_count(s, rule_cd: str) -> int:
    from mes.modules.nt.models import NtItem, NtRule

    r = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
    return len(list(s.scalars(select(NtItem).where(NtItem.rule_seq == r.rule_seq))))


def make_wo_late(s, plan, no: str, proc_cd: str, step: int, status: str = "배분"):
    """확정 뒤에 받은 작업지시(같은 계획의 다른 공정)."""
    from mes.modules.md.models import MdCrew

    from ..wo.helpers import make_wo

    c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    return make_wo(s, plan, no, proc_cd, status, step_no=step, crew_seq=c.crew_seq, plan_start=date(2027, 1, 19))
