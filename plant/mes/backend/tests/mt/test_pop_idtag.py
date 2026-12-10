"""POP P03-09 자재식별 API (03 5.10절, 9.10절): 수령 대기 목록·수령 확인·식별표 발행·용해번호 대조·라벨 출력·스캔."""

from __future__ import annotations

import base64
from datetime import date, datetime
from decimal import Decimal

import pymupdf
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt import cut_services as cs
from mes.modules.mt.models import MtIdtag, MtIssue
from mes.modules.sy.models import SyAttachFile

from ..wo.helpers import make_plan, make_wo, wc_and_crew
from .util import get_issue, make_open_result, receive_tag, row, send

B = "/api/v1/pop/mt"
FOREMAN = "190027"  # 박서준: WC150-A 반장, FOREMAN·WORKER


def _issue(erp_call, db, out_no, **kw):
    send(erp_call, db, out_no, [row(1, 1, **kw)])
    return get_issue(db, out_no).issue_seq


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC150-A")
    assert c.get(f"{B}/issues").status_code == 401
    assert c.post(f"{B}/issues/1/receive").status_code == 401
    assert c.get(f"{B}/scan?code=x").status_code == 401


def test_issue_list_mine_first(erp_call, db, pop_login):  # 03 5.10 [수령 대기]: 이 작업반에 배분된 작업지시의 것이 먼저
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9A01")
        wc, cr = wc_and_crew(s)
        make_wo(s, plan, "TL90000A01", "P10", "배분", crew_seq=cr.crew_seq, disp_wc_seq=wc.wc_seq)
    send(erp_call, db, "TO20260901", [row(1, 1, lot="TL-LOT-P1"), row(2, 1, lot="TL-LOT-P2", wo_no="TL90000A01")])
    send(erp_call, db, "TO20260902", [row(1, 1, kind="출고취소")])  # 받은 적 없는 행의 취소: 목록에 나오지 않는다
    c = pop_login(FOREMAN)
    r = c.get(f"{B}/issues")
    assert r.status_code == 200
    rows = [x for x in r.json()["rows"] if x["erp_out_no"] == "TO20260901"]
    assert [x["erp_out_serl"] for x in rows] == [2, 1] and rows[0]["mine"] is True and rows[1]["mine"] is False
    x = rows[0]
    assert x["erp_wo_no"] == "TL90000A01" and x["item_no"] and x["lot_no"] == "TL-LOT-P2" and x["heat_no"] == "T-HEAT-A1" and x["qty"] == "24"
    assert x["unit_cd"] == "M" and x["cert_state"] == "없음" and x["recv_status_name"] == "수령대기" and x["recv_kind_name"] == "원자재"
    assert not any(y["erp_out_no"] == "TO20260902" for y in r.json()["rows"])


def test_receive_and_permissions(erp_call, db, pop_login, pop_worker):  # 03 5.10·8.2 [수령 확인] MT.RECEIVE(WORKER·FOREMAN·PRODCTL)
    iss = _issue(erp_call, db, "TO20260903")
    pop_worker("TW9101", groups=("INSPECTOR",))  # 검사원에게는 MT.RECEIVE가 없다
    ins = pop_login("TW9101")
    r = ins.post(f"{B}/issues/{iss}/receive")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    pop_worker("TW9102", groups=("WORKER",))
    c = pop_login("TW9102")
    ok = c.post(f"{B}/issues/{iss}/receive")
    assert ok.status_code == 200 and ok.json() == {"issue_seq": iss, "recv_status_name": "수령", "warnings": []}
    with db() as s:
        i = s.get(MtIssue, iss)
        assert i.received_by is not None and i.received_at is not None
    again = c.post(f"{B}/issues/{iss}/receive")
    assert again.status_code == 409 and again.json()["code"] == "already_received"
    assert c.post(f"{B}/issues/999999/receive").status_code == 404


def test_other_plant_forbidden(db, pop_login):  # 03 8.3 POP는 단말의 공장: 다른 공장 자료는 403
    with db() as s:
        from mes.modules.md.models import MdItem, MdPlant

        other = MdPlant(biz_unit_cd="TX5", plant_name="시험 다른 공장", use_yn=True, plant_abbr="TX5", pop_use_yn=True)
        s.add(other)
        s.flush()
        it = s.scalars(select(MdItem)).first()
        i = MtIssue(plant_seq=other.plant_seq, erp_out_no="TO20260904", erp_out_serl=1, out_kind=code("3510", "출고", session=s), seq_no=1,
                    out_date=date(2027, 1, 18), item_seq=it.item_seq, lot_no="TL-X", qty=Decimal("1"), unit_cd="M", out_wh_cd="X",
                    sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), file_count=0,
                    recv_kind=code("3518", "원자재", session=s), recv_status=code("3509", "수령대기", session=s),
                    first_recv_at=datetime(2027, 1, 18), last_recv_at=datetime(2027, 1, 18), if_request_id="T")
        s.add(i)
        s.flush()
        seq = i.issue_seq
    c = pop_login(FOREMAN)
    assert c.post(f"{B}/issues/{seq}/receive").status_code == 403
    assert c.get(f"{B}/issues/{seq}/cert").status_code == 403
    assert all(x["erp_out_no"] != "TO20260904" for x in c.get(f"{B}/issues").json()["rows"])


def test_issue_tags_and_list(erp_call, db, pop_login):  # 03 5.10 [식별표 발행](수량을 나눠 여러 장), [식별표] 탭
    iss = _issue(erp_call, db, "TO20260905")
    c = pop_login(FOREMAN)
    r = c.post(f"{B}/tags", json={"issue_seq": iss, "qtys": ["10"]})
    assert r.status_code == 409 and r.json()["code"] == "not_received"  # 수령 확인 먼저
    c.post(f"{B}/issues/{iss}/receive")
    r = c.post(f"{B}/tags", json={"issue_seq": iss, "qtys": ["10", "8"], "location": "랙 R-1"})
    assert r.status_code == 200 and len(r.json()["tags"]) == 2 and r.json()["tags"][0]["tag_no"].startswith("MI")
    assert c.post(f"{B}/tags", json={"issue_seq": iss, "qty": "7"}).json()["code"] == "over_qty"
    assert c.post(f"{B}/tags", json={"issue_seq": iss, "qty": "-1"}).status_code == 422
    assert c.post(f"{B}/tags", json={"issue_seq": 0, "qty": "1"}).status_code == 404
    one = c.post(f"{B}/tags", json={"issue_seq": iss, "qty": "6"})
    assert one.status_code == 200
    t = c.get(f"{B}/tags").json()["rows"]
    mine = [x for x in t if x["tag_no"] in {y["tag_no"] for y in r.json()["tags"]}]
    assert len(mine) == 2 and mine[0]["heat_no"] == "T-HEAT-A1" and mine[0]["issue_seq"] == iss and mine[0]["status_name"] == "발행" and mine[0]["location"] == "랙 R-1" and mine[0]["cert_ready"] is False
    assert Decimal(mine[0]["remain_qty"]) == Decimal(mine[0]["qty"])
    lst = c.get(f"{B}/issues").json()["rows"]
    assert Decimal(next(x for x in lst if x["erp_out_no"] == "TO20260905")["untagged_qty"]) == 0


def test_verify_flow_with_photo_and_mismatch(erp_call, db, pop_login, pop_worker):  # 03 5.10 [용해번호 대조] MT.HEAT.VERIFY(반장·검사원): 사진(POP촬영), 일치·불일치
    iss = _issue(erp_call, db, "TO20260906", heat="6A2107K")
    c = pop_login(FOREMAN)
    c.post(f"{B}/issues/{iss}/receive")
    tag = c.post(f"{B}/tags", json={"issue_seq": iss, "qty": "24"}).json()["tags"][0]
    url = f"{B}/tags/{tag['tag_seq']}/verify"
    pop_worker("TW9103", groups=("WORKER",))
    wk = pop_login("TW9103")
    assert wk.post(url, json={"stamp_heat_no": "6A2107K", "cert_heat_no": "6A2107K"}).status_code == 403  # 작업자에게는 대조 기능이 없다
    assert c.post(url, json={"stamp_heat_no": "", "cert_heat_no": "6A2107K"}).status_code == 422
    no_photo = c.post(url, json={"stamp_heat_no": "6A2107K", "cert_heat_no": "6A2107K"})
    assert no_photo.status_code == 409 and no_photo.json()["code"] == "cert_missing"  # 성적서 사본도 사진도 없다
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()
    assert c.post(url, json={"stamp_heat_no": "6A2107K", "cert_heat_no": "6A2107K", "photo": {"name": "p.png", "data_b64": "!!"}}).status_code == 422
    bad = c.post(url, json={"stamp_heat_no": "6A2107X", "cert_heat_no": "6A2107K", "note": "각인 흐림", "photo": {"name": "p.png", "data_b64": png}})
    assert bad.status_code == 200 and bad.json()["matched"] is False and bad.json()["status_name"] == "불일치" and bad.json()["verify_result_name"] == "불일치"
    with db() as s:
        t = s.get(MtIdtag, tag["tag_seq"])
        assert t.verify_attach_group_seq and t.mismatch_note == "각인 흐림" and t.status == code("3511", "불일치", session=s)
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == t.verify_attach_group_seq)).one()
        assert f.src_kind == code("1515", "POP촬영", session=s) and f.file_name == "p.png"
    again = c.post(url, json={"stamp_heat_no": "6A2107K", "cert_heat_no": "6A2107K"})
    assert again.status_code == 409 and again.json()["code"] == "bad_status"  # 불일치 식별표는 품질책임자 해제 먼저
    tags = c.get(f"{B}/tags").json()["rows"]
    assert next(x for x in tags if x["tag_no"] == tag["tag_no"])["status_name"] == "불일치"


def test_verify_match_when_cert_copy_ready(erp_call, db, pop_login):  # 03 7.14 성적서 사본이 완료면 사진 없이 대조 저장, IF-MES-05 쌓기
    from mes.modules.ifm.models import IfOutbox

    files = [{"file_name": "mtc.pdf", "file_size": 10, "file_hash": "bb" * 32, "url": "/if/v1/erp/files/4-1"}]
    iss = _issue(erp_call, db, "TO20260907", heat="6A2107K", files=files)
    c = pop_login(FOREMAN)
    c.post(f"{B}/issues/{iss}/receive")
    tag = c.post(f"{B}/tags", json={"issue_seq": iss, "qty": "24"}).json()["tags"][0]
    cert = c.get(f"{B}/issues/{iss}/cert").json()
    assert cert["files"] == [{"serl": 1, "name": "mtc.pdf", "page_count": None, "ready": False}] and cert["attach_group_seq"]
    with db() as s:
        s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == cert["attach_group_seq"])).one().fetch_status = "완료"
    assert c.get(f"{B}/issues/{iss}/cert").json()["files"][0]["ready"] is True
    r = c.post(f"{B}/tags/{tag['tag_seq']}/verify", json={"stamp_heat_no": "6a2107k", "cert_heat_no": "6A-2107K"})
    assert r.status_code == 200 and r.json()["matched"] and r.json()["status_name"] == "대조완료" and r.json()["seq_no"] == 1
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-05", IfOutbox.if_key == tag["tag_no"])).all()
        assert len(ob) == 1 and ob[0].path.endswith("material-ids")
        assert s.get(MtIssue, iss).recv_status == code("3509", "식별완료", session=s)
    # 식별완료가 된 통지는 수령 대기 목록에서 빠지고, 열린 식별표 목록에는 대조완료로 남는다
    assert all(x["erp_out_no"] != "TO20260907" for x in c.get(f"{B}/issues").json()["rows"])
    assert next(x for x in c.get(f"{B}/tags").json()["rows"] if x["tag_no"] == tag["tag_no"])["status_name"] == "대조완료"


def test_print_location_and_scan(erp_call, db, pop_login):  # 03 5.10 [라벨 출력](PDF·출력 횟수), [위치], 9.10 scan
    iss, tag_seq, tag_no = receive_tag(db, "TO20260908", heat="6A2107K")
    wo, res = make_open_result(db, "TL-PLAN-9A02", "TL90000A02")
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 4000, "transfer_method": "각인"}], {"worker_seq": 11, "term_seq": 3},
                             stock_length_mm=12000, session=s)
        piece_no = out["pieces"][0]["piece_no"]
    c = pop_login(FOREMAN)
    p = c.post(f"{B}/tags/{tag_seq}/print")
    assert p.status_code == 200 and p.headers["content-type"] == "application/pdf" and p.headers["x-print-count"] == "1"
    with pymupdf.open(stream=p.content, filetype="pdf") as d:
        assert tag_no in d[0].get_text()
    assert c.post(f"{B}/tags/{tag_seq}/print").headers["x-print-count"] == "2"
    r = c.post(f"{B}/tags/{tag_seq}/location", json={"location": "자재 랙 R-2"})
    assert r.status_code == 200 and r.json() == {"tag_no": tag_no, "location": "자재 랙 R-2"}
    s1 = c.get(f"{B}/scan", params={"code": tag_no})
    assert s1.status_code == 200 and s1.json()["kind"] == "식별표" and s1.json()["seq"] == tag_seq and s1.json()["detail"]["heat_no"] == "6A2107K"
    s2 = c.get(f"{B}/scan", params={"code": piece_no})
    assert s2.json()["kind"] == "피스" and s2.json()["detail"]["tag_no"] == tag_no and s2.json()["detail"]["length_mm"] == 4000
    assert c.get(f"{B}/scan", params={"code": "HPEV-CW-017"}).status_code == 404
    assert c.get(f"{B}/scan", params={"code": "MI000000000000"}).status_code == 404
    assert c.get(f"{B}/scan").status_code == 422
    assert c.post(f"{B}/tags/999999/print").status_code == 404


def test_scan_production_lot(db, pop_login):  # 9.10 scan: 생산 Lot
    from mes.modules.mt.models import MtProdLot

    with db() as s:
        plan = make_plan(s, "TL-PLAN-9A03")
        s.add(MtProdLot(lot_no="TL-PLAN-9A03-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=Decimal("1"),
                        is_default=True, status=code("3517", "생산중", session=s)))
    c = pop_login(FOREMAN)
    r = c.get(f"{B}/scan", params={"code": "TL-PLAN-9A03-01"})
    assert r.status_code == 200 and r.json()["kind"] == "생산Lot" and r.json()["detail"]["status_name"] == "생산중"


def test_pop_api_uses_work_log(erp_call, db, pop_login):  # 프로그램 사용 기록(경로 POP, 프로그램 P03-09)이 남는다
    from mes.modules.sy.models import SyProgUseLog, SyProgram

    c = pop_login(FOREMAN)
    c.get(f"{B}/issues")
    with db() as s:
        seq = s.scalar(select(SyProgram.program_seq).where(SyProgram.program_id == "P03-09"))
        assert s.scalar(select(SyProgUseLog.log_seq).where(SyProgUseLog.program_seq == seq).limit(1)) is not None
