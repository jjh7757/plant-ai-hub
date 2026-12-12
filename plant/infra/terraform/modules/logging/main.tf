# logging: 앵커·백업·추적 버킷(버전 관리, 객체 잠금, 공개 차단, TLS만, KMS), CloudTrail, VPC 흐름 기록 (설계 03-3.3, 3.4).
#
# 흐름 기록을 network 가 아니라 여기에 둔 이유: 추적 버킷과 그 정책이 먼저 있어야 해서,
# network 가 logging 을, logging 이 endpoints(<- network)를 서로 참조하는 모듈 순환을 피하려는 것이다.
#
# Bedrock 모델 호출 로깅(원문이 남는 기능)은 만들지 않는다. scp/bedrock-no-invocation-logging.json 이 막는다.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id

  # 버킷 → 쓰는 키. 앵커·추적은 로그용 키, 백업은 백업용 키
  buckets = {
    anchor = { name = var.bucket_names.anchor, key_arn = var.log_key_arn }
    backup = { name = var.bucket_names.backup, key_arn = var.backup_key_arn }
    trail  = { name = var.bucket_names.trail, key_arn = var.log_key_arn }
  }

  # 백업 역할이 쓰는 오프사이트 버킷(백업·앵커)
  offsite = ["anchor", "backup"]
}

resource "aws_s3_bucket" "this" {
  #checkov:skip=CKV2_AWS_62:이벤트 알림을 받을 소비자가 없다(앵커·백업·추적 보관 전용)
  #checkov:skip=CKV_AWS_18:서버 접근 로깅용 버킷을 따로 두지 않는다. 접근은 CloudTrail 관리 이벤트와 버킷 정책으로 본다(1차)
  #checkov:skip=CKV_AWS_144:리전 간 복제는 서울 단일 리전 설계와 맞지 않는다. 다른 계정 복제는 2차(설계 03 2절)
  for_each = local.buckets

  bucket              = each.value.name
  object_lock_enabled = true
  force_destroy       = var.force_destroy

  tags = { Name = each.value.name, Purpose = each.key }
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each = local.buckets

  bucket                  = aws_s3_bucket.this[each.key].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = each.value.key_arn
    }
    bucket_key_enabled = true
  }
}

# 보존은 설계 3.4절 표. 시연은 거버넌스 1일, 운영 값은 변수 retention 으로 바꾼다.
resource "aws_s3_bucket_object_lock_configuration" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  rule {
    default_retention {
      mode = var.retention[each.key].mode
      days = var.retention[each.key].days
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id

  rule {
    id     = "expire-after-retention"
    status = "Enabled"

    filter {}

    expiration {
      days = var.retention[each.key].expire_days
    }
    noncurrent_version_expiration {
      noncurrent_days = var.retention[each.key].expire_days
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.this]
}

# --- 버킷 정책 ---
data "aws_iam_policy_document" "bucket" {
  for_each = local.buckets

  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.this[each.key].arn, "${aws_s3_bucket.this[each.key].arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  # 백업 역할은 S3 인터페이스 엔드포인트를 거친 호출만 허용한다(엔드포인트가 아니면 거부).
  dynamic "statement" {
    for_each = contains(local.offsite, each.key) ? [1] : []
    content {
      sid       = "DenyBackupRoleOutsideS3Endpoint"
      effect    = "Deny"
      actions   = ["s3:*"]
      resources = [aws_s3_bucket.this[each.key].arn, "${aws_s3_bucket.this[each.key].arn}/*"]
      principals {
        type        = "*"
        identifiers = ["*"]
      }
      condition {
        test     = "ArnEquals"
        variable = "aws:PrincipalArn"
        values   = [var.backup_role_arn]
      }
      condition {
        test     = "StringNotEquals"
        variable = "aws:SourceVpce"
        values   = [var.s3_vpce_id]
      }
    }
  }

  # 추적 버킷: CloudTrail 과 VPC 흐름 기록 전달 서비스가 쓴다.
  dynamic "statement" {
    for_each = each.key == "trail" ? [1] : []
    content {
      sid       = "CloudTrailAclCheck"
      effect    = "Allow"
      actions   = ["s3:GetBucketAcl"]
      resources = [aws_s3_bucket.this[each.key].arn]
      principals {
        type        = "Service"
        identifiers = ["cloudtrail.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account_id]
      }
    }
  }

  dynamic "statement" {
    for_each = each.key == "trail" ? [1] : []
    content {
      sid       = "CloudTrailWrite"
      effect    = "Allow"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.this[each.key].arn}/AWSLogs/${local.account_id}/*"]
      principals {
        type        = "Service"
        identifiers = ["cloudtrail.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account_id]
      }
    }
  }

  dynamic "statement" {
    for_each = each.key == "trail" ? [1] : []
    content {
      sid       = "FlowLogDeliveryWrite"
      effect    = "Allow"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.this[each.key].arn}/vpc-flow-logs/AWSLogs/${local.account_id}/*"]
      principals {
        type        = "Service"
        identifiers = ["delivery.logs.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account_id]
      }
    }
  }

  dynamic "statement" {
    for_each = each.key == "trail" ? [1] : []
    content {
      sid       = "FlowLogDeliveryAclCheck"
      effect    = "Allow"
      actions   = ["s3:GetBucketAcl", "s3:ListBucket"]
      resources = [aws_s3_bucket.this[each.key].arn]
      principals {
        type        = "Service"
        identifiers = ["delivery.logs.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.account_id]
      }
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  for_each = local.buckets

  bucket = aws_s3_bucket.this[each.key].id
  policy = data.aws_iam_policy_document.bucket[each.key].json

  depends_on = [aws_s3_bucket_public_access_block.this]
}

# --- CloudTrail ---
# 배포 전 확인: Bedrock 런타임 호출(InvokeModel 등)이 관리 이벤트로 남는지 데이터 이벤트인지 확인해
# 이벤트 선택기를 정한다(설계 3.3). 지금은 기본(관리 이벤트 전부)이다.
# 단일 리전 추적: 조직 SCP 가 서울 밖 리전을 막고, 전역 서비스 이벤트는 홈 리전 추적에 포함한다.
resource "aws_cloudtrail" "this" {
  #checkov:skip=CKV_AWS_67:서울 단일 리전. 서울 밖 리전은 SCP region-seoul-only가 막는다(설계 03 2절)
  #checkov:skip=CKV_AWS_252:시연은 SNS 알림 없이 S3 + 로그 파일 검증. 경보는 운영 수집기·아침 점검이 본다
  #checkov:skip=CKV2_AWS_10:CloudWatch Logs 연동은 비용 때문에 1차 제외. S3 객체 잠금과 로그 파일 검증으로 변조를 막는다
  name                          = "${var.name_prefix}-trail"
  s3_bucket_name                = aws_s3_bucket.this["trail"].id
  kms_key_id                    = var.log_key_arn
  enable_log_file_validation    = true
  include_global_service_events = true
  is_multi_region_trail         = false

  depends_on = [aws_s3_bucket_policy.this]
}

# --- VPC 흐름 기록 -> 추적 버킷 ---
resource "aws_flow_log" "vpc" {
  vpc_id               = var.vpc_id
  traffic_type         = "ALL"
  log_destination_type = "s3"
  log_destination      = "${aws_s3_bucket.this["trail"].arn}/vpc-flow-logs/"

  depends_on = [aws_s3_bucket_policy.this]
}
