"""05 7.8 판독 자격 판정 `inspector_qualified`, 5.24 검사원 자격, 5.26 외부 입회자(`cert_services`)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound

from mes.modules.qi import cert_services as cs
from mes.modules.qi.models import QiInspectorCert, QiWitness
from mes.modules.sy.models import SyEnv

from .helpers import cert_row, item_seq, make_attach, make_cert, make_cust

pytestmark = pytest.mark.usefixtures("d0118")

D = date(2027, 1, 18)


def _worker(make_worker, no="TW01", **kw):
    return make_worker(no, **kw)


def _q(db, w, method="RT", d=D, **kw):
    with db() as s:
        return cs.inspector_qualified(w, method, d, session=s, **kw)


# ---------------------------------------------------------------- 7.8 판정


def test_qualified_ok_returns_design_keys(db, make_worker):  # 7.8: {ok, cert_seq, level, cert_no, valid_to, eye_next_date, message}
    w = _worker(make_worker)
    with db() as s:
        c = make_cert(s, w, "RT", "Level II", no="TC-OK")
    r = _q(db, w)
    assert set(r) == {"ok", "cert_seq", "level", "cert_no", "valid_to", "eye_next_date", "message"}
    assert r["ok"] is True and r["message"] == "" and r["cert_seq"] == c.cert_seq and r["cert_no"] == "TC-OK"
    assert r["valid_to"] == date(2028, 12, 31) and r["eye_next_date"] == date(2027, 12, 1)  # 검사일 + 12개월
    with db() as s:
        assert code_name(r["level"], session=s) == "Level II"


def test_not_active_worker(db, make_worker):  # 7.8 1: 재직·계약기간 아님
    w = _worker(make_worker, "TW02", work_status="퇴직")
    with db() as s:
        make_cert(s, w)
    assert _q(db, w)["message"] == "재직·계약기간 아님" and _q(db, w)["ok"] is False
    w2 = _worker(make_worker, "TW03", contract_to=date(2027, 1, 10))
    with db() as s:
        make_cert(s, w2)
    assert _q(db, w2)["message"] == "재직·계약기간 아님"  # 계약이 끝났다
    assert _q(db, w2, d=date(2027, 1, 10))["ok"] is True
    assert _q(db, 999999)["message"] == "재직·계약기간 아님"


def test_no_cert_or_expired(db, make_worker):  # 7.8 2: 그 방법의 자격 행 중 유효 기간 안
    w = _worker(make_worker, "TW04")
    assert _q(db, w)["message"] == "RT 자격 없음 또는 만료"
    with db() as s:
        make_cert(s, w, "UT", "Level III")
        make_cert(s, w, "MT", "Level II", frm=date(2025, 1, 1), to=date(2026, 12, 31), eye=date(2026, 6, 1))
    assert _q(db, w)["message"] == "RT 자격 없음 또는 만료"  # 다른 방법의 자격은 소용없다
    assert _q(db, w, "MT")["message"] == "MT 자격 없음 또는 만료"  # 유효 끝이 지났다
    assert _q(db, w, "UT")["ok"] is True
    assert _q(db, w, "UT", d=date(2025, 1, 1))["message"] == "UT 자격 없음 또는 만료"  # 유효 시작 전


def test_stopped_cert_is_not_counted(db, make_worker):  # 7.8 2: 상태가 정지가 아닌 것
    w = _worker(make_worker, "TW05")
    with db() as s:
        c = make_cert(s, w)
        cs.cert_stop(c.cert_seq, "정기 심사 보류", session=s)
    assert _q(db, w)["message"] == "RT 자격 없음 또는 만료"
    with db() as s:
        cs.cert_resume(s.scalars(select(QiInspectorCert).where(QiInspectorCert.worker_seq == w)).one().cert_seq, session=s)
    assert _q(db, w)["ok"] is True


def test_level_too_low_and_setting(db, make_worker):  # 7.8 3: 레벨 ≥ qi.reader_level_min(기본 Level II), level_min 인자로 바꿀 수 있다
    w = _worker(make_worker, "TW06")
    with db() as s:
        make_cert(s, w, "RT", "Level I")
    r = _q(db, w)
    assert r["ok"] is False and r["message"] == "판독 레벨 부족(Level I)" and r["cert_no"] == "TC-RT-I"
    assert _q(db, w, level_min="Level I")["ok"] is True
    assert _q(db, w, level_min=1)["ok"] is True
    with db() as s:
        assert cs.inspector_qualified(w, "RT", D, level_min=code("5523", "Level III", session=s), session=s)["message"] == "판독 레벨 부족(Level I)"
        e = s.scalars(select(SyEnv).where(SyEnv.env_key == "qi.reader_level_min")).one()
        e.env_value = code("5523", "Level I", session=s)  # 설정을 낮추면 Level I도 통과
    assert _q(db, w)["ok"] is True


def test_eye_exam_expired(db, make_worker):  # 7.8 4: d ≤ eye_next_date (끝 날짜 포함)
    w = _worker(make_worker, "TW07")
    with db() as s:
        make_cert(s, w, "RT", "Level II", eye=date(2026, 1, 18))  # 다음 검사일 2027-01-18
    assert _q(db, w, d=date(2027, 1, 18))["ok"] is True
    r = _q(db, w, d=date(2027, 1, 19))
    assert r["ok"] is False and r["message"] == "근거리 시력 검사 만료" and r["eye_next_date"] == date(2027, 1, 18)


def test_highest_valid_level_wins(db, make_worker):  # 5.24 규칙 ③: 그날 유효한 가장 높은 레벨을 본다
    w = _worker(make_worker, "TW08")
    with db() as s:
        make_cert(s, w, "RT", "Level I", frm=date(2026, 1, 1), to=date(2028, 12, 31))
        make_cert(s, w, "RT", "Level III", frm=date(2027, 6, 1), to=date(2028, 12, 31), eye=date(2027, 1, 1), no="TC-RT-3")
    r = _q(db, w, d=D)  # 아직 Level III가 시작하기 전
    assert r["ok"] is False and r["cert_no"] == "TC-RT-I"
    r = _q(db, w, d=date(2027, 6, 2))
    assert r["ok"] is True and r["cert_no"] == "TC-RT-3"


def test_method_argument_forms(db, make_worker):  # 방법은 검사항목 키(int)·검사항목 코드(str)·방법 글자(str) 모두
    w = _worker(make_worker, "TW09")
    with db() as s:
        make_cert(s, w, "RT", "Level II")
        seq = item_seq(s, "RT")
        assert cs.inspector_qualified(w, seq, D, session=s)["ok"] is True
        assert cs.inspector_qualified(w, "RT", D, session=s)["ok"] is True
        assert cs.inspector_qualified(w, item_seq(s, "VT"), D, session=s)["message"] == "VT 자격 없음 또는 만료"
        assert cs.inspector_qualified(w, "XX", D, session=s)["message"] == "XX 자격 없음 또는 만료"
        assert cs.inspector_qualified(w, 987654, D, session=s)["ok"] is False


def test_default_date_is_today(db, make_worker):
    w = _worker(make_worker, "TW10")
    with db() as s:
        make_cert(s, w)
        assert cs.inspector_qualified(w, "RT", session=s)["ok"] is True  # d를 주지 않으면 오늘(고정 시계 2027-01-18)


# ---------------------------------------------------------------- 5.24 자격 등록


def test_state_from_min_of_valid_to_and_eye(db, make_worker):  # 7.8 끝: 만료일 = min(유효 끝, 다음 시력 검사일), 임박 = 30일 이내
    w = _worker(make_worker, "TW11")
    with db() as s:
        a = make_cert(s, w, "RT", "Level II", to=date(2028, 12, 31), eye=date(2026, 12, 1))  # 만료일 2027-12-01 → 유효
        b = make_cert(s, w, "UT", "Level II", to=date(2027, 2, 10), eye=date(2026, 12, 1))  # 22일 → 만료임박
        c = make_cert(s, w, "MT", "Level II", to=date(2028, 12, 31), eye=date(2025, 12, 1))  # 시력 검사 만료일 2026-12-01 → 만료
        st = lambda x: code_name(x.state, session=s)  # noqa: E731
        assert (st(a), st(b), st(c)) == ("유효", "만료임박", "만료")
        assert cs.cert_expire_date(b) == date(2027, 2, 10) and cs.cert_expire_date(a) == date(2027, 12, 1)
        out = cs.cert_refresh_states(date(2027, 11, 20), session=s)
        assert (st(a), st(b), st(c)) == ("만료임박", "만료", "만료") and out["changed"] >= 2
        again = cs.cert_refresh_states(date(2027, 11, 20), session=s)
        assert again["changed"] == 0 and again["soon"] >= 1 and again["expired"] >= 2  # 바뀐 것만 쓴다


def test_refresh_keeps_stopped(db, make_worker):  # 4.3: 정지는 [정지 해제]까지 그대로
    w = _worker(make_worker, "TW12")
    with db() as s:
        c = make_cert(s, w)
        cs.cert_stop(c.cert_seq, "시험", session=s)
        cs.cert_refresh_states(date(2030, 1, 1), session=s)
        assert code_name(c.state, session=s) == "정지"
        clock.set_frozen(datetime(2030, 1, 1, 9))  # 해제하면 그날 날짜로 다시 판정: 이미 만료
        cs.cert_resume(c.cert_seq, session=s)
        assert code_name(c.state, session=s) == "만료" and c.stop_reason is None


def test_stop_resume_rules(db, make_worker):
    w = _worker(make_worker, "TW13")
    with db() as s:
        c = make_cert(s, w)
        with pytest.raises(Invalid):
            cs.cert_stop(c.cert_seq, " ", session=s)
        with pytest.raises(Conflict):
            cs.cert_resume(c.cert_seq, session=s)  # 정지가 아니다
        cs.cert_stop(c.cert_seq, "사유", session=s)
        with pytest.raises(Conflict):
            cs.cert_stop(c.cert_seq, "또", session=s)
        assert c.stop_reason == "사유"
        with pytest.raises(NotFound):
            cs.cert_stop(999999, "x", session=s)


def test_eye_next_default_and_explicit(db, make_worker):  # 5.24 다음 시력 검사일 기본 + qi.eye_exam_months
    w = _worker(make_worker, "TW14")
    with db() as s:
        a = make_cert(s, w, "RT", eye=date(2026, 1, 31))
        assert a.eye_next_date == date(2027, 1, 31)
        b = make_cert(s, w, "UT", eye=date(2026, 6, 1), eye_next_date=date(2026, 12, 31))
        assert b.eye_next_date == date(2026, 12, 31)
        e = s.scalars(select(SyEnv).where(SyEnv.env_key == "qi.eye_exam_months")).one()
        e.env_value = "6"
        c = make_cert(s, w, "MT", eye=date(2026, 8, 31))
        assert c.eye_next_date == date(2027, 2, 28)  # 6개월 뒤, 말일로 맞춤


def test_overlap_rule_same_level_only(db, make_worker):  # 5.24 규칙 ②: 같은 사람·방법에 기간이 겹치는 행은 레벨이 다를 때만
    w = _worker(make_worker, "TW15")
    with db() as s:
        make_cert(s, w, "RT", "Level II", frm=date(2026, 1, 1), to=date(2026, 12, 31))
        with pytest.raises(Invalid) as e:
            make_cert(s, w, "RT", "Level II", frm=date(2026, 12, 31), to=date(2027, 12, 31), no="TC-OV")
        assert (e.value.errors[0].block, e.value.errors[0].row, e.value.errors[0].field) == ("cert", 0, "valid_from")
        make_cert(s, w, "RT", "Level II", frm=date(2027, 1, 1), to=date(2027, 12, 31), no="TC-NEXT")  # 겹치지 않음
        make_cert(s, w, "RT", "Level III", frm=date(2026, 6, 1), to=date(2027, 6, 1), no="TC-L3")  # 레벨이 다르면 겹쳐도 된다
        make_cert(s, w, "UT", "Level II", frm=date(2026, 6, 1), to=date(2026, 12, 31), no="TC-UT")  # 방법이 다르면 겹쳐도 된다
        w2 = make_worker("TW15B")
        make_cert(s, w2, "RT", "Level II", frm=date(2026, 6, 1), to=date(2026, 12, 31), no="TC-W2")  # 사람이 다르면 겹쳐도 된다


def test_overlap_within_same_request(db, make_worker):
    w = _worker(make_worker, "TW16")
    with db() as s:
        rows = [cert_row(s, "RT", "Level II", frm=date(2026, 1, 1), to=date(2026, 12, 31), no="A"),
                cert_row(s, "RT", "Level II", frm=date(2026, 6, 1), to=date(2027, 6, 30), no="B")]
        with pytest.raises(Invalid) as e:
            cs.cert_save(w, rows, attach_group_seq=make_attach(s), session=s)
        assert (e.value.errors[0].row, e.value.errors[0].field) == (1, "valid_from")


def test_validation_errors_by_row(db, make_worker):  # 5.24 시트 열 규칙: 방법(RT·UT·MT·PT·VT)·레벨·인증번호·유효 기간·시력 검사일
    w = _worker(make_worker, "TW17")
    with db() as s:
        g = make_attach(s)
        bad = [cert_row(s, "RT", frm=date(2027, 5, 1), to=date(2027, 1, 1)),
               {**cert_row(s, "DIM"), "cert_no": "X1"},  # 치수는 비파괴검사 방법이 아니다
               {**cert_row(s, "UT"), "level": None, "cert_no": " "},
               {**cert_row(s, "MT"), "eye_exam_date": date(2027, 3, 1)},  # 미래
               {**cert_row(s, "PT"), "eye_exam_date": None},
               {**cert_row(s, "VT"), "eye_next_date": date(2025, 1, 1)},
               {**cert_row(s, "RT"), "insp_item_seq": None, "valid_from": None}]
        with pytest.raises(Invalid) as e:
            cs.cert_save(w, bad, attach_group_seq=g, session=s)
        got = {(x.row, x.field) for x in e.value.errors}
        assert {(0, "valid_to"), (1, "insp_item_seq"), (2, "level"), (2, "cert_no"), (3, "eye_exam_date"), (4, "eye_exam_date"),
                (5, "eye_next_date"), (6, "insp_item_seq"), (6, "valid_from")} <= got
        with pytest.raises(NotFound):
            cs.cert_save(999999, [], session=s)


def test_evidence_attachment_required_and_shared(db, make_worker):  # 5.24 증빙 첨부★: 파일이 있어야 하고, 한 사람의 자격 행들이 한 묶음을 같이 쓴다
    w, w2 = _worker(make_worker, "TW18"), _worker(make_worker, "TW19")
    with db() as s:
        with pytest.raises(Invalid) as e:
            cs.cert_save(w, [cert_row(s, "RT")], session=s)  # 묶음 없음
        assert e.value.errors[0].field == "attach_group_seq"
        with pytest.raises(Invalid):
            cs.cert_save(w, [cert_row(s, "RT")], attach_group_seq=make_attach(s, files=0), session=s)  # 빈 묶음
        a = make_cert(s, w, "RT")
        b = cs.cert_save(w, [cert_row(s, "UT")], session=s)[0]  # 이미 있는 묶음을 이어 쓴다
        assert a.attach_group_seq == b.attach_group_seq and cs.worker_cert_group(w, session=s) == a.attach_group_seq
        with pytest.raises(Invalid) as e:  # 다른 사람의 묶음은 쓰지 못한다
            cs.cert_save(w2, [cert_row(s, "RT")], attach_group_seq=a.attach_group_seq, session=s)
        assert e.value.errors[0].field == "attach_group_seq"
        from mes.modules.sy.models import SyAttachGroup

        assert s.get(SyAttachGroup, a.attach_group_seq).src_table == "qi_inspector_cert"
        assert s.get(SyAttachGroup, a.attach_group_seq).src_seq == a.cert_seq  # 처음 쓴 행이 묶음의 원천


def test_update_and_delete_rows(db, make_worker):
    w = _worker(make_worker, "TW20")
    with db() as s:
        c = make_cert(s, w, "RT", "Level II")
        row = {"_state": "U", "cert_seq": c.cert_seq, "cert_no": "TC-NEW", "valid_from": date(2026, 1, 1), "valid_to": date(2027, 2, 1),
               "eye_exam_date": date(2026, 12, 1), "issuer": "시험협회"}  # 방법·레벨을 안 보내면 그대로
        out = cs.cert_save(w, [row], session=s)
        assert out[0].cert_no == "TC-NEW" and out[0].issuer == "시험협회" and code_name(out[0].state, session=s) == "만료임박"
        assert cs.cert_save(w, [{"_state": "D", "cert_seq": c.cert_seq}], session=s) == []
        assert s.get(QiInspectorCert, c.cert_seq) is None
        other = make_worker("TW20B")
        with pytest.raises(Invalid):  # 다른 사람의 자격 행은 못 고친다
            d = make_cert(s, other, "RT")
            cs.cert_save(w, [{**row, "cert_seq": d.cert_seq}], session=s)


# ---------------------------------------------------------------- 5.26 외부 입회자


def _party(s, name):
    return code("6032", name, session=s)


def test_witness_save_and_update(db):  # 5.26: 성명·소속·주체·자격·연락처·메일·프로젝트·사용
    with db() as s:
        cust = make_cust(s, "TCUSTW")
        w = cs.witness_save({"witness_name": " 문해성 ", "cust_seq": cust, "insp_party": _party(s, "공인검사원"), "cert_text": "공인검사원 자격 AI-0001",
                             "phone": "010-0000-0001", "email": "t@example.test", "pjt_no": "TPJ-1"}, session=s)
        assert w.witness_name == "문해성" and w.use_yn is True and w.pjt_no == "TPJ-1" and w.sign_attach_group_seq is None
        w2 = cs.witness_save({"phone": "", "use_yn": False, "pjt_no": None}, w.witness_seq, session=s)
        assert w2.phone is None and w2.use_yn is False and w2.pjt_no is None and w2.witness_name == "문해성"  # 안 준 칸은 그대로
        with pytest.raises(NotFound):
            cs.witness_save({"witness_name": "x"}, 999999, session=s)


def test_witness_validation(db):  # 5.26: 주체는 공인검사원·발주처만(자체는 입회자가 아니다), 소속 필수, 메일·연락처 형식
    with db() as s:
        cust = make_cust(s, "TCUSTW")
        base = {"witness_name": "한도경", "cust_seq": cust, "insp_party": _party(s, "발주처")}
        assert cs.witness_save(base, session=s).witness_seq
        for bad, field in (({"insp_party": _party(s, "자체")}, "insp_party"), ({"insp_party": None}, "insp_party"),
                           ({"witness_name": " "}, "witness_name"), ({"cust_seq": None}, "cust_seq"), ({"cust_seq": 999999}, "cust_seq"),
                           ({"email": "no-at-sign"}, "email"), ({"phone": "전화번호"}, "phone")):
            with pytest.raises(Invalid) as e:
                cs.witness_save({**base, **bad}, block="witness", row=3, session=s)
            assert (e.value.errors[0].block, e.value.errors[0].row, e.value.errors[0].field) == ("witness", 3, field), bad


def test_witness_candidates_by_party_and_project(db):  # 7.3 접수: 그 프로젝트의 그 주체 입회자(프로젝트 전용이 먼저), 사용 중인 것만
    with db() as s:
        cust = make_cust(s, "TCUSTW")
        mk = lambda name, party, pjt=None, use=True: cs.witness_save(  # noqa: E731
            {"witness_name": name, "cust_seq": cust, "insp_party": _party(s, party), "pjt_no": pjt, "use_yn": use}, session=s)
        all_ai = mk("전체용 공인검사원", "공인검사원")
        only_a = mk("A프로젝트 공인검사원", "공인검사원", "TPJ-A")
        mk("B프로젝트 공인검사원", "공인검사원", "TPJ-B")
        mk("중지된 공인검사원", "공인검사원", None, False)
        owner = mk("발주처 담당", "발주처")
        names = lambda rows: [w.witness_name for w in rows]  # noqa: E731
        assert names(cs.witness_candidates("공인검사원", "TPJ-A", session=s)) == ["A프로젝트 공인검사원", "전체용 공인검사원"]
        assert names(cs.witness_candidates(_party(s, "공인검사원"), "TPJ-C", session=s)) == ["전체용 공인검사원"]
        assert [w.witness_seq for w in cs.witness_candidates("발주처", session=s)] == [owner.witness_seq]
        assert len(cs.witness_candidates("공인검사원", session=s)) == 3  # 프로젝트를 안 주면 사용 중인 모두
        assert only_a.witness_seq and all_ai.witness_seq


def test_witness_change_log_marks_personal_table(db):  # 6.0 @audited: 모델의 __change_log__
    assert QiWitness.__change_log__ is True and QiInspectorCert.__change_log__ is True
