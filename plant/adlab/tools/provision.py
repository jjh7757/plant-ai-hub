# /// script
# requires-python = ">=3.12"
# dependencies = ["pywinrm==0.5.0"]
# ///
"""설치가 끝난 Windows Server를 도메인 컨트롤러로 만든다. 순서대로 한 번씩, 다시 돌려도 된다.

    uv run tools/provision.py tools     (인터넷 필요) 평가판 활성화, windows_exporter 받기(SHA-256 대조)
    uv run tools/provision.py promote   인터넷 카드를 떼고 도메인을 만든다(재시작 두 번)
    uv run tools/provision.py org       org.toml대로 OU·그룹·사용자, 헬프데스크 위임, AD 휴지통
    uv run tools/provision.py policy    비밀번호 규칙과 그룹 정책
    uv run tools/provision.py monitor   windows_exporter(CPU·메모리만)
"""

from __future__ import annotations

import json
import sys
import tomllib

from ad import DOMAIN, NETBIOS, ROOT, compose, env, ps, upload, wait_ready

EXPORTER = "https://github.com/prometheus-community/windows_exporter/releases/download/v0.32.2/windows_exporter-0.32.2-amd64.msi"
EXPORTER_SHA = "03978be4ba62fcc3577e8c30e7dedc6f97fdae0dc2d65cd09aba5b1db8b26719"
DC_READY = "(Get-ADDomain).DNSRoot + ' ' + (Test-Path \"\\\\$env:COMPUTERNAME\\SYSVOL\")"


def tools() -> None:
    print(ps(f"""
New-Item -ItemType Directory -Force C:\\adlab | Out-Null
cscript //nologo C:\\Windows\\System32\\slmgr.vbs /ato
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$f = 'C:\\adlab\\windows_exporter.msi'
Invoke-WebRequest '{EXPORTER}' -OutFile $f -UseBasicParsing
if ((Get-FileHash $f -Algorithm SHA256).Hash -ne '{EXPORTER_SHA}') {{ Remove-Item $f; throw '받은 파일의 해시가 다릅니다' }}
$p = Get-CimInstance SoftwareLicensingProduct -Filter "PartialProductKey IS NOT NULL AND Name LIKE 'Windows%'"
"활성화 상태 $($p.LicenseStatus)(1이면 됨), 남은 날 $([int]($p.GracePeriodRemaining / 1440))"
""", timeout=300))


def promote() -> None:
    compose("up", "-d", internet=False)  # 카드 구성이 바뀌므로 컨테이너를 다시 만든다(Windows는 정상 종료된다)
    wait_ready(10)
    if ps("(Get-CimInstance Win32_ComputerSystem).DomainRole") != "5":
        ps("""
Get-NetAdapter | Where-Object Name -ne 'LAN' | Disable-NetAdapter -Confirm:$false
Set-NetIPInterface -InterfaceAlias LAN -AutomaticMetric Enabled
Install-WindowsFeature AD-Domain-Services, DNS, GPMC -IncludeManagementTools | Out-Null
""", timeout=900)
        ps(f"""
Import-Module ADDSDeployment
$p = ConvertTo-SecureString '{env()["DSRM_PASSWORD"]}' -AsPlainText -Force
Install-ADDSForest -DomainName '{DOMAIN}' -DomainNetbiosName '{NETBIOS}' -InstallDns -SafeModeAdministratorPassword $p -NoRebootOnCompletion -Force -WarningAction SilentlyContinue | Out-Null
shutdown /r /t 5
""", timeout=900)
    wait_ready(20, DC_READY, f"{DOMAIN} True")
    print(ps(f"""
# 모르는 이름은 사내 DNS에 묻는다. 루트 힌트로 인터넷에 묻지 않는다
Set-DnsServerForwarder -IPAddress 10.90.40.53 -UseRootHint $false
Set-DnsClientServerAddress -InterfaceAlias LAN -ServerAddresses 127.0.0.1
if (-not (Get-DnsServerZone -Name '40.90.10.in-addr.arpa' -ErrorAction SilentlyContinue)) {{
  Add-DnsServerPrimaryZone -NetworkId '10.90.40.0/24' -ReplicationScope Forest -DynamicUpdate Secure
}}
ipconfig /registerdns | Out-Null
Restart-Service Netlogon
Start-Sleep 10
nltest /dsregdns | Out-Null
Start-Sleep 5
$srv = (Resolve-DnsName _ldap._tcp.dc._msdcs.{DOMAIN} -Type SRV -Server 127.0.0.1).NameTarget
if (-not $srv) {{ throw '도메인 컨트롤러 기록이 DNS에 없습니다' }}
$d = Get-ADDomain; "도메인 $($d.DNSRoot), NetBIOS $($d.NetBIOSName), 수준 $($d.DomainMode)"
""", timeout=120))


def run_file(name: str, args: str = "") -> None:
    upload((ROOT / "ps" / name).read_text(encoding="utf-8"), f"C:\\adlab\\{name}")
    print(ps(f"& C:\\adlab\\{name} {args}", timeout=600))


def org() -> None:
    data = tomllib.loads((ROOT / "org.toml").read_text(encoding="utf-8"))
    upload(json.dumps(data, ensure_ascii=False), "C:\\adlab\\org.json")
    service = ";".join(f"{key}={env()[key]}" for _, key in data["service"].values())
    run_file("org.ps1", f"-UserPassword '{env()['USER_PASSWORD']}' -ServicePasswords '{service}'")


def monitor() -> None:
    print(ps("""
# 수집 항목은 설치할 때 정한다. 바꿔서 다시 돌려도 되게, 있으면 지우고 새로 설치한다
if (Get-Service windows_exporter -ErrorAction SilentlyContinue) { Start-Process msiexec -ArgumentList '/x C:\\adlab\\windows_exporter.msi /qn' -Wait }
$a = '/i C:\\adlab\\windows_exporter.msi /qn ENABLED_COLLECTORS=cpu,memory,logical_disk,physical_disk,net,os,system,process,service,time,ad,dns LISTEN_PORT=9182'
$r = (Start-Process msiexec -ArgumentList $a -Wait -PassThru).ExitCode
if ($r -notin 0, 3010) { throw "msiexec $r" }
# 로그인이 없는 서비스다. 수집기(백업·운영 구역)와 이 PC의 관리 길에서만 닿게 한다
Get-NetFirewallRule -DisplayName '*windows_exporter*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Remove-NetFirewallRule -Name ADLAB-Exporter -ErrorAction SilentlyContinue
New-NetFirewallRule -Name ADLAB-Exporter -DisplayName 'ADLAB windows_exporter (collector only)' -Direction Inbound -Protocol TCP `
  -LocalPort 9182 -RemoteAddress 10.90.60.0/24, 10.90.40.20 -Action Allow -Profile Any | Out-Null
(Get-Service windows_exporter).Status
""", timeout=300))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    steps = {"tools": tools, "promote": promote, "org": org, "policy": lambda: run_file("policy.ps1"), "monitor": monitor}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    steps[sys.argv[1]]()
