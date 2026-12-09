"""04-06 연속성기록 (MES 04 5.14절, 7.5절). 용접사의 프로세스별 사용일 기록(welder's log).

- 시트 = 연속성 기록. 용접기록·자격시험 출처 행은 자동으로 생기고 `승인`이다. 수동 기록은 `대기`로 들어가 승인되기 전에는 판정에 들어가지 않는다.
- 머리 = 수동 기록 한 건. 신규 + [저장]이 [수동 기록 추가]다(기능 `WD.LOG.MANUAL`, 용접관리·반장. 반장은 자기 작업반 명단의 용접사만).
  증빙 파일★은 공용 첨부 탭(머리의 `attach_group_seq` = 그 기록의 `evidence_attach_group_seq`)이다.
- [승인]·[반려]·[기록 정정]은 `WD.LOG.APPROVE`(용접관리). 승인은 넣은 사람과 다른 사람. 정정은 지우지 않고 `정정` 표시와 사유를 남기고 판정에서 뺀다.
- 화면 권한은 `FOREMAN` RW 예외(8.1절)가 seed에 있다. 데이터 권한: 그 작업자의 공장이 읽기 공장일 때만 보이고 쓰기 공장일 때만 넣는다(8.3절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from ...md.models import MdWorker
from ...md.screens._common import need_write_plant
from ...md.screens._doc_common import user_labels
from ...sy import attach_services as att
from ...sy.services import code
from .. import qual_services as qs
from ..models import WdWelder, WdWelderLog
from ._common import need_read_plant, plant_cond, read_plants, truth
from ._qual_common import need_welder_plant

PID = "04-06"

HEAD = [
    F("log_seq", "기록", "int", hidden=True),
    F("attach_group_seq", "증빙 파일", "int", hidden=True),
    F("welder_seq", "용접사", "help", help="welder", required=True, key_edit=True),
    F("process", "프로세스", "code", major="4501", required=True, key_edit=True),
    F("used_date", "사용일", "date", required=True, key_edit=True),
    F("place_text", "장소·작업", required=True, width=4, key_edit=True),
    F("supervisor", "감독자(이름·소속)", required=True, width=2, key_edit=True),
    F("approval", "승인상태", "code", major="4507", readonly=True),
    F("reject_reason", "반려 사유", readonly=True, width=3),
]
COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("used_date", "사용일", "date", readonly=True, width=90),
    F("stamp_no", "스탬프", readonly=True, width=65),
    F("worker_name", "성명", readonly=True, width=75),
    F("process", "프로세스", "code", major="4501", readonly=True, width=75),
    F("src_kind", "출처", "code", major="4506", readonly=True, width=75),
    F("pass_count", "패스 수", "int", readonly=True, width=60),
    F("joint_text", "이음번호(처음·마지막)", readonly=True, width=170),
    F("wo_nos", "작업지시번호", readonly=True, width=150),
    F("place_text", "장소·작업", readonly=True, width=180),
    F("supervisor", "감독자", readonly=True, width=100),
    F("evidence_count", "증빙", "int", readonly=True, width=50),
    F("approval", "승인상태", "code", major="4507", readonly=True, width=70),
    F("entered_by_nm", "넣은 사람", readonly=True, width=80),
    F("entered_at", "넣은 일", "datetime", readonly=True, width=120),
    F("approved_by_nm", "승인한 사람", readonly=True, width=80),
    F("approved_at", "승인한 일", "datetime", readonly=True, width=120),
    F("reject_reason", "반려 사유", readonly=True, width=140),
    F("is_corrected", "정정", "check", readonly=True, width=50),
    F("correct_reason", "정정 사유", readonly=True, width=140),
]


@screen(PID)
class ContinuityScreen(Screen):
    module = "wd"
    name = "연속성기록"
    kind = "입력"
    buttons = ["query", "new", "save"]
    actions = [
        Action(id="approve", label="승인", scope="rows", action_cd=qs.FN_LOG_APPROVE, ask="고른 수동 기록을 승인하시겠습니까? 승인하면 자격 상태를 다시 판정합니다."),
        Action(id="reject", label="반려", scope="rows", action_cd=qs.FN_LOG_APPROVE, ask="고른 수동 기록을 반려하시겠습니까?",
               params=[F("reason", "반려 사유", "textarea", required=True)]),
        Action(id="correct", label="기록 정정", scope="rows", action_cd=qs.FN_LOG_APPROVE,
               ask="고른 기록을 정정 표시하고 판정에서 빼시겠습니까?", params=[F("reason", "정정 사유", "textarea", required=True)]),
    ]
    cond = [
        plant_cond(),
        F("welder_seq", "용접사", "help", help="welder"),
        F("process", "프로세스", "code", major="4501"),
        F("used_from", "사용일 부터", "date"),
        F("used_to", "사용일 까지", "date"),
        F("src_kind", "출처", "code", major="4506"),
        F("approval", "승인상태", "code", major="4507"),
        F("pending_only", "승인 대기만", "check"),
    ]
    head = Head(key=["log_seq"], fields=HEAD)
    sheets = [Sheet(id="logs", label="연속성 기록", key=["log_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    select_query=True)]
    attach = True
    attach_source = ("wd_welder_log", "log_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("log_seq"):
            lg = s.get(WdWelderLog, int(key["log_seq"]))
            if lg is None:
                raise NotFound("기록이 없습니다. 다시 조회하십시오.")
            w = s.get(WdWelder, lg.welder_seq)
            need_welder_plant(ctx, w)
            return {"head": self._head(s, lg, w)}
        need_read_plant(ctx, cond.get("plant_seq"))
        q = (select(WdWelderLog, WdWelder, MdWorker).join(WdWelder, WdWelder.welder_seq == WdWelderLog.welder_seq)
             .join(MdWorker, MdWorker.worker_seq == WdWelder.worker_seq).where(MdWorker.plant_seq == int(cond["plant_seq"])))
        if cond.get("welder_seq"):
            q = q.where(WdWelderLog.welder_seq == int(cond["welder_seq"]))
        if cond.get("process"):
            q = q.where(WdWelderLog.process == cond["process"])
        if cond.get("used_from"):
            q = q.where(WdWelderLog.used_date >= cond["used_from"])
        if cond.get("used_to"):
            q = q.where(WdWelderLog.used_date <= cond["used_to"])
        if cond.get("src_kind"):
            q = q.where(WdWelderLog.src_kind == cond["src_kind"])
        if cond.get("approval"):
            q = q.where(WdWelderLog.approval == cond["approval"])
        if truth(cond.get("pending_only")):
            q = q.where(WdWelderLog.approval == code("4507", "대기", session=s))
        found = list(s.execute(q.order_by(WdWelderLog.used_date.desc(), WdWelderLog.log_seq.desc()).limit(2000)))
        lab = user_labels(s, {lg.entered_by for lg, _, _ in found} | {lg.approved_by for lg, _, _ in found})
        rows = []
        for lg, w, wk in found:
            files = len(att.attach_list(lg.evidence_attach_group_seq, session=s)) if lg.evidence_attach_group_seq else 0
            rows.append({"log_seq": lg.log_seq, "used_date": lg.used_date, "stamp_no": w.stamp_no, "worker_name": wk.worker_name,
                         "process": lg.process, "src_kind": lg.src_kind, "pass_count": lg.pass_count,
                         "joint_text": " ~ ".join(x for x in dict.fromkeys((lg.first_joint_no, lg.last_joint_no)) if x),
                         "wo_nos": lg.wo_nos, "place_text": lg.place_text, "supervisor": lg.supervisor, "evidence_count": files,
                         "approval": lg.approval, "entered_by_nm": lab.get(lg.entered_by), "entered_at": lg.entered_at,
                         "approved_by_nm": lab.get(lg.approved_by), "approved_at": lg.approved_at, "reject_reason": lg.reject_reason,
                         "is_corrected": lg.is_corrected, "correct_reason": lg.correct_reason})
        res: dict = {"sheets": {"logs": {"rows": rows}}}
        if ctx.query_from is None:
            res["head"] = None
        return res

    def _head(self, s, lg: WdWelderLog, w: WdWelder) -> dict:
        return {"log_seq": lg.log_seq, "attach_group_seq": lg.evidence_attach_group_seq, "welder_seq": w.welder_seq, "welder_cd": w.stamp_no,
                "welder_nm": s.get(MdWorker, w.worker_seq).worker_name, "process": lg.process, "used_date": lg.used_date,
                "place_text": lg.place_text, "supervisor": lg.supervisor, "approval": lg.approval, "reject_reason": lg.reject_reason}

    # ---------------------------------------------------------------- 저장 = [수동 기록 추가]
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        if head.get("log_seq"):
            raise Invalid("저장된 수동 기록은 고칠 수 없습니다. 잘못 넣었으면 [반려]하거나 [기록 정정]하십시오.")
        w = s.get(WdWelder, int(head["welder_seq"])) if head.get("welder_seq") else None
        if w is None:
            raise Invalid("용접사를 고르십시오.")
        wk = need_welder_plant(ctx, w)
        need_write_plant(ctx, wk.plant_seq, "연속성 기록 추가")
        lg = qs.manual_log_add(w.welder_seq, head, ctx.user, session=s)
        return {"key": {"log_seq": lg.log_seq}, "message": f"수동 기록을 넣었습니다({lg.used_date}). 용접관리의 승인 뒤에 자격 판정에 들어갑니다."}

    # ---------------------------------------------------------------- 처리 버튼
    def _logs(self, ctx: ScreenContext, rows: list[dict]) -> list[WdWelderLog]:
        s = ctx.session
        out = []
        for r in rows:
            lg = s.get(WdWelderLog, int(r["log_seq"])) if r.get("log_seq") else None
            if lg is None:
                continue
            need_write_plant(ctx, need_welder_plant(ctx, s.get(WdWelder, lg.welder_seq)).plant_seq, "연속성 기록 처리")
            out.append(lg)
        if not out:
            raise Invalid("처리할 기록을 시트에서 고르십시오.")
        return out

    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        res = [qs.manual_log_approve(lg.log_seq, ctx.user, session=ctx.session) for lg in self._logs(ctx, rows)]
        return {"message": f"{len(res)}건을 승인했습니다.", "result": {"states": [{"process": r["process"] if "process" in r else None, "state": r["state"]} for r in res]}}

    def action_reject(self, ctx: ScreenContext, key, rows, params) -> dict:
        logs = self._logs(ctx, rows)
        for lg in logs:
            qs.manual_log_reject(lg.log_seq, params["reason"], ctx.user, session=ctx.session)
        return {"message": f"{len(logs)}건을 반려했습니다."}

    def action_correct(self, ctx: ScreenContext, key, rows, params) -> dict:
        logs = self._logs(ctx, rows)
        for lg in logs:
            qs.log_correct(lg.log_seq, params["reason"], ctx.user, session=ctx.session)
        return {"message": f"{len(logs)}건을 정정 표시했습니다. 판정에서 뺍니다."}
