"""02 7.7 즐겨찾는 결재선: 저장·불러오기 검사·수정 범위·쓴 기록·고치지 않음, 개인 설정(8.3절)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.al.models import AlFavLine, AlFavLineItem
from gw.modules.al.services import fav_delete, fav_list, fav_load, fav_rename, fav_save, line_suggest
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyUser
from gw.modules.sy.services import env_set

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, form_seq_of, set_dept

D = date
ITEMS = [{"line_kind": "협조", "emp_no": LIM}, {"line_kind": "결재", "emp_no": NOH}, {"line_kind": "결재", "emp_no": BAE},
         {"line_kind": "수신", "dept_cd": "D130"}, {"line_kind": "수신", "emp_no": HWANG}, {"line_kind": "열람", "emp_no": JO}]


def save(s, owner=KIM, name="내 결재선", items=None, **kw):
    return fav_save(owner, name, ITEMS if items is None else items, session=s, **kw)


def load(s, fav_seq, form="GEN_DRAFT", owner=KIM, **kw):
    return fav_load(fav_seq, owner, form_seq=form, on_date=D(2027, 1, 14), session=s, **kw)


def emp(s, no):
    return s.scalars(select(OgEmp).where(OgEmp.emp_no == no)).one()


# ---------------------------------------------------------------- 저장

def test_77_save_keeps_order_and_snapshot_label(db):  # 7.7 저장: 결재·협조(순서대로)·수신·열람을 저장, 기안 줄 없음, 칸마다 저장 때의 `이름 직급(직책) / 부서` 사본
    with db() as s:
        r = save(s)
        assert r["items"] == 6
        rows = list(s.scalars(select(AlFavLineItem).where(AlFavLineItem.fav_seq == r["fav_seq"]).order_by(AlFavLineItem.item_no)))
        assert [(x.item_no, x.line_kind, x.emp_no, x.dept_cd) for x in rows] == [
            (1, code("2506", "협조", session=s), LIM, None), (2, code("2506", "결재", session=s), NOH, None),
            (3, code("2506", "결재", session=s), BAE, None), (4, code("2506", "수신", session=s), None, "D130"),
            (5, code("2506", "수신", session=s), HWANG, None), (6, code("2506", "열람", session=s), JO, None)]
        assert rows[0].saved_label == "임수빈 부장(팀장) / 재무팀" and rows[3].saved_label == "정보보안팀"
        assert [code("2516", "사원", session=s), code("2516", "부서", session=s)] == [rows[0].target_kind, rows[3].target_kind]
        f = s.get(AlFavLine, r["fav_seq"])
        assert (f.owner_emp_no, f.form_seq, f.use_count, f.stale_yn) == (KIM, None, 0, False)


def test_77_save_rules(db):  # 7.7 저장: 이름은 주인 안에서 유일, 사람마다 al.fav_max, 기안 줄 없음, 부서는 수신만, 열람은 사람만
    with db() as s:
        save(s, name="가")
        with pytest.raises(Conflict):
            save(s, name="가")
        save(s, owner=JUNG, name="가")  # 다른 주인은 같은 이름이 된다
        env_set("al.fav_max", "2", session=s)
        save(s, name="나")
        with pytest.raises(Invalid) as e:
            save(s, name="다")
        assert "최대 2개" in str(e.value)
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="기안", items=[{"line_kind": "기안", "emp_no": NOH}])
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="부서 결재", items=[{"line_kind": "결재", "dept_cd": "D130"}])
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="부서 열람", items=[{"line_kind": "열람", "dept_cd": "D130"}])
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="둘 다", items=[{"line_kind": "결재", "emp_no": BAE, "dept_cd": "D130"}])
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="", items=ITEMS)
        with pytest.raises(Invalid):
            save(s, owner=NOH, name="빈 칸", items=[])


def test_77_form_scope_and_list_by_last_use(db):  # 7.7 저장 ☐이 양식에서만 보임 / 쓴 기록: 목록은 마지막 사용 순
    with db() as s:
        fs = form_seq_of(s, "GEN_DRAFT")
        a = save(s, name="모든 양식")["fav_seq"]
        b = save(s, name="기안서만", form_seq="GEN_DRAFT")["fav_seq"]
        c = save(s, name="품의서만", form_seq="GEN_APPR")["fav_seq"]
        assert {x["fav_name"] for x in fav_list(KIM, session=s)} == {"모든 양식", "기안서만", "품의서만"}
        lst = fav_list(KIM, "GEN_DRAFT", session=s)
        assert {x["fav_name"] for x in lst} == {"모든 양식", "기안서만"} and {x["form_name"] for x in lst} == {"모든 양식", "기안서"}
        with clock.freeze(datetime(2027, 1, 14, 9, 0)):
            load(s, b)
        with clock.freeze(datetime(2027, 1, 14, 10, 0)):
            load(s, a)
        assert [x["fav_name"] for x in fav_list(KIM, "GEN_DRAFT", session=s)] == ["모든 양식", "기안서만"]
        assert fs and c


def test_77_rename_delete_personal(db):  # 8.3 개인 설정: 남의 것은 볼 수도 고칠 수도 없다. 이름 바꾸기·지우기
    with db() as s:
        a = save(s, name="가")["fav_seq"]
        save(s, name="나")
        with pytest.raises(Forbidden):
            fav_delete(a, JUNG, session=s)
        with pytest.raises(Forbidden):
            fav_rename(a, JUNG, "x", session=s)
        with pytest.raises(Forbidden):
            load(s, a, owner=JUNG)
        with pytest.raises(Conflict):
            fav_rename(a, KIM, "나", session=s)
        fav_rename(a, KIM, "다", session=s)
        assert {x["fav_name"] for x in fav_list(KIM, session=s)} == {"다", "나"}
        fav_delete(a, KIM, session=s)
        assert [x["fav_name"] for x in fav_list(KIM, session=s)] == ["나"]
        assert s.scalars(select(AlFavLineItem).where(AlFavLineItem.fav_seq == a)).first() is None
        with pytest.raises(NotFound):
            fav_delete(a, KIM, session=s)


# ---------------------------------------------------------------- 불러오기 검사

def test_77_load_plain(db):  # 7.7 불러오기(자유 양식): 결재·협조를 즐겨찾기로. line_validate의 lines로 바로 넘길 수 있는 모양
    with db() as s:
        a = save(s)["fav_seq"]
        r = load(s, a)
        assert [(x["order"], x["line_kind"], x["emp_no"]) for x in r["approvals"]] == [(1, "협조", LIM), (2, "결재", NOH), (3, "결재", BAE)]
        assert r["receivers"] == [{"kind": "부서", "emp_no": None, "dept_cd": "D130", "label": "정보보안팀"},
                                  {"kind": "사원", "emp_no": HWANG, "dept_cd": None, "label": "황지민 사원(팀원)"}]
        assert r["viewers"] == [{"emp_no": JO, "label": "조현우 과장(파트장)"}] and r["removed"] == [] and r["edit_scope"] == "자유"


def test_77_load_removes_people_who_cannot_join(db, make_user):  # 7.7 불러오기 검사: emp_can_join_line 거짓이면 그 칸을 빼고 사유(퇴직·휴직·계정 중지·외부직원·등급 자격 없음)
    with db() as s:
        a = save(s)["fav_seq"]
        emp(s, NOH).work_status = code("2003", "퇴직", session=s)
        emp(s, LIM).work_status = code("2003", "휴직", session=s)
        u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp(s, HWANG).emp_seq)).one()
        u.user_status = code("1501", "영구중지", session=s)
        r = load(s, a)
        assert [x["emp_no"] for x in r["approvals"]] == [BAE]
        assert {(x["emp_no"], x["reason"]) for x in r["removed"]} == {(NOH, "퇴직"), (LIM, "휴직"), (HWANG, "계정 중지")}
        assert all(x["saved_label"] for x in r["removed"]) and r["receivers"][0]["dept_cd"] == "D130"
        # 외부직원으로 바뀐 사람, 통제기술 자격 없는 사람
        emp(s, JO).emp_kind = code("2001", "외부사원", session=s)
        r = load(s, a)
        assert (JO, "외부직원") in {(x["emp_no"], x["reason"]) for x in r["removed"]} and r["viewers"] == []
        s.flush()
    with db() as s:
        a = s.scalars(select(AlFavLine.fav_seq)).one()
        emp(s, NOH).work_status = code("2003", "재직", session=s)
        r = load(s, a, sec_grade="통제기술")
        assert (NOH, "등급 자격 없음") in {(x["emp_no"], x["reason"]) for x in r["removed"]}
        assert BAE in [x["emp_no"] for x in r["approvals"]]  # 배성훈은 자격이 있다


def test_77_load_dept_changed_is_kept_with_note(db):  # 7.7 불러오기 검사: 부서가 저장 때와 다르면 넣되 `부서 바뀜 PM팀 → 설계본부`를 보인다
    with db() as s:
        a = save(s)["fav_seq"]
        emp(s, NOH).dept_cd = "D310"
        r = load(s, a)
        noh = next(x for x in r["approvals"] if x["emp_no"] == NOH)
        assert noh["notes"] == ["부서 바뀜 구매팀 → PM팀"] and r["removed"] == []


def test_77_load_ended_receiver_dept_removed(db):  # 7.7 불러오기 검사: 수신 부서가 종료됐으면 뺀다
    with db() as s:
        a = save(s)["fav_seq"]
        set_dept(s, "D130", up="D100", head="110008", end=D(2025, 12, 31))
        r = load(s, a)
        assert [x["dept_cd"] for x in r["removed"]] == ["D130"] and r["removed"][0]["reason"] == "종료 부서"
        assert [x["emp_no"] for x in r["receivers"]] == [HWANG]


def test_77_load_absence_notice(db):  # 7.7 불러오기 검사: 부재 중이면 대결 예고를 단다
    with db() as s:
        a = save(s)["fav_seq"]
        absence(s, LIM, D(2027, 1, 14), D(2027, 1, 20), JO)
        r = load(s, a)
        assert r["approvals"][0]["notes"] == ["부재 2027-01-14 ~ 2027-01-20 → 조현우 과장(파트장)"]


def test_77_load_does_not_fix_the_saved_one(db):  # 7.7 고치지 않음: 불러오기에서 뺀 칸이 있어도 저장된 즐겨찾기는 자동으로 고치지 않는다
    with db() as s:
        a = save(s)["fav_seq"]
        emp(s, NOH).work_status = code("2003", "퇴직", session=s)
        load(s, a)
        assert len(list(s.scalars(select(AlFavLineItem).where(AlFavLineItem.fav_seq == a)))) == 6
        assert s.get(AlFavLine, a).stale_yn is False  # 점검 표시는 조직 변동 처리(7.9)가 켠다


def test_77_load_usage_record(db):  # 7.7 쓴 기록: 불러올 때 use_count·last_used_at
    with db() as s:
        a = save(s)["fav_seq"]
        with clock.freeze(datetime(2027, 1, 14, 9, 30)):
            load(s, a)
            load(s, a)
        f = s.get(AlFavLine, a)
        assert (f.use_count, f.last_used_at) == (2, datetime(2027, 1, 14, 9, 30))


# ---------------------------------------------------------------- 수정 범위

def test_77_scope_fixed_uses_only_receivers_viewers(db):  # 7.7 수정 범위 고정: 결재·협조 칸은 쓰지 않고 수신·열람만 넣는다(안내)
    with db() as s:
        a = save(s)["fav_seq"]
        r = load(s, a, form="ERP_PJT_BGT")
        assert r["approvals"] == [] and r["edit_scope"] == "고정" and len(r["receivers"]) == 2 and len(r["viewers"]) == 1
        assert any("결재선을 고칠 수 없어" in n for n in r["notes"])


def test_77_scope_add_only_appends_after_suggestion(db):  # 7.7 수정 범위 더하기만: 추천 칸을 그대로 두고, 추천에 없는 사람을 즐겨찾기 순서로 추천 뒤에 붙인다
    with db() as s:
        a = save(s, items=[{"line_kind": "결재", "emp_no": LIM}, {"line_kind": "결재", "emp_no": NOH}, {"line_kind": "결재", "emp_no": KANG}])["fav_seq"]
        sug = line_suggest("ERP_PJT_PUR", LEE, None, 168_300_000, "P", {"pjt_pm_emp_no": KIM}, D(2027, 1, 14), session=s)
        r = load(s, a, form="ERP_PJT_PUR", owner=KIM, suggested=sug)
        assert [(x["line_kind"], x["emp_no"]) for x in r["approvals"]] == [("협조", KIM), ("결재", NOH), ("결재", BAE), ("결재", LIM), ("결재", KANG)]
        with pytest.raises(Invalid):
            load(s, a, form="ERP_PJT_PUR")  # 추천이 있어야 한다


def test_77_scope_free_replaces_all(db):  # 7.7 수정 범위 자유: 결재·협조를 즐겨찾기로 바꾼다
    with db() as s:
        a = save(s, items=[{"line_kind": "결재", "emp_no": NOH}])["fav_seq"]
        assert [x["emp_no"] for x in load(s, a, form="GEN_APPR")["approvals"]] == [NOH]
