output "bedrock_runtime_vpce_id" {
  value = aws_vpc_endpoint.bedrock_runtime.id
}

output "s3_vpce_id" {
  value = aws_vpc_endpoint.s3.id
}

output "rolesanywhere_vpce_id" {
  value = aws_vpc_endpoint.rolesanywhere.id
}

# 사내 서버 설정(lg.endpoint_url 등)에 넣을 엔드포인트별 DNS 이름
output "bedrock_runtime_dns_names" {
  value = [for d in aws_vpc_endpoint.bedrock_runtime.dns_entry : d.dns_name]
}

output "s3_dns_names" {
  value = [for d in aws_vpc_endpoint.s3.dns_entry : d.dns_name]
}

output "rolesanywhere_dns_names" {
  value = [for d in aws_vpc_endpoint.rolesanywhere.dns_entry : d.dns_name]
}
