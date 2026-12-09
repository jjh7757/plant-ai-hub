"""02-09 초기계획·변경계획 저장 (설계서 02 5.3절 02-09, 7.9·7.18절, 8.2절 `WB_BASELINE`) — 02-06의 창. 메뉴 `PIN04`. PM만 연다·저장한다.

창 항목(기준선 콤보·설명·변경 사유(콤보+글)·Catch-Up Plan(회)·점검 결과)과 버튼(저장·삭제·취소)이 있어 입력 창 하나로는 모자라 **따로 화면**(`kind="입력"`)으로 만들었다(12절).
02-06의 `to_baseline_init`·`to_baseline_change` Jump가 `{cond: {pjt_seq, kind}}`로 연다. 편집 중이면 화면 앱이 먼저 저장하게 하고, 저장하지 않은 바뀐 내용이 있으면 조회조건
`has_unsaved`를 참으로 보내 점검이 `UNSAVED`로 막는다(다른 사람이 편집 잠금을 쥔 경우도 서버가 막는다).

## 조회  요청 `{cond: {pjt_seq(필수), kind("초기"\\|"변경", 기본 = 초기계획이 없으면 초기, 있으면 변경), bl_no?(고른 기준선), has_unsaved?}}`

| 응답 | 뜻 |
|---|---|
| `head` | `{pjt_seq, kind, bl_no(""=새 변경계획), description, reason_cd(변경 사유 이름), reason_text, catchup_seq, catchup_text, bl_label, can_save, can_delete, reason(저장·삭제를 못 하는 사유), bl_options[{bl_no, label}], reasons[…]}` |
| 시트 `checks` | 점검 결과 `{level("막음"\\|"경고"), code, message, count}`. 막는 것은 저장이 거절된다 |

`bl_options`: 초기계획 창이면 `초기계획` 한 줄(저장된 것이 있으면 `초기계획 (YYYY-MM-DD HH:MM에 저장됨)`), 변경계획 창이면 저장된 변경계획 목록 + 값이 빈 `새 변경계획`.
변경 사유는 `reasons`(발주처 요청·설계 변경·자재 지연·제작 지연·재작업·Catch-Up Plan·기타)에서 고른다. Catch-Up Plan에서 연 편집을 저장했으면 `catchup_seq`가 있고 사유 기본값이 `Catch-Up Plan`이다.

## 저장 `POST …/save`  요청 `{head: {pjt_seq, kind, bl_no?, description, reason_cd?, reason_text?, has_unsaved?}}`

- 초기계획: 저장(실적이 승인되기 전에는 다시 저장 = 덮어쓰기). 승인된 실적이 생기면 409 `baseline0_locked`.
- 변경계획: `bl_no`가 비면 새 변경계획(사유 필수), `bl_no`가 마지막 변경계획이면 설명만 고친다(409 `baseline_not_editable`: 마지막이 아님). 초기계획이 없으면 409 `no_initial`.
- 응답 `{key: {pjt_seq, kind, bl_no}, message}`. 저장 한 번에 기준선·스냅샷·히스토리·IF-PMS-04 통지·게이트 맞추기·Catch-Up 반영 표시·상태 재판정이 한 트랜잭션으로 돈다(`baseline.save_baseline`).
- 403: PM이 아님. 409 `UNSAVED`류: 막는 점검(저장하지 않은 바뀐 내용·홀드·종료), 422: 계획 날짜가 빈 작업·선행 순환.

## 삭제 `POST …/delete`  요청 `{key: {pjt_seq, bl_no}}`

초기계획만, 변경계획이 없고 실적 승인 전일 때만(409 `baseline_not_deletable`·`baseline0_locked`). 변경계획은 지울 수 없다.
"""

from __future__ import annotations

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, Head, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..baseline import REASONS, _initial_locked, check_baseline, delete_baseline, save_baseline, update_baseline_description
from ..common import load_tasks, name_of, project_of
from ..inner import PJT_COND
from ..services import list_baselines
from ..wbsview import my_access

KINDS = [{"value": "초기", "label": "초기계획"}, {"value": "변경", "label": "변경계획"}]
HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("kind", "기준선 종류", "select", options=KINDS, readonly=True),
    F("bl_no", "기준선"),
    F("description", "설명", "textarea"),
    F("reason_cd", "변경 사유", "select", options=[{"value": r, "label": r} for r in REASONS]),
    F("reason_text", "변경 사유 설명"),
    F("catchup_seq", "Catch-Up Plan", "int", readonly=True),
    F("catchup_text", "Catch-Up Plan 번호", readonly=True),
    F("has_unsaved", "저장하지 않은 바뀐 내용", "check", hidden=True),
]
CHECK_COLS = [F("level", "구분", readonly=True, width=60), F("code", "코드", readonly=True, width=120), F("message", "점검 결과", readonly=True, width=420),
              F("count", "건수", "int", readonly=True, width=60)]


@screen("02-09")
class BaselineSaveScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN04"
    name = "초기계획·변경계획 저장"
    kind = "입력"
    buttons = ["query", "save", "delete"]
    cond = [PJT_COND, F("kind", "기준선 종류", "select", options=KINDS), F("bl_no", "기준선"), F("has_unsaved", "저장하지 않은 바뀐 내용", "check")]
    head = Head(key=["pjt_seq", "bl_no"], fields=HEAD_FIELDS)
    sheets = [Sheet(id="checks", label="점검 결과", key=["code"], columns=CHECK_COLS, editable=False, row_add=False, row_delete=False)]

    def _need_pm(self, ctx: ScreenContext, pjt_seq: int):
        self.require_project(ctx, pjt_seq, "WB_BASELINE")
        p = project_of(ctx.session, pjt_seq)
        if p.pm_user_seq != ctx.user.user_seq and not my_access(ctx.session, p, ctx.user.user_seq)["is_pm"]:
            raise Forbidden("기준선은 프로젝트 PM만 저장할 수 있습니다.")
        return p

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        p = self._need_pm(ctx, pjt_seq)
        bls = list_baselines(s, pjt_seq=pjt_seq)
        init = next((b for b in bls if b["bl_no"] == "BL00"), None)
        kind = cond.get("kind") or ("변경" if init else "초기")
        if kind not in ("초기", "변경"):
            raise Invalid("기준선 종류는 초기 또는 변경입니다.")
        saved = lambda b: f"{b['bl_name']} ({b['saved_at']:%Y-%m-%d %H:%M}에 저장됨)"  # noqa: E731
        if kind == "초기":
            options = [{"bl_no": "BL00", "label": saved(init) if init else "초기계획"}]
            cur = init
        else:
            changes = [b for b in bls if b["bl_no"] != "BL00"]
            options = [{"bl_no": b["bl_no"], "label": saved(b)} for b in changes] + [{"bl_no": "", "label": "새 변경계획"}]
            want = cond.get("bl_no")
            cur = next((b for b in changes if b["bl_no"] == want), None) if want else None
        from ..models import WbBaseline

        row = s.get(WbBaseline, cur["bl_seq"]) if cur else None
        tasks = load_tasks(s, pjt_seq)
        closed = name_of(s, p.mgmt_status_cd) in ("홀드", "종료")
        reason = None
        can_delete = False
        if closed:
            reason = "홀드·종료된 프로젝트는 기준선을 저장할 수 없습니다."
        elif kind == "초기" and init and _initial_locked(s, pjt_seq, tasks):
            reason = "초기계획은 실적이 승인된 뒤에는 다시 저장하거나 지울 수 없습니다. 변경계획으로 저장하십시오."
        elif kind == "변경" and not init:
            reason = "변경계획은 초기계획을 저장한 뒤에 저장할 수 있습니다."
        if kind == "초기" and init and reason is None and len(bls) == 1:
            can_delete = True
        catchup = p.pending_catchup_seq if kind == "변경" and not cur else (row.catchup_seq if row else None)
        head = {"pjt_seq": pjt_seq, "kind": kind, "bl_no": cur["bl_no"] if cur else ("BL00" if kind == "초기" else ""),
                "description": row.description if row else None,
                "reason_cd": (row.reason_cd if row else ("Catch-Up Plan" if p.pending_catchup_seq and kind == "변경" else None)),
                "reason_text": row.reason_text if row else None, "catchup_seq": catchup,
                "catchup_text": f"CU-{catchup:03d}" if catchup else None, "has_unsaved": bool(cond.get("has_unsaved")),
                "bl_label": options[0]["label"] if kind == "초기" else (saved(cur) if cur else "새 변경계획"),
                "can_save": reason is None, "can_delete": can_delete, "reason": reason, "bl_options": options, "reasons": list(REASONS)}
        chk = check_baseline(s, pjt_seq=pjt_seq, has_unsaved=bool(cond.get("has_unsaved")), by_user_seq=ctx.user.user_seq)
        rows = [{"level": "막음", "code": b["code"], "message": b["message"], "count": b["count"]} for b in chk["blocking"]]
        rows += [{"level": "경고", "code": w["code"], "message": w["message"], "count": w["count"]} for w in chk["warnings"]]
        return {"head": head, "sheets": {"checks": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        pjt_seq = int(h.get("pjt_seq") or 0)
        self._need_pm(ctx, pjt_seq)
        kind = h.get("kind")
        if kind not in ("초기", "변경"):
            raise Invalid("기준선 종류는 초기 또는 변경입니다.")
        desc = (h.get("description") or None)
        if kind == "변경" and h.get("bl_no"):
            update_baseline_description(s, pjt_seq=pjt_seq, bl_no=h["bl_no"], description=desc, user_seq=ctx.user.user_seq)
            return {"key": {"pjt_seq": pjt_seq, "kind": kind, "bl_no": h["bl_no"]}, "message": f"{h['bl_no']}의 설명을 고쳤습니다."}
        r = save_baseline(s, pjt_seq=pjt_seq, kind=kind, reason_cd=h.get("reason_cd") or None, reason_text=h.get("reason_text") or None,
                          user_seq=ctx.user.user_seq, description=desc, has_unsaved=bool(h.get("has_unsaved")))
        msg = f"{r['bl_name']}({r['bl_no']})을 저장했습니다."
        if r["warnings"]:
            msg += f" 경고 {len(r['warnings'])}건이 있습니다."
        return {"key": {"pjt_seq": pjt_seq, "kind": kind, "bl_no": r["bl_no"]}, "message": msg}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        pjt_seq = int(key.get("pjt_seq") or 0)
        self._need_pm(ctx, pjt_seq)
        delete_baseline(ctx.session, pjt_seq=pjt_seq, bl_no=key.get("bl_no") or "BL00", user_seq=ctx.user.user_seq)
        return {"message": "초기계획을 지웠습니다."}
