"""화면용 API: 게이트웨이 경로 규칙 보기(H06)와 사내 모델 반입 기록(AI 04 6.4절). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/lg/rules` | 지금 쓰는 경로 규칙(`tl.route.active_rules`)과 어디서 왔는지(코드 기본값·`hub.toml`) | — |
| `GET /api/v1/lg/models` | 사내 모델 반입 기록 목록과 `[lg.local]`이 가리키는 모델 | — |
| `GET /api/v1/lg/models/{cd}` | 상세: 원본 파일별 해시, 라이선스, 변환, 반입 시험 결과, 지금 사용자가 할 수 있는 동작 | — |
| `POST /api/v1/lg/models/{cd}/mfa` | `{action: approve·stop·retire}` 재인증 인증번호를 내 메일로(동작마다 다시) | — |
| `POST /api/v1/lg/models/{cd}/approve` | `{code, note?}` 승인(심사중·중지 → 승인). 시험 통과(경고면 note 필수)·신청자 ≠ 승인자 | `모델반입` |
| `POST /api/v1/lg/models/{cd}/stop` | `{code, reason}` 중지(승인 → 중지). 사내 경로가 바로 멈춘다 | `모델반입` |
| `POST /api/v1/lg/models/{cd}/retire` | `{code, reason}` 폐기 | `모델반입` |

승인·중지·폐기는 사번이 있는 IT-OPS만 한다(`hubadmin`은 하지 않는다). 재인증은 승인함(H07)과 같은 메일 인증번호다(ap/services.py).

상태·스위치는 기존 `GET /api/v1/lg/status`·`POST /api/v1/lg/switch`(lg/api.py)를 그대로 쓴다.
규칙을 바꾸는 화면(강화)은 만들지 않았다: 지금 규칙은 `hub.toml [lg.route_rules]`로만 바뀐다(시작 때 감사 기록 `설정변경`).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from plant_common.errors import AppError, Invalid
from plant_common.system import cfg
from plant_common.web import Principal, SessionAuth

from ..ap import services as ap
from ..sy.deps import require_groups
from ..sy.models import SyUser
from ..sy.services import IT_OPS
from . import intake

MFA_PURPOSE = "모델반입"
ACTIONS = {"approve": "승인", "stop": "중지", "retire": "폐기"}

GRADE_NAME = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}
ORIGIN_NAME = {1: "자사", 2: "발주처 제공", 3: "라이선서 제공"}


def rules_view() -> dict:
    from ..tl.route import ROUTE_RULES, active_rules

    rules = dict(active_rules())
    ex_origins = [int(x) for x in rules.get("exclude_origins") or ()]
    lines = [
        f"출처 {', '.join(ORIGIN_NAME.get(o, str(o)) for o in ex_origins) or '-'} 자료: 전송하지 않습니다.",
        f"등급 {GRADE_NAME.get(int(rules['exclude_grade_min']), rules['exclude_grade_min'])} 이상 자료: 전송하지 않습니다.",
        f"등급 {GRADE_NAME.get(int(rules['meta_only_grade_min']), rules['meta_only_grade_min'])} 이상 자료: 메타데이터만 전송합니다.",
        "그 밖의 자료: 식별자를 가명으로 바꾸고 민감한 글을 가린 뒤 전송합니다.",
        f"사내 모델: 자사 {GRADE_NAME.get(int(rules.get('local_full_text_grade_max', 3)), '대외비')} 이하 자료는 본문까지 전송합니다.",
        f"등급을 확인할 수 없는 자료: {GRADE_NAME.get(int(rules['unknown_grade_as']), rules['unknown_grade_as'])} 등급으로 처리합니다.",
        f"출처를 확인할 수 없는 자료: {ORIGIN_NAME.get(int(rules['unknown_origin_as']), rules['unknown_origin_as'])} 자료로 처리합니다.",
    ]
    return {"rules": {k: (list(v) if isinstance(v, (tuple, list)) else v) for k, v in rules.items()},
            "source": "코드 기본값" if rules == dict(ROUTE_RULES) else "hub.toml [lg.route_rules]", "lines": lines}


HISTORY_LIMIT = 50


def history(s, model_cd: str) -> list[dict]:
    """반입 기록의 상태 이력: 감사 `모델반입` 중 대상이 이 모델인 것(최근 50건, 오래된 것부터). 세부는 결과·사유만 보인다."""
    import json

    from sqlalchemy import select

    from ..au.models import AuEvent

    rows = s.scalars(select(AuEvent).where(AuEvent.event == "모델반입", AuEvent.target == f"사내 모델 {model_cd}")
                     .order_by(AuEvent.seq.desc()).limit(HISTORY_LIMIT)).all()
    out = []
    for e in reversed(rows):
        try:
            d = json.loads(e.detail) if e.detail else {}
        except ValueError:
            d = {}
        note = d.get("note") or d.get("reason") if isinstance(d, dict) else None
        out.append({"seq": e.seq, "at": e.at.isoformat() if e.at else None, "actor_kind": e.actor_kind, "actor_id": e.actor_id,
                    "result": e.result, "note": str(note)[:200] if note else None})
    return out


def build_lg_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["lg-screen"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/lg/rules", summary="경로 규칙 보기 (H06)")
    def rules(p: Principal = Depends(itops)):
        return rules_view()

    deciders = require_groups(sa, IT_OPS, allow_admin=False)

    def _allowed(row, p: Principal) -> list[str]:
        out = []
        for a in ACTIONS:
            try:
                intake.check_action(row, a, user_id=p.user_id, emp_no=p.emp_no)
                out.append(a)
            except AppError:
                pass
        return out if not p.is_admin else []

    @r.get("/api/v1/lg/models", summary="사내 모델 반입 기록 목록 (04 6.4절)")
    def models(p: Principal = Depends(itops)):
        from . import config as lgconfig

        c = lgconfig.current()
        with database.session() as s:
            return {"models": [intake.model_json(x) for x in intake.list_models(s)],
                    "local": {"enabled": c.local.enabled, "model_cd": c.local.model_cd, "provider": c.local.provider}}

    @r.get("/api/v1/lg/models/{model_cd}", summary="사내 모델 반입 기록 상세 (04 6.4절)")
    def model_detail(model_cd: str, p: Principal = Depends(itops)):
        with database.session() as s:
            row = intake.get_model(s, model_cd)
            return {**intake.model_json(row, full=True), "actions": _allowed(row, p), "history": history(s, row.model_cd)}

    def _note(body: dict, action: str) -> str | None:
        v = body.get("note") if action == "approve" else body.get("reason")
        if v is not None and (not isinstance(v, str) or len(v) > 500):
            raise Invalid("note·reason은 500자 이하의 글입니다.")
        return v

    @r.post("/api/v1/lg/models/{model_cd}/mfa", summary="승인·중지·폐기 재인증 인증번호 보내기")
    def model_mfa(model_cd: str, body: dict = Body(...), p: Principal = Depends(deciders)):
        action = body.get("action")
        if action not in ACTIONS:
            raise Invalid("action은 approve·stop·retire 중 하나입니다.")
        with database.session() as s:
            row = intake.get_model(s, model_cd)
            intake.check_action(row, action, user_id=p.user_id, emp_no=p.emp_no)
            ch = ap.send_code(s, s.get(SyUser, p.user_seq), purpose=MFA_PURPOSE, ref_key=f"lm:{action[0]}:{model_cd}",
                              secret=cfg().secret_key, subject=f"[AI 허브] 사내 모델 {model_cd} {ACTIONS[action]} 인증번호",
                              lead=f"사내 모델 {model_cd}을(를) {ACTIONS[action]}하려면 아래 인증번호를 넣으십시오.")
            return {"sent_to": ch.sent_to, "expires_at": ch.expires_at.isoformat(timespec="seconds")}

    def _decide(model_cd: str, action: str, body: dict, p: Principal) -> dict:
        note = _note(body, action)
        digits = str(body.get("code") or "")
        err: AppError | None = None
        mfa_at = None
        with database.session() as s:  # 틀린 인증번호 횟수가 남도록 커밋한 뒤 거절한다
            try:
                row = intake.get_model(s, model_cd)
                intake.check_action(row, action, user_id=p.user_id, emp_no=p.emp_no)
                if action == "approve" and intake.eval_result(row) == intake.EVAL_WARN and not (note or "").strip():
                    raise Invalid("반입 시험에 경고가 있습니다. 승인하는 판단을 note에 적으십시오.", code="note_required")
                if action != "approve" and not (note or "").strip():
                    raise Invalid("사유(reason)를 적으십시오.", code="reason_required")
                mfa_at = ap.check_code(s, p.user_seq, purpose=MFA_PURPOSE, ref_key=f"lm:{action[0]}:{model_cd}",
                                       digits=digits, secret=cfg().secret_key).used_at
            except AppError as e:
                err = e
        if err is not None:
            raise err
        with database.session() as s:
            return intake.transition(s, intake.get_model(s, model_cd), action, user_id=p.user_id, emp_no=p.emp_no,
                                     note=note, mfa_at=mfa_at)

    @r.post("/api/v1/lg/models/{model_cd}/approve", summary="사내 모델 승인 (04 4.1절)")
    def model_approve(model_cd: str, body: dict = Body(...), p: Principal = Depends(deciders)):
        return _decide(model_cd, "approve", body, p)

    @r.post("/api/v1/lg/models/{model_cd}/stop", summary="사내 모델 중지")
    def model_stop(model_cd: str, body: dict = Body(...), p: Principal = Depends(deciders)):
        return _decide(model_cd, "stop", body, p)

    @r.post("/api/v1/lg/models/{model_cd}/retire", summary="사내 모델 폐기")
    def model_retire(model_cd: str, body: dict = Body(...), p: Principal = Depends(deciders)):
        return _decide(model_cd, "retire", body, p)

    return r
