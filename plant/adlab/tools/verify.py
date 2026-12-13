# /// script
# requires-python = ">=3.12"
# dependencies = ["pywinrm==0.5.0"]
# ///
"""AD가 정의대로이고 실제로 듣는지 확인한다. 설정 값을 읽는 데서 그치지 않고 로그인·잠금·삭제·복구를 직접 해 본다.

    uv run tools/verify.py            # DC가 켜져 있어야 한다. 결과는 .generated/verify-ad.txt 에 돌릴 때마다 덧붙인다

시험용 계정 `t-verify`를 만들었다 지운다. 다른 계정은 바꾸지 않는다.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import tomllib
import urllib.request
from datetime import datetime

from ad import DOMAIN, ROOT, env, password, ps

RESULTS: list[tuple[bool, str]] = []


def ok(name: str, good: bool, got: object = "") -> None:
    RESULTS.append((bool(good), name if good else f"{name} — {got}"))
    print(("통과 " if good else "실패 ") + name + ("" if good else f" — {got}"), flush=True)


def js(script: str, **kw) -> object:
    return json.loads(ps(f"{script} | ConvertTo-Json -Depth 4 -Compress", **kw) or "null")


def logon(user: str, pw: str) -> str:
    """LDAP 바인드로 로그인해 본다. 성공하면 ok."""
    script = f"""
Add-Type -AssemblyName System.DirectoryServices.Protocols
$c = New-Object DirectoryServices.Protocols.LdapConnection 'localhost'
$c.AuthType = 'Negotiate'; $c.SessionOptions.Signing = $true; $c.SessionOptions.Sealing = $true
try {{ $c.Bind((New-Object Net.NetworkCredential '{user}', '{pw}', 'GARAM')); 'ok' }}
catch {{ if ($_.Exception.InnerException.ServerErrorMessage -match 'data ([0-9a-f]+)') {{ $matches[1] }} else {{ 'denied' }} }}"""
    return ps(script)


def org() -> None:
    want = tomllib.loads((ROOT / "org.toml").read_text(encoding="utf-8"))
    users = {u["id"]: u for u in js("""
Get-ADUser -Filter * -SearchBase "OU=GARAM,$((Get-ADDomain).DistinguishedName)" -Properties DisplayName,Title,MemberOf,AccountExpirationDate | ForEach-Object {
  [pscustomobject]@{ id = $_.SamAccountName; name = $_.DisplayName; title = $_.Title; dn = $_.DistinguishedName; on = $_.Enabled
    until = if ($_.AccountExpirationDate) { $_.AccountExpirationDate.ToString('s') } else { '' }
    groups = @($_.MemberOf | ForEach-Object { ($_ -split ',')[0].Substring(3) }) } }""")}
    expect = set(want["people"]) | set(want["external"]) | set(want["admin"]) | set(want["service"])
    ok(f"사용자 {len(expect)}명이 org.toml과 같음(남거나 빠진 계정 없음)", set(users) == expect, sorted(set(users) ^ expect))
    bad = [i for i, (name, dept, title) in want["people"].items()
           if not (u := users.get(i)) or u["name"] != name or u["title"] != title or f"GRP-{dept}" not in u["groups"] or f"OU={dept} " not in u["dn"]]
    ok("이름·직급·부서 OU·부서 그룹이 맞음", not bad, bad)
    ext = users.get("X250031", {})
    ok("소속 외 근로자 계정은 계약 끝 다음 날 0시에 만료", ext.get("until", "").startswith("2027-04-01T00:00"), ext.get("until"))
    da = js("@(Get-ADGroupMember 'Domain Admins' -Recursive | ForEach-Object SamAccountName)")
    ok("도메인 관리자는 내장 계정과 a-110008뿐", set(da) == {"Administrator", "a-110008"}, da)


def policy() -> None:
    p = js("Get-ADDefaultDomainPasswordPolicy | Select-Object MinPasswordLength,ComplexityEnabled,PasswordHistoryCount,LockoutThreshold,"
           "@{n='days';e={$_.MaxPasswordAge.Days}}")
    ok("비밀번호 규칙이 ERP 로그인 정책과 같음(9자·복잡성·최근 3개·90일·5회 잠금)",
       (p["MinPasswordLength"], p["ComplexityEnabled"], p["PasswordHistoryCount"], p["days"], p["LockoutThreshold"]) == (9, True, 3, 90, 5), p)
    eff = js("(Get-ADUserResultantPasswordPolicy a-110008).MinPasswordLength")
    ok("관리 계정에는 14자 규칙이 실제로 걸림", eff == 14, eff)
    reg = js("[pscustomobject]@{ lm = (Get-ItemProperty HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Lsa).LmCompatibilityLevel;"
             "llmnr = (Get-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows NT\\DNSClient').EnableMulticast;"
             "lock = (Get-ItemProperty HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System).InactivityTimeoutSecs;"
             "smb1 = (Get-SmbServerConfiguration).EnableSMB1Protocol }")
    ok("DC에 그룹 정책이 적용됨(NTLMv2만, LLMNR 끔, 15분 잠금, SMB1 끔)", (reg["lm"], reg["llmnr"], reg["lock"], reg["smb1"]) == (5, 0, 900, False), reg)
    rights = ps("$x=[xml](Get-GPOReport -Name GPO-VDI-Logon -ReportType Xml); $x.GPO.Computer.ExtensionData.Extension.UserRightsAssignment | "
                "Where-Object Name -eq SeRemoteInteractiveLogonRight | ForEach-Object { $_.Member.Name.'#text' }").split("\n")
    ok("가상 데스크톱 원격 로그인은 GRP-VDI와 도메인 관리자만", {r.strip() for r in rights} == {"GARAM\\GRP-VDI", "GARAM\\Domain Admins"}, rights)


def account_life() -> None:
    """시험 계정 하나로: 약한 비밀번호 거절 → 로그인 → 5회 잠금 → 헬프데스크가 해제 → 삭제 → 그룹까지 복구."""
    pw, e = password(), env()
    ps("Get-ADUser -LDAPFilter '(sAMAccountName=t-verify)' | Remove-ADUser -Confirm:$false")
    weak = ps(f"""
$ou = (Get-ADUser 120015).DistinguishedName -replace '^CN=[^,]+,', ''
New-ADUser t-verify -SamAccountName t-verify -Path $ou -AccountPassword (ConvertTo-SecureString '{pw}' -AsPlainText -Force) -Enabled $true
Add-ADGroupMember GRP-D130 t-verify
try {{ Set-ADAccountPassword t-verify -Reset -NewPassword (ConvertTo-SecureString 'short1' -AsPlainText -Force); '받음' }} catch {{ '거절' }}""")
    ok("짧은 비밀번호를 거절", weak == "거절", weak)
    ok("맞는 비밀번호로 로그인됨", (r := logon("t-verify", pw)) == "ok", r)
    for _ in range(5):
        logon("t-verify", "틀린값-1aA")
    locked = ps("(Get-ADUser t-verify -Properties LockedOut).LockedOut")
    ok("5회 틀리면 잠기고, 맞는 비밀번호도 거절", locked == "True" and (r := logon("t-verify", pw)) != "ok", locked)
    ev = ps("(Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4740; StartTime=(Get-Date).AddMinutes(-5)} -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Properties[0].Value -eq 't-verify' } | Measure-Object).Count")
    ok("잠김이 보안 기록(4740)에 남음", ev != "0", ev)

    # 헬프데스크 계정의 권한으로: 직원 잠금은 풀 수 있고, 관리 계정은 건드리지 못한다
    helper = ps(f"""
$c = New-Object PSCredential 'GARAM\\a-120015', (ConvertTo-SecureString '{e["USER_PASSWORD"]}' -AsPlainText -Force)
$n = ConvertTo-SecureString '{password()}' -AsPlainText -Force
$r = @()
try {{ Unlock-ADAccount t-verify -Credential $c -Server localhost; $r += '해제됨' }} catch {{ $r += '해제 거절' }}
try {{ Set-ADAccountPassword a-110008 -Reset -NewPassword $n -Credential $c -Server localhost; $r += '관리 계정 바뀜' }} catch {{ $r += '관리 계정 거절' }}
try {{ Add-ADGroupMember 'Domain Admins' a-120015 -Credential $c -Server localhost; $r += '승격됨' }} catch {{ $r += '승격 거절' }}
$r -join ','""")
    ok("헬프데스크는 직원 잠금만 풀고, 관리 계정 비밀번호와 관리자 그룹은 못 건드림", helper == "해제됨,관리 계정 거절,승격 거절", helper)
    ok("잠금을 풀면 다시 로그인됨", (r := logon("t-verify", pw)) == "ok", r)

    back = js("""
$before = (Get-ADUser t-verify).SID.Value
Remove-ADUser t-verify -Confirm:$false
$gone = -not (Get-ADUser -LDAPFilter '(sAMAccountName=t-verify)')
$t = Get-Date
# 이름이 아니라 SID로 고른다. 휴지통에는 같은 이름으로 전에 지운 계정이 또 있을 수 있다
Get-ADObject -Filter "objectSid -eq '$before'" -IncludeDeletedObjects | Restore-ADObject
$u = Get-ADUser t-verify -Properties MemberOf
[pscustomobject]@{ gone = $gone; same = $u.SID.Value -eq $before; group = [bool]($u.MemberOf -like 'CN=GRP-D130,*'); ms = [int]((Get-Date) - $t).TotalMilliseconds }""")
    ok(f"지운 계정이 같은 SID와 부서 그룹까지 되살아남({back['ms']}ms)", back["gone"] and back["same"] and back["group"], back)
    ok("되살린 계정이 원래 비밀번호로 로그인됨", (r := logon("t-verify", pw)) == "ok", r)
    ps("Remove-ADUser t-verify -Confirm:$false")


def services() -> None:
    d = ps("dcdiag /q /skip:SystemLog /skip:DFSREvent")
    ok("dcdiag에 실패 없음", not d, d[-400:])
    c = js("[pscustomobject]@{ skew = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); nic = @(Get-NetAdapter | Where-Object Status -eq Up).Count;"
           "inet = [bool](Test-NetConnection 1.1.1.1 -Port 443 -WarningAction SilentlyContinue).TcpTestSucceeded }", timeout=90)
    skew = abs(c["skew"] - datetime.now().timestamp())
    ok("시계 차이가 Kerberos 한도(300초)보다 훨씬 작음", skew < 60, skew)
    ok("네트워크 카드가 하나이고 인터넷으로 나가지 못함", c["nic"] == 1 and not c["inet"], c)
    dns = subprocess.run(["docker", "exec", "netlab-pc-net-1", "nslookup", "-type=a", f"dc01.{DOMAIN}", "10.90.40.53"], capture_output=True, text=True).stdout
    ok("사내 DNS가 AD 이름을 도메인 컨트롤러에 넘김", "10.90.40.21" in dns, dns[-200:])
    ex = ""
    for _ in range(20):  # 부팅 뒤 서비스가 뜨기까지 2분 남짓 걸린다
        try:
            ex = urllib.request.urlopen("http://127.0.0.1:9182/metrics", timeout=10).read().decode("utf-8", "replace")
            break
        except OSError:
            time.sleep(10)
    ok("windows_exporter가 CPU·메모리를 내보냄", "windows_cpu_time_seconds_total" in ex and "windows_memory_available_bytes" in ex, ex[:200])


def main() -> int:
    for step in (services, org, policy, account_life):
        step()
    fails = sum(not g for g, _ in RESULTS)
    out = ROOT / ".generated" / "verify-ad.txt"
    out.parent.mkdir(exist_ok=True)
    summary = f"통과 {len(RESULTS) - fails}건, 실패 {fails}건"
    with out.open("a", encoding="utf-8") as f:
        f.write("\n".join([datetime.now().isoformat(timespec="seconds") + " " + summary, *(("통과 " if g else "실패 ") + n for g, n in RESULTS)]) + "\n\n")
    print(summary)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
