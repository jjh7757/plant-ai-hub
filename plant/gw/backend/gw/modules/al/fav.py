"""즐겨찾는 결재선 (그룹웨어 02 7.7절, 5.7절). 개인 설정이다: 주인만 읽고 고친다(8.3절). 저장·불러오기·이름 바꾸기·지우기·목록."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..og.services import dept_get, emp_get, emp_label
from ..sy.services import env_int
from .absence import delegate_of
from .models import AlFavLine, AlFavLineItem
from .util import C, N, S, day_of, form_of, kind_name


def _saved_label(s: Session, kind: str, emp_no: str | None, dept_cd: str | None) -> str:
    if emp_no:
        return emp_label(emp_no, "full", session=s) + ((" / " + e["dept_name"]) if (e := emp_get(emp_no, session=s)) and e["dept_name"] else "")
    dd = dept_get(dept_cd, session=s) if dept_cd else None
    return dd["dept_name"] if dd else str(dept_cd)


def _own(s: Session, fav_seq: int, owner: str) -> AlFavLine:
    f = s.get(AlFavLine, fav_seq)
    if f is None:
        raise NotFound("즐겨찾는 결재선이 없습니다.")
    if f.owner_emp_no != owner:
        raise Forbidden("남의 즐겨찾는 결재선은 볼 수 없습니다.")  # 8.3절
    return f


def _items(s: Session, fav_seq: int) -> list[AlFavLineItem]:
    return list(s.scalars(select(AlFavLineItem).where(AlFavLineItem.fav_seq == fav_seq).order_by(AlFavLineItem.item_no)))


def fav_save(owner_emp_no: str, name: str, items: list[dict], *, form_seq: int | str | None = None,
             session: Session | None = None) -> dict:
    """`+ 즐겨찾는 결재선에 추가`. 지금 상자의 결재·협조(순서대로)·수신·열람을 저장한다(기안 줄 없음). `items`: `[{line_kind, emp_no | dept_cd}]`.
    이름은 주인 안에서 유일, 사람마다 `al.fav_max`개. 결재·협조·열람은 사람만, 수신은 사람·부서. `form_seq`가 없으면 모든 양식에서 보인다."""
    s = S(session)
    name = (name or "").strip()
    if not name:
        raise Invalid("이름을 넣으십시오.", [FieldError("head", None, "fav_name", "이름을 넣으십시오.")])
    if len(name) > 50:
        raise Invalid("이름은 50자 이내입니다.")
    if s.scalars(select(AlFavLine).where(AlFavLine.owner_emp_no == owner_emp_no, AlFavLine.fav_name == name)).first():
        raise Conflict("같은 이름의 즐겨찾는 결재선이 이미 있습니다.")
    mx = env_int("al.fav_max", 20, session=s)
    if (s.scalar(select(func.count()).select_from(AlFavLine).where(AlFavLine.owner_emp_no == owner_emp_no)) or 0) >= mx:
        raise Invalid(f"즐겨찾는 결재선은 사람마다 최대 {mx}개입니다.")
    if not items:
        raise Invalid("저장할 칸이 없습니다.")
    fs = form_of(s, form_seq).form_seq if form_seq is not None else None
    rows = []
    for i, x in enumerate(items, start=1):
        kn = kind_name(x.get("line_kind"), s)
        emp, dept = x.get("emp_no") or None, x.get("dept_cd") or None
        if kn not in ("결재", "협조", "수신", "열람"):
            raise Invalid("즐겨찾는 결재선에 넣을 수 없는 구분입니다(기안 줄은 넣지 않습니다).")
        if (emp is None) == (dept is None):
            raise Invalid(f"{i}번째 칸은 사원이나 부서 중 하나여야 합니다.")
        if dept and kn != "수신":
            raise Invalid("부서는 수신에만 넣을 수 있습니다.")
        rows.append((kn, emp, dept))
    f = AlFavLine(owner_emp_no=owner_emp_no, fav_name=name, form_seq=fs, stale_yn=False, use_count=0)
    s.add(f)
    s.flush()
    for i, (kn, emp, dept) in enumerate(rows, start=1):
        s.add(AlFavLineItem(fav_seq=f.fav_seq, item_no=i, line_kind=C("2506", kn, s), target_kind=C("2516", "사원" if emp else "부서", s),
                            emp_no=emp, dept_cd=dept, saved_label=_saved_label(s, kn, emp, dept)[:100]))
    s.flush()
    return {"fav_seq": f.fav_seq, "fav_name": name, "items": len(rows)}


def fav_rename(fav_seq: int, owner_emp_no: str, new_name: str, *, session: Session | None = None) -> None:
    s = S(session)
    f = _own(s, fav_seq, owner_emp_no)
    new_name = (new_name or "").strip()
    if not new_name:
        raise Invalid("이름을 넣으십시오.")
    if s.scalars(select(AlFavLine).where(AlFavLine.owner_emp_no == owner_emp_no, AlFavLine.fav_name == new_name,
                                         AlFavLine.fav_seq != fav_seq)).first():
        raise Conflict("같은 이름의 즐겨찾는 결재선이 이미 있습니다.")
    f.fav_name = new_name[:50]
    s.flush()


def fav_delete(fav_seq: int, owner_emp_no: str, *, session: Session | None = None) -> None:
    s = S(session)
    f = _own(s, fav_seq, owner_emp_no)
    s.execute(delete(AlFavLineItem).where(AlFavLineItem.fav_seq == fav_seq))
    s.delete(f)
    s.flush()


def fav_list(owner_emp_no: str, form_seq: int | str | None = None, *, session: Session | None = None) -> list[dict]:
    """내 즐겨찾는 결재선(마지막 사용 순). `form_seq`를 주면 그 양식용 + 모든 양식용. `stale_yn`이 점검 표시."""
    s = S(session)
    q = select(AlFavLine).where(AlFavLine.owner_emp_no == owner_emp_no)
    if form_seq is not None:
        fs = form_of(s, form_seq).form_seq
        q = q.where((AlFavLine.form_seq == fs) | (AlFavLine.form_seq.is_(None)))
    rows = list(s.scalars(q))
    rows.sort(key=lambda f: (f.last_used_at or datetime.min, f.fav_seq), reverse=True)
    from ..fm.models import FmForm
    names = {f.form_seq: f.form_name for f in s.scalars(select(FmForm))}
    return [{"fav_seq": f.fav_seq, "fav_name": f.fav_name, "form_seq": f.form_seq,
             "form_name": names.get(f.form_seq) if f.form_seq else "모든 양식", "items": len(_items(s, f.fav_seq)),
             "last_used_at": f.last_used_at, "use_count": f.use_count, "stale_yn": bool(f.stale_yn), "stale_note": f.stale_note}
            for f in rows]


_REASON = {"재직 아님": None, "외부직원": "외부직원", "계정 중지": "계정 중지", "계정 없음": "계정 중지", "등급 자격 없음": "등급 자격 없음",
           "사원 아님": "퇴직"}


def _why(s: Session, emp_no: str, reason: str) -> str:
    """불러오기에서 뺀 사유(`퇴직`·`휴직`·`계정 중지`·`외부직원`·`등급 자격 없음`)."""
    if reason == "재직 아님":
        e = emp_get(emp_no, session=s)
        return (e or {}).get("work_status") or "퇴직"
    return _REASON.get(reason) or reason


def fav_load(fav_seq: int, owner_emp_no: str, *, form_seq: int | str, sec_grade: Any = None, suggested: dict | None = None,
             drafter_emp_no: str | None = None, on_date: date | datetime | None = None, session: Session | None = None) -> dict:
    """[불러오기]. 칸마다 지금 값을 다시 본다(7.7절 "불러오기 검사"): 자격이 없으면 칸을 빼고 사유를, 부서가 바뀌었으면 넣고 `부서 바뀜 A → B`,
    수신 부서가 종료됐으면 뺀다, 부재 중이면 대결 예고. 수정 범위: `고정`은 결재·협조를 쓰지 않고 수신·열람만, `더하기만`은 추천 칸을 두고
    추천에 없는 사람을 즐겨찾기 순서로 뒤에 붙임(`suggested`=`line_suggest` 결과 필요), `자유`는 결재·협조를 즐겨찾기로 바꾼다.
    저장된 즐겨찾기는 고치지 않는다. 쓴 기록(`use_count`·`last_used_at`)을 올린다.

    돌려주는 값: `{fav_seq, fav_name, edit_scope, approvals[{order, line_kind, emp_no, label, notes[]}], receivers[], viewers[], removed[{line_kind,
    emp_no|dept_cd, saved_label, reason}], notes[]}`. `approvals`·`receivers`·`viewers`는 `line_validate`의 `lines`로 바로 넘길 수 있다."""
    s = S(session)
    d = day_of(on_date)
    f = _own(s, fav_seq, owner_emp_no)
    form = form_of(s, form_seq)
    scope = N(form.edit_scope, s)
    out: dict[str, Any] = {"fav_seq": f.fav_seq, "fav_name": f.fav_name, "edit_scope": scope, "approvals": [], "receivers": [],
                           "viewers": [], "removed": [], "notes": []}
    good_app: list[dict] = []
    for it in _items(s, f.fav_seq):
        kn = N(it.line_kind, s)
        notes: list[str] = []
        if it.emp_no:
            from ..og.services import emp_can_join_line
            j = emp_can_join_line(it.emp_no, d, sec_grade, session=s)
            if not j["ok"]:
                out["removed"].append({"line_kind": kn, "emp_no": it.emp_no, "dept_cd": None, "saved_label": it.saved_label,
                                       "reason": _why(s, it.emp_no, j["reason"])})
                continue
            e = emp_get(it.emp_no, session=s)
            was = it.saved_label.rsplit(" / ", 1)[1] if " / " in it.saved_label else None
            if was and e["dept_name"] != was:
                notes.append(f"부서 바뀜 {was} → {e['dept_name']}")
            if kn in ("결재", "협조"):
                dg = delegate_of(it.emp_no, d, sec_grade, drafter_emp_no, session=s)
                if not dg["none"]:
                    notes.append(f"부재 {dg['from_date'].isoformat()} ~ {dg['to_date'].isoformat()} → {dg['label']}")
            ent = {"line_kind": kn, "emp_no": it.emp_no, "label": emp_label(it.emp_no, "full", session=s), "notes": notes}
        else:
            dd = dept_get(it.dept_cd, session=s)
            if dd is None or not dd["active"]:
                out["removed"].append({"line_kind": kn, "emp_no": None, "dept_cd": it.dept_cd, "saved_label": it.saved_label,
                                       "reason": "종료 부서"})
                continue
            ent = {"line_kind": kn, "emp_no": None, "dept_cd": it.dept_cd, "label": dd["dept_name"], "notes": notes}
        if kn in ("결재", "협조"):
            good_app.append(ent)
        elif kn == "수신":
            out["receivers"].append({"kind": "사원" if ent["emp_no"] else "부서", "emp_no": ent["emp_no"], "dept_cd": ent.get("dept_cd"),
                                     "label": ent["label"]})
        else:
            out["viewers"].append({"emp_no": ent["emp_no"], "label": ent["label"]})
    if scope == "고정":
        if good_app:
            out["notes"].append("이 양식은 결재선을 고칠 수 없어 결재·협조 칸은 쓰지 않았습니다(수신·열람만).")
        base = []
    elif scope == "더하기만":
        if suggested is None:
            raise Invalid("더하기만 양식은 추천 결재선(suggested)이 필요합니다.")
        base = [{"line_kind": x["line_kind"], "emp_no": x["emp_no"], "label": x["label"], "notes": x["notes"]}
                for x in suggested["steps"] if x["emp_no"]]
        have = {x["emp_no"] for x in base}
        base += [x for x in good_app if x["emp_no"] and x["emp_no"] not in have]
    else:
        base = good_app
    out["approvals"] = [{"order": i, **x} for i, x in enumerate(base, start=1)]
    f.use_count += 1
    f.last_used_at = clock.now()
    s.flush()
    return out
