"""IF-GW-02 받는 처리 본체 `receive_draft` (그룹웨어 04 7.2절, 연동 계약 4.1절, 개요 G3). 수신 장치에 이은 곳은 `interfaces/drafts.py`.

검사 순서(7.2절 표) — 처음 걸리는 것 하나로 답한다. 거절은 `Invalid`(422)·`Conflict`(409)에 업무 코드(4509)를 `code=`로 실어 던진다.
거절 기록(`ex_draft_reject`)은 요청 트랜잭션이 되돌려져도 남아야 하므로 `interfaces/drafts.py`가 따로 연 세션에서 커밋한다.

| 순서 | 검사 | 코드 |
|---|---|---|
| ③ | 문서 종류 매핑이 있고 사용, `gw_form_cd`가 오면 매핑의 양식코드와 같음 | 문서종류없음 / 양식코드다름 |
| ④ | 02 `form_get(form_cd).use_yn` | 양식사용안함 |
| ⑤ | 01 `emp_can_draft`, `dept_get` | 기안자불가 / 기안부서없음 |
| ⑥ | 본문 형식·금액·등급·출처·PM·첨부 | 본문형식 / 금액불일치 / PM없음 / 첨부형식 |
| ⑦ | 같은 키(문서 종류 + ERP 문서 번호 + 회차)의 작성 건 | 회차종료 / 회차지남 / 회차만료, 또는 재발급 |
| ⑧ | 만들기 | — |

ERP가 보내는 모양(`erp/modules/sy/appr.py`의 `submit`)을 그대로 받는다. 설계서와 다른 점(보고): 명세 열 `type`이 영어(`text`·`amount`·`int`·`qty`·`price`·
`date`)로 온다 → 한글 칸형식으로 옮겨 저장한다. 구매품의의 수량·단가·금액·총수량은 문자열 숫자로 온다 → 숫자로 바꿔 견준다(저장은 받은 값 그대로).
`sec_grade`·`data_origin`은 정수로 온다(이름·코드도 받는다). 첨부 `url`은 `/if/v1/erp/files/{키}` 상대 주소로 온다(절대 주소도 받는다).
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, Invalid

from ..al.services import line_suggest
from ..fm.body import erp_hash
from ..fm.services import form_body_check, form_get
from ..og.services import dept_get, emp_can_draft, emp_get, user_of_emp
from ..sy.attach_services import attach_import_erp
from ..sy.services import env, env_int, grade_max, next_no, system_user
from .mapping import map_by_kind, map_fields, spec_setup
from .models import ExDocMap, ExDraft, ExMapField
from .util import (KOREAN_TYPES, ST_CANCELED, ST_DOING, ST_EXPIRED, ST_SUBMITTED, TYPE_MAP, canonical_json, grade_code, iso_kst,
                   new_token, origin_code, sha256_hex, to_dec)

_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
ERP_FILE_PATH = "/if/v1/erp/files/"
REJECT_CODES = ("문서종류없음", "양식코드다름", "양식사용안함", "기안자불가", "기안부서없음", "본문형식", "금액불일치", "PM없음", "첨부형식",
                "회차종료", "회차지남", "회차만료")


def reject_422(reason: str, message: str) -> Invalid:
    return Invalid(message, code=reason)


def reject_409(reason: str, message: str) -> Conflict:
    return Conflict(message, code=reason)


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _st(s: Session, name: str) -> str:
    return code("4501", name, session=s)


# ---------------------------------------------------------------- ⑥ 본문 형식


def _check_value(typ: str, v: Any, where: str) -> None:
    """칸 하나의 값이 형식(글·긴 글·숫자·금액·날짜)에 맞는지. 비었으면 형식 검사를 건너뛴다(필수는 따로 본다)."""
    if _empty(v):
        return
    if typ in ("글", "긴 글"):
        if not isinstance(v, str):
            raise reject_422("본문형식", f"{where}은(는) 글이어야 합니다.")
    elif typ in ("숫자", "금액"):
        if to_dec(v) is None:
            raise reject_422("본문형식", f"{where}은(는) 숫자여야 합니다.")
    elif typ == "날짜":
        try:
            if not isinstance(v, str):
                raise ValueError
            date.fromisoformat(v.strip())
        except ValueError:
            raise reject_422("본문형식", f"{where}은(는) YYYY-MM-DD 날짜여야 합니다.") from None


def _convert_head(head: Any, defs: list[dict], warnings: list[str]) -> tuple[list[dict], dict[str, Any]]:
    if not isinstance(head, list) or not head:
        raise reject_422("본문형식", "본문 머리표(body.head)가 없습니다.")
    by_key = {f["key"]: f for f in defs}
    out, seen = [], {}
    for it in head:
        if not isinstance(it, dict) or not isinstance(it.get("key"), str) or "value" not in it:
            raise reject_422("본문형식", "머리표 항목은 {key, label, value}여야 합니다.")
        k = it["key"]
        if k in seen:
            raise reject_422("본문형식", f"머리표 키 '{k}'가 두 번 있습니다.")
        f = by_key.get(k)
        if f is None:
            raise reject_422("본문형식", f"머리표 키 '{k}'는 필드 정의(04-02)에 없습니다.")
        _check_value(f["type"], it["value"], f"머리표 '{f['label']}'")
        label = it.get("label") if isinstance(it.get("label"), str) and it.get("label").strip() else f["label"]
        if label != f["label"]:
            warnings.append(f"머리표 '{k}'의 이름이 정의와 다릅니다(받은 값: {label}).")
        seen[k] = it["value"]
        out.append({"key": k, "label": label, "value": it["value"]})  # ERP가 보낸 이름·순서·값 그대로
    for f in defs:
        if f["required"] and _empty(seen.get(f["key"])):
            raise reject_422("본문형식", f"머리표 '{f['label']}'({f['key']})이(가) 비었습니다.")
    return out, seen


def _convert_spec(spec: Any, defs: list[dict], setup: dict, warnings: list[str]) -> dict:
    if not isinstance(spec, dict) or not isinstance(spec.get("cols"), list) or not isinstance(spec.get("rows"), list):
        raise reject_422("본문형식", "본문 명세표(body.spec)는 cols·rows가 있어야 합니다.")
    by_key = {f["key"]: f for f in defs}
    cols, col_type = [], {}
    for c in spec["cols"]:
        if not isinstance(c, dict) or not isinstance(c.get("key"), str):
            raise reject_422("본문형식", "명세표 열은 {key, label, type}여야 합니다.")
        k = c["key"]
        f = by_key.get(k)
        if f is None:  # 더 보내면 버리지 않고 거절한다(7.2절 ⑥)
            raise reject_422("본문형식", f"명세표 열 '{k}'는 필드 정의(04-02)에 없습니다.")
        if k in col_type:
            raise reject_422("본문형식", f"명세표 열 '{k}'가 두 번 있습니다.")
        raw_type = c.get("type")
        typ = TYPE_MAP.get(raw_type) or (raw_type if raw_type in KOREAN_TYPES else None)
        if typ is None:
            raise reject_422("본문형식", f"명세표 열 '{k}'의 형식 '{raw_type}'을(를) 알 수 없습니다.")
        if typ != f["type"]:
            raise reject_422("본문형식", f"명세표 열 '{k}'의 형식({typ})이 정의({f['type']})와 다릅니다.")
        label = c.get("label") if isinstance(c.get("label"), str) and c.get("label").strip() else f["label"]
        if label != f["label"]:
            warnings.append(f"명세표 열 '{k}'의 이름이 정의와 다릅니다(받은 값: {label}).")
        col_type[k] = typ
        cols.append({"key": k, "label": label, "type": typ})  # 형식은 한글 칸형식으로 옮긴다
    for f in defs:
        if f["required"] and f["key"] not in col_type:
            raise reject_422("본문형식", f"명세표 열 '{f['label']}'({f['key']})이(가) 없습니다.")
    rows = spec["rows"]
    row_max = env_int("ex.spec_row_max", 500)
    if setup["row_max"]:
        row_max = min(row_max, setup["row_max"])
    if len(rows) > row_max:
        raise reject_422("본문형식", f"명세표 행은 {row_max}개까지입니다(받은 행 {len(rows)}).")
    sums: dict[str, Decimal] = {c["key"]: Decimal(0) for c in cols if by_key[c["key"]]["sum"]}
    for i, r in enumerate(rows, start=1):
        if not isinstance(r, dict):
            raise reject_422("본문형식", f"명세표 {i}행은 {{키: 값}}이어야 합니다.")
        for k, v in r.items():
            if k not in col_type:
                raise reject_422("본문형식", f"명세표 {i}행의 키 '{k}'가 열 정의에 없습니다.")
            _check_value(col_type[k], v, f"명세표 {i}행 '{by_key[k]['label']}'")
        for f in defs:
            if f["required"] and _empty(r.get(f["key"])):
                raise reject_422("본문형식", f"명세표 {i}행 '{f['label']}'({f['key']})이(가) 비었습니다.")
        for k in sums:
            d = to_dec(r.get(k))
            if d is not None:
                sums[k] += d
    out = {"cols": cols, "rows": rows}
    total = spec.get("total")
    if sums or setup["has_total"]:
        # 합계 행 = 서버가 다시 더한 값(받은 값을 믿지 않는다, 02 7.2절 3번과 같은 생각)
        if not isinstance(total, dict):
            raise reject_422("본문형식", "명세표의 합계 행(total)이 없습니다.")
        for k, v in total.items():
            if k not in sums:
                raise reject_422("본문형식", f"합계 행의 키 '{k}'는 합계 열이 아닙니다.")
        for k, want in sums.items():
            got = to_dec(total.get(k))
            if got is None or got != want:
                raise reject_422("본문형식", f"합계 행 '{by_key[k]['label']}'이(가) 행의 합({want.normalize():f})과 다릅니다.")
        out["total"] = total
    elif total not in (None, {}):
        raise reject_422("본문형식", "이 문서 종류의 명세표에는 합계 행이 없습니다.")
    return out


def _file_key_ok(url: Any, base: str) -> bool:
    """첨부 `url`: `/if/v1/erp/files/{키}`. 절대 주소면 `if.erp_base_url`과 같은 호스트(설정이 있을 때). 상대 주소는 그대로 받는다(ERP가 보내는 모양)."""
    if not isinstance(url, str) or not url:
        return False
    u = urlsplit(url)
    if not u.path.startswith(ERP_FILE_PATH) or len(u.path) <= len(ERP_FILE_PATH):
        return False
    if u.netloc and base:
        b = urlsplit(base)
        return (u.scheme, u.netloc) == (b.scheme, b.netloc)
    return True


def _check_attachments(files: Any, s: Session) -> list[dict]:
    if files in (None, ""):
        return []
    if not isinstance(files, list):
        raise reject_422("첨부형식", "첨부 목록(attachments)은 목록이어야 합니다.")
    mx = env_int("ex.attach_max_files", 20, session=s)
    if len(files) > mx:
        raise reject_422("첨부형식", f"첨부는 {mx}개까지입니다(받은 {len(files)}개).")
    base = (env("if.erp_base_url", None, session=s) or "").strip()
    for i, f in enumerate(files, start=1):
        if not isinstance(f, dict) or _empty(f.get("file_name")):
            raise reject_422("첨부형식", f"{i}번째 첨부의 파일 이름이 없습니다.")
        size = f.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise reject_422("첨부형식", f"{i}번째 첨부의 크기가 올바르지 않습니다.")
        if not isinstance(f.get("hash"), str) or not _HASH_RE.match(f["hash"]):
            raise reject_422("첨부형식", f"{i}번째 첨부의 해시가 올바르지 않습니다(64자 16진수).")
        if not _file_key_ok(f.get("url"), base):
            raise reject_422("첨부형식", f"{i}번째 첨부의 조회 주소가 올바르지 않습니다.")
    return files


# ---------------------------------------------------------------- 본체


def _keys(p: dict) -> dict:
    """기록·로그에 쓸 값(받은 그대로, 길이만 자른다)."""
    rnd = p.get("appr_round")
    return {"doc_kind_cd": str(p.get("doc_kind_cd") or "")[:30], "erp_doc_no": (str(p["erp_doc_no"])[:30] if p.get("erp_doc_no") is not None else None),
            "appr_round": rnd if isinstance(rnd, int) and not isinstance(rnd, bool) and -32768 < rnd < 32768 else None,
            "drafter_emp_no": (str(p["drafter_emp_no"])[:20] if p.get("drafter_emp_no") is not None else None),
            "erp_form_cd": (str(p["gw_form_cd"])[:30] if p.get("gw_form_cd") else None)}


def receive_draft(s: Session, p: Any, request_id: str) -> dict:
    """7.2절. `{result, draft_no, compose_url, expires_at, reissued, suggest, warnings}`. 거절은 `Invalid`·`Conflict`(코드 4509)."""
    if not isinstance(p, dict):
        raise reject_422("본문형식", "요청 본문이 JSON 객체가 아닙니다.")
    warnings: list[str] = []
    with ctxmod.use(user_seq=system_user("SYSTEM-ERP", session=s)):
        return _receive(s, p, request_id, warnings)


def _receive(s: Session, p: dict, request_id: str, warnings: list[str]) -> dict:
    kind = p.get("doc_kind_cd")
    # ③ 문서 종류 매핑
    m = map_by_kind(kind, session=s) if isinstance(kind, str) and kind else None
    if m is None or not m["use"]:
        raise reject_422("문서종류없음", "문서 종류 매핑이 없거나 사용하지 않습니다.")
    gw_form = p.get("gw_form_cd")
    if not _empty(gw_form) and gw_form != m["form_cd"]:
        raise reject_422("양식코드다름", f"ERP의 그룹웨어양식코드({gw_form})가 매핑의 양식코드({m['form_cd']})와 다릅니다.")
    for k_in, k_exp, what in (("doc_kind_name", m["doc_kind_name"], "결재문서명"), ("confirm_name", m["erp_confirm_name"], "확정명")):
        v = p.get(k_in)
        if _empty(v):
            warnings.append(f"ERP가 {what}을(를) 보내지 않아 짝 점검을 건너뜁니다.")
        elif k_exp and v != k_exp:
            warnings.append(f"ERP의 {what}({v})이(가) 기대값({k_exp})과 다릅니다.")
    if _empty(gw_form):
        warnings.append("ERP가 그룹웨어양식코드를 보내지 않아 짝 점검을 건너뜁니다.")
    # ④ 양식 사용
    form = form_get(m["form_seq"], session=s)
    if form is None or not form["use_yn"]:
        raise reject_422("양식사용안함", "연동 양식을 사용하지 않습니다.")
    # ⑤ 기안자·기안부서
    emp_no, dept_cd = p.get("drafter_emp_no"), p.get("draft_dept_cd")
    if _empty(emp_no) or not isinstance(emp_no, str):
        raise reject_422("기안자불가", "기안자 사번이 없습니다(없음).")
    r = emp_can_draft(emp_no, clock.today(), session=s)
    if not r["ok"]:
        raise reject_422("기안자불가", f"기안자를 쓸 수 없습니다({r['reason']}).")
    d_info = dept_get(dept_cd, session=s) if isinstance(dept_cd, str) and dept_cd else None
    if d_info is None or not d_info.get("active"):
        raise reject_422("기안부서없음", "기안 부서를 찾을 수 없거나 사용하지 않습니다.")
    # ⑥ 본문 형식
    rnd, erp_no = p.get("appr_round"), p.get("erp_doc_no")
    if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd < 1 or rnd > 32767:
        raise reject_422("본문형식", "상신 회차(appr_round)는 1 이상의 정수여야 합니다.")
    if _empty(erp_no) or not isinstance(erp_no, str) or len(erp_no) > 30:
        raise reject_422("본문형식", "ERP 문서 번호(erp_doc_no)가 없거나 30자를 넘습니다.")
    if len(emp_no) > 20 or len(dept_cd) > 10:
        raise reject_422("본문형식", "기안자 사번·기안부서코드의 길이가 맞지 않습니다.")
    body = p.get("body")
    if not isinstance(body, dict):
        raise reject_422("본문형식", "본문(body)이 없습니다.")
    if len(canonical_json(body).encode("utf-8")) > env_int("ex.body_max_kb", 1024, session=s) * 1024:
        raise reject_422("본문형식", "본문이 너무 큽니다.")
    head_defs, spec_defs = map(lambda part: map_fields(m["map_seq"], part, session=s), ("머리표", "명세표"))
    head_items, head_vals = _convert_head(body.get("head"), head_defs, warnings)
    spec = _convert_spec(body.get("spec"), spec_defs, spec_setup(m["map_seq"], session=s), warnings)
    title = p.get("title")
    if not _empty(title) and (not isinstance(title, str) or len(title.strip()) > 200):
        raise reject_422("본문형식", "제목(title)은 200자까지의 글이어야 합니다.")
    for k in ("erp_user_id",):
        if not _empty(p.get(k)) and (not isinstance(p[k], str) or len(p[k]) > 50):
            raise reject_422("본문형식", "ERP 사용자(erp_user_id)는 50자까지의 글이어야 합니다.")
    # 결재 금액: `amount` ≥ 0, 머리표의 결재금액 칸과 같아야 한다(금액불일치)
    amount = to_dec(p.get("amount"))
    if amount is None or amount < 0:
        raise reject_422("본문형식", "결재 금액(amount)은 0 이상의 숫자여야 합니다.")
    head_amount = to_dec(head_vals.get(m["amount_key"]))
    if head_amount is None:
        raise reject_422("본문형식", f"머리표의 결재 금액 칸({m['amount_key']})이 없거나 숫자가 아닙니다.")
    if head_amount != amount:
        raise reject_422("금액불일치", "요청의 결재 금액이 머리표의 결재 금액 칸과 다릅니다.")
    # 등급·출처
    try:
        erp_grade, origin = grade_code(p.get("sec_grade"), s), origin_code(p.get("data_origin"), s)
    except ValueError as e:
        raise reject_422("본문형식", str(e)) from None
    # PM
    pjt_no = (p.get("pjt_no") or "").strip() if isinstance(p.get("pjt_no"), str) else None
    pm_no = (p.get("pjt_pm_emp_no") or "").strip() if isinstance(p.get("pjt_pm_emp_no"), str) else None
    if pjt_no and len(pjt_no) > 20 or pm_no and len(pm_no) > 20:
        raise reject_422("본문형식", "프로젝트번호·PM 사번은 20자까지입니다.")
    need_pm = m["pm_required"] == "필수" or (m["pm_required"] == "조건" and bool(pjt_no))
    if need_pm and (not pm_no or emp_get(pm_no, session=s) is None):
        raise reject_422("PM없음", "프로젝트 책임자(PM) 사번이 없거나 그룹웨어에서 찾을 수 없습니다.")
    # 첨부 형식
    files = _check_attachments(p.get("attachments"), s)
    # 양식의 본문 틀에 맞춰 ERP 조각을 옮긴다(ERP `{head, spec}` → 02 7.2절 `parts`)
    parts = _to_parts(form, head_items, spec)
    chk = form_body_check(form["form_seq"], {"tpl_cd": form["tpl"]["tpl_cd"], "tpl_rev": form["tpl"]["tpl_rev"], "parts": parts},
                          "임시저장", session=s)
    if not chk["ok"]:
        raise reject_422("본문형식", "양식의 본문 틀과 맞지 않습니다: " + chk["errors"][0]["message"])
    body_doc, body_hash = chk["body"], chk["erp_hash"]
    erp_body_hash = sha256_hex(canonical_json(body))
    now = clock.now().replace(microsecond=0)
    title_text = _title(m, (title or "").strip(), erp_no)
    # ⑦ 같은 키
    mode, same = _same_key(s, m, kind, erp_no, rnd, emp_no, now)
    _note_received(s, m, p, now)
    if mode == "reissue":
        return _reissue(s, same, erp_body_hash, now, warnings)
    # ⑧ 만들기 (세이브포인트: 첨부 가져오기가 실패하면 이 안의 쓰기를 모두 되돌린 뒤 거절한다)
    with s.begin_nested():
        sec_grade = grade_max(erp_grade, form["default_grade"], session=s)
        d = ExDraft(draft_no=next_no("EX_DRAFT_NO", now.date(), session=s), map_seq=m["map_seq"], doc_kind_cd=kind, erp_doc_no=erp_no,
                    appr_round=rnd, if_request_id=request_id, status=_st(s, ST_DOING), drafter_emp_no=emp_no,
                    drafter_user_seq=user_of_emp(emp_no, session=s), draft_dept_cd=dept_cd,
                    erp_user_id=p.get("erp_user_id") or None, form_seq=form["form_seq"], title=title_text,
                    body_json=json.dumps(body_doc, ensure_ascii=False), body_hash=body_hash, erp_body_hash=erp_body_hash,
                    amount=amount, pjt_no=pjt_no or None, pjt_pm_emp_no=pm_no or None, erp_sec_grade=erp_grade, sec_grade=sec_grade,
                    data_origin=origin, attach_count=len(files), received_at=now,
                    expires_at=now.replace(microsecond=0) + _valid(s), token_issue_cnt=1)
        s.add(d)
        s.flush()
        if files:
            try:
                d.attach_group_seq = attach_import_erp(files, sec_grade, origin, "04", "ex_draft", d.draft_seq, session=s)
            except Invalid as e:
                raise reject_422("첨부형식", e.message) from None
        sug = line_suggest(form["form_seq"], emp_no, dept_cd, amount, pjt_no or None,
                           {"pjt_pm_emp_no": pm_no or None, "sec_grade": code_name(sec_grade, session=s)}, now.date(), session=s)
        d.suggested_json = json.dumps(sug, ensure_ascii=False, default=str)
        d.suggest_block_cnt, d.suggest_warn_cnt = min(len(sug.get("blocks") or []), 255), min(len(sug.get("warnings") or []), 255)
        token = new_token()
        d.token_hash, d.token_issued_at = sha256_hex(token), now
        s.flush()
    return _response(s, d, token, False, warnings)


# ---------------------------------------------------------------- 도우미


def _valid(s: Session):
    from datetime import timedelta

    return timedelta(minutes=env_int("ex.compose_valid_min", 30, session=s))


def _to_parts(form: dict, head_items: list[dict], spec: dict) -> list[dict]:
    """양식의 본문 틀(`form_get(…)["tpl"]["parts"]`)에서 `src` = ERP인 조각 번호에 맞춰 옮긴다."""
    parts: list[dict] = []
    for tp in form["tpl"]["parts"]:
        if tp["src"] != "ERP":
            continue
        if tp["kind"] == "머리표":
            parts.append({"part_no": tp["part_no"], "kind": "머리표", "src": "ERP", "items": head_items})
        elif tp["kind"] == "명세표":
            parts.append({"part_no": tp["part_no"], "kind": "명세표", "src": "ERP", **spec})
    kinds = {x["kind"] for x in parts}
    if not {"머리표", "명세표"} <= kinds:
        raise reject_422("본문형식", "연동 양식의 본문 틀에 ERP 머리표·명세표 조각이 없습니다.")
    return parts


def _same_key(s: Session, m: dict, kind: str, erp_no: str, rnd: int, emp_no: str, now: datetime) -> tuple[str, ExDraft | None]:
    """⑦ 같은 키. `("new", None)` 또는 `("reissue", 작성 건)`. 걸리면 409."""
    rows = s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == kind, ExDraft.erp_doc_no == erp_no)
                     .order_by(ExDraft.draft_seq.desc())).all()
    same = [d for d in rows if d.appr_round == rnd]
    active = next((d for d in same if code_name(d.status, session=s) in (ST_DOING, ST_SUBMITTED)), None)
    if active is not None:
        if code_name(active.status, session=s) == ST_SUBMITTED:
            raise reject_409("회차종료", "그 회차는 이미 결재 문서가 되었습니다. 회차를 올려 다시 상신하십시오.")
        if active.drafter_emp_no != emp_no:
            raise reject_409("회차종료", "같은 회차의 작성 건이 다른 기안자로 있습니다.")
        if active.expires_at <= now:
            raise reject_409("회차만료", "작성 유효 시각이 지났습니다. 회차를 올려 다시 상신하십시오.")
        return "reissue", active
    last = same[0] if same else None  # 만료·취소만 남았다: 가장 나중 건이 정한다
    if last is not None and code_name(last.status, session=s) == ST_EXPIRED:
        raise reject_409("회차만료", "그 회차의 작성 건이 만료되었습니다. 회차를 올려 다시 상신하십시오.")
    if any(d.appr_round > rnd for d in rows):
        raise reject_409("회차지남", "더 큰 회차의 작성 건이 이미 있습니다. 순서가 뒤바뀐 요청입니다.")
    return "new", None


def _title(m: dict, erp_title: str, erp_no: str) -> str:
    """제목 = ERP가 보낸 제목. 비면 제목 틀(`{erp_title}`·`{doc_kind_name}`·`{erp_doc_no}`), 그래도 비면 `{문서 종류 이름}_{ERP 문서 번호}`(3.3절)."""
    if erp_title:
        return erp_title
    t = m["title_tpl"].replace("{erp_title}", "").replace("{doc_kind_name}", m["doc_kind_name"]).replace("{erp_doc_no}", erp_no).strip()
    return t or f"{m['doc_kind_name']}_{erp_no}"


def _reissue(s: Session, d: ExDraft, erp_body_hash: str, now: datetime, warnings: list[str]) -> dict:
    """같은 작성 건 번호·같은 유효 시각에 새 토큰(7.2절 ⑦). 앞 토큰은 바로 무효(해시를 바꾼다)."""
    if d.erp_body_hash != erp_body_hash:
        raise reject_422("본문형식", "작성 중에는 ERP 문서를 고칠 수 없습니다(본문이 앞서 받은 것과 다릅니다).")
    token = new_token()
    d.token_hash, d.token_issued_at, d.token_void_reason = sha256_hex(token), now, "재발급"
    d.token_issue_cnt = (d.token_issue_cnt or 1) + 1
    s.flush()
    return _response(s, d, token, True, warnings)


def _response(s: Session, d: ExDraft, token: str, reissued: bool, warnings: list[str]) -> dict:
    base = (env("sy.base_url", "", session=s) or "").rstrip("/")
    return {"result": "ok", "draft_no": d.draft_no, "compose_url": f"{base}/approval/compose/erp/{d.draft_no}#{token}",
            "expires_at": iso_kst(d.expires_at), "reissued": reissued,
            "suggest": {"blocks": d.suggest_block_cnt, "warnings": d.suggest_warn_cnt}, "warnings": warnings}


def _note_received(s: Session, m: dict, p: dict, now: datetime) -> None:
    """7.2절 ⑧ 7번: 매핑의 `erp_seen_*`와 처음 받은 필드 키의 `ever_received_yn`. 받은 값의 기록이라 데이터 변경 기록(`@audited`)에는 남기지 않으려고
    ORM이 아닌 UPDATE로 쓴다."""
    s.execute(update(ExDocMap).where(ExDocMap.map_seq == m["map_seq"]).values(
        erp_seen_form_cd=(p.get("gw_form_cd") or None), erp_seen_kind_name=(p.get("doc_kind_name") or None),
        erp_seen_confirm_name=(p.get("confirm_name") or None), erp_seen_at=now))
    head_keys = {it["key"] for it in (p.get("body") or {}).get("head", [])}
    spec_keys = {c["key"] for c in ((p.get("body") or {}).get("spec") or {}).get("cols", [])}
    for part, keys in (("머리표", head_keys), ("명세표", spec_keys)):
        if keys:
            s.execute(update(ExMapField).where(ExMapField.map_seq == m["map_seq"], ExMapField.part_kind == code("4503", part, session=s),
                                               ExMapField.field_key.in_(keys), ExMapField.field_no > 0).values(ever_received_yn=True))
