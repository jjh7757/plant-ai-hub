# 조치 서버 `plantrespond`

AI 허브의 경보 조사 화면에서 누른 조치를 장비에 실행한다(설계: `docs/설계/50-AI/02` 9.8절).

| 조치 | 장비 |
|---|---|
| 주소 차단, 서버 분리 | nftables의 조치용 표 `inet hubctl`. 원래 규칙은 건드리지 않고, 정한 시간이 지나면 방화벽이 스스로 푼다 |
| 계정 잠금 | 원격 접속 서버(Guacamole)의 계정 |
| 서비스 다시 시작 | `PLANTRESPOND_SERVICES`에 적은 컨테이너만. 상태 주소가 답할 때까지 본다 |
| 설정 되돌리기(`설정복구`) | `PLANTRESPOND_CONFIGS`에 적은 설정 파일을 정해 둔 정상본으로 바꾸고 다시 시작한다. 상태 주소가 답하고 파일이 정상본과 같아야 성공이다. 바꾸기 전 파일은 `.replaced`로 남긴다 |
| 로그 백업(`로그백업`) | `PLANTRESPOND_LOG_BACKUP_DBS`에 적은 DB만. `PLANTRESPOND_LOG_BACKUP_CMD` 뒤에 `log --only <DB>`를 붙여(셸 없음, 90초) 실행하고, SQL Server에서 로그 사용률을 다시 읽어 내려갔을 때만 성공. 안 내려가면 502 `not_verified`(열린 작업이 붙잡고 있으면 그렇게 적는다) |
| 파일 정리(`파일정리`) | `PLANTRESPOND_CLEAN`에 적은 폴더 바로 아래, 패턴에 맞고 보관일이 지난 일반 파일만 지운다. **되돌릴 수 없다.** 링크·하위 폴더·새 파일은 건드리지 않고, 지우기 직전에 파일마다 다시 확인한다. 못 지운 것이 있으면 성공이라 하지 않고 몇 개를 지웠고 몇 개가 남았는지 적는다 |

`로그백업`·`파일정리`는 `해제`가 없어 422로 거절한다. 성공 응답에는 화면에 보일 `message`가 붙는다. 상태(`/if/v1/ops/state`)에는 `db_logs`(DB, 사용률, 로그 MB, 이유)와 `folders`(폴더, 지울 수 있는 파일 수·MB, 보관일)가 더해진다.
**이유(`wait`)는 SQL Server의 `log_reuse_wait_desc`를 그대로 쓰지 않고 직접 판정한다**(`devices.judge_wait`, 설계 AI 11 1.1절. 수집기의 같은 이름 함수와 규칙이 같아야 한다).
로그 백업은 끝난 뒤 사용률이 80% 아래여야 성공이다. 조금 내려갔어도 80%를 넘으면 성공이라 하지 않고, 끝나지 않은 작업이 붙잡고 있는지 알린다.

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
