"""02-01 양식관리 (그룹웨어 02 5.1절, 7.1·7.2절, 8.1·8.2절) — 왼쪽 양식 목록 + 오른쪽 탭([기본]·[본문 틀]·[번호 머리]·[사용 범위]·[결재선 규칙]·[전결 규정]).

- 버튼: 신규·조회·저장·삭제(한 번도 상신되지 않은 일반 양식만), [사용 안 함]·[다시 사용], [복사하여 새 양식], [번호 머리 바꾸기](기능권한 `FM.FORM.NOHEAD`),
  [미리보기], 변경내역(탭 [변경 기록]의 자리), Jump [결재선규칙](02-03)·[전결규정](02-04)·[직인관리](02-02). 저장은 `fm/services.py`의 `form_save` 등을 그대로 부른다.
- 5.1절 표와 다르게 한 곳(보고에도 적었다):
  [사용 안 함]/[다시 사용]은 공용 틀이 버튼 이름을 바꿀 수 없어 두 버튼으로 나눴다. [복사하여 새 양식]은 새 양식 코드·번호 머리를 창에서 받아 바로 만든다
  (공용 틀의 버튼은 머리를 채우지 못한다). [본문 틀]의 "고른 조각의 칸 목록"은 조각을 고르는 동작 없이 모든 조각의 칸을 조각 번호와 함께 한 표로 보인다.
  결재 금액 칸은 선택 상자가 아니라 글 칸이다(고를 수 있는 값은 아래 `amount_choices`에 보이고 서버가 본문 틀의 칸인지 검사한다).
  [변경 기록] 탭은 공용 `변경내역` 버튼이 맡는다(번호 머리 이력 행은 키가 이력 번호라 그 버튼에는 안 보이고 [번호 머리] 탭에 이력이 있다).
- 규칙 ④: 저장·[번호 머리 바꾸기]·[사용 안 함]/[다시 사용]으로 번호 머리·사용 여부·수정 범위·사용 범위·기본 등급이 바뀌면 `FM-FORM-CHANGE`를
  결재관리자·보안감사에게 보낸다(7.12절). 번호 한도 임박(9,000번째)은 번호를 내는 03의 완료 처리가 부른다.
- 연동 양식: 이름은 `(연동)`으로 끝나고, 지울 수 없고, 복사할 수 없고, 사용 범위 탭은 회색(저장 거절 "ERP의 [결재상신]으로만 작성합니다"), 사용 안 함은 열린 연동
  작성 건이 있으면 거절된다(`form_set_use`). 연동 양식은 화면에서 만들 수 없다(`form_save`가 거절한다).
- 화면 권한: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기(8.1절).
"""

from __future__ import annotations

import uuid
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, FieldError, Invalid, NotFound
from plant_common.screen import (
    Action, ChangeLog, F, Head, Jump, Layout, Option, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen,
)

from ...al.models import AlFinalRegRow, AlLineRule
from ...al.notify import _notify
from ...al.regs import reg_for
from ...al.rules import _cond_summary, rule_get
from ...al.util import admin_recipients, won
from ...og.models import OgDept
from ...og.services import emp_label, emp_of_user
from ...sy.models import SyExtKeyRule, SyExtKeySeq, SyUser
from ...sy.services import env_int
from ..models import FmBodyTpl, FmForm, FmFormScope, FmNoHeadHist
from ..services import (
    form_change_no_head, form_delete, form_get, form_save, form_set_use, form_usage, tpl_get,
)

LIMIT = 500
RETAIN_OPTIONS = [Option(value=10, label="10년"), Option(value=15, label="15년"), Option(value=20, label="20년"),
                  Option(value=99, label="영구")]
SCOPE_ALL, SCOPE_DEPT = "전사", "부서 지정"
NUMERIC = ("숫자", "금액")

FORM_COLS = [
    F("form_seq", "양식", "int", hidden=True),
    F("sort_order", "순서", "int", readonly=True, width=50),
    F("form_cd", "양식코드", readonly=True, width=110),
    F("form_name", "양식 이름", readonly=True, width=200),
    F("form_kind", "종류", "code", major="2501", readonly=True, width=60),
    F("doc_kind_cd", "연동 문서 종류", readonly=True, width=130),
    F("no_head", "번호 머리", readonly=True, width=70),
    F("use_yn", "사용", "check", readonly=True, width=50),
    F("quick_order", "자주 쓰는 양식 순서", "int", readonly=True, width=90),
    F("open_count", "진행 중 문서 수", "int", readonly=True, width=90),
    F("total_count", "전체 문서 수", "int", readonly=True, width=80),
    F("drafts_count", "연동 작성 건 수", "int", readonly=True, width=90),
    F("phase", "차수", "int", readonly=True, width=50),
]
HEAD_FIELDS = [
    F("form_seq", "양식", "int", hidden=True),
    F("form_cd", "양식코드", required=True, key_edit=True),
    F("form_name", "양식 이름", required=True),
    F("form_kind", "양식종류", "code", major="2501", required=True, key_edit=True),
    F("doc_type", "문서 종류", readonly=True),
    F("use_yn", "사용 여부", "check", readonly=True, default=True),
    F("default_grade", "기본 등급", "code", major="1508", required=True),
    F("retain_years", "보존 연한", "select", required=True, options=RETAIN_OPTIONS, default=10),
    F("title_tpl", "제목 틀", required=True),
    F("title_editable", "제목을 기안자가 고칠 수 있음", "check", default=True),
    F("edit_scope", "결재선 수정 범위", "code", major="2505", required=True),
    F("amount_src", "결재 금액 칸"),
    F("amount_choices", "결재 금액 칸 선택 가능", "textarea", readonly=True),
    F("allow_copy", "복사하여 작성 허용", "check", default=True),
    F("quick_yn", "자주 쓰는 양식(전사)", "check"),
    F("quick_order", "자주 쓰는 양식 순서", "int"),
    F("guide_text", "작성 안내", "textarea"),
    F("seal_name", "직인", readonly=True),
    F("sort_order", "정렬 순서", "int"),
    F("remark", "비고"),
    F("tpl_seq", "본문 틀", "help", help="fm_tpl", required=True, help_ctx=["form_kind"]),
    F("tpl_cd", "틀 코드", readonly=True),
    F("tpl_nm", "틀 이름", readonly=True),
    F("no_head", "번호 머리", required=True, key_edit=True),
    F("no_stem", "올해 줄기", readonly=True),
    F("no_last", "마지막 일련번호", "int", readonly=True),
    F("scope_mode", "사용 범위", "select", options=[Option(value=SCOPE_ALL, label="전사"), Option(value=SCOPE_DEPT, label="부서 지정")],
      default=SCOPE_ALL),
    F("scope_note", "안내", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
PART_COLS = [
    F("tpl_seq", "틀", "int", hidden=True),
    F("part_no", "순서", "int", readonly=True, width=50),
    F("kind", "조각", readonly=True, width=80),
    F("title", "조각 제목", readonly=True, width=140),
    F("src", "원천", readonly=True, width=60),
    F("required", "필수", "check", readonly=True, width=50),
    F("row_range", "행 수 범위", readonly=True, width=80),
    F("sum", "합계", "check", readonly=True, width=50),
]
TPLFIELD_COLS = [
    F("tpl_seq", "틀", "int", hidden=True),
    F("part_no", "조각", "int", readonly=True, width=50),
    F("key", "칸 키", readonly=True, width=110),
    F("label", "칸 이름", readonly=True, width=140),
    F("type", "형식", readonly=True, width=60),
    F("required", "필수", "check", readonly=True, width=50),
    F("size", "길이·소수", readonly=True, width=80),
    F("sum", "합계", "check", readonly=True, width=50),
    F("calc_expr", "계산식", readonly=True, width=140),
    F("amount", "결재 금액", "check", readonly=True, width=70),
]
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("no_head", "머리", readonly=True, width=80),
    F("valid_from", "시작일", "date", readonly=True, width=100),
    F("valid_to", "종료일", "date", readonly=True, width=100),
    F("changed_by_nm", "바꾼 사람", readonly=True, width=120),
    F("reason", "사유", readonly=True, width=260),
]
SCOPE_COLS = [
    F("dept_seq", "부서", "help", help="sy_dept", required=True, key_edit=True, width=140),
    F("dept_cd", "부서코드", readonly=True, width=90),
    F("dept_nm", "부서명", readonly=True, width=160),
    F("include_sub", "아래 부서 포함", "check", width=100),
]
RULE_COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("priority", "순위", "int", readonly=True, width=50),
    F("rule_cd", "규칙", readonly=True, width=60),
    F("cond_summary", "조건", readonly=True, width=220),
    F("steps_text", "단계 요약", readonly=True, width=380),
    F("use_yn", "사용", "check", readonly=True, width=50),
]
REG_COLS = [
    F("row_no", "행", "int", hidden=True),
    F("band", "금액 구간", readonly=True, width=240),
    F("min_duty", "전결 최소 직책", readonly=True, width=120),
]


def _fe(field: str, msg: str, block: str | None = None, row: int | None = None) -> FieldError:
    return FieldError(block, row, field, msg)


def _rowed(exc: Invalid, block: str, row: int | None) -> list[FieldError]:
    items = exc.errors or [FieldError(None, None, None, exc.message)]
    return [FieldError(block, row, f.field, f.message) for f in items]


def _numeric_choices(tpl: dict | None) -> list[tuple[str, str]]:
    """일반 양식의 결재 금액 칸이 될 수 있는 값 `(amount_src, 설명)`(7.1절 `body:{조각}:{칸 키}[:sum]`)."""
    out: list[tuple[str, str]] = []
    for p in (tpl or {}).get("parts", []):
        for f in p["fields"]:
            if f["type"] not in NUMERIC:
                continue
            if p["kind"] == "명세표" and f["sum"]:
                out.append((f"body:{p['part_no']}:{f['key']}:sum", f"{p['kind']} {f['label']} 합계"))
            elif p["kind"] == "머리표":
                out.append((f"body:{p['part_no']}:{f['key']}", f"{p['kind']} {f['label']}"))
    return out


def _blank_body(tpl: dict) -> dict:
    """[미리보기]: 그 틀로 그린 빈 견본 본문(7.2절 본문 JSON의 꼴. 값은 비어 있다)."""
    parts = []
    for p in tpl["parts"]:
        base = {"part_no": p["part_no"], "kind": p["kind"], "src": p["src"], "title": p["title"], "required": p["required"]}
        if p["kind"] == "머리표":
            base["items"] = [{"key": f["key"], "label": f["label"], "value": f.get("default_value") or ""} for f in p["fields"]]
        elif p["kind"] == "명세표":
            base.update(cols=[{"key": f["key"], "label": f["label"], "type": f["type"], "sum": f["sum"]} for f in p["fields"]],
                        rows=[], total={})
        else:
            base["html"] = ""
        parts.append(base)
    return {"tpl_cd": tpl["tpl_cd"], "tpl_rev": tpl["tpl_rev"], "tpl_name": tpl["tpl_name"], "parts": parts}


@screen("02-01")
class FormScreen(Screen):
    module = "fm"
    name = "양식관리"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    layout = Layout(left=["form"], left_width=560)
    cond = [
        F("form_kind", "양식종류", "code", major="2501"),
        F("use_filter", "사용 여부", "select", options=[Option(value="사용", label="사용"), Option(value="사용 안 함", label="사용 안 함")]),
        F("form_name", "양식 이름"),
        F("phase", "차수", "select", options=[Option(value=1, label="1차"), Option(value=2, label="2차")]),
    ]
    head = Head(key=["form_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="t_basic", label="기본", blocks=[],
            head_fields=["form_cd", "form_name", "form_kind", "doc_type", "use_yn", "default_grade", "retain_years", "title_tpl",
                         "title_editable", "edit_scope", "amount_src", "amount_choices", "allow_copy", "quick_yn", "quick_order",
                         "guide_text", "seal_name", "sort_order", "remark"]),
        Tab(id="t_tpl", label="본문 틀", blocks=["parts", "tplfields"], head_fields=["tpl_seq", "tpl_cd", "tpl_nm"]),
        Tab(id="t_no", label="번호 머리", blocks=["hist"], head_fields=["no_head", "no_stem", "no_last"]),
        Tab(id="t_scope", label="사용 범위", blocks=["scope"], head_fields=["scope_mode", "scope_note"]),
        Tab(id="t_rules", label="결재선 규칙", blocks=["rules"]),
        Tab(id="t_regs", label="전결 규정", blocks=["regs"]),
    ]
    sheets = [
        Sheet(id="form", label="양식", key=["form_seq"], columns=FORM_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="parts", label="조각", key=["tpl_seq", "part_no"], columns=PART_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="tplfields", label="칸", key=["tpl_seq", "part_no", "key"], columns=TPLFIELD_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="hist", label="번호 머리 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="scope", label="사용 부서", key=["dept_cd"], columns=SCOPE_COLS),
        Sheet(id="rules", label="결재선 규칙", key=["rule_seq"], columns=RULE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="regs", label="전결 규정(오늘 적용 판)", key=["row_no"], columns=REG_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    change_log = ChangeLog(tables=["fm_form", "fm_form_scope", "fm_no_head_hist"], key="form_seq")
    actions = [
        Action(id="disable", label="사용 안 함", need="rw", scope="doc",
               ask="이 양식을 '사용 안 함'으로 바꿉니다. 새 문서를 만들 수 없게 됩니다(이미 있는 문서는 그대로 보입니다). 계속하시겠습니까?"),
        Action(id="enable", label="다시 사용", need="rw", scope="doc"),
        Action(id="copy_form", label="복사하여 새 양식", need="rw", scope="doc",
               params=[F("new_form_cd", "새 양식코드", required=True), F("new_no_head", "새 번호 머리", required=True),
                       F("new_form_name", "새 양식 이름")]),
        Action(id="change_no_head", label="번호 머리 바꾸기", need="rw", scope="doc", action_cd="FM.FORM.NOHEAD",
               ask="오늘부터 완료되는 문서는 새 머리의 {YYYY}-0001부터 번호를 받습니다. 이미 번호를 받은 문서는 그대로입니다.",
               params=[F("new_head", "새 번호 머리", required=True), F("reason", "사유", required=True)]),
        Action(id="preview", label="미리보기", need="read", scope="doc"),
    ]
    jumps = [Jump(id="to_rules", label="결재선규칙", target="02-03", **{"from": "head"}),
             Jump(id="to_regs", label="전결규정", target="02-04", **{"from": "head"}),
             Jump(id="to_seals", label="직인관리", target="02-02", **{"from": "head"})]

    # ------------------------------------------------------------ 읽기
    def _form_rows(self, s, cond: dict) -> list[dict]:
        q = select(FmForm).order_by(FmForm.sort_order, FmForm.form_seq)
        if cond.get("form_kind"):
            q = q.where(FmForm.form_kind == cond["form_kind"])
        if cond.get("use_filter"):
            q = q.where(FmForm.use_yn == (cond["use_filter"] == "사용"))
        if cond.get("form_name"):
            q = q.where(FmForm.form_name.contains(cond["form_name"].strip()))
        if cond.get("phase") not in (None, ""):
            q = q.where(FmForm.phase == int(cond["phase"]))
        rows = []
        for f in s.scalars(q.limit(LIMIT)):
            u = form_usage(f.form_seq)
            erp = code_name(f.form_kind, session=s) == "연동"
            rows.append({"form_seq": f.form_seq, "sort_order": f.sort_order, "form_cd": f.form_cd, "form_name": f.form_name,
                         "form_kind": f.form_kind, "doc_kind_cd": u["doc_kind_cd"] if erp else None, "no_head": f.no_head,
                         "use_yn": bool(f.use_yn), "quick_order": f.quick_order, "open_count": u["open"], "total_count": u["total"],
                         "drafts_count": u["drafts"] if erp else None, "phase": f.phase})
        return rows

    @staticmethod
    def _stem(s, no_head: str) -> tuple[str, int]:
        """올해 줄기 `{머리}-{YYYY}-`와 마지막 일련번호(01 `sy_ext_key_seq`의 `AP_DOC_NO` 행을 읽는다, 5.1절 [번호 머리])."""
        stem = f"{no_head}-{clock.today().year}-"
        rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "AP_DOC_NO")).first()
        row = s.get(SyExtKeySeq, (rule.rule_seq, stem)) if rule is not None else None
        return stem, row.last_serial if row is not None else 0

    def _head(self, s, f: FmForm) -> dict:
        g = form_get(f.form_seq, session=s)
        tpl = g["tpl"] or {}
        stem, last = self._stem(s, f.no_head)
        erp = g["form_kind"] == "연동"
        if erp:
            choices = "ERP 금액(회색)"
        else:
            cs = _numeric_choices(tpl)
            choices = "없음(비움) · " + " · ".join(f"{v} ({d})" for v, d in cs) if cs else "없음(비움)"
        mode = SCOPE_ALL if f.draft_all else SCOPE_DEPT
        return {"form_seq": f.form_seq, "form_cd": f.form_cd, "form_name": f.form_name, "form_kind": f.form_kind, "doc_type": g["doc_type"],
                "use_yn": bool(f.use_yn), "default_grade": f.default_grade, "retain_years": g["retain_years"], "title_tpl": f.title_tpl,
                "title_editable": bool(f.title_editable), "edit_scope": f.edit_scope, "amount_src": f.amount_src,
                "amount_choices": choices, "allow_copy": bool(f.allow_copy), "quick_yn": bool(f.quick_yn), "quick_order": f.quick_order,
                "guide_text": f.guide_text, "seal_name": g["seal"]["seal_name"] if g["seal"] else None, "sort_order": f.sort_order,
                "remark": f.remark, "tpl_seq": f.tpl_seq, "tpl_cd": tpl.get("tpl_cd"), "tpl_nm": tpl.get("tpl_name"), "no_head": f.no_head,
                "no_stem": stem, "no_last": last, "scope_mode": mode,
                "scope_note": "ERP의 [결재상신]으로만 작성합니다" if erp else None, "updated_at": f.updated_at}

    def _scope_rows(self, s, f: FmForm) -> list[dict]:
        depts = {d.dept_cd: d for d in s.scalars(select(OgDept))}
        out = []
        for r in s.scalars(select(FmFormScope).where(FmFormScope.form_seq == f.form_seq).order_by(FmFormScope.dept_cd)):
            d = depts.get(r.dept_cd)
            out.append({"dept_seq": d.dept_seq if d else None, "dept_cd": r.dept_cd, "dept_nm": d.dept_name if d else None,
                        "include_sub": bool(r.include_sub)})
        return out

    def _parts_rows(self, s, f: FmForm) -> tuple[list[dict], list[dict]]:
        tpl = tpl_get(f.tpl_seq, session=s)
        if tpl is None:
            return [], []
        parts, fields = [], []
        for p in tpl["parts"]:
            rng = f"{p['row_min']}~{p['row_max']}" if p["row_max"] else None
            parts.append({"tpl_seq": tpl["tpl_seq"], "part_no": p["part_no"], "kind": p["kind"], "title": p["title"], "src": p["src"],
                          "required": p["required"], "row_range": rng, "sum": p["sum"]})
            for x in p["fields"]:
                size = x["max_len"] if x["max_len"] else (f"소수 {x['decimals']}" if x["decimals"] is not None else None)
                fields.append({"tpl_seq": tpl["tpl_seq"], "part_no": p["part_no"], "key": x["key"], "label": x["label"], "type": x["type"],
                               "required": x["required"], "size": size, "sum": x["sum"], "calc_expr": x["calc_expr"],
                               "amount": x["amount"]})
        return parts, fields

    def _hist_rows(self, s, f: FmForm) -> list[dict]:
        rows = []
        for h in s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == f.form_seq).order_by(FmNoHeadHist.hist_seq.desc())):
            u = s.get(SyUser, h.changed_by) if h.changed_by else None
            emp = emp_of_user(h.changed_by, session=s) if h.changed_by else None
            rows.append({"hist_seq": h.hist_seq, "no_head": h.no_head, "valid_from": h.valid_from, "valid_to": h.valid_to,
                         "changed_by_nm": emp_label(emp, "short", session=s) if emp else (u.user_id if u else None), "reason": h.reason})
        return rows

    def _rule_rows(self, s, f: FmForm) -> list[dict]:
        out = []
        for r in s.scalars(select(AlLineRule).where(AlLineRule.form_seq == f.form_seq).order_by(AlLineRule.priority, AlLineRule.rule_seq)):
            steps = rule_get(r.rule_seq, session=s)["steps"]
            out.append({"rule_seq": r.rule_seq, "priority": r.priority, "rule_cd": r.rule_cd, "cond_summary": _cond_summary(s, r),
                        "steps_text": " → ".join(f"{x['line_kind']} {x['label']}" for x in steps), "use_yn": bool(r.use_yn)})
        return out

    def _reg_rows(self, s, f: FmForm) -> list[dict]:
        cur = reg_for(clock.today(), session=s)
        if cur is None:
            return []
        out = []
        for r in s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == cur["reg_seq"], AlFinalRegRow.form_seq == f.form_seq)
                           .order_by(AlFinalRegRow.row_no)):
            if r.no_amount_yn:
                band = f"금액 없음({cur['reg_rev']}판)"
            else:
                lo = f"{won(r.amount_from)} 이상" if r.amount_from is not None else ""
                hi = f"{won(r.amount_to)} 미만" if r.amount_to is not None else ""
                band = " ".join(x for x in (lo, hi) if x) or "전체 금액"
            out.append({"row_no": r.row_no, "band": band, "min_duty": code_name(r.min_duty_cd, session=s)})
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"form": {"rows": self._form_rows(s, cond)}, "parts": {"rows": []}, "tplfields": {"rows": []},
                                             "hist": {"rows": []}, "scope": {"rows": []}, "rules": {"rows": []}, "regs": {"rows": []}}}
        f = s.get(FmForm, int(key["form_seq"]))
        if f is None:
            raise NotFound("양식을 찾을 수 없습니다. 다시 조회하십시오.")
        parts, fields = self._parts_rows(s, f)
        return {"head": self._head(s, f),
                "sheets": {"parts": {"rows": parts}, "tplfields": {"rows": fields}, "hist": {"rows": self._hist_rows(s, f)},
                           "scope": {"rows": self._scope_rows(s, f)}, "rules": {"rows": self._rule_rows(s, f)},
                           "regs": {"rows": self._reg_rows(s, f)}}}

    # ------------------------------------------------------------ 알림(규칙 ④)
    @staticmethod
    def _snapshot(s, f: FmForm) -> dict:
        scope = sorted((r.dept_cd, bool(r.include_sub)) for r in s.scalars(select(FmFormScope).where(FmFormScope.form_seq == f.form_seq)))
        return {"번호 머리": f.no_head, "사용 여부": "사용" if f.use_yn else "사용 안 함", "결재선 수정 범위": code_name(f.edit_scope, session=s),
                "사용 범위": SCOPE_ALL if f.draft_all else SCOPE_DEPT + " " + ", ".join(f"{d}{'+' if sub else ''}" for d, sub in scope),
                "기본 등급": code_name(f.default_grade, session=s)}

    @staticmethod
    def _notify_changes(s, f: FmForm, before: dict, after: dict, ctx: ScreenContext) -> None:
        diffs = [f"{k}: {before[k]} → {after[k]}" for k in after if before.get(k) != after[k]]
        if not diffs:
            return
        emp = emp_of_user(ctx.user.user_seq, session=s)
        by = emp_label(emp, "short", session=s) if emp else (ctx.user.user_id or "")
        _notify("FM-FORM-CHANGE", admin_recipients(s, audit=True), {"ref_table": "fm_form", "ref_key": str(f.form_seq)},
                {"form_label": f"{f.form_name}({f.form_cd})", "changes": "; ".join(diffs), "by_label": by},
                dedup_key=f"form:{f.form_seq}:{uuid.uuid4().hex}", session=s)

    # ------------------------------------------------------------ 저장
    def _scope_final(self, s, f: FmForm | None, rows: list[dict]) -> list[dict]:
        """현재 사용 부서에 시트의 바뀐 행(A·U·D)을 겹친 최종 목록."""
        cur = {r["dept_cd"]: {"dept_cd": r["dept_cd"], "include_sub": r["include_sub"]} for r in (self._scope_rows(s, f) if f else [])}
        for r in rows:
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            d = s.get(OgDept, int(r["dept_seq"])) if r.get("dept_seq") else None
            cd = d.dept_cd if d else r.get("dept_cd")
            if not cd:
                raise Invalid("사용 범위의 부서를 고르십시오.", [_fe("dept_seq", "부서를 고르십시오.")])
            if st == "D":
                cur.pop(cd, None)
            else:
                cur[cd] = {"dept_cd": cd, "include_sub": bool(r.get("include_sub"))}
        return list(cur.values())

    def _data(self, s, head: dict, f: FmForm | None, scope_rows: list[dict]) -> dict:
        creating = f is None
        erp = (not creating) and code_name(f.form_kind, session=s) == "연동"
        d: dict = {"form_name": head.get("form_name"), "default_grade": head.get("default_grade"), "title_tpl": head.get("title_tpl"),
                   "title_editable": bool(head.get("title_editable")), "edit_scope": code_name(head.get("edit_scope"), session=s),
                   "quick_yn": bool(head.get("quick_yn")), "quick_order": head.get("quick_order"), "guide_text": head.get("guide_text"),
                   "remark": head.get("remark")}
        if head.get("sort_order") is not None:
            d["sort_order"] = head["sort_order"]
        if head.get("tpl_seq"):
            t = s.get(FmBodyTpl, int(head["tpl_seq"]))
            if t is None:
                raise Invalid("본문 틀을 찾을 수 없습니다.", [_fe("tpl_seq", "본문 틀을 찾을 수 없습니다.")])
            d["tpl_cd"] = t.tpl_cd
        if not erp:  # 연동 양식의 결재 금액 칸(erp)·복사 허용(꺼짐)은 고치지 않는다
            amt = (head.get("amount_src") or "").strip()
            d["amount_src"] = amt or None
            d["allow_copy"] = bool(head.get("allow_copy"))
        ry = head.get("retain_years")
        if ry not in (None, ""):
            ry = int(ry)
            if not (f is not None and f.retain_years is None and ry == env_int("sy.doc_retain_years", 10, session=s)):
                d["retain_years"] = ry
        mode = head.get("scope_mode") or SCOPE_ALL
        if mode not in (SCOPE_ALL, SCOPE_DEPT):
            raise Invalid("사용 범위는 전사·부서 지정입니다.", [_fe("scope_mode", "사용 범위는 전사·부서 지정입니다.")])
        if (erp or (not creating and code_name(f.form_kind, session=s) == "연동")) and (mode != SCOPE_ALL or scope_rows):
            raise Invalid("연동 양식은 ERP의 [결재상신]으로만 작성합니다. 사용 범위를 고칠 수 없습니다.", [_fe("scope_mode", "ERP의 [결재상신]으로만 작성합니다.")])
        d["draft_all"] = mode == SCOPE_ALL
        if mode == SCOPE_DEPT:
            final = self._scope_final(s, f, scope_rows)
            if not final:
                raise Invalid("부서 지정이면 부서를 하나 이상 넣으십시오.", [_fe("scope_mode", "부서를 하나 이상 넣으십시오.")])
            d["scope"] = final
        if creating:
            d["form_cd"] = (head.get("form_cd") or "").strip()
            d["form_kind"] = code_name(head.get("form_kind"), session=s)
            d["no_head"] = (head.get("no_head") or "").strip()
        return d

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        uid = ctx.user.user_seq
        head = head or {}
        errs = ctx.errors()
        scope_rows = [r for r in sheets.get("scope", []) if r.get("_state") in ("A", "U", "D")]
        try:
            if head.get("_state") == "A":
                data = self._data(s, head, None, scope_rows)
                res = form_save(data, user_seq=uid, session=s)
                form_seq = res["form_seq"]
            else:
                if not head.get("form_seq"):
                    raise Invalid("저장할 양식을 고르거나 [신규]로 만드십시오.")
                f = s.get(FmForm, int(head["form_seq"]))
                if f is None:
                    raise NotFound("양식을 찾을 수 없습니다. 다시 조회하십시오.")
                check_updated_at(f, head.get("updated_at"))
                before = self._snapshot(s, f)
                data = self._data(s, head, f, scope_rows)
                form_save(data, user_seq=uid, form_seq=f.form_seq, session=s)
                s.refresh(f)
                self._notify_changes(s, f, before, self._snapshot(s, f), ctx)
                form_seq = f.form_seq
        except Invalid as e:
            errs.items.extend(_rowed(e, "head", None))
        errs.raise_if_any()
        return {"key": {"form_seq": form_seq}, "message": "저장했습니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        form_delete(int(key["form_seq"]), session=ctx.session)
        return {"message": "양식을 삭제했습니다."}

    # ------------------------------------------------------------ 버튼
    def _doc(self, ctx: ScreenContext, key: dict | None) -> FmForm:
        f = ctx.session.get(FmForm, int((key or {}).get("form_seq") or 0))
        if f is None:
            raise Invalid("양식을 고르십시오.")
        return f

    def _set_use(self, ctx: ScreenContext, key: dict | None, use: bool) -> dict:
        s = ctx.session
        f = self._doc(ctx, key)
        before = self._snapshot(s, f)
        form_set_use(f.form_seq, use, session=s)
        s.refresh(f)
        self._notify_changes(s, f, before, self._snapshot(s, f), ctx)
        return {"message": "사용 안 함으로 바꿨습니다." if not use else "다시 사용합니다."}

    def action_disable(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._set_use(ctx, key, False)

    def action_enable(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._set_use(ctx, key, True)

    def action_copy_form(self, ctx: ScreenContext, key, rows, params) -> dict:
        """[복사하여 새 양식]: 일반 양식만(코드·번호 머리는 새로 받는다). 사용 범위는 함께 복사하고 직인·자주 쓰는 양식은 복사하지 않는다."""
        s = ctx.session
        f = self._doc(ctx, key)
        if code_name(f.form_kind, session=s) != "일반":
            raise Invalid("복사하여 새 양식은 일반 양식만 됩니다.")
        scope = self._scope_rows(s, f)
        name = (params.get("new_form_name") or "").strip() or f"{f.form_name} 사본"
        data = {"form_cd": (params.get("new_form_cd") or "").strip(), "form_name": name, "form_kind": "일반", "tpl_cd": s.get(FmBodyTpl, f.tpl_seq).tpl_cd,
                "no_head": (params.get("new_no_head") or "").strip(), "default_grade": f.default_grade,
                "retain_years": f.retain_years, "title_tpl": f.title_tpl, "title_editable": bool(f.title_editable),
                "edit_scope": code_name(f.edit_scope, session=s), "amount_src": f.amount_src, "allow_copy": bool(f.allow_copy),
                "draft_all": bool(f.draft_all), "scope": [{"dept_cd": r["dept_cd"], "include_sub": r["include_sub"]} for r in scope],
                "guide_text": f.guide_text, "remark": f.remark, "phase": f.phase}
        res = form_save(data, user_seq=ctx.user.user_seq, session=s)
        return {"message": f"'{name}'을(를) 만들었습니다.", "open": {"program_id": "02-01", "key": {"form_seq": res["form_seq"]}},
                "result": {"form_seq": res["form_seq"]}}

    def action_change_no_head(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        f = self._doc(ctx, key)
        before = self._snapshot(s, f)
        res = form_change_no_head(f.form_seq, (params.get("new_head") or "").strip(), params.get("reason"), user_seq=ctx.user.user_seq, session=s)
        s.refresh(f)
        self._notify_changes(s, f, before, self._snapshot(s, f), ctx)
        return {"message": f"오늘부터 완료되는 문서는 {res['no_head']}-{clock.today().year}-0001부터 번호를 받습니다. 이미 번호를 받은 문서는 그대로입니다.",
                "result": {"no_head": res["no_head"]}}

    def action_preview(self, ctx: ScreenContext, key, rows, params) -> dict:
        f = self._doc(ctx, key)
        tpl = tpl_get(f.tpl_seq, session=ctx.session)
        if tpl is None:
            raise Conflict("양식의 본문 틀이 없습니다.")
        return {"message": "빈 견본 본문입니다.", "result": {"body": _blank_body(tpl), "title": f.title_tpl}}

    # ------------------------------------------------------------ Jump
    def jump_to_rules(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-03", "cond": {"form_seq": (rows[0].get("form_seq") if rows else None)}}

    def jump_to_regs(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-04", "cond": {}}

    def jump_to_seals(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-02", "cond": {}}

