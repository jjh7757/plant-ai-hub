"""GitHub Actions(`infra.yml`)가 Terraform을 돌리는 데 필요한 것을 AWS에 한 번 만든다.

만드는 것 (모두 이름이 고정이고, 이미 있으면 맞춰 고친다)
  1. 상태 버킷 `plant-tfstate-<계정>`: 공개 차단, 버전 관리, 기본 암호화(SSE-S3), TLS만 허용
  2. 역할 `github-actions-plant-infra`: GitHub OIDC로만 가정. 신뢰 조건은 이 저장소의 `aws-infra` 환경에서 돈 작업.
     `sub`는 GitHub의 불변 식별자 형식(`repo:<owner>@<owner_id>/<repo>@<repo_id>:environment:aws-infra`)만 받는다.
     이름 형식(`repo:<owner>/<repo>`)은 저장소를 지우고 같은 이름으로 다시 만들면 그대로 맞으므로 받지 않는다.
     앞부분은 `gh api repos/<owner>/<repo>/actions/oidc/customization/sub`의 `sub_claim_prefix`.
     권한은 `infra-policy.json`(시연 자원 이름 `plant-demo-*`와 서울 리전으로 좁힘)
GitHub OIDC 공급자(token.actions.githubusercontent.com)는 계정에 이미 있어야 한다.

사용 (관리자 자격 증명이 있는 PC에서. 키 값은 출력하지 않는다)
  uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243          # 할 일만 보기
  uv run --with boto3 python plant/infra/ci/bootstrap_ci.py --sub-prefix repo:jjh7757@307797437/plant-ai-hub@1493782243 --apply  # 만들기
지우기는 시연이 끝난 뒤 `--destroy`(상태 버킷은 비어 있어야 지운다).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
REGION = "ap-northeast-2"
ROLE = "github-actions-plant-infra"
OIDC_HOST = "token.actions.githubusercontent.com"


def trust(account: str, sub_prefix: str) -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Federated": f"arn:aws:iam::{account}:oidc-provider/{OIDC_HOST}"},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {
                f"{OIDC_HOST}:aud": "sts.amazonaws.com",
                f"{OIDC_HOST}:sub": f"{sub_prefix}:environment:aws-infra",
            }},
        }],
    }


def policy(account: str, state_bucket: str) -> dict:
    text = (HERE / "infra-policy.json").read_text(encoding="utf-8")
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


def ensure_role(iam, account: str, sub_prefix: str, state_bucket: str, apply: bool) -> str:
    arn = f"arn:aws:iam::{account}:role/{ROLE}"
    doc, pol = json.dumps(trust(account, sub_prefix)), json.dumps(policy(account, state_bucket))
    try:
        iam.get_role(RoleName=ROLE)
        print(f"역할 {ROLE}: 있음 → 신뢰·권한을 맞춘다")
        if apply:
            iam.update_assume_role_policy(RoleName=ROLE, PolicyDocument=doc)
    except ClientError:
        print(f"역할 {ROLE}: 없음 → 만든다 (신뢰: {sub_prefix}:environment:aws-infra)")
        if apply:
            iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=doc, MaxSessionDuration=3600,
                            Description="GitHub Actions infra.yml (environment aws-infra) Terraform",
                            Tags=[{"Key": "Project", "Value": "plant"}, {"Key": "ManagedBy", "Value": "bootstrap_ci.py"}])
    if apply:
        iam.put_role_policy(RoleName=ROLE, PolicyName="terraform-demo", PolicyDocument=pol)
    print(f"권한 정책 크기 {len(pol)}자(인라인 한도 10,240)")
    return arn


def destroy(iam, s3, state_bucket: str) -> None:
    for name in iam.list_role_policies(RoleName=ROLE)["PolicyNames"]:
        iam.delete_role_policy(RoleName=ROLE, PolicyName=name)
    iam.delete_role(RoleName=ROLE)
    print(f"역할 {ROLE} 지움")
    s3.delete_bucket(Bucket=state_bucket)
    print(f"상태 버킷 {state_bucket} 지움")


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
    if not a.sub_prefix.startswith("repo:") or "@" not in a.sub_prefix:
        raise SystemExit("--sub-prefix 는 불변 식별자 형식(repo:<owner>@<id>/<repo>@<id>)이어야 한다")
    arn = ensure_role(iam, account, a.sub_prefix, state_bucket, a.apply)
    print("저장소 변수: AWS_INFRA_ROLE_ARN =", arn, "/ TF_STATE_BUCKET =", state_bucket)
    if not a.apply:
        print("(보기만 했다. 만들려면 --apply)")


if __name__ == "__main__":
    main()
