"""04 7.9 필수 산출물 판정 `deliv_required_check`: 규칙, 출력 키, 02·03·게이트가 읽는 모양, 4.6절 시연 사례의 산출물 표."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.gr import deliv
from pms.modules.gr import services as gr
from pms.modules.gr.models import DvDoc, DvFile, GrGate
from pms.modules.pj.models import WbTask

from .dvkit import kind_seq, mkdoc, store, world  # noqa: F401

KEYS = {"is_required", "kind_seq", "kind_name", "registered", "doc_count", "latest_doc_seq", "latest_ver", "eval"}


def chk(db, *tasks):
    with db() as s:
        return gr.deliv_required_check(s, task_seqs=list(tasks))


def test_9_2_output_keys_and_unknown_tasks(db, world):
    """# 04 9.2: 02에 있는 작업마다 한 줄(키는 독스트링 그대로), 02에 없는 `task_seq`는 결과에 없다(= 필수 대상이 아님)."""
    out = chk(db, world["weld"], world["draw"], 424242, None)
    assert set(out) == {world["weld"], world["draw"]} and set(out[world["weld"]]) == KEYS
    assert chk(db) == {} and chk(db, world["weld"], world["weld"]).keys() == {world["weld"]}  # 중복은 한 번


def test_7_9_required_only_for_main_and_key_tasks(db, world):
    """# 04 7.9: 필수 산출물 대상 = 작업종류 `주요`·`Key`. 지정 종류만 있는 일반 작업은 안내만 하고 필수로 보지 않는다."""
    out = chk(db, world["weld"], world["draw"], world["free"], world["key"])
    assert [out[t]["is_required"] for t in (world["weld"], world["draw"], world["free"], world["key"])] == [True, False, True, True]
    assert out[world["draw"]]["kind_name"] == "제작도면" and out[world["draw"]]["registered"] is False
    assert out[world["free"]]["kind_name"] == "미지정" and out[world["free"]]["kind_seq"] is None


def test_7_9_registered_needs_live_file_of_designated_kind(db, world):
    """# 04 7.9: 등록됨 = 지우지 않은 글에 지우지 않은 파일이 1개 이상, 지정 종류가 있으면 그 종류의 글이어야 한다. 파일 없는 글·다른 종류의 글·지운 글·지운 파일은 등록이 아니다."""
    assert chk(db, world["weld"])[world["weld"]]["registered"] is False
    empty = mkdoc(db, world, by="pm", title="파일 없는 글")
    out = chk(db, world["weld"])[world["weld"]]
    assert (out["registered"], out["doc_count"]) == (False, 1)  # 파일 없는 글은 등록이 아니지만 글 수는 센다
    wrong = mkdoc(db, world, by="pm", title="다른 종류", kind="회의록", files={"m.pdf": b"x"})  # 지정 종류가 아니다
    assert chk(db, world["weld"])[world["weld"]]["registered"] is False
    good = mkdoc(db, world, by="pm", title="용접 기록", files={"w.pdf": b"x"})
    assert chk(db, world["weld"])[world["weld"]]["registered"] is True
    with db() as s:  # 파일을 지우면 다시 미등록
        gr.file_remove(s, file_seq=s.scalars(select(DvFile).where(DvFile.owner_key == str(good))).one().file_seq)
    assert chk(db, world["weld"])[world["weld"]]["registered"] is False
    with db() as s:
        gr.file_put(s, owner_kind="산출물", owner_key=good, file_name="w2.pdf", data=b"y")
    assert chk(db, world["weld"])[world["weld"]]["registered"] is True
    with db() as s:  # 글을 지우면 다시 미등록, 글 수에서도 빠진다
        s.get(DvDoc, good).is_deleted = True
    out = chk(db, world["weld"])[world["weld"]]
    assert (out["registered"], out["doc_count"]) == (False, 2)
    _ = (empty, wrong)


def test_7_9_unspecified_kind_accepts_any_kind(db, world):
    """# 04 7.9: 지정 종류가 `미지정`이면 종류를 가리지 않는다(그 작업의 모든 글, `is_required`도 모두 1)."""
    d = mkdoc(db, world, by="pm", task="free", kind="회의록", title="아무 종류", files={"x.pdf": b"x"})
    out = chk(db, world["free"])[world["free"]]
    assert (out["registered"], out["kind_name"], out["latest_doc_seq"], out["latest_ver"]) == (True, "미지정", d, "v1")
    with db() as s:
        assert s.get(DvDoc, d).is_required is True


def test_7_9_latest_doc_and_version(db, world):
    """# 04 7.9·9.2: 최신 글 `latest_doc_seq`와 최신 버전(`v n`, 새 버전을 올리면 올라간다). 파일 없는 글만 있으면 버전은 None."""
    a = mkdoc(db, world, by="pm", task="draw", title="a", files={"a.dwg": b"1"})
    assert chk(db, world["draw"])[world["draw"]]["latest_ver"] == "v1"
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.owner_key == str(a))).one()
        for n in (b"2", b"3"):
            gr.file_put(s, owner_kind="산출물", owner_key=a, file_name="a.dwg", data=n, file_seq=f.file_seq)
    out = chk(db, world["draw"])[world["draw"]]
    assert (out["latest_doc_seq"], out["latest_ver"], out["registered"]) == (a, "v3", True)
    b = mkdoc(db, world, by="pm", task="draw", title="b", files={"b.dwg": b"1"})  # 더 나중에 올라온 글이 최신이다
    assert chk(db, world["draw"])[world["draw"]]["latest_doc_seq"] == b
    only_empty = mkdoc(db, world, by="pm", task="free", kind="회의록", title="파일 없음")
    out = chk(db, world["free"])[world["free"]]
    assert (out["latest_doc_seq"], out["latest_ver"], out["registered"]) == (only_empty, None, False)


def test_7_9_representative_evaluation(db, world):
    """# 04 7.9: 대표 평가 = 필수 산출물 글들의 평가 중 가장 나쁜 값(부적합 > 보완필요 > 미평가 > 적합). 미등록이면 `파일없음`, 평가 대상이 아닌 종류면 `—`."""
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "파일없음"
    assert chk(db, world["key"])[world["key"]]["eval"] == "파일없음"
    # 평가 대상이 아닌 종류(착수 검토 보고서)는 `—`
    mkdoc(db, world, by="pm", task="key", title="GR1 심사 보고서", files={"r.pdf": b"x"})
    assert chk(db, world["key"])[world["key"]]["eval"] == "—"
    a = mkdoc(db, world, by="pm", task="draw", title="도면 1", files={"a.dwg": b"x"})
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "미평가"
    with db() as s:
        deliv.evaluate(s, doc_seq=a, eval_cd="적합", evaluator_user_seq=world["pm"])
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "적합"
    b = mkdoc(db, world, by="pm", task="draw", title="도면 2", files={"b.dwg": b"x"})
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "미평가"  # 적합 + 미평가 → 미평가
    with db() as s:
        deliv.evaluate(s, doc_seq=b, eval_cd="보완필요", evaluator_user_seq=world["pm"])
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "보완필요"
    c = mkdoc(db, world, by="pm", task="draw", title="도면 3", files={"c.dwg": b"x"})
    with db() as s:
        deliv.evaluate(s, doc_seq=c, eval_cd="부적합", evaluator_user_seq=world["pm"])
    assert chk(db, world["draw"])[world["draw"]]["eval"] == "부적합"


def test_9_2_readers_in_02_03_and_gate_get_the_same_answer(db, world):
    """# 04 9.2: 02(`wbsview.deliv_check`)·03(`wk.common.deliv_check`)·게이트(`gate_check._deliv`)가 읽는 키(`is_required`·`registered`·`kind_name`·`eval`·`doc_count`)가 이 처리에 있다.
    03의 승인 요청 검사(`check_request_rules`)는 미등록이면 막고 등록되면 푼다."""
    from pms.modules.gr import gate_check
    from pms.modules.pj import wbsview
    from pms.modules.wk import actual, common

    with db() as s:
        for read in (lambda: wbsview.deliv_check(s, [world["weld"]]), lambda: common.deliv_check(s, [world["weld"]]),
                     lambda: gate_check._deliv(s, [world["weld"]])):
            row = read()[world["weld"]]
            assert (row["is_required"], row["registered"], row["kind_name"], row["eval"]) == (True, False, "용접 기록", "파일없음")
        t = s.get(WbTask, world["weld"])
        msg = actual.check_request_rules(s, t, rate=40)
        assert msg and "필수 산출물이 등록되지 않아 승인요청할 수 없습니다" in msg
    mkdoc(db, world, by="dev", title="용접 기록", files={"w.pdf": b"x"})
    with db() as s:
        assert actual.check_request_rules(s, s.get(WbTask, world["weld"]), rate=40) is None
        row = wbsview.deliv_check(s, [world["weld"]])[world["weld"]]
        assert (row["registered"], row["doc_count"], row["eval"]) == (True, 1, "미평가")
        # 일반 작업은 지정 종류만 있어도 필수가 아니라 막지 않는다
        assert actual.check_request_rules(s, s.get(WbTask, world["draw"]), rate=40) is None


def test_7_9_gate_missing_reads_this_process(db, world):
    """# 04 7.9·7.2 조건 2: 게이트 판정의 필수 산출물 미등록(`deliv_missing`)이 이 처리를 읽는다. 작업의 파일이 등록되면 미등록에서 빠진다."""
    from pms.modules.gr import gate_review

    with db() as s:
        g = GrGate(pjt_seq=world["pjt"], stage_seq=1, gate_no=1, gate_code="GR1", gate_name="착수", status_cd=code("4001", "진행"), gate_task_seq=world["key"])
        s.add(g)
        s.flush()
        assert [m["task_seq"] for m in gate_review.deliv_missing(s, g)] == [world["key"]]  # 게이트 작업의 심사 보고서가 없다
        gate_missing = gate_review.deliv_missing(s, g)[0]
        assert gate_missing["kind_name"] == "착수 검토 보고서"
    mkdoc(db, world, by="pm", task="key", title="GR1 보고서", files={"r.pdf": b"x"})
    with db() as s:
        g = s.scalars(select(GrGate).where(GrGate.pjt_seq == world["pjt"])).one()
        assert gate_review.deliv_missing(s, g) == []


def test_4_6_demo_deliverable_table(db, world):
    """# 04 4.6 산출물 표: 착수 검토 보고서 v1 `—`, 승인도면 v3 `적합`, 용접 기록 미등록 `파일없음`(주요·필수 Y), NDE 보고서 v1 `미평가`(일반·필수 N),
    라이선서 설계 기준서 v1은 통제기술이라 지정 열람자만(제목만 보인다)."""
    with db() as s:
        from pms.modules.pj.models import WbTaskAssign

        nde = WbTask(task_key="00000000-0000-0000-0000-0000000000aa", pjt_seq=world["pjt"], sort_no=9, depth=2, disp_id=454, task_name="4.5.4 [2호기] 고압 모듈 비파괴검사(RT)",
                     task_type_cd=code("2004", "TASK"), deliv_kind_seq=kind_seq(s, "NDE 보고서"))
        approve = WbTask(task_key="00000000-0000-0000-0000-0000000000bb", pjt_seq=world["pjt"], sort_no=8, depth=2, disp_id=205, task_name="승인도면 작성·제출",
                         task_type_cd=code("2004", "TASK"), task_flag_cd=code("2005", "주요"), deliv_kind_seq=kind_seq(s, "승인도면"))
        s.add_all([nde, approve])
        s.flush()
        s.add_all([WbTaskAssign(task_seq=nde.task_seq, user_seq=world["dev"]), WbTaskAssign(task_seq=approve.task_seq, user_seq=world["dev2"])])
        nde_seq, approve_seq = nde.task_seq, approve.task_seq
    world.update(nde=nde_seq, approve=approve_seq)
    mkdoc(db, world, by="pm", task="key", title="GR1 착수 검토 심사 보고서", files={"gr1.pdf": b"x"})
    a = mkdoc(db, world, by="dev2", task="approve", title="HRSG 일반배치도 승인도면", files={"배치도.dwg": b"1"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.owner_key == str(a))).one()
        for n in (b"2", b"3"):
            gr.file_put(s, owner_kind="산출물", owner_key=a, file_name="배치도.dwg", data=n, file_seq=f.file_seq, user_seq=world["dev2"])
        deliv.evaluate(s, doc_seq=a, eval_cd="적합", evaluator_user_seq=world["pm"])
    mkdoc(db, world, by="dev", task="nde", title="2호기 고압 모듈 RT 보고서 (불합격 포함)", files={"rt.pdf": b"x"})
    lic = mkdoc(db, world, by="pm", task=None, title="라이선서 HRSG 설계 기준", files={"lic.pdf": b"x"}, kind="라이선서 설계 기준서")
    out = chk(db, world["key"], world["approve"], world["weld"], world["nde"])
    seen = {n: (out[t]["is_required"], out[t]["kind_name"], out[t]["latest_ver"], out[t]["eval"])
            for n, t in (("key", world["key"]), ("approve", world["approve"]), ("weld", world["weld"]), ("nde", world["nde"]))}
    assert seen == {"key": (True, "착수 검토 보고서", "v1", "—"), "approve": (True, "승인도면", "v3", "적합"), "weld": (True, "용접 기록", None, "파일없음"),
                    "nde": (False, "NDE 보고서", "v1", "미평가")}
    with db() as s:
        d = s.get(DvDoc, lic)
        assert (d.sec_grade, deliv.Viewer(s, world["dev"]).controlled_blocked(d)) == (code("1008", "통제기술"), True)  # 지정 열람자만
        assert deliv.Viewer(s, world["pm"]).controlled_blocked(d) is False


def test_7_9_no_pending_marker(db):
    """`deliv_required_check`는 본문이 있다(`@pending` 아님)."""
    assert not getattr(gr.deliv_required_check, "__pending__", False)
    assert not getattr(gr.deliv_evaluate, "__pending__", False)
    _ = pytest
