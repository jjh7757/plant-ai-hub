"""배포된 시연 환경(plant-demo-*)이 설계대로인지, 그리고 **VPC 밖(이 PC)에서는 막히는지** 실제 AWS에 대고 확인한다.

두 갈래
  A. 설정 대조(관리자 자격 증명으로 읽기만): VPC에 인터넷 경로 없음, 엔드포인트 정책, 버킷 공개 차단·버전·객체 잠금·KMS,
     키 순환, CloudTrail 기록·검증, 예산, Roles Anywhere 신뢰 앵커.
  B. 막혀야 하는 것(실제로 시도해 거부를 확인):
     - 백업 서버 인증서(CN=plant-backup)로 Roles Anywhere 세션을 받는 것은 된다 → 그 자격 증명으로 VPC 밖에서
       오프사이트 버킷에 올리기는 버킷 정책이 거부한다(aws:SourceVpce). 지우기는 역할에 권한이 없다.
     - 허브 인증서(CN=plant-hub)로 백업 역할을 받으려 하면 신뢰 정책(x509Subject/CN)이 거부한다.
     - 허브 역할로 VPC 밖에서 Bedrock을 부르면 역할 정책(aws:SourceVpce)이 거부한다.
     - 추적 버킷의 CloudTrail 기록은 객체 잠금 때문에 관리자도 우회 없이 지우지 못한다.
     - TLS 없는(http) 요청은 버킷 정책이 거부한다.

Roles Anywhere 세션은 서명 도우미(aws_signing_helper)를 내려받지 않고, 공개된 서명 절차(AWS4-X509-RSA-SHA256)를
여기서 직접 구현해 받는다. 인증서·개인키는 scripts/out/(make_demo_ca.py 출력, 저장소 밖)에서 읽는다.
받은 임시 자격 증명과 키 값은 출력하지 않는다.

사용:  uv run --with boto3 --with cryptography python plant/infra/scripts/verify_deployed.py [--prefix plant-demo] [--json out.json]
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

REGION = "ap-northeast-2"
OUT = Path(__file__).resolve().parent / "out"
RESULTS: list[dict] = []


def record(group: str, name: str, ok: bool, detail: str) -> None:
    RESULTS.append({"group": group, "check": name, "ok": ok, "detail": detail})
    print(f"[{'통과' if ok else '실패'}] {group} · {name}: {detail}")


def err_code(e: Exception) -> str:
    if isinstance(e, ClientError):
        return f"{e.response['Error'].get('Code')}: {e.response['Error'].get('Message', '')[:400]}"
    return f"{type(e).__name__}: {str(e)[:160]}"


# ---------------------------------------------------------------- Roles Anywhere 세션 (AWS4-X509-RSA-SHA256)


def create_session(cert_name: str, trust_anchor: str, profile: str, role: str) -> dict:
    """CreateSession을 직접 서명해 부른다. 성공하면 임시 자격 증명(dict), 실패하면 HTTPError를 올린다."""
    cert = x509.load_pem_x509_certificate((OUT / f"{cert_name}.pem").read_bytes())
    key = serialization.load_pem_private_key((OUT / f"{cert_name}.key").read_bytes(), password=None)
    host = f"rolesanywhere.{REGION}.amazonaws.com"
    body = json.dumps({"durationSeconds": 900, "profileArn": profile, "roleArn": role, "trustAnchorArn": trust_anchor})
    now = dt.datetime.now(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    x509_b64 = base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()
    headers = {"content-type": "application/json", "host": host, "x-amz-date": amz_date, "x-amz-x509": x509_b64}
    signed = ";".join(sorted(headers))
    canonical = "\n".join(["POST", "/sessions", "", *[f"{k}:{headers[k]}" for k in sorted(headers)], "", signed,
                           hashlib.sha256(body.encode()).hexdigest()])
    scope = f"{day}/{REGION}/rolesanywhere/aws4_request"
    to_sign = "\n".join(["AWS4-X509-RSA-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    sig = key.sign(to_sign.encode(), padding.PKCS1v15(), hashes.SHA256()).hex()
    auth = f"AWS4-X509-RSA-SHA256 Credential={cert.serial_number}/{scope}, SignedHeaders={signed}, Signature={sig}"
    req = urllib.request.Request(f"https://{host}/sessions", data=body.encode(), method="POST",
                                 headers={**{k: v for k, v in headers.items() if k != "host"}, "Authorization": auth})
    with urllib.request.urlopen(req, timeout=30) as r:
        c = json.loads(r.read())["credentialSet"][0]["credentials"]
    return {"aws_access_key_id": c["accessKeyId"], "aws_secret_access_key": c["secretAccessKey"],
            "aws_session_token": c["sessionToken"]}


# ---------------------------------------------------------------- A. 설정 대조


def check_config(p: str, acct: str) -> dict:
    ec2, s3, kms = boto3.client("ec2", REGION), boto3.client("s3", REGION), boto3.client("kms", REGION)
    g = "설정"
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "tag:Name", "Values": [f"{p}*"]}])["Vpcs"]
    record(g, "VPC", len(vpcs) == 1, f"{len(vpcs)}개 {[v['CidrBlock'] for v in vpcs]}")
    vpc = vpcs[0]["VpcId"]
    igw = ec2.describe_internet_gateways(Filters=[{"Name": "attachment.vpc-id", "Values": [vpc]}])["InternetGateways"]
    nat = ec2.describe_nat_gateways(Filters=[{"Name": "vpc-id", "Values": [vpc]}, {"Name": "state", "Values": ["available", "pending"]}])["NatGateways"]
    record(g, "인터넷 경로 없음", not igw and not nat, f"IGW {len(igw)}, NAT {len(nat)}")
    routes = [r for rt in ec2.describe_route_tables(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["RouteTables"] for r in rt["Routes"]]
    nonlocal_routes = [r for r in routes if r.get("GatewayId") != "local"]
    record(g, "경로는 VPC 안쪽뿐", not nonlocal_routes, f"local 밖 경로 {len(nonlocal_routes)}개")
    eps = ec2.describe_vpc_endpoints(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["VpcEndpoints"]
    by = {e["ServiceName"].split(".")[-1]: e for e in eps}
    for svc in ("bedrock-runtime", "s3", "rolesanywhere"):
        e = by.get(svc)
        if not e:
            record(g, f"엔드포인트 {svc}", False, "없음")
            continue
        pol = json.loads(e["PolicyDocument"])
        wide = any(st.get("Action") in ("*", ["*"]) and st.get("Resource") in ("*", ["*"]) and st.get("Effect") == "Allow"
                   for st in pol.get("Statement", []))
        record(g, f"엔드포인트 {svc}", e["State"].lower() == "available" and not wide,
               f"{e['VpcEndpointType']} {e['State']}, 서브넷 {len(e.get('SubnetIds', []))}, 사설 DNS {e.get('PrivateDnsEnabled')}, "
               f"정책 {'기본(전체 허용)' if wide else '좁힘'}")
    vpce = {k: v["VpcEndpointId"] for k, v in by.items()}
    for kind in ("anchor", "backup", "trail"):
        b = f"{p}-{acct}-{kind}"
        pab = s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"]
        ver = s3.get_bucket_versioning(Bucket=b).get("Status")
        lock = s3.get_object_lock_configuration(Bucket=b)["ObjectLockConfiguration"]
        rule = lock.get("Rule", {}).get("DefaultRetention", {})
        enc = s3.get_bucket_encryption(Bucket=b)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]
        ok = all(pab.values()) and ver == "Enabled" and lock.get("ObjectLockEnabled") == "Enabled" and enc["SSEAlgorithm"] == "aws:kms"
        record(g, f"버킷 {kind}", ok, f"공개 차단 {all(pab.values())}, 버전 {ver}, 객체 잠금 {rule.get('Mode')} {rule.get('Days')}일, "
                                     f"암호화 {enc['SSEAlgorithm']}(고객 관리 키)")
    for alias in (f"alias/{p}-log", f"alias/{p}-backup"):
        kid = kms.describe_key(KeyId=alias)["KeyMetadata"]["KeyId"]
        rot = kms.get_key_rotation_status(KeyId=kid)["KeyRotationEnabled"]
        record(g, f"KMS {alias}", rot, f"자동 순환 {rot}")
    ct = boto3.client("cloudtrail", REGION)
    trail = ct.get_trail(Name=f"{p}-trail")["Trail"]
    st = ct.get_trail_status(Name=f"{p}-trail")
    record(g, "CloudTrail", st["IsLogging"] and trail["LogFileValidationEnabled"] and bool(trail.get("KmsKeyId")),
           f"기록 중 {st['IsLogging']}, 로그 파일 검증 {trail['LogFileValidationEnabled']}, KMS {bool(trail.get('KmsKeyId'))}, "
           f"마지막 전달 {st.get('LatestDeliveryTime')}")
    bud = boto3.client("budgets").describe_budget(AccountId=acct, BudgetName=f"{p}-monthly")["Budget"]
    record(g, "예산", True, f"{bud['BudgetLimit']['Amount']} {bud['BudgetLimit']['Unit']}/월")
    ra = boto3.client("rolesanywhere", REGION)
    anchors = [a for a in ra.list_trust_anchors()["trustAnchors"] if a["name"] == f"{p}-anchor"]
    profiles = {x["name"]: x for x in ra.list_profiles()["profiles"] if x["name"].startswith(p)}
    record(g, "Roles Anywhere", bool(anchors) and anchors[0]["enabled"] and len(profiles) == 2,
           f"신뢰 앵커 {'사용' if anchors and anchors[0]['enabled'] else '없음'}, 프로필 {sorted(profiles)}")
    return {"vpce": vpce, "anchor": anchors[0]["trustAnchorArn"], "profiles": {k: v["profileArn"] for k, v in profiles.items()}}


# ---------------------------------------------------------------- B. 막혀야 하는 것


def expect_denied(group: str, name: str, fn, why: str) -> None:
    try:
        fn()
        record(group, name, False, "허용됨(거부되어야 한다)")
        return
    except (ClientError, urllib.error.HTTPError) as e:
        code = err_code(e) if isinstance(e, ClientError) else f"HTTP {e.code}: {e.read()[:160].decode(errors='replace')}"
        record(group, name, "AccessDenied" in code or "HTTP 403" in code or "explicit deny" in code.lower(), f"{code} ({why})")


def check_denials(p: str, acct: str, ids: dict, model_id: str) -> None:
    g = "VPC 밖에서"
    hub_role, backup_role = f"arn:aws:iam::{acct}:role/{p}-hub", f"arn:aws:iam::{acct}:role/{p}-backup"
    prof = ids["profiles"]
    try:
        bk = create_session("backup", ids["anchor"], prof[f"{p}-backup"], backup_role)
        record(g, "백업 인증서로 세션 받기", True, "임시 자격 증명 받음(값은 출력하지 않음). 인증서 CN=plant-backup → 백업 역할")
    except urllib.error.HTTPError as e:
        record(g, "백업 인증서로 세션 받기", False, f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}")
        return
    s3b = boto3.client("s3", REGION, **bk)
    key = f"verify/outside-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S}.txt"
    expect_denied(g, "백업 역할로 오프사이트 버킷에 올리기", lambda: s3b.put_object(Bucket=f"{p}-{acct}-backup", Key=key, Body=b"x"),
                  "버킷 정책: 백업 역할은 aws:SourceVpce가 S3 엔드포인트일 때만")
    expect_denied(g, "백업 역할로 앵커 버킷에 올리기", lambda: s3b.put_object(Bucket=f"{p}-{acct}-anchor", Key=key, Body=b"x"),
                  "같은 버킷 정책")
    expect_denied(g, "백업 역할로 지우기", lambda: s3b.delete_object(Bucket=f"{p}-{acct}-backup", Key="any"),
                  "버킷 정책이 VPC 밖의 백업 역할에 s3:* 를 거부. VPC 안에서도 역할 정책에 삭제 권한이 없다")
    expect_denied(g, "허브 인증서로 백업 역할 받기",
                  lambda: create_session("hub", ids["anchor"], prof[f"{p}-backup"], backup_role),
                  "신뢰 정책: aws:PrincipalTag/x509Subject/CN = plant-backup")
    try:
        hub = create_session("hub", ids["anchor"], prof[f"{p}-hub"], hub_role)
        record(g, "허브 인증서로 세션 받기", True, "임시 자격 증명 받음. 인증서 CN=plant-hub → 허브 역할")
        br = boto3.client("bedrock-runtime", REGION, **hub)
        expect_denied(g, "허브 역할로 Bedrock 부르기",
                      lambda: br.converse(modelId=model_id, messages=[{"role": "user", "content": [{"text": "ping"}]}],
                                          inferenceConfig={"maxTokens": 5}),
                      "역할 정책: aws:SourceVpce가 bedrock-runtime 엔드포인트일 때만")
    except urllib.error.HTTPError as e:
        record(g, "허브 인증서로 세션 받기", False, f"HTTP {e.code}")
    # 객체 잠금: CloudTrail이 쓴 기록 한 건을 관리자 자격 증명으로 지워 본다(우회 헤더 없이)
    s3a = boto3.client("s3", REGION)
    vers = s3a.list_object_versions(Bucket=f"{p}-{acct}-trail", Prefix=f"AWSLogs/{acct}/CloudTrail/", MaxKeys=5).get("Versions", [])
    if vers:
        v = vers[0]
        expect_denied("객체 잠금", "관리자가 CloudTrail 기록 버전 지우기",
                      lambda: s3a.delete_object(Bucket=f"{p}-{acct}-trail", Key=v["Key"], VersionId=v["VersionId"]),
                      "거버넌스 보존 기간 안. 우회(BypassGovernanceRetention)는 SCP protect-logs가 막을 자리")
    else:
        record("객체 잠금", "관리자가 CloudTrail 기록 버전 지우기", False, "아직 전달된 기록이 없다(몇 분 뒤 다시)")
    http = boto3.client("s3", REGION, use_ssl=False, config=Config(s3={"addressing_style": "virtual"}))
    expect_denied("전송 보호", "TLS 없는 요청", lambda: http.get_bucket_location(Bucket=f"{p}-{acct}-backup"),
                  "버킷 정책: aws:SecureTransport = false 거부")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="plant-demo")
    ap.add_argument("--model-id", default="anthropic.claude-sonnet-5")
    ap.add_argument("--json")
    a = ap.parse_args()
    acct = boto3.client("sts").get_caller_identity()["Account"]
    ids = check_config(a.prefix, acct)
    check_denials(a.prefix, acct, ids, a.model_id)
    ok = sum(r["ok"] for r in RESULTS)
    print(f"== 통과 {ok} / {len(RESULTS)}")
    if a.json:
        Path(a.json).write_text(json.dumps({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "results": RESULTS},
                                           ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(0 if ok == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
