"""03 자재(mt) 시험 도우미. 본문은 ERP가 실제로 보내는 모양(`erp/modules/pj/interfaces/mes_material_issue.py`)이다.
시험 번호는 시연 seed(`MI202612180003`, 출고 `202612180004`, LotNo `HB2611-A1-0457`)와 겹치지 않게 `TO…`·`TL…`·`T-HEAT…`로 짓는다."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdItem, MdPlant, MdWh
from mes.modules.mt.models import MtIdtag, MtIssue, MtIssueLog, MtPiece

PATH = "/if/v1/mes/material-issues"
TUBE = "RM-TB-213T22-3840"  # 단위 M, Lot 관리 (md seed)
WELD = "CM-ER70S2-24"  # 용접재료(단위 KG, Lot 관리)
NOW = datetime(2027, 1, 18, 9, 0, 0)


def plant_cd() -> str:
    return "P1"


def wh_cd(db) -> str:
    with db() as s:
        p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()
        return s.scalars(select(MdWh).where(MdWh.plant_seq == p.plant_seq, MdWh.use_yn == True).order_by(MdWh.wh_seq)).first().wh_cd  # noqa: E712


def row(serl: int = 1, seq: int = 1, *, kind: str = "출고", wo_no: str | None = None, item: str = TUBE, lot: str = "TL-LOT-0001",
        heat: str | None = "T-HEAT-A1", cert: str | None = "T-MTC-0001", qty="24.00000", unit: str = "M", wh: str = "P1-WH", grade: int = 2,
        origin: int = 1, files: list | None = None, pjt: str | None = "HRS-260302-001", unit_no: str | None = "2") -> dict:
    return {"out_serl": serl, "seq_no": seq, "out_kind": kind, "wo_no": wo_no, "pjt_no": pjt, "unit_no": unit_no, "item_no": item, "lot_no": lot,
            "heat_no": heat, "mill_cert_no": cert, "qty": qty, "unit_cd": unit, "wh_cd": wh, "sec_grade": grade, "data_origin": origin,
            "files": files if files is not None else []}


def body(out_no: str, rows: list[dict], *, biz: str | None = "P1", out_date: str = "2027-01-18") -> dict:
    return {"out_no": out_no, "biz_unit_cd": biz, "out_date": out_date, "rows": rows}


def send(erp_call, db, out_no: str, rows: list[dict], *, rid: str | None = None, **kw):
    """`rows`의 `wh_cd`가 `P1-WH`이면 시연 공장 P1의 첫 창고로 바꿔 보낸다."""
    wh = wh_cd(db)
    for r in rows:
        if r.get("wh_cd") == "P1-WH":
            r["wh_cd"] = wh
    return erp_call(PATH, body(out_no, rows, **kw), request_id=rid or str(uuid.uuid4()), allow=["IF-MES-09"])


def get_issue(db, out_no: str, serl: int = 1) -> MtIssue:
    with db() as s:
        i = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == out_no, MtIssue.erp_out_serl == serl)).first()
        if i is not None:
            s.expunge(i)
        return i


def logs(db, out_no: str) -> list[MtIssueLog]:
    with db() as s:
        rows = list(s.scalars(select(MtIssueLog).where(MtIssueLog.erp_out_no == out_no).order_by(MtIssueLog.log_seq)))
        for r in rows:
            s.expunge(r)
        return rows


def receive_tag(db, out_no: str = "TO20260001", *, qty: str = "24", worker: int = 1, heat: str | None = "T-HEAT-A1", verified: bool = True,
                item: str = TUBE, lot: str = "TL-LOT-0001", unit: str = "M", wo_no: str | None = None):
    """직접 DB로 출고 통지 → 수령 → 식별표 발행(+대조완료)을 만들어 `(issue_seq, tag_seq, tag_no)`를 돌려준다. 수신 흐름이 아닌 시험이 쓴다."""
    from mes.modules.mt import tag_services as ts

    with db() as s:
        p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()
        it = s.scalars(select(MdItem).where(MdItem.item_no == item)).one()
        wh = s.scalars(select(MdWh).where(MdWh.plant_seq == p.plant_seq).order_by(MdWh.wh_seq)).first().wh_cd
        iss = MtIssue(plant_seq=p.plant_seq, erp_out_no=out_no, erp_out_serl=1, out_kind=code("3510", "출고", session=s), seq_no=1,
                      out_date=NOW.date(), item_seq=it.item_seq, lot_no=lot, heat_no=heat, mill_cert_no="T-MTC-0001", qty=Decimal(qty),
                      unit_cd=unit, out_wh_cd=wh, sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s),
                      attach_group_seq=None, file_count=0, recv_kind=code("3518", "원자재", session=s),
                      recv_status=code("3509", "수령대기", session=s), first_recv_at=NOW, last_recv_at=NOW, if_request_id="TEST",
                      pjt_no="HRS-260302-001", unit_no="2")
        s.add(iss)
        s.flush()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=worker, session=s)
        t = ts.mt_tag_issue(iss.issue_seq, [qty], worker_seq=worker, session=s)[0]
        if verified:
            ts.mt_tag_verify(t["tag_seq"], heat or "X", heat or "X", worker_seq=worker, photo_group_seq=1, session=s)
        return iss.issue_seq, t["tag_seq"], t["tag_no"]


def make_open_result(db, plan_no: str = "TL-PLAN-9001", wo_no: str = "TL00000001", *, crew: bool = True) -> tuple[int, int]:
    """시험 생산계획·작업지시·열린 실적(작업중)을 만들고 `(wo_seq, result_seq)`를 돌려준다."""
    from ..pp.test_services import _result
    from ..wo.helpers import make_plan, make_wo, wc_and_crew

    with db() as s:
        plan = make_plan(s, plan_no)
        wc, cr = wc_and_crew(s)
        kw = dict(crew_seq=cr.crew_seq, disp_wc_seq=wc.wc_seq) if crew else {}
        wo = make_wo(s, plan, wo_no, "P10", "진행", **kw)
        res = _result(s, wo, "WR" + wo_no, "작업중", end_at=None)
        return wo.wo_seq, res.result_seq


def notices(db, rule_cd: str) -> list:
    from mes.modules.nt.models import NtItem, NtRule

    with db() as s:
        seq = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == rule_cd))
        rows = list(s.scalars(select(NtItem).where(NtItem.rule_seq == seq).order_by(NtItem.item_seq)))
        for r in rows:
            s.expunge(r)
        return rows


def p1_seq(db) -> int:
    with db() as s:
        return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq


def user_as(make_user, login_as, user_id: str, groups, *, plant: str = "P1"):
    """그룹 구성원(시연 공장 P1 읽기·쓰기 데이터 권한)으로 로그인한 클라이언트. `c.worker_seq`가 붙는다."""
    u = make_user(user_id, groups, plant=plant)
    c = login_as(user_id)
    c.worker_seq, c.user_seq = u.worker_seq, u.user_seq
    return c


def screen_post(c, program: str, path: str, body: dict | None = None, *, module: str = "mt"):
    return c.post(f"/api/v1/mes/{module}/{program}/{path}", json=body or {}, headers={"X-CSRF-Token": c.headers.get("X-CSRF-Token", "")})
