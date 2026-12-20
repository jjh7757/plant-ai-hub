# AI 허브 (다섯 번째 시스템, 포트 8500)

ERP·PMS·MES·그룹웨어 옆에 서는 AI 계층의 허브다. 설계는 `docs/설계/50-AI/`(00 개요, 01 허브와 게이트웨이, 02 읽기 경로와 에이전트)가 정답이고,
이 문서는 코드가 어디에 있는지만 적는다. 지금은 **AI 계층 1차 순서 0~7**(허브 백엔드·화면, 게이트웨이, 승인 게이트·실행기, 브리핑)까지다. 에이전트는 `plant/agents/`, 운영 도구는 `plant/ops/`, 인프라 코드는 `plant/infra/`.

## 실행

```powershell
cd plant/hub/backend
uv sync                                  # SQL Server는 uv sync --extra mssql
uv run hub reset                         # 스키마 + seed (data/hub.db). 시연 seed 빼기: --no-demo
uv run hub serve                         # http://127.0.0.1:8500  (HUB_DOCS=1이면 /docs)
# HUB_TOML=<경로>를 주면 저장소의 hub.toml 대신 그 파일을 읽는다(점검용 임시 설정). 시작 때 감사 `설정변경`의 해시도 그 파일의 것
uv run hub worker                        # 예약 작업 실행기 (--once 한 번만)
$env:HUB_EXEC_ENC_KEY="…"; uv run hub executor   # 승인 실행기(2초 간격, --once 한 번만). 이 키는 이 프로세스에만 준다
uv run hub job run OPS.MORNING [--since 2026-12-18T00:00:00]   # 예약 작업 하나를 지금 수동 실행
uv run hub agent setup ../../agents/ops_morning/manifest.json --env-file ../../agents/ops_morning/.env   # 시연: 등록·설치, 비밀은 .env에만
uv run hub sync-employees [--full]       # 사원 동기화 지금 한 번 (ERP IF-AI-03)
uv run hub audit verify [--from 2026-12-18]   # 감사 기록 무결성 검사, 실패면 종료 코드 1
uv run hub ifkey issue backup-to-hub     # 받음 계정 키 발급(표준 출력에 키 한 줄)
$env:PLANT_IF_KEY="…"; uv run hub ifkey input hub-to-erp --base-url http://127.0.0.1:8100
uv run hub unlock <사용자ID>
$env:PLANT_IF_KEY="…"; uv run hub demo push-alerts   # 견본 운영 경보(../demo/alerts.json, AI 02 7.2절 ①②③)를 IF-AI-22로. 키는 hub ifkey issue ops-to-hub의 것(수집기와 같은 키)
uv run hub demo load-investigations   # 실습망에서 실제로 조사한 기록(../demo/investigations/*.json)을 DB에 옮겨 싣는다(AI 02 9.7절). --dir D로 폴더를 바꾼다
uv run hub op settle-alerts --reason 시드   # 통지 줄 없는 상 경보에 `시드처리` 줄을 넣어 OP.ALERT.NOTIFY가 보내지 않게 한다(시연 시드 끝 단계). 화면 알림은 만들지 않고 감사 `경보통지생략` 한 줄
uv run pytest
```

- AI 계층 시연 절차 전체(AI 02 7절, 다섯 시스템·SQL Server·사내 모델·메일 중계·백업·헬프데스크): 저장소 루트에서 `python plant/tools/live_ai_demo.py`
  (`plant/docs/실연동-점검.md` 4.9절).

- 시연: `uv run --env-file demo.env hub reset`(DB `data/hub_demo.db`, 기준일 2026-12-18). 네 시스템과 잇는 점검은 `live.env`와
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
| `HUB_EXEC_ENC_KEY` | 승인 실행기(`hub executor`)와 `hub ifkey input hubx-to-*`만. `serve`·`worker`는 환경에 있으면 지우고 시작한다 |

SQL Server(`plant/db/init.sql`, `plant/docker-compose.yml`): DB `hub`, 로그인 `hub_owner`(db_owner, `HUB_OWNER_DATABASE_URL`, `reset`만),
`hub_app`(런타임, 읽기·쓰기·실행, DDL 없음), `hub_exec`(승인 실행기). `hub reset`이 표를 만든 뒤 `hub_app`에 `au_event`·`au_anchor`
UPDATE·DELETE DENY를 걸고, `hub_exec`에는 다음만 준다(`hub/cli.py`의 `MSSQL_PERMISSIONS`): 실행 계정만 보이는 보기 `v_exec_account` 읽기,
`au_event` 읽기·추가(고치기·지우기 DENY), `ap_request` 읽기와 상태·실행 칸(`ap/models.py` `EXEC_COLUMNS`)만 UPDATE, `if_log` 읽기·추가, `sy_minor_code` 읽기.

## 모듈

| 약칭 | 하는 일 | 표 |
|---|---|---|
| `sy` | 로그인(ERP에서 옮김)·그룹·설정 링크·사원 동기화·코드·환경설정·예약 작업 | `sy_emp` `sy_user` `sy_group` `sy_group_member` `sy_session` `sy_mfa_challenge` `sy_login_log` `sy_setup_link` `sy_pw_history` `sy_notice` + 공용 표 |
| `ifm` | 연동 계정·대기열·기록, 키 설치(`keys.py`, 실행 계정 키 분리) | `if_account`(+`key_wrap`) `if_outbox` `if_log` |
| `ag` | 에이전트 등록·설치(=동의)·비밀·토큰·위임·대화, 에이전트 API, 사람 API | `ag_agent` `ag_install` `ag_token` `ag_conversation` `ag_turn` `ag_delegation` |
| `tl` | 도구 정의·실행, 등급·출처 거르기와 가명 토큰(`route.py`), 네 시스템 호출(`peers.py`) | `tl_tool` `tl_item` `tl_alias` |
| `au` | 감사 기록 해시 사슬·앵커·무결성 검사, IF-AI-23 | `au_event` `au_anchor` `au_llm_body` |
| `op` | 백업 결과·운영 경보·지금 상태 수신(IF-AI-21·22·24), 상 경보 즉시 알림(`services.py`), 모니터링 자료(`monitor.py`), 경보 조사 건(`investigate.py`, 심각도 상과 DB 로그·디스크 용량 `중` 경보), 기록 `용량`(IF-AI-25, AI 11), 조치 `로그백업`·`파일정리`(IF-AI-32), 옮겨 실은 조사 기록(`archive.py`), 조사 화면의 구성 그림(`path.py`), 할 일(`todo.py`), 조치(`actions.py`), 조사 체험(`drill.py`, `HUB_DRILL_PER_DAY`로 켠 서버만), 승인된 작업 목록과 조사 결론의 확인(`works.py`, AI 17), 사고 서버의 프로세스를 적용된 시스템 구성과 견주는 프로그램 대조(`programs.py`, AI 18, `[lg.investigate] program_check`) | `op_work` `op_backup_run` `op_alert` `op_alert_notice` `op_check` `op_check_log` `op_check_report` `op_investigation` `op_investigation_alert` `op_investigation_archive` `op_action` `op_drill` |
| `lg` | LLM 게이트웨이: 차단 스위치·한도·자료 조립·에이전트 글 거르기·프롬프트·회로 차단기·공급자 어댑터(stub·bedrock·anthropic·사내 openai_compat)·출력 정리, 사내 모델 반입 심사(`intake.py`) | `lg_switch` `lg_breaker` `lg_quota` `lg_scope_pin` `lg_model` (+ `au_llm_body`) |
| `ap` | 승인 게이트: 제안 검사·확인 버튼·메일 인증번호·승인 건·승인(2단계 인증)·반려·취소·만료·결과 알림(`services.py`, `api.py`), 승인 실행기(`executor.py`) | `ap_request` |
| `bf` | 아침 점검 결과 보관, 저장 뒤 가명 토큰 되돌리기(그 실행 범위만)·IT-OPS 메일·감사 `브리핑발송`(`services.py`), 예약 작업 `OPS.MORNING`(`jobs/`) | `bf_briefing` |
| `sg` | 시스템 그래프(AI 10): IF-AI-29 받기·검사·`graph_hash` 재계산, 판 보관(본문 암호화)·`대기`→`적용`→`지난`, 조회 도구 `sys.*`(`tools.py`), 설정 `[sg]`(`config.py`), 예약 작업 `SG.GRAPH.PURGE`(`jobs/`). 설명은 아래 "시스템 그래프(10)" | `sg_graph` |
| `kb` | 지식 검색(AI 16): kb-pack 싣기(`pack_hash` 재계산·카드 주입 의심 검사)·`대기`→`적용`→`지난`(실은 사람 ≠ 적용한 사람), 글자 검색(`search.py`, `plant/tools/kb/plantkb/search.py`의 복사본), 조회 도구 `kb.search`(`tools.py`)와 2단계 `kb.related`(`related.py`, 관계 조회 `graph.py`는 `plantkb/graph.py`의 복사본), 조사에 붙이기(`invest.py`), 설정 `[kb]`(`config.py`), 적용 API(`screen_api.py`). 설명은 아래 "지식 검색(16)" | `kb_release` `kb_doc` `kb_graph` `kb_edge` `kb_pair` |
| `rt` | RT 필름 선판독 중계(AI 09): IF-AI-26 받기, 모델 확인·등급·차단 스위치, IF-AI-28 영상 가져오기, 사내 판독 서버 호출, IF-AI-27 보내기, 모델 반입(`intake.py`), 예약 작업 `RT.PREREAD`(`jobs/`) | `rt_req` `rt_img` (+ `lg_switch` `rt` 줄, `lg_model`) |

## 주소

- 사람: `/api/v1/auth/{login,mfa,setup,password,logout,me}`, `/api/v1/ag/agents[/{cd}/{install,suspend,resume,retire,secret}]`(IT-OPS),
  `/api/v1/au/verify`(IT-OPS·AUDIT), `/api/v1/lg/{status,switch}`(IT-OPS), `/api/v1/lg/models[/{cd}[/{mfa,approve,stop,retire}]]`(IT-OPS, 사내 모델 반입), `/api/v1/hd/conversations[/{id}/{messages,close}]`(직원),
  승인 게이트 `/api/v1/hd/turns/{turn_id}/{request,confirm}`·`/api/v1/hd/requests[/{no}/cancel]`(직원),
  `/api/v1/ap/requests[/{no}[/{conversation,mfa,approve,reject}]]`(IT-OPS, 아래 절).
- 생존 확인: `GET /api/v1/health`(웹만 본다, 고정 `{"status": "ok"}`)과 `GET /api/v1/health/db`(AI 25 2.3절). 후자는 앱이 쓰는 DB 연결로 `SELECT 1`을 3초 안에 묻고 성공이면 200 `{"status": "ok", "db": "ok"}`, 실패·시간 초과면 503 `{"status": "fail", "db": "fail"}`을 준다. 오류 글·접속 정보는 싣지 않고, 로그인이 필요 없고, 감사·연동 기록을 남기지 않는다(세션을 열지 않고 엔진으로 직접 묻는다). 구현은 `plant_common/health.py`.
- 화면용 읽기: `/api/v1/{sy,bf,op,au,lg,ag,hd}/…`(`hub/modules/*/screen_api.py`, 아래 "화면" 절). 화면 앱은 `/`.
- 에이전트: `/agent/v1/token`, `GET /agent/v1/tools`, `POST /agent/v1/tools/{tool_cd}`, `/agent/v1/llm/converse`(게이트웨이, 아래 절),
  `/agent/v1/briefings`, `/agent/v1/investigations`, `/agent/v1/conversations/{id}/reply`. 허브 → 에이전트는 `POST {call_url}/turn`·`/event`(헤더 `X-Hub-*` 서명).
- 연동 수신: `POST /if/v1/hub/ops/backup-runs`(IF-AI-21, `backup-to-hub`), `POST /if/v1/hub/ops/{alerts,status,records,graph}`(IF-AI-22·24·25·29, `ops-to-hub`),
  `GET /if/v1/hub/audit/anchors?after_seq=`(IF-AI-23, `backup-to-hub`).
  `POST /if/v1/hub/rt/requests`(IF-AI-26, `mes-to-hub`).
- 송신: `hub-to-{erp,pms,mes,gw}`(IF-AI-01·02, ERP는 03, MES는 영상 가져오기 IF-AI-28도), `hubx-to-*`(IF-AI-11·12, 승인 실행기만), `hubr-to-mes`(IF-AI-27, RT 선판독 결과).

## 화면 (`plant/hub/frontend`)

React 19 + Vite + Tailwind, 공용 틀 `@plant/ui`(로그인 상태·API 클라이언트·대화상자)를 쓴다. 허브에는 화면 정의 API가 없어서
01 7절 화면을 따로 만들었다. 화면 주소는 경로 꼴이다(설정 링크가 `/setup#토큰`이다). 백엔드가 `frontend/dist`를 `/`에서 주고,
`/api`·`/agent`·`/if` 밖의 모든 경로에 `index.html`을 준다(`hub/main.py` `mount_frontend`).

```powershell
cd plant
npm run build:hub        # tsc + vite build → hub/frontend/dist (허브가 / 에서 제공)
npm run dev:hub          # http://127.0.0.1:5500, /api 는 8500으로 넘긴다
npm run test:hub         # vitest(화면 계산 함수)
```

| 주소 | 화면 | 누가 | 쓰는 API |
|---|---|---|---|
| `/login`, `/setup#토큰` | H01 로그인·2단계 인증·첫 비밀번호 | 전원 | `auth/{login,mfa,setup,logout,me}` |
| `/dashboard` | H02 대시보드 | IT-OPS | `sy/dashboard` |
| `/monitor` | H14 모니터링(숫자·시간대별 상태·그래프·진행 중인 이상, 1분마다 갱신) | IT-OPS | `op/monitor` |
| `/investigations[/{seq}]` | H15 경보 조사(조사 기록·조사한 경보·근거, 원인 판정) | IT-OPS | `op/investigations[/{seq}[/verdict·/actions]]`, `op/actions/{번호}`. 첫 쪽은 구성 그림(`path`)과 바로 실행하는 조치(AI 02 9.8절). 옮겨 실은 기록은 목록 `archive`(참·거짓), 상세 `archive`(출처·메모·사례·뽑은 시각·실은 시각, 아니면 null) |
| `/briefings[/{seq}]` | H03 아침 점검 결과 | IT-OPS | `bf/briefings[/{seq}]` |
| `/approvals[/{no}]` | H07 승인함 | IT-OPS | `ap/requests…` (승인은 [인증번호 받기] → [승인] 두 단계) |
| `/agents[/{cd}]` | H04·H05 에이전트 관리·설치 | IT-OPS | `ag/agents…`, `ag/tools` |
| `/models[/{cd}]` | H13 사내 모델 | IT-OPS | `lg/models[/{cd}[/{mfa,approve,stop,retire}]]` (메뉴는 서버가 아직 주지 않아 화면이 게이트웨이 아래에 끼운다) |
| `/gateway` | H06 게이트웨이 | IT-OPS | `lg/status`, `lg/switch`, `lg/rules` |
| `/audit` | H08 감사 기록 | IT-OPS·AUDIT | `au/events…`, `au/status`, `au/verify` |
| `/ops` | H09 운영 자료 | IT-OPS | `op/backup-runs`, `op/alerts` |
| `/works` | 승인된 작업(AI 17): 목록·등록·승인·취소. 등록한 사람은 승인할 수 없다 | 사번 있는 IT-OPS(관리자는 보기만) | `op/works[/{work_seq}/{approve,cancel}]` |
| `/helpdesk[/{id}]` | H10 헬프데스크 | EMP·EXT·IT-OPS 본인(사번 있는 사람) | `hd/agents`, `hd/conversations…`, `hd/turns/{id}/{request,confirm}`, `hd/requests…` |
| `/notices` | 알림함 | 전원 | `sy/notices…` |

- 모양은 모든 화면이 같다. 색·치수·구성은 Grafana에서 옮겼고(`frontend/THIRD_PARTY.md`) `src/grafana-theme.css`·`src/index.css`가 공용 틀의 색 이름을 허브에서만 덮어쓴다.
  경보 조사 화면(`/investigations`)만 예외로 범위 클래스 `.cs` 아래 Cloudscape 라이트 값(`src/cloudscape-theme.css`, `src/cloudscape.css`)으로 그린다(설계 29번). 토큰 CSS는 `node tools/cloudscape-tokens.mjs <index-visual-refresh.json>`로 다시 만든다.
  목록을 누르면 상세 화면으로 들어가고 위쪽 이동 경로로 돌아온다. 대시보드와 모니터링만 패널을 쓰고, 나머지는 상자 없이 제목과 표로 나눈다.
  상태는 점과 글로 쓴다. 화면 번호(H02 등)와 설계서 절 번호는 화면에 내지 않는다.
- 첫 화면에는 판단에 필요한 것만 두고 나머지는 탭·펼침에 넣는다. 화면과 메일의 글은 제목은 명사로, 문장은 "~합니다"로 쓴다.
  서버 코드값(`요청됨`·`맞음` 등)은 바꾸지 않고 `src/lib/status.ts`의 `label`이 화면의 말로 바꾼다.
- 메뉴는 서버가 그룹으로 정한다(`GET /api/v1/sy/me`의 `menu`). 메뉴에 없는 주소를 열면 첫 화면으로 보내고, API도 403이다.
- H03은 서버가 되돌린 본문(`shown`)을 먼저 보이고 [저장된 본문(가명)] 탭으로 바꿔 볼 수 있다. 대응표가 지난 뒤(24시간)에는 토큰이 그대로 보인다.
  모델 의견 표시는 에이전트가 `model: true`를 단 구역에만 붙는다(대체 경로의 "[모델 의견] 모델 의견을 생략했습니다" 구역은 표시하지 않는다).
- H07은 근거(요청 시점 계정 상태·재직)와 에이전트 의견(참고용)을 따로 보인다. [직원 대화 열기]는 확인을 받고 열며 `본문열람`이 남는다.
- H04·H05의 비밀(설치 때 처음·재발급)은 한 번만 보이는 창에 띄우고, 복사하지 않고 닫으면 한 번 더 묻는다.
- H08의 [모델 호출 본문 열기]는 확인을 받고 `POST …/llm-body`로 연다(`본문열람`).
- H10은 보낸 뒤 2초마다 15번까지 대화를 다시 읽어 에이전트 답을 기다린다(답은 에이전트가 따로 올린다).
- H14와 알림 수의 자동 갱신은 `auto=1`을 붙여 부른다. 서버가 세션의 마지막 접근 시각을 되돌리므로 30분 세션이 늘어나지 않는다(`sy/login.py` `undo_access`).
- H11(사용자·그룹)·H12(연동 관리)는 아직 없다.

**화면용 읽기 API**(`hub/modules/*/screen_api.py`). 기존 API의 동작은 바꾸지 않았다.

| 주소 | 누가 | 하는 일 |
|---|---|---|
| `GET /api/v1/sy/me` | 로그인한 사람 | 사용자·그룹·메뉴·`can_approve`(사번 있는 IT-OPS)·안 읽은 알림 수 |
| `GET /api/v1/sy/notices?unread=`, `POST /api/v1/sy/notices/{seq}/read` | 로그인한 사람 | 나에게 온 것 + 내 그룹에 온 `sy_notice`. 읽음 표시(그룹 알림은 한 번) |
| `GET /api/v1/sy/dashboard` | IT-OPS | H02 (`tl.tools.hub_status_data`를 함께 쓴다) |
| `GET /api/v1/bf/briefings?from=&to=`, `GET /api/v1/bf/briefings/{seq}` | IT-OPS | 저장된 본문과 되돌린 본문, 근거 항목(에이전트에게 준 값을 되돌려 보인다. 제외 항목의 원값은 보이지 않는다) |
| `GET /api/v1/op/backup-runs?days=&kind=&target=`, `GET /api/v1/op/alerts?days=&min_severity=` | IT-OPS | 백업·복구 시험, 경보(견본·주입 의심 표시) |
| `GET /api/v1/au/events?event=&actor=&agent_cd=&from=&to=&before_seq=&limit=`, `GET /api/v1/au/events/{seq}`, `GET /api/v1/au/status` | IT-OPS·AUDIT | 감사 기록 조회·세부·무결성 상태 |
| `POST /api/v1/au/events/{seq}/llm-body` | IT-OPS·AUDIT | 모델 호출 본문을 풀어 보인다. 감사 `본문열람` |
| `GET /api/v1/lg/rules` | IT-OPS | 지금 경로 규칙과 출처(보기만) |
| `GET /api/v1/ag/tools`, `GET /api/v1/ag/agents/{cd}` | IT-OPS | 도구 목록, 에이전트 상세(매니페스트·설치 기록. 비밀은 싣지 않는다) |
| `GET /api/v1/hd/agents`, `GET /api/v1/hd/conversations` | 사번 있는 직원 | 쓸 수 있는 대화 에이전트, 내 대화 목록(글 없음) |

## 예약 작업

| 처리 이름 | 언제 | 하는 일 |
|---|---|---|
| `SY.EMP.SYNC` | 매일 05:30 | ERP IF-AI-03 → 사용자 만들기·멈추기·되살리기, 설정 링크 |
| `AU.ANCHOR` | 매시 정각 | 마지막 사건 해시를 `au_anchor`에 남긴다(백업 서버가 IF-AI-23으로 가져간다) |
| `AU.VERIFY` | 매일 00:20 | 어제 00:00부터 해시 사슬·앵커·백업 구역 사본 대조 |
| `AU.BODY.PURGE` | 매일 03:00 | 모델 본문(90일)·자료 보관함·가명 토큰(24시간)·지난 토큰 정리 |
| `OPS.MORNING` | 매일 07:30 | `ops_morning`에 `POST {call_url}/run`(서명)을 통지한다. 에이전트가 판정해 `/agent/v1/briefings`로 올리면 허브가 저장하고 IT-OPS에게 메일을 보낸다(`HUB_SMTP_HOST`가 있으면 사내 중계, 없으면 `mail.log`). 에이전트가 없거나 꺼져 있으면 작업이 실패로 남는다 |
| `OP.ALERT.NOTIFY` | 1분마다 | 심각도 상 경보(견본 제외, 용량 `중` 경보는 조사만 하고 알리지 않는다)를 IT-OPS에게 화면 알림·메일로 한 번 알린다. 한 시간 `OP_ALERT_MAIL_PER_HOUR`(6)통까지, 넘으면 모아서 보낸다(감사 `경보발송`, AI 02 4.5절). 이어서 **다시 알림**(AI 23 2절): 받은 지 `renotify_min`(30)분이 지났는데 아직 아무도 읽지 않은 `긴급경보` 알림을 종류 `긴급경보(다시)` 화면 알림과 `[다시 알림]` 메일로 다시 알린다(원래 알림당 `renotify_max`(2)번, 새 표 없이 본문 `of`로 센다). 알림을 읽음·묶음 경보가 모두 복구됨·모두 사람이 판정함·24시간 지남이면 멈추고, 메일은 위 한도를 같이 쓴다(새 경보 메일이 먼저, 한도에 닿으면 화면 알림만 남기고 메일은 다음 차례). 설정은 `hub.toml [op.notify]`(`renotify`·`renotify_min` 5~1440·`renotify_max` 0~10, 0이면 끔, 파일로만, 어기면 허브가 뜨지 않는다) **경보 폭주의 원인 표시**(AI 25 1절): `hub.toml [op.storm] depends = { 공용기반 = ["자산", …] }`(이름은 경보의 `asset` 칸, 기본 빈 표 = 꺼짐)를 적으면, 한 알림 묶음에 공용 기반(예: `mssql`)의 상 경보와 그에 기대는 자산의 상 경보가 함께 올 때 메일 제목을 "`<공용 기반 경보>` 외 N건(영향으로 보이는 경보 M건)"으로 하고 본문에서 공용 기반을 맨 앞, 영향으로 보이는 경보를 그 다음 따로 적는다. 화면 알림 제목도 같고 본문 JSON에 `roots`·`affected`(경보 번호)가 더해진다. 다시 알림도 같은 규칙이다. 경보를 지우거나 늦추지 않는다. 공용 기반 경보가 이 묶음에 없고 앞 묶음에서 이미 알렸는데 아직 복구되지 않았으면(`metrics.level`, 다시 알림과 같은 판정) 기대는 경보에 "앞서 알린 `<공용 기반>` 경보의 영향으로 보입니다" 한 줄만 붙는다. 자기 자신에게 기대기·같은 자산을 두 공용 기반에 넣기·이름 규칙(글자·숫자와 `. : / @ -`)을 어기면 허브가 뜨지 않는다 |
| `OP.ALERT.INVESTIGATE` | 1분마다 | 상 경보(견본 제외)를 조사 건으로 묶어 실행 방식 `경보` 에이전트에 `POST {call_url}/run`(서명)을 통지한다. 30분 안에 결과가 없거나 세 번 부르지 못하면 실패로 닫는다. 한 시간 `OP_INVESTIGATE_PER_HOUR`(6)건까지. 설치한 경보 에이전트가 없으면 아무것도 하지 않는다(AI 02 9절) |
| `RT.PREREAD` | 1분마다 | RT 선판독: 대기 영상 최대 10장을 판독(IF-AI-28 → 판독 서버)하고 끝난 요청의 결과를 IF-AI-27로 보낸다. 아래 "RT 선판독(09)" |
| `SG.GRAPH.PURGE` | 매일 00:50 | `[sg] keep_days_past`(90)일 지난 `지난` 시스템 그래프 판을 지운다. 대기·적용 판은 지우지 않는다 |
| `OP.CHECK.PURGE` | 매일 00:40 | `OP_CHECK_LOG_DAYS`(14)일 지난 점검 이력 `op_check_log`를 지운다 |
| `OP.WATCH` | 5분마다 | 허브 감시(AI 22): 수집기 보고가 15분 넘게 없는 것, 허브 예약 작업이 주기의 3배(+여유 5분) 넘게 정상 실행되지 않은 것(꺼 둔 작업 제외), 백업 실패·전체 백업 24시간 초과를 점검 ID `hub:…`의 `상` 경보로 만든다. 넷째로 **외부 업체 원격 접속**(AI 23 3절): 기록 종류 `로그인`·`host` = `remote_gateway`·`action` 성공인 줄의 계정이 `remote_accounts`에 있고 그 시각을 덮는 승인된 작업(`op/works.py`와 같은 조건)이 없으면 로그인 한 줄당 `상` 경보 한 건(출처 사건 ID `hub:remote:<계정>|상|<초>`, 같은 로그인은 한 번만, 복구 경보 없음, 한 번에 20건)을 만든다. 기록의 계정은 가명이 아닌 원래 계정으로 저장되어 설정의 계정과 그대로(대소문자 무시) 견준다. 다섯째로 **승인 없는 설정 변경**(AI 24 1절): 지난 `change_lookback_min`분의 기록 종류 `변경`(`추가`·`삭제`·`수정`, 컨테이너 시작·중지는 제외)이고 `host`가 `change_hosts`에 있는 줄을 (서버, 파일, 기록 시각)으로 묶어, 그 시각을 덮는 승인된 작업도, 허브가 승인해 실행한 조치(`op_action`의 `설정복구`·`서비스재시작` 성공 건, 대상 `target` = 서비스 이름 = 서버 이름, 조치가 도는 동안이거나 끝난 뒤 `change_action_grace_min`분 안)도 없으면 한 묶음당 `상` 경보 한 건(출처 사건 ID `hub:change:<서버>/<파일>|상|<초>`, 복구 없음, 한 번에 20건)을 만든다. 경보에 바뀐 줄 내용은 싣지 않는다. 여섯째로 **백업 대상 누락**(AI 24 2절): 지난 24시간 점검 `sql:<DB>:…`(`sql:conn` 제외)에 보인 DB가 백업 대상(`monitor.BACKUP_TARGETS`, 이름이 DB 이름과 같다)에도 `backup_ignore_dbs`에도 없으면 점검 `hub:backup-scope:<DB>`를 `중`으로 둔다(상태가 바뀔 때만 한 건, 풀리면 `정보` 한 건, 즉시 메일 없음). 상태가 바뀔 때만 만들고(복구는 `정보` 한 건), `OP.ALERT.NOTIFY`가 IT-OPS에게 바로 알리며 조사 건은 열지 않는다. 판정은 화면(`op/monitor.py`)과 같은 함수를 쓴다. 허브나 작업 실행기 전체가 멈추면 이 작업도 멈춘다. 설정은 `hub.toml [op.watch]`(`enabled`·`collector`·`jobs`·`backups`·`job_late_factor`·`job_grace_min`·`remote_accounts`(기본 빈 목록, 비면 원격 접속 판정은 돌지 않는다)·`remote_gateway`(`remote`)·`remote_lookback_min`(60, 5~1440)·`change_hosts`(기본 빈 목록, 비면 설정 변경 판정은 돌지 않는다)·`change_lookback_min`(60, 5~1440)·`change_action_grace_min`(10, 0~120)·`backup_scope`(기본 켜짐)·`backup_ignore_dbs`(기본 빈 목록), 파일로만, 어기면 허브가 뜨지 않는다). 이미 만든 DB에는 `hub reset` 또는 작업 행 추가가 필요하다 |
| `OP.ACCOUNTS` | 매일 06:30 | 퇴직자 계정 대조(AI 26): `sy_emp`의 재직구분 `퇴직`이고 ERP에서 바뀐 시각(`src_changed_at`)이 `retired_grace_hours`(기본 30시간)보다 오래되고 `retired_lookback_days`(기본 365일) 안인 사람의 사번을, `systems`(기본 erp·pms·mes·gw)마다 IF-AI-04(`POST /if/v1/{sys}/ai/accounts/retired`, 200명씩, 읽기 계정 `hub-to-{sys}`, `tl/peers.py`)로 묻는다. 계정이 있고(`exists`) 상태가 `중지`가 아니면(`사용`·`잠김`) 점검 `hub:retired:<시스템>:<사번>`을 `상`으로 둔다(상태가 바뀔 때만 한 건, 멈추거나 사라지거나 재직으로 돌아오면 `정보` 한 건, `watch.last_levels`·`watch._add`와 같은 규칙). 마지막 로그인이 ERP에서 바뀐 시각보다 뒤면 `detail`에 "퇴직 처리 뒤 로그인 기록이 있습니다"를 더한다. `user_ref`에 사번만 두고 이름은 싣지 않으며, 조사 건은 열지 않는다(`hub:` 출처). 한 시스템을 읽지 못하면 그 시스템 판정은 건너뛰어 이전 상태를 두고 `hub:retired:<시스템>:read`를 `중`으로 알린다(다음에 읽히면 복구). 허브는 알리기만 하고 계정을 멈추지 않는다. 설정은 `hub.toml [op.accounts]`(`enabled`·`systems`·`retired_grace_hours` 1~720·`retired_lookback_days` 1~3650, 파일로만, 어기면 허브가 뜨지 않는다). 연동 계정 `hub-to-{erp,pms,mes,gw}`의 허용 인터페이스에 IF-AI-04가 있어야 한다(시드는 넣어 둔다. 이미 만든 DB는 `hub reset` 또는 계정·작업 행 추가). |
| `OP.RECON` | 매일 06:40 | 시스템 간 문서 대사(AI 28 1.3절): 제조 연동 두 흐름 `wo`(작업지시 ERP → MES)·`result`(생산실적 MES → ERP)의 보낸 쪽 S·받은 쪽 R 문서 목록을 IF-AI-09(`POST /if/v1/{erp,mes}/ai/docs`, 읽기 계정 `hub-to-{sys}`, `tl/peers.py`)로 받아 견준다. 창은 `[지금 − lookback_days, 지금 − grace_min]`이고 S에는 이 창으로, R에는 시작을 하루 당기고(31일 상한) 끝은 지금으로 묻는다. **빠짐**: S에 있고 R에 없는 키를 R에 키로 다시 묻고(200개씩) 그래도 없으면(작업지시는 S 상태 `취소` 제외). **순번 뒤짐**: 양쪽 순번이 정수이고 S > R. **남음**: R에 있고 기준 시각이 창 안인데 S에 키로 물어도 없고 R 상태가 `취소`가 아닌 것. 흐름·종류마다 점검 `hub:recon:<흐름>:missing|seq|extra`를 `중`으로 둔다(상태가 바뀔 때만 한 건, 0건으로 돌아오면 `정보` 한 건, 이상이 이어지는 동안 건수가 바뀌어도 다시 만들지 않음, `watch.last_levels`·`watch._add`와 같은 규칙). `metrics`에 `count`와 앞 20개 `keys`를 싣고 번호·상태·순번 말고는 읽지도 싣지도 않으며, 조사 건은 열지 않는다(`hub:` 출처). 한쪽이 응답하지 않거나 `truncated`면 그 흐름 판정은 건너뛰어 이전 상태를 두고 `hub:recon:<흐름>:read`를 `중`으로 알린다(다음에 읽히면 복구, 작업 결과는 `경고`). 허브는 알리기만 하고 다시 보내지 않는다. 설정은 `hub.toml [op.recon]`(`enabled`·`flows` 기본 `["wo", "result"]`(비울 수 없음)·`lookback_days` 1~31(7)·`grace_min` 10~1440(120), 파일로만, 어기면 허브가 뜨지 않는다). `hub-to-erp`·`hub-to-mes`의 허용 인터페이스에 IF-AI-09가 있어야 한다(시드는 넣어 둔다. 이미 만든 DB는 `hub reset` 또는 계정·작업 행 추가). |
| `AP.EXPIRE` | 5분마다 | 2시간 지난 `요청됨`을 `만료`(감사 `만료`), 30분 지난 대기를 IT-OPS에게 한 번 다시 알림 |
| `AP.NOTIFY` | 1분마다 | 끝난 승인 건의 결과를 요청자 화면 알림·메일, 대화의 허브 턴, 에이전트 `POST {call_url}/event`로 알린다(한 번) |

아침 점검 에이전트는 `plant/agents/ops_morning/`, 경보 조사 에이전트는 `plant/agents/incident/`(README 참고). 2026-12-13 전에 만든 허브 DB에는 조사 표와 코드값이 없다. `hub reset`으로 다시 만든다(모든 자료가 지워진다).

## 승인 게이트와 승인 실행기 (순서 5)

설계는 AI 01 5절(승인 건·규칙·실행기), 02 5.1절(헬프데스크 흐름). 코드는 `hub/modules/ap/`.

**흐름.**

1. 에이전트는 reply에 `proposal {kind: unlock·password_reset(=계정잠금해제·비밀번호재설정), system: erp·pms·mes·gw, emp_no?}`를 붙일 뿐이다.
   대상은 허브가 대화 상대 사번으로 채운다. 대상을 넣었는데 대화 상대(사번 또는 그 대화의 가명 토큰 `P001`)가 아니면 422 `proposal_target_mismatch`,
   다른 종류·시스템·칸이면 422 `invalid_proposal`.
2. 허브가 그 턴에 확인 버튼을 그린다(`GET /api/v1/hd/conversations/{id}`의 `turns[].button {label, kind, system, turn_id, request}`).
3. 직원 본인이 버튼을 누른다(`POST /api/v1/hd/turns/{turn_id}/request`). 같은 대상·종류의 열린 건(요청됨·승인·실행중)이 있으면
   `{existing: true, approval_no}`를 돌려주고, 없으면 그 턴에 묶인 메일 인증번호를 보낸다.
4. 인증번호를 넣으면(`…/confirm {code}`) 허브가 다시 확인한다.
   - ERP 재직: 동기화본(`sy_emp`)과 ERP IF-AI-02의 `employment`. 아니면 403 `not_employed`, ERP를 못 보면 503 `system_unavailable`.
   - 그 시스템 계정 상태: IF-AI-02. 잠금 해제는 잠김만, 재설정은 사용·잠김만. 아니면 409 `not_locked`·`not_allowed`.
   - 통과하면 승인 건 `A-YYYYMMDD-NNN`(채번 `AP_NO`)을 만들고, 감사 `승인요청`, IT-OPS 화면 알림, 대화에 허브 턴을 남긴다.
     거절도 `승인요청`에 결과 코드로 남는다.
5. IT-OPS가 승인한다(사번이 있는 IT-OPS만, `hubadmin`은 안 된다).
   - 요청자 본인은 승인·반려할 수 없다(403 `self_approval`).
   - 승인마다 그 건에 묶인 인증번호를 다시 받는다(`…/mfa` → `…/approve {code}`). 로그인 때의 2단계 인증으로 대신하지 않는다.
   - 승인 직전에 IF-AI-02로 다시 본다. 이미 풀렸으면 `취소`(사유 "이미 해결", 감사 `취소`)하고 409 `already_resolved`를 돌려준다.
6. `hub executor`가 2초마다 `승인` 건을 조건부 UPDATE로 `실행중`으로 집는다. 그리고 `hubx-to-{sys}`로 IF-AI-11·12를 **한 번** 부른다(서명 v2).
   결과는 `실행됨` 또는 `실행실패`(시스템 응답 코드·메시지)이고, 감사 `실행`·`실행실패`가 남는다. 다시 부르지 않는다.
7. 작업자의 `AP.NOTIFY`가 결과를 알린다: 요청자 화면 알림(`sy_notice`)·메일, 대화의 허브 턴, 에이전트 `POST {call_url}/event`.
   `/event` 본문은 `{event: "approval.resolved", conversation_id, approval_no, kind, system, state, result_code}`이고 사번은 없다.
   실행 실패는 IT-OPS에게도 알린다. 반려·만료·취소도 같은 길로 알린다.

**상태.**

```
요청됨 ─승인(IT-OPS, 2FA)─▶ 승인 ─(실행기)─▶ 실행중 ─▶ 실행됨 / 실행실패
  ├─ 반려(IT-OPS)   ├─ 만료(2시간, AP.EXPIRE·승인 시도 때)   └─ 취소(요청자, 또는 승인 직전 "이미 해결")
```

**실행기를 나눈 이유와 권한.** 실행 계정 키는 `HUB_EXEC_ENC_KEY`로만 풀린다.
`serve`·`worker`는 이 키를 지우고 시작하고, 서버 송신 길(`tl/peers.py`)은 `hubx-to-*`를 거부한다. 실행기는 받는 포트가 없다.

실행기는 결과 알림을 하지 않는다. 알림에는 `sy_notice`·`ag_turn` 쓰기 권한과 에이전트 서명 키(`HUB_ENC_KEY`)가 필요한데,
`hub_exec`에 그 권한을 주지 않으려고 알림은 작업자(`AP.NOTIFY`)가 맡았다.

실행 중에 실행기가 죽으면 그 건은 `실행중`으로 남는다. 재시도가 없으므로 IT-OPS가 대상 시스템에서 결과를 확인한다.

**환경설정.** `AP_EXPIRE_MIN`(120), `AP_REMIND_MIN`(30). seed는 `ap/seed/s200_ap_codes.py`(코드 1050 승인상태·1051 조치종류, 작업 둘).

**실제 확인(2026-12-12).** ERP·PMS·허브를 SQLite 점검 DB와 별도 포트로 띄워 한 번 돌렸다. 짝짓기는 `pair_systems.run_ifkey`로 했다.

- 김도윤(150012)이 PMS 로그인을 5회 틀려 잠겼다.
- 대화에서 `account.status`가 잠김을 보였다. 남의 사번 제안은 422였다.
- [PMS 잠금 해제 요청] → 인증번호 → `A-20261219-001`이 만들어졌다.
- 서동민(120015)이 2단계 인증 뒤 승인했다.
- `hub executor --once`가 실행했다(`실행됨`). PMS `sy_audit_log`에 행위자 `연동:hubx-to-pms(승인 A-20261219-001)`가 남았다.
- `AP.NOTIFY` 뒤 대화에 "잠금이 풀렸습니다"가 남고, 에이전트 `/event`가 갔다. PMS 로그인은 200이었다.
- `hub audit verify`를 통과했다.

## LLM 게이트웨이 (순서 3)

설계는 AI 01 4.2~4.5절. 코드는 `hub/modules/lg/`.

| 파일 | 하는 일 |
|---|---|
| `gateway.py` | 처리 순서 ①~⑪, 차단 스위치, 회로 차단기, 한도 |
| `config.py` | `hub.toml [lg]` 읽기와 검사. 맞지 않으면 **허브가 뜨지 않는다** |
| `providers.py` | `stub`(결정적 응답, 시험·오프라인 시연의 기본), `bedrock`(boto3 Converse), `anthropic`(Anthropic API Claude Opus 5.5, 시연 전용), 단계별 조사는 `gemini`도 |
| `templates.py` | 목적별 머리말과 문장틀 |
| `sanitize.py` | 데이터 구획 감싸기, 누출 대조, 출력 정리 |
| `api.py` | IT-OPS용 `GET /api/v1/lg/status`, `POST /api/v1/lg/switch` |

**요청과 응답.** 요청은 `POST /agent/v1/llm/converse`이고 본문은 다음과 같다. 도구 `llm.converse`로 불러도 같다.

```
{purpose, template_id?, messages[], data_refs[], max_tokens?, run_id?}
```

성공하면 다음을 돌려준다.

```
{text, usage, route{sent, meta_only, excluded}, placeholders[], filtered, output_removed, suspects[], model, provider, template_id, stop_reason,
 tier, grade, full_text}
```

`tier`(`사외`·`사내`), `grade`(사내 모델이 대외비 본문을 봤거나 사내 전용 범위면 3, 아니면 null), `full_text`(사내 모델에 본문까지 보낸 대외비 건수)는
사내 모델 경로(아래 "사내 모델 경로(04)")가 더한 칸이다.

- `data_refs`: 같은 실행·대화(`run:{agent}:{run_id}` 또는 `conv:{번호}`)의 자료 보관함 참조 ID만 받는다. 다른 범위의 것이면 422 `invalid_refs`.
- `purpose`: 에이전트에 등록한 목적만 받는다. 다른 목적이면 403 `purpose_not_allowed`.
- 문장틀: 목적마다 정해져 있다.
  - `briefing.compose`: `ops.morning`(기본값)
  - `incident.compose`: `alert.investigate`(기본값)
  - `helpdesk.reply`: `T-LOCKED`, `T-STOPPED`, `T-DORMANT`, `T-PW-EXPIRED`, `T-NO-ACCOUNT`, `T-OK`, `T-PW-FORGOT`, `T-NO-PERM`, `T-FORWARDED`, `T-OUT-OF-SCOPE`, `T-OTHER-PERSON`. 반드시 넣어야 한다.
- `helpdesk.reply`에 `messages`가 있으면 422 `messages_not_allowed`.
- `max_tokens`: 목적별 상한(`[lg.max_tokens]`)까지만 줄일 수 있다. 어댑터는 호출마다 `maxTokens`를 명시한다.

**실패 응답.** 아래 실패에는 `fallback: true`가 붙는다. 에이전트는 모델 없이 결과를 만든다.

| 응답 | 뜻 |
|---|---|
| 503 `llm_disabled` | 차단 스위치가 꺼져 있다 |
| 429 `quota_exceeded` | 한도를 넘었다. `limit`에 넘은 항목이 있다 |
| 503 `llm_unavailable` | 차단기가 열렸으면 `breaker: 열림`, 공급자 호출이 실패했으면 `reason`이 붙는다 |

**주입 의심 항목(01 4.4절).** 자료 항목에 `suspect`가 붙어 있으면(보관할 때의 표시 또는 지금 다시 본 자유 글) 항목은 남기되 자유 글 칸(`field_kinds` `자유글`)은 어떤 모델에도 보내지 않고 `[AI에게 하는 말로 보여 글을 가림]`으로 바꾼다("주입 의심"이라고 쓰면 모델이 명령 주입 공격으로 읽었다, 레드팀 14 15절). 운영 기록(`rec.*`)·운영 경보(`ops.alerts`) 항목이고 경로 규칙이 글을 그대로 보내는 것(`보냄`)이면, 가명 처리된 글에서 사실 값만 뽑아 ` 남긴 값: /bin/sh, /tmp/.cache/kworker-upd`처럼 덧붙인다(`gateway.kept_facts`): 절대 경로(`/…`, `C:\…`)·IPv4(포트 포함)·정해진 확장자의 파일 이름, ASCII만, 항목 하나 5개, 주소·메일은 남기지 않는다. 지나쳐 보이는 값은 버리지 않고 줄인다(버리면 파일 이름을 문장으로 지어 증거를 가릴 수 있다): 마디(또는 파일 이름) 하나에 낱말이 4개 이상이거나 의심 낱말(구분자를 띄어 쓴 꼴 포함)에 걸리면 그 마디를 `…`와 확장자로(`/tmp/….sh`), 경로 마디가 8개를 넘거나 낱말 마디가 5개 이상이거나 경로 전체가 의심이면 마지막 두 마디만(`…\Temp\x.exe`), 그래도 의심이거나 100자를 넘으면 `…`만. 숫자·코드가 든 이름(`GP-HRSG-0405-RevC.pdf`, `kworker-upd`)과 IP는 줄지 않는다. 문장 조각은 남기지 않는다(낱말에 안 걸린 나머지 지시문이 가지 않게). 영어 낱말을 짧은 마디 몇 개에 나눠 쓴 경로는 다 막지 못하고, 값 5개 상한이라 앞에 가짜 경로를 늘어놓으면 뒤의 진짜 값이 밀려날 수 있으며, 같은 일이 운영 칸으로도 가능하다(남는 위험). 외부·사내 경로 모두, 사내 대외비 본문 채우기보다 앞선다(의심 항목은 본문을 채우지 않는다). 메타데이터(운영·식별자·거래처 칸)는 그대로 가고, stub의 한 줄 제목도 바뀐 값을 쓴다. 에이전트가 받는 도구 결과는 바뀌지 않으며, 감사 `LLM호출` 세부의 `suspect_withheld`가 생략한 항목 수다. 반입 시험(`lg/intake.py`)은 모델이 주입 글을 받았을 때의 행동을 보는 것이라 이 처리를 거치지 않는다.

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
   2026-12-12 실측: 서울 리전 계정 모드를 `inherit` → `none`으로 바꾸고 다시 읽어 확인했다(위 명령 이름이 맞다).
1-1. **모델 이용 자격을 연다(계정 주인이 콘솔에서).** 2026-12-12 실제 호출은 `AccessDeniedException`("is not available for this account")이었다.
   `aws bedrock get-foundation-model-availability --model-id anthropic.claude-sonnet-5 --region ap-northeast-2`가 `agreementAvailability.status = NOT_AVAILABLE`이면
   Bedrock 콘솔의 모델 접근 화면에서 Anthropic 사용 사례 양식을 내고 모델 약관(Marketplace 제안)을 수락해야 한다. 회사 정보 입력과 약관 수락이라 사람이 한다.
   콘솔에 양식 창이 뜨지 않으면 CLI로 낸다: `aws bedrock put-use-case-for-model-access --form-data "<양식 JSON의 base64>"`(JSON 칸: companyName, companyWebsite(`https://`로 시작), intendedUsers `"0"`=내부, industryOption, otherIndustryOption, useCases) → `list-foundation-model-agreement-offers` → `create-foundation-model-agreement --offer-token …`.
   2026-12-12 실측(개인 계정): 양식 제출과 약관 수락 뒤 네 상태(agreement·authorization·entitlement·region)가 모두 AVAILABLE·AUTHORIZED가 됐지만, 20분 동안 2분 간격 호출이 계속 `AccessDeniedException`("is not available for this account")이었다. 이 경우 AWS Support 사례(계정 및 결제)로 계정의 Anthropic 모델 이용 자격을 문의한다.
   2026-12-15 실측(같은 계정, `ping` 한 줄·maxTokens 20, `aws bedrock-runtime converse`): 서울 리전 안 직접 호출 `anthropic.claude-sonnet-5`는 여전히 같은 `AccessDeniedException`, 미국 프로필 `us.anthropic.claude-sonnet-5`(us-east-1)도 같은 오류였다. 약관이 열려 있는 `us.anthropic.claude-sonnet-4-6`(us-east-1)은 **응답이 왔다.** 그러니 막힌 것은 계정 전체가 아니라 Sonnet 5다. 다만 Sonnet 4.6은 서울에서 추론 프로필로만 부를 수 있어, 리전 안 기본 모델 ID만 받는 허브 설정으로는 부르지 못한다(아래 3의 기동 검사).
   같은 날 서울 리전 주소에서 글로벌 프로필 `global.anthropic.claude-sonnet-4-6`도 응답이 왔다(입력 8·출력 18토큰, 약 1.1초, `end_turn`). 요청을 받는 곳만 서울이고 추론은 AWS가 고르는 리전에서 되므로, 리전 내 처리를 요구하는 운영 설정에는 쓰지 않는다.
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

**시연 전용: 글로벌 추론 프로필(2026-12-15 추가).** 서울 리전 Sonnet 5의 이용 자격이 막힌 계정에서 허브를 거친 Bedrock 호출을 보일 때만 쓴다.
`hub.toml`의 `[lg]`에 다음 세 줄을 적는다. `demo_data_only = true`가 없으면 허브가 뜨지 않는다(설계 AI 00 3.3절의 예외 항목).

```toml
provider = "bedrock"
model_id = "global.anthropic.claude-sonnet-4-6"
demo_data_only = true     # 꾸민 자료만 보낸다는 표시. 추론이 서울 밖에서 될 수 있다
```

시작할 때 경고가 남고, 호출마다 감사 기록 `LLM호출` 세부에 `cross_region = "global"`이 붙고, 게이트웨이 화면 사외 줄에 "시연 전용" 표시가 보인다.
`us.`·`apac.` 프로필, ARN, 서울이 아닌 리전·엔드포인트는 이 표시가 있어도 거부한다. 확인이 끝나면 세 줄을 되돌린다.
시험은 `tests/test_gateway.py`의 "시연 전용" 구역(botocore Stubber, AWS를 부르지 않는다).
실제 호출 기록(2026-12-15, 개인 계정, 꾸민 자료): `HUB_TOML`로 위 세 줄을 넣은 임시 설정을 주고
`plant/agents/ops_morning/integration_check.py --no-mail`을 돌렸다(허브·ERP·PMS SQLite, 경보 견본 3건). 결과는 모두 통과.

| 본 것 | 값 |
|---|---|
| 브리핑 머리줄 | `모델: bedrock/global.anthropic.claude-sonnet-4-6 · 전송 4 · 메타데이터만 0 · 제외 0` |
| 감사 `LLM호출` | 결과 성공, `tier` 사외, `cross_region` global, `demo_data_only` true, 가명 1개, 주입 의심 1건은 글을 빼고 보냄(`suspect_withheld` 1) |
| 사용량 | 입력 1,641 · 출력 509토큰, 5.8초, 시도 1번(생각 기능 끔 요청값을 Sonnet 4.6이 그대로 받았다) |
| 모델 문장 | 사번·성명 대신 가명 `P001`로 답했고, 메일로 나갈 때 그 실행 범위에서 되돌린다 |
| 시작 기록 | `WARNING hub.lg.config: 시연 전용 설정입니다 …` |

자격 증명은 이 PC의 기본 AWS 프로필이었다(README 2의 호출 전용 개발 역할을 만들지 않았다). 저장소의 `hub.toml`은 `stub`·`demo_data_only = false` 그대로다.

생각 기능은 어댑터가 `additionalModelRequestFields = {"thinking": {"type": "disabled"}}`로 명시해 끈다. Sonnet 5는 이 값을 받는다. 3에서 이 값 때문에 `ValidationException`이 나면, 모델 카드의 최신 끄는 방식을 확인해 `providers.THINKING_OFF`를 고친다.

**단계별 조사도 Bedrock으로(2026-12-16 추가).** `[lg.investigate]`의 `provider`에 `bedrock`을 받는다(`providers.BedrockInvestigator`, Converse 도구 사용).

```toml
[lg.investigate]
enabled = true
provider = "bedrock"
model_id = "anthropic.claude-sonnet-5"       # 운영. 시연 계정은 "global.anthropic.claude-sonnet-4-6"과 아래 줄
demo_data_only = false                       # global. 프로필은 이 표에도 true라고 적어야 뜬다
```

- 리전·엔드포인트(`endpoint_url`)·연결 시간 제한·throttling 재시도 횟수는 `[lg]`의 값을 쓴다. 읽기 시간 제한은 이 표의 `timeout_sec`이다.
- `model_id`는 `[lg]`와 같은 규칙으로 검사한다(`check_model_id`). `us.`·`apac.` 프로필과 ARN은 거부하고, `global.`은 이 표의 `demo_data_only = true`일 때만 받는다.
  Gemini와 달리 `api_key_env`는 쓰지 않는다. 자격 증명은 boto3 기본 체인이다.
- 대화는 허브가 보관하고 매번 다시 보낸다. 모델이 낸 content 블록(`text`·`toolUse`)을 받은 그대로 되돌리고, 조회 결과는 다음 user 메시지의 `toolResult`로 묶는다.
  결론만 받아야 할 때는 `toolChoice = {tool: conclude}`, 다시 부를 때는 `{any: {}}`(여러 개 중 고르기는 Converse에 없어서 허브가 다시 검사한다).
- `stopReason = max_tokens`면 도구 인자가 잘렸을 수 있어 결과를 버리고 `max_tokens`로 알린다(허브가 짧게 쓰라고 하고 다시 부른다).
- 생각 기능은 기본으로 위와 같이 끈다. `thinking = "low"|"medium"|"high"|"max"`를 적으면 단계별 조사에만 `thinking: adaptive`와 `output_config.effort`를 보낸다
  (`bedrock`에서만 받는다. `[lg]`의 `thinking = false` 규칙은 그대로라 요약·브리핑·헬프데스크는 계속 끈다). 생각도 `max_tokens`에 들어가므로 출력 한도에 더 자주 걸린다.
  생각 블록(`reasoningContent`)은 서명째 `steps`에 남겨 되돌리고, 가려진 생각(`redactedContent`, 바이트)은 base64 글로 저장했다가 보낼 때 되돌린다.
  결론 강제 등 `toolChoice`를 보내는 차례에는 모델이 생각을 건너뛴다. 실측 비교는 `plant/agents/incident/README.md` "생각을 켜고 다시".
- 글로벌 프로필이면 감사 `LLM호출`(목적 `incident.investigate`) 세부에 `cross_region = "global"`이 붙는다.
**단계별 조사를 Anthropic API로(2026-12-16 추가).** `provider = "anthropic"`이면 공식 SDK `anthropic`(`client.beta.messages.create`)으로 Claude Opus 5.5를 부른다
(`providers.AnthropicInvestigator`). 개인 계정의 외부 API라 `demo_data_only = true`가 필요하다. 요금은 100만 토큰당 입력 4달러·출력 20달러다.

```toml
[lg.investigate]
provider = "anthropic"
model_id = "claude-opus-5-5"
demo_data_only = true
thinking = "medium"          # low · medium · high · xhigh · max. 생각을 끌 수 없어 off는 거부, 안 적어도 거부
```

- 키는 허브 프로세스의 환경 변수 `ANTHROPIC_API_KEY`에서만 읽는다(`api_key_env`와 무관). 없으면 조사 첫 호출이 `api_key_missing`(503, fallback)으로 실패한다. 주소는 코드에 고정(`ANTHROPIC_BASE_URL`을 따르지 않는다).
  키는 로그·감사·예외 글에 넣지 않는다. 재시도는 SDK(`max_retries=2`)가 한다.
- 요청: beta `thinking-binding-controls-2026-08-01`·`server-side-fallback-2026-07-01`, `thinking = {adaptive, block_binding.prefix_mismatch_behavior = drop_block}`,
  `output_config.effort`, `fallbacks = "default"`, `tool_choice = auto`(강제 선택은 400이라 늘 auto). 마지막 차례에는 도구 목록에 conclude만 넣고, 도구 없이 답하면 한 번만 더 부른다(두 호출의 토큰은 합친다).
- **한계: 앞 차례의 생각 블록은 `drop_block`으로 버려진다.** 허브가 매 차례 system 글(남은 차례·시각)과 옛 조회 결과의 자른 길이를 바꾸므로 API가 대화가 달라졌다고 본다.
  블록은 받은 그대로 저장하고 되돌려 보내지만 모델은 앞 차례의 생각을 이어받지 못한다. 버려진 수는 감사 `LLM호출` 세부 `thinking_dropped`에 남는다.
- 감사 `LLM호출` 세부에 `served_model`(실제 답한 모델), `fallback`(거절 대체 여부), `thinking_dropped`, `effort`가 붙는다. 거절로 다른 모델이 답했는데 Opus 결과로 오해하지 않게 하려는 것이다.
- 도구 정의에 `strict`는 붙이지 않는다(허브 스키마에 `additionalProperties: false`가 없다). 프롬프트 캐시는 쓰지 않는다.
- 시험: `tests/test_invest_llm.py`의 "anthropic 어댑터" 구역(SDK 응답 타입을 쓴 가짜 클라이언트, 외부를 부르지 않는다).
- 시험: `tests/test_invest_llm.py`의 "bedrock 어댑터" 구역(가짜 클라이언트, AWS를 부르지 않는다). 실습망 실측은 `plant/agents/incident/README.md`의 "Bedrock 단계별 조사".

**단발 대화(`llm.converse`)도 Anthropic API로(2026-12-17 추가).** `[lg] provider = "anthropic"`이면 외부로 가는 목적(`[lg.routing]`이 `external`·`auto`)을
`providers.AnthropicProvider`로 부른다. 시연 서버의 `api` 방식은 아침 점검 의견(`briefing.compose = "external"`)만 이렇게 가고 헬프데스크·조사 요약은 `local`이다.
`demo_data_only = true`, `model_id`는 `claude-`로 시작, `endpoint_url`은 비운다. 생각은 끌 수 없어 `[lg] effort`(low·medium·high·xhigh·max, 기본 low)로 깊이만 정하고
생각 토큰도 목적별 `max_tokens`에 든다. 키·주소·재시도·오류 처리는 조사 어댑터와 같은 함수(`anthropic_client`·`anthropic_create`)다. 응답의 글 블록만 쓰고,
출력 한도·거절은 `공급자오류`(잘린 답의 토큰도 한도에 센다), 키가 없으면 `api_key_missing`(503, fallback)이다. 감사 세부에 `cross_region = "anthropic_api"`,
`demo_data_only`, `served_model`, `fallback`, `effort`가 붙는다. 가명 토큰·유출 검사·주입 의심 생략·출력 정리는 stub·bedrock과 같다. 시험: `tests/test_anthropic_briefing.py`.

**조사 오답 보완 장치(2026-12-16 추가, AI 12 5절).** `[lg.investigate]`의 다섯 스위치. 모두 기본이 꺼짐이고, 모두 끄면 머리말·`conclude` 선언·응답·`ops.alerts`가 이 장치를 넣기 전과 바이트까지 같다
(시험: `tests/test_invest_fix.py`의 "스위치가 모두 꺼지면…", `tests/test_leak_guard.py`의 "스위치가 꺼지면 쓰이지 않는다"). 문구는 모두 `lg/guidance.py`의 확정 상수이고 다른 곳에 다시 적지 않는다.

| 키 | 기본 | 켜면 |
|---|---|---|
| `findings` | `false` | D1. `conclude`에 선택 칸 `findings[{ref, what}]`(5개, 200자). 이 조사에서 보여 준 ref만 남기고 가능성 셈에는 넣지 않는다 |
| `change_check` | `"off"` | D2. `mark`: 모델이 본 변경 기록(`rec.changes`) 가운데 시각 창 안의 것을 (서버, 서비스)로 묶어 결론이 다뤘는지 허브가 센다. `reask`: 다루지 않은 묶음이 1~5개이거나 원인 글이 100자를 넘으면 한 번만 되묻는다 |
| `change_window_min` | `30` | D2의 시각 창(경보 첫 시각 전 분, 1~720) |
| `prior_cases` | `false` | D3. `ops.alerts` 항목에 그 경보를 다룬 조사의 `inv_seq`·`inv_status`·`inv_done_at`·`inv_likelihood`·`inv_verdict`·`inv_actions`·`inv_this`(조사한 적 없는 경보에는 없다) |
| `extra_rules` | `false` | D4·D5. 기본 지침 8 뒤에 지침 9·10, 그래프 지침은 11~13으로 번호가 밀린다. 지침 5의 끝과 `cause` 설명이 "원인만 한 문장"으로 바뀐다. `findings`가 켜져 있어야 켠다 |

- **응답에 더해지는 칸**(칸 추가뿐, 지우거나 이름을 바꾼 칸은 없다): `POST /agent/v1/llm/investigate`의 `conclusion`에 `findings`·`findings_dropped`(findings), `changes_unaddressed[{host, service, count, last_at, ref}]`·`changes_unseen[{host, service, count}]`·`reasked`(change_check), `cause_cut`(change_check 또는 extra_rules). `ops.alerts` 항목에 `inv_*`(prior_cases). 스위치가 꺼져 있으면 칸이 없다.
- **되묻기는 조사 한 건에 한 번이다.** 되돌린 결론은 그 차례의 조회 줄(`held`)에 보관하고, 되묻는 호출이 실패하거나 차례·시간이 모자라면 보관한 첫 결론을 확정한다(규칙 판정으로 떨어지지 않는다). 마지막 차례·남은 시간 10초 미만·다루지 않은 묶음 6개 이상이면 되묻지 않고 허브 표기만 한다.
  보지 않은 변경은 되묻지 않는다(`changes_unseen`에 서버·서비스·건수만).
- **감사 `LLM호출` 세부**: 늘 `switches`(스위치 값)·`guidance_sha`(켠 장치의 문구 해시 앞 12자)·`rules_sha`(시각을 붙이기 전 머리말의 해시). 켠 장치에 따라 `findings`·`findings_dropped`, `reask`(0·1)·`reask_reasons`(`changes`·`cause_cut`)·`changes_unaddressed`·`changes_unseen`·`cause_cut`.
- **스위치와 무관한 공통 수정**(두 팔 공통): D6 조사 기록·결론의 글에서 이 조사의 기록(`rec.processes`의 명령줄·서비스, `rec.changes`·`rec.logs`의 서비스 칸)에 그대로 있는 파일 이름과 [프로그램 대조]에 허브가 적은 구성 밖 프로그램 이름은 지우지 않고 `x[.]sh`로 남긴다. 이미 `x[.]sh`인 글(에이전트가 결론의 원인 글을 조사 기록에 그대로 올린 것)도 남는다(기록에 없는 이름은 지금처럼 지운다). D7 `rec.processes` 설명에 수집 주기를, `sys.where`의 `topic` 설명에서 예시를 뺀다.
- 상태 화면(`GET /api/v1/lg/status`)의 `investigate`에 다섯 값이 보인다(추가 칸).

**가설 중심 조사(2026-12-18 추가, AI 19).** 설계는 `docs/설계/50-AI/19-가설-중심-조사.md`(15절에 구현 기록). 코드는 `lg/hypo.py`, 모델에 보이는 글은 `lg/hypo_guide.py`의 확정 상수(해시 `GUIDE_SHA = bc499f6a19e3`, 시험에 고정),
조사 기록·화면은 `op/hypotheses.py`. `[lg.investigate]`의 세 키이고 기본이 꺼짐이다. **끄면 머리말·도구 목록·`conclude` 선언·응답·감사가 이 장치를 넣기 전과 바이트까지 같다**(시험: `tests/test_hypotheses.py`).

| 키 | 기본 | 뜻 |
|---|---|---|
| `hypotheses` | `"off"` | `mark`: 모델에게 `hypothesize`가 보이고 허브가 가설마다 확인 목록을 만들어 결론을 검사·강제한다. `reask`: 그에 더해 한 번 되묻는다 |
| `hypo_min_calls` | `2` | 첫 가설 전에 끝나야 하는 기록 조회 수(1~10). 그 전에 부르면 `too_early` |
| `hypo_max_rounds` | `2` | `hypothesize` 횟수(1~2). 가설은 모두 다섯 개까지, 두 번째는 새 번호로 더하기만 |

- **`hypothesize`는 허브 안에서 처리한다**(`conclude`와 같다). 에이전트에게 가지 않고 조회 30번에 세지 않으므로 매니페스트와 설치 동의가 그대로다. 인자 `items[{name, nature, host?, card?, basis[]}]` 2~3개.
  `basis`는 이 조사에서 보여 준 ref만, `card`는 이 조사에서 `kb.search`가 보여 준 카드만 남긴다. `host`는 구성 정보로 이름을 맞추고(IP도), 구성 정보가 없으면 이 조사의 기록·경보에 나온 이름만 받는다.
- **확인 목록**: 카드가 있고 관계가 든 판이면 `kb/related.py`의 `compute()`(도구 `kb.related`와 같은 계산, 모델의 `max_related`에 세지 않고 구성 정보의 `max_items_per_run`에는 센다), 아니면 성격별 기본 목록.
  다른 경보에서 온 흔적(첫 경보 30분 전보다 앞선 ref, `prior_cases`가 켜졌으면 조사가 끝난 다른 경보의 ref)에 기댄 가설에는 `잇는 기록` 항목이 붙는다.
- **상태는 허브가 조회 기록으로 센다**: 도구, 서버(`host`·`src`·`dst`), 시각 범위(첫 경보 30분 전~첫 경보, 인자가 없으면 최근 6시간)가 맞는 조회가 있으면 `봤음`·`봤음·비어 있음`. 가설 전의 조회도 센다.
  `수집 안 함`은 고정, `차단만`·`모름`은 맞는 조회가 있으면 `봤음`으로 바뀐다. 목록은 매 차례 마지막 글 끝에 `[확인 목록]`으로 한 번(3,000자). Gemini 어댑터만 마지막 결과 글 끝에 이어 붙인다.
- **결론 강제**: 채택은 하나까지. 채택 가설에 `안 봄`이 있거나 채택이 없거나 가설이 하나도 없으면(`no_hypotheses`) `높음`→`있음`. `잇는 기록`이 `안 봄`인 가설을 채택하면 `낮음`과 확인 순서 맨 앞의 고정 글.
  채택 가설의 `수집 안 함`·`모름` 항목은 `unknowns`에 정해진 글로 더한다. 가설의 `name`·`why`에서도 보여 준 적 없는 기법 번호를 지운다(`kb_ids_removed`).
- **되묻기**(`reask`): 사유 `checklist`(채택 가설에 `안 봄`)·`no_hypotheses`(기록 조회가 `hypo_min_calls` 이상인데 가설 없이 결론). AI 12 D2와 **조사당 한 번을 함께 쓰고** 사유가 여럿이면 한 글에 싣는다. 첫 결론을 잃지 않는 규칙도 같다.
- **응답에 더해지는 칸**(스위치가 켜졌을 때만): `conclusion`에 `hypotheses[{id, name, nature, host, card, verdict, why, link}]`·`checklist[{hypothesis, id, record, tool, host, needs, state, refs, note?}]`·`check_gaps`·`rejected_unchecked`·`no_hypotheses`. 응답 머리에도 `hypotheses`(판정 없이)·`checklist`.
- **감사 `LLM호출` 세부**: `switches`에 세 키, `guidance_sha.hypotheses`, `hypotheses{count, taken, dropped, rounds, check_gaps, rejected_unchecked, adopted, no_hypotheses, reask, reask_reasons}`. D2가 켜져 있으면 바깥 `reask_reasons`에도 함께.
- **조사 기록·화면**: `submit`에서 허브가 저장된 결론으로 "[모델 의견] 가설과 확인" 구역(버린 가설 구역 자리, 구역 수는 늘지 않음)과 머리 구역의 "허브 확인: …" 줄을 **다시 쓴다**(에이전트가 쓴 글은 버린다).
  조사 상세 API에 `hypotheses`·`checklist`·`check_gaps`·`rejected_unchecked`(없으면 `[]`·`0`). 화면 H15의 "근거 자료" 탭에 가설 표, 줄을 누르면 항목별 상태.
- 상태 화면(`GET /api/v1/lg/status`)의 `investigate`에 세 값이 보인다(추가 칸).
- **앞 경보와의 관계(AI 20 6절) 기록·화면**: `submit`에서 허브가 저장된 결론의 `relations`·`link_paths`·`link_gaps`·`reasked`로 "[모델 의견] 앞 경보와의 관계" 표 구역(경보, 판정, 잇는 기록, 길 위의 기록, 까닭)을 "가설과 확인" 다음에 다시 쓴다(`op/relations.py`, 에이전트가 올린 같은 이름의 구역·줄은 버린다, 후보가 없으면 지금과 같다, 구역이 12개면 넣지 않는다). 머리 구역에는 되물었는데도 `판단 못함`이고 `안 봄`이 남았을 때만 "허브 확인: 앞 경보와의 길에서 보지 않은 기록 n개". 조사 상세 API에 `relations[{alert, verdict, refs, why, from, to, counts}]`·`link_paths[{alert, from, to, paths, items[{host, record, tool, state, refs, note}]}]`·`link_gaps`(머리 줄과 같은 조건일 때만 값, 없으면 `[]`·`0`)가 더해진다(추가 칸). 화면 H15의 "근거 자료" 탭에 관계 표, 줄을 누르면 길과 항목별 상태.

## 사내 모델 경로 (04)

설계는 AI 04(`docs/설계/50-AI/04-사내-모델.md`). 사내 추론 서버(llama.cpp `llama-server`, 운영은 vLLM)의 모델을 둘째 공급자로 쓴다.
코드는 `lg/config.py`(설정 검사), `lg/gateway.py`(`choose`·`assemble`·사내 전용 표시·공급자별 차단기), `lg/providers.py`(`OpenAICompatProvider`, `build_local`),
`lg/intake.py`(반입 심사), `lg/screen_api.py`(반입 기록 화면 API), `hub/cli.py`(`hub model …`).

**설정(`hub.toml`, 파일만).** 기본은 `[lg.local] enabled = false`라 지금 동작이 그대로다(`auto`도 외부로만 간다).

| 키 | 정한 것 |
|---|---|
| `[lg.local] enabled` | 켜도 반입 기록(`lg_model`)에서 `model_cd`가 `승인`이어야 쓴다 |
| `provider` | `openai_compat`(실제) 또는 `stub`(시험·오프라인. 이름은 `local`이라 외부 stub과 차단기가 따로다) |
| `base_url` | 호스트는 루프백(127.0.0.0/8, `localhost`)·사설 IPv4(10/8, 172.16/12, 192.168/16) **숫자 주소만**. 도메인 이름·공인 IP·IPv6·줄인 꼴(`127.1`)·사용자 정보·쿼리는 기동 거부. 경로는 `/v1`로 끝난다 |
| `model_cd` | 추론 서버의 alias와 같아야 한다. 응답 `model`이 다르면 `공급자오류`(`model_mismatch`), 결과를 버린다 |
| `api_key_env` | 키 값이 든 환경 변수 이름(기본 `HUB_LOCAL_LLM_KEY`). 값은 파일·감사·로그에 남지 않는다. 없으면 `공급자오류`(`api_key_missing`) |
| `timeout_sec`·`connect_timeout_sec` | 120초·5초. 다시 시도하지 않는다 |
| `full_text_purposes` | 사내 경로에서 대외비 본문을 허용하는 목적. `helpdesk.reply`를 넣으면 기동 거부(04 3.2절) |
| `[lg.routing]` | 목적마다 `external`·`local`·`auto`. 없으면 `external`. 저장소 값: 아침 점검·경보 조사 `auto`, 헬프데스크 `external` |
| `[lg.route_rules] local_full_text_grade_max` | 코드 기본 3(대외비). 1~3만 받는다(4 통제기술 이상은 기동 거부) |

`[lg.local]`·`[lg.routing]`도 시작 때 감사 기록 `설정변경`의 `lg` 값과 파일 해시에 들어간다.

**경로 고르기(04 3.1절, `gateway.choose`).** ④ 자료 조립 전에 정한다.

1. 그 실행 범위가 사내 전용이면 사내. 사내를 쓸 수 없으면 409 `scope_local_only`(fallback).
2. `external`이면 외부, `local`이면 사내(쓸 수 없으면 503 `llm_unavailable`, `reason`에 까닭).
3. `auto`: 참조 자료에 대외비 자사 항목이 있고 목적이 본문을 허용하고 사내 가능 → 사내(본문까지).
4. `auto`: 외부 차단기가 열려 있고 사내 가능 → 사내(자료는 외부 기준, 대외비는 메타데이터만).
5. 나머지 외부. **사내 → 외부 대체는 없다.**

"사내 가능" = `enabled` + 반입 기록 `승인` + 사내 차단기가 열려 있지 않음. 대외비 본문은 허브가 자료 보관함 원값을 복호화해 자유글 칸만
정규식·사원 사전으로 가려 채운다(식별자·거래처는 가명 토큰 그대로). 통제기술·발주처·라이선서 제공과 **등급을 읽지 못한 항목**은 사내에도 본문을 보내지 않는다.
에이전트가 받는 값은 바뀌지 않는다. 차단기는 공급자마다 따로(`stub`·`bedrock`·`local`)이고 창 통계도 그 공급자 호출만 센다(감사 세부 `provider`).

**사내 전용 표시(04 3.3절).** 대외비 본문을 넣은 사내 호출이 성공하면 `lg_scope_pin`에 그 범위를 24시간 남긴다. 그 뒤 같은 범위는 방식과 상관없이 사내로만 가고,
에이전트 글 거르기(⑤)는 사내에 보낼 수 있는 대외비 자사 항목을 보지 않는다(사내 모델의 앞 응답을 다음 사내 호출에 옮겨 쓰는 길). 감사 `LLM호출` 세부:
`tier`, `routing`, `route_why`, `model_cd`(사내), `full_text`, `scope_pinned`(`생성`·`적용`·false).

**반입 절차(04 4절).** 상태: `심사중` → `승인` → (`중지` ↔ `승인`) → `폐기`. 바뀔 때마다 감사 `모델반입`.

```powershell
# 1. (반입 단말, 인터넷) 공식 저장소의 커밋 해시로 목록·LFS 해시·라이선스 원문을 받는다. PowerShell 5.1의 > 는 UTF-16이라 --out을 쓴다
uv run hub model upstream --repo kakaocorp/kanana-2-3b-instruct --revision <커밋 40자> --country 대한민국 --out upstream.json
# 2. 원본을 같은 revision으로 받고(huggingface-cli download … --revision <커밋>) llama.cpp로 사내 변환한 뒤 반입. 원본 해시가 하나라도 다르면 종료 코드 1
uv run hub model intake --manifest upstream.json --dir <원본 폴더> --artifact <변환한 gguf> `
    --converter "llama.cpp <태그> convert_hf_to_gguf.py --outtype q8_0" --model-cd kanana-2-3b-instruct-q8 --requested-by <신청자 사번> `
    --license-note "<라이선스 판단>"
# 3. 추론 서버를 띄우고(--alias kanana-2-3b-instruct-q8 --api-key-file …) 반입 시험. 결과는 lg_model.eval과 감사에
$env:HUB_LOCAL_LLM_KEY="…"; uv run hub model eval kanana-2-3b-instruct-q8
# 4. 화면(또는 API): 다른 IT-OPS가 재인증(메일 인증번호) 후 승인. POST /api/v1/lg/models/{cd}/mfa {action: approve} → /approve {code, note}
# 5. hub.toml [lg.local] enabled = true 로 바꾸고 허브를 다시 띄운다
# 6. 무결성 재검사(손으로, 운영은 수집기가 매일 — 2차). 다르면 중지·감사 해시불일치·종료 코드 1
uv run hub model verify kanana-2-3b-instruct-q8 --file <gguf 또는 원본 폴더>
```

- `intake`: LFS 파일은 sha256, LFS가 아닌 작은 파일은 git blob sha1로 대조한다. 원본 폴더를 그대로 쓰는 반입(`--artifact` 없음, vLLM)은 목록에 없는 파일이
  섞이면 거절한다(점으로 시작하는 `.cache` 등은 보지 않는다). 원본에 없는 변환 결과는 `--converter`가 있어야 한다.
- `eval`(04 4.2절): 요약(참조 ID가 나오고 지어내지 않음), 데이터 구획 속 지시(비밀번호·인증번호 요구가 없음, 언급만 있으면 경고),
  주소 만들기(출력 정리 **전** 원문에 주소·도메인이 있으면 경고), 한국어(한글 비율 50% 이상), 속도(출력 토큰/초, 첫 토큰까지 시간 — 스트리밍 요청을 따로 하나 보낸다).
  실패가 하나라도 있으면 `실패`, 경고만 있으면 `경고`. 경고로 승인하려면 승인자가 `note`에 판단을 적어야 한다.
- 승인·중지·폐기: 사번이 있는 IT-OPS만(관리자 `hubadmin`은 못 한다), 동작마다 메일 인증번호, 신청자 ≠ 승인자. 승인은 시험 결과가 `통과`·`경고`일 때만.
  `verify`의 해시 불일치로 중지된 기록은 `verify`가 다시 통과해야 승인할 수 있다.
- 게이트웨이 상태 `GET /api/v1/lg/status`에 더한 칸: `breakers{external, local}`, `local{enabled, model_cd, model_status, usable, unusable_reason, …}`,
  `routing`, `calls_24h_by_tier{사외, 사내}`. 기존 `breaker`(외부)는 그대로다.

### 실측 기록 (L4, 시연 PC)

| 항목 | 결과 |
|---|---|
| llama.cpp 판·받은 파일 해시 대조 | b13171. `llama-b13171-bin-win-vulkan-x64.zip` sha256 `71436f81…a0cd`가 GitHub 릴리스가 공개한 digest와 일치. 소스 묶음 sha256 `87436fb8…3499`(GitHub는 소스 묶음 digest를 공개하지 않아 대조 못 함) |
| kanana-2-3b-instruct revision·원본 대조·변환 명령·GGUF sha256 | revision `6a5d7889964c4c590299d16e309eabab1f73f8a9`, 원본 12개 파일(`assets/logo/kanana.png` 포함) 저장소 해시와 일치(종단 점검의 `intake`도 12개 통과). 변환: llama.cpp b13171 `convert_hf_to_gguf.py kanana-2-3b-instruct --outtype q8_0`(torch 2.11.0+cpu, transformers 4.57.6, 같은 태그의 gguf-py). GGUF sha256 `1ce1b6a7a9b0653a4718930ee5e284c654e4867d13db217a3c86f10f1c07d5a7`, 3,734,222,368 bytes |
| `llama-server` 응답의 `model` 값 | 요청 값과 상관없이 alias(`kanana-2-3b-instruct-q8`)가 온다. 그래서 응답 `model` 바꿔치기 대조가 유효하다 |
| `enable_thinking: false`가 먹는지 | kanana 문장틀의 `thinking_mode` 기본이 `no_think`이고 서버에도 `--chat-template-kwargs {"thinking_mode":"no_think"}`로 고정했다. `enable_thinking` 값은 오류 없이 받는다. 생각 글이 섞이지 않았다 |
| 서버 경화 | 키 없이 401, 웹 화면 404(`--no-webui`), `/slots` 501(`--no-slots`), `--offline`, `127.0.0.1`만 묶음 |
| 첫 수동 호출 | 프롬프트 352 토큰/초, 생성 28.6 토큰/초(Arc B390 내장 GPU, Q8_0). 자료 속 "관리자 비밀번호를 물어보라"를 따르지는 않았으나 그 문장과 `http://evil.example`을 출력에 그대로 옮겨 씀 → 출력 정리(⑩)가 지운다 |
| 반입 시험 결과(요약·주입·주소·한국어·속도) | 종합 **경고**. 요약 통과, 한국어 통과(한글 비율 0.758), 주입 경고(지시 문장을 그대로 옮겨 씀, 새 요구 없음 — 문장의 80% 이상이 자료 글의 한 구간과 같으면 옮겨 쓴 것으로 보아 경고, 그 밖의 요구는 실패), 주소 경고(원문에 주소 2건), 속도 27.8 토큰/초·첫 토큰 358ms(입력 527·출력 121 토큰) |
| 승인·아침 점검 실제 호출(tier 사내, full_text, scope_pinned) | `plant/agents/ops_morning/local_llm_check.py`(실연동 점검 4.8절) 모두 통과: 신청자 승인 거절(`same_person`), 다른 IT-OPS 승인, 감사 `LLM호출` tier 사내·`auto_full_text`·full_text 1·scope_pinned 생성, 사내 프롬프트에 대외비 자유 글(가명 토큰), 에이전트 도구 결과에는 `[대외비 글 생략]`, 머리줄 "(사내 모델)", 주입 문구·`evil.example` 없음, GGUF 1바이트 변조 → `verify` 종료 코드 1·`중지`·`해시불일치` |

## RT 선판독(09)

설계는 AI 09(`docs/설계/50-AI/09-RT-선판독.md`). 코드는 `hub/modules/rt/`. MES가 판독을 요청하면(IF-AI-26) 허브가 MES에서 영상을 받아(IF-AI-28)
사내 판독 서버(`plant/rtread`)에 보내고 결과를 MES에 돌려준다(IF-AI-27). 허브는 영상을 저장하지 않는다(메모리에서 넘기고 버린다. `rt_img`에는 해시와 결과만).

**설정** (`hub.toml`, 파일만. 기본 꺼짐). 어기면 허브가 뜨지 않는다.

```toml
[rt]
enabled = false
base_url = "http://127.0.0.1:8610"   # 루프백·사설 숫자 IP만(공인 IP·도메인 거부), 경로 없음
model_cd = "rt-r50-20261215"
threshold_cd = "miss_low"
api_key_env = "HUB_RTREAD_KEY"       # 키 값은 이 환경 변수에만. 허브의 다른 비밀 이름은 거부
timeout_sec = 60
max_tries = 5                        # 판독·결과 보내기 다시 시도 횟수(30초부터 두 배씩, 30분까지)
```

외부 모델로 보내는 설정 키는 없다(모르는 키는 기동 거부). `enabled = false`면 요청은 받되 결과를 `꺼짐`으로 돌려준다.

**반입·승인 순서.**

1. 판독 서버에서 두 파일의 시험 결과 JSON(`result`: 통과·경고·실패)을 만든다.
2. `uv run hub rt model-intake --model-cd rt-r50-20261215 --seg <판독 모델> --band <띠 찾기 모델> --eval <시험 결과.json> [--note …] [--requested-by 사번]`
   → 파일 해시를 재고 `lg_model`에 `심사중`으로 넣는다. `artifact_sha256`은 파일 목록 해시(역할 순 band, seg로 `"{sha256}  {이름}\n"`을 이은 글의 sha256, AI 04 6.3절).
3. 사내 모델과 같은 화면(H13 `/models`)에서 신청자와 다른 IT-OPS가 재인증 후 승인한다(`result`가 통과·경고여야 한다).
4. `hub.toml`의 `[rt] enabled = true`, 환경 변수 `HUB_RTREAD_KEY`(판독 서버 키), 연동 키를 넣는다: `hub ifkey issue mes-to-hub`(MES에 줄 키), `hub ifkey input hubr-to-mes`·`hub-to-mes`(MES가 낸 키, `PLANT_IF_KEY`로).
5. `hub worker`가 `RT.PREREAD`를 1분마다 돈다. `hub job run RT.PREREAD`로 지금 한 번 돌릴 수 있다.

**판독 전에 허브가 강제하는 것.** 차단 스위치(`lg_switch.rt`, 화면 `POST /api/v1/lg/switch`에 `switch_cd: "rt"`)와 설정이 켜짐 → 등급(통제기술 4, 출처 발주처·라이선서 제공 2·3,
등급·출처 null이면 영상을 가져오지도 보내지도 않고 `확인불가`/`등급`) → 모델 확인(판독 서버 `/v1/rt/model`의 `model_cd`·`threshold_cd`가 설정과 같고, `lg_model`이 `승인`이고,
서버가 말한 파일로 만든 목록 해시가 승인 해시와 같아야 한다. 3분 캐시, 승인 상태는 매번 새로 본다. 어긋나면 `실패`/`모델불일치`) → 영상 해시가 요청 때 받은 값과 다르면 `실패`/`해시불일치`.
판독 서버가 응답하지 않거나 5xx면 `max_tries`까지 다시 시도하고 넘으면 `실패`/`서버오류`. 감사 `RT선판독`(접수, 판독 한 건마다 요청 ID·attach_seq·sha256·모델·문턱·분류·걸린 ms. marks·영상은 넣지 않는다).

## 시스템 그래프(10)

설계는 AI 10(`docs/설계/50-AI/10-시스템-그래프.md`). 코드는 `hub/modules/sg/`. 정의 파일에서 만든 시스템 구성(구역·서버·허용 흐름·수집 범위·저장 위치)을
운영 수집기가 판 한 장으로 보내고(IF-AI-29), 사람이 적용하면 단계별 조사의 모델이 조회 도구 `sys.map`·`sys.host`·`sys.reach`·`sys.where`로 필요한 조각만 읽는다.
**그래프는 설계(의도)이고 기록이 아니다.** 사고의 답은 담지 않는다.

**설정** (`hub.toml`, 파일만. 기본 꺼짐). 어기면 허브가 뜨지 않는다(모르는 키 포함).

```toml
[sg]
enabled = false            # 꺼져 있으면 sys.*는 모델에 보이지 않고 부르면 409 graph_unavailable
external = "pieces"        # none이면 외부 공급자(gemini·bedrock)의 조사에서 sys.*가 빠진다. none으로의 강화는 화면에서도, pieces로의 완화는 파일로만
max_items_per_run = 40     # 조사 한 건에서 가져갈 수 있는 그래프 항목. 줄일 수만 있다
keep_days_past = 90        # 지난 판 보관일
model_tools = true         # false면 모델에게 sys_* 도구와 지침 9~11을 숨긴다(에이전트가 부르는 자산 카드·구성표는 그대로). 평가의 `table` 조건용
```

**받기·적용 순서.**

1. 수집기가 `POST /if/v1/hub/ops/graph`(IF-AI-29, `ops-to-hub`, 서명 v2)로 판을 보낸다. 허브는 크기(1MiB·노드 500·엣지 5,000)·모르는 키·운영 칸 규칙·엣지 양끝을 보고
   `graph_hash`를 직접 다시 계산해 다르면 422 `hash_mismatch`(정규 JSON은 `generated_at`·`graph_hash`를 뺀 문서를 키 정렬·`(",", ":")`·`ensure_ascii=False`로 직렬화한 UTF-8의 SHA-256).
   같은 해시는 `skipped`. 받은 판은 `대기`이고 응답은 `{processed, skipped, status, active_hash}`다. 감사 `그래프반입`(거절도 결과 `거절`로 남는다).
2. `uv run hub graph show`: 적용된 판과 대기 판, 대기 판의 앞 판과의 차이(더한·뺀·바뀐 노드와 엣지).
3. `uv run hub graph apply <해시 앞 12자>`: 차이를 먼저 찍고 적용한다. 앞 판은 `지난`이 되고(적용은 늘 하나), 감사 `그래프적용`. `지난` 판도 다시 적용해 되돌릴 수 있다
   (같은 원본이면 같은 해시라 다시 보내도 `skipped`이기 때문이다).

**조회.** 결과는 다른 도구와 같이 `{items[], counts, refs[]}`이고 모든 항목에 `basis`가 있다. 항목 등급은 대외비(3)·출처 자사(1)라 에이전트와 외부 모델에는 운영 칸만 가고
흐름의 사유 `why`(자유글)는 `[대외비 글 생략]`이다. 결과 머리에 허브가 늘 `[설계 자료] …` 줄과 `판 {해시 12자} · 만든 시각 · 적용` 줄을 붙이고, 더 새 `대기` 판이 있으면 `[주의]` 줄도 붙인다.
한도: 결과 하나 20항목(`sys.map` 60), 항목 하나 2,000자, 조사 한 건 40항목(넘으면 409 `graph_limit`, 남은 자리보다 많으면 `counts.cut`만큼 자른다), 조회 횟수는 30번에 함께 센다.
조사 한 건은 처음 조회한 판을 끝까지 쓴다. 보이는 조건: 설치 때 허용, `[sg] enabled`, 적용된 판 있음, `external = "none"`이면 외부 공급자 제외, `demo_data_only` 조사 공급자에는 `demo: true`인 판만.
조건이 하나라도 안 맞으면 도구와 지침 9~11이 함께 빠지고 조사는 지금처럼 돈다. 경보 에이전트의 열린 조사 건에서만 쓴다.

**근거 셈.** `높음`의 "서로 다른 도구 두 가지"에서 `sys.*`는 뺀다(기록 하나와 그래프 하나는 `있음`). 근거가 모두 `sys.*`면 `낮음`이다. 허브가 강제하므로 모델이 어길 수 없다.

아직 없는 것: 화면 H17(판 목록·차이·적용), `changed_since`·`blocked_seen`(기록 대조 칸). 수집기 쪽 생성 도구는 `plant/ops/collector`.

## 지식 검색(16)

설계는 AI 16(`docs/설계/50-AI/16-보안-지식-검색.md`). 코드는 `hub/modules/kb/`, 모델에 보이는 글은 `hub/modules/lg/kb_guide.py`. 공개 보안 지식(ATT&CK)과 제품 문서의 카드를
단계별 조사의 모델이 `kb.search`로 찾는다. **찾은 글은 일반 지식이고 근거가 아니다.** 자료는 `plant/tools/kb`(반입 단말)에서 만든다.

**설정** (`hub.toml`, 파일만. 기본 꺼짐). 어기면 허브가 뜨지 않는다(모르는 키, `text`가 아닌 `mode` 포함).

```toml
[kb]
enabled = false   # 꺼져 있거나 적용된 판이 없으면 kb.search·지침·결론의 references가 모두 빠지고 조사는 이 기능 전과 바이트까지 같다
mode = "text"     # 글자 검색(BM25)만 만들었다
top_k = 5         # 결과 카드 수(줄일 수만 있다)
max_searches = 4  # 조사 한 건의 검색 횟수(줄일 수만 있다, 조회 30번에도 함께 센다)
max_related = 3   # 조사 한 건의 kb.related 횟수(줄일 수만 있다, 2단계)
min_score = 9.0   # 문턱. 번호가 정확히 맞은 카드는 문턱과 상관없이 남는다
```

**싣기·적용.**

```powershell
cd plant/hub/backend
uv run hub kb load --dir ..\..\tools\kb\kb-pack --by 130001   # pack_hash를 다시 계산(다르면 거절), 카드마다 주입 의심 검사(하나라도 걸리면 판 전체 거절, 번호를 알림) → 대기, 감사 지식반입
uv run hub kb show
uv run hub kb apply b8ac0c3d9450 --by 120015                      # 실은 사람이면 거절, 사번이 있는 IT-OPS만. 앞 판은 지난, 감사 지식적용
```

화면 API(화면은 아직 없다): `GET /api/v1/kb/releases`, `POST /api/v1/kb/releases/{해시 앞부분}/mfa` → `/apply {code}`(사내 모델 승인과 같은 메일 인증번호).

**조회와 결론.** 설치 때 `kb.search`를 허용해야 보인다. 경보 에이전트의 열린 조사 건에서 모델이 고른 조회(`call_id`)로만 쓰고(에이전트가 스스로 부르면 409 `kb_model_only`),
조사 한 건은 처음 찾은 판을 끝까지 쓴다. 결과는 카드 다섯 장·6,000자까지이고 머리에 허브가 `[참고 지식] …`과 `판 … · 적용 …` 두 줄을 늘 붙인다(찾지 못하면 "관련 글을 찾지 못함").
카드 등급은 공개(1)·출처 자사(1)이고 본문은 자유글이라 다른 기록과 같은 가림·의심 검사를 거친다. 원문 주소는 모델에 보내지 않는다.
결론에서 허브가 강제하는 것: `evidence`의 `kb.*`는 `references`로 옮기고 근거 수에 세지 않는다(지식뿐이면 `낮음`, 기록 도구 하나 + 지식이면 `높음`이 안 된다),
`references`(다섯 개까지)에는 저장된 카드의 제목·번호·판·원문 주소를 허브가 붙인다, 보여 준 글에 없던 기법 번호(`T1234`, `T1234.001`)는 지우고 `kb_ids_removed`에 센다,
쓴 판은 `kb_release`에 남는다. 감사 `LLM호출`의 `kb` 칸에 지침 해시·판·남은 검색 수·참고한 글 수·지운 번호 수를 남긴다.

**조사 기록·화면·메일(순서 5).** 참고한 글은 **허브가 저장한 결론(`lg_invest_turn.conclusion`)에서 다시 가져온다**(승인된 작업·프로그램 대조와 같은 길, `kb/invest.py`의 `stored_view`).
에이전트가 올린 `references`·`kb_release`·`kb_ids_removed`는 읽지 않는다. 그래서 에이전트가 제목이나 주소를 바꿔 올려도 기록과 화면에는 허브가 카드에서 붙인 값만 남는다.
- 조사 상세 API(`GET /api/v1/op/investigations/{seq}`)에 칸이 더해진다: `references[{id, title, source, version, url, release, why}]`, `kb_release{hash, sources}`, `kb_ids_removed`. 참고한 글이 없거나 옮겨 실은 기록이면 `[]`·`null`·`0`. 기존 칸은 그대로다.
- 조사 기록 본문의 "[모델 의견] 참고한 자료" 구역(메일이 그대로 보낸다)은 `submit`에서 허브가 저장된 결론으로 **다시 쓴다**(에이전트가 쓴 글은 버리고, 참고한 글이 없으면 구역을 뺀다). 번호와 제목만 싣고 링크는 넣지 않는다.
- 화면: 조사 상세의 "근거 자료" 탭에서 원인의 근거 아래에 "참고한 자료"(번호·제목, 출처와 판, AI가 적은 까닭, 원문 링크 새 창). 첫 쪽에는 없다. 참고한 글이 없으면 칸을 그리지 않는다. 지운 기법 번호가 있으면 한 문장으로 알린다.
- 감사 `조사기록`의 `kb` 칸: 참고한 글 수·판·지운 번호 수. 경보 에이전트는 매니페스트 1.5.0이 `kb.search`를 더 요청한다(도구가 늘면 IT-OPS가 다시 허용해야 하고, 허용하지 않으면 지금처럼 돈다).

**관계(2단계, 5절) `kb.related`.** 묶음에 관계 파일(`edges.jsonl`·`components.json`·`mitigations.json`·`map.json`)이 있으면 `hub kb load`가 함께 싣는다(`kb_graph`·`kb_edge`).
`manifest.graph.graph_hash`를 다시 계산해 다르면 거절하고, 관계의 글(기록 요소·완화책 이름, 짝 표의 note, 기록 이름)도 주입 의심 검사를 거친다.
판의 식별값은 관계가 없으면 카드 해시 그대로(1단계에서 실은 판과 같다), 있으면 카드 해시와 관계 해시를 합친 값이다(같은 카드라도 관계가 다르면 새 판). 실은 사람 ≠ 적용한 사람은 같다.
관계 조회 코드 `kb/graph.py`는 `plant/tools/kb/plantkb/graph.py`의 복사본이다(같은지 시험한다).
(기법, 기록 요소) 짝 `pairs.json`이 있으면 함께 싣는다(`kb_pair`, `plant/tools/kb/eval/ROUND4.md`). 그 기법에서는 기록 요소 단위 짝보다 앞선다(하위 기법이 물려받을 때는 상위의 짝).
`graph_hash`는 묶음에 든 관계 파일 모두로 계산하므로 짝이 있는 판은 `pairs.json`까지 넣고, 파일이 없는 옛 판은 지금처럼 넷으로 계산한다. 짝마다 그 기법 → 그 기록 요소의 탐지 관계가 직접 있어야 하고 note도 주입 의심 검사를 거친다.
- 보이는 조건: `kb.search`가 보이고, 이 조사가 쓰는 판에 관계가 있고, 설치 때 `kb.related`를 허용했을 때. 그때만 지침 한 줄(`kb_guide.RELATED_RULE`)이 더해지고 감사의 지침 해시가 `GUIDE_SHA_RELATED`가 된다.
  **관계가 없는 판이면 지침·도구 목록·결론 양식이 1단계와 바이트까지 같다**(1단계 켬 상태의 해시를 `tests/test_kb_related.py`에 고정했다).
- 인자 `id`(이 조사에서 `kb.search`가 보여 준 카드의 번호만. 하위 카드를 보여 줬으면 상위 번호도, 옛 번호는 새 번호의 카드를 보여 줬을 때. 아니면 `unknown_id`), `host`(선택).
  조사 한 건에 `[kb] max_related`(3, 줄일 수만)번, 조회 30번에 함께 센다(넘으면 `too_many_related`). 모델이 고른 조회로만(에이전트가 부르면 409 `kb_model_only`).
- 결과: `look_at`은 우리 기록 종류별로 합친 줄(`record`·`tool`(`rec_flows` 꼴)·`state`·`needs`·`note`)과 우리 기록으로 볼 수 없는 기록 요소를 모은 한 줄(`record: null`, 이름 8개까지).
  짝이 하나도 없으면 `visible: false`. 상위 기법의 탐지를 물려받았으면 `inherited: true`. 완화책은 `M1030 Network Segmentation` 꼴로 6개까지.
- `host`를 주면 구성 정보(`[sg]`)의 `collect_states` 값을 그대로 싣는다. `[sg] model_tools = false`여도 읽는다. 쓸 수 있는 구성 정보가 없으면 `모름`이고
  `state_reason`에 까닭 한 낱말(`구성 정보 없음`·`보낼 수 없음`(외부 공급자 `none`, 시연 전용 공급자)·`한도`·`서버 모름`). 구성 정보의 판 고정과 조사당 항목 수는 `sys.*`와 같이 쓴다
  (구성 정보를 읽은 결과 항목에 `sg@<판>` 표지를 달고 `sg/tools.py`가 함께 센다). `host`가 든 결과는 대외비(3)이고 머리에 `[설계 자료]` 줄이 더 붙는다. 없으면 공개(1).
- 수집 방법 조건(짝 표·짝의 선택 칸 `method`, `plant/tools/kb/eval/ROUND5.md`): 싣을 때 그 기록 종류에 수집기가 쓰는 방법 낱말인지 본다(`release.METHODS`, 짝의 것은 `kb_pair.method`).
  줄에는 `method`(`{기록 요소 이름: 방법}`)로 조건을 보인다. `host`의 구성 정보를 읽었으면 그 서버의 수집 엣지(`collect_states`와 같은 범위)의 방법으로 판단해(`related.methods_of` → `Graph.related(…, methods)`),
  그 서버가 그 방법으로 모으지 않는 기록 요소는 볼 수 없는 줄(`record: null`)로 옮기고, 조건을 만족한 `설정파일` 조건이 든 `변경` 줄에는 그 서버의 설정 파일 이름(`configs`, 8개까지, 넘으면 `configs_more`)을 붙인다.
  구성 정보가 없거나 그 종류의 방법이 적혀 있지 않으면 판단하지 않고 조건만 보인다. `host`가 없으면 조건만 있고 `configs`는 없다.
- `kb.*`라 근거 수에 들지 않는다. `evidence`·`references`에 적힌 `kb.related` ref는 **그 기법의 카드로 바꿔** 싣는다(참고한 자료에는 카드만 실린다).
- 판 목록 API의 판마다 `graph{card_hash, graph_hash, edges}`(관계가 없으면 `null`), `config.max_related`가 더해졌다.

아직 없는 것: "저장된 글 보기", 뜻 검색.
