# AI 허브 (다섯 번째 시스템, 포트 8500)

ERP·PMS·MES·그룹웨어 옆에 서는 AI 계층의 허브다. 설계는 `docs/설계/50-AI/`(00 개요, 01 허브와 게이트웨이, 02 읽기 경로와 에이전트)가 정답이고,
이 문서는 코드가 어디에 있는지만 적는다. 지금은 **AI 계층 1차 순서 3(LLM 게이트웨이, 백엔드만)**까지다.

## 실행

```powershell
cd plant/hub/backend
uv sync                                  # SQL Server는 uv sync --extra mssql
uv run hub reset                         # 스키마 + seed (data/hub.db). 시연 seed 빼기: --no-demo
uv run hub serve                         # http://127.0.0.1:8500  (HUB_DOCS=1이면 /docs)
uv run hub worker                        # 예약 작업 실행기 (--once 한 번만)
uv run hub sync-employees [--full]       # 사원 동기화 지금 한 번 (ERP IF-AI-03)
uv run hub audit verify [--from 2027-01-18]   # 감사 기록 무결성 검사, 실패면 종료 코드 1
uv run hub ifkey issue backup-to-hub     # 받음 계정 키 발급(표준 출력에 키 한 줄)
$env:PLANT_IF_KEY="…"; uv run hub ifkey input hub-to-erp --base-url http://127.0.0.1:8100
uv run hub unlock <사용자ID>
uv run pytest
```

- 시연: `uv run --env-file demo.env hub reset`(DB `data/hub_demo.db`, 기준일 2027-01-18). 네 시스템과 잇는 점검은 `live.env`와
  `python plant/tools/pair_systems.py --env-file live.env`(허브 읽기 계정 넷을 함께 짝짓는다. 실행 계정 넷은 `HUB_EXEC_ENC_KEY`가 있을 때만).
- 관리자 `hubadmin`(개발 기본 비밀번호는 `hub/config.py`의 `DEFAULT_ADMIN_PASSWORD`, 운영은 `HUB_ADMIN_PASSWORD` 필수). 늘 2단계 인증이다.
- 직원 계정은 사원 동기화가 만든다. 비밀번호는 ERP에 등록된 메일로 가는 **설정 링크**(일회용, 24시간)로 본인이 정한다.
  시연 IT-OPS는 정보보안팀 서동민(`120015`, 환경설정 `SY_ITOPS_EMP_NOS`).
- 메일은 기록만 한다(`HUB_MAIL_LOG`, 기본 `data/mail.log`). 2단계 인증번호와 설정 링크도 거기에 있다.

## 비밀값과 DB 로그인

| 값 | 누가 받나 |
|---|---|
| `HUB_SECRET_KEY` | 서버·작업자(세션·CSRF·2단계 인증 표) |
| `HUB_ENC_KEY` | 서버·작업자(읽기·받음 계정 서명 키, 에이전트 서명 키, 자료 보관함 원값) |
| `HUB_EXEC_ENC_KEY` | 승인 실행기(순서 5)와 `hub ifkey input hubx-to-*`만. `serve`·`worker`는 환경에 있으면 지우고 시작한다 |

SQL Server(`plant/db/init.sql`, `plant/docker-compose.yml`): DB `hub`, 로그인 `hub_owner`(db_owner, `HUB_OWNER_DATABASE_URL`, `reset`만),
`hub_app`(런타임, 읽기·쓰기·실행, DDL 없음), `hub_exec`(자리만). `hub reset`이 표를 만든 뒤 `hub_app`에 `au_event`·`au_anchor`
UPDATE·DELETE DENY를 걸고, `hub_exec`에는 실행 계정만 보이는 보기 `v_exec_account`와 감사 기록 추가 권한만 준다(`hub/cli.py`의 `MSSQL_PERMISSIONS`).

## 모듈

| 약칭 | 하는 일 | 표 |
|---|---|---|
| `sy` | 로그인(ERP에서 옮김)·그룹·설정 링크·사원 동기화·코드·환경설정·예약 작업 | `sy_emp` `sy_user` `sy_group` `sy_group_member` `sy_session` `sy_mfa_challenge` `sy_login_log` `sy_setup_link` `sy_pw_history` `sy_notice` + 공용 표 |
| `ifm` | 연동 계정·대기열·기록, 키 설치(`keys.py`, 실행 계정 키 분리) | `if_account`(+`key_wrap`) `if_outbox` `if_log` |
| `ag` | 에이전트 등록·설치(=동의)·비밀·토큰·위임·대화, 에이전트 API, 사람 API | `ag_agent` `ag_install` `ag_token` `ag_conversation` `ag_turn` `ag_delegation` |
| `tl` | 도구 정의·실행, 등급·출처 거르기와 가명 토큰(`route.py`), 네 시스템 호출(`peers.py`) | `tl_tool` `tl_item` `tl_alias` |
| `au` | 감사 기록 해시 사슬·앵커·무결성 검사, IF-AI-23 | `au_event` `au_anchor` `au_llm_body` |
| `op` | 백업 결과·운영 경보 수신(IF-AI-21·22) | `op_backup_run` `op_alert` |
| `lg` | LLM 게이트웨이: 차단 스위치·한도·자료 조립·에이전트 글 거르기·프롬프트·회로 차단기·공급자 어댑터(stub·bedrock)·출력 정리 | `lg_switch` `lg_breaker` `lg_quota` (+ `au_llm_body`) |
| `bf` | 아침 점검 결과 보관 | `bf_briefing` |

## 주소

- 사람: `/api/v1/auth/{login,mfa,setup,password,logout,me}`, `/api/v1/ag/agents[/{cd}/{install,suspend,resume,retire,secret}]`(IT-OPS),
  `/api/v1/au/verify`(IT-OPS·AUDIT), `/api/v1/lg/{status,switch}`(IT-OPS), `/api/v1/hd/conversations[/{id}/{messages,close}]`(직원).
- 에이전트: `/agent/v1/token`, `GET /agent/v1/tools`, `POST /agent/v1/tools/{tool_cd}`, `/agent/v1/llm/converse`(게이트웨이, 아래 절),
  `/agent/v1/briefings`, `/agent/v1/conversations/{id}/reply`. 허브 → 에이전트는 `POST {call_url}/turn`(헤더 `X-Hub-*` 서명).
- 연동 수신: `POST /if/v1/hub/ops/backup-runs`(IF-AI-21, `backup-to-hub`), `POST /if/v1/hub/ops/alerts`(IF-AI-22, `ops-to-hub`),
  `GET /if/v1/hub/audit/anchors?after_seq=`(IF-AI-23, `backup-to-hub`).
- 송신: `hub-to-{erp,pms,mes,gw}`(IF-AI-01·02, ERP는 03), `hubx-to-*`(IF-AI-11·12, 순서 5).

## 예약 작업

| 처리 이름 | 언제 | 하는 일 |
|---|---|---|
| `SY.EMP.SYNC` | 매일 05:30 | ERP IF-AI-03 → 사용자 만들기·멈추기·되살리기, 설정 링크 |
| `AU.ANCHOR` | 매시 정각 | 마지막 사건 해시를 `au_anchor`에 남긴다(백업 서버가 IF-AI-23으로 가져간다) |
| `AU.VERIFY` | 매일 00:20 | 어제 00:00부터 해시 사슬·앵커·백업 구역 사본 대조 |
| `AU.BODY.PURGE` | 매일 03:00 | 모델 본문(90일)·자료 보관함·가명 토큰(24시간)·지난 토큰 정리 |

`OPS.MORNING`(순서 4)과 `AP.EXPIRE`(순서 5)는 아직 넣지 않았다.

## LLM 게이트웨이 (순서 3)

설계는 AI 01 4.2~4.5절. 코드는 `hub/modules/lg/`.

| 파일 | 하는 일 |
|---|---|
| `gateway.py` | 처리 순서 ①~⑪, 차단 스위치, 회로 차단기, 한도 |
| `config.py` | `hub.toml [lg]` 읽기와 검사. 맞지 않으면 **허브가 뜨지 않는다** |
| `providers.py` | `stub`(결정적 응답, 시험·오프라인 시연의 기본), `bedrock`(boto3 Converse) |
| `templates.py` | 목적별 머리말과 문장틀 |
| `sanitize.py` | 데이터 구획 감싸기, 누출 대조, 출력 정리 |
| `api.py` | IT-OPS용 `GET /api/v1/lg/status`, `POST /api/v1/lg/switch` |

**요청과 응답.** 요청은 `POST /agent/v1/llm/converse`이고 본문은 다음과 같다. 도구 `llm.converse`로 불러도 같다.

```
{purpose, template_id?, messages[], data_refs[], max_tokens?, run_id?}
```

성공하면 다음을 돌려준다.

```
{text, usage, route{sent, meta_only, excluded}, placeholders[], filtered, output_removed, suspects[], model, provider, template_id, stop_reason}
```

- `data_refs`: 같은 실행·대화(`run:{agent}:{run_id}` 또는 `conv:{번호}`)의 자료 보관함 참조 ID만 받는다. 다른 범위의 것이면 422 `invalid_refs`.
- `purpose`: 에이전트에 등록한 목적만 받는다. 다른 목적이면 403 `purpose_not_allowed`.
- 문장틀: 목적마다 정해져 있다.
  - `briefing.compose`: `ops.morning`(기본값)
  - `helpdesk.reply`: `T-LOCKED`, `T-STOPPED`, `T-DORMANT`, `T-PW-EXPIRED`, `T-NO-ACCOUNT`, `T-OK`, `T-PW-FORGOT`, `T-NO-PERM`, `T-FORWARDED`, `T-OUT-OF-SCOPE`, `T-OTHER-PERSON`. 반드시 넣어야 한다.
- `helpdesk.reply`에 `messages`가 있으면 422 `messages_not_allowed`.
- `max_tokens`: 목적별 상한(`[lg.max_tokens]`)까지만 줄일 수 있다. 어댑터는 호출마다 `maxTokens`를 명시한다.

**실패 응답.** 아래 실패에는 `fallback: true`가 붙는다. 에이전트는 모델 없이 결과를 만든다.

| 응답 | 뜻 |
|---|---|
| 503 `llm_disabled` | 차단 스위치가 꺼져 있다 |
| 429 `quota_exceeded` | 한도를 넘었다. `limit`에 넘은 항목이 있다 |
| 503 `llm_unavailable` | 차단기가 열렸으면 `breaker: 열림`, 공급자 호출이 실패했으면 `reason`이 붙는다 |

422 `leak_suspect`에는 `fallback`이 붙지 않는다. 에이전트 글에 그 범위에서 제외된 값이나 메타데이터만 보낸 값의 원값이 보일 때 나고, 감사 기록 `글거름`이 남는다.

**감사.** 모델 호출 시도마다 `LLM호출`을 남긴다. 결과는 다음 중 하나다.

- `성공`
- `공급자실패`: 시간 초과, 5xx, throttling 재시도 소진. 차단기가 이것만 센다.
- `공급자오류`: 권한·검증 오류
- 거절 코드

본문(가림 뒤 프롬프트, 모델 원 응답, 정리한 응답)은 `au_llm_body`에 `HUB_ENC_KEY`로 암호화해 둔다. 본문 해시는 사건 세부의 `body_sha256`에 남고, 본문은 90일 뒤 `AU.BODY.PURGE`가 지운다.

**설정.**

| 설정 | 어디서 | 정한 것 |
|---|---|---|
| 차단 스위치 | `hub.toml`의 `lg.enabled`와 화면 스위치(`lg_switch`) | 둘 다 켬이어야 켜진다. 파일에서 끄면 화면에서 켤 수 없다(409 `switch_locked_by_file`). 화면에서 바꾸면 감사 기록 `스위치`(행위자 사람)가 남는다 |
| 회로 차단기 | `[lg.breaker]` | 5분 동안 10건 이상 부르고 50% 이상 실패하면 10분 동안 열린다. 그 뒤 반닫힘이 되어 시험 호출 하나만 보내고, 성공하면 닫힘, 실패하면 다시 열림이 된다. 상태가 바뀔 때마다 감사 기록 `스위치`(행위자 허브)가 남는다 |
| 한도 | `sy_env` | 에이전트별 `LG_IN.{agent}`·`LG_OUT.{agent}`·`LG_CALLS.{agent}`, 기본값 `LG_*.*`, 직원별 `HD_TURNS_PER_HOUR`. seed는 `lg/seed/s190_lg.py`. 이 값을 바꾸는 화면은 아직 없다 |
| 경로 규칙 | `[lg.route_rules]` | 쓰면 코드의 `ROUTE_RULES`를 덮는다. 도구 결과(`tl/route.py` `active_rules`)와 게이트웨이 ④가 같은 표를 쓴다. ④는 보관할 때의 판정과 지금 규칙 중 더 센 쪽을 쓴다 |

### 실제 Bedrock 확인 (사용자가 직접 한다)

시험은 AWS를 부르지 않는다(stub과 botocore Stubber만 쓴다). 실제 확인은 다음 순서로 **한 번만** 한다.

비용 성격:

- 1~2: 계정 설정 변경이다. 요금은 없다.
- 3: 모델 호출이다. 입력 1,000~2,000토큰, 출력 수백 토큰 안팎이라 몇 센트 이하다. Sonnet 5 서울 리전 요금표로 확인한다.
- VPC 엔드포인트·VPN을 쓰면 시간 요금이 붙는다. 1차 시연은 공개 엔드포인트와 개발 역할로 한다(AI 03 3.3절).

1. **보존 모드를 확인한다**(AI 03 3.5절). 서울 리전에서만 하면 된다.
   ```powershell
   aws login                                            # 단기 자격 증명(장기 액세스 키를 만들지 않는다)
   aws bedrock put-account-data-retention --mode none --region ap-northeast-2
   aws bedrock get-account-data-retention --region ap-northeast-2     # none인지 본다
   ```
   위 하위 명령 이름은 AWS 문서의 데이터 보존 쪽 이름을 따랐다. 실행하기 전에 `aws bedrock help`로 이름을 확인한다.
   결과는 기록에 남긴다. 그 뒤 SCP로 바꾸지 못하게 막는다(AI 03 4절).
2. **개발 역할을 준비한다.** 권한은 `anthropic.claude-sonnet-5` 기본 모델 ARN에 대한 `bedrock:InvokeModel`뿐이고, 세션은 1시간이다. 시연이 끝나면 지운다.
   모델 접근(Model access)에서 Claude Sonnet 5가 서울 리전에 켜져 있는지도 본다.
3. **허브로 한 번 부른다.** `hub.toml`에서 `provider = "bedrock"`으로 바꾼다. `model_id`는 그대로 두고, `endpoint_url`은 비워 둔다(공개 엔드포인트).
   ```powershell
   cd plant/hub/backend
   uv run --env-file demo.env hub reset
   uv run --env-file demo.env hub serve        # 시작 때 hub.toml을 검사한다. 추론 프로필 ID 등이면 여기서 멈춘다
   ```
   에이전트(또는 시험 스크립트)가 `/agent/v1/llm/converse`를 한 번 부른다. 그다음 두 가지를 확인한다.
   - 감사 기록 `LLM호출`의 결과가 `성공`이고 `model_id`가 `anthropic.claude-sonnet-5`인지
   - `ValidationException`(보존 모드·모델 접근 문제)이 없는지
   실패하면 세부의 `error`가 `ValidationException`·`AccessDeniedException`·`credentials` 중 무엇인지 본다.
4. 확인이 끝나면 `provider = "stub"`으로 되돌린다. 개발 역할은 시연이 끝난 뒤 지운다.

생각 기능은 어댑터가 `additionalModelRequestFields = {"thinking": {"type": "disabled"}}`로 명시해 끈다. Sonnet 5는 이 값을 받는다. 3에서 이 값 때문에 `ValidationException`이 나면, 모델 카드의 최신 끄는 방식을 확인해 `providers.THINKING_OFF`를 고친다.
