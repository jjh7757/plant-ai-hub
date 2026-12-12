"""GitHub Actions(`infra.yml`·`showcase.yml`)가 AWS에서 일하는 데 필요한 것을 한 번 만든다.

만드는 것 (모두 이름이 고정이고, 이미 있으면 맞춰 고친다)
  1. 상태 버킷 `plant-tfstate-<계정>`: 공개 차단, 버전 관리, 기본 암호화(SSE-S3), TLS만 허용
  2. 역할 `github-actions-plant-infra`: GitHub OIDC로만 가정. 신뢰 조건은 이 저장소의 `aws-infra` 환경에서 돈 작업.
     `sub`는 GitHub의 불변 식별자 형식(`repo:<owner>@<owner_id>/<repo>@<repo_id>:environment:aws-infra`)만 받는다.
     이름 형식(`repo:<owner>/<repo>`)은 저장소를 지우고 같은 이름으로 다시 만들면 그대로 맞으므로 받지 않는다.
     앞부분은 `gh api repos/<owner>/<repo>/actions/oidc/customization/sub`의 `sub_claim_prefix`.
     권한은 `infra-policy.json`(시연 자원 이름 `plant-demo-*`·`plant-showcase-*`와 서울 리전으로 좁힘).
     envs/demo와 envs/showcase(공개 시연 서버, showcase.yml의 up·down)의 Terraform을 이 역할로 돌린다.
  3. 역할 `github-actions-plant-showcase`: 신뢰 조건은 `showcase` 환경(승인자 없음, main 브랜치만)에서 돈 작업.
     권한은 `showcase-deploy-policy.json`: ECR `plant-showcase`에 올리기, `Project=plant-showcase` 태그 인스턴스에만
     SSM 명령(AWS-RunShellScript)·시작·중지. Terraform 권한은 없다(showcase.yml의 deploy·reseed·start·stop).
  4. 관리형 정책 `plant-workload-boundary`(`workload-boundary.json`): 작업 역할(plant-demo-*·plant-showcase-*)의 **권한 경계**.
     CI 역할은 이 경계가 붙은 역할만 만들고 인라인 정책을 붙일 수 있으며, 경계를 떼거나 이 정책을 고치지 못한다.
     그래서 CI 역할이 관리자 권한 역할을 만들어 EC2·Roles Anywhere에 넘기는 권한 상승 길이 막힌다.
GitHub OIDC 공급자(token.actions.githubusercontent.com)는 계정에 이미 있어야 한다.

사용 (관리자 자격 증명이 있는 PC에서. 키 값은 출력하지 않는다)
  uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243          # 할 일만 보기
  uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243 --apply  # 만들기
지우기는 시연이 끝난 뒤 `--destroy`(상태 버킷은 비어 있어야 지운다).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
REGION = "ap-northeast-2"
OIDC_HOST = "token.actions.githubusercontent.com"


@dataclass(frozen=True)
class RoleSpec:
    name: str
    environment: str  # 신뢰 정책 sub의 GitHub 환경
    policy_file: str
    policy_name: str
    description: str


ROLES = (
    RoleSpec("github-actions-plant-infra", "aws-infra", "infra-policy.json", "terraform-demo",
             "GitHub Actions infra.yml/showcase.yml up-down (environment aws-infra) Terraform"),
    RoleSpec("github-actions-plant-showcase", "showcase", "showcase-deploy-policy.json", "showcase-deploy",
             "GitHub Actions showcase.yml deploy/reseed/start/stop (environment showcase)"),
)
ROLE = ROLES[0].name  # 예전 이름(다른 스크립트가 참조할 수 있다)


def trust(account: str, sub_prefix: str, environment: str = "aws-infra") -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Federated": f"arn:aws:iam::{account}:oidc-provider/{OIDC_HOST}"},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {
                f"{OIDC_HOST}:aud": "sts.amazonaws.com",
                f"{OIDC_HOST}:sub": f"{sub_prefix}:environment:{environment}",
            }},
        }],
    }


def policy(account: str, state_bucket: str, policy_file: str = "infra-policy.json") -> dict:
    text = (HERE / policy_file).read_text(encoding="utf-8")
    return json.loads(text.replace("${ACCOUNT}", account).replace("${STATE_BUCKET}", state_bucket))


def ensure_bucket(s3, name: str, apply: bool) -> None:
    try:
        s3.head_bucket(Bucket=name)
        print(f"상태 버킷 {name}: 있음 → 설정을 맞춘다")
    except ClientError:
        print(f"상태 버킷 {name}: 없음 → 만든다")
        if apply:
            s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": REGION})
    if not apply:
        return
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]})
    s3.put_bucket_policy(Bucket=name, Policy=json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Sid": "TlsOnly", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
                       "Resource": [f"arn:aws:s3:::{name}", f"arn:aws:s3:::{name}/*"],
                       "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))


def ensure_role(iam, account: str, sub_prefix: str, state_bucket: str, apply: bool, spec: RoleSpec = ROLES[0]) -> str:
    arn = f"arn:aws:iam::{account}:role/{spec.name}"
    doc = json.dumps(trust(account, sub_prefix, spec.environment))
    pol = json.dumps(policy(account, state_bucket, spec.policy_file), separators=(",", ":"))
    try:
        iam.get_role(RoleName=spec.name)
        print(f"역할 {spec.name}: 있음 → 신뢰·권한을 맞춘다")
        if apply:
            iam.update_assume_role_policy(RoleName=spec.name, PolicyDocument=doc)
    except ClientError:
        print(f"역할 {spec.name}: 없음 → 만든다 (신뢰: {sub_prefix}:environment:{spec.environment})")
        if apply:
            iam.create_role(RoleName=spec.name, AssumeRolePolicyDocument=doc, MaxSessionDuration=3600,
                            Description=spec.description,
                            Tags=[{"Key": "Project", "Value": "plant"}, {"Key": "ManagedBy", "Value": "bootstrap_ci.py"}])
    if apply:
        iam.put_role_policy(RoleName=spec.name, PolicyName=spec.policy_name, PolicyDocument=pol)
    print(f"  권한 정책 {spec.policy_file} 크기 {len(pol)}자(역할의 인라인 정책 합계 한도 10,240)")
    if len(pol) > 10240:
        raise SystemExit(f"{spec.policy_file}이 인라인 정책 한도를 넘는다")
    return arn


BOUNDARY = "plant-workload-boundary"


def ensure_boundary(iam, account: str, apply: bool) -> str:
    """경계 정책을 만들거나 내용이 다르면 새 기본 버전으로 바꾼다(버전은 다섯 개까지라 오래된 것을 지운다)."""
    arn = f"arn:aws:iam::{account}:policy/{BOUNDARY}"
    doc = json.loads((HERE / "workload-boundary.json").read_text(encoding="utf-8"))
    try:
        pol = iam.get_policy(PolicyArn=arn)["Policy"]
        cur = iam.get_policy_version(PolicyArn=arn, VersionId=pol["DefaultVersionId"])["PolicyVersion"]["Document"]
        if cur == doc:
            print(f"경계 정책 {BOUNDARY}: 있음, 같음")
            return arn
        print(f"경계 정책 {BOUNDARY}: 있음 → 새 버전")
        if apply:
            vers = sorted(iam.list_policy_versions(PolicyArn=arn)["Versions"], key=lambda v: v["CreateDate"])
            for v in [v for v in vers if not v["IsDefaultVersion"]][: max(0, len(vers) - 4)]:
                iam.delete_policy_version(PolicyArn=arn, VersionId=v["VersionId"])
            iam.create_policy_version(PolicyArn=arn, PolicyDocument=json.dumps(doc), SetAsDefault=True)
    except ClientError:
        print(f"경계 정책 {BOUNDARY}: 없음 → 만든다")
        if apply:
            iam.create_policy(PolicyName=BOUNDARY, PolicyDocument=json.dumps(doc),
                              Description="Permissions boundary for plant-demo-* / plant-showcase-* workload roles",
                              Tags=[{"Key": "Project", "Value": "plant"}, {"Key": "ManagedBy", "Value": "bootstrap_ci.py"}])
    return arn


def destroy(iam, s3, state_bucket: str) -> None:
    for spec in ROLES:
        try:
            names = iam.list_role_policies(RoleName=spec.name)["PolicyNames"]
        except ClientError:
            print(f"역할 {spec.name}: 없음")
            continue
        for name in names:
            iam.delete_role_policy(RoleName=spec.name, PolicyName=name)
        iam.delete_role(RoleName=spec.name)
        print(f"역할 {spec.name} 지움")
    s3.delete_bucket(Bucket=state_bucket)
    print(f"상태 버킷 {state_bucket} 지움")
    account = boto3.client("sts").get_caller_identity()["Account"]
    try:
        iam.delete_policy(PolicyArn=f"arn:aws:iam::{account}:policy/{BOUNDARY}")
        print(f"경계 정책 {BOUNDARY} 지움")
    except ClientError as e:
        print(f"경계 정책 {BOUNDARY}: 지우지 못함({e.response['Error']['Code']}, 아직 붙은 역할이 있으면 terraform destroy 뒤에)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub-prefix", required=True, help="repo:<owner>@<owner_id>/<repo>@<repo_id> (GitHub sub_claim_prefix)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--destroy", action="store_true")
    a = ap.parse_args()
    account = boto3.client("sts").get_caller_identity()["Account"]
    iam, s3 = boto3.client("iam"), boto3.client("s3", region_name=REGION)
    state_bucket = f"plant-tfstate-{account}"
    oidc = f"arn:aws:iam::{account}:oidc-provider/{OIDC_HOST}"
    if oidc not in [p["Arn"] for p in iam.list_open_id_connect_providers()["OpenIDConnectProviderList"]]:
        raise SystemExit("GitHub OIDC 공급자가 계정에 없다. 먼저 만든다(AWS 문서 'Configuring OpenID Connect in AWS')")
    if a.destroy:
        destroy(iam, s3, state_bucket)
        return
    ensure_bucket(s3, state_bucket, a.apply)
    ensure_boundary(iam, account, a.apply)
    if not a.sub_prefix.startswith("repo:") or "@" not in a.sub_prefix:
        raise SystemExit("--sub-prefix 는 불변 식별자 형식(repo:<owner>@<id>/<repo>@<id>)이어야 한다")
    arns = {spec.environment: ensure_role(iam, account, a.sub_prefix, state_bucket, a.apply, spec) for spec in ROLES}
    print("저장소 변수: AWS_INFRA_ROLE_ARN =", arns["aws-infra"], "/ AWS_SHOWCASE_ROLE_ARN =", arns["showcase"],
          "/ TF_STATE_BUCKET =", state_bucket)
    if not a.apply:
        print("(보기만 했다. 만들려면 --apply)")


if __name__ == "__main__":
    main()
