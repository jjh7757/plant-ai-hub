# kms: 고객 관리 키 둘(로그용·백업용), 자동 순환 켬 (설계 03-3.3).
#
# 키 정책 구조
#  - 계정 루트에 kms:* 를 둔다. 잠금(lockout)을 막고, 역할별 사용 권한을 IAM 정책(iam 모듈)이 주도록 위임하는 표준 형태다.
#    그래서 키 정책이 백업 역할 ARN을 직접 적지 않는다(iam 모듈과 순환 의존을 피함).
#  - key_admin_arns 를 주면 그들에게 관리 동작만 따로 준다(관리자/사용자 분리).
#  - 로그용 키는 CloudTrail과 흐름 기록 전달 서비스가 쓸 수 있게 한다.
# 키 삭제 예약·비활성화는 scp/protect-logs.json 이 막는다(조직에 붙였을 때).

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
  keys = {
    log    = { description = "plant 로그용 키(앵커·추적 버킷, CloudTrail, 흐름 기록)", log_services = true }
    backup = { description = "plant 백업용 키(오프사이트 백업 버킷)", log_services = false }
  }
}

data "aws_iam_policy_document" "key" {
  # checkov 예외(사유는 infra README "checkov 예외"): 키 정책의 Resource "*"는 '이 키 자신'을 뜻한다(키 정책 문법).
  #checkov:skip=CKV_AWS_109:키 정책 문법상 Resource는 이 키. 관리 동작은 관리자 ARN, 삭제 예약은 SCP protect-logs
  #checkov:skip=CKV_AWS_111:키 정책 문법상 Resource는 이 키. 사용 권한은 IAM 정책(백업 역할)이 준다
  #checkov:skip=CKV_AWS_356:키 정책 문법상 Resource는 이 키
  for_each = local.keys

  statement {
    sid       = "AccountRootDelegatesToIam"
    effect    = "Allow"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account_id}:root"]
    }
  }

  dynamic "statement" {
    for_each = length(var.key_admin_arns) > 0 ? [1] : []
    content {
      sid    = "KeyAdministration"
      effect = "Allow"
      actions = [
        "kms:Create*", "kms:Describe*", "kms:Enable*", "kms:List*", "kms:Put*", "kms:Update*",
        "kms:Revoke*", "kms:Disable*", "kms:Get*", "kms:Delete*", "kms:TagResource",
        "kms:UntagResource", "kms:ScheduleKeyDeletion", "kms:CancelKeyDeletion",
      ]
      resources = ["*"]
      principals {
        type        = "AWS"
        identifiers = var.key_admin_arns
      }
    }
  }

  dynamic "statement" {
    for_each = each.value.log_services ? [1] : []
    content {
      sid       = "CloudTrailEncrypt"
      effect    = "Allow"
      actions   = ["kms:GenerateDataKey*", "kms:DescribeKey"]
      resources = ["*"]
      principals {
        type        = "Service"
        identifiers = ["cloudtrail.amazonaws.com"]
      }
      condition {
        test     = "StringLike"
        variable = "kms:EncryptionContext:aws:cloudtrail:arn"
        values   = ["arn:aws:cloudtrail:*:${local.account_id}:trail/*"]
      }
    }
  }

  dynamic "statement" {
    for_each = each.value.log_services ? [1] : []
    content {
      sid       = "FlowLogDelivery"
      effect    = "Allow"
      actions   = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
      resources = ["*"]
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

resource "aws_kms_key" "this" {
  for_each = local.keys

  description             = each.value.description
  enable_key_rotation     = true
  deletion_window_in_days = var.deletion_window_in_days
  policy                  = data.aws_iam_policy_document.key[each.key].json

  tags = { Name = "${var.name_prefix}-${each.key}" }
}

resource "aws_kms_alias" "this" {
  for_each = local.keys

  name          = "alias/${var.name_prefix}-${each.key}"
  target_key_id = aws_kms_key.this[each.key].key_id
}
