# 가상 데스크톱에 필요한 AD·파일 서버 준비. 여러 번 돌려도 된다.
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory
$root = (Get-ADDomain).DistinguishedName
$ouVdi = "OU=VDI,OU=GARAM,$root"

# 1. 가입 계정: VDI OU 안의 컴퓨터 계정만. 다른 OU에는 아무것도 못 한다
dsacls $ouVdi /G 'GARAM\svc-vdijoin:CCDC;computer' | Out-Null
if ($LASTEXITCODE) { throw 'dsacls 실패(만들기)' }
dsacls $ouVdi /I:S /G 'GARAM\svc-vdijoin:GA;;computer' | Out-Null
if ($LASTEXITCODE) { throw 'dsacls 실패(고치기)' }
# 누구나 컴퓨터 10대까지 가입시킬 수 있는 AD 기본값을 끈다
Set-ADDomain (Get-ADDomain) -Replace @{ 'ms-DS-MachineAccountQuota' = 0 }

# 2. 개인 폴더: 공유 하나, 사람마다 폴더 하나. 다른 사람의 폴더는 열 수도 없고 목록에 보이지도 않는다
$dir = 'C:\vdihome'
New-Item -ItemType Directory -Force $dir | Out-Null
icacls $dir /inheritance:r /grant 'SYSTEM:(OI)(CI)F' 'BUILTIN\Administrators:(OI)(CI)F' 'GARAM\GRP-VDI:(RX)' | Out-Null
if (-not (Get-SmbShare -Name 'vdihome$' -ErrorAction SilentlyContinue)) {
  New-SmbShare -Name 'vdihome$' -Path $dir -ChangeAccess 'GARAM\GRP-VDI' -FullAccess 'GARAM\Domain Admins' -EncryptData $true `
    -FolderEnumerationMode AccessBased -CachingMode None | Out-Null
}
foreach ($m in Get-ADGroupMember GRP-VDI -Recursive) {
  $p = Join-Path $dir $m.SamAccountName
  if (-not (Test-Path $p)) {
    New-Item -ItemType Directory $p | Out-Null
    icacls $p /grant "GARAM\$($m.SamAccountName):(OI)(CI)M" | Out-Null
  }
}

# 3. LDAPS 인증서. 게이트웨이가 비밀번호를 확인하러 올 때 평문으로 받지 않으려고 둔다(자체 서명, 실습용)
$fqdn = "$env:COMPUTERNAME.$((Get-ADDomain).DNSRoot)".ToLower()
$cert = Get-ChildItem Cert:\LocalMachine\My | Where-Object { $_.FriendlyName -eq 'adlab-ldaps2' -and $_.NotAfter -gt (Get-Date).AddDays(30) } | Select-Object -First 1
if (-not $cert) {
  $cert = New-SelfSignedCertificate -DnsName $fqdn -CertStoreLocation Cert:\LocalMachine\My -FriendlyName 'adlab-ldaps2' -NotAfter (Get-Date).AddYears(1) `
    -KeyLength 2048 -HashAlgorithm SHA256 -Provider 'Microsoft RSA SChannel Cryptographic Provider' -KeySpec KeyExchange -TextExtension '2.5.29.37={text}1.3.6.1.5.5.7.3.1'
  # 도메인 컨트롤러는 스스로 믿지 못하는 인증서를 LDAPS에 쓰지 않는다(이벤트 1220)
  $store = [Security.Cryptography.X509Certificates.X509Store]::new('Root', 'LocalMachine'); $store.Open('ReadWrite')
  $store.Add([Security.Cryptography.X509Certificates.X509Certificate2]::new($cert.RawData)); $store.Close()
  # 재시작 없이 새 인증서를 읽게 한다
  $f = "$env:TEMP\renew.ldf"
  Set-Content $f "dn:`r`nchangetype: modify`r`nadd: renewServerCertificate`r`nrenewServerCertificate: 1`r`n-`r`n"
  ldifde -i -f $f | Out-Null
}
# 636으로 실제로 접속해 이 인증서가 나오는지 본다
$tcp = [Net.Sockets.TcpClient]::new($fqdn, 636)
$tls = [Net.Security.SslStream]::new($tcp.GetStream()); $tls.AuthenticateAsClient($fqdn)
if ($tls.RemoteCertificate.GetCertHashString() -ne $cert.Thumbprint) { throw 'LDAPS가 다른 인증서를 내놓습니다' }
$tcp.Close()
'-----BEGIN CERTIFICATE-----'
[Convert]::ToBase64String($cert.RawData, 'InsertLineBreaks')
'-----END CERTIFICATE-----'
