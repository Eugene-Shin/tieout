output "url" {
  value = "https://${local.domain}"
}

output "ip" {
  description = "도메인의 A 레코드가 가리킬 주소."
  value       = aws_eip.server.public_ip
}

output "instance_id" {
  value = aws_instance.server.id
}
