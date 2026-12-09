"""01-05 조직 관리 (설계서 01 5.5절, 4.4절, 7.3·7.7절) — 왼쪽 부서 트리 + 오른쪽 부서 정보·이력·구성원, 위쪽 사업부 시트.

- 왼쪽 시트 `tree`(`select_query`): 사업부(level 0) > 부서(level 1…)를 **기준일의 부서 이력**으로 그린다. `level` 칸과 들여쓴 이름(`tree_name`)으로
  보인다. 종료 부서는 `종료 부서 보기`를 켜야 나오고 이름 뒤에 `(종료)`가 붙는다(회색 표시는 이 틀에 없어 글로). 행의 키는 `node_id`(`B:사업부seq`·`D:부서seq`).
- 오른쪽 머리: 부서코드·부서명·상위 부서·사업부·사용여부는 기준일의 이력 값, 종료일·후속 부서·비고는 현재 값. **후속 부서와 비고만 입력**이다(규칙 1·2, 나머지는
  ERP가 원천이라 요청 값을 무시한다).
- 후속 부서: 종료된 부서에만, 자기 자신·순환은 안 된다(규칙 1). 바꾸면 감사 기록(`후속부서지정`)을 남긴다(규칙 2). 06의 일별 스냅샷은 건드리지 않는다.
- 위쪽 사업부 시트 `biz`는 코드·이름·사용여부(모두 읽기 전용)다(규칙 3).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import F, Head, Layout, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ..models import SyBizUnit, SyDept, SyDeptHist, SyUser, SyUserHist
from ..org import dept_name_at, would_cycle
from ..services import audit

INDENT = "　"  # 들여쓰기(전각 공백: 화면에서 줄어들지 않는다)

TREE_COLS = [
    F("node_id", "노드", hidden=True),
    F("dept_seq", "부서", "int", hidden=True),
    F("level", "단계", "int", hidden=True),
    F("tree_name", "부서", readonly=True, width=220),
    F("dept_cd", "코드", readonly=True, width=70),
    F("use_yn", "사용", "check", readonly=True, width=50),
]
BIZ_COLS = [
    F("biz_unit_seq", "사업부", "int", hidden=True),
    F("biz_unit_cd", "사업부코드", readonly=True, width=90),
    F("biz_unit_name", "사업부명", readonly=True, width=160),
    F("use_yn", "사용여부", "check", readonly=True, width=70),
]
HEAD_FIELDS = [
    F("dept_seq", "부서", "int", hidden=True),
    F("dept_cd", "부서코드", readonly=True),
    F("dept_name", "부서명", readonly=True),
    F("up_dept_seq", "상위 부서", "help", help="dept", readonly=True),
    F("biz_unit_seq", "사업부", "help", help="biz_unit", readonly=True),
    F("use_yn", "사용여부", "check", readonly=True),
    F("closed_on", "종료일", "date", readonly=True),
    F("succ_dept_seq", "후속 부서", "help", help="dept"),
    F("remark", "비고", width=3),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
HIST_COLS = [
    F("dept_hist_seq", "이력", "int", hidden=True),
    F("valid_from", "유효시작일", "date", readonly=True, width=100),
    F("valid_to", "유효종료일", "date", readonly=True, width=100),
    F("dept_name", "부서명", readonly=True, width=140),
    F("up_dept_name", "상위 부서", readonly=True, width=140),
    F("biz_unit_name", "사업부", readonly=True, width=110),
    F("use_yn", "사용여부", "check", readonly=True, width=70),
    F("cause", "원인", readonly=True, width=70),
]
MEMBER_COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=80),
    F("user_name", "이름", readonly=True, width=90),
    F("grade_cd", "직급", "code", major="1003", readonly=True, width=70),
    F("duty_cd", "직책", "code", major="1004", readonly=True, width=70),
    F("emp_status_cd", "재직구분", "code", major="1001", readonly=True, width=70),
]


def _ro_sheet(sid: str, label: str, key: str, cols: list, **kw) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


def tree_rows(s, d: date, include_closed: bool) -> list[dict]:
    """기준일의 부서 이력으로 만든 트리 행(사업부 > 부서 > 하위 부서, 깊이 우선)."""
    hist = {h.dept_seq: h for h in s.scalars(select(SyDeptHist).where(SyDeptHist.valid_from <= d, SyDeptHist.valid_to >= d))}
    depts = {x.dept_seq: x for x in s.scalars(select(SyDept))}
    shown = {seq: h for seq, h in hist.items() if h.use_yn or include_closed}

    def visible_parent(h: SyDeptHist) -> int | None:
        """보이지 않는 상위(숨긴 종료 부서)는 건너뛰어 가장 가까운 보이는 상위."""
        up, seen = h.up_dept_seq, set()
        while up is not None and up not in shown and up not in seen:
            seen.add(up)
            uh = hist.get(up)
            up = uh.up_dept_seq if uh else None
        return up if up in shown else None

    kids: dict[int | None, list[int]] = {}
    for seq, h in shown.items():
        kids.setdefault(visible_parent(h), []).append(seq)

    def order(seq: int) -> tuple:
        return (depts[seq].sort_no if seq in depts else 0, shown[seq].dept_name)

    rows: list[dict] = []

    def walk(seq: int, level: int, seen: set[int]) -> None:
        if seq in seen:
            return
        seen.add(seq)
        h = shown[seq]
        dept = depts.get(seq)
        rows.append({"node_id": f"D:{seq}", "dept_seq": seq, "level": level,
                     "tree_name": INDENT * level + h.dept_name + ("" if h.use_yn else " (종료)"),
                     "dept_cd": dept.dept_cd if dept else None, "use_yn": bool(h.use_yn)})
        for c in sorted(kids.get(seq, []), key=order):
            walk(c, level + 1, seen)

    seen: set[int] = set()
    roots_by_bu: dict[int, list[int]] = {}
    for seq in kids.get(None, []):
        roots_by_bu.setdefault(shown[seq].biz_unit_seq, []).append(seq)
    for bu in s.scalars(select(SyBizUnit).order_by(SyBizUnit.sort_no, SyBizUnit.biz_unit_seq)):
        roots = sorted(roots_by_bu.get(bu.biz_unit_seq, []), key=order)
        if not roots:
            continue
        rows.append({"node_id": f"B:{bu.biz_unit_seq}", "dept_seq": None, "level": 0, "tree_name": bu.biz_unit_name,
                     "dept_cd": bu.biz_unit_cd, "use_yn": bool(bu.use_yn)})
        for r in roots:
            walk(r, 1, seen)
    return rows


@screen("01-05")
class OrgScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET02"
    in_menu = True
    name = "조직 관리"
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["tree"], left_width=320)
    cond = [F("base_date", "기준일", "date", default="today"), F("include_closed", "종료 부서 보기", "check")]
    head = Head(key=["dept_seq"], fields=HEAD_FIELDS)
    sheets = [
        _ro_sheet("biz", "사업부", "biz_unit_seq", BIZ_COLS),
        _ro_sheet("hist", "부서 이력", "dept_hist_seq", HIST_COLS),
        _ro_sheet("members", "구성원", "user_seq", MEMBER_COLS),
        _ro_sheet("tree", "부서 트리", "node_id", TREE_COLS, select_query=True),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        d = cond.get("base_date") or clock.today()
        if not key:
            biz = [{c.name: getattr(b, c.name) for c in BIZ_COLS} for b in s.scalars(
                select(SyBizUnit).order_by(SyBizUnit.sort_no, SyBizUnit.biz_unit_seq))]
            return {"head": None, "sheets": {"tree": {"rows": tree_rows(s, d, bool(cond.get("include_closed")))},
                                               "biz": {"rows": biz}}}
        seq = self._dept_seq(key)
        if seq is None:  # 사업부 노드를 골랐다
            return {"head": None, "sheets": {"hist": {"rows": []}, "members": {"rows": []}}}
        dept = s.get(SyDept, seq)
        if dept is None:
            raise NotFound("부서가 없습니다.")
        return {"head": self._head(s, dept, d), "sheets": {"hist": {"rows": self._hist(s, dept)},
                                                          "members": {"rows": self._members(s, dept, d)}}}

    @staticmethod
    def _dept_seq(key: dict) -> int | None:
        if key.get("dept_seq") is not None:
            return int(key["dept_seq"])
        node = str(key.get("node_id") or "")
        if node.startswith("D:") and node[2:].isdigit():
            return int(node[2:])
        return None

    def _head(self, s, dept: SyDept, d: date) -> dict:
        h = s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == dept.dept_seq, SyDeptHist.valid_from <= d,
                                               SyDeptHist.valid_to >= d)).first()
        row = {"dept_seq": dept.dept_seq, "dept_cd": dept.dept_cd, "dept_name": h.dept_name if h else dept.dept_name,
               "up_dept_seq": h.up_dept_seq if h else dept.up_dept_seq, "biz_unit_seq": h.biz_unit_seq if h else dept.biz_unit_seq,
               "use_yn": bool(h.use_yn if h else dept.use_yn), "closed_on": dept.closed_on, "succ_dept_seq": dept.succ_dept_seq,
               "remark": dept.remark, "updated_at": dept.updated_at}
        for f in ("up_dept_seq", "succ_dept_seq"):
            fill_help(s, [row], f, "dept")
        return fill_help(s, [row], "biz_unit_seq", "biz_unit")[0]

    def _hist(self, s, dept: SyDept) -> list[dict]:
        bus = {b.biz_unit_seq: b.biz_unit_name for b in s.scalars(select(SyBizUnit))}
        rows = []
        for h in s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == dept.dept_seq).order_by(SyDeptHist.valid_from.desc())):
            rows.append({"dept_hist_seq": h.dept_hist_seq, "valid_from": h.valid_from, "valid_to": h.valid_to,
                         "dept_name": h.dept_name,
                         "up_dept_name": dept_name_at(s, h.up_dept_seq, h.valid_from) if h.up_dept_seq else None,
                         "biz_unit_name": bus.get(h.biz_unit_seq), "use_yn": bool(h.use_yn), "cause": h.cause})
        return rows

    def _members(self, s, dept: SyDept, d: date) -> list[dict]:
        """기준일에 그 부서에 속했던 사람(소속 이력 기준, 직급·직책·재직구분도 그날의 값)."""
        q = (select(SyUser, SyUserHist).join(SyUserHist, SyUserHist.user_seq == SyUser.user_seq)
             .where(SyUserHist.dept_seq == dept.dept_seq, SyUserHist.valid_from <= d, SyUserHist.valid_to >= d,
                    SyUser.is_deleted == False).order_by(SyUser.login_id))  # noqa: E712
        return [{"user_seq": u.user_seq, "emp_no": u.emp_no, "user_name": u.user_name, "grade_cd": h.grade_cd,
                 "duty_cd": h.duty_cd, "emp_status_cd": h.emp_status_cd} for u, h in s.execute(q).all()]

    # ---------- 저장: 후속 부서·비고만 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        seq = (head or {}).get("dept_seq")
        if not seq:
            raise Invalid("왼쪽에서 부서를 고르십시오.")
        dept = s.get(SyDept, int(seq))
        if dept is None:
            raise NotFound("부서가 없습니다.")
        check_updated_at(dept, head.get("updated_at"))
        remark = (head.get("remark") or "").strip() or None
        if remark and len(remark) > 200:
            raise Invalid("비고는 200자까지입니다.")
        new_succ = head.get("succ_dept_seq")
        old_succ = dept.succ_dept_seq
        if new_succ != old_succ:
            if new_succ is not None:
                target = s.get(SyDept, int(new_succ))
                if target is None:
                    raise NotFound("후속 부서가 없습니다.")
                if dept.use_yn:
                    raise Conflict("후속 부서는 종료된 부서에만 넣을 수 있습니다.")
                if target.dept_seq == dept.dept_seq:
                    raise Conflict("자기 자신을 후속 부서로 정할 수 없습니다.")
                if would_cycle(s, dept.dept_seq, target.dept_seq):
                    raise Conflict("후속 부서가 순환을 이루어 정할 수 없습니다.")
            dept.succ_dept_seq = new_succ
            s.flush()
            audit("후속부서지정", "sy_dept", dept.dept_seq, f"{dept.dept_cd} {dept.dept_name}",
                  {"succ_dept": self._label(s, old_succ)}, {"succ_dept": self._label(s, new_succ)}, session=s)
        dept.remark = remark
        s.flush()
        return {"key": {"node_id": f"D:{dept.dept_seq}", "dept_seq": dept.dept_seq}, "message": "저장했습니다."}

    @staticmethod
    def _label(s, seq: int | None) -> str | None:
        d = s.get(SyDept, seq) if seq else None
        return f"{d.dept_cd} {d.dept_name}" if d else None
