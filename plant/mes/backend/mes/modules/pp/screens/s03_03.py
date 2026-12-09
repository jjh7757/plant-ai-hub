"""03-03 실적확인 (MES 03 5.15절, 7.8절 정정·취소·추가, 7.10절 반장 확인, 8.2·8.3절) — 처리 화면.

배치: 왼쪽 위 시트 `results`(작업반의 실적) + 왼쪽 아래 시트 `persons`(작업자별), 오른쪽 편집 영역(머리 + 시트 `edit_workers`·`edit_stops`).

- 조회조건: 공장★, 작업반★, 작업일★(비우면 어제 ~ 오늘), ☐미확인만(기본 켬), ☐이상만. 02-04·03-01의 Jump는 `{plant_seq, crew_seq, work_date_from, work_date_to}`로 연다.
- 버튼: [확인]·[확인 취소](기능 `PP.CONFIRM`, 고른 실적. 그 작업반의 반장 또는 생산관리), [실적 추가](창, `PP.EDIT.ADMIN`), [취소](고른 실적, 사유★,
  `PP.EDIT.ADMIN`), 오른쪽 편집 영역의 **[정정] = 이 화면의 [저장]**(화면 틀의 저장 버튼은 이름을 바꿀 수 없다. 사유★). [작업일보](03-05)는 2차라 만들지 않았다.
- [정정]은 `pp_save_result("정정", {"src_kind": "관리화면"}, …)`이다. 머리에서 **바뀐 값만** 싣는다. 시트 행(`edit_workers`·`edit_stops`)은 요청에 바뀐 행만
  오므로(화면 규격 2.0절) 지금 행들에 `A`·`U`·`D`를 적용해 전체 목록을 만들어 싣는다. 화면 틀의 `datetime` 칸은 읽기 전용이라 고칠 시각은
  `text` 칸에 `YYYY-MM-DD HH:MM:SS`로 보이고 받는다. 작업지시가 ERP `완료`인 실적의 정정·취소는 생산관리만이고, 머리의 `ERP 완료 되돌림 확인`을 켜야 한다
  (끄고 저장하면 409 "ERP 완료가 되돌려질 수 있습니다").
- [실적 추가] 창: 작업지시번호★(그 작업반에 배분된 진행·공정완료·배분 작업지시), 시작★, 종료★, 작업자 사번★(쉼표, 첫 사람이 대표), 정지 한 줄(사유·시작·해제),
  양품·불량·불량유형·공정완료·휴게 중 작업, 사유★. 저장하면 바로 `종료` 실적이 된다.
- 이상 표시(5.15절): 자동종료, 강제종료, 휴게 중 작업, 하루 공수 비율 초과·미달(`pp.labor_over_ratio`·`pp.labor_under_ratio`), 시각 겹침, 송신 실패,
  다른 반 작업자, 긴 정지(`pp.stop_long_min` 이상).
- 권한: 화면 읽고쓰기 + 기능 권한은 처리 본문이 판정한다(반장은 자기 작업반만, 완료 작업지시는 생산관리만). 조회는 읽기 공장, 처리는 쓰기 공장.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ...md.models import MdCrew, MdItem, MdWorker
from ...sy import services as _sy
from ...wo.models import WoWorkorder
from .. import outbound as ob
from .. import result_services as rs
from .. import services as pps
from .. import view as pv
from ..models import PpResult
from ._common import (flag, latest_send_states, need_read_plant, need_rows, need_write_plant, pctx, person_days, plant_cond, run, to_date, truth)

LIMIT = 1500
FMT = "%Y-%m-%d %H:%M:%S"

RESULT_COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("crew_seq", "작업반", "int", hidden=True),
    F("work_date", "작업일", "date", readonly=True, width=90),
    F("shift_name", "조업", readonly=True, width=60),
    F("result_no", "실적번호", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("proc_name", "공정", readonly=True, width=90),
    F("item_name", "품명", readonly=True, width=140),
    F("start_at", "시작", "datetime", readonly=True, width=140),
    F("end_at", "종료", "datetime", readonly=True, width=140),
    F("work_min", "작업시간", "int", readonly=True, width=70),
    F("stop_min", "정지", "int", readonly=True, width=60),
    F("worker_cnt", "인원", "int", readonly=True, width=50),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("good_qty", "양품", "qty", readonly=True, width=70),
    F("bad_qty", "불량", "qty", readonly=True, width=70),
    F("is_proc_done", "공정완료", "check", readonly=True, width=60),
    F("close_kind", "종료구분", "code", major="3502", readonly=True, width=70),
    F("status", "상태", "code", major="3501", readonly=True, width=60),
    F("send_state_name", "송신 상태", readonly=True, width=80),
    F("anomaly", "이상", readonly=True, width=240),
    F("confirm_text", "확인", readonly=True, width=150),
]
PERSON_COLS = [
    F("work_date", "작업일", "date", readonly=True, width=90),
    F("emp_no", "사번", readonly=True, width=80),
    F("worker_name", "성명", readonly=True, width=90),
    F("results", "실적 수", "int", readonly=True, width=60),
    F("labor_hr", "작업공수 합", "qty", readonly=True, width=90),
    F("day_hours", "조업시간", "qty", readonly=True, width=70),
    F("ratio", "비율", "rate", readonly=True, width=60),
    F("flag_text", "이상", readonly=True, width=240),
]
EDIT_FIELDS = [
    F("result_seq", "실적", "int", hidden=True),
    F("result_no", "실적번호", readonly=True),
    F("erp_wo_no", "작업지시번호", readonly=True),
    F("start_at", "시작"),
    F("end_at", "종료"),
    F("worked_break", "휴게 중 작업", "check"),
    F("good_qty", "양품수량", "qty"),
    F("bad_qty", "불량수량", "qty"),
    F("defect_type_cd", "불량유형"),
    F("is_proc_done", "공정완료", "check"),
    F("remark", "비고"),
    F("wo_done_notice", "ERP 완료 안내", readonly=True),
    F("confirm_done", "ERP 완료 되돌림 확인", "check"),
    F("reason", "사유", "textarea", required=True),
]
EDIT_WORKER_COLS = [
    F("serl", "순번", "int", hidden=True),
    F("emp_no", "사번", key_edit=True, required=True, width=90),
    F("worker_name", "성명", readonly=True, width=90),
    F("role", "역할", "code", major="2506", width=80),
    F("is_rep", "대표", "check", width=50),
    F("from_at", "시작", width=150),
    F("to_at", "빠진 시각", width=150),
    F("leave_reason", "빠진 사유", width=140),
]
EDIT_STOP_COLS = [
    F("stop_seq", "정지", "int", hidden=True),
    F("stop_reason", "사유", "code", major="3504", width=120),
    F("from_at", "시작", width=150),
    F("to_at", "해제", width=150),
    F("memo", "메모", width=200),
]
ADD_PARAMS = [
    F("erp_wo_no", "작업지시번호", required=True),
    F("start_at", "시작", required=True),
    F("end_at", "종료", required=True),
    F("emp_nos", "작업자 사번(쉼표, 첫 사람이 대표)", required=True),
    F("stop_reason", "정지 사유", "code", major="3504"),
    F("stop_from", "정지 시작"), F("stop_to", "정지 해제"),
    F("good_qty", "양품수량", "qty"), F("bad_qty", "불량수량", "qty"), F("defect_type_cd", "불량유형"),
    F("is_proc_done", "공정완료", "check"), F("worked_break", "휴게 중 작업", "check"),
    F("reason", "사유", "textarea", required=True),
]


def _fmt(v) -> str | None:
    return v.strftime(FMT) if isinstance(v, datetime) else v


def _hhmm(v: datetime | None) -> str | None:
    return v.strftime("%m-%d %H:%M") if v else None


@screen("03-03")
class ResultConfirmScreen(Screen):
    module = "pp"
    name = "실적확인"
    kind = "처리"
    buttons = ["query", "save"]
    layout = Layout(left=["results", "persons"], left_width=760)
    cond = [
        plant_cond(required=True),
        F("crew_seq", "작업반", "help", help="crew", required=True),
        F("work_date_from", "작업일(부터)", "date"), F("work_date_to", "작업일(까지)", "date"),
        F("unconfirmed_only", "미확인만", "check", default=True),
        F("anomaly_only", "이상만", "check"),
    ]
    head = Head(key=["result_seq"], fields=EDIT_FIELDS)
    sheets = [
        Sheet(id="results", label="실적", key=["result_seq"], columns=RESULT_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="persons", label="작업자별", key=["work_date", "emp_no"], columns=PERSON_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="edit_workers", label="작업자 행", key=["serl"], columns=EDIT_WORKER_COLS),
        Sheet(id="edit_stops", label="정지 행", key=["stop_seq"], columns=EDIT_STOP_COLS),
    ]
    actions = [
        Action(id="confirm", label="확인", need="rw", scope="rows", action_cd="PP.CONFIRM", ask="고른 실적을 확인하시겠습니까?"),
        Action(id="unconfirm", label="확인 취소", need="rw", scope="rows", action_cd="PP.CONFIRM", ask="고른 실적의 확인을 취소하시겠습니까?"),
        Action(id="add", label="실적 추가", need="rw", scope="none", action_cd="PP.EDIT.ADMIN", params=ADD_PARAMS),
        Action(id="cancel", label="취소", need="rw", scope="rows", action_cd="PP.EDIT.ADMIN",
               ask="고른 실적을 취소하시겠습니까? 취소한 실적번호는 다시 쓰지 않습니다.",
               params=[F("reason", "취소 사유", "textarea", required=True), F("confirm_done", "ERP 완료 되돌림 확인", "check")]),
    ]
    jumps = [Jump(id="to_results", label="공정실적조회", target="03-01", from_="results")]

    # ------------------------------------------------------------ 조회
    def _dates(self, cond: dict):
        d0, d1 = to_date(cond.get("work_date_from")), to_date(cond.get("work_date_to"))
        if d0 is None and d1 is None:
            d1 = clock.today()
            d0 = d1 - timedelta(days=1)  # 기본 어제 ~ 오늘
        return d0, d1

    def _rows(self, s, results: list[PpResult], days: list[dict]) -> list[dict]:
        over_flags = {}
        for d in days:
            over_flags[(d["work_date"], d["worker_seq"])] = d["flags"]
        items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({r.item_seq for r in results} or {-1})))}
        wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({r.wo_seq for r in results} or {-1})))}
        sends = latest_send_states(s, ob.IF_RESULT, [r.result_no for r in results])
        limit = _sy.env_int("pp.stop_long_min", 60, session=s)
        out = []
        for r in results:
            row = pv.result_row(s, r)
            workers = rs.rows_of(s, r.result_seq)
            flags: list[str] = []
            if row["close_kind_name"] in ("자동종료", "강제종료"):
                flags.append(row["close_kind_name"])
            if r.worked_break:
                flags.append("휴게 중 작업")
            for w in workers:
                flags += [f for f in over_flags.get((r.work_date, w.worker_seq), []) if f not in flags]
            if sends.get(r.result_no) == "실패":
                flags.append("송신 실패")
            if any(w.other_crew for w in workers) and "다른 반 작업자" not in flags:
                flags.append("다른 반 작업자")
            long_stops = [p for p in rs.stops_of(s, r.result_seq) if (p.stop_min or 0) >= limit]
            if long_stops:
                flags.append(f"긴 정지({max(p.stop_min for p in long_stops)}분)")
            conf = None
            if r.confirmed_at:
                conf = f"{rs.worker_name(s, r.confirmed_by) or ''} {_hhmm(r.confirmed_at)}".strip()
            row.update(plant_seq=r.plant_seq, crew_seq=r.crew_seq, item_name=items.get(r.item_seq), erp_wo_no=wos.get(r.wo_seq), shift_name=row["shift_kind_name"],
                       anomaly=", ".join(flags) or None, confirm_text=conf)
            out.append(row)
        return out

    def _persons(self, s, days: list[dict], only_date=None) -> list[dict]:
        ws = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({d["worker_seq"] for d in days} or {-1})))}
        return [{"work_date": d["work_date"], "emp_no": ws[d["worker_seq"]].emp_no, "worker_name": ws[d["worker_seq"]].worker_name, "results": d["results"],
                 "labor_hr": d["labor_hr"], "day_hours": d["day_hours"], "ratio": d["ratio"], "flag_text": ", ".join(d["flags"]) or None}
                for d in days if only_date is None or d["work_date"] == only_date]

    def _edit(self, ctx: ScreenContext, r: PpResult) -> dict:
        s = ctx.session
        need_read_plant(ctx, r.plant_seq)
        wo = s.get(WoWorkorder, r.wo_seq)
        dt = None
        if r.defect_type_seq:
            from ...md.models import MdDefectType

            dt = s.get(MdDefectType, r.defect_type_seq)
        done = _sy.code_name(wo.status, session=s) == "완료" if wo else False
        head = {"result_seq": r.result_seq, "result_no": r.result_no, "erp_wo_no": wo.erp_wo_no if wo else None, "start_at": _fmt(r.start_at),
                "end_at": _fmt(r.end_at), "worked_break": bool(r.worked_break), "good_qty": r.good_qty, "bad_qty": r.bad_qty,
                "defect_type_cd": dt.defect_type_cd if dt else None, "is_proc_done": bool(r.is_proc_done), "remark": r.remark,
                "wo_done_notice": "작업지시가 ERP 완료입니다. 정정·취소하면 ERP 완료가 되돌려질 수 있습니다(생산관리만)." if done else None,
                "confirm_done": False, "reason": None}
        workers = [{"serl": w["serl"], "emp_no": w["emp_no"], "worker_name": w["worker_name"], "role": w["role"], "is_rep": w["is_rep"],
                    "from_at": _fmt(w["from_at"]), "to_at": _fmt(w["to_at"]), "leave_reason": w["leave_reason"]} for w in pv.worker_rows(s, r)]
        stops = [{"stop_seq": p["stop_seq"], "stop_reason": p["stop_reason"], "from_at": _fmt(p["from_at"]), "to_at": _fmt(p["to_at"]), "memo": p["memo"]}
                 for p in pv.stop_rows(s, r)]
        return {"head": head, "sheets": {"edit_workers": {"rows": workers}, "edit_stops": {"rows": stops}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("result_seq"):
            r = s.get(PpResult, int(key["result_seq"]))
            if r is None:
                raise NotFound("없는 실적입니다. 다시 조회하십시오.")
            res = self._edit(ctx, r)
            day = person_days(s, list(s.scalars(select(PpResult).where(PpResult.crew_seq == r.crew_seq, PpResult.work_date == r.work_date))))
            res["sheets"]["persons"] = {"rows": self._persons(s, day, r.work_date)}
            return res
        plant, crew = cond.get("plant_seq"), cond.get("crew_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        if crew is None:
            raise Invalid("작업반을 고르십시오.")
        need_read_plant(ctx, plant)
        c = s.get(MdCrew, crew)
        if c is None or c.plant_seq != plant:
            raise Invalid("이 공장의 작업반이 아닙니다.")
        d0, d1 = self._dates(cond)
        q = select(PpResult).where(PpResult.plant_seq == plant, PpResult.crew_seq == crew, PpResult.status != _sy.code("3501", "취소", session=s))
        if d0:
            q = q.where(PpResult.work_date >= d0)
        if d1:
            q = q.where(PpResult.work_date <= d1)
        results_all = list(s.scalars(q.order_by(PpResult.work_date, PpResult.start_at, PpResult.result_seq).limit(LIMIT)))
        days = person_days(s, results_all)
        rows = self._rows(s, results_all, days)
        if flag(cond, "unconfirmed_only", True):
            rows = [r for r in rows if r["status_name"] == "종료" and r["confirmed_at"] is None]  # 확인 대상은 종료 실적
        if flag(cond, "anomaly_only"):
            rows = [r for r in rows if r["anomaly"]]
        return {"head": None, "sheets": {"results": {"rows": rows}, "persons": {"rows": self._persons(s, days)},
                                         "edit_workers": {"rows": []}, "edit_stops": {"rows": []}}}

    # ------------------------------------------------------------ 버튼
    def _results(self, ctx: ScreenContext, rows: list[dict]) -> list[int]:
        seqs = need_rows(rows, "result_seq", "실적")
        for seq in seqs:
            r = ctx.session.get(PpResult, seq)
            if r is None:
                raise NotFound("없는 실적입니다. 다시 조회하십시오.")
            need_write_plant(ctx, r.plant_seq)
        return seqs

    def action_confirm(self, ctx, key, rows, params) -> dict:
        seqs = self._results(ctx, rows)
        out = run(rs.confirm_results, seqs, pctx(ctx), session=ctx.session)
        return {"message": f"{out['count']}건을 확인했습니다."}

    def action_unconfirm(self, ctx, key, rows, params) -> dict:
        seqs = self._results(ctx, rows)
        out = run(rs.confirm_results, seqs, pctx(ctx), undo=True, session=ctx.session)
        return {"message": f"{out['count']}건의 확인을 취소했습니다."}

    def action_cancel(self, ctx, key, rows, params) -> dict:
        seqs = self._results(ctx, rows)
        warn: list[str] = []
        for seq in seqs:
            out = run(pps.pp_save_result, "취소", pctx(ctx), {"result_seq": seq, "reason": params.get("reason"),
                                                              "confirm_done": truth(params.get("confirm_done"))}, session=ctx.session)
            warn += out.get("warnings") or []
        return {"message": f"{len(seqs)}건을 취소했습니다." + ("".join(f" {w}" for w in warn))}

    def action_add(self, ctx, key, rows, params) -> dict:
        s = ctx.session
        wo = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(params["erp_wo_no"]).strip())).first()
        if wo is None:
            raise NotFound("없는 작업지시번호입니다.")
        need_write_plant(ctx, wo.plant_seq)
        emps = [x.strip() for x in str(params["emp_nos"]).split(",") if x.strip()]
        data = {"wo_seq": wo.wo_seq, "start_at": params["start_at"], "end_at": params["end_at"], "reason": params.get("reason"),
                "workers": [{"emp_no": e, "is_rep": i == 0} for i, e in enumerate(emps)], "good_qty": params.get("good_qty"),
                "bad_qty": params.get("bad_qty"), "defect_type_cd": params.get("defect_type_cd"), "is_proc_done": truth(params.get("is_proc_done")),
                "worked_break": truth(params.get("worked_break"))}
        if params.get("stop_reason") or params.get("stop_from") or params.get("stop_to"):
            data["stops"] = [{"stop_reason": params.get("stop_reason"), "from_at": params.get("stop_from"), "to_at": params.get("stop_to")}]
        out = run(pps.pp_save_result, "추가", pctx(ctx), data, session=s)
        return {"message": f"실적 {out['result_no']}을(를) 추가했습니다." + "".join(f" {w}" for w in out.get("warnings") or [])}

    # ------------------------------------------------------------ [정정] = 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head or not head.get("result_seq"):
            raise Invalid("정정할 실적을 먼저 고르십시오.")
        r = s.get(PpResult, int(head["result_seq"]))
        if r is None:
            raise NotFound("없는 실적입니다. 다시 조회하십시오.")
        need_write_plant(ctx, r.plant_seq)
        data: dict = {"result_seq": r.result_seq, "reason": head.get("reason"), "confirm_done": truth(head.get("confirm_done"))}
        for f in ("start_at", "end_at"):
            v = rs.to_dt(head.get(f), "시작 시각" if f == "start_at" else "종료 시각")
            if v is not None and v != getattr(r, f):
                data[f] = v
        if "worked_break" in head and truth(head["worked_break"]) != bool(r.worked_break):
            data["worked_break"] = truth(head["worked_break"])
        for f in ("good_qty", "bad_qty"):
            if head.get(f) not in (None, ""):
                try:
                    v = Decimal(str(head[f]))
                except Exception:  # noqa: BLE001
                    raise Invalid("수량이 숫자가 아닙니다.") from None
                if v != getattr(r, f):
                    data[f] = v
        if "is_proc_done" in head and truth(head["is_proc_done"]) != bool(r.is_proc_done):
            data["is_proc_done"] = truth(head["is_proc_done"])
        cur_dt = self._edit(ctx, r)["head"]["defect_type_cd"]
        new_dt = (head.get("defect_type_cd") or "").strip() or None
        if new_dt != cur_dt and new_dt:
            data["defect_type_cd"] = new_dt
        if head.get("remark") is not None and (head.get("remark") or None) != (r.remark or None):
            data["remark"] = head.get("remark")
        wchg, schg = [x for x in sheets.get("edit_workers", []) if x.get("_state") in ("A", "U", "D")], [
            x for x in sheets.get("edit_stops", []) if x.get("_state") in ("A", "U", "D")]
        if wchg:
            data["workers"] = self._merge_workers(s, r, wchg)
        if schg:
            data["stops"] = self._merge_stops(s, r, schg)
        out = run(pps.pp_save_result, "정정", pctx(ctx), data, session=s)
        return {"key": {"result_seq": r.result_seq}, "message": f"실적 {out['result_no']}을(를) 정정했습니다(통지 순번 {out['seq_no']})."
                + "".join(f" {w}" for w in out.get("warnings") or [])}

    def _merge_workers(self, s, r: PpResult, changes: list[dict]) -> list[dict]:
        cur = {w["serl"]: {"worker_seq": w["worker_seq"], "role": w["role"], "from_at": w["from_at"], "to_at": w["to_at"], "is_rep": w["is_rep"],
                           "leave_reason": w["leave_reason"]} for w in pv.worker_rows(s, r)}
        order = list(cur)
        for ch in changes:
            st, serl = ch["_state"], ch.get("serl")
            if st == "D":
                cur.pop(serl, None)
            elif st == "U" and serl in cur:
                x = cur[serl]
                for f in ("role", "is_rep", "from_at", "to_at", "leave_reason"):
                    if f in ch:
                        x[f] = ch[f]
                x["is_rep"] = truth(x["is_rep"]) if not isinstance(x["is_rep"], bool) else x["is_rep"]
            elif st == "A":
                emp = (ch.get("emp_no") or "").strip()
                if not emp:
                    raise Invalid("작업자 행의 사번을 넣으십시오.")
                n = max([*order, *cur, 0]) + 1
                order.append(n)
                cur[n] = {"emp_no": emp, "role": ch.get("role"), "from_at": ch.get("from_at"), "to_at": ch.get("to_at"), "is_rep": truth(ch.get("is_rep")),
                          "leave_reason": ch.get("leave_reason")}
        return [{k: v for k, v in x.items() if v not in (None, "") or k == "is_rep"} for x in cur.values()]

    def _merge_stops(self, s, r: PpResult, changes: list[dict]) -> list[dict]:
        cur = {p["stop_seq"]: {"stop_reason": p["stop_reason"], "from_at": p["from_at"], "to_at": p["to_at"], "memo": p["memo"]} for p in pv.stop_rows(s, r)}
        n = max([*cur, 0])
        for ch in changes:
            st, seq = ch["_state"], ch.get("stop_seq")
            if st == "D":
                cur.pop(seq, None)
            elif st == "U" and seq in cur:
                for f in ("stop_reason", "from_at", "to_at", "memo"):
                    if f in ch:
                        cur[seq][f] = ch[f]
            elif st == "A":
                n += 1
                cur[n] = {"stop_reason": ch.get("stop_reason"), "from_at": ch.get("from_at"), "to_at": ch.get("to_at"), "memo": ch.get("memo")}
        return list(cur.values())

    # ------------------------------------------------------------ Jump
    def jump_to_results(self, ctx, rows):
        if not rows:
            raise Invalid("실적을 먼저 고르십시오.")
        r = rows[0]
        return {"program_id": "03-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}
