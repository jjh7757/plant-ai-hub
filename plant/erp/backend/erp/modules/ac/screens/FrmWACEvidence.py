"""증빙등록 (ERP 05 5.10절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보.

증빙의 이름·순서·사용여부는 사용자정의코드 `3007`(소분류)에, 부가세구분·전자여부·기본부가세계정은 `ac_evidence`에 있다(6.8절).
이 화면은 둘을 한 행으로 보여 주고 한 번에 저장한다. 다른 모듈의 문서는 증빙을 코드값(`char(7)`)으로 저장하므로 새 증빙은
`3007` 소분류(`3007NNN`)를 만들어 그 코드값을 키로 속성을 단다. `기본 증빙(default_for_bill_kind)`은 세금계산서종류(3006)가 가리키는 값이라
이 화면이 건드리지 않는다.

규칙(설계서에는 화면 규칙이 없다 — 지시문의 "전표가 쓴 증빙은 삭제·핵심 속성 변경 불가"): 증빙을 쓰는 전표 행·다른 모듈 문서가 있으면 삭제할 수 없고
(사용여부만 끈다), 전표가 쓴 증빙은 부가세구분을 바꿀 수 없다. 증빙 이름은 중복할 수 없다. [자체]
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import codes
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...sy.models import SyMinorCode
from .. import master_services as ms
from ..models import AcAccount, AcEvidence

MAJOR = "3007"

COLS = [
    F("evidence_cd", "증빙코드", hidden=True),
    F("evidence_name", "증빙", required=True, width=200),
    F("vat_kind", "부가세구분", "code", major="3011", required=True, width=90),
    F("is_electronic", "전자여부", "check", width=60),
    F("vat_acct_seq", "기본부가세계정", "help", help="account", width=140),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("sort_no", "순서", "int", width=60),
]


@screen("FrmWACEvidence")
class EvidenceScreen(Screen):
    name = "증빙등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    sheets = [Sheet(id="sheet1", label="증빙", key=["evidence_cd"], columns=COLS)]
    change_log = ChangeLog(tables=["sy_minor_code"], key="evidence_cd")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        props = {e.evidence_cd: e for e in s.scalars(select(AcEvidence))}
        rows = []
        for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == MAJOR).order_by(SyMinorCode.sort_order, SyMinorCode.minor_cd)):
            e = props.get(m.minor_cd)
            rows.append({"evidence_cd": m.minor_cd, "evidence_name": m.minor_name, "vat_kind": e.vat_kind if e else None,
                         "is_electronic": bool(e.is_electronic) if e else False, "vat_acct_seq": e.vat_acct_seq if e else None,
                         "use_yn": bool(m.use_yn), "sort_no": m.sort_order})
        fill_help(s, rows, "vat_acct_seq", "account")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        cs = ctx.user.company_seq
        rows = [r for r in sheets.get("sheet1", []) if r.get("_state") in ("A", "U", "D")]
        errs = Errors()
        names = {m.minor_name: m.minor_cd for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == MAJOR))}
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "D":
                continue
            nm = (r.get("evidence_name") or "").strip()
            me = r.get("evidence_cd") or f"new{i}"
            if names.get(nm) not in (None, me):
                errs.add("sheet1", i, "evidence_name", f"같은 이름의 증빙이 있습니다: {nm}")
            names[nm] = me
            vat = r.get("vat_acct_seq")
            if vat and s.get(AcAccount, vat) is None:
                errs.add("sheet1", i, "vat_acct_seq", "없는 계정과목입니다.")
            if st == "U":
                e = s.get(AcEvidence, (cs, r.get("evidence_cd")))
                if e is not None and not ms.same(r.get("vat_kind"), e.vat_kind) and ms.evidence_slip_used(s, r["evidence_cd"]):
                    errs.add("sheet1", i, "vat_kind", "전표에 쓰인 증빙은 부가세구분을 바꿀 수 없습니다. 사용여부만 끌 수 있습니다.")
        errs.raise_if_any()

        last = s.scalar(select(func.max(SyMinorCode.minor_cd)).where(SyMinorCode.major_cd == MAJOR))
        serial = int(last[4:]) if last else 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                serial += 1
                if serial > 999:
                    raise Conflict("소분류는 999개까지입니다.")
                m = SyMinorCode(minor_cd=f"{MAJOR}{serial:03d}", major_cd=MAJOR)
                s.add(m)
                e = None
            else:
                m = s.get(SyMinorCode, str(r.get("evidence_cd")))
                if m is None or m.major_cd != MAJOR:
                    raise NotFound("이미 지워졌거나 없는 증빙입니다. 다시 조회하십시오.")
                e = s.get(AcEvidence, (cs, m.minor_cd))
            if st == "D":
                use = ms.evidence_use(s, m.minor_cd)
                if use:
                    raise Conflict(f"증빙 {m.minor_name}은(는) 지울 수 없습니다: {use}. 사용여부를 끄십시오.")
                if e is not None:
                    s.delete(e)
                s.delete(m)
                continue
            m.minor_name = (r.get("evidence_name") or "").strip()
            m.sort_order = r.get("sort_no")
            m.use_yn = True if r.get("use_yn") is None else bool(r.get("use_yn"))
            if e is None:
                e = AcEvidence(company_seq=cs, evidence_cd=m.minor_cd, vat_kind=r["vat_kind"])
                s.add(e)
            e.vat_kind = r["vat_kind"]
            e.is_electronic = bool(r.get("is_electronic"))
            e.vat_acct_seq = r.get("vat_acct_seq")
        s.flush()
        codes.invalidate()
        return {"key": None, "message": f"저장했습니다({len(rows)}건)."}
