"""관리항목등록 (ERP 05 5.9절)."""

from datetime import date

from sqlalchemy import select

from erp.modules.ac.models import AcAccount, AcMgmtItem, AcMgmtItemValue, AcSlipRow

from .slipkit import make_slip, system_ctx

P = "/api/v1/ac/FrmWACMgmtItem"


def _items(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    assert r.json()["head"] is None
    return r.json()["sheets"]["items"]["rows"]


def _item(c, name):
    return next(r for r in _items(c) if r["mgmt_name"] == name)


def _open(c, item_seq):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"mgmt_item_seq": item_seq}, "from": "items"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, items=None, values=None, head=None):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"items": items or [], "values": values or []}})


def _head(item):
    return {"mgmt_item_seq": item["mgmt_item_seq"], "mgmt_name": item["mgmt_name"], "value_source": item["value_source"]}


def test_definition_and_select_query(acc):  # 5.9 왼쪽 관리항목, 오른쪽 값
    d = acc.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["items"] and d["sheets"][0]["select_query"] is True
    assert [c["name"] for c in d["sheets"][0]["columns"]][:3] == ["mgmt_item_seq", "mgmt_name", "value_source"]
    names = [c["name"] for c in d["sheets"][1]["columns"]]
    assert names[2:7] == ["value_code", "value_name", "parent_value_seq", "use_yn", "sort_no"]
    assert {i["mgmt_name"] for i in _items(acc)} >= {"거래처", "복리후생비세목", "만기일"}
    welf = _item(acc, "복리후생비세목")
    q = _open(acc, welf["mgmt_item_seq"])
    assert q["head"]["mgmt_name"] == "복리후생비세목" and list(q["sheets"]) == ["values"]
    assert [v["value_name"] for v in q["sheets"]["values"]["rows"]] == ["간식대", "경조사비"]


def test_seed_resave_is_unchanged(acc, db):  # 화면으로 다시 저장해도 같은 값
    def snap():
        with db() as s:
            return ([(i.mgmt_name, i.value_source, i.use_yn) for i in s.scalars(select(AcMgmtItem).order_by(AcMgmtItem.mgmt_item_seq))],
                    [(v.mgmt_item_seq, v.value_seq, v.value_code, v.value_name, v.parent_value_seq, v.use_yn, v.sort_no)
                     for v in s.scalars(select(AcMgmtItemValue).order_by(AcMgmtItemValue.mgmt_item_seq, AcMgmtItemValue.value_seq))])

    before = snap()
    items = _items(acc)
    welf = _item(acc, "복리후생비세목")
    vals = _open(acc, welf["mgmt_item_seq"])["sheets"]["values"]["rows"]
    r = _save(acc, [{**i, "_state": "U"} for i in items], [{**v, "_state": "U"} for v in vals], _head(welf))
    assert r.status_code == 200, r.text
    assert snap() == before


def test_add_item_and_values_with_parent(acc):  # 5.9 관리항목·값·상위값(관리항목하위)
    r = _save(acc, [{"_state": "A", "mgmt_name": "시험세목", "value_source": "DIRECT", "use_yn": True}])
    assert r.status_code == 200, r.text
    it = _item(acc, "시험세목")
    head = _head(it)
    r = _save(acc, values=[{"_state": "A", "mgmt_item_seq": it["mgmt_item_seq"], "value_code": "T1", "value_name": "상위", "use_yn": True, "sort_no": 1},
                           {"_state": "A", "mgmt_item_seq": it["mgmt_item_seq"], "value_code": "T2", "value_name": "하위", "use_yn": True, "sort_no": 2}],
              head=head)
    assert r.status_code == 200, r.text
    vals = _open(acc, it["mgmt_item_seq"])["sheets"]["values"]["rows"]
    assert [v["value_seq"] for v in vals] == [1, 2]
    low = vals[1]
    r = _save(acc, values=[{**low, "_state": "U", "parent_value_seq": 1}], head=head)
    assert r.status_code == 200, r.text
    low = _open(acc, it["mgmt_item_seq"])["sheets"]["values"]["rows"][1]
    assert low["parent_value_cd"] == "T1" and low["parent_value_nm"] == "상위"
    # 하위 값이 매달린 값은 지울 수 없다
    up = _open(acc, it["mgmt_item_seq"])["sheets"]["values"]["rows"][0]
    r = _save(acc, values=[{**up, "_state": "D"}], head=head)
    assert r.status_code == 409 and "하위 값" in r.json()["message"]
    # 자기 자신·순환·다른 관리항목의 값을 상위값으로 둘 수 없다
    r = _save(acc, values=[{**up, "_state": "U", "parent_value_seq": 1}], head=head)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "parent_value_seq"
    r = _save(acc, values=[{**up, "_state": "U", "parent_value_seq": 2}], head=head)
    assert r.status_code == 422 and "서로를" in r.json()["errors"][0]["message"]
    r = _save(acc, values=[{**up, "_state": "U", "parent_value_seq": 99}], head=head)
    assert r.status_code == 422
    # 코드 중복
    r = _save(acc, values=[{"_state": "A", "mgmt_item_seq": it["mgmt_item_seq"], "value_code": "T1", "value_name": "중복"}], head=head)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "value_code"
    # 아래에서부터 지우면 지워진다
    low = _open(acc, it["mgmt_item_seq"])["sheets"]["values"]["rows"][1]
    assert _save(acc, values=[{**low, "_state": "D"}], head=head).status_code == 200
    # 관리항목을 지우면 값도 같이 지워진다
    assert _save(acc, [{**_item(acc, "시험세목"), "_state": "D"}]).status_code == 200
    assert all(i["mgmt_name"] != "시험세목" for i in _items(acc))


def test_values_only_for_direct_source(acc):  # 5.9 오른쪽은 값원천이 직접값일 때
    cust = _item(acc, "거래처")
    r = _save(acc, values=[{"_state": "A", "mgmt_item_seq": cust["mgmt_item_seq"], "value_code": "X", "value_name": "x"}], head=_head(cust))
    assert r.status_code == 409 and "직접 넣지 않습니다" in r.json()["message"]
    r = _save(acc, values=[{"_state": "A", "value_code": "X", "value_name": "x"}])  # 머리 없이
    assert r.status_code == 404


def test_item_validation(acc):
    r = _save(acc, [{"_state": "A", "mgmt_name": "거래처", "value_source": "TEXT"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mgmt_name"
    r = _save(acc, [{"_state": "A", "mgmt_name": "시험항목2", "value_source": "NOPE"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "value_source"
    r = _save(acc, [{"_state": "A", "mgmt_name": "중복검사", "value_source": "TEXT"}, {"_state": "A", "mgmt_name": "중복검사", "value_source": "TEXT"}])
    assert r.status_code == 422


def test_account_uses_item_blocks_delete(acc):  # 계정이 관리항목으로 쓰면 지울 수 없다
    it = _item(acc, "만기일")  # 아직 어느 계정도 쓰지 않는다 → 지울 수 있다
    assert _save(acc, [{**it, "_state": "D"}]).status_code == 200
    welf = _item(acc, "복리후생비세목")
    r = _save(acc, [{**welf, "_state": "D"}])
    assert r.status_code == 409 and "계정과목" in r.json()["message"] and "51100" in r.json()["message"]


def test_slip_used_item_and_value_locked(acc, db):  # 전표가 쓴 관리항목·값은 삭제·핵심 속성 변경 불가
    with system_ctx(), db() as s:
        make_slip(s, "20261202-8802", date(2026, 12, 2), [("51100", 10, 0, None, None), ("10100", 0, 10, None, None)])
        row = s.scalars(select(AcSlipRow).join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
                        .where(AcAccount.acct_code == "51100", AcSlipRow.summary == "시험")).first()
        row.acct_sub_seq, row.mgmt1_value = 1, "간식대"
    welf = _item(acc, "복리후생비세목")
    head = _head(welf)
    vals = _open(acc, welf["mgmt_item_seq"])["sheets"]["values"]["rows"]
    snack = next(v for v in vals if v["value_name"] == "간식대")
    other = next(v for v in vals if v["value_name"] == "경조사비")
    r = _save(acc, values=[{**snack, "_state": "D"}], head=head)
    assert r.status_code == 409 and "전표에 쓰여" in r.json()["message"]
    r = _save(acc, values=[{**snack, "_state": "U", "value_name": "간식비"}], head=head)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "value_name"
    assert _save(acc, values=[{**snack, "_state": "U", "use_yn": False}], head=head).status_code == 200  # 사용여부는 가능
    assert _save(acc, values=[{**other, "_state": "U", "value_name": "경조사비(변경)"}], head=head).status_code == 200  # 안 쓰인 값은 가능
    r = _save(acc, [{**welf, "_state": "U", "value_source": "TEXT"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "value_source"
    assert _save(acc, [{**welf, "_state": "U", "use_yn": False}]).status_code == 200


def test_permissions(make_user, login_as):
    make_user("cost2", ["원가"])
    c = login_as("cost2")
    assert not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert _save(c, [{"_state": "A", "mgmt_name": "남의항목", "value_source": "TEXT"}]).status_code == 403
