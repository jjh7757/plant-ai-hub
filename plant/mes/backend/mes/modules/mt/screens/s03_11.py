"""03-11 식별표라벨 (MES 03 5.23절) — 출력 화면. 라벨 종류(식별표·피스·생산 Lot)와 번호를 넣어 조회하면 라벨에 찍을 값이 보이고, [출력]이 PDF 주소를 연다.

- 조회조건: 라벨 종류★, 번호★(쉼표로 여러 개, 50개까지).
- [출력]: `GET /api/v1/mes/mt/labels?kind=&no=`(`mt/print_api.py`)를 `open_url`로 돌려준다. 그 주소를 여는 것이 출력이다(출력 횟수와 01 프로그램 사용 기록).
  화면의 출력 권한(`can_print`)이 있어야 한다. 크기는 `mt.label_size`.
- 바코드는 QR 대신 Code 128이다(`label.py` 머리말).
"""

from __future__ import annotations

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen

from .. import label
from ._common import need_read_plant, scope_of

COLS = [
    F("kind_key", "종류 키", hidden=True),
    F("label_kind", "라벨", readonly=True, width=90),
    F("label_no", "번호", readonly=True, width=190),
    F("item_no", "품번", readonly=True, width=150),
    F("item_name", "품명", readonly=True, width=150),
    F("heat_no", "용해번호(제조 Lot)", readonly=True, width=120),
    F("lot_no", "LotNo·계획", readonly=True, width=130),
    F("qty_text", "수량·길이", readonly=True, width=110),
    F("print_count", "출력 횟수", "int", readonly=True, width=70),
]


@screen("03-11")
class LabelScreen(Screen):
    module = "mt"
    name = "식별표라벨"
    kind = "조회"
    cond = [
        F("label_kind", "라벨 종류", "select", required=True, default="식별표",
          options=[Option(value="식별표", label="식별표"), Option(value="피스", label="피스"), Option(value="생산Lot", label="생산 Lot")]),
        F("label_no", "번호(쉼표로 여러 개)", required=True),
    ]
    sheets = [Sheet(id="label", label="라벨", key=["label_no"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="print", label="출력", need="read", scope="rows")]

    def _infos(self, ctx: ScreenContext, kind: str, nos: list[str]) -> list[dict]:
        sc = scope_of(ctx)
        out = []
        for no in nos:
            info = label.label_info(ctx.session, kind, no)
            if info is None:
                raise NotFound(f"없는 번호입니다: {no}")
            need_read_plant(ctx, info["plant_seq"])
            grade = info.get("sec_grade")
            if grade is not None and grade not in sc.grades:
                raise Forbidden(f"{no}: 등급이 열람 상한을 넘어 볼 수 없습니다.")
            out.append(info)
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        kind = cond.get("label_kind") or "식별표"
        nos = [x.strip() for x in str(cond.get("label_no") or "").split(",") if x.strip()]
        if not nos or len(nos) > label.MAX_NOS:
            raise Invalid(f"번호를 1~{label.MAX_NOS}개 넣으십시오.")
        return {"head": None, "sheets": {"label": {"rows": [label.row_of(i) for i in self._infos(ctx, kind, nos)]}}}

    def action_print(self, ctx, key, rows, params) -> dict:
        if not ctx.auth.can_print:
            raise Forbidden("이 화면의 출력 권한이 없습니다.")
        nos = [r["label_no"] for r in rows if r.get("label_no")]
        if not nos:
            raise Invalid("출력할 라벨을 먼저 고르십시오.")
        kinds = {r.get("kind_key") for r in rows if r.get("label_no")}
        if len(kinds) != 1:
            raise Invalid("한 번에 한 종류의 라벨만 출력합니다.")
        first = kinds.pop()
        return {"message": "라벨 PDF를 엽니다.", "open_url": f"/api/v1/mes/mt/labels?kind={first}&no={','.join(nos)}"}
