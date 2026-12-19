"""IF-PMS-08 송신(품질 현황: 공정검사 결과·부적합) 경로와 본문 (ERP 04 9.1절, 연동 계약 4.2절, PMS 05 6.6·6.7·7.3절).

보내는 주소는 03(자재)과 같은 `POST /if/v1/pms/procurement-quality`다. 대기열의 연동 키는 프로젝트마다 `QC:{프로젝트번호}`로 두어(03은 `MAT:{프로젝트번호}`)
서로의 대기 건을 취소하는 일이 없게 한다. 같은 키의 아직 보내지 않은 옛 건은 `enqueue`가 취소하므로 본문은 늘 그 프로젝트의 **전체 품질 현황**이다
(부적합 수신 때 보내는 즉시 건도, 매일 예약 건도 같은 모양이다).

본문(PMS 세션이 정한 모양 그대로. 상태·처리유형·판정 이름은 ERP 6034·6035·6036의 이름과 같아 바꾸지 않는다):

```
{"kind": "quality", "batch_id": "QC20261208-312", "pjt_no": "HRS-260202-001", "sec_grade": 2, "data_origin": 1, "rows": [행, ...]}
```

`batch_id`는 본문 전체의 순번이다(자재 본문의 `PU{YYYYMMDD}-{실행 순번}`과 같은 꼴): `QC{쌓은 날 YYYYMMDD}-{대기열 건의 순번}`. 대기열 순번은 ERP가 건을 쌓을 때마다 커지고 예약 건도 부적합 수신 때의 즉시 건도
같은 순번을 쓰므로, PMS는 이미 반영한 것보다 작은 번호의 본문을 옛 것이 뒤늦게 온 것으로 알고 건너뛴다. 대기열 건을 쌓은 뒤에야 순번을 알 수 있어 쌓은 직후 본문에 적어 넣는다.

행은 `row_type`으로 둘이다.
- `"insp"`(검사번호 하나에 한 줄, 검사항목 줄들을 합친다): `insp_no`, `task_key`(= ERP `wbs_key`), `unit_no`, `proc_name`, `judge`(검사판정 이름), `insp_date`, `insp_party`(검사주체 이름),
  `report_no`, `repair_rev`, `ncr_no`, `sec_grade`, `data_origin`.
- `"ncr"`: `ncr_no`, `found_insp_no`, `task_key`, `unit_no`, `proc_name`, `disp_kind`(처리유형 이름, 없으면 null), `status`, `issue_date`, `content`, `target_desc`, `defect_type`, `defect_cause`,
  `repair_rev`, `qty`(문자열), `rework_wo_no`, `closed_date`, `notice_no`(MES 통지 순번 `mes_seq_no`), `sec_grade`, `data_origin`.

본문 머리의 `sec_grade`·`data_origin`은 줄들 가운데 가장 높은 값이다(줄마다도 싣는다). 날짜는 `YYYY-MM-DD`.
연동 키는 프로젝트 하나에 `QC:{프로젝트번호}` 한 건이고 본문이 그 프로젝트의 **모든** 검사·부적합 줄을 담는다(같은 키의 보내지 않은 옛 건은 `enqueue`가 취소하므로 줄을 잃지 않는다).
"""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.integration.outbox import enqueue, outbound

from ...pd.models import PdProc, PdWorkorder
from ...pj import services as pj
from ...pj.models import PjUnit
from ..models import QcDefectCause, QcDefectType, QcNcr, QcProcInsp

IF_NO = "IF-PMS-08"
PATH = "/if/v1/pms/procurement-quality"
outbound(IF_NO, path=PATH)


def if_key(pjt_no: str) -> str:
    return f"QC:{pjt_no}"


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _qstr(v) -> str | None:
    return None if v is None else format(Decimal(str(v)).normalize(), "f")


def has_quality_rows(s: Session, pjt_seq: int) -> bool:
    return (s.scalars(select(QcProcInsp.proc_insp_seq).where(QcProcInsp.pjt_seq == pjt_seq).limit(1)).first() is not None
            or s.scalars(select(QcNcr.ncr_seq).where(QcNcr.pjt_seq == pjt_seq).limit(1)).first() is not None)


def project_seqs_with_quality(s: Session) -> list[int]:
    seqs = {x for x in s.scalars(select(QcProcInsp.pjt_seq).distinct()) if x is not None}
    seqs |= {x for x in s.scalars(select(QcNcr.pjt_seq).distinct()) if x is not None}
    return sorted(seqs)


def build_payload(s: Session, pjt_seq: int) -> dict | None:
    """프로젝트 하나의 품질 현황 본문. 프로젝트를 찾을 수 없으면 `None`."""
    p = pj.current_project(s, pjt_seq)
    if p is None:
        return None
    units = {u.unit_seq: u.unit_no for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq))}
    procs = {x.proc_seq: x.proc_name for x in s.scalars(select(PdProc))}
    wo_no = {w.wo_seq: w.wo_no for w in s.scalars(select(PdWorkorder).where(PdWorkorder.pjt_seq == pjt_seq))}
    dtype = {d.defect_type_seq: d.defect_type_name for d in s.scalars(select(QcDefectType))}
    dcause = {d.defect_cause_seq: d.defect_cause_name for d in s.scalars(select(QcDefectCause))}

    by_no: dict[str, list[QcProcInsp]] = {}
    for r in s.scalars(select(QcProcInsp).where(QcProcInsp.pjt_seq == pjt_seq).order_by(QcProcInsp.mes_insp_no, QcProcInsp.proc_insp_seq)):
        by_no.setdefault(r.mes_insp_no, []).append(r)
    rows: list[dict] = []
    for no, rs in by_no.items():
        r = rs[0]
        ncr_no = None
        if r.ncr_seq:
            n = s.get(QcNcr, r.ncr_seq)
            ncr_no = n.ncr_no if n else None
        rows.append({
            "row_type": "insp", "insp_no": no, "task_key": r.wbs_key, "unit_no": units.get(r.unit_seq), "proc_name": procs.get(r.proc_seq),
            "judge": code_name(r.insp_judge), "insp_date": _iso(r.insp_date), "insp_party": code_name(r.insp_party), "report_no": r.report_no,
            "repair_rev": r.repair_rev, "ncr_no": ncr_no, "sec_grade": max((x.sec_grade or 0) for x in rs) or None, "data_origin": r.data_origin})
    for n in s.scalars(select(QcNcr).where(QcNcr.pjt_seq == pjt_seq).order_by(QcNcr.issue_date, QcNcr.ncr_no)):
        rows.append({
            "row_type": "ncr", "ncr_no": n.ncr_no, "found_insp_no": n.found_insp_no, "task_key": n.wbs_key, "unit_no": units.get(n.unit_seq),
            "proc_name": procs.get(n.proc_seq), "disp_kind": code_name(n.disp_kind), "status": code_name(n.status), "issue_date": _iso(n.issue_date),
            "content": n.content, "target_desc": n.target_desc, "defect_type": dtype.get(n.defect_type_seq), "defect_cause": dcause.get(n.defect_cause_seq),
            "repair_rev": n.repair_rev, "qty": _qstr(n.qty), "rework_wo_no": wo_no.get(n.rework_wo_seq) or _wo_no(s, n.rework_wo_seq),
            "closed_date": _iso(n.closed_date), "notice_no": n.mes_seq_no, "sec_grade": n.sec_grade, "data_origin": n.data_origin})
    # 본문의 자료 속성은 프로젝트와 줄들 가운데 가장 높은 값이다(10-ERP 00 개요 4.6절)
    grades = [x["sec_grade"] for x in rows if x["sec_grade"] is not None] + ([p.sec_grade] if p.sec_grade is not None else [])
    origins = [x["data_origin"] for x in rows if x["data_origin"] is not None] + ([p.data_origin] if p.data_origin is not None else [])
    return {"kind": "quality", "pjt_no": p.pjt_no, "sec_grade": max(grades) if grades else None,
            "data_origin": max(origins) if origins else None, "rows": rows}


def _wo_no(s: Session, wo_seq: int | None) -> str | None:
    if not wo_seq:
        return None
    w = s.get(PdWorkorder, wo_seq)
    return w.wo_no if w else None


def _was_queued(s: Session, pjt_no: str) -> bool:
    """그 프로젝트의 품질 현황 건(`QC:{프로젝트번호}`)이 취소되지 않은 채 대기열에 있는가(대기·보냄·실패 모두)."""
    from plant_common.codes import code

    from ...ifm.models import IfOutbox

    cancel = code("1010", "취소", session=s)
    return s.scalars(select(IfOutbox.outbox_seq).where(IfOutbox.if_no == IF_NO, IfOutbox.if_key == if_key(pjt_no), IfOutbox.state != cancel).limit(1)).first() is not None


def enqueue_quality(s: Session, pjt_seq: int | None, *, job_run_seq: int | None = None) -> bool:
    """프로젝트의 품질 현황을 대기열에 쌓는다(저장·수신과 같은 트랜잭션). 프로젝트가 없으면 쌓지 않고 `False`.

    보낼 줄이 없어도(마지막 검사·부적합이 사라진 취소) 그 프로젝트의 품질 현황을 **이미 쌓은 적이 있으면** 빈 `rows` 본문을 쌓는다. 같은 연동 키 `QC:{프로젝트번호}`의
    아직 보내지 않은 옛 건은 `enqueue`가 새 건으로 바꾼다. 쌓은 적이 없는 프로젝트는 빈 본문을 쌓지 않는다.
    """
    if not pjt_seq:
        return False
    body = build_payload(s, pjt_seq)
    if body is None:
        return False
    if not body["rows"] and not _was_queued(s, body["pjt_no"]):
        return False
    row = enqueue(IF_NO, if_key(body["pjt_no"]), body, src=("pj_project", pjt_seq), sec_grade=body["sec_grade"], session=s, job_run_seq=job_run_seq)
    # 본문 전체의 순번: 대기열 건의 순번은 쌓은 뒤에야 알므로 쌓은 직후 본문 머리에 적는다(PMS가 옛 본문을 거르는 데 쓴다)
    row.payload = json.dumps({**body, "batch_id": f"QC{clock.today():%Y%m%d}-{row.outbox_seq}"}, ensure_ascii=False, default=str)
    s.flush()
    return True
