# 시연 환경: 모듈을 묶는다 (설계 03-3.2). 인터넷 게이트웨이·NAT 없음, Bedrock 모델 호출 로깅 없음.
# 실제 배포(apply)는 사용자 결정이다. README 의 "실제 배포 절차" 참고.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }

  # 원격 상태: S3(버전 관리·암호화·공개 차단) + S3 잠금 파일(use_lockfile). 버킷·키는 init 때 -backend-config 로 준다
  # (GitHub Actions `infra.yml`이 저장소 변수로 채운다). 로컬 검증은 `terraform init -backend=false`.
  # 상태에는 민감한 값이 섞일 수 있으니 저장소에 두지 않는다.
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "plant"
      Env       = "demo"
      ManagedBy = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  prefix     = var.name_prefix
  account_id = data.aws_caller_identity.current.account_id

  # 이름으로 만든 ARN 문자열: 자원 참조 대신 써서 모듈 사이 순환 의존을 피한다.
  hub_role_name    = "${local.prefix}-hub"
  backup_role_name = "${local.prefix}-backup"
  dev_role_name    = "${local.prefix}-dev"
  hub_role_arn     = "arn:aws:iam::${local.account_id}:role/${local.hub_role_name}"
  backup_role_arn  = "arn:aws:iam::${local.account_id}:role/${local.backup_role_name}"

  bucket_names = {
    anchor = "${local.prefix}-${local.account_id}-anchor"
    backup = "${local.prefix}-${local.account_id}-backup"
    trail  = "${local.prefix}-${local.account_id}-trail"
  }
  offsite_bucket_arns = [
    "arn:aws:s3:::${local.bucket_names.anchor}",
    "arn:aws:s3:::${local.bucket_names.backup}",
  ]
  all_bucket_arns = [for n in values(local.bucket_names) : "arn:aws:s3:::${n}"]

  # 작업 역할 권한 경계: CI 준비 스크립트(plant/infra/ci/bootstrap_ci.py)가 만들고, CI 역할은 고치지 못한다
  permissions_boundary_arn = "arn:aws:iam::${local.account_id}:policy/plant-workload-boundary"
}

module "network" {
  source = "../../modules/network"

  name_prefix = local.prefix
  region      = var.region
}

module "kms" {
  source = "../../modules/kms"

  name_prefix    = local.prefix
  key_admin_arns = var.key_admin_arns
}

module "endpoints" {
  source = "../../modules/endpoints"

  name_prefix     = local.prefix
  region          = var.region
  vpc_id          = module.network.vpc_id
  subnet_ids      = module.network.subnet_ids
  onprem_cidr     = var.onprem_cidr
  model_ids       = var.model_ids
  hub_role_arn    = local.hub_role_arn
  backup_role_arn = local.backup_role_arn
  bucket_arns     = local.all_bucket_arns

  rolesanywhere_resource_arns = [
    module.iam.trust_anchor_arn,
    module.iam.hub_profile_arn,
    module.iam.backup_profile_arn,
  ]
}

module "iam" {
  source = "../../modules/iam"

  name_prefix      = local.prefix
  region           = var.region
  hub_role_name    = local.hub_role_name
  backup_role_name = local.backup_role_name
  dev_role_name    = local.dev_role_name
  model_ids        = var.model_ids

  bedrock_runtime_vpce_id = module.endpoints.bedrock_runtime_vpce_id
  offsite_bucket_arns     = local.offsite_bucket_arns
  offsite_kms_key_arns    = [module.kms.log_key_arn, module.kms.backup_key_arn]

  ca_certificate_pem         = var.ca_certificate_pem != "" ? var.ca_certificate_pem : file(var.ca_certificate_pem_path)
  hub_cert_cn                = var.hub_cert_cn
  backup_cert_cn             = var.backup_cert_cn
  dev_trusted_principal_arns = var.dev_trusted_principal_arns
  permissions_boundary_arn   = local.permissions_boundary_arn
}

module "logging" {
  source = "../../modules/logging"

  name_prefix     = local.prefix
  bucket_names    = local.bucket_names
  log_key_arn     = module.kms.log_key_arn
  backup_key_arn  = module.kms.backup_key_arn
  vpc_id          = module.network.vpc_id
  s3_vpce_id      = module.endpoints.s3_vpce_id
  backup_role_arn = local.backup_role_arn
  retention       = var.retention
  force_destroy   = var.force_destroy
}

module "budget" {
  source = "../../modules/budget"

  name_prefix       = local.prefix
  monthly_limit_usd = var.monthly_budget_usd
  alert_emails      = var.budget_emails
}

module "vpn" {
  source = "../../modules/vpn"

  name_prefix      = local.prefix
  enable_vpn       = var.enable_vpn
  vpc_id           = module.network.vpc_id
  route_table_id   = module.network.private_route_table_id
  onprem_public_ip = var.onprem_public_ip
  onprem_cidr      = var.onprem_cidr
}
