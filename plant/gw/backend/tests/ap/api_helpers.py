"""화면용 API 시험 공용 (03 9.3절). 시연 인물로 로그인한다(사용자 ID = 사번, 비밀번호 = 시연 비밀번호)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from gw.modules.og.seed.s310_people import DEMO_PASSWORD

from .view_helpers import *  # noqa: F401,F403

API = "/api/v1/gw/ap"


def as_emp(login_as, emp: str) -> TestClient:
    return login_as(emp, DEMO_PASSWORD)


def ok(r, code=200):
    assert r.status_code == code, f"{r.status_code} {r.text[:600]}"
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


def form_seq_of(c: TestClient, form_cd: str = "기안서") -> int:
    forms = ok(c.get(f"{API}/forms"))["forms"]
    return next(f["form_seq"] for f in forms if form_cd in f["form_name"])


def hdr(row_ver) -> dict:
    return {"If-Match": f'"{row_ver}"'}


def api_draft(c: TestClient, *, title="API 기안서", form_cd="기안서", receivers=None, viewers=None, grade=None, lines=None) -> dict:
    """양식 목록 → 추천 결재선 → 임시저장(새 문서). `{doc_seq, row_ver, saved_at}`."""
    fs = form_seq_of(c, form_cd)
    sug = ok(c.get(f"{API}/forms/{fs}/suggest", params={"sec_grade": grade or "사내"}))
    body = {"form_seq": fs, "title": title, "body": free_body("API 본문"),
            "lines": lines or {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in sug["steps"]],
                               "receivers": receivers or [], "viewers": viewers or []}}
    if grade:
        body["sec_grade"] = grade
    return ok(c.post(f"{API}/drafts", json=body))


def api_submit(c: TestClient, d: dict, comment="상신합니다.") -> dict:
    return ok(c.post(f"{API}/drafts/{d['doc_seq']}/submit", json={"comment": comment}, headers=hdr(d["row_ver"])))


def api_general(c: TestClient, **kw) -> dict:
    """임시저장 → 상신. `{doc_seq, doc_id, row_ver}`."""
    d = api_draft(c, **kw)
    r = api_submit(c, d)
    return {"doc_seq": d["doc_seq"], "doc_id": r["doc_id"], "row_ver": r["row_ver"]}


def api_act(c: TestClient, doc_id: str, action: str, comment=None, **kw):
    g = ok(c.get(f"{API}/docs/{doc_id}"))
    return ok(c.post(f"{API}/docs/{doc_id}/actions", json={"action": action, "comment": comment, **kw}, headers=hdr(g["row_ver"])))
