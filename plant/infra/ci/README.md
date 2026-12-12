# plant/infra/ci — GitHub Actions로 Terraform 돌리기

워크플로: [`.github/workflows/infra.yml`](../../../.github/workflows/infra.yml)

| 언제 | 하는 일 | 자격 증명 |
|---|---|---|
| `plant/infra/**`를 바꾼 푸시·PR | `terraform fmt`·`validate`, checkov(예외는 자원마다 `#checkov:skip`과 사유), SCP 문법·크기 | 없음 |
| 수동 실행 `plan`·`apply`·`destroy` | 위 검사 → **`aws-infra` 환경 승인** → OIDC로 역할 가정 → 원격 상태로 실행 | GitHub OIDC 임시 자격 증명(1시간) |

## 장기 키 없이 들어가는 길

```
GitHub Actions (aws-infra 환경, main 브랜치만, 저장소 주인 승인)
   │ OIDC 토큰 (aud sts.amazonaws.com, sub repo:jjh7757@307797437/plant-ai-hub@1493782243:environment:aws-infra)
   ▼
IAM 역할 github-actions-plant-infra ── 인라인 정책 terraform-demo (infra-policy.json)
   ├─ 상태: s3://plant-tfstate-<계정>/plant/demo.tfstate (버전 관리·암호화·TLS만, 잠금 파일)
   └─ 자원: plant-demo-* 이름과 서울 리전으로 좁힌 권한
```

- 신뢰 정책은 `sub`를 **환경까지** 맞춘다(`StringEquals`). 다른 저장소, 다른 브랜치의 PR, 환경 없이 돈 작업은 이 역할을 가정하지 못한다.
- `sub`는 GitHub의 **불변 식별자 형식**(소유자·저장소 숫자 ID 포함)만 받는다. 이름 형식은 저장소를 지우고 같은 이름으로 다시 만들면 그대로 맞는다. 처음에는 이름 형식으로 만들어 첫 apply가 `Not authorized to perform sts:AssumeRoleWithWebIdentity`로 거부됐다(이 계정의 저장소는 불변 형식을 쓴다).
- 환경 `aws-infra`: 승인자(저장소 주인), 배포 가능 브랜치 `main`. 승인 전에는 작업이 시작되지 않는다.
- 권한 정책은 IAM Access Analyzer `validate-policy`로 검사했다(지적 없음).
- 저장소 변수: `AWS_INFRA_ROLE_ARN`, `TF_STATE_BUCKET`, `CA_CERT_PEM`(Roles Anywhere 신뢰 앵커용 CA **인증서**, 공개 정보). 비밀값: `BUDGET_EMAILS`(예산 경보 메일, Terraform 변수 `sensitive`라 공개 기록에 나오지 않는다). CA 개인키는 시연 PC의 `scripts/out/`에만 있다.

## 처음 한 번 (관리자 자격 증명이 있는 PC)

```powershell
gh api repos/jjh7757/plant-ai-hub/actions/oidc/customization/sub --jq .sub_claim_prefix   # sub 앞부분
uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix <위 값>          # 할 일 보기
uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix <위 값> --apply  # 상태 버킷·역할 만들기
```

그다음 GitHub에 환경 `aws-infra`(승인자, 브랜치 `main`)와 위 변수·비밀값을 둔다.
시연이 끝나면 Actions `destroy` → `bootstrap_ci.py --destroy`(상태 버킷은 비운 뒤).
