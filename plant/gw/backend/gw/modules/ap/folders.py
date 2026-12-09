"""개인문서함 (03-10, 5.10절, 6.4절 `ap_folder`·`ap_folder_doc`).

결재함 `진행 > 상신`·`완료 > 상신` 아래에 붙는 사용자 분류 묶음이다. 규칙(5.10절): ① 내가 기안한 문서만 담는다 ② 한 사람 묶음 최대 20개, 한 문서는 여러
묶음에 들 수 있다 ③ 자동 담기 양식을 정하면 그 양식 문서를 상신할 때 묶음에 넣는다(`ap_submit`이 한다) — 저장할 때 `apply_existing`이면 이미 상신한
문서에도 적용 ④ **묶음은 본인만 본다**(결재관리자·보안감사·`gwadmin`도 남의 묶음을 보지 못한다. 남의 묶음은 있는지도 알리지 않는다) ⑤ 묶음은 문서의 열람 권한과
관계없다. 묶음 바꿈은 `ApFolder.__change_log__`(`@audited('ap_folder')`)로 데이터 변경 기록에 남는다. 처리는 커밋하지 않는다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Invalid, NotFound

from gw.core import emp_of_user
from gw.modules.fm.services import form_get

from .boxes import mask_title
from .models import ApDoc, ApFolder, ApFolderDoc
from .util import C, ST_DRAFT, N, S, get_doc_by_id, now

MAX_FOLDERS = 20
NAME_MAX = 50


def _owned(s: Session, user_seq: int, folder_seq: int) -> ApFolder:
    f = s.get(ApFolder, folder_seq)
    if f is None or f.owner_user_seq != user_seq:
        raise NotFound("개인문서함 묶음을 찾을 수 없습니다.")
    return f


def _forms(f: ApFolder) -> list[int]:
    return [int(x) for x in (f.auto_form_seqs or "").split(",") if x.strip().isdigit()]


def _dict(s: Session, f: ApFolder) -> dict:
    n = s.scalar(select(func.count()).select_from(ApFolderDoc).where(ApFolderDoc.folder_seq == f.folder_seq)) or 0
    return {"folder_seq": f.folder_seq, "name": f.folder_name, "show_progress_yn": bool(f.show_progress_yn),
            "show_done_yn": bool(f.show_done_yn), "auto_form_seqs": _forms(f), "sort_order": f.sort_order, "doc_count": n}


def folder_list(user_seq: int, *, session: Session | None = None) -> list[dict]:
    """내 묶음(순서대로). 왼쪽 목록의 순서·이름·담긴 문서 수·`진행 > 상신`·`완료 > 상신` 표시."""
    s = S(session)
    return [_dict(s, f) for f in s.scalars(select(ApFolder).where(ApFolder.owner_user_seq == user_seq)
                                           .order_by(ApFolder.sort_order, ApFolder.folder_seq))]


def folder_get(user_seq: int, folder_seq: int, *, session: Session | None = None) -> dict:
    s = S(session)
    return _dict(s, _owned(s, user_seq, folder_seq))


def _check_name(s: Session, user_seq: int, name: str | None, except_seq: int | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise Invalid("묶음 이름을 입력하십시오.")
    if len(name) > NAME_MAX:
        raise Invalid(f"묶음 이름은 {NAME_MAX}자까지입니다.")
    q = select(ApFolder.folder_seq).where(ApFolder.owner_user_seq == user_seq, ApFolder.folder_name == name)
    if except_seq is not None:
        q = q.where(ApFolder.folder_seq != except_seq)
    if s.scalars(q).first() is not None:
        raise Conflict("같은 이름의 묶음이 이미 있습니다.")
    return name


def _forms_text(s: Session, forms: Any) -> str | None:
    if not forms:
        return None
    seqs: list[int] = []
    for x in forms:
        fm = form_get(int(x), session=s)
        if fm is None:
            raise Invalid(f"양식을 찾을 수 없습니다: {x}")
        if fm["form_seq"] not in seqs:
            seqs.append(fm["form_seq"])
    text = ",".join(str(x) for x in seqs)
    if len(text) > 200:
        raise Invalid("자동 담기 양식이 너무 많습니다.")
    return text


def folder_save(user_seq: int, data: dict, *, apply_existing: bool = False, session: Session | None = None) -> dict:
    """묶음 만들기·고치기. `data` = `{folder_seq?, name, show_progress_yn, show_done_yn, auto_form_seqs[], sort_order?}`(`folder_seq`가 있으면 고침).
    이름은 50자·내 묶음 안에서 유일, 묶음은 사람마다 20개까지. `apply_existing`이면 자동 담기 양식의 이미 상신한 문서도 담는다."""
    s = S(session)
    seq = data.get("folder_seq")
    if seq:
        f = _owned(s, user_seq, seq)
        f.folder_name = _check_name(s, user_seq, data.get("name", f.folder_name), seq)
    else:
        n = s.scalar(select(func.count()).select_from(ApFolder).where(ApFolder.owner_user_seq == user_seq)) or 0
        if n >= MAX_FOLDERS:
            raise Conflict(f"묶음은 {MAX_FOLDERS}개까지 만들 수 있습니다.")
        top = s.scalar(select(func.max(ApFolder.sort_order)).where(ApFolder.owner_user_seq == user_seq))
        f = ApFolder(owner_user_seq=user_seq, folder_name=_check_name(s, user_seq, data.get("name")), show_progress_yn=False,
                     show_done_yn=False, sort_order=int(data["sort_order"]) if data.get("sort_order") is not None
                     else (0 if top is None else min(int(top) + 1, 250)))
        s.add(f)
    for key in ("show_progress_yn", "show_done_yn"):
        if key in data:
            setattr(f, key, bool(data[key]))
    if "auto_form_seqs" in data:
        f.auto_form_seqs = _forms_text(s, data["auto_form_seqs"])
    if seq and data.get("sort_order") is not None:
        f.sort_order = int(data["sort_order"])
    s.flush()
    if apply_existing:
        folder_apply_auto(user_seq, f.folder_seq, session=s)
    return _dict(s, f)


def folder_rename(user_seq: int, folder_seq: int, name: str, *, session: Session | None = None) -> dict:
    s = S(session)
    f = _owned(s, user_seq, folder_seq)
    f.folder_name = _check_name(s, user_seq, name, folder_seq)
    s.flush()
    return _dict(s, f)


def folder_delete(user_seq: int, folder_seq: int, *, session: Session | None = None) -> dict:
    """묶음을 지운다. 담긴 문서는 지워지지 않는다(담기 행만 지운다)."""
    s = S(session)
    f = _owned(s, user_seq, folder_seq)
    n = s.execute(delete(ApFolderDoc).where(ApFolderDoc.folder_seq == folder_seq)).rowcount
    s.delete(f)
    s.flush()
    return {"folder_seq": folder_seq, "released": n}


def _mine(s: Session, user_seq: int, doc_id: str) -> ApDoc:
    emp = emp_of_user(user_seq, session=s)
    try:
        d = get_doc_by_id(s, doc_id)
    except NotFound:
        raise NotFound("문서를 찾을 수 없습니다.") from None
    if emp is None or d.drafter_emp_no != emp:  # 내가 기안한 문서만 담는다. 남의 문서는 있는지도 알리지 않는다
        raise NotFound("문서를 찾을 수 없습니다.")
    if d.status == C("3501", ST_DRAFT, s):
        raise Invalid("임시저장 문서는 담을 수 없습니다.")
    return d


def folder_add_docs(user_seq: int, folder_seq: int, doc_ids: list[str], *, session: Session | None = None) -> dict:
    """[문서 담기](담기구분 `직접`). 내가 기안한 문서(임시저장 뺌)만. 이미 담긴 것은 건너뛴다. `{added, skipped}`."""
    s = S(session)
    _owned(s, user_seq, folder_seq)
    added = skipped = 0
    for did in doc_ids:
        d = _mine(s, user_seq, did)
        if s.get(ApFolderDoc, (folder_seq, d.doc_seq)) is not None:
            skipped += 1
            continue
        s.add(ApFolderDoc(folder_seq=folder_seq, doc_seq=d.doc_seq, added_kind=C("3514", "직접", s), added_at=now()))
        added += 1
    s.flush()
    return {"added": added, "skipped": skipped}


def folder_remove_docs(user_seq: int, folder_seq: int, doc_ids: list[str], *, session: Session | None = None) -> dict:
    """[빼기]. 문서는 그대로다. `{removed}`."""
    s = S(session)
    _owned(s, user_seq, folder_seq)
    n = 0
    for did in doc_ids:
        d = _mine(s, user_seq, did)
        n += s.execute(delete(ApFolderDoc).where(ApFolderDoc.folder_seq == folder_seq, ApFolderDoc.doc_seq == d.doc_seq)).rowcount
    s.flush()
    return {"removed": n}


def folder_apply_auto(user_seq: int, folder_seq: int, *, session: Session | None = None) -> dict:
    """저장 때 "이미 상신한 문서에도 적용할까요?"에 예: 내가 상신한 문서 중 자동 담기 양식의 것을 담는다(담기구분 `양식 자동`). `{added}`."""
    s = S(session)
    f = _owned(s, user_seq, folder_seq)
    forms, emp = _forms(f), emp_of_user(user_seq, session=s)
    if not forms or emp is None:
        return {"added": 0}
    draft = C("3501", ST_DRAFT, s)
    added = 0
    for d in s.scalars(select(ApDoc).where(ApDoc.drafter_emp_no == emp, ApDoc.form_seq.in_(forms), ApDoc.status != draft,
                                           ApDoc.doc_id.is_not(None))):
        if s.get(ApFolderDoc, (folder_seq, d.doc_seq)) is None:
            s.add(ApFolderDoc(folder_seq=folder_seq, doc_seq=d.doc_seq, added_kind=C("3514", "양식 자동", s), added_at=now()))
            added += 1
    s.flush()
    return {"added": added}


def folder_docs(user_seq: int, folder_seq: int, *, session: Session | None = None) -> list[dict]:
    """시트(담긴 문서): 배지, 제목(통제기술 자격 없으면 `***`), 양식 이름표, 문서번호, 상태, 담기구분, 담은 일시. 담은 일시 최근 먼저."""
    s = S(session)
    _owned(s, user_seq, folder_seq)
    emp = emp_of_user(user_seq, session=s)
    q = (select(ApFolderDoc, ApDoc).join(ApDoc, ApDoc.doc_seq == ApFolderDoc.doc_seq).where(ApFolderDoc.folder_seq == folder_seq)
         .order_by(ApFolderDoc.added_at.desc(), ApFolderDoc.doc_seq.desc()))
    out = []
    for fd, d in s.execute(q):
        st = N(d.status, s)
        out.append({"doc_id": d.doc_id, "badge": N(d.badge, s) if st == "진행" else st, "title": mask_title(s, d, emp),
                    "form_name": d.form_name, "doc_no": d.doc_no or ("미부여" if st == "진행" else None), "status": st,
                    "added_kind": N(fd.added_kind, s), "added_at": fd.added_at})
    return out
