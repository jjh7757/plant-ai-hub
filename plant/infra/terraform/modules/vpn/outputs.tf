output "vpn_connection_id" {
  value = length(aws_vpn_connection.this) > 0 ? aws_vpn_connection.this[0].id : null
}
