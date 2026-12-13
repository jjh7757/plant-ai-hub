# 비밀번호 규칙과 그룹 정책(GPO) 둘. 여러 번 돌려도 된다.
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory, GroupPolicy
$domain = Get-ADDomain
$root = $domain.DistinguishedName; $dns = $domain.DNSRoot

# 1. 비밀번호·잠금. ERP 로그인 정책(sy_login_policy)과 같은 값이다: 9자, 최근 3개 재사용 금지, 90일, 5회 틀리면 잠김
Set-ADDefaultDomainPasswordPolicy -Identity $dns -MinPasswordLength 9 -ComplexityEnabled $true -PasswordHistoryCount 3 `
  -MaxPasswordAge 90.00:00:00 -MinPasswordAge 0.00:00:00 -LockoutThreshold 5 -LockoutDuration 00:30:00 -LockoutObservationWindow 00:30:00
# 관리 계정은 더 세게(세분화된 암호 정책)
foreach ($g in 'Domain Admins', 'GRP-HELPDESK') {
  $name = "PSO-$($g -replace ' ', '')"
  if (-not (Get-ADFineGrainedPasswordPolicy -LDAPFilter "(cn=$name)")) {
    New-ADFineGrainedPasswordPolicy $name -Precedence 10 -MinPasswordLength 14 -ComplexityEnabled $true -PasswordHistoryCount 12 `
      -MaxPasswordAge 60.00:00:00 -MinPasswordAge 0.00:00:00 -LockoutThreshold 5 -LockoutDuration 00:30:00 -LockoutObservationWindow 00:30:00 `
      -ReversibleEncryptionEnabled $false
  }
  if (-not (Get-ADFineGrainedPasswordPolicySubject $name | Where-Object Name -eq $g)) { Add-ADFineGrainedPasswordPolicySubject $name $g }
}

function Set-Gpo($name, $target, $comment) {
  $gpo = Get-GPO -Name $name -ErrorAction SilentlyContinue
  if (-not $gpo) { $gpo = New-GPO -Name $name -Comment $comment }
  if (-not ((Get-GPInheritance -Target $target).GpoLinks | Where-Object DisplayName -eq $name)) { New-GPLink -Name $name -Target $target | Out-Null }
  $gpo
}

# 보안 설정(사용자 권한, 감사)은 GPO 명령이 없어 GptTmpl.inf를 직접 쓴다. 쓴 뒤 확장 목록과 판 번호를 올려야 컴퓨터가 새로 읽는다
function Set-GpoSecurity($gpo, $body) {
  $dir = "\\$dns\SYSVOL\$dns\Policies\{$($gpo.Id)}"
  $inf = "$dir\Machine\Microsoft\Windows NT\SecEdit\GptTmpl.inf"
  $text = "[Unicode]`r`nUnicode=yes`r`n[Version]`r`nsignature=`"`$CHICAGO`$`"`r`nRevision=1`r`n$body`r`n"
  $dn = "CN={$($gpo.Id)},CN=Policies,CN=System,$root"
  $obj = Get-ADObject $dn -Properties gPCMachineExtensionNames, versionNumber
  $sec = '[{827D319E-6EAC-11D2-A4EA-00C04F79F83A}{803E14A0-B4FB-11D0-A0D0-00A0C90F574B}]'
  $ext = [string]$obj.gPCMachineExtensionNames
  if ((Test-Path $inf) -and (Get-Content $inf -Raw) -eq $text -and $ext.Contains($sec)) { return }
  New-Item -ItemType Directory -Force (Split-Path $inf) | Out-Null
  [IO.File]::WriteAllText($inf, $text, [Text.Encoding]::Unicode)
  if (-not $ext.Contains($sec)) {  # 확장 목록은 GUID 순서로 정렬돼 있어야 한다
    $ext = -join ([regex]::Matches($ext + $sec, '\[[^\]]+\]').Value | Sort-Object)
  }
  $ver = [int]$obj.versionNumber + 1  # 아래 16비트가 컴퓨터 쪽 판
  Set-ADObject $dn -Replace @{ gPCMachineExtensionNames = $ext; versionNumber = $ver }
  [IO.File]::WriteAllText("$dir\GPT.INI", "[General]`r`nVersion=$ver`r`n")
}

# 2. 도메인 컨트롤러: 로그인·계정 관리의 성공과 실패를 남기고, 낡은 인증과 이름 찾기를 끈다
$dc = Set-Gpo 'GPO-DC-Security' $domain.DomainControllersContainer '감사 기록, NTLMv2만, LLMNR 끔, 화면 잠금'
foreach ($v in @(
    @('HKLM\System\CurrentControlSet\Control\Lsa', 'LmCompatibilityLevel', 5),                          # LM·NTLMv1 거절
    @('HKLM\Software\Policies\Microsoft\Windows NT\DNSClient', 'EnableMulticast', 0),                  # LLMNR(같은 망에서 이름을 속이는 길)
    @('HKLM\Software\Microsoft\Windows\CurrentVersion\Policies\System', 'InactivityTimeoutSecs', 900), # 15분 자리 비우면 잠금
    @('HKLM\System\CurrentControlSet\Services\LanmanServer\Parameters', 'SMB1', 0))) {
  Set-GPRegistryValue -Guid $dc.Id -Key $v[0] -ValueName $v[1] -Type DWord -Value $v[2] | Out-Null
}
Set-GpoSecurity $dc "[Event Audit]`r`nAuditAccountLogon = 3`r`nAuditLogonEvents = 3`r`nAuditAccountManage = 3`r`nAuditPolicyChange = 3`r`nAuditSystemEvents = 3"

# 3. 가상 데스크톱: 원격으로 로그인할 수 있는 사람을 GRP-VDI로 묶는다. Linux 데스크톱의 sssd도 이 정책을 읽고 지킨다
$vdi = Set-Gpo 'GPO-VDI-Logon' "OU=VDI,OU=GARAM,$root" '원격 로그인은 GRP-VDI와 도메인 관리자만'
$sids = foreach ($g in 'GRP-VDI', 'Domain Admins') { '*' + (Get-ADGroup $g).SID.Value }
Set-GpoSecurity $vdi "[Privilege Rights]`r`nSeRemoteInteractiveLogonRight = $($sids -join ',')`r`nSeInteractiveLogonRight = $($sids -join ',')"

gpupdate /force /target:computer | Out-Null
"GPO: " + ((Get-GPO -All | Sort-Object DisplayName).DisplayName -join ', ')
