<#
.SYNOPSIS
  서울 리전의 Bedrock 데이터 보존 모드를 none 으로 정하고 확인한다 (설계 03-3.5).

.DESCRIPTION
  순서(설계서 그대로):
    1) 계정 보존 모드를 none 으로 정한다   (put-account-data-retention --mode none)
    2) 읽어서 확인한다                     (get-account-data-retention)
    3) 지정 모델을 실제로 한 번 불러 ValidationException 없이 되는지 본다
       - 모델별 허용 모드(allowed_modes)는 bedrock-mantle 목록에만 나온다. Sonnet 5 의 mantle 은 서울에서 제공되지 않으므로
         이 호출이 확인 수단이다.
    4) 결과를 기록 파일에 남긴다
    5) 그 뒤에 SCP(scp/bedrock-zero-retention.json)로 바꾸지 못하게 막는다. SCP 는 모드를 정하지 않으므로 순서가 중요하다.

  보존 모드는 리전마다 정하므로 ap-northeast-2 에서 한다.

  !! 이 스크립트는 AWS 를 바꾸고(1단계) 모델을 호출한다(3단계, 요금 발생). 기본은 계획만 출력하고, -Run 을 줘야 실행한다.
  !! 실행 전에 `aws bedrock help` 로 put-account-data-retention / get-account-data-retention 명령 이름과 옵션이
     설치된 AWS CLI 버전에 있는지 확인한다(설계서에 적힌 이름을 그대로 썼고, 직접 실행해 보지 않았다).
  !! 모델 호출은 개발 역할(또는 허브 역할)의 자격 증명으로 한다. 이 스크립트는 자격 증명을 다루지 않는다.

.PARAMETER Region    보존 모드를 정할 리전. 기본 ap-northeast-2
.PARAMETER ModelId   시험 호출할 리전 내 기본 모델 ID(추론 프로필 ID 금지)
.PARAMETER LogPath   결과 기록 파일(추가 기록). 프롬프트·응답 원문은 남기지 않고 성공 여부와 토큰 수만 남긴다
.PARAMETER Run       지정해야 실제로 실행한다
#>
[CmdletBinding()]
param(
    [string]$Region = "ap-northeast-2",
    [string]$ModelId = "anthropic.claude-sonnet-5",
    [string]$LogPath = (Join-Path $PSScriptRoot "out/bedrock_retention.log"),
    [switch]$Run
)

$ErrorActionPreference = "Stop"

function Write-Record([string]$Message) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Host $line
    $dir = Split-Path -Parent $LogPath
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    Add-Content -Path $LogPath -Value $line -Encoding utf8
}

if ($ModelId -match '^(apac|us|eu|global)\.') {
    throw "추론 프로필 ID($ModelId)는 쓰지 않는다. 리전 내 기본 모델 ID를 넣는다."
}

if (-not $Run) {
    Write-Host "계획만 출력한다(-Run 을 주면 실행):"
    Write-Host "  1) aws bedrock put-account-data-retention --mode none --region $Region"
    Write-Host "  2) aws bedrock get-account-data-retention --region $Region"
    Write-Host "  3) aws bedrock-runtime converse --model-id $ModelId --region $Region ... (1회, 짧은 입력)"
    Write-Host "  4) 결과를 $LogPath 에 기록"
    Write-Host "  5) SCP bedrock-zero-retention 을 붙인다(조직 관리 계정에서, 이 스크립트 밖)"
    exit 0
}

# 1) 모드를 none 으로 정한다.
Write-Record "1) put-account-data-retention --mode none (region=$Region)"
aws bedrock put-account-data-retention --mode none --region $Region
if ($LASTEXITCODE -ne 0) { throw "put-account-data-retention 실패(종료 코드 $LASTEXITCODE). aws bedrock help 로 명령 이름을 확인한다." }

# 2) 읽어서 확인한다.
Write-Record "2) get-account-data-retention"
$current = aws bedrock get-account-data-retention --region $Region --output json
if ($LASTEXITCODE -ne 0) { throw "get-account-data-retention 실패(종료 코드 $LASTEXITCODE)." }
$parsed = $current | ConvertFrom-Json
# 응답 필드 이름은 CLI 버전에 따라 다를 수 있어 문자열로도 본다(배포 전 실제 출력 형태를 확인).
if (($current | Out-String) -notmatch '"none"') {
    throw "보존 모드가 none 으로 읽히지 않는다: $($current | Out-String)"
}
Write-Record "   확인: 보존 모드 none"

# 3) 모델을 실제로 한 번 부른다. 입력은 고정된 짧은 문장이고 직원 자료가 아니다.
Write-Record "3) converse 1회 (model=$ModelId)"
$messages = '[{"role":"user","content":[{"text":"ping"}]}]'
$inference = '{"maxTokens":16}'
$tmpMsg = New-TemporaryFile
$tmpInf = New-TemporaryFile
try {
    Set-Content -Path $tmpMsg -Value $messages -Encoding ascii
    Set-Content -Path $tmpInf -Value $inference -Encoding ascii
    $resp = aws bedrock-runtime converse --model-id $ModelId --region $Region `
        --messages "file://$tmpMsg" --inference-config "file://$tmpInf" --output json 2>&1
    $code = $LASTEXITCODE
} finally {
    Remove-Item $tmpMsg, $tmpInf -ErrorAction SilentlyContinue
}

if ($code -ne 0) {
    # 응답 원문 대신 오류 이름 정도만 기록한다.
    $isValidation = ($resp | Out-String) -match "ValidationException"
    Write-Record "   실패: 종료 코드 $code, ValidationException=$isValidation"
    throw "시험 호출 실패. ValidationException 이면 이 모델이 무보존(none)을 허용하지 않는 것이다. 모델 ID·모드를 다시 본다."
}

$out = $resp | ConvertFrom-Json
Write-Record ("   성공: stopReason={0}, inputTokens={1}, outputTokens={2}" -f $out.stopReason, $out.usage.inputTokens, $out.usage.outputTokens)

# 4) 기록은 위 Write-Record 가 남겼다.
Write-Record "4) 기록 파일: $LogPath"
Write-Record "5) 다음 단계: 조직 관리 계정에서 SCP bedrock-zero-retention 을 붙인다(모드를 바꾸지 못하게 막는다)."
