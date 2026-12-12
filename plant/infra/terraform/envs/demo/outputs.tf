output "hub_role_arn" {
  value = module.iam.hub_role_arn
}

output "backup_role_arn" {
  value = module.iam.backup_role_arn
}

output "dev_role_arn" {
  description = "시연 PC에서 assume-role 할 역할(없으면 null)"
  value       = module.iam.dev_role_arn
}

output "trust_anchor_arn" {
  value = module.iam.trust_anchor_arn
}

output "hub_profile_arn" {
  value = module.iam.hub_profile_arn
}

output "backup_profile_arn" {
  value = module.iam.backup_profile_arn
}

output "bucket_arns" {
  value = module.logging.bucket_arns
}

output "bedrock_runtime_dns_names" {
  description = "허브 설정 lg.endpoint_url 에 넣을 엔드포인트별 DNS 이름"
  value       = module.endpoints.bedrock_runtime_dns_names
}

output "s3_dns_names" {
  value = module.endpoints.s3_dns_names
}

output "rolesanywhere_dns_names" {
  value = module.endpoints.rolesanywhere_dns_names
}

output "vpn_connection_id" {
  value = module.vpn.vpn_connection_id
}
