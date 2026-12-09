"""04-17 산출물 종류 관리, 04-18 작업 산출물 탭 (04 3.5·5.16·5.17절, 8.1절)과 산출물 코드도움."""

import base64

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.gr import deliv
from pms.modules.gr.models import DvDoc, DvFile, DvKind, GrGate
from pms.modules.pj.models import WbTask, WbTemplateTask
from pms.modules.sy.models import SyAuditLog

from .dvkit import P15, P17, P18, act, b64, kind_seq, mkdoc, q, rows, store, world  # noqa: F401


def labels(cols):
    return [f["label"] for f in cols if not f.get("hidden")]


def krow(r, name):
    return next(x for x in rows(r, "kinds") if x["kind_name"] == name)


def save(c, rs):
    return c.post(f"{P17}/save", json={"head": None, "sheets": {"kinds": rs}})


# ---------------------------------------------------------------- 04-17 (5.16절)


def test_5_16_def_and_menu(world, login_as):
    """# 04 5.16·8.1: 04-17의 이름·메뉴코드·열 이름(글자 그대로)과 메뉴 위치(`설정`, 시스템 관리자·PMO만)."""
    c = login_as("dvpmo")
    d = c.get(f"{P17}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("산출물 종류 관리", "SET09")
    assert labels(d["sheets"][0]["columns"]) == ["산출물 종류", "권장 STAGE", "기본 등급", "기본 출처", "평가 대상", "허용 확장자", "정렬", "사용"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if f.get("required")] == ["산출물 종류", "기본 등급", "기본 출처"]  # ★
    menu = c.get("/api/v1/pms/sy/menu").json()["menu"]

    def leaves(n):
        return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]

    assert any(n.get("program_id") == "04-17" for m in menu for n in leaves(m))
    for who in ("dvdev", "dvpm", "dvpar"):
        assert login_as(who).get(f"{P17}/def").status_code == 403, who


def test_3_6_query_lists_seed_kinds_with_values(world, login_as):
    """# 04 3.5·3.6: 산출물 종류 목록은 견본 24종(권장 STAGE·기본 등급·출처·평가 대상)을 정렬 순서대로 보인다."""
    r = login_as("dvsys").post(f"{P17}/query", json={"cond": {}})
    rs = rows(r, "kinds")
    assert len(rs) == 24 and rs[0]["kind_name"] == "계약 기술 사양서" and [x["sort_no"] for x in rs] == sorted(x["sort_no"] for x in rs)
    k = krow(r, "라이선서 설계 기준서")
    assert (k["def_sec_grade"], k["def_data_origin"], k["need_eval"], k["stage_nm"], k["is_used"]) == (code("1008", "통제기술"), code("1009", "라이선서 제공"), False, "설계", True)
    assert (krow(r, "회의록")["stage_nm"], krow(r, "용접 기록")["need_eval"], krow(r, "용접 기록")["in_use"]) == (None, True, True)  # 용접 기록은 이 프로젝트의 작업이 가리킨다


def test_5_16_add_update_and_validation(db, world, login_as):
    """# 04 5.16: 추가·수정 — 이름 필수·유일, 기본 출처가 라이선서 제공이면 기본 등급은 통제기술(7.10절), 허용 확장자는 정리해서 저장하고 실행 파일은 거절(7.13절). 저장은 감사 기록에 남는다."""
    c = login_as("dvpmo")
    G, O = code("1008", "대외비"), code("1009", "자사")
    ok = save(c, [{"_state": "A", "kind_name": "신규 시험서", "def_sec_grade": G, "def_data_origin": O, "need_eval": True, "allow_ext": " PDF, .Docx pdf", "sort_no": 99, "is_used": True}])
    assert ok.status_code == 200 and "추가 1" in ok.json()["message"]
    k = krow(q(c, P17), "신규 시험서")
    assert (k["allow_ext"], k["need_eval"], k["def_sec_grade"], k["sort_no"]) == ("pdf,docx", True, G, 99)
    for bad, field in ((dict(kind_name="신규 시험서"), "kind_name"), (dict(kind_name=" "), "kind_name"), (dict(kind_name="가" * 101), "kind_name"),
                       (dict(kind_name="출처", def_data_origin=code("1009", "라이선서 제공"), def_sec_grade=G), "def_sec_grade"),
                       (dict(kind_name="확장자", allow_ext="pdf,exe"), "allow_ext"), (dict(kind_name="확장자2", allow_ext="p d/f!"), "allow_ext")):
        r = save(c, [{"_state": "A", "def_sec_grade": G, "def_data_origin": O, "is_used": True, **bad}])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field, bad
    upd = save(c, [{**k, "_state": "U", "kind_name": "신규 시험서(개정)", "need_eval": False, "is_used": False, "allow_ext": ""}])
    assert upd.status_code == 200
    k2 = krow(q(c, P17), "신규 시험서(개정)")
    assert (k2["need_eval"], k2["is_used"], k2["allow_ext"], k2["kind_seq"]) == (False, False, None, k["kind_seq"])
    dup = save(c, [{**k2, "_state": "U", "kind_name": "회의록"}])  # 다른 종류의 이름으로는 못 바꾼다
    assert dup.status_code == 422
    assert save(c, [{"_state": "A", "kind_name": "순번 자동", "def_sec_grade": G, "def_data_origin": O}]).status_code == 200
    assert krow(q(c, P17), "순번 자동")["sort_no"] == 100
    with db() as s:
        assert s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "dv_kind")).all()


def test_5_16_delete_blocked_when_referenced_only_disable(db, world, login_as):
    """# 04 5.16: 산출물 글이나 02의 작업·템플릿 작업(`deliv_kind_seq`)이 가리키는 종류는 지우지 않고 `사용` 해제만 한다(409). 가리키는 곳이 없으면 지운다."""
    c = login_as("dvsys")
    G, O = code("1008", "사내"), code("1009", "자사")
    save(c, [{"_state": "A", "kind_name": "지울 종류", "def_sec_grade": G, "def_data_origin": O}, {"_state": "A", "kind_name": "글이 가리킴", "def_sec_grade": G, "def_data_origin": O},
             {"_state": "A", "kind_name": "작업이 가리킴", "def_sec_grade": G, "def_data_origin": O}])
    r = q(c, P17)
    free, by_doc, by_task = krow(r, "지울 종류"), krow(r, "글이 가리킴"), krow(r, "작업이 가리킴")
    mkdoc(db, world, by="pm", task=None, kind="글이 가리킴", title="글")
    with db() as s:
        s.get(WbTask, world["free"]).deliv_kind_seq = by_task["kind_seq"]
    for k in (by_doc, by_task):
        d = save(c, [{**k, "_state": "D"}])
        assert d.status_code == 409 and "사용 해제만" in d.json()["message"], k["kind_name"]
    assert krow(q(c, P17), "글이 가리킴")["in_use"] is True
    with db() as s:  # 템플릿 작업이 가리키는 종류도 못 지운다(02 seed 연결)
        tt = s.scalars(select(WbTemplateTask).where(WbTemplateTask.deliv_kind_seq.is_not(None))).first()
        name = s.get(DvKind, tt.deliv_kind_seq).kind_name
    assert save(c, [{**krow(q(c, P17), name), "_state": "D"}]).status_code == 409
    assert save(c, [{**free, "_state": "D"}]).status_code == 200
    assert all(x["kind_name"] != "지울 종류" for x in rows(q(c, P17), "kinds"))
    assert save(c, [{**krow(q(c, P17), "게이트 심사 보고서"), "_state": "D"}]).status_code == 409  # 게이트 심사 보고서를 만드는 종류
    assert save(c, [{"_state": "D", "kind_seq": 424242}]).status_code == 200  # 없는 행은 건너뛴다


def test_5_16_disabled_kind_leaves_new_registration_and_help(db, world, login_as):
    """# 04 5.16: 해제된 종류는 새 등록·작업 지정 목록(코드도움 `dv_kind`)에 나오지 않고, 해제된 종류로는 새 산출물을 만들 수 없다(422). 기존 글은 그대로다."""
    old = mkdoc(db, world, by="pm", task=None, kind="회의록", title="옛 회의록")
    c = login_as("dvsys")
    meeting = krow(q(c, P17), "회의록")
    assert save(c, [{**meeting, "_state": "U", "is_used": False}]).status_code == 200
    pm = login_as("dvpm")
    help_ = pm.get("/api/v1/pms/sy/codehelp/dv_kind").json()
    names = [r["kind_cd"] for r in help_["rows"]]
    assert "회의록" not in names and "용접 기록" in names and help_["value"] == "kind_seq" and len(names) == 23
    assert [r["kind_cd"] for r in pm.get("/api/v1/pms/sy/codehelp/dv_kind", params={"q": "용접 기록"}).json()["rows"]] == ["용접 기록"]
    head = {"_state": "A", "pjt_seq": world["pjt"], "kind_seq": meeting["kind_seq"], "title": "새 회의록", "sec_grade": code("1008", "사내"), "data_origin": code("1009", "자사")}
    assert pm.post(f"{P15}/save", json={"head": head, "sheets": {}}).status_code == 422
    with db() as s:
        assert s.get(DvDoc, old).title == "옛 회의록"


def test_5_17_codehelps_stage_and_task(db, world, login_as):
    """# 04 5.14·5.16: 코드도움 `dv_stage`(표준 STAGE 순서)·`dv_task`(그 프로젝트의 작업, 볼 수 있는 프로젝트만)."""
    st = login_as("dvpm").get("/api/v1/pms/sy/codehelp/dv_stage").json()
    assert [r["stage_nm"] for r in st["rows"]][:3] == ["착수", "설계", "조달"] and st["value"] == "stage_seq"
    import json

    tk = lambda who, pjt, qq="": login_as(who).get("/api/v1/pms/sy/codehelp/dv_task", params={"ctx": json.dumps({"pjt_seq": pjt}), "q": qq}).json()["rows"]  # noqa: E731
    assert [r["task_cd"] for r in tk("dvdev", world["pjt"])] == ["101", "210", "211", "453"]  # 작업순서 순서
    assert tk("dvdev", world["pjt"], "용접")[0]["task_nm"].endswith("용접") and tk("dvout", world["pjt"]) == [] and tk("dvdev", world["other"]) == []
    assert login_as("dvdev").get("/api/v1/pms/sy/codehelp/dv_task").json()["rows"] == []


# ---------------------------------------------------------------- 04-18 (5.17절)


def tab(c, task_seq):
    r = q(c, P18, key={"task_seq": task_seq})
    assert r.status_code == 200, r.text
    return r.json()


def test_5_17_def_and_open_keys(world, login_as):
    """# 04 5.17: 04-18은 메뉴에 없는 부품이다(`PIN04`·`MYW01`, 02-07·03 내 작업이 연다). 조회 키는 `task_seq`(조건으로도 같다). 없는 작업은 404, 볼 수 없는 프로젝트는 403."""
    c = login_as("dvdev")
    d = c.get(f"{P18}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("작업 산출물 탭", ["PIN04", "MYW01"] if isinstance(d["menu_cd"], list) else d["menu_cd"])
    assert labels(d["sheets"][0]["columns"]) == ["산출물 분류", "파일명", "버전", "등록자", "등록일", "평가"]
    assert {j["id"] for j in d["jumps"]} == {"new_doc", "open_doc"} and {a["id"] for a in d["actions"]} == {"upload", "remove"}
    assert q(c, P18, {"task_seq": world["weld"]}).json()["head"]["task_seq"] == world["weld"]
    assert q(c, P18).json()["head"] is None and q(c, P18, key={"task_seq": 424242}).status_code == 404
    assert q(login_as("dvout"), P18, key={"task_seq": world["weld"]}).status_code == 403
    assert q(c, P18, key={"task_seq": world["other_task"]}).status_code == 403
    assert login_as("dvpar").get(f"{P18}/def").status_code == 200  # 협력업체도 작업 상세 창을 연다
    menu = c.get("/api/v1/pms/sy/menu").json()["menu"]
    assert "04-18" not in str(menu)


def test_5_17_required_text_matches_03(db, world, login_as):
    """# 04 5.17: 위 한 줄 — 필수 대상 `필수: 용접 기록 (미등록)` / `필수 산출물: 용접 기록 — 등록됨`(03 화면과 같은 문구). 필수가 아니면 종류만 안내, 게이트 작업이면 안내를 덧붙인다."""
    c = login_as("dvdev")
    h = tab(c, world["weld"])["head"]
    assert (h["required_text"], h["deliv_kind_name"], h["task_label"]) == ("필수: 용접 기록 (미등록)", "용접 기록", "453 4.5.3 [2호기] 고압 모듈 용접")
    mkdoc(db, world, by="dev", title="용접 기록", files={"w.pdf": b"x"})
    assert tab(c, world["weld"])["head"]["required_text"] == "필수 산출물: 용접 기록 — 등록됨"
    assert tab(c, world["draw"])["head"]["required_text"] == "산출물 종류: 제작도면 (필수 아님)"
    plain = tab(c, world["free"])["head"]["required_text"]
    assert plain == "필수: 미지정 (미등록)"
    with db() as s:
        s.get(WbTask, world["draw"]).deliv_kind_seq = None
    assert tab(c, world["draw"])["head"]["required_text"] == "산출물 종류: 미지정"
    with db() as s:
        g = GrGate(pjt_seq=world["pjt"], stage_seq=1, gate_no=1, gate_code="GR1", gate_name="착수", status_cd=code("4001", "진행"), gate_task_seq=world["key"])
        s.add(g)
    h = tab(login_as("dvpm"), world["key"])["head"]
    assert h["required_text"].startswith("필수: 착수 검토 보고서 (미등록)") and "게이트 심사로 완료됩니다. 심사 보고서는 게이트 리뷰에서 올립니다." in h["required_text"]
    assert h["is_gate_task"] is True


def test_5_17_files_rows_one_per_file(db, world, login_as):
    """# 04 5.17: 표 — 산출물 분류 · 파일명 · 버전 · 등록자 · 등록일 · 평가, 파일 하나가 한 줄. 통제기술이라 열 수 없는 글의 파일은 보이지 않는다."""
    a = mkdoc(db, world, by="dev", title="용접 기록", files={"w1.pdf": b"1", "w2.pdf": b"2"})
    sec = mkdoc(db, world, by="pm", kind="라이선서 설계 기준서", title="기준", files={"k.pdf": b"k"})  # 같은 작업(weld)의 통제기술 글
    c = login_as("dvdev")
    fs = tab(c, world["weld"])["sheets"]["files"]["rows"]
    assert [(f["kind_name"], f["file_name"], f["ver"], f["eval_text"], f["can_remove"]) for f in fs] == [("용접 기록", "w1.pdf", "v1", "미평가", True),
                                                                                                   ("용접 기록", "w2.pdf", "v1", "미평가", True)]
    assert {f["doc_seq"] for f in fs} == {a} and fs[0]["uploaded_by_name"] and fs[0]["uploaded_at"]
    pm = tab(login_as("dvpm"), world["weld"])["sheets"]["files"]["rows"]
    assert len(pm) == 3 and {f["doc_seq"] for f in pm} == {a, sec}
    assert [f["can_remove"] for f in pm] == [False, False, True]  # 내가 올린 파일만 지울 수 있다(PM이 올린 것은 기준 파일뿐)


def test_5_17_upload_creates_doc_or_adds_to_existing(db, world, login_as):
    """# 04 4.5·5.17: 파일을 올리면 작업 + 산출물 종류가 같은 글이 있으면 그 글에 파일을 더하고, 없으면 제목·내용이 파일명인 새 글을 만든다. 분류를 비우면 작업의 지정 종류."""
    dev = login_as("dvdev")
    key = {"task_seq": world["weld"]}
    r = act(dev, P18, "upload", key, file_name="용접기록_1.pdf", file_data=b64(b"A"))
    assert r.status_code == 200 and r.json()["result"]["created_doc"] is True and r.json()["result"]["ver_no"] == 1
    doc_seq = r.json()["result"]["doc_seq"]
    with db() as s:
        d = s.get(DvDoc, doc_seq)
        assert (d.title, d.content, d.task_seq, d.kind_seq, d.created_by, d.is_required) == ("용접기록_1.pdf", "용접기록_1.pdf", world["weld"], kind_seq(s, "용접 기록"), world["dev"], True)
        assert (d.sec_grade, d.eval_cd) == (code("1008", "사내"), code("4031", "미평가"))
    r2 = act(dev, P18, "upload", key, file_name="용접기록_2.pdf", file_data=b64(b"B"))
    assert r2.json()["result"]["created_doc"] is False and r2.json()["result"]["doc_seq"] == doc_seq
    same = act(dev, P18, "upload", key, file_name="용접기록_1.pdf", file_data=b64(b"A2"))
    assert same.status_code == 409 and same.json()["code"] == "same_name"
    v2 = act(dev, P18, "upload", key, file_name="용접기록_1.pdf", file_data=b64(b"A2"), as_new_version=True)
    assert v2.json()["result"]["ver_no"] == 2
    got = tab(dev, world["weld"])
    assert [(f["file_name"], f["ver"]) for f in got["sheets"]["files"]["rows"]] == [("용접기록_1.pdf", "v2"), ("용접기록_2.pdf", "v1")]
    assert got["head"]["required_text"] == "필수 산출물: 용접 기록 — 등록됨"
    with db() as s:
        k = kind_seq(s, "NDE 보고서")
    other = act(dev, P18, "upload", key, kind_seq=k, file_name="rt.pdf", file_data=b64(b"R"))  # 다른 분류는 다른 글
    assert other.json()["result"]["created_doc"] is True and other.json()["result"]["doc_seq"] != doc_seq
    with db() as s:
        assert s.get(DvDoc, other.json()["result"]["doc_seq"]).is_required is False  # 지정 종류가 아니라 필수 글이 아니다


def test_5_17_upload_rules(db, world, login_as):
    """# 04 5.17·8.3: 올리기 — 분류도 지정 종류도 없으면 422, 담당이 아닌 팀원·조회는 403, 담당 협력업체·PM은 가능, 잘못된 파일(실행 파일·base64)은 422."""
    ok = lambda who, task, **kw: act(login_as(who), P18, "upload", {"task_seq": world[task]}, file_name=kw.pop("file_name", "a.pdf"), file_data=kw.pop("file_data", b64(b"x")), **kw)  # noqa: E731
    assert ok("dvdev", "free").status_code == 422  # free 작업은 지정 종류가 없다
    with db() as s:
        k = kind_seq(s, "회의록")
    assert ok("dvdev", "free", kind_seq=k).status_code == 200
    assert ok("dvdev", "draw").status_code == 403 and ok("dvview", "weld").status_code == 403 and ok("dvpmo", "weld").status_code == 403
    assert ok("dvpar", "weld").status_code == 200 and ok("dvpm", "draw", file_name="b.dwg").status_code == 200
    assert ok("dvdev", "weld", file_name="x.exe").status_code == 422 and ok("dvdev", "weld", file_data="***").status_code == 422
    assert ok("dvout", "weld").status_code == 403


def test_5_17_remove_only_my_files_before_actual_approved(db, world, login_as):
    """# 04 5.17: 삭제는 내가 올린 파일만(남의 파일은 PM이라도 403), 작업 실적이 승인되기 전에만(409)."""
    dev = login_as("dvdev")
    key = {"task_seq": world["weld"]}
    act(dev, P18, "upload", key, file_name="mine.pdf", file_data=b64(b"1"))
    act(login_as("dvpar"), P18, "upload", key, file_name="partner.pdf", file_data=b64(b"2"))
    by = {f["file_name"]: f for f in tab(dev, world["weld"])["sheets"]["files"]["rows"]}
    assert (by["mine.pdf"]["can_remove"], by["partner.pdf"]["can_remove"]) == (True, False)
    assert act(dev, P18, "remove", key, [{"file_seq": by["partner.pdf"]["file_seq"]}]).status_code == 403
    assert act(login_as("dvpm"), P18, "remove", key, [{"file_seq": by["mine.pdf"]["file_seq"]}]).status_code == 403
    assert act(dev, P18, "remove", key, []).status_code == 422
    with db() as s:
        s.get(WbTask, world["weld"]).act_src_req_seq = 11  # 실적이 승인되었다
    assert act(dev, P18, "remove", key, [{"file_seq": by["mine.pdf"]["file_seq"]}]).status_code == 409
    assert all(not f["can_remove"] for f in tab(dev, world["weld"])["sheets"]["files"]["rows"])
    with db() as s:
        s.get(WbTask, world["weld"]).act_src_req_seq = None
    assert act(dev, P18, "remove", key, [{"file_seq": by["mine.pdf"]["file_seq"]}]).status_code == 200
    assert [f["file_name"] for f in tab(dev, world["weld"])["sheets"]["files"]["rows"]] == ["partner.pdf"]
    with db() as s:
        assert s.scalars(select(DvFile).where(DvFile.file_name == "mine.pdf")).one().is_deleted is True  # 저장소에는 남는다


def test_5_17_jumps_to_04_15(db, world, login_as):
    """# 04 5.17: [산출물 등록]은 04-15 새 문서를 작업이 채워진 채 연다(지정 종류가 기본, 등급·출처 기본값, 필수 Y). 담당이 아니면 403. 파일 줄을 두 번 누르면 그 글."""
    dev = login_as("dvdev")
    r = dev.post(f"{P18}/jump/new_doc", json={"rows": [{"task_seq": world["weld"]}]}).json()
    h = r["init"]["head"]
    assert r["program_id"] == "04-15" and (h["pjt_seq"], h["task_seq"], h["kind_cd"], h["required_text"], h["task_nm"]) == (
        world["pjt"], world["weld"], "용접 기록", "Y", "4.5.3 [2호기] 고압 모듈 용접")
    assert (h["sec_grade"], h["data_origin"]) == (code("1008", "사내"), code("1009", "자사"))
    assert dev.post(f"{P18}/jump/new_doc", json={"rows": [{"task_seq": world["draw"]}]}).status_code == 403
    hd = login_as("dvdev2").post(f"{P18}/jump/new_doc", json={"rows": [{"task_seq": world["draw"]}]}).json()["init"]["head"]
    assert (hd["kind_cd"], hd["sec_grade"], hd["required_text"]) == ("제작도면", code("1008", "대외비"), "N")  # 종류 기본 등급이 프로젝트 등급보다 높다
    a = mkdoc(db, world, by="dev", files={"w.pdf": b"x"})
    assert dev.post(f"{P18}/jump/open_doc", json={"rows": [{"doc_seq": a}]}).json() == {"program_id": "04-15", "key": {"doc_seq": a}}
    assert dev.post(f"{P18}/jump/open_doc", json={"rows": []}).status_code == 422
    # 04-15에서 이 init 그대로 저장하면 등록된다
    head = {**h, "_state": "A", "title": "새 용접 기록"}
    saved = dev.post(f"{P15}/save", json={"head": head, "sheets": {}})
    assert saved.status_code == 200
    with db() as s:
        assert s.get(DvDoc, saved.json()["key"]["doc_seq"]).task_seq == world["weld"]
    _ = (deliv, base64, pytest)
