"""시연 seed: 거래처(02 시연 시나리오 3절), 창고(5.55절), 표준 자재(5.48절)."""

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da.models import DaBizUnit, DaCust, DaCustKind, DaItem, DaItemUnit, DaUnit, DaWh
from erp.modules.da.screens.FrmWDACust import valid_biz_reg_no
from erp.modules.da.seed import s510_cust, s520_wh, s530_item
from erp.modules.da.services import is_mes_target_cust
from erp.modules.ifm.models import IfOutbox


def test_seed_customers(db):  # 02 3절 거래처 여섯, 5.52 규칙을 지킨 값
    with db() as s:
        custs = {c.cust_name: c for c in s.scalars(select(DaCust))}
        assert set(custs) == {"청솔에너지(주)", "대성정밀(주)", "한빛강관(주)", "한결비파괴검사(주)", "누리검사기술(주)", "한울산업(주)"}
        assert sorted(c.cust_cd for c in custs.values()) == [f"C0000{i}" for i in range(1, 7)]  # 7.5 채번
        assert all(valid_biz_reg_no(c.biz_reg_no) for c in custs.values())  # 검증번호
        assert all(c.trade_status == code("1104", "거래중") and c.domestic_kind == code("1103", "국내") for c in custs.values())
        assert all(c.name_key and "(주)" not in c.name_key for c in custs.values())  # 생략어를 뺀 이름
        kinds = {n: {code_n for code_n in s.scalars(select(DaCustKind.cust_kind).where(DaCustKind.cust_seq == c.cust_seq))}
                 for n, c in custs.items()}
        assert code("1101", "매출처") in kinds["청솔에너지(주)"]
        assert code("1101", "외주처") in kinds["대성정밀(주)"] and code("1101", "외주처") in kinds["한결비파괴검사(주)"]
        assert custs["한결비파괴검사(주)"].cust_class == code("1102", "검사용역")
        assert custs["한울산업(주)"].cust_class == code("1102", "사내협력사")
        # 9.4 IF-MES-01 대상: 외주처 종류, 분류 사내협력사·검사용역
        target = {n for n, c in custs.items() if is_mes_target_cust(s, c)}
        assert target == {"대성정밀(주)", "한결비파괴검사(주)", "한울산업(주)"}
        # 초기 데이터는 대기열에 쌓지 않는다([전체재전송])
        assert s.scalars(select(IfOutbox)).first() is None


def test_seed_is_idempotent(db):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        n = len(s.scalars(select(DaCust)).all())
        s510_cust.run(s)
        s530_item.run(s)
        assert len(s.scalars(select(DaCust)).all()) == n
        assert len(s.scalars(select(DaItem)).all()) == 4


def test_seed_warehouses_need_biz_units(db):  # 5.55 사업단위마다 자재·제품·불량·외주처 창고. 사업단위가 없으면 넣지 않고 기록
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        s520_wh.SKIPPED.clear()
        for cd, name, fac in (("P1", "본사·1공장", True), ("S1", "서울사무소", False)):
            if s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == cd)).first() is None:
                s.add(DaBizUnit(biz_unit_cd=cd, biz_unit_name=name, is_factory=fac))
        s.flush()
        s520_wh.run(s)
        assert set(s520_wh.SKIPPED) >= {"P2", "P3"} or s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P2")).first()
        whs = {w.wh_cd: w for w in s.scalars(select(DaWh).where(DaWh.biz_unit_seq.in_(
            select(DaBizUnit.biz_unit_seq).where(DaBizUnit.biz_unit_cd.in_(["P1", "S1"])))))}
        assert {"P1-MAT", "P1-FG", "P1-NG", "P1-OS01", "S1-MAT", "S1-FG", "S1-NG", "S1-OS01"} <= set(whs)
        assert whs["P1-MAT"].wh_type == code("1111", "자재창고") and whs["P1-FG"].wh_type == code("1111", "제품창고")
        assert whs["P1-NG"].wh_type == code("1111", "불량창고") and whs["P1-NG"].is_avail is False
        out = whs["P1-OS01"]
        assert out.wh_type == code("1111", "외주처창고") and out.wh_kind == code("1110", "기능창고")
        assert s.get(DaCust, out.cust_seq).cust_name == "대성정밀(주)"  # 가공외주 협력사별
        n = len(s.scalars(select(DaWh)).all())
        s520_wh.run(s)
        assert len(s.scalars(select(DaWh)).all()) == n  # 다시 돌려도 늘지 않는다
        s.rollback()


def test_seed_items(db):  # 5.48 표준 자재 몇 개: create_item을 지난 값
    with db() as s:
        items = {i.item_no: i for i in s.scalars(select(DaItem))}
        assert set(items) == {"TB-SA210A1-508", "PL-SA516G70-25", "WR-ER70S2-24", "CS-GRIND-125"}
        assert all(i.is_valued and i.item_status == code("1105", "사용") and i.sec_grade == 2 and i.data_origin == 1
                   for i in items.values())
        assert items["WR-ER70S2-24"].is_lot is True and items["TB-SA210A1-508"].is_lot is False  # 5.48 등록 안내
        assert items["TB-SA210A1-508"].material == "SA-210 Gr.A1"
        plate = items["PL-SA516G70-25"]
        ton = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "TON")).one()
        assert plate.purchase_unit_seq == ton.unit_seq
        row = s.get(DaItemUnit, (plate.item_seq, ton.unit_seq))
        assert (row.conv_num, row.conv_den) == (1000, 1)
        assert s.scalars(select(IfOutbox)).first() is None
