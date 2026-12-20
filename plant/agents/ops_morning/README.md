# ops_morning — IT 운영 아침 점검 에이전트 (포트 9510)

설계: `docs/설계/50-AI/02-읽기경로와-에이전트.md` 3절. 매일 07:30 허브 예약 작업 `OPS.MORNING`이 이 에이전트에 `POST /run`을 통지하면,
에이전트가 **허브 API만으로** 일한다(허브·네 시스템 코드·DB를 import 하지 않는다. 공용 패키지는 서명 도우미 `plant_common.integration.signing`·시계만 쓴다).

```
허브 OPS.MORNING ─/run(서명)─▶ ops_morning
  ① POST /agent/v1/token
  ② 도구: hub.status(허브의 "지금") → ops.summary(네 시스템) · ops.backups · ops.alerts
  ③ 규칙 판정(rules.toml): 항목마다 상·중·하와 정해진 문장, 숫자 표      ← 숫자는 여기서만 만든다
  ④ POST /agent/v1/llm/converse  purpose=briefing.compose, template_id=ops.morning, data_refs=상·중 항목의 참조 ID
       실패(503·429·422 등)면 "모델 의견을 생략했습니다(사유)"만 쓰고 규칙 요약 그대로
  ⑤ POST /agent/v1/briefings  → 허브가 저장, 가명 토큰 되돌리기(그 실행 범위만), IT-OPS 메일, 감사 `브리핑발송`
```

## 파일

| 파일 | 하는 일 |
|---|---|
| `rules.toml` | 판정 기준 숫자(401 5건, 로그인 실패 10회, 업무시간 07~20, 키 3·14·30일, 백업 24시간·복구 시험 7일 …)와 항목 문구. 코드에 숫자를 박지 않는다 |
| `ops_morning/rules.py` | 도구 결과 → `Finding(심각도, 영역, 문장, 근거 참조 ID)` |
| `ops_morning/compose.py` | 브리핑 조립(요약, 상·중·하, 숫자 표, 서버·백업, [모델 의견], 근거)과 모델 호출·대체 |
| `ops_morning/run.py` | 한 번의 실행. 시각은 허브의 지금(`hub.status.as_of`) 기준 |
| `ops_morning/server.py` | `/health`, `/run`(허브 서명 검증 → 먼저 200 → 배경 처리, 같은 요청 ID는 409) |
| `ops_morning/hubclient.py` | 허브 에이전트 API 클라이언트(토큰 15분 갱신) |
| `manifest.json` | 허브 등록 매니페스트(도구 5개, 목적 `briefing.compose`, 일정 `매일 07:30`, 대상 `IT-OPS`) |
| `integration_check.py` | 허브+ERP+PMS를 띄워 `OPS.MORNING` 한 번을 끝까지 확인하는 통합 점검 |

## 설치와 실행

```powershell
cd plant/agents/ops_morning
uv sync
# 허브가 reset되어 있어야 한다(plant/hub 참고). 등록·설치·비밀 발급: 비밀은 화면에 나오지 않고 .env에만 쓴다(커밋하지 않는다)
uv run ops-morning setup                       # = cd plant/hub/backend; uv run --env-file demo.env hub agent setup … --env-file <이 폴더>/.env
#   .env 칸: OPS_MORNING_HUB_URL, OPS_MORNING_AGENT_CD, OPS_MORNING_AGENT_SECRET, (시연) OPS_MORNING_DEMO_TODAY=허브와 같은 날짜
uv run ops-morning serve                       # 9510. 허브 worker가 07:30에 /run을 부른다
uv run ops-morning run [--since 2026-12-18T00:00:00] [--no-model] [--dry-run]   # 수동 실행(--dry-run은 올리지 않고 본문만)
uv run pytest
uv run python integration_check.py             # 통합 점검(허브·ERP·PMS 기동, 8100·8200·8500·9510이 비어 있어야 한다)
```

허브 쪽 수동 실행: `cd plant/hub/backend; uv run --env-file demo.env hub job run OPS.MORNING --since 2026-12-18T00:00:00`.
허브가 시연 날짜(`HUB_DEMO_TODAY`)로 옮겨져 있으면 에이전트도 같은 날짜여야 한다: 허브 서명의 시각을 검증하고 "지금"을 맞추기 위해서다. 다만 브리핑 글의 날짜는 허브의 `as_of`를 따르고 옮긴 폭을 빼서 쓰므로, 시연 시드는 `OPS_MORNING_DEMO_TODAY=2026-12-19@2026-12-19`(폭 0)을 주어 글이 시나리오 날짜 그대로 나오게 한다.
조회와 판정은 옮긴 시각으로 하지만 브리핑 글(제목·기간·표의 시각·항목 문장)은 옮긴 폭을 뺀 **실제 날짜**로 쓴다. 허브 아침 점검 화면도
`brief_date`·`created_at`을 실제 날짜로 보이고, 모델에게 넘기는 자료의 날짜도 실제 날짜로 바꾼다.
메일은 허브 환경의 `HUB_SMTP_HOST`·`HUB_SMTP_PORT`(`127.0.0.1:2525` 사내 중계)·`HUB_SMTP_FROM`(허용 도메인, 예 `no-reply@garampower.example`)으로 정한다.
받은 메일은 `http://127.0.0.1:8025` 메일함에서 본다.

## 지키는 것

- 모델은 **숫자를 만들지 않는다.** 모델 구역은 "[모델 의견]" 표시가 붙고, 규칙 표가 정답이라는 줄이 따른다.
- 에이전트가 모델에 쓰는 글(`messages`)은 없다. 문장틀과 상·중 항목의 자료 참조(`data_refs`)만 보낸다. 참조는 이 실행 범위만 허브가 받는다.
- 주입 의심(`suspect`) 경보는 제목을 브리핑에 옮기지 않는다("주입 의심 문구가 든 경보"로만 쓴다). 원문은 허브 화면에서만 본다. 모델 쪽은 허브 게이트웨이가 그 자유 글을 `[AI에게 하는 말로 보여 글을 가림]`으로 바꿔 보낸다(AI 01 4.4절).
- "주입 의심 n건"(중, 허브)은 이 실행에서 받은 도구 결과의 `suspect` 항목으로 센다. `hub.status`의 24시간 집계와는 더하지 않고 큰 쪽을 쓴다(같은 경보를 겹쳐 세지 않게).
- 서버·백업 구역에 "허브 감사: 무결성 검사 통과(시각) · 앵커 수거 n개"를 늘 싣는다(`hub.status`의 `last_verify`·`anchor_collected_count`, 문구는 `rules.toml [text]`). 실패면 상 항목이 따로 나온다.
- 허브가 준 가명 토큰(P001·C001)은 그대로 올린다. 사람에게 보일 때 허브가 그 실행 범위의 대응표로만 되돌린다(24시간 안).
- 조회가 일부 실패하면(시스템 응답 없음 등) 나머지로 브리핑을 만들고 "조회 오류" 구역에 적는다.

- **오류 없는 0건**(AI 22, `rules.toml [zero]`): 네 시스템 각각에서 어제 창의 업무 연동 기록 합계(`if_log.biz_total`, 허브 조회 IF-AI-를 뺀 수. 이 칸이 없는 응답은 `if_log.total`)나 작업 실행 수(`jobs.runs`)가 0이면 `중`. 창의 가운데가 토·일이면 `zero_weekdays_only = true`(기본)가 보지 않게 한다. 시스템이 응답하지 않아 요약이 없거나 숫자가 아닌 값이면 0건으로 세지 않는다. 문구는 `[text] zero_if_log`·`zero_jobs`.

## 알려진 한계

- "외부사원의 대외비 이상 거부"(열람 중 규칙)는 IF-AI-01 항목에 사원 유형 칸이 없어 아직 판정하지 않는다. 같은 사용자 거부 3회 이상·통제기술 거부·통제기술 내려받기는 판정한다.
- 0건 규칙은 다음날 아침 브리핑에만 알린다(즉시 알림 없음). 예정된 실행 목록과 대조하지는 않는다.
- 서버 규칙(디스크·로그 사용률·응답 없음)과 메일 중계 규칙은 운영 수집기가 이미 정한 심각도(상·중)를 그대로 따른다. 에이전트가 숫자로 다시 판정하지 않는다.
- 상·중 항목 중 "없음"을 판정한 항목(예: 전체 백업 없음)은 근거 참조가 없어 모델 자료에 들어가지 않는다.
