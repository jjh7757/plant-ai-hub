"""전표의 원천 표시(05 5.15·5.16·5.17절 [원천정보] 탭, 4.4절 삭제, 06 5.14절 결산 전표).

- COCLOSE: 원천 키가 `run_seq × 10 + 구분번호`라 `origin_seq // 10`이 결산 실행이다. 원천번호는 "원가연월 + 전표유형", Jump는 프로젝트원가결산전표처리.
- COETC: 06 결산의 기타입출고전표(`lg_etc_inout.etc_seq`).
- 4.4절: "전표에서 삭제불가" 유형은 05 화면(전표입력·전표입력(자동전표))에서 지워지지 않는다. 원천 쪽 [전표취소]·결산처리취소(`notify_origin=False`)는 지운다.
"""

from datetime import date

from sqlalchemy import select

from erp.modules.ac import constants, services
from erp.modules.ac import slip_services as ss
from erp.modules.ac.models import AcSlip
from erp.modules.co import close_engine as ce
from erp.modules.da.models import DaBizUnit
from erp.modules.lg.models import LgEtcInout

from .slipfix import slip_type
from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACSlip"
PA = "/api/v1/ac/FrmWACSlipAuto"
ROWS = [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)]


def _run(s, ym="202612"):
    return ce.ensure_run(s, acc_unit(s).acc_unit_seq, ym)


def _head_of(acc, slip_seq):
    r = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": slip_seq}})
    assert r.status_code == 200, r.text
    return r.json()["head"]


def test_coclose_origin_no_decodes_run_and_kind(acc, db):  # 원천 키 = run_seq × 10 + 구분(1 재료비대체, 2 프로젝트원가, 3 매출원가)
    with system_ctx(), db() as s:
        run = _run(s)
        out = {}
        for no, tname, label in ((1, "프로젝트재료비대체", "2026-12 프로젝트재료비대체"), (2, "프로젝트원가전표", "2026-12 프로젝트원가전표"),
                                 (3, "프로젝트매출원가전표", "2026-12 프로젝트매출원가전표")):
            sl = make_slip(s, f"20261231-95{no}", date(2026, 12, 31), ROWS, type_name=tname, approved=False, origin=("COCLOSE", run.run_seq * 10 + no))
            out[no] = (sl.slip_seq, label)
            assert ss.origin_no(s, "COCLOSE", run.run_seq * 10 + no) == label
    for no, (seq, label) in out.items():
        assert _head_of(acc, seq)["origin_no"] == label


def test_coclose_jump_opens_close_slip_screen_with_month_and_kind(acc, db):  # 원천 Jump = FrmWCOCloseSlip, 그 달·구분
    with system_ctx(), db() as s:
        run = _run(s)
        sl = make_slip(s, "20261231-9502", date(2026, 12, 31), ROWS, type_name="프로젝트원가전표", approved=False,
                       origin=("COCLOSE", run.run_seq * 10 + 2))
        want = {"program_id": "FrmWCOCloseSlip", "key": {"acc_unit_seq": run.acc_unit_seq, "yyyymm": "202612", "slip_kind": "프로젝트원가대체"}}
        seq = sl.slip_seq
    for p in (P, PA):
        r = acc.post(f"{p}/actions/to_origin", json={"key": {"slip_seq": seq}})
        assert r.status_code == 200, r.text
        assert r.json()["open"] == want


def test_coclose_without_run_falls_back_to_key(acc, db):  # 맞는 결산 실행이 없으면 원천 키를 그대로 보이고, Jump는 막는다
    with system_ctx(), db() as s:
        sl = make_slip(s, "20261231-9503", date(2026, 12, 31), ROWS, type_name="프로젝트원가전표", approved=False, origin=("COCLOSE", 987652))
        seq = sl.slip_seq
        assert ss.origin_no(s, "COCLOSE", 987652) == "987652"
    assert _head_of(acc, seq)["origin_no"] == "987652"
    assert acc.post(f"{P}/actions/to_origin", json={"key": {"slip_seq": seq}}).status_code == 409


def test_coetc_registered_and_shows_etc_no(acc, db):  # 06 결산의 기타입출고전표: 원천 종류 COETC, 원천 키 lg_etc_inout.etc_seq
    assert "COETC" in constants.ORIGIN_KINDS and "COETC" in ss.ORIGIN_DOCS
    assert ss.ORIGIN_DOCS["COETC"] == ("lg_etc_inout", "etc_seq", "etc_no")
    with system_ctx(), db() as s:
        biz = s.scalars(select(DaBizUnit)).first()
        d = LgEtcInout(etc_no="ETC-ORIGVIEW-1", io_date=date(2026, 12, 20), io_dir=-1, etc_kind="x", biz_unit_seq=biz.biz_unit_seq)
        s.add(d)
        s.flush()
        sl = make_slip(s, "20261231-9504", date(2026, 12, 31), ROWS, type_name="기타입출고전표_자재", approved=False, origin=("COETC", d.etc_seq))
        seq, etc_seq = sl.slip_seq, d.etc_seq
        assert ss.origin_no(s, "COETC", etc_seq) == "ETC-ORIGVIEW-1"
    assert _head_of(acc, seq)["origin_no"] == "ETC-ORIGVIEW-1"
    r = acc.post(f"{P}/actions/to_origin", json={"key": {"slip_seq": seq}})
    assert r.status_code in (200, 409)  # 05 전표유형에 원천 화면이 없으면 409(원천 화면은 02·03·04·06 seed가 채운다)
    if r.status_code == 200:
        assert r.json()["open"]["key"] == {"etc_seq": etc_seq}


def test_coetc_origin_kind_not_rejected_when_creating_slip(db):  # 05는 원천 종류 값을 검사하지 않고 길이만 본다(constants 주석)
    with system_ctx(), db() as s:
        sl = make_slip(s, "20261231-9505", date(2026, 12, 31), ROWS, type_name="기타입출고전표_자재", approved=False, origin=("COETC", 424242))
        assert s.get(AcSlip, sl.slip_seq).origin_kind == "COETC"


def test_no_delete_type_cannot_be_deleted_on_05_screens_4_4(acc, db):  # 4.4절: 전표에서 삭제불가 유형은 05 화면 어디서도 지워지지 않는다
    with system_ctx(), db() as s:
        run = _run(s)
        assert all(slip_type(s, n).ctl_no_delete for n in ("프로젝트재료비대체", "프로젝트원가전표", "프로젝트매출원가전표", "기타입출고전표_자재"))
        sl = make_slip(s, "20261231-9506", date(2026, 12, 31), ROWS, type_name="프로젝트원가전표", approved=False,
                       origin=("COCLOSE", run.run_seq * 10 + 2))
        seq, oseq = sl.slip_seq, sl.origin_seq
    for p in (P, PA):  # 전표입력, 전표입력(자동전표). 막는 곳은 slip_screen.delete(공통 틀)
        r = acc.post(f"{p}/delete", json={"key": {"slip_seq": seq}})
        assert r.status_code == 409 and "전표취소" in r.json()["message"], r.text
    with db() as s:
        assert s.get(AcSlip, seq) is not None
    # 서비스 함수도 05 쪽 삭제(notify_origin=True)면 스스로 거절한다(화면을 거치지 않는 길이 생겨도 통제가 남는다)
    with system_ctx(), db() as s:
        res = services.delete_auto_slip(s, seq, notify_origin=True, user_seq=None)
        assert not res.ok and "삭제불가" in res.reason and s.get(AcSlip, seq) is not None
    # 원천 쪽(06 결산처리취소, 02·04 [전표취소])은 notify_origin=False로 부르고 그대로 지워진다
    with system_ctx(), db() as s:
        res = services.delete_auto_slip(s, seq, origin_kind="COCLOSE", origin_seq=oseq, user_seq=None)
        assert res.ok, res.reason
        assert s.get(AcSlip, seq) is None
