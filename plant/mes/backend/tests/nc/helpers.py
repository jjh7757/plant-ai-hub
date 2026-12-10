"""05 부적합 시험 도우미. 검사 기록 시험의 장면(`tests/qi/helpers.rec_scene`)에 `보수(발생 시)` 활동(공인검사원 H)을 더한 ITP를 쓰고,
**진짜** 비파괴검사 묶음 확정(04 `joint_set_inspected` 포함)으로 불합격과 부적합 자동 초안을 만든다. 번호는 `TQ{tag}-CW-…`(시연과 겹치지 않음)."""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.nc import ncr_services as ns
from mes.modules.nc.models import NcNcr
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiItpTpl

from ..qi.helpers import act, item_seq, make_attach, make_reader, make_valid_tpl, make_witness, make_xray, rec_acts, rec_scene

SYS = Actor(who=None, user_seq=1, channel="관리화면")
ERP_KEYS = {"ncr_no", "seq_no", "issue_date", "wo_no", "proc_cd", "found_insp_no", "target_desc", "content", "defect_type_cd", "defect_cause_cd",
            "disp_kind", "disp_confirmed", "repair_rev", "status", "closed_date", "close_kind", "lot_no", "item_no", "qty", "pjt_no", "unit_no",
            "wbs_key", "sec_grade", "data_origin"}


def nc_acts(s) -> list[dict]:
    """검사 기록 시험 템플릿(20 육안·30 RT) + 70 보수 용접(발생 시)(P50, 공인검사원 H, 막는대상 이 공정 시작 — 3.3절 견본)."""
    return rec_acts(s) + [act(s, 70, "보수 용접(발생 시)", "보수(발생 시)", proc="P50", block="이 공정 시작", ai="H")]


def scene(s, tag: str, *, n_joints: int = 3, fail=(1,), confirm: bool = True, defect: str = "DT03"):
    """생산계획(CWELD) + 확정 ITP + 이음 `n_joints`개 + 판독자·장비 + RT 묶음(`fail`의 순번 이음 불합격). `confirm`이면 진짜로 확정한다.
    반환 `SimpleNamespace(sc, reader, insp, joints, fails, drafts)` — `drafts` = 자동 초안의 부적합 키 목록(이음 순)."""
    if s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == "TT-QREC")).first() is None:
        make_valid_tpl(s, "TT-QREC", "CWELD", nc_acts(s))
    sc = rec_scene(s, tag, n_joints=n_joints)
    reader = make_reader(s, f"TNR{tag}"[:10])
    gauge = make_xray(s, sc.wos["P70"].plant_seq, f"TG-XR-{tag}"[:20])
    ra = Actor(who=None, user_seq=1, worker_seq=reader)
    b = nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "joints": [{"joint_seq": j.joint_seq} for j in sc.joints],
                              "technique": "X선 이중벽 단일상", "gauge_no": gauge, "media_kind": "디지털(CR·DR)"}, actor=ra, session=s)
    insp_seq = b["head"]["insp_seq"]
    nde.nde_shots(insp_seq, [{"joint_seq": j.joint_seq, "media_no": f"{j.joint_no[-3:]}-1", "files": [{"name": "img.png", "data_b64": "iVBORw0KGgo="}]}
                             for j in sc.joints], actor=ra, session=s)
    fails = [sc.joints[i] for i in fail]
    reads = [{"joint_seq": j.joint_seq, "judge": "불합격", "defect_type_cd": defect, "ind_location": "루트, 3시 방향", "ind_size_mm": "6.0", "ind_cnt": 1}
             if j in fails else {"joint_seq": j.joint_seq, "judge": "합격"} for j in sc.joints]
    nde.nde_reads(insp_seq, reads, actor=ra, session=s)
    out = SimpleNamespace(sc=sc, reader=reader, ra=ra, insp=insp_seq, joints=sc.joints, fails=fails, drafts=[], gauge=gauge)
    if confirm:
        r = ins.insp_confirm(insp_seq, actor=ra, session=s)
        out.confirm = r
        out.drafts = [d["ncr_seq"] for d in r["ncr_drafts"] if d.get("ncr_seq")]
    return out


def ncr(s, seq: int) -> NcNcr:
    return s.get(NcNcr, seq)


def issued(s, x, i: int = 0) -> NcNcr:
    """자동 초안 i번째를 시스템으로 발행."""
    ns.ncr_issue(x.drafts[i], SYS, session=s)
    return ncr(s, x.drafts[i])


def sign(s) -> int:
    return make_attach(s, "nc_consent")


def decide_and_consent(s, n: NcNcr, *, disp: str = "보수", ai_name: str = "T문해성", cond: str | None = None) -> NcNcr:
    """보수 결정 → 공인검사원 동의(서명본) → 처리중/재작업지시대기."""
    ns.ncr_decide(n.ncr_seq, {"disp_kind": disp, "disp_basis": "결함 제거 후 보수 용접, 보수부 RT 100%", "defect_cause_cd": None}, SYS, session=s)
    w = make_witness(s, ai_name, "공인검사원")
    ns.ncr_consent(n.ncr_seq, {"witness_seq": w, "answer": "조건부동의" if cond else "동의", "conditions": cond, "attach_group_seq": sign(s)}, SYS, session=s)
    return n


def rework(s, x, no: str):
    """결함을 만든 작업지시(P50)의 재작업지시(02 받은 것 흉내 — 받는 처리 자체는 데모 시험이 진짜로 돈다)."""
    from ..qi.helpers import make_rework_wo

    return make_rework_wo(s, x.sc.plan, x.sc.wos["P50"], no)


def insp_of(s, seq: int) -> QiInsp:
    return s.get(QiInsp, seq)


def step(s, n: NcNcr) -> tuple[str | None, str | None]:
    from plant_common.codes import code_name

    s.refresh(n)
    return (code_name(n.status) if n.status else None), code_name(n.detail_step)


def cd(major: str, name: str) -> str:
    return code(major, name)
