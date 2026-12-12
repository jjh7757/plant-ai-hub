# network: VPC와 사설 서브넷 둘(a·c). 인터넷 게이트웨이·NAT 없음 (설계 03-3.3).
# 흐름 기록(flow log)은 추적 버킷이 필요하므로 logging 모듈이 맡는다(모듈 간 순환을 피하려는 배치).

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }
}

resource "aws_vpc" "this" {
  #checkov:skip=CKV2_AWS_11:흐름 기록은 logging 모듈이 이 VPC에 건다(모듈 순환 회피). checkov가 모듈 사이 연결을 보지 못한다
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.name_prefix}-vpc" }
}

resource "aws_subnet" "private" {
  for_each = var.private_subnets # { a = "10.80.1.0/24", c = "10.80.2.0/24" }

  vpc_id                  = aws_vpc.this.id
  cidr_block              = each.value
  availability_zone       = "${var.region}${each.key}"
  map_public_ip_on_launch = false

  tags = { Name = "${var.name_prefix}-private-${each.key}" }
}

# 인터넷 경로가 없는 라우팅 테이블. VPN을 켜면 vpn 모듈이 경로 전파를 붙인다.
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.this.id

  tags = { Name = "${var.name_prefix}-private" }
}

resource "aws_route_table_association" "private" {
  for_each = aws_subnet.private

  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

# 기본 보안그룹은 규칙을 모두 비워 닫는다.
resource "aws_default_security_group" "closed" {
  vpc_id = aws_vpc.this.id

  tags = { Name = "${var.name_prefix}-default-closed" }
}
