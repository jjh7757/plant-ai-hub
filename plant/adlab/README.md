# plant/adlab — Windows Server와 Active Directory 실습 환경

Windows Server 2022(평가판)를 가상머신으로 설치하고 도메인 컨트롤러로 만든다. 망 실습(`plant/netlab`)의 **업무 서버 구역에 실제 서버처럼 붙고**(10.90.40.21), 다른 구역과는 그 방화벽을 거쳐서만 통한다.

**실무 운영 경험이 아니다.** 서버 한 대, 사용자 23명의 실습이다. 못 다루는 것은 아래 "한계"에 적었다.

## 구성

```
Docker 컨테이너 adlab-dc01-1 ── QEMU/KVM ── DC01 (Windows Server 2022, 3GB)
  br0(다리) ─ netlab의 업무 서버 구역        AD DS · DNS · 그룹 정책 · windows_exporter
```

| 파일 | 내용 |
|---|---|
| `org.toml` | 부서·사람·관리 계정의 **원본**. ERP 시연 자료와 같은 사번·부서 |
| `vm/` | 가상머신을 돌리는 컨테이너, 무인 설치 답안 파일, 첫 로그온 스크립트 |
| `ps/org.ps1` | OU·그룹·사용자, 헬프데스크 위임, AD 휴지통 |
| `ps/policy.ps1` | 비밀번호 규칙, 그룹 정책 둘 |
| `tools/ad.py` | 켜기·끄기·화면 찍기·명령 실행 |
| `tools/provision.py` | 활성화 → 도메인 → 조직 → 정책 → 감시 |
| `tools/verify.py` | 정의대로인지, 실제로 듣는지 확인(21가지) |

## 실행

필요한 것: KVM이 되는 Docker(WSL2), `uv`, 떠 있는 `plant/netlab`, [Windows Server 2022 평가판 ISO](https://www.microsoft.com/en-us/evalcenter/download-windows-server-2022)(영문 64비트, 약 5GB).

- **무인 설치는 Microsoft 평가판 사용 조건에 동의한 것으로 진행한다**(`autounattend.xml`의 `AcceptEula`). 조건을 읽고 동의한 사람이 실행한다.
- 평가판은 180일이다. 설치 뒤 10일 안에 인터넷으로 활성화해야 저절로 꺼지지 않는다(`provision.py tools`가 한다).
- ISO가 다운로드 폴더에 없으면 환경 변수 `ADLAB_ISO`로 알려 준다. 비밀번호는 `.secrets/ad.env`에 만들어진다(저장소에서 무시).

```powershell
cd plant/adlab
uv run tools/ad.py up --internet       # 무인 설치 약 5분
uv run tools/provision.py tools        # 활성화, windows_exporter 받기(SHA-256 대조)
uv run tools/provision.py promote      # 인터넷 카드를 떼고 도메인 만들기, 약 5분
uv run tools/provision.py org
uv run tools/provision.py policy
uv run tools/provision.py monitor
uv run tools/verify.py
```

평소에는 `uv run tools/ad.py up`과 `down`만 쓴다. 화면을 직접 다루려면 원격 데스크톱으로 `127.0.0.1:53389`에 `GARAM\Administrator`(비밀번호는 `.secrets/ad.env`의 `ADMIN_PASSWORD`)로 들어간다.

## 정한 것

| 정한 것 | 이유 |
|---|---|
| 비밀번호 9자·복잡성·90일·최근 3개 금지·5회 잠금 | ERP 로그인 정책(`sy_login_policy`)과 같은 값. 한쪽을 바꾸면 같이 바꾼다 |
| 관리 계정(`a-사번`)을 일상 계정과 나누고 14자·60일 | 메일·웹을 쓰는 계정이 뚫려도 도메인까지 넘어가지 않게 |
| 헬프데스크는 도메인 관리자가 아니라 **직원 OU의 비밀번호 초기화·잠금 해제만** 위임 | 자주 하는 일 때문에 큰 권한을 주지 않는다. 관리 계정 OU는 위임에서 빠진다 |
| 소속 외 근로자는 계약 끝 날에 계정 만료 | 사람이 잊어도 닫힌다 |
| DC의 그룹 정책: NTLMv2만, LLMNR 끔, SMB1 끔, 로그인·계정 관리 감사 | 낡은 인증과 이름 속이기를 막고, 잠김(4740)·로그인 실패를 기록으로 남긴다 |
| 가상 데스크톱 OU의 그룹 정책: 원격 로그인은 `GRP-VDI`만 | 데스크톱(`plant/vdilab`)이 로그인 때 이 정책을 읽어 막는 것까지 그쪽 검증에서 확인했다 |
| DC는 인터넷으로 나가지 못한다 | 활성화할 때만 NAT 카드를 붙이고 도메인을 만들기 전에 뗀다 |
| 원격 관리(RDP·WinRM)는 점프 서버 구역과 이 PC의 루프백에서만 | 구역 방화벽(F18)과 Windows 방화벽 양쪽에서 막는다 |
| 도메인 이름 `corp.garampower.internal` | `.internal`은 ICANN이 사설용으로 예약했다(2024-07-29 이사회 결의 2024.07.29.06) |

## 만들면서 걸린 것

1. **Windows DNS 서버는 `.example`로 끝나는 영역을 거절한다**(오류 123). 처음 이름 `corp.garampower.example`로 승격하니 겉으로는 성공했는데 DNS 영역이 없어 아무도 DC를 찾지 못했다. `.com`·`.local`·`.internal`은 되고 `.example`만 안 되는 것을 하나씩 만들어 보며 확인했다.
2. **시계가 9시간 늦었다.** Windows는 하드웨어 시계를 현지 시각으로 읽는데 가상머신이 UTC를 줬다. Kerberos는 5분만 어긋나도 로그인을 거절한다.
3. **DC로 들어오는 패킷만 사라졌다.** Docker 브리지가 보낸 방송을 되돌려 주는 바람에 컨테이너 안 다리가 가상머신의 위치를 바깥쪽으로 잘못 배웠다. 바깥쪽 포트의 주소 학습을 껐다.
4. **구역 방화벽은 열었는데 Windows 방화벽이 막았다.** 점프 서버 → DC 관리 접속이 안 되는 것을 `netlab/tools/verify.py`가 잡았다.

## 직접 해 볼 것

1. 원격 데스크톱으로 들어가 "Active Directory Users and Computers"에서 직원 한 명을 일부러 5번 틀려 잠그고 풀어 본다. 보안 기록에서 4740과 4767을 찾는다.
2. "Active Directory Administrative Center" → Deleted Objects에서 지운 계정을 되살린다. 휴지통이 없었다면 무엇이 필요했을지(시스템 상태 백업, 권한 있는 복원) 설명해 본다.
3. `gpresult /r`과 "Group Policy Management"로 DC에 무슨 정책이 왜 걸렸는지 본다.
4. 비밀번호 규칙은 왜 OU에 건 그룹 정책으로 나눌 수 없고 세분화된 암호 정책(PSO)을 써야 하는지 설명해 본다.

## 실측

2026-12-13, 이 PC(Docker Desktop, WSL2 중첩 가상화). 디스크를 지우고 처음부터 다시 설치했다(정책 단계의 스크립트 오류 하나는 그때 고쳐 이어서 돌렸다).

| 검증 | 결과 |
|---|---|
| `verify.py` | 21/21. 마지막 판으로 열 번 돌려 첫 번째에서 한 건이 실패했는데, 내용을 남기지 않아 원인을 모른다(뒤이은 아홉 번은 모두 통과. 지금은 실패 내용을 파일에 쌓는다). 5회 실패 잠금과 4740 기록, 헬프데스크의 해제 성공·관리 계정 변경 거절·스스로 관리자 되기 거절, 지운 계정이 같은 SID·그룹·비밀번호로 복구 |
| `netlab/tools/verify.py` | 데스크톱 풀까지 켜고 허용 50건 열림, 차단 444건 막힘, 실패 0. 가상 데스크톱 구역에서는 로그인에 필요한 포트만 열린다 |
| 종료·재시작 | 정상 종료 9초, 켜서 관리 접속까지 약 1분. `windows_exporter`는 부팅 2분 20초쯤 뒤에 뜬다 |
| 감시 값 | 2코어 부하에서 수집기 50.3%, Windows 성능 카운터 50.0% |

## 한계

- **DC가 한 대다.** 실제로는 둘 이상 두고 복제한다. 이 구성은 DC가 멈추면 로그인이 멈춘다.
- 가입한 컴퓨터는 Linux 데스크톱 셋(`plant/vdilab`)뿐이고 Windows PC가 없다. PC에 거는 그룹 정책(화면 잠금·USB·소프트웨어 배포)은 확인하지 못한다.
- 시스템 상태 백업과 권한 있는 복원은 하지 않았다. 복구는 AD 휴지통까지다.
- 보안 업데이트를 받지 않는다(인터넷 차단). 실제로는 WSUS 같은 사내 배포 서버가 필요하다.
- WinRM은 HTTP(5985)다. 내용은 NTLM으로 암호화되지만 서버 인증서는 확인하지 않는다.
- 시연용 직원 계정의 비밀번호가 모두 같고, 첫 로그인에 바꾸게 하지 않는다.
- ERP 등 네 시스템의 로그인은 AD와 이어지지 않는다(통합 로그인은 2차).
