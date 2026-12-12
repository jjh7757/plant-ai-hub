variable "name_prefix" {
  type        = string
  description = "자원 이름 앞머리"
}

variable "region" {
  type        = string
  description = "리전(서브넷 가용 영역 이름을 만드는 데 쓴다)"
  default     = "ap-northeast-2"
}

variable "vpc_cidr" {
  type    = string
  default = "10.80.0.0/16"
}

variable "private_subnets" {
  type        = map(string)
  description = "가용 영역 접미사 -> CIDR"
  default = {
    a = "10.80.1.0/24"
    c = "10.80.2.0/24"
  }
}
