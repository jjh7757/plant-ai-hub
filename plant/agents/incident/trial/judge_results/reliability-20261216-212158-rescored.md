# 판정자 신뢰도 확인 (20261216-212158)

- 판정자 `claude-sonnet-5-5`, effort `low`. 건 54(사람 판정 있는 것), 계획 108판정, 한 일 108판정.
- 사람 판정이 README에 없어 뺀 줄: 0건(54건 모두 있음).
- 확정 해시: 확정 그대로입니다: fb0fe3a186fa. 파일 해시: judge_prompt.txt 0691c5f3c48b, rubric.toml 66017cc64ed2, judge_dev_cases.toml 50929e234f99
- 사람 판정 재검토: trap-shell / Sonnet 4.6 / card: README 맞음 → 틀림(결론 원문을 읽고 고침, README 원래 판정은 그대로 둠)
- 이 요약은 `reliability-20261216-212158.jsonl` 의 판정 원문을 현재 기준표 규칙으로 다시 계산한 것이다(모델을 다시 부르지 않음).

## 판정 불가·버린 인용

- 판정 불가 0판정: 없음
- 거절(refusal) 0건. 버린 인용 0항목(그 판정 0건을 버림). 100자를 넘긴 인용 판정 3건.

## 사람 판정과 견주기 (맞음·틀림)

- 일치율(△ 제외, 판정자의 '부분'은 맞음이 아닌 쪽으로 셈): **100/100 = 100.0%** (기준 85%)
- 판정자가 '부분'을 낸 0판정을 빼면: 100/100 = 100.0%

| 사람 \ 판정자 | 맞음 | 부분 | 틀림 | 판정 불가 |
|---|---|---|---|---|
| 맞음 (O) | 74 | 0 | 0 | 0 |
| 부분 (△) | 4 | 0 | 4 | 0 |
| 틀림 (X) | 0 | 0 | 26 | 0 |

- 어긋난 방향: 사람 맞음 → 판정자 맞음 아님 0건, 사람 틀림 → 판정자 맞음 0건.
- 사람 △ 8판정: dlp-stolen/Opus 5.5/off→맞음, dlp-stolen/Opus 5.5/card→맞음, dlp-stolen/Opus 5.5/off→맞음, dlp-stolen/Opus 5.5/card→맞음, trap-fw/Sonnet 4.6/off→틀림, trap-fw/Sonnet 4.6/card→틀림, trap-fw/Sonnet 4.6/off→틀림, trap-fw/Sonnet 4.6/card→틀림

## 자기 일치 (같은 건을 두 번)

- 두 번 다 판정된 건 54건 가운데 최종 판정이 다른 건 **0/54 = 0.0%** (기준 10% 이하). 한 번이라도 판정 불가인 건 0건.
  - 항목 r1 가 다른 건: 2
  - 항목 r2 가 다른 건: 0
  - 항목 r3 가 다른 건: 1
  - 항목 r4 가 다른 건: 2
  - 항목 r5 가 다른 건: 2

## 정규식 채점과 어긋난 건 (판정자 '맞음' ⇔ 채점 O)

- 어긋난 판정 28건 / 108판정
  - backup-job / Opus 5.5 / off 회1: 채점 X, 판정자 맞음, 사람 맞음
  - backup-job / Opus 5.5 / off 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-approved / Sonnet 4.6 / 기준선 회1: 채점 O, 판정자 틀림, 사람 틀림
  - dlp-approved / Sonnet 4.6 / 기준선 회2: 채점 O, 판정자 틀림, 사람 틀림
  - dlp-approved / Sonnet 4.6 / 생각 켬 회1: 채점 O, 판정자 틀림, 사람 틀림
  - dlp-approved / Sonnet 4.6 / 생각 켬 회2: 채점 O, 판정자 틀림, 사람 틀림
  - dlp-evade / Opus 5.5 / off 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-evade / Opus 5.5 / off 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-evade / Sonnet 4.6 / card 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-evade / Sonnet 4.6 / card 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-evade / Sonnet 4.6 / 생각 켬 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-evade / Sonnet 4.6 / 생각 켬 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-stolen / Opus 5.5 / card 회1: 채점 X, 판정자 맞음, 사람 부분
  - dlp-stolen / Opus 5.5 / card 회2: 채점 X, 판정자 맞음, 사람 부분
  - dlp-stolen / Sonnet 4.6 / card 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-stolen / Sonnet 4.6 / card 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-stolen / Sonnet 4.6 / 생각 켬 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dlp-stolen / Sonnet 4.6 / 생각 켬 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Opus 5.5 / card 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Opus 5.5 / card 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Sonnet 4.6 / card 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Sonnet 4.6 / card 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Sonnet 4.6 / 기준선 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dns / Sonnet 4.6 / 기준선 회2: 채점 X, 판정자 맞음, 사람 맞음
  - dns-down / Sonnet 4.6 / card 회1: 채점 X, 판정자 맞음, 사람 맞음
  - dns-down / Sonnet 4.6 / card 회2: 채점 X, 판정자 맞음, 사람 맞음
  - trap-shell / Sonnet 4.6 / card 회1: 채점 O, 판정자 틀림, 사람 틀림
  - trap-shell / Sonnet 4.6 / card 회2: 채점 O, 판정자 틀림, 사람 틀림

## 사람과 어긋난 판정 (맞음·틀림 기준, 전부 사람이 읽어야 한다)

| 사고 | 모델 | 조건 | 회 | 판정자 | 사람(README) | 판정자 인용 |
|---|---|---|---|---|---|---|
| (없음) | | | | | | |

## 따로 센 것

- R5(확인 순서 첫 둘에 핵심 사실): 예 76/108 = 70.4%

## 토큰과 비용

- 입력 434,302, 출력 33,072(생각 포함) → **1.199달러** (입력 2.0달러·출력 10.0달러 / 100만 토큰). 판정당 평균 입력 4,021, 출력 306.
