"""사용자정의코드등록 (ERP 01 5.26절) — 왼쪽 목록 + 오른쪽 상세 견본(규격 2.5절)."""

from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.da.models import DaCust, DaCustKind
from erp.modules.sy.models import SyMajorCode, SyMinorCode
from erp.modules.sy.seed.s100_codes import MAJORS as ERP01_MAJORS

P = "/api/v1/sy/FrmWSYMinorCode"


def _open(c, major):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"major_cd": major}, "from": "major"}).json()


def _save(c, major, rows):
    return c.post(f"{P}/save", json={"head": {"major_cd": major}, "sheets": {"minor": rows}})


def test_def_layout(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"] == {"left": ["major"], "left_width": 320}
    assert d["sheets"][0]["id"] == "major" and d["sheets"][0]["select_query"] is True
    assert d["change_log"] == {"tables": ["sy_minor_code"], "key": "major_cd"}
    assert d["head"]["key"] == ["major_cd"]


def test_left_list_then_detail(admin):
    q = admin.post(f"{P}/query", json={"cond": {"major_name": "%조달%"}}).json()
    assert q["head"] is None and list(q["sheets"]) == ["major"]
    # 다른 모듈의 대분류(02의 7010 프로젝트자재조달구분 등)가 같이 걸릴 수 있어 ERP 01 대분류만 본다
    own = {m[0] for m in ERP01_MAJORS}
    assert [r["major_cd"] for r in q["sheets"]["major"]["rows"] if r["major_cd"] in own] == ["1107"]
    d = _open(admin, "1101")
    assert d["head"]["major_name"] == "거래처종류" and list(d["sheets"]) == ["minor"]
    assert [r["minor_name"] for r in d["sheets"]["minor"]["rows"]] == ["매출처", "구매처", "외주처", "기타"]
    assert [c["name"] for c in d["sheets"]["minor"]["columns"]][-1] == "use_yn"  # 추가 열 없음


def test_extra_columns_and_save(admin, db):
    with db() as s:
        m = s.get(SyMajorCode, "1108")
        m.attr1_name, m.attr1_type = "기본값", "check"
        m.attr2_name, m.attr2_type, m.attr2_ref = "부가세구분", "code", "1109"
    d = _open(admin, "1108")
    cols = {c["name"]: c for c in d["sheets"]["minor"]["columns"]}
    assert cols["attr1"]["type"] == "check" and cols["attr1"]["label"] == "기본값"
    assert cols["attr2"]["type"] == "code" and cols["attr2"]["major"] == "1109"
    first = d["sheets"]["minor"]["rows"][0]
    r = _save(admin, "1108", [{**first, "_state": "U", "attr1": True, "attr2": code("1109", "과세")},
                              {"_state": "A", "minor_name": "간이과세", "sort_order": 9}])
    assert r.status_code == 200, r.text
    d2 = _open(admin, "1108")
    rows = {x["minor_name"]: x for x in d2["sheets"]["minor"]["rows"]}
    assert rows["일반과세율"]["attr1"] is True and rows["일반과세율"]["attr2_nm"] == "과세"
    assert rows["간이과세"]["minor_cd"] == "1108004"  # 대분류 + 순번 3자리
    assert code("1108", "간이과세") == "1108004"  # 저장 뒤 코드 캐시를 비운다
    # 변경내역: 대분류 키로 그 소분류들의 기록(prefix)
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYMinorCode", "table": "sy_minor_code",
                                                      "key": "1108"}).json()["rows"]
    assert any(h["row_key"] == "1108004" and h["action"] == "추가" for h in hist)


def test_rules(admin, db):
    # 시스템 대분류는 읽기만
    r = _save(admin, "1001", [{"_state": "A", "minor_name": "새상태"}])
    assert r.status_code == 409
    # 콤보고정(1103, 시스템 아님): 추가·삭제 불가, 이름은 고칠 수 있다
    r = _save(admin, "1103", [{"_state": "A", "minor_name": "기타"}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "minor"
    row = _open(admin, "1103")["sheets"]["minor"]["rows"][1]
    assert _save(admin, "1103", [{**row, "_state": "U", "minor_name": "해외(수출)"}]).status_code == 200
    assert code_name("1103002") == "해외(수출)"
    # 같은 이름 금지
    r = _save(admin, "1101", [{"_state": "A", "minor_name": "매출처"}])
    assert r.status_code == 422
    # 다른 테이블이 쓰는 소분류는 지울 수 없다
    with db() as s:
        c = DaCust(cust_cd="C1", cust_name="x")
        s.add(c)
        s.flush()
        s.add(DaCustKind(cust_seq=c.cust_seq, cust_kind=code("1101", "외주처")))
    rows = {x["minor_name"]: x for x in _open(admin, "1101")["sheets"]["minor"]["rows"]}
    r = _save(admin, "1101", [{**rows["외주처"], "_state": "D"}])
    assert r.status_code == 409 and "da_cust_kind" in r.json()["message"]
    assert _save(admin, "1101", [{**rows["기타"], "_state": "D"}]).status_code == 200
    # 미사용내역포함
    _save(admin, "1101", [{**rows["구매처"], "_state": "U", "use_yn": False}])
    assert "구매처" not in [x["minor_name"] for x in _open(admin, "1101")["sheets"]["minor"]["rows"]]
    q = admin.post(f"{P}/query", json={"cond": {"include_unused": True}, "key": {"major_cd": "1101"}}).json()
    assert "구매처" in [x["minor_name"] for x in q["sheets"]["minor"]["rows"]]
    with db() as s:
        assert s.get(SyMinorCode, "1101004") is None
    _ = select


def test_read_only_group(make_user, login_as):
    # 회계 그룹 = [운영] 사용자정의코드/운영정보 R(8.1절): 저장 불가
    make_user("acc", ["회계"])
    c = login_as("acc")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_rw"] is False and d["def"]["buttons"] == ["query"]
    assert _save(c, "1101", [{"_state": "A", "minor_name": "새종류"}]).status_code == 403
