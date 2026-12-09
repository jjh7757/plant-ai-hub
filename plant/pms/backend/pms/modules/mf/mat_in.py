"""IF-PMS-08 자재 갈래 수신 (설계서 05 7.4절). **빈 틀**: 다음 묶음(조달·납기)이 본문을 채운다.

ERP가 이미 보내는 본문은 `{kind: "materials", batch_id, pjt_no, rows: [...], batch_end: {batch_id, row_count}}`이고
행 키는 05 6.9절 `mf_mat` 칸 이름이다(ERP `pu/interfaces/pms_procure.py`). 프로젝트가 없을 때의 보류는 `pq.dispatch`가 이미 했다.
채울 때: `mf_mat`·`mf_mat_due_hist` 저장, 배치 번호 `last_batch_id`, 끝 표시로 `is_gone`(7.4절 1~4). 출력 모양은 `{result, processed, errors, warnings}`.
"""

from __future__ import annotations

from sqlalchemy.orm import Session


def receive_materials(s: Session, body: dict, if_request_id: str | None = None, *, project=None) -> dict:
    return {"result": "ok", "processed": 0, "skipped": 0, "errors": [], "warnings": []}
