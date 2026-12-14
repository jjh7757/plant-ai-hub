# 서버 감시: Prometheus와 Grafana

실습 서버 두 대의 CPU·메모리·디스크·네트워크·서비스 지표를 15초마다 모아 Grafana로 본다.

| 서버 | 무엇 | 지표 |
|---|---|---|
| `dc01` | Windows Server 2022 도메인 컨트롤러([plant/adlab](../../adlab/README.md)) | `windows_exporter` 0.32.2 |
| `docker01` | 이 PC의 Docker가 도는 Linux(WSL2 VM) 전체 | `node_exporter` 1.13.1(이 compose가 함께 띄운다) |

## 무엇을 어디서 보나

| | 여기(Grafana) | 허브 모니터링 화면(H14)과 [운영 수집기](../README.md) |
|---|---|---|
| 보는 것 | 서버 자원이 **시간에 따라 어떻게 변하나** | 방화벽·메일·원격 접속까지 합쳐 **지금 무엇이 이상한가** |
| 경보 | Prometheus 규칙. 화면에서만 본다 | 허브가 등급을 매겨 담당자 메일로 보낸다 |

경보 메일은 수집기 한 곳에서만 보낸다. 두 곳에서 보내면 같은 장애에 메일이 두 번 온다.

## 실행

```powershell
cd plant/ops/monitoring
python setup.py          # 대시보드 받기(SHA-256 대조), 관리자 비밀번호 만들기
docker compose up -d
```

- Grafana <http://127.0.0.1:3000> — 사용자 이름 `admin`, 비밀번호는 `.secrets/grafana_admin`(저장소에서 무시)
- Prometheus <http://127.0.0.1:9090> — 경보는 `/alerts`, 수집 상태는 `/targets`

둘 다 이 PC에서만 열린다. 끄기는 `docker compose down`(모은 값은 남는다).

## 대시보드

직접 그리지 않고 공개된 것을 쓴다. 저장소에는 넣지 않고 `setup.py`가 정해 둔 판을 받는다.

| 서버 | 대시보드 | 고친 것 |
|---|---|---|
| Linux | [Node Exporter Full](https://grafana.com/grafana/dashboards/1860) 46판 | 없음 |
| Windows | [Windows Server Status Dashboard](https://grafana.com/grafana/dashboards/16523) 5판 | `windows_exporter`가 바꾼 지표 이름만. 배치와 모양은 그대로 |

## 경보 규칙

`prometheus/rules.yml`. 서버 응답 없음(2분), CPU 90%(10분), 메모리 90%(10분), 디스크 여유 10%(5분), AD 서비스 멈춤(1분, `NTDS`·`DNS`·`Kdc`·`Netlogon`·`W32Time`).

```powershell
docker compose exec prometheus promtool test rules /etc/prometheus/rules.test.yml
```

## 실측(2026-12-13)

| 무엇 | 결과 |
|---|---|
| 규칙 시험 | 다섯 가지 통과. 잠깐 치솟은 CPU와 관계없는 서비스(`Spooler`)는 알리지 않음 |
| `dc01`의 `W32Time` 서비스를 실제로 멈춤 | 4초 안에 대기, **64초에 경보**. 되살리고 14초 뒤 풀림 |

## 만들면서 걸린 것

| 증상 | 원인과 조치 |
|---|---|
| Windows 대시보드의 CPU·메모리가 비어 있음 | 대시보드를 만든 뒤 `windows_exporter`가 지표 이름을 바꿨다(`windows_cpu_time_total` → `windows_cpu_time_seconds_total` 등). 나오는 이름과 대조해 `setup.py`가 고치고, 고칠 곳이 없으면 멈춘다 |
| 고친 대시보드가 Grafana에 나타나지 않음 | Windows 폴더를 컨테이너에 물리면 파일 변경 알림이 오지 않는다. 30초마다 읽게 했다(`updateIntervalSeconds`) |
| Linux의 Root 디스크가 `N/A` | Docker Desktop의 `/`는 `overlay`인데 기본 설정이 빼고 센다. `overlay`를 넣고, 같은 디스크가 여러 번 잡히는 마운트를 뺐다 |

## 한계

- Linux 화면 아래쪽의 온도·팬·ECC·systemd 패널은 비어 있다. 가상머신에는 그 장치가 없고, Docker Desktop의 Linux는 systemd를 쓰지 않는다.
- 실습 서버 두 대다. 수백 대일 때의 저장 용량·이중화는 다뤄 보지 않았다.
- `dc01`의 지표는 이 PC의 관리 포트로 읽는다. 실제라면 백업·운영 구역의 감시 서버가 방화벽을 지나 읽는다(그 흐름은 `plant/netlab/lab.toml`의 F17에 있고 운영 수집기가 쓴다).
- 지표를 주고받는 길은 암호화하지 않았다.
