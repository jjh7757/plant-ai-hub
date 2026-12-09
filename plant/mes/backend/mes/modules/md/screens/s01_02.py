"""01-02 공장정보 (MES 01 5.2절, 7.2·7.4절).

- 시트만 있는 입력 화면. 행은 IF-MES-01 사업단위 수신(생산여부가 켜진 사업단위)으로만 생기므로 추가·삭제가 없다(서버도 막는다).
- ERP 칸(사업단위코드·공장명·사용여부)은 회색이고, 고치는 칸은 `공장 약호`·`POP 사용`·`비고`뿐이다.
- 공장 약호는 영문 대문자·숫자 1~5자이고 공장 사이에 유일하다(단말번호 채번의 (C)).
- `POP 사용`을 끄면 그 공장 단말의 POP 세션을 모두 끝낸다(단말 상태는 그대로, 로그인은 단말 확인 ④가 막는다). ERP에서 사용여부가 꺼진
  공장은 `POP 사용`을 켤 수 없다(수신 때 꺼지는 것과 같은 규칙).
- 조회는 읽기 공장만, 저장은 쓰기 공장만(7.2절). 조회조건: 공장명, ☐사용 안 함 포함.
- 설계서 밖의 구현 결정: 작업반 수 = 사용 중인 작업반, 단말 수 = `폐기`를 뺀 단말, 최종 수신일시 = 원천 변경시각(`erp_changed_at`)(12절).
"""

from __future__ import annotations

import re

from sqlalchemy import func, select

from plant_common.errors import Errors
from plant_common.screen import F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ...sy.models import SyPopTerminal
from ..admin_services import end_pop_sessions, term_count_by_plant
from ..models import MdCrew, MdPlant
from ._common import audit_cols, fill_audit, need_write_plant, read_plants, truth

PID = "01-02"
ABBR = re.compile(r"^[A-Z0-9]{1,5}$")

COLS = [
    F("plant_seq", "공장", "int", hidden=True),
    F("biz_unit_cd", "사업단위코드", readonly=True, width=90),
    F("plant_name", "공장명", readonly=True, width=150),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
    F("plant_abbr", "공장 약호", required=True, width=80),
    F("pop_use_yn", "POP 사용", "check", width=70),
    F("crew_count", "작업반 수", "int", readonly=True, width=70),
    F("term_count", "단말 수", "int", readonly=True, width=70),
    F("erp_changed_at", "최종 수신일시", "datetime", readonly=True, width=140),
    F("remark", "비고", width=200),
    *audit_cols(),
]


def plant_rows(s, plants: list[MdPlant]) -> list[dict]:
    """공장 행(01-02·01-18 공장 탭이 함께 쓴다)."""
    seqs = [p.plant_seq for p in plants]
    crews = {p: n for p, n in s.execute(select(MdCrew.plant_seq, func.count()).where(MdCrew.plant_seq.in_(seqs or [-1]),
                                                                                   MdCrew.use_yn == True)  # noqa: E712
                                        .group_by(MdCrew.plant_seq))}
    terms = term_count_by_plant(s, seqs)
    rows = [{"plant_seq": p.plant_seq, "biz_unit_cd": p.biz_unit_cd, "plant_name": p.plant_name, "use_yn": p.use_yn,
             "plant_abbr": p.plant_abbr, "pop_use_yn": p.pop_use_yn, "crew_count": crews.get(p.plant_seq, 0),
             "term_count": terms.get(p.plant_seq, 0), "erp_changed_at": p.erp_changed_at, "remark": p.remark}
            for p in plants]
    return fill_audit(s, rows, plants)


@screen(PID)
class PlantScreen(Screen):
    module = "md"
    name = "공장정보"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("plant_name", "공장명"), F("include_unused", "사용 안 함 포함", "check")]
    sheets = [Sheet(id="plant", label="공장", key=["plant_seq"], columns=COLS, row_add=False, row_delete=False)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(MdPlant).where(MdPlant.plant_seq.in_(read_plants(ctx) or [-1]), MdPlant.erp_deleted == False)  # noqa: E712
        if not cond.get("include_unused"):
            q = q.where(MdPlant.use_yn == True)  # noqa: E712
        name = (cond.get("plant_name") or "").strip()
        if name:
            q = q.where(MdPlant.plant_name.contains(name))
        plants = list(s.scalars(q.order_by(MdPlant.biz_unit_cd)))
        return {"head": None, "sheets": {"plant": {"rows": plant_rows(s, plants)}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        rows = sheets.get("plant", [])
        plan: list[tuple[MdPlant, dict, int]] = []
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                errs.add("plant", i, None, "공장은 ERP 사업단위 수신(IF-MES-01)으로만 생깁니다. 행을 추가할 수 없습니다.")
            elif st == "D":
                errs.add("plant", i, None, "공장은 지울 수 없습니다. ERP에서 사용여부를 끄면 수신됩니다.")
            elif st == "U":
                p = s.get(MdPlant, r.get("plant_seq")) if r.get("plant_seq") else None
                if p is None or p.erp_deleted:
                    errs.add("plant", i, "plant_seq", "없는 공장입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, p.plant_seq)  # 7.2절: 쓰기 공장이 아니면 거절
                check_updated_at(p, r.get("updated_at"))
                plan.append((p, r, i))
        errs.raise_if_any()

        final_abbr: dict[int, str] = {}
        for p, r, i in plan:
            abbr = (r.get("plant_abbr") or "").strip()
            r["plant_abbr"] = abbr
            if not ABBR.match(abbr):
                errs.add("plant", i, "plant_abbr", "공장 약호는 영문 대문자·숫자 1~5자입니다.")
            final_abbr[p.plant_seq] = abbr
            if truth(r.get("pop_use_yn")) and not p.pop_use_yn and not p.use_yn:
                errs.add("plant", i, "pop_use_yn", "ERP에서 사용하지 않는 공장은 POP 사용을 켤 수 없습니다.")
        # 공장 사이 유일: 이번 저장에서 바뀌는 공장은 새 값, 나머지는 저장된 값으로 비교한다
        stored = {pl.plant_seq: pl.plant_abbr for pl in s.scalars(select(MdPlant))}
        stored.update(final_abbr)
        for p, r, i in plan:
            a = final_abbr[p.plant_seq]
            if a and sum(1 for seq, v in stored.items() if v == a) > 1:
                errs.add("plant", i, "plant_abbr", f"공장 약호 {a}이(가) 다른 공장과 겹칩니다.")
        errs.raise_if_any()

        ended = 0
        for p, r, i in plan:
            was_on = bool(p.pop_use_yn)
            apply(p, r, self.sheet("plant").columns, is_new=False)
            if was_on and not p.pop_use_yn:
                terms = list(s.scalars(select(SyPopTerminal.term_seq).where(SyPopTerminal.plant_seq == p.plant_seq)))
                ended += end_pop_sessions(s, term_seqs=terms, end_kind="강제", by=ctx.user.user_seq)
        s.flush()
        msg = f"저장했습니다({len(plan)}건)."
        if ended:
            msg += f" POP 사용을 끈 공장의 POP 세션 {ended}개를 끝냈습니다."
        return {"key": None, "message": msg}

