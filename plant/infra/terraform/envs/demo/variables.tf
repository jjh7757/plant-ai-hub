variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "name_prefix" {
  type    = string
  default = "plant-demo"
}

variable "onprem_cidr" {
  type        = string
  description = "사내 대역(VPN 너머). 엔드포인트 보안그룹과 VPN 정적 경로가 쓴다"
  default     = "192.168.0.0/16"
}

variable "model_ids" {
  type        = list(string)
  description = "허용 모델: 리전 내 기본 모델 ID. 추론 프로필 ID(apac.·global.)는 넣지 않는다. 배포 전 모델 카드로 확인"
  default     = ["anthropic.claude-sonnet-5"]
}

variable "ca_certificate_pem_path" {
  type        = string
  description = "Roles Anywhere 신뢰 앵커용 CA 인증서(PEM, 공개 정보) 경로. 시연은 scripts/make_demo_ca.py 출력"
  default     = "../../../scripts/out/ca.pem"
}

variable "ca_certificate_pem" {
  type        = string
  description = "CA 인증서 PEM 본문(공개 정보). 비어 있지 않으면 ca_certificate_pem_path 대신 쓴다. GitHub Actions는 저장소 변수로 준다"
  default     = ""
}

variable "hub_cert_cn" {
  type    = string
  default = "plant-hub"
}

variable "backup_cert_cn" {
  type    = string
  default = "plant-backup"
}

variable "dev_trusted_principal_arns" {
  type        = list(string)
  description = "개발 역할을 가정할 시연자 IAM 주체 ARN. 비우면 개발 역할을 만들지 않는다"
  default     = []
}

variable "key_admin_arns" {
  type    = list(string)
  default = []
}

variable "retention" {
  type = map(object({
    mode        = string
    days        = number
    expire_days = number
  }))
  description = "버킷별 객체 잠금·수명 주기(설계 3.4절). 기본은 시연 값"
  default = {
    anchor = { mode = "GOVERNANCE", days = 1, expire_days = 1825 }
    backup = { mode = "GOVERNANCE", days = 1, expire_days = 35 }
    trail  = { mode = "GOVERNANCE", days = 1, expire_days = 365 }
  }
}

variable "force_destroy" {
  type    = bool
  default = false
}

variable "monthly_budget_usd" {
  type    = number
  default = 20
}

variable "budget_emails" {
  type        = list(string)
  description = "예산 경보 메일(실제 주소는 tfvars 나 Actions 비밀값에만). 공개 저장소의 Actions 기록에 나오지 않게 sensitive"
  sensitive   = true
}

variable "enable_vpn" {
  type    = bool
  default = false
}

variable "onprem_public_ip" {
  type    = string
  default = ""
}
