"""허브가 받는 운영 자료 (AI 02 4.1·4.2절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-21 백업 결과 | `POST /if/v1/hub/ops/backup-runs` | `backup-to-hub` |
| IF-AI-22 운영 경보·점검 | `POST /if/v1/hub/ops/alerts` | `ops-to-hub` |
| IF-AI-24 지금 상태 | `POST /if/v1/hub/ops/status` | `ops-to-hub` |

서명 v2·허용 인터페이스(403)·같은 요청 ID(409)·본문 상한·연동 기록은 공용 수신 장식자(`@if_endpoint`)가 한다.
같은 `run_id`(21), 같은 (`source`, `source_event_id`)(22)가 다시 오면 건너뛴다(`skipped`). 받으면 감사 기록 `운영자료수신`.
24는 5분마다 오는 덮어쓰기라 감사 기록은 남기지 않는다(연동 기록에만 남는다).
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code, codes_of
from plant_common.errors import Invalid
from plant_common.integration.ai_read import parse_time
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ...au import services as au
from ..models import OpAlert, OpBackupRun, OpCheck, OpCheckLog, OpCheckReport

TARGETS = ("erp", "pms", "mes", "gw", "hub")
CHECK_KEYS = ("checksum", "verifyonly", "checkdb", "row_compare", "sample_files", "encrypted")
CHECK_VALUES = ("통과", "실패", "안함")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _names(major: str) -> list[str]:
    return [c["name"] for c in codes_of(major)]


def _str(p: dict, k: str, n: int, *, required: bool = False) -> str | None:
    v = p.get(k)
    if v in (None, ""):
        if required:
            raise Invalid(f"{k}이(가) 없습니다.")
        return None
    if not isinstance(v, str) or len(v) > n:
        raise Invalid(f"{k}은(는) {n}자 이내 글입니다.")
    return v


def _int(p: dict, k: str) -> int | None:
    v = p.get(k)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise Invalid(f"{k}은(는) 0 이상의 정수입니다.")
    return v


def _choice(p: dict, k: str, major: str, *, required: bool = True) -> str | None:
    v = p.get(k)
    if v in (None, "") and not required:
        return None
    if v not in _names(major):
        raise Invalid(f"{k}은(는) {'·'.join(_names(major))} 중 하나입니다.")
    return code(major, v)


def _time(p: dict, k: str):
    try:
        return parse_time(p.get(k), k)
    except Invalid:
        raise
    except Exception:  # noqa: BLE001
        raise Invalid(f"{k}을(를) 읽지 못했습니다.") from None


def _key21(p: Any) -> str | None:
    return str(p.get("run_id"))[:100] if isinstance(p, dict) and p.get("run_id") else None


@if_endpoint("IF-AI-21", "/hub/ops/backup-runs", key_of=_key21)
def backup_runs(req: InboundRequest) -> InboundResult:
    p = req.payload
    if not isinstance(p, dict):
        raise Invalid("본문은 JSON 객체입니다.")
    s = req.session
    run_id = _str(p, "run_id", 64, required=True)
    if s.scalars(select(OpBackupRun).where(OpBackupRun.run_id == run_id)).first() is not None:
        return InboundResult(skipped=1, if_key=run_id)
    kind = _choice(p, "kind", "1042")
    target = p.get("target")
    if target not in TARGETS:
        raise Invalid(f"target은 {'·'.join(TARGETS)} 중 하나입니다.")
    checks = p.get("checks")
    if checks is not None:
        if not isinstance(checks, dict) or any(k not in CHECK_KEYS or v not in CHECK_VALUES for k, v in checks.items()):
            raise Invalid(f"checks는 {'·'.join(CHECK_KEYS)} → {'·'.join(CHECK_VALUES)}입니다.")
    anchors = p.get("anchors")
    kind_name = p["kind"]
    if anchors is not None:
        if kind_name != "앵커":
            raise Invalid("anchors는 kind = 앵커일 때만 씁니다.")
        if not isinstance(anchors, list) or len(anchors) > 100_000:
            raise Invalid("anchors는 목록입니다.")
        for a in anchors:
            if (not isinstance(a, dict) or not isinstance(a.get("last_event_seq"), int)
                    or not HEX64.match(str(a.get("hash") or ""))):
                raise Invalid("anchors의 줄은 {anchor_seq, last_event_seq, hash(64자리 16진)}입니다.")
    rto = _int(p, "rto_sec")
    if rto is not None and kind_name != "복구시험":
        raise Invalid("rto_sec는 kind = 복구시험일 때만 씁니다.")
    row = OpBackupRun(run_id=run_id, kind=kind, target=target, started_at=_time(p, "started_at"),
                      ended_at=_time(p, "ended_at"), result=_choice(p, "result", "1028"),
                      size_bytes=_int(p, "size_bytes"), file_count=_int(p, "file_count"),
                      manifest_hash=_str(p, "manifest_hash", 128), location=_choice(p, "location", "1043", required=False),
                      checks=json.dumps(checks, ensure_ascii=False) if checks is not None else None, rto_sec=rto,
                      anchors=json.dumps(anchors) if anchors is not None else None, message=_str(p, "message", 1000),
                      account_id=req.account_id, received_at=clock.now())
    s.add(row)
    s.flush()
    au.record_after_commit(s, "운영자료수신", actor_kind=au.IF, actor_id=req.account_id, target=f"IF-AI-21 {run_id}",
                           result="성공", detail={"kind": kind_name, "target": target, "result": p.get("result"),
                                                  "anchors": len(anchors) if anchors is not None else None})
    return InboundResult(processed=1, if_key=run_id)


def _key22(p: Any) -> str | None:
    if isinstance(p, dict) and p.get("source_event_id"):
        return f"{p.get('source')}:{p.get('source_event_id')}"[:100]
    return None


@if_endpoint("IF-AI-22", "/hub/ops/alerts", key_of=_key22)
def alerts(req: InboundRequest) -> InboundResult:
    p = req.payload
    if not isinstance(p, dict):
        raise Invalid("본문은 JSON 객체입니다.")
    s = req.session
    source = _choice(p, "source", "1041")
    sid = _str(p, "source_event_id", 100, required=True)
    key = f"{p['source']}:{sid}"
    grade = p.get("grade", 2)
    if grade is None:
        grade = 2  # 없으면 사내(02 4.2절)
    if isinstance(grade, bool) or not isinstance(grade, int) or not 1 <= grade <= 4:
        raise Invalid("grade는 1~4입니다.")
    if s.scalars(select(OpAlert).where(OpAlert.source == source, OpAlert.source_event_id == sid)).first() is not None:
        return InboundResult(skipped=1, if_key=key, sec_grade=grade)
    metrics = p.get("metrics")
    if metrics is not None and (not isinstance(metrics, dict) or len(json.dumps(metrics)) > 4000):
        raise Invalid("metrics는 4000자 이내 JSON 객체입니다.")
    sample = p.get("sample", False)
    if not isinstance(sample, bool):
        raise Invalid("sample은 참·거짓입니다.")
    row = OpAlert(source=source, source_event_id=sid, severity=_choice(p, "severity", "1040"),
                  category=_str(p, "category", 50), title=_str(p, "title", 300), detail=_str(p, "detail", 4000),
                  asset=_str(p, "asset", 100), user_ref=_str(p, "user", 100), occurred_at=_time(p, "occurred_at"),
                  metrics=json.dumps(metrics, ensure_ascii=False) if metrics is not None else None, grade=grade,
                  sample=sample, account_id=req.account_id, received_at=clock.now())
    s.add(row)
    s.flush()
    au.record_after_commit(s, "운영자료수신", actor_kind=au.IF, actor_id=req.account_id, target=f"IF-AI-22 {key}",
                           result="성공", detail={"source": p["source"], "severity": p.get("severity"), "sample": sample,
                                                  "grade": grade})
    return InboundResult(processed=1, if_key=key, sec_grade=grade)


LEVELS = ("정상", "하", "중", "상")
MAX_CHECKS = 200
# 그래프에 쓰는 숫자만 이력에 남긴다(주소·계정 같은 글은 남기지 않는다)
LOG_KEYS = ("elapsed_ms", "cpu_pct", "mem_pct", "free_pct", "log_used_pct", "sent", "bounced", "queue", "blocked_inside", "blocked_outside", "failed")
SAME_RUN_SEC = 5  # 5분마다 오는 보고에는 아직 다시 돌지 않은 점검도 들어 있다. 점검 시각이 이만큼 안이면 같은 실행이다


def _log_row(c: OpCheck, metrics: dict) -> OpCheckLog:
    vals = {k: v for k in LOG_KEYS if isinstance(v := metrics.get(k), (int, float)) and not isinstance(v, bool)}
    return OpCheckLog(at=c.checked_at, account_id=c.account_id, check_id=c.check_id, asset=c.asset, level=c.level, every_sec=c.every_sec,
                      vals=json.dumps(vals) if vals else None)


@if_endpoint("IF-AI-24", "/hub/ops/status")
def status(req: InboundRequest) -> InboundResult:
    """수집기의 지금 상태 전부(모니터링 화면 H14). 이 계정의 지난 보고를 통째로 바꾼다."""
    p = req.payload
    rows = p.get("checks") if isinstance(p, dict) else None
    if not isinstance(rows, list) or len(rows) > MAX_CHECKS or not all(isinstance(c, dict) for c in rows):
        raise Invalid(f"checks는 {MAX_CHECKS}개 이내 목록입니다.")
    s, now = req.session, clock.now()
    before = {c.check_id: c.checked_at for c in s.scalars(select(OpCheck).where(OpCheck.account_id == req.account_id))}
    out, logs, seen = [], [], set()
    for c in rows:
        cid = _str(c, "check_id", 100, required=True)
        if cid in seen:
            raise Invalid("check_id가 겹칩니다.")
        seen.add(cid)
        if c.get("level") not in LEVELS:
            raise Invalid(f"level은 {'·'.join(LEVELS)} 중 하나입니다.")
        metrics = c.get("metrics")
        if metrics is not None and (not isinstance(metrics, dict) or len(json.dumps(metrics)) > 4000):
            raise Invalid("metrics는 4000자 이내 JSON 객체입니다.")
        age, every = _int(c, "age_sec"), _int(c, "every_sec")
        if age is None or age > 366 * 86400 or not every or every > 7 * 86400:
            raise Invalid("age_sec·every_sec이 없거나 범위를 벗어났습니다.")
        out.append(OpCheck(account_id=req.account_id, check_id=cid, source=_choice(c, "source", "1041"),
                           category=_str(c, "category", 50), asset=_str(c, "asset", 100), level=c["level"],
                           title=_str(c, "title", 300, required=True), since=_time(c, "since") if c.get("since") else None,
                           checked_at=now - timedelta(seconds=age), every_sec=every,
                           metrics=json.dumps(metrics, ensure_ascii=False) if metrics else None))
        if cid not in before or abs((out[-1].checked_at - before[cid]).total_seconds()) > SAME_RUN_SEC:
            logs.append(_log_row(out[-1], metrics or {}))
    s.execute(delete(OpCheck).where(OpCheck.account_id == req.account_id))
    s.add_all(out + logs)
    rep = s.get(OpCheckReport, req.account_id)
    if rep is None:
        s.add(OpCheckReport(account_id=req.account_id, received_at=now, checks=len(out)))
    else:
        rep.received_at, rep.checks = now, len(out)
    return InboundResult(processed=len(out))
