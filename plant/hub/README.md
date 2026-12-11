# AI 허브 (다섯 번째 시스템, 포트 8500)

ERP·PMS·MES·그룹웨어 옆에 서는 AI 계층의 허브다. 설계는 `docs/설계/50-AI/`(00 개요, 01 허브와 게이트웨이, 02 읽기 경로와 에이전트)가 정답이고,
이 문서는 코드가 어디에 있는지만 적는다. 지금은 **AI 계층 1차 순서 2(허브 뼈대, 백엔드만)**까지다.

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
| `bf` | 아침 점검 결과 보관 | `bf_briefing` |

## 주소

- 사람: `/api/v1/auth/{login,mfa,setup,password,logout,me}`, `/api/v1/ag/agents[/{cd}/{install,suspend,resume,retire,secret}]`(IT-OPS),
  `/api/v1/au/verify`(IT-OPS·AUDIT), `/api/v1/hd/conversations[/{id}/{messages,close}]`(직원).
- 에이전트: `/agent/v1/token`, `GET /agent/v1/tools`, `POST /agent/v1/tools/{tool_cd}`, `/agent/v1/llm/converse`(지금은 503 `llm_not_ready`),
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
