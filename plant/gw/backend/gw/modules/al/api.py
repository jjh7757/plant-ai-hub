"""02 사원 화면의 JSON API (그룹웨어 02 9.3절 "화면용 API". 02-06 부재설정, 02-07 결재선 지정 창).

모든 주소는 `/api/v1/gw/al/…`이고 로그인한 재직 내부사원이 부른다(`all_staff`). 틀은 03의 API와 같다(`ap/api_common.py`):
세션 의존성(로그인 안 했으면 401, **GET이 아닌 요청은 CSRF 헤더**가 없거나 틀리면 403) → 화면 권한(02-06·02-07, 상태를 바꾸면 읽고쓰기)
→ 프로그램 사용 기록(01 7.16절) → 요청 하나 = 트랜잭션 하나. **사번은 늘 세션에서 얻는다.** 요청 본문의 `emp_no`·`owner_emp_no`·`drafter_emp_no`·
`set_reason`·기안 부서 같은 칸은 받지 않는다(허용 목록만 꺼낸다, 8.3·8.4절).

| 주소 (`/api/v1/gw/al`) | 처리 |
|---|---|
| `GET my-absences` | 02-06 목록 [내 부재], 탭 [나를 대결자로 정한 부재], 머리 띠 배지 |
| `GET my-absences/acts` | 02-06 탭 [대결 처리 내역] 둘(내 부재 중 대결자가 처리한 것 / 내가 대결로 처리한 것) |
| `GET my-absences/candidates?q=` | `absence_candidates` — 대결자 코드도움(같은 부서·위 부서의 파트장 이상이 먼저) |
| `POST my-absences/preview` | `absence_preview` — 저장 전 안내 구역 |
| `POST my-absences` · `POST my-absences/{id}` | `absence_save`(만들기·고치기) |
| `POST my-absences/{id}/cancel` · `…/end-today` | `absence_cancel` · `absence_end_today` |
| `POST delegations/{id}/decline` | `absence_decline` — 대결자 본인의 [대결 거절] |
| `POST line/suggest` · `POST line/validate` | `line_suggest` · `line_validate` — 기안자는 세션의 사원 |
| `POST line/emp-check` | 조직도 탭이 줄 사람의 자격과 부재 배지를 한꺼번에 묻는다(`emp_can_join_line`·`absence_of`) |
| `GET my-fav-lines` · `POST my-fav-lines` | `fav_list` · `fav_save` |
| `GET my-fav-lines/{id}/preview` · `POST …/load` | 미리보기(쓴 기록을 올리지 않는다) · `fav_load`(올린다) |
| `POST my-fav-lines/{id}/rename` · `DELETE my-fav-lines/{id}` | `fav_rename` · `fav_delete` |

- 없는 것·남의 것은 같은 404다(`부재 설정을 찾을 수 없습니다.`·`즐겨찾는 결재선을 찾을 수 없습니다.`): 남의 번호로 그 사람의 부재·즐겨찾기가 있는지 알아낼 수 없게 한다.
- 조직도 탭의 사람 찾기·부서 트리는 01의 `GET /api/v1/gw/org/tree|members|search`를 그대로 쓴다(다시 만들지 않는다). 양식 목록·본문 틀은 03의 `GET /api/v1/gw/ap/forms…`다.
- 오류 본문은 `{code, message, errors?}`(공용 오류 처리기).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Response

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import to_json_value
from plant_common.web import Principal, SessionAuth

from ..fm.services import form_list_for_draft
from ..og.services import emp_can_join_line, emp_get, emp_label, emp_of_user
from ..sy.services import env_int, program_by_id, prog_use_log, screen_auth
from .absence import (
    absence_cancel, absence_candidates, absence_decline, absence_end_today, absence_list, absence_of, absence_preview, absence_save,
)
from .fav import fav_delete, fav_list, fav_load, fav_rename, fav_save
from .hooks import call_ap
from .models import AlAbsence
from .suggest import line_suggest
from .validate import line_validate

P_ABSENCE, P_LINE = "02-06", "02-07"
ABSENCE_KEYS = ("from_date", "to_date", "reason", "reason_cd", "reason_text", "delegate_emp_no")
MAX_EMP_CHECK = 200


# ---------------------------------------------------------------- 틀

class _Api:
    """`with database.session()` + 화면 권한 + 프로그램 사용 기록(03의 `Api`와 같다. 03 모듈을 import하지 않으려고 따로 둔다)."""

    def __init__(self, database):
        self.database = database

    def run(self, user: Principal, program_id: str, fn, *, action: str = "조회", rw: bool = False, summary: str = "", n: int = 1):
        with self.database.session() as s:
            prog = program_by_id(s, program_id)
            with ctxmod.use(program_id=program_id, program_seq=prog.program_seq if prog else None, user_seq=user.user_seq,
                            company_seq=user.company_seq, actor_kind="user", actor_label=user.user_name or user.user_id):
                auth = screen_auth(s, user, program_id)
                if not (auth.can_rw if rw else auth.can_read):
                    raise Forbidden("이 화면을 쓸 수 있는 권한이 없습니다.")
                out = fn(s)
                if prog is not None:
                    prog_use_log(s, program_seq=prog.program_seq, action=action, user_seq=user.user_seq,
                                 row_count=len(out) if isinstance(out, list) else n, params_summary=summary)
                return to_json_value(out)


def _me(s, user: Principal) -> str:
    emp = emp_of_user(user.user_seq, session=s)
    if not emp:
        raise Invalid("결재선·부재를 다룰 수 있는 사원이 아닙니다.")
    return emp


def _pick(body: dict | None, keys: tuple[str, ...]) -> dict:
    d = body if isinstance(body, dict) else {}
    return {k: d[k] for k in keys if k in d}


def _date(v: Any, name: str) -> date:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        raise Invalid(f"{name}을(를) 날짜(YYYY-MM-DD)로 넣으십시오.") from None


def _absence_data(body: dict | None) -> dict:
    """부재 저장 요청의 허용 칸만. 날짜는 여기서 날짜로 바꿔 형식이 틀리면 422로 돌려준다."""
    d = _pick(body, ABSENCE_KEYS)
    for k, name in (("from_date", "시작일"), ("to_date", "종료일")):
        if d.get(k):
            d[k] = _date(d[k], name)
    return d


def _own_absence(s, me: str, absence_seq: int) -> AlAbsence:
    a = s.get(AlAbsence, absence_seq)
    if a is None or a.emp_no != me:
        raise NotFound("부재 설정을 찾을 수 없습니다.")
    return a


# ---------------------------------------------------------------- 02-06 보여 줄 모양

def _mine_row(s, a: dict) -> dict:
    """[내 부재] 한 줄. 결재관리자가 대신 설정했으면 그 사람과 설정 사유가 보인다(5.6절)."""
    by_admin = a["set_kind"] == "결재관리자"
    setter = emp_of_user(a["set_by"], session=s) if by_admin and a["set_by"] else None
    active = a["status"] in ("예정", "진행")
    return {"absence_seq": a["absence_seq"], "from_date": a["from_date"], "to_date": a["to_date"], "reason": a["reason"],
            "reason_text": a["reason_text"], "delegate_emp_no": a["delegate_emp_no"], "delegate_label": a["delegate_label"],
            "status": a["status"], "set_kind": a["set_kind"], "set_by_label": emp_label(setter, "short", session=s) if setter else None,
            "set_reason": a["set_reason"] if by_admin else None, "check_yn": a["check_yn"], "check_reason": a["check_reason"],
            "declined_at": a["declined_at"], "decline_reason": a["decline_reason"], "updated_at": a["updated_at"],
            "can_cancel": active, "can_end_today": a["status"] == "진행"}


def _delegate_row(a: dict) -> dict:
    """[나를 대결자로 정한 부재] 한 줄. 사유는 구분만 보인다(8.3절: 사유 설명·설정 사유는 보이지 않는다)."""
    return {"absence_seq": a["absence_seq"], "emp_no": a["emp_no"], "emp_label": a["emp_label"], "from_date": a["from_date"],
            "to_date": a["to_date"], "reason": a["reason"], "status": a["status"], "can_decline": a["status"] in ("예정", "진행")}


def _badge(s, me: str) -> dict | None:
    """머리 띠 배지 "부재 중 01-15 ~ 01-19 · 대결 조현우"(01 머리 띠에 02가 주는 부품)."""
    a = absence_of(me, clock.today(), session=s)
    if a is None:
        return None
    who = (emp_get(a["delegate_emp_no"], session=s) or {}).get("name") if a["delegate_emp_no"] else None
    text = f"부재 중 {a['from_date'].strftime('%m-%d')} ~ {a['to_date'].strftime('%m-%d')} · " + (f"대결 {who}" if who else "대결자 없음")
    return {"text": text, "absence_seq": a["absence_seq"], "from_date": a["from_date"], "to_date": a["to_date"],
            "delegate_emp_no": a["delegate_emp_no"]}


def _act_row(s, a: dict, x: dict, *, owner: str) -> dict:
    return {"absence_seq": a["absence_seq"], "owner_label": emp_label(owner, "short", session=s), "acted_at": x.get("acted_at"),
            "doc_id": x.get("doc_id"), "form_name": x.get("form_name"), "title": x.get("title"), "action": x.get("action"),
            "actor_emp_no": x.get("actor_emp_no"),
            "actor_label": emp_label(x["actor_emp_no"], "short", session=s) if x.get("actor_emp_no") else None}


# ---------------------------------------------------------------- 02-07 보여 줄 모양

def _drafter(s, user: Principal) -> dict:
    e = emp_get(_me(s, user), session=s)
    if e is None:
        raise Invalid("기안할 수 있는 사원이 아닙니다.")
    return e


def _form_ok(s, user: Principal, form_seq: Any) -> int:
    """쓸 수 있는 양식만(03 `form_list_for_draft`, 7.1절 사용 범위). 아니면 404."""
    try:
        fs = int(form_seq)
    except (TypeError, ValueError):
        raise Invalid("양식을 고르십시오.") from None
    if fs not in {f["form_seq"] for f in form_list_for_draft(user.user_seq, session=s)}:
        raise NotFound("쓸 수 없는 양식입니다.")
    return fs


def _line_ctx(body: dict) -> dict:
    return {"pjt_pm_emp_no": body.get("pjt_pm_emp_no") or None, "sec_grade": body.get("sec_grade") or None}


def _suggest(s, user: Principal, body: dict, *, notify: bool) -> tuple[dict, dict]:
    fs = _form_ok(s, user, body.get("form_seq"))
    e = _drafter(s, user)
    try:
        out = line_suggest(fs, e["emp_no"], e["dept_cd"], body.get("amount") or None, body.get("pjt_no") or None, _line_ctx(body), clock.today(),
                           notify=notify, session=s)
    except ArithmeticError:
        raise Invalid("결재 금액이 올바르지 않습니다.") from None
    return out, e


def _diff_text(diff: list[dict]) -> str:
    """"추천과 다름 2곳: 결재 4번째에 강태호 추가, 협조 김도윤의 순서 바꿈"(5.7절 아래 구역)."""
    if not diff:
        return "추천과 같음"
    parts = []
    for d in diff:
        if d["change"] == "더함":
            parts.append(f"{d['order']}번째에 {d['label']} 추가")
        elif d["change"] == "뺌":
            parts.append(f"{d['label']} 뺌")
        else:
            parts.append(f"{d['label']}의 {d['change']} 바꿈")
    return f"추천과 다름 {len(diff)}곳: " + ", ".join(parts)


def _emp_check(s, emp_no: str, sec_grade: Any, today: date) -> dict:
    e = emp_get(emp_no, session=s)
    if e is None:
        return {"emp_no": emp_no, "ok": False, "reason": "사원 아님", "label": None, "dept_name": None, "absence": None}
    j = emp_can_join_line(emp_no, today, sec_grade, session=s)
    a = absence_of(emp_no, today, session=s)  # 기간과 대결자만. 사유는 주지 않는다(8.3절)
    ab = None
    if a is not None:
        ab = {"from_date": a["from_date"], "to_date": a["to_date"], "delegate_emp_no": a["delegate_emp_no"],
              "delegate_label": emp_label(a["delegate_emp_no"], "short", session=s) if a["delegate_emp_no"] else None}
    return {"emp_no": emp_no, "ok": j["ok"], "reason": j["reason"], "label": emp_label(emp_no, "full", session=s), "dept_name": e["dept_name"],
            "absence": ab}


# ---------------------------------------------------------------- 라우터

def build_al_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/al", tags=["al"])
    user_dep = sa.dependency()
    api = _Api(database)

    # ============================================================ 02-06 부재설정
    @r.get("/my-absences", summary="내 부재·나를 대결자로 정한 부재·머리 띠 배지 (02-06)")
    def my_absences(response: Response, user: Principal = Depends(user_dep)):
        response.headers["Cache-Control"] = "no-store"

        def work(s):
            me = _me(s, user)
            mine = absence_list(emp_no=me, viewer_emp_no=me, viewer_is_admin=False, session=s)  # 본인 규칙: 결재관리자도 자기 것만 본인으로
            deleg = absence_list(delegate_emp_no=me, viewer_emp_no=me, viewer_is_admin=False, session=s)
            return {"mine": [_mine_row(s, a) for a in mine], "as_delegate": [_delegate_row(a) for a in deleg], "badge": _badge(s, me),
                    "limits": {"today": clock.today(), "max_days": env_int("al.absence_max_days", 30, session=s)}}

        return api.run(user, P_ABSENCE, work, summary="내 부재")

    @r.get("/my-absences/acts", summary="대결 처리 내역: 내 부재 중 대결자가 처리한 것 / 내가 대결로 처리한 것 (02-06)")
    def my_acts(response: Response, user: Principal = Depends(user_dep)):
        response.headers["Cache-Control"] = "no-store"

        def work(s):
            me = _me(s, user)
            by_delegate, as_delegate = [], []
            for a in absence_list(emp_no=me, viewer_emp_no=me, session=s):
                for x in call_ap("ap_delegated_actions", a["absence_seq"]) or []:
                    by_delegate.append(_act_row(s, a, x, owner=me))
            for a in absence_list(delegate_emp_no=me, viewer_emp_no=me, session=s):
                for x in call_ap("ap_delegated_actions", a["absence_seq"]) or []:
                    if x.get("actor_emp_no") == me:
                        as_delegate.append(_act_row(s, a, x, owner=a["emp_no"]))
            key = lambda x: str(x["acted_at"] or "")  # noqa: E731
            return {"by_delegate": sorted(by_delegate, key=key, reverse=True), "as_delegate": sorted(as_delegate, key=key, reverse=True)}

        return api.run(user, P_ABSENCE, work, summary="대결 처리 내역")

    @r.get("/my-absences/candidates", summary="대결자 후보 (02-06 코드도움)")
    def my_candidates(q: str | None = Query(None), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            rows = absence_candidates(me, for_admin=False, keyword=None, session=s)  # 본인 설정: 최소 직책 이상만
            kw = (q or "").strip()
            return [x for x in rows if not kw or kw in x["label"] or kw in (x["dept_name"] or "")]

        return {"rows": api.run(user, P_ABSENCE, work, summary="대결자 후보")}

    @r.post("/my-absences/preview", summary="저장 전 안내: 대결자 검사 결과와 넘어갈 문서 수 (02-06)")
    def my_preview(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            f, t = _date(body.get("from_date"), "시작일"), _date(body.get("to_date"), "종료일")
            seq = body.get("absence_seq")
            if seq not in (None, ""):
                _own_absence(s, me, int(seq))
            return absence_preview(me, f, t, body.get("delegate_emp_no") or None, user=user, absence_seq=int(seq) if seq not in (None, "") else None,
                                   session=s)

        return api.run(user, P_ABSENCE, work, action="처리", summary="부재 안내")

    @r.post("/my-absences", summary="부재 만들기 (02-06). 원 결재자는 세션의 사원")
    def my_create(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = _absence_data(body)

        def work(s):
            _me(s, user)
            return absence_save(data, user=user, session=s)  # `emp_no`를 주지 않으면 처리 함수가 로그인한 사람으로 채운다

        return api.run(user, P_ABSENCE, work, action="저장", rw=True, summary="부재 설정")

    @r.post("/my-absences/{absence_seq}", summary="부재 고치기 (02-06). 내 것만")
    def my_update(absence_seq: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        data = _absence_data(body)

        def work(s):
            _own_absence(s, _me(s, user), absence_seq)
            return absence_save(data, user=user, absence_seq=absence_seq, session=s)

        return api.run(user, P_ABSENCE, work, action="저장", rw=True, summary="부재 고치기")

    @r.post("/my-absences/{absence_seq}/cancel", summary="부재 취소 (02-06). 사유 필수")
    def my_cancel(absence_seq: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            _own_absence(s, _me(s, user), absence_seq)
            return absence_cancel(absence_seq, body.get("reason"), user=user, session=s)

        return api.run(user, P_ABSENCE, work, action="저장", rw=True, summary="부재 취소")

    @r.post("/my-absences/{absence_seq}/end-today", summary="오늘 끝내기 (02-06)")
    def my_end_today(absence_seq: int, user: Principal = Depends(user_dep)):
        def work(s):
            _own_absence(s, _me(s, user), absence_seq)
            return absence_end_today(absence_seq, user=user, session=s)

        return api.run(user, P_ABSENCE, work, action="저장", rw=True, summary="오늘 끝내기")

    @r.post("/delegations/{absence_seq}/decline", summary="대결 거절 (02-06 탭). 대결자 본인만, 사유 필수")
    def decline(absence_seq: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            a = s.get(AlAbsence, absence_seq)
            if a is None or a.delegate_emp_no != me:
                raise NotFound("부재 설정을 찾을 수 없습니다.")
            return absence_decline(absence_seq, body.get("reason"), user=user, session=s)

        return api.run(user, P_ABSENCE, work, action="처리", rw=True, summary="대결 거절")

    # ============================================================ 02-07 결재선 지정
    @r.post("/line/suggest", summary="추천 결재선 (02-07). 기안자·기안 부서는 세션의 사원에서")
    def line_suggest_api(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        return api.run(user, P_LINE, lambda s: _suggest(s, user, body, notify=True)[0], action="처리", summary="결재선 추천")

    @r.post("/line/validate", summary="결재선 검증 (02-07). 담기·빼기마다")
    def line_validate_api(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            # 추천은 요청의 것을 믿지 않고 서버가 다시 만든다(고정 칸·수정 범위 검사의 기준). 알림은 보내지 않는다(고칠 때마다 부르므로)
            sug, e = _suggest(s, user, body, notify=False)
            lines = body.get("lines") if isinstance(body.get("lines"), dict) else {}
            lines = {"approvals": list(lines.get("approvals") or []), "receivers": list(lines.get("receivers") or []),
                     "viewers": list(lines.get("viewers") or [])}
            try:
                out = line_validate(sug["form_seq"], e["emp_no"], e["dept_cd"], body.get("amount") or None, body.get("sec_grade") or None,
                                    body.get("pjt_no") or None, _line_ctx(body), lines, suggested=sug, on_date=clock.today(), mode="작성",
                                    session=s)
            except ArithmeticError:
                raise Invalid("결재 금액이 올바르지 않습니다.") from None
            out["diff_text"] = _diff_text(out["diff"])
            return out

        return api.run(user, P_LINE, work, action="처리", summary="결재선 검증")

    @r.post("/line/emp-check", summary="줄 사람의 자격과 부재 배지 (02-07 조직도 탭)")
    def emp_check(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            _me(s, user)
            nos = [str(x) for x in (body.get("emp_nos") or []) if x][:MAX_EMP_CHECK]
            today = clock.today()
            return [_emp_check(s, n, body.get("sec_grade") or None, today) for n in nos]

        return {"rows": api.run(user, P_LINE, work, summary="사람 자격 확인")}

    # ------------------------------------------------------------ 즐겨찾는 결재선
    def _fav_own(s, me: str, fav_seq: int) -> None:
        from .models import AlFavLine
        f = s.get(AlFavLine, fav_seq)
        if f is None or f.owner_emp_no != me:
            raise NotFound("즐겨찾는 결재선을 찾을 수 없습니다.")

    @r.get("/my-fav-lines", summary="내 즐겨찾는 결재선 (02-07). 마지막 사용 순")
    def fav_list_api(form_seq: int | None = Query(None), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            return fav_list(me, _form_ok(s, user, form_seq) if form_seq is not None else None, session=s)

        return {"rows": api.run(user, P_LINE, work, summary="즐겨찾는 결재선")}

    @r.post("/my-fav-lines", summary="즐겨찾는 결재선에 추가 (02-07). `{name, form_seq?, items[{line_kind, emp_no|dept_cd}]}`")
    def fav_create(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            fs = _form_ok(s, user, body["form_seq"]) if body.get("form_seq") not in (None, "") else None
            items = [_pick(x, ("line_kind", "emp_no", "dept_cd")) for x in (body.get("items") or []) if isinstance(x, dict)]
            return fav_save(me, body.get("name"), items, form_seq=fs, session=s)

        return api.run(user, P_LINE, work, action="저장", rw=True, summary="즐겨찾는 결재선 추가")

    @r.get("/my-fav-lines/{fav_seq}/preview", summary="즐겨찾는 결재선 미리보기: 칸마다 지금 검사 결과 (02-07). 쓴 기록을 올리지 않는다")
    def fav_preview(fav_seq: int, form_seq: int = Query(...), sec_grade: str | None = Query(None), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            _fav_own(s, me, fav_seq)
            fs = _form_ok(s, user, form_seq)
            sp = s.begin_nested()  # `fav_load`가 올리는 사용 기록(`use_count`·`last_used_at`)을 되돌린다
            try:
                return _load(s, user, me, fav_seq, {"form_seq": fs, "sec_grade": sec_grade})
            finally:
                sp.rollback()

        return api.run(user, P_LINE, work, summary="즐겨찾는 결재선 미리보기")

    def _load(s, user: Principal, me: str, fav_seq: int, body: dict) -> dict:
        fs = _form_ok(s, user, body.get("form_seq"))
        sug = None
        e = _drafter(s, user)
        sg = body.get("sec_grade") or None
        # `더하기만` 양식은 추천 칸을 두고 이어 붙이므로 추천이 필요하다. 서버가 만든다(요청의 추천을 믿지 않는다)
        try:
            sug = line_suggest(fs, e["emp_no"], e["dept_cd"], body.get("amount") or None, body.get("pjt_no") or None, _line_ctx(body),
                               clock.today(), notify=False, session=s)
        except ArithmeticError:
            raise Invalid("결재 금액이 올바르지 않습니다.") from None
        return fav_load(fav_seq, me, form_seq=fs, sec_grade=sg, suggested=sug, drafter_emp_no=e["emp_no"], on_date=clock.today(), session=s)

    @r.post("/my-fav-lines/{fav_seq}/load", summary="즐겨찾는 결재선 불러오기 (02-07). `{form_seq, amount?, pjt_no?, pjt_pm_emp_no?, sec_grade?}`")
    def fav_load_api(fav_seq: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            _fav_own(s, me, fav_seq)
            return _load(s, user, me, fav_seq, body)

        return api.run(user, P_LINE, work, action="처리", rw=True, summary="즐겨찾는 결재선 불러오기")

    @r.post("/my-fav-lines/{fav_seq}/rename", summary="즐겨찾는 결재선 이름 바꾸기 (02-07)")
    def fav_rename_api(fav_seq: int, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            _fav_own(s, me, fav_seq)
            fav_rename(fav_seq, me, body.get("name"), session=s)
            return {"fav_seq": fav_seq, "fav_name": (body.get("name") or "").strip()}

        return api.run(user, P_LINE, work, action="저장", rw=True, summary="즐겨찾는 결재선 이름 바꾸기")

    @r.delete("/my-fav-lines/{fav_seq}", summary="즐겨찾는 결재선 지우기 (02-07)")
    def fav_delete_api(fav_seq: int, user: Principal = Depends(user_dep)):
        def work(s):
            me = _me(s, user)
            _fav_own(s, me, fav_seq)
            fav_delete(fav_seq, me, session=s)
            return {"fav_seq": fav_seq, "deleted": True}

        return api.run(user, P_LINE, work, action="삭제", rw=True, summary="즐겨찾는 결재선 지우기")

    return r
