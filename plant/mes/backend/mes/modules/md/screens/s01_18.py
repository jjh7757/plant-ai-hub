"""01-18 조직·거래처·창고조회 (MES 01 5.18절, 7.2절, 6.6절 `md_plant`·`md_dept`·`md_worker`·`md_cust`·`md_wh`).

- 모두 읽기다. 탭 [공장](01-02와 같은 열, 읽기), [부서], [사원], [거래처], [창고].
- 데이터 권한(7.2절): 공장 탭은 읽기 공장만, **사원 탭은 읽기 공장 안의 작업자만**, 창고 탭도 읽기 공장의 것만 보인다. 부서·거래처는 공장이 없는 기준이라 거르지 않는다.
  조회조건 `공장`(선택)을 주면 공장·사원·창고 탭을 그 공장으로 좁힌다(읽기 공장이 아니면 403).
- 사원 탭에는 이메일이 없다(알림 발송에만 쓴다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, screen

from ..models import MdCust, MdDept, MdPlant, MdWh, MdWorker
from ._common import need_read_plant, plant_cond, plant_names, read_plants
from .s01_02 import COLS as PLANT_COLS_RW
from .s01_02 import plant_rows

PID = "01-18"

PLANT_COLS = [c.model_copy(update={"readonly": True, "required": False}) for c in PLANT_COLS_RW]
DEPT_COLS = [
    F("dept_seq", "부서", "int", hidden=True),
    F("dept_cd", "부서코드", readonly=True, width=80),
    F("dept_name", "부서명", readonly=True, width=140),
    F("up_dept_nm", "상위부서", readonly=True, width=140),
    F("biz_unit_nm", "사업단위", readonly=True, width=130),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]
WORKER_COLS = [
    F("worker_seq", "작업자", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=90),
    F("worker_name", "성명", readonly=True, width=90),
    F("plant_nm", "공장", readonly=True, width=110),
    F("dept_nm", "부서", readonly=True, width=110),
    F("work_dept_nm", "근무부서", readonly=True, width=110),
    F("job", "직무", "code", major="2006", readonly=True, width=80),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True, width=90),
    F("cust_nm", "소속업체", readonly=True, width=130),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("contract_from", "계약시작일", "date", readonly=True, width=100),
    F("contract_to", "계약종료일", "date", readonly=True, width=100),
    F("erp_changed_at", "최종 수신일시", "datetime", readonly=True, width=140),
]
CUST_COLS = [
    F("cust_seq", "거래처", "int", hidden=True),
    F("cust_cd", "거래처코드", readonly=True, width=90),
    F("cust_name", "거래처명", readonly=True, width=170),
    F("biz_reg_no", "사업자번호", readonly=True, width=100),
    F("cust_class", "거래처분류", "code", major="1102", readonly=True, width=90),
    F("cust_kinds_nm", "거래처종류", readonly=True, width=140),
    F("trade_status", "거래상태", "code", major="1104", readonly=True, width=80),
]
WH_COLS = [
    F("wh_seq", "창고", "int", hidden=True),
    F("wh_cd", "창고코드", readonly=True, width=90),
    F("wh_name", "창고명", readonly=True, width=150),
    F("plant_nm", "공장", readonly=True, width=110),
    F("wh_type", "창고종류", "code", major="1111", readonly=True, width=90),
    F("os_cust_nm", "외주거래처", readonly=True, width=150),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]


def _sheet(id_, label, key, cols) -> Sheet:
    return Sheet(id=id_, label=label, key=key, columns=cols, editable=False, row_add=False, row_delete=False)


@screen(PID)
class OrgInfoScreen(Screen):
    module = "md"
    name = "조직·거래처·창고조회"
    kind = "조회"
    cond = [plant_cond(required=False)]
    tabs = [Tab(id="plant", label="공장", blocks=["plant"]), Tab(id="dept", label="부서", blocks=["dept"]),
            Tab(id="worker", label="사원", blocks=["worker"]), Tab(id="cust", label="거래처", blocks=["cust"]),
            Tab(id="wh", label="창고", blocks=["wh"])]
    sheets = [
        _sheet("plant", "공장", ["plant_seq"], PLANT_COLS),
        _sheet("dept", "부서", ["dept_seq"], DEPT_COLS),
        _sheet("worker", "사원", ["worker_seq"], WORKER_COLS),
        _sheet("cust", "거래처", ["cust_seq"], CUST_COLS),
        _sheet("wh", "창고", ["wh_seq"], WH_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        plants_ok = [plant] if plant else read_plants(ctx)

        plants = list(s.scalars(select(MdPlant).where(MdPlant.plant_seq.in_(plants_ok or [-1]), MdPlant.erp_deleted == False)  # noqa: E712
                                .order_by(MdPlant.biz_unit_cd)))
        names = {p.biz_unit_cd: p.plant_name for p in s.scalars(select(MdPlant))}
        depts = list(s.scalars(select(MdDept).order_by(MdDept.dept_cd)))
        dept_name = {d.dept_cd: d.dept_name for d in depts}
        drows = [{"dept_seq": d.dept_seq, "dept_cd": d.dept_cd, "dept_name": d.dept_name,
                  "up_dept_nm": dept_name.get(d.up_dept_cd, d.up_dept_cd),
                  "biz_unit_nm": f"{d.biz_unit_cd} {names[d.biz_unit_cd]}" if d.biz_unit_cd in names else d.biz_unit_cd,
                  "use_yn": d.use_yn} for d in depts]

        workers = list(s.scalars(select(MdWorker).where(MdWorker.plant_seq.in_(plants_ok or [-1]), MdWorker.erp_deleted == False)  # noqa: E712
                                 .order_by(MdWorker.emp_no).limit(5000)))
        pnames = plant_names(s, {w.plant_seq for w in workers})
        custs_all = {c.cust_seq: c.cust_name for c in s.scalars(select(MdCust))}
        wrows = [{"worker_seq": w.worker_seq, "emp_no": w.emp_no, "worker_name": w.worker_name,
                  "plant_nm": pnames.get(w.plant_seq), "dept_nm": dept_name.get(w.dept_cd, w.dept_cd),
                  "work_dept_nm": dept_name.get(w.work_dept_cd, w.work_dept_cd), "job": w.job, "employ_type": w.employ_type,
                  "emp_kind": w.emp_kind, "cust_nm": custs_all.get(w.cust_seq), "work_status": w.work_status,
                  "contract_from": w.contract_from, "contract_to": w.contract_to, "erp_changed_at": w.erp_changed_at}
                 for w in workers]

        crows = [{"cust_seq": c.cust_seq, "cust_cd": c.cust_cd, "cust_name": c.cust_name, "biz_reg_no": c.biz_reg_no,
                  "cust_class": c.cust_class,
                  "cust_kinds_nm": ", ".join(code_name(k.strip(), session=s) or k.strip() for k in c.cust_kinds.split(",") if k.strip()),
                  "trade_status": c.trade_status}
                 for c in s.scalars(select(MdCust).order_by(MdCust.cust_cd))]

        whs = list(s.scalars(select(MdWh).where(MdWh.plant_seq.in_(plants_ok or [-1])).order_by(MdWh.wh_cd)))
        wh_plants = plant_names(s, {h.plant_seq for h in whs})
        hrows = [{"wh_seq": h.wh_seq, "wh_cd": h.wh_cd, "wh_name": h.wh_name, "plant_nm": wh_plants.get(h.plant_seq),
                  "wh_type": h.wh_type, "os_cust_nm": custs_all.get(h.os_cust_seq), "use_yn": h.use_yn} for h in whs]
        return {"head": None, "sheets": {"plant": {"rows": plant_rows(s, plants)}, "dept": {"rows": drows},
                                         "worker": {"rows": wrows}, "cust": {"rows": crows}, "wh": {"rows": hrows}}}
