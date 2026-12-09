"""프로세스메뉴등록 (ERP 01 5.38절, 6.4절). 개발자용 화면: Administrator만 연다(8.1절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.sy.models import (
    SyGroupMenuAuth, SyProcMenu, SyProcMenuItem, SyProcMenuLink, SyProgram, SyUserGroup,
)

P = "/api/v1/sy/FrmWSYProcMenu"


def _doc(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()


def _by_seq(c, seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"proc_menu_seq": seq}}).json()


def _prog_seq(db, pid):
    with db() as s:
        return s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one().program_seq


def _head(**kw):
    return {"proc_menu_name": "[시험] 시험 흐름", "proc_menu_id": "TST-001", "lang": "ko", "spacing": 40,
            "purpose": "시험 목적", "overview": "시험 개요", "main_menu": code("1021", "운영/기본"),
            "bundle": code("1012", "기본정보"), "use_yn": True, **kw}


def _item(name, kind, **kw):
    return {"_state": "A", "disp_name": name, "elem_kind": code("1013", kind), **kw}


def _save(c, head, items):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"items": items}})


def test_def_and_query_seed(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"]["key"] == ["proc_menu_seq"] and d["actions"][0]["id"] == "copy_save"
    assert {f["name"] for f in d["head"]["fields"] if f.get("required")} >= {
        "proc_menu_name", "proc_menu_id", "lang", "purpose", "overview", "main_menu", "bundle"}
    q = _doc(admin, proc_menu_id="OPR-002")
    assert q["head"]["proc_menu_id"] == "OPR-002" and q["head"]["main_menu_nm"] == "운영/기본"
    rows = q["sheets"]["items"]["rows"]
    assert "FrmWSYMinorCode" in [r["program_cd"] for r in rows]
    assert next(r for r in rows if r["program_cd"] == "FrmWSYEnv")["elem_kind_nm"] == "직접 입력"


def test_dev_only_administrator_8_1(make_user, login_as):
    make_user("mgr", ["관리자"])
    c = login_as("mgr")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/save", json={"head": _head(), "sheets": {}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403


def test_create_menu_and_items_5_38(admin, db):
    prog = _prog_seq(db, "FrmWSYEnv")
    r = _save(admin, _head(), [
        _item("환경설정", "직접 입력", program_seq=prog, tooltip="값 고치기"),
        _item("검토", "판단"),
        _item("수작업 확인", "수작업"),
    ])
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["proc_menu_seq"]
    d = _by_seq(admin, seq)
    assert d["head"]["proc_menu_id"] == "TST-001" and d["head"]["updated_by_name"] == "admin"
    rows = d["sheets"]["items"]["rows"]
    assert [x["serl"] for x in rows] == [1, 2, 3]
    assert rows[0]["program_cd"] == "FrmWSYEnv" and rows[1]["program_seq"] is None
    # 업무 메뉴는 이 시트의 업무메뉴표시 행에서 만든다
    menu = admin.get("/api/v1/sy/menu").json()["menu"]
    names = [c["name"] for n in menu for c in n["children"]]
    assert "[시험] 시험 흐름" in names
    pm = next(p for p in admin.get("/api/v1/sy/menu").json()["proc_menus"] if p["id"] == "TST-001")
    assert [i["kind"] for i in pm["items"]] == ["직접 입력", "판단", "수작업"]


def test_element_kind_rules_5_38(admin, db):
    prog = _prog_seq(db, "FrmWSYEnv")
    with db() as s:
        other = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "OPR-001")).one().proc_menu_seq
    cases = [
        (_item("a", "직접 입력"), "program_seq"),                                    # 프로그램 필수
        (_item("a", "출력"), "program_seq"),
        (_item("a", "동일 모듈"), "target_proc_menu_seq"),                          # 연결 프로세스메뉴 필수
        (_item("a", "타 모듈", program_seq=prog, target_proc_menu_seq=other), "program_seq"),  # 프로그램 없음
        (_item("a", "판단", program_seq=prog), "program_seq"),
        (_item("a", "수작업", target_proc_menu_seq=other), "target_proc_menu_seq"),
        (_item("a", "현황 조회", program_seq=prog, target_proc_menu_seq=other), "target_proc_menu_seq"),
        (_item("a", "직접 입력", program_seq=999999), "program_seq"),
        (_item("a", "동일 모듈", target_proc_menu_seq=999999), "target_proc_menu_seq"),
    ]
    for item, field in cases:
        r = _save(admin, _head(), [item])
        assert r.status_code == 422, item
        assert r.json()["errors"][0]["block"] == "items" and r.json()["errors"][0]["field"] == field, (item, r.json())
    # 11개 표시구분이 모두 규칙대로 저장된다
    items = [_item(k, k, program_seq=prog) for k in ("직접 입력", "대상조회", "점프 후 입력", "현황 조회", "일괄 입력", "그래픽 조회", "출력")]
    items += [_item(k, k, target_proc_menu_seq=other) for k in ("동일 모듈", "타 모듈")] + [_item("판단", "판단"), _item("수작업", "수작업")]
    r = _save(admin, _head(), items)
    assert r.status_code == 200, r.text
    rows = _by_seq(admin, r.json()["key"]["proc_menu_seq"])["sheets"]["items"]["rows"]
    assert [x["elem_kind_nm"] for x in rows] == [i["disp_name"] for i in items]


def test_id_rules_6_4(admin, db):
    assert _save(admin, _head(proc_menu_id="OPR-002"), []).status_code == 422       # 중복
    assert _save(admin, _head(proc_menu_id="한글 ID"), []).status_code == 422
    assert _save(admin, _head(proc_menu_id="A" * 21), []).status_code == 422
    r = _save(admin, _head(), [])
    assert r.status_code == 200
    seq = r.json()["key"]["proc_menu_seq"]
    d = _by_seq(admin, seq)["head"]
    # 처음 저장한 뒤에는 ID를 바꿀 수 없다
    r = _save(admin, {**d, "proc_menu_id": "TST-009"}, [])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "proc_menu_id"
    assert _save(admin, {**d, "proc_menu_name": "[시험] 이름 바꿈"}, []).status_code == 200
    assert _by_seq(admin, seq)["head"]["proc_menu_name"] == "[시험] 이름 바꿈"
    # 필수 항목
    r = _save(admin, _head(proc_menu_id="TST-002", purpose=None), [])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "purpose"


def test_update_and_delete_items_clean_links(admin, db):
    prog = _prog_seq(db, "FrmWSYEnv")
    r = _save(admin, _head(), [_item("가", "직접 입력", program_seq=prog), _item("나", "직접 입력", program_seq=prog)])
    seq = r.json()["key"]["proc_menu_seq"]
    with db() as s:
        s.add(SyProcMenuLink(proc_menu_seq=seq, link_serl=1, from_serl=1, to_serl=2, label="예"))
    d = _by_seq(admin, seq)
    rows = d["sheets"]["items"]["rows"]
    assert _save(admin, d["head"], [{**rows[0], "_state": "U", "disp_name": "가(수정)", "show_in_menu": False}]).status_code == 200
    assert _save(admin, d["head"], [{**rows[1], "_state": "D"}]).status_code == 200
    with db() as s:
        assert s.scalars(select(SyProcMenuLink).where(SyProcMenuLink.proc_menu_seq == seq)).first() is None
        it = s.get(SyProcMenuItem, (seq, 1))
        assert it.disp_name == "가(수정)" and it.show_in_menu is False
    # 업무메뉴표시를 끄면 업무 메뉴 화면 목록에서 빠진다
    menu = admin.get("/api/v1/sy/menu").json()["menu"]
    node = next(c for n in menu for c in n["children"] if c["id"] == "TST-001")
    assert node["children"] == []


def test_delete_menu_rules(admin, db):
    seq = _save(admin, _head(), []).json()["key"]["proc_menu_seq"]
    with db() as s:
        gseq = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "생산")).one().group_seq
        s.add(SyGroupMenuAuth(group_seq=gseq, proc_menu_seq=seq))
    r = admin.post(f"{P}/delete", json={"key": {"proc_menu_seq": seq}})
    assert r.status_code == 409 and "권한" in r.json()["message"]
    with db() as s:
        s.delete(s.get(SyGroupMenuAuth, (gseq, seq)))
    # 다른 메뉴가 연결하고 있으면 지울 수 없다
    other = _save(admin, {**_head(proc_menu_id="TST-002", proc_menu_name="[시험] 둘째")},
                  [_item("이동", "동일 모듈", target_proc_menu_seq=seq)]).json()["key"]["proc_menu_seq"]
    r = admin.post(f"{P}/delete", json={"key": {"proc_menu_seq": seq}})
    assert r.status_code == 409 and "연결" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": {"proc_menu_seq": other}}).status_code == 200
    assert admin.post(f"{P}/delete", json={"key": {"proc_menu_seq": seq}}).status_code == 200
    with db() as s:
        assert s.get(SyProcMenu, seq) is None and s.get(SyProcMenu, other) is None
    assert admin.post(f"{P}/delete", json={"key": {"proc_menu_seq": seq}}).status_code == 404


def test_copy_save(admin, db):
    prog = _prog_seq(db, "FrmWSYEnv")
    seq = _save(admin, _head(), [_item("가", "직접 입력", program_seq=prog), _item("나", "판단")]).json()["key"]["proc_menu_seq"]
    with db() as s:
        s.add(SyProcMenuLink(proc_menu_seq=seq, link_serl=1, from_serl=1, to_serl=2, label="예", is_dashed=True))
        gseq = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "생산")).one().group_seq
        s.add(SyGroupMenuAuth(group_seq=gseq, proc_menu_seq=seq))
    r = admin.post(f"{P}/actions/copy_save", json={"key": {"proc_menu_seq": seq},
                                                   "params": {"proc_menu_id": "TST-COPY", "proc_menu_name": "[시험] 복사본"}})
    assert r.status_code == 200, r.text
    new = r.json()["open"]["key"]["proc_menu_seq"]
    assert new != seq and r.json()["open"]["program_id"] == "FrmWSYProcMenu"
    d = _by_seq(admin, new)
    assert d["head"]["proc_menu_id"] == "TST-COPY" and [x["disp_name"] for x in d["sheets"]["items"]["rows"]] == ["가", "나"]
    with db() as s:
        assert s.get(SyProcMenuLink, (new, 1)).label == "예"
        assert s.get(SyGroupMenuAuth, (gseq, new)) is None  # 권한은 복사하지 않는다
    # 같은 ID로 다시 복사하면 거절
    r = admin.post(f"{P}/actions/copy_save", json={"key": {"proc_menu_seq": seq},
                                                   "params": {"proc_menu_id": "TST-COPY", "proc_menu_name": "또"}})
    assert r.status_code == 422
    # 새 ID·이름은 필수 params
    assert admin.post(f"{P}/actions/copy_save", json={"key": {"proc_menu_seq": seq}, "params": {}}).status_code == 422


def test_codehelps(admin):
    r = admin.get("/api/v1/sy/codehelp/sy_program", params={"q": "EnvDev"}).json()
    assert [x["sy_program_cd"] for x in r["rows"]] == ["FrmWSYEnvDev"] and r["value"] == "sy_program_seq"
    r = admin.get("/api/v1/sy/codehelp/sy_proc_menu", params={"q": "OPR-00"}).json()
    assert {x["sy_proc_menu_cd"] for x in r["rows"]} >= {"OPR-001", "OPR-002", "OPR-003"}
