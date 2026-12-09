"""04-02 PQR등록 (MES 04 5.10절, 6.2절, 7.1절).

절차인정기록(PQR)의 머리와 [인증](작성 → 승인(인증) → 폐지)을 다룬다.

- 왼쪽 시트 = PQR 목록, 오른쪽 = 머리 + 탭 [쓰는 WPS]. 공용 화면 틀의 왼쪽 목록 배치(규격 2.5절). 04-01과 같은 모양이다.
- 본문·시험 성적 파일은 공용 첨부 부품(머리의 `attach_group_seq`)이다. 파일이 있어야 [인증]할 수 있다.
- 규칙(7.1절·5.10절)은 `wd/wps_services.py`가 지킨다: [인증]은 `WD.PQR.CERTIFY`(품질책임자)에 넣은 사람이 아닌 사람, 인증된 PQR은 고칠 수 없고
  [폐지]만 하며 그 PQR을 받침으로 쓰는 유효 WPS 조합이 있으면 폐지를 막는다. 저장·삭제는 `WD.WPS.EDIT`(WPS·PQR 작성).
- 등급(8.3절): PQR 기본 등급은 `대외비`다. 열람 상한보다 높은 PQR은 목록에서 빼고 열 수 없다(403).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...sy.services import code_name
from .. import wps_services as ws
from ..models import WdPqr
from ._common import DEFAULT_ORIGIN, DEFAULT_PQR_GRADE, MM, need_grade, over_ceiling, require_func, user_labels

PID = "04-02"
TABLE = "wd_pqr"

HEAD = [
    F("pqr_seq", "PQR", "int", hidden=True),
    F("attach_group_seq", "본문·시험 성적 파일", "int", hidden=True),
    F("pqr_no", "PQR 번호", required=True, key_edit=True),
    F("test_date", "시험일", "date", required=True),
    F("processes", "프로세스", required=True),
    F("base_spec_a", "모재 규격 A", required=True, width=2),
    F("base_spec_b", "모재 규격 B", required=True, width=2),
    F("p_no_a", "P번호 A", required=True),
    F("p_no_b", "P번호 B", required=True),
    F("thk_mm", "시험편 두께(mm)", MM, required=True),
    F("od_mm", "외경(mm)", MM),
    F("filler_class", "재료 분류", required=True),
    F("f_no", "F번호"),
    F("a_no", "A번호"),
    F("position", "자세"),
    F("preheat_c", "예열(°C)", "int"),
    F("interpass_c", "층간(°C)", "int"),
    F("pwht_text", "PWHT 조건", width=3),
    F("gas_text", "보호·퍼지 가스", width=3),
    F("electrical_text", "전기 조건", width=3),
    F("test_summary", "시험 결과 요약", "textarea", required=True, width=4),
    F("witness", "시험 입회·감독", width=2),
    F("test_org", "시험 기관", width=2),
    F("sec_grade", "등급", "code", major="1511", required=True, default=DEFAULT_PQR_GRADE),
    F("data_origin", "출처", "code", major="1512", default=DEFAULT_ORIGIN),
    F("status", "상태", "code", major="1510", readonly=True),
    F("certified_by_nm", "인증한 사람", readonly=True),
    F("certified_at", "인증한 일", "datetime", readonly=True),
    F("remark", "비고", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
LIST_COLS = [
    F("pqr_seq", "PQR", "int", hidden=True),
    F("pqr_no", "PQR 번호", readonly=True, width=130),
    F("test_date", "시험일", "date", readonly=True, width=90),
    F("processes", "프로세스", readonly=True, width=90),
    F("p_no", "P번호", readonly=True, width=70),
    F("thk_mm", "두께(mm)", MM, readonly=True, width=80),
    F("status", "상태", "code", major="1510", readonly=True, width=70),
]
WPS_COLS = [
    F("wps_rev_seq", "개정", "int", hidden=True),
    F("wps_no", "WPS 번호", readonly=True, width=120),
    F("rev_no", "Rev", readonly=True, width=50),
    F("status", "개정상태", "code", major="1510", readonly=True, width=80),
    F("combo_no", "조합 번호", "int", readonly=True, width=80),
]


@screen(PID)
class PqrScreen(Screen):
    module = "wd"
    name = "PQR등록"
    kind = "입력"
    actions = [
        Action(id="certify", label="인증", scope="doc", ask="이 PQR을 회사 명의로 인증하시겠습니까? 인증하면 고칠 수 없습니다.",
               action_cd=ws.FN_CERTIFY),
        Action(id="abolish", label="폐지", scope="doc", ask="이 PQR을 폐지하시겠습니까?", action_cd=ws.FN_CERTIFY),
    ]
    jumps = [Jump(id="to_wps", label="WPS등록", target="04-01", **{"from": "wps"})]
    cond = [
        F("pqr_no", "PQR 번호"),
        F("process", "프로세스", "code", major="4501"),
        F("p_no", "P번호"),
        F("test_date_from", "시험일(부터)", "date"),
        F("test_date_to", "시험일(까지)", "date"),
        F("status", "상태", "code", major="1510"),
    ]
    layout = Layout(left=["list"], left_width=420)
    head = Head(key=["pqr_seq"], fields=HEAD)
    tabs = [Tab(id="wps", label="쓰는 WPS", blocks=["wps"])]
    sheets = [
        Sheet(id="list", label="PQR", key=["pqr_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="wps", label="쓰는 WPS", key=["wps_rev_seq"], columns=WPS_COLS, editable=False, row_add=False, row_delete=False,
              dblclick_jump="to_wps"),
    ]
    attach = True
    attach_source = (TABLE, "pqr_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key:
            return self._one(ctx, key)
        return {"sheets": {"list": {"rows": self._list(ctx, cond)}}}

    def _list(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        q = select(WdPqr).order_by(WdPqr.pqr_no)
        if cond.get("pqr_no"):
            q = q.where(WdPqr.pqr_no.contains(cond["pqr_no"].strip()))
        if cond.get("process"):
            q = q.where(WdPqr.processes.contains(code_name(cond["process"], session=s)))
        if cond.get("p_no"):
            p = cond["p_no"].strip().upper()
            q = q.where((WdPqr.p_no_a == p) | (WdPqr.p_no_b == p))
        if cond.get("test_date_from"):
            q = q.where(WdPqr.test_date >= cond["test_date_from"])
        if cond.get("test_date_to"):
            q = q.where(WdPqr.test_date <= cond["test_date_to"])
        if cond.get("status"):
            q = q.where(WdPqr.status == cond["status"])
        return [{"pqr_seq": r.pqr_seq, "pqr_no": r.pqr_no, "test_date": r.test_date, "processes": r.processes,
                 "p_no": f"{r.p_no_a}-{r.p_no_b}", "thk_mm": r.thk_mm, "status": r.status}
                for r in s.scalars(q.limit(2000)) if not over_ceiling(ctx, r.sec_grade)]  # 8.3절: 열람 상한을 넘는 PQR은 가린다

    def _get(self, ctx: ScreenContext, key: dict | None) -> WdPqr:
        if not key or not key.get("pqr_seq"):
            raise Invalid("PQR을 먼저 고르십시오.")
        r = ctx.session.get(WdPqr, int(key["pqr_seq"]))
        if r is None:
            raise NotFound("PQR이 없습니다. 다시 조회하십시오.")
        need_grade(ctx, r.sec_grade, "PQR")
        return r

    def _one(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        r = self._get(ctx, key)
        who = user_labels(s, {r.certified_by})
        h = {c.name: getattr(r, c.name) for c in HEAD if hasattr(r, c.name)}
        h["certified_by_nm"] = who.get(r.certified_by)
        users = ws.pqr_users(r.pqr_seq, session=s)
        return {"head": h, "sheets": {"wps": {"rows": users}}}

    # ---------------------------------------------------------------- 저장·삭제
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, ws.FN_EDIT, "PQR 작성")
        head = head or {}
        if not head.get("pqr_seq"):
            r = ws.pqr_create(head, session=s)
        else:
            r = self._get(ctx, head)
            check_updated_at(r, head.get("updated_at"))
            ws.pqr_update(r, head, session=s)
        s.flush()
        return {"key": {"pqr_seq": r.pqr_seq}, "message": f"저장했습니다. PQR {r.pqr_no}"}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        require_func(ctx, ws.FN_EDIT, "PQR 삭제")
        r = self._get(ctx, key)
        no = r.pqr_no
        ws.pqr_delete(r.pqr_seq, session=ctx.session)
        return {"message": f"PQR {no}를 삭제했습니다."}

    # ---------------------------------------------------------------- 처리 버튼
    @staticmethod
    def _open(r: WdPqr, message: str) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"pqr_seq": r.pqr_seq}}}

    def action_certify(self, ctx: ScreenContext, key, rows, params) -> dict:
        r = self._get(ctx, key)
        ws.pqr_certify(r.pqr_seq, ctx.user, session=ctx.session)
        return self._open(r, f"PQR {r.pqr_no}를 인증했습니다.")

    def action_abolish(self, ctx: ScreenContext, key, rows, params) -> dict:
        r = self._get(ctx, key)
        ws.pqr_abolish(r.pqr_seq, ctx.user, session=ctx.session)
        return self._open(r, f"PQR {r.pqr_no}를 폐지했습니다.")

    # ---------------------------------------------------------------- Jump
    def jump_to_wps(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        seq = rows[0].get("wps_rev_seq") if rows else None
        if not seq:
            raise Invalid("쓰는 WPS 행을 먼저 고르십시오.")
        return {"key": {"wps_rev_seq": int(seq)}}
