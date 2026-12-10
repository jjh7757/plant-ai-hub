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


# ---------------------------------------------------------------- 검사 기록(검사 기록 에이전트, 2026-12-09): 이음·계측기·판독자가 있는 시험 장면
# 번호는 `TQ…`(이음 `TQ{tag}-CW-001`), 계측기 `TG-…`. 시각은 부른 쪽이 고정한다(보통 `d0118`).


def rec_acts(s, *, rt=("다음 공정 시작", "H", "R", "R"), hydro=False) -> list[dict]:
    """검사 기록 시험 템플릿: 20 용접부 육안(P50, VT, 자체 H), 30 방사선투과(P70, RT — 개요 견본처럼 자체 H·공인검사원 R·발주처 R).
    `hydro`면 40 수압시험(P80, HYDRO, 자체 H·공인검사원 H·발주처 W, 최소 유지 30분, 계수 1.5)."""
    rows = [act(s, 20, "용접부 육안", "공정검사", proc="P50", item="VT", block="이음 단위", self_="H", ai="R"),
            act(s, 30, "방사선투과검사", "비파괴검사", proc="P70", item="RT", block=rt[0], self_=rt[1], ai=rt[2], owner=rt[3])]
    if hydro:
        from decimal import Decimal

        rows.append(act(s, 40, "수압시험", "수압시험", proc="P80", item="HYDRO", block="다음 공정 시작", self_="H", ai="H", owner="W",
                        hold_min=30, hydro_factor=Decimal("1.5")))
    return rows


def rec_scene(s, tag: str, *, n_joints: int = 3, hydro: bool = False, itp: bool = True):
    """생산계획 하나(CWELD: P50 용접 → P70 비파괴, `hydro`면 + P80 수압) + 확정 ITP + P50 작업지시의 이음 `n_joints`개(용접 완료, RT 100% 요구 대기).
    `SimpleNamespace(plan, wos{공정: wo}, itp, joints[WdJoint])`."""
    from types import SimpleNamespace

    from mes.modules.wd.models import WdWeld

    from ..wd.helpers import _add_nde, make_joint, make_pass, make_wps

    # 순서는 공정흐름의 순서(md_routing_step)와 같게: CWELD P50(10)·P70(20), MODULE P40(10)·P50(20)·P70(30)·P80(40)
    procs = (("P50", 20), ("P70", 30), ("P80", 40)) if hydro else (("P50", 10), ("P70", 20))
    routing = "MODULE" if hydro else "CWELD"
    plan, wos = make_flow_plan(s, f"T-QR-{tag}", routing, procs=procs, wo_prefix=f"Q{tag}")
    tpl_cd = f"TT-QREC{'H' if hydro else ''}"
    if itp and s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == tpl_cd)).first() is None:
        make_valid_tpl(s, tpl_cd, routing, rec_acts(s, hydro=hydro))
    it = make_flow_itp(s, plan, tpl_cd=tpl_cd) if itp else None
    w = make_wps(s, f"WPS-TQ-{tag}")
    joints = []
    for n in range(1, n_joints + 1):
        j = make_joint(s, w.rev, w.combos[0], f"TQ{tag}-CW-{n:03d}", wo=wos["P50"], status="검사대기")
        make_pass(s, j)
        wd = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq)).one()
        wd.status = code("4522", "완료", session=s)
        _add_nde(s, j)
        joints.append(j)
    s.flush()
    return SimpleNamespace(plan=plan, wos=wos, itp=it, joints=joints)


def make_reader(s, emp_no: str = "TQREAD1", level: str = "Level II", method: str = "RT", *, plant: str = "TP1") -> int:
    """판독 자격(7.8절)이 있는 검사원 작업자(그룹 INSPECTOR). 작업자 키."""
    from ..conftest import _add_worker

    w = _add_worker(s, emp_no, plant=plant, ext=False, groups=("INSPECTOR",), pop=True, work_status="재직", employ_type=None, job=None,
                    contract_from=None, contract_to=None, name=f"판독{emp_no[-2:]}", email=None)
    make_cert(s, w, method, level, no=f"TC-{emp_no}-{method}")
    return w


def make_xray(s, plant_seq: int, no: str = "TG-XR-01", *, valid: bool = True):
    """비파괴검사 장비 계측기(유효하면 2026-07-01 교정·2027-06-30까지, 아니면 2026-01-10까지로 만료)."""
    from datetime import date

    from ..cl.helpers import make_calib, make_gauge

    make_gauge(s, plant_seq, no, kind="방사선장비", rng=(0, 300), unit="kV")
    make_calib(s, no, date(2026, 7, 1) if valid else date(2025, 7, 10), due=date(2027, 6, 30) if valid else date(2026, 1, 10))
    return no


def make_pgauge(s, plant_seq: int, no: str, *, top: int = 40, valid: bool = True):
    from datetime import date

    from ..cl.helpers import make_calib, make_gauge

    make_gauge(s, plant_seq, no, kind="압력계", rng=(0, top), unit="MPa")
    make_calib(s, no, date(2026, 9, 15) if valid else date(2025, 7, 10), due=date(2027, 3, 14) if valid else date(2026, 1, 10))
    return no


def outbox_rows(s, if_key: str | None = None, *, if_no: str = "IF-MES-07") -> list[dict]:
    """대기열 행(쌓은 순서): `{if_key, seq_no, state, path, body}`."""
    import json

    from plant_common.codes import code_name

    from mes.modules.ifm.models import IfOutbox

    q = select(IfOutbox).where(IfOutbox.if_no == if_no).order_by(IfOutbox.outbox_seq)
    out = []
    for o in s.scalars(q):
        if if_key and o.if_key != if_key:
            continue
        out.append({"if_key": o.if_key, "seq_no": o.seq_no, "state": code_name(o.state), "path": o.path, "body": json.loads(o.payload or "{}")})
    return out


# ---------------------------------------------------------------- POP 검사 기록 시험 (P05-03·04·06)


def pop_env(monkeypatch, db):
    """POP 검사 기록 시험의 바탕: H 대기 없음(시작 막지 않게), 무입력 로그아웃 늘림, 시각 2027-01-19 08:00(WC150-A 주간)."""
    from mes.modules.qi import services as qi_s

    from ..pp.helpers import D0, freeze, long_idle

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    long_idle(db)
    freeze(D0)


def pop_start(db, wo_seq: int, worker: int, client) -> int:
    """그 단말·작업자로 실적을 시작한다. 실적 키."""
    from ..pp.helpers import start

    return start(db, wo_seq, worker, term=client.term_seq, crew=client.crew_seq)["result_seq"]
