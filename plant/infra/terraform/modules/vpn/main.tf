# vpn: 고객 게이트웨이, 가상 사설 게이트웨이, Site-to-Site VPN (설계 03-3.3). 기본은 꺼짐(enable_vpn=false).
# 켠 시간만큼 시간 요금이 나온다. 터널 사전 공유 키 등은 출력하지 않는다(콘솔·CLI 에서 내려받는다).

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40"
    }
  }
}

resource "aws_customer_gateway" "onprem" {
  count = var.enable_vpn ? 1 : 0

  bgp_asn    = 65000 # 정적 라우팅이므로 자리만 채우는 값
  ip_address = var.onprem_public_ip
  type       = "ipsec.1"

  tags = { Name = "${var.name_prefix}-cgw" }

  lifecycle {
    precondition {
      condition     = var.onprem_public_ip != ""
      error_message = "enable_vpn=true 이면 onprem_public_ip 를 채워야 한다."
    }
  }
}

resource "aws_vpn_gateway" "this" {
  count = var.enable_vpn ? 1 : 0

  vpc_id = var.vpc_id

  tags = { Name = "${var.name_prefix}-vgw" }
}

resource "aws_vpn_connection" "this" {
  count = var.enable_vpn ? 1 : 0

  customer_gateway_id = aws_customer_gateway.onprem[0].id
  vpn_gateway_id      = aws_vpn_gateway.this[0].id
  type                = "ipsec.1"
  static_routes_only  = true

  tags = { Name = "${var.name_prefix}-vpn" }
}

resource "aws_vpn_connection_route" "onprem" {
  count = var.enable_vpn ? 1 : 0

  destination_cidr_block = var.onprem_cidr
  vpn_connection_id      = aws_vpn_connection.this[0].id
}

resource "aws_vpn_gateway_route_propagation" "private" {
  count = var.enable_vpn ? 1 : 0

  vpn_gateway_id = aws_vpn_gateway.this[0].id
  route_table_id = var.route_table_id
}
