"""06 데이터북 템플릿 테스트 도우미. 시연 템플릿(`DBT-HRSG-UNIT`·`DBT-PV-UNIT`)과 겹치지 않게 코드는 `DBT-T…`, 적용 규칙은 `TST-…`를 쓴다."""

from __future__ import annotations

from datetime import date

from plant_common.codes import code

from mes.modules.book import tmpl_services as ts
from mes.modules.book.models import DbTmpl


def sec(s, no: str, name: str, req: str = "필수", src: str = "사람", *, flt: str | None = None, na: str = "없음", **more) -> dict:
    """`tmpl_save`에 넣는 새 목차 행."""
    return {"_state": "A", "sec_no": no, "sec_name": name, "req_kind": code("6511", req, session=s), "src_kind": code("6513", src, session=s),
            "src_filter": flt, "na_rule": na, **more}


def default_secs(s) -> list[dict]:
    """표지 + 사람이 넣는 필수 + 이음 없음이면 해당없음인 항목."""
    return [sec(s, "01", "표지·목차", "필수", "시스템생성"), sec(s, "02", "제작사 데이터 보고서", "필수", "사람"),
            sec(s, "03", "WPS·PQR", "해당시필수", "04WPS", na="이음없음")]


def head(**kw) -> dict:
    return {"tmpl_name": "시험 템플릿", "effective_date": date(2027, 1, 1), **kw}


def make_tmpl(s, cd: str, secs: list[dict] | None = None, *, name: str | None = None, prefix: str | None = None, **kw) -> DbTmpl:
    """작성 상태 템플릿 Rev 0(목차는 기본으로 표지·사람·WPS 셋)."""
    secs = secs if secs is not None else default_secs(s)
    return ts.tmpl_save(None, head(tmpl_name=name or f"시험 템플릿 {cd}", apply_pjt_prefix=prefix, **kw), secs, tmpl_cd=cd, session=s)


def make_valid_tmpl(s, cd: str, secs: list[dict] | None = None, *, by: int = 2, **kw) -> DbTmpl:
    """승인까지 마친 유효 템플릿(작성자 user_seq 1, 승인자 `by`)."""
    t = make_tmpl(s, cd, secs, **kw)
    t.created_by = 1
    return ts.tmpl_approve(t.tmpl_seq, by=by, session=s)


def actor(make_user, login_as, uid: str, groups):
    """그룹 권한을 가진 사용자와 로그인한 클라이언트. 돌려주는 것: (클라이언트, 사용자)."""
    u = make_user(uid, list(groups))
    return login_as(uid), u


def err_fields(resp) -> set[tuple]:
    return {(e["block"], e["row"], e["field"]) for e in resp.json()["errors"]}
