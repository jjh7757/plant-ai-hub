"""옮겨 실은 조사 기록(AI 02 9.7절): 개발 PC의 실습망에서 실제로 조사한 기록의 상세 화면 자료를 그대로 보관한다.

여러 표를 흉내 내어 채우지 않는다. `op_investigation` 한 줄(목록·판정용)과 `op_investigation_archive` 한 줄(화면 자료 통째)만 넣고,
`op_alert`·`tl_item`·`lg_invest_turn` 등에는 아무것도 넣지 않는다. 날짜도 옮기지 않는다(파일에 적힌 시각 그대로).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..au import services as au
from .investigate import DONE, OPEN_FOR
from .models import OpInvestigation, OpInvestigationArchive

MAX_FILE_BYTES = 2 * 1024 * 1024
VIEW_KEYS = ("sections", "shown", "model_note", "recipients", "alerts", "evidence", "turns", "turn_items")
LIST_KEYS = ("sections", "shown", "recipients", "alerts", "evidence", "turns", "turn_items")
ARCHIVE_FIELDS = ("source", "note", "case", "captured_at", "loaded_at")


class BadFile(ValueError):
    """모양이 틀린 파일. 메시지는 이유."""


def _time(v: Any, name: str) -> datetime:
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        raise BadFile(f"{name}이(가) 시각이 아닙니다.") from None


def parse(raw: bytes) -> dict:
    """파일 내용을 검사하고 싣기 좋은 값으로 돌려준다. 틀리면 `BadFile`."""
    if len(raw) > MAX_FILE_BYTES:
        raise BadFile(f"파일이 {MAX_FILE_BYTES // 1024 // 1024}MB를 넘습니다.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise BadFile("JSON으로 읽을 수 없습니다.") from None
    if not isinstance(data, dict) or not isinstance(data.get("meta"), dict) or not isinstance(data.get("view"), dict):
        raise BadFile("meta와 view가 모두 객체여야 합니다.")
    meta, view = data["meta"], data["view"]
    for k in ("case", "captured_at", "source"):
        if not isinstance(meta.get(k), str) or not meta[k].strip():
            raise BadFile(f"meta.{k}가 없습니다.")
    if meta.get("note") is not None and not isinstance(meta["note"], str):
        raise BadFile("meta.note는 글이어야 합니다.")
    for k in ("sections", "shown"):
        if not isinstance(view.get(k), list):
            raise BadFile(f"view.{k}가 목록이 아닙니다.")
    for k in ("turns", "turn_items", "alerts", "evidence", "recipients"):
        if view.get(k) is None:
            view[k] = []
        elif not isinstance(view[k], list):
            raise BadFile(f"view.{k}가 목록이 아닙니다.")
    if view.get("status") != DONE:
        raise BadFile(f"상태가 '{DONE}'인 기록만 옮겨 싣습니다(받은 값: {view.get('status')!r}).")
    for k in ("run_id", "agent_cd"):
        if not isinstance(view.get(k), str) or not view[k]:
            raise BadFile(f"view.{k}가 없습니다.")
    opened, done = _time(view.get("opened_at"), "view.opened_at"), _time(view.get("done_at"), "view.done_at")
    return {"meta": meta, "view": view, "opened_at": opened, "done_at": done, "captured_at": _time(meta["captured_at"], "meta.captured_at")}


def load_one(s: Session, p: dict) -> tuple[int | None, bool]:
    """한 건을 싣는다. (inv_seq, 새로 실었나). 이미 있으면 (그 inv_seq, False)."""
    meta, view = p["meta"], p["view"]
    run_id = ("demo-" + view["run_id"])[:64]
    old = s.scalars(select(OpInvestigation).where(OpInvestigation.run_id == run_id)).first()
    if old is not None:
        return old.inv_seq, False
    v = OpInvestigation(
        run_id=run_id, agent_cd=str(view["agent_cd"])[:40], status=DONE, tries=0, opened_at=p["opened_at"],
        expires_at=p["opened_at"] + OPEN_FOR, done_at=p["done_at"], title=(view.get("title") or None) and str(view["title"])[:300],
        top_cause=(view.get("top_cause") or None) and str(view["top_cause"])[:100],
        causes=json.dumps(view.get("causes") or [], ensure_ascii=False), body=json.dumps(view["shown"], ensure_ascii=False), refs="[]",
        model_used=bool(view.get("model_used")), model_note=view.get("model_note"), send_result=None, recipients=None)
    s.add(v)
    s.flush()
    kept = {k: view.get(k) for k in VIEW_KEYS}
    s.add(OpInvestigationArchive(inv_seq=v.inv_seq, view=json.dumps(kept, ensure_ascii=False), source=meta["source"][:300],
                                 note=(meta.get("note") or None) and meta["note"][:500], case_cd=meta["case"][:50],
                                 captured_at=p["captured_at"], loaded_at=clock.now()))
    au.record("시연자료적재", actor_kind=au.HUB, actor_id="demo load-investigations", target=f"investigation:{v.inv_seq}",
              detail={"case": meta["case"], "source": meta["source"], "captured_at": meta["captured_at"]}, session=s)
    return v.inv_seq, True


def archive_of(s: Session, inv_seq: int) -> OpInvestigationArchive | None:
    return s.get(OpInvestigationArchive, inv_seq)


def archive_info(a: OpInvestigationArchive) -> dict:
    iso = lambda d: d.isoformat(timespec="seconds")  # noqa: E731
    return {"source": a.source, "note": a.note, "case": a.case_cd, "captured_at": iso(a.captured_at), "loaded_at": iso(a.loaded_at)}


def archive_view(a: OpInvestigationArchive) -> dict:
    data = json.loads(a.view)
    return {k: data.get(k, [] if k in LIST_KEYS else None) for k in VIEW_KEYS}
