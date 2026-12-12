# plant/infra — AWS 인프라 코드, 조직 정책(SCP), 스크립트

설계: `docs/설계/50-AI/03-인프라와-백업.md` 2~4절. 1차 순서 7의 산출물이다.
배포는 GitHub Actions(`.github/workflows/infra.yml`)가 OIDC 임시 자격 증명으로 한다. 장기 액세스 키는 없다. 절차와 권한은 [ci/README.md](ci/README.md), 실제 배포 기록은 아래 "실제 배포 기록".

## 구성

```
terraform/
  modules/
    network/    VPC 10.80.0.0/16, 사설 서브넷 a·c, 경로 없는 라우팅 테이블, 기본 보안그룹 닫기 (IGW·NAT 없음)
    endpoints/  인터페이스 엔드포인트 셋(bedrock-runtime, s3, rolesanywhere)과 엔드포인트 정책, 보안그룹(443, 사내 대역만)
    iam/        허브·백업·개발 역할, Roles Anywhere 신뢰 앵커·프로필(허브용, 백업용)
    kms/        고객 관리 키 둘(로그용·백업용), 자동 순환
    logging/    앵커·백업·추적 버킷(버전·객체 잠금·공개 차단·TLS만·KMS), CloudTrail, VPC 흐름 기록
    budget/     월 20 USD 예산, 80%·100% 경보
    vpn/        Site-to-Site VPN (enable_vpn=false 기본)
  envs/demo/    위 모듈을 묶은 시연 환경. 실제 값은 terraform.tfvars(.gitignore), 예시는 terraform.tfvars.example
  envs/showcase/ 공개 시연 서버(EC2 한 대, 전용 VPC, plant-showcase-*). demo와 섞지 않는다. 설명은 ../showcase/README.md
scp/            조직 정책 JSON 여섯 개
scripts/        bedrock_retention.ps1, validate_policies.ps1, check_scp_local.py, make_demo_ca.py
```

Bedrock 모델 호출 로깅은 일부러 만들지 않는다(켜면 프롬프트·응답 원문이 남는다). 장기 액세스 키도 만들지 않는다.

## 설계와 다르게 한 곳

| 설계 | 구현 | 이유 |
|---|---|---|
| `network`가 흐름 기록을 가진다 | 흐름 기록은 `logging` 모듈에 둔다 | 추적 버킷과 정책이 먼저 있어야 하고, 그 버킷 정책이 s3 엔드포인트(network 의존)를 참조한다. 모듈 순환을 피하려는 배치 |
| 키 정책에서 관리자·사용자를 나눈다 | 계정 루트에 `kms:*`를 두고, 관리자(`key_admin_arns`)에게 관리 동작만 따로 준다. 사용 권한은 IAM 정책(백업 역할)이 준다 | 잠금 방지와 iam 모듈과의 순환 회피. 루트가 `kms:*`이므로 완전한 분리는 아니다. 삭제 예약은 SCP(`protect-logs`)가 막는다 |
| `rolesanywhere` 엔드포인트 정책은 우리 신뢰 앵커·프로필만 | 앵커·프로필 ARN을 `Resource`로 넣었다 | CreateSession의 리소스 지정 방식은 **배포 전 확인** |
| 백업 역할은 `PutObject`·`GenerateDataKey`만 | 그대로. 대신 앵커 버킷에도 쓸 수 있게 `PutObject` 대상에 앵커·백업 버킷을 둔다 | 설계 5.1 "감사 앵커 오프사이트 5년". 큰 .bak 멀티파트는 `kms:Decrypt`도 필요할 수 있다(큰 파일 시험 뒤 판단) |
| `protect-logs`에 CloudTrail·버킷 정책·객체 잠금·바이패스·KMS 삭제 예약 | 거기에 `s3:PutBucketVersioning`, `PutLifecycleConfiguration`, `PutObjectRetention`, `PutObjectLegalHold`, `kms:DisableKey`를 더했다 | 보존을 줄이거나 우회하는 같은 종류의 길. S3 자원은 `plant-*` 이름만 대상 |

## "배포 전 확인" 목록 (설계서에 확인 필요로 적힌 것을 그대로 두었다)

| 항목 | 위치 |
|---|---|
| 보존 모드 조건 키 이름(`bedrock:DataRetentionMode`, `bedrock-mantle:DataRetentionMode`). 설계는 "DataRetentionMode ≠ none"이라고만 적었고 서비스 접두사는 문서 예시 SCP와 대조해야 한다 | `scp/bedrock-zero-retention.json` |
| API 키 차단 조건 키(`iam:ServiceSpecificCredentialServiceName`), `bedrock:CallWithBearerToken` 이름 | `scp/bedrock-no-api-key.json` |
| `put-account-data-retention`·`get-account-data-retention` 명령 이름과 응답 형태 | `scripts/bedrock_retention.ps1` (`aws bedrock help`) |
| ~~CloudTrail이 Bedrock 런타임 호출을 관리 이벤트로 남기는지 데이터 이벤트인지~~ → **관리 이벤트**(2026-12-12 실측: `Converse` 거부가 `eventCategory Management`로 `lookup-events`에 나옴). 이벤트 선택기 추가 불필요 | `modules/logging` |
| ~~Roles Anywhere 세션 태그 조건 `aws:PrincipalTag/x509Subject/CN`~~ → 표기대로 동작(실측: CN=plant-hub 인증서로 백업 역할 요청은 403, CN=plant-backup은 성공). CreateSession 엔드포인트 정책 리소스는 VPN이 없어 미확인 | `modules/iam`, `modules/endpoints` |
| 모델 ID `anthropic.claude-sonnet-5`(추론 프로필 ID 금지), 서울 리전 내 호출 지원 | `envs/demo` 변수 `model_ids` |
| 거버넌스 객체가 든 버킷을 `force_destroy`가 지우는지(안 되면 바이패스 권한으로 수동 정리) | `modules/logging` |
| ~~S3 인터페이스 엔드포인트 사설 DNS 끔~~ → 만들어짐(`PrivateDnsEnabled False`, 엔드포인트별 DNS). VPN 너머 실제 업로드는 미확인 | `modules/endpoints` |

## SCP 여섯 개

조직의 **구성원 계정**에 붙인다. **SCP는 관리(조직) 계정에는 적용되지 않는다.** 그래서 워크로드를 관리 계정에 두면 이 정책이 듣지 않는다(설계 2절). 1차는 붙이지 않고 문법만 검증한다.

| 파일 | Effect | 막는 것 | 조건 |
|---|---|---|---|
| `region-seoul-only` | Deny(NotAction: 전역 서비스 예외) | 서울 밖 리전 | `aws:RequestedRegion` ≠ `ap-northeast-2`. 예외: account·billing·budgets·ce·cloudfront·cur·iam·organizations·route53·sts·support·waf 등 |
| `bedrock-no-inference-profile` | Deny | `InvokeModel`·`InvokeModelWithResponseStream`을 `inference-profile/*`·`application-inference-profile/*`로 | 없음(자원 ARN으로 거른다) |
| `bedrock-zero-retention` | Deny | `bedrock:`·`bedrock-mantle:`의 `PutAccountDataRetention`·`CreateProject`·`UpdateProject` | `DataRetentionMode` ≠ `none` |
| `bedrock-no-invocation-logging` | Deny | `bedrock:PutModelInvocationLoggingConfiguration` | 없음 |
| `bedrock-no-api-key` | Deny | `iam:CreateServiceSpecificCredential`(서비스 이름 bedrock), `bedrock:CallWithBearerToken` | 서비스 이름 조건 |
| `protect-logs` | Deny | CloudTrail 끄기·지우기·바꾸기, 버킷 정책·객체 잠금 변경, `s3:BypassGovernanceRetention`, KMS 삭제 예약 | 없음 |

메모
- 시연은 거버넌스 모드이므로 `protect-logs`를 붙이면 `terraform destroy`도 막힌다. 붙였다면 정리 전에 떼어 낸다.
- `bedrock-zero-retention`은 바꾸는 것을 막을 뿐 모드를 정하지 않는다. 먼저 `scripts/bedrock_retention.ps1`로 `none`을 정한다.

## 검증 (자격 증명 없이)

```powershell
cd plant/infra/scripts
$env:PYTHONIOENCODING="utf-8"
python check_scp_local.py            # SCP JSON 문법, 5,120자 한도, Effect·Action·Condition 요약표

# terraform 이 설치되어 있다면
cd ../terraform
terraform fmt -check -recursive
# terraform init/validate 는 공급자 플러그인을 내려받으므로 설치와 네트워크 사용을 이해한 뒤에 한다
checkov -d plant/infra/terraform      # 설치되어 있다면. 통과 못한 항목은 이유와 함께 예외로 적는다

# 자격 증명이 있을 때(읽기 전용, 비용 없음)
./validate_policies.ps1                # accessanalyzer validate-policy
terraform plan                         # 만들지 않고 차이만 본다
```

### 검증 결과 (2026-12-12)

| 검증 | 결과 |
|---|---|
| `check_scp_local.py` | SCP 여섯 개 JSON 문법·5,120자 한도 통과, 설계 4절 표와 대조 일치 |
| `terraform fmt -check -recursive` | 통과(Terraform v1.17.3, winget `Hashicorp.Terraform`) |
| `terraform init -backend=false` → `terraform validate`(`envs/demo`) | `Success! The configuration is valid.` 원격 상태 없음, AWS 공급자만 받음 |
| `terraform plan` | 하지 않음(시연자 tfvars·CA가 필요하고 계정을 읽는다) |
| `checkov` 3.4.14 | 통과 158, 실패 0, 예외 10(자원마다 `#checkov:skip`에 사유. 키 정책 문법 3, CloudTrail 단일 리전·SNS·CloudWatch Logs 3, S3 알림·접근 로깅·리전 복제 3, 다른 모듈에서 건 흐름 기록 1). CI가 푸시마다 돌린다 |
| `validate_policies.ps1` | 하지 않음 |
| 보존 모드(`scripts/bedrock_retention.ps1`의 1~2단계와 같은 명령) | 서울 리전 계정 모드 `inherit` → `none`, 다시 읽어 `none` 확인 |
| 모델 1회 호출 | 허브 게이트웨이(`provider = "bedrock"`)로 아침 점검 통합 점검을 돌려 실제 호출. **`AccessDeniedException`: "anthropic.claude-sonnet-5 is not available for this account"**. `get-foundation-model-availability`가 `agreementAvailability = NOT_AVAILABLE`(권한·지역·자격은 AVAILABLE)이고, Anthropic 사용 사례 양식이 제출되지 않았다. 계정 주인이 콘솔에서 양식 제출과 모델 약관 수락을 해야 한다. 게이트웨이는 `공급자오류`로 남기고 차단기를 열지 않았으며, 아침 점검은 규칙 요약만으로 브리핑·메일을 냈다(대체 경로 실측) |

예상되는 checkov 예외 후보: CloudTrail 단일 리전(SCP로 서울 외 리전을 막는 설계), S3 이벤트 알림·교차 리전 복제 없음, 엔드포인트 정책의 `Principal *`(조건으로 역할을 좁힘).

## 실제 배포 기록 (2026-12-12)

GitHub Actions `infra.yml` → `aws-infra` 환경 승인 → OIDC 역할 `github-actions-plant-infra` → `terraform apply`(원격 상태 S3).
공개 저장소 https://github.com/jjh7757/plant-ai-hub 의 Actions 기록에 남는다.

| 차례 | 결과 | 고친 것 |
|---|---|---|
| 1 | OIDC 단계에서 `Not authorized to perform sts:AssumeRoleWithWebIdentity` | 이 계정의 저장소는 `sub`가 불변 식별자 형식(`repo:<owner>@<id>/<repo>@<id>:…`)이다. 신뢰 정책을 그 형식으로만 받게 고침(이름 형식은 같은 이름의 저장소를 다시 만들면 맞으므로 받지 않는다) |
| 2 | VPC·엔드포인트·KMS·버킷·CloudTrail·예산까지 만들고, Roles Anywhere 신뢰 앵커에서 `iam:CreateServiceLinkedRole` 거부 | 그 권한을 `iam:AWSServiceName = rolesanywhere.amazonaws.com` 조건으로만 더함 |
| 3 | 나머지 8개 추가, `Apply complete` | — |

배포 뒤 점검: `scripts/verify_deployed.py`(관리자 자격 증명은 읽기만, 거부 시험은 Roles Anywhere 임시 자격 증명). **23/23 통과.**

| 갈래 | 확인한 것 | 결과 |
|---|---|---|
| 설정 | VPC | 1개(10.80.0.0/16), IGW 0·NAT 0, 경로는 local뿐 |
| 설정 | 엔드포인트 셋 | bedrock-runtime·s3·rolesanywhere 모두 Interface, 서브넷 2, 정책 좁힘(기본 전체 허용 아님), s3만 사설 DNS 끔 |
| 설정 | 버킷 셋(앵커·백업·추적) | 공개 차단, 버전 관리, 객체 잠금 GOVERNANCE 1일, 고객 관리 KMS 키 |
| 설정 | KMS 키 둘, CloudTrail, 예산, Roles Anywhere | 자동 순환 켜짐 / 기록 중·로그 파일 검증·KMS / 20 USD / 신뢰 앵커 사용·프로필 둘 |
| VPC 밖에서 | 백업 인증서(CN=plant-backup)로 세션 | 받음(서명 도우미 없이 AWS4-X509-RSA-SHA256을 직접 구현) |
| VPC 밖에서 | 그 자격 증명으로 백업·앵커 버킷에 올리기, 지우기 | 모두 `AccessDenied … with an explicit deny in a resource-based policy`(버킷 정책의 `aws:SourceVpce` 조건) |
| VPC 밖에서 | 허브 인증서로 **백업** 역할 받기 | `403 Unable to assume role`(신뢰 정책의 `x509Subject/CN`) |
| VPC 밖에서 | 허브 역할로 Bedrock `Converse` | `AccessDeniedException … because no identity-based policy allows the bedrock:InvokeModel action`(역할 정책의 `aws:SourceVpce` 조건. 계정 이용 자격 문제보다 먼저 막힘) |
| 객체 잠금 | 관리자가 CloudTrail 기록 버전 지우기 | `Access Denied because object protected by object lock` |
| 전송 보호 | TLS 없는 요청 | 버킷 정책의 명시적 거부 |
| 기록 | CloudTrail `lookup-events` | Roles Anywhere `CreateSession` 성공 4·거부 2, Bedrock `Converse` 거부 2가 관리 이벤트로 남음 |

아직 실측하지 못한 것: VPN 너머(사내 → 엔드포인트) 성공 경로, SCP(조직 구성원 계정이 없어 붙이지 않음. 그래서 관리자는 `BypassGovernanceRetention`으로 잠금을 우회할 수 있다), Bedrock 실제 호출(계정 이용 자격).
정리: Actions `destroy`(거버넌스 1일이 지난 뒤). 상태 버킷과 CI 역할은 `ci/bootstrap_ci.py --destroy`.

## 실제 배포 절차 (사용자 결정 사항)

비용이 나오므로 사용자가 정한다. 인터페이스 엔드포인트 3개 x AZ 2, VPN(켜면), KMS 키 2개, CloudTrail·S3 소량, 모델 호출이 대상이다. 가격은 배포 전에 AWS 가격표로 채운다(설계 9절).

1. 시연용 CA 만들기: `python scripts/make_demo_ca.py` (출력은 `scripts/out/`, 저장소에 올라가지 않는다)
2. `terraform/envs/demo/terraform.tfvars.example`을 `terraform.tfvars`로 복사해 채운다(예산 메일, 시연자 IAM 주체 ARN 등).
3. `terraform plan` 으로 차이 확인 → `terraform apply`
4. `scripts/bedrock_retention.ps1`을 먼저 인수 없이 실행해 계획을 보고, 확인한 뒤 `-Run`(보존 모드 `none` 설정, 읽기 확인, 모델 1회 호출, 기록)
5. 개발 역할(`dev_role_arn`)로 `assume-role` 한 자격 증명으로 허브가 Bedrock을 호출한다(허브 `lg.endpoint_url`은 공개 엔드포인트)
6. 시연이 끝나면 개발 역할을 지우고 `terraform destroy`(거버넌스 1일이므로 하루 안에 가능)

VPN을 켜는 시연(`enable_vpn = true`, `onprem_public_ip`)은 별도로 정한다. 켜지 않아도 모델 호출 시연은 개발 역할로 된다.

## Azure 대응 (설계 3.1)

| 모듈 | AWS(1차) | Azure(2차, 참고) |
|---|---|---|
| `network` | VPC, 사설 서브넷 | VNet, 서브넷 |
| `endpoints` | 인터페이스 엔드포인트(PrivateLink) | Private Endpoint |
| `logging` | S3 객체 잠금 | Storage 불변 정책(immutable blob) |
| `kms` | KMS 고객 관리 키 | Key Vault 키 |
| `vpn` | Site-to-Site VPN | VPN Gateway |
