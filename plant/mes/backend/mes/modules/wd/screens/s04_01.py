"""04-01 WPS등록 (MES 04 5.9절, 6.2절, 7.1절).

용접절차서(WPS)의 머리, 개정(작성 → 검토 → 승인 → 유효 → 폐지), 적용 조합·층·변경 변수를 다룬다.

- 왼쪽 시트 = WPS 목록, 오른쪽 = 머리(WPS + **지금 만지는 개정**) + 탭 [적용 조합]·[층]·[변경 변수]·[개정 이력]·[쓰는 이음]. 공용 화면 틀의
  왼쪽 목록 배치(규격 2.5절)다(01-19 표준류등록과 같은 모양. 설계서가 목록 배치를 따로 적지 않아 여러 WPS 중에서 고르려고 택했다).
- 만지는 개정은 진행 중(작성·검토·승인)인 개정, 없으면 유효 개정이다. 탭의 [개정 이력]에서 다른 개정을 고르면 그 개정을 연다(`작성`이 아니면 읽기만).
- 본문 파일은 공용 첨부 부품(머리의 `attach_group_seq` = 만지는 개정의 묶음)이다.
- 규칙(7.1절)은 `wd/wps_services.py`가 지킨다: 작성 개정만 고침, [승인]은 `WD.WPS.APPROVE`에 작성자가 아닌 사람, 필수 변수가 바뀌면 새 PQR,
  새 개정이 유효가 되면 앞 개정은 폐지. 저장·[새 개정]·[검토 요청]은 `WD.WPS.EDIT`(용접관리).
- 등급(8.3절): 열람 상한보다 높은 개정은 목록에서 빼고 열 수 없다(403).
"""

from __future__ import annotations

from sqlalchemy import exists, or_, select

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...sy import attach_services as att
from ...sy.services import code, code_name
from .. import wps_services as ws
from ..models import WdWps, WdWpsChange, WdWpsCombo, WdWpsLayer, WdWpsRev
from ._common import DEFAULT_GRADE, DEFAULT_ORIGIN, MM, default_plant, need_grade, over_ceiling, require_func, user_labels

PID = "04-01"
TABLE = "wd_wps_rev"

REV_FIELDS = [
    F("wps_rev_seq", "개정", "int", hidden=True),
    F("rev_no", "Rev", required=True),
    F("status", "상태", "code", major="1510", readonly=True),
    F("effective_date", "시행일", "date"),
    F("abolished_date", "폐지일", "date", readonly=True),
    F("processes", "프로세스", readonly=True),
    F("joint_design", "이음 형상", required=True, width=4),
    F("positions", "자세", required=True),
    F("backing", "백킹"),
    F("gas_text", "보호·퍼지 가스", width=3),
    F("purge_required", "내부 퍼지", "check"),
    F("electrical_text", "전기 조건 요약", width=3),
    F("technique", "기법", width=3),
    F("change_summary", "변경 요약", "textarea", width=4),
    F("written_by_nm", "작성한 사람", readonly=True),
    F("written_at", "작성일", "datetime", readonly=True),
    F("approved_by_nm", "승인한 사람", readonly=True),
    F("approved_at", "승인일", "datetime", readonly=True),
    F("sec_grade", "등급", "code", major="1511", required=True, default=DEFAULT_GRADE),
    F("data_origin", "출처", "code", major="1512", default=DEFAULT_ORIGIN),
]
HEAD = [
    F("wps_seq", "WPS", "int", hidden=True),
    F("attach_group_seq", "본문 파일", "int", hidden=True),
    F("wps_no", "WPS 번호", required=True, key_edit=True),
    F("title", "제목", required=True, width=4),
    F("current_rev_no", "유효 Rev", readonly=True),
    F("use_yn", "사용", "check", default=True),
    F("remark", "비고", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    *REV_FIELDS,
]
LIST_COLS = [
    F("wps_seq", "WPS", "int", hidden=True),
    F("wps_no", "WPS 번호", readonly=True, width=110),
    F("title", "제목", readonly=True, width=200),
    F("current_rev_no", "유효 Rev", readonly=True, width=70),
    F("rev_no", "Rev", readonly=True, width=50),
    F("status", "개정상태", "code", major="1510", readonly=True, width=70),
    F("processes", "프로세스", readonly=True, width=90),
    F("use_yn", "사용", "check", readonly=True, width=50),
]
COMBO_COLS = [
    F("combo_seq", "조합", "int", hidden=True),
    F("combo_no", "조합 번호", "int", readonly=True, width=70),
    F("p_no_a", "P번호 A", required=True, width=70),
    F("p_no_b", "P번호 B", required=True, width=70),
    F("thk_min_mm", "두께 하한(mm)", MM, required=True, width=90),
    F("thk_max_mm", "두께 상한(mm)", MM, required=True, width=90),
    F("od_min_mm", "외경 하한(mm)", MM, width=90),
    F("filler_spec", "재료 규격(SFA)", required=True, width=100),
    F("filler_class", "재료 분류(AWS)", required=True, width=100),
    F("f_no", "F번호", required=True, width=60),
    F("a_no", "A번호", width=60),
    F("preheat_min_c", "예열 최소(°C)", "int", required=True, width=90),
    F("interpass_max_c", "층간 최대(°C)", "int", required=True, width=90),
    F("pwht_req", "PWHT 요구", "check", width=70),
    F("pwht_temp_min_c", "PWHT 온도 하한(°C)", "int", width=110),
    F("pwht_temp_max_c", "PWHT 온도 상한(°C)", "int", width=110),
    F("pwht_hold_min", "최소 유지(분)", "int", width=90),
    F("pwht_rate_from_c", "속도 제한 적용 온도(°C)", "int", width=130),
    F("pwht_heat_rate_max", "승온 속도 상한(°C/h)", "int", width=120),
    F("pwht_cool_rate_max", "냉각 속도 상한(°C/h)", "int", width=120),
    F("pwht_load_max_c", "장입·출로 온도 상한(°C)", "int", width=140),
    F("pwht_note", "PWHT 메모", width=180),
    F("pqr_seq", "받치는 PQR", "help", help="pqr", required=True, width=110),
]
LAYER_COLS = [
    F("layer_seq", "층 키", "int", hidden=True),
    F("sort_no", "순서", "int", width=50),
    F("layer_kind", "층", "code", major="4505", required=True, width=80),
    F("process", "프로세스", "code", major="4501", required=True, width=80),
    F("filler_form", "재료 형태", "code", major="4511", width=100),
    F("filler_class", "재료 분류", width=100),
    F("f_no", "F번호", width=60),
    F("filler_dia_text", "지름(mm)", width=70),
    F("current_range", "전류 범위", width=100),
    F("voltage_range", "전압 범위", width=100),
    F("polarity", "극성", width=60),
    F("travel_range", "속도 범위", width=100),
]
CHANGE_COLS = [
    F("change_seq", "변경", "int", hidden=True),
    F("item", "바뀐 항목", required=True, width=160),
    F("before_text", "이전 값", width=160),
    F("after_text", "이후 값", width=160),
    F("var_kind", "변수구분", "code", major="4502", required=True, width=90),
    F("pqr_seq", "받치는 새 PQR", "help", help="pqr", width=110),
    F("recorded_by_nm", "기록한 사람", readonly=True, width=90),
    F("recorded_at", "기록일", "datetime", readonly=True, width=130),
]
REV_COLS = [
    F("wps_rev_seq", "개정", "int", hidden=True),
    F("rev_no", "Rev", readonly=True, width=50),
    F("status", "상태", "code", major="1510", readonly=True, width=70),
    F("effective_date", "시행일", "date", readonly=True, width=90),
    F("abolished_date", "폐지일", "date", readonly=True, width=90),
    F("change_summary", "변경 요약", readonly=True, width=260),
    F("approved_by_nm", "승인한 사람", readonly=True, width=90),
]
USAGE_COLS = [
    F("status", "이음 상태", "code", major="4504", readonly=True, width=90),
    F("joint_cnt", "이음 수", "int", readonly=True, width=70),
]


@screen(PID)
class WpsScreen(Screen):
    module = "wd"
    name = "WPS등록"
    kind = "입력"
    actions = [
        Action(id="new_rev", label="새 개정", scope="doc", ask="가장 나중 개정을 복사해 새 개정을 만드시겠습니까?", action_cd=ws.FN_EDIT),
        Action(id="submit", label="검토 요청", scope="doc", ask="이 개정의 검토를 요청하시겠습니까?", action_cd=ws.FN_EDIT),
        Action(id="approve", label="승인", scope="doc", ask="이 개정을 승인하시겠습니까?", action_cd=ws.FN_APPROVE),
        Action(id="reject", label="반려", scope="doc", ask="이 개정을 반려하시겠습니까?", action_cd=ws.FN_APPROVE),
        Action(id="abolish", label="폐지", scope="doc", ask="이 개정을 폐지하시겠습니까?", action_cd=ws.FN_APPROVE),
        Action(id="view", label="본문 보기", need="read", scope="doc"),
    ]
    jumps = [
        Jump(id="to_usage", label="WPS적용현황", target="04-03", **{"from": "head"}),
        Jump(id="to_pqr", label="PQR등록", target="04-02", **{"from": "combo"}),
    ]
    cond = [
        F("wps_no", "WPS 번호"),
        F("title", "제목"),
        F("process", "프로세스", "code", major="4501"),
        F("rev_status", "개정상태", "code", major="1510"),
        F("p_no", "P번호"),
        F("valid_only", "유효만", "check"),
    ]
    layout = Layout(left=["list"], left_width=470)
    head = Head(key=["wps_seq"], fields=HEAD)
    tabs = [
        Tab(id="combo", label="적용 조합", blocks=["combo"]),
        Tab(id="layer", label="층", blocks=["layer"]),
        Tab(id="change", label="변경 변수", blocks=["change"]),
        Tab(id="revs", label="개정 이력", blocks=["revs"]),
        Tab(id="usage", label="쓰는 이음", blocks=["usage"]),
    ]
    sheets = [
        Sheet(id="list", label="WPS", key=["wps_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="combo", label="적용 조합", key=["combo_seq"], columns=COMBO_COLS, dblclick_jump="to_pqr"),
        Sheet(id="layer", label="층", key=["layer_seq"], columns=LAYER_COLS),
        Sheet(id="change", label="변경 변수", key=["change_seq"], columns=CHANGE_COLS),
        Sheet(id="revs", label="개정 이력", key=["wps_rev_seq"], columns=REV_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="usage", label="쓰는 이음", key=["status"], columns=USAGE_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = (TABLE, "wps_rev_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            return self._one(ctx, key)
        return {"sheets": {"list": {"rows": self._list(ctx, cond)}}}

    def _list(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        q = select(WdWps).order_by(WdWps.wps_no)
        if cond.get("wps_no"):
            q = q.where(WdWps.wps_no.contains(cond["wps_no"].strip()))
        if cond.get("title"):
            q = q.where(WdWps.title.contains(cond["title"].strip()))
        if cond.get("valid_only"):
            q = q.where(WdWps.current_rev_seq.is_not(None))
        if cond.get("rev_status"):
            q = q.where(exists().where(WdWpsRev.wps_seq == WdWps.wps_seq, WdWpsRev.status == cond["rev_status"]))
        if cond.get("process"):
            name = code_name(cond["process"], session=s)
            q = q.where(exists().where(WdWpsRev.wps_seq == WdWps.wps_seq, WdWpsRev.processes.contains(name)))
        if cond.get("p_no"):
            p = cond["p_no"].strip().upper()
            q = q.where(exists().where(WdWpsRev.wps_seq == WdWps.wps_seq, WdWpsCombo.wps_rev_seq == WdWpsRev.wps_rev_seq,
                                       or_(WdWpsCombo.p_no_a == p, WdWpsCombo.p_no_b == p)))
        rows = []
        for w in s.scalars(q.limit(2000)):
            rev = ws.working_rev(s, w)
            if rev is not None and over_ceiling(ctx, rev.sec_grade):
                continue  # 8.3절: 열람 상한을 넘는 개정은 목록에서 가린다
            cur = s.get(WdWpsRev, w.current_rev_seq) if w.current_rev_seq else None
            rows.append({"wps_seq": w.wps_seq, "wps_no": w.wps_no, "title": w.title, "current_rev_no": cur.rev_no if cur else None,
                         "rev_no": rev.rev_no if rev else None, "status": rev.status if rev else None,
                         "processes": rev.processes if rev else None, "use_yn": w.use_yn})
        return rows

    def _one(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        rev = None
        if key.get("wps_rev_seq"):
            rev = s.get(WdWpsRev, int(key["wps_rev_seq"]))
            if rev is None:
                raise NotFound("개정이 없습니다. 다시 조회하십시오.")
            w = s.get(WdWps, rev.wps_seq)
        else:
            w = s.get(WdWps, int(key["wps_seq"]))
            if w is None:
                raise NotFound("WPS가 없습니다. 다시 조회하십시오.")
            rev = ws.working_rev(s, w)
        if rev is not None:
            need_grade(ctx, rev.sec_grade, "WPS 개정")
        revs = list(s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == w.wps_seq).order_by(WdWpsRev.wps_rev_seq.desc())))
        who = user_labels(s, {r.approved_by for r in revs} | {r.written_by for r in revs})
        rev_rows = [{"wps_rev_seq": r.wps_rev_seq, "rev_no": r.rev_no, "status": r.status, "effective_date": r.effective_date,
                     "abolished_date": r.abolished_date, "change_summary": r.change_summary, "approved_by_nm": who.get(r.approved_by)}
                    for r in revs]
        cur = s.get(WdWpsRev, w.current_rev_seq) if w.current_rev_seq else None
        head = {"wps_seq": w.wps_seq, "wps_no": w.wps_no, "title": w.title, "current_rev_no": cur.rev_no if cur else None,
                "use_yn": w.use_yn, "remark": w.remark, "updated_at": rev.updated_at if rev else w.updated_at, "wps_rev_seq": None,
                "attach_group_seq": None}
        sheets: dict = {"revs": {"rows": rev_rows}}
        if rev is not None:
            head.update({k: getattr(rev, k) for k in ("wps_rev_seq", "rev_no", "status", "effective_date", "abolished_date", "processes",
                                                      "joint_design", "positions", "backing", "gas_text", "purge_required",
                                                      "electrical_text", "technique", "change_summary", "written_at", "approved_at",
                                                      "sec_grade", "data_origin", "attach_group_seq")})
            head["written_by_nm"], head["approved_by_nm"] = who.get(rev.written_by), who.get(rev.approved_by)
            combos = [{c.name: getattr(x, c.name) for c in COMBO_COLS if hasattr(x, c.name)}
                      for x in s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsCombo.combo_no))]
            fill_help(s, combos, "pqr_seq", "pqr")
            layers = [{c.name: getattr(x, c.name) for c in LAYER_COLS if hasattr(x, c.name)}
                      for x in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsLayer.sort_no))]
            changes_o = list(s.scalars(select(WdWpsChange).where(WdWpsChange.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsChange.change_seq)))
            lab = user_labels(s, {c.recorded_by for c in changes_o})
            changes = [{**{c.name: getattr(x, c.name) for c in CHANGE_COLS if hasattr(x, c.name)}, "recorded_by_nm": lab.get(x.recorded_by)}
                       for x in changes_o]
            fill_help(s, changes, "pqr_seq", "pqr")
            sheets.update({"combo": {"rows": combos}, "layer": {"rows": layers}, "change": {"rows": changes},
                           "usage": {"rows": ws.wps_rev_usage(rev.wps_rev_seq, session=s)}})
        return {"head": head, "sheets": sheets}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, ws.FN_EDIT, "WPS 작성")
        head = head or {}
        if not head.get("wps_seq"):
            w, rev = ws.wps_create(head, session=s)
            msg = f"저장했습니다. WPS {w.wps_no} Rev.{rev.rev_no}(작성)"
        else:
            w = ws.wps_get(int(head["wps_seq"]), session=s)
            rev = s.get(WdWpsRev, int(head["wps_rev_seq"])) if head.get("wps_rev_seq") else None
            if rev is not None and rev.wps_seq != w.wps_seq:
                raise Invalid("이 WPS의 개정이 아닙니다.")
            check_updated_at(rev if rev is not None else w, head.get("updated_at"))
            if rev is not None:
                need_grade(ctx, rev.sec_grade, "WPS 개정")
            ws.wps_update(w, head, session=s)
            if rev is not None:
                ws.rev_update(rev, head, session=s)
            msg = f"저장했습니다. WPS {w.wps_no}"
        child = (sheets.get("combo") or sheets.get("layer") or sheets.get("change"))
        if child:
            if rev is None:
                raise Invalid("저장할 개정이 없습니다. [새 개정]을 만드십시오.")
            ws.rev_save_children(rev, sheets.get("combo"), sheets.get("layer"), sheets.get("change"), session=s)
        s.flush()
        return {"key": {"wps_seq": w.wps_seq, **({"wps_rev_seq": rev.wps_rev_seq} if rev is not None else {})}, "message": msg}

    # ---------------------------------------------------------------- 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        require_func(ctx, ws.FN_EDIT, "WPS 삭제")
        rev = self._target(ctx, key)
        no = f"{ctx.session.get(WdWps, rev.wps_seq).wps_no} Rev.{rev.rev_no}"
        whole = ws.rev_delete(rev.wps_rev_seq, session=ctx.session)
        return {"message": f"{no}을(를) 삭제했습니다." + (" 마지막 개정이라 WPS도 지웠습니다." if whole else "")}

    # ---------------------------------------------------------------- 처리 버튼
    def _target(self, ctx: ScreenContext, key: dict | None) -> WdWpsRev:
        """처리 대상 개정. `key`에 개정 키가 있으면 그 개정, 없으면 만지는 개정."""
        s = ctx.session
        if not key:
            raise Invalid("WPS를 먼저 고르십시오.")
        if key.get("wps_rev_seq"):
            rev = s.get(WdWpsRev, int(key["wps_rev_seq"]))
            if rev is None:
                raise NotFound("개정이 없습니다.")
        else:
            w = s.get(WdWps, int(key.get("wps_seq") or 0))
            if w is None:
                raise NotFound("WPS가 없습니다.")
            rev = ws.working_rev(s, w)
            if rev is None:
                raise NotFound("개정이 없습니다.")
        need_grade(ctx, rev.sec_grade, "WPS 개정")
        return rev

    @staticmethod
    def _open(rev: WdWpsRev, message: str) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"wps_rev_seq": rev.wps_rev_seq}}}

    def action_new_rev(self, ctx: ScreenContext, key, rows, params) -> dict:
        w = ws.wps_get(int((key or {}).get("wps_seq") or 0), session=ctx.session)
        last = ctx.session.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == w.wps_seq).order_by(WdWpsRev.wps_rev_seq.desc()).limit(1)).first()
        if last is not None:  # 가장 나중 개정을 복사하므로 그 개정의 등급이 열람 상한 이하여야 한다
            need_grade(ctx, last.sec_grade, "WPS 개정")
        rev = ws.rev_new(w.wps_seq, session=ctx.session)
        return self._open(rev, f"Rev.{rev.rev_no} 개정을 만들었습니다(작성).")

    def action_submit(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._target(ctx, key)
        ws.rev_submit(rev.wps_rev_seq, session=ctx.session)
        return self._open(rev, f"Rev.{rev.rev_no} 검토를 요청했습니다.")

    def action_reject(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._target(ctx, key)
        ws.rev_reject(rev.wps_rev_seq, ctx.user, session=ctx.session)
        return self._open(rev, f"Rev.{rev.rev_no}를 반려했습니다(작성으로 돌아감).")

    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._target(ctx, key)
        ws.rev_approve(rev.wps_rev_seq, ctx.user, session=ctx.session)
        return self._open(rev, f"Rev.{rev.rev_no}를 승인했습니다({code_name(rev.status, session=ctx.session)}).")

    def action_abolish(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._target(ctx, key)
        ws.rev_abolish(rev.wps_rev_seq, ctx.user, session=ctx.session)
        return self._open(rev, f"Rev.{rev.rev_no}를 폐지했습니다.")

    def action_view(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._target(ctx, key)
        files = att.attach_list(rev.attach_group_seq, session=ctx.session)
        if not files:
            raise Invalid("볼 파일이 없습니다. 본문 파일을 먼저 올리십시오.")
        # 열람 판정·기록은 첨부 API가 한다(8.3절: 파일 등급으로 막는다)
        f = files[0]
        return {"message": "본문을 엽니다.", "open_url": f"/api/v1/mes/sy/attach/{f['attach_group_seq']}/{f['serl']}?program_id={PID}"}

    # ---------------------------------------------------------------- Jump
    def jump_to_usage(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        cond = {**default_plant(ctx)}
        if h.get("wps_no"):
            cond["wps_no"] = h["wps_no"]
        return {"cond": cond}

    def jump_to_pqr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        pqr_seq = (rows[0].get("pqr_seq") if rows else None)
        if not pqr_seq:
            raise Invalid("조합 행을 먼저 고르십시오.")
        return {"key": {"pqr_seq": int(pqr_seq)}}
