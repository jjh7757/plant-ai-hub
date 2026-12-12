variable "name_prefix" {
  type = string
}

variable "enable_vpn" {
  type    = bool
  default = false
}

variable "vpc_id" {
  type = string
}

variable "route_table_id" {
  type        = string
  description = "경로 전파를 붙일 사설 라우팅 테이블"
}

variable "onprem_public_ip" {
  type        = string
  description = "사내 VPN 장비의 공인 IP(고객 게이트웨이)"
  default     = ""
}

variable "onprem_cidr" {
  type        = string
  description = "사내 대역. 정적 경로로 등록한다"
}
