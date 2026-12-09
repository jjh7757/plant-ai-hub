"""자동전표계정설정 (ERP 05 5.13절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services
from erp.modules.ac.models import AcAutoSlipAcct, AcSlipType

from .slipfix import cust, item, journal, req, rows_of
from .slipkit import system_ctx

P = "/api/v1/ac/FrmWACAutoSlipAcct"
L = services.AutoSlipLine


def _types(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    assert r.json()["head"] is None
    return r.json()["sheets"]["types"]["rows"]


def _open(c, type_name):
    t = next(x for x in _types(c) if x["slip_type_name"] == type_name)
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"slip_type_seq": t["slip_type_seq"]}, "from": "types"})
    assert r.status_code == 200, r.text
    j = r.json()
    return j["head"], j["sheets"]["rows"]["rows"]


def _save(c, head, rows):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"types": [], "rows": rows}})


def _u(r, **kw):
    return {**r, "_state": "U", **kw}


def _acct_seq(db, cd):
    with db() as s:
        return services.find_account(s, cd).acct_seq


def test_definition_and_select_query(acc):  # 5.13 왼쪽 전표유형, 오른쪽 시트 열
    d = acc.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["types"] and d["sheets"][0]["select_query"] is True and d["sheets"][0]["editable"] is False
    cols = [c["name"] for c in d["sheets"][1]["columns"] if not c.get("hidden")]
    assert cols == ["serl", "dr_cr", "amt_source", "acct_rule", "acct_seq", "cfg_kind", "summary_fmt", "cust_source", "cc_source",
                    "cost_item_source", "evidence_source", "group_rule"]
    assert len(_types(acc)) >= 20
    head, rows = _open(acc, "세금계산서매출")
    assert head["slip_type_name"] == "세금계산서매출" and head["journal_method_nm"] == "자동분개"
    assert [(r["serl"], r["dr_cr"], r["amt_source"], r["acct_rule"], r["cfg_kind"]) for r in rows] == [
        (1, "D", "TOTAL", "CONFIG", "RECV_ACCT"), (2, "C", "SUPPLY", "ITEMASSET", "sales_acc"), (3, "C", "VAT", "FIXED", None)]
    assert rows[2]["acct_cd"] == "25500" and rows[2]["acct_nm"] == "부가세예수금" and rows[1]["group_rule"] == "ROW"
    assert rows[0]["summary_fmt"] == "{원천일} {거래처} {프로젝트번호}"


def test_seed_resave_is_unchanged(acc, db):  # seed 47행을 화면으로 다시 저장해도 같은 값
    def snap():
        with db() as s:
            return [tuple(getattr(a, c.key) for c in AcAutoSlipAcct.__table__.columns if c.key not in ("updated_at", "updated_by"))
                    for a in s.scalars(select(AcAutoSlipAcct).order_by(AcAutoSlipAcct.slip_type_seq, AcAutoSlipAcct.serl))]

    before = snap()
    assert len(before) == 47
    for t in _types(acc):
        head, rows = _open(acc, t["slip_type_name"])
        if rows:
            r = _save(acc, head, [_u(x) for x in rows])
            assert r.status_code == 200, (t["slip_type_name"], r.text)
    assert snap() == before


def test_rule_balance_check(acc):  # 5.13 규칙: 차변 금액원천 합 = 대변 금액원천 합
    head, rows = _open(acc, "세금계산서매출")
    vat = rows[2]
    r = _save(acc, head, [{**vat, "_state": "D"}])  # 부가세 대변을 지우면 어긋난다
    assert r.status_code == 422 and "같지 않습니다" in r.json()["message"] and "VAT" in r.json()["errors"][0]["message"]
    assert len(_open(acc, "세금계산서매출")[1]) == 3  # 롤백
    # 대변의 VAT를 SUPPLY로 바꾸면 SUPPLY 대변 2행·차변 TOTAL(=공급가액+부가세) 구조가 어긋난다
    r = _save(acc, head, [_u(vat, amt_source="SUPPLY")])
    assert r.status_code == 422
    # 구조가 맞는 변경(합계를 공급가액 + 부가세 두 행으로 나눔)은 저장된다
    tot = rows[0]
    r = _save(acc, head, [{**tot, "_state": "D"},
                          {"_state": "A", "serl": 4, "dr_cr": "D", "amt_source": "SUPPLY", "acct_rule": "CONFIG", "cfg_kind": "RECV_ACCT"},
                          {"_state": "A", "serl": 5, "dr_cr": "D", "amt_source": "VAT", "acct_rule": "CONFIG", "cfg_kind": "RECV_ACCT"}])
    assert r.status_code == 200, r.text
    assert [(x["serl"], x["amt_source"]) for x in _open(acc, "세금계산서매출")[1]] == [(2, "SUPPLY"), (3, "VAT"), (4, "SUPPLY"), (5, "VAT")]
    # 한쪽만 있는 새 설정은 거절된다
    new = {"_state": "A", "serl": 1, "dr_cr": "D", "amt_source": "TOTAL", "acct_rule": "RECVKIND"}
    assert _save(acc, _open(acc, "일반전표")[0], [new]).status_code == 422


def test_rule_values_by_acct_rule(acc, db):  # 계정결정방식별 값 검사(자동전표 처리가 읽는 뜻)
    head, rows = _open(acc, "구매매입정산처리")
    vat, pay = rows[1], rows[2]  # FIXED 13500 / CONFIG PAY_ACCT
    bad = lambda row, field: (lambda r: (r.status_code, r.json()["errors"][0]["field"]))(_save(acc, head, [row]))  # noqa: E731
    assert bad(_u(vat, acct_seq=None), "acct_seq") == (422, "acct_seq")  # 고정계정은 계정과목 필수
    assert bad(_u(vat, cfg_kind="RECV_ACCT"), "cfg_kind") == (422, "cfg_kind")  # 고정계정은 설정구분 없음
    assert bad(_u(pay, cfg_kind="VAT_RATE"), "cfg_kind") == (422, "cfg_kind")  # 환경설정 계정은 계정 하나를 돌려주는 설정구분만
    assert bad(_u(pay, cfg_kind="EXP_ACCT_RANGE"), "cfg_kind") == (422, "cfg_kind")
    assert bad(_u(pay, cfg_kind=None), "cfg_kind") == (422, "cfg_kind")
    assert bad(_u(pay, acct_seq=_acct_seq(db, "25100")), "acct_seq") == (422, "acct_seq")
    item_row = rows[0]  # ITEMASSET inv_acc
    assert bad(_u(item_row, cfg_kind="PAY_ACCT"), "cfg_kind") == (422, "cfg_kind")
    assert bad(_u(item_row, acct_seq=_acct_seq(db, "15300")), "acct_seq") == (422, "acct_seq")
    assert bad(_u(item_row, amt_source="NOPE"), "amt_source") == (422, "amt_source")
    assert bad(_u(item_row, group_rule="NOPE"), "group_rule") == (422, "group_rule")
    assert bad(_u(item_row, dr_cr="X"), "dr_cr") == (422, "dr_cr")
    assert bad(_u(vat, acct_seq=_acct_seq(db, "59100")), "acct_seq") == (422, "acct_seq")  # 집합계정은 결산전표 유형만
    assert bad({"_state": "A", "serl": 1, "dr_cr": "D", "amt_source": "VAT", "acct_rule": "FIXED", "acct_seq": vat["acct_seq"]}, "serl") == (422, "serl")
    # 결산전표 유형은 집합계정을 고정계정으로 쓸 수 있다(구조가 그대로이므로 저장된다)
    h2, r2 = _open(acc, "프로젝트원가전표")
    d1 = r2[0]
    assert _save(acc, h2, [_u(d1, acct_seq=_acct_seq(db, "59100"))]).status_code == 200
    # 입금구분·비용항목 계정은 계정과목·설정구분을 비운다
    h3, r3 = _open(acc, "입금")
    assert bad(_u(r3[0], cfg_kind="RECV_ACCT"), "cfg_kind") == (422, "cfg_kind")


def test_saved_settings_drive_auto_slip(acc, db):  # 저장한 설정대로 create_auto_slip이 분개한다(계정·설정구분·적요·거래처원천·집계단위)
    head, rows = _open(acc, "구매매입정산처리")
    debit, vat, pay = rows
    r = _save(acc, head, [_u(vat, acct_seq=_acct_seq(db, "26200"), summary_fmt="{원천일} 부가세 시험"),
                          _u(pay, cfg_kind="ADVANCE_ACCT", summary_fmt="{거래처} 정산 시험"),
                          _u(debit, group_rule="CASE", cust_source="NONE")])
    assert r.status_code == 200, r.text
    with system_ctx(), db() as s:
        c2 = cust(s, "C00002").cust_seq
        it = item(s, "TB-SA210A1-508").item_seq
        lines = [L({"SUPPLY": 20_000, "VAT": 2_000}, cust_seq=c2, item_seq=it), L({"SUPPLY": 10_000, "VAT": 1_000}, cust_seq=c2, item_seq=it)]
        res = services.create_auto_slip(s, req(s, "구매매입정산처리", lines, origin=("TSTORG", 81)))
        # 공급가액 두 행이 건별로 합쳐지고(집계단위 CASE), 부가세는 바뀐 고정계정(미지급비용), 합계는 바뀐 환경설정 계정(선수금)
        assert journal(s, res.slip_seq) == [("15300", 30_000, 0, None), ("26200", 3_000, 0, "C00002"), ("25900", 0, 33_000, "C00002")]
        slip_rows = rows_of(s, res.slip_seq)
        assert slip_rows[1].summary == "2026-12-15 부가세 시험" and slip_rows[2].summary.endswith("정산 시험")
        s.rollback()


def test_new_type_rows_and_cfg_kind_roundtrip(acc, db):  # 새 전표유형의 설정을 한 번에 쌓고 다시 조회해도 같다
    with db() as s:
        s.add(AcSlipType(slip_type_name="시험설정유형", type_kind=code("3002", "영업관리"), journal_method=code("3003", "자동분개"), use_yn=True))
    head, rows = _open(acc, "시험설정유형")
    assert rows == []
    new = [{"_state": "A", "serl": 1, "dr_cr": "D", "amt_source": "TOTAL", "acct_rule": "CONFIG", "cfg_kind": "RECV_ACCT", "group_rule": "CASE",
            "cust_source": "ORIGIN", "cc_source": "NONE", "cost_item_source": "PROJECT", "evidence_source": "ORIGIN", "summary_fmt": "{원천일}"},
           {"_state": "A", "serl": 2, "dr_cr": "C", "amt_source": "SUPPLY", "acct_rule": "ITEMASSET", "cfg_kind": "sales_acc", "group_rule": "ROW"},
           {"_state": "A", "serl": 3, "dr_cr": "C", "amt_source": "VAT", "acct_rule": "FIXED", "acct_seq": _acct_seq(db, "25500")}]
    r = _save(acc, head, new)
    assert r.status_code == 200, r.text
    got = _open(acc, "시험설정유형")[1]
    assert [(g["serl"], g["dr_cr"], g["amt_source"], g["acct_rule"], g["cfg_kind"], g["acct_cd"]) for g in got] == [
        (1, "D", "TOTAL", "CONFIG", "RECV_ACCT", None), (2, "C", "SUPPLY", "ITEMASSET", "sales_acc", None), (3, "C", "VAT", "FIXED", None, "25500")]
    assert got[0]["cost_item_source"] == "PROJECT" and got[0]["evidence_source"] == "ORIGIN"
    # 구조가 안 맞는 새 설정 하나(차변만)는 거절된다
    head2 = _open(acc, "시험설정유형")[0]
    r = _save(acc, head2, [{"_state": "A", "serl": 9, "dr_cr": "D", "amt_source": "COST", "acct_rule": "COSTITEM"}])
    assert r.status_code == 422 and "COST" in r.json()["errors"][0]["message"]
    # 행을 모두 지우면 구조 검사에 걸리지 않는다(설정 없는 유형)
    assert _save(acc, head2, [{**g, "_state": "D"} for g in got]).status_code == 200
    assert _open(acc, "시험설정유형")[1] == []


def test_save_without_head_and_no_change(acc):
    r = acc.post(f"{P}/save", json={"head": None, "sheets": {"rows": [{"_state": "A", "serl": 1, "dr_cr": "D", "amt_source": "TOTAL", "acct_rule": "RECVKIND"}]}})
    assert r.status_code == 404
    head, rows = _open(acc, "입금")
    r = _save(acc, head, [dict(x) for x in rows])  # 상태 없는 행만 = 바뀐 내용 없음
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]


def test_permissions(make_user, login_as):
    make_user("cost6", ["원가"])
    c = login_as("cost6")
    assert len(_types(c)) >= 20 and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"rows": []}}).status_code == 403
