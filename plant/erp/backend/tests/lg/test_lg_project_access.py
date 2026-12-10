"""04 물류 기타출고입력의 프로젝트 데이터 권한(02 8.3절, 04 7.1절)과 부적합 연결 검사(5.5.5·5.6.7절)."""

import pytest

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.lg.models import LgEtcInout
from erp.modules.qc.models import QcNcr
from tests.lg.ledgerhelp import make_stock
from tests.pj.projectkit import make_confirmed_project

from .test_FrmWLGEtcOut import D, P, head, kind, open_doc, row, save


@pytest.fixture()
def outsider(make_user, login_as):
    """기타출고를 쓸 수 있지만 어떤 프로젝트의 권한도 없는 사용자."""
    make_user("lg_etc_out", ["구매/수입"])
    return login_as("lg_etc_out")


def _doc_with_project_row(admin, db, tag):
    pjt = make_confirmed_project(admin, db, units=1)
    u = pjt.unit_seqs[0]
    item, w1, *_ = make_stock(db, tag, [("구매입고", 20, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u}), ("구매입고", 20, D, {})])
    h = head(db, w1)
    k = save(admin, h, [row(item, w1, 2, pjt_seq=pjt.pjt_seq, unit_seq=u), row(item, w1, 1)])["key"]
    return pjt, item, w1, k


# ---------------------------------------------------------------- L1


def test_l1_outsider_cannot_update_delete_or_read_project_doc(admin, outsider, db):  # 8.3 문서에 이미 있는 행의 프로젝트 권한을 건다
    pjt, item, w1, k = _doc_with_project_row(admin, db, "T-LA-1")
    doc = open_doc(admin, k["etc_seq"])
    h, rows = doc["head"], doc["sheets"]["items"]["rows"]
    proj_row = next(r for r in rows if r["pjt_seq"])
    plain_row = next(r for r in rows if not r["pjt_seq"])
    # pjt_seq를 생략한 U 행
    omit = {k2: v for k2, v in proj_row.items() if k2 not in ("pjt_seq", "unit_seq")}
    r = save(outsider, h, [{**omit, "_state": "U", "qty": "5"}], status=403)
    assert r.status_code == 403
    # 권한 있는 행(프로젝트 없는 행)만 고쳐도 같은 문서의 다른 행이 권한 밖이라 막는다
    assert save(outsider, h, [{**plain_row, "_state": "U", "qty": "3"}], status=403).status_code == 403
    # D 행, 문서 삭제, 머리 값만 바꾸는 저장(전 행 원장을 다시 쓴다)
    assert save(outsider, h, [{**proj_row, "_state": "D"}], status=403).status_code == 403
    assert save(outsider, {**h, "io_date": "2026-12-09"}, [], status=403).status_code == 403
    assert outsider.post(f"{P}/delete", json={"key": k}).status_code == 403
    # 키 조회는 머리째 403, 키 없는 조회는 그 문서를 고르지 않는다
    assert outsider.post(f"{P}/query", json={"cond": {}, "key": k}).status_code == 403
    got = outsider.post(f"{P}/query", json={"cond": {}, "key": None}).json()
    assert got["head"] is None or got["head"]["etc_seq"] != k["etc_seq"]
    after = open_doc(admin, k["etc_seq"])
    assert [(x["serl"], x["qty"]) for x in after["sheets"]["items"]["rows"]] == [(x["serl"], x["qty"]) for x in rows]
    assert after["head"]["io_date"] == h["io_date"]
    with db() as s:
        assert s.get(LgEtcInout, k["etc_seq"]) is not None


# ---------------------------------------------------------------- L2


def _ncr(db, tag, *, pjt=None, unit=None, qty=2, lot=None, disp="폐기", confirmed=True, scrap_etc=None):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="test"), db() as s:
        n = QcNcr(ncr_no=tag, issue_date=D, pjt_seq=pjt, unit_seq=unit, qty=qty, lot_seq=lot, disp_kind=code("6035", disp, session=s) if disp else None,
                  disp_confirmed=confirmed, status=code("6036", "처리중", session=s), scrap_etc_seq=scrap_etc, mes_seq_no=1)
        s.add(n)
        s.flush()
        seq = n.ncr_seq
        s.commit()
        return seq


def _scrap(db, w1, **kw):
    return head(db, w1, etc_kind=kind(db, "불량폐기"), **kw)


def _scrap_of(db, ncr):
    with db() as s:
        return s.get(QcNcr, ncr).scrap_etc_seq


def test_l2_ncr_must_be_confirmed_scrap(admin, db):  # 5.5.5 처리유형 폐기 + 처리유형확정만 기타출고에 연결된다
    item, w1, *_ = make_stock(db, "T-LB-1", [("구매입고", 20, D, {})])
    for tag, kw in (("T-LB-N1", {"disp": "재작업"}), ("T-LB-N2", {"disp": None}), ("T-LB-N3", {"confirmed": False})):
        n = _ncr(db, tag, **kw)
        r = save(admin, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n)], status=422)
        assert r.json()["errors"][0]["field"] == "ncr_seq", (tag, r.text)
        assert _scrap_of(db, n) is None


def test_l2_ncr_already_linked_to_other_doc_is_not_overwritten(admin, db):  # 이미 다른 기타출고에 연결된 부적합을 덮어쓰지 않는다. 자기 문서는 허용
    item, w1, *_ = make_stock(db, "T-LB-2", [("구매입고", 30, D, {})])
    n = _ncr(db, "T-LB-N4")
    k1 = save(admin, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n)])["key"]
    assert _scrap_of(db, n) == k1["etc_seq"]
    r = save(admin, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n)], status=422)
    assert r.json()["errors"][0]["field"] == "ncr_seq"
    assert _scrap_of(db, n) == k1["etc_seq"]
    doc = open_doc(admin, k1["etc_seq"])
    save(admin, doc["head"], [{**doc["sheets"]["items"]["rows"][0], "_state": "U", "remark": "다시 저장"}])  # 자기 문서는 고칠 수 있다
    assert _scrap_of(db, n) == k1["etc_seq"]
    # 같은 문서의 두 행이 같은 부적합을 가리키면 막는다
    n2 = _ncr(db, "T-LB-N5")
    r = save(admin, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n2), row(item, w1, 2, ncr_seq=n2)], status=422)
    assert r.json()["errors"][0]["field"] == "ncr_seq"


def test_l2_row_must_match_ncr(admin, db):  # 5.5.5·5.6.7 행의 프로젝트·호기·품목(Lot)·수량이 부적합과 맞아야 한다
    pjt = make_confirmed_project(admin, db, units=2)
    u1, u2 = pjt.unit_seqs
    item, w1, *_ = make_stock(db, "T-LB-3", [("구매입고", 20, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u1}), ("구매입고", 20, D, {"pjt_seq": pjt.pjt_seq, "unit_seq": u2}),
                                           ("구매입고", 20, D, {})])
    n = _ncr(db, "T-LB-N6", pjt=pjt.pjt_seq, unit=u1, qty=2)
    ok_row = row(item, w1, 2, ncr_seq=n, pjt_seq=pjt.pjt_seq, unit_seq=u1)
    for bad in (row(item, w1, 2, ncr_seq=n),  # 프로젝트 없음
                row(item, w1, 2, ncr_seq=n, pjt_seq=pjt.pjt_seq, unit_seq=u2),  # 다른 호기
                row(item, w1, 1, ncr_seq=n, pjt_seq=pjt.pjt_seq, unit_seq=u1)):  # 수량이 대상수량과 다름
        r = save(admin, _scrap(db, w1), [bad], status=422)
        assert r.json()["errors"][0]["field"] in ("ncr_seq", "qty", "pjt_seq", "unit_seq"), r.text
        assert _scrap_of(db, n) is None
    # 품목: Lot이 있는 부적합이면 그 Lot의 품목이어야 한다
    lot_item, lw1, _, lots = make_stock(db, "T-LB-4", [("기타입고", 10, D, {"lot": 0})], lot=True)
    n_lot = _ncr(db, "T-LB-N7", lot=lots[0], qty=2)
    r = save(admin, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n_lot)], status=422)
    assert r.json()["errors"][0]["field"] in ("ncr_seq", "item_seq")
    k = save(admin, _scrap(db, lw1), [row(lot_item, lw1, 2, ncr_seq=n_lot, lot_seq=lots[0])])["key"]
    assert _scrap_of(db, n_lot) == k["etc_seq"]
    k = save(admin, _scrap(db, w1), [ok_row])["key"]
    assert _scrap_of(db, n) == k["etc_seq"]


def test_l2_ncr_of_forbidden_project_is_403(admin, outsider, db):  # 8.3 부적합의 프로젝트에 권한이 없으면 막는다
    pjt = make_confirmed_project(admin, db, units=1)
    item, w1, *_ = make_stock(db, "T-LB-5", [("구매입고", 10, D, {})])
    n = _ncr(db, "T-LB-N8", pjt=pjt.pjt_seq, unit=pjt.unit_seqs[0])
    r = save(outsider, _scrap(db, w1), [row(item, w1, 2, ncr_seq=n)], status=403)
    assert r.status_code == 403
    assert _scrap_of(db, n) is None


def test_l3_ncr_codehelp_hides_forbidden_projects(admin, outsider, db):  # 8.3 코드도움 lg_ncr은 권한 없는 프로젝트의 부적합을 내지 않는다
    pjt = make_confirmed_project(admin, db, units=1)
    mine = _ncr(db, "T-LC-N1", pjt=pjt.pjt_seq, unit=pjt.unit_seqs[0])
    free = _ncr(db, "T-LC-N2")

    def seqs(c):
        r = c.get("/api/v1/sy/codehelp/lg_ncr", params={"q": "T-LC"})
        assert r.status_code == 200, r.text
        return {x["lg_ncr_seq"] for x in r.json()["rows"]}

    assert {mine, free} <= seqs(admin)
    got = seqs(outsider)
    assert free in got and mine not in got


# ---------------------------------------------------------------- L4·L5 (수불 서비스)


def test_l4_record_ledger_rejects_biz_unit_that_differs_from_warehouse(db):  # 7.10 넘긴 사업단위가 창고의 사업단위와 다르면 막는다
    from decimal import Decimal

    from plant_common.errors import Invalid
    from tests.lg.ledgerhelp import ctx, new_item, rec, whs

    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-LD-1"), whs(s)
        with pytest.raises(Invalid, match="사업단위"):
            rec(s, item, w1, "1", biz_unit_seq=w1.biz_unit_seq + 1000)
        rec(s, item, w1, "1", biz_unit_seq=w1.biz_unit_seq)  # 같으면 된다
        rec(s, item, w1, "1", src=("PUIN", 2, 1))  # 안 넘기면 창고의 사업단위
        s.rollback()
    _ = Decimal


def test_l5_reopen_without_acc_unit_is_blocked(db):  # 7.10 회계단위가 없어 원가 마감 상태를 확인할 수 없으면 마감취소를 막는다
    from erp.modules.da.models import DaBizUnit
    from plant_common.errors import Conflict
    from tests.lg.ledgerhelp import ctx, whs
    from erp.modules.lg import services

    with ctx(), db() as s:
        w1, _ = whs(s)
        services.close_ledger(s, biz_unit_seq=w1.biz_unit_seq, ym="203001", close_kind="자재")
        s.get(DaBizUnit, w1.biz_unit_seq).acc_unit_seq = None
        s.flush()
        with pytest.raises(Conflict, match="회계단위가 없어"):
            services.reopen_ledger(s, biz_unit_seq=w1.biz_unit_seq, ym="203001", close_kind="자재")
        s.rollback()
