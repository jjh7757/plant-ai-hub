"""02-02 직인관리 (그룹웨어 02 5.2절, 7.10절, 8.1·8.2·8.4절) — 왼쪽 직인 목록 + 오른쪽 탭 넷([직인]·[찍는 양식]·[사용 허용]·[사용 기록]).

- 버튼: 신규·조회·저장·엑셀(사용 기록 탭, 기능권한 `FM.SEAL.EXPORT`), [이미지 바꾸기]·[사용 중지], Jump [양식관리](02-01).
  5.2절 표에 없지만 [사용 허용] 탭의 [회수]와, 중지한 직인을 되살리는 [다시 사용]을 더했다(양식관리의 [사용 안 함]/[다시 사용]과 같은 짝).
- **이미지는 내려받거나 화면으로 보는 길이 없다**(7.10절, 사용자 지시). 머리의 `이미지` 칸은 "등록됨 · 해시 앞 12자"만 보이고, 5.2절의 "미리보기"(화면 보기)는
  만들지 않았다. 이미지 올리기는 화면 틀이 파일 칸을 갖지 않아 `fm/api.py`의 `POST /api/v1/gw/fm/seals[/{seal}]/image`로 하고, [이미지 바꾸기] 버튼은
  권한을 확인해 그 주소(`result.upload_url`)를 알려 준다. 새 직인은 이미지를 먼저 올려 두고(`seal_stage_image`) 그 묶음·순번을 새 행과 함께 저장한다.
- 이미지 바꾸기·허용 대상 바꾸기·사용 중지(다시 사용)·새 직인은 기능권한 `FM.SEAL.MANAGE`와 2단계 인증을 마친 세션이 있어야 하고(서버가 거절한다)
  `FM-SEAL-CHANGE`가 보안감사·결재관리자에게 간다. 관리 담당은 자기 자신을 허용 대상(사원)으로 넣을 수 없다(`seal.py`).
- 화면 권한: 결재관리자 읽고쓰기, 보안감사 읽기, 시스템관리자 안 보임(8.1절 화면 예외, seed가 넣었다).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.errors import FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Option, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...og.models import OgEmp
from ...og.services import emp_get, emp_label, emp_of_user
from ...sy.models import SyUser, SyUserGroup
from ...sy.services import code, has_func
from ..models import FmForm, FmSeal, FmSealGrant, FmSealUseLog
from .. import seal as seals
from ..seal_image import MAX_IMAGE_BYTES

LIMIT = 2000
POSITION_OPTIONS = [Option(value="문서끝", label="문서 끝 오른쪽"), Option(value="결재란옆", label="결재란 옆")]

SEAL_COLS = [
    F("seal_seq", "직인", "int", hidden=True),
    F("seal_cd", "직인코드", readonly=True, width=90),
    F("seal_name", "직인 이름", readonly=True, width=170),
    F("valid_text", "유효 기간", readonly=True, width=170),
    F("use_yn", "사용", "check", readonly=True, width=50),
    F("form_count", "찍는 양식 수", "int", readonly=True, width=80),
    F("grant_count", "허용 대상 수", "int", readonly=True, width=80),
    F("last_used_at", "마지막 사용일시", "datetime", readonly=True, width=140),
]
HEAD_FIELDS = [
    F("seal_seq", "직인", "int", hidden=True),
    F("seal_cd", "직인코드", required=True, key_edit=True),
    F("seal_name", "직인 이름", required=True),
    F("image_info", "이미지", readonly=True),
    F("width_mm", "크기 가로(mm)", "price", required=True),
    F("height_mm", "크기 세로(mm)", "price", required=True),
    F("position", "찍는 자리", "select", required=True, options=POSITION_OPTIONS, default="문서끝"),
    F("valid_from", "유효 시작일", "date", required=True, default="today"),
    F("valid_to", "유효 종료일", "date"),
    F("custodian_emp_seq", "관리 담당", "help", help="sy_emp", required=True),
    F("custodian_emp_no", "관리 담당 사번", readonly=True),
    F("custodian_emp_nm", "관리 담당 이름", readonly=True),
    F("use_yn", "사용", "check", readonly=True, default=True),
    F("remark", "비고"),
    F("attach_group_seq", "이미지 묶음", "int", hidden=True),
    F("image_serl", "이미지 순번", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
FORM_COLS = [
    F("form_seq", "양식", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("form_cd", "양식코드", readonly=True, width=120),
    F("form_name", "양식 이름", readonly=True, width=200),
    F("form_use", "사용", "check", readonly=True, width=50),
    F("other_seal", "다른 직인", readonly=True, width=170),
]
GRANT_COLS = [
    F("grant_seq", "허용", "int", hidden=True),
    F("grant_kind", "구분", "code", major="2517", required=True, key_edit=True, width=90),
    F("group_seq", "권한그룹", "help", help="sy_group", key_edit=True, width=110),
    F("group_cd", "권한그룹코드", readonly=True, width=110),
    F("group_nm", "권한그룹명", readonly=True, width=110),
    F("emp_seq", "사원", "help", help="sy_emp", key_edit=True, width=100),
    F("emp_no", "사번", readonly=True, width=90),
    F("emp_nm", "이름", readonly=True, width=90),
    F("valid_to", "유효 종료일", "date", width=100),
    F("reason", "사유", required=True, width=200),
    F("granted_by_nm", "부여자", readonly=True, width=90),
    F("granted_at", "부여일시", "datetime", readonly=True, width=140),
    F("revoked_by_nm", "회수자", readonly=True, width=90),
    F("revoked_at", "회수일시", "datetime", readonly=True, width=140),
    F("revoke_reason", "회수 사유", readonly=True, width=180),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
USE_COLS = [
    F("use_seq", "기록", "int", hidden=True),
    F("use_no", "사용번호", readonly=True, width=120),
    F("used_at", "사용일시", "datetime", readonly=True, width=140),
    F("user_label", "사용자", readonly=True, width=190),
    F("doc_id", "결재 문서 ID", readonly=True, width=130),
    F("form_name", "양식", readonly=True, width=130),
    F("doc_no", "문서번호", readonly=True, width=120),
    F("reason", "사유", readonly=True, width=180),
    F("result", "결과", "code", major="2518", readonly=True, width=60),
    F("deny_reason", "거부 사유", readonly=True, width=180),
    F("image_hash12", "이미지 해시(앞 12자)", readonly=True, width=120),
    F("output_hash12", "출력물 해시(앞 12자)", readonly=True, width=120),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("seal_nm", "직인", readonly=True, width=140),
]


@screen("02-02")
class SealScreen(Screen):
    module = "fm"
    name = "직인관리"
    kind = "입력"
    buttons = ["new", "query", "save", "excel"]
    layout = Layout(left=["seal"], left_width=520)
    cond = [
        F("use_filter", "사용 여부", "select", options=[Option(value="사용", label="사용"), Option(value="사용 안 함", label="사용 안 함")]),
        F("seal_name", "직인 이름"),
        F("used_from", "사용 기간 시작", "date", tab="t_uses"),
        F("used_to", "사용 기간 끝", "date", tab="t_uses"),
        F("user_emp_seq", "사용자", "help", help="sy_emp", tab="t_uses"),
        F("result", "결과", "code", major="2518", tab="t_uses"),
    ]
    head = Head(key=["seal_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="t_seal", label="직인", blocks=[], head_fields=[f.name for f in HEAD_FIELDS if not f.hidden]),
        Tab(id="t_forms", label="찍는 양식", blocks=["forms"]),
        Tab(id="t_grant", label="사용 허용", blocks=["grant"]),
        Tab(id="t_uses", label="사용 기록", blocks=["uses"]),
    ]
    sheets = [
        Sheet(id="seal", label="직인", key=["seal_seq"], columns=SEAL_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="forms", label="찍는 양식", key=["form_seq"], columns=FORM_COLS, row_add=False, row_delete=False),
        Sheet(id="grant", label="사용 허용", key=["grant_seq"], columns=GRANT_COLS, row_delete=False),
        Sheet(id="uses", label="사용 기록", key=["use_seq"], columns=USE_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="change_image", label="이미지 바꾸기", need="rw", scope="doc", action_cd="FM.SEAL.MANAGE",
               ask="새 이미지는 PNG(투명 배경, 2MB 이하)입니다. 이미지는 올리기만 되고 다시 내려받거나 볼 수 없습니다."),
        Action(id="stop", label="사용 중지", need="rw", scope="doc", action_cd="FM.SEAL.MANAGE",
               ask="이 직인을 사용 중지합니다. 중지하면 직인을 넣어 출력할 수 없습니다. 계속하시겠습니까?",
               params=[F("reason", "사유", required=True)]),
        Action(id="resume", label="다시 사용", need="rw", scope="doc", action_cd="FM.SEAL.MANAGE",
               params=[F("reason", "사유", required=True)]),
        Action(id="revoke", label="회수", need="rw", scope="rows", action_cd="FM.SEAL.MANAGE",
               ask="고른 사용 허용을 회수합니다(행은 남습니다). 계속하시겠습니까?",
               params=[F("revoke_reason", "회수 사유", required=True)]),
    ]
    jumps = [Jump(id="to_form", label="양식관리", target="02-01", **{"from": "head"})]

    # ------------------------------------------------------------ 조회
    @staticmethod
    def _who(s, user_seq) -> str | None:
        if not user_seq:
            return None
        emp = emp_of_user(user_seq, session=s)
        if emp:
            return emp_label(emp, "short", session=s)
        u = s.get(SyUser, user_seq)
        return u.user_id if u else None

    def _seal_rows(self, s, cond: dict) -> list[dict]:
        q = select(FmSeal).order_by(FmSeal.seal_cd)
        if cond.get("use_filter"):
            q = q.where(FmSeal.use_yn == (cond["use_filter"] == "사용"))
        if cond.get("seal_name"):
            q = q.where(FmSeal.seal_name.contains(cond["seal_name"].strip()))
        out = []
        for sl in s.scalars(q):
            last = s.scalar(select(func.max(FmSealUseLog.used_at)).where(FmSealUseLog.seal_seq == sl.seal_seq))
            out.append({"seal_seq": sl.seal_seq, "seal_cd": sl.seal_cd, "seal_name": sl.seal_name,
                        "valid_text": f"{sl.valid_from.isoformat()} ~ {sl.valid_to.isoformat() if sl.valid_to else ''}".rstrip(),
                        "use_yn": bool(sl.use_yn),
                        "form_count": s.scalar(select(func.count()).select_from(FmForm).where(FmForm.seal_seq == sl.seal_seq)) or 0,
                        "grant_count": len([g for g in seals._active_grants(s, sl.seal_seq, seals._today())]),
                        "last_used_at": last})
        return out

    def _head(self, s, sl: FmSeal) -> dict:
        e = emp_get(sl.custodian_emp_no, session=s)
        e_row = s.scalars(select(OgEmp).where(OgEmp.emp_no == sl.custodian_emp_no)).first()
        return {"seal_seq": sl.seal_seq, "seal_cd": sl.seal_cd, "seal_name": sl.seal_name,
                "image_info": f"등록됨 · 해시 {sl.image_hash[:12]} (내려받기·보기 없음)", "width_mm": sl.width_mm, "height_mm": sl.height_mm,
                "position": sl.position, "valid_from": sl.valid_from, "valid_to": sl.valid_to,
                "custodian_emp_seq": e_row.emp_seq if e_row else None, "custodian_emp_no": sl.custodian_emp_no,
                "custodian_emp_nm": e["name"] if e else None, "use_yn": bool(sl.use_yn), "remark": sl.remark,
                "attach_group_seq": None, "image_serl": None, "updated_at": sl.updated_at}

    def _form_rows(self, s, sl: FmSeal) -> list[dict]:
        seal_names = {x.seal_seq: x.seal_name for x in s.scalars(select(FmSeal))}
        rows = []
        for f in s.scalars(select(FmForm).where(FmForm.form_kind == code("2501", "일반", session=s)).order_by(FmForm.sort_order,
                                                                                                                 FmForm.form_seq)):
            other = f.seal_seq if f.seal_seq and f.seal_seq != sl.seal_seq else None
            rows.append({"form_seq": f.form_seq, "sel": f.seal_seq == sl.seal_seq, "form_cd": f.form_cd, "form_name": f.form_name,
                         "form_use": bool(f.use_yn), "other_seal": seal_names.get(other) if other else None})
        return rows

    def _grant_rows(self, s, sl: FmSeal) -> list[dict]:
        groups = {g.group_cd: g.group_name for g in s.scalars(select(SyUserGroup))}
        rows = []
        for g in s.scalars(select(FmSealGrant).where(FmSealGrant.seal_seq == sl.seal_seq).order_by(FmSealGrant.grant_seq.desc())):
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == g.emp_no)).first() if g.emp_no else None
            grp = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == g.group_cd)).first() if g.group_cd else None
            rows.append({"grant_seq": g.grant_seq, "grant_kind": g.grant_kind, "group_seq": grp.group_seq if grp else None,
                         "group_cd": g.group_cd, "group_nm": groups.get(g.group_cd), "emp_seq": e.emp_seq if e else None,
                         "emp_no": g.emp_no, "emp_nm": e.emp_name if e else None, "valid_to": g.valid_to, "reason": g.reason,
                         "granted_by_nm": self._who(s, g.granted_by), "granted_at": g.granted_at,
                         "revoked_by_nm": self._who(s, g.revoked_by), "revoked_at": g.revoked_at, "revoke_reason": g.revoke_reason,
                         "updated_at": g.updated_at})
        return rows

    def _use_rows(self, s, seal_seq: int | None, cond: dict) -> list[dict]:
        q = select(FmSealUseLog).order_by(FmSealUseLog.used_at.desc(), FmSealUseLog.use_seq.desc())
        if seal_seq is not None:
            q = q.where(FmSealUseLog.seal_seq == seal_seq)
        if cond.get("used_from"):
            q = q.where(FmSealUseLog.used_at >= datetime.combine(cond["used_from"], time.min))
        if cond.get("used_to"):
            q = q.where(FmSealUseLog.used_at < datetime.combine(cond["used_to"], time.min) + timedelta(days=1))
        if cond.get("user_emp_seq"):
            u = s.get(OgEmp, int(cond["user_emp_seq"]))
            seq = s.scalar(select(SyUser.user_seq).where(SyUser.emp_seq == u.emp_seq)) if u else None
            q = q.where(FmSealUseLog.user_seq == (seq or -1))
        if cond.get("result"):
            q = q.where(FmSealUseLog.result == cond["result"])
        names = {x.seal_seq: x.seal_name for x in s.scalars(select(FmSeal))}
        forms = {f.form_seq: f.form_name for f in s.scalars(select(FmForm))}
        rows = []
        for r in s.scalars(q.limit(LIMIT)):
            emp = emp_of_user(r.user_seq, session=s)
            rows.append({"use_seq": r.use_seq, "use_no": r.use_no, "used_at": r.used_at,
                         "user_label": emp_label(emp, "dept", session=s) if emp else self._who(s, r.user_seq), "doc_id": r.doc_id,
                         "form_name": forms.get(r.form_seq), "doc_no": r.doc_no, "reason": r.reason, "result": r.result,
                         "deny_reason": r.deny_reason, "image_hash12": r.image_hash[:12],
                         "output_hash12": r.output_hash[:12] if r.output_hash else None, "client_ip": r.client_ip,
                         "seal_nm": names.get(r.seal_seq)})
        return rows

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            sl = s.get(FmSeal, int(key["seal_seq"]))
            if sl is None:
                raise NotFound("직인을 찾을 수 없습니다. 다시 조회하십시오.")
            return {"head": self._head(s, sl),
                    "sheets": {"forms": {"rows": self._form_rows(s, sl)}, "grant": {"rows": self._grant_rows(s, sl)},
                               "uses": {"rows": self._use_rows(s, sl.seal_seq, cond)}}}
        return {"head": None, "sheets": {"seal": {"rows": self._seal_rows(s, cond)}, "forms": {"rows": []}, "grant": {"rows": []},
                                         "uses": {"rows": []}}}

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀은 사용 기록 탭만, 기능권한 `FM.SEAL.EXPORT`(보안감사)가 있어야 한다(5.2절, 8.2절)."""
        if not has_func(ctx.user, "FM.SEAL.EXPORT", session=ctx.session):
            raise Forbidden("직인 사용 기록 엑셀은 기능 권한 FM.SEAL.EXPORT가 필요합니다.")
        return {"head": None, "sheets": {"uses": {"rows": self._use_rows(ctx.session, None, cond)}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = ctx.errors()
        n, seal_seq = 0, None
        head = head or {}
        state = head.get("_state")
        try:
            if state == "A":
                emp = s.get(OgEmp, int(head["custodian_emp_seq"])) if head.get("custodian_emp_seq") else None
                data = {k: head.get(k) for k in ("seal_cd", "seal_name", "width_mm", "height_mm", "position", "valid_from", "valid_to",
                                                 "remark", "attach_group_seq", "image_serl")}
                data["custodian_emp_no"] = emp.emp_no if emp else None
                seal_seq = seals.seal_save(data, user=ctx.user, session=s).seal_seq
                n += 1
            elif head.get("seal_seq"):
                seal_seq = int(head["seal_seq"])
                sl = s.get(FmSeal, seal_seq)
                if sl is None:
                    raise NotFound("직인을 찾을 수 없습니다. 다시 조회하십시오.")
                check_updated_at(sl, head.get("updated_at"))
                emp = s.get(OgEmp, int(head["custodian_emp_seq"])) if head.get("custodian_emp_seq") else None
                data = {k: head.get(k) for k in ("seal_name", "width_mm", "height_mm", "position", "valid_from", "valid_to", "remark")}
                data["custodian_emp_no"] = emp.emp_no if emp else sl.custodian_emp_no
                before = (sl.seal_name, sl.width_mm, sl.height_mm, sl.position, sl.valid_from, sl.valid_to, sl.custodian_emp_no, sl.remark)
                seals.seal_save(data, user=ctx.user, seal_seq=seal_seq, session=s)
                n += int(before != (sl.seal_name, sl.width_mm, sl.height_mm, sl.position, sl.valid_from, sl.valid_to,
                                    sl.custodian_emp_no, sl.remark))
        except Invalid as e:
            errs.items.extend(_rowed(e, "head", None))
        errs.raise_if_any()
        forms = [r for r in sheets.get("forms", []) if r.get("_state") == "U"]
        grants = [r for r in sheets.get("grant", []) if r.get("_state") in ("A", "U")]
        if (forms or grants) and not seal_seq:
            raise Invalid("직인을 먼저 고르거나 저장하십시오.")
        if forms:
            sl = s.get(FmSeal, seal_seq)
            want = {f.form_seq for f in s.scalars(select(FmForm).where(FmForm.seal_seq == seal_seq))}
            for r in forms:
                (want.add if r.get("sel") else want.discard)(int(r["form_seq"]))
            try:
                n += seals.seal_set_forms(seal_seq, sorted(want), user=ctx.user, session=s)
            except Invalid as e:
                errs.items.extend(_rowed(e, "forms", None))
        for i, r in enumerate(sheets.get("grant", [])):
            st = r.get("_state")
            if st not in ("A", "U"):
                continue
            try:
                if st == "A":
                    kind = code_name(r.get("grant_kind"))
                    if kind == "권한그룹":
                        g = s.get(SyUserGroup, int(r["group_seq"])) if r.get("group_seq") else None
                        if g is None:
                            raise Invalid("대상 권한그룹을 고르십시오.", [_fe("group_seq", "대상 권한그룹을 고르십시오.")])
                        target = g.group_cd
                    else:
                        e = s.get(OgEmp, int(r["emp_seq"])) if r.get("emp_seq") else None
                        if e is None:
                            raise Invalid("대상 사원을 고르십시오.", [_fe("emp_seq", "대상 사원을 고르십시오.")])
                        target = e.emp_no
                    seals.seal_grant_add(seal_seq, kind, target, r.get("valid_to"), r.get("reason"), user=ctx.user, session=s)
                else:
                    g = s.get(FmSealGrant, int(r.get("grant_seq") or 0))
                    if g is None:
                        raise NotFound("사용 허용을 찾을 수 없습니다. 다시 조회하십시오.")
                    check_updated_at(g, r.get("updated_at"))
                    seals.seal_grant_update(g.grant_seq, r.get("valid_to"), r.get("reason"), user=ctx.user, session=s)
                n += 1
            except Invalid as e:
                errs.items.extend(_rowed(e, "grant", i))
        errs.raise_if_any()
        return {"key": {"seal_seq": seal_seq} if seal_seq else None, "message": f"저장했습니다({n}건)."}

    # ------------------------------------------------------------ 버튼
    def _doc_seal(self, ctx: ScreenContext, key: dict | None) -> FmSeal:
        sl = ctx.session.get(FmSeal, int((key or {}).get("seal_seq") or 0))
        if sl is None:
            raise Invalid("직인을 고르십시오.")
        return sl

    def action_change_image(self, ctx: ScreenContext, key, rows, params) -> dict:
        sl = self._doc_seal(ctx, key)
        return {"message": "이미지를 올릴 주소를 알려 드립니다. PNG(투명 배경, 2MB 이하)와 사유를 보내십시오.",
                "result": {"upload_url": f"/api/v1/gw/fm/seals/{sl.seal_seq}/image", "accept": "image/png", "max_bytes": MAX_IMAGE_BYTES,
                           "new_seal_upload_url": "/api/v1/gw/fm/seals/image"}}

    def action_stop(self, ctx: ScreenContext, key, rows, params) -> dict:
        sl = self._doc_seal(ctx, key)
        seals.seal_set_use(sl.seal_seq, False, params.get("reason"), user=ctx.user, session=ctx.session)
        return {"message": "직인을 사용 중지했습니다. 보안감사와 결재관리자에게 알렸습니다."}

    def action_resume(self, ctx: ScreenContext, key, rows, params) -> dict:
        sl = self._doc_seal(ctx, key)
        seals.seal_set_use(sl.seal_seq, True, params.get("reason"), user=ctx.user, session=ctx.session)
        return {"message": "직인을 다시 사용합니다. 보안감사와 결재관리자에게 알렸습니다."}

    def action_revoke(self, ctx: ScreenContext, key, rows, params) -> dict:
        if not rows:
            raise Invalid("회수할 사용 허용 행을 고르십시오.")
        n = 0
        for r in rows:
            seals.seal_grant_revoke(int(r.get("grant_seq") or 0), params.get("revoke_reason"), user=ctx.user, session=ctx.session)
            n += 1
        return {"message": f"사용 허용 {n}건을 회수했습니다."}

    def jump_to_form(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-01", "cond": {}}


def _fe(field: str, msg: str) -> FieldError:
    return FieldError(None, None, field, msg)


def _rowed(exc: Invalid, block: str, row: int | None) -> list[FieldError]:
    items = exc.errors or [FieldError(None, None, None, exc.message)]
    return [FieldError(block, row, f.field, f.message) for f in items]
