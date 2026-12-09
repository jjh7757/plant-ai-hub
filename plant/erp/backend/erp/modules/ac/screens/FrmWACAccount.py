"""계정과목등록 (ERP 05 5.8절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보.

머리 없이 시트 하나. 조회조건 `회계단위`는 설계서 그대로 두었으나 계정과목은 회사 전체가 쓰는 표(`ac_account`에 회계단위 칸이 없다)라
조건으로 거르지 않는다(회계 화면 공통의 코드권한 대상 표시). [자체]

규칙(5.8절)
- ① 전표에 쓰인 계정은 삭제할 수 없고 미사용으로만 바꾼다. 06 원가계정·02 예산구조·자동전표 설정 등이 가리키는 계정도 지울 수 없다.
  전표나 06·02가 쓰는 계정은 핵심 속성(계정대분류·잔액방향·비용구분·원가관리계정유형)을 바꿀 수 없고,
  전표가 쓴 계정은 관리항목1(계정세목의 뜻)도 바꿀 수 없다. [자체: 핵심 속성의 범위]
- ② 비용구분이 있는 계정은 코스트센터필수가 켜진다(저장 때 서버가 켠다).
- ③ 이름을 바꾸면 06 원가계정등록의 "명칭이 변경된 원가계정과목"으로 보인다(06이 `ac_account`의 이름을 읽어 비교한다 — 05는 이름만 고친다).
- 계정코드는 5자리 숫자(3.1절)이고 회사 안에서 하나뿐이다. 관리항목 1~4는 서로 달라야 하고, 필수여부는 그 칸에 관리항목이 있을 때만 켠다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from .. import master_services as ms
from .. import slip_services as ss
from ..models import AcAccount

ACCT_CODE_LEN = 5
CORE_FIELDS = (("acct_class", "계정대분류"), ("bal_side", "잔액방향"), ("cost_type", "비용구분"), ("cost_acct_kind", "원가관리계정유형"))

COLS = [
    F("acct_seq", "계정", "int", hidden=True),
    F("acct_code", "계정코드", required=True, key_edit=True, width=80),
    F("acct_name", "계정과목", required=True, width=160),
    F("acct_class", "계정대분류", "code", major="3009", required=True, width=80),
    F("bal_side", "잔액방향", "select", required=True, width=70, options=[{"value": "D", "label": "차"}, {"value": "C", "label": "대"}]),
    F("cost_type", "비용구분", "code", major="3001", width=70),
    F("cost_acct_kind", "원가관리계정유형", "code", major="3010", width=100),
    F("is_postable", "기표가능", "check", default=True, width=60),
    F("need_cust", "거래처필수", "check", width=70),
    F("need_cc", "코스트센터필수", "check", width=90),
    F("need_evidence", "증빙필수", "check", width=60),
    F("mgmt1_seq", "관리항목1", "help", help="ac_mgmt_item", width=110),
    F("mgmt1_req", "필수여부1", "check", width=60),
    F("mgmt2_seq", "관리항목2", "help", help="ac_mgmt_item", width=110),
    F("mgmt2_req", "필수여부2", "check", width=60),
    F("mgmt3_seq", "관리항목3", "help", help="ac_mgmt_item", width=110),
    F("mgmt3_req", "필수여부3", "check", width=60),
    F("mgmt4_seq", "관리항목4", "help", help="ac_mgmt_item", width=110),
    F("mgmt4_req", "필수여부4", "check", width=60),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("sort_no", "순서", "int", width=60),
    F("updated_by_nm", "최종작업자", readonly=True, width=80),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]


@screen("FrmWACAccount")
class AccountScreen(Screen):
    name = "계정과목등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit"),
        F("acct_class", "계정대분류", "code", major="3009"),
        F("acct_name", "계정과목명"),
        F("cost_type", "비용구분", "code", major="3001"),
        F("include_unused", "미사용 포함", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="계정과목", key=["acct_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["ac_account"], key="acct_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(AcAccount).order_by(AcAccount.sort_no, AcAccount.acct_code)
        if cond.get("acct_class"):
            q = q.where(AcAccount.acct_class == cond["acct_class"])
        if cond.get("cost_type"):
            q = q.where(AcAccount.cost_type == cond["cost_type"])
        if (cond.get("acct_name") or "").strip():
            q = q.where(AcAccount.acct_name.contains(cond["acct_name"].strip()))
        if not cond.get("include_unused"):
            q = q.where(AcAccount.use_yn == True)  # noqa: E712
        rows = []
        for a in s.scalars(q):
            r = {f.name: getattr(a, f.name, None) for f in COLS}
            r["updated_by_nm"] = ss.user_name(s, a.updated_by)
            rows.append(r)
        for n in range(1, 5):
            fill_help(s, rows, f"mgmt{n}_seq", "ac_mgmt_item")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen_codes: dict[str, int] = {}

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            if st == "A":
                cd = (row.get("acct_code") or "").strip()
                if not (cd.isdigit() and len(cd) == ACCT_CODE_LEN):
                    errs.add("sheet1", i, "acct_code", f"계정코드는 {ACCT_CODE_LEN}자리 숫자입니다.")
                else:
                    row["acct_code"] = cd
                    if s.scalars(select(AcAccount).where(AcAccount.acct_code == cd)).first() is not None or cd in seen_codes:
                        errs.add("sheet1", i, "acct_code", f"계정코드 {cd}가 이미 있습니다.")
                    seen_codes[cd] = i
            if row.get("bal_side") not in ("D", "C"):
                errs.add("sheet1", i, "bal_side", "잔액방향은 차(D)·대(C) 가운데 하나입니다.")
            items = [row.get(f"mgmt{n}_seq") for n in range(1, 5)]
            picked = [x for x in items if x]
            if len(picked) != len(set(picked)):
                errs.add("sheet1", i, "mgmt1_seq", "같은 관리항목을 두 번 넣을 수 없습니다.")
            for n in range(1, 5):
                if row.get(f"mgmt{n}_req") and not row.get(f"mgmt{n}_seq"):
                    errs.add("sheet1", i, f"mgmt{n}_req", f"관리항목{n}이 없는데 필수여부를 켤 수 없습니다.")
            if st == "U":
                a = s.get(AcAccount, row.get("acct_seq"))
                if a is not None:
                    lock = ms.account_core_lock(s, a.acct_seq)
                    if lock:
                        for f, label in CORE_FIELDS:
                            if not ms.same(row.get(f), getattr(a, f)):
                                errs.add("sheet1", i, f, f"{lock}이라 {label}을(를) 바꿀 수 없습니다. 사용여부만 끌 수 있습니다.")
                    if ms.account_slip_used(s, a.acct_seq) and not ms.same(row.get("mgmt1_seq"), a.mgmt1_seq):
                        errs.add("sheet1", i, "mgmt1_seq", "전표에 쓰인 계정은 관리항목1(계정세목)을 바꿀 수 없습니다.")

        def before_delete(a: AcAccount, i: int) -> None:
            reason = ms.account_delete_block(s, a.acct_seq)
            if reason:
                raise Conflict(f"계정 {a.acct_code} {a.acct_name}은(는) 지울 수 없습니다: {reason}. 사용여부를 끄십시오.")

        def after_apply(a: AcAccount, row: dict, i: int) -> None:
            if a.cost_type:  # 5.8절 ②: 비용구분이 있는 계정은 코스트센터필수
                a.need_cc = True
            if a.use_yn is None:
                a.use_yn = True
            if a.is_postable is None:
                a.is_postable = True

        saved = save_rows(s, AcAccount, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["acct_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
