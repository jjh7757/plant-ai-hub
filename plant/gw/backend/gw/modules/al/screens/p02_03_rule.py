"""02-03 결재선규칙 (그룹웨어 02 5.3절, 7.4절, 8.1절) — 왼쪽 규칙 목록 + 오른쪽 머리(규칙)·탭 [단계]·[추천 시험].

- 판정과 저장 규칙은 `al/rules.py`가 한다(① 조건 없는 규칙 ② 순위·조건 중복 ③ 결재 단계·마지막 결재 ④ `지정사원` 경고). 이 화면은 요청을 그 함수의 입력 모양으로 옮긴다.
- 5.3절 표와 다르게 한 곳:
  [단계] 시트의 "값"은 지정방식마다 다른 칸 하나가 아니라 칸 넷(부서·직책·사원·상위 단계 수)으로 나눴다(공용 틀의 열은 행마다 종류를 바꿀 수 없어 코드도움 칸을 쓴다).
  [추천 시험]은 탭의 입력 칸이 아니라 [추천 시험] 버튼의 입력 창(`params`)이고, 결과는 응답의 `rows`로 탭의 표 둘(`try_steps`·`try_msgs`)에 붙는다.
  단계를 중간에 끼우려면 새 행의 `순번`에 들어갈 자리를 적는다(비우면 맨 끝).
- [추천 시험]은 저장하지 않고 알림도 보내지 않는다(프로그램 사용 기록 `처리`만 남는다, 5.3절 ⑤). 결재관리자가 아닌 열람자(시스템관리자·보안감사)는 기안자로 본인만 넣을 수 있다(9.3절).
- 화면 권한: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import (
    Action, F, Head, Jump, Layout, Option, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen,
)

from ...fm.models import FmForm
from ...og.services import emp_get
from ..models import AlLineRule
from ..rules import rule_copy, rule_delete, rule_get, rule_list, rule_save, rule_try
from ..screen_util import (
    dept_cols, dept_cd_of_seq, emp_cols, emp_no_of_seq, remap_errors,
)

PJT_KINDS = {"무관": None, "프로젝트 문서만": 1, "프로젝트 아닌 것만": 0}
PJT_OF = {None: "무관", 1: "프로젝트 문서만", 0: "프로젝트 아닌 것만"}

RULE_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("form_name", "양식", readonly=True, width=150),
    F("rule_cd", "규칙", readonly=True, width=50),
    F("priority", "순위", "int", readonly=True, width=50),
    F("rule_name", "규칙 이름", readonly=True, width=170),
    F("cond_summary", "조건 요약", readonly=True, width=170),
    F("step_count", "단계 수", "int", readonly=True, width=60),
    F("use_yn", "사용", "check", readonly=True, width=50),
    F("check_yn", "점검 필요", "check", readonly=True, width=70),
]
HEAD_FIELDS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_cd", "규칙 번호", readonly=True),
    F("form_seq", "양식", "help", help="ap_form", required=True),
    F("form_cd", "양식코드", hidden=True),
    F("form_nm", "양식 이름", hidden=True),
    F("rule_name", "규칙 이름", required=True),
    F("priority", "순위", "int", required=True),
    F("cond_amount_from", "금액 이상(원)", "amount"),
    F("cond_amount_to", "금액 미만(원)", "amount"),
    F("cond_dept_seq", "기안 부서", "help", help="sy_dept"),
    F("cond_dept_cd", "기안 부서코드", hidden=True),
    F("cond_dept_nm", "기안 부서 이름", hidden=True),
    F("cond_dept_sub", "아래 부서 포함", "check"),
    F("cond_pjt_kind", "프로젝트 문서", "select", default="무관",
      options=[Option(value=k, label=k) for k in PJT_KINDS]),
    F("use_yn", "사용", "check", default=True),
    F("check_yn", "점검 필요", "check", readonly=True),
    F("check_reason", "점검 사유", readonly=True),
    F("remark", "비고"),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
STEP_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("step_no", "순번", "int", width=50),
    F("line_kind", "구분", "code", major="2506", required=True, width=70),
    F("who_kind", "지정방식", "code", major="2507", required=True, width=110),
    F("who_dept_seq", "부서", "help", help="sy_dept", width=120),
    F("who_dept_cd", "부서코드", hidden=True),
    F("who_dept_nm", "부서 이름", hidden=True),
    F("who_duty_cd", "직책", "code", major="2005", width=80),
    F("who_emp_seq", "사원", "help", help="sy_emp", width=100),
    F("who_emp_no", "사원 사번", hidden=True),
    F("who_emp_nm", "사원 이름", hidden=True),
    F("up_level", "상위 단계 수", "int", width=80),
    F("label", "표시 이름", required=True, width=140),
    F("if_missing", "찾지 못하면", "code", major="2508", required=True, width=100),
    F("fixed_yn", "고정", "check", width=50),
    F("today_who", "오늘 풀리는 사람", readonly=True, width=180),
]
TRY_STEP_COLS = [
    F("order", "순번", "int", readonly=True, width=50),
    F("line_kind", "구분", readonly=True, width=60),
    F("person", "사람", readonly=True, width=170),
    F("dept_name", "부서", readonly=True, width=110),
    F("basis", "근거", readonly=True, width=240),
    F("delegate_text", "대결 예고", readonly=True, width=170),
]
TRY_MSG_COLS = [
    F("level", "수준", readonly=True, width=60),
    F("code", "구분", readonly=True, width=110),
    F("message", "내용", readonly=True, width=420),
]


@screen("02-03")
class RuleScreen(Screen):
    module = "al"
    name = "결재선규칙"
    kind = "입력"
    layout = Layout(left=["rules"], left_width=640)
    cond = [
        F("form_seq", "양식", "help", help="ap_form"),
        F("use_filter", "사용 여부", "select", options=[Option(value="사용", label="사용"), Option(value="사용 안 함", label="사용 안 함")]),
        F("check_only", "점검 필요만", "check"),
    ]
    head = Head(key=["rule_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="t_steps", label="단계", blocks=["steps"]),
        Tab(id="t_try", label="추천 시험", blocks=["try_steps", "try_msgs"]),
    ]
    sheets = [
        Sheet(id="rules", label="규칙", key=["rule_seq"], columns=RULE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="steps", label="단계", key=["rule_seq", "step_no"], columns=STEP_COLS),
        Sheet(id="try_steps", label="추천 결과", key=["order"], columns=TRY_STEP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="try_msgs", label="막음·경고·안내", key=["code"], columns=TRY_MSG_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="copy_rule", label="규칙 복사", need="rw", scope="doc",
               ask="이 규칙을 '사용 안 함' 상태로 복사합니다(같은 순위·조건의 사용 중 규칙이 겹치지 않게). 계속하시겠습니까?"),
        Action(id="try", label="추천 시험", need="read", scope="none",
               params=[F("form_seq", "양식", "help", help="ap_form"),
                       F("drafter_seq", "기안자", "help", help="sy_emp", required=True),
                       F("draft_dept_seq", "기안 부서", "help", help="sy_dept"),
                       F("amount", "금액", "amount"),
                       F("pjt_no", "프로젝트번호"),
                       F("pjt_pm_seq", "프로젝트 PM", "help", help="sy_emp"),
                       F("sec_grade", "등급", "code", major="1508"),
                       F("on_date", "기준일", "date", default="today")]),
    ]
    jumps = [
        Jump(id="to_forms", label="양식관리", target="02-01", **{"from": "head"}),
        Jump(id="to_regs", label="전결규정", target="02-04", **{"from": "head"}),
        Jump(id="to_checks", label="결재선점검현황", target="02-08", **{"from": "head"}),
    ]

    # ------------------------------------------------------------ 읽기
    def _left(self, s, cond: dict) -> list[dict]:
        use = {"사용": True, "사용 안 함": False}.get(cond.get("use_filter"))
        return rule_list(form_seq=cond.get("form_seq"), use=use, check_only=bool(cond.get("check_only")), session=s)

    def _head(self, s, rule_seq: int) -> tuple[dict, list[dict]]:
        r = rule_get(rule_seq, session=s)
        row = s.get(AlLineRule, rule_seq)
        f = s.get(FmForm, r["form_seq"])
        head = {"rule_seq": r["rule_seq"], "rule_cd": r["rule_cd"], "form_seq": r["form_seq"], "form_cd": f.form_cd if f else None,
                "form_nm": f.form_name if f else None, "rule_name": r["rule_name"], "priority": r["priority"],
                "cond_amount_from": r["cond_amount_from"], "cond_amount_to": r["cond_amount_to"],
                **dept_cols(s, "cond_dept", r["cond_dept_cd"]), "cond_dept_sub": r["cond_dept_sub"],
                "cond_pjt_kind": PJT_OF.get(r["cond_pjt"], "무관"), "use_yn": r["use_yn"], "check_yn": r["check_yn"],
                "check_reason": r["check_reason"], "remark": r["remark"], "updated_at": row.updated_at}
        steps = []
        for x in r["steps"]:
            steps.append({"rule_seq": rule_seq, "step_no": x["step_no"], "line_kind": code("2506", x["line_kind"], session=s),
                          "who_kind": code("2507", x["who_kind"], session=s), **dept_cols(s, "who_dept", x["who_dept_cd"]),
                          "who_duty_cd": x["who_duty_cd"], **emp_cols(s, "who_emp", x["who_emp_no"]), "up_level": x["up_level"],
                          "label": x["label"], "if_missing": code("2508", x["if_missing"], session=s), "fixed_yn": x["fixed_yn"],
                          "today_who": x["today_who"]})
        return head, steps

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"rules": {"rows": self._left(s, cond)}, "steps": {"rows": []}}}
        head, steps = self._head(s, int(key["rule_seq"]))
        return {"head": head, "sheets": {"steps": {"rows": steps}}}

    # ------------------------------------------------------------ 저장
    @staticmethod
    def _step_of_row(s, row: dict, base: dict | None) -> dict:
        """시트 행 → `rule_save`의 단계 입력. 지정방식에 맞지 않는 값 칸은 비운다."""
        who = code_name(row.get("who_kind"), session=s) if row.get("who_kind") else None
        return {"line_kind": row.get("line_kind"), "who_kind": row.get("who_kind"),
                "who_dept_cd": (dept_cd_of_seq(s, row.get("who_dept_seq")) or row.get("who_dept_cd")) if who == "지정부서장" else None,
                "who_duty_cd": row.get("who_duty_cd") if who in ("직책", "위로찾는직책") else None,
                "who_emp_no": (emp_no_of_seq(s, row.get("who_emp_seq")) or row.get("who_emp_no")) if who == "지정사원" else None,
                "up_level": row.get("up_level") if who == "상위부서장" else None, "label": row.get("label"),
                "if_missing": row.get("if_missing"), "fixed_yn": bool(row.get("fixed_yn")), "remark": (base or {}).get("remark")}

    def _final_steps(self, s, rule_seq: int | None, rows: list[dict]) -> tuple[list[dict], list[int | None]]:
        """현재 단계에 시트의 바뀐 행(A·U·D)을 겹친 최종 목록과, 그 목록의 각 단계가 요청의 몇 번째 행인지(바뀌지 않은 단계는 None)."""
        cur = rule_get(rule_seq, session=s)["steps"] if rule_seq is not None else []
        entries: list[list] = [[x["step_no"], x, None] for x in cur]  # [step_no, 단계, 요청 행 번호]
        adds: list[tuple[int, dict]] = []
        for i, row in enumerate(rows):
            st = row.get("_state")
            hit = next((e for e in entries if e[0] == row.get("step_no")), None) if row.get("step_no") is not None else None
            if st == "D":
                if hit is not None:
                    entries.remove(hit)
            elif st == "U" and hit is not None:
                hit[1], hit[2] = self._step_of_row(s, row, hit[1]), i
            elif st in ("A", "U"):
                adds.append((i, row))
        steps = [e[1] for e in entries]
        idx = [e[2] for e in entries]
        for i, row in adds:
            pos = row.get("step_no")
            at = len(steps) if pos in (None, "") else max(0, min(int(pos) - 1, len(steps)))
            steps.insert(at, self._step_of_row(s, row, None))
            idx.insert(at, i)
        return steps, idx

    def _data(self, s, head: dict) -> dict:
        d = {"form_seq": head.get("form_seq"), "rule_name": head.get("rule_name"), "priority": head.get("priority"),
             "cond_amount_from": head.get("cond_amount_from"), "cond_amount_to": head.get("cond_amount_to"),
             "cond_dept_cd": dept_cd_of_seq(s, head.get("cond_dept_seq")) or None, "cond_dept_sub": bool(head.get("cond_dept_sub")),
             "cond_pjt": PJT_KINDS.get(head.get("cond_pjt_kind") or "무관", None), "use_yn": bool(head.get("use_yn")),
             "remark": head.get("remark")}
        if head.get("cond_pjt_kind") not in (None, *PJT_KINDS):
            raise Invalid("프로젝트 문서 조건은 무관·프로젝트 문서만·프로젝트 아닌 것만 중 하나입니다.",
                          [FieldError("head", None, "cond_pjt_kind", "고를 수 없는 값입니다.")])
        return d

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head:
            raise Invalid("저장할 규칙이 없습니다. [신규]로 만들거나 규칙을 고르십시오.")
        rows = [r for r in sheets.get("steps", []) if r.get("_state") in ("A", "U", "D")]
        creating = head.get("_state") == "A"
        rule_seq = None if creating else (int(head["rule_seq"]) if head.get("rule_seq") else None)
        if not creating and rule_seq is None:
            raise Invalid("저장할 규칙을 고르거나 [신규]로 만드십시오.")
        old = s.get(AlLineRule, rule_seq) if rule_seq is not None else None
        if rule_seq is not None and old is None:
            raise NotFound("결재선 규칙을 찾을 수 없습니다. 다시 조회하십시오.")
        check_updated_at(old, head.get("updated_at"))
        data = self._data(s, head)
        idx: list[int | None] | None = None
        if rows or creating:
            steps, idx = self._final_steps(s, rule_seq, rows)
            data["steps"] = steps
        try:
            res = rule_save(data, user=ctx.user, rule_seq=rule_seq, session=s)
        except Invalid as e:
            raise remap_errors(e, "head", {"cond_dept_cd": "cond_dept_seq", "form_cd": "form_seq", "who_dept_cd": "who_dept_seq",
                                            "who_emp_no": "who_emp_seq"}, {"steps": "steps"}, idx) from None
        msg = "저장했습니다." + "".join(f" 주의: {w}" for w in res["warnings"])
        return {"key": {"rule_seq": res["rule_seq"]}, "message": msg}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        rule_delete(int(key["rule_seq"]), user=ctx.user, session=ctx.session)
        return {"message": "규칙을 삭제했습니다."}

    # ------------------------------------------------------------ 버튼
    def action_copy_rule(self, ctx: ScreenContext, key, rows, params) -> dict:
        if not key or not key.get("rule_seq"):
            raise Invalid("복사할 규칙을 고르십시오.")
        res = rule_copy(int(key["rule_seq"]), session=ctx.session)
        return {"message": f"규칙 {res['rule_cd']}을(를) '사용 안 함'으로 복사했습니다.", "open": {"program_id": "02-03", "key": {"rule_seq": res["rule_seq"]}},
                "result": {"rule_seq": res["rule_seq"], "rule_cd": res["rule_cd"]}}

    def action_try(self, ctx: ScreenContext, key, rows, params) -> dict:
        """[추천 시험](5.3절): `line_suggest`의 결과를 저장·알림 없이 본다."""
        s = ctx.session
        form_seq = params.get("form_seq")
        if form_seq is None and key and key.get("rule_seq"):
            r = s.get(AlLineRule, int(key["rule_seq"]))
            form_seq = r.form_seq if r else None
        if form_seq is None:
            raise Invalid("양식을 고르십시오.", [FieldError("params", None, "form_seq", "양식을 고르십시오.")])
        drafter = emp_no_of_seq(s, params.get("drafter_seq"))
        if not drafter:
            raise Invalid("기안자를 고르십시오.", [FieldError("params", None, "drafter_seq", "기안자를 고르십시오.")])
        if not ctx.auth.can_rw:  # 9.3절: 결재관리자만 다른 기안자를 넣을 수 있다
            from ...og.services import emp_of_user
            if drafter != emp_of_user(ctx.user.user_seq, session=s):
                raise Forbidden("기안자로 다른 사람을 넣을 수 있는 것은 결재관리자뿐입니다.")
        if emp_get(drafter, session=s) is None:
            raise Invalid("기안자를 찾을 수 없습니다.", [FieldError("params", None, "drafter_seq", "기안자를 찾을 수 없습니다.")])
        out = rule_try(int(form_seq), drafter, draft_dept_cd=dept_cd_of_seq(s, params.get("draft_dept_seq")), amount=params.get("amount"),
                       pjt_no=params.get("pjt_no") or None, pjt_pm_emp_no=emp_no_of_seq(s, params.get("pjt_pm_seq")),
                       sec_grade=params.get("sec_grade"), on_date=params.get("on_date") or clock.today(), session=s)
        steps = []
        for st in out["steps"]:
            basis = [f"규칙 {out['rule_cd']} {st['rule_step_no']}단계({st['rule_label']})"] if st.get("rule_step_no") else []
            if st["final_auth_yn"]:
                basis.append("전결 단계")
            basis += st["notes"]
            dg = st["delegate"]
            person = st["label"] if st["emp_no"] else f"{st['label']} (사람 없음: 후보 {len(st['candidates'])}명)"
            steps.append({"order": st["order"], "line_kind": st["line_kind"], "person": person, "dept_name": st["dept_name"],
                          "basis": " · ".join(basis), "delegate_text": f"부재 → {dg['label']}" if dg else None})
        n = len(steps)
        for r in out["receivers"]:
            n += 1
            steps.append({"order": n, "line_kind": "수신", "person": r["label"], "dept_name": None, "basis": "수신", "delegate_text": None})
        for v in out["viewers"]:
            n += 1
            steps.append({"order": n, "line_kind": "열람", "person": v["label"], "dept_name": None, "basis": "열람", "delegate_text": None})
        for sk in out["skipped"]:
            n += 1
            steps.append({"order": n, "line_kind": None, "person": f"(생략) {sk['label']}", "dept_name": None,
                          "basis": f"생략: {sk['reason']}" + (f" ({sk['detail']})" if sk.get("detail") else ""), "delegate_text": None})
        msgs = ([{"level": "막음", "code": m["code"], "message": m["message"]} for m in out["blocks"]]
                + [{"level": "경고", "code": m["code"], "message": m["message"]} for m in out["warnings"]]
                + [{"level": "안내", "code": m["code"], "message": m["message"]} for m in out["infos"]])
        used = f"쓰인 규칙 {out['rule_cd'] or '없음'}"
        used += f" · 전결 규정 {out['reg_rev']}판({out['reg_name']})" if out.get("reg_rev") else " · 전결 규정 없음"
        if out.get("band_label"):
            used += f" · {out['band_label']}"
        return {"message": used, "rows": {"try_steps": steps, "try_msgs": msgs},
                "result": {"rule_cd": out["rule_cd"], "reg_rev": out["reg_rev"], "reg_row_no": out["reg_row_no"], "band_label": out["band_label"],
                           "final_auth_order": out["final_auth_order"], "blocks": len(out["blocks"]), "warnings": len(out["warnings"])}}

    # ------------------------------------------------------------ Jump
    def jump_to_forms(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        name = (rows[0].get("form_nm") or rows[0].get("form_name")) if rows else None
        return {"program_id": "02-01", "cond": {"form_name": name} if name else {}}

    def jump_to_regs(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-04", "cond": {}}

    def jump_to_checks(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-08", "cond": {}}
