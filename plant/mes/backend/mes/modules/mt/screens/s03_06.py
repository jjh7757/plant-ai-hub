"""03-06 자재수령 (MES 03 5.18절) — 처리 화면. 위 시트 = ERP 출고 통지(IF-MES-09 수신본), 아래 탭 = 식별표·수신 기록.

- 조회조건: 공장★, 출고일(기간), 수령상태(기본 수령대기·수령), 수령구분, 프로젝트, 호기, 작업지시번호, 품명, LotNo, 용해번호, 출고번호.
- 머리 띠: 받은 뒤 보류 중인 IF-MES-09 건수(`held_count`, 누르면 01-32 Jump), `보이지 않는 행` 수(등급 때문에 뺀 행, 8.3절).
- 위 시트의 칸은 고칠 수 없다(ERP가 원천). 행을 고르면(`select_query`) 그 행의 식별표·수신 기록과 성적서 첨부 묶음(`attach_group_seq`)이 온다.
- 버튼: [수령 확인](기능 `MT.RECEIVE`, 수령대기 → 수령. 사내제작품은 바로 식별완료), [식별표 발행](Jump 03-07: 고른 행으로 새 식별표 문서를 채운다),
  [성적서 보기](가져오기가 완료된 첫 파일을 화면 보기 주소로 연다), [성적서 다시 가져오기](가져오기 실패 파일을 다시 대기로. 기능 `MT.RECEIVE`),
  Jump [연동내역조회](01-33), [연동대기열조회](01-32, 보류 건).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...ifm.models import IfOutbox
from ...ifm.services import dir_cd, state_cd
from ...md.models import MdItem
from ...sy import services as _sy
from ...sy.attach_services import attach_fetch_reset, attach_list
from .. import tag_services as ts
from ..models import MtIdtag, MtIssue, MtIssueLog
from ..view import issue_rows, tag_rows
from ._common import like, my_worker, need_grade, need_read_plant, need_rows, need_write_plant, plant_cond, run, scope_of

LIMIT = 2000
DEFAULT_STATUS = "3509001,3509002"  # 수령대기·수령(3.1절 순서)

ISSUE_COLS = [
    F("issue_seq", "통지", "int", hidden=True),
    F("out_date", "출고일", "date", readonly=True, width=90),
    F("erp_out_no", "출고번호", readonly=True, width=120),
    F("erp_out_serl", "행", "int", readonly=True, width=40),
    F("out_kind", "구분", "code", major="3510", readonly=True, width=70),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("pjt_no", "프로젝트번호", readonly=True, width=120),
    F("unit_no", "호기번호", readonly=True, width=70),
    F("item_no", "품번", readonly=True, width=140),
    F("item_name", "품명", readonly=True, width=140),
    F("spec", "규격", readonly=True, width=180),
    F("lot_no", "LotNo", readonly=True, width=120),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("mill_cert_no", "자재성적서번호", readonly=True, width=130),
    F("qty", "수량", "qty", readonly=True, width=90),
    F("unit_cd", "단위", readonly=True, width=50),
    F("out_wh_cd", "출고창고", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("file_count", "성적서 파일 수", "int", readonly=True, width=90),
    F("cert_state", "성적서 가져오기", readonly=True, width=100),
    F("recv_kind", "수령구분", "code", major="3518", readonly=True, width=80),
    F("recv_status", "수령상태", "code", major="3509", readonly=True, width=80),
    F("received_by_nm", "수령한 사람", readonly=True, width=90),
    F("received_at", "수령일시", "datetime", readonly=True, width=140),
    F("tag_count", "식별표 수", "int", readonly=True, width=70),
    F("untagged_qty", "남은 미식별 수량", "qty", readonly=True, width=110),
    F("last_recv_at", "최근 수신일시", "datetime", readonly=True, width=140),
    F("attach_group_seq", "성적서 묶음", "int", hidden=True),
]
TAG_COLS = [
    F("tag_seq", "식별표", "int", hidden=True),
    F("tag_no", "식별표 번호", readonly=True, width=140),
    F("qty", "수량", "qty", readonly=True, width=90),
    F("remain_qty", "남은 수량", "qty", readonly=True, width=90),
    F("status", "상태", "code", major="3511", readonly=True, width=80),
    F("verify_result", "대조 결과", "code", major="3512", readonly=True, width=80),
    F("verified_by_nm", "대조한 사람", readonly=True, width=90),
    F("verified_at", "대조일시", "datetime", readonly=True, width=140),
    F("canceled_note", "표시", readonly=True, width=160),
]
LOG_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("received_at", "수신일시", "datetime", readonly=True, width=140),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("out_kind", "구분", "code", major="3510", readonly=True, width=70),
    F("result", "처리결과", readonly=True, width=70),
    F("changed_cols", "바뀐 칸", readonly=True, width=240),
    F("message", "내용", readonly=True, width=320),
    F("request_id", "요청ID", readonly=True, width=240),
]


def tag_log_rows(ctx: ScreenContext, issue: MtIssue) -> tuple[list[dict], list[dict]]:
    s = ctx.session
    tags = list(s.scalars(select(MtIdtag).where(MtIdtag.issue_seq == issue.issue_seq).order_by(MtIdtag.tag_seq)))
    rows = tag_rows(s, tags)
    canceled = issue.recv_status == _sy.code("3509", "출고취소", session=s)
    for r in rows:
        r["canceled_note"] = "출고취소된 자재" if canceled else None
    logs = [{"log_seq": g.log_seq, "received_at": g.received_at, "seq_no": g.seq_no, "out_kind": g.out_kind, "result": g.result,
             "changed_cols": g.changed_cols, "message": g.message, "request_id": g.request_id}
            for g in s.scalars(select(MtIssueLog).where(MtIssueLog.erp_out_no == issue.erp_out_no, MtIssueLog.erp_out_serl == issue.erp_out_serl)
                               .order_by(MtIssueLog.log_seq.desc()))]
    return rows, logs


def held_count(ctx: ScreenContext) -> int:
    s = ctx.session
    return int(s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.if_no == "IF-MES-09", IfOutbox.direction == dir_cd("받음"), IfOutbox.state == state_cd("보류"))) or 0)


@screen("03-06")
class MaterialReceiveScreen(Screen):
    module = "mt"
    name = "자재수령"
    kind = "처리"
    attach = True
    attach_source = ("mt_issue", "issue_seq")
    cond = [
        plant_cond(),
        F("out_from", "출고일(부터)", "date"), F("out_to", "출고일(까지)", "date"),
        F("recv_status", "수령상태", "multi", major="3509", default=DEFAULT_STATUS),
        F("recv_kind", "수령구분", "code", major="3518"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("erp_wo_no", "작업지시번호"), F("item_name", "품명"),
        F("lot_no", "LotNo"), F("heat_no", "용해번호"), F("erp_out_no", "출고번호"),
    ]
    head = Head(key=["held_count"], fields=[
        F("held_count", "보류 중 수신 건수", "int", readonly=True),
        F("hidden_rows", "보이지 않는 행", "int", readonly=True),
        F("attach_group_seq", "성적서", "int", hidden=True),
    ])
    sheets = [
        Sheet(id="issue", label="출고 통지", key=["issue_seq"], columns=ISSUE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="tags", label="식별표", key=["tag_seq"], columns=TAG_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="log", label="수신 기록", key=["log_seq"], columns=LOG_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [Tab(id="tags", label="식별표", blocks=["tags"]), Tab(id="log", label="수신 기록", blocks=["log"])]
    actions = [
        Action(id="receive", label="수령 확인", need="rw", scope="rows", ask="고른 출고 행을 수령 확인하시겠습니까?", action_cd="MT.RECEIVE"),
        Action(id="view_cert", label="성적서 보기", need="read", scope="rows"),
        Action(id="refetch_cert", label="성적서 다시 가져오기", need="rw", scope="rows", action_cd="MT.RECEIVE"),
    ]
    jumps = [
        Jump(id="to_tag", label="식별표 발행", target="03-07", **{"from": "issue"}),
        Jump(id="to_log", label="연동내역조회", target="01-33", **{"from": "issue"}),
        Jump(id="to_outbox", label="연동대기열조회", target="01-32", **{"from": "head"}),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("issue_seq"):
            iss = s.get(MtIssue, int(key["issue_seq"]))
            if iss is None:
                raise NotFound("없는 출고 통지입니다. 다시 조회하십시오.")
            need_read_plant(ctx, iss.plant_seq)
            need_grade(ctx, iss.sec_grade, "이 출고 통지")
            tags, logs = tag_log_rows(ctx, iss)
            return {"head": {"held_count": held_count(ctx), "hidden_rows": 0, "attach_group_seq": iss.attach_group_seq},
                    "sheets": {"tags": {"rows": tags}, "log": {"rows": logs}}}
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        sc = scope_of(ctx)
        q = select(MtIssue).where(MtIssue.plant_seq == plant)
        if cond.get("out_from"):
            q = q.where(MtIssue.out_date >= cond["out_from"])
        if cond.get("out_to"):
            q = q.where(MtIssue.out_date <= cond["out_to"])
        statuses = [x for x in (cond.get("recv_status") or DEFAULT_STATUS).split(",") if x]
        q = q.where(MtIssue.recv_status.in_(statuses))
        if cond.get("recv_kind"):
            q = q.where(MtIssue.recv_kind == cond["recv_kind"])
        for col in ("pjt_no", "unit_no", "erp_wo_no"):
            if cond.get(col):
                q = q.where(getattr(MtIssue, col).like(like(cond[col])))
        if cond.get("lot_no"):
            q = q.where(MtIssue.lot_no.like(like(cond["lot_no"])))
        if cond.get("heat_no"):
            q = q.where(MtIssue.heat_no.like(like(cond["heat_no"])))
        if cond.get("erp_out_no"):
            q = q.where(MtIssue.erp_out_no.like(like(cond["erp_out_no"])))
        if cond.get("item_name"):
            q = q.where(MtIssue.item_seq.in_(select(MdItem.item_seq).where(MdItem.item_name.like(like(cond["item_name"])))))
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        visible_q = q.where(MtIssue.sec_grade.in_(sc.grades or ["-"]))
        rows = list(s.scalars(visible_q.order_by(MtIssue.out_date.desc(), MtIssue.erp_out_no, MtIssue.erp_out_serl).limit(LIMIT)))
        hidden = total - int(s.scalar(select(func.count()).select_from(visible_q.subquery())) or 0)
        return {"head": {"held_count": held_count(ctx), "hidden_rows": hidden, "attach_group_seq": None},
                "sheets": {"issue": {"rows": issue_rows(s, rows)}, "tags": {"rows": []}, "log": {"rows": []}}}

    # ------------------------------------------------------------ 버튼
    def _issues(self, ctx: ScreenContext, rows: list[dict], *, write: bool) -> list[MtIssue]:
        out = []
        for seq in need_rows(rows, "issue_seq", "출고 통지 행"):
            iss = ctx.session.get(MtIssue, seq)
            if iss is None:
                raise NotFound("없는 출고 통지입니다. 다시 조회하십시오.")
            (need_write_plant if write else need_read_plant)(ctx, iss.plant_seq)
            need_grade(ctx, iss.sec_grade, "이 출고 통지")
            out.append(iss)
        return out

    def action_receive(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        warnings: list[str] = []
        issues = self._issues(ctx, rows, write=True)
        for iss in issues:
            r = run(ts.mt_issue_receive, iss.issue_seq, worker_seq=my_worker(ctx), session=s)
            warnings += [f"{iss.erp_out_no}-{iss.erp_out_serl} {w}" for w in r["warnings"]]
        msg = f"{len(issues)}건을 수령 확인했습니다."
        return {"message": msg + (" " + " ".join(warnings) if warnings else "")}

    def action_view_cert(self, ctx: ScreenContext, key, rows, params) -> dict:
        iss = self._issues(ctx, rows[:1], write=False)[0]
        files = attach_list(iss.attach_group_seq, session=ctx.session) if iss.attach_group_seq else []
        ready = [f for f in files if f.get("fetch_status") in (None, "완료")]
        if not ready:
            raise Conflict("성적서 사본이 아직 없습니다(가져오는 중이거나 실패했습니다).")
        f = ready[0]
        return {"message": f"성적서 {f['file_name']}을(를) 엽니다.",
                "open_url": f"/api/v1/mes/sy/attach/{iss.attach_group_seq}/{f['serl']}?program_id=03-06"}

    def action_refetch_cert(self, ctx: ScreenContext, key, rows, params) -> dict:
        n = 0
        for iss in self._issues(ctx, rows, write=True):
            for f in attach_list(iss.attach_group_seq, session=ctx.session) if iss.attach_group_seq else []:
                if f.get("fetch_status") == "실패":
                    attach_fetch_reset(iss.attach_group_seq, f["serl"], session=ctx.session)
                    n += 1
        if not n:
            raise Conflict("가져오기에 실패한 성적서가 없습니다.")
        return {"message": f"{n}개 파일을 다시 가져오기로 걸었습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_tag(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        iss = self._issues(ctx, rows[:1], write=False)[0]
        item = ctx.session.get(MdItem, iss.item_seq)
        remain = max(iss.qty - (iss.tagged_qty or 0), 0)
        head = {"issue_seq": iss.issue_seq, "erp_out_no": iss.erp_out_no, "erp_out_serl": iss.erp_out_serl, "erp_wo_no": iss.erp_wo_no,
                "pjt_no": iss.pjt_no, "unit_no": iss.unit_no, "item_seq": iss.item_seq, "item_no": item.item_no if item else None,
                "item_nm": item.item_name if item else None, "spec": item.spec if item else None, "lot_no": iss.lot_no, "heat_no": iss.heat_no,
                "mill_cert_no": iss.mill_cert_no, "qty": remain, "unit_cd": iss.unit_cd, "sec_grade": iss.sec_grade,
                "recv_status": iss.recv_status}
        return {"program_id": "03-07", "init": {"head": head, "sheets": {}}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        iss = self._issues(ctx, rows[:1], write=False)[0]
        today = clock.today()
        return {"program_id": "01-33", "cond": {"if_no": "IF-MES-09", "direction": dir_cd("받음"), "if_key": iss.erp_out_no,
                                                 "log_from": (today - timedelta(days=30)).isoformat(), "log_to": today.isoformat()}}

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        today = clock.today()
        return {"program_id": "01-32", "cond": {"if_no": "IF-MES-09", "direction": dir_cd("받음"), "state": state_cd("보류"),
                                                 "created_from": (today - timedelta(days=30)).isoformat(), "created_to": today.isoformat()}}
