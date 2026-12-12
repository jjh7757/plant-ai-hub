output "bucket_arns" {
  value = { for k, b in aws_s3_bucket.this : k => b.arn }
}

output "trail_arn" {
  value = aws_cloudtrail.this.arn
}
