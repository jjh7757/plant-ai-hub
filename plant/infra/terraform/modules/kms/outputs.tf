output "log_key_arn" {
  value = aws_kms_key.this["log"].arn
}

output "backup_key_arn" {
  value = aws_kms_key.this["backup"].arn
}
