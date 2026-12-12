output "public_ip" {
  description = "DNS A 레코드 두 개(plant, *.plant)에 넣을 주소"
  value       = aws_eip.app.public_ip
}

output "instance_id" {
  value = aws_instance.app.id
}

output "ecr_repository_url" {
  value = aws_ecr_repository.this.repository_url
}

output "model_bucket" {
  value = aws_s3_bucket.models.bucket
}

output "model_s3_uri" {
  description = "GGUF를 올릴 곳(README 처음 켜기)"
  value       = "s3://${aws_s3_bucket.models.bucket}/${var.model_key}"
}

output "urls" {
  value = { for s in ["", "erp.", "pms.", "mes.", "gw.", "hub.", "mail."] : (s == "" ? "landing" : trimsuffix(s, ".")) => "https://${s}${var.domain}/" }
}
