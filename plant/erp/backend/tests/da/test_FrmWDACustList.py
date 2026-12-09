"""거래처조회 (ERP 01 5.53절). 거래처등록 견본(`FrmWDACust`)과의 Jump 짝."""

from plant_common.codes import code

from erp.modules.da.models import DaCust

P = "/api/v1/da/FrmWDACustList"
CUST = "/api/v1/da/FrmWDACust"


def _q(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["list"]["rows"]


def test_def(admin):  # 5.53 조건·열·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [c["label"] for c in d["cond"]] == ["거래처명", "사업자번호", "거래처종류", "거래처분류", "국내외구분", "거래상태", "담당부서"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "거래처코드", "거래처명", "사업자번호", "대표자", "거래처종류", "거래처분류", "국내외구분", "거래상태", "담당부서", "담당자",
        "대표이메일", "전화"]
    assert d["jumps"] == [{"id": "to_cust", "label": "거래처등록", "target": "FrmWDACust", "from": "list"}]
    assert d["sheets"][0]["dblclick_jump"] == "to_cust"


def test_query_and_filters(admin):  # 5.53 거래처종류는 쉼표로, 조건
    rows = _q(admin)
    names = [r["cust_name"] for r in rows]
    assert names[:3] == ["청솔에너지(주)", "대성정밀(주)", "한빛강관(주)"]  # 시연 seed(코드순)
    dae = next(r for r in rows if r["cust_name"] == "대성정밀(주)")
    assert dae["cust_kinds"] == "구매처, 외주처" or dae["cust_kinds"] == "외주처, 구매처"
    assert dae["cust_class_nm"] == "가공외주" and dae["domestic_kind_nm"] == "국내" and dae["trade_status_nm"] == "거래중"
    assert [r["cust_name"] for r in _q(admin, cust_name="한빛")] == ["한빛강관(주)"]
    assert {r["cust_name"] for r in _q(admin, cust_kind=code("1101", "외주처"))} == {"대성정밀(주)", "한결비파괴검사(주)"}
    assert {r["cust_name"] for r in _q(admin, cust_class=code("1102", "검사용역"))} == {"한결비파괴검사(주)"}
    assert len(_q(admin, domestic_kind=code("1103", "해외"))) == 0
    assert len(_q(admin, trade_status=code("1104", "거래중지"))) == 0
    biz = next(r for r in rows if r["cust_name"] == "한빛강관(주)")["biz_reg_no"]
    assert [r["cust_name"] for r in _q(admin, biz_reg_no=biz[:3] + "-" + biz[3:5] + "-" + biz[5:])] == ["한빛강관(주)"]


def test_dept_filter(admin, db):  # 5.53 담당부서 조건
    with db() as s:
        from erp.modules.da.models import DaDept
        d = DaDept(dept_cd="DT1", dept_name="시험부서")
        s.add(d)
        s.flush()
        s.query(DaCust).filter_by(cust_name="한빛강관(주)").one().charge_dept_seq = d.dept_seq
        dseq = d.dept_seq
    rows = _q(admin, charge_dept_seq=dseq)
    assert [r["cust_name"] for r in rows] == ["한빛강관(주)"] and rows[0]["charge_dept_nm"] == "시험부서"


def test_dblclick_jump_opens_registration(admin):  # 5.53 Jump [거래처등록] = 두 번 누름
    row = next(r for r in _q(admin) if r["cust_name"] == "한빛강관(주)")
    j = admin.post(f"{P}/jump/to_cust", json={"rows": [row]}).json()
    assert j == {"program_id": "FrmWDACust", "key": {"cust_seq": row["cust_seq"]}}
    q = admin.post(f"{CUST}/query", json={"cond": {}, "key": j["key"]}).json()  # 거래처등록이 그 키로 열린다
    assert q["head"]["cust_name"] == "한빛강관(주)" and q["sheets"]["kind"]["rows"][0]["cust_kind_nm"] == "구매처"
    assert admin.post(f"{P}/jump/to_cust", json={"rows": []}).status_code == 404
    assert admin.post(f"{P}/jump/to_cust", json={"rows": [{"cust_seq": 99999}]}).status_code == 404


def test_registration_jump_to_list_matches_cond(admin):  # 거래처등록 견본의 Jump는 init.head로 거래처명 조건을 넘긴다 → 같은 칸 이름
    j = admin.post(f"{CUST}/jump/to_list", json={"rows": [{"cust_name": "한빛"}]}).json()
    assert j == {"program_id": "FrmWDACustList", "cond": {"cust_name": "한빛"}}  # 응답 ③(규격 2.6절)
    cond_names = [c["name"] for c in admin.get(f"{P}/def").json()["def"]["cond"]]
    assert "cust_name" in cond_names  # 견본이 넘기는 칸이 이 화면의 조회조건에 있다
    assert [r["cust_name"] for r in _q(admin, **j["cond"])] == ["한빛강관(주)"]


def test_permissions(make_user, login_as):  # 8.1 [기본] 거래처정보: 생산 R, 인사·협력사 없음
    make_user("hr", ["인사"])
    make_user("prod", ["생산"])
    hr, prod = login_as("hr"), login_as("prod")
    assert hr.get(f"{P}/def").status_code == 403 and hr.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert prod.post(f"{P}/query", json={"cond": {}}).status_code == 200
    # 거래처등록 권한이 없는 사람은 Jump도 막힌다(대상 화면의 읽기 권한, 규격 2절)
    assert hr.post(f"{P}/jump/to_cust", json={"rows": [{"cust_seq": 1}]}).status_code == 403
