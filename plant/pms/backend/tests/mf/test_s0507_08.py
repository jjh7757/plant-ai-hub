"""05-07 조달 현황, 05-08 자재 상세, 05-14의 조달 선택, 코드도움 `mat`·`mat_proc_task`·`mat_use_task` (05 5.7·5.8·5.14절, 7.4·7.5절, 8.1~8.3절)."""

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.mf import mat as mat_mod
from pms.modules.mf import mat_alert
from pms.modules.mf.models import MfMat, MfMatAlert, MfMatLink

from .mfkit import add_procure, mat_row, post_mat
from .test_mat_alert import mkmat

L = "/api/v1/pms/mf"
P7, P8, P14 = f"{L}/05-07", f"{L}/05-08", f"{L}/05-14"
D = date
BASE = D(2027, 1, 8)


def q(c, base, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(f"{base}/query", json=body)


def rows(r, sheet="mats"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


@pytest.fixture()
def world(db, mfw):
    """시연: 고압 헤더 가공품(조달·소요 작업 연결, 경고) + 보일러 튜브(정상, 연결 없음) + 입고 끝난 볼트 + 없어진 행."""
    with db() as s:
        pr = add_procure(s, mfw)
        m1 = mkmat(s, mfw, 7, supply_kind_cd=code("5006", "전용자재"), last_po_no="PO-2026-0112", vendor_name="대성정밀(주)", due_shift_days=25)
        with clock.freeze(datetime(2027, 1, 8, 9, 0)):
            mat_mod.link_mat(s, mat_seq=m1.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        m2 = mkmat(s, mfw, 8, item_no="TUBE-1", item_name="보일러 튜브", vendor_name="한빛강관(주)", cur_due_date=D(2027, 2, 20), orig_due_date=D(2027, 2, 20),
                   supply_kind_cd=code("5006", "전용자재"), stage_cd=code("5005", "요청"))
        m3 = mkmat(s, mfw, 9, unit="", item_no="BOLT-1", item_name="체결 볼트", need_qty=Decimal(10), in_qty=Decimal(10), stage_cd=code("5005", "입고"),
                   cur_due_date=D(2027, 1, 5), orig_due_date=D(2027, 1, 5), supply_kind_cd=code("5006", "공용자재"))
        m4 = mkmat(s, mfw, 10, item_no="GONE-1", item_name="없어진 자재", is_gone=True)
        m5 = mkmat(s, mfw, 11, item_no="DLY-1", item_name="지연 자재", erp_delay_days=6, cur_due_date=D(2027, 1, 12))
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=BASE)
        return {**mfw, **pr, "m1": m1.mat_seq, "m2": m2.mat_seq, "m3": m3.mat_seq, "m4": m4.mat_seq, "m5": m5.mat_seq}


def test_5_7_def(world, login_as):
    """# 05 5.7·8.1: 이름·메뉴코드 MFG04·조회조건·배지·열 이름은 설계서 글자 그대로. 버튼 `작업 연결`·`연결 풀기`·`경고 확인`."""
    d = login_as("mfdev").get(f"{P7}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("조달 현황", "MFG04")
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["프로젝트", "호기", "조달구분", "진행 단계", "품목(품번·품명)", "구매거래처", "현재 납품예정일", "현재 납품예정일",
                                                                 "연결 작업", "경고만(주의 포함)", "미연결만", "입고 완료 숨기기", "ERP에서 없어진 행 보기"]
    assert next(f for f in d["cond"] if f["name"] == "hide_done")["default"] is True
    assert [b["label"] for b in d["badges"]] == ["경고", "주의", "확인함", "정상", "미연결", "전체"]
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels == ["경고", "프로젝트", "프로젝트번호", "호기(설비)", "조달구분", "품번", "품명", "규격", "단위", "필요수량", "진행 단계", "요청", "품의", "발주", "납품", "입고",
                      "최근 발주번호", "구매거래처", "최초 납품예정일", "현재 납품예정일", "납기 변경일수", "지연 일수(ERP)", "조달 작업", "계획 초과 일수", "소요 작업", "제작 영향 일수",
                      "연결된 Over-run", "최근 수신일"]
    assert {a["id"] for a in d["actions"]} == {"link", "unlink", "ack"} and [a["label"] for a in d["actions"]] == ["작업 연결", "연결 풀기", "경고 확인"]
    assert {j["id"] for j in d["jumps"]} == {"open_mat"} and d["sheets"][0]["dblclick_jump"] == "open_mat"


def test_5_7_demo_row_columns(world, login_as):
    """# 05 5.7·7.9 견본: 고압 헤더 가공품 — 지연 일수(ERP) 0과 계획 초과 22·제작 영향 18을 나란히. 납기 변경 +25, 조달·소요 작업(작업순서 + 계획일), 경고 `경고 · 제작 영향`."""
    r = rows(q(login_as("mfpm"), P7, {"pjt_seq": world["pjt"]}))
    m = next(x for x in r if x["item_name"] == "고압 헤더 가공품")
    assert (m["pjt_no"], m["unit_text"], m["supply_kind"], m["stage"], m["last_po_no"]) == ("MFW-1", "2호기", "전용자재", "발주", "PO-2026-0112")
    assert (m["orig_due_date"], m["cur_due_date"], m["due_shift_days"], m["erp_delay_days"]) == ("2026-12-28", "2027-01-22", 25, 0)
    assert (m["plan_over_days"], m["impact_days"], m["alert_text"], m["alert_level"]) == (22, 18, "경고 · 제작 영향", 2)
    assert m["proc_text"] == "36 [2호기] 가공품 입고 (12-31)" and m["use_text"] == "452 [2호기] 고압 모듈 조립 (헤더 취부) (01-04)"
    assert m["stage_bar"] == "요청 전 ○ 요청 ○ 품의 ○ 발주 ● 납품 ○ 입고 ○" and m["overrun_text"] is None


def test_5_7_badges_and_alert_states(world, login_as, db):
    """# 05 5.7 배지·4.4 경고 상태: 경고(2) / 주의(1) / 확인함(9) / 정상(0) / 미연결 / 전체. 배지 건수는 경고 상태·경고만·미연결만 조건을 뺀 나머지 조건에 맞는 줄 수."""
    pm = login_as("mfpm")
    r = q(pm, P7, {"pjt_seq": world["pjt"], "hide_done": True})
    assert r.json()["badges"] == {"alert": 2, "caution": 0, "acked": 0, "normal": 1, "unlinked": 2, "all": 3}   # 가공품·지연 자재(경고), 튜브(정상). 볼트(입고 끝)·없어진 행은 숨김
    assert sorted(x["item_name"] for x in rows(q(pm, P7, {"pjt_seq": world["pjt"], "hide_done": True, "alert_level": "2"}))) == ["고압 헤더 가공품", "지연 자재"]
    assert [x["item_name"] for x in rows(q(pm, P7, {"pjt_seq": world["pjt"], "hide_done": True, "alert_level": "0"}))] == ["보일러 튜브"]
    assert [x["item_name"] for x in rows(q(pm, P7, {"pjt_seq": world["pjt"], "hide_done": True, "unlinked_only": True, "alert_only": True}))] == ["지연 자재"]
    with db() as s:
        mat_alert.ack(s, mat_seq=world["m5"], memo="확인", user_seq=world["pm"])
        s.get(MfMat, world["m2"]).stage_cd = code("5005", "품의")
        mat_alert.compute(s, pjt_seq=world["pjt"], base_date=BASE)
    b = q(pm, P7, {"pjt_seq": world["pjt"], "hide_done": True}).json()["badges"]
    assert (b["alert"], b["acked"], b["caution"]) == (1, 1, 0)


def test_5_7_filters(world, login_as):
    """# 05 5.7 조회조건: 호기·조달구분·진행 단계·품목·구매거래처·현재 납품예정일(기간)·연결 작업·입고 완료 숨기기·ERP에서 없어진 행 보기."""
    pm = login_as("mfpm")
    w = world
    names = lambda **cond: sorted(x["item_name"] for x in rows(q(pm, P7, {"pjt_seq": w["pjt"], **cond})))
    assert names() == ["고압 헤더 가공품", "보일러 튜브", "지연 자재", "체결 볼트"]                        # 입고 완료 숨기기는 화면 기본값이라 서버 조건이 없으면 숨기지 않는다
    assert names(hide_done=True) == ["고압 헤더 가공품", "보일러 튜브", "지연 자재"]
    assert names(show_gone=True, hide_done=True) == ["고압 헤더 가공품", "보일러 튜브", "없어진 자재", "지연 자재"]
    assert names(unit_seq=w["u2"]) == ["고압 헤더 가공품", "보일러 튜브", "지연 자재"]
    assert names(supply_kind_cd=code("5006", "공용자재")) == ["체결 볼트"]
    assert names(stage_cd=code("5005", "요청")) == ["보일러 튜브"]
    assert names(item_q="튜브") == ["보일러 튜브"] and names(item_q="tube-1") == ["보일러 튜브"] and names(item_q="없는")== []
    assert names(vendor_q="한빛") == ["보일러 튜브"]
    assert names(due_from="2027-02-01") == ["보일러 튜브"] and names(due_to="2027-01-10") == ["체결 볼트"]
    assert names(link_task_seq=w["proc_seq"]) == ["고압 헤더 가공품"] and names(link_task_seq=w["use_seq"]) == ["고압 헤더 가공품"]
    assert names(alert_only=True) == ["고압 헤더 가공품", "지연 자재"] and names(unlinked_only=True, hide_done=True) == ["보일러 튜브", "지연 자재"]


def test_8_1_8_2_permissions(world, login_as, make_user):
    """# 05 8.1·8.2: 협력업체는 메뉴가 없어 403, 참여하지 않은 프로젝트는 403이고 목록에서 빠진다. 조회범위 밖 프로젝트의 자재는 보이지 않는다."""
    assert q(login_as("mfout"), P7, {"pjt_seq": world["pjt"]}).status_code == 403
    assert rows(q(login_as("mfout"), P7)) == []
    make_user("mfpartner3", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner3"), P7).status_code == 403
    assert q(login_as("mfpmo"), P7, {"pjt_seq": world["pjt"]}).status_code == 200            # PMO는 조회
    assert len(rows(q(login_as("mfdev"), P7))) == 4


def test_8_3_link_action(world, login_as, db):
    """# 05 5.7 규칙 ④·8.3 `MF_LINK`: 고른 줄들을 같은 작업으로 연결한다. PM·PL·조달 STAGE 작업 담당자만(검사 담당·PMO·프로젝트 밖은 403). 연결하면 그 줄의 경고를 바로 다시 계산한다."""
    w = world
    body = {"rows": [{"mat_seq": w["m2"], "pjt_seq": w["pjt"]}, {"mat_seq": w["m5"], "pjt_seq": w["pjt"]}], "params": {"use_task_seq": w["use_seq"]}}
    for who in ("mfqa", "mfpmo", "mfout"):
        assert login_as(who).post(f"{P7}/actions/link", json=body).status_code == 403
    r = login_as("mfdev").post(f"{P7}/actions/link", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["mat_seqs"] == [w["m2"], w["m5"]]
    with db() as s:
        for k in ("m2", "m5"):
            link = s.get(MfMatLink, w[k])
            assert (link.use_task_key, link.proc_task_key, link.linked_by) == (w["use_key"], None, w["dev"]) and link.linked_at is not None
        assert s.get(MfMat, w["m2"]).alert_level == 2                                                 # 연결하자마자 다시 계산했다(소요 작업 계획시작 01-04 < 납품예정일 02-20)
        kinds = lambda k: {code_name(a.alert_kind_cd) for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == w[k], MfMatAlert.closed_at.is_(None)))}
        assert kinds("m2") == {"제작 영향"} and kinds("m5") == {"납품 지연", "제작 영향"}


def test_8_3_link_action_keeps_other_side_and_validates(world, login_as, db):
    """# 05 5.7 규칙 ④: 비워 둔 쪽은 지금 연결을 유지한다. 작업을 하나도 안 고르면 422, 다른 프로젝트 작업·모르는 작업도 422. 줄을 안 고르면 422."""
    w = world
    pm = login_as("mfpm")
    row = {"mat_seq": w["m1"], "pjt_seq": w["pjt"]}
    r = pm.post(f"{P7}/actions/link", json={"rows": [row], "params": {"proc_task_seq": w["tseq"][4]}})
    assert r.status_code == 200, r.text
    with db() as s:
        link = s.get(MfMatLink, w["m1"])
        assert (link.proc_task_key, link.use_task_key) == (w["keys"][4], w["use_key"])
    assert pm.post(f"{P7}/actions/link", json={"rows": [row], "params": {}}).status_code == 422
    assert pm.post(f"{P7}/actions/link", json={"rows": [row], "params": {"use_task_seq": 999999}}).status_code == 422
    assert pm.post(f"{P7}/actions/link", json={"rows": [], "params": {"use_task_seq": w["use_seq"]}}).status_code == 422


def test_8_3_unlink_action(world, login_as, db):
    """# 05 5.7: `연결 풀기`는 연결을 지우고 그 줄의 경고(연결에 기대던 제작 영향·작업 계획 초과)를 바로 닫는다. `MF_LINK`만."""
    w = world
    row = {"mat_seq": w["m1"], "pjt_seq": w["pjt"]}
    assert login_as("mfqa").post(f"{P7}/actions/unlink", json={"rows": [row]}).status_code == 403
    r = login_as("mfpm").post(f"{P7}/actions/unlink", json={"rows": [row]})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(MfMatLink, w["m1"]) is None and s.get(MfMat, w["m1"]).alert_level == 0


def test_4_4_ack_action(world, login_as, db):
    """# 05 4.4·5.7·5.8: `경고 확인`은 메모 필수(422), `MF_LINK`만(403). 열린 경고가 있는 줄만 확인하고 없는 줄은 건너뛴다(모두 없으면 409). 확인하면 `확인함`(9)."""
    w = world
    rs = [{"mat_seq": w["m1"], "pjt_seq": w["pjt"]}, {"mat_seq": w["m2"], "pjt_seq": w["pjt"]}]
    assert login_as("mfpm").post(f"{P7}/actions/ack", json={"rows": rs, "params": {"memo": " "}}).status_code == 422
    assert login_as("mfqa").post(f"{P7}/actions/ack", json={"rows": rs, "params": {"memo": "x"}}).status_code == 403
    r = login_as("mfdev").post(f"{P7}/actions/ack", json={"rows": rs, "params": {"memo": "협력사와 협의 중"}})
    assert r.status_code == 200, r.text
    assert r.json()["result"] == {"mat_seqs": [w["m1"]], "skipped": [w["m2"]]}
    with db() as s:
        m = s.get(MfMat, w["m1"])
        assert m.alert_level == 9
        a = s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == w["m1"])).first()
        assert (a.ack_by, a.ack_memo) == (w["dev"], "협력사와 협의 중") and a.ack_at is not None and a.ack_days == a.cur_days
    assert login_as("mfpm").post(f"{P7}/actions/ack", json={"rows": [rs[1]], "params": {"memo": "x"}}).status_code == 409


def test_5_8_def_and_query(world, login_as):
    """# 05 5.8: 탭 `조달정보`·`납품예정일 변경`·`작업 연결`·`경고`, 버튼 `저장`·`이슈 등록`·`경고 확인`. 머리에 품명·품번·프로젝트·호기·진행 단계·경고. 받은 값 전부(등급·ERP 행 번호·수신일시·없어짐 여부)."""
    c = login_as("mfpm")
    d = c.get(f"{P8}/def").json()["def"]
    assert (d["name"], [t["label"] for t in d["tabs"]]) == ("자재 상세", ["조달정보", "납품예정일 변경", "작업 연결", "경고"])
    assert {j["id"] for j in d["jumps"]} == {"issue"} and [j["label"] for j in d["jumps"]] == ["이슈 등록"] and [a["label"] for a in d["actions"]] == ["경고 확인"]
    assert "save" in d["buttons"]
    r = q(c, P8, key={"mat_seq": world["m1"]})
    assert r.status_code == 200, r.text
    h = r.json()["head"]
    assert (h["item_name"], h["item_no"], h["pjt_no"], h["unit_text"], h["stage"], h["alert_text"], h["erp_bom_serl"], h["is_gone"], h["sec_grade"], h["can_link"]) == (
        "고압 헤더 가공품", "IT-7", "MFW-1", "2호기", "발주", "경고 · 제작 영향", 7, False, code("1008", "사내"), True)
    assert (h["proc_task_seq"], h["use_task_seq"], h["proc_task_nm"], h["use_task_cd"], h["linked_by_name"]) == (world["proc_seq"], world["use_seq"], "[2호기] 가공품 입고", "452", "mfpm님")
    assert "프로젝트구매납기정보등록" in h["due_notice"]
    al = r.json()["sheets"]["alerts"]["rows"]
    assert {(a["alert_kind"], a["cur_days"]) for a in al} == {("제작 영향", 18), ("작업 계획 초과", 22)} and all(a["closed_at"] is None for a in al)
    assert login_as("mfqa").post(f"{P8}/query", json={"cond": {}, "key": {"mat_seq": world["m1"]}}).json()["head"]["can_link"] is False
    assert q(login_as("mfout"), P8, key={"mat_seq": world["m1"]}).status_code == 403
    assert q(c, P8, key={"mat_seq": 999999}).status_code == 404 and q(c, P8).status_code == 422


def test_5_8_due_history_tab(client, key, login_as, db, mfw):
    """# 05 5.8·7.9: `납품예정일 변경` 탭: PMS가 받은 날 · 바꾸기 전 · 바꾼 뒤 · 변경 폭(2026-12-28 → 01-08 +11 → 01-22 +14). 최근 변경이 위."""
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2026-12-28")], batch_id="B1")
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2027-01-08")], batch_id="B2")
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2027-01-22")], batch_id="B3")
    with db() as s:
        seq = s.scalars(select(MfMat.mat_seq).where(MfMat.pjt_seq == mfw["pjt"])).one()
    due = q(login_as("mfpm"), P8, key={"mat_seq": seq}).json()["sheets"]["due"]["rows"]
    assert [(x["before_date"], x["after_date"], x["shift_days"], x["po_no"]) for x in due] == [("2027-01-08", "2027-01-22", 14, "PO-2026-0112"), ("2026-12-28", "2027-01-08", 11, "PO-2026-0112")]
    assert all(x["recv_at"] for x in due)


def test_5_8_save_link_permissions_and_unlink(world, login_as, db):
    """# 05 5.8 규칙 ①·8.3: `저장`은 작업 연결(조달·소요). PM·PL·조달 담당만(403). 둘 다 비우면 연결을 풀고, 그날 배치를 기다리지 않고 경고를 다시 계산한다."""
    w = world
    pm = login_as("mfpm")
    head = pm.post(f"{P8}/query", json={"cond": {}, "key": {"mat_seq": w["m2"]}}).json()["head"]
    head.update({"proc_task_seq": w["proc_seq"], "use_task_seq": w["use_seq"]})
    for who in ("mfqa", "mfpmo", "mfout"):
        assert login_as(who).post(f"{P8}/save", json={"head": head, "sheets": {}}).status_code == 403
    r = login_as("mfdev").post(f"{P8}/save", json={"head": head, "sheets": {}})
    assert r.status_code == 200, r.text
    assert r.json()["key"] == {"mat_seq": w["m2"]}
    with db() as s:
        link = s.get(MfMatLink, w["m2"])
        assert (link.proc_task_key, link.use_task_key, link.linked_by) == (w["proc_key"], w["use_key"], w["dev"])
        assert s.get(MfMat, w["m2"]).alert_level == 2                                       # 바로 다시 계산했다
    head.update({"proc_task_seq": None, "use_task_seq": None})
    assert pm.post(f"{P8}/save", json={"head": head, "sheets": {}}).status_code == 200
    with db() as s:
        assert s.get(MfMatLink, w["m2"]) is None and s.get(MfMat, w["m2"]).alert_level == 0
    head.update({"proc_task_seq": 999999})
    assert pm.post(f"{P8}/save", json={"head": head, "sheets": {}}).status_code == 422


def test_5_8_ack_and_issue_jump(world, login_as, db):
    """# 05 5.8 규칙 ②: `경고 확인`(메모 필수, `MF_LINK`). `이슈 등록`은 04-09 새 문서를 `일정 지연`·제목 `{품명} 납품 지연`·내용(납품예정일·발주번호·제작 영향)·작업(소요 작업)으로 채워 열기만 한다."""
    w = world
    k = {"key": {"mat_seq": w["m1"]}}
    assert login_as("mfpm").post(f"{P8}/actions/ack", json={**k, "params": {"memo": ""}}).status_code == 422
    assert login_as("mfqa").post(f"{P8}/actions/ack", json={**k, "params": {"memo": "x"}}).status_code == 403
    r = login_as("mfpm").post(f"{P8}/jump/issue", json={"rows": [{"mat_seq": w["m1"]}]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["program_id"] == "04-09"
    h = j["init"]["head"]
    assert h["type_cd"] == code("4012", "일정 지연") and h["title"] == "고압 헤더 가공품 납품 지연" and h["pjt_seq"] == w["pjt"] and h["unit_seq"] == w["u2"] and h["task_seq"] == w["use_seq"]
    assert "최초 납품예정일 2026-12-28" in h["content"] and "현재 납품예정일 2027-01-22" in h["content"] and "제작 영향 18일" in h["content"]
    assert login_as("mfout").post(f"{P8}/jump/issue", json={"rows": [{"mat_seq": w["m1"]}]}).status_code == 403
    ok = login_as("mfdev").post(f"{P8}/actions/ack", json={**k, "params": {"memo": "협의"}})
    assert ok.status_code == 200 and "2건" in ok.json()["message"]
    with db() as s:
        assert s.get(MfMat, w["m1"]).alert_level == 9
    assert login_as("mfpm").post(f"{P8}/query", json={"cond": {}, "key": {"mat_seq": w["m1"]}}).json()["head"]["alert_text"] == "확인함 · 제작 영향"


def test_5_7_open_jump(world, login_as):
    """# 05 5.7: 줄을 두 번 누르면 05-08(`open_mat`). 줄이 없거나 못 보는 프로젝트는 422·403."""
    pm = login_as("mfpm")
    assert pm.post(f"{P7}/jump/open_mat", json={"rows": [{"mat_seq": world["m1"]}]}).json() == {"program_id": "05-08", "key": {"mat_seq": world["m1"]}}
    assert pm.post(f"{P7}/jump/open_mat", json={"rows": []}).status_code == 422
    assert login_as("mfout").post(f"{P7}/jump/open_mat", json={"rows": [{"mat_seq": world["m1"]}]}).status_code == 403


def test_5_14_mat_pick_and_codehelp(world, login_as, db):
    """# 05 5.14·7.9: 조달 선택 — 범위(이 작업·같은 모듈·같은 호기·프로젝트 전체), 경고만(기본), 검색어. 표시 문구 `고압 헤더 가공품 납품예정 01-22`. 코드도움 `mat`도 같은 줄."""
    w = world
    pm = login_as("mfpm")
    base = {"ref_type": "조달", "pjt_seq": w["pjt"]}
    rs = rows(q(pm, P14, base), "rows")
    assert sorted(x["item_name"] for x in rs) == ["고압 헤더 가공품", "지연 자재"] and {x["ref_type"] for x in rs} == {"조달"}
    r = next(x for x in rs if x["item_name"] == "고압 헤더 가공품")
    assert (r["ref_seq"], r["ref_label"], r["impact_days"], r["erp_delay_days"], r["stage"], r["alert_text"]) == (w["m1"], "고압 헤더 가공품 납품예정 01-22", 18, 0, "발주", "경고 · 제작 영향")
    t = {**base, "task_key": w["use_key"]}
    assert [x["item_name"] for x in rows(q(pm, P14, t), "rows")] == ["고압 헤더 가공품"]                              # 기본 범위 = 이 작업
    assert [x["item_name"] for x in rows(q(pm, P14, {**t, "scope": "module"}), "rows")] == ["고압 헤더 가공품"]    # 소요 작업 4.5.2는 고압 모듈 아래
    assert [x["item_name"] for x in rows(q(pm, P14, {**t, "scope": "unit"}), "rows")] == ["고압 헤더 가공품", "지연 자재"]
    assert sorted(x["item_name"] for x in rows(q(pm, P14, {**base, "open_only": False, "scope": "project"}), "rows")) == ["고압 헤더 가공품", "보일러 튜브", "지연 자재", "체결 볼트"]
    assert [x["item_name"] for x in rows(q(pm, P14, {**base, "q": "지연"}), "rows")] == ["지연 자재"]
    out = pm.post(f"{P14}/actions/pick", json={"rows": [r]}).json()["result"]["refs"]
    assert out == [{"ref_type": "조달", "ref_seq": w["m1"], "ref_label": "고압 헤더 가공품 납품예정 01-22"}]
    assert q(login_as("mfout"), P14, base).status_code == 403
    h = login_as("mfpm").get("/api/v1/pms/sy/codehelp/mat", params={"ctx": json.dumps({"pjt_seq": w["pjt"], "task_key": w["use_key"]})}).json()
    assert [x["mat_nm"] for x in h["rows"]] == ["고압 헤더 가공품"] and h["rows"][0]["mat_seq"] == w["m1"]
    assert login_as("mfout").get("/api/v1/pms/sy/codehelp/mat", params={"ctx": json.dumps({"pjt_seq": w["pjt"]})}).json()["rows"] == []


def test_5_7_task_codehelps(world, login_as):
    """# 05 5.7 규칙 ④·7.4: 작업 연결 창의 후보 — 조달 작업은 조달 STAGE 아래 `구매`, 소요 작업은 제작 STAGE 아래 같은 호기 작업. 검색어를 주면 STAGE 안 모든 말단 작업. 프로젝트 밖 사람은 빈 목록."""
    w = world
    c = login_as("mfpm")
    g = lambda kind, who=c, q="", **ctx: who.get(f"/api/v1/pms/sy/codehelp/{kind}", params={"q": q, "ctx": json.dumps(ctx)}).json()["rows"]
    assert [x["mat_proc_task_nm"] for x in g("mat_proc_task", pjt_seq=w["pjt"])] == ["[2호기] 가공품 입고"]
    assert g("mat_proc_task", pjt_seq=w["pjt"], unit_seq=w["u1"]) == []
    assert [x["mat_use_task_seq"] for x in g("mat_use_task", pjt_seq=w["pjt"], unit_seq=w["u2"])] == [w["tseq"][i] for i in (1, 2, 3, 4)]
    assert [x["mat_use_task_cd"] for x in g("mat_use_task", pjt_seq=w["pjt"], unit_seq=w["u2"], q="용접")] == ["453"]
    assert g("mat_proc_task", login_as("mfout"), pjt_seq=w["pjt"]) == [] and g("mat_use_task") == []


def test_5_7_excel_check_route_exists(world, login_as):
    """# 05 5.7 `엑셀 다운로드`: 01의 `check_excel_download`를 거치는 PMS 공통 엑셀 주소가 있다(행의 `pjt_seq`로 검사)."""
    r = login_as("mfpm").get(f"{P7}/excel", params={"pjt_seq": world["pjt"]})
    assert r.status_code == 200, r.text
