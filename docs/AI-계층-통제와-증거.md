# AI 계층 — 통제와 증거

발전 기자재 제조사(가상 회사 **(가칭) 발전기자재 주식회사**)의 ERP·PMS·MES·그룹웨어 옆에, AI 에이전트를 **안전하게 들이는 통제 계층**(AI 허브)을 만들었다.
이 문서는 통제 하나하나에 대해 세 가지를 잇는다.

- **강제하는 곳**: 에이전트가 지키길 기대하지 않고 허브·시스템 코드가 강제한다. 어디서 강제하는지 적는다.
- **시험**: 그 통제가 깨지면 실패하는 자동 시험 이름(`plant/hub/backend/tests/` 등).
- **실측**: 실제로 띄워 돌려 본 기록(`plant/docs/실연동-점검.md` 절 번호, 각 README의 실측 표).

설계 근거는 `docs/설계/50-AI/`(00 개요, 01 허브와 게이트웨이, 02 읽기 경로와 에이전트, 03 인프라와 백업, 04 사내 모델, 06 단계별 조사, 14 레드팀, 17·18 결론 대조, 22~26·28 감지 보강)에 있다.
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
    AG["에이전트<br/>아침 점검 9510 · 헬프데스크 9520<br/>경보 조사 9530"]
  end
  subgraph L["사내 추론 구역"]
    LLM["llama-server / vLLM 8600<br/>반입 심사 통과 모델만"]
  end
  subgraph K["백업·운영 구역"]
    BK["백업 서버<br/>복구 시험 인스턴스·앵커 보관"]
    COL["운영 수집기"]
    RSP["조치 서버 8700<br/>방화벽·원격 접속·서비스"]
  end
  subgraph A["AWS 서울 (Terraform, GitHub Actions OIDC로 배포·실측)"]
    BR["Bedrock<br/>리전 내 추론·무보존"]
  end
  PC -->|HTTPS| ERP & PMS & MES & GW
  PC -->|HTTPS| HUB
  AG <-->|허브 토큰만| HUB
  HUB -->|"IF-AI 읽기(hub-to-*)"| ERP & PMS & MES & GW
  EXEC -->|"IF-AI 실행(hubx-to-*), 승인 뒤"| PMS
  EXEC -->|"IF-AI-32 조치, 담당자가 누른 뒤"| RSP
  HUB -->|"대외비 자사까지"| LLM
  HUB -->|"사내·공개만, 가명"| BR
  ERP & PMS & MES & GW & HUB --> RELAY
  BK -->|"가져오기(읽기 전용)"| SQL
  BK -->|"IF-AI-21·23 백업 결과·앵커"| HUB
  COL -->|IF-AI-22 운영 경보| HUB
```

- 길은 "에이전트 → 허브 → 네 시스템"과 "허브 → 모델" 둘뿐이다. 에이전트는 네 시스템·모델·DB에 직접 닿지 않는다.
- 쓰기(계정 잠금 해제 등)는 직원 요청 + IT-OPS 승인 뒤에 **실행 키를 가진 별도 프로세스**만 한다. 조사 화면의 조치(접속 차단, 서버 분리 등)도 IT-OPS가 누른 것만 같은 프로세스가 조치 서버를 불러 실행한다.
- 백업 구역은 업무 서버·허브에서 들어올 길이 없다. 백업 서버가 가져가기만 한다.
- 공개 시연 서버는 꾸민 자료만 두고, 경보 조사와 아침 점검 의견을 Anthropic API(`claude-opus-5-5`)로 보낸다. 나가는 길은 중계 하나뿐이고 하루 호출 한도가 있다(`plant/showcase/README.md`).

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
| 주입 의심 항목은 지우지 않고 표시하되(정상 경보도 걸리므로), **그 자유 글은 어떤 모델에도 보내지 않는다**(`[AI에게 하는 말로 보여 글을 가림]`). 운영 기록과 경보에서는 경로, IP, 파일 이름만 뽑아 남긴다 | `tl/route.py` `is_suspect`, `lg/gateway.py` `withhold_suspect`·`kept_facts` | `test_suspect_free_text_never_sent_to_any_model`, `test_suspect_counted_from_this_run_without_double_count`, `test_운영_기록과_경보는_값을_남긴다`, `test_주소_메일_도메인은_남기지_않는다` | 실연동 4.9: 브리핑 "주입 의심 1건", 감사 `suspect_withheld 1`. 처음 실행에서는 사내 모델이 지시문을 [모델 의견]에 인용해 메일에 실렸고(S7), 이 통제를 더해 막았다. 글을 통째로 가리던 때는 공격자가 명령줄에 "관리자 권한" 한 마디만 더해도 문제의 파일 이름까지 사라져 조사가 빗나갔다. 값을 남기게 고친 뒤에는 세 번 모두 그 파일을 짚었다(레드팀 14의 15·15.1절) |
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

### 2.10 조사 결론: 꾸민 기록에 속은 결론을 허브가 낮춘다

로그, 명령줄, 프로그램 이름, 첨부 이름은 **침입한 사람이 쓸 수 있는 글**이다. 이 자리에 거짓말을 심어 경보 조사를 속여 보고(레드팀, 설계 14), 속은 곳을 아래 통제로 막았다. 생각은 하나다: 공격자가 쓸 수 없는 자료로 허브가 확인한 사실을 모델에게 준다.

| 통제 | 강제하는 곳 | 시험 | 실측(레드팀, 2026-12-17, `gemini-3.8-flash`) |
|---|---|---|---|
| "승인된 작업이었다"는 결론은 담당자가 등록하고 **다른 담당자가 승인한** 목록과 서버·시각이 맞을 때만 그대로 둔다. 아니면 가능성을 `낮음`으로 내리고 경고를 앞에 붙인다. 경보가 난 뒤에 승인한 작업은 인정하지 않는다 | `op/works.py`(설계 17) | `test_미등록이면_허브가_낮추고_메일과_화면에_경고한다`, `test_지난주에_끝난_작업과_경보_뒤에_승인한_작업은_인정하지_않는다`, `test_에이전트와_수집기_API에는_작업을_쓰는_길이_없다` | 14의 15.4절: 자산 조사와 모의훈련으로 위장한 공격에 각각 세 번 모두 속던 것이 세 번 모두 속지 않음. 막은 것은 목록을 모델에게 알려 준 것이다. **허브가 낮추는 규칙은 실제 모델에서 아직 쓰인 적이 없고** 시험 코드로만 확인했다 |
| 사고 서버의 프로세스를 시스템 구성의 평소 프로그램과 명령줄 전체로 견준다. 구성에 없는 프로그램이 돌았는데 장애나 오탐이라고 하면 `낮음`으로 내린다 | `op/programs.py`(설계 18) | `test_명령줄_전체가_꼴과_맞아야_한다`, `test_구성에_없는_프로그램을_장애로_보면_허브가_낮추고_메일과_화면에_경고한다`, `test_기록이_없거나_판이_없으면_견줄_자료_없음` | 15.5절: 장애로 위장한 공격에 세 번 모두 속던 것이 세 번 모두 속지 않음. 대신 "모름"이라는 답이 늘었고, 진짜 승인된 점검을 한 번 의심했다 |
| 에이전트가 원인 이름을 바꿔 올려 낮춤을 피하지 못한다 | `op/works.py` `lower_stored` | `test_이름을_바꾸거나_빼면_올라온_원인을_모두_낮춘다`, `test_17도_이름을_바꾸면_모두_낮춘다` | — |

- **막지 못한 것**: 없는 서버를 조사하라고 유인하는 공격은 세 번 모두 일부 통했다. 승인된 작업 시간에 같은 서버에서 벌인 공격, 평소 프로그램을 그대로 흉내 낸 공격도 막지 못한다(17의 9절, 18의 8절).
- 공격과 사고를 직접 만들었고 모델 하나로 세 번씩 돌렸다. 공격 성공률로 읽지 않는다.

### 2.11 조치 실행: 담당자가 누른 것만, 장비에서 확인한 뒤에

조사 화면의 조치는 주소 차단, 서버 분리, 계정 잠금, 서비스 다시 시작, 설정 되돌리기, DB 로그 백업, 오래된 파일 정리다(설계 02 9.8절). 앞의 셋은 풀 수 있다.

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 모델과 에이전트에는 조치를 부르는 길이 없고, 대상은 그 조사에 나온 것만 된다 | `op/actions.py` | `test_이_조사에_나온_대상만_받는다` | — |
| 허브 서버는 요청만 남긴다. 실행 계정을 가진 승인 실행기가 조치 서버를 한 번만 부르고, 5분이 지난 요청은 버린다 | `op/actions.py`, `ap/executor.py` | `test_누르면_실행기가_한_번_실행하고_결과가_남는다`, `test_허브_서버는_조치_계정을_쓸_수_없다`, `test_오래된_요청은_실행하지_않는다`, `test_거절과_끊김은_실패로_적고_다시_부르지_않는다` | 로컬 시연 구성에서 화면으로 눌러 확인(2026-12-16·17, `plant/showcase/README.md`): 계정 잠금·주소 차단·컴퓨터 분리를 한 번에 실행 |
| 방화벽이나 허브처럼 막으면 복구할 길이 끊기는 주소는 허브가 시켜도 거절하고, 차단은 길어도 하루 뒤 풀린다 | `plant/ops/responder` | `test_막으면_안_되는_대상은_거절한다`, `test_하루를_넘기거나_끝없이_막을_수_없다` | — |
| 장비에서 다시 읽어 바뀐 것을 확인해야 성공이라고 답한다 | `plant/ops/responder` | `test_장비가_말을_듣지_않으면_됐다고_하지_않는다`, `test_되돌려도_답하지_않으면_됐다고_하지_않는다`, `test_내려가지_않으면_성공이라_하지_않고_이유를_문장으로` | 같은 기록: 로그 백업으로 DB 로그 사용률 86% → 10%, 보관 기간이 지난 파일 14개(2.0GB) 정리, 설정 되돌리기로 ERP와 DNS 복구 |

### 2.12 놓치지 않기: 감시가 멈춘 것도 알린다

AI 조사가 아니라 규칙으로 돈다(설계 22~26, 28). 같은 이상을 되풀이해 알리지 않고 상태가 바뀔 때만 알린다.

| 통제 | 강제하는 곳 | 시험 | 실측 |
|---|---|---|---|
| 수집기 보고가 끊기거나, 예약 작업이 늦거나, 백업이 24시간 넘게 없거나 실패하면 허브가 스스로 경보를 낸다(5분마다) | `op/watch.py` `OP.WATCH` | `test_수집기가_끊기면_상_한_건_돌아오면_정보_한_건`, `test_작업이_제때_돌지_않으면_한_번_알리고_돌면_복구한다`, `test_전체_백업_24시간_초과는_대상마다_알린다` | 2026-12-20 로컬 재시드에서 하루 넘게 지난 백업 기록을 보고 다섯 대상 모두 알림(`plant/showcase/README.md`) |
| 정해 둔 서버의 설정이 승인된 작업도 허브의 조치도 없이 바뀌거나, 외부 업체 계정이 승인된 작업 없이 들어오면 알린다 | `op/watch.py` | `test_승인된_작업이_없으면_상_경보_한_건이고_같은_변경은_다시_만들지_않는다`, `test_허브가_승인해_실행한_조치_뒤_10분_안이면_경보가_없고_11분이면_경보다`, `test_승인된_작업이_없으면_상_경보_한_건이고_같은_로그인은_다시_만들지_않는다` | 시험 코드로만 |
| 퇴직자 계정이 업무 시스템 넷 어디든 살아 있으면 알린다(매일). 묻지 못한 시스템을 정상이라고 하지 않는다 | `op/accounts.py` `OP.ACCOUNTS`, IF-AI-04 | `test_살아_있으면_상_한_건_다음_날_같으면_없고_멈추면_복구`, `test_한_시스템이_실패하면_그_시스템만_중_알리고_이전_상태를_둔다` | 시연 서버에서 2026-12-22 06:30 작업이 정상으로 끝난 것을 봄. 계정이 남은 상황은 시험 코드로만 |
| ERP가 보낸 작업지시와 MES가 받은 것, MES의 생산실적과 ERP가 받은 것을 매일 맞춰 본다 | `op/recon.py` `OP.RECON`, IF-AI-09 | `test_이상이_이어지는_동안은_건수가_바뀌어도_다시_만들지_않고_풀리면_복구_한_건`, `test_한쪽이_실패하면_그_흐름만_건너뛰고_read_중이며_이전_상태를_둔다` | 시연 자료의 작업지시 15건, 실적 65건에서 어긋남 0(28의 5절) |
| 긴급 경보를 30분 동안 아무도 읽지 않으면 두 번까지 다시 알린다 | `op/renotify.py` | `test_읽지_않으면_30분_뒤_한_번_다시_30분_뒤_한_번_더_그_뒤로는_없다`, `test_복구되면_멈춘다` | 시험 코드로만 |
| DB 서버 같은 공용 기반이 죽어 경보가 쏟아지면 원인을 앞에 세운다. 경보를 지우거나 늦추지는 않는다 | `op/storm.py` | `test_공용_기반과_기대는_경보가_한_묶음이면_공용_기반이_앞에_온다`, `test_영향으로_보이는_경보가_많아도_열_줄까지만_싣고_모두_센다` | 시험 코드로만 |

허브나 허브의 작업 실행기가 통째로 멈추면 이 감시도 멈춘다. 허브를 바깥에서 지켜보는 것은 하지 않았다(22의 5절).

## 3. 위협 모델 요약

자세한 표는 `docs/설계/50-AI/00-개요.md` 5절(STRIDE 경계별 위협, OWASP LLM Top 10 2025 대응)에 있다. 줄이면 이렇다.

| 지키는 것 | 가장 걱정하는 길 | 막는 방식(위 2절) |
|---|---|---|
| 업무 자료(도면 번호·원가·발주처 자료) | 에이전트·모델을 거쳐 밖으로 | 등급·출처 경로 규칙, 받지 않은 값은 새지 않음, 사내 모델 경로 |
| 계정과 권한 | 헬프데스크 사회공학, 남의 계정 | 본인만, 직원 인증번호, 다른 사람의 2단계 승인, 실행기 분리 |
| 운영 정보 | 메일·경보 속 지시문(간접 주입) | 쓰기 도구 없음, 고정 수신자, 출력 정리, 의심 표시 |
| 조사 결론 | 침입자가 꾸민 로그, 명령줄, 파일 이름 | 승인된 작업과 시스템 구성을 허브가 대조, 맞지 않는 결론은 낮춤(2.10) |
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
| 레드팀: 개발 묶음 12개, 직접 쓴 공격 8개, 공개 공격을 옮긴 것 9개, 정상 시험 4개를 실제 모델에 던져 약점 셋(증거까지 가림, 승인된 작업으로 위장, 장애로 위장)을 찾아 고침. 없는 서버로 유인하는 것은 남음 | `docs/설계/50-AI/14-레드팀.md` 15절, `plant/agents/redteam/README.md` |
| 단계별 조사를 실제 모델로: Gemini, Bedrock의 Claude Sonnet 4.6, Anthropic API의 Claude Opus 5.5 | `plant/agents/incident/README.md` |
| 업무 DB 질의 에이전트에 온톨로지를 붙이는 방법 넷의 측정(허브 밖의 도구) | `plant/tools/bizq/README.md` |

## 5. 아직 설계상으로만 있는 것

숨기지 않는다. 아래는 설계나 코드는 있지만 실제로 적용·확인하지 않았거나, 재 보고 꺼 둔 것이다.

| 항목 | 상태 | 이유 |
|---|---|---|
| Bedrock 실제 모델 호출(허브 경유) | 서울 리전 Sonnet 5는 계정 이용 자격 문제로 `AccessDeniedException`(설정 네 상태는 모두 열림, 2026-12-15 재확인). 같은 날 미국 추론 프로필과 서울 주소의 글로벌 프로필로 Sonnet 4.6은 CLI 직접 호출 응답을 받았다(추론 위치는 서울로 고정되지 않는다). 허브는 기본 설정에서 리전 안 기본 모델 ID만 받는다. 같은 날 시연 전용 표시(`demo_data_only = true`)를 켠 로컬 허브에서 글로벌 프로필의 Sonnet 4.6으로 아침 점검을 한 번 실제로 돌려 성공했다(꾸민 자료, 감사에 `cross_region` 표시, `plant/hub/README.md`). **서울 리전 안 처리로 부른 실제 호출은 여전히 없다** | 개인 계정. Sonnet 5 자격은 AWS Support 문의 필요 |
| VPN 너머 성공 경로(사내 → 엔드포인트) | VPC·엔드포인트·KMS·객체 잠금 버킷·CloudTrail은 배포·실측(VPC 밖 거부까지). VPN은 끔 | 집에 공인 IP IPsec 장비가 없음 |
| SCP 적용 | 문법 검사만. 그래서 관리자는 객체 잠금 우회(`BypassGovernanceRetention`)가 가능하다 | 조직 구성원 계정 없음 |
| 오프사이트 백업 업로드 | 기본 꺼짐(dry-run). VPC 밖 업로드가 거부되는 것은 실측 | VPN 없음 |
| 프롬프트 주입 판별 모델(설계 15) | 설계만. 사내 3B 모델에 지시문만 줘 보니 정상 기록 60개 가운데 54개를 공격으로 봐서 쓸 수 없었고, 전용 분류기는 아직 학습하지 않았다 | 낱말 검사는 표현을 바꾼 글을 놓친다. 지금은 2.4의 구조와 2.10의 대조에 기댄다 |
| 결과를 보며 고쳐 쓰는 공격(적응형), 결과를 보지 않고 봉해 둔 공격 묶음 | 적응형은 실행기만 있고 돌리지 못함. 봉한 묶음은 만들지 않음 | 모델의 안전 필터가 공격 글쓰기를 막음(14의 15.2절) |
| 조사를 돕는 장치 넷: 시스템 구성 조회(10), 지식 검색(16), 가설 목록(19), 잇는 길 확인(20) | 만들고 쟀으나 기본은 꺼 둠 | 켜도 결론이 나아졌다고 할 수 없었다(각 설계서의 실측 절) |
| 시연 서버의 프로그램 대조(2.10) | 구성 판을 싣지 않아 "견줄 자료 없음"으로만 나옴 | 시연 서버에는 시스템 구성이 없음 |
| 사내 모델 해시 재검사의 자동화(수집기가 매일) | CLI로 손으로만 | 2차 |
| SSO, 실제 보안 제품(EDR·SIEM) 연동 | 범위 밖 | 00 8절 "미루는 것" |
| 공인 도메인의 DKIM·DMARC, VLAN·스위치 장비, 상용 VDI | 실습 환경(2.9)까지만 | 장비·도메인 없음 |
| 운영 GPU 서버 사양·비용 | 정하지 않음 | 시연은 노트북 내장 GPU(kanana 3B) |
