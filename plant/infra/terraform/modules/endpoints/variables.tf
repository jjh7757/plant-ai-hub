variable "name_prefix" {
  type = string
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "onprem_cidr" {
  type        = string
  description = "사내 대역(VPN 너머). 엔드포인트 보안그룹이 443을 이 대역에서만 받는다"
}

variable "model_ids" {
  type        = list(string)
  description = "허용할 리전 내 기본 모델 ID. 추론 프로필(apac.·global.)은 넣지 않는다"
}

variable "hub_role_arn" {
  type        = string
  description = "허브 역할 ARN(이름으로 만든 문자열)"
}

variable "backup_role_arn" {
  type        = string
  description = "백업 역할 ARN(이름으로 만든 문자열)"
}

variable "bucket_arns" {
  type        = list(string)
  description = "버킷 셋 ARN(이름으로 만든 문자열)"
}

variable "rolesanywhere_resource_arns" {
  type        = list(string)
  description = "엔드포인트 정책이 허용할 신뢰 앵커·프로필 ARN"
}
