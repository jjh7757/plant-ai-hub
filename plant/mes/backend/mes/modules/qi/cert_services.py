"""05 검사원 자격과 외부 입회자 — MES 05 7.8절(판독 자격 판정), 5.24·5.26절, 6.5절 `qi_inspector_cert`, 6.4절 `qi_witness`.

화면 05-16·05-18이 쓰고, 뒤의 비파괴검사(P05-04·05-07)가 `inspector_qualified`를 부른다. 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 커밋하지 않는다). 거절은 `plant_common.errors`의 `Invalid`(422)·`Conflict`(409)·`NotFound`(404)다.
이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 검사원 자격

- 자격 행 = 사람 × 방법(ERP 검사항목: RT·UT·MT·PT·VT) × 레벨. 유효 기간(`valid_from`~`valid_to`)과 시력 검사 다음 일자(`eye_next_date`) 중 이른 날이 만료일(4.3절).
- 상태(5524): `유효`·`만료임박`·`만료`·`정지`. 저장 때와 `cert_refresh_states`(`QI.DAILY`가 부른다)가 판정하고, `정지`는 [정지 해제]까지 그대로다.
- 같은 사람·방법에 유효 기간이 겹치는 행은 **레벨이 다를 때만** 둔다(5.24절 규칙 ②). 판독 판정은 그날 유효한 가장 높은 레벨을 본다(규칙 ③).
- 증빙(자격증 사본) 첨부 묶음은 사람마다 하나를 그 사람의 모든 자격 행이 함께 쓴다(화면 틀의 첨부 탭이 머리 하나에 묶음 하나라서, 12절에 적음).
  파일이 한 개도 없는 묶음으로는 저장하지 못한다(★).

## 판독 자격 판정 `inspector_qualified`

`inspector_qualified(worker_seq, method, d, *, level_min=None, session=None)` → `{ok, cert_seq, level, cert_no, valid_to, eye_next_date, message}`.
`method`는 검사항목 키(int `insp_item_seq`) 또는 검사항목 코드·방법 글자(str, `RT`)다. 순서와 문구는 7.8절 표 그대로:
① 재직·계약기간(`worker_active`) ② 그 방법의 자격 행 중 `valid_from` ≤ d ≤ `valid_to`이고 `정지`가 아닌 것 ③ 그 행(가장 높은 레벨)의 레벨 ≥ 최소 레벨
(기본 `qi.reader_level_min`) ④ d ≤ `eye_next_date`. 거짓이면 `ok` = False와 문구. 읽기만 한다.

## 외부 입회자

공인검사원·발주처 입회자 명부(`qi_witness`). 연락처·메일은 개인 정보라 05-18에서만 보인다(8.3절). 지우지 않고 `use_yn`을 끈다.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import attach as attachmod
from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Errors, Invalid, NotFound

from ..cl.calib_services import add_months
from ..md.models import MdCust, MdInspItem, MdWorker
from ..md.services import worker_active
from ..sy import attach_services as att
from ..sy.services import code, code_name, env, env_int
from .models import QiInspectorCert, QiWitness

NDE_METHODS = ("RT", "UT", "MT", "PT", "VT")
LEVELS = ("Level I", "Level II", "Level III")
OWNER_DOC = "05"
CERT_TABLE = "qi_inspector_cert"


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _d(v: date | datetime | None) -> date:
    if v is None:
        return clock.today()
    return v.date() if isinstance(v, datetime) else v


# ================================================================ 방법·레벨


def method_items(method: int | str, *, session: Session | None = None) -> list[MdInspItem]:
    """`method`(검사항목 키 / 검사항목 코드 / 방법 글자)가 가리키는 검사항목들. 같은 방법의 항목이 여럿이면 모두(자격은 방법 단위)."""
    s = _s(session)
    if isinstance(method, int):
        it = s.get(MdInspItem, method)
        if it is None:
            return []
        return list(s.scalars(select(MdInspItem).where(MdInspItem.method == it.method))) if it.method in NDE_METHODS else [it]
    m = (method or "").strip()
    q = select(MdInspItem).where((MdInspItem.insp_item_cd == m) | (MdInspItem.method == m))
    return list(s.scalars(q))


def level_rank(level_code: str | None, s: Session) -> int:
    """레벨 코드(5523) → 1·2·3. 모르면 0."""
    n = code_name(level_code, session=s) if level_code else None
    return LEVELS.index(n) + 1 if n in LEVELS else 0


def _level_min(level_min: Any, s: Session) -> int:
    v = level_min if level_min not in (None, "") else env("qi.reader_level_min", None, session=s)
    if isinstance(v, int):
        return v
    if v in LEVELS:
        return LEVELS.index(v) + 1
    return level_rank(v, s) or 2


def cert_state(c: QiInspectorCert, today: date, s: Session) -> str:
    """자격 상태 이름. `정지`는 그대로, 아니면 만료일 = min(유효 끝, 다음 시력 검사일)로 만료임박·만료·유효(7.8절 마지막 줄)."""
    if code_name(c.state, session=s) == "정지":
        return "정지"
    end = min(c.valid_to, c.eye_next_date)
    if today > end:
        return "만료"
    if (end - today).days <= env_int("qi.cert_warn_days", 30, session=s):
        return "만료임박"
    return "유효"


def cert_expire_date(c: QiInspectorCert) -> date:
    return min(c.valid_to, c.eye_next_date)


def cert_refresh_states(today: date | None = None, *, session: Session | None = None) -> dict:
    """`QI.DAILY` 1번(7.18절): 모든 자격 행의 상태를 다시 판정해 바뀐 것만 쓴다. `{certs, changed, soon, expired}`."""
    s = _s(session)
    day = today or clock.today()
    out = {"certs": 0, "changed": 0, "soon": 0, "expired": 0}
    for c in s.scalars(select(QiInspectorCert).order_by(QiInspectorCert.cert_seq)):
        out["certs"] += 1
        new = cert_state(c, day, s)
        if new != code_name(c.state, session=s):
            c.state = code("5524", new, session=s)
            out["changed"] += 1
        if new == "만료임박":
            out["soon"] += 1
        elif new == "만료":
            out["expired"] += 1
    s.flush()
    return out


# ================================================================ 판독 자격 판정 (7.8절)


def inspector_qualified(worker_seq: int, method: int | str, d: date | datetime | None = None, *, level_min: Any = None,
                        session: Session | None = None) -> dict:
    """7.8절 판정. 읽기만 하고 거절하지 않는다. 반환 키는 설계서 그대로: `{ok, cert_seq, level, cert_no, valid_to, eye_next_date, message}`.
    `level`은 5523 코드값(없으면 None), `valid_to`·`eye_next_date`는 `date`, `message`는 참이면 빈 글."""
    s = _s(session)
    day = _d(d)
    out = {"ok": False, "cert_seq": None, "level": None, "cert_no": None, "valid_to": None, "eye_next_date": None, "message": ""}
    if not worker_active(worker_seq, day, session=s):  # 1
        out["message"] = "재직·계약기간 아님"
        return out
    items = method_items(method, session=s)
    label = items[0].method if items and items[0].method in NDE_METHODS else (str(method) if not isinstance(method, int) else (items[0].insp_item_name if items else "방법"))
    rows = []
    if items:
        rows = list(s.scalars(select(QiInspectorCert).where(
            QiInspectorCert.worker_seq == worker_seq, QiInspectorCert.insp_item_seq.in_([i.insp_item_seq for i in items]),
            QiInspectorCert.valid_from <= day, QiInspectorCert.valid_to >= day)))
    stop = code("5524", "정지", session=s)
    rows = [r for r in rows if r.state != stop]
    if not rows:  # 2
        out["message"] = f"{label} 자격 없음 또는 만료"
        return out
    best = max(rows, key=lambda r: (level_rank(r.level, s), r.eye_next_date, r.valid_to))  # 규칙 ③: 그날 유효한 가장 높은 레벨
    out.update(cert_seq=best.cert_seq, level=best.level, cert_no=best.cert_no, valid_to=best.valid_to, eye_next_date=best.eye_next_date)
    if level_rank(best.level, s) < _level_min(level_min, s):  # 3
        out["message"] = f"판독 레벨 부족({code_name(best.level, session=s)})"
    elif day > best.eye_next_date:  # 4
        out["message"] = "근거리 시력 검사 만료"
    else:
        out["ok"] = True
    return out


# ================================================================ 자격 등록 (5.24절)

CERT_FIELDS = ("insp_item_seq", "level", "cert_no", "cert_basis", "issuer", "valid_from", "valid_to", "eye_exam_date", "eye_next_date")


def _check_cert(s: Session, worker_seq: int, d: dict, errs: Errors, block: str, row: int | None, today: date,
                cert_seq: int | None) -> None:
    item = s.get(MdInspItem, int(d["insp_item_seq"])) if d.get("insp_item_seq") else None
    if item is None:
        errs.add(block, row, "insp_item_seq", "방법(검사항목)을 고르십시오.")
    elif item.method not in NDE_METHODS:
        errs.add(block, row, "insp_item_seq", "방법은 RT·UT·MT·PT·VT 검사항목이어야 합니다.")
    lv = d.get("level")
    if not lv or not str(lv).startswith("5523") or code_name(lv, session=s) is None:
        errs.add(block, row, "level", "레벨이 올바르지 않습니다.")
    if not (d.get("cert_no") or "").strip():
        errs.add(block, row, "cert_no", "인증번호는 필수 항목입니다.")
    vf, vt = d.get("valid_from"), d.get("valid_to")
    if vf is None or vt is None:
        errs.add(block, row, "valid_to" if vf else "valid_from", "유효 시작·끝은 필수 항목입니다.")
    elif vf > vt:
        errs.add(block, row, "valid_to", "유효 끝이 시작보다 앞입니다.")
    ex, nx = d.get("eye_exam_date"), d.get("eye_next_date")
    if ex is None:
        errs.add(block, row, "eye_exam_date", "근거리 시력 검사일은 필수 항목입니다.")
    else:
        if ex > today:
            errs.add(block, row, "eye_exam_date", "시력 검사일이 오늘보다 늦습니다.")
        if nx is not None and nx < ex:
            errs.add(block, row, "eye_next_date", "다음 시력 검사일이 검사일보다 앞입니다.")
    if item is not None and vf is not None and vt is not None and lv:  # 규칙 ②: 같은 사람·방법에 기간이 겹치는 행은 레벨이 다를 때만
        q = select(QiInspectorCert).where(QiInspectorCert.worker_seq == worker_seq, QiInspectorCert.insp_item_seq == item.insp_item_seq,
                                          QiInspectorCert.level == lv, QiInspectorCert.valid_from <= vt, QiInspectorCert.valid_to >= vf)
        if cert_seq:
            q = q.where(QiInspectorCert.cert_seq != cert_seq)
        if s.scalars(q).first() is not None:
            errs.add(block, row, "valid_from", "같은 방법·같은 레벨의 자격과 유효 기간이 겹칩니다. 레벨이 다를 때만 겹칠 수 있습니다.")


def worker_cert_group(worker_seq: int, *, session: Session | None = None) -> int | None:
    """그 사람의 자격 행들이 함께 쓰는 증빙 첨부 묶음(없으면 None)."""
    s = _s(session)
    return s.scalar(select(QiInspectorCert.attach_group_seq).where(QiInspectorCert.worker_seq == worker_seq,
                                                                   QiInspectorCert.attach_group_seq > 0)
                    .order_by(QiInspectorCert.cert_seq).limit(1))


def _evidence_group(s: Session, worker_seq: int, given: int | None, errs: Errors, block: str, row: int | None) -> int | None:
    """저장에 쓸 증빙 묶음: 준 것(파일 필수, 이 사람 것) → 이 사람이 이미 쓰는 것."""
    group = given or worker_cert_group(worker_seq, session=s)
    if not group or not att.attach_list(group, session=s):
        errs.add(block, row, "attach_group_seq", "증빙(자격증 사본) 파일을 첨부하십시오.")
        return None
    owner = s.scalar(select(QiInspectorCert.worker_seq).where(QiInspectorCert.attach_group_seq == group).limit(1))
    if owner is not None and owner != worker_seq:
        errs.add(block, row, "attach_group_seq", "다른 작업자의 증빙 묶음입니다.")
        return None
    return group


def cert_save(worker_seq: int, rows: list[dict], *, attach_group_seq: int | None = None, block: str = "cert",
              session: Session | None = None) -> list[QiInspectorCert]:
    """자격 행 저장(5.24절). `rows`의 각 행: `_state` `A`(새 행) | `U`(`cert_seq` 필수) | `D`(`cert_seq`), 칸은 `CERT_FIELDS`.
    새 행의 다음 시력 검사일을 비우면 검사일 + `qi.eye_exam_months`개월. 상태는 서버가 판정한다(`정지`는 [정지]·[정지 해제]만 바꾼다).
    오류는 행 번호(요청의 행 순서)와 함께 한 번에 낸다. 돌려주는 것: 저장한 행(지운 행 제외)."""
    s = _s(session)
    if s.get(MdWorker, worker_seq) is None:
        raise NotFound("없는 작업자입니다.")
    today = clock.today()
    errs = Errors()
    months = env_int("qi.eye_exam_months", 12, session=s)
    plan: list[tuple[int, str, QiInspectorCert | None, dict]] = []
    for i, r in enumerate(rows):
        st = r.get("_state")
        if st not in ("A", "U", "D"):
            continue
        obj = None
        if st != "A":
            obj = s.get(QiInspectorCert, int(r["cert_seq"])) if r.get("cert_seq") else None
            if obj is None or obj.worker_seq != worker_seq:
                errs.add(block, i, "cert_no", "이미 지워졌거나 이 작업자의 자격이 아닙니다. 다시 조회하십시오.")
                continue
        if st == "D":
            plan.append((i, st, obj, {}))
            continue
        d = {k: r.get(k) for k in CERT_FIELDS}
        for k in ("cert_basis", "issuer", "cert_no"):
            d[k] = (d.get(k) or "").strip() or None
        if d.get("eye_next_date") is None and d.get("eye_exam_date") is not None:
            d["eye_next_date"] = add_months(d["eye_exam_date"], months)
        if st == "U":
            for k in ("insp_item_seq", "level"):  # 방법·레벨은 저장한 뒤 바꾸지 않는다(새 레벨은 새 행): 요청 값은 무시
                d[k] = getattr(obj, k)
        _check_cert(s, worker_seq, d, errs, block, i, today, obj.cert_seq if obj else None)
        plan.append((i, st, obj, d))
    live = [p for p in plan if p[1] != "D"]
    # 같은 요청 안의 행끼리도 겹치면 안 된다(DB에는 아직 없다)
    for a in range(len(live)):
        for b in range(a + 1, len(live)):
            da, db_ = live[a][3], live[b][3]
            if da.get("insp_item_seq") == db_.get("insp_item_seq") and da.get("level") == db_.get("level") and da.get("valid_from") \
                    and db_.get("valid_from") and da["valid_from"] <= db_["valid_to"] and db_["valid_from"] <= da["valid_to"]:
                errs.add(block, live[b][0], "valid_from", "같은 방법·같은 레벨의 자격과 유효 기간이 겹칩니다. 레벨이 다를 때만 겹칠 수 있습니다.")
    group = None
    if live:
        group = _evidence_group(s, worker_seq, attach_group_seq, errs, "head", None)
    errs.raise_if_any()
    out: list[QiInspectorCert] = []
    for i, st, obj, d in plan:
        if st == "D":
            s.delete(obj)
            continue
        if obj is None:
            obj = QiInspectorCert(worker_seq=worker_seq, state=code("5524", "유효", session=s), attach_group_seq=0, **d)
            s.add(obj)
            s.flush()
        else:
            for k, v in d.items():
                setattr(obj, k, v)
        if group and obj.attach_group_seq != group:
            first = s.scalar(select(QiInspectorCert.cert_seq).where(QiInspectorCert.attach_group_seq == group).order_by(QiInspectorCert.cert_seq).limit(1))
            if first is None:  # 이 묶음을 처음 쓰는 행이 묶음의 원천이 된다
                attachmod.claim(group, CERT_TABLE, obj.cert_seq, session=s)
            obj.attach_group_seq = group
        obj.state = code("5524", cert_state(obj, today, s), session=s)
        out.append(obj)
    s.flush()
    return out


def cert_stop(cert_seq: int, reason: str, *, session: Session | None = None) -> QiInspectorCert:
    """[정지](5.24절): 사유 필수. 정지 중인 자격은 판독 판정에서 빠진다."""
    s = _s(session)
    c = s.get(QiInspectorCert, cert_seq)
    if c is None:
        raise NotFound("없는 자격입니다. 다시 조회하십시오.")
    if not (reason or "").strip():
        raise Invalid("정지 사유를 넣으십시오.")
    if code_name(c.state, session=s) == "정지":
        raise Conflict("이미 정지된 자격입니다.")
    c.state, c.stop_reason = code("5524", "정지", session=s), reason.strip()[:200]
    s.flush()
    return c


def cert_resume(cert_seq: int, *, session: Session | None = None) -> QiInspectorCert:
    """[정지 해제](5.24절): 날짜로 상태를 다시 판정한다(만료된 자격은 `만료`로 돌아온다)."""
    s = _s(session)
    c = s.get(QiInspectorCert, cert_seq)
    if c is None:
        raise NotFound("없는 자격입니다. 다시 조회하십시오.")
    if code_name(c.state, session=s) != "정지":
        raise Conflict("정지된 자격이 아닙니다.")
    c.state, c.stop_reason = code("5524", "유효", session=s), None
    c.state = code("5524", cert_state(c, clock.today(), s), session=s)
    s.flush()
    return c


# ================================================================ 외부 입회자 (5.26절)

WITNESS_FIELDS = ("witness_name", "cust_seq", "insp_party", "cert_text", "phone", "email", "pjt_no", "use_yn")


def _check_witness(s: Session, d: dict, errs: Errors, block: str, row: int | None) -> None:
    if not (d.get("witness_name") or "").strip():
        errs.add(block, row, "witness_name", "성명은 필수 항목입니다.")
    if not d.get("cust_seq") or s.get(MdCust, int(d["cust_seq"])) is None:
        errs.add(block, row, "cust_seq", "소속(공인검사기관·발주처)을 고르십시오.")
    party = code_name(d.get("insp_party"), session=s) if d.get("insp_party") else None
    if party not in ("공인검사원", "발주처"):
        errs.add(block, row, "insp_party", "주체는 공인검사원 또는 발주처여야 합니다.")
    email = (d.get("email") or "").strip()
    if email and ("@" not in email or email.startswith("@") or email.endswith("@") or " " in email):
        errs.add(block, row, "email", "메일 주소 형식이 아닙니다.")
    phone = (d.get("phone") or "").strip()
    if phone and not all(ch.isdigit() or ch in "+-() " for ch in phone):
        errs.add(block, row, "phone", "연락처는 숫자와 + - ( ) 만 쓸 수 있습니다.")


def witness_save(data: dict, witness_seq: int | None = None, *, block: str = "witness", row: int | None = None,
                 session: Session | None = None) -> QiWitness:
    """외부 입회자 저장. 새로 만들거나(`witness_seq` 없음) 고친다. 지우지 않고 `use_yn`을 끈다.
    주체는 공인검사원·발주처만(`6032`의 자체는 입회자가 아니다), 소속은 `md_cust`에 있어야 한다. 서명 견본 첨부 묶음은 건드리지 않는다."""
    s = _s(session)
    w = s.get(QiWitness, witness_seq) if witness_seq else None
    if witness_seq and w is None:
        raise NotFound("이미 지워졌거나 없는 입회자입니다. 다시 조회하십시오.")
    merged = {k: (data[k] if k in data else (getattr(w, k) if w is not None else None)) for k in WITNESS_FIELDS}
    errs = Errors()
    _check_witness(s, merged, errs, block, row)
    errs.raise_if_any()
    vals = {k: (v.strip() if isinstance(v, str) else v) or None for k, v in merged.items() if k != "use_yn"}
    vals["use_yn"] = True if merged["use_yn"] in (None, "") else bool(merged["use_yn"])
    if w is None:
        w = QiWitness(**vals)
        s.add(w)
    else:
        for k, v in vals.items():
            setattr(w, k, v)
    s.flush()
    return w


def witness_candidates(party: str | int, pjt_no: str | None = None, *, session: Session | None = None) -> list[QiWitness]:
    """통지 상대 후보(7.3절 접수): 사용 중인 그 주체(`공인검사원`·`발주처` 이름 또는 6032 코드)의 입회자 중 프로젝트가 맞는 것
    (`pjt_no`가 비어 있으면 모든 프로젝트용만이 아니라 모두, 값이 있으면 그 프로젝트 전용 + 모든 프로젝트용). 프로젝트 전용이 먼저."""
    s = _s(session)
    pc = party if str(party).startswith("6032") else code("6032", str(party), session=s)
    q = select(QiWitness).where(QiWitness.insp_party == pc, QiWitness.use_yn == True)  # noqa: E712
    rows = list(s.scalars(q.order_by(QiWitness.witness_seq)))
    if pjt_no:
        rows = [w for w in rows if w.pjt_no in (None, pjt_no)]
        rows.sort(key=lambda w: (w.pjt_no is None, w.witness_seq))
    return rows
