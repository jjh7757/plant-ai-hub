"""04 산출물 처리 (4.5절, 7.10·7.13절, 8.2·8.3절, 9.2절 `deliv_evaluate`, 알림 DV-01·DV-02, 내려받기 기록 정리, 검색, 04 seed 연결)."""

import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from pms.modules.gr import deliv
from pms.modules.gr import services as gr
from pms.modules.gr.models import DvAcl, DvComment, DvDoc, DvDownloadLog, DvFile, DvFileVer, DvKind, GrGate
from pms.modules.pj.models import WbTask
from pms.modules.sy.models import SyAuditLog
from pms.modules.sy.purge import purge_all
from pms.modules.sy.search import run_search
from pms.modules.sy.services import set_config

from .dvkit import kind_seq, mkdoc, store, world  # noqa: F401
from .grkit import items, recipients


def c(major, name):
    return code(major, name)


# ---------------------------------------------------------------- 등록 (4.5절, 7.10절, 8.3절)


def test_7_10_default_grade_is_higher_of_project_and_kind(db, world):
    """# 04 7.10·5.14: 등급 기본값 = 프로젝트 등급(사내)과 종류 기본 등급 중 높은 쪽. 종류의 기본 출처가 초깃값이다. 평가 대상 종류는 `미평가`로 시작한다(4.5절)."""
    with db() as s:
        d = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "승인도면"), title="일반배치도")
        assert (d.sec_grade, d.data_origin, d.eval_cd) == (c("1008", "대외비"), c("1009", "자사"), c("4031", "미평가"))
        m = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="착수 회의")
        assert (m.sec_grade, m.eval_cd) == (c("1008", "사내"), None)  # 평가 대상이 아닌 종류는 평가를 비운다
        assert d.created_by == world["pm"] and d.file_cnt == 0 and not d.is_deleted


def test_7_10_grade_cannot_go_below_default(db, world):
    """# 04 7.10: 등록자는 등급을 올릴 수는 있어도 내릴 수 없다(프로젝트·종류 기본 등급 아래는 422)."""
    with db() as s:
        with pytest.raises(Invalid) as e:
            deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "승인도면"), title="x", sec_grade="사내")
        assert e.value.errors[0].field == "sec_grade"
        up = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="올린 등급", sec_grade="통제기술")
        assert up.sec_grade == c("1008", "통제기술")


def test_7_10_licensor_origin_forces_controlled_grade(db, world):
    """# 04 7.10: 출처가 `라이선서 제공`이면 등급은 통제기술 아래로 둘 수 없다. 종류 `라이선서 설계 기준서`는 통제기술·라이선서 제공이 기본이다."""
    with db() as s:
        d = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "라이선서 설계 기준서"), title="기준")
        assert (d.sec_grade, d.data_origin) == (c("1008", "통제기술"), c("1009", "라이선서 제공"))
        with pytest.raises(Invalid):
            deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="x", data_origin="라이선서 제공")


def test_8_3_upload_row_conditions_by_role(db, world):
    """# 04 8.3: `DV_UPLOAD`(PM·PL·팀원·협력업체) + 팀원·협력업체는 담당 작업만. PMO·조회·프로젝트 밖의 사람은 올릴 수 없다. 담당 작업이 없는 공통 글은 PM만."""
    with db() as s:
        k = kind_seq(s, "용접 기록")
        assert deliv.create_doc(s, user_seq=world["dev"], pjt_seq=world["pjt"], kind_seq=k, title="내 작업", task_seq=world["weld"]).task_seq == world["weld"]
        assert deliv.create_doc(s, user_seq=world["par"], pjt_seq=world["pjt"], kind_seq=k, title="협력업체 담당", task_seq=world["weld"])
        for who, task in (("dev2", world["weld"]), ("dev", None), ("pmo", world["weld"]), ("view", world["weld"]), ("out", world["weld"]), ("range", world["weld"])):
            with pytest.raises(Forbidden):
                deliv.create_doc(s, user_seq=world[who], pjt_seq=world["pjt"], kind_seq=k, title="x", task_seq=task)
        assert deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title="공통", task_seq=None).task_seq is None
        assert deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title="남의 작업이라도 PM", task_seq=world["draw"])


def test_4_5_create_validation(db, world):
    """# 04 4.5·5.14: 제목 필수·200자, 종류 필수, 사용 중지된 종류·다른 프로젝트의 작업은 거절."""
    with db() as s:
        k = kind_seq(s, "회의록")
        for bad in ("", "  ", "가" * 201):
            with pytest.raises(Invalid):
                deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title=bad)
        with pytest.raises(Invalid):
            deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=None, title="x")
        with pytest.raises(Invalid):
            deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title="x", task_seq=world["other_task"])
        s.get(DvKind, k).is_used = False
        s.flush()
        with pytest.raises(Invalid):
            deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title="x")


def test_7_9_is_required_follows_task_and_designated_kind(db, world):
    """# 04 7.9: `dv_doc.is_required` = 작업이 주요·Key이고 글의 종류가 지정 종류와 같을 때(지정이 없으면 그 작업의 모든 글). 종류·작업이 바뀌면 다시 계산한다."""
    with db() as s:
        ok = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "용접 기록"), title="a", task_seq=world["weld"])
        other_kind = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="b", task_seq=world["weld"])
        any_kind = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="c", task_seq=world["free"])
        general = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "제작도면"), title="d", task_seq=world["draw"])
        common = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="e")
        assert [x.is_required for x in (ok, other_kind, any_kind, general, common)] == [True, False, True, False, False]
        t = s.get(WbTask, world["weld"])
        t.deliv_kind_seq = kind_seq(s, "NDE 보고서")  # 02가 지정 종류를 바꾸면
        assert deliv.recompute_required(s, task_seqs=[t.task_seq]) == 1
        assert (ok.is_required, other_kind.is_required) == (False, False)
        deliv.update_doc(s, user_seq=world["pm"], doc_seq=other_kind.doc_seq, values={"kind_seq": kind_seq(s, "NDE 보고서")})
        assert other_kind.is_required is True  # 글의 종류를 바꾸면 그 자리에서 다시 계산


# ---------------------------------------------------------------- 파일·버전 (5.14·5.15절, 7.13절)


def test_5_14_versions_stack_and_old_ones_stay(db, world):
    """# 04 5.14 규칙 1: 파일 하나를 올리면 v1, [새 버전]으로 올리면 v2·v3이 되고 이전 버전은 남는다. 글의 `file_cnt`·`last_ver_at`이 따라 바뀐다."""
    d = mkdoc(db, world, files={"용접.pdf": b"v1"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        r2 = deliv.add_file(s, user_seq=world["dev"], doc_seq=d, file_name="용접.pdf", data=b"v2", file_seq=f.file_seq, ver_memo="재작성")
        r3 = deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="용접.pdf", data=b"v3", file_seq=f.file_seq)
        assert (r2["ver_no"], r3["ver_no"]) == (2, 3) and f.cur_ver_no == 3
        vers = s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"]))).where(DvFileVer.file_seq == f.file_seq).order_by(DvFileVer.ver_no)).all()
        assert [(v.ver_no, v.ver_memo) for v in vers] == [(1, None), (2, "재작성"), (3, None)] and len({v.store_key for v in vers}) == 3
        assert gr.file_get(s, file_seq=f.file_seq, ver_no=1)["data"] == b"v1"  # 옛 버전도 내려받는다
        assert s.get(DvDoc, d).file_cnt == 1 and s.get(DvDoc, d).last_ver_at is not None


def test_5_14_same_name_asks_then_becomes_new_version(db, world):
    """# 04 5.14 규칙 1: 이름이 같은 파일을 새 행으로 올리면 "같은 이름의 파일이 있습니다. 새 버전으로 올릴까요?"(409 `same_name`). 다른 이름이면 새 파일(v1)."""
    d = mkdoc(db, world, files={"a.pdf": b"1"})
    with db() as s:
        with pytest.raises(Conflict) as e:
            deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="A.PDF", data=b"2")
        assert e.value.code == "same_name" and "같은 이름의 파일이 있습니다" in e.value.message
        assert deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="A.PDF", data=b"2", as_new_version=True)["ver_no"] == 2
        assert deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="b.pdf", data=b"3")["ver_no"] == 1
        assert s.get(DvDoc, d).file_cnt == 2


def test_4_5_new_version_resets_evaluation(db, world):
    """# 04 4.5·5.14 규칙 2: 새 버전이 올라오면 평가는 `미평가`로 돌아간다(평가자·의견·평가일을 비운다)."""
    d = mkdoc(db, world, task="draw", by="pm", files={"도면.dwg": b"1"})
    with db() as s:
        deliv.evaluate(s, doc_seq=d, eval_cd="적합", evaluator_user_seq=world["pm"], opinion="좋음")
        assert s.get(DvDoc, d).eval_cd == c("4031", "적합")
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        deliv.add_file(s, user_seq=world["dev2"], doc_seq=d, file_name="도면.dwg", data=b"2", file_seq=f.file_seq)
        x = s.get(DvDoc, d)
        assert (x.eval_cd, x.eval_opinion, x.eval_by, x.eval_at) == (c("4031", "미평가"), None, None, None)


def test_8_3_upload_files_needs_row_condition(db, world):
    """# 04 8.3: 새 버전·새 파일도 `DV_UPLOAD` 행 조건을 따른다. 담당이 아닌 팀원·PMO·조회는 올릴 수 없다."""
    d = mkdoc(db, world, files={"a.pdf": b"1"})
    with db() as s:
        for who in ("dev2", "pmo", "view", "out"):
            with pytest.raises(Forbidden):
                deliv.add_file(s, user_seq=world[who], doc_seq=d, file_name="b.pdf", data=b"x")
        assert deliv.add_file(s, user_seq=world["par"], doc_seq=d, file_name="b.pdf", data=b"x")["ver_no"] == 1  # 담당 협력업체


def test_7_13_upload_checks_extension_executable_and_size(db, world):
    """# 04 7.13: 확장자 목록(종류가 따로 정하면 그것)·실행 파일·크기를 올릴 때 검사한다."""
    d = mkdoc(db, world, files={"a.pdf": b"1"})
    with db() as s:
        for bad in ("a.exe", "run.bat", "x.ps1", "z.js", "noext"):
            with pytest.raises(Invalid):
                deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name=bad, data=b"x")
        s.get(DvKind, kind_seq(s, "용접 기록")).allow_ext = "pdf"  # 종류의 허용 확장자가 설정을 대신한다
        with pytest.raises(Invalid):
            deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="b.xlsx", data=b"x")
        set_config("dv.file_max_mb", 1, session=s)
        with pytest.raises(Invalid):
            deliv.add_file(s, user_seq=world["pm"], doc_seq=d, file_name="big.pdf", data=b"x" * (1024 * 1024 + 1))


def test_5_15_restore_copies_old_version_as_new(db, world):
    """# 04 5.15: [복원]은 고른 버전을 복사해 새 버전(v1을 복원하면 v4)으로 올린다. 기존 버전은 지우지 않고, 등록자·PM만 한다. 복원은 내려받기 기록을 남기지 않는다."""
    d = mkdoc(db, world, by="dev", files={"w.pdf": b"first"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        for n in (b"second", b"third"):
            deliv.add_file(s, user_seq=world["dev"], doc_seq=d, file_name="w.pdf", data=n, file_seq=f.file_seq)
        for who in ("dev2", "par", "pmo"):
            with pytest.raises(Forbidden):
                deliv.restore_version(s, user_seq=world[who], file_seq=f.file_seq, ver_no=1)
        r = deliv.restore_version(s, user_seq=world["dev"], file_seq=f.file_seq, ver_no=1)  # 등록자
        assert r["ver_no"] == 4 and f.cur_ver_no == 4
        new = s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"]))).where(DvFileVer.file_seq == f.file_seq, DvFileVer.ver_no == 4)).one()
        assert (new.restored_from_ver, new.ver_memo) == (1, "v1 복원") and gr.file_get(s, file_seq=f.file_seq)["data"] == b"first"
        assert s.scalars(select(DvDownloadLog)).all() and len(s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"]))).where(DvFileVer.file_seq == f.file_seq)).all()) == 4
        n_log = len(s.scalars(select(DvDownloadLog)).all())
        assert deliv.restore_version(s, user_seq=world["pm"], file_seq=f.file_seq, ver_no=2)["ver_no"] == 5  # PM
        assert len(s.scalars(select(DvDownloadLog)).all()) == n_log
        with pytest.raises(NotFound):
            deliv.restore_version(s, user_seq=world["pm"], file_seq=f.file_seq, ver_no=99)
        audit = s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == c("1014", "산출물복원"))).all()
        assert len(audit) == 2


def test_7_13_restore_checks_hash(db, world, store):
    """# 04 7.13: 복원할 본문도 저장된 SHA-256과 대조한다. 틀리면 복원하지 않는다."""
    d = mkdoc(db, world, files={"w.pdf": b"first"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        ver = s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"])))).first()
        (store / ver.store_key).write_bytes(b"tampered")
        with pytest.raises(Conflict) as e:
            deliv.restore_version(s, user_seq=world["pm"], file_seq=f.file_seq, ver_no=1)
        assert e.value.code == "integrity_failed" and f.cur_ver_no == 1
    _ = d


def test_4_5_remove_file_rules(db, world):
    """# 04 4.5·8.3: 파일은 올린 사람·글 등록자·PM이 지운다(`is_deleted`만). 실적이 승인된 작업의 파일은 지울 수 없다. `own_only`(04-18)는 올린 사람만."""
    d = mkdoc(db, world, by="dev", files={"a.pdf": b"1", "b.pdf": b"2", "c.pdf": b"3"})
    with db() as s:
        a, b, cc = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"]).order_by(DvFile.file_seq)).all()
        with pytest.raises(Forbidden):
            deliv.remove_file(s, user_seq=world["par"], file_seq=a.file_seq)  # 올린 사람도 등록자도 PM도 아니다
        deliv.remove_file(s, user_seq=world["dev"], file_seq=a.file_seq)  # 올린 사람
        deliv.remove_file(s, user_seq=world["pm"], file_seq=b.file_seq)  # PM
        with pytest.raises(Forbidden):
            deliv.remove_file(s, user_seq=world["pm"], file_seq=cc.file_seq, own_only=True)  # 04-18은 내가 올린 파일만
        s.get(WbTask, world["weld"]).act_src_req_seq = 7  # 실적이 승인되었다
        with pytest.raises(Conflict):
            deliv.remove_file(s, user_seq=world["dev"], file_seq=cc.file_seq)
        assert s.get(DvDoc, d).file_cnt == 1 and a.is_deleted and b.is_deleted and not cc.is_deleted


def test_4_5_delete_doc_rules(db, world):
    """# 04 4.5·8.3: 글은 등록자·PM이 지운다(`is_deleted`만). 실적이 승인된 작업에 걸린 글은 지울 수 없고(409) 파일 새 버전만 올린다."""
    d = mkdoc(db, world, by="dev", files={"a.pdf": b"1"})
    e = mkdoc(db, world, by="pm", task="draw", title="도면")
    with db() as s:
        with pytest.raises(Forbidden):
            deliv.delete_doc(s, user_seq=world["dev2"], doc_seq=d)
        s.get(WbTask, world["weld"]).act_src_req_seq = 5
        with pytest.raises(Conflict):
            deliv.delete_doc(s, user_seq=world["dev"], doc_seq=d)
        with pytest.raises(Conflict):
            deliv.delete_doc(s, user_seq=world["pm"], doc_seq=d)
        deliv.add_file(s, user_seq=world["dev"], doc_seq=d, file_name="b.pdf", data=b"2")  # 새 파일·새 버전은 된다
        deliv.delete_doc(s, user_seq=world["pm"], doc_seq=e)
        assert s.get(DvDoc, e).is_deleted
        with pytest.raises(NotFound):
            deliv.delete_doc(s, user_seq=world["pm"], doc_seq=e)
        assert s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == c("1014", "산출물삭제"))).all()


def test_4_5_gate_report_locked_in_review(db, world):
    """# 04 4.5: 게이트 심사 보고서 글은 `심사중`에 새 파일·새 버전도, 삭제도 막힌다(409). 심사가 끝나면 풀린다."""
    with db() as s:
        k = kind_seq(s, "게이트 심사 보고서")
        g = GrGate(pjt_seq=world["pjt"], stage_seq=1, gate_no=1, gate_code="GR1", gate_name="착수", status_cd=c("4001", "진행"), in_review=True, cur_review_no=1,
                   gate_task_seq=world["key"])
        s.add(g)
        s.flush()
        d = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=k, title="보고서", task_seq=world["key"])
        d.gate_seq = g.gate_seq
        s.flush()
        with pytest.raises(Conflict):
            deliv.add_file(s, user_seq=world["pm"], doc_seq=d.doc_seq, file_name="r.pdf", data=b"x")
        with pytest.raises(Conflict):
            deliv.delete_doc(s, user_seq=world["pm"], doc_seq=d.doc_seq)
        with pytest.raises(Conflict):
            deliv.update_doc(s, user_seq=world["pm"], doc_seq=d.doc_seq, values={"kind_seq": kind_seq(s, "회의록")})
        g.in_review = False
        assert deliv.add_file(s, user_seq=world["pm"], doc_seq=d.doc_seq, file_name="r.pdf", data=b"x")["ver_no"] == 1


# ---------------------------------------------------------------- 수정·등급·열람 지정 (7.10절, 5.14 규칙 5)


def test_7_10_update_grade_only_up_and_files_follow(db, world):
    """# 04 7.10: 저장된 등급보다 낮게 바꿀 수 없다. 오르면 첨부 파일의 등급도 같이 오르고 감사 기록(산출물등급변경)이 남는다. 글의 수정은 등록자·PM만."""
    d = mkdoc(db, world, by="dev", files={"a.pdf": b"1"})
    with db() as s:
        with pytest.raises(Forbidden):
            deliv.update_doc(s, user_seq=world["dev2"], doc_seq=d, values={"title": "남이 고침"})
        with pytest.raises(Invalid):
            deliv.update_doc(s, user_seq=world["dev"], doc_seq=d, values={"sec_grade": "공개"})
        assert deliv.update_doc(s, user_seq=world["dev"], doc_seq=d, values={"sec_grade": "대외비", "title": "새 제목"}) == ["title", "sec_grade"]
        assert s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first().sec_grade == c("1008", "대외비") and s.get(DvDoc, d).title == "새 제목"
        assert deliv.update_doc(s, user_seq=world["dev"], doc_seq=d, values={"sec_grade": "대외비"}) == []
        row = s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == c("1014", "산출물등급변경"))).one()
        assert row.pjt_seq == world["pjt"] and "대외비" in row.after_val


def test_5_14_raising_to_controlled_resets_acl(db, world):
    """# 04 5.14 규칙 5: 등급을 `통제기술`로 올리면 열람 지정이 등록자와 PM만으로 시작한다(기존 지정은 지운다)."""
    d = mkdoc(db, world, by="dev")
    with db() as s:
        with pytest.raises(Conflict):
            deliv.set_acl(s, user_seq=world["dev"], doc_seq=d, add=[world["dev2"]])  # 통제기술이 아니면 열람 지정이 없다
        s.add(DvAcl(doc_seq=d, user_seq=world["dev2"]))
        s.flush()
        deliv.update_doc(s, user_seq=world["dev"], doc_seq=d, values={"sec_grade": "통제기술"})
        assert s.scalars(select(DvAcl).where(DvAcl.doc_seq == d)).all() == []
        assert [(r["user_seq"], r["is_fixed"]) for r in deliv.acl_rows(s, s.get(DvDoc, d))] == [(world["dev"], True), (world["pm"], True)]


def test_8_2_acl_set_only_by_owner_or_pm_and_audited(db, world):
    """# 04 8.2·8.3: 통제기술 열람 지정은 등록자·PM만 바꾼다. 등록자·PM은 늘 포함이라 행을 두지 않는다. 지정·해제는 감사 기록(산출물열람지정)에 남는다."""
    d = mkdoc(db, world, by="dev", sec_grade="통제기술")
    with db() as s:
        with pytest.raises(Forbidden):
            deliv.set_acl(s, user_seq=world["dev2"], doc_seq=d, add=[world["dev2"]])
        res = deliv.set_acl(s, user_seq=world["dev"], doc_seq=d, add=[world["dev2"], world["pm"], world["dev"], world["dev2"]])
        assert res["added"] == [world["dev2"]]  # PM·등록자는 이미 포함, 중복은 한 번
        assert deliv.set_acl(s, user_seq=world["pm"], doc_seq=d, remove=[world["dev2"], 424242])["removed"] == [world["dev2"]]
        assert [r["event_cd"] for r in map(lambda a: a.__dict__, s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == c("1014", "산출물열람지정"))))] \
            == [c("1014", "산출물열람지정")] * 2


# ---------------------------------------------------------------- 열기·내려받기 (7.13절, 8.2절)


def test_8_2_controlled_doc_open_by_acl_owner_pm_only(db, world):
    """# 04 8.2: 통제기술 산출물의 파일은 열람 지정자·등록자·PM만 연다. 프로젝트 역할이 있어도 지정되지 않은 팀원은 못 연다(`can` DV_OPEN은 통과해도)."""
    d = mkdoc(db, world, by="dev", sec_grade="통제기술", files={"기준.pdf": b"secret"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        with pytest.raises(Forbidden):
            gr.file_get(s, file_seq=f.file_seq, user_seq=world["dev2"])
        deliv.set_acl(s, user_seq=world["dev"], doc_seq=d, add=[world["dev2"]])
        for who in ("dev2", "dev", "pm"):
            assert gr.file_get(s, file_seq=f.file_seq, user_seq=world[who])["data"] == b"secret"
        v = deliv.Viewer(s, world["par"])
        assert v.controlled_blocked(s.get(DvDoc, d)) and v.locked(s.get(DvDoc, d))


def test_8_2_range_reader_cannot_open_files(db, world):
    """# 04 8.2: 역할 없이 조회범위로 들어온 사람(PMO 그룹·프로젝트 밖)은 목록만 보고 파일은 못 연다(01 `can(…, DV_OPEN)` 거짓). 조회 역할은 연다."""
    d = mkdoc(db, world, files={"a.pdf": b"x"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        for who in ("range", "out"):
            with pytest.raises(Forbidden):
                gr.file_get(s, file_seq=f.file_seq, user_seq=world[who])
            assert deliv.Viewer(s, world[who]).locked(s.get(DvDoc, d))
        assert gr.file_get(s, file_seq=f.file_seq, user_seq=world["view"])["data"] == b"x"  # 조회 역할(DV_OPEN ○)


def test_8_2_partner_opens_own_tasks_only_and_secret_is_view_only(db, world):
    """# 04 8.2: 협력업체는 자기 담당 작업의 산출물만 열고, 대외비 이상은 열람(`PREVIEW`)만 한다(내려받지 못한다)."""
    own = mkdoc(db, world, by="pm", files={"own.pdf": b"o"})  # 담당 작업(weld)의 사내 글
    secret = mkdoc(db, world, by="pm", title="대외비", sec_grade="대외비", files={"sec.pdf": b"s"})
    mine = mkdoc(db, world, by="pm", task="draw", title="남의 작업", files={"d.pdf": b"d"})  # 협력업체 담당이 아니다
    with db() as s:
        fs = {r.owner_key: r for r in s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"]))}
        par = world["par"]
        assert gr.file_get(s, file_seq=fs[str(own)].file_seq, user_seq=par)["data"] == b"o"
        with pytest.raises(Forbidden):
            gr.file_get(s, file_seq=fs[str(secret)].file_seq, user_seq=par)
        assert gr.file_get(s, file_seq=fs[str(secret)].file_seq, user_seq=par, via="PREVIEW")["data"] == b"s"
        with pytest.raises(Forbidden):
            gr.file_get(s, file_seq=fs[str(mine)].file_seq, user_seq=par, via="PREVIEW")
        v = deliv.Viewer(s, par)
        assert v.can_download(s.get(DvDoc, own)) and not v.can_download(s.get(DvDoc, secret)) and v.locked(s.get(DvDoc, mine))


def test_7_13_download_log_records_and_non_deliverable_attachments_are_unchanged(db, world):
    """# 04 7.13: 산출물의 모든 내려받기·열람은 기록(`dv_download_log`: 사람·버전·방식·등급)을 남긴다. 이슈 등 다른 첨부는 `DV_OPEN`을 걸지 않는다(그 화면이 판정)."""
    d = mkdoc(db, world, files={"a.pdf": b"x"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        deliv.download(s, user_seq=world["dev"], file_seq=f.file_seq)
        deliv.download(s, user_seq=world["view"], file_seq=f.file_seq, via="PREVIEW")
        logs = s.scalars(select(DvDownloadLog).order_by(DvDownloadLog.log_seq)).all()
        assert [(x.user_seq, x.via, x.pjt_seq) for x in logs] == [(world["dev"], "SINGLE", world["pjt"]), (world["view"], "PREVIEW", world["pjt"])]
        assert logs[0].sec_grade == c("1008", "사내")
        with pytest.raises(Invalid):
            deliv.download(s, user_seq=world["dev"], file_seq=f.file_seq, via="ZIP")
        issue_file = gr.file_put(s, owner_kind="이슈", owner_key=1, pjt_seq=world["pjt"], file_name="i.pdf", data=b"i", user_seq=world["pm"])
        assert gr.file_get(s, file_seq=issue_file["file_seq"], user_seq=world["range"])["data"] == b"i"  # 산출물이 아니라 DV_OPEN을 걸지 않는다
    _ = d


def test_5_12_bulk_download_zip_skips_controlled_and_logs_each(db, world):
    """# 04 5.12: [일괄 다운로드]는 고른 글의 파일 최신 버전을 압축 한 개로. 통제기술 글은 빼고, 대외비 이상이 있으면 사유가 필요하며, 파일마다 `BULK` 기록(사유 포함)을 남긴다."""
    a = mkdoc(db, world, by="pm", title="사내", files={"a.pdf": b"A1"})
    b = mkdoc(db, world, by="pm", task="draw", title="대외비", sec_grade="대외비", files={"b.pdf": b"B1", "c.pdf": b"C1"})
    t = mkdoc(db, world, by="pm", task="free", title="통제", sec_grade="통제기술", files={"t.pdf": b"T1"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"]).where(DvFile.owner_key == str(a))).one()
        deliv.add_file(s, user_seq=world["pm"], doc_seq=a, file_name="a.pdf", data=b"A2", file_seq=f.file_seq)  # 최신 버전은 v2
        with pytest.raises(Conflict) as e:
            deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a, b])
        assert e.value.code == "reason_required"
        assert s.scalars(select(DvDownloadLog).where(DvDownloadLog.via == "BULK")).all() == []  # 막힌 요청은 기록하지 않는다
        res = deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a, b, t], reason="감사 자료 제출")
        assert (res["file_count"], res["skipped_controlled"]) == (3, 1)
        z = zipfile.ZipFile(io.BytesIO(res["data"]))
        assert {z.read(n) for n in z.namelist()} == {b"A2", b"B1", b"C1"}
        logs = s.scalars(select(DvDownloadLog).where(DvDownloadLog.via == "BULK")).all()
        assert len(logs) == 3 and {x.reason for x in logs} == {"감사 자료 제출"} and all(x.user_seq == world["pm"] for x in logs)
        # 사유 없이도 사내 글만이면 된다
        assert deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a])["file_count"] == 1
        with pytest.raises(Invalid):
            deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[t])  # 통제기술뿐이면 받을 파일이 없다
        with pytest.raises(Invalid):
            deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[])
        with pytest.raises(Forbidden):
            deliv.bulk_download(s, user_seq=world["range"], doc_seqs=[a])  # DV_OPEN이 없다


def test_5_12_bulk_limits_by_count_and_size(db, world):
    """# 04 3.2·5.12: 일괄 다운로드는 설정 `dv.bulk_max_cnt`(건수)·`dv.bulk_max_gb`(합계 크기)를 넘으면 막는다."""
    a = mkdoc(db, world, by="pm", files={"a.pdf": b"1", "b.pdf": b"2", "c.pdf": b"3"})
    with db() as s:
        set_config("dv.bulk_max_cnt", 2, session=s)
        with pytest.raises(Conflict) as e:
            deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a])
        assert e.value.code == "bulk_limit"
        set_config("dv.bulk_max_cnt", 3, session=s)
        assert deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a])["file_count"] == 3
        v = s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"])))).first()
        v.size_bytes = 3 * 1024**3  # 합계 3GB로 보이게(설정 기본 2GB)
        with pytest.raises(Conflict):
            deliv.bulk_download(s, user_seq=world["pm"], doc_seqs=[a])


# ---------------------------------------------------------------- 평가 (4.5절, 8.3절, 알림 DV-02)


def test_4_5_evaluate_rules_and_roles(db, world):
    """# 04 4.5·8.3·9.2: 평가는 평가 대상 종류만, PM·PMO·점검자·그 작업의 승인자가 한다. 값은 적합·보완필요·부적합(미평가로는 못 저장). 평가자·의견·평가일을 남긴다."""
    d = mkdoc(db, world, task="draw", by="dev2", files={"d.dwg": b"x"})  # 제작도면은 평가 대상
    m = mkdoc(db, world, task=None, by="pm", kind="회의록", title="회의")  # 평가 대상이 아니다
    with db() as s:
        for who in ("dev", "dev2", "par", "view", "out"):
            with pytest.raises(Forbidden):
                deliv.evaluate(s, doc_seq=d, eval_cd="적합", evaluator_user_seq=world[who])
        with pytest.raises(Invalid):
            deliv.evaluate(s, doc_seq=m, eval_cd="적합", evaluator_user_seq=world["pm"])
        for bad in ("미평가", "없는값"):
            with pytest.raises(Invalid):
                deliv.evaluate(s, doc_seq=d, eval_cd=bad, evaluator_user_seq=world["pm"])
        with pytest.raises(NotFound):
            deliv.evaluate(s, doc_seq=424242, eval_cd="적합", evaluator_user_seq=world["pm"])
        r = deliv.evaluate(s, doc_seq=d, eval_cd="적합", evaluator_user_seq=world["pmo"], opinion=" 승인 ")
        x = s.get(DvDoc, d)
        assert r == {"doc_seq": d, "eval_cd": c("4031", "적합"), "saved": True, "notified": 0}
        assert (x.eval_by, x.eval_opinion, x.eval_at is not None) == (world["pmo"], "승인", True)
        s.get(WbTask, world["draw"]).approver_user_seq = world["dev"]  # 그 작업의 승인자도 평가한다
        assert gr.deliv_evaluate(s, doc_seq=d, eval_cd="보완필요", evaluator_user_seq=world["dev"], opinion="치수 확인")["saved"]


def test_4_5_evaluate_notifies_registrant_dv02(db, world):
    """# 04 5.14 규칙 3·7.12: 평가를 `보완필요`·`부적합`으로 저장하면 등록자에게 알림 DV-02(적합은 없다)."""
    d = mkdoc(db, world, task="draw", by="dev2", title="4호기 덕트 지지대 제작도면", files={"d.dwg": b"x"})
    with db() as s:
        deliv.evaluate(s, doc_seq=d, eval_cd="적합", evaluator_user_seq=world["pm"])
        assert items(s, "DV-02") == []
        r = deliv.evaluate(s, doc_seq=d, eval_cd="부적합", evaluator_user_seq=world["pm"], opinion="두께 부족")
        assert r["notified"] == 1 and recipients(s, "DV-02", world["pjt"]) == [world["dev2"]]
        it = items(s, "DV-02")[0]
        assert "4호기 덕트 지지대 제작도면" in it.message and "부적합" in it.message and "두께 부족" in it.message
        assert (it.ref_table, it.ref_seq) == ("dv_doc", d)
        deliv.evaluate(s, doc_seq=d, eval_cd="보완필요", evaluator_user_seq=world["pm"])
        assert len(items(s, "DV-02")) == 2  # 평가 시각이 달라 별개 알림


# ---------------------------------------------------------------- 댓글 알림 DV-01 (5.14 규칙 4)


def test_5_14_comment_notifies_registrant_dv01_not_self(db, world):
    """# 04 5.14 규칙 4·7.12: 댓글을 달면 등록자에게 알림 DV-01. 본인 댓글은 뺀다. 지운 산출물에는 댓글을 달 수 없다."""
    d = mkdoc(db, world, by="dev", title="용접 기록")
    with db() as s:
        gr.comment_add(s, owner_kind="DVDOC", owner_key=d, pjt_seq=None, body="확인 바랍니다", user_seq=world["pm"])
        gr.comment_add(s, owner_kind="DVDOC", owner_key=d, pjt_seq=None, body="네", user_seq=world["dev"])  # 등록자 본인
        assert recipients(s, "DV-01", world["pjt"]) == [world["dev"]]
        it = items(s, "DV-01")[0]
        assert "용접 기록" in it.message and (it.ref_table, it.ref_seq) == ("dv_doc", d)
        assert [r["body"] for r in gr.comment_list(s, owner_kind="DVDOC", owner_key=d)] == ["확인 바랍니다", "네"]
        s.get(DvDoc, d).is_deleted = True
        with pytest.raises(NotFound):
            gr.comment_add(s, owner_kind="DVDOC", owner_key=d, pjt_seq=None, body="x", user_seq=world["pm"])
        assert len(s.scalars(select(DvComment)).all()) == 2


# ---------------------------------------------------------------- 내려받기 기록 정리 (7.13절)


def test_7_13_download_log_is_purged_after_configured_years(db, world):
    """# 04 7.13·3.2: `dv_download_log`는 01의 `purge`에 등록되어 설정 `dv.download_log_years`(기본 5년)가 지난 행만 지운다(설정은 년이고 01은 일로 읽으므로 년으로 다시 건다)."""
    d = mkdoc(db, world, files={"a.pdf": b"x"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.pjt_seq == world["pjt"])).first()
        ver = s.scalars(select(DvFileVer).where(DvFileVer.file_seq.in_(select(DvFile.file_seq).where(DvFile.pjt_seq == world["pjt"])))).first()
        now = clock.now()
        for age in (365 * 6, 365 * 5 + 2, 365 * 4, 10):
            s.add(DvDownloadLog(file_ver_seq=ver.file_ver_seq, pjt_seq=world["pjt"], user_seq=world["pm"], down_at=now - timedelta(days=age), via="SINGLE",
                                sec_grade=f.sec_grade))
        s.flush()
        out = purge_all(s, now)
        assert out["dv_download_log"] == 2
        assert sorted((now - x.down_at).days for x in s.scalars(select(DvDownloadLog))) == [10, 365 * 4]
        set_config("dv.download_log_years", 1, session=s)
        assert purge_all(s, now)["dv_download_log"] == 1  # 1년 설정이면 4년 된 행도 지운다
    _ = d


# ---------------------------------------------------------------- 검색 (9.2절)


def test_9_2_search_provider_respects_visible_rows(db, world):
    """# 04 9.2·8.2: 통합 검색 `산출물`은 볼 수 있는 프로젝트의 글만(제목·종류 이름), 통제기술은 열람 지정자·등록자·PM에게만. 04-15 링크."""
    a = mkdoc(db, world, by="pm", title="일반배치도 승인도면", task="draw", kind="승인도면")
    sec = mkdoc(db, world, by="pm", title="라이선서 배치 기준", task=None, kind="라이선서 설계 기준서")
    with db() as s:
        o = deliv.create_doc(s, user_seq=world["pm2"], pjt_seq=world["other"], kind_seq=kind_seq(s, "승인도면"), title="남의 승인도면")
        deliv.set_acl(s, user_seq=world["pm"], doc_seq=sec, add=[world["dev2"]])
        hit = run_search(s, world["dev"], "승인도면", kind="산출물")["산출물"]
        assert [(h["title"], h["status"], h["link"]) for h in hit] == [("일반배치도 승인도면", "승인도면", {"program_id": "04-15", "key": {"doc_seq": a}})]
        assert run_search(s, world["dev"], "라이선서")["산출물"] == []  # 통제기술은 지정되지 않은 팀원에게 안 나온다
        assert [h["title"] for h in run_search(s, world["dev2"], "라이선서")["산출물"]] == ["라이선서 배치 기준"]
        assert [h["title"] for h in run_search(s, world["pm"], "라이선서")["산출물"]] == ["라이선서 배치 기준"]
        assert run_search(s, world["out"], "승인도면")["산출물"] == []  # 프로젝트 밖의 사람
        assert [h["title"] for h in run_search(s, world["pm2"], "승인도면")["산출물"]] == ["남의 승인도면"]
        s.get(DvDoc, a).is_deleted = True
        assert run_search(s, world["dev"], "일반배치도")["산출물"] == []
    _ = o


# ---------------------------------------------------------------- seed 연결 (3.6절)


def test_3_6_seed_links_template_tasks_to_kinds(db):
    """# 04 3.6: 04 seed가 산출물 종류를 넣은 직후 02 표준 템플릿 작업의 지정 산출물 종류를 이름으로 이었다(`link_template_deliv_kinds`)."""
    from pms.modules.pj.models import WbTemplateTask
    from pms.modules.pj.seed.s240_template import DELIV_BY_TASK_NAME

    with db() as s:
        kinds = {k.kind_name: k.kind_seq for k in s.scalars(select(DvKind))}
        assert set(DELIV_BY_TASK_NAME.values()) <= set(kinds)  # 템플릿이 쓰는 이름은 모두 04 종류에 있다
        linked = s.scalars(select(WbTemplateTask).where(WbTemplateTask.deliv_kind_seq.is_not(None))).all()
        assert linked and all(t.deliv_kind_seq == kinds[DELIV_BY_TASK_NAME[t.task_name]] for t in linked)
        assert {t.task_name for t in linked} == set(DELIV_BY_TASK_NAME)
        from pms.modules.gr.seed.s420_dv_kind import link_template

        assert link_template(s) == 0  # 멱등


def test_8_4_audit_codes_exist_for_deliverable_events(db):
    """# 04 8.4: 산출물 등급 변경·열람 지정·삭제·복원은 01 감사 기록(1014)에 남긴다. 04 seed가 이벤트 이름을 더했다."""
    for name in ("산출물등급변경", "산출물열람지정", "산출물삭제", "산출물복원"):
        assert c("1014", name)
