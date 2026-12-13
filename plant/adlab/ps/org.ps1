# org.toml(→ C:\adlab\org.json)대로 OU·그룹·사용자를 만든다. 여러 번 돌려도 된다.
param([Parameter(Mandatory)][string]$UserPassword, [Parameter(Mandatory)][string]$ServicePasswords)  # 뒤의 것은 이름=비밀번호;…
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory
$org = Get-Content C:\adlab\org.json -Raw -Encoding UTF8 | ConvertFrom-Json
$root = (Get-ADDomain).DistinguishedName
$dns = (Get-ADDomain).DNSRoot
$pw = ConvertTo-SecureString $UserPassword -AsPlainText -Force

function Set-Ou($name, $parent) {
  $dn = "OU=$name,$parent"
  if (-not (Get-ADOrganizationalUnit -LDAPFilter "(distinguishedName=$dn)")) {
    New-ADOrganizationalUnit -Name $name -Path $parent -ProtectedFromAccidentalDeletion $true
  }
  $dn
}
function Set-Group($name, $desc) {
  if (-not (Get-ADGroup -LDAPFilter "(sAMAccountName=$name)")) {
    New-ADGroup -Name $name -GroupScope Global -GroupCategory Security -Path $ouGroups -Description $desc
  }
}
function Set-Person($id, $name, $ou, $title, $dept, $expires) {
  $u = Get-ADUser -LDAPFilter "(sAMAccountName=$id)"
  if (-not $u) {
    $u = New-ADUser -Name "$name $id" -SamAccountName $id -UserPrincipalName "$id@$dns" -DisplayName $name -Path $ou `
      -AccountPassword $pw -Enabled $true -PassThru
  }
  Set-ADUser $u -Title $title -Department $dept -EmployeeID $id
  if ($expires) { Set-ADAccountExpiration $u -DateTime ([datetime]$expires).AddDays(1) }  # 그날까지 쓴다
}
function Join-Group($group, $member) {
  if (-not (Get-ADGroupMember $group | Where-Object SamAccountName -eq $member)) { Add-ADGroupMember $group $member }
}

$top = Set-Ou 'GARAM' $root
$ouDept = Set-Ou 'Departments' $top
$ouExt = Set-Ou 'External' $top
$ouAdmin = Set-Ou 'Admins' $top
$ouGroups = Set-Ou 'Groups' $top
$ouService = Set-Ou 'Service' $top
$null = Set-Ou 'VDI' $top
$null = Set-Ou 'Servers' $top

$ou = @{}; $deptName = @{}
foreach ($d in $org.dept) {
  $parent = if ($d.parent) { $ou[$d.parent] } else { $ouDept }
  $ou[$d.code] = Set-Ou "$($d.code) $($d.name)" $parent
  $deptName[$d.code] = $d.name
  Set-Group "GRP-$($d.code)" $d.name
}
Set-Group 'GRP-EXTERNAL' '소속 외 근로자'
Set-Group 'GRP-HELPDESK' '비밀번호 초기화·잠금 해제 위임'

foreach ($p in $org.people.PSObject.Properties) {
  $name, $dept, $title = $p.Value
  Set-Person $p.Name $name $ou[$dept] $title $deptName[$dept]
  Join-Group "GRP-$dept" $p.Name
}
foreach ($p in $org.external.PSObject.Properties) {
  $name, $dept, $until = $p.Value
  Set-Person $p.Name $name $ouExt '소속 외 근로자' $deptName[$dept] $until
  Join-Group 'GRP-EXTERNAL' $p.Name
}
foreach ($p in $org.admin.PSObject.Properties) {
  $name, $group = $p.Value
  Set-Person $p.Name $name $ouAdmin '관리 계정' $null
  Join-Group $group $p.Name
}
$secret = @{}; foreach ($x in $ServicePasswords -split ';') { $k, $v = $x -split '=', 2; $secret[$k] = $v }
foreach ($p in $org.service.PSObject.Properties) {
  $desc, $key = $p.Value
  if (-not (Get-ADUser -LDAPFilter "(sAMAccountName=$($p.Name))")) {
    New-ADUser -Name $p.Name -SamAccountName $p.Name -UserPrincipalName "$($p.Name)@$dns" -DisplayName $desc -Description $desc -Path $ouService `
      -AccountPassword (ConvertTo-SecureString $secret[$key] -AsPlainText -Force) -Enabled $true -PasswordNeverExpires $true -CannotChangePassword $true
  }
}
foreach ($r in $org.role.PSObject.Properties) {
  Set-Group $r.Name '쓰임새 그룹'
  foreach ($m in $r.Value) { Join-Group $r.Name $m }
}

# 헬프데스크 위임: 직원 OU의 사용자에 대해 비밀번호 초기화와 잠금 해제만. 관리 계정 OU는 빠진다
foreach ($target in $ouDept, $ouExt) {
  foreach ($right in 'CA;Reset Password;user', 'RPWP;lockoutTime;user', 'RPWP;pwdLastSet;user') {
    dsacls $target /I:S /G "GARAM\GRP-HELPDESK:$right" | Out-Null
    if ($LASTEXITCODE) { throw "dsacls 실패: $target $right" }
  }
}

# 지운 계정을 속성·그룹까지 되살리는 휴지통. 한 번 켜면 끌 수 없다
if (-not (Get-ADOptionalFeature 'Recycle Bin Feature').EnabledScopes) {
  Enable-ADOptionalFeature 'Recycle Bin Feature' -Scope ForestOrConfigurationSet -Target $dns -Confirm:$false
}
"OU $((Get-ADOrganizationalUnit -Filter * -SearchBase $top | Measure-Object).Count), 사용자 $((Get-ADUser -Filter * -SearchBase $top | Measure-Object).Count), 그룹 $((Get-ADGroup -Filter * -SearchBase $top | Measure-Object).Count)"
