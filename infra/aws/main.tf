data "aws_caller_identity" "current" {}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

locals {
  account = data.aws_caller_identity.current.account_id
  domain  = var.domain != "" ? var.domain : "${replace(aws_eip.server.public_ip, ".", "-")}.sslip.io"
}

# 네트워크. 서버 한 대라 공개 서브넷 하나면 된다.

resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_hostnames = true
  tags                 = { Name = "tieout" }
}

resource "aws_subnet" "public" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.20.1.0/24"
  tags       = { Name = "tieout" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "tieout" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "tieout" }

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# SSH(22)는 열지 않는다. 서버에 들어갈 때는 Session Manager를 쓴다.
resource "aws_security_group" "server" {
  name        = "tieout-server"
  description = "HTTP and HTTPS only"
  vpc_id      = aws_vpc.main.id

  dynamic "ingress" {
    for_each = [["tcp", 80], ["tcp", 443], ["udp", 443]]
    content {
      protocol    = ingress.value[0]
      from_port   = ingress.value[1]
      to_port     = ingress.value[1]
      cidr_blocks = ["0.0.0.0/0"]
    }
  }

  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_eip" "server" {
  domain = "vpc"
  tags   = { Name = "tieout" }
}

resource "aws_eip_association" "server" {
  allocation_id = aws_eip.server.id
  instance_id   = aws_instance.server.id
}

resource "aws_instance" "server" {
  ami                     = data.aws_ami.ubuntu.id
  instance_type           = var.instance_type
  subnet_id               = aws_subnet.public.id
  vpc_security_group_ids  = [aws_security_group.server.id]
  iam_instance_profile    = aws_iam_instance_profile.server.name
  user_data               = file("${path.module}/../server/setup.sh")
  disable_api_termination = var.protected
  # 첫 설치 때 밖으로 나갈 주소. 곧 고정 IP로 바뀐다.
  associate_public_ip_address = true
  tags                        = { Name = "tieout" }

  # 컨테이너에서는 서버 역할의 임시 키를 받지 못한다(hop 1).
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 40
    encrypted   = true
  }

  # 새 우분투 이미지나 고친 설치 스크립트가 나와도 돌고 있는 서버를 바꾸지 않는다.
  lifecycle {
    ignore_changes = [ami, user_data, associate_public_ip_address]
  }

  depends_on = [aws_route_table_association.public, aws_iam_role_policy.server]
}

# 서버 역할. bootstrap.yaml의 tieout-server-boundary보다 넓어질 수 없다.

resource "aws_iam_role" "server" {
  name                 = "tieout-server"
  permissions_boundary = "arn:aws:iam::${local.account}:policy/tieout-server-boundary"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_instance_profile" "server" {
  name = "tieout-server"
  role = aws_iam_role.server.name
}

resource "aws_iam_role_policy" "server" {
  name = "server"
  role = aws_iam_role.server.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:UpdateInstanceInformation", "ssm:ListAssociations", "ssm:ListInstanceAssociations",
          "ssm:GetDocument", "ssm:DescribeDocument", "ssm:UpdateInstanceAssociationStatus",
          "ssmmessages:*", "ec2messages:*", "ecr:GetAuthorizationToken",
        ]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:GetParametersByPath"
        Resource = "arn:aws:ssm:ap-southeast-2:${local.account}:parameter/tieout/*"
      },
      {
        Effect    = "Allow"
        Action    = "kms:Decrypt"
        Resource  = "arn:aws:kms:ap-southeast-2:${local.account}:key/*"
        Condition = { StringEquals = { "kms:ViaService" = "ssm.ap-southeast-2.amazonaws.com" } }
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = [for repository in aws_ecr_repository.image : repository.arn]
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.data.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.data.arn}/backups/*"
      },
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.data.arn
      },
    ]
  })
}

# 이미지. 태그는 커밋 해시이고 덮어쓸 수 없다.

resource "aws_ecr_repository" "image" {
  for_each             = toset(["api", "web", "worker"])
  name                 = "tieout/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = !var.protected
}

resource "aws_ecr_lifecycle_policy" "image" {
  for_each   = aws_ecr_repository.image
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "되돌릴 수 있게 최근 5개를 남긴다"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

# 배포 파일(releases/)과 DB 백업(backups/).

resource "aws_s3_bucket" "data" {
  bucket        = "tieout-data-${local.account}"
  force_destroy = !var.protected
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  # 탈퇴한 계정도 백업에는 이 기간 동안 남는다.
  rule {
    id     = "backups"
    status = "Enabled"
    filter { prefix = "backups/" }
    expiration { days = 14 }
  }
}

resource "aws_s3_bucket_policy" "data" {
  bucket = aws_s3_bucket.data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "HttpsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.data]
}

# 서버가 읽는 공개 설정. 비밀 값은 /tieout/secret에 운영자가 직접 넣고(secrets.sh) 테라폼은 모른다.

resource "aws_ssm_parameter" "domain" {
  name  = "/tieout/config/TIEOUT_DOMAIN"
  type  = "String"
  value = local.domain
}

# 배포 명령. 버전만 받아 그 버전의 deploy.sh를 관리자 권한으로 돌린다.
resource "aws_ssm_document" "deploy" {
  name            = "tieout-deploy"
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Deploy a Tieout release"
    parameters = {
      Version = { type = "String", allowedPattern = "^[0-9a-f]{40}$" }
    }
    mainSteps = [{
      action = "aws:runShellScript"
      name   = "deploy"
      inputs = {
        timeoutSeconds = "2400"
        runCommand = [
          "set -eu",
          "export PATH=$PATH:/snap/bin",
          "cloud-init status --wait > /dev/null || true",
          "command -v docker > /dev/null && command -v aws > /dev/null || { echo '서버 설치가 끝나지 않았다: /var/log/cloud-init-output.log' >&2; exit 1; }",
          "mkdir -p /opt/tieout/releases/{{ Version }}",
          "cd /opt/tieout/releases/{{ Version }}",
          "aws s3 cp --only-show-errors s3://${aws_s3_bucket.data.id}/releases/{{ Version }}.tar.gz - | tar -xz",
          "TIEOUT_REGISTRY=${local.account}.dkr.ecr.ap-southeast-2.amazonaws.com TIEOUT_BUCKET=${aws_s3_bucket.data.id} sh infra/server/deploy.sh {{ Version }}",
        ]
      }
    }]
  })
}
