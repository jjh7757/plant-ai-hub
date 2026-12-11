# IF-MES-01 본문 대조 (ERP가 실제로 보내는 모양 ↔ MES 수신본 테이블)

2026-12-09 작성. MES의 `md_receive`(받는 처리)를 만드는 사람이 ERP 코드를 다시 뒤지지 않도록, **ERP 코드에서 읽은** 본문과 MES 테이블 칸을 맞춰 놓은 문서다.
설계서가 아니라 코드가 기준이다(`plant/docs/병렬-구현-규칙.md` 3절: JSON 키는 보내는 쪽 코드의 이름을 따른다).

## 0. 읽은 것과 신선도

| 구분 | 파일 |
|---|---|
| 송신 경로 등록·쌓기 | `plant/erp/backend/erp/modules/ifm/interfaces/master.py` (`outbound("IF-MES-01", …)`, `enqueue_master`, `ORDER`) |
| 대기열·송신 | `plant/common/plant_common/integration/outbox.py`(`enqueue`, `_send`, `dispatch_due`), `client.py`(`IfClient`), `signing.py`, ERP 작업 `erp/modules/ifm/jobs/dispatch.py` |
| 사업단위·부서·사원(+외부직원 소속업체 거래처) | `erp/modules/hr/org_sync.py` |
| 거래처·창고·품목 | `erp/modules/da/services.py`(`mes_cust_row`, `mes_wh_row`, `mes_item_row`, `enqueue_item`), `da/screens/FrmWDACust.py`, `FrmWDAWh.py` |
| 생산 5묶음 | `erp/modules/pd/interfaces/master.py` |
| 품질 4묶음 | `erp/modules/qc/interfaces/master.py` |
| 연동 계정 seed | `erp/modules/sy/seed/s190_if_accounts_admin.py`, 매일 작업 일정 `sy/seed/s180_jobs.py` |

- `plant-erp` 브랜치 머리는 `604bc6e`로 이 worktree의 기준 커밋과 같고, `git diff plant-erp HEAD -- plant/erp plant/common plant/docs`에 차이가 없다. 곧 **ERP 세션이 이 worktree보다 더 진행한 것이 없다**(2026-12-09 확인). 4절 표(`병렬-구현-규칙.md`)도 같다. ERP가 더 진행하면 이 문서의 1~3절을 다시 확인한다.
- 확인 못 함: ERP 테스트 중 본문 견본은 `tests/hr/test_org_sync.py`의 `batch_kind` 단언만 읽었다. 묶음별 전체 본문 견본 JSON은 테스트에서 따로 뽑지 않았고, 아래 표는 행을 만드는 함수의 반환 딕셔너리를 그대로 옮긴 것이다.

## 1. 요청의 바깥 모양

### 1.1 주소와 헤더

| 항목 | ERP가 하는 것 | 근거 |
|---|---|---|
| 방법·주소 | `POST {연동계정.base_url}/if/v1/mes/master/{bundle}` | `ifm/interfaces/master.py`: `outbound("IF-MES-01", path=lambda p: f"/if/v1/mes/master/{p['bundle']}")`. 주소 조립은 `IfClient.request`가 `base_url.rstrip("/") + "/" + path.lstrip("/")` |
| 묶음 이름 | 본문의 `bundle` 값이 곧 주소의 `{bundle}`(소문자·하이픈) | 같은 곳 |
| `base_url` | seed 값 `http://127.0.0.1:8300`, 연동 계정 `erp-to-mes`, 허용 인터페이스 `IF-MES-01,IF-MES-02,IF-MES-08,IF-MES-09` | `sy/seed/s190_if_accounts_admin.py` |
| 헤더 | `X-IF-Account`(= `erp-to-mes`), `X-IF-Request-Id`(UUID, **송신 시도마다 새로 만든다**), `X-IF-Timestamp`(초, KST 기준 epoch), `X-IF-Signature`, `Content-Type: application/json; charset=utf-8` | `signing.sign_headers`, `client.py` |
| 서명 | HMAC-SHA256(서명 키, `타임스탬프 + "\n" + 요청ID + "\n" + 메서드 + "\n" + 정규 경로 + "\n" + 정규 쿼리 + "\n" + 본문 바이트`)의 16진 소문자(서명식 v2, 연동 계약 6절 "인증". 2026-12-11 반영). 서명 키 = HMAC-SHA256("IF-SIGN-v1", 인증키). 본문 바이트는 `json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")` 그대로 | `signing.py`, `client.py` |
| 시간 초과 | 10초 | `IfClient(timeout=10.0)` |
| 재시도 시 요청 ID | 새 UUID라서 "같은 요청 ID 재수신 거절"에 걸리지 않는다 | `client.request`가 `request_id=None`이면 `sign_headers`가 `uuid4()` |

### 1.2 본문의 최상위 구조

**한 요청 = 한 묶음 = 행 1개.** `enqueue_master`가 `{"bundle": 묶음, "rows": [행 하나]}`로 만들고 대기열 한 건이 요청 한 번이다(`ifm/interfaces/master.py`). 행 여러 개를 한 요청에 싣는 곳은 없다. 공정흐름유형·공정별검사항목만 행 안에 목록(`steps`, `items`)이 들어 있다.

최상위 키는 만든 곳에 따라 두 가지다.

| 만든 곳 | 최상위 | 해당 묶음 |
|---|---|---|
| `hr/org_sync.py`의 `_enqueue`, `_push_mes_cust` | `{"bundle", "batch_kind", "rows":[행]}` | `biz-units`, `depts`, `employees`, 그리고 외부직원의 소속업체로 쌓는 `customers` |
| `ifm/interfaces/master.py`의 `enqueue_master` | `{"bundle", "rows":[행]}` (**`batch_kind` 없음**) | 화면 저장으로 쌓는 `customers`, `items`, `warehouses`, 생산 5묶음, 품질 4묶음 |

- `batch_kind` 값은 **이름 글자** `"즉시"`, `"매일"`, `"전체"`다(코드값 아님).
- MES 7.8절은 본문을 `{batch_kind, rows}`로 적었다. 실제로는 `bundle`이 더 있고 `batch_kind`는 일부에만 있다. → 4절 1번.
- 같은 거래처가 두 길(화면 저장 / 외부직원 소속업체)로 가면 `batch_kind` 있는 건과 없는 건이 섞여 온다.

### 1.3 행에 공통으로 실리는 것

| 항목 | 형식 | 비고 |
|---|---|---|
| `changed_at` | 문자열 `"2026-12-09T10:20:30"` (원천 `updated_at.isoformat()`, 시간대 없음 KST, **초 단위**). 원천에 값이 없으면 `null` | `clock.now()`가 초로 자른다. 같은 초에 두 번 고친 행은 `changed_at`이 같다 → MES의 `changed_at ≤ erp_changed_at` 건너뛰기에 두 번째가 걸릴 수 있다(4절 7번) |
| `deleted` | 불리언 `true` (지운 행만, **있을 때만**) | 지운 행 본문은 `{키 칸들, "deleted": true, "changed_at": <지운 시각 isoformat>}`뿐이다. 나머지 칸은 없다. MES는 deleted 행에서 필수 칸 검사를 하면 안 된다 |
| 불리언 | JSON `true`/`false` (`bool(…)`) | |
| 날짜 | `"YYYY-MM-DD"` 문자열 (`date`를 `default=str`로 직렬화) | 대상: `join_date` 등(MES는 `contract_from`, `contract_to`만 받는다) |
| 소수 | `Decimal`은 **JSON 문자열**(`default=str`), 예 `"0.50000"` | 대상: `lower_limit`, `upper_limit`. 정수 칸(`day_capa_min`, `std_time_min`, `step_no`, `sort_no`, `unit_order`)은 JSON 숫자 |
| 코드값 | `{"code": "2003002", "name": "휴직"}` 또는 `null` | `cv()`/`_cv()` 함수. `code`는 소분류코드(대분류 4자리 + 순번 3자리)이고 MES seed(`sy/seed/s100_codes.py`)가 같은 값으로 넣어 둔다. 예외: `sec_grade`·`data_origin`은 정수(2절 `items`) |
| 지운 사원 | `deleted: true`인 `employees` 행은 `{emp_no, deleted, changed_at}` | `hr/org_sync.py` `push_emp` |

### 1.4 응답을 ERP가 읽는 방법 (`plant_common/integration/outbox.py` `_send`, `client.py`)

| 응답 | ERP 처리 |
|---|---|
| 2xx 아무거나 | **성공**으로 닫는다(상태 `성공`). 본문 `processed`·`skipped`·`held`·`errors[]`는 읽지 않는다. 본문이 JSON 객체이고 `warnings`가 비어 있지 않으면 `; `로 이어 연동 기록 경고에 남기고 결과를 `경고`로 기록한다. 본문이 JSON이 아니어도 2xx면 성공 |
| 4xx | 업무 거절: 간격 재시도 없이 바로 `실패`. 실패 사유는 `HTTP {status} {code} {message 또는 result}`(본문이 JSON 객체일 때 `code`, `message`, 없으면 `result`를 읽음), 아니면 `HTTP {status} {본문 앞 500자}` |
| 5xx, 시간 초과, 연결 오류 | 재시도. 간격 = 첫 간격(환경설정 `if_retry_first_min`, 기본 1분) × 2^(시도−1), 최대 횟수(`if_retry_max`, 기본 6) 도달 시 `실패` |
| 그 밖 | 3xx는 `resp.ok`가 아니고 5xx도 아니므로 4xx처럼 **바로 실패** (확인: `retryable`은 `status is None or status >= 500`) |

- 같은 `{묶음}:{코드}` 연동 키로 아직 `대기`인 옛 건은 새 건이 쌓일 때 `취소`된다. 그래서 MES는 같은 키의 최신 건만 받는 경우가 많다.
- 한 번 송신 실행 안의 순서: `ORDER`(`biz-units → depts → employees → customers → items → warehouses → codes → processes → routings → item-routings → workcenters → item-proc-wcs → boms → insp-items → proc-insp-items → defect-types → defect-causes`) 순위가 낮은 것이 먼저, 같으면 쌓은 순서. 한 번에 최대 200건(`dispatch_due(limit=200)`). 실행이 달라지면 순서가 어긋날 수 있으므로 MES의 행 단위 보류(7.8절)가 필요하다.
- 보낼 건 종류(`enqueue` 시점)는 저장 처리와 같은 트랜잭션이다. 송신 작업 `IF.OUTBOX.DISPATCH`는 1분 간격(`ifm/jobs/dispatch.py`).

## 2. 묶음 17개 대조

범례: 키 = ERP JSON 키 그대로. "MES 칸"은 `plant/mes/backend/mes/modules/md/models.py`의 클래스.칸. 모든 표의 `changed_at` → `erp_changed_at`, 요청 ID(`X-IF-Request-Id`) → `if_request_id`, `deleted: true` → 마스터는 `use_yn = 0`, 연결 행은 `erp_deleted = 1`(MES 7.8절)로 같다. 표 맨 위의 `bundle`, `batch_kind`는 저장하지 않는다.
**보냄 조건**은 ERP가 언제·무엇을 보내는지다(MES 받는 처리가 기대할 범위).

### 2.1 `biz-units` 사업단위 → `md_plant`

보냄 조건: `생산여부(is_factory)`가 켜진 사업단위. 이미 보낸 적이 있는 사업단위는 생산여부를 꺼도 계속 보낸다(`org_sync.push_biz_unit`). 연동 키 `biz-units:{사업단위코드}`.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `biz_unit_cd` | `"BU10"` | `md_plant.biz_unit_cd` | 그대로. 연동 키 |
| `biz_unit_name` | 문자열 | `md_plant.plant_name` | 이름 다름: `biz_unit_name` → `plant_name` |
| `use_yn` | `true`/`false` | `md_plant.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_plant.erp_changed_at` | 문자열 → datetime |

MES 칸(`plant_abbr`, `pop_use_yn`, `remark`)은 ERP가 보내지 않는다. 처음 받을 때 `plant_abbr` = 코드 앞 5자, `pop_use_yn` = 0(7.8절).

### 2.2 `depts` 부서 → `md_dept`

보냄 조건: 부서의 사업단위가 생산 사업단위이거나 이미 보낸 적이 있는 부서(`push_dept`). 부서의 사업단위가 비면 보내지 않는다. 연동 키 `depts:{부서코드}`. ERP는 이 묶음에 6개 키만 싣는다(부서 전체 행에서 골라낸다).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `dept_cd` | `"D630"` | `md_dept.dept_cd` | 그대로 |
| `dept_name` | 문자열 | `md_dept.dept_name` | 그대로 |
| `up_dept_cd` | 문자열 또는 `null` | `md_dept.up_dept_cd` | 그대로. 상위부서가 아직 없으면 저장하고 경고(7.8절) |
| `biz_unit_cd` | 문자열 또는 `null` | `md_dept.biz_unit_cd` | 그대로 (MES는 NOT NULL. 위 보냄 조건상 보통 값이 있다) |
| `use_yn` | 불리언 | `md_dept.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_dept.erp_changed_at` | 문자열 → datetime |

ERP가 부서 행에 더 갖고 있지만 MES 묶음에는 싣지 않는 것: `sort_order`, `head_emp_no`, `begin_date`, `end_date`. 부서 종료는 `use_yn`으로 간다. 지운 부서는 `deleted`를 보내지 않는다(ERP는 부서를 지우지 않고 종료한다).

### 2.3 `employees` 사원 → `md_worker`

보냄 조건(`push_emp`, `_mes_target_emp`): 생산 사업단위 소속 사원과 외부직원. 퇴직으로 바뀐 사원은 이미 보낸 적이 있을 때만(MES가 퇴직 처리). 입사 전 사원(부서·근무부서·재직구분 모두 비어 있음)은 보내지 않는다. 지운 사원은 보낸 적이 있을 때만 `deleted`. 연동 키 `employees:{사원번호}`. 휴대전화는 싣지 않는다. 사원 행을 보낼 때 `cust_seq`가 있으면 그 소속업체 거래처 행(`customers`)을 이어서 쌓는다.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `emp_no` | 문자열 | `md_worker.emp_no` | 그대로. 연동 키 |
| `emp_name` | 문자열 | `md_worker.worker_name` | 이름 다름 |
| `dept_cd` | 문자열 또는 `null` | `md_worker.dept_cd` | 그대로. **`null`이 올 수 있는데 MES 칸은 NOT NULL** (4절 6번) |
| `work_dept_cd` | 문자열 또는 `null` | `md_worker.work_dept_cd` | 위와 같음 |
| `job` | `{code, name}` 또는 `null` | `md_worker.job` | `.code`만 저장(2006) |
| `employ_type` | `{code, name}` 또는 `null` | `md_worker.employ_type` | `.code`(2002). 값이 `null`이면 MES NOT NULL과 충돌 |
| `emp_kind` | `{code, name}` 또는 `null` | `md_worker.emp_kind` | `.code`(2001). 위와 같음 |
| `cust_cd` | 문자열 또는 `null` | `md_worker.cust_seq` | `md_cust.cust_cd`로 `cust_seq`를 찾는다. 없으면 `cust_seq` NULL로 저장하고 경고(7.8절). 소속업체 거래처 행이 이 뒤에 오므로 보통 처음엔 없다 |
| `work_status` | `{code, name}` 또는 `null` | `md_worker.work_status` | `.code`(2003). 바뀌면 7.8절 퇴직·휴직 처리 |
| `biz_unit_cd` | 문자열 또는 `null` | `md_worker.plant_seq` | `md_plant.biz_unit_cd`로 `plant_seq`를 찾는다. 없으면 사원 행 보류(`기준정보 대기 사업단위 {코드}`) |
| `email` | 문자열 또는 `null` | `md_worker.email` | 그대로 |
| `contract_from` | `"YYYY-MM-DD"` 또는 `null` | `md_worker.contract_from` | 문자열 → date |
| `contract_to` | `"YYYY-MM-DD"` 또는 `null` | `md_worker.contract_to` | 문자열 → date |
| `changed_at` | ISO 문자열 | `md_worker.erp_changed_at` | |
| `deleted` | `true` (지운 사원만. 이때 행은 `emp_no`, `deleted`, `changed_at`만) | `md_worker`의 퇴직 취급이 아니라 `erp_deleted`가 맞는지 설계 확인 필요 | MES 7.8절에는 사원의 `deleted` 처리가 따로 없다(4절 8번) |

MES 칸(`pop_yn`, `remark`)은 처음 받을 때 `pop_yn` 기본값(직무가 제관·용접·조립·품질검사·NDE이거나 외부직원이면 1).

### 2.4 `customers` 거래처 → `md_cust`

보냄 조건(`is_mes_target_cust`): 거래처종류에 `외주처`가 있거나, 거래처분류가 `사내협력사`·`검사용역`이거나, 어느 사원의 소속업체로 쓰인 거래처. 보낸 곳 둘: 거래처 화면 저장(`FrmWDACust.save`, `batch_kind` 없음)과 사원 저장 때 소속업체(`org_sync._push_mes_cust`, `batch_kind` 있음). 연동 키 `customers:{거래처코드}`. 거래처 삭제는 보내지 않는다.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `cust_cd` | 문자열 | `md_cust.cust_cd` | 그대로. 연동 키 |
| `cust_name` | 문자열 | `md_cust.cust_name` | 그대로 |
| `biz_reg_no` | 문자열(ERP `Char(10)`, 하이픈 없음으로 보임) 또는 `null` | `md_cust.biz_reg_no` | 그대로. ERP 모델에서 헤드 칸은 필수지만 해외 거래처 등 빈 값 가능성은 확인 못 함 |
| `trade_status` | `{code, name}` 또는 `null` | `md_cust.trade_status` | `.code`(1104) |
| `cust_class` | `{code, name}` 또는 `null` | `md_cust.cust_class` | `.code`(1102) |
| `cust_kinds` | `[{code, name}, …]` (코드 정렬) | `md_cust.cust_kinds` | `code`들을 쉼표로 이어 `Str(50)`에 저장(예 `1101002,1101003`). 배열이다. 쉼표 문자열이 아님 |
| `changed_at` | ISO 문자열 | `md_cust.erp_changed_at` | |

### 2.5 `items` 품목 → `md_item`

보냄 조건: 품목 생성·수정·상태 변경(`da/services.py` `enqueue_item`, `set_item_status`). 품목상태(중지 포함)·등급 상관없이 모두 보낸다. 연동 키 `items:{품번}`. 연동 대기열의 `sec_grade`(자료 등급)에도 같은 등급이 들어간다. 지운 품목은 보내지 않는다.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `item_no` | 문자열 | `md_item.item_no` | 그대로. 연동 키 |
| `item_name` | 문자열 | `md_item.item_name` | 그대로 |
| `spec` | 문자열 또는 `null` | `md_item.spec` | 그대로. MES NOT NULL → `null`이면 빈 문자열 (ERP `spec`은 NULL 허용) |
| `asset_name` | 문자열 또는 `null` | `md_item.asset_name` | 그대로(품목자산분류 **이름**). 위와 같이 `null` 가능성 |
| `class_s` | `{"cd": 품목소분류코드, "name": 품목소분류명}` 또는 `null` | `md_item.item_class_name` | `.name`만 저장. **`cd`는 받을 칸이 없다.** (`{code,name}`이 아니라 `{cd,name}`인 것에 주의) |
| `base_unit_cd` | 문자열 또는 `null` | `md_item.base_unit_cd` | 그대로 |
| *(없음)* | — | `md_item.base_unit_name` | **ERP가 보내지 않는다.** 4절 3번 |
| `proc_type` | `{code, name}` 또는 `null` | `md_item.proc_type` | `.code`(1107) |
| `is_lot` | 불리언 | `md_item.is_lot` | 그대로 |
| `material` | 문자열 또는 `null` | `md_item.material` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `drawing_no` | 문자열 또는 `null` | `md_item.drawing_no` | 그대로. 바뀌면 경고(7.8절) |
| `drawing_url` | 문자열 또는 `null` | `md_item.drawing_url` | 그대로 |
| `item_status` | `{code, name}` 또는 `null` | `md_item.item_status` | `.code`(1105) |
| `pjt_no` | 문자열 또는 `null` | `md_item.erp_pjt_no` | 이름 다름 |
| `pjt_item_kind` | `{code, name}` 또는 `null` | `md_item.pjt_item_kind` | `.code`(1114) |
| `unit_order` | 정수 또는 `null` | `md_item.unit_order` | 그대로 |
| `sec_grade` | **정수 1~4** (1 공개, 2 사내, 3 대외비, 4 통제기술. 기본 2) | `md_item.sec_grade` | **MES 칸은 1511 코드**(`1511001`~`1511004`). 정수 n → `"1511" + f"{n:03d}"`. 4절 2번 |
| `data_origin` | **정수 1~3** (1 자사, 2 발주처 제공, 3 라이선서 제공. 기본 1) | `md_item.data_origin` | **MES 칸은 1512 코드**. 정수 n → `"1512" + f"{n:03d}"` |
| `changed_at` | ISO 문자열 | `md_item.erp_changed_at` | |

MES 칸(`item_abbr`)은 처음 받을 때 기본값. ERP `da/services.py`의 `SEC_GRADES`, `DATA_ORIGINS`가 정수 값의 근거이며 MES 1511 seed의 순서(공개, 사내, 대외비, 통제기술)와 같으므로 변환은 순번 그대로다.

### 2.6 `warehouses` 창고 → `md_wh`

보냄 조건: 창고의 사업단위가 생산 사업단위(`is_mes_target_wh`). 창고 화면 저장 때 저장된 행마다. 연동 키 `warehouses:{창고코드}`. 창고 삭제는 보내지 않는다(ERP는 `use_yn`으로 닫는다).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `wh_cd` | 문자열 | `md_wh.wh_cd` | 그대로 |
| `wh_name` | 문자열 | `md_wh.wh_name` | 그대로 |
| `biz_unit_cd` | 문자열 또는 `null` | `md_wh.plant_seq` | `md_plant`에서 `plant_seq` 찾기. 없으면 그 행 보류(`기준정보 대기 사업단위 {코드}`) |
| `wh_type` | `{code, name}` 또는 `null` | `md_wh.wh_type` | `.code`(1111) |
| `cust_cd` | 문자열 또는 `null` | `md_wh.os_cust_seq` | `md_cust.cust_cd`로 찾기(외주처 창고). 없으면 NULL로 저장하고 경고 또는 보류 중 하나 선택(7.8절에 부모 없음 규정 없음, 4절 9번) |
| `use_yn` | 불리언 | `md_wh.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_wh.erp_changed_at` | |

### 2.7 `codes` 코드 → `sy_code_major`, `sy_code`

**ERP는 보내지 않는다.** `enqueue_master(…, "codes", …)`를 부르는 곳이 ERP 코드 전체에 없다(`grep` 확인). `ORDER`에 이름만 있다. → 3절 1번.

### 2.8 `processes` 공정 → `md_proc`

보냄 조건: 공정 화면 저장(`FrmWPDProc`)과 매일 `enqueue_all`(작업 함수는 아직 없음). 연동 키 `processes:{공정코드}`. 지운 공정은 보낸 적이 있을 때만 `deleted`(행 `{proc_cd, deleted, changed_at}`).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `proc_cd` | `"P50"` | `md_proc.proc_cd` | 그대로 |
| `proc_name` | 문자열 | `md_proc.proc_name` | 그대로 |
| `proc_abbr` | 문자열 또는 `null` | `md_proc.proc_abbr` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `is_proc_insp` | 불리언 | `md_proc.is_proc_insp` | 그대로 |
| `is_last_default` | 불리언 | `md_proc.is_last_default` | 그대로 |
| `sort_no` | 정수 또는 `null` | `md_proc.sort_no` | 그대로(`null` → 0) |
| `remark` | 문자열 또는 `null` | `md_proc.remark` | 그대로(`null` → 빈 문자열). 설계서의 "공정설명" |
| `use_yn` | 불리언 | `md_proc.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_proc.erp_changed_at` | |

### 2.9 `routings` 공정흐름유형(차수) → `md_routing`, `md_routing_step`

보냄 조건: 공정흐름 화면 저장·차수등록(`FrmWPDRouting`). 연동 키 `routings:{유형코드}-{차수}`(하이픈. MES 보류 키는 공백, 7.8절). 행 하나 = 유형·차수 하나와 순서 목록 전부. 지운 차수는 보낸 적이 있을 때만 `deleted`(행 `{routing_cd, routing_rev, deleted, changed_at}`, `steps` 없음).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `routing_cd` | `"CWELD"` | `md_routing.routing_cd` | 그대로 |
| `routing_name` | 문자열 | `md_routing.routing_name` | 그대로 |
| `routing_rev` | `"01"` | `md_routing.routing_rev` | 그대로 |
| `rev_name` | 문자열 또는 `null` | `md_routing.rev_name` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `use_yn` | 불리언 | `md_routing.use_yn` | 그대로 |
| `steps[]` | 배열(순서 오름차순) | `md_routing_step` | 행마다 아래. 받은 목록에 없는 순서는 `erp_deleted = 1` |
| `steps[].step_no` | 정수 10·20… | `md_routing_step.step_no` | 그대로 |
| `steps[].proc_cd` | 문자열 또는 `null` | `md_routing_step.proc_seq` | `md_proc.proc_cd`로 `proc_seq`. 하나라도 없으면 그 행 보류(`기준정보 대기 공정 {코드}`) |
| `steps[].is_last` | 불리언 | `md_routing_step.is_last` | 그대로 |
| `steps[].remark` | 문자열 또는 `null` | `md_routing_step.remark` | 그대로 |
| `changed_at` | ISO 문자열 | `md_routing.erp_changed_at` | 유형·차수 행의 `updated_at`뿐이다. 순서 줄만 바뀐 때 올라가는지 확인 못 함(4절 7번) |

`md_routing_step.routing_seq`는 `md_routing`의 `routing_seq`다.

### 2.10 `item-routings` 품목별공정흐름유형 → `md_item_routing`

연동 키 `item-routings:{품번}:{유형코드}-{차수}`. 지운 행은 보낸 적이 있을 때만 `deleted`(행 `{item_no, routing_cd, routing_rev, deleted, changed_at}`). 화면 `FrmWPDItemRouting` 저장과 `pd/services.py`의 붙이기 처리 때(`enqueue_item_routing`).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `item_no` | 문자열 | `md_item_routing.item_seq` | `md_item.item_no`로 찾기. 없으면 행 보류 |
| `routing_cd` | 문자열 | `md_item_routing.routing_seq` | `(routing_cd, routing_rev)`로 `md_routing` 찾기. 없으면 보류 |
| `routing_rev` | 문자열 | (위와 같이 `routing_seq`를 찾는 데) | |
| `is_default` | 불리언 | `md_item_routing.is_default` | 그대로(품목당 하나) |
| `changed_at` | ISO 문자열 | `md_item_routing.erp_changed_at` | |

### 2.11 `workcenters` 워크센터 → `md_workcenter`

연동 키 `workcenters:{워크센터코드}`. 지운 것은 보낸 적이 있을 때만 `deleted`(행 `{wc_cd, deleted, changed_at}`). 화면 `FrmWPDWorkcenter` 저장.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `wc_cd` | `"WC150"` | `md_workcenter.wc_cd` | 그대로 |
| `wc_name` | 문자열 | `md_workcenter.wc_name` | 그대로 |
| `wc_kind` | `{code, name}` 또는 `null` | `md_workcenter.wc_kind` | `.code`(6010) |
| `biz_unit_cd` | 문자열 또는 `null` | `md_workcenter.plant_seq` | `md_plant`에서 찾기. 없으면 행 보류 |
| `prod_dept_cd` | 문자열 또는 `null` | `md_workcenter.prod_dept_cd` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `os_cust_cd` | 문자열 또는 `null` | `md_workcenter.os_cust_seq` | `md_cust.cust_cd`로 찾기. 없으면 NULL(`사내외주`가 아니면 원래 NULL) |
| `field_wh_cd` | 문자열 또는 `null` | `md_workcenter.field_wh_seq` | `md_wh.wh_cd`로 찾기. 없으면 NULL |
| `day_capa_min` | 정수 또는 `null` | `md_workcenter.day_capa_min` | 그대로(`null` → 0) |
| `use_yn` | 불리언 | `md_workcenter.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_workcenter.erp_changed_at` | |

### 2.12 `item-proc-wcs` 제품별공정별워크센터 → `md_item_proc_wc`

연동 키 `item-proc-wcs:{품번}:{유형코드}-{차수}:{순서}:{워크센터코드}`. 줄 하나가 한 행. 지운 줄은 보낸 적이 있을 때만 `deleted`(행 `{item_no, routing_cd, routing_rev, step_no, wc_cd, deleted, changed_at}`). 화면 `FrmWPDItemProcWc` 저장은 바뀐 순서의 모든 줄을 다시 보낸다.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `item_no` | 문자열 | `md_item_proc_wc.item_seq` | `md_item`에서 찾기. 없으면 보류 |
| `routing_cd` | 문자열 | `md_item_proc_wc.routing_seq` | `(routing_cd, routing_rev)`로 `md_routing` 찾기. 없으면 보류 |
| `routing_rev` | 문자열 | (위와 같음) | |
| `step_no` | 정수 | `md_item_proc_wc.step_no` | 그대로 |
| `wc_cd` | 문자열 | `md_item_proc_wc.wc_seq` | `md_workcenter`에서 찾기. 없으면 보류 |
| `is_default` | 불리언 | `md_item_proc_wc.is_default` | 그대로(공정마다 하나) |
| `proc_item_name` | 문자열 또는 `null` | `md_item_proc_wc.proc_item_name` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `proc_item_no` | 문자열 또는 `null` | `md_item_proc_wc.proc_item_no` | 그대로. 위와 같음 |
| `std_time_min` | 정수 또는 `null` | `md_item_proc_wc.std_time_min` | 그대로(`null` → 0) |
| `changed_at` | ISO 문자열 | `md_item_proc_wc.erp_changed_at` | |

### 2.13 `boms` BOM → `md_bom`

**ERP는 보내지 않는다.** `enqueue_master(…, "boms", …)` 부르는 곳이 없다. `erp/modules/pd/models.py:161`에 BOM 테이블(`parent_item_seq`, `bom_rev`, `serl`)은 있으나 송신 코드는 없다. → 3절 2번.

### 2.14 `insp-items` 검사항목 → `md_insp_item`

연동 키 `insp-items:{검사항목코드}`. 지운 것은 보낸 적이 있을 때만 `deleted`(행 `{insp_item_cd, deleted, changed_at}`). 화면 `FrmWQCInspItem` 저장.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `insp_item_cd` | 문자열 | `md_insp_item.insp_item_cd` | 그대로 |
| `insp_item_name` | 문자열 | `md_insp_item.insp_item_name` | 그대로 |
| `is_incoming` | 불리언 | `md_insp_item.is_incoming` | 그대로 |
| `is_process` | 불리언 | `md_insp_item.is_process` | 그대로 |
| `is_final` | 불리언 | `md_insp_item.is_final` | 그대로 |
| `method` | 문자열 또는 `null` | `md_insp_item.method` | 그대로. MES NOT NULL → `null`이면 빈 문자열 |
| `judge_kind` | `"P"`/`"N"` 또는 `null` | `md_insp_item.judge_kind` | 그대로. MES NOT NULL → `null` 가능성 확인 필요(ERP `judge_kind`는 NULL 허용) |
| `std_value` | 문자열 또는 `null` | `md_insp_item.std_value` | 그대로(`null` → 빈 문자열) |
| `lower_limit` | 소수 **문자열** 또는 `null` | `md_insp_item.lower_limit` | 문자열 → Decimal |
| `upper_limit` | 소수 **문자열** 또는 `null` | `md_insp_item.upper_limit` | 문자열 → Decimal |
| `unit_name` | 문자열 또는 `null` | `md_insp_item.unit_name` | 그대로(`null` → 빈 문자열) |
| `use_yn` | 불리언 | `md_insp_item.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_insp_item.erp_changed_at` | |

### 2.15 `proc-insp-items` 공정별검사항목 → `md_proc_insp_item`

연동 키 `proc-insp-items:{공정코드}`. 행 하나 = 공정 하나와 검사항목 목록 전부(목록이 비어도 보낸다 → 그 공정의 검사항목을 모두 지운다). `deleted`는 보내지 않는다(공정을 지울 때 이 묶음의 삭제는 ERP에 없음). `FrmWQCProcInspItem` 저장.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `proc_cd` | 문자열 | `md_proc_insp_item.proc_seq` | `md_proc`에서 찾기. 없으면 보류 |
| `items[]` | 배열(`sort_no`, `insp_item_seq`, `insp_party` 순) | `md_proc_insp_item` | 행마다 아래. 받은 목록에 없는 (검사항목, 검사주체)는 `erp_deleted = 1` |
| `items[].sort_no` | 정수 또는 `null` | `md_proc_insp_item.sort_no` | 그대로(`null` → 0) |
| `items[].insp_item_cd` | 문자열 또는 `null` | `md_proc_insp_item.insp_item_seq` | `md_insp_item`에서 찾기. 없으면 보류(`기준정보 대기 검사항목 {코드}`) |
| `items[].insp_party` | `{code, name}` 또는 `null` | `md_proc_insp_item.insp_party` | `.code`(6032). **키의 일부** |
| `items[].witness_kind` | `{code, name}` 또는 `null` | `md_proc_insp_item.witness_kind` | `.code`(6033) |
| `items[].is_required` | 불리언 | `md_proc_insp_item.is_required` | 그대로 |
| `items[].remark` | 문자열 또는 `null` | `md_proc_insp_item.remark` | 그대로 |
| `changed_at` | ISO 문자열 | `md_proc_insp_item.erp_changed_at` | 줄들의 `updated_at` 중 최대(없으면 공정의 `updated_at`) |

### 2.16 `defect-types` 불량유형 → `md_defect_type`

연동 키 `defect-types:{불량유형코드}`. 지운 것은 보낸 적이 있을 때만 `deleted`(행 `{defect_type_cd, deleted, changed_at}`). `FrmWQCInspItem` 저장 때 같이 쌓는다.

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `defect_type_cd` | 문자열 | `md_defect_type.defect_type_cd` | 그대로 |
| `defect_type_name` | 문자열 | `md_defect_type.defect_type_name` | 그대로 |
| `insp_item_cd` | 문자열 또는 `null` | `md_defect_type.insp_item_seq` | `md_insp_item`에서 찾기. 없으면 NULL로 저장하고 경고(7.8절) |
| `use_yn` | 불리언 | `md_defect_type.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_defect_type.erp_changed_at` | |

### 2.17 `defect-causes` 불량원인 → `md_defect_cause`

연동 키 `defect-causes:{불량원인코드}`. 지운 것은 보낸 적이 있을 때만 `deleted`(행 `{defect_cause_cd, deleted, changed_at}`).

| ERP JSON 키 | 형식·예 | MES 테이블.칸 | 변환 |
|---|---|---|---|
| `defect_cause_cd` | 문자열 | `md_defect_cause.defect_cause_cd` | 그대로 |
| `defect_cause_name` | 문자열 | `md_defect_cause.defect_cause_name` | 그대로 |
| `use_yn` | 불리언 | `md_defect_cause.use_yn` | 그대로 |
| `changed_at` | ISO 문자열 | `md_defect_cause.erp_changed_at` | |

### 2.18 받을 칸 없는 ERP 키, ERP가 안 보내는 MES 칸 요약

| 구분 | 내용 |
|---|---|
| ERP가 보내는데 MES에 받을 칸이 없는 키 | `items.class_s.cd` (품목소분류 코드. 이름만 `item_class_name`). `bundle`, `batch_kind`(저장할 칸 아님, 처리에 쓸 수는 있다). 나머지 ERP 키는 모두 대응 칸이 있다 |
| MES 설계서 9.2절이 받는다고 했는데 ERP가 안 보내는 것 | ① `items`의 기준단위 **이름**(`md_item.base_unit_name`) ② `codes` 묶음 전부 ③ `boms` 묶음 전부(`md_bom`) ④ `depts`·`employees` 등은 대응 키가 모두 있다 |
| 그 밖의 어긋남 | 등급·출처 정수/코드, `batch_kind` 유무, 지운 행 본문 → 1절, 4절 |

## 3. 아직 없는 묶음과 이름이 다른 것

### 3.1 ERP가 구현한 묶음 (15개)

`biz-units`, `depts`, `employees`, `customers`, `items`, `warehouses`, `processes`, `routings`, `item-routings`, `workcenters`, `item-proc-wcs`, `insp-items`, `proc-insp-items`, `defect-types`, `defect-causes`.

### 3.2 구현이 없는 묶음 (2개)

| 묶음 | ERP 상태 | MES가 할 일 (의견) |
|---|---|---|
| `codes` 코드 | 송신 코드 없음. ERP 설계서(01 9.4절)에는 있다. `ORDER` 목록에 이름만 있다 | MES 설계서의 이름(`codes`)과 7.8절의 행 모양(`sy_code_major`, `sy_code`) 그대로 받는 처리를 만든다. 보내는 쪽 코드가 없으므로 본문 모양은 MES가 정한다. 권하는 모양: 행 하나 = 대분류 하나와 그 소분류 목록 전부 — `{major_cd, major_name, minors:[{code, name, sort_order, use_yn}], changed_at}`. 이 모양을 4절 표에 올린다. 지금은 MES seed(`s100_codes.py`)가 ERP 값을 같은 코드값으로 넣어 둔다. 받는 처리가 없어도 시연은 돌아가지만, ERP가 소분류를 추가해 보내는 일은 아직 없다 |
| `boms` BOM | 송신 코드 없음(주소 이름은 `ORDER`에 있다) | 설계서 이름 `boms`로 받는 처리를 만든다. 권하는 행 모양: 설계서 7.8·6.6절의 연동 키(모품번 + BOM차수 + 순번)와 칸을 따라 `{parent_item_no, bom_rev, serl, child_item_no, unit_cd, qty_numer, qty_denom, valid_from, valid_to, remark, deleted?, changed_at}`(ERP 04 9.1절의 항목 글자를 영문 칸 이름으로 옮긴 것). ERP가 보내기 시작하면 ERP 코드의 이름을 따라 고친다 |

추가: **매일 작업 `IF-MES-01.DAILY`와 [전체재전송]의 처리 함수는 ERP에 아직 없다**(`pd/interfaces/master.py`, `hr/jobs/org_sync.py` 머리말). 지금은 ERP 화면에서 저장해야만 송신 대기열에 쌓인다. ERP seed 데이터(거래처·품목·창고·공정 등)는 대기열에 쌓지 않았다(`da/seed/s510_cust.py` 등). 그러므로 MES는 ERP가 `DAILY`를 만들 때까지 시연 데이터를 자기 seed로 넣어야 한다.

### 3.3 주소의 묶음 이름이 MES 9.3절의 17개와 다른 것

**없다.** ERP의 `ORDER` 17개 이름은 MES 9.3절의 17개와 글자까지 같다(`biz-units`, `depts`, `employees`, `customers`, `items`, `warehouses`, `codes`, `processes`, `routings`, `item-routings`, `workcenters`, `item-proc-wcs`, `boms`, `insp-items`, `proc-insp-items`, `defect-types`, `defect-causes`). 다른 것은 주소가 아니라 본문 모양이다.

## 4. `plant/mes/연동-요청.md`에 올릴 어긋남 후보

현재 `plant/mes/연동-요청.md`는 없다. 아래 표를 그대로 새 파일로 쓰면 된다. "권하는 쪽"은 어느 쪽을 고칠지다.

| # | 인터페이스 | 어느 문서 어느 절 | 무엇이 어긋나는지 | 권하는 쪽 |
|---|---|---|---|---|
| 1 | IF-MES-01 | MES 01 7.8절 "본문" ↔ ERP `ifm/interfaces/master.py` `enqueue_master`, `hr/org_sync.py` `_enqueue` | 설계서는 `{batch_kind, rows}`. ERP 실제는 `{bundle, rows}`이고 `batch_kind`는 사업단위·부서·사원(과 외부직원 소속업체 거래처)에만 있다. 거래처(화면 저장)·품목·창고·생산·품질 묶음에는 없다 | **MES를 고친다**: `batch_kind`는 선택(없으면 `즉시`로 보고 `bundle`은 무시, 주소가 우선). 설계서 7.8절의 본문 줄에 `bundle`과 `batch_kind` 선택을 적는다 |
| 2 | IF-MES-01 | MES 01 6.6절 `md_item.sec_grade`·`data_origin`(코드 1511·1512) ↔ ERP `da/services.py` `mes_item_row` | ERP는 `sec_grade`를 정수 1~4, `data_origin`을 정수 1~3으로 보낸다. 다른 코드값은 `{code, name}`인데 이 둘만 정수다. MES 칸은 코드(`1511nnn`) | **MES가 변환한다**(`"1511"+3자리`). 또는 ERP가 `{code,name}`으로 통일. 계약 3절은 등급·출처의 값 모양을 정하지 않았다. 계약 3절에 "등급·출처는 정수 순번(수준)으로 싣는다"를 적는 것이 가장 단순 |
| 3 | IF-MES-01 | MES 01 6.6절 `md_item.base_unit_name`(NOT NULL), 9.2절 "기준단위" ↔ ERP `mes_item_row` | ERP 본문에 `base_unit_cd`만 있고 단위 이름이 없다(ERP 단위는 IF-MES-01 묶음이 아니다, `FrmWDAUnit.py`). MES 칸은 NOT NULL | **ERP가 `base_unit_name`을 더한다**(추가는 계약상 괜찮음. `unit.unit_name` 한 줄). 안 되면 MES가 `base_unit_name`을 `base_unit_cd`로 채우거나 NULL 허용 |
| 4 | IF-MES-01 | MES 01 9.2·7.8절 `코드` 묶음 ↔ ERP | ERP에 `codes` 송신 코드가 없다(`ORDER`에 이름만) | MES는 설계서대로 받는 처리를 만들고 3.2절의 권하는 모양을 요청으로 올린다. **ERP가 만든다** |
| 5 | IF-MES-01 | MES 01 9.2절 `BOM` ↔ ERP | ERP에 `boms` 송신 코드가 없다. BOM 테이블은 있다 | 위와 같음. **ERP가 만든다**. 행 모양을 계약에 맞춰 3.2절처럼 정한다 |
| 6 | IF-MES-01 | MES 01 6.6절 `md_worker`·`md_item`·`md_proc` 등 NOT NULL 칸 ↔ ERP 행의 `null` | ERP는 필수가 아닌 칸을 `null`로 보낸다: `employees.dept_cd`·`work_dept_cd`·`employ_type`·`emp_kind`·`work_status`, `items.spec`·`material`·`asset_name`, `processes.proc_abbr`, `routings.rev_name`, `workcenters.prod_dept_cd`, `item-proc-wcs.proc_item_name`·`proc_item_no`, `insp-items.method`·`judge_kind`·`unit_name` 등. MES는 이 칸이 NOT NULL | **MES를 고친다**: 문자열 칸은 `null`을 빈 문자열로 저장하고, 코드 칸(`employ_type`, `emp_kind`, `work_status`)은 NULL 허용으로 바꾸거나 필수 위반 행을 `errors[]`에 넣는다. 설계서 6.6절에 적는다 |
| 7 | IF-MES-01 | MES 01 7.8절 "순서"(`changed_at ≤ erp_changed_at`이면 건너뜀) ↔ ERP `changed_at` | ERP `changed_at`은 **초 단위**다(`clock.now()`가 초로 자른다). 같은 초에 두 번 저장하면 둘째가 건너뛰어질 수 있다. `routings` 행의 `changed_at`은 유형·차수 행의 `updated_at`뿐이어서 순서 줄만 바뀌면 올라가는지 확인 못 함(`proc-insp-items`는 줄들의 최댓값을 쓴다) | **MES**: 건너뛰기는 `<`(엄밀히 작을 때)로 하고 같을 때는 덮어쓴다(같은 값이면 부작용 없음)로 바꾼다. `routings`는 **ERP가 확인**(`pd/interfaces/master.py` `routing_row`의 `changed_at`을 순서 줄의 최대 `updated_at`과 합치는지) |
| 8 | IF-MES-01 | MES 01 7.8절 "삭제"·사원 ↔ ERP `hr/org_sync.py` `push_emp(deleted=True)` | ERP는 지운 사원을 `{emp_no, deleted:true, changed_at}`만으로 보낸다. 7.8절 "삭제" 줄은 마스터 `use_yn = 0`, 연결 행 `erp_deleted = 1`이라 했는데 `md_worker`는 `use_yn`이 없다 | **MES**: 사원 `deleted`는 `erp_deleted = 1` + 재직구분 퇴직과 같은 처리(계정 중지, PIN 잠금, POP 세션 종료)로 정한다고 7.8절에 적는다 |
| 9 | IF-MES-01 | MES 01 7.8절 "부모 없음" 표 ↔ ERP | 창고(`cust_cd` 외주 거래처)·워크센터(`os_cust_cd`, `field_wh_cd`)는 부모 열이 표에 없다. ERP는 창고를 거래처 뒤에 보내지만 단일 실행에서 순서가 보장되지 않는다 | **MES**: 이 외래 코드가 없으면 NULL로 저장하고 경고(보류하면 사내 현장창고 등 무관한 행까지 막힌다). 설계서 7.8절 표에 한 줄 |
| 10 | IF-MES-01 | MES 01 7.8절 "응답" ↔ ERP `outbox.py` `_send` | MES 설계는 형식이 틀린 행을 `errors[]`에 넣고 **200**으로 답한다. ERP는 2xx면 `errors[]`를 읽지 않고 성공으로 닫는다. 한 행이 틀려도 ERP 대기열은 성공이 되어 재전송 대상이 아니다(MES 화면 01-34 수신현황만 알려 준다). 요청은 행 1개라서 `errors[]`가 있으면 사실상 그 요청의 실패다 | **MES**: 행 1개 요청에서 형식 오류는 **422**로 답한다(ERP가 `실패`로 남긴다). 또는 ERP가 `errors[]`를 보게 한다(공용 변경이므로 ERP 세션이 맡는 것 — `병렬-구현-규칙.md` 2절 4번). 일단 MES는 422를 권한다. 보류(`held`)는 200이 맞다 |
| 11 | IF-MES-01 | MES 01 9.2절 "품목소분류" ↔ ERP `mes_item_row` | ERP는 `class_s`를 `{"cd","name"}` 객체로 싣는다. 다른 코드값은 `{"code","name"}`이다. 키 이름이 다르다 | 받는 쪽이 `class_s.name`을 읽으면 된다. 어긋남이라기보다 주의. 계약 문서에 적을 필요는 없고 MES 설계서 9.2절에 키 이름만 적는다 |
| 12 | IF-MES-01 | ERP `IF-MES-01.DAILY`, [전체재전송] ↔ MES 01 4.2·4.8절 | ERP의 `IF-MES-01.DAILY` 처리 함수가 없고 seed 데이터도 대기열에 쌓지 않았다. MES 4.2절은 매일 02:20 송신과 전체재전송을 전제한다 | **ERP가 만든다**(ERP 세션이 이미 알고 있음: `pd/interfaces/master.py` 머리말). MES는 그때까지 자기 seed와 서명한 가짜 요청으로 시험 |

## 5. MES 받는 처리를 만들 때 바로 쓸 메모

- 주소 하나에 묶음 하나, 본문 `rows` 길이는 1(이지만 `rows`는 배열로 받는다. 설계서 9.2절이 목록 단위 묶음을 말하고, DAILY가 같은 요청에 여러 행을 싣도록 바뀔 수 있다).
- 7.8절의 "보류 키의 모양"(`기준정보 대기 {묶음} {키}`)에서 `{묶음}`은 1532 소분류 이름(한글)이고 ERP의 `bundle`(영문 하이픈)과 다르다. 영문 → 한글 대응: `biz-units 사업단위`, `depts 부서`, `employees 사원`, `customers 거래처`, `items 품목`, `warehouses 창고`, `codes 코드`, `processes 공정`, `routings 공정흐름유형`, `item-routings 품목별공정흐름유형`, `workcenters 워크센터`, `item-proc-wcs 제품별공정별워크센터`, `boms BOM`, `insp-items 검사항목`, `proc-insp-items 공정별검사항목`, `defect-types 불량유형`, `defect-causes 불량원인`.
- 연동 키 → 보류 키: ERP의 연동 키는 `{bundle}:{코드}`(예: `routings:CWELD-01`)이지만 MES 보류 키는 `{유형코드} {차수}`(공백)다. ERP 연동 키는 MES가 읽을 필요가 없다(MES가 본문의 칸으로 키를 만든다).
- 서명 검증(`plant_common/integration/inbound.py`의 `@if_endpoint`)은 공용이 이미 처리한다. 이 문서는 본문만 다룬다.
- 시험할 때는 `plant_common.integration.signing.sign_headers`로 서명한 요청을 직접 만들어 넣는다(`병렬-구현-규칙.md` 4절).
