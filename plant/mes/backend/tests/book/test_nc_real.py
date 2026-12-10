"""06 7.9·7.11·7.13절을 **진짜 05 부적합**으로: 비파괴검사 불합격 → 부적합 발행. 미결 부적합이 `미결부적합` 점검을 막고, 부적합 보고서(`05부적합`)가 목차 18에 수록되며,
종결되면 점검이 풀린다. (시연 사례 1.4절: 미결 부적합이 남은 호기의 데이터북 발행을 막는다.)"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.book import book_services as bs
from mes.modules.book.check_services import run_check
from mes.modules.book.collect import collect_book
from mes.modules.book.common import secs_of
from mes.modules.book.models import DbBookItem
from mes.modules.book.services import book_of_unit
from mes.modules.sy.attach_services import attach_list

from ..nc.helpers import issued, scene
from .book_helpers import check_result

UNIT = "T-U1"  # `make_plan`의 기본 호기(부적합 시험 장면이 쓴다)


def test_open_ncr_blocks_and_report_collected(db, d0118):  # 7.11 미결부적합: open_ncr({unit_no}) 1건 → 막음(대상 = 부적합번호). 7.9 05부적합: 보고서 묶음이 목차 18에 수록
    with db() as s:
        x = scene(s, "BN", fail=(1,))
        n = issued(s, x, 0)
        plant = x.sc.wos["P50"].plant_seq
        b = bs.book_create(UNIT, plant, session=s)
        collect_book(b, session=s)
        its = {i.collect_key: i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq))}
        it = its[f"05부적합:{n.ncr_no}"]
        assert it.sec_no == "18" and it.src_no == n.ncr_no and it.file_cnt >= 1 and attach_list(it.attach_group_seq, session=s)
        assert {x_.sec_no: code_name(x_.fill_status, session=s) for x_ in secs_of(s, b.book_seq)}["18"] == "수록"  # 자동 해당없음(부적합없음)이던 것이 수록으로
        c = run_check(b, "수동", session=s)
        r = check_result(c, "미결부적합")
        assert r["result_name"] == "막음" and r["target_text"] == n.ncr_no and r["target_cnt"] == 1 and not r["detail"].startswith("확인 불가")
        assert book_of_unit(UNIT, plant, session=s)["block_cnt"] == c["block_cnt"]  # 05 재개 경고·06-14가 읽는 값
        n.status = code("6036", "종결", session=s)  # 종결되면 점검이 풀린다(종결 부적합도 보고서는 수록한다)
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "미결부적합")["result_name"] == "통과"
        collect_book(b, session=s)
        assert f"05부적합:{n.ncr_no}" in {i.collect_key for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq))}
