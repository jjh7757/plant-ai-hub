"""06 추적(`tr`)이 다른 문서에 주는 처리 — MES 06 9.3절 "다른 문서에 주는 처리" 중 `tr`이 소유하는 것(`trace_forward`·`trace_backward`).
이 표가 원본이고 개요 7.1절의 06 행은 옮긴 것이다. 데이터북 쪽 처리(`book_check`·`book_of_unit`)는 `mes.modules.book.services`에 있다.

화면(06-01~06-03·06-04)과 `RP.DAILY`가 부른다. 05-10 [정추적]·[역추적]과 04-04 [영향 이음 보기]는 이 처리를 부르지 않고 Jump 인자로 06 화면을
연다(7.6절). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 두 처리 모두 **계보 색인(`tr_node`·`tr_edge`)을 읽기만** 하고 결과에 색인 기준 시각 `as_of`를 싣는다(9.3절 아래 글, 4.2절). 부르는 쪽이
  저장 판단에 쓸 때는 원본 처리를 다시 불러 확인한다.
- 결과는 **dict**다. 키 이름은 설계서 7.4·7.5절이 적은 그대로이고, 설계서가 더 적지 않은 안쪽 키는 6절의 컬럼 이름을 따랐다.
  이 파일이 정한 것은 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 사람이 읽는 이름이 필요한 자리에서 이름을 담는다. 마디 종류·간선 종류·분류는 설계서 키 `kind`·`class`에 **6501·6502·6503
  소분류 이름**(예 `식별표`, `출처`, `계보`)을 담고, 7자리 코드값은 `kind_cd`·`class_cd`로 더한다(정함). 입력의 `kind`도 이름이다.
- 거절은 `TrReject(code, message)` 예외로 낸다(정함). 시작·대상을 색인에서 **찾지 못한 것은 거절이 아니다** — 예외 없이 `start_nodes`·`target`이
  빈 값이고 나머지 목록이 비어 있는 결과를 돌려준다(화면이 "찾지 못했다"를 보인다).
- 행 거르기: 공장 데이터 권한(8.3절)으로 거른다. 등급으로는 거르지 않는다(행에는 번호·상태만 있다). `opts["plant_seq"]`는 공장 키 하나이거나
  허용 공장 키의 list다(정함). 화면 API가 `data_scope(작업자, '공장')`로 구해 넣는다.

## 상태

| 처리 | 상태 |
|---|---|
| `trace_forward`, `trace_backward` | 구현함(2026-12-10, 본문은 `trace_services`). 색인(`index_services`, `jobs/sync.py`)이 만든 `tr_node`·`tr_edge`를 읽는다 |

## 06이 부르는 다른 문서의 처리

색인 갱신(`TR.INDEX.SYNC`, 7.1절 원천)은 원천 **테이블**을 읽는다(9.4절 "읽기" 목록, `index_services.py` 머리말). 추적 결과에 붙이는 것: 05 `open_ncr`(범위 키가 하나뿐이라 공장을 못 넘겨
`trace_services._open_ncr_count`가 돌려받은 부적합 중 이 공장의 것만 센다), 06 `book_of_unit`, 03 `mt_tag_get`·`mt_piece_get`
(남은 수량·위치와 역추적의 성적서 묶음), 04 `joint_lineage`(패스 상세), 05 `ncr_get`.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.db import current_session

__all__ = ["TrReject", "FORWARD_KINDS", "BACKWARD_KINDS", "trace_forward", "trace_backward"]

# 시작·대상의 종류 이름(코드 6501의 소분류 이름, 7.4·7.5절)
FORWARD_KINDS = ("용해번호", "자재Lot", "식별표", "피스", "생산Lot", "용접사", "WPS", "용접재료", "PWHT차지")
BACKWARD_KINDS = ("호기", "생산계획", "생산Lot", "이음")


class TrReject(Exception):
    """추적 처리의 거절. `code` = 거절 코드, `message` = 사람이 읽을 문장. (정함)

    코드: `bad_kind`(종류가 `FORWARD_KINDS`·`BACKWARD_KINDS`에 없음), `missing_key`(`key`가 비어 있음), `bad_opts`(`from`이 `to`보다 뒤,
    `max_depth`가 0 이하).
    """

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 서명만 (뒤 에이전트가 구현)


def trace_forward(start: dict, opts: dict | None = None, *, session: Session | None = None) -> dict:
    """정추적(9.3절 `trace_forward(start, opts)`, 7.4절). 시작에서 **자재가 흐른 방향**으로 이음·품목·호기까지 따라간다. 색인을 읽기만 한다.

    입력:
    - `start` = `{kind, key, rev, process}`. `kind`는 6501 이름 중 `용해번호`·`자재Lot`·`식별표`·`피스`·`생산Lot`·`용접사`·`WPS`·`용접재료`·
      `PWHT차지`(`FORWARD_KINDS`). `key`는 번호 글(용해번호, `LotNo`, 식별표 번호, 피스 번호, 생산 LotNo, WPS 번호, 용접재료의 LotNo 또는 제조 Lot,
      PWHT 차지번호)이고 `용접사`만 `worker_seq`(int)다(정함 — 마디 키가 스탬프라서 사람 키로 받는다). `rev`는 `WPS`만(안 주면 모든 Rev), `process`는
      `용접사`만(용접 프로세스, 안 주면 모든 프로세스). 자재Lot은 `LotNo`만으로 찾고 품번이 여럿이면 모두를 시작으로 삼는다.
    - `opts` = `{plant_seq, from, to, pjt_no, unit_no, include_remain=True, include_void=False, max_depth=env('tr.max_depth')}`.
      `from`·`to`는 date로, 기록 쪽 시작(용접사·WPS·PWHT차지)에서 간선의 일시(패스 시작·장입일)로 거른다. `plant_seq`는 키 하나 또는 list.

    출력(7.4절): `{as_of, start_nodes, nodes, edges, joints, units, remains}`
    - `as_of`: 색인 기준 시각(마지막 증분 끝 시각, datetime).
    - `start_nodes`: `[node_seq …]`. 못 찾으면 `[]`이고 나머지도 빈 목록(거절 아님).
    - `nodes`: `[{node_seq, kind, kind_cd, key, label, state, pjt_no, unit_no, depth, path}]`. `state`는 `tr_node.state_text`, `depth`는 시작에서의
      간선 수, `path`는 시작에서 이 마디까지의 `node_seq` list(정함).
    - `edges`: `[{edge_seq, kind, kind_cd, class, class_cd, from, to, repair_rev, attr, at}]`. `from`·`to`는 `node_seq`, `attr`·`at`·`repair_rev`는
      `tr_edge`의 칸이다. `include_void`가 거짓이면 무효 간선은 없다.
    - `joints`: `[{joint_no, state, repair_rev, welders[], wps, last_insp_no, open_ncr_no}]`. 닿은 이음마다. `welders`는 용접사 스탬프 list,
      `wps`는 `WPS번호 Rev.n` 글, `open_ncr_no`는 05 `open_ncr`의 첫 부적합번호(정함).
    - `units`: `[{unit_no, unit_name, item_cnt, joint_cnt, open_ncr, book}]`. 닿은 호기마다. `book`은 `book_of_unit` 결과(dict 또는 None).
      `item_cnt`는 닿은 생산계획 수, `joint_cnt`는 닿은 이음 수, `open_ncr`는 미결 부적합 건수(정함).
    - `remains`: `[{kind, key, remain_qty, unit, location, state}]`. `include_remain`일 때만. 닿은 식별표·피스 중 상태가 `사용가능`·`보류`·`이기대기`
      이거나 남은 수량이 0보다 큰 것. 남은 수량·위치는 03 `mt_tag_get`·`mt_piece_get`으로 원본에서 읽는다.

    오류: `TrReject` — `bad_kind`, `missing_key`, `bad_opts`.
    더한 키(정함): 결과의 `warnings`(색인이 비었거나 뒤처짐, 깊이 제한에 걸림), 노드의 `path_text`·`plant_seq`·`ref_table`·`ref_seq`·`is_void`, `joints[].node_seq`·
    `unit_no`·`pjt_no`, `units[].pjt_no`·`plant_seq`·`node_seq`·`joint_states`, `remains[].node_seq`·`issue_no`·`issue_line`.
    부르는 문서: 06-01·06-03·06-04(영향 범위 저장·다시 계산). 근거: 06 7.4절, 9.3절. 본문은 `trace_services.forward`.
    """
    from .trace_services import forward

    return forward(start, opts, session=session)


def trace_backward(target: dict, opts: dict | None = None, *, session: Session | None = None) -> dict:
    """역추적(9.3절 `trace_backward(target, opts)`, 7.5절). 호기·생산계획·생산 Lot·이음에서 **자재가 온 쪽**(용해번호·성적서)과 기록(용접·검사·부적합)을 모은다.

    입력:
    - `target` = `{kind, key}`. `kind`는 6501 이름 중 `호기`·`생산계획`·`생산Lot`·`이음`(`BACKWARD_KINDS`). `key`는 호기번호, 생산계획번호
      (ERP 생산계획번호), 생산 LotNo, 이음번호 글(정함).
    - `opts` = `{plant_seq, sub_lots=True, all_repairs=True, include_void=False}`. `sub_lots`가 참이면 투입된 생산 Lot에서 그 Lot을 만든 생산계획으로
      내려가 아래 품목(하프 → 헤더)까지 되풀이한다. `all_repairs`가 거짓이면 현재 차수만.

    출력(7.5절): `{as_of, target, materials, welds, inspections, ncrs, pwht, sub_lots, nodes, edges}`
    - `as_of`: 색인 기준 시각. `target`: 찾은 마디 `{node_seq, kind, kind_cd, key, label, state, pjt_no, unit_no}`, 못 찾으면 `None`이고 나머지는 빈 목록.
    - `materials`: `[{plan_no, joint_no | wo_no, role, piece_no, tag_no, item_no, item_name, lot_no, heat_no, cert_no, cert_bundle, match_result,
      issue_no, issue_line}]`. 설계서 열: 계획, 이음·작업지시, 구분(A·B·투입), 피스, 식별표, 품목, LotNo, 용해번호, 성적서번호, 성적서 묶음, 대조 결과,
      출고번호·행. `role`은 `A`·`B`·`투입`(정함). `cert_bundle`·`match_result`는 색인에 없어 03 `mt_tag_get`으로 채운다(7.5절 5).
    - `welds`: `[{joint_no, repair_rev, welder_stamp, worker_seq, process, wps_no, wps_rev, tag_no, lot_no, mfr_lot, at, result_no, wpq_no}]`.
      설계서 열: 이음, 차수, 용접사 스탬프·worker_seq, 프로세스, WPS·Rev, 재료 식별표·LotNo·제조 Lot, 일시, 실적번호. 패스 상세는 04 `joint_lineage`로 채운다.
    - `inspections`: `[{joint_no | wo_no, insp_no, method, repair_rev, judge}]`. 설계서 열: 이음·작업지시, 검사번호, 방법, 차수, 판정.
    - `ncrs`: `[{ncr_no, status, status_name, disp_kind_name, target_text}]`. 설계서 열: 부적합번호, 상태, 처리유형, 대상.
    - `pwht`: `[{charge_no, judge, judge_date}]`. 설계서 열: 차지번호, 판정, 판정일.
    - `sub_lots`: `[{lot_no, plan_no, item_name, status}]`. 설계서 열: 생산 LotNo, 생산계획, 품명, 상태. `sub_lots`가 거짓이면 `[]`.
    - `nodes`·`edges`: `trace_forward`와 같은 모양(계보도 06-03이 그린다).

    오류: `TrReject` — `bad_kind`, `missing_key`.
    더한 키(정함): `warnings`, `materials[].prod_lot_no·joint_no·wo_no·input_at·node_seq·state`, `welds[].pass_no·layer·pqr_no·end_at·status`, `ncrs[].open·detail_step_name`,
    `inspections[].state·at·stage·party·inspector·witness_no`, `welds[].qual_state·qual_expire`(저장 때 용접사 자격 상태·만료일), `pwht[].state·ht_kind·furnace·recorder·chart_bundle·joint_nos`, `sub_lots[].node_seq`, 노드의 `sec_grade`(출력 등급 계산용). 부르는 문서: 06-02·06-03. 05-10 [역추적]은 처리를 부르지 않고 Jump 인자로 06-02를 연다(7.6절).
    근거: 06 7.5절, 9.3절. 본문은 `trace_services.backward`.
    """
    from .trace_services import backward

    return backward(target, opts, session=session)
