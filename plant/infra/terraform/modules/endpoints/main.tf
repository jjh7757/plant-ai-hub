# endpoints: 인터페이스 엔드포인트 셋(bedrock-runtime, s3, rolesanywhere)과 엔드포인트 정책 (설계 03-3.3).
#
# 순환 의존 메모: 허브 역할 정책은 bedrock-runtime 엔드포인트 ID를 쓰고, 엔드포인트 정책은 역할 ARN을 쓴다.
# 그래서 역할 ARN은 자원 참조가 아니라 이름으로 만든 문자열을 받는다(envs/demo 의 locals).
# rolesanywhere 엔드포인트 정책이 쓰는 신뢰 앵커·프로필 ARN은 iam 모듈 자원을 참조한다.
# 이는 자원 단위로는 순환이 아니다(iam 의 역할 정책 -> bedrock 엔드포인트, rolesanywhere 엔드포인트 -> iam 의 프로필).

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }
}

locals {
  model_arns = [for m in var.model_ids : "arn:aws:bedrock:${var.region}::foundation-model/${m}"]
}

# 엔드포인트 보안그룹: 443을 사내 대역에서만 받는다. 나가는 규칙은 두지 않는다.
resource "aws_security_group" "endpoints" {
  name        = "${var.name_prefix}-vpce"
  description = "Interface endpoints: 443 from on-prem only"
  vpc_id      = var.vpc_id

  tags = { Name = "${var.name_prefix}-vpce" }
}

resource "aws_vpc_security_group_ingress_rule" "https_from_onprem" {
  security_group_id = aws_security_group.endpoints.id
  description       = "HTTPS from on-prem CIDR (VPN)"
  cidr_ipv4         = var.onprem_cidr
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# --- bedrock-runtime: 허브 역할만, 지정 모델만, 호출 동작 둘만 ---
data "aws_iam_policy_document" "bedrock_runtime" {
  statement {
    sid       = "HubRoleInvokePinnedModelsOnly"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = local.model_arns
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = [var.hub_role_arn]
    }
  }
}

resource "aws_vpc_endpoint" "bedrock_runtime" {
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.region}.bedrock-runtime"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.subnet_ids
  security_group_ids  = [aws_security_group.endpoints.id]
  private_dns_enabled = true
  policy              = data.aws_iam_policy_document.bedrock_runtime.json

  tags = { Name = "${var.name_prefix}-bedrock-runtime" }
}

# --- s3 인터페이스: 사내(VPN)에서 오프사이트 버킷으로 가는 길 ---
# 게이트웨이 엔드포인트는 VPN 너머에서 못 쓰므로 인터페이스형이다.
# 사설 DNS는 끈다: 사내에서는 엔드포인트별 DNS 이름을 설정에 넣어 쓴다(설계 3.3 "사내 DNS" 1차).
data "aws_iam_policy_document" "s3" {
  statement {
    sid       = "BackupRolePutToOurBucketsOnly"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = [for b in var.bucket_arns : "${b}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = [var.backup_role_arn]
    }
  }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.subnet_ids
  security_group_ids  = [aws_security_group.endpoints.id]
  private_dns_enabled = false
  policy              = data.aws_iam_policy_document.s3.json

  tags = { Name = "${var.name_prefix}-s3" }
}

# --- rolesanywhere: 사내 서버가 인증서로 역할 자격 증명을 받는 길(CreateSession) ---
# 배포 전 확인: CreateSession 에 대한 엔드포인트 정책의 Resource 지정 방식(신뢰 앵커·프로필 ARN)이
# 문서와 일치하는지 확인한다. 어긋나면 plan 은 통과해도 CreateSession 이 거부될 수 있다.
data "aws_iam_policy_document" "rolesanywhere" {
  statement {
    sid       = "CreateSessionForOurAnchorAndProfilesOnly"
    effect    = "Allow"
    actions   = ["rolesanywhere:CreateSession"]
    resources = var.rolesanywhere_resource_arns
    principals {
      type        = "*"
      identifiers = ["*"]
    }
  }
}

resource "aws_vpc_endpoint" "rolesanywhere" {
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.region}.rolesanywhere"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.subnet_ids
  security_group_ids  = [aws_security_group.endpoints.id]
  private_dns_enabled = true
  policy              = data.aws_iam_policy_document.rolesanywhere.json

  tags = { Name = "${var.name_prefix}-rolesanywhere" }
}
