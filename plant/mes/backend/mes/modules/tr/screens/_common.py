"""06 추적 화면(06-01~06-06)이 함께 쓰는 조회조건 해석, 결과 → 시트 행 변환, 머리 요약, 등급 계산.

- 데이터 권한(8.3절): 공장만 거른다(`need_read_plant`). 결과 행은 등급으로 거르지 않는다(번호·상태뿐). 출력은 `result_grade`로 가장 높은 등급을 구해 01 `can_view_doc`을 따른다.
- 조회조건 이름은 다른 화면이 Jump로 넘기는 이름과 맞춘다: 04-04 [영향 이음 보기]는 `start_kind`·`start_value`(스탬프)·`worker_seq`·`process`(코드값)·`date_from`·`date_to`,
  05-10·rp 화면은 06-02에 `target_kind`·`target_key`, 06-01에 `start_kind`·`start_value`를 준다. (정함 — 06 12절)
- 06-01·06-02·06-03·06-05가 같은 조회조건 → 인자 변환과 시트 행 만들기를 쓴다(그래서 화면과 출력이 같은 숫자를 낸다).
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, ScreenContext

from ...md.screens._common import need_read_plant, plant_cond, read_plants, truth
from ...book.models import DbSubmit
from ...md.models import MdWorker
from ...mt.models import MtIdtag, MtInput, MtPiece
from ...mt.services import prod_lot_of
from ...sy.services import can_view_doc, code, code_name, grade_max
from ...wd.models import WdJoint, WdWelder
from ...wd.services import joint_get, welder_log
from ...wo.models import WoPlan, WoWorkorder
from ...wo.services import wo_plan_get
from ..services import BACKWARD_KINDS, FORWARD_KINDS, TrReject

__all__ = ["need_read_plant", "plant_cond", "read_plants", "truth", "START_OPTIONS", "TARGET_OPTIONS", "forward_args", "backward_args", "forward_sheets",
           "forward_head", "backward_sheets", "backward_head", "result_grade", "IMPACT_COLS", "UNIT_COLS", "REMAIN_COLS", "MAT_COLS", "WELD_COLS", "INSP_COLS",
           "PWHT_COLS", "SUB_COLS", "reject_to_invalid", "flag_default", "need_grade_print"]

START_OPTIONS = [{"value": k, "label": k} for k in (*FORWARD_KINDS, "계측기")]
TARGET_OPTIONS = [{"value": k, "label": k} for k in BACKWARD_KINDS]


def reject_to_invalid(e: TrReject) -> Invalid:
    return Invalid(e.message or e.code)


def flag_default(cond: dict, name: str, default: bool) -> bool:
    v = cond.get(name)
    return default if v in (None, "") else truth(v)


def _date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


# ================================================================ 조회조건 → 추적 인자

def forward_args(ctx: ScreenContext, cond: dict) -> tuple[dict, dict]:
    """06-01 조회조건 → `(start, opts)`. 공장은 읽기 공장이어야 한다(403). 시작 구분 `계측기`는 이 화면이 계산하지 않는다(5.1절 규칙 ②)."""
    plant = cond.get("plant_seq")
    need_read_plant(ctx, plant)
    kind = cond.get("start_kind") or "용해번호"
    if kind == "계측기":
        raise Invalid("계측기 기준 영향 범위는 05-15 [영향 조회]에서 봅니다. [계측기교정현황]을 누르십시오.")
    key = cond.get("start_value")
    if kind == "용접사" and cond.get("worker_seq") not in (None, ""):
        key = cond["worker_seq"]  # Jump 인자의 worker_seq가 스탬프보다 정확하다
    if key in (None, ""):
        raise Invalid("시작 값을 넣으십시오.")
    start: dict = {"kind": kind, "key": key if kind == "용접사" and isinstance(key, int) else str(key).strip()}
    if cond.get("wps_rev") not in (None, ""):
        start["rev"] = str(cond["wps_rev"]).strip()
    proc = cond.get("process")
    if proc not in (None, ""):
        start["process"] = code_name(proc, session=ctx.session) if (len(str(proc)) == 7 and str(proc).isdigit()) else str(proc)
    opts = {"plant_seq": plant, "from": _date(cond.get("date_from")), "to": _date(cond.get("date_to")), "pjt_no": cond.get("pjt_no") or None,
            "unit_no": cond.get("unit_no") or None, "include_remain": flag_default(cond, "include_remain", True), "include_void": flag_default(cond, "include_void", False)}
    return start, opts


def backward_args(ctx: ScreenContext, cond: dict) -> tuple[dict, dict]:
    plant = cond.get("plant_seq")
    need_read_plant(ctx, plant)
    kind, key = cond.get("target_kind") or "이음", cond.get("target_key")
    if key in (None, ""):
        raise Invalid("대상 값을 넣으십시오.")
    return ({"kind": kind, "key": str(key).strip()},
            {"plant_seq": plant, "sub_lots": flag_default(cond, "sub_lots", True), "all_repairs": flag_default(cond, "all_repairs", True),
             "include_void": flag_default(cond, "include_void", False)})


# ================================================================ 열 정의 (5.1·5.2절)

IMPACT_COLS = [
    F("node_seq", "마디", "int", hidden=True), F("plant_seq", "공장", "int", hidden=True), F("kind_cd", "마디종류", "code", major="6501", readonly=True, width=70),
    F("depth", "단계", "int", readonly=True, width=45), F("key", "번호", readonly=True, width=160), F("label", "품명", readonly=True, width=190),
    F("state", "상태", readonly=True, width=80), F("heat_no", "용해번호", readonly=True, width=90), F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("unit_no", "호기번호", readonly=True, width=120), F("wo_no", "작업지시번호", readonly=True, width=110), F("lot_no", "생산 LotNo", readonly=True, width=130),
    F("at", "투입일·용접일", "datetime", readonly=True, width=130), F("repair_rev", "차수", "int", readonly=True, width=45),
    F("open_ncr_no", "미결 부적합", readonly=True, width=110), F("book_text", "데이터북", readonly=True, width=170), F("path_text", "경로", readonly=True, width=520),
]
UNIT_COLS = [
    F("unit_no", "호기번호", readonly=True, width=140), F("pjt_no", "프로젝트번호", readonly=True, width=110), F("unit_name", "호기품명", readonly=True, width=200),
    F("item_cnt", "품목 수", "int", readonly=True, width=60), F("joint_cnt", "이음 수", "int", readonly=True, width=60),
    F("joint_text", "이음(합격/불합격/미판정)", readonly=True, width=150), F("open_ncr", "미결 부적합 수", "int", readonly=True, width=90),
    F("book_text", "데이터북 상태·Rev", readonly=True, width=170), F("issued_at", "발행일시", "datetime", readonly=True, width=130),
    F("last_submit_date", "마지막 제출일", "date", readonly=True, width=95), F("issued_affected", "발행본 영향", "check", readonly=True, width=80),
]
REMAIN_COLS = [
    F("kind", "구분", readonly=True, width=60), F("key", "번호", readonly=True, width=160), F("remain_qty", "남은 수량", "qty", readonly=True, width=90),
    F("unit", "단위", readonly=True, width=50), F("location", "위치", readonly=True, width=160), F("state", "상태", readonly=True, width=80),
    F("issue_text", "출고번호·행", readonly=True, width=120),
]
MAT_COLS = [
    F("node_seq", "마디", "int", hidden=True), F("plant_seq", "공장", "int", hidden=True), F("plan_no", "품목(생산계획)", readonly=True, width=120), F("owner_no", "이음·투입 작업지시", readonly=True, width=140), F("role", "모재 구분", readonly=True, width=60),
    F("piece_no", "피스", readonly=True, width=160), F("tag_no", "식별표", readonly=True, width=130), F("item_text", "자재 품번·품명", readonly=True, width=200),
    F("lot_no", "LotNo", readonly=True, width=120), F("heat_no", "용해번호", readonly=True, width=90), F("cert_no", "자재성적서번호", readonly=True, width=140),
    F("cert_bundle", "성적서", "int", readonly=True, width=60), F("match_result", "대조 결과", readonly=True, width=70),
    F("issue_text", "출고번호·행", readonly=True, width=120), F("input_at", "투입일", "datetime", readonly=True, width=130),
]
WELD_COLS = [
    F("joint_no", "이음번호", readonly=True, width=130), F("repair_rev", "차수", "int", readonly=True, width=45), F("pass_no", "패스", "int", readonly=True, width=45),
    F("layer", "층", readonly=True, width=55), F("welder_text", "용접사", readonly=True, width=130), F("wpq_no", "WPQ 번호", readonly=True, width=140),
    F("qual_text", "저장 때 자격 상태·만료일", readonly=True, width=170),
    F("process", "프로세스", readonly=True, width=65), F("wps_text", "WPS·Rev", readonly=True, width=130), F("pqr_no", "PQR 번호", readonly=True, width=120),
    F("tag_no", "재료 식별표", readonly=True, width=130), F("lot_no", "재료 LotNo", readonly=True, width=120), F("mfr_lot", "제조 Lot", readonly=True, width=100),
    F("at", "시작", "datetime", readonly=True, width=130), F("end_at", "끝", "datetime", readonly=True, width=130), F("result_no", "실적번호", readonly=True, width=130),
]
INSP_COLS = [
    F("row_kind", "구분", readonly=True, width=55), F("owner_no", "이음·작업지시", readonly=True, width=140), F("no", "검사·부적합번호", readonly=True, width=130),
    F("method", "형태·방법", readonly=True, width=90), F("repair_rev", "차수", "int", readonly=True, width=45), F("stage", "시점", readonly=True, width=70),
    F("party", "검사주체", readonly=True, width=70), F("judge", "판정", readonly=True, width=70), F("inspector", "검사자", readonly=True, width=80),
    F("witness_no", "입회확인 번호", readonly=True, width=130),
    F("state", "상태·세부", readonly=True, width=110), F("disp", "처리유형", readonly=True, width=80), F("target_text", "대상", readonly=True, width=170),
    F("rework", "재작업지시", readonly=True, width=150),
]
PWHT_COLS = [F("joint_text", "이음", readonly=True, width=170), F("charge_no", "차지번호", readonly=True, width=130), F("ht_kind", "열처리구분", readonly=True, width=80),
             F("judge", "판정", readonly=True, width=70), F("judge_date", "판정일", "date", readonly=True, width=95), F("state", "상태", readonly=True, width=80),
             F("equip_text", "열처리로·기록계", readonly=True, width=160), F("chart_bundle", "차트", "int", readonly=True, width=60)]
SUB_COLS = [F("lot_no", "생산 LotNo", readonly=True, width=150), F("plan_no", "생산계획", readonly=True, width=130), F("item_name", "품명", readonly=True, width=200),
            F("status", "상태", readonly=True, width=80)]


# ================================================================ 결과 → 시트 행

class _Look:
    """한 번의 변환이 쓰는 원본 조회 캐시."""

    def __init__(self, s: Session):
        self.s = s
        self._c: dict[tuple, Any] = {}

    def row(self, model, key):
        k = (model.__name__, key)
        if k not in self._c:
            self._c[k] = self.s.get(model, key) if key is not None else None
        return self._c[k]

    def lot_of_plan(self, plan_seq: int | None) -> str | None:
        if plan_seq is None:
            return None
        k = ("lot", plan_seq)
        if k not in self._c:
            try:
                self._c[k] = prod_lot_of(plan_seq, session=self.s)["lot_no"]
            except LookupError:
                self._c[k] = None
        return self._c[k]

    def piece_input(self, piece_seq: int) -> datetime | None:
        k = ("pin", piece_seq)
        if k not in self._c:
            self._c[k] = self.s.scalar(select(func.max(MtInput.input_at)).where(MtInput.piece_seq == piece_seq))
        return self._c[k]


def _book_text(b: dict | None) -> str | None:
    if not b:
        return None
    rev = f" Rev.{b['cur_rev']}" if b.get("cur_rev") is not None else ""
    return f"{b['book_no']} {b['status_name']}{rev}"


def forward_sheets(s: Session, res: dict) -> dict[str, dict]:
    """06-01 시트 셋: 영향 목록·호기별 요약·남은 자재."""
    lk = _Look(s)
    units = {u["unit_no"]: u for u in res["units"]}
    jr = {j["joint_no"]: j for j in res["joints"]}
    rows = []
    for n in res["nodes"]:
        r = {"node_seq": n["node_seq"], "plant_seq": n["plant_seq"], "kind_cd": n["kind_cd"], "depth": n["depth"], "key": n["key"], "label": n["label"], "state": n["state"],
             "heat_no": None, "pjt_no": n["pjt_no"], "unit_no": n["unit_no"], "wo_no": None, "lot_no": None, "at": None, "repair_rev": None, "open_ncr_no": None,
             "book_text": _book_text((units.get(n["unit_no"]) or {}).get("book")) if n["unit_no"] else None, "path_text": n.get("path_text")}
        k, ref = n["kind"], n["ref_seq"]
        if k == "용해번호":
            r["heat_no"] = n["key"]
        elif k == "피스":
            p = lk.row(MtPiece, ref)
            r["heat_no"], r["at"] = (p.heat_no if p else None), lk.piece_input(ref) if ref else None
        elif k == "식별표":
            t = lk.row(MtIdtag, ref)
            r["heat_no"] = t.heat_no if t else None
        elif k == "이음":
            j = lk.row(WdJoint, ref)
            if j:
                w = lk.row(WoWorkorder, j.wo_seq)
                r.update(heat_no=j.base_a_heat or j.base_b_heat, wo_no=w.erp_wo_no if w else None, at=j.welded_at, repair_rev=j.repair_rev,
                         lot_no=lk.lot_of_plan(w.plan_seq) if w else None, open_ncr_no=(jr.get(n["key"]) or {}).get("open_ncr_no"))
        elif k == "작업지시":
            w = lk.row(WoWorkorder, ref)
            r.update(wo_no=n["key"], lot_no=lk.lot_of_plan(w.plan_seq) if w else None)
        elif k == "생산계획":
            p = lk.row(WoPlan, ref)
            r["lot_no"] = lk.lot_of_plan(p.plan_seq) if p else None
        elif k == "생산Lot":
            r["lot_no"] = n["key"]
        rows.append(r)
    unit_rows = []
    for u in res["units"]:
        js = [j for j in res["joints"] if j["unit_no"] == u["unit_no"]]
        c = Counter(j["state"] for j in js)
        b = u["book"]
        sub = None
        if b:
            sub = s.scalar(select(func.max(DbSubmit.submit_date)).where(DbSubmit.book_seq == b["book_seq"]))
        unit_rows.append({"unit_no": u["unit_no"], "pjt_no": u["pjt_no"], "unit_name": u["unit_name"], "item_cnt": u["item_cnt"], "joint_cnt": u["joint_cnt"],
                          "joint_text": f"{c.get('합격', 0)}/{c.get('불합격', 0)}/{len(js) - c.get('합격', 0) - c.get('불합격', 0)}", "open_ncr": u["open_ncr"],
                          "book_text": _book_text(b), "issued_at": b["issued_at"] if b else None, "last_submit_date": sub,
                          "issued_affected": bool(b and b.get("status_name") in ("발행", "개정중") and b.get("issued_at"))})
    remain_rows = [{"kind": x["kind"], "key": x["key"], "remain_qty": x["remain_qty"], "unit": x["unit"], "location": x["location"], "state": x["state"],
                    "issue_text": f"{x['issue_no']}-{x['issue_line']}" if x.get("issue_no") else None} for x in res["remains"]]
    return {"impacts": {"rows": rows}, "units": {"rows": unit_rows}, "remains": {"rows": remain_rows}}


def forward_head(s: Session, start: dict, res: dict) -> dict:
    """06-01 머리: 색인 기준 시각, 시작 요약, 결과 요약, 경고."""
    kinds = Counter(n["kind"] for n in res["nodes"])
    k, key = start["kind"], start["key"]
    if not res["start_nodes"]:
        summary = f"{k} {key}: 색인에서 찾지 못했습니다."
    elif k in ("용해번호", "자재Lot"):
        tags = [n for n in res["nodes"] if n["kind"] == "식별표"]
        certs = sorted({t.mill_cert_no for t in (s.get(MtIdtag, n["ref_seq"]) for n in tags if n["ref_seq"]) if t and t.mill_cert_no})
        summary = f"{k} {key}: 자재 Lot {kinds['자재Lot']} · 식별표 {len(tags)} · 성적서번호 {', '.join(certs) or '-'}"
    elif k == "용접사":
        st = [n for n in res["nodes"] if n["kind"] == "용접사" and n["depth"] == 0]
        wk = s.scalar(select(MdWorker).join(WdWelder, WdWelder.worker_seq == MdWorker.worker_seq).where(WdWelder.stamp_no == (st[0]["key"] if st else "")))
        info = ""
        if wk is not None:
            lg = welder_log(wk.worker_seq, session=s)
            info = " · ".join(f"{x['process']} {x['state']}" for x in lg["states"])
        summary = f"용접사 {st[0]['key'] if st else key} {wk.worker_name if wk else ''}: {info or '-'}"
    elif k == "WPS":
        ws = sorted({n["label"] for n in res["nodes"] if n["kind"] == "WPS"})
        summary = f"WPS {', '.join(ws) or key}"
    elif k == "용접재료":
        summary = f"용접재료 {key}: 재료 식별표 {len(res['start_nodes'])}"
    else:
        summary = f"{k} {key}"
    js = Counter(j["state"] for j in res["joints"])
    issued = sum(1 for u in res["units"] if u["book"] and u["book"]["status_name"] in ("발행", "개정중") and u["book"].get("issued_at"))
    result = (f"피스 {kinds['피스']} · 이음 {kinds['이음']}({', '.join(f'{k2} {v}' for k2, v in js.items()) or '-'}) · 작업지시 {kinds['작업지시']} · "
              f"생산 Lot {kinds['생산Lot']} · 상위 품목 {kinds['생산계획']} · 호기 {len(res['units'])} · 남은 자재 {len(res['remains'])} · 발행된 데이터북이 걸린 호기 {issued}")
    return {"as_of": res["as_of"], "start_summary": summary, "result_summary": result, "warning": " / ".join(res["warnings"]) or None}


def backward_sheets(s: Session, res: dict) -> dict[str, dict]:
    mats = [{"plan_no": m["plan_no"], "owner_no": m["joint_no"] or m["wo_no"], "role": m["role"], "piece_no": m["piece_no"], "tag_no": m["tag_no"] or None,
             "item_text": " ".join(x for x in (m["item_no"], m["item_name"]) if x) or None, "lot_no": m["lot_no"], "heat_no": m["heat_no"], "cert_no": m["cert_no"],
             "cert_bundle": m["cert_bundle"], "match_result": m["match_result"], "issue_text": f"{m['issue_no']}-{m['issue_line']}" if m.get("issue_no") else None,
             "input_at": m["input_at"], "node_seq": m["node_seq"], "plant_seq": (res["target"] or {}).get("plant_seq")}
            for m in res["materials"]]
    welds = [{"joint_no": w["joint_no"], "repair_rev": w["repair_rev"], "pass_no": w["pass_no"], "layer": w["layer"], "welder_text": w["welder_stamp"],
              "wpq_no": w["wpq_no"], "process": w["process"], "wps_text": f"{w['wps_no']} Rev.{w['wps_rev']}" if w["wps_no"] else None, "pqr_no": w["pqr_no"],
              "tag_no": w["tag_no"], "lot_no": w["lot_no"], "mfr_lot": w["mfr_lot"], "at": w["at"], "end_at": w["end_at"], "result_no": w["result_no"],
              "qual_text": " ".join(x for x in (w.get("qual_state"), f"~{w['qual_expire']}" if w.get("qual_expire") else None) if x) or None}
             for w in res["welds"]]
    insp = [{"row_kind": "검사", "owner_no": i["joint_no"] or i["wo_no"], "no": i["insp_no"], "method": i["method"], "repair_rev": i["repair_rev"], "judge": i["judge"],
             "state": i["state"], "disp": None, "target_text": None, "rework": None, "stage": i.get("stage"), "party": i.get("party"),
             "inspector": i.get("inspector"), "witness_no": i.get("witness_no")} for i in res["inspections"]]
    for n in res["ncrs"]:
        rw = None
        from ...nc.services import ncr_get

        d = ncr_get(n["ncr_no"], session=s)
        if d and d.get("rework_wo_no"):
            from ...wo.services import wo_get

            w = wo_get(d["rework_wo_no"], session=s)
            rw = f"{d['rework_wo_no']} {w['status_name']}" if w else d["rework_wo_no"]
        insp.append({"row_kind": "부적합", "owner_no": None, "no": n["ncr_no"], "method": None, "repair_rev": d["repair_rev"] if d else None, "judge": None,
                     "state": " · ".join(x for x in (n["status_name"], n.get("detail_step_name")) if x), "disp": n["disp_kind_name"], "target_text": n["target_text"],
                     "rework": rw})
    return {"materials": {"rows": mats}, "welds": {"rows": welds}, "insps": {"rows": insp},
            "pwht": {"rows": [{"joint_text": ", ".join(p.get("joint_nos") or []) or None, "charge_no": p["charge_no"], "ht_kind": p.get("ht_kind"), "judge": p["judge"],
                               "judge_date": p["judge_date"], "state": p["state"], "equip_text": " / ".join(x for x in (p.get("furnace"), p.get("recorder")) if x) or None,
                               "chart_bundle": p.get("chart_bundle")} for p in res["pwht"]]},
            "subs": {"rows": [{"lot_no": x["lot_no"], "plan_no": x["plan_no"], "item_name": x["item_name"], "status": x["status"]} for x in res["sub_lots"]]}}


def backward_head(s: Session, target: dict, res: dict) -> dict:
    t = res["target"]
    if t is None:
        summary = f"{target['kind']} {target['key']}: 색인에서 찾지 못했습니다."
    elif t["kind"] == "이음":
        j = joint_get(t["ref_seq"], session=s) if t.get("ref_seq") else None
        if j:
            wps = j["wps"] and f"{j['wps']['wps_no']} Rev.{j['wps']['rev_no']}"
            w = next((x["erp_wo_no"] for x in j["works"] if x["repair_rev"] == 0), None)
            summary = f"이음 {j['joint_no']} · {t['label']} · 작업지시 {w} · 상태 {j['status_name']} · 차수 {j['repair_rev']} · WPS {wps or '-'}"
        else:
            summary = f"이음 {t['key']} · 상태 {t['state']}"
    elif t["kind"] == "호기":
        plan = s.scalars(select(WoPlan).where(WoPlan.plant_seq == t["plant_seq"], WoPlan.unit_no == t["key"]).order_by(WoPlan.plan_seq)).first()
        p = wo_plan_get(plan.plan_seq, session=s) if plan else None
        n_plans = len({n["key"] for n in res["nodes"] if n["kind"] == "생산계획"})
        from ...book.services import book_of_unit

        b = book_of_unit(t["key"], t["plant_seq"], session=s)
        summary = (f"호기 {t['key']} {t['label']} · 프로젝트 {p['pjt_name'] if p else '-'} · 매출처 {p['cust_name'] if p else '-'} · 생산계획 {n_plans} · "
                   f"데이터북 {_book_text(b) or '없음'}")
    else:
        summary = f"{t['kind']} {t['key']} · {t['label']} · 상태 {t['state'] or '-'}"
    ids = {m["heat_no"] for m in res["materials"] if m["heat_no"]}
    lots = {m["lot_no"] for m in res["materials"] if m["lot_no"] and not m.get("prod_lot_no")}
    open_n = sum(1 for n in res["ncrs"] if n["open"])
    result = (f"자재 Lot {len(lots)} · 용해번호 {len(ids)} · 용접사 {len({w['welder_stamp'] for w in res['welds']})} · WPS {len({(w['wps_no'], w['wps_rev']) for w in res['welds']})} · "
              f"검사 {len(res['inspections'])} · 부적합 {len(res['ncrs'])}(미결 {open_n}) · PWHT 차지 {len(res['pwht'])}")
    return {"as_of": res["as_of"], "target_summary": summary, "result_summary": result, "warning": " / ".join(res["warnings"]) or None}


# ================================================================ 등급 (7.16절)

def result_grade(s: Session, res: dict) -> str:
    """출력 등급 = 결과에 든 마디 등급(`tr_node.sec_grade`)과 그 호기 생산계획 등급 중 가장 높은 것(5.5절 규칙 ①, 7.16절). 비면 사내."""
    g = None
    nodes = res.get("nodes", [])
    for n in nodes:  # 이음·검사·부적합·식별표 같은 마디가 호기보다 높은 등급일 수 있다
        g = grade_max(g, n.get("sec_grade"), session=s)
    units = {(n["plant_seq"], n["key"]) for n in nodes if n["kind"] == "호기"} | {(n["plant_seq"], n["unit_no"]) for n in nodes if n.get("unit_no")}
    for plant, unit in units:
        for pg in s.scalars(select(WoPlan.sec_grade).where(WoPlan.plant_seq == plant, WoPlan.unit_no == unit)):
            g = grade_max(g, pg, session=s)
    return g or code("1511", "사내", session=s)


def need_grade_print(s: Session, user, grade: str, program_id: str) -> None:
    """인쇄·PDF는 01 `can_view_doc(작업자, 등급, '관리화면')`의 `print`가 허용일 때만 된다(5.5절 규칙 ①). 열람 상한을 넘으면 403."""
    v = can_view_doc(user, grade, "관리화면", session=s)
    if v.result == "거부":
        raise Forbidden("결과에 든 호기의 등급이 열람 상한을 넘어 출력할 수 없습니다.")
    if not v.print:
        raise Forbidden("이 등급의 결과는 인쇄할 수 없습니다.")
