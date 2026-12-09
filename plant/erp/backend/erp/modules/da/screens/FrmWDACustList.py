"""거래처조회 (ERP 01 5.53절).

- 조건: 거래처명, 사업자번호, 거래처종류, 거래처분류, 국내외구분, 거래상태, 담당부서. 거래처종류는 하나만 고른다
  (한 종류를 가진 거래처를 모두 찾는다).
- 행을 두 번 누르면 거래처등록이 그 거래처로 열린다(Jump `to_cust`, 응답 `{program_id, key: {cust_seq}}`).
- 코드권한(거래처, 8.2절)은 2차 판정이라 `HelpRequest.code_auth`와 같은 자리가 생기면 거른다. 1차는 제한 없음.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ..models import DaCust, DaCustKind

COLS = [
    F("cust_seq", "거래처", "int", hidden=True),
    F("cust_cd", "거래처코드", width=100),
    F("cust_name", "거래처명", width=200),
    F("biz_reg_no", "사업자번호"),
    F("ceo_name", "대표자"),
    F("cust_kinds", "거래처종류"),
    F("cust_class", "거래처분류", "code", major="1102"),
    F("domestic_kind", "국내외구분", "code", major="1103"),
    F("trade_status", "거래상태", "code", major="1104"),
    F("charge_dept_seq", "담당부서", "help", help="dept"),
    F("charge_emp_seq", "담당자", "help", help="emp"),
    F("email", "대표이메일", width=180),
    F("tel", "전화"),
]


@screen("FrmWDACustList")
class CustListScreen(Screen):
    name = "거래처조회"
    kind = "조회"
    cond = [
        F("cust_name", "거래처명"),
        F("biz_reg_no", "사업자번호"),
        F("cust_kind", "거래처종류", "code", major="1101"),
        F("cust_class", "거래처분류", "code", major="1102"),
        F("domestic_kind", "국내외구분", "code", major="1103"),
        F("trade_status", "거래상태", "code", major="1104"),
        F("charge_dept_seq", "담당부서", "help", help="dept"),
    ]
    jumps = [Jump(id="to_cust", label="거래처등록", target="FrmWDACust", **{"from": "list"})]
    sheets = [Sheet(id="list", label="거래처", key=["cust_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, dblclick_jump="to_cust")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(DaCust).order_by(DaCust.cust_cd)
        if cond.get("cust_name"):
            q = q.where(DaCust.cust_name.contains(cond["cust_name"]))
        if cond.get("biz_reg_no"):
            q = q.where(DaCust.biz_reg_no == cond["biz_reg_no"].replace("-", ""))
        for f in ("cust_class", "domestic_kind", "trade_status", "charge_dept_seq"):
            if cond.get(f):
                q = q.where(getattr(DaCust, f) == cond[f])
        if cond.get("cust_kind"):
            q = q.where(DaCust.cust_seq.in_(select(DaCustKind.cust_seq).where(DaCustKind.cust_kind == cond["cust_kind"])))
        custs = list(s.scalars(q))
        kinds: dict[int, list[str]] = {}
        if custs:
            for k in s.scalars(select(DaCustKind).where(DaCustKind.cust_seq.in_([c.cust_seq for c in custs]))
                               .order_by(DaCustKind.cust_kind)):
                kinds.setdefault(k.cust_seq, []).append(code_name(k.cust_kind) or k.cust_kind)
        rows = []
        for c in custs:
            r = {f.name: getattr(c, f.name, None) for f in COLS}
            r["cust_kinds"] = ", ".join(kinds.get(c.cust_seq, []))  # 거래처종류(쉼표로)
            rows.append(r)
        fill_help(s, rows, "charge_dept_seq", "dept")
        fill_help(s, rows, "charge_emp_seq", "emp")
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_cust(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 거래처를 거래처등록에서 연다. 조회 화면에서 있는 문서를 여는 모양(규격 2절 ②)."""
        if not rows or not rows[0].get("cust_seq"):
            raise NotFound("열 거래처를 고르십시오.")
        if ctx.session.get(DaCust, int(rows[0]["cust_seq"])) is None:
            raise NotFound("거래처가 없습니다. 다시 조회하십시오.")
        return {"key": {"cust_seq": int(rows[0]["cust_seq"])}}
