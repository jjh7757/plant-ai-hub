variable "name_prefix" {
  type = string
}

variable "bucket_names" {
  type = object({
    anchor = string
    backup = string
    trail  = string
  })
  description = "버킷 이름 셋(전역 유일해야 하므로 계정 ID를 넣는다)"
}

variable "log_key_arn" {
  type        = string
  description = "앵커·추적 버킷과 CloudTrail 용 KMS 키"
}

variable "backup_key_arn" {
  type        = string
  description = "백업 버킷용 KMS 키"
}

variable "vpc_id" {
  type        = string
  description = "흐름 기록을 켤 VPC"
}

variable "s3_vpce_id" {
  type        = string
  description = "S3 인터페이스 엔드포인트 ID. 백업 역할은 이 엔드포인트를 거쳐야 한다"
}

variable "backup_role_arn" {
  type        = string
  description = "백업 역할 ARN(이름으로 만든 문자열)"
}

# 설계 3.4절 표. 기본값은 시연(거버넌스 1일). 운영 설계 값은 terraform.tfvars.example 의 주석 참고.
variable "retention" {
  type = map(object({
    mode        = string # GOVERNANCE | COMPLIANCE
    days        = number # 객체 잠금 기본 보존 일수
    expire_days = number # 수명 주기 삭제 일수
  }))
  description = "버킷별 객체 잠금과 수명 주기. 키: anchor, backup, trail"
  default = {
    anchor = { mode = "GOVERNANCE", days = 1, expire_days = 1825 }
    backup = { mode = "GOVERNANCE", days = 1, expire_days = 35 }
    trail  = { mode = "GOVERNANCE", days = 1, expire_days = 365 }
  }

  validation {
    condition     = alltrue([for k in ["anchor", "backup", "trail"] : contains(keys(var.retention), k)])
    error_message = "retention 에는 anchor, backup, trail 이 모두 있어야 한다."
  }
  validation {
    condition     = alltrue([for r in values(var.retention) : contains(["GOVERNANCE", "COMPLIANCE"], r.mode)])
    error_message = "mode 는 GOVERNANCE 또는 COMPLIANCE 여야 한다."
  }
}

variable "force_destroy" {
  type        = bool
  description = "destroy 때 버킷 안 객체까지 지울지. 시연 정리용(거버넌스 모드에서 동작은 배포 전 확인). 운영은 false"
  default     = false
}
