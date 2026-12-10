"""03 9.3 화면용 API: 처리 흐름 한 바퀴. 임시저장 → 추천 → 상신 → 승인 → 완료 → 수신자가 열어 확인 → 열람이력 → 인쇄(워터마크·직인) → 인쇄 기록."""

from __future__ import annotations

from .api_helpers import *  # noqa: F401,F403


def test_full_lap_draft_to_print(login_as):
    kim = as_emp(login_as, KIM)
    jung, bae = as_emp(login_as, JUNG), as_emp(login_as, BAE)
    noh = as_emp(login_as, NOH)
    d = api_draft(kim, title="한 바퀴 시험", receivers=[{"kind": "사원", "emp_no": NOH}], grade="대외비")
    assert d["row_ver"] >= 1
    one = ok(kim.get(f"{API}/drafts/{d['doc_seq']}"))
    assert one["title"] == "한 바퀴 시험" and one["lines"]["receivers"][0]["emp_no"] == NOH
    r = api_submit(kim, d)
    did = r["doc_id"]
    assert r["status"] == "진행"
    # 결재할 문서 함과 건수
    assert ok(jung.get(f"{API}/boxes/counts"))["counts"]["결재할문서"] == 1
    box = ok(jung.get(f"{API}/boxes/결재할문서"))
    assert box["total"] == 1 and box["items"][0]["doc_id"] == did
    a1 = api_act(jung, did, "승인", "확인했습니다.")
    assert a1["status"] == "진행"
    a2 = api_act(bae, did, "승인")
    assert a2["status"] == "완료" and a2["doc_no"]
    # 수신자가 문서를 열면 수신 확인
    g = ok(noh.get(f"{API}/docs/{did}", params={"from": "box"}))
    assert g["relation"] == "수신" and g["head"]["status"] == "완료"
    assert ok(noh.get(f"{API}/boxes/counts"))["counts"]["완료수신"] == 0  # 열었으니 미확인이 아니다
    # 열람이력(기안자)
    h = ok(kim.get(f"{API}/docs/{did}/view-log"))
    assert any(v["relation"] == "수신" and v["result"] == "보기" and v["path"] == "결재함" for v in h["views"])
    # 인쇄: 대외비 → 워터마크, 직인 없음, 기록
    p = kim.post(f"{API}/docs/{did}/print", json={"opinions": True})
    assert p.status_code == 200 and p.headers["content-type"] == "application/pdf"
    assert p.headers["Cache-Control"].startswith("no-store") and p.headers["X-Print-Watermark"] == "1"
    assert p.content[:5] == b"%PDF-" and int(p.headers["X-Print-Pages"]) >= 1
    h = ok(kim.get(f"{API}/docs/{did}/view-log"))
    assert [(x["result"], x["watermark_yn"]) for x in h["prints"]] == [("출력", True)]
