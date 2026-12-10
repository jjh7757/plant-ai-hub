"""재작업지시 (ERP 04 5.4.8절, 7.8절, 9.1절 IF-MES-08) — 처리 화면(팝업). 머리 + 재작업 공정 시트.

- 여는 곳 둘이 `init.head`를 채워 연다(시트 `steps`는 비워 둔다. 기본 공정은 [기본공정가져오기]가 채운다).
  ① 작업실적불량수량조회의 [재작업지시]: `orig_wo_seq`·`orig_wo_no`·`src_result_seq`·`item_seq`·`pjt_seq`·`unit_seq`·`wbs_key`·`bad_qty`·`rest_qty`.
  ② 부적합조회의 [재작업지시]: `orig_wo_seq`(부적합의 작업지시)·`orig_wo_no`·`ncr_seq`·`ncr_no`·`item_seq`·`pjt_seq`·`unit_seq`·`wbs_key`·`proc_seq`·`disp_kind`·`ncr_qty`·`target_desc`.
  서버는 머리의 `orig_wo_seq`·`ncr_seq`·`src_result_seq` 세 키만 믿고 나머지(부적합 상태·처리유형확정·잔량·프로젝트)는 DB에서 다시 읽어 검사한다(`rework_services.check_origin`).
- 머리 값은 모두 읽기 전용이다. 시트(순서·공정*·워크센터*·지시수량*·작업예정일*·비고)에서 공정을 더하고 지울 수 있다.
- [기본공정가져오기]: 원작업지시의 공정과 그 뒤의 검사 공정을 새 행으로(지시수량은 불량 실적의 잔량, 부적합이면 대상수량, 없으면 원작업지시수량).
- [재작업지시생성]: 시트의 공정마다 작업구분 `재작업` 작업지시를 원작업지시와 같은 생산계획 아래 만들고 작업지시마다 IF-MES-08(`interfaces/rework.py`)을 쌓는다.
  부적합에서 열었으면 `qc_ncr.rework_wo_seq`에 첫 작업지시를 적는다. 재작업 작업지시의 실적은 생산입고 대상이 아니다(5.4.8절).
- [닫기]는 화면 틀의 팝업 닫기라 서버에 버튼을 두지 않는다. 조회 버튼도 없다(`query`는 `key`로 머리만 읽는다).
"""

from __future__ import annotations

from decimal import Decimal

from plant_common import clock
from plant_common.errors import Conflict
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import rework_services as rw

HEAD = [
    F("orig_wo_no", "원작업지시번호", readonly=True, width=140),
    F("ncr_no", "원부적합번호", readonly=True, width=140),
    F("item_nm", "제품명", readonly=True, width=180),
    F("pjt_cd", "프로젝트번호", readonly=True, width=140),
    F("unit_nm", "호기품명", readonly=True, width=130),
    F("wbs_name", "WBS", readonly=True, width=130),
    F("orig_wo_seq", "원작업지시", "int", hidden=True),
    F("ncr_seq", "원부적합", "int", hidden=True),
    F("src_result_seq", "불량 실적", "int", hidden=True),
    F("item_seq", "제품", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("bad_qty", "불량수량", "qty", hidden=True),
    F("rest_qty", "잔량", "qty", hidden=True),
    F("proc_seq", "부적합 공정", "int", hidden=True),
    F("disp_kind", "처리유형", hidden=True),
    F("ncr_qty", "부적합 대상수량", "qty", hidden=True),
    F("target_desc", "부적합 대상", hidden=True),
]
COLS = [
    F("step_no", "순서", "int", width=60),
    F("proc_seq", "공정", "help", help="proc", required=True, width=130),
    F("wc_seq", "워크센터", "help", help="wc", required=True, width=140),
    F("wo_qty", "지시수량", "qty", required=True, width=100),
    F("work_date", "작업예정일", "date", required=True, width=110),
    F("remark", "비고", width=200),
]


@screen("FrmWPDRework")
class ReworkScreen(Screen):
    name = "재작업지시"
    kind = "처리"
    buttons = []  # 조회·저장 버튼 없이 처리 버튼만(팝업)
    head = Head(key=["orig_wo_seq"], fields=HEAD)
    sheets = [Sheet(id="steps", label="재작업 공정", key=["step_no"], columns=COLS)]
    actions = [
        Action(id="load_default", label="기본공정가져오기", scope="none", send=["head", "sheets"]),
        Action(id="create", label="재작업지시생성", scope="none", send=["head", "sheets"],
               ask="재작업 작업지시를 만들고 MES로 보냅니다. 만드시겠습니까?"),
    ]

    # ---------- 조회: 머리만 (조회 버튼은 없다. 키로 여는 Jump용) ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key or not key.get("orig_wo_seq"):
            return {"head": None, "sheets": {"steps": {"rows": []}}}
        head = rw.build_head(s, orig_wo_seq=int(key["orig_wo_seq"]), ncr_seq=key.get("ncr_seq"), src_result_seq=key.get("src_result_seq"),
                             user=ctx.user)
        return {"head": head, "sheets": {"steps": {"rows": []}}}

    # ---------- 버튼 ----------
    @staticmethod
    def _origin(ctx: ScreenContext):
        h = ctx.head or {}
        return rw.check_origin(ctx.session, h.get("orig_wo_seq"), ncr_seq=h.get("ncr_seq"), src_result_seq=h.get("src_result_seq"), user=ctx.user)

    def action_load_default(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        if [r for r in (ctx.sheets or {}).get("steps", []) if r.get("_state") != "D"]:
            raise Conflict("이미 입력한 재작업 공정이 있습니다. 지우고 다시 가져오십시오.")
        wo, res, ncr, rest = self._origin(ctx)
        qty = rest if rest is not None else (Decimal(str(ncr.qty)) if ncr is not None and ncr.qty else Decimal(str(wo.wo_qty or 0)))
        new_rows = rw.default_rows(s, wo, qty, work_date=clock.today())
        fill_help(s, new_rows, "proc_seq", "proc")
        fill_help(s, new_rows, "wc_seq", "wc")
        return {"message": f"기본 공정 {len(new_rows)}건을 가져왔습니다. 지시수량·작업예정일을 확인하고 [재작업지시생성]을 누르십시오.",
                "rows": {"steps": new_rows}}

    def action_create(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        sheet = [dict(r) for r in (ctx.sheets or {}).get("steps", [])]
        made = rw.create_rework(s, ctx.user, dict(ctx.head or {}), sheet)
        nos = ", ".join(w.wo_no for w in made)
        return {"message": f"재작업 작업지시 {len(made)}건을 만들고 MES로 보냅니다: {nos}",
                "result": {"wo_nos": [w.wo_no for w in made], "wo_seqs": [w.wo_seq for w in made]}}

