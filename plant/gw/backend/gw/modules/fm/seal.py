"""직인 처리 (그룹웨어 02 7.10절, 6.4절, 8.2·8.4절, 9.2절 "직인" 두 처리). `fm/services.py`가 다시 내보낸다.

세션 규약은 `fm/services.py`와 같다(키워드 인자 `session=`, 커밋하지 않는다). `user`는 `user_seq`(int) 또는 로그인한 사람(`Principal`).

## 03(인쇄)이 부르는 처리

- `seal_can_use(form_seq, user_seq)` → bool. 양식에 직인이 있고, 직인이 사용·유효 기간 안이고, 그 사람이 허용 대상(유효한 `fm_seal_grant`:
  권한그룹이면 `in_group`, 사원이면 사번)이고, 계정이 로그인 가능하면 참. 03의 `인쇄` 창이 ☐직인 넣기를 보일지 정한다.
- `seal_stamp(doc_id, doc_no, form_seq, user_seq, pdf, reason, client_ip)` → `{ok: True, use_no, pdf}` / `{ok: False, reason}`.
  `pdf`는 03이 만든 직인 없는 출력 PDF(bytes). 완료 문서만(`ap_doc_brief`로 다시 확인). 직인 이미지는 서버 안에서만 꺼내(`attach_bytes`)
  PDF에만 합성하고 이미지를 내보내는 길은 없다. 결과(출력·거부)는 `fm_seal_use_log`에 한 줄 남는다. 직인을 걸지 않은 양식이면
  기록할 직인이 없어(`seal_seq`가 필수) 기록 없이 `{ok: False}`만 돌려준다.

## 02-02 화면과 시험이 부르는 처리

`seal_save`·`seal_set_use`·`seal_stage_image`·`seal_replace_image`·`seal_grant_add`·`seal_grant_update`·`seal_grant_revoke`·
`seal_set_forms`. 이미지 바꾸기·허용 대상 바꾸기·사용 여부 바꾸기·새 직인은 기능 권한 `FM.SEAL.MANAGE`(2단계 인증을 마친 세션)가 있어야 하고
`FM-SEAL-CHANGE`를 보안감사·결재관리자에게 보낸다(5.2절 규칙 ②, 7.12절). 직인 이미지를 내려받거나 화면으로 보는 처리는 만들지 않는다.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..al.hooks import call_ap
from ..al.notify import _notify
from ..al.util import admin_recipients, uid_of
from ..og.services import emp_get, emp_label, emp_of_user, user_of_emp
from ..sy.attach_services import attach_bytes, attach_list, attach_put
from ..sy.models import SyAttachGroup, SyUser
from ..sy.services import code, code_name, env_bool, has_func, in_group, next_no, user_can_login
from . import seal_image
from .models import FmForm, FmSeal, FmSealGrant, FmSealUseLog

SEAL_CD_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,19}$")
POSITIONS = ("문서끝", "결재란옆")
KIND_GROUP, KIND_EMP = "권한그룹", "사원"
RESULT_OUT, RESULT_DENY = "출력", "거부"
IMAGE_PURPOSE = "직인"


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 읽기·판정


def _today() -> date:
    return clock.today()


def _active_grants(s: Session, seal_seq: int, today: date) -> list[FmSealGrant]:
    q = select(FmSealGrant).where(FmSealGrant.seal_seq == seal_seq, FmSealGrant.revoked_at.is_(None)).order_by(FmSealGrant.grant_seq)
    return [g for g in s.scalars(q) if g.valid_to is None or g.valid_to >= today]


def _in_validity(seal: FmSeal, today: date) -> bool:
    return seal.valid_from <= today and (seal.valid_to is None or today <= seal.valid_to)


def _usable(s: Session, form_seq: int, user_seq: int) -> tuple[FmSeal | None, str | None]:
    """`(직인, None)` 또는 `(직인 또는 None, 쓸 수 없는 이유)`. 7.10절 `seal_can_use`의 판정."""
    form = s.get(FmForm, form_seq) if isinstance(form_seq, int) and not isinstance(form_seq, bool) else None
    if form is None:
        return None, "양식을 찾을 수 없습니다."
    seal = s.get(FmSeal, form.seal_seq) if form.seal_seq else None
    if seal is None:
        return None, "이 양식에는 직인이 없습니다."
    today = _today()
    if not seal.use_yn:
        return seal, "직인이 사용 중지 상태입니다."
    if not _in_validity(seal, today):
        return seal, "직인의 유효 기간이 아닙니다."
    user = s.get(SyUser, user_seq) if user_seq else None
    if user is None or not user_can_login(s, user):
        return seal, "쓸 수 없는 계정입니다."
    emp_no = emp_of_user(user_seq, session=s)
    for g in _active_grants(s, seal.seal_seq, today):
        if g.grant_kind == code("2517", KIND_GROUP, session=s):
            if g.group_cd and in_group(user_seq, g.group_cd, session=s):
                return seal, None
        elif g.emp_no and g.emp_no == emp_no:
            return seal, None
    return seal, "직인 사용 허용 대상이 아닙니다."


def seal_can_use(form_seq: int, user_seq: int, *, session: Session | None = None) -> bool:
    """7.10절. 03 `인쇄` 창의 ☐직인 넣기를 보일지."""
    return _usable(_s(session), form_seq, user_seq)[1] is None


# ================================================================ seal_stamp


def _log(s: Session, seal: FmSeal, *, doc_id: str, doc_no: str | None, form_seq: int, user_seq: int, reason: str | None, result: str,
         deny: str | None = None, use_no: str | None = None, output_hash: str | None = None, ip: str | None) -> FmSealUseLog:
    row = FmSealUseLog(use_no=use_no, used_at=clock.now(), seal_seq=seal.seal_seq, image_hash=seal.image_hash, doc_id=str(doc_id)[:50],
                       doc_no=(doc_no or None) and str(doc_no)[:30], form_seq=form_seq, user_seq=user_seq,
                       reason=(reason or None) and str(reason).strip()[:200], result=code("2518", result, session=s),
                       deny_reason=deny, output_hash=output_hash, client_ip=(ip or "-")[:45])
    s.add(row)
    s.flush()
    return row


def seal_stamp(doc_id: str, doc_no: str | None, form_seq: int, user_seq: int, pdf: bytes, reason: str | None, client_ip: str | None,
               *, session: Session | None = None) -> dict:
    """7.10절. 03이 완료 문서의 출력 PDF(직인 없음)를 넘기면 직인과 사용번호를 얹은 PDF를 돌려준다. 거부는 `{ok: False, reason}`."""
    s = _s(session)
    seal, why = _usable(s, form_seq, user_seq)
    if seal is None:  # 기록할 직인이 없다
        return {"ok": False, "reason": why}

    def deny(msg: str) -> dict:
        _log(s, seal, doc_id=doc_id, doc_no=doc_no, form_seq=form_seq, user_seq=user_seq, reason=reason, result=RESULT_DENY, deny=msg,
             ip=client_ip)
        return {"ok": False, "reason": msg}

    if why:
        return deny(why)
    brief = call_ap("ap_doc_brief", doc_id)
    if not brief:
        return deny("결재 문서를 확인할 수 없습니다.")
    if brief.get("status") != "완료":
        return deny("완료 문서가 아닙니다. 직인은 완료된 문서에만 넣을 수 있습니다.")
    if brief.get("form_seq") is not None and brief["form_seq"] != form_seq:
        return deny("문서의 양식과 맞지 않습니다.")
    if env_bool("fm.seal_reason_required", True, session=s) and not (reason or "").strip():
        return deny("직인 사용 사유를 적어야 합니다.")
    if reason and len(reason.strip()) > 200:
        return deny("직인 사용 사유는 200자까지입니다.")
    try:
        png = attach_bytes(seal.attach_group_seq, seal.image_serl, IMAGE_PURPOSE, {"ref": str(doc_id), "client_ip": client_ip or "-"},
                           session=s)
    except Exception:  # 저장소에서 이미지를 읽지 못함
        return deny("직인 이미지를 읽을 수 없습니다. 결재관리자에게 알려 주십시오.")
    use_no = next_no("FM_SEAL_USE", _today(), session=s)
    emp_no = emp_of_user(user_seq, session=s) or str(user_seq)
    try:
        out = seal_image.stamp_pdf(pdf, png, width_mm=float(seal.width_mm), height_mm=float(seal.height_mm), position=seal.position,
                                   caption=seal_image.caption_text(use_no, clock.now(), emp_no))
    except Invalid as e:  # 번호를 받은 뒤 실패하면 번호는 비어 남는다(번호는 채우지 않고 건너뛴 기록이 된다)
        return deny(e.message)
    _log(s, seal, doc_id=doc_id, doc_no=doc_no, form_seq=form_seq, user_seq=user_seq, reason=reason, result=RESULT_OUT, use_no=use_no,
         output_hash=hashlib.sha256(out).hexdigest(), ip=client_ip)
    return {"ok": True, "use_no": use_no, "pdf": out}


# ================================================================ 저장·바꾸기 (5.2절)


def _need_manage(s: Session, user: Any, what: str) -> None:
    if not has_func(user, "FM.SEAL.MANAGE", session=s):
        raise Forbidden(f"{what}은(는) 기능 권한 FM.SEAL.MANAGE와 2단계 인증을 마친 세션이 필요합니다.")


def _who_label(s: Session, user: Any) -> str:
    uid = uid_of(user)
    emp = emp_of_user(uid, session=s) if uid else None
    if emp:
        return emp_label(emp, "short", session=s)
    u = s.get(SyUser, uid) if uid else None
    return u.user_id if u else "시스템"


def _changed(s: Session, seal: FmSeal, what: str, user: Any, reason: str | None) -> None:
    """`FM-SEAL-CHANGE`를 보안감사·결재관리자에게(7.12절). 사건마다 한 장이라 중복 키는 무작위다."""
    _notify("FM-SEAL-CHANGE", admin_recipients(s, audit=True), {"ref_table": "fm_seal", "ref_key": str(seal.seal_seq)},
            {"seal": seal.seal_name, "what": what, "by_name": _who_label(s, user), "reason": (reason or "-")},
            dedup_key=f"seal:{seal.seal_seq}:{uuid.uuid4().hex}", session=s)


def _must(s: Session, seal_seq: int) -> FmSeal:
    seal = s.get(FmSeal, seal_seq) if seal_seq else None
    if seal is None:
        raise NotFound("직인을 찾을 수 없습니다.")
    return seal


def _image_row(s: Session, group_seq: int, serl: int) -> dict | None:
    return next((r for r in attach_list(group_seq, session=s) if r["serl"] == serl), None)


def _dec(v: Any, label: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise Invalid(f"{label}은(는) 숫자여야 합니다.") from None
    if d <= 0 or d > 100:
        raise Invalid(f"{label}은(는) 0보다 크고 100mm 이하여야 합니다.")
    return d.quantize(Decimal("0.1"))


def _check_custodian(s: Session, emp_no: str) -> None:
    e = emp_get(emp_no, session=s)
    if e is None or e["is_external"] or e["work_status"] != "재직":
        raise Invalid("관리 담당은 재직 중인 내부 사원이어야 합니다.")


def seal_stage_image(file_name: str, data: bytes, *, user: Any, session: Session | None = None) -> dict:
    """새 직인의 이미지를 먼저 올려 둔다(직인 행은 이미지가 있어야 만들어진다). `{attach_group_seq, image_serl, image_hash}`.
    묶음은 등급 `대외비`, 원천 `fm_seal`이고 [저장]이 직인을 만들 때 이 묶음과 순번을 받아 간다."""
    s = _s(session)
    _need_manage(s, user, "직인 이미지 올리기")
    seal_image.check_seal_png(data, file_name)
    gseq, serls = attach_put(None, [{"file_name": file_name, "data": data}], "대외비", "자사", "02", "fm_seal", None, session=s)
    row = _image_row(s, gseq, serls[0])
    return {"attach_group_seq": gseq, "image_serl": serls[0], "image_hash": row["file_hash"]}


def _claim_staged(s: Session, group_seq: Any, serl: Any) -> tuple[int, int, str]:
    """[저장]이 받은 묶음·순번이 `seal_stage_image`가 올려 둔, 아직 아무 직인도 쓰지 않는 것인지 확인한다(요청 값을 믿지 않는다)."""
    try:
        group_seq, serl = int(group_seq), int(serl)
    except (TypeError, ValueError):
        raise Invalid("직인 이미지를 먼저 올리십시오([이미지 바꾸기]).") from None
    g = s.get(SyAttachGroup, group_seq)
    if g is None or g.owner_doc != "02" or g.src_table != "fm_seal" or g.src_seq is not None:
        raise Invalid("올려 둔 직인 이미지를 찾을 수 없습니다. 다시 올리십시오.")
    if s.scalars(select(FmSeal.seal_seq).where(FmSeal.attach_group_seq == group_seq)).first() is not None:
        raise Conflict("이 이미지는 이미 다른 직인이 쓰고 있습니다.")
    row = _image_row(s, group_seq, serl)
    if row is None:
        raise Invalid("올려 둔 직인 이미지를 찾을 수 없습니다. 다시 올리십시오.")
    return group_seq, serl, row["file_hash"]


def _common(s: Session, d: dict, cur: FmSeal | None) -> dict:
    """새 직인·고치기가 같이 보는 칸의 검사. 돌려주는 값은 행에 넣을 칸."""
    def pick(k, default=None):
        return d[k] if k in d else default

    name = (pick("seal_name", cur.seal_name if cur else None) or "").strip()
    if not name or len(name) > 50:
        raise Invalid("직인 이름은 1~50자입니다.")
    pos = pick("position", cur.position if cur else None)
    if pos not in POSITIONS:
        raise Invalid("찍는 자리는 문서 끝 오른쪽(문서끝)·결재란 옆(결재란옆)입니다.")
    vf = pick("valid_from", cur.valid_from if cur else None)
    if not isinstance(vf, date):
        raise Invalid("유효 시작일을 정하십시오.")
    vt = pick("valid_to", cur.valid_to if cur else None)
    if vt is not None and vt < vf:
        raise Invalid("유효 종료일은 유효 시작일보다 빠를 수 없습니다.")
    emp_no = pick("custodian_emp_no", cur.custodian_emp_no if cur else None)
    if not emp_no:
        raise Invalid("관리 담당을 정하십시오.")
    if cur is None or emp_no != cur.custodian_emp_no:
        _check_custodian(s, emp_no)
    remark = pick("remark", cur.remark if cur else None)
    if remark and len(remark) > 200:
        raise Invalid("비고는 200자까지입니다.")
    return dict(seal_name=name, width_mm=_dec(pick("width_mm", cur.width_mm if cur else None), "가로 크기"),
                height_mm=_dec(pick("height_mm", cur.height_mm if cur else None), "세로 크기"), position=pos, valid_from=vf,
                valid_to=vt, custodian_emp_no=emp_no, remark=remark or None)


def seal_save(data: dict, *, user: Any, seal_seq: int | None = None, session: Session | None = None) -> FmSeal:
    """직인 만들기(`seal_seq` 없음)·고치기. 만들 때는 `seal_cd`와 `seal_stage_image`가 올려 둔 `attach_group_seq`·`image_serl`이 필요하고
    기능 권한 `FM.SEAL.MANAGE`가 있어야 한다. 고칠 때 이미지는 바뀌지 않는다(`seal_replace_image`). 사용 여부(`use_yn`)를 바꾸려면
    `FM.SEAL.MANAGE`가 있어야 하고 `FM-SEAL-CHANGE`가 간다."""
    s = _s(session)
    d = dict(data)
    if seal_seq is None:
        _need_manage(s, user, "직인 만들기")
        cd = (d.get("seal_cd") or "").strip()
        if not SEAL_CD_RE.match(cd):
            raise Invalid("직인코드는 영문 대문자로 시작하는 영문 대문자·숫자·_ 2~20자입니다.")
        if s.scalars(select(FmSeal.seal_seq).where(FmSeal.seal_cd == cd)).first() is not None:
            raise Conflict(f"직인코드 '{cd}'은(는) 이미 있습니다.")
        vals = _common(s, d, None)
        gseq, serl, h = _claim_staged(s, d.get("attach_group_seq"), d.get("image_serl"))
        seal = FmSeal(seal_cd=cd, attach_group_seq=gseq, image_serl=serl, image_hash=h, use_yn=bool(d.get("use_yn", True)), **vals)
        s.add(seal)
        s.flush()
        _changed(s, seal, "직인 등록(이미지)", user, d.get("reason") or "새 직인")
        return seal
    seal = _must(s, seal_seq)
    if "seal_cd" in d and d["seal_cd"] != seal.seal_cd:
        raise Conflict("직인코드는 저장 뒤 바꿀 수 없습니다.")
    vals = _common(s, d, seal)
    want = bool(d["use_yn"]) if "use_yn" in d else bool(seal.use_yn)
    if want != bool(seal.use_yn):
        _need_manage(s, user, "직인 사용 여부 바꾸기")
    for k, v in vals.items():
        setattr(seal, k, v)
    s.flush()
    if want != bool(seal.use_yn):
        seal.use_yn = want
        s.flush()
        _changed(s, seal, "사용 중지" if not want else "다시 사용", user, d.get("reason"))
    return seal


def seal_set_use(seal_seq: int, use: bool, reason: str | None, *, user: Any, session: Session | None = None) -> FmSeal:
    """[사용 중지] 버튼(5.2절)과 다시 사용. 사유는 필수."""
    s = _s(session)
    _need_manage(s, user, "직인 사용 중지")
    seal = _must(s, seal_seq)
    if not (reason or "").strip():
        raise Invalid("사유를 적으십시오.")
    if bool(use) == bool(seal.use_yn):
        raise Conflict("이미 " + ("사용 중인 직인입니다." if use else "사용 중지된 직인입니다."))
    seal.use_yn = bool(use)
    s.flush()
    _changed(s, seal, "다시 사용" if use else "사용 중지", user, reason.strip())
    return seal


def seal_replace_image(seal_seq: int, file_name: str, data: bytes, reason: str, *, user: Any, session: Session | None = None) -> FmSeal:
    """[이미지 바꾸기]: 같은 첨부 묶음에 새 파일을 올리고 `image_serl`·`image_hash`를 바꾼다. 옛 파일은 지우지 않는다(옛 사용 기록의
    이미지 해시로 어느 이미지가 찍혔는지 가리기 위해서다, 7.10절)."""
    s = _s(session)
    _need_manage(s, user, "직인 이미지 바꾸기")
    seal = _must(s, seal_seq)
    if not (reason or "").strip():
        raise Invalid("사유를 적으십시오.")
    seal_image.check_seal_png(data, file_name)
    if hashlib.sha256(data).hexdigest() == seal.image_hash:
        raise Invalid("지금 이미지와 같은 파일입니다.")
    _, serls = attach_put(seal.attach_group_seq, [{"file_name": file_name, "data": data}], "대외비", "자사", "02", "fm_seal", seal.seal_seq,
                          session=s)
    row = _image_row(s, seal.attach_group_seq, serls[0])
    seal.image_serl, seal.image_hash = serls[0], row["file_hash"]
    s.flush()
    _changed(s, seal, f"이미지 바꿈({row['file_hash'][:12]})", user, reason.strip())
    return seal


# ================================================================ 사용 허용 (5.2절 [사용 허용] 탭)


def _grant_target(s: Session, seal: FmSeal, kind: str, target: str) -> tuple[str | None, str | None]:
    if kind == KIND_GROUP:
        from ..sy.models import SyUserGroup

        if s.scalars(select(SyUserGroup.group_seq).where(SyUserGroup.group_cd == target)).first() is None:
            raise Invalid(f"권한그룹 '{target}'을(를) 찾을 수 없습니다.")
        return target, None
    if kind == KIND_EMP:
        if target == seal.custodian_emp_no:
            raise Invalid("관리 담당은 자기 자신을 허용 대상으로 넣을 수 없습니다. 다른 결재관리자가 넣어야 합니다.")
        e = emp_get(target, session=s)
        if e is None or e["is_external"] or e["work_status"] != "재직" or user_of_emp(target, session=s) is None:
            raise Invalid("허용 대상 사원은 계정이 있는 재직 중인 내부 사원이어야 합니다.")
        return None, target
    raise Invalid("구분은 권한그룹·사원입니다.")


def seal_grant_add(seal_seq: int, kind: str, target: str, valid_to: date | None, reason: str, *, user: Any,
                   session: Session | None = None) -> FmSealGrant:
    """허용 대상 더하기. `kind`는 `권한그룹`·`사원`, `target`은 그룹 코드·사번. 같은 대상의 유효한 허용이 이미 있으면 Conflict."""
    s = _s(session)
    _need_manage(s, user, "직인 사용 허용 바꾸기")
    seal = _must(s, seal_seq)
    if not (reason or "").strip():
        raise Invalid("사유를 적으십시오.")
    if len(reason.strip()) > 200:
        raise Invalid("사유는 200자까지입니다.")
    today = _today()
    if valid_to is not None and valid_to < today:
        raise Invalid("유효 종료일은 오늘 이후여야 합니다.")
    group_cd, emp_no = _grant_target(s, seal, kind, (target or "").strip())
    for g in _active_grants(s, seal.seal_seq, today):
        if (group_cd and g.group_cd == group_cd) or (emp_no and g.emp_no == emp_no):
            raise Conflict("같은 대상의 유효한 사용 허용이 이미 있습니다.")
    g = FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", kind, session=s), group_cd=group_cd, emp_no=emp_no, valid_to=valid_to,
                    reason=reason.strip(), granted_by=uid_of(user) or 0, granted_at=clock.now())
    s.add(g)
    s.flush()
    _changed(s, seal, f"사용 허용 추가({kind} {group_cd or emp_no})", user, reason.strip())
    return g


def _grant(s: Session, grant_seq: int) -> FmSealGrant:
    g = s.get(FmSealGrant, grant_seq) if grant_seq else None
    if g is None:
        raise NotFound("사용 허용을 찾을 수 없습니다.")
    return g


def seal_grant_update(grant_seq: int, valid_to: date | None, reason: str, *, user: Any, session: Session | None = None) -> FmSealGrant:
    """허용의 유효 종료일·사유 바꾸기(구분·대상은 바꿀 수 없다. 새로 더하고 회수한다). 회수된 허용은 고칠 수 없다."""
    s = _s(session)
    _need_manage(s, user, "직인 사용 허용 바꾸기")
    g = _grant(s, grant_seq)
    if g.revoked_at is not None:
        raise Conflict("회수된 사용 허용은 고칠 수 없습니다.")
    if not (reason or "").strip():
        raise Invalid("사유를 적으십시오.")
    if valid_to is not None and valid_to < _today():
        raise Invalid("유효 종료일은 오늘 이후여야 합니다.")
    if valid_to == g.valid_to and reason.strip() == g.reason:
        return g
    g.valid_to, g.reason = valid_to, reason.strip()[:200]
    s.flush()
    seal = _must(s, g.seal_seq)
    _changed(s, seal, f"사용 허용 바꿈({code_name(g.grant_kind, session=s)} {g.group_cd or g.emp_no})", user, reason.strip())
    return g


def seal_grant_revoke(grant_seq: int, reason: str, *, user: Any, session: Session | None = None) -> FmSealGrant:
    """[회수]: 회수자·회수일시·사유를 남긴다(행은 지우지 않는다)."""
    s = _s(session)
    _need_manage(s, user, "직인 사용 허용 회수")
    g = _grant(s, grant_seq)
    if g.revoked_at is not None:
        raise Conflict("이미 회수된 사용 허용입니다.")
    if not (reason or "").strip():
        raise Invalid("회수 사유를 적으십시오.")
    g.revoked_by, g.revoked_at, g.revoke_reason = uid_of(user), clock.now(), reason.strip()[:200]
    s.flush()
    seal = _must(s, g.seal_seq)
    _changed(s, seal, f"사용 허용 회수({code_name(g.grant_kind, session=s)} {g.group_cd or g.emp_no})", user, reason.strip())
    return g


# ================================================================ 찍는 양식 (5.2절 [찍는 양식] 탭)


def seal_set_forms(seal_seq: int, form_seqs: list[int], *, user: Any, session: Session | None = None) -> int:
    """이 직인을 찍을 일반 양식을 정한다(`fm_form.seal_seq`). 연동 양식은 고를 수 없고, 다른 직인이 걸린 양식은 먼저 풀어야 한다.
    바뀐 양식 수를 돌려준다."""
    from .services import form_save

    s = _s(session)
    seal = _must(s, seal_seq)
    uid = uid_of(user) or 0
    want = set(form_seqs)
    if want - {f.form_seq for f in s.scalars(select(FmForm))}:
        raise Invalid("없는 양식이 있습니다.")
    changed = 0
    for f in s.scalars(select(FmForm).order_by(FmForm.form_seq)):
        if f.form_seq in want:
            if f.seal_seq == seal.seal_seq:
                continue
            if code_name(f.form_kind, session=s) != "일반":
                raise Invalid(f"연동 양식 '{f.form_name}'에는 직인을 걸 수 없습니다(대외 출력은 ERP 출력물이 맡습니다).")
            if f.seal_seq:
                raise Conflict(f"양식 '{f.form_name}'에는 다른 직인이 걸려 있습니다. 그 직인에서 먼저 풀어 주십시오.")
            form_save({"seal_seq": seal.seal_seq}, user_seq=uid, form_seq=f.form_seq, session=s)
            changed += 1
        elif f.seal_seq == seal.seal_seq:
            f.seal_seq = None
            s.flush()
            changed += 1
    return changed
