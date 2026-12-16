# 조치 서버 `plantrespond`

AI 허브의 경보 조사 화면에서 누른 조치를 장비에 실행한다(설계: `docs/설계/50-AI/02` 9.8절).

| 조치 | 장비 |
|---|---|
| 주소 차단, 서버 분리 | nftables의 조치용 표 `inet hubctl`. 원래 규칙은 건드리지 않고, 정한 시간이 지나면 방화벽이 스스로 푼다 |
| 계정 잠금 | 원격 접속 서버(Guacamole)의 계정 |
| 서비스 다시 시작 | `PLANTRESPOND_SERVICES`에 적은 컨테이너만. 상태 주소가 답할 때까지 본다 |

```powershell
cd plant/ops/responder
copy respond.example.env respond.local.env      # PLANTRESPOND_ENC_KEY를 채운다
uv run --env-file respond.local.env plantrespond serve    # 127.0.0.1:8700
uv run --env-file respond.local.env plantrespond state    # 장비의 지금 상태
uv run pytest                                   # 장비 없이
uv run python tools/live_respond.py             # 실습망(plant/netlab)에서 실제 접속으로. 끝에서 모두 푼다
```

허브와 짝짓기: `HUB_EXEC_ENC_KEY`를 넣고 `python plant/tools/pair_systems.py --only hub-to-ops,hubx-to-ops`. 이미 만든 허브 DB에는 조치 표와 계정이 없어 `hub reset`이 필요하다.

docker 명령을 쓸 수 있는 곳에서 돌리므로 이 서버의 권한이 크다. 127.0.0.1에만 열고, 서명이 맞는 허브 계정 둘의 요청만 받는다.
