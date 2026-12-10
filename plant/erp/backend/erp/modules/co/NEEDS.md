# 06 원가가 다른 모듈에 바라는 것 (NEEDS)

근거는 `docs/설계/10-ERP/06-원가.md` 4.5·7·9절과 제공하는 쪽 설계서(02·03·04·05)다. 06은 다른 모듈 테이블에 쓰지 않고, 그 모듈의 `services.py` 처리를 부른다.
"제공 모듈 폴더"의 처리 이름은 제공하는 쪽 설계서의 이름이다. 아래 서명은 설계서에서 읽은 것이라 제공 모듈의 `services.py`와 어긋나면 이 표를 고친다.

## 1. 부르는 처리 (06의 결산 본문이 부른다. 결산 본문은 다음 단계)

| 부르는 곳(06 설계서 절) | 제공 모듈 폴더 | 처리 이름 | 넘기는 것 | 받는 것 |
|---|---|---|---|---|
| 4.5·5.10 결산 단계 1-2) 수불마감 처리 | 04 `lg/` | 수불마감 처리 (04 7.10절) | 회계단위, 원가연월, 마감구분(자재·상품) | 마감 결과(마감됨·점검 실패 건). 이미 마감된 달이면 통과. 04가 회계단위의 사업단위마다 `lg_close`를 쓴다 |
| 4.5·5.10 단계 2-2) 단가계산 뒤 | 04 `lg/` | 수불 단가 되쓰기 처리 (04 6.6절) | 회계단위(또는 사업단위), 연월, 대상 행 목록(원천 키 또는 원장 키 + 단가·금액). 취소 때는 단가·금액을 비워 부른다 | 성공·실패. `is_valued = 0` 행은 04가 건너뜀. 같은 값이 원장과 `lg_pjt_transfer`·`lg_etc_inout_row`에 들어감 |
| 4.5·5.10 단계 3-1) 기타입출고전표처리 뒤 | 04 `lg/` | 기타입출고 전표번호 되쓰기 (04 6.6절) | 기타입출고 키(`etc_seq`), 전표 키(`slip_seq`). 전표를 지울 때는 비워서 | 성공·실패 |
| 4.5·5.10 단계 2-2) 단가계산 뒤 | 02 `pj/` | 출고 단가 되쓰기 처리 (02 9절) | 출고 행 키(`out_seq`, `serl`), 출고단가, 출고금액. 결산처리취소면 비워서 | 성공·실패. `is_valued = 0` 행은 02가 0으로 둠 |
| 4.4·5.10 결산 전표 단계, 5.14, 결산처리취소 | 05 `ac/` | 자동전표 만들기 (05 9절) | 전표유형(05 7.2절 5·6·7·8·16번), 회계단위, 회계일(원가연월 말일), 원천 종류·키, 금액원천 값들(행별 금액·프로젝트·호기·코스트센터·원가항목) | 전표 키·번호 (자동분개면 팝업, 시스템분개면 바로 저장, 자동승인이면 승인까지) |
| 5.10 결산처리취소, 5.14 전표 삭제 | 05 `ac/` | 자동전표 지우기 (05 9절) | 전표 키, 원천 키 | 성공·실패와 사유(승인됨·마감됨) |
| 5.10 단계 1-1) 결산 전 데이터 체크, 7.10 | 05 `ac/` | 마감 상태 조회 (05 9절) | 회계단위 또는 사업단위, 날짜, 업무구분 | 업무마감 5종·전표입력·전표승인·SuperUser 마감 여부 |
| 7.10 결산 전 체크 | 02 `pj/` | 프로젝트마감 상태를 `pj_close`에서 읽는다 (처리가 아니라 읽기. 아래 2절) | — | — |

06이 다른 모듈에 직접 쓰는 곳은 없다.

### 연결 상태 (2026-12-09, 제공 모듈의 `services.py`를 읽은 결과)

| 부르는 처리 | 상태 |
|---|---|
| 04 `lg.services.close_ledger`(`close_kind` = `"자재"`·`"제상품"`) | 있음. 서명만, 04의 `PENDING`. 06 단계 이름 "(2) 상품"은 04의 `제상품`이다(아래 4절 6번) |
| 04 `lg.services.write_back_prices`(`PriceWriteBack` 행들) | 있음. 서명만, `PENDING` |
| 04 `lg.services.set_etc_slip(etc_seq, slip_seq)` | 있음. 서명만, `PENDING` |
| 02 `pj.services.write_back_out_price(s, out_seq, serl, out_price, out_amt)` | 있음(구현) |
| 05 `ac.services.create_auto_slip`·`delete_auto_slip`·`approve_slip` | 있음. 서명만, 05의 `PENDING`. 전표유형의 원천 화면은 `co/seed/s635_co_slip_origin.py`가 채웠다 |
| 05 `ac.services.get_close_status`·`assert_open`·`find_account`·`get_cfg_acct` | 있음(구현) |
| 02 `pj_close` 읽기 | 테이블 읽기만(있음) |

06이 **내주는** 처리 중 연결된 것: 04 워크센터의 코스트센터(`pd/seed/s700_pd_workcenter_cc.py`가 `create_cost_center("WorkCenter", …)`로 10개를 만든다), 04 `lg.reopen_ledger`·02 프로젝트마감 취소·05 회계SuperUser 월마감이 부를 `cost_close_status`(부르는 자리는 각자 `PENDING`·화면 단계), 02 프로젝트 첫 저장이 부를 `create_cost_center("프로젝트", …)`(02 화면 단계).

## 2. 읽는 테이블 (06 9절의 "06이 읽는 것"을 모듈별로)

| 모듈 | 테이블 | 06이 쓰는 곳 |
|---|---|---|
| 01 `da/` `hr/` | `da_acc_unit`, `da_biz_unit`, `da_dept`, `hr_emp`, `da_item`(`is_valued`), `da_item_asset`(`eval_group`) | 회계단위·사업단위, 코스트센터 원천, 공용 재고 평가구분, 평가대상 판정(06은 판정하지 않고 읽는다) |
| 02 `pj/` | `pj_project`, `pj_unit`, `pj_budget`, `pj_budget_row`, `pj_budget_acct`, `pj_budget_struct`, `pj_cost`(2차), `pj_res_actual`, `pj_mat_out_row`, `pj_close`, `pj_type`(`cogs_point_cd`, `cc_class_cd`, `cc_cost_kind_cd`, 코스트센터 미사용 여부) | 프로젝트·호기, 호기 납품일(`is_delivered`), 예산 구조·최종 차수, 설계·PM 승인 공수, 프로젝트출고 행, 프로젝트마감, 매출원가계상시점 |
| 02 `sl/` (프로젝트 매출) | `sl_pjt_invoice`, `sl_pjt_tax_bill`, `sl_pjt_progress_sales` | 호기 납품·매출 확인(7.7절, 결산 후 체크), 배부기준 "프로젝트 매출액" |
| 03 `pu/` `os/` | `pu_appro_row`, `pu_in_row`, `pu_settle`, `os_contract_item`(2차), `os_settle_row`(2차) | 품의 단계 집행(7.9절), 입고 금액, 외주비 호기별, 구매납기준수율(2차) |
| 04 `pd/` `lg/` | `pd_workcenter`, `pd_work_result`, `pd_work_labor`, `pd_mat_input`, `lg_stock_ledger`, `lg_pjt_transfer`, `lg_etc_inout`, `lg_etc_inout_row`, `lg_close` | 배부기준 "프로젝트 공수"(`pd_work_labor`), 수불 집계, 기타입출고 전표 대상, 수불마감 확인 |
| 05 `ac/` | `ac_slip`, `ac_slip_row`, `ac_account`(`cost_acct_kind`, `cost_type`), `ac_biz_close`, `ac_close` | 회계실적 집계, 원가계정 범위, 업무마감·월마감 확인, 코스트센터 사용 여부(삭제 규칙) |

06이 이 단계에서 `Base.metadata`로 읽는 것(모듈 import 없이): `ac_account`(`acct_seq`, `acct_code`, `acct_name`, `cost_type`, `cost_acct_kind` — 원가계정·범위·대체계정 seed),
`ac_slip_row.cc_seq`(코스트센터 삭제 규칙), `pj_project`(`pjt_seq`, `pjt_no`, `pjt_name` — 프로젝트 활동센터 이름·코드).

## 3. 06이 내주는 처리 (다른 모듈이 06을 부른다)

| 제공 처리(`co/services.py`) | 부르는 모듈 | 비고 |
|---|---|---|
| `create_cost_center` / `cost_center_process(action="생성")` | 04 워크센터 첫 저장, 02 프로젝트 첫 저장 (01 부서는 `register_cost_center_handler`로 이미 연결) | 본문 있음 |
| `update_cost_center` | 04 워크센터 저장(미사용 해제는 `use_yn=True`), 02 프로젝트 저장, 01 부서명·부서장 변경 | 본문 있음 |
| `delete_cost_center` | 04 워크센터 삭제, 02 프로젝트 삭제 | 본문 있음 |
| `stop_cost_center` | 04 워크센터 미사용, 01 부서 종료 | 본문 있음 |
| `find_cost_center` | 03 외주정산 행의 코스트센터 | 본문 있음 |
| `cost_close_status`, `is_cost_closed` | 02 프로젝트마감 취소, 04 수불마감 취소, 05 회계SuperUser 월마감 | 본문 있음 |
| `progress_values` | 02 프로젝트예산진행률매출처리 [대상조회] (2차) | `PENDING`·`PHASE2` |

## 4. 설계서끼리 어긋난 곳과 내가 고른 쪽

| # | 어긋남 | 고른 쪽 |
|---|---|---|
| 1 | 06 3.5절 "프로젝트 재료비계정" 행이 둘(원재료비, 부재료비)인데 6.5절 키는 (`company_seq`, `fs_kind`, `item_code`)라 같은 `item_code` 둘이 못 들어간다 | `item_code`를 `프로젝트 재료비계정(원재료)`·`프로젝트 재료비계정(부재료)`로 갈라 넣었다 |
| 2 | 06 3.4절 원가계정범위는 노무비 2개·경비 6개만 적었는데 02 3.5절 예산구조는 상여금·잡급·소모품비·운반비·외주용역비도 매단다. 05 3.1절 `원가관리계정유형`은 이들도 재료비·노무비·경비로 둠 | 05의 `원가관리계정유형`이 붙은 계정 전부를 범위·원가계정으로 넣었다(3.4절 목록의 상위 집합) |
| 3 | 원가계정 이름: 06 3.4절은 `(제)급여(제조)`(재무 계정 `(제)급여` + 비용구분), 02 3.5절·05 3.1절은 `급여(제조)` | 06 3.4절대로 `(제)급여(제조)`로 만들었다. **02의 예산구조 seed(`pj/seed/s700_pj_link_master.py`)는 05의 실제 계정 이름(`(제)급여`)으로 찾아 맞췄다.** 02 설계서 3.5절의 이름(`급여(제조)`)과 05 3.1절은 설계서 쪽에서 고쳐야 한다 |
| 4 | 06 4.5절 "미사용"은 06이 코스트센터를 만들지 않고 빈 값을 돌려준다는 것이고, 02 3.2·7.1절은 미사용이면 02가 생성 처리를 부르지 않는다고 적음 | 어느 쪽이든 되게 `cc_unused` 인자(참이면 만들지 않고 `None`)를 뒀다. 02는 부르지 않아도 된다 |
| 5 | 06 4.5절 입력 표는 `분류`·`비용구분`이 코드값(02의 `cc_class_cd`, `cc_cost_kind_cd`)인지 이름인지 적지 않음. 코스트센터 비용구분은 05의 `3001` | 코드값(7자리) 또는 이름 둘 다 받는다 |
| 6 | 06 4.5절 "수불마감 처리"의 마감구분은 "자재·상품"인데 04 6.7절 `close_kind`는 "자재·제상품", 04 7.10절은 "자재, 제상품" | 04의 이름(자재·제상품)을 따라야 한다. 06 단계 이름 "(1) 자재 / (2) 상품"은 화면 이름일 뿐이다 |
| 7 | 06 4.5절은 04의 수불 단가 되쓰기 처리에 "회계단위 또는 사업단위"를 넘긴다고 하고, 04 6.6절 표는 "사업단위(또는 회계단위)" | 같은 뜻. 04가 사업단위마다 `lg_close`를 쓰므로 회계단위로 부르면 04가 사업단위로 푼다 |
| 8 | 05 3.1절 `원가관리계정유형`(재료비·노무비·경비·판매관리비·매출액)과 06 6.4절 `cost_elem`(원가요소)의 값이 같다. 05도 코드값 칸(`varchar(7)`)이라 대분류가 따로 있을 것 | 06은 `8003 원가요소`를 따로 만들었다. 05의 코드 이름과 06의 `8003` 소분류 이름이 같으므로 06이 05 값을 읽을 때 이름으로 바꿔 맞춘다 |
| 9 | 06 4.5절은 원가 마감 상태 조회의 입력을 "회계단위 또는 사업단위, 연월"로, 05 9절 마감 상태 조회(05가 제공)는 "날짜, 업무구분"이다 | 서로 다른 처리다. 06의 것은 `cost_close_status(yyyymm=, acc_unit_seq=|biz_unit_seq=)` |
| 10 | 06 6.15절 "02의 요청"으로 02가 `co_pjt_cost`를 읽는다는 말, 02 문서는 06 값을 처리(진행률 값)로 받는다고만 적음 | `co_pjt_cost`는 처리가 아니라 테이블 읽기이므로 02가 읽으려면 06의 칸 이름을 그대로 쓴다(바뀌지 않는다) |

## 5. 원가기본설정 화면 8개를 만들며 (2026-12-09, COS-001)

| # | 내용 |
|---|---|
| 1 | 01 코드도움 `acc_unit`·`emp`·`dept`·`biz_unit`을 그대로 쓴다. 06이 새로 등록한 코드도움은 `co_cc`(코스트센터), `co_account`(기표불가 계정도 냄), `co_basis`, `co_target`(`co/codehelps/masters.py`)이다. 05의 `ac_cc`(코스트센터)와 같은 일을 하므로 05가 원하면 `co_cc`로 바꿔도 된다 |
| 2 | 코스트센터등록이 원천(부서·워크센터·프로젝트)이 있는 행의 이름·사업단위·책임부서 변경을 막는다. 사용여부는 `update_cost_center`가 **부서 원천은 01 부서 행의 사용여부·종료일을 따라 덮어쓴다**(서명을 바꾸지 않는 약속). 그래서 부서 원천 코스트센터를 화면에서 사용중지로 꺼도 부서를 다시 저장하면 부서 상태를 따라간다. 분류·비용구분·책임자는 덮이지 않는다(01이 책임자를 넘기면 그 값으로 바뀜 — 호출 쪽 책임) |
| 3 | 환경설정(원가)·원가계산체계 변경은 `co_env`를 직접 고친다. 다음 묶음의 결산이 읽을 키·값 형식은 `seed/s630_co_base.py` 그대로다(콤보 값은 이름 문자열, 체크는 `"1"`/`"0"`) |
| 4 | 평가법 잠금(5.2절)은 `master_services.eval_locked(s)`다(원가 재시작월 이후에 `co_close_run`이 있으면 참). 결산 처리(다음 묶음)가 실행을 만들 때 이 값이 맞게 돌도록 `co_close_run`을 쓴다 |
| 5 | 결산 화면(다음 묶음)이 재료비·노무비·경비 범위를 읽을 때는 `master_services.cost_scope_accounts(s)`(계정 → 원가요소)를 쓸 수 있다. 노무비·경비는 재무제표 양식 아래 매단 계정, 재료비는 `co_acct_scope`의 계정 행이다 |
| 6 | 배부기준값은 `co_alloc_basis_value.is_manual = 1`인 행이 이 화면이 넣은 것이다. 결산의 자동 집계가 같은 (회계단위, 원가연월, 기준) 행을 다시 만들 때 수기 행을 지우지 않아야 한다 |

## 6. 결산 결과 조회 화면 6개를 만들며 (2026-12-09, `cost_report_services.py`)

화면이 읽기만 하는 결과 테이블의 칸에 대한 약속이다. 결산 처리는 아래대로 채워야 화면이 맞게 나온다.

| # | 화면 | 읽는 칸 | 결산 처리가 채울 때의 약속 |
|---|---|---|---|
| 1 | 프로젝트별원가조회 | `co_unit_cost`(원가요소마다 한 행) | 당월투입 = `direct_amt + alloc_amt`, 검증 `begin_wip + direct + alloc − cogs_amt = end_wip`. `unit_seq` 0 = 공통 잔여. 그 달 이전 행(전월 결과)이 남아 있어야 누계가 맞다 |
| 1 | 〃 아래 시트 | `co_pjt_cost` | 일일 잠정 집계는 `is_provisional = 1`(화면이 뺀다). 호기배부는 공통(`unit_seq` NULL) 음수 행 + 호기 양수 행. 외주가공비는 원가계정 이름에 `외주가공비`가 든 원가계정(`(제)외주가공비(제조)`)의 행 |
| 2 | 프로젝트재공현황 | `co_unit_cost.end_wip` | 기준연월 행만 본다. 재공품 계정 잔액(원가전표대체계정 `프로젝트 재공품계정`, 05 승인 전표 누계)과 합계가 같아야 빨간색이 안 난다 |
| 3 | 프로젝트매출원가조회 | `co_unit_cost.cogs_amt`, `deliv_date` / `co_cogs_slip` | 매출원가가 0이 아닌 호기만 나온다. 전표번호는 `co_cogs_slip.slip_kind = '프로젝트매출원가'`인 행의 `slip_seq`(호기마다 한 행, `unit_seq` 0 또는 NULL = 공통). 매출액은 05 승인 전표의 수익 계정 행 가운데 (`pjt_seq`, `unit_seq`)가 같은 것(호기 없는 매출은 `unit_seq` 빔) |
| 4 | 재무/원가계정별금액비교조회 | `co_cc_cost` | 7.3절 1·2·3번 행선지를 모두 `amt_kind = 자체발생` 행으로 둔다(원가항목이 호기·프로젝트인 행은 `pjt_seq`·`unit_seq`와 `is_pjt = 1`). 같은 (회계단위, 원가연월)의 `co_close_run`에 매달려 있어야 한다. 배부받음·배부함 행은 화면이 세지 않는다 |
| 5 | 재무제표조회 | 05 승인 전표(시산표 계산), `co_profit_struct(_row)` | 양식의 `formula`·`formula_vars`(`A=row_seq;B=row_seq`)는 `+ − ×`와 괄호만. `기초재공품`·`기말재공품` 항목은 이름으로 찾아 재공품 계정 기초·기말 잔액을 쓴다 |
| 6 | 프로젝트예산대비실적현황 | `co_pjt_budget_actual`(기준연월 행), `co_pjt_cost` | 실적금액 = `cost_cum`, 결산 확정이면 `is_final = 1`(아니면 `잠정`). 예산은 02 확정 최종 차수를 화면이 직접 읽으므로 `budget_amt`는 쓰지 않는다. `budget_acct_seq` 0 = 구조에 없는 원가계정. 호기별 열은 `co_pjt_cost`(잠정 제외, 끝 달까지)에서 나눈다 |

- 원가 화면을 읽는 `원가` 그룹이 02의 프로젝트권한(`pj_auth`·`pj_super_auth`)이 없으면 프로젝트가 나오는 화면(1·2·3·6)이 비어 보인다(02 8.3절). 시연 seed에서 원가 담당에게 슈퍼 권한을 줄지는 뒤 단계에서 정한다.

## 배부 설정 2개·결산 결과 조회 3개 화면이 기대하는 값 (2026-12-09, 결산 처리를 만드는 쪽에 넘기는 표)

### 설정 화면 둘(결산 처리가 읽는 입력)

| 화면 | 테이블 | 결산 처리가 읽는 법 |
|---|---|---|
| `FrmWCOPjtAllocMethod` | `co_alloc_method`(scope `PJT`, `step_no` 1·2, `sort_no` 순서), `co_alloc_method_row` | 단계별로 `sort_no` 순서. **자원동인법·직접원가법** 행은 `to_scope`(분류전체·지정목록)가 있고 `rate`는 없다. 분류전체의 `to_cc_seq`는 NULL이라 1단계는 간접·직접 분류 전체, 2단계는 당월 기준값이 있는 프로젝트 활동센터 전부로 결산이 풀어 쓴다. 지정목록 행은 `to_cc_seq`가 받는 코스트센터. **지정법** 행은 `to_scope`·`basis_seq`가 NULL이고 (`from_cc_seq`, `cost_acct_seq`, `to_cc_seq`, `rate`)가 한 행이며, (보내는, 원가계정)마다 `rate` 합이 정확히 100이다(저장이 보장). `cost_acct_seq` NULL = 모든 계정과목에 일괄적용. 같은 (보내는, 원가계정)은 한 단계의 한 방법에만 나온다 |
| `FrmWCOUnitAllocBasis` | `co_unit_alloc_basis` | 직접 읽지 말고 `co.alloc_services.effective_unit_basis(s, company_seq, pjt_seq, yyyymm, "재료비"·"노무비"·"경비")`를 부른다: 그 원가요소 이름으로 등록한 것 가운데 적용시작연월 ≤ 원가연월로 가장 늦은 것(개별), 없으면 "전체", 없으면 환경설정 `UNIT_ALLOC_DEFAULT`. 반환 `{basis_kind(이름), apply_from, source, rates{unit_seq: Decimal}}`. 지정비율이면 호기마다 한 행(합 100), 그 밖은 `unit_seq = 0` 한 행 |

두 화면 모두 `is_cost_closed`가 참인 달(`co_close`, 호기배부기준은 마감된 달 이하의 적용시작연월)은 입력·수정·삭제를 막는다. 결산이 이미 실행된 달(진행중·완료)은 막지 않고 저장 응답 메시지로만 알린다. 결산의 원가계산시작처리가 그 달 입력이 바뀌었는지 알아야 하면 `co_alloc_method`·`co_unit_alloc_basis`의 `updated_at`을 `co_close_run.started_at`과 비교한다.

### 조회 화면 셋(읽기만 한다. 아래 가정대로 결산 처리가 채워야 화면이 맞게 나온다)

모든 조회는 (회계단위, 원가연월, 결산구분 `PJT`)의 `co_close_run` 행(`run_seq`)을 먼저 찾는다. **실행 행이 없으면 빈 결과**다(상태는 보지 않는다).

| 화면 | 읽는 테이블 | 결산 처리가 이 칸을 이렇게 채워야 한다 |
|---|---|---|
| `FrmWCOAcctSumList` 위 시트 | `co_cc_cost`(`amt_kind` 자체발생), `co_cost_acct.cost_type`, `co_cost_center` | 회계실적집계가 코스트센터 × 원가계정(× 프로젝트·호기)마다 `amt_kind = 자체발생` 행을 만든다. **7.3절 1·2번(원가항목이 호기·프로젝트이거나 활동센터인 행)도 이 표에 넣는다**: `is_pjt = 1`, 원가항목이 프로젝트·호기면 `pjt_seq`(호기면 `unit_seq`)를 채운다. 제조비용·판관비용은 원가계정의 `cost_type`(3001 제조·판관)으로 가르므로 원가계정에 비용구분이 있어야 한다. 총금액 = 제조 + 판관, 원가항목비용 = `pjt_seq`가 있는 금액 |
| `FrmWCOAcctSumList` 회계발생금액·아래 왼쪽 | `ac_slip`·`ac_slip_row`(조회 때 집계, 결산 값이 아님) | 승인 전표(`is_approved`), 회계일이 원가연월 안, `ac_slip.close_run_seq`가 **NULL**인 것, `ac_slip_row.cc_seq`가 있고 계정이 `cost_scope_accounts`(원가계정범위)에 든 행만 센다. **결산이 만드는 전표(재료비대체·원가·매출원가)는 `close_run_seq`를 채워야** 회계발생금액에 섞이지 않는다 |
| `FrmWCOAllocList` N1·N2·N4 | `co_cc_cost`(자체발생·배부받음·배부함), `co_alloc_method` | 배부 행에는 **`method_seq`를 채운다**(단계 = `co_alloc_method.step_no`). 보내는 쪽 행 = `amt_kind` 배부함, `cc_seq` = 보내는, `counter_cc_seq` = 받는, `pjt_seq`·`unit_seq` = 받는 쪽이 프로젝트·호기일 때, `basis_value`·`rate`·`amt`(모두 양수). 받는 쪽 행 = 배부받음, `cc_seq` = 받는, `counter_cc_seq` = 보내는, `amt`(양수). 아래 오른쪽 표는 **배부함 행**에서 읽으므로 기준값·비율은 배부함 행에 꼭 채운다. 환경설정 9번 기준의 미등록 코스트센터 배부는 `method_seq` NULL로 두면 `코스트센터배부리스트확인`(N4)에만 나온다. 2단계 보내는 쪽의 "배부받은금액"은 앞 단계의 배부받음 행 합이다(그래서 1단계 배부받음 행이 있어야 한다) |
| `FrmWCOAllocList` N3(프로젝트 → 호기) | `co_pjt_cost`(`run_seq` 있는 행, 잠정 제외), `co_unit_cost` | 호기 없는(`unit_seq` NULL) 공통 행의 `src_kind`: 자재출고·직접전표 = 자체발생액, 코스트센터배부 = 배부받은금액. 호기 배부는 6.15절대로 **공통에서 빠지는 음수 행(`호기배부`, unit NULL)과 호기에 들어가는 양수 행(`호기배부`, unit 있음)** 한 쌍이며 배부한금액 = 양수 행 합이다. 호기별 배부기준·기준값·비율은 `co_unit_cost`(`alloc_basis_kind`, `alloc_basis_value`, `alloc_rate`)를 (프로젝트, 호기, 원가요소)로 찾는다 — 그래서 양수 행의 `cost_elem`과 `co_unit_cost.cost_elem`이 같아야 한다. 호기 배부가 일어난 프로젝트(양수 행이나 `co_unit_cost`가 있는 프로젝트)만 이 노드에 나온다. 보내는 코스트센터는 `co_cost_center.src_pjt_seq`가 그 프로젝트인 활동센터다 |
| `FrmWCOPjtStockList` | `co_pjt_stock_price`, 조회 때 `lg_stock_ledger` | 기간 안에서 `co_close_run`이 있는 달의 단가 행을 모은다: 기초 = 기간 첫 달의 `begin_*`, 구매 = `in_*`, 흐름 = 달별 합, 결산 후 = 마지막 달의 `end_*`. **단가계산 전에는 `out_amt`·`other_out_amt`·`trans_out_amt`가 0**이다(수량만 채워 둔 행이면 된다). 사내제작 품목은 `is_qty_only = 1`로 두면 금액 칸이 빈칸으로 나온다. 재고수량(A)·재고금액(C)는 수불 원장(`is_stocked` 행의 수량 누계, `is_valued` 행의 금액 누계 — 출고 금액은 `write_back_prices`가 원장에 되써야 줄어든다)이라 **결산이 원장에 단가를 되쓰지 않으면 C−D 차이가 남는다** |

`co/sum_report_services.py`의 함수 docstring이 열의 뜻을 한 줄씩 적었다. 결산 결과 테이블의 칸을 바꾸면 이 표와 그 파일을 같이 본다.

## 결산 본문 첫째 묶음이 정한 것 (2026-12-10, `close_engine`·`close_prep`·`close_price`·`close_calc`·`check_services`)

| # | 내용 |
|---|---|
| 1 | 단계 처리는 `close_engine.register_step(step_code, run, cancel)`, 결산 전표를 만드는 단계는 `register_slip_probe(step_code, fn)`도. 처리 모듈 이름은 `close_engine.HANDLER_MODULES`에 더한다(실행 전에 불러온다). 등록이 없는 단계는 "아직 처리가 없는 단계입니다" 오류다 |
| 2 | 체크 항목은 `check_services.register_check(시점, 코드, 이름, 수준, fn, 원인화면)`. 결산 후 항목은 시점 `결산 후`로 더하면 결산데이터체크조회가 그대로 보인다 |
| 3 | 결산 실행 상태 완료는 결산 후 데이터 체크가 `close_engine.mark_run_complete(s, run)`을 불러 만든다 |
| 4 | 기타입출고전표의 원천 종류는 `COETC`, 원천 키는 `lg_etc_inout.etc_seq`(05 `ORIGIN_KINDS`에 없다). 이 전표는 `close_run_seq`를 채우지 않는다 — 회계실적 집계(4-1)가 원가계산 전 전표로 세야 하기 때문이다. 결산 전표 단계(둘째 묶음)의 전표는 `close_run_seq`를 채운다(`AutoSlipRequest.close_run_seq`) |
| 5 | `co_cc_cost`: 4-1이 자체발생(7.3절 세 행선지 모두, 프로젝트·호기 행은 `is_pjt`), 2-2-1이 배부함·배부받음(받는 쪽이 활동센터면 `pjt_seq`를 채운다). `co_pjt_cost`: 4-2 자재출고, 2-2-2 직접전표·코스트센터배부(`src_cc_seq` = 전표 코스트센터·보내는 코스트센터), 2-2-3 호기배부 쌍 |
| 6 | `co_unit_cost`: 원가요소마다 한 행, 금액이 모두 0인 행은 만들지 않는다. 호기 0 행은 호기관리를 하지 않거나 배부할 호기가 없을 때만 생긴다. `cogs_rate`는 0 또는 1 |

## 결산 본문 둘째 묶음이 정한 것 (2026-12-10, `close_slip`·`close_post`·`cost_close_services`·`budget_actual_services`·`interfaces/pms_budget`·`jobs/pms_cost_daily`)

| # | 내용 |
|---|---|
| 1 | 결산 전표의 원천은 `COCLOSE` 하나다. 05는 같은 (원천 종류, 원천 키)에 전표 하나라서 `origin_seq = run_seq × 10 + 구분 번호`(1 재료비대체, 2 프로젝트원가대체, 3 프로젝트매출원가). `close_run_seq = run_seq`. 05 `slip_services.ORIGIN_DOCS`의 `COCLOSE → co_close_run.run_seq` 대응은 원천번호 표시에만 쓰이므로 그대로 두어도 되지만, 05가 원천 문서를 열 때 `origin_seq // 10`으로 풀어야 결산 실행이 나온다 |
| 2 | `register_slip_origin("COCLOSE", build_request, on_posted, on_deleted)`는 `close_slip.py` 한 곳에서만 한다. `on_deleted`는 내역(`co_cogs_slip`)의 전표 키를 비우고 그 전표 단계부터 완료를 끈다 |
| 3 | `co_cogs_slip.item_class`에는 01 `da_item_asset.asset_seq`를 글자로 담는다(품목자산분류가 코드가 아니라 테이블이다) |
| 4 | 결산 실행 완료(`mark_run_complete`)는 결산 후 데이터 체크가 오류 없이 끝날 때. 같은 때 `co_pjt_budget_actual`을 결산 결과로 채운다(`is_final = 0`). 프로젝트제조원가마감이 `is_final = 1`로 다시 쓰고 IF-PMS-07 확정을 보낸다. 마감취소는 `is_final = 0`, 잠정으로 다시 보낸다 |
| 5 | 일일 잠정 원가는 `co_pjt_cost`의 잠정 행(`is_provisional = 1`, `run_seq` NULL)으로 그 달 것을 지우고 다시 만든다. 결산 실행이 완료·마감인 달은 만들지 않는다. 조회 화면은 잠정 행을 빼고 읽는다 |
| 6 | IF-PMS-07 본문 키는 PMS 06 6.2절 표의 칸 이름(`erp_acct_cd`·`acct_name`·`sort_no`·`group_cd`·`group_name`·`budget_amt`·`budget_degree`·`appro_amt`·`cost_amt`·`is_confirmed`, 머리 `pjt_no`·`ym`·`send_no`·`is_confirmed`·`sec_grade`·`data_origin`). 연동 키 `{프로젝트번호}:{연월}`, 송신 순번은 `co_pjt_budget_actual.send_no`(칸 추가) |
| 7 | 02·04가 부르는 `co.services.mark_stale(s, yyyymm=, acc_unit_seq=|biz_unit_seq=, reason=)`: 결산 중(진행중·완료) 선행 마감 취소 때 처음 단계부터 완료를 끄고 사유를 남긴다. 04 `reopen_ledger`, 02 `set_project_close`에 호출 한 줄씩 들어 있다 |
| 8 | 결산처리·취소·마감은 `co_close_run.locked_at`(칸 추가)을 조건부 UPDATE로 잡는다. 30분이 지난 표시는 만료로 본다 |
| 9 | 재무/원가계정별금액비교조회의 재무회계금액은 결산이 만든 전표(`close_run_seq`)를 뺀다(회계실적 집계와 같은 원천) |