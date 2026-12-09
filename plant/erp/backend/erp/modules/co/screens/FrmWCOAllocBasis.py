"""배부기준등록 (ERP 06 5.7절, 3.6절) — 시트만 있는 입력 화면.

- 시트: 배부기준*, 자동계산여부, 제조배부사용, 판관배부사용, 프로젝트배부사용, 전사공통 판관배부 사용, 조합배부사용, 배부기준원천, 원천구분, 순서, 배부기준설명.
- 규칙(5.7절): 자동계산 기준은 시스템 행이라 지우지 못한다. 시스템 행은 이름·자동계산여부·배부기준원천을 고칠 수 없고(결산이 그 이름으로 집계 함수를 부른다),
  사용 칸(제조·판관·프로젝트·전사공통·조합)·순서·설명은 고칠 수 있다. 화면에서 더하는 기준은 자동계산이 아닌 수기 기준이다(값은 프로젝트배부기준등록에서 넣는다).
- 배부방법·배부기준값이 가리키는 기준은 지울 수 없다(`master_services.basis_in_use`) [자체].
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ..master_services import basis_in_use
from ..models import CoAllocBasis

COLS = [
    F("basis_seq", "배부기준", "int", hidden=True),
    F("basis_name", "배부기준", required=True, width=150),
    F("is_auto", "자동계산여부", "check", readonly=True, width=80),
    F("use_mfg", "제조배부사용", "check", width=80),
    F("use_sga", "판관배부사용", "check", width=80),
    F("use_pjt", "프로젝트배부사용", "check", width=100),
    F("use_corp_sga", "전사공통 판관배부 사용", "check", width=130),
    F("is_combo", "조합배부사용", "check", width=90),
    F("basis_source", "배부기준원천", readonly=True, width=120),
    F("source_kind", "원천구분", "code", major="8010", width=80),
    F("sort_no", "순서", "int", width=60),
    F("basis_desc", "배부기준설명", width=360),
    F("is_system", "시스템", "check", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
SYSTEM_LOCKED = {"basis_name": "배부기준", "source_kind": "원천구분"}


@screen("FrmWCOAllocBasis")
class AllocBasisScreen(Screen):
    name = "배부기준등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    sheets = [Sheet(id="sheet1", label="배부기준", key=["basis_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["co_alloc_basis"], key="basis_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = [{c.name: getattr(b, c.name, None) for c in COLS}
                for b in s.scalars(select(CoAllocBasis).order_by(CoAllocBasis.sort_no, CoAllocBasis.basis_seq))]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        erp_src = code("8010", "ERP", session=s)
        errs = Errors()
        final: dict[int, str] = {b.basis_seq: b.basis_name for b in s.scalars(select(CoAllocBasis))}
        for i, r in enumerate(rows):
            st = r.get("_state")
            b = s.get(CoAllocBasis, r.get("basis_seq")) if st in ("U", "D") else None
            if st == "D":
                final.pop(r.get("basis_seq"), None)
            elif st == "A":
                final[-(i + 1)] = (r.get("basis_name") or "").strip()
            elif st == "U" and b is not None:
                if b.is_system:  # 시스템 행: 이름·원천구분 고정
                    for f, label in SYSTEM_LOCKED.items():
                        if r.get(f) != getattr(b, f):
                            errs.add("sheet1", i, f, f"시스템 배부기준의 {label}은(는) 고칠 수 없습니다.")
                else:
                    final[b.basis_seq] = (r.get("basis_name") or "").strip()
        for i, r in enumerate(rows):  # 이름은 겹치지 않는다
            if r.get("_state") in ("A", "U"):
                nm = (r.get("basis_name") or "").strip()
                if list(final.values()).count(nm) > 1:
                    errs.add("sheet1", i, "basis_name", f"배부기준 {nm}이(가) 이미 있습니다.")
        errs.raise_if_any()

        def before_delete(b: CoAllocBasis, i: int) -> None:
            if b.is_system or b.is_auto:
                raise Conflict(f"{b.basis_name}은(는) 자동계산 기준(시스템 행)이라 지울 수 없습니다.")
            used = basis_in_use(s, b.basis_seq)
            if used:
                raise Conflict(f"{b.basis_name}은(는) {used}에 쓰여 지울 수 없습니다.")

        def after_apply(b: CoAllocBasis, row: dict, i: int) -> None:
            b.basis_name = (b.basis_name or "").strip()
            if row.get("_state") == "A":
                b.is_auto = False
                b.is_system = False
                b.basis_source = None
                b.source_kind = b.source_kind or erp_src
                if b.sort_no is None:
                    b.sort_no = int(s.scalar(select(func.max(CoAllocBasis.sort_no))) or 0) + 1 + i

        passed = []
        for r in rows:  # 시스템 행의 이름·원천구분은 apply가 건드리지 않게 뺀다(위에서 달라진 값을 이미 거절했다)
            b = s.get(CoAllocBasis, r.get("basis_seq")) if r.get("_state") == "U" else None
            if b is not None and b.is_system:
                r = {k: v for k, v in r.items() if k not in SYSTEM_LOCKED}
            passed.append(r)
        saved = save_rows(s, CoAllocBasis, passed, parent={}, fields=COLS, block="sheet1", serl=None, key=["basis_seq"],
                          before_delete=before_delete, after_apply=after_apply)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
