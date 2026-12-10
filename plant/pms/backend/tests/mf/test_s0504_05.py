"""05-04 공정 부적합(NCR), 05-05 NCR 상세, 05-14 NCR·조달 선택 창, 05-06(`list_ncr`) (05 5.4~5.6·5.14절, 7.3·8.3절): 정의·조회·배지·권한·연결·첨부."""

import base64
import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.gr.models import IsIssue
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfInsp, MfNcr

from .mfkit import build, insp_row, ncr_row, post
from .test_quality_in import NO

L = "/api/v1/pms/mf"
P4, P5, P14 = f"{L}/05-04", f"{L}/05-05", f"{L}/05-14"


def q(c, base, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(f"{base}/query", json=body)


def rows(r, sheet="sheet1"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


@pytest.fixture()
def seeded(client, key, mfw, db):
    w = mfw
    post(client, key, "MFW-1", [insp_row(task_key=w["keys"][3], ncr_no=NO), ncr_row(task_key=w["keys"][3], status="처리중", disp="보수"),
                                ncr_row("NCR-OLD", task_key=w["keys"][1], status="종결", disp="재작업"), ncr_row("NCR-LOOSE", task_key=None)])
    with db() as s:
        w = {**w, "n_main": s.scalars(select(MfNcr).where(MfNcr.ncr_no == NO)).one().ncr_seq,
             "n_loose": s.scalars(select(MfNcr).where(MfNcr.ncr_no == "NCR-LOOSE")).one().ncr_seq}
    return w


def test_5_4_def(mfw, login_as):
    """# 05 5.4·8.1: 이름·메뉴코드 MFG03·조회조건·배지·열 이름은 설계서 글자 그대로."""
    d = login_as("mfdev").get(f"{P4}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("공정 부적합(NCR)", "MFG03")
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["프로젝트", "호기", "공정", "처리유형", "상태", "발행일", "발행일", "미결만", "미연결만", "검사 불합격(부적합 없음)도 보기"]
    assert next(f for f in d["cond"] if f["name"] == "open_only")["default"] is True
    assert [b["label"] for b in d["badges"]] == ["미결", "발행", "처리중", "재검사대기", "종결", "미연결", "전체"]
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels == ["부적합번호", "발행일", "프로젝트", "프로젝트번호", "호기(설비)", "모듈", "작업", "공정", "판정", "대상", "부적합 내용", "불량유형", "처리유형", "보수차수", "상태", "경과일수",
                      "재작업지시번호", "종결일", "이슈", "GR", "연결된 Over-run", "발견 검사번호", "연결 출처"]
    assert {a["id"] for a in d["actions"]} == {"link"} and {j["id"] for j in d["jumps"]} == {"open", "open_issue"}


def test_5_4_list_default_open_only_and_columns(seeded, login_as):
    """# 05 5.4 규칙 ①②: 기본은 미결만. 받은 값과 PMS가 붙인 값(작업·모듈·이슈·GR)이 한 줄에 든다."""
    c = login_as("mfpm")
    r = q(c, P4, {"pjt_seq": seeded["pjt"], "open_only": True})
    rs = rows(r)
    assert sorted(x["ncr_no"] for x in rs) == ["NCR-2027-9931", "NCR-LOOSE"]
    m = next(x for x in rs if x["ncr_no"] == NO)
    assert (m["pjt_no"], m["erp_unit_no"], m["module_no"], m["task_label"], m["insp_judge"], m["disp_kind"], m["status"], m["issue_label"], m["gate_text"], m["link_src"]) == (
        "MFW-1", "MFW-1-02", "MOD-01", "453 [2호기] 고압 모듈 용접", "불합격", "보수", "처리중", "I-001", "GR4 제작 점검", "A")
    assert m["repair_rev"] == "R1" and m["target_desc"] == "원주 용접부" and m["found_insp_no"] == "INS-T-0107"
    assert r.json()["badges"] == {"open": 2, "all": 3, "unlinked": 1, "issued": 1, "doing": 1, "retest": 0, "closed": 1}


def test_5_4_filters(seeded, login_as):
    c = login_as("mfpm")
    w = seeded
    allrows = lambda **cond: sorted(x["ncr_no"] for x in rows(q(c, P4, {"pjt_seq": w["pjt"], "open_only": False, **cond})))
    assert allrows() == ["NCR-2027-9931", "NCR-LOOSE", "NCR-OLD"]
    assert allrows(unlinked_only=True) == ["NCR-LOOSE"]
    assert allrows(status_cd=code("5004", "종결")) == ["NCR-OLD"]
    assert allrows(disp_kind_cd=code("5003", "보수")) == ["NCR-2027-9931"]
    assert allrows(unit_seq=w["u2"]) == ["NCR-2027-9931", "NCR-OLD"]
    assert allrows(proc_name="비파괴") == ["NCR-2027-9931", "NCR-LOOSE", "NCR-OLD"] and allrows(proc_name="없는공정") == []
    assert allrows(issue_from="2027-01-12") == [] and allrows(issue_to="2027-01-11") != []


def test_5_4_pending_insp_rows(seeded, login_as, client, key):
    """# 05 5.4 규칙 ③·7.3 4: 켜면 판정이 불합격인데 부적합번호가 아직 없는 검사가 `(부적합 대기)` 줄로 보인다."""
    post(client, key, "MFW-1", [insp_row("INS-WAIT", task_key=seeded["keys"][4], judge="불합격")])
    c = login_as("mfpm")
    base = {"pjt_seq": seeded["pjt"]}
    assert not any(x["ncr_no"] == "(부적합 대기)" for x in rows(q(c, P4, base)))
    wait = [x for x in rows(q(c, P4, {**base, "show_pending": True})) if x["ncr_no"] == "(부적합 대기)"]
    assert [x["found_insp_no"] for x in wait] == ["INS-WAIT"] and wait[0]["ncr_seq"] is None
    assert c.post(f"{P4}/jump/open", json={"rows": wait}).status_code == 422


def test_8_2_scope_and_controlled_projects(seeded, login_as, db, make_user):
    """# 05 8.1·8.2: 협력업체는 메뉴가 없어 403, 참여하지 않은 프로젝트는 403·목록에서 빠진다. 통제기술 프로젝트의 NCR은 팀이 아닌 전사 범위 사람에게 보이지 않는다."""
    w = seeded
    assert q(login_as("mfout"), P4, {"pjt_seq": w["pjt"]}).status_code == 403
    assert rows(q(login_as("mfout"), P4)) == []
    make_user("mfpartner2", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner2"), P4).status_code == 403
    with db() as s:
        p = build(s, "MFW-CTL", pm=w["pm2"], pmo=w["pmo"], dev=w["dev"], qa=w["qa"], grade="통제기술")
        ctl = p["pjt"]
    with db() as s:
        s.add(MfNcr(pjt_seq=ctl, ncr_no="NCR-SECRET", link_src="N", is_open=True, sec_grade=code("1008", "통제기술"), data_origin=code("1009", "자사"), content="비밀 내용"))
    make_user("mfexec", ["EXEC"])
    assert "NCR-SECRET" not in {x["ncr_no"] for x in rows(q(login_as("mfexec"), P4))}          # 조회범위 전사여도 통제기술은 팀원만
    assert q(login_as("mfexec"), P4, {"pjt_seq": ctl}).status_code == 403
    assert "NCR-SECRET" in {x["ncr_no"] for x in rows(q(login_as("mfpm2"), P4))}


def test_5_4_link_action_permissions(seeded, login_as, db):
    """# 05 5.4 규칙 ④·8.3 `MF_LINK`: PM·PL, 또는 검사·시험 STAGE 작업의 담당자만 연결한다. 연결하면 연결 출처 `수동`·이슈 작업이 따라 바뀐다. 다른 프로젝트 작업은 422."""
    w = seeded
    row = {"ncr_seq": w["n_loose"], "pjt_seq": w["pjt"]}
    body = {"rows": [row], "params": {"link_task_seq": w["tseq"][3]}}
    assert login_as("mfdev").post(f"{P4}/actions/link", json=body).status_code == 403            # 용접 담당 팀원: 검사·시험 STAGE 담당이 아니다
    assert login_as("mfout").post(f"{P4}/actions/link", json=body).status_code == 403
    assert login_as("mfpmo").post(f"{P4}/actions/link", json=body).status_code == 403            # PMO는 조회만(8.3)
    r = login_as("mfqa").post(f"{P4}/actions/link", json=body)                                     # 최종 검사 작업의 담당자
    assert r.status_code == 200, r.text
    with db() as s:
        n = s.get(MfNcr, w["n_loose"])
        assert (n.link_src, n.task_key, n.link_by, n.unit_seq, n.module_seq) == ("M", w["keys"][3], w["qa"], w["u2"], w["module_seq"]) and n.link_at is not None
        iss = s.get(IsIssue, n.issue_seq)
        assert iss.task_seq == w["tseq"][3] and iss.title.endswith("— [2호기] 고압 모듈 용접")
    pm = login_as("mfpm")
    assert pm.post(f"{P4}/actions/link", json={"rows": [row], "params": {"link_task_seq": 99999}}).status_code == 422
    assert pm.post(f"{P4}/actions/link", json={"rows": [], "params": {"link_task_seq": w["tseq"][3]}}).status_code == 422
    assert pm.post(f"{P4}/actions/link", json={"rows": [row], "params": {}}).status_code == 422


def test_5_4_manual_link_survives_new_notice(seeded, client, key, login_as, db):
    """# 05 5.4 규칙 ④: 수동 연결 뒤에는 같은 NCR이 다른 작업 키로 와도 수동 연결을 유지한다(받은 키는 따로 보관)."""
    w = seeded
    login_as("mfpm").post(f"{P4}/actions/link", json={"rows": [{"ncr_seq": w["n_loose"], "pjt_seq": w["pjt"]}], "params": {"link_task_seq": w["tseq"][2]}})
    post(client, key, "MFW-1", [ncr_row("NCR-LOOSE", task_key=w["keys"][4], notice=2, status="처리중")])
    with db() as s:
        n = s.get(MfNcr, w["n_loose"])
        assert (n.link_src, n.task_key, n.recv_task_key, n.status_cd) == ("M", w["keys"][2], w["keys"][4], code("5004", "처리중"))


def test_5_5_detail_tabs(seeded, login_as, client, key):
    """# 05 5.5: 머리와 탭 자료(검사 결과·상태 이력·일정 영향·이슈·첨부). 받은 값은 읽기 전용. 미결 NCR의 연결 작업·후속 작업·호기 납기가 일정 영향에 든다."""
    w = seeded
    # ERP의 품질 본문은 그 프로젝트의 살아 있는 줄 전부다(7.3절 6). 재검사 줄만 보내면 나머지가 `ERP에서 없어짐`이 되므로 받은 줄을 다시 다 싣는다
    post(client, key, "MFW-1", [insp_row(task_key=w["keys"][3], ncr_no=NO), ncr_row(task_key=w["keys"][3], status="처리중", disp="보수"),
                                ncr_row("NCR-OLD", task_key=w["keys"][1], status="종결", disp="재작업"), ncr_row("NCR-LOOSE", task_key=None),
                                insp_row("INS-RETEST", task_key=w["keys"][3], judge="합격", insp_date="2027-01-25", repair_rev="R1")])
    c = login_as("mfdev")
    r = q(c, P5, key={"ncr_seq": w["n_main"]})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["ncr_no"], h["status"], h["disp_kind"], h["erp_unit_no"], h["module_no"], h["link_src_name"], h["can_link"]) == (NO, "처리중", "보수", "MFW-1-02", "MOD-01", "자동", False)
    insp = j["sheets"]["insp"]["rows"]
    assert [i["insp_no"] for i in insp][0] == "INS-RETEST" and insp[0]["retest_ok"] is True and {i["insp_no"] for i in insp} == {"INS-RETEST", "INS-T-0107"}
    assert [g["status"] for g in j["sheets"]["log"]["rows"]] == ["처리중"]
    kinds = [x["kind"] for x in j["sheets"]["impact"]["rows"]]
    assert kinds[0] == "① 연결 작업" and "④ 호기 납기" in kinds
    iss = j["sheets"]["issue"]["rows"][0]
    assert iss["issue_label"] == "I-001" and iss["status"] == "오픈" and iss["title"].startswith(f"NCR {NO}")
    assert j["sheets"]["files"]["rows"] == []
    assert c.get(f"{P5}/def").json()["def"]["tabs"][0]["label"] == "부적합정보"
    assert [t["label"] for t in c.get(f"{P5}/def").json()["def"]["tabs"]] == ["부적합정보", "검사 결과", "상태 이력", "일정 영향", "이슈", "첨부"]
    assert login_as("mfpm").post(f"{P5}/query", json={"cond": {}, "key": {"ncr_seq": w["n_main"]}}).json()["head"]["can_link"] is True
    assert q(login_as("mfout"), P5, key={"ncr_seq": w["n_main"]}).status_code == 403
    assert q(c, P5, key={"ncr_seq": 99999}).status_code == 404 and q(c, P5).status_code == 422


def test_5_5_impact_with_overrun(seeded, login_as, db):
    """# 05 5.4 규칙 ⑤·5.5 일정 영향 ③: 이 NCR을 근거로 단 열린 Over-run(03 `wk_overrun_ref`)을 `21일, 계획반영`으로 보이고 일수가 큰 것과 건수를 보인다."""
    from datetime import date, datetime

    from pms.modules.wk.models import WkOverrun, WkOverrunRef

    w = seeded
    with db() as s:
        for days, st in ((21, "계획반영"), (5, "등록")):
            o = WkOverrun(pjt_seq=w["pjt"], task_seq=w["tseq"][3] if days == 21 else w["tseq"][2], task_key=w["keys"][3] if days == 21 else w["keys"][2],
                          reg_by=w["dev"], reg_at=datetime(2027, 1, 12, 9), plan_finish=date(2027, 2, 25), overrun_days=days, expect_finish=date(2027, 3, 18),
                          cause_cd=code("3060", s.scalars(select(__import__("pms.modules.sy.models", fromlist=["SyCode"]).SyCode).where(
                              __import__("pms.modules.sy.models", fromlist=["SyCode"]).SyCode.major_cd == "3060")).first().code_name), status_cd=code("3070", st))
            s.add(o)
            s.flush()
            s.add(WkOverrunRef(overrun_seq=o.overrun_seq, serl=1, ref_type="NCR", ref_seq=w["n_main"], ref_label="x"))
    pm = login_as("mfpm")
    r = rows(q(pm, P4, {"pjt_seq": w["pjt"]}))
    m = next(x for x in r if x["ncr_no"] == NO)
    assert m["overrun_text"] == "21일, 계획반영 외 1건" and m["overrun_days"] == 21 and m["overrun_by_name"] == "mfdev님" and m["overrun_count"] == 2
    imp = q(pm, P5, key={"ncr_seq": w["n_main"]}).json()["sheets"]["impact"]["rows"]
    assert any(x["kind"] == "③ Over-run" and x["float_days"] == 21 for x in imp)


def test_5_5_unlink_and_attach(seeded, login_as, db):
    """# 05 5.5 규칙·8.3: 연결 풀기·첨부 올리기·지우기는 `MF_LINK`만(403). 첨부는 04 `file_put`(주인 NCR)에 NCR의 등급으로 저장, 내려받기는 읽는 사람 누구나."""
    w = seeded
    k = {"key": {"ncr_seq": w["n_main"]}}
    assert login_as("mfdev").post(f"{P5}/actions/unlink", json=k).status_code == 403
    pm = login_as("mfpm")
    assert pm.post(f"{P5}/actions/unlink", json=k).status_code == 200
    with db() as s:
        n = s.get(MfNcr, w["n_main"])
        assert (n.link_src, n.task_key, n.module_seq, n.link_by) == ("N", None, None, None)
        assert s.get(IsIssue, n.issue_seq).task_seq is None
    assert pm.post(f"{P5}/actions/link", json={**k, "params": {"link_task_seq": w["tseq"][3]}}).status_code == 200
    data = base64.b64encode("현장 사진 설명".encode()).decode()
    r = pm.post(f"{P5}/actions/attach_add", json={**k, "params": {"file_name": "rt-photo.txt", "file_data": data}})
    assert r.status_code == 200, r.text
    assert login_as("mfdev").post(f"{P5}/actions/attach_add", json={**k, "params": {"file_name": "x.txt", "file_data": data}}).status_code == 403
    assert pm.post(f"{P5}/actions/attach_add", json={**k, "params": {"file_name": "x.txt", "file_data": "###"}}).status_code == 422
    assert pm.post(f"{P5}/actions/attach_add", json={**k, "params": {"file_name": "bad.exe", "file_data": data}}).status_code == 422
    files = q(login_as("mfdev"), P5, key=k["key"]).json()["sheets"]["files"]["rows"]
    assert [f["file_name"] for f in files] == ["rt-photo.txt"]
    from pms.modules.gr.models import DvFile

    with db() as s:
        f = s.get(DvFile, files[0]["file_seq"])
        assert f.owner_key == str(w["n_main"]) and f.sec_grade == code("1008", "사내")
    dl = login_as("mfdev").post(f"{P5}/actions/attach_download", json={"rows": [files[0]]})
    assert dl.status_code == 200 and base64.b64decode(dl.json()["result"]["data_b64"]).decode() == "현장 사진 설명"
    assert login_as("mfdev").post(f"{P5}/actions/attach_remove", json={"rows": [files[0]]}).status_code == 403
    assert pm.post(f"{P5}/actions/attach_remove", json={"rows": [files[0]]}).status_code == 200
    assert q(pm, P5, key=k["key"]).json()["sheets"]["files"]["rows"] == []
    assert pm.post(f"{P5}/actions/attach_remove", json={"rows": [{"file_seq": 99999}]}).status_code == 404


def test_5_6_list_ncr_part_for_issue_screen(seeded, login_as, db):
    """# 05 5.6: 04-08이 `list_ncr`를 그 프로젝트로 걸러 그린다(열은 05-04에서 프로젝트 열을 뺀 것). 04-08의 NCR 시트에 이슈 ID·GR 블로커가 보인다."""
    w = seeded
    r = login_as("mfpm").post("/api/v1/pms/gr/04-08/query", json={"cond": {"pjt_seq": w["pjt"]}})
    assert r.status_code == 200, r.text
    ncr = {x["ncr_no"]: x for x in r.json()["sheets"]["ncr"]["rows"]}
    assert set(ncr) == {NO, "NCR-OLD", "NCR-LOOSE"} and ncr[NO]["issue_label"] == "I-001" and ncr[NO]["gr_blocker"] is True and ncr[NO]["status"] == "처리중"
    with db() as s:
        assert {"ncr_no", "issue_date", "erp_unit_no", "module_no", "task_label", "proc_name", "insp_judge", "target_desc", "content", "defect_type", "disp_kind", "repair_rev",
                "status", "age_days", "rework_wo_no", "closed_date", "issue_label", "gate_text", "overrun_text", "found_insp_no"} <= set(mf.list_ncr(s, pjt_seq=w["pjt"])[0])


def test_5_14_pick_window(seeded, login_as):
    """# 05 5.14: 종류·프로젝트·작업·범위로 NCR을 거르고 [선택]이 `{ref_type, ref_seq, ref_label}`를 돌려준다. 조달은 다음 묶음 전까지 빈 목록. 보이지 않는 프로젝트는 403."""
    w = seeded
    pm = login_as("mfpm")
    base = {"ref_type": "NCR", "pjt_seq": w["pjt"], "task_key": w["keys"][3]}
    rs = rows(q(pm, P14, base), "rows")
    assert [x["ncr_no"] for x in rs] == [NO] and rs[0]["ref_label"] == f"{NO} 비파괴검사(RT) 불합격 보수" and rs[0]["ref_seq"] == w["n_main"]
    assert [x["ncr_no"] for x in rows(q(pm, P14, {**base, "scope": "module"}), "rows")] == [NO]
    assert [x["ncr_no"] for x in rows(q(pm, P14, {**base, "scope": "unit"}), "rows")] == [NO]
    assert sorted(x["ncr_no"] for x in rows(q(pm, P14, {**base, "scope": "project"}), "rows")) == [NO, "NCR-LOOSE"]            # 미결만
    assert sorted(x["ncr_no"] for x in rows(q(pm, P14, {**base, "scope": "project", "open_only": False}), "rows")) == [NO, "NCR-LOOSE", "NCR-OLD"]
    assert [x["ncr_no"] for x in rows(q(pm, P14, {**base, "scope": "project", "q": "LOOSE"}), "rows")] == ["NCR-LOOSE"]
    assert rows(q(pm, P14, {**base, "ref_type": "조달"}), "rows") == []
    pick = pm.post(f"{P14}/actions/pick", json={"rows": rs})
    assert pick.json()["result"]["refs"] == [{"ref_type": "NCR", "ref_seq": w["n_main"], "ref_label": rs[0]["ref_label"]}]
    assert pm.post(f"{P14}/actions/pick", json={"rows": []}).status_code == 422
    assert q(login_as("mfout"), P14, base).status_code == 403
    assert q(pm, P14, {"ref_type": "NCR"}).status_code == 422


def test_5_14_codehelps(seeded, login_as):
    """# 05 5.14: 코드도움 `ncr`(프로젝트·작업·범위로 거른 NCR), `mat`(자리), `mf_task`(작업 고르기: 기본 후보 용접·검사), `unit`."""
    w = seeded
    c = login_as("mfpm")
    h = lambda kind, **ctx: c.get(f"/api/v1/pms/sy/codehelp/{kind}", params={"ctx": json.dumps(ctx)}).json()
    n = h("ncr", pjt_seq=w["pjt"], task_key=w["keys"][3])
    assert n["value"] == "ncr_seq" and [r["ncr_cd"] for r in n["rows"]] == [NO] and n["rows"][0]["ncr_nm"].startswith(NO)
    assert h("mat", pjt_seq=w["pjt"])["rows"] == []
    t = h("mf_task", pjt_seq=w["pjt"], unit_seq=w["u2"])
    assert [r["proc_name"] for r in t["rows"]] == ["용접", "검사"] and h("mf_task", pjt_seq=w["pjt"], unit_seq=w["u2"], all=True)["rows"].__len__() == 5
    assert [r["proc_name"] for r in h("mf_task", pjt_seq=w["pjt"], unit_seq=w["u1"])["rows"]] == []
    assert {r["unit_cd"] for r in h("unit", pjt_seq=w["pjt"])["rows"]} == {"MFW-1-01", "MFW-1-02"}
    out = login_as("mfout")
    g = lambda kind, **ctx: out.get(f"/api/v1/pms/sy/codehelp/{kind}", params={"ctx": json.dumps(ctx)}).json()["rows"]
    assert g("ncr", pjt_seq=w["pjt"]) == [] and g("mf_task", pjt_seq=w["pjt"]) == [] and g("unit", pjt_seq=w["pjt"]) == []
