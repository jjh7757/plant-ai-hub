<#
.SYNOPSIS
  IAM Access Analyzer 의 validate-policy 로 SCP 와 (선택) 엔드포인트·역할 정책 JSON 문법을 검사한다 (설계 03-3.6).

.DESCRIPTION
  !! 이 스크립트는 AWS 자격 증명이 필요하다(읽기 전용 API 호출, 비용 없음). 자격 증명 없이는 실행하지 않는다.
  !! 실행 전에 `aws accessanalyzer validate-policy help` 로 옵션 이름을 확인한다.
  자격 증명이 필요 없는 로컬 검사(JSON 문법, 크기)는 check_scp_local.py 가 한다.

  SCP 는 --policy-type SERVICE_CONTROL_POLICY 로 검사한다.
  엔드포인트 정책·역할 정책 JSON 은 -ExtraDir 에 두고 -ExtraType 으로 종류를 정한다
  (terraform plan 출력에서 뽑은 JSON 을 넣는 용도. 엔드포인트 정책은 RESOURCE_POLICY, 역할 권한 정책은 IDENTITY_POLICY).

.PARAMETER ScpDir      SCP JSON 폴더. 기본 ../scp
.PARAMETER ExtraDir    추가로 검사할 정책 JSON 폴더(선택)
.PARAMETER ExtraType   IDENTITY_POLICY | RESOURCE_POLICY | SERVICE_CONTROL_POLICY (기본 IDENTITY_POLICY)
.PARAMETER Region      기본 ap-northeast-2
#>
[CmdletBinding()]
param(
    [string]$ScpDir = (Join-Path $PSScriptRoot "../scp"),
    [string]$ExtraDir = "",
    [ValidateSet("IDENTITY_POLICY", "RESOURCE_POLICY", "SERVICE_CONTROL_POLICY")]
    [string]$ExtraType = "IDENTITY_POLICY",
    [string]$Region = "ap-northeast-2"
)

$ErrorActionPreference = "Stop"
$failed = 0

function Test-OnePolicy([string]$File, [string]$Type) {
    $full = (Resolve-Path $File).Path
    # file:// 경로는 슬래시로 쓴다.
    $uri = "file://" + ($full -replace "\\", "/")
    $json = aws accessanalyzer validate-policy --policy-type $Type --policy-document $uri --region $Region --output json
    if ($LASTEXITCODE -ne 0) { throw "validate-policy 호출 실패: $File" }
    $findings = ($json | ConvertFrom-Json).findings
    $errors = @($findings | Where-Object { $_.findingType -eq "ERROR" -or $_.findingType -eq "SECURITY_WARNING" })
    if ($errors.Count -gt 0) {
        Write-Host ("[실패] {0}" -f (Split-Path -Leaf $File)) -ForegroundColor Red
        foreach ($f in $errors) { Write-Host ("   {0} {1}: {2}" -f $f.findingType, $f.issueCode, $f.findingDetails) }
        $script:failed++
    } else {
        $other = @($findings).Count
        Write-Host ("[통과] {0} (경고·제안 {1}건)" -f (Split-Path -Leaf $File), $other) -ForegroundColor Green
        foreach ($f in $findings) { Write-Host ("   {0} {1}: {2}" -f $f.findingType, $f.issueCode, $f.findingDetails) }
    }
}

Get-ChildItem -Path $ScpDir -Filter *.json | ForEach-Object { Test-OnePolicy $_.FullName "SERVICE_CONTROL_POLICY" }

if ($ExtraDir -ne "") {
    Get-ChildItem -Path $ExtraDir -Filter *.json | ForEach-Object { Test-OnePolicy $_.FullName $ExtraType }
}

if ($failed -gt 0) { Write-Host "$failed 개 정책에 오류가 있다." -ForegroundColor Red; exit 1 }
Write-Host "모든 정책이 통과했다."
