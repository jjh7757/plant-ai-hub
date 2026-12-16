variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "name_prefix" {
  type        = string
  description = "모든 자원 이름의 앞부분. CI 역할 권한(plant/infra/ci)이 이 이름으로 좁혀져 있다"
  default     = "plant-showcase"
}

variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/24"
}

variable "availability_zone" {
  type        = string
  description = "서브넷 하나의 가용 영역(고정). t3.xlarge가 있는 곳"
  default     = "ap-northeast-2a"
}

variable "instance_type" {
  type        = string
  description = "x86_64. 메모리 16GB가 필요하다(plant/showcase/README.md 메모리 배분)"
  default     = "t3.xlarge"
}

variable "cpu_credits" {
  type        = string
  description = "t3 크레딧 방식. 시드·CPU 추론이 몇십 분씩 CPU를 다 쓰므로 unlimited(기준선 넘는 만큼 따로 청구, README 비용)"
  default     = "unlimited"
}

variable "root_volume_gb" {
  type        = number
  description = "gp3. 이미지(약 2GB) + 모델 GGUF 3.7GB + 원본 safetensors 약 7GB + SQL Server 데이터·백업 + 스왑"
  default     = 60
}

variable "swap_gb" {
  type    = number
  default = 4
}

variable "domain" {
  type        = string
  description = "기준 도메인. 이 아래 erp. pms. mes. gw. hub. mail. 과 기준 도메인 자체(안내 화면)를 연다. DNS A 레코드 두 개(이름, *.이름)는 사용자가 단다"
  default     = "plant.ai-agent-develop.cloud"
}

variable "demo_password" {
  type        = string
  description = "시연 계정 비밀번호(공개 안내 화면에 보이는 값, 비밀 아님). 서버마다 바꿀 수 있다"
  default     = "Demo#pass2027"
}

variable "model_key" {
  type        = string
  description = "모델 버킷 안 GGUF의 키"
  default     = "kanana-2-3b-instruct/kanana-2-3b-instruct-q8_0.gguf"
}

variable "model_file" {
  type    = string
  default = "kanana-2-3b-instruct-q8_0.gguf"
}

variable "model_sha256" {
  type        = string
  description = "GGUF sha256. 서버가 받은 뒤 대조하고, 추론 서버도 시작할 때 다시 대조한다"
  default     = "1ce1b6a7a9b0653a4718930ee5e284c654e4867d13db217a3c86f10f1c07d5a7"
}

variable "bedrock_model" {
  type        = string
  description = "경보 조사를 Bedrock으로 켰을 때(plant/showcase/server/llm.sh) 부를 수 있는 모델 하나. 글로벌 추론 프로필 global.<이 값>으로만 부른다(시연 전용)"
  default     = "anthropic.claude-opus-4-6-v1"
}

variable "force_destroy" {
  type        = bool
  description = "down(destroy) 때 ECR 이미지·모델 버킷 객체도 지울지. showcase.yml이 true로 준다"
  default     = false
}
