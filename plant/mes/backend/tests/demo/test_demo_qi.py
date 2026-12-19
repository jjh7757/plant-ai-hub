"""시연 seed 2단계 — 05 검사(05 7.20절): 검사 번호·판정·건수, 과열기 RT 48개 합격, 증발기 `QI-2026-00118`의 `HPEV-CW-017` 불합격, 검사 요청, 계측기·자격."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code_name

from mes.modules.cl.models import ClGauge
from mes.modules.qi.models import QiInsp, QiInspectorCert, QiNde, QiNdeJoint, QiReq


def _insp(s, no):
    return s.scalars(select(QiInsp).where(QiInsp.insp_no == no)).one()


def test_superheater_rt_48_pass(demo):  # 05 7.20: QI-2026-00087 0002 P70 RT 자체 R 최유진 합격 48/0/0, WR202612080003
    with demo() as s:
        i = _insp(s, "QI-2026-00087")
        assert str(i.insp_date) == "2026-12-08" and code_name(i.judge, session=s) == "합격" and code_name(i.status, session=s) == "확정"
        assert str(i.confirmed_at) == "2026-12-08 14:55:00"
        rows = list(s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq)))
        assert len(rows) == 48 and all(code_name(r.judge, session=s) == "합격" for r in rows)


def test_evaporator_rt_00118(demo):  # 05 7.20: QI-2026-00118 0004 P70 RT, 001~030 29/1/0, HPEV-CW-017 불합격 융합불량, 11:05 확정
    with demo() as s:
        i = _insp(s, "QI-2026-00118")
        assert code_name(i.judge, session=s) == "불합격" and str(i.confirmed_at) == "2026-12-11 11:05:00" and i.ncr_seq
        rows = {r.joint_no: r for r in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq))}
        assert len(rows) == 30
        bad = [n for n, r in rows.items() if code_name(r.judge, session=s) == "불합격"]
        assert bad == ["HPEV-CW-017"] and rows["HPEV-CW-017"].ind_location == "루트, 3시 방향" and float(rows["HPEV-CW-017"].ind_size_mm) == 6.0
        assert rows["HPEV-CW-017"].media_no == "017-1,017-2"
        n = s.scalars(select(QiNde).where(QiNde.insp_seq == i.insp_seq)).one()
        assert n.reader_level and s.get(QiInspectorCert, n.reader_cert_seq).cert_no == "NDT-RT2-0457"


def test_other_inspection_numbers(demo):  # 05 7.20 견본 범위: 01568(0001 자주 종물)·00131(0003 자주 종물)
    with demo() as s:
        for no in ("QI-2026-01568", "QI-2026-00131"):
            assert code_name(_insp(s, no).judge, session=s) == "합격"
        assert s.scalar(select(func.count()).select_from(QiInsp).where(QiInsp.insp_no.in_(["QI-2026-00087", "QI-2026-00118"]))) == 2


def test_requests(demo):  # 05 7.20 검사 요청: QR202612080002 완료(12-11 11:05), QR202612160003 접수(12-18 08:40 최유진) → 같은 날 08:52 묶음 `QI-2026-00132`가 생겨 검사중(s950 RT 선판독 장면)
    with demo() as s:
        r = {q.req_no: q for q in s.scalars(select(QiReq))}
        assert code_name(r["QR202612080002"].status, session=s) == "완료" and str(r["QR202612080002"].requested_at) == "2026-12-08 16:10:00"
        assert code_name(r["QR202612160003"].status, session=s) == "검사중" and str(r["QR202612160003"].accepted_at) == "2026-12-18 08:40:00"


def test_gauges_and_certs(demo):  # 05 7.20 계측기(D): DM-03 만료임박, PG-009 만료·교정중, 나머지 유효
    with demo() as s:
        g = {x.gauge_no: (code_name(x.valid_state, session=s), code_name(x.status, session=s)) for x in s.scalars(select(ClGauge))}
        assert g["DM-03"] == ("만료임박", "사용") and g["PG-009"] == ("만료", "교정중")
        assert all(g[k] == ("유효", "사용") for k in ("HTF-01", "REC-HT-01", "PG-018", "PG-021", "XR-HG-02", "TM-OV-151"))
        assert s.scalar(select(func.count()).select_from(QiInspectorCert)) == 3
