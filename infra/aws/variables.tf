variable "instance_type" {
  description = "서버 종류. 바꾸려면 bootstrap.yaml의 SmallServersOnly에도 넣는다."
  type        = string
  default     = "c7i-flex.large"
}

variable "domain" {
  description = "서비스 주소. 비워 두면 고정 IP로 만든 임시 주소(sslip.io)를 쓴다."
  type        = string
  default     = ""
}

variable "protected" {
  description = "true면 서버와 백업을 지우지 못한다. 전체 삭제 때만 false로 바꾼다."
  type        = bool
  default     = true
}
