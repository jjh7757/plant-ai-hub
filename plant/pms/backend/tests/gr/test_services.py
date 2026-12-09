"""04 9.2절 처리: 본문을 쓴 것(집계·조회·첨부 저장소 7.13절)과 `@pending`으로 둔 것의 기본값 모양."""

import hashlib
from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from pms.modules.gr import services as gr
from pms.modules.gr.models import (
    DvAcl, DvComment, DvDoc, DvDownloadLog, DvFile, DvFileVer, DvKind, GrCheck, GrCondition, GrGate, IsIssue, RkRisk,
)
from pms.modules.sy.services import set_config

PJT = 9100


@pytest.fixture()
def store(db, tmp_path):
    """첨부 저장 위치를 tmp_path로 바꾼다."""
    with db() as s:
        set_config("dv.store_root", str(tmp_path / "files"), session=s)
    return tmp_path / "files"


def _c(s, major, name):
    return code(major, name, session=s)


# ---------------------------------------------------------------- 행 만들기


def _gate(s, stage, status="대기", *, pjt=PJT, review=0, in_review=False, void=False, task=None, stage_task=None):
    g = GrGate(pjt_seq=pjt, stage_seq=stage, gate_no=stage, gate_code=f"GR{stage}", gate_name=f"점검{stage}",
               status_cd=_c(s, "4001", status), in_review=in_review, cur_review_no=review, is_void=void, gate_task_seq=task,
               stage_task_seq=stage_task, decided_on=date(2027, 1, 4) if status in ("통과", "조건부통과") else None)
    s.add(g)
    s.flush()
    return g


def _issue(s, no, *, pjt=PJT, status="오픈", sev="중요", typ="일정 지연", task=None, user=None, dept=None, blocker=None, raised=date(2027, 1, 5)):
    i = IsIssue(pjt_seq=pjt, issue_no=no, task_seq=task, type_cd=_c(s, "4012", typ), severity_cd=_c(s, "4013", sev), title=f"이슈 {no}",
                raised_by=1, raised_on=raised, status_cd=_c(s, "4011", status), action_user_seq=user, action_dept_seq=dept,
                src_cd=_c(s, "4014", "직접 등록"), sec_grade=_c(s, "1008", "사내"), data_origin=_c(s, "1009", "자사"),
                is_gr_blocker=blocker is not None, blocker_gate_seq=blocker)
    s.add(i)
    s.flush()
    return i


def _kind(s, name="회의록"):
    return s.scalars(select(DvKind).where(DvKind.kind_name == name)).one()


def _doc(s, kind="회의록", *, pjt=PJT, task=None, grade="사내", origin="자사", gate_seq=None, title="산출물"):
    k = _kind(s, kind)
    d = DvDoc(pjt_seq=pjt, task_seq=task, kind_seq=k.kind_seq, title=title, sec_grade=_c(s, "1008", grade),
              data_origin=_c(s, "1009", origin), gate_seq=gate_seq, file_cnt=0)
    s.add(d)
    s.flush()
    return d


# ---------------------------------------------------------------- 걸린 건수 (9.2절)


def test_9_2_ref_count_by_task(db):
    with db() as s:
        g = _gate(s, 1, "통과", review=1, task=501, stage_task=500)
        _gate(s, 2, "대기", review=0, task=601, stage_task=600)  # 차수 0이면 세지 않는다
        _issue(s, 1, task=501)
        _issue(s, 2, task=501)
        s.add(RkRisk(pjt_seq=PJT, risk_no=1, class_cd=_c(s, "4021", "일정"), title="r", prob=2, impact=3, score=6,
                     status_cd=_c(s, "4024", "관리"), identified_on=date(2027, 1, 1), task_seq=501))
        d = _doc(s, task=501)
        deleted = _doc(s, task=501, title="지운 글")
        deleted.is_deleted = True
        s.add(GrCheck(gate_seq=g.gate_seq, review_no=1, kind_cd=_c(s, "4005", "점검 대상 작업"), task_seq=501,
                      area_cd=_c(s, "4004", "산출물"), item_name="작업"))
        s.add(GrCheck(gate_seq=g.gate_seq, review_no=0, kind_cd=_c(s, "4005", "점검 대상 작업"), task_seq=502,
                      area_cd=_c(s, "4004", "산출물"), item_name="준비 중"))
        s.flush()
        r = gr.ref_count_by_task(s, task_seqs=[501, 502, 500, 600, 601, 999])
        assert r[501] == {"issue_count": 2, "risk_count": 1, "doc_count": 1, "check_count": 1, "gate_count": 1, "total": 6}
        assert r[500]["gate_count"] == 1  # STAGE 행(차수 1 이상인 게이트)
        assert r[502]["total"] == 0 and r[600]["total"] == 0 and r[601]["total"] == 0 and r[999]["total"] == 0
        assert gr.ref_count_by_task(s, task_seqs=[]) == {}
        assert d.doc_seq


# ---------------------------------------------------------------- 게이트 조회·열린 게이트 (9.2절, 7.11절)


def test_9_2_gate_of_task_and_project(db):
    with db() as s:
        g1 = _gate(s, 1, "통과", task=501, stage_task=500)
        g2 = _gate(s, 2, "진행", in_review=True, review=1, task=601, stage_task=600)
        _gate(s, 3, "대기", void=True)
        b = _issue(s, 1, blocker=g2.gate_seq)
        _issue(s, 2, blocker=g2.gate_seq, status="종료")  # 해소된 블로커는 세지 않는다
        r = gr.gate_of_task(s, pjt_seq=PJT)
        assert r["pjt_seq"] == PJT and [g["gate_code"] for g in r["gates"]] == ["GR1", "GR2"]  # 무효 게이트는 뺀다
        two = r["gates"][1]
        assert two["status_name"] == "진행" and two["in_review"] is True and two["cur_review_no"] == 1
        assert two["blocker_count"] == 1 and r["gates"][0]["blocker_count"] == 0
        assert set(two) >= {"gate_seq", "gate_no", "gate_name", "status_cd", "decided_on", "plan_to", "stage_task_seq", "gate_task_seq"}
        assert r["gates"][0]["decided_on"] == date(2027, 1, 4)

        t = gr.gate_of_task(s, task_seq=501)
        assert t["is_gate_task"] is True and t["gate"]["gate_seq"] == g1.gate_seq
        st = gr.gate_of_task(s, task_seq=600)  # STAGE 행 → 그 STAGE의 게이트(게이트 작업은 아님)
        assert st["is_gate_task"] is False and st["gate"]["gate_seq"] == g2.gate_seq
        none = gr.gate_of_task(s, task_seq=98765)
        assert none == {"task_seq": 98765, "is_gate_task": False, "gate": None}
        with pytest.raises(ValueError):
            gr.gate_of_task(s)
        assert b.issue_seq


def test_7_11_gate_open_list(db):
    with db() as s:
        _gate(s, 1, "통과")
        g2 = _gate(s, 2, "조건부통과")
        s.add_all([GrCondition(gate_seq=g2.gate_seq, review_no=2, cond_text="확인됨", status_cd=_c(s, "4006", "확인")),
                   GrCondition(gate_seq=g2.gate_seq, review_no=2, cond_text="이행 보고만", status_cd=_c(s, "4006", "이행보고"))])
        _gate(s, 3, "진행")
        _gate(s, 4, "대기")
        _gate(s, 5, "반려")
        _gate(s, 6, "스킵")
        _gate(s, 7, "대기", void=True)
        r = gr.gate_open_list(s, pjt_seq=PJT)
        assert r["count"] == 4
        assert [(g["gate_code"], g["status_name"]) for g in r["gates"]] == [("GR2", "조건부통과"), ("GR3", "진행"), ("GR4", "대기"), ("GR5", "반려")]
        assert r["gates"][0]["unconfirmed_cond_count"] == 1
        assert r["reason"].startswith("열린 게이트 4건: GR2 점검2(조건부통과, 미확인 조건 1건), GR3 점검3(진행)")
        # 조건이 모두 확인이면 열린 게이트가 아니다
        s.query(GrCondition).filter(GrCondition.gate_seq == g2.gate_seq).update({"status_cd": _c(s, "4006", "확인")})
        r = gr.gate_open_list(s, pjt_seq=PJT)
        assert [g["gate_code"] for g in r["gates"]] == ["GR3", "GR4", "GR5"]
        assert gr.gate_open_list(s, pjt_seq=424242) == {"pjt_seq": 424242, "count": 0, "gates": [], "reason": ""}


# ---------------------------------------------------------------- 이슈 집계 (9.2절)


def test_9_2_issue_summary(db):
    with db() as s:
        g = _gate(s, 4, "대기", task=401)
        _issue(s, 1, status="종료", typ="일정 지연")
        _issue(s, 2, status="오픈", sev="긴급", typ="품질 문제", dept=11, blocker=g.gate_seq)
        _issue(s, 3, status="진행", sev="긴급", typ="품질 문제", dept=11)
        _issue(s, 4, status="조치완료", sev="일반", dept=12)
        _issue(s, 5, status="취소")
        _issue(s, 6, status="홀드", sev="중요")
        _issue(s, 7, status="오픈", raised=date(2027, 3, 1))  # 기준일 뒤 제기는 세지 않는다
        r = gr.issue_summary(s, pjt_seq=PJT, as_of=date(2027, 1, 18))
        assert (r["total"], r["open_count"], r["urgent_open_count"]) == (6, 4, 2)
        st = {x["name"]: x["count"] for x in r["by_status"]}
        assert st == {"오픈": 1, "진행": 1, "조치완료": 1, "종료": 1, "취소": 1, "홀드": 1}
        assert {x["name"]: x["count"] for x in r["by_severity"]} == {"긴급": 2, "중요": 3, "일반": 1}
        ty = {x["name"]: x["count"] for x in r["by_type"]}
        assert ty["품질 문제"] == 2 and ty["일정 지연"] == 4 and ty["고객 변심"] == 0
        depts = {d["dept_seq"]: d for d in r["open_by_action_dept"]}
        assert depts[11] == {"dept_seq": 11, "open_count": 2, "urgent_count": 2}
        assert depts[12]["open_count"] == 1 and depts[None]["open_count"] == 1
        assert r["gr_blocker_count"] == 1
        b = r["gr_blockers"][0]
        assert (b["issue_label"], b["gate_code"], b["pjt_seq"], b["gate_seq"]) == ("I-002", "GR4", PJT, g.gate_seq)
        assert set(b) >= {"issue_seq", "issue_no", "title", "pjt_name", "gate_plan_to"}
        # 프로젝트 목록 범위
        assert gr.issue_summary(s, pjt_seqs=[PJT, 1], as_of=date(2027, 1, 18))["total"] == 6
        assert gr.issue_summary(s, pjt_seqs=[777777])["total"] == 0
        # 블로커 이슈가 종료되면 미해소가 아니다
        s.query(IsIssue).filter(IsIssue.pjt_seq == PJT, IsIssue.issue_no == 2).update({"status_cd": _c(s, "4011", "종료")})
        assert gr.issue_summary(s, pjt_seq=PJT, as_of=date(2027, 1, 18))["gr_blocker_count"] == 0


# ---------------------------------------------------------------- 리스크 집계 (7.6절)


def test_7_6_risk_summary(db):
    def risk(s, no, p, i, status, shared=False, pjt=PJT):
        s.add(RkRisk(pjt_seq=pjt, risk_no=no, class_cd=_c(s, "4021", "일정"), title=f"리스크 {no}", prob=p, impact=i, score=p * i,
                     status_cd=_c(s, "4024", status), identified_on=date(2027, 1, 1), is_shared=shared, due_date=date(2027, 2, 1)))

    with db() as s:
        risk(s, 1, 2, 3, "관리", shared=True)  # 6 주의 필요
        risk(s, 2, 3, 2, "관리")  # 6 주의 필요
        risk(s, 3, 2, 2, "관리")  # 4
        risk(s, 4, 1, 2, "해결")  # 매트릭스에서 뺀다
        risk(s, 5, 3, 3, "이슈")
        s.flush()
        r = gr.risk_summary(s, pjt_seqs=[PJT])
        assert (r["attention_count"], r["managing_count"], r["resolved_count"], r["to_issue_count"]) == (2, 3, 1, 1)
        cells = {(c["prob"], c["impact"]): c["count"] for c in r["matrix"]}
        assert len(r["matrix"]) == 9 and sum(cells.values()) == 4 and cells[(1, 2)] == 0 and cells[(3, 3)] == 1 and cells[(2, 3)] == 1
        assert [a["risk_label"] for a in r["attention_list"]] == ["R-001", "R-002"]
        assert r["attention_list"][0]["score"] == 6
        assert gr.risk_summary(s, pjt_seqs=[PJT], shared_only=True)["attention_count"] == 1
        # 설정 문턱을 올리면 주의 필요가 줄어든다
        set_config("rk.attention_score", 9, session=s)
        assert gr.risk_summary(s, pjt_seqs=[PJT])["attention_count"] == 0


# ---------------------------------------------------------------- 댓글


def test_9_2_comment_list(db, make_user):
    uid = make_user("cmt01", ["GENERAL"], name="댓글러")
    with db() as s:
        s.add_all([DvComment(owner_kind="TASK", owner_key="55", pjt_seq=PJT, body="첫 댓글", created_by=uid),
                   DvComment(owner_kind="TASK", owner_key="55", pjt_seq=PJT, body="지운 댓글", is_deleted=True),
                   DvComment(owner_kind="TASK", owner_key="56", pjt_seq=PJT, body="다른 작업"),
                   DvComment(owner_kind="ISSUE", owner_key="55", pjt_seq=PJT, body="다른 종류")])
        s.flush()
        r = gr.comment_list(s, owner_kind="TASK", owner_key=55)
        assert [c["body"] for c in r] == ["첫 댓글"] and r[0]["user_name"] == "댓글러" and r[0]["user_seq"] == uid


# ---------------------------------------------------------------- 첨부 저장소 (7.13절)


def test_7_13_put_list_get(db, store, make_user):
    uid = make_user("up01", ["GENERAL"], name="올린이")
    with db() as s:
        d = _doc(s)
        data = b"%PDF-1.4 hello"
        r = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="C:\\x\\회의록.pdf", data=data, user_seq=uid,
                        content_type="application/pdf")
        assert r["ver_no"] == 1 and r["file_name"] == "회의록.pdf" and r["size_bytes"] == len(data)
        assert r["sha256"] == hashlib.sha256(data).hexdigest()
        ver = s.get(DvFileVer, r["file_ver_seq"])
        # 위치 키는 연/월/file_ver_seq 꼴이고 원래 파일명은 경로에 없다
        y, m, n = ver.store_key.split("/")
        assert (len(y), len(m), n) == (4, 2, str(ver.file_ver_seq))
        assert (store / ver.store_key).read_bytes() == data and "회의록" not in str(store / ver.store_key)
        f = s.get(DvFile, r["file_seq"])
        assert f.owner_key == str(d.doc_seq) and f.pjt_seq == PJT and f.cur_ver_no == 1
        assert f.sec_grade == d.sec_grade and f.data_origin == d.data_origin  # 글의 등급·출처 사본
        assert d.file_cnt == 1 and d.last_ver_at is not None

        lst = gr.file_list(s, owner_kind="산출물", owner_key=d.doc_seq)
        assert len(lst) == 1
        assert lst[0]["file_name"] == "회의록.pdf" and lst[0]["ver_no"] == 1 and lst[0]["size_bytes"] == len(data)
        assert lst[0]["uploaded_by"] == uid and lst[0]["uploaded_by_name"] == "올린이" and lst[0]["sec_grade"] == "사내"
        assert gr.file_list(s, owner_kind="산출물", owner_key=999999) == []

        got = gr.file_get(s, file_seq=r["file_seq"], user_seq=None)
        assert got["data"] == data and got["file_name"] == "회의록.pdf" and got["ver_no"] == 1 and got["content_type"] == "application/pdf"
        # 산출물은 내려받을 때마다 기록한다
        log = s.scalars(select(DvDownloadLog)).all()
        assert len(log) == 1 and log[0].via == "SINGLE" and log[0].file_ver_seq == r["file_ver_seq"]


def test_7_13_rejects_executables_extensions_size(db, store):
    with db() as s:
        d = _doc(s)
        for name in ("a.exe", "a.BAT", "a.ps1", "a.js", "noext"):
            with pytest.raises(Invalid):
                gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name=name, data=b"x")
        # 허용 목록에 없는 확장자
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.hwp", data=b"x")
        # 실행 파일은 확장자 목록에 넣어도 거절한다
        set_config("dv.allow_ext", "pdf,exe", session=s)
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.exe", data=b"x")
        set_config("dv.allow_ext", "pdf,doc,docx,xls,xlsx,ppt,pptx,dwg,dxf,step,stp,jpg,png,zip,txt", session=s)
        # 크기
        set_config("dv.file_max_mb", 1, session=s)
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="big.pdf", data=b"0" * (1024 * 1024 + 1))
        gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="ok.pdf", data=b"0" * (1024 * 1024))
        # 산출물 종류의 허용 확장자가 설정보다 우선한다
        _kind(s, "회의록").allow_ext = "txt"
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="x.pdf", data=b"x")
        gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="x.txt", data=b"x")
        assert d.file_cnt == 2


def test_7_13_versions_and_eval_reset(db, store):
    with db() as s:
        d = _doc(s, kind="사양 검토서")
        d.eval_cd = _c(s, "4031", "적합")
        first = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="사양.pdf", data=b"v1", ver_memo="처음")
        d.eval_cd = _c(s, "4031", "적합")  # 평가를 남겼다
        second = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="사양.pdf", data=b"v2 longer", file_seq=first["file_seq"])
        assert second["file_seq"] == first["file_seq"] and second["ver_no"] == 2 and second["file_ver_seq"] != first["file_ver_seq"]
        assert d.eval_cd == _c(s, "4031", "미평가")  # 새 버전은 평가를 미평가로 되돌린다(4.5절)
        assert d.file_cnt == 1  # 버전이 늘어도 파일 수는 그대로
        lst = gr.file_list(s, owner_kind="산출물", owner_key=d.doc_seq)
        assert lst[0]["ver_no"] == 2 and lst[0]["size_bytes"] == len(b"v2 longer")
        assert gr.file_get(s, file_seq=first["file_seq"])["data"] == b"v2 longer"
        assert gr.file_get(s, file_seq=first["file_seq"], ver_no=1)["data"] == b"v1"
        with pytest.raises(NotFound):
            gr.file_get(s, file_seq=first["file_seq"], ver_no=9)
        # 산출물이 아닌 주인은 새 버전이 없다(v1 하나)
        issue_file = gr.file_put(s, owner_kind="이슈", owner_key=5, pjt_seq=PJT, file_name="사진.png", data=b"png")
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="이슈", owner_key=5, pjt_seq=PJT, file_name="사진2.png", data=b"png", file_seq=issue_file["file_seq"])
        # 다른 글의 파일에는 새 버전을 올릴 수 없다
        other = _doc(s)
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=other.doc_seq, file_name="사양.pdf", data=b"x", file_seq=first["file_seq"])


def test_7_10_grade_rules(db, store):
    with db() as s:
        # 기본: 산출물은 글의 등급, 그 밖의 첨부는 사내
        plain = gr.file_put(s, owner_kind="NCR", owner_key=31, pjt_seq=PJT, file_name="현장.jpg", data=b"j")
        assert plain["sec_grade_cd"] == _c(s, "1008", "사내")
        # 출처가 라이선서 제공이면 통제기술 아래로 둘 수 없다
        lic = gr.file_put(s, owner_kind="가이드 문서", owner_key=7, pjt_seq=None, file_name="기준.pdf", data=b"p",
                          data_origin="라이선서 제공", sec_grade="사내")
        assert lic["sec_grade_cd"] == _c(s, "1008", "통제기술")
        assert s.get(DvFile, lic["file_seq"]).pjt_seq is None  # 가이드 문서만 프로젝트가 없다
        # 새 버전은 등급을 낮출 수 없다
        d = _doc(s, grade="대외비")
        f = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.pdf", data=b"1", sec_grade="대외비")
        f2 = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.pdf", data=b"2", file_seq=f["file_seq"], sec_grade="공개")
        assert f2["sec_grade_cd"] == _c(s, "1008", "대외비")
        # 코드값·이름 둘 다 받는다
        again = gr.file_put(s, owner_kind=_c(s, "4032", "이슈 조치"), owner_key=5, pjt_seq=PJT, file_name="b.pdf", data=b"x",
                            sec_grade=_c(s, "1008", "대외비"))
        assert again["sec_grade_cd"] == _c(s, "1008", "대외비")


def test_7_13_download_log_rules(db, store):
    with db() as s:
        low = gr.file_put(s, owner_kind="이슈", owner_key=1, pjt_seq=PJT, file_name="a.png", data=b"a", sec_grade="사내")
        high = gr.file_put(s, owner_kind="이슈", owner_key=1, pjt_seq=PJT, file_name="b.png", data=b"b", sec_grade="대외비")
        gr.file_get(s, file_seq=low["file_seq"])
        assert s.scalars(select(DvDownloadLog)).all() == []  # 산출물이 아닌 첨부는 대외비 미만이면 기록하지 않는다
        gr.file_get(s, file_seq=high["file_seq"], user_seq=None, via="BULK", reason="감사 자료", client_ip="10.0.0.7")
        log = s.scalars(select(DvDownloadLog)).one()
        assert (log.via, log.reason, log.client_ip, log.pjt_seq) == ("BULK", "감사 자료", "10.0.0.7", PJT)
        assert log.sec_grade == _c(s, "1008", "대외비") and log.down_at is not None


def test_7_13_hash_mismatch_is_not_sent(db, store):
    with db() as s:
        d = _doc(s)
        r = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.pdf", data=b"original")
        path = store / s.get(DvFileVer, r["file_ver_seq"]).store_key
        path.write_bytes(b"tampered")
        with pytest.raises(Conflict) as e:
            gr.file_get(s, file_seq=r["file_seq"])
        assert e.value.code == "integrity_failed"
        assert s.scalars(select(DvDownloadLog)).all() == []  # 보내지 않았으니 기록도 없다
        path.unlink()
        with pytest.raises(NotFound):
            gr.file_get(s, file_seq=r["file_seq"])


def test_7_13_remove_only_marks_deleted(db, store):
    with db() as s:
        d = _doc(s)
        a = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.pdf", data=b"a")
        gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="b.pdf", data=b"b")
        assert d.file_cnt == 2
        res = gr.file_remove(s, file_seq=a["file_seq"])
        assert res == {"file_seq": a["file_seq"], "removed": True, "already_deleted": False}
        assert d.file_cnt == 1
        assert gr.file_remove(s, file_seq=a["file_seq"])["already_deleted"] is True
        # 화면에서만 사라지고 저장소와 행은 남는다
        ver = s.get(DvFileVer, a["file_ver_seq"])
        assert (store / ver.store_key).read_bytes() == b"a" and s.get(DvFile, a["file_seq"]).is_deleted
        assert [f["file_name"] for f in gr.file_list(s, owner_kind="산출물", owner_key=d.doc_seq)] == ["b.pdf"]
        assert [f["file_name"] for f in gr.file_list(s, owner_kind="산출물", owner_key=d.doc_seq, include_deleted=True)] == ["a.pdf", "b.pdf"]
        with pytest.raises(NotFound):
            gr.file_get(s, file_seq=a["file_seq"])
        with pytest.raises(NotFound):
            gr.file_remove(s, file_seq=424242)


def test_7_13_controlled_tech_access(db, store, make_user, monkeypatch):
    monkeypatch.setattr(gr, "_can_open", lambda s, user_seq, pjt_seq: True)  # 01 `can`은 여기서 다루지 않는다
    owner, reader, stranger = (make_user(x, ["GENERAL"]) for x in ("ct_owner", "ct_reader", "ct_other"))
    with db() as s:
        d = _doc(s, kind="라이선서 설계 기준서", grade="통제기술", origin="라이선서 제공")
        d.created_by = owner
        f = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="기준.pdf", data=b"secret", user_seq=owner)
        assert f["sec_grade_cd"] == _c(s, "1008", "통제기술")
        with pytest.raises(Forbidden):
            gr.file_get(s, file_seq=f["file_seq"], user_seq=stranger)
        s.add(DvAcl(doc_seq=d.doc_seq, user_seq=reader, granted_by=owner))
        s.flush()
        assert gr.file_get(s, file_seq=f["file_seq"], user_seq=reader)["data"] == b"secret"  # 열람 지정자
        assert gr.file_get(s, file_seq=f["file_seq"], user_seq=owner)["data"] == b"secret"  # 등록자
        assert gr.file_get(s, file_seq=f["file_seq"], user_seq=None)["data"] == b"secret"  # 시스템 호출은 검사하지 않는다
        # 01 `can`이 거절하면 막는다
        monkeypatch.setattr(gr, "_can_open", lambda s, user_seq, pjt_seq: False)
        with pytest.raises(Forbidden):
            gr.file_get(s, file_seq=f["file_seq"], user_seq=reader)


def test_4_5_report_locked_while_in_review(db, store):
    with db() as s:
        g = _gate(s, 2, "진행", in_review=True, review=1)
        d = _doc(s, kind="게이트 심사 보고서", gate_seq=g.gate_seq)
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="보고서.pdf", data=b"x")
        g.in_review = False
        gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="보고서.pdf", data=b"x")
        assert d.file_cnt == 1


def test_7_13_default_store_root_is_data_dir(db, tmp_path, monkeypatch):
    from pms import config as pms_config

    monkeypatch.setattr(pms_config, "DATA_DIR", tmp_path / "data")
    with db() as s:
        assert gr.store_root(s) == tmp_path / "data" / "files"
        d = _doc(s)
        r = gr.file_put(s, owner_kind="산출물", owner_key=d.doc_seq, file_name="a.pdf", data=b"a")
        assert (tmp_path / "data" / "files" / s.get(DvFileVer, r["file_ver_seq"]).store_key).is_file()


def test_file_put_errors(db, store):
    with db() as s:
        with pytest.raises(NotFound):
            gr.file_put(s, owner_kind="산출물", owner_key=424242, file_name="a.pdf", data=b"x")
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="없는종류", owner_key=1, file_name="a.pdf", data=b"x")
        with pytest.raises(Invalid):
            gr.file_put(s, owner_kind="이슈", owner_key=1, pjt_seq=PJT, file_name="", data=b"x")


# ---------------------------------------------------------------- @pending 기본값 (서명만 둔 처리)


def test_pending_defaults_match_docstring_shapes(db):
    from pms.pending import CALLS

    with db() as s:
        c = gr.issue_create(s, pjt_seq=PJT, title="t", type_cd="일정 지연")
        assert c == {"issue_seq": None, "issue_no": None, "created": 0, "warnings": []}
        assert gr.issue_update(s, src_cd="NCR", src_key="1", changes={"title": "x"}) == {"issue_seq": None, "changed": [], "closed": False}
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="5", reason="완료") == []
        assert gr.issue_reopen(s, src_cd="NCR", src_key="1") == {"issue_seq": None, "reopened": False, "created_new": False}
        assert gr.deliv_required_check(s, task_seqs=[1, 2]) == {}
        assert gr.deliv_evaluate(s, doc_seq=1, eval_cd="적합", evaluator_user_seq=1) == {"doc_seq": None, "eval_cd": None, "saved": False}
        assert gr.gate_sync(s, pjt_seq=PJT) == {"created": 0, "updated": 0, "voided": 0, "status_changed": [], "warnings": []}
        gs = gr.gate_summary(s)
        assert gs["status_counts"] == [] and gs["check_counts"] == {"pass": 0, "partial": 0, "fail": 0, "none": 0}
        assert gr.comment_add(s, owner_kind="TASK", owner_key="1", pjt_seq=PJT, body="x") == {"comment_seq": None}
        # 부를 때마다 새 값을 돌려준다(공유하지 않는다)
        c["warnings"].append("x")
        assert gr.issue_create(s, pjt_seq=PJT, title="t", type_cd="일정 지연")["warnings"] == []
    assert CALLS["pms.modules.gr.services.issue_create"] >= 2
