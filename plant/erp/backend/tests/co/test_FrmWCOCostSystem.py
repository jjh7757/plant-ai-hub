"""원가계산체계정의 (ERP 06 5.2절, 3.2절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoCloseRun, CoEnv

P = "/api/v1/co/FrmWCOCostSystem"


def _head(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["head"]


def _save(c, head):
    return c.post(f"{P}/save", json={"head": head, "sheets": {}})


def test_def_and_seed_values(admin):  # 5.2 패널 항목과 3.2절 우리 값
    d = admin.get(f"{P}/def").json()["def"]
    labels = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert labels[:9] == ["자재단가계산단위", "상품단가계산단위", "제품단가계산단위", "프로젝트원가계산단위", "총원가계산단위",
                          "상품재고자산평가법", "자재재고자산평가법", "제품재고자산평가법", "평가법 변경 잠금"]
    h = _head(admin)
    assert (h["mat_unit"], h["goods_unit"], h["prod_unit"], h["pjt_cost_unit"]) == ("회계단위",) * 4
    assert (h["mat_eval_method"], h["goods_eval_method"], h["prod_eval_method"]) == ("프로젝트개별법", "월총평균법", "월총평균법")
    assert h["eval_locked"] is False


def test_resave_same_head_changes_nothing(admin):  # seed 값을 화면으로 다시 저장해도 같다
    r = _save(admin, _head(admin))
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]


def test_change_when_no_run(admin, db):
    h = _head(admin)
    assert _save(admin, {**h, "mat_eval_method": "월총평균법", "mat_unit": "사업부문"}).status_code == 200
    h2 = _head(admin)
    assert h2["mat_eval_method"] == "월총평균법" and h2["mat_unit"] == "사업부문"
    with db() as s:
        assert s.scalars(select(CoEnv).where(CoEnv.env_key == "MAT_UNIT")).one().env_value == "사업부문"


def test_choices_and_fixed_prod_method(admin):  # 3.2 선택지, 제품재고자산평가법은 월총평균법 고정
    h = _head(admin)
    assert _save(admin, {**h, "pjt_cost_unit": "사업부문"}).status_code == 422  # 회계단위만
    assert _save(admin, {**h, "mat_eval_method": "후입선출법"}).status_code == 422
    assert _save(admin, {**h, "prod_unit": "생산사업장"}).status_code == 200
    assert _save(admin, {**_head(admin), "prod_eval_method": "이동평균법"}).status_code == 403
    assert _head(admin)["prod_eval_method"] == "월총평균법"


def test_required_fields(admin):
    r = _save(admin, {**_head(admin), "mat_unit": None})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mat_unit"


def test_eval_method_locked_after_a_run(admin, db):  # 5.2 규칙: 결산 실행이 있으면 평가법을 바꿀 수 없다
    with db() as s:
        s.add(CoCloseRun(acc_unit_seq=1, yyyymm="202612", close_kind=code("8004", "PJT", session=s),
                         status=code("8005", "진행중", session=s)))
    h = _head(admin)
    assert h["eval_locked"] is True
    r = _save(admin, {**h, "mat_eval_method": "월총평균법"})
    assert r.status_code == 409 and "재시작월" in r.json()["message"]
    assert _save(admin, {**h, "mat_unit": "사업부문"}).status_code == 200  # 단가계산단위는 이 규칙이 묶지 않는다
    # 바꾸려면 원가 재시작월을 새로 정한다 (환경설정(원가))
    env = admin.post("/api/v1/co/FrmWCOEnv/query", json={"cond": {}}).json()["sheets"]["env"]["rows"]
    row = next(x for x in env if x["env_key"] == "COST_RESTART_YM")
    assert admin.post("/api/v1/co/FrmWCOEnv/save", json={"head": None, "sheets": {"env": [{**row, "env_value": "202701", "_state": "U"}]}}).status_code == 200
    h = _head(admin)
    assert h["eval_locked"] is False
    assert _save(admin, {**h, "mat_eval_method": "월총평균법"}).status_code == 200
    assert _head(admin)["mat_eval_method"] == "월총평균법"


def test_stale_head_is_rejected(admin):
    h = _head(admin)
    assert _save(admin, {**h, "mat_unit": "사업부문"}).status_code == 200
    r = _save(admin, {**h, "goods_unit": "사업부문", "updated_at": "2000-01-01T00:00:00"})
    assert r.status_code == 409
