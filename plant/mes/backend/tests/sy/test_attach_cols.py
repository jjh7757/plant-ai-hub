"""첨부 API의 묶음 칸 찾기: 이름이 `attach_group_seq`로 끝나는 칸은 모두 첨부 묶음 칸이다(04 `ht_charge.chart_attach_group_seq`)."""

from __future__ import annotations

from sqlalchemy import Table

from mes.db import Base
from mes.modules.ht.models import HtCharge
from mes.modules.sy import attach_services as att
from mes.modules.sy.attach_api import _file_key_cols

from tests.ht.helpers import plan_charge, scene, user_as


def test_key_cols_by_suffix():
    names = [c.name for c in _file_key_cols(Base.metadata.tables["ht_charge"])]
    assert names == ["chart_attach_group_seq"]
    # 기존 이름도 그대로 찾는다
    assert any("attach_group_seq" in n for t in Base.metadata.tables.values() for n in [c.name for c in _file_key_cols(t)])
    for t in Base.metadata.tables.values():
        for c in _file_key_cols(t):
            assert isinstance(t, Table) and c.name.endswith("attach_group_seq")


def test_other_user_reads_charge_chart_bundle(db, make_user, login_as):  # 04-14 읽기 권한이 있으면 만든 사람이 아니어도 목록을 읽는다
    with db() as s:
        sc = scene(s, "AC")
        ch = plan_charge(s, sc)
        gseq, _ = att.attach_put(None, [("chart.pdf", b"%PDF-1.4 x")], "사내", "자사", "04", "ht_charge", ch.charge_seq,
                                 "POP촬영", session=s)
        s.get(HtCharge, ch.charge_seq).chart_attach_group_seq = gseq
    reader = user_as(make_user, login_as, "t_ac_reader", ["WELDENG"])
    r = reader.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=04-14")
    assert r.status_code == 200, r.text
    assert len(r.json()["rows"]) == 1
    nobody = user_as(make_user, login_as, "t_ac_nobody", [])
    assert nobody.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=04-14").status_code == 403


def test_register_rev_table_keeps_all(db):  # 두 모듈이 차례로 등록해도 둘 다 남고, 같은 값 재등록도 된다
    att.register_rev_table("zz_a_rev")
    att.register_rev_table("zz_b_rev")
    att.register_rev_table("zz_a_rev")
    try:
        assert "zz_a_rev" in att.REV_TABLES and "zz_b_rev" in att.REV_TABLES
        assert {"md_std_doc_rev", "md_drawing_rev", "wd_wps_rev", "wd_pqr"} <= set(att.REV_TABLES)
        assert list(att.REV_TABLES).count("zz_a_rev") == 1
    finally:
        att.REV_TABLES._d.pop("zz_a_rev", None)
        att.REV_TABLES._d.pop("zz_b_rev", None)
