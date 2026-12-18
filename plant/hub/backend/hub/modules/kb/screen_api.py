"""화면용 API: 지식 자료의 판 목록과 적용(AI 16 6절). IT-OPS(목록은 관리자 `hubadmin`도)만. 화면은 아직 만들지 않았다.

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/kb/releases` | 판 목록(상태·카드 수·원본 판·실은 사람·적용한 사람)과 `[kb]` 설정, 지금 사용자가 적용할 수 있는 판 | — |
| `POST /api/v1/kb/releases/{해시 앞부분}/mfa` | 적용 재인증 인증번호를 내 메일로. 보내기 전에 적용과 같은 검사를 한다 | — |
| `POST /api/v1/kb/releases/{해시 앞부분}/apply` | `{code}` 적용(대기·지난 → 적용, 앞 판은 지난). 실은 사람 ≠ 적용한 사람 | `지식적용` |

적용은 사번이 있는 IT-OPS만 한다(`hubadmin`은 하지 않는다). 재인증은 사내 모델 반입 승인과 같은 메일 인증번호다(`ap.services.send_code`·`check_code`).
명령 `hub kb apply`도 같은 검사(`release.check_apply`)를 하고, 서버에 들어갈 수 있는 사람만 쓰므로 인증번호는 묻지 않는다.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from plant_common.errors import AppError
from plant_common.system import cfg
from plant_common.web import Principal, SessionAuth

from ..ap import services as ap
from ..sy.deps import require_groups
from ..sy.models import SyUser
from ..sy.services import IT_OPS
from . import config as kbconfig
from . import release as kbrel

MFA_PURPOSE = "지식적용"


def build_kb_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["kb-screen"])
    itops = require_groups(sa, IT_OPS)
    deciders = require_groups(sa, IT_OPS, allow_admin=False)

    def _can(s, row, p: Principal) -> bool:
        if p.is_admin or not p.emp_no:
            return False
        try:
            kbrel.check_apply(s, row, p.emp_no)
            return True
        except AppError:
            return False

    @r.get("/api/v1/kb/releases", summary="지식 자료 판 목록 (AI 16 6절)")
    def releases(p: Principal = Depends(itops)):
        c = kbconfig.current()
        with database.session() as s:
            return {"releases": [{**kbrel.release_json(x), "graph": kbrel.graph_json(s, x), "can_apply": _can(s, x, p)} for x in kbrel.releases(s)],
                    "config": {"enabled": c.enabled, "mode": c.mode, "top_k": c.top_k, "max_searches": c.max_searches, "max_related": c.max_related,
                               "min_score": c.min_score}}

    @r.post("/api/v1/kb/releases/{prefix}/mfa", summary="지식 자료 적용 재인증 인증번호 보내기")
    def release_mfa(prefix: str, p: Principal = Depends(deciders)):
        with database.session() as s:
            row = kbrel.by_prefix(s, prefix)
            kbrel.check_apply(s, row, p.emp_no or "")
            ch = ap.send_code(s, s.get(SyUser, p.user_seq), purpose=MFA_PURPOSE, ref_key=f"kb:{row.pack_hash[:32]}", secret=cfg().secret_key,
                              subject=f"[AI 허브] 지식 자료 {row.pack_hash[:12]} 적용 인증번호",
                              lead=f"지식 자료 {row.pack_hash[:12]}(카드 {row.card_count}장)을 적용하려면 아래 인증번호를 넣으십시오.")
            return {"sent_to": ch.sent_to, "expires_at": ch.expires_at.isoformat(timespec="seconds")}

    @r.post("/api/v1/kb/releases/{prefix}/apply", summary="지식 자료 적용 (AI 16 6절)")
    def release_apply(prefix: str, body: dict = Body(default={}), p: Principal = Depends(deciders)):
        digits = str((body or {}).get("code") or "")
        err: AppError | None = None
        mfa_at = None
        with database.session() as s:  # 틀린 인증번호 횟수가 남도록 커밋한 뒤 거절한다
            try:
                row = kbrel.by_prefix(s, prefix)
                kbrel.check_apply(s, row, p.emp_no or "")
                mfa_at = ap.check_code(s, p.user_seq, purpose=MFA_PURPOSE, ref_key=f"kb:{row.pack_hash[:32]}", digits=digits,
                                       secret=cfg().secret_key).used_at
            except AppError as e:
                err = e
        if err is not None:
            raise err
        with database.session() as s:
            row, prev = kbrel.apply(s, prefix, p.emp_no or "", via="화면", mfa_at=mfa_at)
            return {**kbrel.release_json(row), "prev": prev.pack_hash[:12] if prev else None}

    return r
