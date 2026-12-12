output "hub_role_arn" {
  value = aws_iam_role.hub.arn
}

output "backup_role_arn" {
  value = aws_iam_role.backup.arn
}

output "dev_role_arn" {
  value = length(aws_iam_role.dev) > 0 ? aws_iam_role.dev[0].arn : null
}

output "trust_anchor_arn" {
  value = aws_rolesanywhere_trust_anchor.this.arn
}

output "hub_profile_arn" {
  value = aws_rolesanywhere_profile.hub.arn
}

output "backup_profile_arn" {
  value = aws_rolesanywhere_profile.backup.arn
}
