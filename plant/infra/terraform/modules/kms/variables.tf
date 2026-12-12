variable "name_prefix" {
  type = string
}

variable "key_admin_arns" {
  type        = list(string)
  description = "키 관리 동작만 가질 주체 ARN 목록. 비우면 관리자 문장을 만들지 않는다"
  default     = []
}

variable "deletion_window_in_days" {
  type        = number
  description = "키 삭제 대기 일수(7~30). 시연 정리를 위해 최소값을 기본으로 한다"
  default     = 7
}
