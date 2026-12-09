"""원가계산체계정의 (ERP 06 5.2절, 3.2절) — 머리만 있는 설정 화면.

- 머리 패널 `단가/원가계산단위`(자재단가계산단위*, 상품단가계산단위*, 제품단가계산단위*, 프로젝트원가계산단위*, 총원가계산단위)와
  `재고자산평가법 정의`(상품재고자산평가법*, 자재재고자산평가법*, 제품재고자산평가법(회색 고정)). 값은 `co_env`의 그룹 `원가계산체계` 행이다.
- 규칙(5.2절): 결산 실행이 한 번이라도 있으면 평가법을 바꿀 수 없다. 바꾸려면 원가 재시작월(환경설정(원가) 27번)을 새로 정한다.
  '한 번이라도'는 원가 재시작월 이후의 실행이다(`master_services.eval_locked`). 단가계산단위는 이 규칙이 묶지 않는다.
- 화면 틀에 패널 구분이 없어 항목을 위 순서대로 늘어놓는다 [자체].
"""

from __future__ import annotations

from plant_common.errors import Conflict, Errors, Forbidden
from plant_common.screen import ChangeLog, F, Head, Screen, ScreenContext, check_updated_at, screen

from ..master_services import ENV_CHOICES, SYSTEM_FIELDS, check_env_change
from ..models import CoEnv


def _opts(key: str) -> list[dict]:
    return [{"value": c, "label": c} for c in ENV_CHOICES[key] if c]


HEAD_FIELDS = [
    F("company_seq", "법인", "int", hidden=True),
    F("mat_unit", "자재단가계산단위", "select", required=True, options=_opts("MAT_UNIT")),
    F("goods_unit", "상품단가계산단위", "select", required=True, options=_opts("GOODS_UNIT")),
    F("prod_unit", "제품단가계산단위", "select", required=True, options=_opts("PROD_UNIT")),
    F("pjt_cost_unit", "프로젝트원가계산단위", "select", required=True, options=_opts("PJT_COST_UNIT")),
    F("sga_cost_unit", "총원가계산단위", "select", options=_opts("SGA_COST_UNIT")),
    F("goods_eval_method", "상품재고자산평가법", "select", required=True, options=_opts("GOODS_EVAL_METHOD")),
    F("mat_eval_method", "자재재고자산평가법", "select", required=True, options=_opts("MAT_EVAL_METHOD")),
    F("prod_eval_method", "제품재고자산평가법", "select", readonly=True, options=_opts("PROD_EVAL_METHOD")),
    F("eval_locked", "평가법 변경 잠금", "check", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]


def _rows(s, company_seq: int) -> dict[str, CoEnv]:
    return {k: e for k in SYSTEM_FIELDS.values() if (e := s.get(CoEnv, (company_seq, k))) is not None}


@screen("FrmWCOCostSystem")
class CostSystemScreen(Screen):
    name = "원가계산체계정의"
    kind = "설정"
    buttons = ["query", "save"]
    head = Head(key=["company_seq"], fields=HEAD_FIELDS)
    change_log = ChangeLog(tables=["co_env"], key="company_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ..master_services import eval_locked

        s = ctx.session
        rows = _rows(s, ctx.user.company_seq)
        head = {"company_seq": ctx.user.company_seq, "eval_locked": eval_locked(s)}
        for f, k in SYSTEM_FIELDS.items():
            head[f] = (rows[k].env_value or None) if k in rows else None
        stamps = [e.updated_at for e in rows.values() if e.updated_at]
        head["updated_at"] = max(stamps) if stamps else None
        return {"head": head, "sheets": {}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        if head is None:
            raise Conflict("저장할 내용이 없습니다.")
        s = ctx.session
        rows = _rows(s, ctx.user.company_seq)
        if rows:
            latest = max(rows.values(), key=lambda e: e.updated_at or 0)
            check_updated_at(latest, head.get("updated_at"))
        errs = Errors()
        changes: list[tuple[CoEnv, str]] = []
        for f, k in SYSTEM_FIELDS.items():
            e = rows.get(k)
            if e is None:
                continue
            new = (head.get(f) or "")
            if k == "PROD_EVAL_METHOD":
                if new and new != (e.env_value or ""):
                    raise Forbidden("제품재고자산평가법은 월총평균법으로 고정이라 바꿀 수 없습니다.")
                continue
            if new not in ENV_CHOICES[k]:
                errs.add("head", None, f, f"{e.env_name}: 고를 수 없는 값입니다: {new}")
                continue
            if new != (e.env_value or ""):
                changes.append((e, new))
        errs.raise_if_any()
        for e, new in changes:
            check_env_change(s, e, new)  # 평가법은 결산 실행이 있으면 거절(409)
            e.env_value = new
        s.flush()
        return {"key": {"company_seq": ctx.user.company_seq},
                "message": f"저장했습니다({len(changes)}건)." if changes else "바뀐 내용이 없습니다."}
