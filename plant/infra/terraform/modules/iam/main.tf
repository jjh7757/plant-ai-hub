# iam: 허브 역할, 백업 역할, 개발 역할, IAM Roles Anywhere 신뢰 앵커·프로필 (설계 03-3.3).
# 장기 액세스 키는 만들지 않는다. 사내 서버는 인증서로 역할 자격 증명을 받는다.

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

# --- IAM Roles Anywhere ---
# 시연: 자체 서명 CA(scripts/make_demo_ca.py 가 만든 ca.pem)를 변수로 받는다. 운영 설계는 실제 사내 CA(2차).
resource "aws_rolesanywhere_trust_anchor" "this" {
  name    = "${var.name_prefix}-anchor"
  enabled = true

  source {
    source_type = "CERTIFICATE_BUNDLE"
    source_data {
      x509_certificate_data = var.ca_certificate_pem
    }
  }
}

# 허브·백업 역할 공통 신뢰 정책 틀. 인증서 CN 이 맞아야 그 역할을 받는다.
# 배포 전 확인: 세션 태그 조건 키 `aws:PrincipalTag/x509Subject/CN` 의 표기와 동작을
# Roles Anywhere 문서(신뢰 모델·속성 매핑)로 확인한다.
data "aws_iam_policy_document" "trust" {
  for_each = {
    hub    = var.hub_cert_cn
    backup = var.backup_cert_cn
  }

  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession", "sts:SetSourceIdentity"]
    principals {
      type        = "Service"
      identifiers = ["rolesanywhere.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_rolesanywhere_trust_anchor.this.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalTag/x509Subject/CN"
      values   = [each.value]
    }
  }
}

# --- 허브 역할: 지정 모델 호출만, 엔드포인트를 거친 호출만 ---
resource "aws_iam_role" "hub" {
  name                 = var.hub_role_name
  description          = "AI hub: Bedrock InvokeModel via bedrock-runtime VPC endpoint only"
  assume_role_policy   = data.aws_iam_policy_document.trust["hub"].json
  max_session_duration = 3600
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "hub" {
  statement {
    sid       = "InvokePinnedModelsViaEndpointOnly"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = local.model_arns
    condition {
      test     = "StringEquals"
      variable = "aws:SourceVpce"
      values   = [var.bedrock_runtime_vpce_id]
    }
  }
}

resource "aws_iam_role_policy" "hub" {
  name   = "invoke-pinned-models"
  role   = aws_iam_role.hub.id
  policy = data.aws_iam_policy_document.hub.json
}

# --- 백업 역할: PutObject 와 GenerateDataKey 만. 지우기·덮어쓰기·객체 잠금 해제 권한 없음 ---
resource "aws_iam_role" "backup" {
  name                 = var.backup_role_name
  description          = "Backup server: PutObject to offsite buckets, no delete/overwrite/lock-change"
  assume_role_policy   = data.aws_iam_policy_document.trust["backup"].json
  max_session_duration = 3600
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "backup" {
  statement {
    sid       = "PutOffsiteObjects"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = [for b in var.offsite_bucket_arns : "${b}/*"]
  }

  # 설계는 GenerateDataKey 만 적었다. 멀티파트 업로드(큰 .bak)는 KMS 버킷에서 kms:Decrypt 도 요구하는 것으로 알려져
  # 있으므로 큰 파일 시험 뒤 필요하면 설계 문서와 함께 추가한다(배포 전 확인).
  statement {
    sid       = "GenerateDataKeyForBucketKeys"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey"]
    resources = var.offsite_kms_key_arns
  }
}

resource "aws_iam_role_policy" "backup" {
  name   = "put-offsite-only"
  role   = aws_iam_role.backup.id
  policy = data.aws_iam_policy_document.backup.json
}

# --- 개발 역할: 시연 PC용. SourceVpce 조건 없음, 세션 1시간. 시연이 끝나면 지운다 ---
resource "aws_iam_role" "dev" {
  count = length(var.dev_trusted_principal_arns) > 0 ? 1 : 0

  name                 = var.dev_role_name
  description          = "Demo PC role: same model permission, no SourceVpce condition. Delete after the demo"
  max_session_duration = 3600
  permissions_boundary = var.permissions_boundary_arn

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { AWS = var.dev_trusted_principal_arns }
    }]
  })
}

data "aws_iam_policy_document" "dev" {
  statement {
    sid       = "InvokePinnedModels"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = local.model_arns
  }
}

resource "aws_iam_role_policy" "dev" {
  count = length(var.dev_trusted_principal_arns) > 0 ? 1 : 0

  name   = "invoke-pinned-models"
  role   = aws_iam_role.dev[0].id
  policy = data.aws_iam_policy_document.dev.json
}

# --- Roles Anywhere 프로필: 역할마다 하나 ---
resource "aws_rolesanywhere_profile" "hub" {
  name             = "${var.name_prefix}-hub"
  enabled          = true
  role_arns        = [aws_iam_role.hub.arn]
  duration_seconds = 3600
}

resource "aws_rolesanywhere_profile" "backup" {
  name             = "${var.name_prefix}-backup"
  enabled          = true
  role_arns        = [aws_iam_role.backup.arn]
  duration_seconds = 3600
}
