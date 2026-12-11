"""IF-GW-01 조직·사원 동기화 수신: `POST /if/v1/gw/org/{biz-units·depts·employees}` (그룹웨어 01 4.2절, 7.5절, 9.3절).

ERP `hr/org_sync.py`가 보내는 본문은 `{bundle, batch_kind: 즉시·매일·전체, rows: [행]}`이고 보통 한 요청에 한 행이다. 행 하나의 반영은
`og.services.apply_row`가 하고(순서 거르기·부모 찾기·코드 만들기·계정 자동 생성·퇴직 처리), 이 파일은 그것을 수신 장치에 잇는다.

- 응답 200 `{result: "ok", processed, skipped, held, errors: [{key, reason}], warnings: [...]}`. 형식이 틀린 행은 `errors`에 넣고 나머지는
  처리한다. 본문 전체가 틀리면 422, 묶음 이름이 틀리면 404. 한 행이라도 `errors`에 있으면 ERP 연동 기록에 경고로 남는다.
- 보류(부모가 없는 행)는 그 행만 대기열에 `받음`·`보류`로 남긴다. 보류 건의 본문은 그 행 하나만 담은 요청이라, 풀리면 송신 작업이 이 함수를
  다시 불러도 다른 행을 건드리지 않는다. 보류 건의 연동 키는 `{묶음 이름} {키}`(예 `부서 D310`)이고 사유는 `기준정보 대기 {부모 묶음} {부모 키}`다.
- 반영한 행마다 `release_hold("기준정보 대기 {이 묶음} {키}")`로 그 행을 기다리던 보류를 풀어 준다(같은 트랜잭션 안. 롤백되면 같이 되돌아간다).
- 커밋 **뒤에** 새 세션에서 `fire_og_events`(계정 설정 링크 메일, `@og_listener`)를 부른다. 수신 장치에 커밋 뒤 자리가 없어
  세션의 `after_commit`에 건다. 보류 재처리 때도 같다.
- 경고가 있으면 `IF-ORG-WARN`을 시스템관리자에게 한 장씩 넣는다.
- 기록: 연동 키 `{묶음} {행 수}행`, 본문은 개인 정보가 있는 사원 묶음만 등급을 대외비로 보아 요약만 남긴다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import event
from sqlalchemy.orm import Session

from plant_common.errors import Invalid, NotFound
from plant_common.system import cfg

from gw.core import InboundRequest, InboundResult, code, if_endpoint, release_hold

from ...ifm.inbound import HoldInbound, endpoint_for, store_hold
from .. import receive
from ..services import BUNDLE_NAMES, FAILED, HELD, SKIPPED, ApplyResult, _admins, _notify, apply_row, fire_og_events

log = logging.getLogger("gw.og.receive")

BATCH_KINDS = ("즉시", "매일", "전체")
REPROCESS = "(재처리)"  # 보류 재처리가 부르는 요청의 계정(`ifm.inbound.reprocess_held`)


def _after_commit(session: Session, fn: Callable[[], None]) -> None:
    """이 트랜잭션이 커밋된 뒤 한 번 `fn`을 부른다. 롤백되면 부르지 않는다. 오류는 삼킨다(수신은 이미 끝났다).

    SAVEPOINT를 풀 때(`begin_nested()` 블록 끝)도 `after_commit`이 불려 바깥 트랜잭션이 커밋되기 전에 돌고 소모되므로,
    맨 바깥 트랜잭션이 커밋될 때만 부른다(`ifm/outbound.py`의 같은 이름 함수 참고)."""
    done = [False]

    def on_commit(_s):
        if done[0] or _s.in_nested_transaction():
            return
        done[0] = True
        try:
            fn()
        except Exception:
            log.exception("조직 수신 커밋 뒤 처리 오류")

    def on_rollback(_s):
        done[0] = True

    event.listen(session, "after_commit", on_commit)
    event.listen(session, "after_rollback", on_rollback)


def _fire(events: list[dict]) -> None:
    """수신 커밋 뒤 새 트랜잭션에서 사건을 부르고 그 세션을 커밋한다(7.4·7.6절)."""
    with cfg().database.session() as s2:
        out = fire_og_events(events, session=s2)
    for e in out["errors"]:
        log.warning("조직 사건 처리 오류: %s", e)


def _body(payload) -> tuple[list, str | None]:
    if not isinstance(payload, dict):
        raise Invalid("본문이 객체가 아닙니다. {bundle, batch_kind, rows: [...]} 꼴이어야 합니다.")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        raise Invalid("rows가 목록이 아닙니다.")
    kind = payload.get("batch_kind")
    if kind is not None and kind not in BATCH_KINDS:
        raise Invalid(f"batch_kind는 {'·'.join(BATCH_KINDS)} 중 하나여야 합니다: {kind}")
    return rows, kind


def _apply(row, bundle: str, request_id: str, s: Session) -> ApplyResult:
    """행 하나. 예상 못 한 오류도 그 행만 `오류`로 두고(저장점으로 되돌린다) 나머지를 계속 처리한다."""
    try:
        with s.begin_nested():
            return apply_row(bundle, row, request_id, session=s)
    except Exception as e:
        log.exception("조직 행 반영 오류 %s", bundle)
        key = row.get({"biz-units": "biz_unit_cd", "depts": "dept_cd", "employees": "emp_no"}[bundle]) if isinstance(row, dict) else None
        return ApplyResult(BUNDLE_NAMES[bundle], str(key) if key else None, FAILED, f"처리 중 오류: {type(e).__name__}")


@if_endpoint("IF-GW-01", "/gw/org/{bundle}")
def og_receive(req: InboundRequest) -> InboundResult:
    bundle = req.path_params.get("bundle", "")
    if bundle not in BUNDLE_NAMES:
        raise NotFound(f"알 수 없는 조직 묶음입니다: {bundle}. biz-units·depts·employees 중 하나여야 합니다.")
    rows, batch_kind = _body(req.payload)
    if req.payload.get("bundle") not in (None, bundle):
        raise Invalid(f"본문의 bundle({req.payload.get('bundle')})이 주소의 묶음({bundle})과 다릅니다.")
    s, name = req.session, BUNDLE_NAMES[bundle]
    reprocess = req.account_id == REPROCESS

    out = InboundResult(if_key=f"{bundle} {len(rows)}행")
    if bundle == "employees":
        out.sec_grade = code("1508", "대외비")  # 개인 정보 — 등급과 상관없이 본문은 요약만 남긴다(7.5절 "기록")
    events: list[dict] = []
    held: list[tuple[ApplyResult, dict]] = []
    applied: list[ApplyResult] = []
    for row in rows:
        res = _apply(row, bundle, req.request_id, s)
        out.warnings += res.warnings
        if res.status == SKIPPED:
            out.skipped += 1
        elif res.status == HELD:
            out.held += 1
            held.append((res, row))
        elif res.status == FAILED:
            out.errors.append({"key": res.key, "reason": res.reason})
        else:
            out.processed += 1
            applied.append(res)
            events += res.events

    # 보류: 그 행 하나만 담은 요청으로 대기열에 남긴다. 보류 재처리에서 다시 보류되면 재처리 장치가 그 건을 그대로 보류로 둔다
    for res, row in held:
        if reprocess:
            raise HoldInbound(res.reason, rows=1, if_key=f"{name} {res.key}")
        path = f"/gw/org/{bundle}"
        ep, _ = endpoint_for("IF-GW-01", path)
        one = {"bundle": bundle, "batch_kind": batch_kind, "rows": [row]}
        store_hold(s, ep, f"{name} {res.key}", one, HoldInbound(res.reason, rows=1), req.request_id, path)
    for res in applied:  # 반영한 행이 풀어 주는 보류(7.5절 "보류 풀기")
        if res.release_reason:
            release_hold(res.release_reason, session=s)

    if not reprocess:
        receive.note_batch(s, bundle, batch_kind)
    if out.warnings:  # 7.5절 "수신 경고 알림": 경고마다 한 장
        admins = _admins(s, ("SYSADMIN", "시스템관리자"))
        for i, w in enumerate(out.warnings):
            _notify("IF-ORG-WARN", session=s, recipients=admins, target={"ref_table": "if_log", "ref_seq": None},
                    params={"warning": w}, dedup_key=f"{req.request_id}:{i}")
    if events:
        _after_commit(s, lambda: _fire(events))
    return out
