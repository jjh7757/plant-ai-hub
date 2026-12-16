# 공개 시연 서버(plant/showcase): EC2 한 대에 plant/ 전체를 올린다. 설명은 plant/showcase/README.md.
# envs/demo(인터넷 경로 없는 AWS 연동 시연)와 섞지 않는다: VPC·상태 키·이름(plant-showcase-*)·권한이 모두 따로다.
# 만들고 지우기는 GitHub Actions showcase.yml(up·down, aws-infra 환경 승인)이 한다.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }

  # 원격 상태: envs/demo와 같은 상태 버킷, 다른 키(plant/showcase.tfstate). 버킷·키는 init 때 -backend-config로 준다.
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "plant-showcase"
      Env       = "showcase"
      ManagedBy = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

# Canonical이 SSM 공개 파라미터로 내는 Ubuntu 24.04 LTS(x86_64, gp3) 최신 AMI
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

locals {
  prefix       = var.name_prefix
  account_id   = data.aws_caller_identity.current.account_id
  model_bucket = "${local.prefix}-${local.account_id}-models"

  bedrock_profile_arn = "arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/global.${var.bedrock_model}"
}

# ---------------------------------------------------------------- 네트워크: 전용 VPC, 공개 서브넷 하나, 인터넷 게이트웨이

resource "aws_vpc" "this" {
  #checkov:skip=CKV2_AWS_11:공개 시연 서버 한 대뿐인 VPC. 흐름 로그 대신 Caddy 접근 기록과 보안그룹(80/443만)으로 본다. 켜고 끄는 서버라 비용을 줄인다
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${local.prefix}-vpc" }
}

# 기본 보안그룹은 규칙 없이 둔다(아무것도 열지 않는다)
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${local.prefix}-default-closed" }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${local.prefix}-igw" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.this.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 1, 0)
  availability_zone       = var.availability_zone
  map_public_ip_on_launch = false # 공인 주소는 탄력적 IP 하나만
  tags                    = { Name = "${local.prefix}-public" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
  tags = { Name = "${local.prefix}-public" }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "web" {
  #checkov:skip=CKV_AWS_260:사용자 결정: 시연 서버는 자기 도메인으로 접근 제한 없이 연다(80은 HTTPS로 넘기기·인증서 발급 HTTP-01). 각 시스템은 자기 로그인·2단계 인증을 그대로 쓴다
  #checkov:skip=CKV_AWS_382:나가는 길이 여럿이다(ECR·S3·SSM·Let's Encrypt·Hugging Face·우분투 패키지). 앱 컨테이너는 인터넷 경로 없는 내부 망에 있어 나가지 못한다(docker-compose.yml pod 망)
  name        = "${local.prefix}-web"
  description = "plant showcase: HTTP/HTTPS only from anywhere (no SSH, SSM for admin)"
  vpc_id      = aws_vpc.this.id

  ingress {
    description = "HTTP (redirect to HTTPS, ACME HTTP-01)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTPS (Caddy)"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    description = "Outbound: ECR, S3, SSM, ACME, Hugging Face, apt"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = { Name = "${local.prefix}-web" }
}

# ---------------------------------------------------------------- 이미지 저장소(ECR)와 모델 버킷(S3)

resource "aws_ecr_repository" "this" {
  name                 = local.prefix
  image_tag_mutability = "IMMUTABLE"
  force_delete         = var.force_destroy
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS" # AWS 관리 키(aws/ecr)
  }
}

resource "aws_ecr_lifecycle_policy" "this" {
  repository = aws_ecr_repository.this.name
  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "keep last 10 app images"
        selection    = { tagStatus = "tagged", tagPrefixList = ["app-"], countType = "imageCountMoreThan", countNumber = 10 }
        action       = { type = "expire" }
      },
      {
        rulePriority = 2
        description  = "drop untagged after 7 days"
        selection    = { tagStatus = "untagged", countType = "sinceImagePushed", countUnit = "days", countNumber = 7 }
        action       = { type = "expire" }
      },
    ]
  })
}

resource "aws_s3_bucket" "models" {
  #checkov:skip=CKV_AWS_18:모델 파일 하나만 두는 비공개 버킷. 서버 접근 로깅용 버킷을 따로 두지 않는다(읽는 주체는 인스턴스 역할 하나)
  #checkov:skip=CKV_AWS_144:리전 간 복제가 필요 없다(원본은 Hugging Face 공식 저장소와 변환 기록으로 다시 만들 수 있다)
  #checkov:skip=CKV2_AWS_62:이벤트 알림을 받을 소비자가 없다
  bucket        = local.model_bucket
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "models" {
  bucket                  = aws_s3_bucket.models.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "models" {
  bucket = aws_s3_bucket.models.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "models" {
  bucket = aws_s3_bucket.models.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "models" {
  bucket = aws_s3_bucket.models.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms" # AWS 관리 키(aws/s3)
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "models" {
  bucket = aws_s3_bucket.models.id
  rule {
    id     = "old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_s3_bucket_policy" "models" {
  bucket     = aws_s3_bucket.models.id
  depends_on = [aws_s3_bucket_public_access_block.models]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TlsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.models.arn, "${aws_s3_bucket.models.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# ---------------------------------------------------------------- 인스턴스 역할: SSM 관리 + 이 ECR에서 받기 + 모델 버킷 읽기 + Bedrock 전용 역할 맡기만

resource "aws_iam_role" "ec2" {
  name = "${local.prefix}-ec2"
  # 권한 경계: CI 역할은 이 경계가 붙은 역할만 만들 수 있다(plant/infra/ci). 인라인 정책을 넓혀도 경계 밖 권한은 생기지 않는다
  permissions_boundary = "arn:aws:iam::${local.account_id}:policy/plant-workload-boundary"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.ec2.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "ec2" {
  name = "pull-and-model"
  role = aws_iam_role.ec2.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "EcrAuth", Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
      {
        Sid      = "EcrPull"
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = aws_ecr_repository.this.arn
      },
      { Sid = "ModelList", Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.models.arn },
      { Sid = "ModelRead", Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.models.arn}/*" },
      { Sid = "BedrockRole", Effect = "Allow", Action = "sts:AssumeRole", Resource = aws_iam_role.bedrock.arn },
    ]
  })
}

# Bedrock 호출만 되는 역할. 만들어 두기만 하고, 서버에서 켰을 때만(plant/showcase/server/llm.sh bedrock) 인스턴스 역할이 한 시간짜리
# 자격 증명을 받아 허브 컨테이너에 준다. 허브가 털려도 이 모델 하나를 부르는 것 말고는 할 수 있는 일이 없다.
resource "aws_iam_role" "bedrock" {
  name                 = "${local.prefix}-bedrock"
  permissions_boundary = "arn:aws:iam::${local.account_id}:policy/plant-workload-boundary"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_role.ec2.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

# 글로벌 추론 프로필은 셋을 모두 허용해야 불린다: 서울의 프로필, 서울의 기본 모델, 리전이 없는 글로벌 모델 ARN(요청 리전이 unspecified).
resource "aws_iam_role_policy" "bedrock" {
  name = "invoke-one-model"
  role = aws_iam_role.bedrock.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "GlobalProfileInSeoul"
        Effect   = "Allow"
        Action   = "bedrock:InvokeModel"
        Resource = local.bedrock_profile_arn
      },
      {
        Sid       = "ModelInSeoulThroughProfile"
        Effect    = "Allow"
        Action    = "bedrock:InvokeModel"
        Resource  = "arn:aws:bedrock:${var.region}::foundation-model/${var.bedrock_model}"
        Condition = { StringEquals = { "bedrock:InferenceProfileArn" = local.bedrock_profile_arn } }
      },
      {
        Sid      = "ModelGlobalThroughProfile"
        Effect   = "Allow"
        Action   = "bedrock:InvokeModel"
        Resource = "arn:aws:bedrock:::foundation-model/${var.bedrock_model}"
        Condition = {
          StringEquals = {
            "aws:RequestedRegion"         = "unspecified"
            "bedrock:InferenceProfileArn" = local.bedrock_profile_arn
          }
        }
      },
    ]
  })
}

resource "aws_iam_instance_profile" "ec2" {
  name = "${local.prefix}-ec2"
  role = aws_iam_role.ec2.name
}

# ---------------------------------------------------------------- 서버

resource "aws_instance" "app" {
  ami                         = data.aws_ssm_parameter.ubuntu.value
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.web.id]
  iam_instance_profile        = aws_iam_instance_profile.ec2.name
  associate_public_ip_address = false
  monitoring                  = true
  ebs_optimized               = true
  user_data_replace_on_change = false

  credit_specification {
    cpu_credits = var.cpu_credits
  }

  # IMDSv2만. 홉 한도 1: 컨테이너(브리지 망)에서는 인스턴스 자격 증명에 닿지 않는다
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
    instance_metadata_tags      = "disabled"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = "${local.prefix}-root", Project = "plant-showcase" }
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region         = var.region
    ecr_repo_url   = aws_ecr_repository.this.repository_url
    model_bucket   = aws_s3_bucket.models.bucket
    model_key      = var.model_key
    model_file     = var.model_file
    model_sha256   = var.model_sha256
    domain         = var.domain
    demo_password  = var.demo_password
    dispatcher_b64 = base64encode(file("${path.module}/../../../../showcase/server/plant-showcase.sh"))
    swap_gb        = var.swap_gb
  })

  tags = { Name = "${local.prefix}-app" }

  lifecycle {
    ignore_changes = [ami] # AMI 최신값이 바뀌어도 서버를 다시 만들지 않는다(재생성은 down → up)
  }
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id
  tags     = { Name = "${local.prefix}-eip" }
}
