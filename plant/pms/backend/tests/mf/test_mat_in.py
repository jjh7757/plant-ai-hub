"""IF-PMS-08 자재 수신 (05 7.4절, 7.9절 견본, 9.3절): ERP가 보내는 본문 모양 그대로 서명해 넣는다. 저장·코드·등급·납품예정일 변경 이력·끝 표시·행 수 불일치·보류."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from pms.modules.mf.models import MfMat, MfMatAlert, MfMatDueHist
from pms.modules.sy.models import IfLog

from .mfkit import mat_row, post_mat

D = date


def mat(s, serl=7, unit_no="MFW-1-02", pjt=None):
    q = select(MfMat).where(MfMat.erp_bom_serl == serl, MfMat.erp_unit_no == unit_no)
    if pjt:
        q = q.where(MfMat.pjt_seq == pjt)
    return s.scalars(q).one()


def test_7_4_1_save_erp_body_shape(client, key, db, mfw):
    """# 05 7.4 1: 연동 키(프로젝트번호 + 재료자원 행 + 호기)로 저장. 호기번호로 호기를 찾고, 단위·구매거래처·등급·조달구분·진행 단계를 코드로 맞춘다. 납기 변경일수 = 현재 − 최초."""
    r = post_mat(client, key, "MFW-1", [mat_row()], request_id="11111111-1111-4111-8111-111111111111")
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 1 and r.json()["errors"] == [] and r.json()["warnings"] == []
    with db() as s:
        m = mat(s)
        assert (m.pjt_seq, m.unit_seq) == (mfw["pjt"], mfw["u2"])
        assert m.supply_kind_cd == code("5006", "전용자재") and m.stage_cd == code("5005", "발주")
        assert (m.item_no, m.item_name, m.spec, m.qty_unit, m.vendor_name, m.last_po_no) == ("HDR-T-01", "고압 헤더 가공품", "SA-516 Gr.70", "EA", "대성정밀(주)", "PO-2026-0112")
        assert m.need_qty == Decimal("1") and m.po_qty == Decimal("1") and m.in_qty == Decimal("0")
        assert (m.orig_due_date, m.cur_due_date, m.due_shift_days, m.erp_delay_days) == (D(2026, 12, 28), D(2027, 1, 22), 25, 0)   # 7.9 견본 +25
        assert m.sec_grade == code("1008", "사내")                                                                                 # 정수 2 → 코드
        assert m.is_gone is False and m.last_batch_id == "PU20270118-17" and m.alert_level == 0
        assert m.if_request_id == "11111111-1111-4111-8111-111111111111" and m.recv_at is not None
        assert s.scalars(select(MfMatDueHist).where(MfMatDueHist.mat_seq == m.mat_seq)).first() is None   # 처음 받은 값은 변경이 아니다


def test_7_4_1_common_unit_line_and_unit_key(client, key, db, mfw):
    """# 05 6.9·7.4 1: 같은 재료자원 행이라도 호기가 다르면 다른 줄이고, 호기 공통 줄은 호기번호가 빈 문자열이라 호기를 비운다."""
    r = post_mat(client, key, "MFW-1", [mat_row(7, "MFW-1-01"), mat_row(7, "MFW-1-02"), mat_row(7, "")])
    assert r.json()["processed"] == 3
    with db() as s:
        rows = list(s.scalars(select(MfMat).where(MfMat.pjt_seq == mfw["pjt"], MfMat.erp_bom_serl == 7).order_by(MfMat.erp_unit_no)))
        assert [(m.erp_unit_no, m.unit_seq) for m in rows] == [("", None), ("MFW-1-01", mfw["u1"]), ("MFW-1-02", mfw["u2"])]


def test_7_4_1_same_key_overwrites(client, key, db, mfw):
    """# 05 7.1 같은 건 다시 받기: 연동 키가 같으면 덮어쓴다(줄이 늘지 않는다). 단계·수량이 바뀐다."""
    post_mat(client, key, "MFW-1", [mat_row()])
    post_mat(client, key, "MFW-1", [mat_row(stage="납품", dlv_qty="1")], batch_id="PU20270119-18")
    with db() as s:
        assert len(s.scalars(select(MfMat).where(MfMat.pjt_seq == mfw["pjt"])).all()) == 1
        m = mat(s)
        assert m.stage_cd == code("5005", "납품") and m.dlv_qty == Decimal("1") and m.last_batch_id == "PU20270119-18"


def test_7_4_2_due_date_history_demo(client, key, db, mfw):
    """# 05 7.9 견본: 납품예정일 2026-12-28 → 2027-01-08(+11) → 2027-01-22(+14). 변경 때만 한 줄, 같은 값을 다시 받으면 늘지 않는다. 납기 변경일수 +25."""
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2026-12-28")], batch_id="B1")
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2027-01-08")], batch_id="B2")
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2027-01-22")], batch_id="B3")
    post_mat(client, key, "MFW-1", [mat_row(cur_due_date="2027-01-22")], batch_id="B4")
    with db() as s:
        m = mat(s)
        h = list(s.scalars(select(MfMatDueHist).where(MfMatDueHist.mat_seq == m.mat_seq).order_by(MfMatDueHist.due_hist_seq)))
        assert [(x.before_date, x.after_date, x.shift_days, x.po_no) for x in h] == [(D(2026, 12, 28), D(2027, 1, 8), 11, "PO-2026-0112"),
                                                                                    (D(2027, 1, 8), D(2027, 1, 22), 14, "PO-2026-0112")]
        assert m.due_shift_days == 25 and m.cur_due_date == D(2027, 1, 22)


def test_7_4_2_orig_due_is_kept_when_missing(client, key, db, mfw):
    """# 05 6.9: 최초 납품예정일은 한 번 받으면 지우지 않는다(ERP가 이후 비워 보내도)."""
    post_mat(client, key, "MFW-1", [mat_row()], batch_id="B1")
    post_mat(client, key, "MFW-1", [mat_row(orig_due_date=None)], batch_id="B2")
    with db() as s:
        assert mat(s).orig_due_date == D(2026, 12, 28)


def test_7_4_4_end_mark_hides_missing_rows(client, key, db, mfw):
    """# 05 7.4 4: 끝 표시의 행 수와 이번 배치로 받은 행 수가 같으면 이번 배치에 오지 않은 행을 `ERP에서 없어짐`으로 가린다. 다시 오면 끈다. 지우지 않는다."""
    post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8, item_name="튜브")], batch_id="B1")
    r = post_mat(client, key, "MFW-1", [mat_row(7)], batch_id="B2")
    assert r.json()["errors"] == [] and r.json()["warnings"] == []
    with db() as s:
        assert mat(s, 7).is_gone is False and mat(s, 8).is_gone is True and mat(s, 8).item_name == "튜브"
    post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8)], batch_id="B3")
    with db() as s:
        assert mat(s, 8).is_gone is False and mat(s, 7).last_batch_id == "B3"


def test_7_4_4_empty_batch_hides_all(client, key, db, mfw):
    """# 05 7.4 4 + ERP 잡: 보낼 줄이 없어도 전에 보낸 적이 있으면 빈 배치(행 0)를 보낸다. 행 수 0 = 끝 표시 0이라 모두 가린다."""
    post_mat(client, key, "MFW-1", [mat_row(7)], batch_id="B1")
    post_mat(client, key, "MFW-1", [], batch_id="B2")
    with db() as s:
        assert mat(s, 7).is_gone is True


def test_7_4_4_count_mismatch_hides_nothing_and_warns(client, key, db, mfw):
    """# 05 7.4 4: 끝 표시의 행 수가 받은 행 수와 다르면(덜 옴) 아무 행도 가리지 않고 경고를 남긴다(연동 기록의 warnings)."""
    post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8)], batch_id="B1")
    r = post_mat(client, key, "MFW-1", [mat_row(7)], batch_id="B2", end=5)
    assert r.status_code == 200
    assert len(r.json()["warnings"]) == 1 and "5" in r.json()["warnings"][0] and "1" in r.json()["warnings"][0]
    with db() as s:
        assert mat(s, 8).is_gone is False
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-08").order_by(IfLog.log_seq.desc())).first()
        assert log is not None


def test_7_4_4_no_end_mark_hides_nothing(client, key, db, mfw):
    """# 05 7.4 4: 끝 표시가 오지 않은 날도 가리지 않는다."""
    post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8)], batch_id="B1")
    post_mat(client, key, "MFW-1", [mat_row(7)], batch_id="B2", end=False)
    with db() as s:
        assert mat(s, 8).is_gone is False


def test_7_4_4_row_error_blocks_hiding(client, key, db, mfw):
    """# 05 7.4 4 + 9.3: 한 줄이 틀리면 그 줄만 errors에 담고(받은 줄 수가 모자라) 끝 표시가 맞지 않아 아무것도 가리지 않는다."""
    post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8)], batch_id="B1")
    r = post_mat(client, key, "MFW-1", [mat_row(7), mat_row(8, sec_grade=9)], batch_id="B2")
    j = r.json()
    assert j["processed"] == 1 and len(j["errors"]) == 1 and j["errors"][0]["key"].endswith(":8:MFW-1-02")
    assert len(j["warnings"]) == 1
    with db() as s:
        assert mat(s, 8).is_gone is False and mat(s, 8).last_batch_id == "B1"       # 틀린 줄은 되돌려져 이전 값 그대로


def test_7_4_4_gone_closes_open_alerts(client, key, db, mfw):
    """# 05 7.4 4: 켜진 행의 열린 경고는 닫고 경고 상태는 정상으로 둔다."""
    post_mat(client, key, "MFW-1", [mat_row(7, delay_days=5), mat_row(8)], batch_id="B1")
    from pms.modules.mf import mat_alert

    with db() as s:
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 18))
        assert mat(s, 7).alert_level == 2
    post_mat(client, key, "MFW-1", [mat_row(8)], batch_id="B2")
    with db() as s:
        m = mat(s, 7)
        assert m.is_gone and m.alert_level == 0
        assert all(a.closed_at is not None for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == m.mat_seq)))


def test_7_4_5_receive_does_not_compute_alerts(client, key, db, mfw):
    """# 05 7.4 5: 수신에서는 경고를 계산하지 않는다(ERP 지연 일수가 있어도 매일 배치 전에는 경고가 없다)."""
    post_mat(client, key, "MFW-1", [mat_row(7, delay_days=12)])
    with db() as s:
        m = mat(s)
        assert m.erp_delay_days == 12 and m.alert_level == 0
        assert s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == m.mat_seq)).first() is None


def test_7_1_codes_unknown_values_warn_but_keep_row(client, key, db, mfw):
    """# 05 7.1 코드 맞추기: 맞는 코드가 없으면 코드 칸을 비우고 경고를 남기되 받은 값을 버리지 않는다. 모르는 호기번호는 호기 없이 저장하고 경고."""
    r = post_mat(client, key, "MFW-1", [mat_row(9, "MFW-1-09", supply_kind={"code": "x", "name": "없는구분"}, stage="모르는단계")])
    j = r.json()
    assert j["processed"] == 1 and len(j["warnings"]) == 3
    with db() as s:
        m = mat(s, 9, "MFW-1-09")
        assert (m.supply_kind_cd, m.stage_cd, m.unit_seq) == (None, None, None) and m.item_name == "고압 헤더 가공품"


def test_7_1_grade_never_lowered(client, key, db, mfw):
    """# 05 7.1 등급·연동 계약 3: 받은 등급이 지금 저장된 등급보다 낮으면 지금 등급을 둔다."""
    post_mat(client, key, "MFW-1", [mat_row(sec_grade=3)], batch_id="B1")
    post_mat(client, key, "MFW-1", [mat_row(sec_grade=1)], batch_id="B2")
    with db() as s:
        assert mat(s).sec_grade == code("1008", "대외비")
    post_mat(client, key, "MFW-1", [mat_row(sec_grade=4)], batch_id="B3")
    with db() as s:
        assert mat(s).sec_grade == code("1008", "통제기술")


def test_7_1_project_missing_holds(client, key, db, mfw):
    """# 05 7.1 프로젝트 찾기: 프로젝트가 없으면 200으로 받고 `프로젝트 없음 번호`로 보류한다. 행은 저장되지 않는다."""
    r = post_mat(client, key, "NOPJT-9", [mat_row()])
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert s.scalars(select(MfMat).where(MfMat.item_no == "HDR-T-01")).first() is None


def test_7_4_1_design_names_also_accepted(client, key, db, mfw):
    """# 05 6.9 칸 이름과 ERP 키가 다른 곳(`erp_unit_no`·`qty_unit`·`erp_delay_days`)도 받는다(연동-요청.md)."""
    row = mat_row(7, "")
    row.pop("unit_no")
    row.pop("unit")
    row.pop("delay_days")
    row.update({"erp_unit_no": "MFW-1-02", "qty_unit": "SET", "erp_delay_days": 3, "supply_kind_cd": "전용자재"})
    row.pop("supply_kind")
    r = post_mat(client, key, "MFW-1", [row])
    assert r.json()["processed"] == 1
    with db() as s:
        m = mat(s)
        assert (m.qty_unit, m.erp_delay_days, m.unit_seq, m.supply_kind_cd) == ("SET", 3, mfw["u2"], code("5006", "전용자재"))


# ---------------------------------------------------------------- 연동 계약 6절 "순서": 옛 배치는 건너뛴다


def test_6_old_material_batch_is_skipped_as_a_whole(client, key, db, mfw):
    """# 연동 계약 6절·05 7.4절: 배치 번호 `PU{날짜}-{실행 순번}`이 이미 반영한 번호보다 작은 본문은 통째로 건너뛴다(skipped). 납품예정일이 되돌아가 변경 이력이 다시
    쌓이거나 끝 표시가 새 행을 `ERP에서 없어짐`으로 가리지 않는다. 같은 번호는 덮어쓴다. 번호가 이 모양이 아니면 거르지 않는다(위의 `B1`·`B2` 시험)."""
    post_mat(client, key, "MFW-1", [mat_row(7, cur_due_date="2027-01-22"), mat_row(8)], batch_id="PU20270117-18")
    old = post_mat(client, key, "MFW-1", [mat_row(7, cur_due_date="2026-12-28")], batch_id="PU20261120-1")  # 옛 배치(날짜가 이르다), 8번 줄이 없는 본문
    assert old.status_code == 200 and old.json()["processed"] == 0 and old.json()["skipped"] == 1 and any("옛 것" in w for w in old.json()["warnings"])
    same_day = post_mat(client, key, "MFW-1", [mat_row(7, cur_due_date="2026-12-28")], batch_id="PU20270117-9")  # 같은 날 실행 순번이 작다
    assert same_day.json()["skipped"] == 1
    with db() as s:
        m = mat(s, 7)
        assert m.cur_due_date == D(2027, 1, 22) and m.last_batch_id == "PU20270117-18" and not mat(s, 8).is_gone
        assert s.scalars(select(MfMatDueHist).where(MfMatDueHist.mat_seq == m.mat_seq)).all() == []
    same = post_mat(client, key, "MFW-1", [mat_row(7, cur_due_date="2027-01-22"), mat_row(8)], batch_id="PU20270117-18")  # 같은 번호는 덮어쓴다
    assert same.json()["processed"] == 2 and same.json()["skipped"] == 0
    newer = post_mat(client, key, "MFW-1", [mat_row(7, cur_due_date="2027-02-05"), mat_row(8)], batch_id="PU20270118-19")  # 더 새 번호는 반영
    assert newer.json()["processed"] == 2
    with db() as s:
        assert mat(s, 7).cur_due_date == D(2027, 2, 5) and mat(s, 7).last_batch_id == "PU20270118-19"
