"""01-16 바로가기관리 (01 5.16절, 3.6절, 8.1절): 시스템·선택 링크, 주소 검사, 붙인 사람 수, 지우면 카드에서도 빠짐. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from gw.modules.sy.models import SyDataChangeLog, SyShortcut, SyUserShortcut

URL = "/api/v1/gw/sy/01-16"
SYS, SEL = "1527001", "1527002"  # 1527 바로가기구분의 시스템·선택


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t16adm", ["SYSADMIN"])
    return login_as("t16adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t16aud", ["AUDIT"])
    return login_as("t16aud")


def rows(c):
    r = c.post(URL + "/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def save(c, rs):
    return c.post(URL + "/save", json={"head": None, "sheets": {"sheet1": rs}})


def add(label="경비처리", url="https://expense.example.local/", kind=SEL, **kw):
    return {"_state": "A", "kind": kind, "label": label, "url": url, **kw}


def err(r):
    return {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]}


def test_codes_are_as_assumed(app):  # 시험이 가정한 1527 코드값
    assert code("1527", "시스템") == SYS and code("1527", "선택") == SEL


def test_definition_matches_5_16(sysadm):  # 5.16: 버튼 신규·조회·저장·행삭제, 시트 열
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    cols = [c for c in d["sheets"][0]["columns"] if not c["hidden"]]
    assert [c["label"] for c in cols] == ["구분", "버튼 이름", "주소", "순서", "새 탭에서 열기", "사용", "붙인 사람 수", "비고"]
    assert {c["label"] for c in cols if c["required"]} == {"구분", "버튼 이름", "주소"}  # ★
    assert {c["label"] for c in cols if c["readonly"]} == {"붙인 사람 수"}


def test_seed_system_links_3_6(sysadm):  # 3.6: 시스템 링크 ERP·PMS·MES(순서 1~3), 붙인 사람 수는 선택 링크에만
    rs = rows(sysadm)
    sys_rows = [r for r in rs if r["kind"] == SYS]
    assert [(r["label"], r["sort_order"], r["new_tab_yn"], r["use_yn"]) for r in sys_rows] == [
        ("ERP", 1, True, True), ("PMS", 2, True, True), ("MES", 3, True, True)]
    assert all(r["attached_cnt"] is None for r in sys_rows) and sys_rows[0]["kind_nm"] == "시스템"


def test_add_select_link_and_system_link(sysadm, db):  # 5.16: 선택·시스템 링크를 더한다(순서는 뒤에)
    r = save(sysadm, [add(), add("지식", "https://kb.example.local/x", SYS, new_tab_yn=False, remark="시험")])
    assert r.status_code == 200, r.text
    got = {x["label"]: x for x in rows(sysadm)}
    assert got["경비처리"]["kind"] == SEL and got["경비처리"]["attached_cnt"] == 0 and got["경비처리"]["sort_order"] > 3
    assert got["지식"]["kind"] == SYS and got["지식"]["new_tab_yn"] is False and got["지식"]["remark"] == "시험"
    with db() as s:
        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_shortcut")).first() is not None  # 변경 기록


def test_url_must_be_https_5_16(sysadm):  # 5.16: 주소는 `https://`로 시작해야 한다(사원이 아니라 관리자가 등록한 주소만, 3.6절)
    for bad in ("http://evil.example/", "javascript:alert(1)", "//evil.example", "https://", "https://user@evil.example/", "https://a b.example/",
                "ftp://x.example/", "", "https://" + "a" * 300):
        r = save(sysadm, [add("피싱", bad)])
        assert r.status_code == 422, bad
        assert ("sheet1", 0, "url") in err(r)
    assert save(sysadm, [add("정상", "https://ok.example.local/path?q=1")]).status_code == 200


def test_label_rules_5_16(sysadm):  # 5.16: 버튼 이름 10자 이내, 같은 구분에서 겹치지 않는다
    r = save(sysadm, [add("열한글자열한글자열한글")])
    assert r.status_code == 422 and ("sheet1", 0, "label") in err(r)
    r = save(sysadm, [add("ERP", kind=SYS)])
    assert r.status_code == 422 and ("sheet1", 0, "label") in err(r)
    assert save(sysadm, [add("ERP", kind=SEL)]).status_code == 200  # 다른 구분이면 된다
    r = save(sysadm, [add("가나", "https://a.example.local/"), add("가나", "https://b.example.local/")])
    assert r.status_code == 422 and ("sheet1", 1, "label") in err(r)


def test_required_and_row_numbers(sysadm):  # 2.1: 필수 칸이 비면 422(row·field)
    r = save(sysadm, [add(), {"_state": "A", "kind": SEL, "label": "", "url": ""}])
    assert r.status_code == 422
    assert {("sheet1", 1, "label"), ("sheet1", 1, "url")} <= err(r)


def test_update_and_kind_locked_after_create(sysadm, db):  # 5.16: 주소·이름·순서·사용을 고친다. 구분은 새 행에서만 고른다
    save(sysadm, [add()])
    row = next(x for x in rows(sysadm) if x["label"] == "경비처리")
    r = save(sysadm, [{**row, "_state": "U", "label": "경비", "url": "https://expense2.example.local/", "use_yn": False, "sort_order": 9,
                      "kind": SYS}])
    assert r.status_code == 200, r.text
    with db() as s:
        o = s.get(SyShortcut, row["shortcut_seq"])
        assert (o.label, o.url, o.use_yn, o.sort_order, o.kind) == ("경비", "https://expense2.example.local/", False, 9, SEL)


def test_attached_count_and_delete_removes_from_cards_5_16(sysadm, db, make_user):  # 5.16: 붙인 사람 수. 선택 링크를 지우면 붙인 사원의 카드에서도 빠진다
    a, b = make_user("t16a"), make_user("t16b")
    save(sysadm, [add()])
    row = next(x for x in rows(sysadm) if x["label"] == "경비처리")
    with db() as s:
        s.add(SyUserShortcut(user_seq=a.user_seq, shortcut_seq=row["shortcut_seq"], sort_order=1))
        s.add(SyUserShortcut(user_seq=b.user_seq, shortcut_seq=row["shortcut_seq"], sort_order=1))
    assert next(x for x in rows(sysadm) if x["label"] == "경비처리")["attached_cnt"] == 2
    assert save(sysadm, [{**row, "_state": "D"}]).status_code == 200
    with db() as s:
        assert s.get(SyShortcut, row["shortcut_seq"]) is None
        assert s.scalars(select(SyUserShortcut).where(SyUserShortcut.shortcut_seq == row["shortcut_seq"])).first() is None


def test_delete_missing_row_422(sysadm):  # 지워졌거나 없는 행은 422
    r = save(sysadm, [{"_state": "D", "shortcut_seq": 99999}])
    assert r.status_code == 422 and ("sheet1", 0, "shortcut_seq") in err(r)


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1: 시스템 묶음 — SYSADMIN 읽고쓰기, AUDIT 읽기만, 일반 사원 403
    assert rows(auditor)
    assert save(auditor, [add()]).status_code == 403
    make_user("t16gen")
    g = login_as("t16gen")
    assert g.post(URL + "/query", json={"cond": {}}).status_code == 403
    assert save(g, [add()]).status_code == 403


def test_stale_row_conflict(sysadm):  # 2.2: 다른 사람이 먼저 고쳤으면 409
    save(sysadm, [add()])
    row = next(x for x in rows(sysadm) if x["label"] == "경비처리")
    assert save(sysadm, [{**row, "_state": "U", "updated_at": "2001-01-01T00:00:00"}]).status_code == 409
