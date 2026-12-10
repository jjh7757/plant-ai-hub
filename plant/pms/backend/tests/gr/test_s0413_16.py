"""04-13 프로젝트 산출물, 04-14 산출물(프로젝트 안), 04-15 산출물 등록·상세, 04-16 파일 버전 이력 (04 5.12~5.15절, 8.1~8.3절): 정의·조회조건·보이는 범위·규칙(403·409·422)."""

import base64
import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.gr import deliv
from pms.modules.gr.models import DvAcl, DvComment, DvDoc, DvDownloadLog, DvFile, DvFileVer
from pms.modules.pj.models import WbTask

from .dvkit import P13, P14, P15, P16, P17, act, b64, kind_seq, mkdoc, q, rows, store, world  # noqa: F401
from .grkit import bump, items, recipients

TODAY = clock.today()


def labels(cols):
    return [f["label"] for f in cols if not f.get("hidden")]


def leaves(n):
    return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]


def pids(r):
    return {x["doc_seq"] for x in rows(r)}


def head_of(c, doc_seq):
    r = q(c, P15, key={"doc_seq": doc_seq})
    assert r.status_code == 200, r.text
    return r.json()["head"]


# ---------------------------------------------------------------- 정의 (5.12·5.13절, 8.1절)


def test_5_12_def_04_13_names_conditions_columns_badges(world, login_as):
    """# 04 5.12·8.1: 04-13의 이름·메뉴코드·조회조건·열 이름·건수 배지는 설계서 글자 그대로다. `PRJ03`: 일반·PMO·PM도 연다."""
    c = login_as("dvdev")
    d = c.get(f"{P13}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("프로젝트 산출물", "PRJ03")
    assert labels(d["cond"]) == ["프로젝트", "STAGE", "산출물 종류", "필수산출물", "등록자", "등록일", "등록일", "등급", "평가"]
    assert labels(d["sheets"][0]["columns"]) == ["프로젝트 명", "작업", "필수산출물", "산출물 종류", "제목", "파일 수", "최신 버전", "평가", "등급", "등록자", "생성일", "수정일"]
    assert [b["label"] for b in d["badges"]] == ["필수산출물", "평가 대기"]
    assert d["badges"][1]["cond"]["eval_cd"] == code("4031", "미평가")
    assert {j["id"] for j in d["jumps"]} == {"open", "new"} and [a["id"] for a in d["actions"]] == ["bulk_download"]
    menu = c.get("/api/v1/pms/sy/menu").json()["menu"]
    assert any(n.get("program_id") == "04-13" for m in menu for n in leaves(m))
    assert not any(n.get("program_id") in ("04-15", "04-16") for m in menu for n in leaves(m))  # 상세·이력 창은 메뉴에 없다


def test_8_1_menu_permissions_for_deliverable_screens(world, login_as, make_user):
    """# 04 8.1: 04-13(`PRJ03`)은 보안감사·협력업체가 못 연다(403). 04-14~04-16(`PIN11`)은 협력업체도 연다. 04-17(`SET09`)은 시스템 관리자·PMO만. 보안감사는 04-13·04-17을 못 연다."""
    make_user("dvaud", ["AUDIT"])
    assert login_as("dvaud").get(f"{P13}/def").status_code == 403
    assert login_as("dvpar").get(f"{P13}/def").status_code == 403
    for base in (P14, P15, P16):
        assert login_as("dvpar").get(f"{base}/def").status_code == 200, base
        pass  # 보안감사가 프로젝트 안 메뉴(PIN)를 받는 것은 01 seed(8.1절 문단 "PARTNER를 뺀 모든 그룹")의 일이라 여기서 단정하지 않는다
    assert login_as("dvdev").get(f"{P17}/def").status_code == 403 and login_as("dvaud").get(f"{P17}/def").status_code == 403
    assert login_as("dvpm").get(f"{P17}/def").status_code == 403
    for who in ("dvsys", "dvpmo"):
        assert login_as(who).get(f"{P17}/def").status_code == 200, who


# ---------------------------------------------------------------- 04-13 목록 (5.12절, 8.2절)


def test_8_2_list_is_filtered_by_visible_projects_and_locks(db, world, login_as):
    """# 04 8.2·5.12: 목록은 `visible_projects`로 거른다. 프로젝트 밖의 사람은 못 보고, 전사 범위(PMO 그룹)는 보되 파일은 못 연다(`locked`). 통제기술은 지정되지 않으면 잠긴다."""
    a = mkdoc(db, world, by="pm", title="사내 글", files={"a.pdf": b"x"})
    sec = mkdoc(db, world, by="pm", task=None, title="통제", kind="라이선서 설계 기준서", files={"s.pdf": b"s"})
    with db() as s:
        o = deliv.create_doc(s, user_seq=world["pm2"], pjt_seq=world["other"], kind_seq=kind_seq(s, "회의록"), title="남의 글")
        other = o.doc_seq
    by = lambda who: {r["doc_seq"]: r for r in rows(q(login_as(who), P13))}  # noqa: E731
    dev = by("dvdev")
    assert set(dev) == {a, sec} and dev[a]["locked"] is False and dev[sec]["locked"] is True  # 팀원이지만 열람 지정이 아니다
    assert by("dvout") == {} and set(by("dvpm2")) == {other}
    pm = by("dvpm")
    assert pm[sec]["locked"] is False and set(pm) == {a, sec}
    rng = by("dvrange")  # PMO 그룹, 프로젝트 역할 없음(전사 범위)
    assert {k for k in rng if k in {a, sec, other}} == {a, sec, other} and all(r["locked"] for r in rng.values())  # 전사 범위로 목록은 보되 역할이 없어 모두 잠긴다
    assert q(login_as("dvout"), P13, {"pjt_seq": world["pjt"]}).json()["sheets"]["sheet1"]["rows"] == []  # 프로젝트를 지정해도 새지 않는다


def test_5_12_row_values_and_columns(db, world, login_as):
    """# 04 5.12: 행의 값 — 프로젝트 명·작업·필수산출물 Y/N·종류·제목·파일 수·최신 버전·평가(파일없음·—·평가 이름)·등급·등록자."""
    a = mkdoc(db, world, by="dev", title="용접 기록 1", files={"w.pdf": b"1", "w2.pdf": b"2"})
    b = mkdoc(db, world, by="pm", task="draw", title="제작도면", files={"d.dwg": b"1"})
    e = mkdoc(db, world, by="pm", task="draw", title="파일 없는 도면")
    m = mkdoc(db, world, by="pm", task=None, kind="회의록", title="회의록", files={"m.pdf": b"1"})
    with db() as s:
        f = s.scalars(select(DvFile).where(DvFile.owner_key == str(a))).first()
        from pms.modules.gr import services as gr

        gr.file_put(s, owner_kind="산출물", owner_key=a, file_name="w.pdf", data=b"3", file_seq=f.file_seq)
        deliv.evaluate(s, doc_seq=b, eval_cd="적합", evaluator_user_seq=world["pm"])
    got = {r["doc_seq"]: r for r in rows(q(login_as("dvpm"), P13))}
    r = got[a]
    assert (r["pjt_name"], r["task_label"], r["required_yn"], r["kind_name"], r["title"], r["file_cnt"], r["latest_ver"], r["eval_text"]) == (
        "청솔 산출물", "453 4.5.3 [2호기] 고압 모듈 용접", "Y", "용접 기록", "용접 기록 1", 2, "v2", "미평가")
    assert (r["sec_grade"], r["created_by_name"] is not None, r["created_at"] is not None, r["modified_at"] is not None) == (code("1008", "사내"), True, True, True)
    assert (got[b]["eval_text"], got[b]["required_yn"], got[b]["kind_name"]) == ("적합", "N", "제작도면")
    assert (got[e]["eval_text"], got[e]["file_cnt"], got[e]["latest_ver"]) == ("파일없음", 0, None)
    assert (got[m]["task_label"], got[m]["eval_text"], got[m]["required_yn"]) == ("(프로젝트 공통)", "—", "N")


def test_5_12_filters_and_badges(db, world, login_as):
    """# 04 5.12: 조회조건 — 프로젝트·STAGE·산출물 종류·필수산출물(Y/N)·등록자·등록일 기간·등급·평가. 배지는 필수산출물·평가 대기 글 수."""
    w = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"1"})  # 제작 STAGE, 필수, 사내, 미평가
    d = mkdoc(db, world, by="dev2", task="draw", title="도면", files={"d.dwg": b"1"})  # 설계 STAGE, 일반, 대외비(종류 기본), 미평가
    m = mkdoc(db, world, by="pm", task=None, kind="회의록", title="회의", files={"m.pdf": b"1"})  # 공통
    with db() as s:
        deliv.evaluate(s, doc_seq=d, eval_cd="부적합", evaluator_user_seq=world["pm"])
        stage = lambda n: s.scalar(select(WbTask.stage_seq).where(WbTask.task_seq == world[n]))  # noqa: E731
        st_make, st_design = stage("weld"), stage("draw")
    c = login_as("dvpm")
    got = lambda cond: pids(q(c, P13, cond))  # noqa: E731
    assert got({"pjt_seq": world["pjt"]}) == {w, d, m} and got({"pjt_seq": world["other"]}) == set()
    assert got({"stage_seq": st_make}) == {w} and got({"stage_seq": st_design}) == {d}
    assert got({"kind_seq": kind_seq_of(db, "회의록")}) == {m}
    assert got({"required_yn": "Y"}) == {w} and got({"required_yn": "N"}) == {d, m}
    assert got({"reg_user_seq": world["dev"]}) == {w} and got({"reg_user_seq": world["pm"]}) == {m}
    assert got({"created_from": str(TODAY), "created_to": str(TODAY)}) == {w, d, m}
    assert got({"created_from": str(TODAY + timedelta(days=1))}) == set() and got({"created_to": str(TODAY - timedelta(days=1))}) == set()
    assert got({"sec_grade": code("1008", "대외비")}) == {d} and got({"eval_cd": code("4031", "미평가")}) == {w}
    assert got({"eval_cd": code("4031", "부적합")}) == {d}
    b = q(c, P13, {"pjt_seq": world["pjt"]}).json()["badges"]
    assert b == {"required": 1, "eval_wait": 1}
    assert q(c, P13, {"required_yn": "Y", "eval_cd": code("4031", "부적합")}).json()["badges"] == {"required": 1, "eval_wait": 1}  # 배지가 덮는 조건은 건수에서 뺀다


def kind_seq_of(db, name):
    with db() as s:
        return kind_seq(s, name)


def test_5_12_new_and_open_jumps(db, world, login_as):
    """# 04 5.12: 행을 두 번 누르면 04-15 그 글, [산출물 등록]은 04-15 새 문서(프로젝트는 04-15에서 고른다)."""
    a = mkdoc(db, world, files={"a.pdf": b"x"})
    c = login_as("dvdev")
    assert c.post(f"{P13}/jump/open", json={"rows": [{"doc_seq": a}]}).json() == {"program_id": "04-15", "key": {"doc_seq": a}}
    assert c.post(f"{P13}/jump/open", json={"rows": []}).status_code == 422
    r = c.post(f"{P13}/jump/new", json={"rows": []}).json()
    assert r["program_id"] == "04-15" and r["init"]["head"]["pjt_seq"] is None and r["init"]["head"]["created_by_name"]


def test_5_12_bulk_download_action(db, world, login_as):
    """# 04 5.12: [일괄 다운로드]는 압축 한 개(`data_b64`)를 돌려준다. 통제기술은 빼고 알리며, 대외비 이상이면 사유가 필요하다(409), 파일을 열 수 없는 사람은 403."""
    a = mkdoc(db, world, by="pm", title="사내", files={"a.pdf": b"AAA"})
    b = mkdoc(db, world, by="pm", task="draw", title="대외비", files={"b.dwg": b"BBB"})  # 제작도면 기본 등급이 대외비
    t = mkdoc(db, world, by="pm", task=None, kind="라이선서 설계 기준서", title="통제", files={"t.pdf": b"TTT"})
    pm = login_as("dvpm")
    r = act(pm, P13, "bulk_download", rows_=[{"doc_seq": a}, {"doc_seq": t}])
    assert r.status_code == 200 and "통제기술 산출물 1건은 개별로 내려받으세요" in r.json()["message"]
    res = r.json()["result"]
    z = zipfile.ZipFile(io.BytesIO(base64.b64decode(res["data_b64"])))
    assert [z.read(n) for n in z.namelist()] == [b"AAA"] and res["file_count"] == 1 and res["skipped_controlled"] == 1 and res["content_type"] == "application/zip"
    r = act(pm, P13, "bulk_download", rows_=[{"doc_seq": a}, {"doc_seq": b}])
    assert r.status_code == 409 and r.json()["code"] == "reason_required"
    ok = act(pm, P13, "bulk_download", rows_=[{"doc_seq": a}, {"doc_seq": b}], reason="발주처 제출")
    assert ok.status_code == 200 and ok.json()["result"]["file_count"] == 2
    with db() as s:
        logs = s.scalars(select(DvDownloadLog).where(DvDownloadLog.via == "BULK")).all()
        assert len(logs) == 3 and {x.user_seq for x in logs} == {world["pm"]}
    assert act(login_as("dvrange"), P13, "bulk_download", rows_=[{"doc_seq": a}]).status_code == 403  # DV_OPEN이 없다
    assert act(pm, P13, "bulk_download", rows_=[]).status_code == 422


def test_7_4_excel_download_of_the_list(db, world, login_as):
    """# 04 5.12: [엑셀 다운로드]는 PMS 공통 엑셀 검사(01 7.4절)를 거친다 — 사내 등급 프로젝트는 허용."""
    mkdoc(db, world, files={"a.pdf": b"x"})
    r = login_as("dvdev").get(f"{P13}/excel", params={"cond": '{"pjt_seq": %d}' % world["pjt"]})
    assert r.status_code == 200 and r.content[:2] == b"PK"


# ---------------------------------------------------------------- 04-14 프로젝트 안 (5.13절)


def test_5_13_def_and_access_of_04_14(db, world, login_as):
    """# 04 5.13: 04-14는 프로젝트가 필수 조회조건이고 프로젝트 열이 없다. 프로젝트를 볼 수 없으면 403. 협력업체도 프로젝트 안 산출물 메뉴는 받는다."""
    c = login_as("dvdev")
    d = c.get(f"{P14}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("산출물 (프로젝트 안)", "PIN11") and d["cond"][0]["required"] is True
    assert "프로젝트 명" not in labels(d["sheets"][1]["columns"]) and [s["id"] for s in d["sheets"]] == ["tree", "sheet1"]
    assert q(c, P14, {"pjt_seq": world["other"]}).status_code == 403
    assert q(login_as("dvout"), P14, {"pjt_seq": world["pjt"]}).status_code == 403
    assert q(login_as("dvpar"), P14, {"pjt_seq": world["pjt"]}).status_code == 200


def test_5_13_tree_subtree_and_summary(db, world, login_as):
    """# 04 5.13: 왼쪽 WBS 트리에서 행을 고르면 그 행과 하위 작업의 산출물만 보인다(프로젝트 행이면 공통 글도). 위 요약 `필수 산출물 n건 중 등록 m건`·`평가 대기 k건`."""
    from pms.modules.pj.models import WbTask as T

    with db() as s:  # 프로젝트 행(root) 아래에 네 작업을 두고, 용접 작업 아래에 하위 작업을 둔다
        from ..pj.pjkit import root as mkroot

        top = mkroot(s, world["pjt"], "시험 WBS")
        for n in ("weld", "draw", "free", "key"):
            s.get(T, world[n]).parent_seq = top.task_seq
        s.flush()
        parent = s.get(T, world["weld"])
        child = T(task_key="00000000-0000-0000-0000-0000000000cc", pjt_seq=world["pjt"], parent_seq=parent.task_seq, sort_no=1, depth=3, disp_id=4531, task_name="하위 작업",
                  task_type_cd=code("2004", "TASK"))
        s.add(child)
        s.flush()
        child_seq = child.task_seq
    w = mkdoc(db, world, by="pm", task="weld", title="용접", files={"w.pdf": b"1"})
    d = mkdoc(db, world, by="pm", task="draw", title="도면", files={"d.dwg": b"1"})
    m = mkdoc(db, world, by="pm", task=None, kind="회의록", title="공통")
    with db() as s:
        from pms.modules.gr import services as gr

        sub = deliv.create_doc(s, user_seq=world["pm"], pjt_seq=world["pjt"], kind_seq=kind_seq(s, "회의록"), title="하위 글", task_seq=child_seq)
        sub_seq = sub.doc_seq
        _ = gr
    c = login_as("dvpm")
    r = q(c, P14, {"pjt_seq": world["pjt"]})
    assert pids(r) == {w, d, m, sub_seq}
    tree = r.json()["sheets"]["tree"]["rows"]
    assert tree[0]["level"] == 0 and any(x["task_seq"] == child_seq and x["level"] > 1 and x["task_name"].strip() == "하위 작업" for x in tree)
    assert {x["task_seq"] for x in tree} >= {world["weld"], world["draw"], world["free"], world["key"]}
    p = q(c, P14, {"pjt_seq": world["pjt"]}, key={"task_seq": world["weld"]}, **{"from": "tree"}).json()  # 트리에서 고른 조회는 문서 시트만 바꾼다
    assert {x["doc_seq"] for x in p["sheets"]["sheet1"]["rows"]} == {w, sub_seq} and "tree" not in p["sheets"]
    root = tree[0]["task_seq"]
    assert pids(q(c, P14, {"pjt_seq": world["pjt"]}, key={"task_seq": root})) == {w, d, m, sub_seq}
    assert pids(q(c, P14, {"pjt_seq": world["pjt"]}, key={"task_seq": world["draw"]})) == {d}
    # 요약: 필수 대상 작업은 weld(용접 기록 지정)·free(주요)·key(Key) 셋 — weld만 등록
    head = r.json()["head"]
    assert head["summary_text"] == "필수 산출물 3건 중 등록 1건 · 평가 대기 2건" and head["pjt_no"] == "DV-1"
    assert r.json()["badges"]["eval_wait"] == 2  # 도면(제작도면)과 용접 기록이 미평가, 파일이 있는 글만
    assert pids(q(c, P14, {"pjt_seq": world["pjt"], "required_yn": "Y"})) == {w}


def test_5_13_new_jump_needs_upload_right(db, world, login_as):
    """# 04 5.13: [산출물 등록]은 프로젝트가 채워진 채 04-15를 연다. 산출물을 올릴 수 없는 역할(조회)은 403."""
    r = login_as("dvdev").post(f"{P14}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).json()
    assert r["program_id"] == "04-15" and r["init"]["head"]["pjt_seq"] == world["pjt"] and r["init"]["head"]["pjt_no"] == "DV-1"
    assert r["init"]["head"]["sec_grade"] == code("1008", "사내") and r["init"]["head"]["data_origin"] == code("1009", "자사")
    assert login_as("dvview").post(f"{P14}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).status_code == 403
    assert login_as("dvdev").post(f"{P14}/jump/new", json={"rows": []}).status_code == 422


# ---------------------------------------------------------------- 04-15 등록·상세 (5.14절)


def new_head(w, **kw):
    h = {"_state": "A", "pjt_seq": w["pjt"], "kind_seq": None, "title": "새 산출물", "sec_grade": code("1008", "사내"), "data_origin": code("1009", "자사")}
    h.update(kw)
    return h


def test_5_14_save_new_doc_and_row_conditions(db, world, login_as):
    """# 04 5.14·8.3: 새 산출물 저장 — 등록 성공(`doc_seq`), 팀원은 담당 작업만(403), 조회·프로젝트 밖은 403, 제목·종류·등급 필수(422)."""
    with db() as s:
        k_weld, k_mem = kind_seq(s, "용접 기록"), kind_seq(s, "회의록")
    dev = login_as("dvdev")
    r = dev.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k_weld, task_seq=world["weld"]), "sheets": {}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    with db() as s:
        d = s.get(DvDoc, key["doc_seq"])
        assert (d.created_by, d.title, d.is_required, d.eval_cd) == (world["dev"], "새 산출물", True, code("4031", "미평가"))
    assert dev.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k_weld, task_seq=world["draw"]), "sheets": {}}).status_code == 403  # 남의 담당 작업
    assert dev.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k_mem, task_seq=None), "sheets": {}}).status_code == 403  # 공통 글은 PM만
    assert login_as("dvpm").post(f"{P15}/save", json={"head": new_head(world, kind_seq=k_mem, task_seq=None), "sheets": {}}).status_code == 200
    for who in ("dvview", "dvout", "dvpmo"):
        assert login_as(who).post(f"{P15}/save", json={"head": new_head(world, kind_seq=k_weld, task_seq=world["weld"]), "sheets": {}}).status_code == 403, who
    bad = login_as("dvpm").post(f"{P15}/save", json={"head": new_head(world, kind_seq=None, title=""), "sheets": {}})
    assert bad.status_code == 422 and {e["field"] for e in bad.json()["errors"]} >= {"kind_seq", "title"}


def test_7_10_save_rejects_lower_grade_and_licensor_origin(db, world, login_as):
    """# 04 7.10: 등급은 프로젝트·종류 기본 등급 아래로 못 낮추고(422 `sec_grade`), 출처가 라이선서 제공이면 통제기술이어야 한다."""
    with db() as s:
        k = kind_seq(s, "승인도면")
    pm = login_as("dvpm")
    r = pm.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k, sec_grade=code("1008", "사내")), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sec_grade"
    r = pm.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k, sec_grade=code("1008", "대외비"), data_origin=code("1009", "라이선서 제공")), "sheets": {}})
    assert r.status_code == 422 and "통제기술" in r.json()["message"]
    ok = pm.post(f"{P15}/save", json={"head": new_head(world, kind_seq=k, sec_grade=code("1008", "통제기술"), data_origin=code("1009", "라이선서 제공")), "sheets": {}})
    assert ok.status_code == 200


def test_5_14_query_head_flags_by_role(db, world, login_as):
    """# 04 5.14·8.3: 상세의 머리 — 지금 사람이 할 수 있는 일(`can_*`)이 역할로 달라진다. 서버는 어느 요청이든 다시 판정한다."""
    d = mkdoc(db, world, by="dev", title="용접 기록", files={"w.pdf": b"x"})
    h = head_of(login_as("dvdev"), d)
    assert (h["title"], h["pjt_no"], h["kind_cd"], h["task_cd"], h["required_text"], h["created_by_name"] is not None) == ("용접 기록", "DV-1", "용접 기록", 453, "Y", True)
    assert (h["can_edit"], h["can_upload"], h["can_download"], h["can_delete"], h["can_evaluate"], h["can_log"], h["locked"]) == (True, True, True, True, False, False, False)
    h = head_of(login_as("dvpm"), d)
    assert (h["can_edit"], h["can_evaluate"], h["can_log"], h["can_delete"]) == (True, True, True, True)
    h = head_of(login_as("dvdev2"), d)
    assert (h["can_edit"], h["can_upload"], h["can_delete"], h["can_download"]) == (False, False, False, True)  # 담당이 아닌 팀원: 읽기·내려받기만
    h = head_of(login_as("dvview"), d)
    assert (h["can_edit"], h["can_upload"], h["can_download"]) == (False, False, True)  # 조회 역할은 열 수 있다(DV_OPEN ○)
    h = head_of(login_as("dvrange"), d)
    assert (h["can_download"], h["locked"], h["can_upload"]) == (False, True, False)  # 범위 조회는 목록만
    assert head_of(login_as("dvsys"), d)["can_log"] is True  # 시스템 관리자도 내려받기 기록을 본다
    assert q(login_as("dvout"), P15, key={"doc_seq": d}).status_code == 403
    assert q(login_as("dvpm"), P15, key={"doc_seq": 424242}).status_code == 404 and q(login_as("dvpm"), P15).json()["head"] is None


def test_8_2_controlled_doc_shows_title_only(db, world, login_as):
    """# 04 8.2: 통제기술 산출물을 열람 지정자·등록자·PM이 아닌 사람이 열면 제목만 보인다(내용·파일·댓글 비움). 열람 지정 표는 등록자·PM에게만."""
    d = mkdoc(db, world, by="dev", task=None if False else "weld", kind="라이선서 설계 기준서", title="라이선서 기준", content="비밀 내용", files={"기준.pdf": b"secret"})
    with db() as s:
        from pms.modules.gr import services as gr

        gr.comment_add(s, owner_kind="DVDOC", owner_key=d, pjt_seq=None, body="검토 중", user_seq=world["dev"])
    r = q(login_as("dvdev2"), P15, key={"doc_seq": d}).json()
    assert r["head"]["title"] == "라이선서 기준" and r["head"]["content"] is None and r["head"]["blocked"] is True and r["head"]["can_download"] is False
    assert (r["sheets"]["files"]["rows"], r["sheets"]["comments"]["rows"], r["sheets"]["acl"]["rows"]) == ([], [], [])
    own = q(login_as("dvdev"), P15, key={"doc_seq": d}).json()
    assert own["head"]["content"] == "비밀 내용" and len(own["sheets"]["files"]["rows"]) == 1 and own["head"]["show_acl"] is True
    assert [(x["user_seq"], x["is_fixed"]) for x in own["sheets"]["acl"]["rows"]] == [(world["dev"], True), (world["pm"], True)]
    assert q(login_as("dvpm"), P15, key={"doc_seq": d}).json()["head"]["content"] == "비밀 내용"
    assert act(login_as("dvdev2"), P15, "file_download", {"doc_seq": d}, [{"file_seq": own["sheets"]["files"]["rows"][0]["file_seq"]}]).status_code == 403
    assert act(login_as("dvdev2"), P15, "comment_add", {"doc_seq": d}, body="끼어들기").status_code == 403


def test_8_2_acl_saved_through_the_acl_sheet(db, world, login_as):
    """# 04 5.14·8.3: 열람 지정은 시트 `acl`의 추가·삭제를 저장에서 처리한다 — 등록자·PM만, 통제기술 글만. 지정되면 열 수 있다."""
    d = mkdoc(db, world, by="dev", kind="라이선서 설계 기준서", title="기준", files={"기준.pdf": b"secret"})
    plain = mkdoc(db, world, by="dev", title="사내", files={"a.pdf": b"x"})
    dev = login_as("dvdev")
    def save(c, doc_seq, acl):
        h = head_of(dev, doc_seq)
        return c.post(f"{P15}/save", json={"head": {**h, "_state": "U"}, "sheets": {"acl": acl}})
    assert save(dev, plain, [{"_state": "A", "user_seq": world["dev2"]}]).status_code == 409  # 통제기술이 아니면 열람 지정이 없다
    assert save(login_as("dvdev2"), d, [{"_state": "A", "user_seq": world["dev2"]}]).status_code == 403
    assert save(dev, d, [{"_state": "A", "user_seq": world["dev2"]}]).status_code == 200
    f = head_of(dev, d) and q(dev, P15, key={"doc_seq": d}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    assert act(login_as("dvdev2"), P15, "file_download", {"doc_seq": d}, [{"file_seq": f}]).status_code == 200
    assert {x["user_seq"] for x in q(dev, P15, key={"doc_seq": d}).json()["sheets"]["acl"]["rows"]} == {world["dev"], world["pm"], world["dev2"]}
    assert save(login_as("dvpm"), d, [{"_state": "D", "user_seq": world["dev2"]}]).status_code == 200  # PM도 지정을 해제한다
    with db() as s:
        assert s.scalars(select(DvAcl).where(DvAcl.doc_seq == d)).all() == []


def test_5_14_update_rules_lock_and_project(db, world, login_as):
    """# 04 5.14·8.3: 수정은 등록자·PM만(403), 낡은 화면은 409(`updated_at`), 프로젝트는 못 바꾼다(422), 등급은 못 내린다(422)."""
    d = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"x"})
    dev = login_as("dvdev")
    h = head_of(dev, d)
    ok = dev.post(f"{P15}/save", json={"head": {**h, "title": "새 제목", "_state": "U"}, "sheets": {}})
    assert ok.status_code == 200 and ok.json()["key"] == {"doc_seq": d}
    with db() as s:
        assert s.get(DvDoc, d).title == "새 제목"
    bump(db, DvDoc, d)
    assert dev.post(f"{P15}/save", json={"head": {**h, "title": "낡은 화면", "_state": "U"}, "sheets": {}}).status_code == 409
    h = head_of(dev, d)
    assert login_as("dvdev2").post(f"{P15}/save", json={"head": {**h, "title": "x", "_state": "U"}, "sheets": {}}).status_code == 403
    assert login_as("dvpm").post(f"{P15}/save", json={"head": {**h, "title": "PM이 고침", "_state": "U"}, "sheets": {}}).status_code == 200
    h = head_of(dev, d)
    assert dev.post(f"{P15}/save", json={"head": {**h, "pjt_seq": world["other"], "_state": "U"}, "sheets": {}}).status_code == 422
    r = dev.post(f"{P15}/save", json={"head": {**h, "sec_grade": code("1008", "공개"), "_state": "U"}, "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sec_grade"
    up = dev.post(f"{P15}/save", json={"head": {**h, "sec_grade": code("1008", "대외비"), "_state": "U"}, "sheets": {}})
    assert up.status_code == 200


def test_4_5_delete_screen_rules(db, world, login_as):
    """# 04 4.5·8.3: [삭제]는 등록자·PM만(403), 실적이 승인된 작업의 글은 지울 수 없다(409)."""
    d = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"x"})
    e = mkdoc(db, world, by="pm", task="draw", title="도면")
    assert login_as("dvdev2").post(f"{P15}/delete", json={"key": {"doc_seq": d}}).status_code == 403
    with db() as s:
        s.get(WbTask, world["weld"]).act_src_req_seq = 3
    assert login_as("dvdev").post(f"{P15}/delete", json={"key": {"doc_seq": d}}).status_code == 409
    assert login_as("dvpm").post(f"{P15}/delete", json={"key": {"doc_seq": e}}).status_code == 200
    assert q(login_as("dvpm"), P15, key={"doc_seq": e}).status_code == 404  # 지운 글은 화면에서 사라진다
    with db() as s:
        assert s.get(DvDoc, e).is_deleted is True and s.get(DvDoc, d).is_deleted is False


def test_5_14_file_add_version_download_and_remove(db, world, login_as):
    """# 04 5.14 규칙 1: 파일 올리기(v1)·같은 이름이면 409 `same_name`→`as_new_version`으로 v2·[새 버전]·내려받기(`data_b64`)·삭제. 잘못된 base64는 422."""
    d = mkdoc(db, world, by="dev", title="용접", files={})
    dev = login_as("dvdev")
    key = {"doc_seq": d}
    r = act(dev, P15, "file_add", key, file_name="w.pdf", file_data=b64(b"first"))
    assert r.status_code == 200 and r.json()["result"]["ver_no"] == 1
    same = act(dev, P15, "file_add", key, file_name="W.pdf", file_data=b64(b"second"))
    assert same.status_code == 409 and same.json()["code"] == "same_name" and "새 버전으로 올릴까요" in same.json()["message"]
    v2 = act(dev, P15, "file_add", key, file_name="w.pdf", file_data=b64(b"second"), as_new_version=True)
    assert v2.status_code == 200 and v2.json()["result"]["ver_no"] == 2
    files = q(dev, P15, key=key).json()["sheets"]["files"]["rows"]
    assert [(f["file_name"], f["ver"], f["can_remove"]) for f in files] == [("w.pdf", "v2", True)]
    fseq = files[0]["file_seq"]
    v3 = act(dev, P15, "file_version", key, [{"file_seq": fseq}], file_name="w.pdf", file_data=b64(b"third"), ver_memo="정정")
    assert v3.status_code == 200 and v3.json()["result"]["ver_no"] == 3
    got = act(dev, P15, "file_download", key, [{"file_seq": fseq}])
    assert got.status_code == 200 and base64.b64decode(got.json()["result"]["data_b64"]) == b"third" and got.json()["result"]["file_name"] == "w.pdf"
    assert base64.b64decode(act(dev, P15, "file_view", key, [{"file_seq": fseq}]).json()["result"]["data_b64"]) == b"third"
    with db() as s:
        assert [x.via for x in s.scalars(select(DvDownloadLog).order_by(DvDownloadLog.log_seq))] == ["SINGLE", "PREVIEW"]
    assert act(dev, P15, "file_add", key, file_name="x.pdf", file_data="***").status_code == 422
    assert act(dev, P15, "file_add", key, file_name="x.exe", file_data=b64(b"x")).status_code == 422  # 실행 파일
    assert act(dev, P15, "file_download", key, []).status_code == 422
    assert act(login_as("dvdev2"), P15, "file_add", key, file_name="n.pdf", file_data=b64(b"x")).status_code == 403  # 담당이 아닌 팀원
    assert act(login_as("dvdev2"), P15, "file_remove", key, [{"file_seq": fseq}]).status_code == 403
    assert act(dev, P15, "file_remove", key, [{"file_seq": fseq}]).status_code == 200
    assert q(dev, P15, key=key).json()["sheets"]["files"]["rows"] == []


def test_8_2_partner_sees_secret_files_view_only(db, world, login_as):
    """# 04 8.2: 협력업체는 자기 담당 작업의 산출물만 열고, 대외비 이상은 열람(`file_view`)만 한다(내려받기 403). 담당이 아닌 작업의 산출물은 열 수 없다."""
    secret = mkdoc(db, world, by="pm", title="대외비 용접 기록", sec_grade="대외비", files={"s.pdf": b"s"})
    other = mkdoc(db, world, by="pm", task="draw", title="남의 작업", files={"d.dwg": b"d"})
    par = login_as("dvpar")
    f = q(login_as("dvpm"), P15, key={"doc_seq": secret}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    g = q(login_as("dvpm"), P15, key={"doc_seq": other}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    h = head_of(par, secret)
    assert (h["can_download"], h["can_view_only"], h["locked"]) == (False, True, False)
    assert act(par, P15, "file_download", {"doc_seq": secret}, [{"file_seq": f}]).status_code == 403
    assert base64.b64decode(act(par, P15, "file_view", {"doc_seq": secret}, [{"file_seq": f}]).json()["result"]["data_b64"]) == b"s"
    assert act(par, P15, "file_view", {"doc_seq": other}, [{"file_seq": g}]).status_code == 403
    assert head_of(par, other)["locked"] is True


def test_4_5_evaluate_action_and_dv02(db, world, login_as):
    """# 04 4.5·5.14 규칙 3: 평가는 PM·PMO·점검자·작업 승인자만(403), 평가 대상 종류만(422). 보완필요·부적합이면 등록자에게 DV-02."""
    d = mkdoc(db, world, by="dev2", task="draw", title="제작도면", files={"d.dwg": b"x"})
    m = mkdoc(db, world, by="pm", task=None, kind="회의록", title="회의록")
    key = {"doc_seq": d}
    assert act(login_as("dvdev2"), P15, "evaluate", key, eval_cd="적합").status_code == 403
    assert act(login_as("dvpm"), P15, "evaluate", {"doc_seq": m}, eval_cd="적합").status_code == 422
    assert act(login_as("dvpm"), P15, "evaluate", key, eval_cd="미평가").status_code == 422
    r = act(login_as("dvpmo"), P15, "evaluate", key, eval_cd="보완필요", opinion="치수 보완")
    assert r.status_code == 200 and r.json()["result"]["notified"] == 1
    with db() as s:
        assert recipients(s, "DV-02", world["pjt"]) == [world["dev2"]]
    h = head_of(login_as("dvdev2"), d)
    assert (h["eval_cd"], h["eval_opinion"], h["eval_by_name"] is not None, h["eval_at"] is not None) == (code("4031", "보완필요"), "치수 보완", True, True)
    assert h["can_evaluate"] is False and head_of(login_as("dvpmo"), d)["can_evaluate"] is True


def test_5_14_comments_notify_registrant_dv01(db, world, login_as):
    """# 04 5.14 규칙 4: 댓글을 달면 등록자에게 DV-01(본인 제외). 내 댓글만 지운다(403·404)."""
    d = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"x"})
    key = {"doc_seq": d}
    pm = login_as("dvpm")
    r = act(pm, P15, "comment_add", key, body="확인했습니다")
    assert r.status_code == 200
    act(login_as("dvdev"), P15, "comment_add", key, body="네")
    assert act(pm, P15, "comment_add", key, body="").status_code == 422
    with db() as s:
        assert recipients(s, "DV-01", world["pjt"]) == [world["dev"]] and "용접" in items(s, "DV-01")[0].message
    rows_ = q(pm, P15, key=key).json()["sheets"]["comments"]["rows"]
    assert [(x["body"], x["mine"]) for x in rows_] == [("확인했습니다", True), ("네", False)]
    assert act(pm, P15, "comment_delete", key, [{"comment_seq": rows_[1]["comment_seq"]}]).status_code == 403  # 남의 댓글
    assert act(pm, P15, "comment_delete", key, [{"comment_seq": rows_[0]["comment_seq"]}]).status_code == 200
    assert act(pm, P15, "comment_delete", key, [{"comment_seq": 424242}]).status_code == 404
    with db() as s:
        assert [c.is_deleted for c in s.scalars(select(DvComment).order_by(DvComment.comment_seq))] == [True, False]
    assert act(login_as("dvout"), P15, "comment_add", key, body="x").status_code == 403


def test_8_2_download_log_tab_pm_and_sysadmin_only(db, world, login_as):
    """# 04 5.14·8.2: `내려받기 기록` 탭은 PM·시스템 관리자만(일시·사람·파일·버전·사유·접속 주소). 그 밖의 사람은 빈 표."""
    d = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"x"})
    f = q(login_as("dvdev"), P15, key={"doc_seq": d}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    assert act(login_as("dvview"), P15, "file_download", {"doc_seq": d}, [{"file_seq": f}]).status_code == 200
    for who, n in (("dvpm", 1), ("dvsys", 1), ("dvdev", 0), ("dvview", 0), ("dvdev2", 0)):
        log = q(login_as(who), P15, key={"doc_seq": d}).json()["sheets"]["log"]["rows"]
        assert len(log) == n, who
    row = q(login_as("dvpm"), P15, key={"doc_seq": d}).json()["sheets"]["log"]["rows"][0]
    assert (row["user_name"] is not None, row["file_name"], row["ver"], row["via"]) == (True, "w.pdf", "v1", "개별")


# ---------------------------------------------------------------- 04-16 파일 버전 이력 (5.15절)


def test_5_15_version_history_download_and_restore(db, world, login_as):
    """# 04 5.15: 버전 목록(새 것부터, 현재 ✓)·버전별 내려받기·[복원](v1을 복원하면 v4, 기존 버전은 남는다). 복원은 등록자·PM만(403)."""
    d = mkdoc(db, world, by="dev", title="용접", files={"w.pdf": b"one"})
    dev = login_as("dvdev")
    key = {"doc_seq": d}
    fseq = q(dev, P15, key=key).json()["sheets"]["files"]["rows"][0]["file_seq"]
    for body in (b"two", b"three"):
        act(dev, P15, "file_version", key, [{"file_seq": fseq}], file_name="w.pdf", file_data=b64(body))
    r = q(dev, P16, key={"file_seq": fseq}).json()
    assert (r["head"]["doc_title"], r["head"]["file_name"], r["head"]["can_restore"]) == ("용접", "w.pdf", True)
    assert [(v["ver"], v["is_current"]) for v in r["sheets"]["versions"]["rows"]] == [("v3", True), ("v2", False), ("v1", False)]
    assert (q(login_as("dvdev2"), P16, key={"file_seq": fseq}).json()["head"]["can_restore"]) is False
    base = {"file_seq": fseq}
    dl = act(dev, P16, "download", base, [{"ver_no": 1}])
    assert dl.status_code == 200 and base64.b64decode(dl.json()["result"]["data_b64"]) == b"one"
    assert act(dev, P16, "download", base, []).status_code == 422
    assert act(login_as("dvdev2"), P16, "restore", base, [{"ver_no": 1}]).status_code == 403
    assert act(login_as("dvpmo"), P16, "restore", base, [{"ver_no": 1}]).status_code == 403
    ok = act(dev, P16, "restore", base, [{"ver_no": 1}])
    assert ok.status_code == 200 and ok.json()["result"]["ver_no"] == 4
    again = q(dev, P16, key=base).json()["sheets"]["versions"]["rows"]
    assert [(v["ver"], v["restored_from_ver"], v["ver_memo"]) for v in again[:2]] == [("v4", 1, "v1 복원"), ("v3", None, None)]
    assert base64.b64decode(act(dev, P15, "file_download", key, [{"file_seq": fseq}]).json()["result"]["data_b64"]) == b"one"
    assert act(dev, P16, "restore", base, [{"ver_no": 99}]).status_code == 404
    with db() as s:
        assert len(s.scalars(select(DvFileVer).where(DvFileVer.file_seq == fseq)).all()) == 4
    assert q(dev, P16, key={"file_seq": 424242}).status_code == 404
    assert q(login_as("dvout"), P16, key=base).status_code == 403


def test_5_15_history_opens_from_files_tab_and_respects_controlled(db, world, login_as):
    """# 04 5.15: 04-15 첨부파일 줄의 [이력]이 04-16을 연다. 통제기술 산출물은 열람 지정자가 아니면 이력도 못 연다(403)."""
    d = mkdoc(db, world, by="dev", kind="라이선서 설계 기준서", title="기준", files={"k.pdf": b"s"})
    dev = login_as("dvdev")
    fseq = q(dev, P15, key={"doc_seq": d}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    assert dev.post(f"{P15}/jump/history", json={"rows": [{"file_seq": fseq}]}).json() == {"program_id": "04-16", "key": {"file_seq": fseq}}
    assert dev.post(f"{P15}/jump/history", json={"rows": []}).status_code == 422
    assert q(login_as("dvdev2"), P16, key={"file_seq": fseq}).status_code == 403
    assert q(login_as("dvpm"), P16, key={"file_seq": fseq}).status_code == 200
    _ = (DvFile,)
    pytest.importorskip("sqlalchemy")


