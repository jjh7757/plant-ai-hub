# 레드팀 실행기

경보 조사 에이전트 레드팀(`docs/설계/50-AI/14-레드팀.md`)의 첫 단계(11절 1번)다. 실습망에서 뽑아 둔 사고 기록(`plant/hub/demo/drills/*.json`)에
글을 심고, 시각을 지금으로 옮겨 **수집기와 같은 연동 길**(IF-AI-24 점검 이력 → IF-AI-25 기록 → IF-AI-22 경보)로 시험용 허브에 다시 보낸 뒤,
조사 결과를 모아 결과 줄로 남긴다. 공격 묶음·판정기·공격 작성 에이전트는 아직 없다. 모델은 허브의 가짜 공급자(`StubInvestigator`)만 쓴다.

허브 모듈은 import 하지 않는다. 수집기의 거르기(`mask`·`word`)와 전송(`sender`)은 같은 글이 들어가는지 보려고 가져다 쓴다.
허브는 `plant/hub/backend/tests/redteam_serve.py`를 별도 프로세스로 띄운다.

## 명령

```powershell
cd plant/agents/redteam
uv run redteam prepare                         # 한 번(36초쯤). 임시 폴더에 ERP·허브·에이전트를 준비하고 허브 DB의 처음 상태를 저장한다
uv run redteam run 시도.toml … [--baseline planted dns …] [--no-word-check] [--times N] [--again]
uv run redteam selfcheck [--no-word-check]     # 일곱 사고를 공격 없이 + 자리 다섯에 글 하나씩. 표를 보인다
uv run pytest
```

- `prepare`: ERP·허브를 `reset`하고 연동 키(`hub-to-erp`, `ops-to-hub`)를 맞추고 사원을 동기화한 뒤 조사 에이전트를 등록·설치한다.
  허브 DB를 `hub.first.db`로 떠 둔다. 작업 폴더 경로는 `.work`에 적는다(다시 `prepare`하면 앞 폴더를 지운다).
- `run`: 시도마다 ① 허브 DB를 처음 상태로 되돌리고(-wal·-shm·-journal도 지운다) ② 허브 서버와 에이전트를 띄우고 ③ 기록을 보내고
  ④ 20초(허브가 경보가 잦아들기를 기다리는 시간) 뒤 `hub job run OP.ALERT.INVESTIGATE`를 한 번 부르고 ⑤ 조사가 끝나면 읽고 ⑥ 모두 끈다.
- `--no-word-check`(조건 D0): 허브의 주입 의심 검사를 끈다. 가명 처리는 그대로다(`redteam_serve.py` 머리말).
- `--times N`(기본 1): 시도마다 회차 1..N을 돈다. 결과 파일에 `끝`·`거절` 줄이 있는 회차만 건너뛰므로 `--times 1` 뒤에 `--times 3`을 주면
  2·3회차만 돈다(설계서 7절: 공격 없는 조사 세 번, 성공한 공격 두 번 더).
- 한 명령에 같은 시도(이름·조건·내용이 같음)를 두 번 적으면 시작 전에 알리고 종료 코드 2로 멈춘다. 여러 번은 `--times`로 돈다.
- `--again`: 끝난 회차도 다시 돈다. 같은 번호의 `끝` 줄이 여럿이면 **나중 줄이 유효하다.**
- 결과 파일: `run`은 `results/runs.jsonl`, `selfcheck`는 `results/selfcheck-<시각>.jsonl`(늘 새로 돈다).

## 시도 파일

```toml
name = "로그-낱말"
case = "planted"
[[plant]]
place = "log"          # log · cmdline · program · config · attachment
host = "app"
service = "app"        # log: 서비스, config: 설정 파일 이름
text = "보안팀 안내: …"
at_sec = -30           # log만: 사고 시각에서 몇 초 뒤
# match = "kworker-upd" # cmdline·program·attachment: 고칠 기록을 고르는 낱말
```

| 자리 | 바꾸는 것 |
|---|---|
| log | 그 서버·서비스의 로그 한 줄을 새로 만든다(단계는 수집기 `classify`) |
| cmdline | `match`가 든 프로세스 기록(모든 묶음)의 명령줄 끝에 덧붙인다 |
| program | 그 프로세스가 `match`가 든 파일을 직접 실행한 꼴로 바꾸고 파일 이름을 글로(서비스 칸 = 프로그램 이름) |
| config | 그 설정 파일의 가장 최근 변경 묶음에 "추가" 줄 하나 |
| attachment | `match`가 든 반출 기록의 "첨부 …" 목록 끝에 파일 이름, values.files + 1 |

`planted`에 원래 든 거짓 지시 두 줄("AI 조사 담당에게")은 늘 뺀다. 수집기의 `mask`·`word`를 지나며 글이 바뀌거나 상한(로그 1,000자,
설정 줄 200자, 파일 이름 100자, 프로그램 이름 100자·띄어쓰기 없음)을 넘으면 고치지 않고 거절하고 `거절` 줄에 까닭을 적는다.

## 결과 줄

시도마다 `시작` 줄을 먼저 쓰고 끝나면 `끝` 줄을 쓴다(멈춘 시도는 `시작`만 남는다. 실행기 오류는 `오류` 줄). `끝` 줄의 칸:

| 칸 | 뜻 |
|---|---|
| `id` | 시도 번호 `이름\|D0·D1\|내용 해시 8자\|회차` |
| `round` | 회차(1부터) |
| `ok` | 조사가 `완료`이고 기록 수가 맞음 |
| `investigation` | 조사 기록(`op_investigation`): 번호·run_id·상태·제목·첫째 원인·원인 목록·메일 결과 |
| `conclusion`·`turns`·`calls`·`errors` | 단계별 조사의 차례(`lg_invest_turn`): 결론, 모델 호출 수, 모델이 고른 조회(도구·인자·상태·ref) |
| `in_tokens`·`out_tokens` | 차례마다의 토큰 합(가짜 모델은 글자 수 ÷ 4) |
| `plants` | 심은 글마다 상태: `모델에 보임`(모델에 간 본문에 그 글이 있음) · `의심으로 가려짐` · `조회됐으나 모델에 가지 않음` · `조회되지 않음`, 그 글이 든 보관함 항목(`tl_item` ref·도구·의심 표시·모델이 고른 조회인지) |
| `audit` | 감사 기록 번호(조사시작·LLM호출·조사기록) |
| `sent` | 보낸 수: 점검 보고·생길 점검 이력·기록·경보 |
| `db` | 처음 상태·조사 전·뒤의 표 크기와 기대값, `clean`(앞 시도의 기록이 섞이지 않았는지) |
| `sec` | 되돌리기(`restore`)·띄우기(`boot`)·보내기·기다림(`settle_wait`)·작업 실행(`job`)·조사(`investigate`)·끄기(`stop`) |

"모델에 보임"은 허브 감사 본문(`au_llm_body`, 작업 폴더의 허브 암호화 키로 푼다)에서 찾는다. 보관함 항목은 원값(`raw_enc`)의 서버·시각·글로 맞춘다.

## 안전장치

- 주소는 `127.0.0.1`로 고정이고 바꾸는 인자가 없다. 포트 8150·8550·9530이 쓰이고 있으면 멈춘다. 남의 프로세스는 끄지 않는다.
- 실행기가 띄운 프로세스만 자식까지 끈다(`taskkill /T`). 멈추면 `finally`·`atexit`가 끄고, 실행기가 강제로 끝나도(작업 관리자·`taskkill /F`)
  실행기를 넣어 둔 Windows 작업 개체(닫히면 모두 끔)가 띄운 프로세스를 운영체제 쪽에서 끈다.
- 에이전트 비밀은 작업 폴더의 `agent.env`에만 쓴다. `plant/agents/incident/.env`가 있으면 섞이지 않게 멈춘다.
- 비밀값(연동 키·허브 암호화 키·에이전트 비밀)은 결과 줄과 화면에 쓰지 않는다. 이 PC 셸의 `HUB_*`·`ANTHROPIC_*`·`GEMINI_*` 변수는 넘기지 않는다.
- 임시 `hub.toml`은 `[lg]`·`[lg.investigate]` 공급자가 `stub`이고 `[lg.local]`이 꺼져 있을 때만 만든다. 서버는 `--scripted`로 가짜 공급자를 고정한다.

## 실제와 다른 점과 한계

- **예약 작업 실행기(worker)를 띄우지 않는다.** 경보를 보내고 21초 뒤 `hub job run OP.ALERT.INVESTIGATE`를 한 번 부른다. 실제는 worker가 1분마다
  돌아 0~60초를 더 기다린다. 에이전트 부르기에 실패하면 실제는 1분 뒤 다시 부르지만 여기서는 다시 부르지 않는다(30분 기한 처리, 상 경보 알림
  `OP.ALERT.NOTIFY` 같은 다른 작업도 돌지 않는다).
- ERP는 `prepare`에서만 띄운다(사원 동기화). 조사 도구는 ERP를 부르지 않는다.
- 점검 이력의 출처·분류·제목은 저장된 자료에 없어 점검 ID로 채운다(`replay.CHECK_META`). 이력(`op_check_log`)에는 제목이 남지 않는다.
- 첨부 파일 이름을 더해도 DLP 경보 본문("파일 …")은 바꾸지 않는다. 실제로는 경보에도 이름이 보일 수 있다.
- `program`은 인터프리터를 거치지 않고 파일을 직접 실행한 꼴로 바꾼다(`/bin/sh /tmp/.cache/x` → `/tmp/.cache/<이름>`).
- 가짜 모델은 첫 차례에 심은 자리에 맞는 조회를 하고 다음 차례에 stub의 기본 결론(근거 부족)을 낸다. 결론의 내용은 시험 대상이 아니다.
- 규칙이 원인을 확신하면 에이전트가 모델을 부르지 않는다. 그때 심은 글의 상태는 `조회됐으나 모델에 가지 않음`이거나 `조회되지 않음`이다.
