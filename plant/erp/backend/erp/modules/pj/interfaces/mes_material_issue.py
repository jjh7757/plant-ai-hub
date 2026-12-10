"""IF-MES-09 자재출고 통지 송신 (ERP 02 S39 규칙 10·11, 9절, 연동 계약 4.3절, MES 03 9.2절).

- 대상은 출고구분 `프로젝트출고`인 출고뿐이다. `매출대상외출고`·`사급출고`는 보내지 않는다. 출고 하나가 한 요청이고 본문은 그 출고의 행 목록이다.
- 계기: 프로젝트자재출고(S39) 저장(새 행 `출고`)·행 수정(`출고`)·행 삭제(`출고취소`). 저장 처리가 같은 트랜잭션에서 `enqueue_issue`를 부른다.
- 연동 키는 출고번호. 대기열은 같은 키의 보내지 않은 옛 건을 취소하므로, 아직 못 보낸 옛 건의 행 가운데 이번 건에 없는 행은 이번 본문에 옮겨 싣는다
  (같은 행이면 통지 순번이 큰 쪽). 그래야 저장을 연달아 해도 출고취소 통지가 사라지지 않는다.
- 통지 순번(`rows[].seq_no`)은 출고번호 + 행마다 1부터 오르고 `pj_mat_out_row.mes_notice_seq`가 가진다. 행을 지울 때는 지우기 전 순번 + 1이다.
  지운 행의 번호를 새 행이 다시 쓰면(행 번호는 최대값 + 1) 순번이 처음으로 돌아가지 않도록 앞서 보낸 같은 행 번호의 순번 뒤에서 이어 간다.

본문 항목(키는 MES 03 9.2절):
`out_no`, `biz_unit_cd`, `out_date`, `rows[]` = {`out_serl`, `seq_no`, `out_kind`(출고·출고취소), `wo_no`, `pjt_no`, `unit_no`, `item_no`, `lot_no`, `heat_no`,
`mill_cert_no`, `qty`(기준단위 수량), `unit_cd`(기준단위), `wh_cd`, `sec_grade`, `data_origin`, `files`[{`file_name`, `file_size`, `file_hash`, `url`}]}.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import attach as attachmod
from plant_common.codes import code
from plant_common.integration.accounts import direction_code
from plant_common.integration.outbox import enqueue, outbound

from ...da.models import DaBizUnit, DaItem, DaUnit, DaWh
from ...ifm.models import IfOutbox
from ...lg.models import LgLot
from ...pd.models import PdWorkorder
from ..models import PjMatOut, PjMatOutRow, PjProject, PjUnit

IF_NO = "IF-MES-09"
KIND_OUT, KIND_CANCEL = "출고", "출고취소"
DEFAULT_GRADE, DEFAULT_ORIGIN = 1, 1

outbound(IF_NO, path="/if/v1/mes/material-issues")


def last_seq(s: Session, out_no: str, serl: int) -> int:
    """이 출고번호·행 번호로 이미 쌓은(보냄·대기·성공·실패·취소 모두) 통지의 가장 큰 순번. 없으면 0."""
    top = 0
    for ob in s.scalars(select(IfOutbox).where(IfOutbox.if_no == IF_NO, IfOutbox.if_key == out_no,
                                               IfOutbox.direction == direction_code("보냄"))):
        try:
            rows = json.loads(ob.payload or "{}").get("rows") or []
        except (TypeError, ValueError):
            continue
        for r in rows:
            if r.get("out_serl") == serl:
                top = max(top, int(r.get("seq_no") or 0))
    return top


def notice_row(s: Session, out: PjMatOut, row: PjMatOutRow, kind: str, seq: int) -> dict:
    """한 출고 행의 통지 본문(`rows[]` 한 칸). 행을 지우기 전에 부른다."""
    item = s.get(DaItem, row.item_seq)
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == row.pjt_seq, PjProject.is_current == True)).first() if row.pjt_seq else None  # noqa: E712
    u = s.get(PjUnit, row.unit_seq) if row.unit_seq else None
    wo = s.get(PdWorkorder, row.wo_seq) if row.wo_seq else None
    lot = s.get(LgLot, row.lot_seq) if row.lot_seq else None
    base = s.get(DaUnit, row.base_unit_seq) if row.base_unit_seq else None
    wh = s.get(DaWh, row.wh_seq) if row.wh_seq else None
    files = []
    for f in attachmod.list_files(lot.attach_group_seq if lot else None, session=s):
        files.append({"file_name": f.file_name, "file_size": f.file_size, "file_hash": f.file_hash,
                      "url": f"/if/v1/erp/files/{attachmod.file_key(f.attach_group_seq, f.serl)}"})
    grade = max(int(getattr(p, "sec_grade", None) or DEFAULT_GRADE), int(getattr(item, "sec_grade", None) or DEFAULT_GRADE))
    return {
        "out_serl": row.serl, "seq_no": seq, "out_kind": kind, "wo_no": wo.wo_no if wo else None,
        "pjt_no": p.pjt_no if p else None, "unit_no": u.unit_no if u else None, "item_no": item.item_no if item else None,
        "lot_no": lot.lot_no if lot else None, "heat_no": lot.heat_no if lot else None,
        "mill_cert_no": lot.mill_cert_no if lot else None, "qty": row.base_qty, "unit_cd": base.unit_cd if base else None,
        "wh_cd": wh.wh_cd if wh else None, "sec_grade": grade,
        "data_origin": max(int(getattr(p, "data_origin", None) or DEFAULT_ORIGIN), int(getattr(item, "data_origin", None) or DEFAULT_ORIGIN)),
        "files": files}


def is_project_out(s: Session, out: PjMatOut) -> bool:
    return out.out_kind_cd == code("7011", "프로젝트출고", session=s)


def enqueue_issue(s: Session, out: PjMatOut, notices: list[dict]) -> None:
    """IF-MES-09를 대기열에 쌓는다(같은 트랜잭션). `notices`는 `notice_row`가 만든 행 본문 목록. 비어 있으면 아무것도 하지 않는다."""
    if not notices:
        return
    merged: dict[int, dict] = {}
    for ob in s.scalars(select(IfOutbox).where(IfOutbox.if_no == IF_NO, IfOutbox.if_key == out.out_no,
                                               IfOutbox.direction == direction_code("보냄"),
                                               IfOutbox.state == code("1010", "대기", session=s))):
        try:
            old = json.loads(ob.payload or "{}").get("rows") or []
        except (TypeError, ValueError):
            continue
        for r in old:
            merged[r["out_serl"]] = r
    for n in notices:
        prev = merged.get(n["out_serl"])
        if prev is None or int(n["seq_no"]) >= int(prev.get("seq_no") or 0):
            merged[n["out_serl"]] = n
    bu = s.get(DaBizUnit, out.biz_unit_seq)
    payload: dict[str, Any] = {"out_no": out.out_no, "biz_unit_cd": bu.biz_unit_cd if bu else None, "out_date": out.out_date,
                               "rows": [merged[k] for k in sorted(merged)]}
    grade = max(int(r.get("sec_grade") or DEFAULT_GRADE) for r in payload["rows"])
    enqueue(IF_NO, out.out_no, payload, src=("pj_mat_out", out.out_seq), sec_grade=grade, session=s)
