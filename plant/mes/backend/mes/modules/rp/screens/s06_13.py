"""06-13 품질검사현황 (MES 06 5.13절, 7.17절, 8.3절). 제품의 모니터링 `품질검사 모니터링`이라는 이름만 가져온 **조회 화면**이다(1.2절).

- 머리: 검사 요청 대기, 외부 입회 통지 기한 지남, H 대기 작업지시, 미결 부적합(발행·처리중·재검사대기), 이음 합격률, 교정 만료임박·만료·미교정.
  기준일이 오늘 이후면 원본에서 계산하고, 지난 날이면 `rp_qi_day`를 읽는다(규칙 ③). 지난 날 머리의 합격률은 집계 때의 30일 기간 값이다.
- 탭 다섯(검사 대기·H 대기·미결 부적합·이음 합격률·계측기)은 원본에서 그 기준일의 값으로 되짚어 그린다. 프로젝트·호기·검사 워크센터 조건은 탭과 합격률 탭에
  걸린다(머리의 수는 공장 합계다).
- 합격률은 이음 단위이고 환경설정 `rp.pass_basis`(첫판정·최종)를 따른다(7.17절). 용접사별 불합격률은 만들지 않는다(04-19, 2차).
- 데이터 권한(8.3절): 조회조건의 공장이 읽기 공장이 아니면 403.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.screen import F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...book.models import DbBook, DbCheckItem
from ...md.models import MdInspItem
from ...sy import services as _sy
from ..calc_services import PASS_DAYS, Snap, qi_view
from ._common import base_day, calc_mode, is_live, need_read_plant, plant_cond, stored_qi_counts, to_date

PID = "06-13"

HEAD = [
    F("plant_seq", "공장", "int", hidden=True),
    F("pjt_no", "프로젝트", hidden=True),
    F("unit_no", "호기", hidden=True),
    F("base_date", "기준일", "date", readonly=True),
    F("calc_mode", "계산 방식", readonly=True),
    F("req_waiting", "검사 요청 대기", "int", readonly=True),
    F("notice_overdue", "통지 기한 지남", "int", readonly=True),
    F("hold_wait_wo", "H 대기 작업지시", "int", readonly=True),
    F("ncr_open", "미결 부적합", "int", readonly=True),
    F("ncr_issued", "발행", "int", readonly=True),
    F("ncr_in_process", "처리중", "int", readonly=True),
    F("ncr_retest", "재검사대기", "int", readonly=True),
    F("pass_rate", "이음 합격률(%)", "rate", readonly=True),
    F("joints_judged", "판정 이음", "int", readonly=True),
    F("gauges_due", "교정 만료임박", "int", readonly=True),
    F("gauges_expired", "교정 만료·미교정", "int", readonly=True),
]
WAIT_COLS = [
    F("req_seq", "요청", "int", hidden=True),
    F("req_no", "요청번호", readonly=True, width=110),
    F("requested_at", "요청일시", "datetime", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("act_name", "활동", readonly=True, width=150),
    F("joint_cnt", "대상 이음 수", "int", readonly=True, width=80),
    F("want_at", "희망일시", "datetime", readonly=True, width=130),
    F("status", "상태", "code", major="5506", readonly=True, width=70),
    F("notice_text", "외부 통지(주체·기한·결과)", readonly=True, width=230),
    F("elapsed_hr", "경과 시간", "int", readonly=True, width=75),
]
HOLD_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=160),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("point_text", "대기 포인트(활동·주체·구분)", readonly=True, width=260),
    F("req_no", "요청번호", readonly=True, width=110),
]
NCR_COLS = [
    F("ncr_seq", "부적합", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True, width=110),
    F("issue_date", "발행일", "date", readonly=True, width=90),
    F("status", "상태", "code", major="6036", readonly=True, width=80),
    F("detail_step", "세부 진행", "code", major="5515", readonly=True, width=100),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True, width=80),
    F("target_text", "대상", readonly=True, width=180),
    F("erp_wo_no", "결함 작업지시", readonly=True, width=110),
    F("days", "경과일", "int", readonly=True, width=65),
    F("unit_no", "호기", readonly=True, width=100),
    F("book_block", "데이터북 막음", readonly=True, width=90),
]
RATE_COLS = [
    F("pjt_no", "프로젝트", readonly=True, width=110),
    F("unit_no", "호기", readonly=True, width=110),
    F("item_seq", "품목", "help", help="item", readonly=True, width=150),
    F("method", "검사 방법", readonly=True, width=80),
    F("judged", "판정 이음 수", "int", readonly=True, width=85),
    F("pass_cnt", "합격", "int", readonly=True, width=60),
    F("fail_cnt", "불합격", "int", readonly=True, width=65),
    F("pass_rate", "합격률(%)", "rate", readonly=True, width=80),
    F("open_repair", "열린 보수 차수", "int", readonly=True, width=95),
]
GAUGE_COLS = [
    F("gauge_seq", "계측기", "int", hidden=True),
    F("gauge_no", "계측기번호", readonly=True, width=110),
    F("gauge_name", "이름", readonly=True, width=160),
    F("wc_seq", "위치", "help", help="wc", readonly=True, width=120),
    F("due_date", "차기 교정일", "date", readonly=True, width=95),
    F("valid_state", "유효상태", "code", major="5528", readonly=True, width=80),
]


def _sheet(sid: str, label: str, cols: list) -> Sheet:
    return Sheet(id=sid, label=label, key=[cols[0].name], columns=cols, editable=False, row_add=False, row_delete=False, total_row=True)


def _book_blocks(s, plant_seq: int, unit_no: str | None, cache: dict) -> str:
    """그 호기 데이터북의 마지막 점검 결과(`미결부적합` 점검 줄 `막음`)의 글. 데이터북이 없으면 빈 글."""
    if not unit_no:
        return ""
    if unit_no not in cache:
        text = ""
        try:
            b = s.scalars(select(DbBook).where(DbBook.plant_seq == plant_seq, DbBook.unit_no == unit_no,
                                               DbBook.status != _sy.code("6510", "무효", session=s))).first()
            if b is not None and b.last_check_seq:
                it = s.scalars(select(DbCheckItem).where(
                    DbCheckItem.check_seq == b.last_check_seq, DbCheckItem.check_cd == _sy.code("6514", "미결부적합", session=s),
                    DbCheckItem.result == _sy.code("6515", "막음", session=s))).first()
                text = f"{it.target_text or ''} {it.detail or ''}" if it else ""
        except Exception:  # noqa: BLE001 — 데이터북이 아직 없다
            text = ""
        cache[unit_no] = text
    return cache[unit_no]


@screen(PID)
class QualityStatusScreen(Screen):
    module = "rp"
    name = "품질검사현황"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("base_date", "기준일", "date", required=True, default="today"),
        F("pass_from", "합격률 기간(부터)", "date"),
        F("pass_to", "합격률 기간(까지)", "date"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("wc_seq", "검사 워크센터", "help", help="wc"),
    ]
    head = Head(key=[], fields=HEAD)
    tabs = [Tab(id="wait", label="검사 대기", blocks=["wait"]), Tab(id="hold", label="H 대기", blocks=["hold"]),
            Tab(id="ncr", label="미결 부적합", blocks=["ncr"]), Tab(id="rate", label="이음 합격률", blocks=["rate"]),
            Tab(id="gauge", label="계측기", blocks=["gauge"])]
    sheets = [_sheet("wait", "검사 대기", WAIT_COLS), _sheet("hold", "H 대기", HOLD_COLS), _sheet("ncr", "미결 부적합", NCR_COLS),
              _sheet("rate", "이음 합격률", RATE_COLS), _sheet("gauge", "계측기", GAUGE_COLS)]
    jumps = [
        Jump(id="to_req", label="검사요청현황", target="05-04", from_="head"),
        Jump(id="to_ncr", label="부적합조회", target="05-11", from_="head"),
        Jump(id="to_itp", label="ITP관리", target="05-02", from_="head"),
        Jump(id="to_joints", label="이음현황조회", target="04-11", from_="head"),
        Jump(id="to_gauge", label="계측기교정현황", target="05-15", from_="head"),
        Jump(id="to_book", label="데이터북현황", target="06-09", from_="head"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        day = base_day(cond)
        live = is_live(day)
        d_to = to_date(cond.get("pass_to")) or day
        d_from = to_date(cond.get("pass_from")) or (d_to - timedelta(days=PASS_DAYS))
        flt = {"pjt_no": (cond.get("pjt_no") or "").strip(), "unit_no": (cond.get("unit_no") or "").strip(),
               "wc_seq": int(cond["wc_seq"]) if cond.get("wc_seq") else None}
        v = qi_view(Snap(s, plant, day), d_from=d_from, d_to=d_to, filters=flt)
        if live:
            counts, built = v["counts"], None
        else:
            counts = stored_qi_counts(s, plant, day) or {}
            built = counts.get("built_at")
        ncr_total = sum(counts.get(k) or 0 for k in ("ncr_issued", "ncr_in_process", "ncr_retest")) if counts else None
        head = {"plant_seq": plant, "pjt_no": flt["pjt_no"] or None, "unit_no": flt["unit_no"] or None, "base_date": day,
                "calc_mode": calc_mode(live, built), "ncr_open": ncr_total,
                **{k: counts.get(k) for k in ("req_waiting", "notice_overdue", "hold_wait_wo", "ncr_issued", "ncr_in_process", "ncr_retest",
                                               "pass_rate", "joints_judged", "gauges_due", "gauges_expired")}}
        # 탭
        for r in v["waits"]:
            n = r["notice_party"]
            r["notice_text"] = (f"{_sy.code_name(n, session=s)} · 기한 {r['notice_due_at']:%m-%d %H:%M} · {_sy.code_name(r['notice_outcome'], session=s)}"
                                if n else "")
            r["elapsed_hr"] = int(r["elapsed_hr"])
        items = {i.insp_item_seq: i.insp_item_cd for i in s.scalars(select(MdInspItem))}
        holds = []
        for r in v["holds"]:
            text = (f"{r['act_name']}({_sy.code_name(r['insp_party'], session=s)}·{_sy.code_name(r['point_kind'], session=s)})"
                    if r.get("act_name") else (r.get("message") or ""))
            holds.append({**r, "point_text": text})
        cache: dict = {}
        for r in v["ncrs"]:
            blocked = r["ncr_no"] and r["ncr_no"] in _book_blocks(s, plant, r["unit_no"], cache)
            r["book_block"] = "막음" if blocked else ""
        rates = [{**g, "method": items.get(g["insp_item_seq"]), "pass_cnt": g["pass"], "fail_cnt": g["fail"]} for g in v["rates"]]
        fill_help(s, rates, "item_seq", "item")
        fill_help(s, v["gauges"], "wc_seq", "wc")
        sheets = {"wait": {"rows": v["waits"], "total": {"req_no": f"{len(v['waits'])}건"}},
                  "hold": {"rows": holds, "total": {"erp_wo_no": f"{len(holds)}건"}},
                  "ncr": {"rows": v["ncrs"], "total": {"ncr_no": f"{len(v['ncrs'])}건"}},
                  "rate": {"rows": rates, "total": {"pjt_no": f"{len(rates)}줄"}},
                  "gauge": {"rows": v["gauges"], "total": {"gauge_no": f"{len(v['gauges'])}개"}}}
        return {"head": head, "sheets": sheets}

    # ---------- Jump: 머리(조회조건)에서 넘긴다. 05-02·05-04·05-11·06-09는 아직 없는 화면일 수 있어 조건 이름은 설계서 6절 컬럼 이름으로 정했다 ----------
    @staticmethod
    def _cond(rows: list[dict], *names: str) -> dict:
        h = rows[0] if rows else {}
        return {n: h[n] for n in names if h.get(n)}

    def jump_to_req(self, ctx, rows):
        return {"program_id": "05-04", "cond": self._cond(rows, "plant_seq", "pjt_no", "unit_no")}

    def jump_to_ncr(self, ctx, rows):
        return {"program_id": "05-11", "cond": {**self._cond(rows, "plant_seq", "pjt_no", "unit_no"), "open_only": True}}

    def jump_to_itp(self, ctx, rows):
        return {"program_id": "05-02", "cond": self._cond(rows, "plant_seq", "pjt_no", "unit_no")}

    def jump_to_joints(self, ctx, rows):
        return {"program_id": "04-11", "cond": self._cond(rows, "plant_seq", "pjt_no", "unit_no")}

    def jump_to_gauge(self, ctx, rows):
        return {"program_id": "05-15", "cond": self._cond(rows, "plant_seq", "base_date")}

    def jump_to_book(self, ctx, rows):
        return {"program_id": "06-09", "cond": self._cond(rows, "plant_seq", "pjt_no", "unit_no")}
