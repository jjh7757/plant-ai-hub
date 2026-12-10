# 프로젝트(02)가 다른 모듈에서 부르는 처리

`pj/`(테이블 `pj_*`와 `sl_pjt_*`)가 다른 모듈에 바라는 것의 목록이다. 제공 모듈 열은 2026-12-09 현재 그 모듈의 `services.py`를 **읽어서** 적었다.
"대조"는 제공 모듈의 현재 상태와 맞는지다.

**2026-12-09 연결 단계**: 02~06이 서로 import할 수 있게 되어 **등록형 연결**(재료자원 진행수량의 세 원천, 05의 전표 원천 등록)과 **다른 모듈 seed를
기다리던 기준 seed**(프로젝트유형·예산구조·비용항목, 전표유형 원천 화면)를 이었다. 02의 화면·`services.py`가 다른 모듈의 처리를 **부르는** 자리는
화면 단계(다음)에서 건다. 아래 "대조"에는 지금 상태(`있음`·`등록됨`·`PENDING`)를 적었다.

범례: 절 = ERP 02 설계서의 절(S번호는 2.1절 화면 번호).

## 1. 다른 모듈의 처리 (부르기)

| 부르는 곳(절) | 제공 모듈 폴더 | 처리 이름 | 넘기는 것 | 받는 것 | 대조 |
|---|---|---|---|---|---|
| 3.2·S01 처음 저장(유형 품목), S15 처음 저장(프로젝트 품목)·[호기생성](호기 품목), S33 저장(재료자원 비표준품) | 01 `da/services.py` | `create_item` | `biz_unit_seq`(기본값 키), `asset_seq`, `class_s_seq`, `item_name`, `item_no`, `spec`, `proc_type`(7010 → 01 `1107` 규칙, 3.2절), `base_unit_seq`(= `pj_item_default.stock_unit_seq`), `item_status`·`dom_imp`·`vat_kind`·`vat_type`(= 기본값의 `…_cd`), `is_lot`(= `lot_yn`), `sale_vat_incl`·`buy_vat_incl`, `pjt_seq`(유형 품목은 비움), `pjt_item_kind`(`1114`), `unit_order`(호기 품목만), `sec_grade`, `data_origin` | `item_seq` | 01에 있음 |
| S15 삭제(규칙 7) | 01 `da/services.py` | `set_item_status` | `item_seq`, `"중지"` | 없음. 현재고가 남으면 `Conflict` | 01에 있음 |
| S01 저장(`no_initial`), 3.1절 | 01 `sy/` | 코드별이니셜 저장 | `sy_code_initial`(`initial_kind` = 1016 `프로젝트유형`, `ref_seq` = `type_seq`, `initial`) | — | **있음** — `sy.services.set_code_initial(s, "프로젝트유형", type_seq, initial)`. seed(`s700_pj_link_master.py`)는 이미 쓴다. 유형 저장 화면이 부르는 자리는 화면 단계 |
| 7.1·S15 처음 저장 | 06 `co/services.py` | `create_cost_center(s, "프로젝트", pjt_seq, name=…, cc_class=유형.cc_class_cd, cost_type=유형.cc_cost_kind_cd, biz_unit_seq=…, resp_emp_seq=…, resp_dept_seq=…, cc_unused=유형.cc_unused_yn)` | 원천 종류 `프로젝트`, `pjt_seq`, 이름(비우면 06이 환경설정 `CC_NAME_BASIS`로 만든다), 분류·비용구분, 책임자·책임부서 | `cc_seq`(미사용 유형이면 `None`) → `pj_project.cc_seq` | 06에 있음 |
| S15 저장 | 06 `co/services.py` | `update_cost_center` | 위와 같음 | `cc_seq` | 06에 있음 |
| 7.1·S15 삭제 | 06 `co/services.py` | `delete_cost_center(s, "프로젝트", pjt_seq)` | 원천 종류·키 | `"삭제"`·`"사용중지"`·`None` | 06에 있음 |
| S14 마감 취소(3.8절) | 06 `co/services.py` | `cost_close_status`(또는 `is_cost_closed`) | `yyyymm`, `biz_unit_seq`, `close_kind="PJT"` | `{run_status, is_closed}` | 06에 있음 |
| S43 [대상조회](2차), 7.8절 | 06 `co/services.py` | `progress_values` | `acc_unit_seq`, `yyyymm`, `pjt_seqs` | 프로젝트마다 `budget_amt`·`prev_cost_cum`·`prev_progress`·`cost_amt`·`cost_cum`·`progress`·`items` | 06에서 `PENDING`(2차). 반환 이름이 02 6.10절 칸과 다르다(3절 5번) |
| S31·S43·S45·S47([매출전표처리])·S48·S50 [전표처리], 7.9절 | 05 `ac/services.py` | `create_auto_slip(s, AutoSlipRequest(slip_type, acc_unit_seq, acct_date, origin_kind, origin_seq, lines, biz_unit_seq, …), preview=, user_seq=)` | 전표유형 `프로젝트비용입력`·`출고매출`·`세금계산서청구`·`세금계산서매출`·`진행률매출`·`입금`, 원천 `PJCOST`·`SLINV`·`SLTAXBILL`·`SLRECEIPT`·`SLPROGSAL`(05 `constants.ORIGIN_KINDS`)와 문서 키, 행별 금액원천 값(공급가액·부가세·`pjt_seq`·`unit_seq`·거래처) | `AutoSlipResult`(`slip_seq`, `slip_no`) → 문서의 `slip_seq`·`slip_no` | 05에서 `PENDING`(서명만). 02가 문서 키를 `origin_seq`로 쓴다 |
| S31·S45·S47·S48·S50 [전표취소] | 05 `ac/services.py` | `delete_auto_slip(s, slip_seq, origin_kind=, origin_seq=)` | 전표 키, 원천 키 | `SlipDeleteResult(ok, reason)` — 못 지우면 `ok=False`와 사유를 화면에 보인다 | 05에서 `PENDING` |
| S31·S43·S47·S48·S50 저장 전 회계일 마감 검사 | 05 `ac/services.py` | `assert_open(s, on_date, kind, biz_unit_seq=)` 또는 `get_close_status` | 날짜, 업무구분, 사업단위 | 마감이면 `Conflict` | 05에 있음. 02 설계서는 이 호출을 적지 않았고 05 9절 표가 "02·03·04·06 저장 전 검사"로 적었다 |
| S15 견적에서 넘어온 프로젝트의 처음 저장 | 05 `sl/services.py` | `mark_estimate_ordered(s, estimate_seq, pjt_seq)` | `pj_project.estimate_seq`, `pjt_seq` | 없음. 견적이 확정이 아니면 `Conflict` | 05에 있음. **02 설계서에 이 호출이 없다.** 3절 2번 |
| S33 규칙 4 단가 기본값 | 03 `pu/services.py` | `lookup_purchase_price(s, item_seq, base_date, cust_seq=None)` | 품목, 기준일, 구매거래처(선택) | `PurchasePrice`(구매거래처·통화·단가·구매단위·부가세포함) 또는 `None` | 03에 있음 |
| 9절 재료자원 진행수량 갱신이 센다 | 03 `pu/services.py` | `bom_progress_total(s, pjt_seq, serl) -> Decimal` | 재료자원 행 | 구매요청 단계 수량 합(중단 잔량 뺌) | 03에 있음. **등록됨**(`pu/codehelps/links.py`가 가져올 때 `register_bom_progress_source(bom_progress_total)`. 같은 함수는 한 번만 걸린다) |
| 9절 같은 갱신 | 03 `os/services.py` | `contract_request_progress(s, pjt_seq, bom_serl=None)` → `(bom_serl, unit_seq, qty)` 목록 | 재료자원 행 | 외주계약요청 단계 수량 | 03에 있음. **등록 필요 없음** — 구매 쪽 `bom_progress_total`이 이 값을 이미 더한다(`pu.services.bom_progress_qty`). 따로 등록하면 두 번 센다 |
| 9절 같은 갱신 | 04 `pd/services.py` | `req_progress_qty(s, pjt_seq=, bom_serl=)` → `ReqProgress(total, by_unit)` | 재료자원 행 | 생산의뢰 단계 수량 | 04에 있음. **등록됨**(`pd/codehelps/extension_points.py`가 `register_bom_progress_source(pd.services.req_progress_total)`. `req_progress_total`은 `req_progress_qty(…).total`을 감싼 함수) |
| S33 규칙 2 (조달구분 사내제작인 비표준품) | 04 `pd/services.py` | `attach_item_routing(s, item_seq=, routing_seq=)` | `item_seq`, `pj_item_default.routing_seq`(비어 있으면 부르지 않는다) | 새 `item_routing_seq` 또는 `None` | 04에 있음 |
| S39 저장·행 수정(출고), S42(반품, 2차) | 04 `lg/services.py` | `record_ledger(s, src_kind="PJOUT"\|"PJRET", src_seq=out_seq, src_serl=serl, io_kind="프로젝트출고"\|"프로젝트반품", io_date=출고일, wh_seq, item_seq, qty=기준단위수량, biz_unit_seq, lot_seq, pjt_seq, unit_seq, wbs_key, wo_seq, dept_seq, …)` | 출고 행 | `LedgerResult`(`is_valued`, `is_stocked`) → `pj_mat_out_row.is_valued` | 04에서 `PENDING`(서명만). 오류 `LedgerClosedError`·`NegativeStockError`·`ProjectStockError`·`LotHoldError`는 `Conflict` 계열로 화면이 보인다 |
| S39·S42 행 삭제, S47 출고취소 | 04 `lg/services.py` | `cancel_ledger(s, src_kind=, src_seq=, src_serl=)` | 원천 키 | 지운 행 수 | 04에서 `PENDING` |
| S47 [출고/취소] 출고 | 04 `lg/services.py` | `record_ledger(…, src_kind="SLINV", src_seq=inv_seq, src_serl=serl, io_kind="판매출고", io_date=거래명세서일, …)` | 거래명세서 행 | `LedgerResult` | 같음 |
| S47 규칙 8 저장 | 04 `qc/services.py` | `open_ncr_of_unit(s, unit_seq=)` | 행의 호기 | `OpenNcrResult(count, items)`. 02는 확인 창 경고에만 쓰고 막지 않는다 | **폴더가 `qc/`다**(설계서는 "04"라고만). 04의 `PENDING`이 아니라 본문이 있다 |
| S39 IF-MES-09 본문 | 04 `lg/` | 읽기: `lg_lot`(`heat_no`, `mill_cert_no`, `attach_group_seq`) | `lot_seq` | — | 테이블 읽기만 |
| S36 출고대상조회 | 03 `pu/`, 04 `pd/`·`lg/` | 읽기: `pu_in_row`, `pd_prod_in_row`, `lg_stock` | — | — | 테이블 읽기만 |
| S51 호기별공수, IF-PMS-10 | 04 `pd/` | 읽기: `pd_work_labor` | — | — | 테이블 읽기만. **IF-PMS-10 송신은 구현됨**(`pj/interfaces/pms_labor.py`, 매일 작업 `IF-PMS-10.DAILY`, 공수마감 hook 등록, 송신 기록 표 `pj_pms_labor_sent`). S51 조회 화면은 2차라 아직 없다 |
| S09·S11 계정과목 코드도움, 3.5절 예산구조 seed | 05 `ac/` | 읽기: `ac_account` | — | — | 테이블 읽기만(2차 화면 S09, 1차 S11) |
| S15 관련활동 코드도움 | 05 `sl/` | 읽기: `sl_estimate` | — | — | 테이블 읽기만 |
| 5.1·6절 번호·설정·확정·결재·첨부·이력 | 01 `sy/`·공용 패키지 | `next_no`, `env_value`·`env_int`·`env_bool`, `is_confirm_used`·`check_confirm`, `assert_editable`, `@appr_body("PjtBudget.body")`·`@appr_confirm("예산확정")`·`@appr_cancel`, `attach.claim`, `log_change`, `enqueue`·`outbound`·`@if_endpoint`·`@job`, `convert_to_base`(S39 기준단위수량) | — | — | 이미 있음 |

## 2. 02가 다른 모듈의 자리에 거는 것

| 등록 | 위치 | 내용 |
|---|---|---|
| `register_slip_origin("PJCOST"·"SLINV"·"SLTAXBILL"·"SLRECEIPT"·"SLPROGSAL", on_posted=…)` | 05 `ac/services.py` | 전표입력(자동전표) 창에서 사람이 저장해도 문서의 `slip_seq`·`slip_no`가 남게 한다. 02의 전표 유형은 모두 "전표에서 삭제불가"라 `on_deleted`는 쓰지 않는다. **아직 걸지 않았다**(02 문서 화면이 없고 05 `create_auto_slip`이 `PENDING`이다. 화면 단계에서 건다) |
| `ac_slip_type.origin_program` 채우기 | 05 `ac/seed/s620_ac_slip_base.py`가 비워 둔 6칸 | `프로젝트비용입력` → `FrmWPJCost`, `출고매출` → `FrmWPJInvoice`, `세금계산서청구` → `FrmWPJTaxBillBill`, `세금계산서매출` → `FrmWPJTaxBillSales`, `진행률매출` → `FrmWPJProgSales`, `입금` → `FrmWPJReceipt`(05가 "그 모듈 seed가 뒤 ORDER 파일에서 채운다"고 적었다). **채움** — `pj/seed/s625_pj_slip_origin.py`(ORDER 625. `ac/origin.py`의 `set_origin_programs`가 전표유형·프로그램이 없으면 `RuntimeError`) |
| 예산구조 seed(10개 예산과목)와 비용항목 seed | 05 `ac_account` | **채움** — `pj/seed/s700_pj_link_master.py`. 예산과목 10개 아래 계정 15행(`pj_budget_struct`), 비용항목 4개. 계정은 실제 이름으로 찾는다(3절 4번 해결) |
| 프로젝트유형 4개 seed | 06의 코드(8001 코스트센터분류, 비용구분) | **채움** — 같은 파일. 유형 4개, 탭 구성 32행, 첫 유형의 이니셜 `HRS`(`sy_code_initial`). 설계서에 값이 없어 정한 것은 파일 머리말 |

## 3. 설계서끼리 어긋난 곳과 내가 정한 것

| # | 어긋남 | 정한 것 |
|---|---|---|
| 1 | 02 6.2·S01은 프로젝트번호 이니셜을 "01의 코드별이니셜에 함께 저장"한다고 적었는데 01에 쓰는 처리가 없었다 | **해결.** 01이 `set_code_initial`을 열었다. seed는 그것으로 넣고(형식·원천·중복 검사, 변경내역), S01 저장도 같은 처리를 부른다(화면 단계) |
| 2 | 05 `sl/services.py`의 `mark_estimate_ordered`는 "02 프로젝트입력이 견적에서 넘어온 프로젝트를 처음 저장할 때 부른다"고 정했지만 02 S15 규칙에는 이 호출이 없다. 05 설계서 4.1절은 "프로젝트입력 저장 → 견적 상태 수주"만 적었다 | 02가 부르는 쪽이라 S15 처음 저장 규칙에 이 호출을 더해야 한다. 설계서 02 S15 규칙 1에 한 줄을 더하면 된다 |
| 3 | 02 9절 "호기 미결 부적합 조회"의 제공 모듈은 "04"인데 코드는 품질 폴더 `qc/services.open_ncr_of_unit`에 있다. 04 설계서 안에서는 품질도 04 문서다 | `qc/`를 부른다 |
| 4 | 02 3.5절 예산구조의 원가계정 이름은 `원재료비(제조)`·`급여(제조)`인데 06 NEEDS 3번은 05의 재무 계정 `(제)급여`에 비용구분을 붙인 `(제)급여(제조)`로 계정을 만들었다고 적었다(05 3.1절은 `급여(제조)`) | **해결.** `s700_pj_link_master.py`가 05의 실제 계정 이름(`(제)급여`, 원재료비·부재료비만 앞말 없음)으로 찾아 `pj_budget_struct`에 넣고, 각 계정이 06 원가계정(`co_cost_acct`)에도 있는지 확인한다. "기타 제조경비 계정"은 설계서가 계정을 적지 않아 남은 경비 계정 둘(전력비·감가상각비)로 정했다. 설계서(02 3.5절·3.6절)의 이름은 고쳐야 한다 |
| 5 | 02 6.10절 `sl_pjt_progress_sales`의 칸 이름(`prev_rate`, `month_cost`, `sys_rate` …)과 06 `progress_values`가 돌려주는 이름(`prev_progress`, `cost_amt`, `progress` …)이 다르다 | 2차 구현에서 02 쪽에서 옮겨 쓴다(02 칸 이름은 바꾸지 않는다) |
| 6 | 02 설계서가 쓴 등급·출처 칸 `sec_grade_cd`·`data_origin_cd`(char(7))와 구현 공통 지시 4절 7항의 정수 `sec_grade`·`data_origin` | 공통 지시와 01 `da_item`을 따라 정수 `sec_grade`·`data_origin`으로 만들었다(`enqueue(…, sec_grade=pjt.sec_grade)`가 이 이름을 쓴다) |
| 7 | 02 8.1절 권한 표의 열(PMO·영업·구매·자재·회계·원가·PM)과 01 3.3절의 기본 사용자그룹(원가·PMO·PM이 없다) | `프로젝트`(PMO·PM 중 높은 쪽), `영업/수출`, `구매/수입`, `회계`, `원가`(06과 같이 더하는 그룹)로 읽었다. 원가의 "읽고쓰기(예산구조)"는 두 화면 예외로 옮겼다 |
| 8 | 02 2.2절은 `[PJT영업] 매출청구(내수)`와 `입금`을 따로 적었는데 8.1절은 한 줄로 묶었다 | 프로세스 메뉴를 둘로 만들고 8.1절의 권한을 둘에 같게 줬다 |
| 9 | 02 6.3절 `pj_project` 표에는 `attach_group_seq`가 없는데 S15의 첨부파일관리 탭과 개요 4.6절이 이 칸을 요구한다 | `pj_project.attach_group_seq`를 더했다 |
| 10 | 02 설계서에는 프로그램ID와 프로세스 메뉴ID가 없다 | `FrmWPJ…`(영어 이름)와 `PJT-001`~`PJT-010`으로 정했다(`seed/s605_pj_menus.py`) |
| 11 | 02 3.2절 품목생성기본값의 기본 공정흐름유형(`routing_seq`)이 어느 행(자산분류·소분류)에 어느 04 공정흐름유형(HARP·HEADER·DRUM·MODULE·CWELD·HWELD)인지 02·04 설계서가 정하지 않았다 | **비워 둔다**(`pj_item_default.routing_seq` = NULL이면 02 S33은 04의 붙이기 처리를 부르지 않는다). 값을 정해 주면 seed에 한 줄이다. 후보: `반제품/사내제작 모듈` → `MODULE` |
| 12 | 02 3.1절 견본 유형 표가 코스트센터분류·코스트센터비용구분·번호 이니셜·"사용자 선택" 탭의 값을 주지 않았다 | 코스트센터분류 `프로젝트직접`·비용구분 `제조`(06 3.3절), 번호 이니셜은 견본에 나온 `HRS`를 첫 유형에만(자동부여 켬), 나머지 유형은 자동부여 끔, 첨부·비고·진행구분 탭은 켬 |

## 4. 2차 묶음: WBS·진척보고·실행예산 (S25~S29, 2026-12-09)

**PMS 설계서(20-PMS)에 바라는 것**: PMS가 ERP로 보내는 IF-PMS-04 통지와 IF-PMS-05의 받는 주소와 본문 키를 ERP가 정했다. PMS 01 9.3절의 "(송신) ERP `POST /if/v1/erp/pms-progress` 등"을
아래로 고쳐 적어야 한다. 계정은 seed의 `pms-to-erp`(허용 IF-PMS-04·05).

| 인터페이스 | 주소 | 본문 |
|---|---|---|
| IF-PMS-04 통지 | `POST /if/v1/erp/pms-wbs` | `{erp_pjt_no, baseline_no, tasks: [{task_key, parent_key, wbs_no, task_name, task_type, task_flag, plan_from, plan_to, plan_days, weight, plan_mh, erp_unit_no, dept_cd}]}` — ERP가 [WBS가져오기]로 부르는 `GET /if/v1/pms/projects/{프로젝트번호}/wbs`의 응답도 같은 모양이어야 한다 |
| IF-PMS-05 | `POST /if/v1/erp/pms-progress` | PMS 03 7.13절 견본 그대로 `{erp_pjt_no, period_no, report_date, reporter_emp_no, close_yn, pjt_rate, current_stage, rows: [{task_key, plan_rate, rate, done_yn, act_from, act_to}]}` |

- 응답: 프로젝트가 ERP에 없으면 404, 본문·작업 키가 틀리면 422, 보고차수가 `pj_report_period`에 없으면 422 `no_report_period`(업무 거절). 호기·부서·보고자를 못 찾은 것은 200 `warnings`.
- 연동 계약 4.2절·02 설계서 9절에 위 주소·키 이름을 옮겨 적는다. 02 설계서 5.3절 S25·S26 표는 만든 그대로이고, 아래 "정한 것"은 12절 후보다.

**정한 것(설계서가 비웠거나 틀로 못 그리는 것)**

| 항목 | 내용 | 이유 | 위치 |
|---|---|---|---|
| WBS·진척의 트리 | S25는 작업순서 순서의 시트(WBS명을 레벨만큼 들여쓰기), S26은 `tree` 시트(select_query) + `rows` 시트. 노드를 고르면 그 노드와 하위만 `rows`에 나오고 머리 `WBS`에 이름이 나온다 | 화면 틀에 트리가 없다 | `screens/FrmWPJWbs.py`, `FrmWPJProgress.py` |
| 가져오기 결과 | 받은 건수·바뀐 건수·삭제 표시 건수를 테이블에 두지 않고 변경 기록(`pj_wbs`, 작업 `WBS가져오기`)에 남겨 머리에서 읽는다 | `models.py`에 칸이 없다 | `wbs_services.receive_wbs`, `last_import` |
| 삭제됨 판정 | `wbs_key` 칸을 가진 모든 테이블(진척보고 줄 포함)이 가리키면 삭제됨 표시, 아니면 지운다 | 설계서가 "ERP 문서가 참조 중"이라고만 적었다 | `wbs_services.wbs_referenced` |
| 진척 값의 계산 | 7.5절 그대로. 달성률은 반올림한 계획진척률로 나눈다(견본 110.72). 요약 행은 표시할 때 계산한다. 머리의 계획·달성률은 받을 때 저장한다 | 견본 값과 맞춘다 | `wbs_services.compute_display`, `project_rates` |
| 예산과목 | 실행예산 과목은 `acct_level = 2`이고 미사용이 아닌 것(S10이 정한 구조의 2레벨). 원가계정이 매달리지 않은 과목도 쓴다 | S11 "구조"를 2레벨 과목으로 읽었다 | `budget_services.level2_accts` |
| 계산구분 | 서버가 저장 때 정한다: 금액이 그 과목의 예산금액계산 값과 같으면 `계산`, 다르면 `입력` | 화면 틀이 행의 수정 여부를 계산구분에 못 싣는다 | `budget_services.refresh_totals` |
| 실행예산번호 | 차수마다 새 번호(`YYYYMMDD`+4자리, 작성일). 차수는 번호를 이어받지 않는다 | `(company, budget_no)`가 유일이고 결재 연동의 ERP 문서 번호가 차수마다 달라야 한다 | `budget_services.revise` |
| 새 예산 머리 | 프로젝트만 정해서 열면(Jump) 아직 예산이 없을 때 유형·계약금액·작성자를 채운 새 머리를 돌려준다(키 없음) | Jump가 `{cond: {pjt_seq}}`만 보낸다 | `FrmWPJBudget.query` |
| 확정 실패 사유 | 최종 차수 아님, 프로젝트 완료·중단, 앞 차수 미확정 | 설계서 예(완료·중단, 앞 차수 미확정)에 최종 차수 검사를 더했다 | `budget_services.confirm_budget` |

## 4. 재료자원·자재출고 화면 단계(2026-12-09)에서 연결한 것

| 자리 | 상태 |
|---|---|
| S33 비표준품 → 01 `create_item`, 사내제작 → 04 `attach_item_routing`(기본값 `routing_seq`가 있을 때만), 단가 기본값 → 03 `lookup_purchase_price` | **연결됨** (`pj/bom_services.py`, `screens/FrmWPJBom.py`) |
| S34 Jump → 03 `pu.req_services.init_from_bom`, 04 `pd.req_services.init_from_bom` | **연결됨** (`bom_services.jump_pu`·`jump_pd`). 04에 그 함수가 없으면 `_fallback_pd_init`이 같은 모양의 `init`을 만든다 |
| S39 수불 기록·취소 → 04 `lg.services.record_ledger`·`cancel_ledger`, 기준단위 수량 → 01 `convert_to_base` | **연결됨** (`screens/FrmWPJMatOut.py`). 입출고종류는 출고구분과 상관없이 `프로젝트출고`(원천 `PJOUT`) |
| IF-MES-09 | **송신 연결됨** (`pj/interfaces/mes_material_issue.py`, 주소 `/if/v1/mes/material-issues`) |
| S36 → 03 `pu_in_row`, 04 `pd_prod_in_row`·`lg_stock` 읽기 | **연결됨** (`pj/matout_services.py`) |
| 04 `lg.services.ledger_close_check`의 "미출고 출고요청" 점검 | **02 쪽 조회 있음**: `pj.matout_services.unissued_out_requests(s, *, biz_unit_seqs, ym) -> UnissuedOutReqs(row_count, doc_count, qty, req_nos)`. 04가 `CloseCheck("미출고 출고요청", "경고", row_count, …)`로 잇는다 |
| 04 작업지시조회 [자재출고요청] Jump | 받는 쪽 **있음**: `pj.matout_services.init_req_from_wo(s, user, wo_seq)`가 `FrmWPJMatOutReq`의 `init`(머리 + `items` 행)을 만든다. 입력 화면의 [작업지시자재가져오기]도 같은 행을 만든다 |
| 04 `FrmWLGStock`(재고현황) | S37·S39의 [현재고] Jump가 `{"cond": {"item_seq", "pjt_seq", "wh_seq"}}`로 간다. 04 화면의 조회조건 이름이 다르면 이 이름을 맞춘다 |

## 5. 납품기준 매출 화면 단계(S46~S50, 2026-12-09)에서 연결한 것

| 자리 | 상태 |
|---|---|
| S47 [출고/취소] 출고 → 04 `lg.services.record_ledger(src_kind="SLINV", io_kind="판매출고", io_date=거래명세서일, …)`, 취소 → `cancel_ledger`. 호기 품목은 재고관리를 하지 않아 원장에만 남는다 | **연결됨** (`pj/sales_services.py` `ship_invoice`·`cancel_ship_invoice`) |
| S47 규칙 8 → 04 `qc.services.open_ncr_of_unit` (저장·출고 때 경고만) | **연결됨** (`open_ncr_notes`). 화면 틀에 저장 확인 창이 없어 응답 메시지로 알린다 |
| IF-PMS-09 송신 | **연결됨** (`pj/interfaces/pms_delivery.py`, 주소 `/if/v1/pms/deliveries`, 행마다 한 건, 연동 키 `{거래명세서번호}-{행}-{구분 순번}`). 본문 키는 PMS 05 6.13절 `mf_shipment` 칸과 `erp_pjt_no`·`erp_unit_no`를 따랐다 |
| 05 자동전표 원천 `SLINV`(출고매출)·`SLTAXBILL`(세금계산서매출)·`SLRECEIPT`(입금) → `register_slip_origin(build_request, on_posted)` | **등록됨** (`pj/codehelps/sales_links.py`). "전표에서 삭제불가" 유형이라 `on_deleted`는 없고 [전표취소]가 `delete_auto_slip`을 부른다. `PJCOST`·`SLPROGSAL`은 2차라 등록하지 않았다 |
| 05 `get_cust_balance` | 쓰지 않았다. [여신조회]는 05 `FrmWACCustBal`로 가는 Jump(`{"cond": {"cust_seq": …}}`)다. 05 화면이 기준일 조건 이름을 정하면 `jump_credit`에 거래명세서일을 더한다 |
| 05 `ac_slip_type`의 `출고매출` | 05 seed가 2차 유형이라 **사용 중지**(`use_yn = 0`)로 둔다. S47 [매출전표처리]는 그 유형이 켜져야 전표를 만든다(켜지 않으면 05가 "사용 중지"라고 거절한다). 설계서는 이 버튼을 1차로 적었다 |
| 03 `FrmWPUPjtReq` ← S46 [프로젝트구매요청입력(상품 구매)] Jump | **만들지 않았다**. 03 설계서 9절이 "상품 구매 요청 Jump(`PJDELV`)"를 2차로 적었고 03에 그 `init` 처리가 없다 |
