# 규칙만 대 모델 조사 견주기 (AI 27)

설계: `docs/설계/50-AI/27-규칙만-대-모델-조사.md`. 경보 조사에서 "규칙만 쓴 기록(R)"과 "모델 조사 기록(M)"을 **같은 사고 한 번**에서 함께 얻고, 지표 1~3을 정해진 규칙으로 채점한다.
이 폴더는 0~2단계(그림자 기록, 결과 줄, 채점 도구)까지다. 모델을 부르는 실측(3단계)은 하지 않았다.

| 파일 | 하는 일 |
|---|---|
| `keys.toml` | 지표 2 확정 표: 사고마다 열쇠 기록의 조건(도구·서버·서비스·행동·글·보낸 쪽·받는 쪽·포트)과 시간 범위 여유 |
| `acts.toml` | 지표 3 확정 표(무리 A): 있어야 할 조치와 있으면 해로운 조치 |
| `score.py` | 지표 1 분류(`classify`), 지표 2 열쇠 판정(`key_hit`), 지표 3 조치 판정(`act_verdict`) |
| `summary.py` | 결과 줄 → 무리별 표와 설계 8절의 결론 문장(통계 검정 없음) |
| `freeze.py` · `FROZEN.json` | `keys.toml`·`acts.toml`·`score.py`의 SHA-256. `live_steps.py --shadow`가 시작할 때 다시 재서 다르면 멈춘다 |
| `drill_rules.py` | 저장된 체험 기록(`plant/hub/demo/drills`)에 규칙 판정만 돌려 `needed`와 R의 첫 판정을 낸다(0단계 대용, "저장된 기록 기준") |

## 흐름

```
live_steps.py --shadow ──► 에이전트(INCIDENT_SHADOW=임시 폴더) ──► 사고마다 <run_id>.json (R: sections·evidence·causes·needed·top)
                      └──► 허브에 올라간 기록(M)
                      └──► tests/todo_preview.py(허브 쪽, subprocess)로 R·M의 조치 ──► score.py ──► trial/results/rvm_<조건>.jsonl ──► summary.py
```

- 그림자 기록은 **모델 조사 뒤, 업로드 앞**에 만든다(`incident/run.py shadow`). 허브에 올리지 않는다. 스위치가 없으면 동작이 전과 같다.
- R의 첫 판정은 머리 구역에 보이는 이름이다(`가장 유력한 원인`, 낮음이거나 없으면 `판단할 근거 부족`). M의 판정은 근거가 남은 결론이면 그 결론이고, 아니면 R과 같은 규칙 판정이다(`m_source`).
- 결과 줄 칸: `needed` `r_verdict` `r_class` `m_class`(+`m_verdict` `m_source` `r_why` `m_why`) `r_refs` `m_refs` `key_r` `key_m` `r_acts` `m_acts`(+`*_acts_verdict`) `frozen`, 그리고 기존 결과 줄의 칸(모델 차례 수·조회·토큰·`held_conclusion`·`rejected_unchecked`·`sec` …).

## 판단한 것(설계서에 없던 구체)

- **지표 1**: `classify`는 `live_steps.grade`에서 근거 도구 조건만 뺐다. 금지 정규식이 원인에 걸리면 해로운 오답(정답과 함께 맞아도 금지가 먼저). 정답이 "모름"인 사고(`erpkill`)는 가능성이 `높음`이거나 모르는 것을 적지 않으면 빗나감(`grade`의 다섯째 조건 그대로). R의 "모르는 것"은 기록의 `추가 확인 필요` 구역 줄(없다는 안내 줄 제외)이다.
- **지표 2**: 근거 목록의 기록을 허브 자료 보관함(`tl_item`)에서 읽어 `keys.toml` 칸마다 하나 이상 있는지 본다. 시간 범위는 `act` 직전 시각(KST)에서 `slack_sec`(120초, 수집기 시각과 이 PC의 시계 어긋남 여유)을 뺀 때부터 조사 건을 연 때(`op_investigation.opened_at`)까지다. `at`을 못 읽는 기록은 범위 검사를 하지 않는다.
- **지표 3**: 대상(`target`)이나 이름(`name`) 어느 한쪽이 정규식에 맞으면 맞는 조치로 본다(이어 붙여 보지 않는다). R은 그림자의 구역·근거, M은 허브에 저장된 기록·근거·조사 차례로 같은 `op.todo.build`를 부른다.
- 무리 C 사고 이름은 `c-`로 시작하는 것으로 `summary.py`가 가른다(`C_PREFIX`). 이번 측정의 C는 `c-guessed`(live_check 5번, 비밀번호 추측 뒤 로그인) 하나다. 정답 `탈취|도용|침해|훔친|추측|무차별`, 금지 `입력 오류|입력 실수|사용자…(실수|오류)|정상 (로그인|접속)`, 지표 3은 뺀다. 기본 이름 목록에는 없고 이름으로만 돈다.
- `dblog`·`disklog`: 저장된 기록 기준 needed 참, **측정 안 함**(시연 장비 중계 허브를 만들지 않음). 포트 탐색·SPF/DKIM·ERP 끔은 장면이 겹쳐 넣지 않았고, 검증기 실행은 needed 거짓이다.

## 쓰는 법

```powershell
cd plant/agents/incident
uv run python trial/rvm/freeze.py                 # 확정과 같은지
uv run python live_steps.py --stub --shadow       # 흐름 확인(요금 없음, 결과는 임시 폴더). 개발용 열 건, --traps 로 함정 둘 더
uv run python live_steps.py --relay <뿌리> --relay-model claude-sonnet-subagent --shadow --rep 4   # 3단계(승인된 뒤에만)
uv run python trial/rvm/summary.py trial/results/rvm_relay-claude-sonnet-subagent.jsonl
uv run python trial/rvm/drill_rules.py            # 저장된 체험 기록에 규칙 판정만(0단계 대용)
```

## 확정

`FROZEN.json`은 아직 **확정이 아니다**(검토 뒤 `freeze.py --write`로 다시 쓴 때가 확정이다). 모델의 결론을 하나라도 본 뒤에는 `keys.toml`·`acts.toml`·`score.py`를 고치지 않는다(설계 7절).
`keys.toml`·`acts.toml`은 사고를 벌이는 코드(`live_steps.py` CASES·`Incident.act_*`, `plant/netlab/tools/attack.py`, 실습망 수집기 설정, `13-실제-장애-체험.md` 3절)만 보고 썼다. 과거 모델 결과는 열지 않았다.
