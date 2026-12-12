variable "name_prefix" {
  type = string
}

variable "monthly_limit_usd" {
  type    = number
  default = 20
}

variable "thresholds_percent" {
  type    = list(number)
  default = [80, 100]
}

variable "alert_emails" {
  type        = list(string)
  description = "경보를 받을 메일. 실제 주소는 tfvars 에만 둔다(저장소 커밋 금지)"
}
