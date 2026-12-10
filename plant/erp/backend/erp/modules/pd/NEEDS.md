# ERP 04(생산·품질·물류)가 다른 모듈에 바라는 처리

04의 세 폴더(`pd/`·`qc/`·`lg/`)가 **부르는** 다른 모듈의 처리 목록이다. 부르는 곳은 04 설계서(`docs/설계/10-ERP/04-생산품질물류.md`)의 절 번호,
제공 모듈은 폴더 이름이다. 제공하는 쪽 설계서의 이름을 그대로 썼다. "처리 이름"은 설계서의 이름이고 코드의 함수 이름은 제공 모듈이 정했다.

**2026-12-09 연결 단계**: 02·03·05·06의 `services.py`와 대조했고 서명은 맞다. 04가 **부르는** 코드는 화면 단계에서 건다(아래 표 아래 "연결 상태"). 등록형 연결 중
04 몫은 이었다: 02의 재료자원 진행수량(`pd/codehelps/extension_points.py`), 워크센터 코스트센터(`pd/seed/s700_pd_workcenter_cc.py`가 06의 생성 처리를 불러
`pd_workcenter.cc_seq`에 둔다), 외주용역비전표처리의 전표유형 원천 화면(`pd/seed/s655_…`), `6023` 기타출고구분의 `처리계정` 값(`lg/seed/s675_…`).
단위 칸 `unit_cd`는 칸 이름만 그대로이고 값은 01 `da_unit.unit_seq`(int)다(아래 3절 1번).

## 1. 04가 부르는 처리

| # | 부르는 곳 (설계서 절, 04 폴더) | 제공 모듈 | 처리 이름 | 넘기는 것 | 받는 것 |
|---|---|---|---|---|---|
| 1 | 5.5.2 수입검사입력 저장 (`qc`) | 03 `pu/` | 구매입고 생성 처리 (03 7.6) | 납품 행 키(`delv_seq`, `serl`), 원천 `QCINSP` + 수입검사 키(`insp_seq`, `serl`), 합격수량, 불합격수량, `lot_seq` | 만든 입고 행 키(입고를 안 만들었으면 빈 값). `qc_incoming_insp.pu_in_ref`(varchar(40))에 남긴다 |
| 2 | 7.9·5.6.5 가용재고(`lg.available_stock`, 2차) | 03 `pu/` | 미입고 발주 잔량·미검사 납품 조회 처리 (03 9.2, 2차) | 품목, 창고, 프로젝트, 기준일 | 수량 합계(미입고 발주 잔량, 미검사 납품 수량) |
| 3 | 5.3.1·7.2 생산의뢰 저장·삭제·중단 (`pd`) | 02 `pj/` | 재료자원 진행수량 갱신 처리 (02 S33 규칙 5) | `pjt_seq`, `pj_bom.serl` (같은 트랜잭션) | 없음(02가 04의 `pd.services.req_progress_qty`로 다시 센다) |
| 4 | 7.1·7.3 4번·7.4 생산의뢰·계획 확정·작업지시생성 (`pd`) | 02 `pj/` | 프로젝트·호기 유효성 검사 (02 9절 표) | `pjt_seq`, `unit_seq` | 프로젝트 상태(확정·완료·중단), 호기가 그 프로젝트의 것인지, 프로젝트권한(슈퍼 권한자 포함) |
| 5 | 5.3.4 작업지시조회 [자재출고요청] (`pd`) | 02 `pj/` | 프로젝트자재출고 요청입력(S37) Jump 대상 | 프로젝트·호기·WBS·작업지시번호(Jump `init`) | 02 프로그램ID 필요 |
| 6 | 5.4.1 작업실적입력 [출고자재가져오기] (`pd`) | 02 `pj/` | 읽기: `pj_mat_out_row`(출고 행)와 그 머리 | 작업지시번호, 없으면 프로젝트·호기 | 출고 행(자재, `lot_seq`, 수량, `out_seq`, `serl`) |
| 7 | 9.1 IF-MES-02·08 본문 (`pd`) | 02 `pj/` | 읽기: `pj_project`(프로젝트명·매출처명), `pj_unit`(호기 번호·품명·납품예정일), `pj_wbs`(순번·이름) | `pjt_seq`, `unit_seq`, `wbs_key` | 문자열 값 |
| 8 | 5.3.1 생산의뢰입력 Jump 받기 (`pd`) | 02 `pj/` | 재료자원조회(멀티) → 생산의뢰입력 Jump의 `init`(재료자원 행 키, 잔량) | 02가 `FrmWPDReq`로 건다 | 04 프로그램ID(`FrmWPDReq`)를 02가 알아야 함 |
| 9 | 7.12 IF-PMS-06 (`pd`) | 02 `pj/` | 읽기: `pj_wbs`(WBS 키로 작업을 찾음). IF-PMS-06은 04가 쌓는다 | 프로젝트번호, 작업 키 | WBS 존재 여부 |
| 10 | 7.5 마감월 실적 (`pd`) | 05 `ac/` | 업무마감 상태 조회 (`생산실적마감`, 05 5.19절·7.5절) | 회계단위 또는 사업단위, 연월 | 마감 여부 |
| 11 | 5.4.13 외주용역비전표처리 (`pd`, 2차) | 05 `ac/` | 자동전표 만들기·자동전표 지우기 (05 4.4절 14번) | 전표유형, 원천 키(실적 묶음), 금액원천 값 | 전표 키(`ac_slip.slip_seq`). 지울 때는 성공 여부 |
| 12 | 5.6.7 기타출고입력 Jump (`lg`) | 05 `sl/` | 서비스처리 [기타출고입력] Jump 보내기·번호 돌려받기 (05 서비스처리 화면 규칙 ①) | 05가 구분(`A/S무상출고`·`A/S유상출고`)·원천(서비스 처리내역 행)을 `init`으로 | 저장한 `lg_etc_inout.etc_seq`·`etc_no`를 05에 돌려준다(방식은 05와 정함) |
| 13 | 3.7 `6023` 처리계정 열 (`lg` seed) | 05 `ac/` | 읽기: `ac_account`(계정과목) | 계정과목 키·이름 | 05 seed 뒤에 `6023` 소분류의 처리계정 값을 채울 때 필요(지금은 열 정의만 있음) |
| 14 | 5.1.5 워크센터 첫 저장 (`pd`) | 06 `co/` | 코스트센터 처리, 동작 `생성` (06 4.5절) | 원천 종류 `WorkCenter`, 원천 키 `wc_seq`, 이름, 사업단위, 책임부서(`prod_dept_seq`) | `cc_seq` (`pd_workcenter.cc_seq`에 둔다) |
| 15 | 5.1.5 워크센터 이름·생산부서 변경 (`pd`) | 06 `co/` | 코스트센터 처리, 동작 `변경` | 같음 + 바뀐 값 | 성공·실패 |
| 16 | 5.1.5 워크센터 사용여부 끔·켬 (`pd`) | 06 `co/` | 코스트센터 처리, 동작 `사용중지` / 켜면 `변경`(사용 켬) | 원천 종류·키 | 성공·실패 |
| 17 | 5.1.5 워크센터 삭제(실적이 없을 때만) (`pd`) | 06 `co/` | 코스트센터 처리, 동작 `삭제` | 원천 종류·키 | 삭제 또는 사용중지로 바뀜 |
| 18 | 7.10 수불마감 취소 (`lg.reopen_ledger`) | 06 `co/` | 원가 마감 상태 조회 (06 4.5절) | 회계단위 또는 사업단위, 연월 | 결산 실행 상태, 제조원가마감 여부(마감됐으면 취소를 막는다) |

### 연결 상태 (2026-12-09, 제공 모듈의 `services.py`를 읽은 결과)

| # | 제공 처리 | 상태 |
|---|---|---|
| 1 | 03 `pu.services.create_purchase_in` | 있음. 서명 일치, 본문은 03의 `PENDING`. 반환 `InRowKey.ref`를 `qc_incoming_insp.pu_in_ref`에 쓴다 |
| 2 | 03 `pu.services.open_po_and_uninspected_qty` | 있음(2차), `PENDING` |
| 3 | 02 `pj.services.refresh_bom_progress` | 있음(구현). 04가 `req_progress_total`을 등록해 02가 04를 다시 센다(등록됨) |
| 4 | 02 `pj.services.validate_project_ref` | 있음(구현) |
| 5·8 | 02·04의 Jump 프로그램ID | 02 `FrmWPJMatOutReq`(S37)·04 `FrmWPDReq`는 각자 메뉴 seed에 있다. Jump 연결은 화면 단계 |
| 6·7·9 | 02 `pj_*` 읽기 | 테이블 읽기만(있음) |
| 10 | 05 `ac.services.get_close_status`·`assert_open` | 있음(구현). 물류 마감은 05가 04 `lg_close`를 읽는다(2026-12-09 연결) |
| 11 | 05 `ac.services.create_auto_slip`·`delete_auto_slip` | 있음, `PENDING`(2차 사용) |
| 12 | 05 서비스처리 [기타출고입력] Jump·번호 회신 | 05 NEEDS 4절 3번(미정, 2차) |
| 13 | 05 `ac_account` 읽기 | **끝** — `lg/seed/s675_lg_etc_accounts.py`가 `6023` 처리계정을 채웠다. 설계서가 값을 준 불량폐기(잡손실)·A/S무상출고((판)하자보수비)만 넣었고 연구개발·A/S유상출고는 비워 뒀다(설계서에 값 없음) |
| 14~17 | 06 `co.services.create_cost_center`·`update_cost_center`·`stop_cost_center`·`delete_cost_center` | 있음(구현). **seed는 연결됨**(워크센터 10개). 워크센터 저장·삭제 화면이 부르는 자리는 화면 단계 |
| 18 | 06 `co.services.cost_close_status`·`is_cost_closed` | 있음(구현). `lg.reopen_ledger`가 부른다(구현됨) |

01(`da`·`sy`·`ifm`·`hr`)의 처리는 이미 있으므로 표에 넣지 않았다. 04가 쓰는 것: `da.services.convert_to_base`(단위 환산), `create_item`·`set_item_status`(호출 안 함,
04는 검사만 등록), `ifm`의 `enqueue`·`enqueue_master`·`hold_inbound`·`release_hold`, `plant_common.numbering.next_no`, `plant_common.settings`.

## 2. 04가 제공하는 처리 (다른 모듈이 부르는 이름)

대조용이다. 서명은 각 `services.py`에 있다.

| 처리 (설계서 이름) | 함수 | 부르는 곳 | 지금 |
|---|---|---|---|
| 수불 기록 (6.6) | `lg.services.record_ledger` | 02 S39·S42·S47, 03 입고, 04 안 | 구현 |
| 수불 취소 (6.6) | `lg.services.cancel_ledger` | 02 S39·S42·S47, 03 입고 삭제, 04 안 | 구현 |
| 수불마감 여부 (6.6) | `lg.services.is_ledger_closed` | 03·02 저장 전, 05 `get_close_status`(물류 마감, 회계단위의 사용 중인 사업단위 × 자재·제상품 모두 마감) | 구현 |
| 수불마감 처리·점검 (7.10) | `lg.services.close_ledger`·`ledger_close_check` | 05 업무마감, 06 결산 1단계 | 구현(출고요청 미출고 수량 점검은 02 조회가 정해지면 더함) |
| 수불마감 취소 (7.10) | `lg.services.reopen_ledger` | 05 업무마감 | 구현(06 `is_cost_closed`를 부른다) |
| 수불 단가 되쓰기 (6.6) | `lg.services.write_back_prices` | 06 결산 | 구현 |
| 기타입출고 전표번호 되쓰기 (6.6) | `lg.services.set_etc_slip` | 06 결산 | 구현 |
| Lot 등록 (6.6) | `lg.services.register_lot` | 03 납품 저장, 04 생산입고·기타입고 | 구현 |
| 검사의뢰 생성 (6.5) | `qc.services.create_insp_req` | 03 납품 저장, 04 실적 저장 | 구현 |
| 호기 미결 부적합 조회 (6.5) | `qc.services.open_ncr_of_unit` | 02 S47 저장 | 구현 |
| 품목별공정흐름유형 붙이기 (5.1.3) | `pd.services.attach_item_routing` | 02 S33 저장 | 구현 |
| 재료자원 진행수량 조회 (7.2) | `pd.services.req_progress_qty` (합계 `req_progress_total`) | 02 진행수량 갱신 | 구현·**등록됨** |

04의 프로그램ID(02·05가 Jump를 걸 때): `FrmWPDReq`(생산의뢰입력), `FrmWPDPlan`(주간생산계획입력), `FrmWPDWorkOrderList`(작업지시조회), `FrmWLGEtcOut`·`FrmWLGEtcIn`(기타출고·기타입고입력),
`FrmWQCInspItem`·`FrmWQCProcInspItem`(검사항목·공정별검사항목등록). 주소 `/api/v1/{pd|qc|lg}/{프로그램ID}`.

## 3. 설계서끼리 어긋난 곳

1. **단위 칸 형식 — 해결(2026-12-09).** 04 6.1·6.3·6.4의 `unit_cd`는 설계서 초안에서 `char(7)`이었으나 02 6절 첫머리("단위 칸은 사용자정의코드가 아니라 `da_unit.unit_seq`")와 01 반영 기록에 맞춰 설계서 6절 첫머리·표가 `int`(01 `da_unit.unit_seq`)로 고쳐졌다. 04는 칸 이름 `unit_cd`는 그대로 두고 값은 `da_unit.unit_seq`(int)로 만든다(`pd_item_proc_mat`·`pd_bom`·`pd_req_row`·`pd_mat_input`). `item_unit_use_reason`은 키로 비교한다. `qc`·`lg`에는 단위를 코드로 둔 칸이 없다(`qc_insp_item.unit_name`은 이름 글자, 수불은 기준단위 수량).
2. **공정별검사항목의 키와 검사주체.** 6.2는 키가 (`proc_seq`, `insp_item_seq`)인데 5.2.2·7.6은 같은 공정·항목에 검사주체가 둘 이상(자체 + 공인검사원)일 수 있다고 한다. 키를 설계서 그대로 두었다(주체 하나). 둘 이상이 필요하면 키에 `insp_party`를 더해야 한다.
3. **검사항목등록·공정별검사항목등록의 메뉴.** 2.1절은 02의 `[PJT] 기본정보` 폴더에 두고, 8.1절 권한은 `[PJT품질] 공정검사 (검사 기준정보 포함)`다. 04 seed는 이 두 화면을 `QCP-001`에 넣었다. 02의 `[PJT] 기본정보` 프로세스 메뉴(02가 만든다)에도 같은 프로그램을 잇는 일은 02 seed가 한다.
4. **수불 기록 처리의 "사유를 돌려준다".** 6.6절·7.10절은 "막고 사유를 돌려준다"고 적었으나 반환 형식이 없다. 04는 예외(`Conflict` 계열 `LedgerClosedError`·`LotHoldError`·`NegativeStockError`·`ProjectStockError`, 입력 오류는 `Invalid`)로 던지게 정했다. 부르는 문서의 저장이 롤백된다.
5. **수불마감 여부의 마감구분.** 03 5.x는 "04의 수불마감 여부로 확인"이라고만 적고 마감구분(자재·제상품)을 넘기지 않는다. 04 `is_ledger_closed`는 `close_kind`를 비우면 어느 하나라도 마감됐는지 본다. `record_ledger` 안의 판단은 품목 자산분류의 제상품자재구분으로 정한다(`item_close_kind`).
6. **`sec_grade`·`data_origin` 형식.** 설계서는 `코드`, 구현 공통 지시는 정수. 정수로 했다.
7. **부적합 상태가 없는 건.** 6.5의 `qc_ncr.status`는 MES가 보내지만 수신 전에는 비어 있을 수 있어 `open_ncr_of_unit`은 상태가 비어 있어도 미결로 센다.
8. **호기 공통 출고의 재고 축.** 7.11절은 "호기가 지정된 재고는 그 호기 또는 호기 공통 출고에만 쓴다"고 적었다. 호기 공통 출고(`unit_seq` 없음)가 호기별 재고 행에서 어떻게 빠지는지(정해진 순서가 필요함)는 설계서가 정하지 않아 `record_ledger` 본문 단계에서 정해야 한다. 지금 계약은 같은 (프로젝트, 호기) 축의 재고에서만 줄이는 것이다.

## 4. 생산의뢰·주간생산계획·작업지시조회 묶음(2026-12-09)에서 정한 것

1. **`init_from_bom`**: `pd/req_services.py`의 `init_from_bom(s, user, pjt_seq, [serl…])`. 03의 `pu.req_services.init_from_bom`과 같은 모양(`{"head", "sheets": {"items": [...]}}`). 사내제작 행만 받고 잔량 = 총소요량 − 등록된 모든 진행수량 조회 처리(03+04)의 합.
2. **작업지시조회의 Jump가 보내는 `init`**: [자재출고요청] → 02 `FrmWPJMatOutReq` 머리 `{biz_unit_seq, req_date, req_dept_seq, req_emp_seq}` + 시트 `items` `[{pjt_seq, unit_seq, wbs_key, wo_seq, wo_no}]`. [작업실적] → 작업실적입력(다음 묶음) 머리 `{biz_unit_seq, prod_dept_seq, work_date, wc_seq}` + 시트 `sheet1` `[{wo_seq, wo_no, wc_seq, proc_seq, item_seq, wo_qty, pjt_seq, unit_seq, wbs_key}]`. 받는 화면이 시트 id·칸 이름을 다르게 정하면 이쪽(`FrmWPDWorkOrderList.jump_to_result`)을 맞춘다.
3. **다음 묶음(작업실적·생산입고)이 부르는 것**: 실적·입고를 저장하거나 취소·수정한 뒤 작업지시마다 `plan_services.refresh_completion(s, wo)`(7.8절 완료·완료 되돌림 + IF-MES-02). 실적 유무는 `plan_services.result_exists`. 작업지시를 바꾸는 다른 처리는 `interfaces.workorder.enqueue_workorder(s, wo, "작성"|"완료"|"취소")`로 IF-MES-02를 쌓는다(통지 순번은 이 함수가 올린다). 재작업지시(IF-MES-08)는 같은 `build_payload`에 `orig_wo_no`·`ncr_no`를 더해 쓴다.

## 5. 물류 화면(재고·수불 조회, 기타출고입력) 묶음(2026-12-09)에서 정한 것

1. **재고현황 `FrmWLGStock`의 조회조건**: 02의 [현재고] Jump가 보내는 `{"cond": {"item_seq", "pjt_seq", "wh_seq"}}`를 그대로 받는다(추가조회조건 `item_seq`·`pjt_seq`, 조회조건 `wh_seq`). `pjt_seq`를 주면 그 프로젝트의 재고만 나온다.
2. **기타출고입력 `FrmWLGEtcOut`이 `init`으로 받는 것**(주소 `/api/v1/lg/FrmWLGEtcOut`). 머리 `etc_kind`(6023 코드값. 부적합은 `불량폐기`, 서비스는 `A/S무상출고`·`A/S유상출고`)·`use_dept_seq`·`biz_unit_seq`, 시트 `items`의 행 `{item_seq, qty, wh_seq, lot_seq, pjt_seq, unit_seq}`와 부적합이면 `ncr_seq`, 서비스면 `from_kind="SLSVC"`·`from_seq`(`service_seq`)·`from_serl`(처리내역 행). 부적합조회(`qc`)와 05 서비스처리가 Jump를 걸 때 이 모양으로 채운다.
3. **05 서비스처리가 출고번호를 돌려받는 길**: 05가 `lg_etc_inout_row`를 원천 키(`from_kind="SLSVC"`, `from_seq`, `from_serl`)로 읽어 `etc_seq`→`lg_etc_inout.etc_no`를 얻어 `sl_service_hist.out_no/out_seq/out_serl`에 적는다(04가 05 테이블에 쓰지 않는다).
4. **부적합의 폐기 기타출고번호**: 기타출고입력이 부적합번호(`ncr_seq`)가 있는 행을 저장·삭제하면 `qc_ncr.scrap_etc_seq`를 같은 트랜잭션에서 맞춘다(`lg/etc_services.link_ncr`). 부적합조회(`qc`)는 이 칸을 읽어 `폐기 기타출고번호`로 보이면 된다.
5. **수불원장조회의 원천 Jump 대상**(`lg/stock_services.SRC_SCREENS`): PUIN→`FrmWPUPjtIn`(키 `in_seq`), PJOUT→`FrmWPJMatOut`(`out_seq`), PJRET→`FrmWPJMatRet`(`out_seq`), SLINV→`FrmWPJInvoice`(`inv_seq`), PDIN→`FrmWPDProdIn`(`prod_in_seq`), LGMOV→`FrmWLGMove`(`move_seq`), LGETC→`FrmWLGEtcOut`(입고 방향이면 `FrmWLGEtcIn`, `etc_seq`), LGTRF→`FrmWLGTransfer`(`tr_seq`), LGCNT→`FrmWLGCount`(`count_seq`). 응답은 `{program_id, key}`이므로 받는 화면이 키로 있는 문서를 열 수 있어야 한다(03 `FrmWPUPjtIn`·02 `FrmWPJMatRet`·`FrmWPJInvoice`는 아직 없을 수 있다). `PURET`·`PDMAT`·`INIT`은 원천 화면이 없어 막는다.
6. **수불마감 점검의 여섯째 항목** `미출고 출고요청`(경고)은 02 `pj.matout_services.unissued_out_requests`를 부른다. `count`는 미출고 요청 **행** 수이고 `detail`에 문서 수·미출고 수량·요청번호를 싣는다. 05 업무마감의 점검결과 화면은 `name`·`level`·`count`·`detail`을 그대로 보이면 된다(항목이 다섯에서 여섯으로 늘었다).

## 5. 작업실적·공수·자재투입 묶음(2026-12-09)에서 정한 것

1. **MES 수신(`pd/interfaces/`)**: IF-MES-03 `POST /if/v1/erp/mes/work-results`(`mes_result.py`), IF-MES-04 `…/labor`(`mes_labor.py`), IF-MES-06 `…/material-inputs`(`mes_input.py`),
   IF-MES-05 ② `…/prod-in-targets`(`mes_prod_in.py`). 본문 키는 MES 03 설계서 9.3~9.6절 그대로. IF-MES-05 ① 자재 식별 확인(`…/material-ids`)은 `lg_lot`에 닿아 **`lg/` 몫이다**
   (7.5절 "입고등록 수신 ①": `heat_checked`·`mes_tag_no` 등을 남기는 `lg.services` 처리가 아직 없다. 그 처리를 만들면 `@if_endpoint("IF-MES-05", "/erp/mes/material-ids")`를 `lg/interfaces/`에). **구현됨(`lg/interfaces/mes_material_id.py`).**
2. **IF-PMS-06 송신**: `pd/interfaces/pms_actual.py` `enqueue_actual(s, wo)` → `POST /if/v1/pms/actuals`. 본문 키는 PMS 03 `wk_erp_actual` 칸 이름을 따랐다(`erp_pjt_no`, `rows[{task_key, notice_no,
   act_from, act_to, rate_raw, wo_done, wo_total, wo_rework, last_result_at}]`, `sec_grade`, `data_origin`). **실적·입고를 저장·삭제하는 쪽은 `result_services.refresh_workorder(s, wo)`를 부른다**
   (양품 누계·공정 완료 다시 세기 + `plan_services.refresh_completion` + IF-PMS-06). 생산입고 저장·삭제(다음 묶음)도 입고 뒤에 이것을 부른다.
3. **실적 쪽 불변식**(다음 묶음이 지킨다):
   - `pd_work_result.in_qty`는 그 실적의 생산입고 명세(`pd_prod_in_row.result_seq`) 수량 합이고 ≤ `good_qty`. 입고를 저장·삭제할 때 `in_qty`와 `in_status`(`입고대기` ↔ `입고완료`)를 맞춘다.
     입고 대상인 실적은 최종 공정 작업지시(`is_last_proc`)이고 재작업이 아니며 양품이 있는 것이다(`result_services.is_in_target`). 입고 대상이면 `in_status`는 `입고대기`/`입고완료`, 아니면 비어 있다
     (`result_services.sync_in_status`).
   - 취소된 실적(`is_canceled`)은 모든 합계·조회에서 뺀다. MES 실적 취소 때 공수·투입·**생산입고 명세와 원장 `PDIN`**을 `result_services.revert_prod_in`이 지운다(이미 출고돼 재고가 모자라면 409). 생산입고를 지우는
     처리를 다음 묶음이 따로 만든다면 같은 일(원장 `cancel_ledger("PDIN", prod_in_seq, serl)` → 명세 삭제 → 빈 머리 삭제)을 한다.
   - 자동입고는 `pd.services.create_prod_in(result_seq=, in_qty=, in_date=, is_auto=True)`를 `result_services.try_auto_in`이 부른다(조건은 `auto_in_ready`). `Conflict`·`Invalid`는 "입고대기로 둠" 경고가 된다.
   - 검사의뢰는 `qc.services.create_insp_req(최종검사, PDRES, src_seq=result_seq)`로 입고 대상 실적에 만든다(`ensure_final_insp`, `final_insp_yn`). 실적을 취소·삭제해도 만든 검사의뢰는 지우지 못한다
     (`qc`에 취소 처리가 없다): 삭제는 막고 취소는 경고만 한다. 최종검사 합격의 자동입고는 최종검사 쪽 몫이다(7.7절).
   - 작업지시의 `good_qty_sum`·`is_proc_done`은 취소되지 않은 실적에서 다시 센 값이다(`refresh_workorder`).
   - **재작업지시**(5.4.8절)가 작업실적불량수량조회의 [재작업지시] Jump를 받는다: `init.head` = `{orig_wo_seq, orig_wo_no, src_result_seq, item_seq, pjt_seq, unit_seq, wbs_key, bad_qty, rest_qty}`, 시트는 비어 있다.
     그 화면의 재작업지시수량·잔량은 `orig_wo_seq`로 부른 재작업 작업지시 중 `ncr_seq`가 없는 것의 지시수량으로 센다(`FrmWPDBadQtyList` 머리말). 불량 실적에서 만든 재작업지시를 그 실적과 잇는 칸이 없어
     같은 계획의 같은 날 작업지시들을 한 번의 재작업으로 본다.
4. **수신 보류 사유**: 마감월은 `생산실적마감 YYYYMM`(05 업무마감이 `release_hold`), 실적보다 먼저 온 공수·투입·입고대상은 `실적 없음 {실적번호}`(IF-MES-03 처리가 `release_hold`로 푼다).
5. **자재투입 수불**: 표준품(프로젝트 없음) 작업지시의 [투입처리]만 `lg.record_ledger(PDMAT, 생산투입)`을 부른다(6.6절 6020007). 프로젝트 작업지시의 투입은 02 출고 때 이미 수불해 기록만 한다(4.2절).
6. **작업지시번호 코드도움** `pd_wo`(`pd/codehelps/work.py`): 작업실적입력이 쓴다. 작업지시조회 [작업실적] Jump의 `init` 시트 행에 `wo_cd`와 제품·공정 표시 칸이 더해졌다.

## 6. 재작업지시·생산입고대기조회·생산입고입력 묶음(2026-12-09)에서 정한 것

1. **`create_prod_in` 본문**은 `pd/prodin_services.py`다(`services.create_prod_in`이 부른다, `PENDING`은 비었다). 생산입고입력 화면의 저장도 같은 `add_row`·`update_row`·`remove_row`를 쓴다.
   단계: 실적·작업지시 읽기 → (savepoint) 05 `생산실적마감` 검사 → 머리 `pd_prod_in`(채번 `PD_PROD_IN`, 입고부서 = 실적부서) → 검사(`check_row`: 입고 대상 실적 = 최종 공정·재작업 아님·양품 있음,
   프로젝트 `validate_project_ref`·프로젝트마감, **7.7절 `qc.services.open_ncr_blockers`(프로젝트 작업지시만 부른다)**, 검사구분 `무검사`/`미검사`/`합격`, 입고수량 한도) → 명세 `pd_prod_in_row`(창고 = 인자, 없으면 생산입고기본창고) →
   Lot 등록 `lg.register_lot`(Lot 관리 품목만, 원천 `PDIN`, LotNo = 실적 LotNo, 없으면 `작업지시번호-01`) → 원장 `record_ledger`(`생산입고`, 프로젝트·호기 축, 단가 없음) →
   `recount`: 실적 `in_qty`(명세 합)·`in_status`(`sync_in_status`)와 `refresh_workorder`(7.8절 완료·IF-PMS-06). 실패하면 savepoint로 이 호출의 쓰기를 되돌리고 예외를 올린다(`try_auto_in`의 입고대기 경고 길).
2. **입고 한도의 검사품 정의**: 생산사업장별생산품목의 최종검사여부가 켜진 품목은 그 실적의 `qc_final_insp.pass_qty` 합(`result_seq`가 같거나 검사의뢰 원천 `PDRES`로 이어진 줄)이 한도다. 합격수량이 없으면 `미검사`라 입고하지 못한다
   (Conflict). 최종검사 쪽이 `create_prod_in(…, final_insp_seq=)`를 부르려면 그 검사 줄을 먼저 flush해 둔다.
3. **재작업지시가 받는 `init.head`** 두 모양. ① 작업실적불량수량조회: `{orig_wo_seq, orig_wo_no, src_result_seq, item_seq, pjt_seq, unit_seq, wbs_key, bad_qty, rest_qty}`. ② 부적합조회(`qc/screens/FrmWQCNcrList.py`가 이미 이 모양으로 건다):
   `{orig_wo_seq, orig_wo_no, ncr_seq, ncr_no, item_seq, pjt_seq, unit_seq, wbs_key, proc_seq, disp_kind, ncr_qty, target_desc}`. 서버는 `orig_wo_seq`·`ncr_seq`·`src_result_seq` 셋만 믿고 나머지는 DB에서 다시 읽어 검사한다(`rework_services.check_origin`).
4. **IF-MES-08**: `interfaces/rework.py` `enqueue_rework`. 본문 = IF-MES-02 키 전부(`build_payload`) + `orig_wo_no` + `ncr_no`(불량 실적에서 만든 것은 `null`), `work_kind`는 `재작업` 코드값, `status` `작성`, `step_no`는 재작업 화면의 순서.
   `pd_workorder.mes_notice_seq`를 같은 열로 올린다. 재작업 작업지시의 뒤 변경은 `enqueue_workorder`(IF-MES-02)다.
5. **재작업 지시수량 상한**: 불량 실적에서 열면 행마다 잔량 이하. 부적합에서 열면 상한 없음(설계서가 정하지 않았다). 불량수량조회의 재작업지시수량 계산은 `(원작업지시, 계획, 작업지시일)`별 최대 지시수량 합이라 **같은 날 같은 원작업지시에 재작업지시를 두 번** 만들면
   (예: 잔량 4를 2씩 두 번) 한 번의 재작업으로 보아 잔량이 줄지 않는다. 한 번에 만들거나 날짜를 달리해야 한다(불량수량조회의 식을 바꿀 일이면 그쪽 몫).
6. 재작업 작업지시의 `is_last_proc`는 끈다(생산입고 대상 아님). 부적합에서 만들면 `qc_ncr.rework_wo_seq`("ERP가 채움")를 첫 작업지시로 적고, 이미 있으면 다시 열지 못한다.
7. `pd_workorder`에 비고 칸이 없어(설계서 6.3절) 재작업지시 시트의 비고는 변경내역(`log_change`, 작업종류 `재작업지시`)에만 남긴다.
8. 코드도움 `pd_result_in`(생산입고 대상 실적, `codehelps/prodin.py`)은 생산입고입력의 실적번호가 쓴다. 02 출고대상조회는 `pd_prod_in_row`의 `pjt_seq`·`unit_seq`·`item_seq`·`wh_seq`·`lot_seq`·`in_qty`·`biz_unit_seq`와 머리의
   `in_date`·`in_emp_seq`·`in_dept_seq`를 읽는데 모두 채워진다(자동입고의 `in_emp_seq`는 비어 있다).

## 6. 품질(qc) 검사·부적합 묶음에서 정한 것과 바라는 것 (2026-12-09)

1. **`qc.services.cancel_insp_req(s, *, src_kind, src_seq, src_serl=None) -> bool`가 생겼다.** 검사가 시작되지 않은 의뢰만 지우고 참, 의뢰가 없으면 거짓, 시작됐으면 `Conflict`. 04 실적 삭제·취소(`result_services.revert_result`·화면의 삭제 막기)와 03 납품 행 삭제가 부르는 자리는 아직 안 이었다(실적은 `src_kind="PDRES"`, 납품은 `"PUDELV"` + `src_serl`). 지운 뒤 `pd_work_result.final_insp_yn`·`pu_delv_row.insp_req_seq`를 비우는 것은 부르는 쪽 몫.
2. **`qc.services.proc_insp_final_judge`·`open_ncr_blockers`가 구현됐다**(서명 그대로). `ProdInBlockers.proc_judges`는 공정검사여부가 켜진 공정만 담는다. 부적합은 작업지시가 그 계획의 것이거나 발견 검사번호가 그 계획의 검사인 것을 센다. 표준품(프로젝트 없음)은 `blocked=False`.
3. **최종검사 합격의 자동입고**: `qc` 최종검사관리가 합격수량이 있고 `PD_AUTO_IN`·생산품목 자동입고여부·사내생산 워크센터이면 `pd.services.create_prod_in(result_seq=, in_qty=합격수량, in_date=검사일, is_auto=True, final_insp_seq=insp_seq)`를 부른다(`Conflict`·`Invalid`는 입고대기 경고). 이 처리는 아직 `NotImplementedError`다. 구현하면 반환 `(prod_in_seq, serl)`을 `qc_final_insp`에 남긴다.
4. **재작업지시 `init.head`**(부적합조회 Jump): `{orig_wo_seq, orig_wo_no, ncr_seq, ncr_no, item_seq, pjt_seq, unit_seq, wbs_key, proc_seq, disp_kind(이름), ncr_qty, target_desc}`, 시트는 비어 있다. 재작업지시 저장이 `qc_ncr.rework_wo_seq`를 채우고 작업지시 `ncr_seq`를 잇는 일은 `pd` 몫.
5. **폐기 기타출고 `init`**: 5절 2번 모양 그대로 + 머리 `etc_kind_nm`·`io_date`·`biz_unit_cd/nm`·`use_dept_cd/nm`, 행 `item_no/nm`·`lot_no`·`ncr_no`.

## 7. 검사의뢰 취소 잇기 (2026-12-09)

`qc.services.cancel_insp_req`를 `pd/result_services.py`의 `revert_result`에 이었다(`cancel_final_insp`). 실적을 지우거나 MES 취소가 오면 최종검사 의뢰(`PDRES`)를 지우고 `pd_work_result.final_insp_yn`을 끈다(이 실적에는 `insp_req_seq` 칸이 없다).
- 화면의 삭제: 검사가 시작된 의뢰면 `Conflict`(04의 사유)로 막는다. 이전의 "최종검사 의뢰가 있는 ERP 실적은 삭제를 막는다"는 없어졌다.
- MES 취소(IF-MES-03): 검사가 시작된 의뢰가 있어도 취소는 반영하고(`final_insp_yn`·의뢰는 그대로) 수신 경고 "검사가 시작된 검사의뢰가 남아 있습니다"를 돌려준다.

## 8. 같은 부적합의 2차 재작업지시(R2) (2026-12-10)

MES가 재검사 불합격 뒤 부적합을 `처리중`·처리유형확정 0으로 돌리고, 다시 확정하면서 새 보수차수(`repair_rev`)로 통지하는 흐름에 맞춰 같은 부적합에 재작업지시를 다시 열 수 있다. 6절 6번("이미 있으면 다시 열지 못한다")은 아래로 바뀌었다.
- 열 수 있는 때(`qc.services.rework_block_reason`): ① 앞 재작업지시가 없다, 또는 ② 앞 재작업지시(그 차수에 만든 작업지시 모두)가 `완료`·`취소`이고, 부적합의 지금 `repair_rev`가 앞 재작업지시를 만들 때보다 크며 처리유형확정이다. 그 밖에는 막고 사유를 돌려준다. 같은 규칙을 `rework_services.check_origin`(서버)과 부적합조회 [재작업지시] Jump가 쓴다.
- 이력 테이블 `qc_ncr_rework`(`ncr_seq`, `repair_rev`(정수, `R2`→2, 비면 0), `wo_seq`(그 차수의 첫 작업지시), 고유 (`ncr_seq`, `repair_rev`)). `qc_ncr.rework_wo_seq`는 가장 최근 재작업지시를 가리킨다(IF-PMS-08 `rework_wo_no`).
- 재작업지시 저장이 이력 한 줄을 더하고 `rework_wo_seq`를 새 것으로 바꾼다(`qc.services.record_ncr_rework`). 재작업지시를 지우거나(재작업지시취소, MES가 받아들인 취소) 이력의 그 줄을 지우고 `rework_wo_seq`를 앞 차수의 남은 재작업지시로 되돌린다(없으면 비운다, `qc.services.clear_rework_link`).
- 이력이 없는 옛 연결(`rework_wo_seq`만 있음)은 앞 차수를 알 수 없어 지금처럼 막는다. 재작업지시를 만들 때 부적합의 `repair_rev`가 비어 있으면 0차로 본다. IF-MES-07 수신이 `repair_rev`·`disp_confirmed`를 덮어쓰는 방식은 그대로다.
