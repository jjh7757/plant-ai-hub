"""IF-MES-09 자재출고 통지 받는 처리 `mt_receive_issue` (MES 03 7.12절, 9.2절).

주소 `POST /if/v1/mes/material-issues`(`interfaces/material_issue.py`가 `@if_endpoint`로 등록). 본문은 ERP 프로젝트자재출고 하나의 행 목록이다.

본문의 실제 모양은 ERP가 이미 구현한 송신(`erp/modules/pj/interfaces/mes_material_issue.py`)을 따른다:
`{out_no, biz_unit_cd, out_date, rows: [{out_serl, seq_no, out_kind, wo_no, pjt_no, unit_no, item_no, lot_no, heat_no, mill_cert_no, qty, unit_cd,
wh_cd, sec_grade, data_origin, files: [{file_name, file_size, file_hash, url}]}]}`.

- `out_kind`는 이름(`출고`·`출고취소`)이다. `{code, name}`이나 3510 코드값도 받는다.
- `qty`는 문자열·숫자 모두, `sec_grade`·`data_origin`은 정수(등급 수준 1~4, 출처 순번 1~3)다. `{code, name}`·이름·코드값도 받는다(연동 요청 2번과 같다).
- `out_date`는 `YYYY-MM-DD`(시각이 붙어도 날짜만 쓴다).

처리는 행 단위다. 행마다 ① 형식 → ② 통지 순번(출고번호 + 행) → ③ 기준정보(품목·창고·공장) → ④ 작업지시 → ⑤ 출고(처음) / ⑥ 출고(다시) / ⑧ 출고취소
→ ⑦ 성적서 파일 → ⑨ 알림 → ⑩ 기록(`mt_issue_log`)이다. 보류는 행마다 따로(연동 키 = `{출고번호}-{행}`) 남긴다. 한 요청에서 같은 출고의 두 행이
서로 다른 사유로 보류돼도 서로의 보류를 취소하지 않게 하려는 것이다.

보류 사유 문장(7.12절·01 7.8절): `기준정보 대기 품목 {품번}`, `기준정보 대기 창고 {창고코드}`, `기준정보 대기 사업단위 {사업단위코드}`,
`작업지시 없음 {작업지시번호}`(02가 IF-MES-02를 저장한 뒤 같은 사유로 `release_hold`).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Invalid

from ..ifm.services import InboundRequest, InboundResult, hold_inbound, if_seq_ok
from ..md.models import MdItem, MdWh
from ..md.services import md_item, md_plant_of, md_wh
from ..nt.services import nt_put
from ..sy import services as _sy
from ..sy.attach_services import attach_import_erp
from ..sy.models import SyAttachFile, SyCode
from ..wo.services import wo_get
from . import tag_services as ts
from .models import MtInput, MtIssue, MtIssueLog, MtPiece, MtProdLot
from .services import MtReject

IF_NO = "IF-MES-09"
PATH = "/mes/material-issues"
KIND_OUT, KIND_CANCEL = "출고", "출고취소"


class RowReject(Exception):
    """그 행만 거절(`errors[]`)."""


def key_of(body: Any) -> str | None:
    return str(body.get("out_no")) if isinstance(body, dict) and body.get("out_no") else None


def check_body(body: Any) -> str | None:
    """본문 전체 검사(`@if_endpoint`의 validate). 틀리면 문구(→ 422 `invalid_body`)."""
    if not isinstance(body, dict):
        return "본문이 JSON 객체가 아닙니다."
    if not str(body.get("out_no") or "").strip():
        return "출고번호(out_no)가 없습니다."
    rows = body.get("rows")
    if not isinstance(rows, list) or not rows:
        return "rows가 없거나 비어 있습니다."
    return None


# ---------------------------------------------------------------- 값 변환


def _txt(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _need(row: dict, name: str, label: str) -> str:
    v = _txt(row.get(name))
    if not v:
        raise RowReject(f"{label}({name})이(가) 없습니다.")
    return v


def _int(v: Any, name: str) -> int:
    if isinstance(v, bool) or v is None or _txt(v) == "":
        raise RowReject(f"{name}이(가) 없습니다.")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise RowReject(f"{name}이(가) 정수가 아닙니다.") from None


def _qty(v: Any) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError):
        raise RowReject("수량(qty)이 숫자가 아닙니다.") from None
    if not d.is_finite() or d < 0:
        raise RowReject("수량(qty)이 0보다 작거나 숫자가 아닙니다.")
    return d


def _date(v: Any, name: str) -> date:
    t = _txt(v)
    if not t:
        raise RowReject(f"{name}이(가) 없습니다.")
    try:
        return date.fromisoformat(t[:10])
    except ValueError:
        raise RowReject(f"{name}이(가) 날짜 모양이 아닙니다.") from None


def _cv(s: Session, v: Any, major: str, label: str) -> str:
    """등급·출처·구분: 정수(순번)·이름·코드값·`{code, name}` 어느 것이든 코드값으로."""
    if v is None or (isinstance(v, str) and not v.strip()) or isinstance(v, bool):
        raise RowReject(f"{label}이(가) 없습니다.")
    if isinstance(v, dict):
        v = v.get("code") or v.get("name")
    if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit() and len(v.strip()) < 3):
        cd = f"{major}{int(v):03d}"
        if s.get(SyCode, cd) is None:
            raise RowReject(f"{label} 값을 알 수 없습니다: {v}")
        return cd
    t = str(v).strip()
    if len(t) == 7 and t.isdigit() and t.startswith(major) and s.get(SyCode, t) is not None:
        return t
    try:
        return _sy.code(major, t, session=s)
    except LookupError:
        raise RowReject(f"{label} 값을 알 수 없습니다: {t}") from None


def _row_key(out_no: str, row: Any) -> str:
    serl = row.get("out_serl") if isinstance(row, dict) else None
    return f"{out_no}-{serl}"


# ---------------------------------------------------------------- 알림


def _notify_recv(s: Session, iss: MtIssue, item: MdItem, wo: dict | None, seq_no: int) -> None:
    """⑨ 새 출고: 작업지시의 배분 작업반 POP 띠와 반장. 작업지시가 없거나 배분 전이면 생산관리."""
    crew = wo.get("crew_seq") if wo else None
    params = {"out_no": iss.erp_out_no, "serl": iss.erp_out_serl, "item_name": item.item_name, "lot_no": iss.lot_no,
              "qty": f"{iss.qty.normalize():f}", "unit": iss.unit_cd}
    target = {"plant_seq": iss.plant_seq, "ref_table": "mt_issue", "ref_seq": iss.issue_seq, "sec_grade": iss.sec_grade}
    rec: list[tuple[str, int]] = []
    if crew:
        rec.append(("C", crew))
        from ..md.services import crew_leader

        ld = crew_leader(crew, session=s)
        if ld and ld.get("user_seq"):
            rec.append(("U", ld["user_seq"]))
    else:
        rec = [("U", u) for u in _sy.group_members("PRODCTL", iss.plant_seq, session=s)]
    nt_put("MT-ISSUE-RECV", rec, target, params, f"{iss.erp_out_no}-{iss.erp_out_serl}:{seq_no}", session=s)


def _notify_cancel(s: Session, iss: MtIssue, item: MdItem | None, tag_no: str, action: str, seq_no: int, *, qa: bool = False) -> None:
    groups = ["PRODCTL"] + (["QAMGR"] if qa else [])
    rec = ts.recipients_leader_and(s, iss.wo_seq, iss.plant_seq, *groups)
    nt_put("MT-ISSUE-CANCELED", rec,
           {"plant_seq": iss.plant_seq, "ref_table": "mt_issue", "ref_seq": iss.issue_seq, "sec_grade": iss.sec_grade},
           {"out_no": iss.erp_out_no, "serl": iss.erp_out_serl, "tag_no": tag_no or "-", "action": action,
            "item_name": item.item_name if item else ""}, f"{iss.erp_out_no}-{iss.erp_out_serl}:{seq_no}:{action}", session=s)


# ---------------------------------------------------------------- 성적서 파일 (⑦)


def _files_changed(s: Session, iss: MtIssue | None, files: list) -> bool:
    if iss is None or not iss.attach_group_seq:
        return True
    old = {(f.erp_hash or "").lower() for f in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == iss.attach_group_seq,
                                                                                    SyAttachFile.is_deleted == False))}  # noqa: E712
    new = {_txt(f.get("file_hash")).lower() for f in files if isinstance(f, dict)}
    return old != new


def _import_files(s: Session, iss: MtIssue, files: Any, res: InboundResult, key: str) -> None:
    if not isinstance(files, list) or not files:
        return
    refs = [f for f in files if isinstance(f, dict)]
    if not refs or not _files_changed(s, iss, refs):
        return
    try:
        iss.attach_group_seq = attach_import_erp(refs, iss.sec_grade, iss.data_origin, "03", "mt_issue", iss.issue_seq, session=s)
        iss.file_count = len(refs)
    except Invalid as e:
        res.warn(f"{key} 성적서 파일 목록을 받지 못했습니다: {e.message}")  # 행은 받는다(대조 때 막힌다, 7.14절)


# ---------------------------------------------------------------- 출고취소 (⑧)


def _cancel(s: Session, iss: MtIssue, item: MdItem | None, seq_no: int, warnings: list[str], now: datetime) -> str:
    """진행에 따라 그 행의 식별표·피스를 정리한다. 돌려주는 값은 기록 `내용`."""
    tags = ts.live_tags(s, iss.issue_seq)
    pieces = [p for t in tags for p in s.scalars(select(MtPiece).where(MtPiece.tag_seq == t.tag_seq))]
    inputs = list(s.scalars(select(MtInput).where(MtInput.issue_seq == iss.issue_seq, MtInput.status == _sy.code("3516", "투입", session=s))))
    note: str
    if inputs:
        warnings.append(f"{iss.erp_out_no}-{iss.erp_out_serl} 출고취소: 투입된 자재입니다. ERP 출고를 다시 하거나 투입을 취소하십시오.")
        _notify_cancel(s, iss, item, tags[0].tag_no if tags else "", "투입 취소 또는 ERP 재출고", seq_no, qa=True)
        note = "투입 뒤 출고취소: 투입은 그대로 둠"
    elif pieces:
        for t in tags:
            ts.hold_pieces(s, t.tag_seq, "출고취소")
        _notify_cancel(s, iss, item, tags[0].tag_no, "실물을 창고로 돌려보내고 무효·폐기", seq_no)
        note = "피스 보류(출고취소)"
    elif tags:
        for t in tags:
            t.status = _sy.code("3511", "무효", session=s)
            t.voided_at, t.void_reason = now, "출고취소"
        _notify_cancel(s, iss, item, tags[0].tag_no, "식별표 무효 — 라벨을 떼십시오", seq_no)
        note = "식별표 무효(출고취소)"
    else:
        note = "수령 전 출고취소" if iss.recv_status == _sy.code("3509", "수령대기", session=s) else "식별표 없는 출고취소"
    iss.out_kind = _sy.code("3510", KIND_CANCEL, session=s)
    iss.recv_status = _sy.code("3509", "출고취소", session=s)
    iss.canceled_at = now
    ts.refresh_issue(s, iss)
    return note


# ---------------------------------------------------------------- 다시 받은 출고 (⑥)


def _restock_tags(s: Session, iss: MtIssue, item_changed: bool, heat_changed: bool, note_cols: list[str]) -> list[str]:
    """식별표를 새 출고 값에 맞춘다(7.12절 ⑥). 경고 문장 목록."""
    out: list[str] = []
    for t in ts.live_tags(s, iss.issue_seq):
        status = _sy.code_name(t.status, session=s)
        t.item_seq, t.lot_no, t.heat_no, t.mill_cert_no = iss.item_seq, iss.lot_no, iss.heat_no or "", iss.mill_cert_no
        if item_changed:
            if status in ("대조완료", "발행"):
                t.status = _sy.code("3511", "불일치", session=s)
                t.verify_result = None
                t.mismatch_note = "출고 변경(품목·LotNo)"
            ts.hold_pieces(s, t.tag_seq, "출고 변경")
            out.append(f"식별표 {t.tag_no}·피스를 출고 변경으로 보류했습니다.")
        elif heat_changed and status in ("대조완료", "불일치"):
            t.status = _sy.code("3511", "발행", session=s)
            t.verify_result = None
            t.stamp_heat_no = t.cert_heat_no = None
            t.verified_by = t.verified_at = None
            out.append(f"식별표 {t.tag_no}의 용해번호가 바뀌어 다시 대조해야 합니다.")
    return out


def _apply_values(s: Session, iss: MtIssue, v: dict, warnings: list[str], key: str) -> tuple[list[str], bool, bool]:
    """값을 견주어 바꾼다. (바뀐 칸 목록, 식별표·피스 보류·재대조·수량 줄어듦 알림이 필요한지, 품목·LotNo가 바뀌었는지)."""
    changed: list[str] = []
    item_changed = v["item_seq"] != iss.item_seq or v["lot_no"] != iss.lot_no
    heat_changed = (v["heat_no"] or None) != (iss.heat_no or None)
    for col, label in (("item_seq", "품목"), ("lot_no", "LotNo"), ("heat_no", "용해번호"), ("mill_cert_no", "자재성적서번호"), ("qty", "수량"),
                       ("unit_cd", "단위"), ("out_wh_cd", "출고창고"), ("pjt_no", "프로젝트번호"), ("unit_no", "호기번호"),
                       ("erp_wo_no", "작업지시번호"), ("wo_seq", "작업지시"), ("out_date", "출고일"), ("sec_grade", "등급"),
                       ("data_origin", "출처")):
        old, new = getattr(iss, col), v[col]
        if old != new:
            changed.append(f"{label} {old if old is not None else '-'} → {new if new is not None else '-'}")
            setattr(iss, col, new)
    notes: list[str] = []
    if item_changed or heat_changed:
        notes = _restock_tags(s, iss, item_changed, heat_changed, changed)
    tagged = sum((t.qty for t in ts.live_tags(s, iss.issue_seq)), Decimal("0"))
    if any(c.startswith("수량 ") for c in changed) and tagged > iss.qty:
        warnings.append(f"{key} 수량이 줄어 발행한 식별표 수량 합({tagged.normalize():f})보다 작습니다.")
        notes.append("수량 줄어듦")
    for n in notes:
        warnings.append(f"{key} {n}")
    return changed, bool(notes), item_changed


# ================================================================ 본체


def mt_receive_issue(req: InboundRequest) -> InboundResult:
    """IF-MES-09 받는 처리(7.12절). 행마다 처리하고 `req.result`에 쌓는다."""
    s = req.session
    res = req.result
    body = req.body
    out_no = _txt(body.get("out_no"))
    res.if_key = out_no
    now = clock.now()
    top_grade = None
    for row in body["rows"]:
        key = _row_key(out_no, row)
        log = {"issue_seq": None, "seq_no": 0, "out_kind": _sy.code("3510", KIND_OUT, session=s), "result": "반영", "changed": None, "message": None}
        row_warnings: list[str] = []
        try:
            if not isinstance(row, dict):
                raise RowReject("행이 객체가 아닙니다.")
            serl = _int(row.get("out_serl"), "행(out_serl)")
            key = f"{out_no}-{serl}"
            seq_no = _int(row.get("seq_no"), "통지 순번(seq_no)")
            log["seq_no"] = seq_no
            kind_cd = _cv(s, row.get("out_kind"), "3510", "구분(out_kind)")
            log["out_kind"] = kind_cd
            is_cancel = _sy.code_name(kind_cd, session=s) == KIND_CANCEL
            out_date = _date(row.get("out_date") or body.get("out_date"), "출고일(out_date)")
            item_no = _need(row, "item_no", "품번")
            qty = _qty(row.get("qty"))
            unit_cd = _need(row, "unit_cd", "단위")
            wh_cd = _need(row, "wh_cd", "출고창고")
            grade = _cv(s, row.get("sec_grade"), "1511", "등급(sec_grade)")
            origin = _cv(s, row.get("data_origin"), "1512", "출처(data_origin)")
            top_grade = _sy.grade_max(top_grade, grade, session=s)
            item = md_item(item_no, session=s)
            lot_no = _txt(row.get("lot_no"))
            if qty <= 0 and not is_cancel:
                raise RowReject("수량(qty)은 0보다 커야 합니다.")
            if item is not None and item.is_lot and not lot_no and not is_cancel:
                raise RowReject("LotNo(lot_no)가 없습니다(Lot 관리 품목).")
        except RowReject as e:
            res.error(key, "invalid_body", str(e))
            _log(s, req, out_no, row, log, "거부", message=str(e), now=now)
            continue

        # ② 통지 순번
        if not if_seq_ok(IF_NO, key, seq_no, session=s):
            res.skip(key)
            _log(s, req, out_no, row, log, "무시", message="이미 처리한 통지 순번입니다.", now=now)
            continue
        # ③ 기준정보
        if item is None:
            hold_inbound(f"기준정보 대기 품목 {item_no}", rows=[row], if_key=key)
            _log(s, req, out_no, row, log, "보류", message=f"기준정보 대기 품목 {item_no}", now=now)
            continue
        wh = md_wh(wh_cd, session=s)
        if wh is None:
            hold_inbound(f"기준정보 대기 창고 {wh_cd}", rows=[row], if_key=key)
            _log(s, req, out_no, row, log, "보류", message=f"기준정보 대기 창고 {wh_cd}", now=now)
            continue
        biz = _txt(body.get("biz_unit_cd"))
        plant_seq: int
        if biz:
            plant = md_plant_of(biz, session=s)
            if plant is None:
                hold_inbound(f"기준정보 대기 사업단위 {biz}", rows=[row], if_key=key)
                _log(s, req, out_no, row, log, "보류", message=f"기준정보 대기 사업단위 {biz}", now=now)
                continue
            plant_seq = plant.plant_seq
        else:
            plant_seq = wh.plant_seq
            row_warnings.append(f"{key} 사업단위가 비어 있어 출고창고({wh_cd})의 공장을 썼습니다.")
        # ④ 작업지시
        wo_no = _txt(row.get("wo_no")) or None
        wo = None
        if wo_no:
            wo = wo_get(wo_no, session=s)
            if wo is None:
                hold_inbound(f"작업지시 없음 {wo_no}", rows=[row], if_key=key)
                _log(s, req, out_no, row, log, "보류", message=f"작업지시 없음 {wo_no}", now=now)
                continue
            if _sy.code_name(wo["status"], session=s) == "취소":
                row_warnings.append(f"{key} 작업지시 {wo_no}이(가) 취소 상태입니다.")

        values = dict(plant_seq=plant_seq, out_date=out_date, wo_seq=wo["wo_seq"] if wo else None, erp_wo_no=wo_no,
                      pjt_no=_txt(row.get("pjt_no")) or None, unit_no=_txt(row.get("unit_no")) or None, item_seq=item.item_seq,
                      lot_no=lot_no, heat_no=_txt(row.get("heat_no")) or None, mill_cert_no=_txt(row.get("mill_cert_no")) or None,
                      qty=qty, unit_cd=unit_cd, out_wh_cd=wh_cd, sec_grade=grade, data_origin=origin)
        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == out_no, MtIssue.erp_out_serl == serl)).first()
        changed_cols: list[str] = []
        message_parts: list[str] = []
        try:
            if is_cancel:
                if iss is None:
                    iss = _new_issue(s, req, out_no, serl, seq_no, kind_cd, values, item, now)
                    iss.recv_status = _sy.code("3509", "출고취소", session=s)
                    iss.canceled_at = now
                    message_parts.append("받은 적 없는 출고의 취소(기록만 남김)")
                else:
                    iss.seq_no, iss.last_recv_at, iss.if_request_id = seq_no, now, req.request_id[:36]
                    _apply_values(s, iss, values, row_warnings, key)
                    message_parts.append(_cancel(s, iss, item, seq_no, row_warnings, now))
            elif iss is None:  # ⑤ 처음
                iss = _new_issue(s, req, out_no, serl, seq_no, kind_cd, values, item, now)
                kind_msg = _classify(s, iss, item, row_warnings, key)
                if kind_msg:
                    message_parts.append(kind_msg)
                _import_files(s, iss, row.get("files"), res, key)
                _notify_recv(s, iss, item, wo, seq_no)
            else:  # ⑥ 다시
                iss.seq_no, iss.last_recv_at, iss.if_request_id = seq_no, now, req.request_id[:36]
                revived = iss.out_kind != kind_cd or iss.recv_status == _sy.code("3509", "출고취소", session=s)
                iss.out_kind = kind_cd
                changed_cols, flagged, item_changed = _apply_values(s, iss, values, row_warnings, key)
                if revived and iss.recv_status == _sy.code("3509", "출고취소", session=s):
                    iss.canceled_at = None
                    for t in ts.live_tags(s, iss.issue_seq):
                        ts.release_pieces(s, t.tag_seq, "출고취소")
                    iss.recv_status = _sy.code("3509", "수령" if ts.live_tags(s, iss.issue_seq) else "수령대기", session=s)
                    changed_cols.append("출고취소 → 출고")
                if values["wo_seq"] is None and iss.wo_seq:
                    iss.wo_seq, iss.erp_wo_no = None, None
                _import_files(s, iss, row.get("files"), res, key)
                ts.refresh_issue(s, iss)
                if flagged:
                    _notify_cancel(s, iss, item, "", "출고 변경 — 식별표·피스 확인", seq_no)
                message_parts.append("다시 받음" + (": 바뀐 칸 있음" if changed_cols else ": 바뀐 칸 없음"))
        except MtReject as e:  # 식별표·피스 정리 중 막힌 것은 그 행만 거절한다
            res.error(key, "conflict", e.message or e.code)
            _log(s, req, out_no, row, log, "거부", message=e.message or e.code, now=now)
            continue
        s.flush()
        warn_all = list(row_warnings)
        for w in warn_all:
            res.warn(w)
        log["issue_seq"] = iss.issue_seq
        _log(s, req, out_no, row, log, "경고" if warn_all else "반영", changed="; ".join(changed_cols) or None,
             message=" / ".join([*message_parts, *warn_all])[:1000] or None, now=now)
        res.ok(key)
    res.sec_grade = top_grade
    return res


def _new_issue(s: Session, req: InboundRequest, out_no: str, serl: int, seq_no: int, kind_cd: str, values: dict, item: MdItem, now: datetime) -> MtIssue:
    iss = MtIssue(erp_out_no=out_no, erp_out_serl=serl, out_kind=kind_cd, seq_no=seq_no, file_count=0, prod_lot_seq=None,
                  recv_kind=_sy.code("3518", "원자재", session=s), recv_status=_sy.code("3509", "수령대기", session=s),
                  tagged_qty=Decimal("0"), first_recv_at=now, last_recv_at=now, if_request_id=(req.request_id or "")[:36], **values)
    s.add(iss)
    s.flush()
    return iss


def _classify(s: Session, iss: MtIssue, item: MdItem, warnings: list[str], key: str) -> str | None:
    """⑤ 수령구분: 사내제작 품목이고 LotNo와 같은 생산 Lot이 있으면 `사내제작품`(생산 Lot 연결), 아니면 `원자재`."""
    if _sy.code_name(item.proc_type, session=s) != "사내제작":
        return None
    lot = s.scalars(select(MtProdLot).where(MtProdLot.lot_no == iss.lot_no)).first()
    if lot is not None:
        iss.recv_kind = _sy.code("3518", "사내제작품", session=s)
        iss.prod_lot_seq = lot.prod_lot_seq
        return "사내제작품(생산 Lot 연결)"
    warnings.append(f"{key} MES 생산 Lot 없음 {iss.lot_no} — 식별표로 식별")
    return None


def _log(s: Session, req: InboundRequest, out_no: str, row: Any, log: dict, result: str, *, message: str | None = None,
         changed: str | None = None, now: datetime) -> None:
    serl = row.get("out_serl") if isinstance(row, dict) else None
    try:
        serl_i = int(serl)
    except (TypeError, ValueError):
        serl_i = 0
    s.add(MtIssueLog(request_id=(req.request_id or "")[:36], erp_out_no=out_no[:20], erp_out_serl=serl_i, issue_seq=log.get("issue_seq"),
                     seq_no=int(log.get("seq_no") or 0), out_kind=log["out_kind"], result=result, changed_cols=(changed or None) and changed[:500],
                     message=(message or None) and message[:1000], received_at=now))
    s.flush()
