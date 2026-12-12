variable "name_prefix" {
  type = string
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "hub_role_name" {
  type = string
}

variable "backup_role_name" {
  type = string
}

variable "dev_role_name" {
  type = string
}

variable "model_ids" {
  type        = list(string)
  description = "허용할 리전 내 기본 모델 ID(추론 프로필 ID 금지)"
}

variable "bedrock_runtime_vpce_id" {
  type        = string
  description = "허브 역할의 aws:SourceVpce 조건에 쓸 bedrock-runtime 엔드포인트 ID"
}

variable "offsite_bucket_arns" {
  type        = list(string)
  description = "백업 역할이 PutObject 할 버킷(백업·앵커) ARN"
}

variable "offsite_kms_key_arns" {
  type        = list(string)
  description = "백업 역할이 GenerateDataKey 할 키 ARN"
}

variable "ca_certificate_pem" {
  type        = string
  description = "Roles Anywhere 신뢰 앵커로 쓸 CA 인증서(PEM, 공개 정보). 시연은 자체 서명 CA"
}

variable "hub_cert_cn" {
  type        = string
  description = "허브 서버 인증서의 CN(허브 역할을 받을 수 있는 주체)"
}

variable "backup_cert_cn" {
  type        = string
  description = "백업 서버 인증서의 CN"
}

variable "dev_trusted_principal_arns" {
  type        = list(string)
  description = "개발 역할을 가정할 수 있는 IAM 주체 ARN. 비우면 개발 역할을 만들지 않는다"
  default     = []
}

variable "permissions_boundary_arn" {
  type        = string
  description = "작업 역할 권한 경계(plant-workload-boundary). CI 역할은 이 경계가 붙은 역할만 만들고 고칠 수 있다(plant/infra/ci)"
}
