"""`create_item`·`set_item_status`·`convert_to_base` (ERP 01 9.6절, 7.6·7.7·7.12절). 화면을 거치지 않고 부른다."""

import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid

from erp.modules.da import services
from erp.modules.da.models import DaItem, DaItemUnit
from erp.modules.ifm.models import IfOutbox
from erp.modules.sy.models import SyDataChangeLog, SyEnv

from .itemhelp import asset, item_kw, outbox_keys, unit


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def test_create_item_basic(db):  # 01 9.6 품목 생성, 7.12 평가대상, 7.8 변경 기록, 9.4 IF-MES-01
    with _ctx(), db() as s:
        seq = services.create_item(s, **item_kw(s))
        it = s.get(DaItem, seq)
        assert it.is_valued is True and it.sec_grade == 2 and it.data_origin == 1  # 4.6 기본값(사내·자사)
        assert it.class_l_seq and it.class_m_seq  # 소분류를 고르면 중·대분류가 따라 정해진다
        base = s.get(DaItemUnit, (seq, it.base_unit_seq))
        assert (base.conv_num, base.conv_den) == (1, 1)  # 5.47 기준단위 행 1:1 자동
        assert it.in_insp_yn is True  # 5.48 자재 자산분류의 수입검사 기본값
        assert outbox_keys(s) == ["items:T-001"]
        row = json.loads(s.scalars(select(IfOutbox)).one().payload)["rows"][0]
        assert row["item_no"] == "T-001" and row["class_s"]["name"] == "강판" and row["base_unit_cd"] == "KG" and row["base_unit_name"] == "KG"
        assert row["sec_grade"] == 2 and row["item_status"]["name"] == "사용"
        s.flush()
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "da_item",
                                                       SyDataChangeLog.row_key == str(seq))).all()
        assert [lg.work_kind for lg in logs] == ["추가"]
        s.rollback()


def test_valued_rule(db):  # 01 7.12 평가대상: 사내제작 또는 프로젝트제품이면 0
    with _ctx(), db() as s:
        a = services.create_item(s, **item_kw(s, "V1", proc_type="사내제작"))
        b = services.create_item(s, **item_kw(s, "V2", asset_name="프로젝트제품", class_name="배열회수보일러", proc_type="구매"))
        c = services.create_item(s, **item_kw(s, "V3", proc_type="외주제작"))
        assert [s.get(DaItem, x).is_valued for x in (a, b, c)] == [False, False, True]
        assert in_insp(s, a) is True and in_insp(s, b) is False  # 제상품 자산분류는 수입검사 꺼짐
        s.rollback()


def in_insp(s, seq):
    return s.get(DaItem, seq).in_insp_yn


def test_proc_type_required(db):  # 01 7.12 조달구분을 비우면 거부
    with _ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            services.create_item(s, **item_kw(s, proc_type=None))
        assert e.value.errors[0].field == "proc_type"
        s.rollback()


def test_required_and_codes(db):  # 01 5.48 필수 / 코드값 검사
    with _ctx(), db() as s:
        with pytest.raises(Invalid) as e:
            services.create_item(s, **item_kw(s, item_no="", vat_kind=None))
        assert {x.field for x in e.value.errors} >= {"item_no", "vat_kind"}
        with pytest.raises(Invalid):
            services.create_item(s, **item_kw(s, "Z1", sec_grade=9))
        with pytest.raises(Invalid):  # 대분류를 소분류 자리에
            from erp.modules.da.models import DaItemClass
            big = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 1)).first()
            services.create_item(s, **item_kw(s, "Z2", class_s_seq=big.class_seq))
        s.rollback()


def test_dup_item_no_and_combo(db):  # 01 7.6 품번 유일 + 환경설정 조합 유일
    with _ctx(), db() as s:
        services.create_item(s, **item_kw(s, "AB-1", "품명 하나", spec="규 격"))
        with pytest.raises(Invalid) as e:
            services.create_item(s, **item_kw(s, "AB-1", "다른 품명"))
        assert e.value.errors[0].field == "item_no"
        # 기본(품번만): 공백·대소문자만 다른 품번은 다른 품번이다
        services.create_item(s, **item_kw(s, "ab 1", "품명하나", spec="규격"))
        s.query(SyEnv).filter_by(env_key="DA_ITEM_DUP_CHECK").one().env_value = "품번+품명+규격"
        s.flush()
        with pytest.raises(Invalid) as e:
            services.create_item(s, **item_kw(s, "AB 1", "품명 하나", spec="규격"))
        assert "같은 품목" in e.value.errors[0].message
        services.create_item(s, **item_kw(s, "AB 1", "품명 둘", spec="규격"))  # 품명이 다르면 통과
        s.rollback()


def test_project_item_rules(db):  # 01 6.7 프로젝트 종속 품목, 호기순번 유일
    with _ctx(), db() as s:
        kw = item_kw(s, "H-01", asset_name="프로젝트제품", class_name="배열회수보일러", proc_type="사내제작")
        with pytest.raises(Invalid) as e:  # 호기품목은 프로젝트와 호기순번이 필수
            services.create_item(s, **kw, pjt_item_kind="호기품목")
        assert {x.field for x in e.value.errors} == {"pjt_seq", "unit_order"}
        services.create_item(s, **kw, pjt_item_kind="호기품목", pjt_seq=7, unit_order=1)
        with pytest.raises(Invalid) as e:
            services.create_item(s, **{**kw, "item_no": "H-02"}, pjt_item_kind="호기품목", pjt_seq=7, unit_order=1)
        assert e.value.errors[0].field == "unit_order"
        with pytest.raises(Invalid):  # 유형품목은 프로젝트를 비운다
            services.create_item(s, **{**kw, "item_no": "T-01"}, pjt_item_kind="유형품목", pjt_seq=7)
        services.create_item(s, **{**kw, "item_no": "T-02"}, pjt_item_kind="유형품목")
        with pytest.raises(Invalid):  # 호기순번은 호기품목만
            services.create_item(s, **{**kw, "item_no": "T-03"}, pjt_item_kind="프로젝트품목", pjt_seq=7, unit_order=2)
        s.rollback()


def test_set_item_status(db):  # 01 9.6 품목 상태 변경
    with _ctx(), db() as s:
        seq = services.create_item(s, **item_kw(s))
        s.query(IfOutbox).delete()
        services.set_item_status(s, seq, "사용")  # 같은 값이면 아무 일도 없다
        assert outbox_keys(s) == []
        services.set_item_status(s, seq, "중지")
        assert s.get(DaItem, seq).item_status == code("1105", "중지")
        assert outbox_keys(s) == ["items:T-001"]  # 중지도 상태로 보낸다(9.4)
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "da_item",
                                                       SyDataChangeLog.row_key == str(seq))).all()
        assert [lg.work_kind for lg in logs] == ["추가", "수정"]
        assert json.loads(logs[-1].changes)["item_status"] == [code("1105", "사용"), code("1105", "중지")]
        services.set_item_status(s, seq, code("1105", "사용"))  # 코드값도 받는다
        with pytest.raises(Invalid):
            services.set_item_status(s, seq, "삭제")
        from plant_common.errors import NotFound
        with pytest.raises(NotFound):
            services.set_item_status(s, 99999, "중지")
        s.rollback()


def test_set_item_status_blocked_by_stock(db):  # 01 9.6 현재고가 남은 품목은 중지 거부(04가 검사를 단다)
    fn = lambda s, seq: "현재고가 남아 있습니다"  # noqa: E731
    services.register_item_stock_check(fn)
    try:
        with _ctx(), db() as s:
            seq = services.create_item(s, **item_kw(s))
            with pytest.raises(Conflict):
                services.set_item_status(s, seq, "중지")
            assert s.get(DaItem, seq).item_status == code("1105", "사용")
            services.set_item_status(s, seq, "사용")  # 사용으로 바꾸는 것은 검사하지 않는다
            s.rollback()
    finally:
        services.ITEM_STOCK_CHECKS.remove(fn)


def test_convert_to_base(db):  # 01 7.7 단위 환산: 기준단위 수량 = 입력 × conv_num / conv_den, 기준단위 소수자리로 반올림
    with _ctx(), db() as s:
        seq = services.create_item(s, **item_kw(s))  # 기준단위 KG(소수 3자리)
        ton = unit(s, "TON")
        s.add(DaItemUnit(item_seq=seq, unit_seq=ton.unit_seq, conv_num=Decimal(1000), conv_den=Decimal(1)))
        g = unit(s, "L")
        s.add(DaItemUnit(item_seq=seq, unit_seq=g.unit_seq, conv_num=Decimal(1), conv_den=Decimal(3)))
        s.flush()
        assert services.convert_to_base(s, seq, ton.unit_seq, "2.5") == Decimal("2500.000")
        assert services.convert_to_base(s, seq, g.unit_seq, 1) == Decimal("0.333")
        assert services.convert_to_base(s, seq, g.unit_seq, 2) == Decimal("0.667")
        assert services.convert_to_base(s, seq, unit(s, "KG").unit_seq, "7") == Decimal("7.000")
        with pytest.raises(Invalid):
            services.convert_to_base(s, seq, unit(s, "EA").unit_seq, 1)
        s.rollback()


def test_update_item_locks(db):  # 01 5.48 수불이 생긴 뒤 기준단위·자산분류·조달구분 변경 불가
    fn = lambda s, seq: "수불이 있는 품목"  # noqa: E731
    services.register_item_ledger_check(fn)
    try:
        with _ctx(), db() as s:
            seq = services.create_item(s, **item_kw(s))
            with pytest.raises(Conflict):
                services.update_item(s, seq, {"base_unit_seq": unit(s, "TON").unit_seq})
            with pytest.raises(Conflict):
                services.update_item(s, seq, {"proc_type": "사내제작"})
            services.update_item(s, seq, {"spec": "새 규격"})  # 다른 칸은 된다
            assert s.get(DaItem, seq).spec == "새 규격"
            s.rollback()
    finally:
        services.ITEM_LEDGER_CHECKS.remove(fn)


def test_update_item_recomputes_valued_and_base_row(db):  # 01 7.12 저장 때 계산, 5.47 기준단위 행
    with _ctx(), db() as s:
        seq = services.create_item(s, **item_kw(s))
        services.update_item(s, seq, {"proc_type": "사내제작", "base_unit_seq": unit(s, "TON").unit_seq})
        it = s.get(DaItem, seq)
        assert it.is_valued is False
        units = [u.unit_seq for u in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == seq))]
        assert units == [unit(s, "TON").unit_seq]  # 옛 기준단위 행은 옮겨졌다
        with pytest.raises(Invalid):  # 품번은 만든 뒤 바꿀 수 없다(연동 키)
            services.update_item(s, seq, {"item_no": "BAD"})
        s.rollback()
