"""WPS·PQR의 등록·개정·유효, WPS 대조, P번호 찾기, WPS 적용 현황 — MES 04 7.1·7.2절, 5.9~5.11·5.24·5.25절.

화면 04-01·04-02·04-03·04-17이 쓰고, 이음 일람표(04-10)·POP 패스 기록·`welder_check` 같은 다른 04 처리가 `wps_match`·`pno_of`를 그대로 부른다.
`mes.core`를 import하지 않는다(순환을 막는다). 세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않음).
작업자 인자 `who`에는 로그인한 사람(`Principal`)이나 작업자 키(int)를 넘긴다.

## 다른 에이전트가 쓰는 처리

| 처리 | 설명 |
|---|---|
| `wps_match(wps_rev_seq, cond)` | 7.2절 대조. 이음·패스 조건이 WPS 개정의 범위 안인지 판정 → `{ok, fails, combo_seq, combo_no, candidates}` |
| `wps_combo_match(wps_rev_seq, p_a, p_b, thk, od)` | 7.1절 적용 조합 찾기 → `WdWpsCombo` 또는 `None` |
| `wps_combo_candidates(wps_rev_seq, p_a, p_b, thk, od)` | 맞는 조합 전부(번호 순) |
| `pno_of(material)` | 재질 → P번호(04-17의 기준) → `{pno_seq, material, spec_text, p_no, group_no}` 또는 `None` |
| `wps_effective_due(today)` | `WD.QUAL.DAILY` 첫 단계(7.16절 1): 시행일이 된 `승인` 개정을 `유효`로 |
| `wps_rev_usage(wps_rev_seq)` | 그 개정을 쓰는 이음 수(상태별) |
| `wps_usage(plant_seq, …)` | 04-03 현황 행 |
| `rev_get(wps_rev_seq)`, `wps_current_rev(wps_no)` | 개정 행 조회 |

## 정한 것(설계서가 비워 둔 세부, 04 12절 표에도 있다)

- 작성한 사람·승인한 사람·인증한 사람·변경 변수를 기록한 사람은 **사용자 키(`user_seq`)**로 둔다. 네 눈 원칙의 비교가 `created_by`(사용자 키)와
  같은 종류여야 하고, 작업자 없는 설치 관리자도 작성·승인할 수 있어야 해서다.
- `wd_wps_rev.processes`는 층의 프로세스 이름을 순서대로 `+`로 이은 글이다(PQR의 `processes`와 같은 형식).
- WPS·PQR의 첨부 묶음은 개정·PQR을 만들 때 빈 묶음으로 같이 만든다(`attach_new_group`, 01 표준류와 같다). 파일 필수(★)는
  WPS는 [검토 요청], PQR은 [인증]에서 검사한다(저장 때는 파일을 올리기 전이라 막을 수 없다).
- 이 파일을 불러오면 첨부 API의 "작성 중인 개정만 첨부를 바꾼다" 목록(`attach_services.register_rev_table`)에 `wd_wps_rev`·`wd_pqr`를 등록한다
  (두 표의 `status`가 `작성`이 아니면 첨부를 바꾸지 못하게 서버가 막도록). 01 쪽을 고치지 않고 이 문서가 자기 표를 등록하는 방식이다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import F
from plant_common.screen.save import save_rows

from ..md.models import MdItem
from ..mt.models import MtIdtag, MtPiece, MtProdLot
from ..nt.services import nt_put
from ..sy import attach_services as att
from ..sy.models import SyAttachGroup
from ..sy.services import Who, _s, code, code_name, grade_level, group_members, has_func
from ..wo.models import WoWorkorder
from .models import (
    WdJoint, WdJointHist, WdPnoMap, WdPqr, WdRepair, WdWeld, WdWeldPass, WdWps, WdWpsChange, WdWpsCombo, WdWpsLayer, WdWpsRev,
)

# 첨부 API가 "작성이 아니면 첨부를 바꾸지 못한다"를 이 두 표에도 적용하게 한다(머리말).
att.register_rev_table("wd_wps_rev")
att.register_rev_table("wd_pqr")

FN_EDIT, FN_APPROVE, FN_CERTIFY, FN_JOINT_EDIT = "WD.WPS.EDIT", "WD.WPS.APPROVE", "WD.PQR.CERTIFY", "WD.JOINT.EDIT"
IN_PROGRESS = ("작성", "검토", "승인")  # 한 WPS에 동시에 하나만 있는 "진행 중" 개정
VAR_NEED_PQR = ("필수", "추가필수")
OWNER_DOC = "04"

REV_FIELDS = ("rev_no", "effective_date", "joint_design", "positions", "backing", "gas_text", "purge_required",
              "electrical_text", "technique", "change_summary", "sec_grade", "data_origin")
PQR_FIELDS = ("test_date", "processes", "base_spec_a", "base_spec_b", "p_no_a", "p_no_b", "thk_mm", "od_mm", "filler_class",
              "f_no", "a_no", "position", "preheat_c", "interpass_c", "pwht_text", "gas_text", "electrical_text",
              "test_summary", "witness", "test_org", "sec_grade", "data_origin", "remark")
COMBO_FIELDS = ("p_no_a", "p_no_b", "thk_min_mm", "thk_max_mm", "od_min_mm", "filler_spec", "filler_class", "f_no", "a_no",
                "preheat_min_c", "interpass_max_c", "pwht_req", "pwht_temp_min_c", "pwht_temp_max_c", "pwht_hold_min",
                "pwht_rate_from_c", "pwht_heat_rate_max", "pwht_cool_rate_max", "pwht_load_max_c", "pwht_note", "pqr_seq",
                "remark")
LAYER_FIELDS = ("sort_no", "layer_kind", "process", "filler_form", "filler_class", "f_no", "filler_dia_text", "current_range",
                "voltage_range", "polarity", "travel_range")
CHANGE_FIELDS = ("item", "before_text", "after_text", "var_kind", "pqr_seq")


# ================================================================ 도우미


def _st(name: str, s: Session) -> str:
    return code("1510", name, session=s)


def _st_name(c: Any, s: Session) -> str | None:
    return code_name(c, session=s)


def _actor_user(who: Who, s: Session) -> int | None:
    return att._actor(who, s)[0]


def _norm_code(major: str, v: Any, s: Session, label: str) -> str:
    """코드값(7자리) 또는 소분류 이름 → 코드값. 없으면 422."""
    t = str(v or "").strip()
    if len(t) == 7 and t.isdigit() and t.startswith(major):
        return t
    try:
        return code(major, t, session=s)
    except LookupError:
        raise Invalid(f"{label}이(가) 맞지 않습니다: {v}") from None


def _dec(v: Any) -> Decimal | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        raise Invalid(f"숫자가 아닙니다: {v}") from None


def _p(v: Any) -> str | None:
    """P번호 글: 앞뒤 공백을 떼고 대문자(예 `5a` → `5A`). 비면 None."""
    t = str(v).strip().upper() if v is not None else ""
    return t or None


def norm_positions(v: Any) -> str:
    """자세 목록 글 → 대문자·공백 없는 쉼표 목록(중복 제거). 예 `1g, 2G ,5G` → `1G,2G,5G`. 비었거나 이상하면 422."""
    items = [x.strip().upper() for x in re.split(r"[,\s]+", str(v or "")) if x.strip()]
    if not items:
        raise Invalid("자세를 넣으십시오(예 1G,2G,5G,6G).")
    bad = [x for x in items if not re.fullmatch(r"[0-9A-Z]{1,5}", x)]
    if bad:
        raise Invalid(f"자세 형식이 맞지 않습니다: {', '.join(bad)}")
    return ",".join(dict.fromkeys(items))


def process_names(s: Session) -> dict[str, str]:
    """`4501` 소분류 이름(대문자) → 코드."""
    from ..sy.services import code_list

    return {c["name"].upper(): c["code"] for c in code_list("4501", session=s)}


def norm_processes(v: Any, s: Session) -> str:
    """프로세스 글 → `GTAW+SMAW`. `+`·`,`·공백으로 가르고 `4501` 이름(또는 코드)이 아니면 422."""
    names = process_names(s)
    by_code = {c: n for n, c in names.items()}
    out: list[str] = []
    for tok in re.split(r"[+,\s]+", str(v or "")):
        tok = tok.strip()
        if not tok:
            continue
        name = by_code.get(tok) or (tok.upper() if tok.upper() in names else None)
        if name is None:
            raise Invalid(f"프로세스는 {', '.join(names)} 중에서 고르십시오: {tok}")
        if name not in out:
            out.append(name)
    if not out:
        raise Invalid("프로세스를 넣으십시오.")
    return "+".join(out)


def _grade(v: Any, s: Session) -> str:
    g = att._grade_code(v, s)
    if g is None:
        raise Invalid("등급을 넣으십시오.")
    return g


def _origin(v: Any, s: Session) -> str:
    return att._origin_code(v, s) or code("1512", "자사", session=s)


def _bind_group(s: Session, group_seq: int | None, table: str, seq: int, grade: str, origin: str) -> int:
    """문서에 첨부 묶음을 잇는다. 묶음이 없으면 빈 묶음을 만들고, 있으면 아직 어느 문서에도 안 붙은 묶음만 받는다."""
    if group_seq:
        g = s.get(SyAttachGroup, group_seq)
        if g is None or g.src_table not in (None, table) or g.src_seq not in (None, seq):
            raise Invalid("이 문서에 붙일 수 없는 첨부 묶음입니다.")
        g.src_table, g.src_seq = table, seq
        if g.owner_doc is None:
            g.owner_doc = OWNER_DOC
        if g.sec_grade is None:
            g.sec_grade = grade
        elif grade_level(g.sec_grade, session=s) < grade_level(grade, session=s):
            att.attach_raise_grade(group_seq, grade, session=s)
        return group_seq
    return att.attach_new_group(OWNER_DOC, table, seq, grade, origin, session=s)


def _body_files(s: Session, group_seq: int | None) -> list[dict]:
    return att.attach_list(group_seq, session=s) if group_seq else []


# ================================================================ P번호 (04-17, 3.4절, 7.8절)


def pno_of(material: str | None, *, session: Session | None = None) -> dict | None:
    """재질(01 `md_item.material`과 같은 글) → P번호 대응 한 줄. 사용 중인 행만. 없으면 `None`(재질이 표에 없는 품목, 3.4절 끝).

    반환: `{pno_seq, material, spec_text, p_no, group_no}`. 이음 일람표가 모재의 P번호를 채울 때 쓴다.
    """
    s = _s(session)
    m = (material or "").strip()
    if not m:
        return None
    r = s.scalars(select(WdPnoMap).where(WdPnoMap.material == m, WdPnoMap.use_yn == True)).first()  # noqa: E712
    if r is None:
        return None
    return {"pno_seq": r.pno_seq, "material": r.material, "spec_text": r.spec_text, "p_no": r.p_no, "group_no": r.group_no}


def pno_unmapped_materials(*, session: Session | None = None) -> list[dict]:
    """01 품목의 재질 중 `wd_pno_map`에 없는(또는 사용 중지인) 값: `[{material, item_count}]`(04-17 ☐대응 없는 재질만)."""
    s = _s(session)
    mapped = {m for m in s.scalars(select(WdPnoMap.material).where(WdPnoMap.use_yn == True))}  # noqa: E712
    q = select(MdItem.material, func.count()).where(MdItem.material != "").group_by(MdItem.material).order_by(MdItem.material)
    return [{"material": m, "item_count": n} for m, n in s.execute(q) if m and m not in mapped]


def pno_item_counts(materials: Iterable[str], *, session: Session | None = None) -> dict[str, int]:
    """재질 → 그 재질을 쓰는 01 품목 수(04-17 `쓰는 품목 수`)."""
    s = _s(session)
    ms = [m for m in set(materials) if m]
    if not ms:
        return {}
    q = select(MdItem.material, func.count()).where(MdItem.material.in_(ms)).group_by(MdItem.material)
    return {m: n for m, n in s.execute(q)}


def _base_item_seqs(s: Session, kind_name: str, seqs: set[int]) -> dict[int, int]:
    """모재 구분(3515) 이름과 키 → 품목 키."""
    if not seqs:
        return {}
    if kind_name == "피스":
        return {a: b for a, b in s.execute(select(MtPiece.piece_seq, MtPiece.item_seq).where(MtPiece.piece_seq.in_(seqs)))}
    if kind_name == "식별표":
        return {a: b for a, b in s.execute(select(MtIdtag.tag_seq, MtIdtag.item_seq).where(MtIdtag.tag_seq.in_(seqs)))}
    if kind_name == "생산Lot":
        return {a: b for a, b in s.execute(select(MtProdLot.prod_lot_seq, MtProdLot.item_seq).where(MtProdLot.prod_lot_seq.in_(seqs)))}
    return {}


def joints_by_base_material(material: str, *, only_status: Iterable[str] | None = None,
                            session: Session | None = None) -> list[tuple[WdJoint, str]]:
    """그 재질을 모재(A 또는 B)로 쓰는, 무효 아닌 이음: `[(이음, "A"|"B"|"AB")]`. `only_status`는 이음상태(4504) 이름들.

    이음의 모재는 03의 피스·식별표·생산Lot을 가리키고(`base_a_kind`·`base_a_seq`), 그 품목의 재질이 `material`이다.
    """
    s = _s(session)
    item_seqs = set(s.scalars(select(MdItem.item_seq).where(MdItem.material == material)))
    if not item_seqs:
        return []
    q = select(WdJoint).where(WdJoint.is_void == False)  # noqa: E712
    if only_status is not None:
        q = q.where(WdJoint.status.in_([code("4504", n, session=s) for n in only_status]))
    joints = list(s.scalars(q.where((WdJoint.base_a_seq.is_not(None)) | (WdJoint.base_b_seq.is_not(None)))
                            .order_by(WdJoint.joint_no)))
    out: list[tuple[WdJoint, str]] = []
    by_kind: dict[str, dict[str, set[int]]] = {}
    for j in joints:
        for side in ("a", "b"):
            kind, seq = getattr(j, f"base_{side}_kind"), getattr(j, f"base_{side}_seq")
            if kind and seq:
                by_kind.setdefault(code_name(kind, session=s) or "", {}).setdefault(side, set()).add(seq)
    item_of: dict[tuple[str, str, int], int] = {}
    for kn, sides in by_kind.items():
        for side, seqs in sides.items():
            for seq, item in _base_item_seqs(s, kn, seqs).items():
                item_of[(kn, side, seq)] = item
    for j in joints:
        hit = ""
        for side in ("a", "b"):
            kind, seq = getattr(j, f"base_{side}_kind"), getattr(j, f"base_{side}_seq")
            if kind and seq and item_of.get((code_name(kind, session=s) or "", side, seq)) in item_seqs:
                hit += side.upper()
        if hit:
            out.append((j, hit))
    return out


def pno_recheck(material: str, *, session: Session | None = None) -> list[dict]:
    """04-17 규칙 ③: 그 재질을 모재로 쓰는 `미착수` 이음의 P번호를 지금 표대로 다시 채우고 WPS 조합과 다시 대조한다.

    맞지 않는 이음의 목록 `[{joint_no, side, message}]`을 돌려준다(저장은 막지 않고 목록으로 보인다).
    """
    s = _s(session)
    pno = pno_of(material, session=s)
    bad: list[dict] = []
    for j, sides in joints_by_base_material(material, only_status=["미착수"], session=s):
        if "A" in sides:
            j.base_a_p_no = pno["p_no"] if pno else None
        if "B" in sides:
            j.base_b_p_no = pno["p_no"] if pno else None
        if pno is None:
            bad.append({"joint_no": j.joint_no, "side": sides, "message": "재질의 P번호 대응이 없습니다."})
            continue
        r = wps_match(j.wps_rev_seq, {"base_a_p_no": j.base_a_p_no, "base_b_p_no": j.base_b_p_no, "thk_mm": j.thk_mm,
                                       "od_mm": j.od_mm, "weld_position": j.weld_position}, session=s)
        if not r["ok"]:
            bad.append({"joint_no": j.joint_no, "side": sides, "message": "; ".join(f["message"] for f in r["fails"])})
    s.flush()
    return bad


# ================================================================ PQR (04-02, 7.1절)


def pqr_get(pqr_seq: int, *, session: Session | None = None) -> WdPqr:
    r = _s(session).get(WdPqr, pqr_seq)
    if r is None:
        raise NotFound("없는 PQR입니다. 다시 조회하십시오.")
    return r


def _pqr_values(data: dict, s: Session, errs: Errors, *, partial: bool) -> dict:
    """PQR 입력값 검사·정리. `partial`이면 있는 칸만."""
    out: dict[str, Any] = {}
    need = ("test_date", "processes", "base_spec_a", "base_spec_b", "p_no_a", "p_no_b", "thk_mm", "filler_class", "test_summary")
    labels = {"test_date": "시험일", "processes": "프로세스", "base_spec_a": "모재 규격 A", "base_spec_b": "모재 규격 B",
              "p_no_a": "P번호 A", "p_no_b": "P번호 B", "thk_mm": "시험편 두께", "filler_class": "재료 분류",
              "test_summary": "시험 결과 요약"}
    for k in PQR_FIELDS:
        if k not in data:
            if not partial and k in need:
                errs.add("head", None, k, f"{labels[k]}은(는) 필수 항목입니다.")
            continue
        v = data[k]
        if isinstance(v, str):
            v = v.strip()
        if v in (None, ""):
            if k in need:
                errs.add("head", None, k, f"{labels[k]}은(는) 필수 항목입니다.")
            out[k] = None if k not in ("test_summary",) else ""
            continue
        try:
            if k == "processes":
                v = norm_processes(v, s)
            elif k in ("p_no_a", "p_no_b"):
                v = _p(v)
            elif k in ("thk_mm", "od_mm"):
                v = _dec(v)
                if v is not None and v <= 0:
                    errs.add("head", None, k, "0보다 커야 합니다.")
            elif k == "sec_grade":
                v = _grade(v, s)
            elif k == "data_origin":
                v = _origin(v, s)
        except Invalid as e:
            errs.add("head", None, k, e.message)
            continue
        out[k] = v
    return out


def pqr_create(data: dict, *, session: Session | None = None) -> WdPqr:
    """새 PQR(`작성`). 번호는 사람이 넣고 중복은 409. 등급 기본 `대외비`, 출처 기본 `자사`."""
    s = _s(session)
    errs = Errors()
    no = (data.get("pqr_no") or "").strip()
    if not no:
        errs.add("head", None, "pqr_no", "PQR 번호는 필수 항목입니다.")
    vals = _pqr_values(data, s, errs, partial=False)
    errs.raise_if_any()
    if s.scalars(select(WdPqr).where(WdPqr.pqr_no == no)).first() is not None:
        raise Conflict(f"이미 있는 PQR 번호입니다: {no}")
    vals["sec_grade"] = vals.get("sec_grade") or code("1511", "대외비", session=s)
    vals["data_origin"] = vals.get("data_origin") or code("1512", "자사", session=s)
    r = WdPqr(pqr_no=no, status=_st("작성", s), attach_group_seq=0, **vals)
    s.add(r)
    s.flush()
    r.attach_group_seq = _bind_group(s, data.get("attach_group_seq"), "wd_pqr", r.pqr_seq, r.sec_grade, r.data_origin)
    s.flush()
    return r


def pqr_update(pqr: WdPqr, data: dict, *, session: Session | None = None) -> WdPqr:
    """작성 PQR을 고친다. 인증된 PQR은 시험 기록이라 고칠 수 없다(409). 번호는 바꾸지 않는다."""
    s = _s(session)
    changed = {k: v for k, v in data.items() if k in PQR_FIELDS}
    errs = Errors()
    vals = _pqr_values(changed, s, errs, partial=True)
    errs.raise_if_any()
    diff = {k: v for k, v in vals.items() if not (k in ("sec_grade", "data_origin") and v is None) and (getattr(pqr, k) or None) != (v or None)}
    if not diff:  # 화면이 머리 전체를 다시 보내므로 바뀐 것이 없으면 아무것도 하지 않는다
        return pqr
    if _st_name(pqr.status, s) != "작성":
        raise Conflict("작성 상태의 PQR만 고칠 수 있습니다. 잘못 넣었으면 [폐지]하고 새 번호로 넣으십시오.")
    for k, v in diff.items():
        setattr(pqr, k, v)
    if pqr.attach_group_seq:
        att.attach_raise_grade(pqr.attach_group_seq, pqr.sec_grade, session=s) if _group_lower(s, pqr.attach_group_seq, pqr.sec_grade) else None
    s.flush()
    return pqr


def _group_lower(s: Session, group_seq: int, grade: str) -> bool:
    g = s.get(SyAttachGroup, group_seq)
    return g is not None and g.sec_grade is not None and grade_level(g.sec_grade, session=s) < grade_level(grade, session=s)


def pqr_certify(pqr_seq: int, who: Who, *, session: Session | None = None) -> WdPqr:
    """[인증](7.1절 네 눈): `WD.PQR.CERTIFY` 기능, 넣은 사람과 다른 사람, 본문·시험 성적 파일이 있어야 한다. `작성` → `승인`."""
    s = _s(session)
    if not has_func(who, FN_CERTIFY, session=s):
        raise Forbidden(f"인증 권한({FN_CERTIFY})이 없습니다.")
    r = pqr_get(pqr_seq, session=s)
    if _st_name(r.status, s) != "작성":
        raise Conflict(f"'작성' 상태의 PQR만 인증할 수 있습니다(지금 {_st_name(r.status, s)}).")
    user = _actor_user(who, s)
    if user is not None and user == r.created_by:
        raise Forbidden("PQR을 넣은 사람과 인증하는 사람은 달라야 합니다.")
    if not _body_files(s, r.attach_group_seq):
        raise Invalid("본문·시험 성적 파일을 올려야 인증할 수 있습니다.")
    r.status = _st("승인", s)
    r.certified_by, r.certified_at = user, clock.now()
    s.flush()
    return r


def pqr_users(pqr_seq: int, *, session: Session | None = None) -> list[dict]:
    """이 PQR을 받침으로 쓰는 WPS 조합: `[{wps_rev_seq, wps_no, rev_no, status, combo_no}]`(04-02 탭 [쓰는 WPS])."""
    s = _s(session)
    q = (select(WdWpsCombo, WdWpsRev, WdWps).join(WdWpsRev, WdWpsRev.wps_rev_seq == WdWpsCombo.wps_rev_seq)
         .join(WdWps, WdWps.wps_seq == WdWpsRev.wps_seq).where(WdWpsCombo.pqr_seq == pqr_seq)
         .order_by(WdWps.wps_no, WdWpsRev.wps_rev_seq, WdWpsCombo.combo_no))
    return [{"wps_rev_seq": rev.wps_rev_seq, "wps_seq": w.wps_seq, "wps_no": w.wps_no, "rev_no": rev.rev_no, "status": rev.status,
             "combo_no": c.combo_no} for c, rev, w in s.execute(q)]


def pqr_abolish(pqr_seq: int, who: Who, *, session: Session | None = None) -> WdPqr:
    """[폐지]: 인증된 PQR만. 그 PQR을 쓰는 `승인`·`유효` 개정의 조합이 있으면 막는다(5.10절 규칙 ②, 409)."""
    s = _s(session)
    if not has_func(who, FN_CERTIFY, session=s):
        raise Forbidden(f"폐지 권한({FN_CERTIFY})이 없습니다.")
    r = pqr_get(pqr_seq, session=s)
    if _st_name(r.status, s) != "승인":
        raise Conflict(f"인증된 PQR만 폐지할 수 있습니다(지금 {_st_name(r.status, s)}). 작성 PQR은 삭제하십시오.")
    live = {_st("승인", s), _st("유효", s)}
    blocking = [u for u in pqr_users(pqr_seq, session=s) if u["status"] in live]
    if blocking:
        names = ", ".join(f"{u['wps_no']} Rev.{u['rev_no']}" for u in blocking[:5])
        raise Conflict(f"이 PQR을 받침으로 쓰는 유효 WPS가 있어 폐지할 수 없습니다: {names}")
    r.status = _st("폐지", s)
    s.flush()
    return r


def pqr_delete(pqr_seq: int, *, session: Session | None = None) -> None:
    """삭제는 작성 PQR만(5.10절 버튼). 인증된 적이 있는 PQR은 [폐지]한다."""
    s = _s(session)
    r = pqr_get(pqr_seq, session=s)
    if _st_name(r.status, s) != "작성":
        raise Conflict("작성 상태의 PQR만 삭제할 수 있습니다. 인증된 PQR은 [폐지]합니다.")
    if pqr_users(pqr_seq, session=s):
        raise Conflict("WPS 조합이 쓰고 있는 PQR은 삭제할 수 없습니다.")
    s.delete(r)
    s.flush()


# ================================================================ WPS 개정 (04-01, 7.1절)


def rev_get(wps_rev_seq: int, *, session: Session | None = None) -> WdWpsRev:
    r = _s(session).get(WdWpsRev, wps_rev_seq)
    if r is None:
        raise NotFound("없는 WPS 개정입니다. 다시 조회하십시오.")
    return r


def wps_get(wps_seq: int, *, session: Session | None = None) -> WdWps:
    r = _s(session).get(WdWps, wps_seq)
    if r is None:
        raise NotFound("없는 WPS입니다. 다시 조회하십시오.")
    return r


def wps_current_rev(wps_no: str, *, session: Session | None = None) -> WdWpsRev | None:
    """WPS 번호의 유효 개정(없으면 `None`)."""
    s = _s(session)
    w = s.scalars(select(WdWps).where(WdWps.wps_no == wps_no)).first()
    return s.get(WdWpsRev, w.current_rev_seq) if w and w.current_rev_seq else None


def _in_progress(s: Session, wps_seq: int) -> WdWpsRev | None:
    st = [_st(n, s) for n in IN_PROGRESS]
    return s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == wps_seq, WdWpsRev.status.in_(st))).first()


def _next_rev_no(s: Session, wps_seq: int) -> str:
    nums = [int(r) for r in s.scalars(select(WdWpsRev.rev_no).where(WdWpsRev.wps_seq == wps_seq)) if str(r).isdigit()]
    return str(max(nums) + 1) if nums else "0"


def _rev_values(data: dict, s: Session, errs: Errors) -> dict:
    out: dict[str, Any] = {}
    for k in REV_FIELDS:
        if k not in data:
            continue
        v = data[k]
        if isinstance(v, str):
            v = v.strip()
        try:
            if k == "positions":
                v = norm_positions(v)
            elif k == "sec_grade":
                v = _grade(v, s)
            elif k == "data_origin":
                v = _origin(v, s)
            elif k == "joint_design" and not v:
                errs.add("head", None, k, "이음 형상은 필수 항목입니다.")
            elif k == "rev_no":
                if not v:
                    errs.add("head", None, k, "Rev는 필수 항목입니다.")
                elif len(str(v)) > 5:
                    errs.add("head", None, k, "Rev는 5자까지입니다.")
            elif k == "purge_required":
                v = bool(v)
            elif k == "effective_date" and v in ("", None):
                v = None
        except Invalid as e:
            errs.add("head", None, k, e.message)
            continue
        out[k] = v if v != "" else None
    return out


def wps_create(data: dict, *, session: Session | None = None) -> tuple[WdWps, WdWpsRev]:
    """새 WPS와 첫 개정(`작성`). `data` 키: `wps_no`★, `title`★, `use_yn`, `remark` + 개정 칸(`rev_no` 기본 `0`, `joint_design`★,
    `positions`★, `backing`, `gas_text`, `purge_required`, `electrical_text`, `technique`, `change_summary`, `sec_grade` 기본 `사내`,
    `data_origin` 기본 `자사`, `effective_date` 기본 오늘, `attach_group_seq`). WPS 번호 중복은 409."""
    s = _s(session)
    errs = Errors()
    no, title = (data.get("wps_no") or "").strip(), (data.get("title") or "").strip()
    if not no:
        errs.add("head", None, "wps_no", "WPS 번호는 필수 항목입니다.")
    if not title:
        errs.add("head", None, "title", "제목은 필수 항목입니다.")
    d = dict(data)
    d.setdefault("rev_no", "0")
    for k in ("joint_design", "positions"):
        if not (str(d.get(k) or "").strip()):
            errs.add("head", None, k, f"{'이음 형상' if k == 'joint_design' else '자세'}은(는) 필수 항목입니다.")
    vals = _rev_values({k: v for k, v in d.items() if k not in ("joint_design", "positions") or str(v or "").strip()}, s, errs)
    errs.raise_if_any()
    if s.scalars(select(WdWps).where(WdWps.wps_no == no)).first() is not None:
        raise Conflict(f"이미 있는 WPS 번호입니다: {no}")
    w = WdWps(wps_no=no, title=title, use_yn=bool(data.get("use_yn", True)), remark=(data.get("remark") or "").strip())
    s.add(w)
    s.flush()
    rev = _new_rev_row(s, w, vals, attach_group_seq=data.get("attach_group_seq"))
    return w, rev


def _new_rev_row(s: Session, w: WdWps, vals: dict, *, attach_group_seq: int | None = None) -> WdWpsRev:
    user = _actor_user(None, s) or 0
    grade = vals.get("sec_grade") or code("1511", "사내", session=s)
    origin = vals.get("data_origin") or code("1512", "자사", session=s)
    rev = WdWpsRev(wps_seq=w.wps_seq, rev_no=vals.get("rev_no") or _next_rev_no(s, w.wps_seq), status=_st("작성", s),
                   effective_date=vals.get("effective_date") or clock.today(), processes="",
                   joint_design=vals.get("joint_design") or "", positions=vals.get("positions") or "",
                   backing=vals.get("backing"), gas_text=vals.get("gas_text"), purge_required=bool(vals.get("purge_required")),
                   electrical_text=vals.get("electrical_text"), technique=vals.get("technique"),
                   change_summary=vals.get("change_summary"), written_by=user, written_at=clock.now(), attach_group_seq=0,
                   sec_grade=grade, data_origin=origin)
    if s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == w.wps_seq, WdWpsRev.rev_no == rev.rev_no)).first() is not None:
        raise Conflict(f"이미 있는 Rev입니다: {rev.rev_no}")
    s.add(rev)
    s.flush()
    rev.attach_group_seq = _bind_group(s, attach_group_seq, "wd_wps_rev", rev.wps_rev_seq, grade, origin)
    s.flush()
    return rev


def wps_update(wps: WdWps, data: dict, *, session: Session | None = None) -> WdWps:
    """WPS 머리(제목·사용·비고). 번호는 바꾸지 않는다. 개정과 달리 상태와 상관없이 고칠 수 있다(머리는 문서의 표지다)."""
    s = _s(session)
    if "title" in data:
        t = (data["title"] or "").strip()
        if not t:
            raise Invalid("제목은 필수 항목입니다.", [])
        wps.title = t
    if "use_yn" in data:
        wps.use_yn = bool(data["use_yn"])
    if "remark" in data:
        wps.remark = (data["remark"] or "").strip()
    s.flush()
    return wps


def rev_update(rev: WdWpsRev, data: dict, *, session: Session | None = None) -> WdWpsRev:
    """개정 머리를 고친다. **작성 상태만**(유효 개정은 고칠 수 없다, 5.9절 규칙 ④). 바뀐 칸이 없으면 아무것도 하지 않는다."""
    s = _s(session)
    errs = Errors()
    vals = _rev_values(data, s, errs)
    errs.raise_if_any()
    diff = {k: v for k, v in vals.items() if (getattr(rev, k) or None) != (v or None) and not (k == "purge_required" and bool(getattr(rev, k)) == bool(v))}
    if not diff:
        return rev
    if _st_name(rev.status, s) != "작성":
        raise Conflict("작성 상태의 개정만 고칠 수 있습니다. 고치려면 [새 개정]을 만드십시오.")
    if "rev_no" in diff and s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == rev.wps_seq, WdWpsRev.rev_no == diff["rev_no"],
                                                           WdWpsRev.wps_rev_seq != rev.wps_rev_seq)).first() is not None:
        raise Conflict(f"이미 있는 Rev입니다: {diff['rev_no']}")
    for k, v in diff.items():
        if k in ("sec_grade", "data_origin") and v is None:
            continue
        setattr(rev, k, v)
    if "sec_grade" in diff and rev.attach_group_seq and _group_lower(s, rev.attach_group_seq, rev.sec_grade):
        att.attach_raise_grade(rev.attach_group_seq, rev.sec_grade, session=s)
    s.flush()
    return rev


# ---------------------------------------------------------------- 개정의 하위 행(조합·층·변경 변수)


def _rev_editable(s: Session, rev: WdWpsRev) -> None:
    if _st_name(rev.status, s) != "작성":
        raise Conflict("작성 상태의 개정만 고칠 수 있습니다. 고치려면 [새 개정]을 만드십시오.")


def _names(fields: Iterable[str]) -> list:
    return [F(n, n) for n in fields]


def rev_save_children(rev: WdWpsRev, combos: list[dict] | None = None, layers: list[dict] | None = None,
                      changes: list[dict] | None = None, *, session: Session | None = None) -> None:
    """개정의 적용 조합·층·변경 변수 행을 저장한다(`_state` A·U·D가 붙은 바뀐 행만. 05 5.9절 탭 셋).

    조합 번호는 1부터 서버가 매기고(요청 값을 믿지 않는다), 층의 `processes` 모음과 `wd_wps_rev.processes`는 다시 계산한다.
    조합의 PQR은 인증된(`승인`) PQR만, 필수·추가필수 변경 행은 받치는 PQR이 있어야 한다. 행 오류는 422(block `combo`·`layer`·`change`).
    """
    s = _s(session)
    if not (combos or layers or changes):
        return
    _rev_editable(s, rev)
    if combos:
        _save_combos(s, rev, combos)
    if layers:
        _save_layers(s, rev, layers)
    if changes:
        _save_changes(s, rev, changes)
    s.flush()
    names: list[str] = []
    for lay in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsLayer.sort_no, WdWpsLayer.layer_seq)):
        n = code_name(lay.process, session=s)
        if n and n not in names:
            names.append(n)
    rev.processes = "+".join(names)
    s.flush()


def _own(obj: Any, rev: WdWpsRev, block: str) -> None:
    if obj.wps_rev_seq != rev.wps_rev_seq:
        raise Forbidden(f"이 개정의 {block} 행이 아닙니다.")


def _save_combos(s: Session, rev: WdWpsRev, rows: list[dict]) -> None:
    certified = _st("승인", s)
    pqrs: dict[int, WdPqr | None] = {}

    def pqr(seq):
        if seq not in pqrs:
            pqrs[seq] = s.get(WdPqr, int(seq)) if seq not in (None, "") else None
        return pqrs[seq]

    def validate(row: dict, i: int, errs: Errors) -> None:
        for k in ("p_no_a", "p_no_b", "filler_spec", "filler_class", "f_no"):
            if not str(row.get(k) or "").strip():
                errs.add("combo", i, k, "필수 항목입니다.")
        for k in ("thk_min_mm", "thk_max_mm"):
            if row.get(k) in (None, ""):
                errs.add("combo", i, k, "필수 항목입니다.")
        for k in ("preheat_min_c", "interpass_max_c"):
            if row.get(k) in (None, ""):
                errs.add("combo", i, k, "필수 항목입니다.")
        lo, hi = _dec(row.get("thk_min_mm")), _dec(row.get("thk_max_mm"))
        if lo is not None and hi is not None and lo > hi:
            errs.add("combo", i, "thk_max_mm", "두께 상한은 하한 이상이어야 합니다.")
        if lo is not None and lo < 0:
            errs.add("combo", i, "thk_min_mm", "0 이상이어야 합니다.")
        tmin, tmax = row.get("pwht_temp_min_c"), row.get("pwht_temp_max_c")
        if tmin not in (None, "") and tmax not in (None, "") and int(tmin) > int(tmax):
            errs.add("combo", i, "pwht_temp_max_c", "PWHT 온도 상한은 하한 이상이어야 합니다.")
        if row.get("pqr_seq") in (None, ""):
            errs.add("combo", i, "pqr_seq", "받치는 PQR은 필수 항목입니다.")
        else:
            p = pqr(row["pqr_seq"])
            if p is None:
                errs.add("combo", i, "pqr_seq", "없는 PQR입니다.")
            elif p.status != certified:
                errs.add("combo", i, "pqr_seq", "인증된 PQR만 고를 수 있습니다.")

    next_no = int(s.scalar(select(func.max(WdWpsCombo.combo_no)).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq)) or 0)
    counter = {"n": next_no}

    def after_apply(obj: WdWpsCombo, row: dict, i: int) -> None:
        if obj.combo_no is None:
            counter["n"] += 1
            obj.combo_no = counter["n"]
        else:
            _own(obj, rev, "조합")
        obj.p_no_a, obj.p_no_b = _p(obj.p_no_a), _p(obj.p_no_b)
        obj.filler_spec, obj.filler_class = (obj.filler_spec or "").strip(), (obj.filler_class or "").strip()
        obj.f_no = (obj.f_no or "").strip()
        obj.a_no = (obj.a_no or "").strip() or None
        obj.pwht_req = bool(obj.pwht_req)

    def before_delete(obj: WdWpsCombo, i: int) -> None:
        _own(obj, rev, "조합")
        if s.scalars(select(WdJoint.joint_seq).where(WdJoint.combo_seq == obj.combo_seq)).first() is not None:
            raise Conflict("이음이 쓰고 있는 조합은 지울 수 없습니다.")

    fields = _names(COMBO_FIELDS)
    save_rows(s, WdWpsCombo, rows, parent={"wps_rev_seq": rev.wps_rev_seq}, fields=fields, block="combo", serl=None,
              key=["combo_seq"], validate=validate, before_delete=before_delete, after_apply=after_apply)


def _save_layers(s: Session, rev: WdWpsRev, rows: list[dict]) -> None:
    max_sort = int(s.scalar(select(func.max(WdWpsLayer.sort_no)).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq)) or 0)
    counter = {"n": max_sort}

    def validate(row: dict, i: int, errs: Errors) -> None:
        for k, major in (("layer_kind", "4505"), ("process", "4501")):
            if not row.get(k):
                errs.add("layer", i, k, "필수 항목입니다.")
                continue
            try:
                row[k] = _norm_code(major, row[k], s, "층" if k == "layer_kind" else "프로세스")
            except Invalid as e:
                errs.add("layer", i, k, e.message)
        if row.get("filler_form"):
            try:
                row["filler_form"] = _norm_code("4511", row["filler_form"], s, "재료 형태")
            except Invalid as e:
                errs.add("layer", i, "filler_form", e.message)

    def after_apply(obj: WdWpsLayer, row: dict, i: int) -> None:
        if obj.sort_no is None:
            counter["n"] += 1
            obj.sort_no = counter["n"]
        if obj.layer_seq is not None:
            _own(obj, rev, "층")
        for k in ("filler_dia_text", "current_range", "voltage_range", "polarity"):
            if getattr(obj, k) is None:
                setattr(obj, k, "")

    def before_delete(obj: WdWpsLayer, i: int) -> None:
        _own(obj, rev, "층")

    _check_layer_unique(s, rev, rows)
    save_rows(s, WdWpsLayer, rows, parent={"wps_rev_seq": rev.wps_rev_seq}, fields=_names(LAYER_FIELDS), block="layer", serl=None,
              key=["layer_seq"], validate=validate, before_delete=before_delete, after_apply=after_apply)


def _check_layer_unique(s: Session, rev: WdWpsRev, rows: list[dict]) -> None:
    """같은 개정에 같은 층구분은 하나다(6.2절). DB 제약에 걸리기 전에 요청 행까지 합쳐 보고 행 오류(422)로 돌려준다."""
    existing: dict[int, str] = {lay.layer_seq: lay.layer_kind for lay in
                                s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq))}
    touched: dict[int, int] = {}  # 층 키 → 요청의 행 순서(바뀐 행)
    added: list[tuple[int, str]] = []
    for i, row in enumerate(rows):
        state = row.get("_state")
        if state == "D":
            existing.pop(row.get("layer_seq"), None)
            continue
        if state not in ("A", "U") or not row.get("layer_kind"):
            continue
        try:
            kind = _norm_code("4505", row["layer_kind"], s, "층")
        except Invalid:
            continue  # 코드 오류는 행 검사가 알린다
        if state == "U" and row.get("layer_seq") in existing:
            existing[row["layer_seq"]] = kind
            touched[row["layer_seq"]] = i
        elif state == "A":
            added.append((i, kind))
    errs = Errors()
    entries = [(touched.get(seq), k) for seq, k in existing.items()] + [(i, k) for i, k in added]
    for kind in {k for _, k in entries if sum(1 for _, x in entries if x == k) > 1}:
        for i, k in entries:
            if k == kind and i is not None:
                errs.add("layer", i, "layer_kind", "같은 층구분은 하나만 둘 수 있습니다.")
    errs.raise_if_any("같은 개정에 같은 층구분이 둘 있습니다.")


def _save_changes(s: Session, rev: WdWpsRev, rows: list[dict]) -> None:
    certified = _st("승인", s)
    user, now = _actor_user(None, s) or 0, clock.now()

    def validate(row: dict, i: int, errs: Errors) -> None:
        if not str(row.get("item") or "").strip():
            errs.add("change", i, "item", "필수 항목입니다.")
        if not row.get("var_kind"):
            errs.add("change", i, "var_kind", "필수 항목입니다.")
            return
        try:
            row["var_kind"] = _norm_code("4502", row["var_kind"], s, "변수구분")
        except Invalid as e:
            errs.add("change", i, "var_kind", e.message)
            return
        need = code_name(row["var_kind"], session=s) in VAR_NEED_PQR
        if row.get("pqr_seq") in (None, ""):
            if need:
                errs.add("change", i, "pqr_seq", "필수 변수가 바뀌면 그 변경을 받치는 새 PQR이 있어야 합니다.")
        else:
            p = s.get(WdPqr, int(row["pqr_seq"]))
            if p is None:
                errs.add("change", i, "pqr_seq", "없는 PQR입니다.")
            elif p.status != certified:
                errs.add("change", i, "pqr_seq", "인증된 PQR만 고를 수 있습니다.")

    def after_apply(obj: WdWpsChange, row: dict, i: int) -> None:
        if obj.change_seq is not None:
            _own(obj, rev, "변경 변수")
        obj.before_text, obj.after_text = obj.before_text or "", obj.after_text or ""
        obj.recorded_by, obj.recorded_at = user, now

    def before_delete(obj: WdWpsChange, i: int) -> None:
        _own(obj, rev, "변경 변수")

    save_rows(s, WdWpsChange, rows, parent={"wps_rev_seq": rev.wps_rev_seq}, fields=_names(CHANGE_FIELDS), block="change",
              serl=None, key=["change_seq"], validate=validate, before_delete=before_delete, after_apply=after_apply)


# ---------------------------------------------------------------- 새 개정·검토·승인·유효·폐지


def rev_new(wps_seq: int, *, rev_no: str | None = None, session: Session | None = None) -> WdWpsRev:
    """[새 개정]: 가장 나중 개정의 내용(머리·조합·층)을 복사해 `작성` 개정을 만든다. 변경 변수 행은 복사하지 않는다.
    진행 중(작성·검토·승인) 개정이 있으면 409. Rev는 숫자 최대 + 1(`rev_no`를 주면 그 값)."""
    s = _s(session)
    w = wps_get(wps_seq, session=s)
    if _in_progress(s, wps_seq) is not None:
        raise Conflict("진행 중인 개정이 있습니다. 끝낸 뒤 새 개정을 만드십시오.")
    prev = s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == wps_seq).order_by(WdWpsRev.wps_rev_seq.desc()).limit(1)).first()
    vals = {"rev_no": (rev_no or "").strip() or _next_rev_no(s, wps_seq)}
    if prev is not None:
        for k in ("joint_design", "positions", "backing", "gas_text", "purge_required", "electrical_text", "technique", "sec_grade",
                  "data_origin"):
            vals[k] = getattr(prev, k)
    rev = _new_rev_row(s, w, vals)
    if prev is not None:
        for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == prev.wps_rev_seq).order_by(WdWpsCombo.combo_no)):
            s.add(WdWpsCombo(wps_rev_seq=rev.wps_rev_seq, combo_no=c.combo_no, **{k: getattr(c, k) for k in COMBO_FIELDS}))
        for lay in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == prev.wps_rev_seq).order_by(WdWpsLayer.sort_no)):
            s.add(WdWpsLayer(wps_rev_seq=rev.wps_rev_seq, **{k: getattr(lay, k) for k in LAYER_FIELDS}))
        rev.processes = prev.processes
        s.flush()
    return rev


def _readiness(s: Session, rev: WdWpsRev) -> list[str]:
    """검토 요청·승인 직전에 갖춰야 할 것(7.1절). 못 갖춘 것의 문장 목록."""
    out: list[str] = []
    layers = list(s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq)))
    if not layers:
        out.append("층이 하나도 없습니다.")
    combos = list(s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsCombo.combo_no)))
    if not combos:
        out.append("적용 조합이 하나도 없습니다.")
    certified = _st("승인", s)
    for c in combos:
        p = s.get(WdPqr, c.pqr_seq) if c.pqr_seq else None
        if p is None or p.status != certified:
            out.append(f"조합 {c.combo_no}의 받치는 PQR이 인증된 PQR이 아닙니다.")
    if not _body_files(s, rev.attach_group_seq):
        out.append("본문 파일이 없습니다.")
    return out


def rev_submit(rev_seq: int, *, session: Session | None = None) -> WdWpsRev:
    """[검토 요청]: `작성` → `검토`. 층·조합이 있고, 조합마다 인증된 PQR이 있고, 본문 파일이 올라 있어야 한다(7.1절 조합의 PQR)."""
    s = _s(session)
    rev = rev_get(rev_seq, session=s)
    if _st_name(rev.status, s) != "작성":
        raise Conflict(f"'작성' 상태의 개정만 검토를 요청할 수 있습니다(지금 {_st_name(rev.status, s)}).")
    miss = _readiness(s, rev)
    if miss:
        raise Invalid("검토를 요청할 수 없습니다: " + " ".join(miss))
    rev.status = _st("검토", s)
    s.flush()
    return rev


def rev_reject(rev_seq: int, who: Who, *, session: Session | None = None) -> WdWpsRev:
    """[반려]: `검토` → `작성`. `WD.WPS.APPROVE`(8.2절 "승인·반려·폐지")."""
    s = _s(session)
    if not has_func(who, FN_APPROVE, session=s):
        raise Forbidden(f"반려 권한({FN_APPROVE})이 없습니다.")
    rev = rev_get(rev_seq, session=s)
    if _st_name(rev.status, s) != "검토":
        raise Conflict(f"'검토' 상태의 개정만 반려할 수 있습니다(지금 {_st_name(rev.status, s)}).")
    rev.status = _st("작성", s)
    s.flush()
    return rev


def _approval_blockers(s: Session, rev: WdWpsRev) -> list[str]:
    out = _readiness(s, rev)
    certified = _st("승인", s)
    for ch in s.scalars(select(WdWpsChange).where(WdWpsChange.wps_rev_seq == rev.wps_rev_seq)):
        if code_name(ch.var_kind, session=s) in VAR_NEED_PQR:
            p = s.get(WdPqr, ch.pqr_seq) if ch.pqr_seq else None
            if p is None or p.status != certified:
                out.append(f"필수 변수 '{ch.item}'의 변경을 받치는 인증된 새 PQR이 없습니다.")
    return out


def rev_approve(rev_seq: int, who: Who, *, today: date | None = None, session: Session | None = None) -> WdWpsRev:
    """[승인](7.1절): `WD.WPS.APPROVE` 기능, 작성한 사람과 다른 사람(네 눈), 필수·추가필수 변경이 있으면 그 PQR 필수, 조합마다 인증된 PQR.

    시행일 ≤ 오늘이면 바로 `유효`(앞 유효 개정은 같은 트랜잭션에서 `폐지`, 폐지일 = 시행일, `current_rev_seq` 이동), 미래면 `승인`으로 두고
    `wps_effective_due`가 시행일에 `유효`로 바꾼다. 시행일이 비어 있으면 오늘로 한다."""
    s = _s(session)
    if not has_func(who, FN_APPROVE, session=s):
        raise Forbidden(f"승인 권한({FN_APPROVE})이 없습니다.")
    rev = rev_get(rev_seq, session=s)
    if _st_name(rev.status, s) != "검토":
        raise Conflict(f"'검토' 상태의 개정만 승인할 수 있습니다(지금 {_st_name(rev.status, s)}).")
    user = _actor_user(who, s)
    if user is not None and user == rev.written_by:
        raise Forbidden("작성한 사람과 승인하는 사람은 달라야 합니다.")
    miss = _approval_blockers(s, rev)
    if miss:
        raise Conflict("승인할 수 없습니다: " + " ".join(miss))
    now = clock.now()
    today = today or clock.today()
    rev.approved_by, rev.approved_at = user, now
    if rev.effective_date is None:
        rev.effective_date = today
    if rev.effective_date <= today:
        _make_effective(s, rev)
    else:
        rev.status = _st("승인", s)
    s.flush()
    return rev


def _make_effective(s: Session, rev: WdWpsRev) -> None:
    """새 개정을 `유효`로: 같은 트랜잭션에서 앞 유효 개정을 `폐지`(폐지일 = 시행일)하고 `current_rev_seq`를 옮긴다(7.1절 시행)."""
    w = s.get(WdWps, rev.wps_seq)
    prev: WdWpsRev | None = None
    if w.current_rev_seq and w.current_rev_seq != rev.wps_rev_seq:
        prev = s.get(WdWpsRev, w.current_rev_seq)
        if prev is not None and _st_name(prev.status, s) == "유효":
            prev.status = _st("폐지", s)
            prev.abolished_date = rev.effective_date
        else:
            prev = None
    rev.status = _st("유효", s)
    rev.abolished_date = None
    w.current_rev_seq = rev.wps_rev_seq
    s.flush()
    if prev is not None:
        _notify_new_rev(s, w, rev, prev)


def _notify_new_rev(s: Session, w: WdWps, rev: WdWpsRev, prev: WdWpsRev) -> None:
    """`WD-WPS-REV`(7.1절 알림): 옛 개정을 쓰는 `미착수` 이음이 있으면 용접관리(그 이음 공장)와 그 이음 작업지시의 작업반에게."""
    rows = list(s.execute(select(WdJoint.plant_seq, WoWorkorder.crew_seq).join(WoWorkorder, WoWorkorder.wo_seq == WdJoint.wo_seq)
                          .where(WdJoint.wps_rev_seq == prev.wps_rev_seq, WdJoint.is_void == False,  # noqa: E712
                                 WdJoint.status == code("4504", "미착수", session=s))))
    by_plant: dict[int, list[int | None]] = {}
    for plant, crew in rows:
        by_plant.setdefault(plant, []).append(crew)
    for plant, crews in by_plant.items():
        recipients: list[tuple[str, int]] = [("U", u) for u in group_members("WELDENG", plant, session=s)]
        recipients += [("C", c) for c in dict.fromkeys(c for c in crews if c)]
        nt_put("WD-WPS-REV", recipients, {"plant_seq": plant, "ref_table": "wd_wps_rev", "ref_seq": rev.wps_rev_seq},
               {"wps_no": w.wps_no, "rev": rev.rev_no, "n": len(crews)}, f"{w.wps_no}:{rev.rev_no}:{plant}", session=s)


def wps_effective_due(today: date | None = None, *, session: Session | None = None) -> list[int]:
    """`WD.QUAL.DAILY` 첫 단계(7.16절 1): 상태 `승인`이고 시행일 ≤ 오늘인 개정을 `유효`로(앞 유효 개정은 `폐지`). 바뀐 개정 키 목록."""
    s = _s(session)
    today = today or clock.today()
    out: list[int] = []
    q = select(WdWpsRev).where(WdWpsRev.status == _st("승인", s), WdWpsRev.effective_date <= today) \
        .order_by(WdWpsRev.effective_date, WdWpsRev.wps_rev_seq)
    for rev in list(s.scalars(q)):
        _make_effective(s, rev)
        out.append(rev.wps_rev_seq)
    s.flush()
    return out


def rev_abolish(rev_seq: int, who: Who, *, session: Session | None = None) -> WdWpsRev:
    """[폐지]: `유효`·`승인` 개정을 `폐지`(폐지일 = 오늘)로. 유효 개정이면 WPS의 `current_rev_seq`가 비고, 그 개정을 쓰는 이음의 **새 패스**는
    설정 `wd.wps_rev_block`에 따라 막힌다(7.1절 이음의 개정; 막는 일은 패스 기록 쪽이 `wps_match(check_effective)`로 한다). `WD.WPS.APPROVE`."""
    s = _s(session)
    if not has_func(who, FN_APPROVE, session=s):
        raise Forbidden(f"폐지 권한({FN_APPROVE})이 없습니다.")
    rev = rev_get(rev_seq, session=s)
    if _st_name(rev.status, s) not in ("유효", "승인"):
        raise Conflict(f"'유효'·'승인' 상태의 개정만 폐지할 수 있습니다(지금 {_st_name(rev.status, s)}). 작성 개정은 삭제하십시오.")
    rev.status = _st("폐지", s)
    rev.abolished_date = clock.today()
    w = s.get(WdWps, rev.wps_seq)
    if w.current_rev_seq == rev.wps_rev_seq:
        w.current_rev_seq = None
    s.flush()
    return rev


def rev_delete(rev_seq: int, *, session: Session | None = None) -> bool:
    """삭제(5.9절 버튼): 작성 개정만. 이음이 가리키는 개정은 지우지 않는다. 그 WPS의 마지막 개정이면 WPS 머리도 지운다.
    WPS 머리까지 지웠으면 `True`."""
    s = _s(session)
    rev = rev_get(rev_seq, session=s)
    if _st_name(rev.status, s) != "작성":
        raise Conflict("작성 상태의 개정만 삭제할 수 있습니다. 유효했던 개정은 [폐지]합니다.")
    used = s.scalars(select(WdJoint.joint_seq).where(WdJoint.wps_rev_seq == rev_seq)).first()
    used_pass = s.scalars(select(WdWeldPass.pass_seq).where(WdWeldPass.wps_rev_seq == rev_seq)).first()
    if used is not None or used_pass is not None:
        raise Conflict("이음이나 용접 기록이 가리키는 개정은 삭제할 수 없습니다.")
    for model in (WdWpsCombo, WdWpsLayer, WdWpsChange):
        s.execute(delete(model).where(model.wps_rev_seq == rev_seq))
    wps_seq = rev.wps_seq
    s.delete(rev)
    s.flush()
    if s.scalars(select(WdWpsRev.wps_rev_seq).where(WdWpsRev.wps_seq == wps_seq)).first() is None:
        s.delete(s.get(WdWps, wps_seq))
        s.flush()
        return True
    return False


def working_rev(s: Session, w: WdWps) -> WdWpsRev | None:
    """화면이 여는 개정: 진행 중(작성·검토·승인) → 유효 → 가장 나중."""
    r = _in_progress(s, w.wps_seq)
    if r is None and w.current_rev_seq:
        r = s.get(WdWpsRev, w.current_rev_seq)
    return r or s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == w.wps_seq).order_by(WdWpsRev.wps_rev_seq.desc()).limit(1)).first()


# ================================================================ 7.1 조합 찾기, 7.2 WPS 대조


def _combos(s: Session, wps_rev_seq: int) -> list[WdWpsCombo]:
    return list(s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == wps_rev_seq).order_by(WdWpsCombo.combo_no)))


def _pair_ok(c: WdWpsCombo, pa: str | None, pb: str | None) -> bool:
    """P번호 짝은 순서를 가리지 않는다. 한쪽만 알면 그 P번호가 조합의 어느 쪽에든 있으면 맞다. 둘 다 모르면 맞다."""
    if pa and pb:
        return sorted([pa, pb]) == sorted([c.p_no_a, c.p_no_b])
    x = pa or pb
    return True if not x else x in (c.p_no_a, c.p_no_b)


def _thk_ok(c: WdWpsCombo, thk: Decimal | None) -> bool:
    return thk is None or (c.thk_min_mm <= thk <= c.thk_max_mm)


def _od_ok(c: WdWpsCombo, od: Decimal | None) -> bool:
    return od is None or c.od_min_mm is None or od >= c.od_min_mm


def wps_combo_candidates(wps_rev_seq: int, p_a: str | None, p_b: str | None, thk: Any, od: Any = None, *,
                         session: Session | None = None) -> list[WdWpsCombo]:
    """개정의 조합 중 `P번호 짝`(순서 무관)·`두께`·`외경`에 맞는 것 전부(조합 번호 순). 외경이 있고 조합에 `od_min_mm`이 있을 때만 외경을 본다."""
    s = _s(session)
    pa, pb, t, o = _p(p_a), _p(p_b), _dec(thk), _dec(od)
    return [c for c in _combos(s, wps_rev_seq) if _pair_ok(c, pa, pb) and _thk_ok(c, t) and _od_ok(c, o)]


def wps_combo_match(wps_rev_seq: int, p_a: str | None, p_b: str | None, thk: Any, od: Any = None, *,
                    session: Session | None = None) -> WdWpsCombo | None:
    """7.1절 `wps_combo_match`. P번호(A·B)가 둘 다 있으면 번호 순서로 처음 맞는 조합. P번호가 아직 없으면(모재 미정) 두께·외경만 보고
    맞는 조합이 **하나뿐일 때** 그것을, 여럿이면 `None`(일람표에서 사람이 `wps_combo_candidates`로 고른다). 없으면 `None`."""
    c = wps_combo_candidates(wps_rev_seq, p_a, p_b, thk, od, session=session)
    if not c:
        return None
    if _p(p_a) and _p(p_b):
        return c[0]
    return c[0] if len(c) == 1 else None


_FAIL = {"effective": "WD_WPS_NOT_EFFECTIVE", "pno": "WD_WPS_PNO", "thk": "WD_WPS_THK", "position": "WD_WPS_POSITION",
         "layer": "WD_WPS_LAYER", "filler": "WD_WPS_FILLER", "preheat_low": "WD_PREHEAT_LOW",
         "preheat_missing": "WD_PREHEAT_MISSING", "interpass_high": "WD_INTERPASS_HIGH",
         "interpass_missing": "WD_INTERPASS_MISSING", "purge": "WD_PURGE_NOT_READY", "combo": "WD_WPS_COMBO",
         "none": "WD_WPS_NOT_FOUND"}


def wps_match(wps_rev_seq: int, cond: dict, *, session: Session | None = None) -> dict:
    """7.2절 WPS 대조(순수 판정 — 아무것도 쓰지 않는다). 이음·패스의 조건이 WPS 개정의 범위 안인지 본다.

    입력 `cond`의 키는 `wd_joint`(이음)·`wd_weld_pass`(패스)·`wd_fitup`(취부)의 컬럼 이름이다. **키가 없거나 값이 `None`이면 그 항목은
    대조하지 않는다**(일람표 저장 때는 모재·패스 조건이 아직 없다). 값은 `Decimal`·`int`·글 어느 것이든 된다(P번호는 대소문자 무시).

    | 키 | 뜻 | 대조 | 어긋나면 (`field`, `code`) |
    |---|---|---|---|
    | `check_effective` | 참이면 개정이 `유효`여야 한다 | 개정 | (`wps_rev_seq`, `WD_WPS_NOT_EFFECTIVE`) |
    | `base_a_p_no`, `base_b_p_no` | 모재 A·B의 P번호 | P번호 짝이 조합 안(순서 무관). 한쪽만 있으면 그 P번호가 어느 조합에든 있는지 | (`base_a_p_no`, `WD_WPS_PNO`) |
    | `thk_mm`, `od_mm` | 두께·외경(mm) | 두께가 조합 범위 안, 외경 ≥ 조합 `od_min_mm`(외경이 있을 때) | (`thk_mm`·`od_mm`, `WD_WPS_THK`) |
    | `combo_seq` | 이미 정해진 조합. 주면 **그 조합**만 본다 | 그 조합이 이 개정의 것이고 위 P번호·두께·외경에 맞는지 | (`combo_seq`, `WD_WPS_COMBO`) |
    | `weld_position`, `position` | 이음 자세 / 패스 자세 | 개정의 `positions`(쉼표 목록, 대소문자 무시) 안 | (그 키, `WD_WPS_POSITION`) |
    | `layer_kind`, `process` | 패스의 층(4505)·프로세스(4501). 코드값이나 이름 | 층이 개정의 층에 있고 프로세스는 그 층의 값. `layer_kind` 없이 `process`만 주면 어느 층에든 있는지 | (`layer_kind`·`process`, `WD_WPS_LAYER`) |
    | `filler_class` | 패스에 쓴 재료 Lot의 용접재료 분류(`wd_consumable.aws_class`) | 층의 `filler_class`, 비면 조합의 `filler_class`와 같다(대소문자 무시) | (`filler_class`, `WD_WPS_FILLER`) |
    | `preheat_c`, `preheat_required` | 예열 측정값 / 필수 여부 | 값 ≥ 조합 `preheat_min_c`. 값이 없고 필수면 | (`preheat_c`, `WD_PREHEAT_LOW`·`WD_PREHEAT_MISSING`) |
    | `interpass_c`, `interpass_required` | 층간 측정값 / 필수 여부 | 값 ≤ 조합 `interpass_max_c`. 값이 없고 필수면 | (`interpass_c`, `WD_INTERPASS_HIGH`·`WD_INTERPASS_MISSING`) |
    | `purge_ok` | 취부의 퍼지 준비. **키가 있을 때만** 본다(값 `None`·거짓이면 준비 안 됨) | 개정의 `purge_required`가 참이면 참이어야 한다 | (`purge_ok`, `WD_PURGE_NOT_READY`) |

    조합이 필요한 대조(재료 분류·예열·층간)는 `combo_seq`가 있으면 그 조합, 없으면 `wps_combo_match` 결과 조합으로 한다. 조합을 정하지 못하면
    (조건이 어긋났거나 모재 미정으로 여럿) 그 대조는 건너뛴다.

    반환: `{"ok": bool, "fails": [{"field": 키 이름, "code": 막는 코드, "message": 한국어 문장}], "combo_seq": int | None,
    "combo_no": int | None, "candidates": [조합 키]}`. `fails`는 7.2절 표의 순서다. 개정이 없으면 `ok`가 거짓이고 코드 `WD_WPS_NOT_FOUND`.
    """
    s = _s(session)
    fails: list[dict] = []

    def fail(kind: str, field: str, msg: str) -> None:
        fails.append({"field": field, "code": _FAIL[kind], "message": msg})

    rev = s.get(WdWpsRev, wps_rev_seq) if wps_rev_seq else None
    if rev is None:
        fail("none", "wps_rev_seq", "WPS 개정이 없습니다.")
        return {"ok": False, "fails": fails, "combo_seq": None, "combo_no": None, "candidates": []}

    if cond.get("check_effective") and _st_name(rev.status, s) != "유효":
        fail("effective", "wps_rev_seq", f"WPS 개정이 유효하지 않습니다(지금 {_st_name(rev.status, s)}).")

    pa, pb = _p(cond.get("base_a_p_no")), _p(cond.get("base_b_p_no"))
    thk, od = _dec(cond.get("thk_mm")), _dec(cond.get("od_mm"))
    combos = _combos(s, wps_rev_seq)
    chosen: WdWpsCombo | None = None
    cands: list[WdWpsCombo] = combos

    if cond.get("combo_seq") not in (None, ""):
        chosen = next((c for c in combos if c.combo_seq == int(cond["combo_seq"])), None)
        if chosen is None:
            fail("combo", "combo_seq", "조합이 이 WPS 개정의 것이 아닙니다.")
            cands = []
        else:
            cands = [chosen]

    if not combos:  # 조합이 하나도 없는 개정은 P번호·두께·외경 어느 것도 맞출 수 없다
        if pa or pb:
            fail("pno", "base_a_p_no", "이 WPS 개정에는 적용 조합이 없습니다.")
        if thk is not None:
            fail("thk", "thk_mm", "이 WPS 개정에는 적용 조합이 없습니다.")
    if cands and (pa or pb):
        pair = [c for c in cands if _pair_ok(c, pa, pb)]
        if not pair:
            fail("pno", "base_a_p_no", f"모재 P번호({pa or '?'}-{pb or '?'})가 이 WPS 개정의 적용 조합에 없습니다.")
        cands = pair
    if cands and thk is not None:
        ok = [c for c in cands if _thk_ok(c, thk)]
        if not ok:
            fail("thk", "thk_mm", f"두께 {thk}mm가 이 WPS 개정의 적용 범위 밖입니다.")
        cands = ok
    if cands and od is not None:
        ok = [c for c in cands if _od_ok(c, od)]
        if not ok:
            fail("thk", "od_mm", f"외경 {od}mm가 이 WPS 개정의 적용 조합 하한보다 작습니다.")
        cands = ok

    if chosen is None and cands:
        if pa and pb:
            chosen = cands[0]
        elif len(cands) == 1:
            chosen = cands[0]
    if not combos:
        cands = []

    positions = {x.strip().upper() for x in (rev.positions or "").split(",") if x.strip()}
    for key in ("weld_position", "position"):
        v = cond.get(key)
        if v not in (None, "") and str(v).strip().upper() not in positions:
            label = "이음 자세" if key == "weld_position" else "패스 자세"
            fail("position", key, f"{label} {str(v).strip().upper()}이(가) 이 WPS 개정의 자세({rev.positions}) 밖입니다.")

    layer: WdWpsLayer | None = None
    lk, pr = cond.get("layer_kind"), cond.get("process")
    if lk not in (None, "") or pr not in (None, ""):
        layers = list(s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == wps_rev_seq).order_by(WdWpsLayer.sort_no)))
        try:
            lk_cd = _norm_code("4505", lk, s, "층") if lk not in (None, "") else None
            pr_cd = _norm_code("4501", pr, s, "프로세스") if pr not in (None, "") else None
        except Invalid as e:
            fail("layer", "layer_kind", e.message)
            lk_cd = pr_cd = None
        else:
            if lk_cd:
                layer = next((x for x in layers if x.layer_kind == lk_cd), None)
                if layer is None:
                    fail("layer", "layer_kind", f"층 '{code_name(lk_cd, session=s)}'이(가) 이 WPS 개정의 층에 없습니다.")
                elif pr_cd and layer.process != pr_cd:
                    fail("layer", "process", f"층 '{code_name(lk_cd, session=s)}'의 프로세스는 {code_name(layer.process, session=s)}입니다"
                                              f"({code_name(pr_cd, session=s)}이(가) 아닙니다).")
            elif pr_cd and not any(x.process == pr_cd for x in layers):
                fail("layer", "process", f"프로세스 {code_name(pr_cd, session=s)}이(가) 이 WPS 개정의 층에 없습니다.")

    fc = cond.get("filler_class")
    if fc not in (None, "") and (layer is not None or chosen is not None):
        want = (layer.filler_class if layer is not None and layer.filler_class else (chosen.filler_class if chosen else None))
        if want and str(fc).strip().upper() != str(want).strip().upper():
            fail("filler", "filler_class", f"재료 분류 {str(fc).strip()}이(가) WPS의 {want}와 다릅니다.")

    ph = cond.get("preheat_c")
    if ph in (None, ""):
        if cond.get("preheat_required"):
            fail("preheat_missing", "preheat_c", "예열 온도를 넣으십시오.")
    elif chosen is not None and int(ph) < chosen.preheat_min_c:
        fail("preheat_low", "preheat_c", f"예열 {int(ph)}℃가 조합의 최소 {chosen.preheat_min_c}℃보다 낮습니다.")
    ip = cond.get("interpass_c")
    if ip in (None, ""):
        if cond.get("interpass_required"):
            fail("interpass_missing", "interpass_c", "층간 온도를 넣으십시오.")
    elif chosen is not None and int(ip) > chosen.interpass_max_c:
        fail("interpass_high", "interpass_c", f"층간 {int(ip)}℃가 조합의 최대 {chosen.interpass_max_c}℃를 넘습니다.")

    if "purge_ok" in cond and rev.purge_required and not cond["purge_ok"]:
        fail("purge", "purge_ok", "이 WPS는 내부 퍼지를 요구합니다. 퍼지 준비가 확인된 취부 기록이 필요합니다.")

    order = {"WD_WPS_NOT_EFFECTIVE": 0, "WD_WPS_COMBO": 1, "WD_WPS_PNO": 2, "WD_WPS_THK": 3, "WD_WPS_POSITION": 4, "WD_WPS_LAYER": 5,
             "WD_WPS_FILLER": 6, "WD_PREHEAT_MISSING": 7, "WD_PREHEAT_LOW": 7, "WD_INTERPASS_MISSING": 8, "WD_INTERPASS_HIGH": 8,
             "WD_PURGE_NOT_READY": 9}
    fails.sort(key=lambda f: order.get(f["code"], 99))
    return {"ok": not fails, "fails": fails, "combo_seq": chosen.combo_seq if chosen else None,
            "combo_no": chosen.combo_no if chosen else None, "candidates": [c.combo_seq for c in cands]}


# ================================================================ 04-03 WPS 적용 현황


def wps_rev_usage(wps_rev_seq: int, *, session: Session | None = None) -> list[dict]:
    """그 개정을 쓰는 무효 아닌 이음 수(상태별): `[{status, status_name, joint_cnt}]`(이음상태 코드 순). 5.9절 탭 [쓰는 이음]."""
    s = _s(session)
    q = (select(WdJoint.status, func.count()).where(WdJoint.wps_rev_seq == wps_rev_seq, WdJoint.is_void == False)  # noqa: E712
         .group_by(WdJoint.status).order_by(WdJoint.status))
    return [{"status": st, "status_name": code_name(st, session=s), "joint_cnt": n} for st, n in s.execute(q)]


def _started_pairs(s: Session, joint_seqs: list[int]) -> set[tuple[int, int]]:
    """(이음, 차수) 중 취소가 아닌 패스가 하나라도 있는 것."""
    if not joint_seqs:
        return set()
    q = (select(WdWeld.joint_seq, WdWeld.repair_rev).join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq)
         .where(WdWeld.joint_seq.in_(joint_seqs), WdWeld.status != code("4522", "취소", session=s),
                WdWeldPass.status != code("4523", "취소", session=s)).distinct())
    return {(a, b) for a, b in s.execute(q)}


def _open_repairs(s: Session, joint_seqs: list[int]) -> dict[int, list[WdRepair]]:
    if not joint_seqs:
        return {}
    q = select(WdRepair).where(WdRepair.joint_seq.in_(joint_seqs), WdRepair.closed_at.is_(None),
                               WdRepair.status != code("4510", "취소", session=s)).order_by(WdRepair.repair_rev)
    out: dict[int, list[WdRepair]] = {}
    for r in s.scalars(q):
        out.setdefault(r.joint_seq, []).append(r)
    return out


def wps_usage(plant_seq: int, *, wps_no: str | None = None, rev_no: str | None = None, pjt_no: str | None = None,
              unit_no: str | None = None, erp_wo_no: str | None = None, joint_status: str | None = None,
              not_effective_only: bool = False, limit: int = 5000, session: Session | None = None) -> list[dict]:
    """04-03의 행: 어느 이음(작업지시)이 어느 WPS 개정을 쓰는지(`wd_joint`를 읽는다). 무효 이음은 뺀다.

    이음마다 처음 용접(차수 0)의 WPS 한 줄, 열린 보수 차수(닫히지 않고 취소 아님)가 있으면 그 보수의 WPS(`repair_wps_rev_seq`) 한 줄을 더한다.
    행: `{joint_seq, repair_rev, repair_seq, wps_seq, wps_rev_seq, wps_no, rev_no, rev_status, joint_no, status, item_seq, wo_seq,
    erp_wo_no, combo_no, started(용접 시작 여부), changeable(개정 바꾸기 대상)}`.
    용접이 시작되지 않은 것 = 처음 용접은 상태가 `미착수`·`취부`이고 취소 아닌 패스가 없는 것, 보수 차수는 상태가 `대기`이고 패스가 없는 것(5.11절).
    `wps_no`·`rev_no`·`erp_wo_no`·`pjt_no`·`unit_no`는 부분 일치, `joint_status`는 이음상태(4504) 코드나 이름이다."""
    s = _s(session)
    q = (select(WdJoint, WoWorkorder).join(WoWorkorder, WoWorkorder.wo_seq == WdJoint.wo_seq)
         .where(WdJoint.plant_seq == plant_seq, WdJoint.is_void == False))  # noqa: E712
    if pjt_no:
        q = q.where(WdJoint.pjt_no.contains(pjt_no.strip()))
    if unit_no:
        q = q.where(WdJoint.unit_no.contains(unit_no.strip()))
    if erp_wo_no:
        q = q.where(WoWorkorder.erp_wo_no.contains(erp_wo_no.strip()))
    if joint_status:
        q = q.where(WdJoint.status == _norm_code("4504", joint_status, s, "이음 상태"))
    pairs = list(s.execute(q.order_by(WdJoint.joint_no).limit(limit)))
    ids = [j.joint_seq for j, _ in pairs]
    started = _started_pairs(s, ids)
    repairs = _open_repairs(s, ids)
    revs: dict[int, tuple[WdWpsRev, WdWps]] = {}
    combos: dict[int, int | None] = {}

    def rev_of(seq: int):
        if seq not in revs:
            r = s.get(WdWpsRev, seq)
            revs[seq] = (r, s.get(WdWps, r.wps_seq)) if r else (None, None)
        return revs[seq]

    def combo_no(seq: int | None):
        if seq is None:
            return None
        if seq not in combos:
            c = s.get(WdWpsCombo, seq)
            combos[seq] = c.combo_no if c else None
        return combos[seq]

    early = {code("4504", "미착수", session=s), code("4504", "취부", session=s)}
    wait = code("4510", "대기", session=s)
    valid = _st("유효", s)
    out: list[dict] = []

    def add(j: WdJoint, wo: WoWorkorder, rev_seq: int, combo_seq: int | None, repair_rev: int, repair_seq: int | None, st: bool):
        rev, w = rev_of(rev_seq)
        if rev is None:
            return
        if wps_no and wps_no.strip() not in w.wps_no:
            return
        if rev_no and rev_no.strip() not in rev.rev_no:
            return
        if not_effective_only and rev.status == valid:
            return
        out.append({"joint_seq": j.joint_seq, "repair_rev": repair_rev, "repair_seq": repair_seq, "wps_seq": w.wps_seq,
                    "wps_rev_seq": rev.wps_rev_seq, "wps_no": w.wps_no, "rev_no": rev.rev_no, "rev_status": rev.status,
                    "joint_no": j.joint_no, "status": j.status, "item_seq": j.item_seq, "wo_seq": j.wo_seq,
                    "erp_wo_no": wo.erp_wo_no, "combo_no": combo_no(combo_seq), "started": st, "changeable": not st})

    for j, wo in pairs:
        st0 = not (j.status in early and (j.joint_seq, 0) not in started)
        add(j, wo, j.wps_rev_seq, j.combo_seq, 0, None, st0)
        for r in repairs.get(j.joint_seq, []):
            if r.repair_wps_rev_seq:
                st = not (r.status == wait and (j.joint_seq, r.repair_rev) not in started)
                add(j, wo, r.repair_wps_rev_seq, r.repair_combo_seq, r.repair_rev, r.repair_seq, st)
    return out


def joint_wps_change(joint_seq: int, repair_rev: int, new_rev_no: str, reason: str, who: Who, *,
                     session: Session | None = None) -> dict:
    """04-03 [개정 바꾸기]의 한 줄(5.11절·7.1절): 용접이 시작되지 않은 이음(차수 0) 또는 보수 차수(`대기`)의 WPS를 **같은 WPS의 유효 개정**으로 옮긴다.

    새 개정의 조합으로 다시 대조(`wps_match`)해 맞지 않으면 옮기지 않는다. 옮기면 조합을 새로 고르고, 이음 이력(`정정`)과 01 데이터 변경 기록을 남긴다.
    `WD.JOINT.EDIT` 기능이 없으면 403. 거절은 예외가 아니라 결과다: `{"ok": False, "joint_no", "reason"}`,
    성공은 `{"ok": True, "joint_no", "from": "WPS-… Rev.a", "to": "WPS-… Rev.b", "combo_no"}`. 사유가 비면 422.
    """
    s = _s(session)
    if not has_func(who, FN_JOINT_EDIT, session=s):
        raise Forbidden(f"WPS 개정을 바꿀 권한({FN_JOINT_EDIT})이 없습니다.")
    if not (reason or "").strip():
        raise Invalid("사유를 넣으십시오.")
    j = s.get(WdJoint, joint_seq)
    if j is None:
        raise NotFound("없는 이음입니다.")
    no = j.joint_no

    def refuse(msg: str) -> dict:
        return {"ok": False, "joint_no": no, "reason": msg}

    if j.is_void:
        return refuse("무효인 이음입니다.")
    rep: WdRepair | None = None
    if repair_rev:
        rep = next((r for r in _open_repairs(s, [joint_seq]).get(joint_seq, []) if r.repair_rev == repair_rev), None)
        if rep is None or not rep.repair_wps_rev_seq:
            return refuse("열린 보수 차수가 아닙니다.")
        if rep.status != code("4510", "대기", session=s) or (joint_seq, repair_rev) in _started_pairs(s, [joint_seq]):
            return refuse("보수 용접이 시작되어 WPS를 바꿀 수 없습니다.")
        cur_seq = rep.repair_wps_rev_seq
    else:
        if j.status not in {code("4504", "미착수", session=s), code("4504", "취부", session=s)} or (joint_seq, 0) in _started_pairs(s, [joint_seq]):
            return refuse("용접이 시작되어 WPS를 바꿀 수 없습니다(그 용접은 그 개정으로 한 것입니다).")
        cur_seq = j.wps_rev_seq
    cur = s.get(WdWpsRev, cur_seq)
    new = s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == cur.wps_seq, WdWpsRev.rev_no == (new_rev_no or "").strip())).first()
    if new is None:
        return refuse(f"같은 WPS에 Rev.{new_rev_no}가 없습니다.")
    if new.wps_rev_seq == cur.wps_rev_seq:
        return refuse("이미 그 개정을 쓰고 있습니다.")
    if _st_name(new.status, s) != "유효":
        return refuse(f"Rev.{new.rev_no}은(는) 유효 개정이 아닙니다(지금 {_st_name(new.status, s)}).")
    r = wps_match(new.wps_rev_seq, {"base_a_p_no": j.base_a_p_no, "base_b_p_no": j.base_b_p_no, "thk_mm": j.thk_mm, "od_mm": j.od_mm,
                                     "weld_position": j.weld_position}, session=s)
    if not r["ok"]:
        return refuse("새 개정의 조합과 맞지 않습니다: " + "; ".join(f["message"] for f in r["fails"]))
    w = s.get(WdWps, cur.wps_seq)
    old_txt, new_txt = f"{w.wps_no} Rev.{cur.rev_no}", f"{w.wps_no} Rev.{new.rev_no}"
    user = _actor_user(who, s)
    if rep is not None:
        rep.repair_wps_rev_seq, rep.repair_combo_seq = new.wps_rev_seq, r["combo_seq"]
        log_change("wd_repair", rep.repair_seq, "WPS개정바꾸기",
                   {"repair_wps_rev_seq": [cur.wps_rev_seq, new.wps_rev_seq], "reason": reason.strip()}, session=s)
    else:
        old_combo = j.combo_seq
        j.wps_rev_seq, j.combo_seq = new.wps_rev_seq, r["combo_seq"]
        log_change("wd_joint", j.joint_seq, "WPS개정바꾸기",
                   {"wps_rev_seq": [cur.wps_rev_seq, new.wps_rev_seq], "combo_seq": [old_combo, r["combo_seq"]],
                    "reason": reason.strip()}, session=s)
    s.add(WdJointHist(joint_seq=j.joint_seq, event=code("4521", "정정", session=s), from_status=j.status, to_status=j.status,
                      repair_rev=repair_rev, ref_text=f"{old_txt} → {new_txt}"[:100], by_user=user,
                      by_worker=who.emp_seq if hasattr(who, "emp_seq") else None, src="관리화면",
                      detail=f"WPS 개정 바꾸기: {reason.strip()}"[:500], at=clock.now()))
    s.flush()
    return {"ok": True, "joint_no": no, "from": old_txt, "to": new_txt, "combo_no": r["combo_no"]}
