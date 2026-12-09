"""05-18 외부입회자등록 (MES 05 5.26절, 6.4절 `qi_witness`, 7.3절, 8.1~8.3절).

- 설정 화면, 시트 하나. 입회자 한 명 = 한 줄. 지우지 않고 `사용`을 끈다(통지 기록이 가리킨다).
- 저장 규칙: 성명·소속(`md_cust`)·주체 필수, 주체는 공인검사원·발주처만, 메일·연락처 형식. 기능 `QI.NOTICE`. 바뀐 내용은 데이터 변경 기록에 남는다(모델 `__change_log__`).
- 연락처·메일은 개인 정보라 이 화면에서만 보인다(8.3절). 서명 견본 첨부 묶음은 이 화면에서 올리지 않는다(화면 틀의 첨부 탭은 머리가 있는 화면용): 있는지만 `서명 견본 첨부`로 보인다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import NotFound
from plant_common.screen import F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...sy import attach_services as att
from .. import cert_services as cs
from ..models import QiWitness
from ._common import require_func, truth

PID = "05-18"
FUNC = "QI.NOTICE"

COLS = [
    F("witness_seq", "입회자번호", "int", readonly=True, width=80),
    F("witness_name", "성명", required=True, width=100),
    F("cust_seq", "소속", "help", help="cust", required=True, width=160),
    F("insp_party", "주체", "code", major="6032", required=True, width=90),
    F("cert_text", "자격·직위", width=160),
    F("phone", "연락처", width=110),
    F("email", "메일", width=160),
    F("has_sign", "서명 견본 첨부", "check", readonly=True, width=90),
    F("pjt_no", "프로젝트", width=110),
    F("use_yn", "사용", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]


@screen(PID)
class WitnessScreen(Screen):
    module = "qi"
    name = "외부입회자등록"
    kind = "설정"
    sheets = [Sheet(id="witness", label="외부 입회자", key=["witness_seq"], columns=COLS, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for w in s.scalars(select(QiWitness).order_by(QiWitness.insp_party, QiWitness.witness_name, QiWitness.witness_seq)):
            r = {c.name: getattr(w, c.name, None) for c in COLS if c.name != "has_sign"}
            r["has_sign"] = bool(w.sign_attach_group_seq and att.attach_list(w.sign_attach_group_seq, session=s))
            rows.append(r)
        fill_help(s, rows, "cust_seq", "cust")
        return {"head": None, "sheets": {"witness": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("witness", []) if r.get("_state") in ("A", "U")]
        if not rows:
            return {"key": None, "message": "저장할 내용이 없습니다."}
        require_func(ctx, FUNC, "외부 입회자를 저장할")
        for i, r in enumerate(rows):
            data = {k: r.get(k) for k in cs.WITNESS_FIELDS}
            data["use_yn"] = truth(r.get("use_yn", True))
            if r["_state"] == "U":
                w = s.get(QiWitness, r.get("witness_seq")) if r.get("witness_seq") else None
                if w is None:
                    raise NotFound("이미 지워졌거나 없는 입회자입니다. 다시 조회하십시오.")
                check_updated_at(w, r.get("updated_at"))
                cs.witness_save(data, w.witness_seq, block="witness", row=i, session=s)
            else:
                cs.witness_save(data, None, block="witness", row=i, session=s)
        return {"key": None, "message": f"저장했습니다({len(rows)}건)."}
