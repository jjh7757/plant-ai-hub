"""품질(qc) 테스트가 같이 쓰는 도우미: 프로젝트 작업지시(공정 P50 용접·P70 비파괴검사), 공정검사 결과·부적합을 DB에 직접 넣는다.

```python
from .qckit import proj_wos, add_insp, add_ncr, sysc, mes_in   # mes_in은 가짜 MES 클라이언트 픽스처(tests/pd/plankit.py)
env = proj_wos(admin, db, "TQ1")     # {"pjt", "item", "plan", "wo": {"P50": 작업지시 값 사전, "P70": …}, "proc": {"P50": proc_seq …}}
add_insp(db, env, "P50", "VT", "합격", no="QI-T-001")
```
검사항목·공정별검사항목은 04 seed(`qc/seed/s695`)의 견본을 쓴다: P50 = VT(자체 필수), P70 = RT·UT·MT·PT(자체 필수).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.pd.models import PdProc
from erp.modules.qc.models import QcInspItem, QcNcr, QcProcInsp
from tests.pd.plankit import add_wbs, make_plan, make_producible_item, make_workorders, mes_in  # noqa: F401
from tests.pj.projectkit import make_confirmed_project

D0 = date(2027, 1, 5)


def sysc():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def proj_wos(admin, db, tag: str, qty: str = "2") -> dict:
    """프로젝트(호기 1) + 제작 품목 + 확정 계획 + 작업지시 둘(P50, P70)."""
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, f"{tag}-ITEM")
    wbs = add_wbs(db, pjt.pjt_seq)
    plan = make_plan(admin, db, item, qty, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)
    wos = make_workorders(admin, db, plan)
    with db() as s:
        procs = {p.proc_cd: p.proc_seq for p in s.scalars(select(PdProc))}
        seq_to_cd = {v: k for k, v in procs.items()}
    return {"pjt": pjt, "item": item, "plan": plan, "wbs": wbs, "wo": {seq_to_cd[w["proc_seq"]]: w for w in wos}, "proc": procs}


def add_insp(db, env: dict, proc_cd: str, item_cd: str, judge: str = "합격", *, no: str, party: str = "자체", rev: str | None = "R0",
             d: date = D0, seq: int = 1, insp_judge: str | None = None, ncr_seq: int | None = None, item_judge: str | None = None) -> None:
    """MES에서 받은 공정검사 한 줄(검사번호 × 검사항목)을 직접 넣는다. `judge`는 항목판정, 검사판정은 `insp_judge`(없으면 같은 값)."""
    wo = env["wo"][proc_cd]
    with sysc(), db() as s:
        it = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == item_cd)).one()
        s.add(QcProcInsp(
            mes_insp_no=no, insp_date=d, wo_seq=wo["wo_seq"], plan_seq=wo["plan_seq"], proc_seq=wo["proc_seq"],
            insp_kind=code("6031", "공정검사", session=s), insp_item_seq=it.insp_item_seq, item_judge=code("6034", item_judge or judge, session=s),
            insp_judge=code("6034", insp_judge or judge, session=s), insp_party=code("6032", party, session=s), repair_rev=rev,
            ncr_seq=ncr_seq, pjt_seq=env["pjt"].pjt_seq, unit_seq=env["pjt"].unit_seqs[0], wbs_key=env["wbs"], mes_seq_no=seq,
            recv_at=datetime(2027, 1, 5, 9, 0), biz_unit_seq=wo["biz_unit_seq"]))


def add_ncr(db, env: dict | None, ncr_no: str, *, proc_cd: str = "P50", status: str = "발행", found: str | None = None, **kw) -> int:
    """부적합을 직접 넣는다. `env`가 있으면 그 프로젝트의 작업지시(`proc_cd`)에 건다."""
    with sysc(), db() as s:
        base = {}
        if env is not None:
            wo = env["wo"][proc_cd]
            base = {"wo_seq": wo["wo_seq"], "proc_seq": wo["proc_seq"], "pjt_seq": env["pjt"].pjt_seq, "unit_seq": env["pjt"].unit_seqs[0],
                    "wbs_key": env["wbs"], "biz_unit_seq": wo["biz_unit_seq"]}
        n = QcNcr(ncr_no=ncr_no, issue_date=D0, status=code("6036", status, session=s), found_insp_no=found, mes_seq_no=1,
                  disp_confirmed=False, **{**base, **kw})
        s.add(n)
        s.flush()
        return n.ncr_seq


# ---------------------------------------------------------------- 수입검사: 03 납품(미검사) → 검사의뢰

def delv_env(db) -> dict:
    """프로젝트 + 호기 + 수입검사 대상 품목 둘(일반 `plain_it`, Lot 관리 `lot_it`)과 그 발주. 03 `test_FrmWPUPjtIn`의 `env`와 같은 모양."""
    from tests.pu.pu_helpers import biz_unit, cust, dept, emp, item, make_po, pj_unit, project, unit_ea, wh, ctx

    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        unit = unit_ea(s).unit_seq
        plain = item(s, "검사 튜브", in_insp_yn=True)
        lot_it = item(s, "검사 판재", in_insp_yn=True, is_lot=True)
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "wh": wh(s).wh_seq, "plain_it": plain.item_seq, "lot_it": lot_it.item_seq}
        for name in ("plain_it", "lot_it"):
            e["po_" + name] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=e[name], unit_code=unit, cust_seq=e["c1"], qty="100")
        return e


def make_delv(c, env: dict, key: str, qty: str = "100", **kw) -> tuple[int, int]:
    """미검사 납품을 03 화면으로 저장한다(검사의뢰가 생긴다). (delv_seq, serl)."""
    from tests.pu.pu_helpers import delv_head, delv_row

    r = c.post("/api/v1/pu/FrmWPUPjtDelv/save", json={"head": delv_head(env), "sheets": {"items": [delv_row(env, env[key], qty, **kw)]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["delv_seq"], 1


def req_of(db, dk: tuple[int, int]):
    """그 납품 행의 검사의뢰 값 사전."""
    from erp.modules.qc.models import QcInspReq

    with db() as s:
        r = s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PUDELV", QcInspReq.src_seq == dk[0], QcInspReq.src_serl == dk[1])).one()
        return {c.name: getattr(r, c.name) for c in QcInspReq.__table__.columns}


# ---------------------------------------------------------------- 최종검사: 작업실적 → 검사의뢰

def final_req(db, env: dict, proc_cd: str = "P70", good: str = "2", *, no: str = "WR202701050101") -> dict:
    """그 공정 작업지시에 실적을 넣고 최종검사 의뢰를 만든다. `{result_seq, req_seq, wo}`."""
    from erp.modules.pd.models import PdWorkResult
    from erp.modules.qc import services
    from tests.pd.plankit import add_result

    wo = env["wo"][proc_cd]
    rs = add_result(db, wo["wo_seq"], good=good, no=no)
    with sysc(), db() as s:
        res = s.get(PdWorkResult, rs)
        res.pjt_seq, res.unit_seq, res.wbs_key = wo["pjt_seq"], wo["unit_seq"], wo["wbs_key"]
        req = services.create_insp_req(s, insp_kind="최종검사", src_kind="PDRES", src_seq=rs, item_seq=wo["item_seq"], req_qty=Decimal(good),
                                       req_date=D0, biz_unit_seq=wo["biz_unit_seq"], pjt_seq=wo["pjt_seq"], unit_seq=wo["unit_seq"])
    return {"result_seq": rs, "req_seq": req, "wo": wo}


def require_all(db, proc_cd: str = "P70") -> None:
    """그 공정의 검사항목을 모두 필수로 켠다. 기준 seed는 P70에서 RT만 필수다(04 3.3절). 필수 항목이 여럿일 때의 판정 규칙(7.6절)을 보는 테스트가 쓴다."""
    from erp.modules.qc.models import QcProcInspItem

    with sysc(), db() as s:
        proc = s.scalars(select(PdProc).where(PdProc.proc_cd == proc_cd)).one()
        for r in s.scalars(select(QcProcInspItem).where(QcProcInspItem.proc_seq == proc.proc_seq)):
            r.is_required = True


def pass_all_proc_inspections(db, env: dict, prefix: str = "QI-F") -> None:
    """P50·P70의 필수 검사항목을 모두 합격으로 넣는다(공정검사 최종판정 합격)."""
    add_insp(db, env, "P50", "VT", "합격", no=f"{prefix}-001")
    for i, cd in enumerate(("RT", "UT", "MT", "PT")):
        add_insp(db, env, "P70", cd, "합격", no=f"{prefix}-10{i}")
