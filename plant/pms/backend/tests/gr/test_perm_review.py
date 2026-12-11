"""04 권한 점검(보안 검토 지적) 시험. 이름이나 주석의 "권한 점검 N"은 지적 번호다. 막힌 요청과 정상 요청을 둘 다 본다.

1 이슈 첨부의 구분(주인 종류) 검증, 2 통제기술·심사 보고서 산출물에 파일 올리기, 3 통합 검색의 동작 권한, 4 열 수 없는 산출물 상세 비우기,
6 Jump의 권한 검사, 8 조치자 팀원 검사, 9 산출물 평가의 통제기술 검사, 10 04-02 조회가 DB를 고치는 일.
"""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Forbidden, Invalid

from pms.modules.gr import deliv, gate_review
from pms.modules.gr import risk as risk_mod
from pms.modules.gr import services as gr
from pms.modules.gr.deliv_search import search_deliverables
from pms.modules.gr.issue_search import search_issues
from pms.modules.gr.models import DvDoc, DvFile, GrCheck
from pms.modules.pj.models import PjProject

from .dvkit import L, P15, P16, P18, act, b64, doc, kind_seq, mkdoc, q, store, world  # noqa: F401
from .grkit import join, mkgates

P9, P2, P11 = f"{L}/04-09", f"{L}/04-02", f"{L}/04-11"
TODAY = clock.today()


def _issue(db, w, title="권한 점검 이슈", **kw):
    v = dict(pjt_seq=w["pjt"], title=title, type_cd="일정 지연", content="내용", raised_by=w["pm"], action_user_seq=w["dev"], want_date=TODAY + timedelta(days=5))
    v.update(kw)
    with db() as s:
        return gr.issue_create(s, **v)["issue_seq"]


def _other_doc(db, w) -> int:
    """남의 프로젝트(DV-2)의 산출물 글 하나."""
    with db() as s:
        return deliv.create_doc(s, user_seq=w["pm2"], pjt_seq=w["other"], kind_seq=kind_seq(s, "회의록"), title="남의 글").doc_seq


def _files_of(db, doc_seq: int) -> int:
    with db() as s:
        return s.scalar(select(func.count()).select_from(DvFile).where(DvFile.owner_key == str(doc_seq),
                                                                      DvFile.owner_kind_cd == code("4032", "산출물", session=s))) or 0


# ---------------------------------------------------------------- 1 이슈 첨부의 구분


def test_perm1_issue_attach_kind_cannot_reach_other_owner_kinds(db, world, login_as):
    """권한 점검 1: `kind`를 `산출물`로 보내면 같은 번호의 남의 산출물 글에 파일이 붙던 길을 막는다. 서버가 허용값(이슈·이슈 조치)만 받는다."""
    a = _issue(db, world)
    victim = _other_doc(db, world)
    while a != victim:  # 내 이슈 번호와 같은 번호의 남의 산출물 글을 만든다(재현 조건)
        if a < victim:
            a = _issue(db, world)
        else:
            victim = _other_doc(db, world)
    dev = login_as("dvdev")
    for bad in ("산출물", "NCR", "게이트 점검", "리스크", "프로젝트", "아무거나"):
        r = act(dev, P9, "attach_add", {"issue_seq": a}, kind=bad, file_name="x.pdf", file_data=b64(b"x"))
        assert r.status_code == 422, (bad, r.text)
    assert doc(db, victim).file_cnt == 0 and _files_of(db, victim) == 0  # 남의 글의 파일 수는 그대로
    ok1 = act(dev, P9, "attach_add", {"issue_seq": a}, kind="이슈", file_name="a.pdf", file_data=b64(b"x"))
    ok2 = act(dev, P9, "attach_add", {"issue_seq": a}, kind="이슈 조치", file_name="b.pdf", file_data=b64(b"y"))
    assert (ok1.status_code, ok2.status_code) == (200, 200)
    assert _files_of(db, victim) == 0


def test_perm1_file_put_can_refuse_doc_owner_for_screens(db, world):
    """권한 점검 1: 화면이 `allow_doc=False`로 부르면 `산출물` 주인 종류는 `file_put`이 막는다. 산출물 처리(`deliv.add_file`)·02·03이 부르는 서명은 그대로다."""
    victim = _other_doc(db, world)
    with db() as s:
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=victim, file_name="x.pdf", data=b"x", allow_doc=False)
        assert gr.file_put(s, owner_kind="산출물", owner_key=victim, file_name="x.pdf", data=b"x")["ver_no"] == 1  # 산출물 처리가 부르는 모양
        assert gr.file_put(s, owner_kind="이슈", owner_key=victim, pjt_seq=world["pjt"], file_name="y.pdf", data=b"y", allow_doc=False)["ver_no"] == 1


# ---------------------------------------------------------------- 2 통제기술·심사 보고서에 파일 올리기


def test_perm2_controlled_doc_upload_needs_view_right(db, world, login_as):
    """권한 점검 2: 열람 지정이 없는 사람은 통제기술 산출물에 파일도 새 버전도 올릴 수 없다(403). 등록자·PM, 열람 지정을 받은 사람은 올린다."""
    d = mkdoc(db, world, by="pm", task="weld", kind="라이선서 설계 기준서", title="통제 기준", sec_grade="통제기술", files={"기준.pdf": b"v1"})
    dev, pm = login_as("dvdev"), login_as("dvpm")  # dev는 weld 담당이라 올리기 행 조건은 통과한다
    key = {"doc_seq": d}
    fseq = q(pm, P15, key=key).json()["sheets"]["files"]["rows"][0]["file_seq"]
    assert act(dev, P15, "file_add", key, file_name="n.pdf", file_data=b64(b"x")).status_code == 403
    assert act(dev, P15, "file_version", key, [{"file_seq": fseq}], file_name="기준.pdf", file_data=b64(b"v2")).status_code == 403
    with db() as s:
        with pytest.raises(Forbidden):
            deliv.add_file(s, user_seq=world["dev"], doc_seq=d, file_name="n.pdf", data=b"x")
    assert _files_of(db, d) == 1
    assert act(pm, P15, "file_add", key, file_name="pm.pdf", file_data=b64(b"x")).status_code == 200
    with db() as s:
        deliv.set_acl(s, user_seq=world["pm"], doc_seq=d, add=[world["dev"]], remove=[])
    assert act(dev, P15, "file_add", key, file_name="dev.pdf", file_data=b64(b"x")).status_code == 200
    assert act(dev, P15, "file_version", key, [{"file_seq": fseq}], file_name="기준.pdf", file_data=b64(b"v2")).status_code == 200


def test_perm2_gate_report_upload_only_pm_checker_approver(db, world, login_as, make_user):
    """권한 점검 2: 게이트 심사 보고서 산출물에는 `gate_review.upload_report`와 같은 사람(PM·점검자·승인자)만 올린다. 04-15의 `can_upload` 표시도 같다."""
    pl = make_user("dvpl", ["GENERAL"])
    with db() as s:
        p = s.get(PjProject, world["pjt"])
        join(s, p, pl, "PL")
        g = mkgates(s, p)["GR1"]
        g_seq = g.gate_seq
        gate_review.upload_report(s, gate_seq=g_seq, user_seq=world["pm"], file_name="rep.pdf", data=b"r1")
        report_doc = g.report_doc_seq
    key = {"doc_seq": report_doc}
    pl_c, pm = login_as("dvpl"), login_as("dvpm")
    assert q(pl_c, P15, key=key).json()["head"]["can_upload"] is False  # PL은 일반 산출물 올리기는 되지만 심사 보고서는 안 된다
    assert q(pm, P15, key=key).json()["head"]["can_upload"] is True
    assert act(pl_c, P15, "file_add", key, file_name="pl.pdf", file_data=b64(b"x")).status_code == 403
    assert act(pm, P15, "file_add", key, file_name="pm2.pdf", file_data=b64(b"x")).status_code == 200
    with db() as s:  # 점검자로 지정되면 올릴 수 있다
        s.get(type(g), g_seq).checker_user_seq = pl
    assert act(login_as("dvpl"), P15, "file_add", key, file_name="pl2.pdf", file_data=b64(b"x")).status_code == 200


# ---------------------------------------------------------------- 3 통합 검색


def test_perm3_issue_search_needs_is_view(db, world):
    """권한 점검 3: 프로젝트가 보여도 `IS_VIEW`가 없는 협력업체는 검색에서 이슈 제목을 읽지 못한다. 팀원·PM은 그대로 찾는다."""
    _issue(db, world, title="검색점검고유제목")
    with db() as s:
        assert search_issues(s, world["par"], "검색점검고유제목", 10) == []
        assert len(search_issues(s, world["dev"], "검색점검고유제목", 10)) == 1
        assert len(search_issues(s, world["pm"], "검색점검고유제목", 10)) == 1
        assert search_issues(s, world["out"], "검색점검고유제목", 10) == []  # 프로젝트가 안 보이는 사람


def test_perm3_deliv_search_partner_sees_own_task_docs_only(db, world):
    """권한 점검 3: 협력업체는 검색에서도 자기 담당 작업의 산출물만 나온다(04-14 자물쇠 규칙). 팀원·PM은 둘 다 본다."""
    mkdoc(db, world, by="pm", task="weld", title="검색산출 담당 작업", files={"a.pdf": b"a"})
    mkdoc(db, world, by="pm", task="draw", title="검색산출 남의 작업", files={"b.pdf": b"b"})
    with db() as s:
        assert [r["title"] for r in search_deliverables(s, world["par"], "검색산출", 10)] == ["검색산출 담당 작업"]
        assert {r["title"] for r in search_deliverables(s, world["pm"], "검색산출", 10)} == {"검색산출 담당 작업", "검색산출 남의 작업"}
        assert {r["title"] for r in search_deliverables(s, world["dev"], "검색산출", 10)} == {"검색산출 담당 작업", "검색산출 남의 작업"}


# ---------------------------------------------------------------- 4 열 수 없는 산출물 상세


def test_perm4_locked_doc_detail_is_blank_like_controlled(db, world, login_as):
    """권한 점검 4: 협력업체의 남의 작업 글, `DV_OPEN`이 없는 사람(범위 조회)에게는 04-15가 제목만 주고 내용·평가 의견·댓글·파일을 비운다. 열 수 있는 사람은 그대로 본다."""
    d = mkdoc(db, world, by="pm", task="draw", title="남의 작업 글", content="본문 내용", files={"d.pdf": b"x"})
    with db() as s:
        gr.comment_add(s, owner_kind="DVDOC", owner_key=d, pjt_seq=None, body="댓글 하나", user_seq=world["pm"])
    dev, par, rng = login_as("dvdev"), login_as("dvpar"), login_as("dvrange")
    own = q(dev, P15, key={"doc_seq": d}).json()
    assert own["head"]["content"] == "본문 내용" and own["head"]["blocked"] is False
    assert len(own["sheets"]["files"]["rows"]) == 1 and len(own["sheets"]["comments"]["rows"]) == 1
    for c in (par, rng):
        r = q(c, P15, key={"doc_seq": d}).json()
        assert r["head"]["title"] == "남의 작업 글" and r["head"]["content"] is None and r["head"]["eval_opinion"] is None
        assert r["head"]["locked"] is True and r["head"]["blocked"] is True
        assert r["sheets"]["files"]["rows"] == [] and r["sheets"]["comments"]["rows"] == []
    fseq = own["sheets"]["files"]["rows"][0]["file_seq"]
    assert q(dev, P16, key={"file_seq": fseq}).status_code == 200
    assert q(par, P16, key={"file_seq": fseq}).status_code == 403  # 버전 이력(파일 이름)도 막는다
    assert q(rng, P16, key={"file_seq": fseq}).status_code == 403
    r18 = lambda c: q(c, P18, key={"task_seq": world["draw"]}).json()["sheets"]["files"]["rows"]  # noqa: E731
    assert [x["file_name"] for x in r18(dev)] == ["d.pdf"] and r18(par) == []
    assert act(par, P15, "comment_add", {"doc_seq": d}, body="끼어들기").status_code == 403
    assert act(dev, P15, "comment_add", {"doc_seq": d}, body="정상").status_code == 200
    # 협력업체도 자기 담당 작업의 글은 그대로 본다
    mine = mkdoc(db, world, by="pm", task="weld", title="담당 작업 글", content="보임", files={"w.pdf": b"w"})
    h = q(par, P15, key={"doc_seq": mine}).json()
    assert h["head"]["content"] == "보임" and len(h["sheets"]["files"]["rows"]) == 1


# ---------------------------------------------------------------- 6 Jump


def test_perm6_jump_checks_view_before_returning_link_key(db, world, login_as):
    """권한 점검 6: 04-09의 `open_risk`·04-11의 `open_issue` Jump는 연결 키를 돌려주기 전에 `IS_VIEW`를 본다. 프로젝트 밖 사람은 403, 볼 수 있는 사람은 그대로."""
    a = _issue(db, world)
    out, pm = login_as("dvout"), login_as("dvpm")
    body = {"rows": [{"issue_seq": a}]}
    assert out.post(f"{P9}/jump/open_risk", json=body).status_code == 403  # 고치기 전에는 409(리스크 전환 아님)라서 이슈가 있다는 것까지 새었다
    assert pm.post(f"{P9}/jump/open_risk", json=body).status_code == 409
    with db() as s:
        r = risk_mod.create(s, user_seq=world["pm"], pjt_seq=world["pjt"], values=dict(class_cd="일정", title="점검 리스크", prob=2, impact=3, response_cd="완화",
                                                                                  owner_user_seq=world["dev"], due_date=TODAY + timedelta(days=10)))["risk_seq"]
    rb = {"rows": [{"risk_seq": r}]}
    assert out.post(f"{P11}/jump/open_issue", json=rb).status_code == 403
    assert pm.post(f"{P11}/jump/open_issue", json=rb).status_code == 422  # 연결된 이슈 없음
    with db() as s:
        i = risk_mod.to_issue(s, risk_seq=r, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="긴급", title="t", action_user_seq=world["dev"],
                                                                              want_date=TODAY + timedelta(days=3)))["issue_seq"]
    got = pm.post(f"{P11}/jump/open_issue", json=rb)
    assert got.status_code == 200 and got.json()["key"] == {"issue_seq": i}
    assert out.post(f"{P11}/jump/open_issue", json=rb).status_code == 403
    assert pm.post(f"{P9}/jump/open_risk", json={"rows": [{"issue_seq": i}]}).json()["key"] == {"risk_seq": r}


# ---------------------------------------------------------------- 8 조치자


def _head9(w, **kw):
    h = {"_state": "A", "pjt_seq": w["pjt"], "type_cd": code("4012", "품질 문제"), "severity_cd": code("4013", "중요"), "title": "조치자 점검", "content": "내용",
         "action_user_seq": w["dev"], "want_date": (TODAY + timedelta(days=7)).isoformat()}
    h.update(kw)
    return h


def test_perm8_action_user_must_be_project_member(db, world, login_as):
    """권한 점검 8: 조치자는 그 프로젝트 팀원이어야 한다(5.8절). 등록·저장에서 값이 바뀔 때만 대조하고, 이미 있는 값은 건드리지 않는다.
    (점검자 `checker_user_seq`는 설계서 5.3절이 "품질팀 사람"도 허용해 팀원 검사를 하지 않는다.)"""
    pm = login_as("dvpm")
    assert pm.post(f"{P9}/save", json={"head": _head9(world, action_user_seq=world["out"]), "sheets": {}}).status_code == 422
    ok = pm.post(f"{P9}/save", json={"head": _head9(world), "sheets": {}})
    assert ok.status_code == 200
    seq = ok.json()["key"]["issue_seq"]
    h = q(pm, P9, key={"issue_seq": seq}).json()["head"]
    assert pm.post(f"{P9}/save", json={"head": {**h, "action_user_seq": world["out"]}, "sheets": {}}).status_code == 422
    assert q(pm, P9, key={"issue_seq": seq}).json()["head"]["action_user_seq"] == world["dev"]
    h = q(pm, P9, key={"issue_seq": seq}).json()["head"]
    assert pm.post(f"{P9}/save", json={"head": {**h, "action_user_seq": world["dev2"]}, "sheets": {}}).status_code == 200
    # 시스템이 만든 이슈는 조치자가 팀 밖(예: 조건 담당)일 수 있다. 값을 바꾸지 않은 저장은 막지 않는다
    legacy = _issue(db, world, title="팀 밖 조치자", action_user_seq=world["out"])
    h2 = q(pm, P9, key={"issue_seq": legacy}).json()["head"]
    assert pm.post(f"{P9}/save", json={"head": {**h2, "title": "제목만 고침"}, "sheets": {}}).status_code == 200


# ---------------------------------------------------------------- 9 산출물 평가


def test_perm9_evaluate_is_blocked_on_controlled_doc_without_view_right(db, world, login_as):
    """권한 점검 9: 열람 지정이 없는 사람은 통제기술 산출물을 평가할 수 없다(403). 등록자·PM은 평가한다."""
    d = mkdoc(db, world, by="pm", task="draw", kind="제작도면", title="통제 도면", sec_grade="통제기술", files={"d.dwg": b"x"})
    pmo, pm = login_as("dvpmo"), login_as("dvpm")  # PMO는 평가자이지만 이 글을 열람 지정받지 않았다
    assert act(pmo, P15, "evaluate", {"doc_seq": d}, eval_cd="적합").status_code == 403
    assert doc(db, d).eval_cd == code("4031", "미평가")
    assert act(pm, P15, "evaluate", {"doc_seq": d}, eval_cd="적합").status_code == 200
    plain = mkdoc(db, world, by="pm", task="draw", kind="제작도면", title="일반 도면", files={"e.dwg": b"x"})
    assert act(pmo, P15, "evaluate", {"doc_seq": plain}, eval_cd="보완필요", opinion="수정").status_code == 200  # 일반 글은 그대로


# ---------------------------------------------------------------- 10 04-02 조회가 고치는 일


def test_perm10_gate_query_refreshes_only_for_those_who_can_edit(db, world, login_as):
    """권한 점검 10: 04-02 조회가 점검 항목을 고치는 `refresh`는 점검 결과를 고칠 수 있는 사람(PM·점검자)이 열 때만 돈다. 조회 권한만 있는 사람의 조회는 DB를 바꾸지 않는다."""
    from pms.modules.sy.models import SyCode

    with db() as s:
        g = mkgates(s, s.get(PjProject, world["pjt"]), GR4="진행")["GR4"]
        g_seq = g.gate_seq
        area = s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == "4004").order_by(SyCode.code_cd)).first()
        # 참고값 출처가 `RISK`인 체크리스트 행: `refresh`가 돌면 참고값 글(`리스크 n건 등록`)이 채워진다
        s.add(GrCheck(gate_seq=g_seq, review_no=0, kind_cd=code("4005", "체크리스트", session=s), sort_no=1, area_cd=area, item_name="권한 점검 항목",
                      ref_src="RISK", is_required=False, is_user_added=False))

    def ref_text():
        with db() as s:
            return s.scalars(select(GrCheck.ref_value).where(GrCheck.gate_seq == g_seq)).one()

    key = {"gate_seq": g_seq}
    assert ref_text() is None
    for who in ("dvdev", "dvview", "dvsys"):  # 조회만 하는 사람들(PMO는 점검자 기본값(승인자)이라 고칠 수 있는 사람이다)
        assert q(login_as(who), P2, key=key).status_code == 200
    assert ref_text() is None  # 조회가 DB를 고치지 않았다
    assert q(login_as("dvpm"), P2, key=key).status_code == 200  # PM이 열면 참고값을 다시 읽어 저장한다(5.2절 규칙 2)
    assert ref_text() is not None


# ---------------------------------------------------------------- 7 코드도움 dv_task


def test_perm7_dv_task_help_narrows_partner_to_own_tasks(world, login_as):
    """권한 점검 7: 코드도움 `dv_task`(04-15 작업 고르기)는 협력업체에게 자기 담당 작업만 내준다(산출물 올리기가 담당 작업만이라서). 팀원·PM은 전체, 프로젝트 밖 사람은 빈 목록."""
    import json

    rows = lambda who: login_as(who).get("/api/v1/pms/sy/codehelp/dv_task", params={"program_id": "04-15", "ctx": json.dumps({"pjt_seq": world["pjt"]})}).json()["rows"]  # noqa: E731  (협력업체는 화면을 밝혀야 한다)
    assert {r["task_seq"] for r in rows("dvpar")} == {world["weld"]}
    assert {world["weld"], world["draw"], world["free"], world["key"]} <= {r["task_seq"] for r in rows("dvdev")}
    assert {world["weld"], world["draw"]} <= {r["task_seq"] for r in rows("dvpm")}
    assert rows("dvout") == []
