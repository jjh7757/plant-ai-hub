# AI 계층 — 통제와 증거

발전 기자재 제조사(가상 회사 **(가칭) 발전기자재 주식회사**)의 ERP·PMS·MES·그룹웨어 옆에, AI 에이전트를 **안전하게 들이는 통제 계층**(AI 허브)을 만들었다.
이 문서는 통제 하나하나에 대해 세 가지를 잇는다.

- **강제하는 곳**: 에이전트가 지키길 기대하지 않고 허브·시스템 코드가 강제한다. 어디서 강제하는지 적는다.
- **시험**: 그 통제가 깨지면 실패하는 자동 시험 이름(`plant/hub/backend/tests/` 등).
- **실측**: 실제로 띄워 돌려 본 기록(`plant/docs/실연동-점검.md` 절 번호, 각 README의 실측 표).

설계 근거는 `docs/설계/50-AI/`(00 개요, 01 허브와 게이트웨이, 02 읽기 경로와 에이전트, 03 인프라와 백업, 04 사내 모델)에 있다.
**실측하지 않고 설계로만 있는 것은 5절에 따로 적었다.**

## 1. 구성

```mermaid
flowchart LR
  subgraph U["사용자·VDI 구역"]
    PC["직원 PC / VDI"]
  end
  subgraph B["업무 서버 구역"]
    ERP["ERP 8100"]; PMS["PMS 8200"]; MES["MES 8300"]; GW["그룹웨어 8400"]
    SQL[("SQL Server<br/>백업 대기 볼륨")]
    RELAY["사내 메일 중계"]
  end
  subgraph H["AI 허브 구역"]
    HUB["AI 허브 8500<br/>게이트웨이·승인 게이트·감사"]
    EXEC["승인 실행기<br/>(별도 프로세스)"]
    AG["에이전트<br/>아침 점검 9510 · 헬프데스크 9520"]
  end
  subgraph L["사내 추론 구역"]
    LLM["llama-server / vLLM 8600<br/>반입 심사 통과 모델만"]
  end
  subgraph K["백업·운영 구역"]
    BK["백업 서버<br/>복구 시험 인스턴스·앵커 보관"]
    COL["운영 수집기"]
  end
  subgraph A["AWS 서울 (Terraform, GitHub Actions OIDC로 배포·실측)"]
    BR["Bedrock<br/>리전 내 추론·무보존"]
  end
  PC -->|HTTPS| ERP & PMS & MES & GW
  PC -->|HTTPS| HUB
  AG <-->|허브 토큰만| HUB
  HUB -->|"IF-AI 읽기(hub-to-*)"| ERP & PMS & MES & GW
  EXEC -->|"IF-AI 실행(hubx-to-*), 승인 뒤"| PMS
  HUB -->|"대외비 자사까지"| LLM
  HUB -->|"사내·공개만, 가명"| BR
  ERP & PMS & MES & GW & HUB --> RELAY
  BK -->|"가져오기(읽기 전용)"| SQL
  BK -->|"IF-AI-21·23 백업 결과·앵커"| HUB
  COL -->|IF-AI-22 운영 경보| HUB
```

- 길은 "에이전트 → 허브 → 네 시스템"과 "허브 → 모델" 둘뿐이다. 에이전트는 네 시스템·모델·DB에 직접 닿지 않는다.
- 쓰기(계정 잠금 해제 등)는 직원 요청 + IT-OPS 승인 뒤에 **실행 키를 가진 별도 프로세스**만 한다.
- 백업 구역은 업무 서버·허브에서 들어올 길이 없다. 백업 서버가 가져가기만 한다.

## 2. 통제와 증거

### 2.1 에이전트 → 허브: 에이전트는 아무것도 직접 만지지 않는다

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 설치 때 동의한 도구만 목록에 보이고 불린다(그 밖은 403) | `hub/modules/ag/services.py`, `tl/tools.py` | `test_tools_list_is_install_scope_and_not_granted_403`, `test_registered_but_not_installed_gets_nothing`, `test_install_only_subset_of_requested` | 실연동 4.9 |
| 에이전트 정지·폐기·버전 변경은 즉시 토큰과 호출을 끊는다 | `ag/services.py` | `test_suspend_blocks_token_and_calls`, `test_version_change_needs_reconsent_and_kills_tokens`, `test_retire_kills_everything`, `test_token_expires_after_15_minutes` | — |
| 에이전트가 받는 값 = 모델에 보내도 되는 값(통제기술·발주처 제공은 건수만, 대외비는 메타데이터만, 사람은 가명 토큰) | `tl/route.py` `Shaper` | `test_route_table`, `test_shaper_items`, `test_alias_is_per_scope` | 실연동 4.8: 에이전트가 받은 도구 결과에 대외비 자유 글 없음, `[대외비 글 생략]` |
| 에이전트가 쓴 글에서 받지 않은 값(제외·메타데이터만 항목의 원값)을 찾으면 모델로 보내지 않는다 | `lg/gateway.py` `find_leaks` | `test_leak_of_excluded_value_is_refused`, `test_pin_does_not_relax_leak_check_externally` | — |
| 직원 대화의 비밀번호 꼴 글은 저장 전에 가린다 | `ag/services.py` | `test_password_in_chat_is_masked_before_storage` | 실연동 4.9(헬프데스크 6) |
| 헬프데스크는 본인 계정만(대상 사번을 허브가 채운다. 에이전트도 다른 사람 언급을 먼저 거른다) | `tl/tools.py`, 위임 토큰 | `test_account_status_target_is_delegated_emp`, `test_turn_delivers_signed_with_delegation_not_emp_no`, `test_proposal_for_other_person_rejected` | 실연동 4.9(헬프데스크 5): 남의 계정 질문에 도구 호출 0건, 문장틀 `T-OTHER-PERSON` |

### 2.2 쓰기는 사람 승인 뒤, 별도 프로세스가

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 계정 조치는 허브가 그린 버튼 + 직원 메일 인증번호로만 요청된다 | `ap/services.py` | `test_full_flow_proposal_to_unlock`, `test_agent_cannot_proceed_without_employee` | 실연동 4.9(헬프데스크 2) |
| 승인자는 요청자와 다르고, 승인마다 2단계 인증을 다시 거친다 | `ap/services.py` | `test_requester_cannot_approve_own`, `test_approval_needs_fresh_mfa_every_time` | 실연동 4.9(헬프데스크 3) |
| 실행 키는 다른 암호화 키로 잠겨 있고 그 키는 승인 실행기만 받는다. 허브 서버는 실행 계정을 쓰지 못한다 | `ap/executor.py`, `tl/peers.py` | `test_server_cannot_use_exec_accounts`, `test_executor_wrong_exec_key_fails_without_call`, `test_executor_claims_once`, `test_executor_failure_is_not_retried` | 실연동 4.9: PMS 감사에 `연동:hubx-to-pms(승인 A-…)` |
| 퇴사자·이미 풀린 계정·중복 요청 거절, 승인 대기 2시간 만료 | `ap/services.py` | `test_retired_employee_refused`, `test_already_unlocked_is_409`, `test_one_open_request_per_target`, `test_expire_and_remind` | — |
| 허브 실행 DB 로그인은 실행 계정 보기만 읽는다 | `hub/cli.py` `MSSQL_PERMISSIONS` | `test_mssql_permissions_for_hub_exec` | 실연동 4.6(SQL Server) |

### 2.3 허브 → 모델: 자료 등급·출처로 경로를 막는다

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 외부 모델(Bedrock)에는 사내·공개 자사 자료만, 가명 토큰으로 | `tl/route.py`, `lg/gateway.py` ④ | `test_converse_pipeline`, `test_route_rules_tightened_after_tool_call` | — |
| 사내 모델에는 대외비 자사 자료까지 본문으로(허브가 보관함 원값에서 채움). 통제기술·발주처 제공·등급 미상은 사내도 제외 | `lg/gateway.py` `choose`·`assemble` | `test_auto_full_text_goes_local`, `test_excluded_and_unknown_grade_never_full_text`, `test_auto_without_confidential_goes_external` | 실연동 4.8: `tier 사내`, `auto_full_text`, 대외비 본문이 사내 프롬프트에만 |
| 대외비 본문을 사내 모델에 보낸 실행은 이후 사내로만(외부로 옮겨 쓰기 차단) | `lg/gateway.py` `pin_scope` | `test_pinned_scope_stays_local` | 실연동 4.8: `scope_pinned 생성` |
| 서울 리전 내 기본 모델 ID만, 교차 리전 프로필·ARN이면 허브가 뜨지 않는다 | `lg/config.py` | `test_config_refuses_non_regional_model_ids`, `test_create_app_stops_on_inference_profile` | 허브 README: 보존 모드 `none` 실측 |
| 사내 모델 주소는 루프백·사설 IP만(도메인·공인 IP 거부), 리다이렉트·프록시 무시 | `lg/config.py` `check_base_url`, `lg/providers.py` | `test_local_config_refused`, `test_local_config_accepts_private` | — |
| 추론 서버의 모델이 승인한 것과 다르면 결과를 버린다 | `lg/providers.py` | `test_model_mismatch_through_gateway` | 허브 README L4: 응답 `model`은 요청과 상관없이 서버의 별칭 |
| 한도·차단 스위치·공급자별 회로 차단기, 모델이 멈춰도 규칙 요약은 나간다 | `lg/gateway.py` | `test_agent_daily_limits`, `test_switch`, `test_breaker_opens_half_opens_and_closes`, `test_breaker_per_provider` | — |

### 2.4 외부 콘텐츠 → 모델: 프롬프트 주입은 구조로 피해를 막는다

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 자료는 데이터 구획으로 감싸고 구획을 닫는 글자를 바꿔 넣는다 | `lg/sanitize.py` | `test_data_block_cannot_be_closed` | — |
| 출력의 링크·도메인·변형 주소·메일·HTML을 지운다 | `lg/sanitize.py` | `test_output_cleaning_removes_addresses` | 실연동 4.8·4.9: 메일·브리핑에 `evil.example` 없음 |
| 주입 의심 항목은 지우지 않고 표시하되(정상 경보도 걸리므로), **그 자유 글은 어떤 모델에도 보내지 않는다**(`[주입 의심 글 생략]`) | `tl/route.py` `is_suspect`, `lg/gateway.py` `withhold_suspect` | `test_suspect_free_text_never_sent_to_any_model`, `test_suspect_counted_from_this_run_without_double_count` | 실연동 4.9: 브리핑 "주입 의심 1건", 감사 `suspect_withheld 1`. 처음 실행에서는 사내 모델이 지시문을 [모델 의견]에 인용해 메일에 실렸고(S7), 이 통제를 더해 막았다 |
| 쓰기 도구가 없고 출력은 고정 수신자에게만 간다 | 매니페스트·설치 범위 | `test_install_only_subset_of_requested` | — |
| 직원 원문은 모델로 가지 않는다(헬프데스크는 문장틀 + 도구 결과만) | `lg/gateway.py` `parse_request` | `test_helpdesk_reply` | — |

### 2.5 모델 공급망: 사내 모델 반입 심사

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 공식 저장소의 특정 revision, 원본 파일마다 공개 해시 대조. 하나라도 다르면 반입 거부 | `lg/intake.py` `intake` | `test_intake_refuses_hash_mismatch`, `test_upstream_manifest_from_hf` | 허브 README L4: kanana-2-3b-instruct 12개 파일 일치 |
| 양자화는 사내 변환, 변환 도구 판과 결과 해시를 남긴다 | `lg/intake.py` | `test_intake_refuses_converted_without_converter_and_extra_files` | GGUF sha256 `1ce1b6a7…` |
| 반입 시험(요약·주입·주소·한국어·속도)을 통과·경고해야 승인, 경고면 승인 사유 필수 | `lg/intake.py` `run_eval`·`transition` | `test_eval_pass_warn_fail`, `test_screen_approve_requires_eval`, `test_injection_judge_quote_is_warning_but_new_request_fails` | 실연동 4.8: 종합 경고(주입 문구·주소를 옮겨 씀) |
| 신청자 ≠ 승인자, 메일 재인증, 관리 계정은 결정 못 함 | `lg/screen_api.py` | `test_screen_approve_stop_flow` | 실연동 4.8: 신청자 승인 시도 409 `same_person` |
| 승인 해시와 다르면 즉시 중지 | `lg/intake.py` `verify` | `test_verify_mismatch_stops_model` | 실연동 4.8: 1바이트 바꾼 사본 → 중지·`해시불일치` |

### 2.6 감사 기록: 고치거나 지우면 드러난다

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 해시 사슬, 줄 수정·중간 삭제·꼬리 자르기 탐지 | `au/services.py` | `test_chain_links_and_verifies`, `test_tampered_row_detected`, `test_deleted_middle_row_detected`, `test_truncated_tail_detected_by_anchor` | 실연동 4.7 |
| 사슬을 통째로 다시 계산해도 백업 구역의 앵커 사본과 달라 드러난다 | 백업 서버의 앵커 수거 | `test_full_recompute_detected_by_backup_zone_copy`, `test_hub_chain_recomputed_is_caught_by_anchor` | 실연동 4.7: 한 줄 고침·통째 재계산 모두 실패로 잡힘 |
| 시작 때 설정 파일 해시를 남긴다 | `hub/config.py` | `test_startup_records_toml_hash`, `test_startup_audit_includes_local_and_routing` | 실연동 4.8 |

### 2.7 백업: 랜섬웨어와 복구 불가

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 백업 서버가 읽기 전용 공유에서 가져간다. 운영 쪽은 백업 저장소에 쓸 수 없다 | `plant/ops/backup` | `test_backup_manifest_and_restore_test` | 실연동 4.7 |
| 인증서 암호화, 별도 인스턴스 복구 시험(행 수·첨부 표본 대조) | `plant/ops/backup` | `test_corrupted_copy_fails_restore_test`, `test_row_count_mismatch_fails`, `test_attach_hash_skip_and_sample` | 실연동 4.7: 다섯 DB 복구 시험 |
| 오프사이트는 객체 잠금, 기본은 내보내지 않음 | `plant/ops/backup` | `test_upload_uses_put_object_with_lock_and_skips_same_hash`, `test_default_is_dry_run_and_sends_nothing` | — (AWS 미배포) |
| 결과가 허브로 들어와 아침 점검에 나온다 | IF-AI-21 | `test_report_queue_signature_retry_and_dedupe` | 실연동 4.9: 다섯 DB 전체 백업 성공, 복구 시험 다섯 DB 성공(DB마다 1~2초) |

### 2.8 운영 감시: 서버·메일

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 서비스 기동, 디스크 여유, SQL Server 백업 이력·로그 공간 점검 | `plant/ops/collector` | `test_디스크_여유율_경계`, `test_SQL_판정`, `test_SQL_연결_실패는_바로_상` | 실연동 4.9 |
| 서버 CPU·메모리 감시(Linux·Windows exporter). 확인하지 못한 서버를 정상이라고 하지 않음 | 수집기 `checks/host` | `ops/collector/tests/test_host.py` | 2026-12-13: `/proc/stat`과 비교(쉴 때 5.2% 대 5.0%, 부하 72.9% 대 72.6%). Windows Server 2022는 2코어 부하에서 50.3% 대 성능 카운터 50.0% |
| 방화벽 차단·메일 인증·원격 접속 기록을 판정해 아침 점검까지. 상대가 꾸민 로그 줄에 속지 않음 | 수집기 `checks/firewall`·`mailauth`·`remote` | `tests/test_netsec.py` | `plant/netlab/tools/live_check.py`(2026-12-13): 공격·설정 실수 여섯 가지가 모두 브리핑에 나옴. 실습 환경의 기록이다 |
| 심각도 상 경보를 바로 메일로. 한 번만, 쏟아지면 모아서, 바깥에서 온 글은 가려서 | 허브 작업 `OP.ALERT.NOTIFY`(`op/services.py`), 감사 `경보발송` | `hub/backend/tests/test_alert_notify.py` | `live_check.py`(2026-12-13): 수집 57초 뒤 허브 작업자가 한 통 발송, 사내 중계로 메일함 도착. 수집 주기(15분)만큼은 늦다 |
| 지금 상태를 한 화면에. 수집이 멈추면 초록으로 남지 않고, 자동 갱신이 로그인 시간을 늘리지 않음 | 모니터링 화면 H14(`op/monitor.py`), 수신 IF-AI-24, `sy/login.py` `undo_access` | `hub/backend/tests/test_monitor.py`, `ops/collector/tests/test_send.py` | 2026-12-13 시험 허브와 실제 수집기: 실습망 공격, ERP 중단, 수집기 중단이 화면에 나오는 것을 봄 |
| 상 경보의 원인을 조사하는 에이전트는 **허브가 연 조사 건에서만, 30분 동안만** 자료를 본다. 결과를 올리면 닫힌다. 조사할 경보도 허브가 고른다 | `op/investigate.py` `require_open`, 에이전트 API 공통 검사(403 `run_not_open`) | `hub/backend/tests/test_investigate.py` | `plant/agents/incident/live_check.py`(2026-12-13): 끝난 조사의 실행 ID로 다시 부르면 403. 원인을 아는 사고 다섯 가지의 첫째 원인이 모두 정답(규칙과 사고를 같은 사람이 만든 시험) |
| 다섯 시스템의 메일을 한 중계로 모으고 보냄·지연·반송을 센다 | `plant/ops/mail`, 수집기 | `test_메일_판정_경계`, `test_메일_기록_파싱` | 실연동 4.9: 메일함 도착 |

### 2.9 망 분리·메일 인증·원격 접속 (실습 환경 `plant/netlab`)

실제 장비·상용 VDI가 아니라 Docker 위의 실습 환경이다(설계 `05`). 검증 스크립트가 시험이자 실측이다.

| 통제 | 강제하는 곳 | 시험 | 실측(2026-12-13) |
|---|---|---|---|
| 구역 간 기본 차단, 적은 흐름만 허용, 출발지 위조 버림 | `fw/nftables.conf`(`lab.toml`에서 생성) | `tools/verify.py` | 허용 36·차단 296·실패 0. 같은 구역 안은 통제하지 않는다. 도메인 컨트롤러와 데스크톱 풀까지 켜면 허용 50·차단 444·실패 0 |
| 침해된 서버가 경로를 바꾸거나 패킷을 직접 만들어 방화벽을 돌아가지 못함 | 컨테이너 권한(`compose.yaml`: `NET_ADMIN` 없음, `NET_RAW` 제거) | `tools/verify.py` | 서비스 컨테이너 모두 권한 없음, 우회 시도 거부 |
| 사내 도메인 사칭 메일 거절(SPF·DKIM·DMARC), 중계 남용 거절 | 사내 DNS, 중계 서명, 수신 서버 rspamd | `tools/verify_mail.py` | 7/7 |
| 원격 접속은 TLS·2단계 인증 뒤 게이트웨이를 거쳐서만, 화면 녹화, 복사·드라이브 차단 설정 | Caddy(TLS), Guacamole, 방화벽 F13·F14 | `tools/verify_remote.py` | 7/7. 복사·드라이브 차단은 **설정만, 동작 시험 안 함** |
| 계정·권한: 부서 단위 조직, 비밀번호·잠금 규칙, 관리 계정 분리, 헬프데스크에 꼭 필요한 권한만, 지운 계정 복구 | Windows Server 2022 Active Directory(`plant/adlab`) | `adlab/tools/verify.py` 21가지 | 2026-12-13 21/21. 위임받은 계정으로 관리 계정 변경·스스로 승격을 시도해 거절, 지운 계정이 같은 SID·그룹으로 복구. DC 한 대의 실습이다 |
| 가상 데스크톱: 허용된 AD 그룹만, 로그아웃하면 초기화, 바뀐 이미지는 켜지 않음, 데스크톱에서 옆 데스크톱·인터넷·관리 포트로 나가지 못함 | 연결 브로커, 그룹 정책, 이미지 해시, 방화벽(`plant/vdilab`) | `vdilab/tools/verify.py` 29가지 | 2026-12-13 29/29. 로그아웃 뒤 약 9초면 새 데스크톱. Linux 데스크톱 세 대, 호스트 한 대의 실습이다 |
| 망 장애: 스위치·게이트웨이·회선이 하나씩 죽어도 이어짐. VLAN 분리, 잘못 이은 선의 방송 폭주 막기 | LACP·RSTP·VRRP·OSPF·BFD, 회선 감시(`plant/corelab`) | `corelab/verify.py` 22가지(장애 열 가지) | 2026-12-13 22/22. 코어 전원 꺼짐 0.6~0.7초, 통신사 안쪽이 죽음 0.7초, 가장 긴 것은 선이 붙은 채 먹통 3.4~4.9초. 공개 소프트웨어의 실습이며 장비 값이 아니다 |

## 3. 위협 모델 요약

자세한 표는 `docs/설계/50-AI/00-개요.md` 5절(STRIDE 경계별 위협, OWASP LLM Top 10 2025 대응)에 있다. 줄이면 이렇다.

| 지키는 것 | 가장 걱정하는 길 | 막는 방식(위 2절) |
|---|---|---|
| 업무 자료(도면 번호·원가·발주처 자료) | 에이전트·모델을 거쳐 밖으로 | 등급·출처 경로 규칙, 받지 않은 값은 새지 않음, 사내 모델 경로 |
| 계정과 권한 | 헬프데스크 사회공학, 남의 계정 | 본인만, 직원 인증번호, 다른 사람의 2단계 승인, 실행기 분리 |
| 운영 정보 | 메일·경보 속 지시문(간접 주입) | 쓰기 도구 없음, 고정 수신자, 출력 정리, 의심 표시 |
| 감사 기록 | 위변조·삭제 | 해시 사슬 + 허브 밖 앵커 |
| 백업 | 암호화·삭제 | 가져오기 구조, 인증서 암호화, 별도 인스턴스 복구 시험 |
| 모델 자체 | 바꿔치기·뒷문 | 반입 심사, 해시 재검사, 응답 모델 대조 |

## 4. 실측으로 확인한 것

| 무엇 | 어디에 |
|---|---|
| 네 시스템 연동(서명 v2, 새 거래 흐름) | `plant/docs/실연동-점검.md` 4.1~4.5 |
| 다섯 시스템을 SQL Server에서 처음부터 | 같은 문서 4.6 |
| 백업·복구 시험, 감사 앵커 대조 | 4.7 |
| 사내 모델: 반입·시험·승인·아침 점검 실제 호출·무결성 | 4.8, `plant/hub/README.md` 실측 기록 |
| 시연 절차 전체(준비 → 다음 날 → 아침 점검 → 헬프데스크 잠금 해제), 다섯 DB 모두 SQL Server, 사내 모델·메일 중계·승인 실행기 포함. 재실행 통과 112·실패 0·견본과 다름 0(약 7.5분) | 4.9 |
| Terraform `validate`, checkov(통과 158·실패 0·예외 10, 사유 기록), SCP 문법 검사. CI가 푸시마다 | `plant/infra/README.md` 검증 결과, `.github/workflows/infra.yml` |
| AWS 실제 배포(GitHub Actions, OIDC, 환경 승인)와 배포 뒤 점검 23/23: 인터넷 경로 없음, 엔드포인트 정책, 객체 잠금, **VPC 밖에서 백업·허브 역할 자격 증명이 막힘**, 인증서 CN과 역할 묶음, CloudTrail 관리 이벤트 | `plant/infra/README.md` "실제 배포 기록", `plant/infra/scripts/verify_deployed.py` |
| Bedrock 보존 모드 `none` 설정 | `plant/hub/README.md` "실제 Bedrock 확인" |
| 공개 시연 서버(EC2 한 대, 다섯 시스템·허브·SQL Server·사내 모델 CPU): GitHub OIDC → ECR → SSM 배포, 서버 시드 대조 통과 82·실패 0, HTTPS·내부 API 바깥 차단, 작업 역할 권한 경계 | `plant/showcase/README.md` "AWS 배포 기록" |

## 5. 아직 설계상으로만 있는 것

숨기지 않는다. 아래는 설계와 코드는 있지만 실제로 적용·확인하지 않았다.

| 항목 | 상태 | 이유 |
|---|---|---|
| Bedrock 실제 모델 호출(허브 경유) | 서울 리전 Sonnet 5는 계정 이용 자격 문제로 `AccessDeniedException`(설정 네 상태는 모두 열림, 2026-12-15 재확인). 같은 날 미국 추론 프로필과 서울 주소의 글로벌 프로필로 Sonnet 4.6은 CLI 직접 호출 응답을 받았다(추론 위치는 서울로 고정되지 않는다). 허브는 기본 설정에서 리전 안 기본 모델 ID만 받는다. 같은 날 시연 전용 표시(`demo_data_only = true`)를 켠 로컬 허브에서 글로벌 프로필의 Sonnet 4.6으로 아침 점검을 한 번 실제로 돌려 성공했다(꾸민 자료, 감사에 `cross_region` 표시, `plant/hub/README.md`). **서울 리전 안 처리로 부른 실제 호출은 여전히 없다** | 개인 계정. Sonnet 5 자격은 AWS Support 문의 필요 |
| VPN 너머 성공 경로(사내 → 엔드포인트) | VPC·엔드포인트·KMS·객체 잠금 버킷·CloudTrail은 배포·실측(VPC 밖 거부까지). VPN은 끔 | 집에 공인 IP IPsec 장비가 없음 |
| SCP 적용 | 문법 검사만. 그래서 관리자는 객체 잠금 우회(`BypassGovernanceRetention`)가 가능하다 | 조직 구성원 계정 없음 |
| 오프사이트 백업 업로드 | 기본 꺼짐(dry-run). VPC 밖 업로드가 거부되는 것은 실측 | VPN 없음 |
| 사내 모델 해시 재검사의 자동화(수집기가 매일) | CLI로 손으로만 | 2차 |
| SSO, 실제 보안 제품(EDR·SIEM) 연동 | 범위 밖 | 00 8절 "미루는 것" |
| 공인 도메인의 DKIM·DMARC, VLAN·스위치 장비, 상용 VDI | 실습 환경(2.9)까지만 | 장비·도메인 없음 |
| 운영 GPU 서버 사양·비용 | 정하지 않음 | 시연은 노트북 내장 GPU(kanana 3B) |
