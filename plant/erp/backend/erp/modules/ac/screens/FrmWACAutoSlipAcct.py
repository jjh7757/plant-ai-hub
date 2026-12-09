"""자동전표계정설정 (ERP 05 5.13절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보. 견본: 왼쪽 목록 + 오른쪽 상세(`FrmWSYMinorCode`).

- 왼쪽 시트 `types`(`select_query`, 읽기 전용): 전표유형 목록. 행을 고르면 `key = {slip_type_seq}`로 그 유형의 분개 행을 오른쪽 `rows`에 준다.
- 오른쪽 시트 `rows`: 순서·차대·금액원천·계정결정방식·계정과목(고정계정일 때)·설정구분·적요형식·거래처원천·코스트센터원천·원가항목원천·증빙원천·집계단위.
  `설정구분`은 설계서 5.13절 표에 없으나 6.12절 `cfg_kind` 칸이다. 계정결정방식이 `환경설정 계정`이면 자동전표환경설정의 설정구분(채권계정 등)을,
  `품목자산분류 처리계정`이면 품목자산분류의 처리계정 칸(재고자산계정 등)을 가리킨다. 자동전표 처리(`slip_services._resolve_acct`)가 읽는 값이다.
  저장 값은 영문 키이고 화면 이름은 `constants.py`의 표로 그린다.
- 규칙(5.13절): 저장하면 그 유형의 차변 금액원천 합과 대변 금액원천 합이 같은 구조여야 한다(`services.check_auto_slip_balance`, 공급가액+부가세 = 합계).
  분개 행은 유형 하나를 통째로 고쳐 한 번에 저장한다(구조 검사가 저장 뒤 전체 행으로 하므로 행을 하나씩 나누어 저장하면 중간 상태가 거절된다).
- 계정결정방식별 값(자동전표 처리가 읽는 뜻과 맞추기 위한 검사 [자체]): 고정계정은 계정과목이 필수이고 그 밖에는 비운다. 환경설정 계정은 설정구분이
  `get_cfg_acct`가 한 계정을 돌려주는 것(채권·채무·선수금·진행매출 채권·기본 상대계정)이어야 한다. 품목자산분류 처리계정은 설정구분이
  재고자산계정·매출계정·매출원가계정·재료비계정 가운데 하나이다. 입금구분 계정·비용항목 계정은 설정구분·계정과목을 비운다.
  고정계정이 기표불가(집합계정)이면 결산전표 유형만 쓸 수 있다(7.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, FieldError, Invalid, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from .. import constants as C
from .. import master_services as ms
from ..models import AcAccount, AcAutoSlipAcct, AcSlipType
from ..services import check_auto_slip_balance

CFG_OPTIONS = ms.options({**C.ITEM_ASSET_ACCTS, **{k: C.CFG_KINDS[k] for k in ms.CFG_RULE_KINDS}})

TYPE_COLS = [
    F("slip_type_seq", "전표유형", "int", hidden=True),
    F("slip_type_name", "전표유형", readonly=True, width=160),
    F("type_kind", "전표유형종류", "code", major="3002", readonly=True, width=90),
    F("journal_method", "전표분개방법", "code", major="3003", readonly=True, width=90),
]
ROW_COLS = [
    F("slip_type_seq", "전표유형", "int", hidden=True, default="@head.slip_type_seq"),
    F("serl", "순서", "int", required=True, key_edit=True, width=50),
    F("dr_cr", "차대", "select", required=True, width=60, options=[{"value": "D", "label": "차변"}, {"value": "C", "label": "대변"}]),
    F("amt_source", "금액원천", "select", required=True, width=90, options=ms.options(C.AMT_SOURCES)),
    F("acct_rule", "계정결정방식", "select", required=True, width=140, options=ms.options(C.ACCT_RULES)),
    F("acct_seq", "계정과목", "help", help="account", width=140),
    F("cfg_kind", "설정구분", "select", width=130, options=CFG_OPTIONS),
    F("summary_fmt", "적요형식", width=200),
    F("cust_source", "거래처원천", "select", width=100, options=ms.options(C.CUST_SOURCES)),
    F("cc_source", "코스트센터원천", "select", width=110, options=ms.options(C.CC_SOURCES)),
    F("cost_item_source", "원가항목원천", "select", width=90, options=ms.options(C.COST_ITEM_SOURCES)),
    F("evidence_source", "증빙원천", "select", width=100, options=ms.options(C.EVIDENCE_SOURCES)),
    F("group_rule", "집계단위", "select", width=70, options=ms.options(C.GROUP_RULES)),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
SOURCE_FIELDS = (("amt_source", C.AMT_SOURCES), ("acct_rule", C.ACCT_RULES), ("cust_source", C.CUST_SOURCES), ("cc_source", C.CC_SOURCES),
                 ("cost_item_source", C.COST_ITEM_SOURCES), ("evidence_source", C.EVIDENCE_SOURCES), ("group_rule", C.GROUP_RULES))


@screen("FrmWACAutoSlipAcct")
class AutoSlipAcctScreen(Screen):
    name = "자동전표계정설정"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["types"], left_width=300)
    head = Head(key=["slip_type_seq"], fields=[
        F("slip_type_seq", "전표유형", "int", hidden=True),
        F("slip_type_name", "전표유형", readonly=True),
        F("type_kind", "전표유형종류", "code", major="3002", readonly=True),
        F("journal_method", "전표분개방법", "code", major="3003", readonly=True),
    ])
    sheets = [
        Sheet(id="types", label="전표유형", key=["slip_type_seq"], columns=TYPE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="rows", label="자동전표계정", key=["slip_type_seq", "serl"], columns=ROW_COLS),
    ]
    change_log = ChangeLog(tables=["ac_auto_slip_acct"], key="slip_type_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            rows = [{f.name: getattr(t, f.name) for f in TYPE_COLS}
                    for t in s.scalars(select(AcSlipType).order_by(AcSlipType.slip_type_seq))]
            return {"head": None, "sheets": {"types": {"rows": rows}}}
        t = s.get(AcSlipType, int(key.get("slip_type_seq") or 0))
        if t is None:
            raise NotFound("전표유형이 없습니다.")
        rows = [{f.name: getattr(a, f.name) for f in ROW_COLS}
                for a in s.scalars(select(AcAutoSlipAcct).where(AcAutoSlipAcct.slip_type_seq == t.slip_type_seq).order_by(AcAutoSlipAcct.serl))]
        fill_help(s, rows, "acct_seq", "account")
        return {"head": {f.name: getattr(t, f.name) for f in TYPE_COLS}, "sheets": {"rows": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("rows", [])
        if not any(r.get("_state") in ("A", "U", "D") for r in rows):
            return {"key": {"slip_type_seq": (head or {}).get("slip_type_seq")}, "message": "바뀐 내용이 없습니다."}
        t = s.get(AcSlipType, int((head or {}).get("slip_type_seq") or 0)) if head else None
        if t is None:
            raise NotFound("왼쪽에서 전표유형을 고르십시오.")
        existing = {a.serl for a in s.scalars(select(AcAutoSlipAcct).where(AcAutoSlipAcct.slip_type_seq == t.slip_type_seq))}
        serls: set[int] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A":
                serl = row.get("serl")
                if serl in existing or serl in serls:
                    errs.add("rows", i, "serl", f"순서 {serl}이(가) 이미 있습니다.")
                serls.add(serl)
            if row.get("dr_cr") not in ("D", "C"):
                errs.add("rows", i, "dr_cr", "차대는 차변·대변 가운데 하나입니다.")
            for f, table in SOURCE_FIELDS:
                v = row.get(f)
                if v and v not in table:
                    label = next(c.label for c in ROW_COLS if c.name == f)
                    errs.add("rows", i, f, f"{label}을(를) 목록에서 고르십시오.")
            self._rule_checks(s, t, row, i, errs)

        save_rows(s, AcAutoSlipAcct, rows, parent={"slip_type_seq": t.slip_type_seq}, fields=ROW_COLS, block="rows",
                          serl="serl", validate=validate, after_apply=self._clean)
        # 5.13절 규칙: 저장한 뒤 그 유형의 전체 행으로 차대 구조를 본다
        left = list(s.scalars(select(AcAutoSlipAcct).where(AcAutoSlipAcct.slip_type_seq == t.slip_type_seq)))
        bad = check_auto_slip_balance(left)
        if bad:
            raise Invalid("차변 금액원천 합과 대변 금액원천 합이 같지 않습니다. " + " ".join(bad),
                          [FieldError("rows", None, "amt_source", m) for m in bad])
        return {"key": {"slip_type_seq": t.slip_type_seq}, "message": "저장했습니다."}

    @staticmethod
    def _rule_checks(s, t: AcSlipType, row: dict, i: int, errs: Errors) -> None:
        rule, cfg, acct = row.get("acct_rule"), row.get("cfg_kind"), row.get("acct_seq")
        if rule == "FIXED":
            a = s.get(AcAccount, acct) if acct else None
            if a is None:
                errs.add("rows", i, "acct_seq", "고정계정은 계정과목이 필수입니다.")
            elif not a.use_yn:
                errs.add("rows", i, "acct_seq", f"계정 {a.acct_name}은 사용 중지 상태입니다.")
            elif not a.is_postable and not t.is_close_slip:
                errs.add("rows", i, "acct_seq", f"계정 {a.acct_name}은 기표할 수 없습니다(결산전표 유형만 씁니다).")
            if cfg:
                errs.add("rows", i, "cfg_kind", "고정계정은 설정구분을 비웁니다.")
        elif rule == "CONFIG":
            if cfg not in ms.CFG_RULE_KINDS:
                errs.add("rows", i, "cfg_kind", "환경설정 계정은 설정구분을 채권계정·채무계정·선수금계정·진행매출 채권계정·기본 상대계정 가운데서 고릅니다.")
            if acct:
                errs.add("rows", i, "acct_seq", "환경설정 계정은 계정과목을 비웁니다(자동전표환경설정에서 정합니다).")
        elif rule == "ITEMASSET":
            if cfg not in C.ITEM_ASSET_ACCTS:
                errs.add("rows", i, "cfg_kind", "품목자산분류 처리계정은 설정구분을 재고자산계정·매출계정·매출원가계정·재료비계정 가운데서 고릅니다.")
            if acct:
                errs.add("rows", i, "acct_seq", "품목자산분류 처리계정은 계정과목을 비웁니다.")
        elif rule in ("RECVKIND", "COSTITEM"):
            if cfg or acct:
                errs.add("rows", i, "cfg_kind" if cfg else "acct_seq", f"{C.ACCT_RULES[rule]}은(는) 계정과목과 설정구분을 비웁니다.")

    @staticmethod
    def _clean(a: AcAutoSlipAcct, row: dict, i: int) -> None:
        for f in ("acct_seq", "cfg_kind", "summary_fmt", "cust_source", "cc_source", "cost_item_source", "evidence_source", "group_rule"):
            if getattr(a, f) in ("",):
                setattr(a, f, None)
