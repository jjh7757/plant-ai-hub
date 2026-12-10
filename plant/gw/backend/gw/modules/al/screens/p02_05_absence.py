"""02-05 부재관리 (그룹웨어 02 5.5절, 7.6절, 8.1·8.2·8.3절) — 왼쪽 부재 목록 + 오른쪽 머리(고른 행)·탭 [대결 처리 내역].

- 결재관리자가 누구의 부재든 만들고 고친다. 판정(본인과 결재관리자의 차이, 대결자 조건, 겹침, 지난 날 시작 불가)은 `al/absence.py`가 한다:
  남의 부재를 다루려면 화면 권한 읽고쓰기에 더해 `in_group(user, 'APPRADMIN')`과 기능 권한 `AL.ABSENCE.OTHERS`(① 처리 안에서 다시 본다),
  결재관리자도 자기 부재는 본인 규칙(② 30일·대결자 조건), 설정 사유 필수(관리자 설정), 저장하면 원 결재자·대결자에게 `AL-DELEGATE-SET`(③), 지난 날 시작 불가(④).
- 5.5절 표와 다르게 한 곳:
  조회조건 `기간` 기본값(오늘 − 30일 ~ 오늘 + 60일)은 화면 정의의 기본값 낱말에 없어 **서버가** 기간 두 칸이 모두 비면 채운다.
  `대결자 검사 결과`(회색)는 고른 행의 지금 값을 `absence_check`로 다시 본 결과를 조회 때 채운다(막음·경고 문장을 이어 붙인 한 칸).
  [취소]는 사유 입력 창을 띄우고, [오늘 끝내기]는 진행 중인 부재만 된다(예정·끝남은 409).
- 8.1절: 결재관리자 읽고쓰기, 보안감사 읽기(사유 설명 칸이 가려진다 — 8.3절), 시스템관리자는 이 화면을 열 수 없다(화면 예외 `-`).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...og.services import emp_label, emp_of_user
from ...sy.models import SyUser
from ...sy.services import code_name
from ..absence import absence_cancel, absence_check, absence_end_today, absence_list, absence_save
from ..hooks import call_ap
from ..models import AlAbsence
from ..screen_util import dept_cd_of_seq, emp_cols, emp_no_of_seq, person_text, remap_errors
from ..util import N

ABS_COLS = [
    F("absence_seq", "부재", "int", hidden=True),
    F("emp_text", "원 결재자", readonly=True, width=200),
    F("from_date", "시작일", "date", readonly=True, width=90),
    F("to_date", "종료일", "date", readonly=True, width=90),
    F("reason_nm", "사유", readonly=True, width=70),
    F("delegate_text", "대결자", readonly=True, width=200),
    F("status_nm", "상태", readonly=True, width=60),
    F("set_kind_nm", "설정자 구분", readonly=True, width=80),
    F("set_by_nm", "설정한 사람", readonly=True, width=110),
    F("set_reason", "설정 사유", readonly=True, width=160),
    F("waiting", "대결 대기", "int", readonly=True, width=70),
    F("delegated", "대결 처리", "int", readonly=True, width=70),
    F("check_yn", "점검 필요", "check", readonly=True, width=70),
    F("updated_at", "최종작업일시", "datetime", readonly=True, width=140),
]
HEAD_FIELDS = [
    F("absence_seq", "부재", "int", hidden=True),
    F("emp_seq", "원 결재자", "help", help="sy_emp", required=True),
    F("emp_no", "원 결재자 사번", hidden=True),
    F("emp_nm", "원 결재자 이름", hidden=True),
    F("from_date", "시작일", "date", required=True),
    F("to_date", "종료일", "date", required=True),
    F("reason_cd", "사유", "code", major="2509", required=True),
    F("reason_text", "사유 설명", "textarea"),
    F("delegate_seq", "대결자", "help", help="al_delegate", required=True, help_ctx=["emp_seq"]),
    F("delegate_no", "대결자 사번", hidden=True),
    F("delegate_nm", "대결자 이름", hidden=True),
    F("set_reason", "설정 사유", "text"),
    F("check_text", "대결자 검사 결과", "textarea", readonly=True),
    F("status", "상태", "code", major="2510", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ACT_COLS = [
    F("seq", "번호", "int", hidden=True),
    F("acted_at", "처리일시", "datetime", readonly=True, width=140),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("form_name", "양식", readonly=True, width=130),
    F("title", "제목", readonly=True, width=260),
    F("action", "처리", readonly=True, width=70),
    F("actor_nm", "대결자", readonly=True, width=120),
]
FIELD_MAP = {"delegate_emp_no": "delegate_seq", "emp_no": "emp_seq", "reason": "reason_cd"}


@screen("02-05")
class AbsenceScreen(Screen):
    module = "al"
    name = "부재관리"
    kind = "입력"
    buttons = ["new", "query", "save", "excel"]
    layout = Layout(left=["absences"], left_width=720)
    cond = [
        F("period_from", "기간 시작", "date"),
        F("period_to", "기간 끝", "date"),
        F("dept_seq", "부서", "help", help="sy_dept"),
        F("dept_sub", "아래 부서 포함", "check", default=True),
        F("emp_seq", "사원", "help", help="sy_emp"),
        F("status", "상태", "code", major="2510"),
        F("set_kind", "설정자", "code", major="2511"),
        F("check_only", "점검 필요만", "check"),
    ]
    head = Head(key=["absence_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="t_acts", label="대결 처리 내역", blocks=["acts"])]
    sheets = [
        Sheet(id="absences", label="부재", key=["absence_seq"], columns=ABS_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="acts", label="대결 처리 내역", key=["seq"], columns=ACT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="cancel", label="취소", need="rw", scope="doc", params=[F("reason", "취소 사유", required=True)]),
        Action(id="end_today", label="오늘 끝내기", need="rw", scope="doc",
               ask="종료일을 오늘로 바꿉니다. 다음 날 부재가 끝나고 대결자의 결재할 문서는 원 결재자에게 돌아갑니다. 계속하시겠습니까?"),
    ]
    jumps = [Jump(id="to_checks", label="결재선점검현황", target="02-08", **{"from": "head"})]

    # ------------------------------------------------------------ 읽기
    @staticmethod
    def _set_by(s, user_seq: int | None) -> str | None:
        if not user_seq:
            return None
        emp = emp_of_user(user_seq, session=s)
        if emp:
            return emp_label(emp, "short", session=s)
        u = s.get(SyUser, user_seq)
        return u.user_id if u else None

    def _left(self, s, ctx: ScreenContext, cond: dict) -> list[dict]:
        today = clock.today()
        f, t = cond.get("period_from"), cond.get("period_to")
        if f is None and t is None:  # 5.5절 기본 기간
            f, t = today - timedelta(days=30), today + timedelta(days=60)
        me = emp_of_user(ctx.user.user_seq, session=s)
        rows = absence_list(emp_no=emp_no_of_seq(s, cond.get("emp_seq")), status=code_name(cond["status"], session=s) if cond.get("status") else None,
                            date_from=f, date_to=t, dept_cd=dept_cd_of_seq(s, cond.get("dept_seq")), include_sub=bool(cond.get("dept_sub", True)),
                            set_kind=code_name(cond["set_kind"], session=s) if cond.get("set_kind") else None,
                            check_only=bool(cond.get("check_only")), viewer_emp_no=me, viewer_is_admin=ctx.auth.can_rw, with_counts=True, session=s)
        out = []
        for r in rows:
            out.append({"absence_seq": r["absence_seq"], "emp_text": person_text(s, r["emp_no"]), "from_date": r["from_date"],
                        "to_date": r["to_date"], "reason_nm": r["reason"], "delegate_text": person_text(s, r["delegate_emp_no"]),
                        "status_nm": r["status"], "set_kind_nm": r["set_kind"], "set_by_nm": self._set_by(s, r["set_by"]),
                        "set_reason": r["set_reason"], "waiting": r["waiting"], "delegated": r["delegated"], "check_yn": r["check_yn"],
                        "updated_at": r["updated_at"]})
        return out

    @staticmethod
    def _check_text(s, a: AlAbsence) -> str | None:
        if N(a.status, s) not in ("예정", "진행"):
            return None
        ck = absence_check(a.emp_no, a.delegate_emp_no, a.from_date, a.to_date, by_admin=N(a.set_kind, s) == "결재관리자",
                           exclude_absence_seq=a.absence_seq, session=s)
        lines = [f"막음: {b['message']}" for b in ck["blocks"]] + [f"경고: {w['message']}" for w in ck["warnings"]]
        return "\n".join(lines) or "문제 없음"

    def _head(self, s, ctx: ScreenContext, a: AlAbsence) -> dict:
        me = emp_of_user(ctx.user.user_seq, session=s)
        show = ctx.auth.can_rw or a.emp_no == me  # 8.3절: 사유 설명은 본인·결재관리자만
        return {"absence_seq": a.absence_seq, **emp_cols(s, "emp", a.emp_no), "from_date": a.from_date, "to_date": a.to_date,
                "reason_cd": a.reason_cd, "reason_text": a.reason_text if show else None, **emp_cols(s, "delegate", a.delegate_emp_no),
                "set_reason": a.set_reason, "check_text": self._check_text(s, a), "status": a.status, "updated_at": a.updated_at}

    def _acts(self, s, a: AlAbsence) -> list[dict]:
        out = []
        for i, x in enumerate(call_ap("ap_delegated_actions", a.absence_seq) or [], start=1):
            out.append({"seq": i, "acted_at": x.get("acted_at"), "doc_id": x.get("doc_id"), "form_name": x.get("form_name"),
                        "title": x.get("title"), "action": x.get("action"),
                        "actor_nm": emp_label(x["actor_emp_no"], "short", session=s) if x.get("actor_emp_no") else None})
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"absences": {"rows": self._left(s, ctx, cond)}, "acts": {"rows": []}}}
        a = s.get(AlAbsence, int(key["absence_seq"]))
        if a is None:
            raise NotFound("부재 설정을 찾을 수 없습니다. 다시 조회하십시오.")
        return {"head": self._head(s, ctx, a), "sheets": {"acts": {"rows": self._acts(s, a)}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head:
            raise Invalid("저장할 부재가 없습니다. [신규]로 만들거나 부재를 고르십시오.")
        creating = head.get("_state") == "A" or not head.get("absence_seq")
        old = None if creating else s.get(AlAbsence, int(head["absence_seq"]))
        if not creating and old is None:
            raise NotFound("부재 설정을 찾을 수 없습니다. 다시 조회하십시오.")
        check_updated_at(old, head.get("updated_at"))
        data = {"from_date": head.get("from_date"), "to_date": head.get("to_date"), "reason_cd": head.get("reason_cd"),
                "delegate_emp_no": emp_no_of_seq(s, head.get("delegate_seq")), "set_reason": head.get("set_reason")}
        # 사유 설명은 가려진 채 오는 화면이 아니다(저장은 결재관리자·본인만): 비어 있어도 그대로 반영한다
        data["reason_text"] = head.get("reason_text")
        if creating:
            data["emp_no"] = emp_no_of_seq(s, head.get("emp_seq"))
        try:
            res = absence_save(data, user=ctx.user, absence_seq=None if creating else old.absence_seq, session=s)
        except Invalid as e:
            raise remap_errors(e, "head", FIELD_MAP) from None
        msg = "저장했습니다." + "".join(f" 경고: {w['message']}" for w in res["warnings"])
        return {"key": {"absence_seq": res["absence_seq"]}, "message": msg}

    # ------------------------------------------------------------ 버튼
    @staticmethod
    def _seq(key) -> int:
        if not key or not key.get("absence_seq"):
            raise Invalid("부재를 고르십시오.")
        return int(key["absence_seq"])

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        r = absence_cancel(self._seq(key), params.get("reason"), user=ctx.user, session=ctx.session)
        return {"message": "부재를 취소했습니다." + (" 대결자의 결재할 문서는 원 결재자에게 돌아갑니다." if r["was"] == "진행" else ""),
                "result": {"absence_seq": r["absence_seq"], "status": r["status"]}}

    def action_end_today(self, ctx: ScreenContext, key, rows, params) -> dict:
        r = absence_end_today(self._seq(key), user=ctx.user, session=ctx.session)
        return {"message": f"종료일을 {r['to_date'].isoformat()}로 바꿨습니다. 다음 날 부재가 끝납니다.", "result": {"absence_seq": r["absence_seq"]}}

    def jump_to_checks(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-08", "cond": {}}
