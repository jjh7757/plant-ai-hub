"""05-05 NCR 상세 (설계서 05 5.5절, 8.3절) — 05-04·05-06·알림 링크에서 여는 창. 머리(부적합번호·상태·처리유형·프로젝트·호기·모듈·작업)와 탭
`부적합정보`·`검사 결과`·`상태 이력`·`일정 영향`·`이슈`·`첨부`.

- 받은 값은 모두 읽기 전용이다. 사람이 하는 일은 **작업 연결·해제**(`link`·`unlink`)와 **첨부**(올리기·지우기)뿐이고 둘 다 `MF_LINK`(PM·PL, 검사·시험 STAGE 작업의 담당자)만 한다(403).
  첨부는 04 `file_put`·`file_list`·`file_get`·`file_remove`를 주인 종류 `NCR`·주인 키 `ncr_seq`로 부르고 등급은 NCR의 등급을 넘긴다. MES의 부적합 보고서 원본은 오지 않는다.
- 조회는 프로젝트의 `IS_VIEW`. 머리의 `can_link`가 참이면 화면이 `작업 연결`·`연결 풀기`·첨부 버튼을 보인다.
- 일정 영향 탭의 시트 `impact`는 `kind`(① 연결 작업 · ② 후속 작업 · ③ Over-run · ④ 호기 납기)별 줄이다.
"""

from __future__ import annotations

import base64
import binascii

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import codehelps  # noqa: F401
from .. import detail_view as dv
from .. import ncr as ncr_mod
from ..common import TaskIndex
from ..models import MfNcr
from .s0504 import LINK_PARAMS

HEAD = [
    F("ncr_seq", "NCR", "int", hidden=True), F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True), F("task_seq", "작업", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True), F("status", "상태", readonly=True), F("disp_kind", "처리유형", readonly=True),
    F("erp_unit_no", "호기(설비)", readonly=True), F("module_no", "모듈", readonly=True), F("task_label", "작업", readonly=True),
    F("issue_date", "발행일", "date", readonly=True), F("proc_name", "공정", readonly=True), F("target_desc", "대상", readonly=True),
    F("content", "부적합 내용", "textarea", readonly=True), F("defect_type", "불량유형", readonly=True), F("defect_cause", "불량원인", readonly=True),
    F("repair_rev", "보수차수", readonly=True), F("qty", "대상수량", "qty", readonly=True), F("rework_wo_no", "재작업지시번호", readonly=True),
    F("closed_date", "종결일", "date", readonly=True), F("sec_grade", "등급", "code", major="1008", readonly=True),
    F("data_origin", "출처", "code", major="1009", readonly=True), F("recv_task_key", "받은 작업 키", readonly=True), F("link_src_name", "연결 출처", readonly=True),
    F("recv_at", "최근 수신일시", "datetime", readonly=True), F("age_days", "경과일수", "int", readonly=True), F("can_link", "연결 가능", "check", hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
INFO = ["issue_date", "proc_name", "target_desc", "content", "defect_type", "defect_cause", "disp_kind", "repair_rev", "qty", "rework_wo_no", "closed_date",
        "sec_grade", "data_origin", "recv_task_key", "task_label", "link_src_name", "recv_at"]
INSP = [F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True, width=130), F("insp_date", "검사일", "date", readonly=True, width=90),
        F("proc_name", "공정", readonly=True, width=110), F("judge", "판정", readonly=True, width=60), F("insp_party", "검사주체", readonly=True, width=80),
        F("report_no", "성적서번호", readonly=True, width=110), F("repair_rev", "보수차수", readonly=True, width=70), F("retest_ok", "재검사 합격", "check", readonly=True, width=80)]
LOG = [F("ncr_log_seq", "이력", "int", hidden=True), F("status", "상태", readonly=True, width=90), F("disp_kind", "처리유형", readonly=True, width=80),
       F("recv_at", "받은 시각", "datetime", readonly=True, width=140), F("days_since_prev", "이전 단계부터 일수", "int", readonly=True, width=110)]
IMPACT = [F("kind", "구분", readonly=True, width=100), F("label", "작업 · 호기", readonly=True, width=240), F("plan_text", "계획", readonly=True, width=90),
          F("fc_text", "예상", readonly=True, width=90), F("float_days", "여유·일수", "int", readonly=True, width=80), F("state", "상태", readonly=True, width=140)]
ISSUE = [F("issue_seq", "이슈", "int", hidden=True), F("issue_label", "ID", readonly=True, width=60), F("title", "제목", readonly=True, width=300),
         F("status", "상태", readonly=True, width=70), F("action_name", "조치자", readonly=True, width=80), F("want_date", "조치희망일", "date", readonly=True, width=90),
         F("comment_cnt", "댓글", "int", readonly=True, width=50)]
FILES = [F("file_seq", "파일", "int", hidden=True), F("file_name", "파일명", readonly=True, width=240), F("ver_no", "버전", "int", readonly=True, width=50),
         F("uploaded_by_name", "등록자", readonly=True, width=90), F("uploaded_at", "등록일", "datetime", readonly=True, width=140), F("uploaded_by", "등록자 키", "int", hidden=True)]


def _sheet(sid, label, key, cols, **kw):
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


@screen("05-05")
class NcrDetailScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG03", "PIN09")  # 05-04·05-06(04-08 안)에서 열린다
    in_menu = False
    name = "NCR 상세"
    kind = "입력"
    buttons = ["query"]
    cond = [F("ncr_seq", "NCR", "int")]
    head = Head(key=["ncr_seq"], fields=HEAD)
    tabs = [Tab(id="info", label="부적합정보", blocks=[], head_fields=INFO), Tab(id="insp", label="검사 결과", blocks=["insp"]), Tab(id="log", label="상태 이력", blocks=["log"]),
            Tab(id="impact", label="일정 영향", blocks=["impact"]), Tab(id="issue", label="이슈", blocks=["issue"]), Tab(id="files", label="첨부", blocks=["files"])]
    sheets = [_sheet("insp", "검사 결과", "insp_seq", INSP), _sheet("log", "상태 이력", "ncr_log_seq", LOG), _sheet("impact", "일정 영향", "kind", IMPACT),
              _sheet("issue", "이슈", "issue_seq", ISSUE, dblclick_jump="open_issue"), _sheet("files", "첨부파일", "file_seq", FILES)]
    jumps = [Jump(id="open_issue", label="이슈 열기", target="04-09", from_="issue")]
    actions = [Action(id="link", label="작업 연결", need="rw", scope="doc", params=LINK_PARAMS),
               Action(id="unlink", label="연결 풀기", need="rw", scope="doc", ask="작업 연결을 풀겠습니까?"),
               Action(id="attach_add", label="첨부 올리기", need="rw", scope="doc",
                      params=[F("file_name", "파일명", required=True), F("file_data", "파일 내용(base64)", "textarea", required=True)]),
               Action(id="attach_remove", label="첨부 삭제", need="rw", scope="rows", ask="선택한 파일을 삭제하시겠습니까?"),
               Action(id="attach_download", label="첨부 내려받기", need="read", scope="rows")]

    def _load(self, s, seq) -> MfNcr:
        n = s.get(MfNcr, int(seq)) if seq else None
        if n is None:
            raise NotFound("부적합을 찾을 수 없습니다.")
        return n

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("ncr_seq") or cond.get("ncr_seq")
        if not seq:
            raise Invalid("부적합을 정해야 합니다.")
        n = self._load(s, seq)
        self.require_project(ctx, n.pjt_seq, "IS_VIEW")
        from ...gr.services import file_list

        head = dv.ncr_head(s, n)
        head["can_link"] = ncr_mod.can_link(s, ctx.user.user_seq, n.pjt_seq)
        return {"head": head, "sheets": {
            "insp": {"rows": dv.ncr_insp_rows(s, n)}, "log": {"rows": dv.ncr_log_rows(s, n)}, "impact": {"rows": dv.ncr_impact_rows(s, n)},
            "issue": {"rows": dv.ncr_issue_rows(s, n)}, "files": {"rows": file_list(s, owner_kind="NCR", owner_key=n.ncr_seq)}}}

    def _doc(self, ctx: ScreenContext, key: dict | None, need: str) -> MfNcr:
        n = self._load(ctx.session, (key or {}).get("ncr_seq"))
        self.require_project(ctx, n.pjt_seq, need)
        return n

    def action_link(self, ctx, key, rows, params):
        n = self._doc(ctx, key, "IS_VIEW")
        seq = params.get("link_task_seq")
        t = TaskIndex(ctx.session, [n.pjt_seq]).by_seq.get(int(seq)) if seq else None
        if t is None:
            raise Invalid("그 프로젝트의 작업을 고르십시오.")
        ncr_mod.link_task(ctx.session, ncr_seq=n.ncr_seq, task_key=t.task_key, user_seq=ctx.user.user_seq)
        return {"message": "작업에 연결했습니다(수동).", "key": {"ncr_seq": n.ncr_seq}}

    def action_unlink(self, ctx, key, rows, params):
        n = self._doc(ctx, key, "IS_VIEW")
        ncr_mod.link_task(ctx.session, ncr_seq=n.ncr_seq, task_key=None, user_seq=ctx.user.user_seq)
        return {"message": "작업 연결을 풀었습니다.", "key": {"ncr_seq": n.ncr_seq}}

    def action_attach_add(self, ctx, key, rows, params):
        from ...gr.services import file_put

        s = ctx.session
        n = self._doc(ctx, key, "IS_VIEW")
        ncr_mod.require_link(s, ctx.user.user_seq, n.pjt_seq)
        try:
            data = base64.b64decode(params.get("file_data") or "", validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용이 base64 글이 아닙니다.") from None
        r = file_put(s, owner_kind="NCR", owner_key=n.ncr_seq, file_name=params["file_name"], data=data, pjt_seq=n.pjt_seq, user_seq=ctx.user.user_seq,
                     sec_grade=n.sec_grade, data_origin=n.data_origin, allow_doc=False)
        return {"message": "파일을 올렸습니다.", "result": {"file_seq": r["file_seq"], "ver_no": r["ver_no"]}, "key": {"ncr_seq": n.ncr_seq}}

    def _file(self, ctx: ScreenContext, rows: list[dict]):
        from ...gr.models import DvFile

        if not rows or rows[0].get("file_seq") is None:
            raise Invalid("파일을 고르십시오.")
        f = ctx.session.get(DvFile, int(rows[0]["file_seq"]))
        if f is None or f.owner_kind_cd != code("4032", "NCR", session=ctx.session) or not f.owner_key.isdigit():
            raise NotFound("파일을 찾을 수 없습니다.")
        return f, self._load(ctx.session, int(f.owner_key))

    def action_attach_remove(self, ctx, key, rows, params):
        from ...gr.services import file_remove

        f, n = self._file(ctx, rows)
        self.require_project(ctx, n.pjt_seq, "IS_VIEW")
        ncr_mod.require_link(ctx.session, ctx.user.user_seq, n.pjt_seq)
        file_remove(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 삭제했습니다."}

    def action_attach_download(self, ctx, key, rows, params):
        from ...gr.services import file_get

        f, n = self._file(ctx, rows)
        self.require_project(ctx, n.pjt_seq, "IS_VIEW")
        r = file_get(ctx.session, file_seq=f.file_seq, user_seq=ctx.user.user_seq)
        return {"message": "파일을 가져왔습니다.", "result": {"file_name": r["file_name"], "content_type": r["content_type"], "size_bytes": r["size_bytes"],
                                                          "data_b64": base64.b64encode(r["data"]).decode("ascii")}}

    def jump_open_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("issue_seq"):
            raise Invalid("연결된 이슈가 없습니다.")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}
