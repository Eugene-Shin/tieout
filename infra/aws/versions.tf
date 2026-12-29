terraform {
  required_version = "~> 1.17"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # 버킷 이름에 계정 번호가 들어가 init 때 넣는다(.github/workflows/deploy.yml).
  backend "s3" {
    key          = "tieout/terraform.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "ap-southeast-2"

  default_tags {
    tags = { Project = "tieout" }
  }
}
