"""지식 검색(AI 16 순서 5)의 에이전트 쪽: 모델이 고른 `kb.search`를 다른 조회처럼 실행해 주고, 허브가 준 참고한 글을 메일 글에 제목·번호만 싣는다.

허브는 가짜다. 실제 허브와의 맞물림(허브가 붙인 값, 에이전트가 올린 값을 믿지 않기)은 허브 쪽 `test_kb.py`가 맡는다.
"""

import json

import httpx

from incident import compose
from incident.investigate import _conclusion

from .test_fix_columns import go
from .test_investigate_loop import PMS, InvHub, asks, call, concludes, titles, within_hub_limits

REF = {"ref": "RK1", "id": "T1110", "title": "Brute Force", "source": "MITRE ATT&CK Enterprise", "version": "20.1",
       "url": "https://attack.mitre.org/techniques/T1110/", "release": "0123456789ab", "why": "실패가 이어진 뒤 성공한 로그인을 대입 공격의 흔적으로 보는 근거로 참고했습니다."}
KB = {"references": [REF], "references_dropped": 0, "kb_ids_removed": 1, "kb_release": {"hash": "0123456789ab", "sources": ["MITRE ATT&CK Enterprise 20.1"]}}


class KbHub(InvHub):
    """`kb.search`도 받는 가짜 허브. 허브는 call_id가 모델이 고른 조회와 같을 때만 받는다(여기서는 받은 것만 적는다)."""

    def __call__(self, req):
        if req.url.path == "/agent/v1/tools/kb.search":
            body = json.loads(req.content)
            self.tools.append({**body, "tool": "kb.search"})
            return httpx.Response(200, json={"items": [{}], "counts": {"matched": 1}, "refs": ["RK1"]})
        return super().__call__(req)


def search(n):
    return call(n, "kb.search", "이 로그인 패턴이 알려진 공격 기법인지 확인", query="multiple failed logon then success", area="보안")


def test_모델이_고른_지식_검색을_다른_조회처럼_실행한다():
    hub = KbHub(PMS, [asks(call(1)), asks(search(2)), asks(call(3)), concludes(**KB)])
    out = go(hub)
    ks = [t for t in hub.tools if t["tool"] == "kb.search"]
    assert len(ks) == 1 and ks[0]["call_id"] == "c2" and ks[0]["args"]["query"] == "multiple failed logon then success"
    row = next(r for r in next(s for s in out.sections if s["title"] == "[모델 의견] 조사 과정")["table"]["rows"] if "지식 검색" in r[2])
    assert row[2] == "지식 검색 · 검색어 multiple failed logon then success · 영역 보안" and row[3] == "1건"
    within_hub_limits(hub.posted)


def test_참고한_글은_제목과_번호만_싣고_링크는_넣지_않는다():
    out = go(KbHub(PMS, [asks(call(1)), concludes(**KB)]))
    assert titles(out)[1:3] == ["[모델 의견] 원인", "[모델 의견] 참고한 자료"]
    sec = out.sections[2]
    assert sec["lines"] == ["· T1110 Brute Force"] and sec["model"] is True
    assert "http" not in json.dumps(out.sections, ensure_ascii=False) and "attack.mitre" not in json.dumps(out.sections)


def test_참고한_글이_없으면_글이_지금과_같다():
    h0 = InvHub(PMS, [asks(call(1)), concludes()])
    base = go(h0)
    for extra in ({}, {"references": [], "kb_ids_removed": 0}):
        h = InvHub(PMS, [asks(call(1)), concludes(**extra)])
        out = go(h)
        assert out.sections == base.sections and h.posted == h0.posted
    assert compose.references_section({"references": []}) is None


def test_허브가_준_참고한_글의_모양을_맞춘다():
    got = _conclusion(concludes(**KB)["conclusion"])
    assert got["references"][0]["id"] == "T1110" and got["kb_ids_removed"] == 1
    bad = _conclusion(concludes(references=["글", {"id": "", "title": "x"}, {"id": "T1"}], kb_ids_removed="많음")["conclusion"])
    assert bad["references"] == [] and bad["kb_ids_removed"] == 0


class RelatedHub(KbHub):
    """`kb.related`(AI 16 5.5절)도 받는 가짜 허브."""

    def __call__(self, req):
        if req.url.path == "/agent/v1/tools/kb.related":
            body = json.loads(req.content)
            self.tools.append({**body, "tool": "kb.related"})
            return httpx.Response(200, json={"items": [{}], "counts": {"matched": 1}, "refs": ["RK2"]})
        return super().__call__(req)


def test_모델이_고른_기록_확인_방법도_실행하고_조사_과정에_이름이_보인다():
    rel = call(3, "kb.related", "이 수법을 app에서 확인할 기록", id="T1110", host="app")
    hub = RelatedHub(PMS, [asks(call(1)), asks(search(2)), asks(rel), concludes(**KB)])
    out = go(hub)
    rs = [t for t in hub.tools if t["tool"] == "kb.related"]
    assert len(rs) == 1 and rs[0]["call_id"] == "c3" and rs[0]["args"] == {"id": "T1110", "host": "app"}
    row = next(r for r in next(s for s in out.sections if s["title"] == "[모델 의견] 조사 과정")["table"]["rows"] if "기록 확인 방법" in r[2])
    assert row[2] == "기록 확인 방법 · 서버 app · 기법 T1110" and row[3] == "1건"
