"""04 산출물 처리 (설계서 04 4.5절, 7.9·7.10·7.13절, 8.2·8.3절, 9.2절 `deliv_required_check`·`deliv_evaluate`).

글(`dv_doc`) 하나에 파일(`dv_file`) 여러 개, 파일마다 버전(`dv_file_ver`)이 쌓인다. 파일 본문은 `services.file_put`·`file_get`·`file_remove`로만 다룬다
(이 파일은 그 처리를 부르기만 하고 `dv_file`·`dv_file_ver`를 직접 쓰지 않는다). 모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다.

권한은 두 겹이다: 프로젝트 동작 권한(`DV_UPLOAD`·`DV_OPEN`)은 01 `can`으로 보고, 행 조건(팀원·협력업체는 담당 작업만, 협력업체는 대외비 이상 열람만,
통제기술은 열람 지정자·등록자·PM만, 지우기·복원은 등록자·PM만)은 이 파일이 서버에서 지킨다. 화면은 버튼을 숨길 뿐이다.

내려받기 기록 보관 정리(`dv_download_log`)는 이 파일을 불러오는 순간 01의 `purge`에 등록된다(7.13절).
"""

from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound

from ..pj.models import PjProject, WbTask, WbTaskAssign
from ..sy.access import can
from ..sy.purge import purge
from ..sy.services import audit, config, dept_of, grade_level, nt_put
from . import qutil as q
from .models import DvAcl, DvDoc, DvFile, DvFileVer, DvKind, GrGate

OWNER_DOC = "산출물"
PARTNER_ROLE = "협력업체"
OTHER_ROLES = {"PM", "PL", "팀원", "PMO", "조회"}
EVAL_GOOD, EVAL_WAIT, EVAL_FIX, EVAL_BAD = "적합", "미평가", "보완필요", "부적합"
EVAL_RANK = {EVAL_GOOD: 0, EVAL_WAIT: 1, EVAL_FIX: 2, EVAL_BAD: 3}  # 클수록 나쁘다(7.9절 대표값)
VIA = ("SINGLE", "BULK", "PREVIEW")


def _log_cutoff(table):
    """01 `purge`는 설정 값을 일(日)로 읽는데 이 설정은 년(年)이다(3.2절). 년으로 계산한 기준을 함께 걸어 더 오래된 행만 지운다."""
    years = int(config("dv.download_log_years", 5) or 5)
    return table.c.down_at < clock.now() - timedelta(days=365 * years)


purge("dv_download_log", "down_at", "dv.download_log_years", extra=_log_cutoff)


def _c(s: Session, major: str, name: str) -> str:
    return code(major, name, session=s)


# ---------------------------------------------------------------- 행·판정 도우미


def doc_of(s: Session, doc_seq, *, allow_deleted: bool = False) -> DvDoc:
    d = s.get(DvDoc, int(doc_seq)) if doc_seq not in (None, "") else None
    if d is None or (d.is_deleted and not allow_deleted):
        raise NotFound("산출물을 찾을 수 없습니다.")
    return d


def kind_of(s: Session, kind_seq) -> DvKind:
    k = s.get(DvKind, int(kind_seq)) if kind_seq not in (None, "") else None
    if k is None:
        raise Invalid("산출물 종류를 고르십시오.")
    return k


def required_flags(s: Session) -> set[str]:
    """필수 산출물 대상 작업종류(7.9절): `주요`·`Key`."""
    return {_c(s, "2005", "주요"), _c(s, "2005", "Key")}


def compute_required(s: Session, task: WbTask | None, kind_seq: int | None) -> bool:
    """`dv_doc.is_required`(7.9절): 작업이 필수 산출물 대상이고 글의 종류가 작업의 지정 종류와 같을 때(지정이 `미지정`이면 모든 글)."""
    if task is None or task.task_flag_cd not in required_flags(s):
        return False
    return task.deliv_kind_seq is None or task.deliv_kind_seq == kind_seq


def recompute_required(s: Session, *, pjt_seq: int | None = None, task_seqs: list[int] | None = None) -> int:
    """작업의 지정 산출물 종류·작업종류가 바뀔 때 02가 부르는 자리: 그 작업들에 걸린 글의 `is_required`를 다시 계산한다. 바뀐 글 수를 돌려준다."""
    w = [DvDoc.task_seq.is_not(None)]
    if pjt_seq is not None:
        w.append(DvDoc.pjt_seq == pjt_seq)
    if task_seqs is not None:
        w.append(DvDoc.task_seq.in_(list(task_seqs) or [-1]))
    docs = list(s.scalars(select(DvDoc).where(*w)))
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({d.task_seq for d in docs} or {-1})))}
    n = 0
    for d in docs:
        want = compute_required(s, tasks.get(d.task_seq), d.kind_seq)
        if bool(d.is_required) != want:
            d.is_required = want
            n += 1
    s.flush()
    return n


def actual_approved(task: WbTask | None) -> bool:
    """실적이 승인되어 반영된 작업인가(4.5절 지우기·04-18 삭제). 03이 승인 반영 때 02가 `act_src_req_seq`를 남긴다."""
    return task is not None and task.act_src_req_seq is not None


def grade_floor(s: Session, project: PjProject, kind: DvKind | None) -> str:
    """등급 기본값 = 프로젝트 등급과 산출물 종류 기본 등급 중 높은 쪽(7.10절)."""
    if kind is not None and grade_level(kind.def_sec_grade, session=s) > grade_level(project.sec_grade_cd, session=s):
        return kind.def_sec_grade
    return project.sec_grade_cd


def _check_grade_origin(s: Session, errs: Errors, grade: str, origin: str, floor: str) -> None:
    if grade_level(grade, session=s) < grade_level(floor, session=s):
        errs.add("head", None, "sec_grade", f"등급은 {code_name(floor, session=s)} 아래로 둘 수 없습니다(프로젝트·산출물 종류의 기본 등급).")
    if origin == _c(s, "1009", "라이선서 제공") and grade_level(grade, session=s) < 4:
        errs.add("head", None, "sec_grade", "출처가 라이선서 제공이면 등급은 통제기술이어야 합니다(7.10절).")


class Viewer:
    """한 사람이 산출물 여러 건을 볼 때의 판정 모음과 캐시(8.2·8.3절)."""

    def __init__(self, s: Session, user_seq: int):
        self.s, self.user_seq = s, user_seq
        self._roles: dict[int, set[str]] = {}
        self._open: dict[int, bool] = {}
        self.acl = set(s.scalars(select(DvAcl.doc_seq).where(DvAcl.user_seq == user_seq)))
        self.assigned = set(s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == user_seq)))
        self.sysadmin = False
        try:
            from ..sy.access import in_group

            self.sysadmin = in_group(s, user_seq, "SYSADMIN")
        except Exception:  # noqa: BLE001
            pass

    def roles(self, pjt_seq: int) -> set[str]:
        if pjt_seq not in self._roles:
            self._roles[pjt_seq] = q.roles_of(self.s, self.user_seq, pjt_seq)
        return self._roles[pjt_seq]

    def is_pm(self, pjt_seq: int) -> bool:
        return "PM" in self.roles(pjt_seq)

    def partner_only(self, pjt_seq: int) -> bool:
        r = self.roles(pjt_seq)
        return PARTNER_ROLE in r and not (r & OTHER_ROLES)

    def open_ok(self, pjt_seq: int) -> bool:
        """01 `can(…, DV_OPEN)`: 역할 없이 조회범위로 들어온 사람은 거짓(8.2절)."""
        if pjt_seq not in self._open:
            self._open[pjt_seq] = bool(can(self.s, self.user_seq, pjt_seq, "DV_OPEN"))
        return self._open[pjt_seq]

    def is_owner(self, doc: DvDoc) -> bool:
        """등록자 또는 PM(삭제·복원·수정·열람 지정, 8.3절)."""
        return doc.created_by == self.user_seq or self.is_pm(doc.pjt_seq)

    def controlled_blocked(self, doc: DvDoc) -> bool:
        """통제기술 산출물인데 열람 지정자·등록자·PM이 아니다 → 제목만 본다(8.2절)."""
        if grade_level(doc.sec_grade, session=self.s) < 4:
            return False
        return not (doc.doc_seq in self.acl or self.is_owner(doc))

    def locked(self, doc: DvDoc) -> bool:
        """목록의 자물쇠: 파일을 열 수 없다(5.12절). DV_OPEN이 없거나, 통제기술 미지정이거나, 협력업체가 남의 작업 산출물을 본다."""
        if not self.open_ok(doc.pjt_seq):
            return True
        if self.partner_only(doc.pjt_seq) and doc.task_seq not in self.assigned:
            return True
        return self.controlled_blocked(doc)

    def can_download(self, doc: DvDoc) -> bool:
        """협력업체는 대외비 이상을 열람만 한다(8.2절)."""
        if self.locked(doc):
            return False
        return not (self.partner_only(doc.pjt_seq) and grade_level(doc.sec_grade, session=self.s) >= 3)


def can_upload(s: Session, user_seq: int, pjt_seq: int, task_seq: int | None) -> bool:
    """`DV_UPLOAD` + 행 조건: 팀원·협력업체는 담당 작업(`wb_task_assign`)의 산출물만(8.3절). PM·PL은 제한이 없다."""
    if not can(s, user_seq, pjt_seq, "DV_UPLOAD"):
        return False
    if q.roles_of(s, user_seq, pjt_seq) & {"PM", "PL"}:
        return True
    return q.is_assignee(s, task_seq, user_seq)


def _need_upload(s: Session, user_seq: int, pjt_seq: int, task_seq: int | None) -> None:
    if not can_upload(s, user_seq, pjt_seq, task_seq):
        raise Forbidden("이 작업에는 산출물을 올릴 수 없습니다. 팀원·협력업체는 담당 작업의 산출물만 올릴 수 있습니다.")


def gate_report_uploader_ok(s: Session, user_seq: int, doc: DvDoc) -> bool:
    """게이트 심사 보고서(글에 `gate_seq`가 있음)는 PM·점검자·승인자만 올린다(`gate_review.upload_report`와 같은 규칙). 일반 글은 참."""
    if doc.gate_seq is None:
        return True
    from . import gate as G

    g = s.get(GrGate, doc.gate_seq)
    if g is None:
        return True
    p = q.project(s, g.pjt_seq)
    return user_seq in {p.pm_user_seq, G.checker_of(s, g, p), G.approver_of(s, g, p)}


def _need_owner(s: Session, user_seq: int, doc: DvDoc) -> None:
    if not Viewer(s, user_seq).is_owner(doc):
        raise Forbidden("산출물의 등록자와 PM만 할 수 있습니다.")


def _gate_locked(s: Session, doc: DvDoc) -> bool:
    if doc.gate_seq is None:
        return False
    g = s.get(GrGate, doc.gate_seq)
    return bool(g is not None and g.in_review)


def _task_in(s: Session, pjt_seq: int, task_seq) -> WbTask | None:
    if task_seq in (None, ""):
        return None
    t = s.get(WbTask, int(task_seq))
    if t is None or t.pjt_seq != pjt_seq:
        raise Invalid("작업이 이 프로젝트에 없습니다.")
    return t


def _audit(s: Session, event: str, doc: DvDoc, before=None, after=None, reason: str | None = None) -> None:
    p = s.get(PjProject, doc.pjt_seq)
    audit(event, "dv_doc", doc.doc_seq, f"{p.erp_pjt_no if p else doc.pjt_seq} {doc.title}", before, after, reason, pjt_seq=doc.pjt_seq, session=s)


# ---------------------------------------------------------------- 등록·수정·삭제 (4.5절, 7.10절)


def create_doc(s: Session, *, user_seq: int, pjt_seq: int, kind_seq, title: str, content: str | None = None, task_seq=None,
               sec_grade: str | None = None, data_origin: str | None = None) -> DvDoc:
    """산출물 글 등록. 등급은 프로젝트·종류 기본 등급 중 높은 쪽 아래로 둘 수 없고, 출처가 라이선서 제공이면 통제기술이어야 한다(7.10절).
    평가 대상 종류는 `미평가`로 시작한다(4.5절)."""
    p = q.project(s, pjt_seq)
    task = _task_in(s, p.pjt_seq, task_seq)
    _need_upload(s, user_seq, p.pjt_seq, task.task_seq if task else None)
    kind = kind_of(s, kind_seq)
    if not kind.is_used:
        raise Invalid("사용 중지된 산출물 종류입니다.")
    errs = Errors()
    text = (title or "").strip()
    if not text:
        errs.add("head", None, "title", "제목을 넣으십시오.")
    elif len(text) > 200:
        errs.add("head", None, "title", "제목은 200자까지 쓸 수 있습니다.")
    floor = grade_floor(s, p, kind)
    grade = q.cd(s, "1008", sec_grade) or floor
    origin = q.cd(s, "1009", data_origin) or kind.def_data_origin
    _check_grade_origin(s, errs, grade, origin, floor)
    errs.raise_if_any()
    d = DvDoc(pjt_seq=p.pjt_seq, task_seq=task.task_seq if task else None, kind_seq=kind.kind_seq, is_required=compute_required(s, task, kind.kind_seq),
              title=text, content=(content or None), eval_cd=_c(s, "4031", EVAL_WAIT) if kind.need_eval else None, file_cnt=0,
              act_dept_seq=dept_of(user_seq, clock.today(), session=s), sec_grade=grade, data_origin=origin, is_deleted=False, created_by=user_seq)
    s.add(d)
    s.flush()
    return d


def update_doc(s: Session, *, user_seq: int, doc_seq: int, values: dict) -> list[str]:
    """글 수정(등록자·PM). 바뀐 칸 이름 목록을 돌려준다. 키: `title`, `content`, `kind_seq`, `task_seq`, `sec_grade`, `data_origin`.

    등급은 저장된 값보다 낮출 수 없고, 오르면 파일의 등급도 같이 오른다(7.10절). 통제기술로 오르면 열람 지정은 등록자와 PM만으로 다시 시작한다(5.14절 규칙 5).
    종류가 바뀌면 평가를 다시 정하고(평가 대상이면 `미평가`, 아니면 비움) 필수 산출물 판정(`is_required`)을 다시 계산한다."""
    d = doc_of(s, doc_seq)
    _need_owner(s, user_seq, d)
    p = q.project(s, d.pjt_seq)
    errs = Errors()
    changed: list[str] = []
    before: dict = {}
    if "task_seq" in values:
        want = values["task_seq"] if values["task_seq"] not in ("", None) else None
        want = int(want) if want is not None else None
        if want != d.task_seq:
            if d.gate_seq is not None:
                raise Conflict("게이트 심사 보고서의 작업은 바꿀 수 없습니다.")
            t = _task_in(s, p.pjt_seq, want)
            _need_upload(s, user_seq, p.pjt_seq, t.task_seq if t else None)
            d.task_seq = want
            changed.append("task_seq")
    if "kind_seq" in values and values["kind_seq"] not in ("", None) and int(values["kind_seq"]) != d.kind_seq:
        if d.gate_seq is not None:
            raise Conflict("게이트 심사 보고서의 종류는 바꿀 수 없습니다.")
        kind = kind_of(s, values["kind_seq"])
        if not kind.is_used:
            raise Invalid("사용 중지된 산출물 종류입니다.")
        d.kind_seq = kind.kind_seq
        d.eval_cd = _c(s, "4031", EVAL_WAIT) if kind.need_eval else None
        d.eval_opinion = d.eval_by = d.eval_at = None
        changed.append("kind_seq")
    if "title" in values:
        text = (values["title"] or "").strip()
        if not text:
            errs.add("head", None, "title", "제목을 넣으십시오.")
        elif len(text) > 200:
            errs.add("head", None, "title", "제목은 200자까지 쓸 수 있습니다.")
        elif text != d.title:
            d.title = text
            changed.append("title")
    if "content" in values and (values["content"] or None) != d.content:
        d.content = values["content"] or None
        changed.append("content")
    old_grade = d.sec_grade
    grade = q.cd(s, "1008", values.get("sec_grade")) or d.sec_grade
    origin = q.cd(s, "1009", values.get("data_origin")) or d.data_origin
    if grade_level(grade, session=s) < grade_level(old_grade, session=s):
        errs.add("head", None, "sec_grade", "저장된 등급보다 낮게 바꿀 수 없습니다(7.10절).")
    else:
        _check_grade_origin(s, errs, grade, origin, old_grade)
    errs.raise_if_any()
    if origin != d.data_origin:
        before["data_origin"] = code_name(d.data_origin, session=s)
        d.data_origin = origin
        changed.append("data_origin")
    if grade != old_grade:
        before["sec_grade"] = code_name(old_grade, session=s)
        d.sec_grade = grade
        changed.append("sec_grade")
        for f in s.scalars(select(DvFile).where(DvFile.owner_kind_cd == _c(s, "4032", OWNER_DOC), DvFile.owner_key == str(d.doc_seq))):
            f.sec_grade = grade  # 첨부 파일의 등급은 주인의 등급 사본(7.10절)
        if grade_level(grade, session=s) >= 4 > grade_level(old_grade, session=s):
            for a in list(s.scalars(select(DvAcl).where(DvAcl.doc_seq == d.doc_seq))):
                s.delete(a)
        _audit(s, "산출물등급변경", d, {"sec_grade": code_name(old_grade, session=s)}, {"sec_grade": code_name(grade, session=s)})
    if {"task_seq", "kind_seq"} & set(changed):
        d.is_required = compute_required(s, s.get(WbTask, d.task_seq) if d.task_seq else None, d.kind_seq)
    s.flush()
    return changed


def delete_doc(s: Session, *, user_seq: int, doc_seq: int) -> dict:
    """글 지우기(`is_deleted`만 켠다, 파일·저장소는 남는다). 등록자·PM. 실적이 승인된 작업의 글은 지울 수 없다(파일 새 버전만 올린다, 4.5절)."""
    d = doc_of(s, doc_seq)
    _need_owner(s, user_seq, d)
    if actual_approved(s.get(WbTask, d.task_seq) if d.task_seq else None):
        raise Conflict("실적이 승인된 작업의 산출물은 지울 수 없습니다. 파일의 새 버전만 올릴 수 있습니다.")
    if _gate_locked(s, d):
        raise Conflict("심사 중인 게이트의 심사 보고서는 지울 수 없습니다.")
    d.is_deleted = True
    s.flush()
    _audit(s, "산출물삭제", d, {"title": d.title}, None)
    return {"doc_seq": d.doc_seq, "deleted": True}


# ---------------------------------------------------------------- 파일 (4.5절, 5.14·5.15절, 7.13절)


def add_file(s: Session, *, user_seq: int, doc_seq: int, file_name: str, data: bytes, ver_memo: str | None = None, file_seq: int | None = None,
             as_new_version: bool = False, content_type: str | None = None) -> dict:
    """파일 올리기. `file_seq`가 있으면 그 파일의 새 버전([새 버전]). 없으면 새 파일이고(`v1`), 같은 이름의 파일이 이미 있으면 409(`same_name`)로
    "새 버전으로 올릴까요?"를 묻는다 — `as_new_version`을 켜고 다시 부르면 그 파일의 새 버전이 된다(5.14절 규칙 1). `file_put`의 검사(확장자·크기·실행 파일·등급)를 따른다."""
    from . import services as svc

    d = doc_of(s, doc_seq)
    _need_upload(s, user_seq, d.pjt_seq, d.task_seq)
    if Viewer(s, user_seq).controlled_blocked(d):  # 권한 점검 2: 열람 지정이 없는 통제기술 글에는 파일도 새 버전도 올릴 수 없다(8.2절)
        raise Forbidden("통제기술 산출물은 열람이 지정된 사람만 파일을 올릴 수 있습니다.")
    if not gate_report_uploader_ok(s, user_seq, d):
        raise Forbidden("게이트 심사 보고서는 PM·점검자·승인자만 올릴 수 있습니다.")
    if _gate_locked(s, d):
        raise Conflict("심사 중에는 심사 보고서를 올릴 수 없습니다.")
    if file_seq is None:
        name = (file_name or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
        for f in s.scalars(select(DvFile).where(DvFile.owner_kind_cd == _c(s, "4032", OWNER_DOC), DvFile.owner_key == str(d.doc_seq),
                                                DvFile.is_deleted == False)):  # noqa: E712
            if f.file_name.lower() == name:
                if not as_new_version:
                    raise Conflict("같은 이름의 파일이 있습니다. 새 버전으로 올릴까요?", code="same_name", file_seq=f.file_seq)
                file_seq = f.file_seq
                break
    return svc.file_put(s, owner_kind=OWNER_DOC, owner_key=d.doc_seq, file_name=file_name, data=data, pjt_seq=d.pjt_seq, user_seq=user_seq,
                        file_seq=file_seq, ver_memo=(ver_memo or None) and ver_memo[:500], content_type=content_type)


def _file_in_doc(s: Session, file_seq) -> tuple[DvFile, DvDoc]:
    f = s.get(DvFile, int(file_seq)) if file_seq not in (None, "") else None
    if f is None or f.is_deleted or f.owner_kind_cd != _c(s, "4032", OWNER_DOC) or not f.owner_key.isdigit():
        raise NotFound("파일을 찾을 수 없습니다.")
    return f, doc_of(s, int(f.owner_key))


def uploader_of(s: Session, f: DvFile) -> int | None:
    """파일을 처음 올린 사람(`v1`의 등록자)."""
    return s.scalar(select(DvFileVer.uploaded_by).where(DvFileVer.file_seq == f.file_seq, DvFileVer.ver_no == 1))


def _read_version(s: Session, ver: DvFileVer) -> bytes:
    """복원처럼 시스템이 내부에서 본문을 읽을 때(내려받기 기록을 남기지 않는다). SHA-256을 대조한다."""
    import hashlib

    from . import services as svc

    path = svc.store_root(s) / (ver.store_key or "")
    if not ver.store_key or not path.is_file():
        raise NotFound("저장소에서 파일 본문을 찾을 수 없습니다.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ver.sha256:
        raise Conflict("저장된 파일이 올릴 때와 다릅니다(SHA-256 불일치). 복원하지 않았습니다.", code="integrity_failed")
    return data


def restore_version(s: Session, *, user_seq: int, file_seq: int, ver_no: int) -> dict:
    """[복원]: 고른 버전을 복사해 새 버전(예: v1을 복원하면 v4)으로 올린다. 기존 버전은 지우지 않는다. 등록자·PM만(5.15절)."""
    from . import services as svc

    f, d = _file_in_doc(s, file_seq)
    _need_owner(s, user_seq, d)
    _need_upload(s, user_seq, d.pjt_seq, d.task_seq)
    if _gate_locked(s, d):
        raise Conflict("심사 중에는 심사 보고서를 올릴 수 없습니다.")
    ver = s.scalars(select(DvFileVer).where(DvFileVer.file_seq == f.file_seq, DvFileVer.ver_no == int(ver_no))).first()
    if ver is None:
        raise NotFound("파일 버전을 찾을 수 없습니다.")
    data = _read_version(s, ver)
    r = svc.file_put(s, owner_kind=OWNER_DOC, owner_key=d.doc_seq, file_name=f.file_name, data=data, pjt_seq=d.pjt_seq, user_seq=user_seq,
                     file_seq=f.file_seq, content_type=ver.content_type, ver_memo=f"v{ver.ver_no} 복원", restored_from_ver=ver.ver_no)
    _audit(s, "산출물복원", d, {"file": f.file_name, "from_ver": ver.ver_no}, {"new_ver": r["ver_no"]})
    return r


def remove_file(s: Session, *, user_seq: int, file_seq: int, own_only: bool = False) -> dict:
    """파일 지우기(`is_deleted`만). 올린 사람·등록자·PM이 지운다(`own_only`면 올린 사람 본인만 — 04-18). 실적이 승인된 작업의 파일은 지울 수 없다."""
    from . import services as svc

    f, d = _file_in_doc(s, file_seq)
    v = Viewer(s, user_seq)
    mine = uploader_of(s, f) == user_seq
    if own_only:
        if not mine:
            raise Forbidden("내가 올린 파일만 삭제할 수 있습니다.")
    elif not (mine or v.is_owner(d)):
        raise Forbidden("파일을 올린 사람, 산출물 등록자, PM만 삭제할 수 있습니다.")
    if actual_approved(s.get(WbTask, d.task_seq) if d.task_seq else None):
        raise Conflict("실적이 승인된 작업의 파일은 지울 수 없습니다. 새 버전을 올리십시오.")
    if _gate_locked(s, d):
        raise Conflict("심사 중에는 심사 보고서를 고칠 수 없습니다.")
    return svc.file_remove(s, file_seq=f.file_seq, user_seq=user_seq)


# ---------------------------------------------------------------- 열기·내려받기 (7.13절, 8.2절)


def check_file_open(s: Session, user_seq: int, doc: DvDoc, *, via: str) -> None:
    """`file_get`이 산출물 파일에 더하는 행 조건: 협력업체는 자기 담당 작업의 산출물만 열고, 대외비 이상은 열람(`PREVIEW`)만 한다(8.2절)."""
    v = Viewer(s, user_seq)
    if not v.partner_only(doc.pjt_seq):
        return
    if doc.task_seq not in v.assigned:
        raise Forbidden("협력업체는 자기 담당 작업의 산출물만 열 수 있습니다.")
    if grade_level(doc.sec_grade, session=s) >= 3 and via != "PREVIEW":
        raise Forbidden("협력업체는 대외비 이상 산출물을 내려받을 수 없고 열람만 할 수 있습니다.")


def download(s: Session, *, user_seq: int, file_seq: int, ver_no: int | None = None, via: str = "SINGLE", reason: str | None = None) -> dict:
    """내려받기·열람. 권한 검사와 SHA-256 대조, 기록(`dv_download_log`)은 `file_get`이 한다. 접속 주소는 실행 문맥에서 읽는다."""
    from . import services as svc

    if via not in VIA:
        raise Invalid("내려받기 방식이 맞지 않습니다.")
    f, _d = _file_in_doc(s, file_seq)
    return svc.file_get(s, file_seq=f.file_seq, user_seq=user_seq, ver_no=ver_no, via=via, reason=reason, client_ip=ctxmod.current().client_ip)


def bulk_download(s: Session, *, user_seq: int, doc_seqs: list[int], reason: str | None = None) -> dict:
    """[일괄 다운로드]: 고른 산출물의 파일 최신 버전을 압축 한 개로(5.12절). 통제기술 행은 빼고 알린다. 대외비 이상 행이 있으면 사유가 필요하다(409 `reason_required`).
    파일 수·합계 크기는 설정 `dv.bulk_max_cnt`·`dv.bulk_max_gb`를 넘으면 막는다. 파일마다 내려받기 기록을 남긴다(`via` `BULK`).

    출력: `{"file_name", "data"(zip 바이트), "file_count", "skipped_controlled"(뺀 통제기술 글 수), "total_bytes"}`."""
    from . import services as svc

    ids = list(dict.fromkeys(int(x) for x in doc_seqs if x not in (None, "")))
    if not ids:
        raise Invalid("내려받을 산출물을 고르십시오.")
    docs = [doc_of(s, i) for i in ids]
    v = Viewer(s, user_seq)
    for d in docs:
        if not v.open_ok(d.pjt_seq) or (v.partner_only(d.pjt_seq)):
            raise Forbidden("파일을 열 권한이 없는 산출물이 들어 있습니다.")
    skipped = [d for d in docs if grade_level(d.sec_grade, session=s) >= 4]
    docs = [d for d in docs if d not in skipped]
    kind_cd = _c(s, "4032", OWNER_DOC)
    files = []
    for d in docs:
        for f in s.scalars(select(DvFile).where(DvFile.owner_kind_cd == kind_cd, DvFile.owner_key == str(d.doc_seq), DvFile.is_deleted == False)  # noqa: E712
                           .order_by(DvFile.file_seq)):
            ver = s.scalars(select(DvFileVer).where(DvFileVer.file_seq == f.file_seq, DvFileVer.ver_no == f.cur_ver_no)).first()
            files.append((d, f, ver))
    if not files:
        raise Invalid("내려받을 파일이 없습니다." + (f" 통제기술 산출물 {len(skipped)}건은 개별로 내려받으세요." if skipped else ""))
    max_cnt = int(config("dv.bulk_max_cnt", 200, session=s) or 200)
    max_gb = int(config("dv.bulk_max_gb", 2, session=s) or 2)
    total = sum(ver.size_bytes or 0 for _d, _f, ver in files)
    if len(files) > max_cnt:
        raise Conflict(f"일괄 다운로드는 {max_cnt}건까지 할 수 있습니다(선택한 파일 {len(files)}건).", code="bulk_limit")
    if total > max_gb * 1024**3:
        raise Conflict(f"일괄 다운로드는 합계 {max_gb}GB까지 할 수 있습니다.", code="bulk_limit")
    secret = any(grade_level(d.sec_grade, session=s) >= 3 for d, _f, _v in files)
    why = (reason or "").strip()
    if secret and not why:
        raise Conflict("대외비 이상 산출물이 들어 있습니다. 다운로드 사유를 넣으십시오.", code="reason_required")
    buf = io.BytesIO()
    seen: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d, f, _ver in files:
            got = svc.file_get(s, file_seq=f.file_seq, user_seq=user_seq, via="BULK", reason=why or None, client_ip=ctxmod.current().client_ip)
            name = f"{d.doc_seq}_{got['file_name']}"
            n = 1
            while name in seen:
                n += 1
                name = f"{d.doc_seq}_{n}_{got['file_name']}"
            seen.add(name)
            z.writestr(name, got["data"])
    return {"file_name": "산출물.zip", "data": buf.getvalue(), "file_count": len(files), "skipped_controlled": len(skipped), "total_bytes": total}


# ---------------------------------------------------------------- 통제기술 열람 지정 (5.14절, 8.2절)


def set_acl(s: Session, *, user_seq: int, doc_seq: int, add: list[int] | None = None, remove: list[int] | None = None) -> dict:
    """열람 지정 추가·해제. 등급이 통제기술인 글만, 등록자·PM만. 등록자와 PM은 늘 포함이라 행을 두지 않는다."""
    d = doc_of(s, doc_seq)
    _need_owner(s, user_seq, d)
    if grade_level(d.sec_grade, session=s) < 4:
        raise Conflict("등급이 통제기술인 산출물만 열람을 지정할 수 있습니다.")
    protected = {d.created_by, q.project(s, d.pjt_seq).pm_user_seq}
    now = clock.now()
    added, removed = [], []
    for u in dict.fromkeys(add or []):
        if u in protected or s.get(DvAcl, (d.doc_seq, u)) is not None:
            continue
        s.add(DvAcl(doc_seq=d.doc_seq, user_seq=u, granted_by=user_seq, granted_at=now))
        added.append(u)
    for u in dict.fromkeys(remove or []):
        a = s.get(DvAcl, (d.doc_seq, u))
        if a is not None:
            s.delete(a)
            removed.append(u)
    s.flush()
    if added or removed:
        _audit(s, "산출물열람지정", d, {"removed": removed}, {"added": added})
    return {"doc_seq": d.doc_seq, "added": added, "removed": removed}


def acl_rows(s: Session, doc: DvDoc) -> list[dict]:
    """열람 지정 표: 등록자·PM(늘 포함)과 지정한 사람."""
    from ..sy.models import SyUser

    p = q.project(s, doc.pjt_seq)
    fixed = [u for u in dict.fromkeys([doc.created_by, p.pm_user_seq]) if u]
    rows = [{"user_seq": u, "is_fixed": True} for u in fixed]
    for a in s.scalars(select(DvAcl).where(DvAcl.doc_seq == doc.doc_seq).order_by(DvAcl.granted_at, DvAcl.user_seq)):
        if a.user_seq not in fixed:
            rows.append({"user_seq": a.user_seq, "is_fixed": False, "granted_at": a.granted_at})
    users = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_([r["user_seq"] for r in rows] or [-1])))}
    for r in rows:
        u = users.get(r["user_seq"])
        r["user_no"], r["user_nm"] = (u.login_id, u.user_name) if u else (None, None)
    return rows


# ---------------------------------------------------------------- 평가 (4.5절, 7.9절)


def can_evaluate(s: Session, user_seq: int, doc: DvDoc) -> bool:
    """평가자: PM, PMO, 점검자, 그 작업의 승인자(8.3절)."""
    if q.roles_of(s, user_seq, doc.pjt_seq) & {"PM", "PMO"}:
        return True
    if doc.task_seq is not None:
        t = s.get(WbTask, doc.task_seq)
        if t is not None and t.approver_user_seq == user_seq:
            return True
    from . import gate as G

    p = s.get(PjProject, doc.pjt_seq)
    return any(user_seq in {G.checker_of(s, g, p), G.approver_of(s, g, p)} for g in G.gates_of(s, doc.pjt_seq))


def evaluate(s: Session, *, doc_seq: int, eval_cd: str, evaluator_user_seq: int, opinion: str | None = None) -> dict:
    """산출물 평가 처리(9.2절 `deliv_evaluate`). 평가 대상 종류만. `적합`·`보완필요`·`부적합` 중에서 고른다. `보완필요`·`부적합`이면 등록자에게 알림 `DV-02`.

    출력: `{"doc_seq", "eval_cd", "saved": True, "notified": 알림을 넣은 사람 수}`. 평가 대상이 아니면 `Invalid`, 평가자가 아니면 `Forbidden`."""
    d = doc_of(s, doc_seq)
    kind = s.get(DvKind, d.kind_seq)
    if kind is None or not kind.need_eval:
        raise Invalid("평가 대상이 아닌 산출물 종류입니다.")
    ev = q.cd(s, "4031", eval_cd)
    if ev is None or code_name(ev, session=s) == EVAL_WAIT:
        raise Invalid("평가는 적합·보완필요·부적합 중에서 고르십시오.")
    if evaluator_user_seq is None or not can_evaluate(s, evaluator_user_seq, d):
        raise Forbidden("산출물은 PM, PMO, 점검자, 그 작업의 승인자만 평가할 수 있습니다.")
    now = clock.now()
    text = (opinion or "").strip()
    d.eval_cd, d.eval_opinion, d.eval_by, d.eval_at = ev, (text[:1000] or None), evaluator_user_seq, now
    s.flush()
    name = code_name(ev, session=s)
    notified = 0
    if name in (EVAL_FIX, EVAL_BAD) and d.created_by:
        p = q.project(s, d.pjt_seq)
        params = {**q.pjt_params(p), "title": d.title, "eval_name": name, "opinion": d.eval_opinion or "", "doc_seq": d.doc_seq}
        notified = len(nt_put("DV-02", [d.created_by], {"pjt_seq": d.pjt_seq, "ref_table": "dv_doc", "ref_seq": d.doc_seq}, params,
                              f"{d.doc_seq}:{clock.now_ms():%Y%m%d%H%M%S%f}", session=s))
    return {"doc_seq": d.doc_seq, "eval_cd": ev, "saved": True, "notified": notified}


# ---------------------------------------------------------------- 댓글 알림 DV-01 (5.14절 규칙 4)


def notify_comment(s: Session, *, doc: DvDoc, comment_seq: int, user_seq: int | None) -> int:
    """댓글을 달면 산출물 등록자에게 알림 `DV-01`(본인 댓글은 뺀다). 넣은 알림 수."""
    if not doc.created_by or doc.created_by == user_seq:
        return 0
    p = q.project(s, doc.pjt_seq)
    params = {**q.pjt_params(p), "title": doc.title, "user_name": q.user_name(s, user_seq) or "", "doc_seq": doc.doc_seq}
    return len(nt_put("DV-01", [doc.created_by], {"pjt_seq": doc.pjt_seq, "ref_table": "dv_doc", "ref_seq": doc.doc_seq}, params, str(comment_seq), session=s))


# ---------------------------------------------------------------- 필수 산출물 판정 (7.9절)


def _worst(names: list[str]) -> str:
    return max(names, key=lambda n: EVAL_RANK.get(n, 1))


def required_check(s: Session, *, task_seqs: list[int]) -> dict[int, dict]:
    """`services.deliv_required_check`의 본문(7.9절). 입력한 작업 가운데 02에 있는 작업마다 한 줄. 출력 키는 `services`의 독스트링 참고."""
    ids = list(dict.fromkeys(t for t in task_seqs if t is not None))
    if not ids:
        return {}
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_(ids)))}
    flags = required_flags(s)
    kinds = {k.kind_seq: k for k in s.scalars(select(DvKind))}
    docs: dict[int, list[DvDoc]] = defaultdict(list)
    for d in s.scalars(select(DvDoc).where(DvDoc.task_seq.in_(ids), DvDoc.is_deleted == False).order_by(DvDoc.doc_seq)):  # noqa: E712
        docs[d.task_seq].append(d)
    keys = [str(d.doc_seq) for ds in docs.values() for d in ds]
    top_ver = {}
    if keys:
        top_ver = {r[0]: r[1] for r in s.execute(
            select(DvFile.owner_key, func.max(DvFile.cur_ver_no)).where(DvFile.owner_kind_cd == _c(s, "4032", OWNER_DOC), DvFile.owner_key.in_(keys),
                                                                        DvFile.is_deleted == False).group_by(DvFile.owner_key)).all()}  # noqa: E712
    out: dict[int, dict] = {}
    for seq in ids:
        t = tasks.get(seq)
        if t is None:
            continue
        ds = docs.get(seq, [])
        with_files = [d for d in ds if d.file_cnt > 0]
        match = [d for d in with_files if t.deliv_kind_seq is None or d.kind_seq == t.deliv_kind_seq]
        pool = match or with_files or ds
        latest = max(pool, key=lambda d: (d.last_ver_at or d.created_at or datetime.min, d.doc_seq)) if pool else None
        if not match:
            rep = "파일없음"
        else:
            evs = [(code_name(d.eval_cd, session=s) if d.eval_cd else EVAL_WAIT) for d in match if kinds.get(d.kind_seq) is not None and kinds[d.kind_seq].need_eval]
            rep = _worst(evs) if evs else "—"
        kind = kinds.get(t.deliv_kind_seq) if t.deliv_kind_seq else None
        ver = top_ver.get(str(latest.doc_seq)) if latest is not None else None
        out[seq] = {
            "is_required": t.task_flag_cd in flags, "kind_seq": t.deliv_kind_seq, "kind_name": kind.kind_name if kind else "미지정",
            "registered": bool(match), "doc_count": len(ds), "latest_doc_seq": latest.doc_seq if latest else None,
            "latest_ver": f"v{ver}" if ver else None, "eval": rep,
        }
    return out
