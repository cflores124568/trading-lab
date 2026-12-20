variable "instance_type" {
  type    = string
  default = "t4g.small"
}

output "instance_type" {
  value = aws_instance.demo.instance_type
}

output "instance_id" {
  value = aws_instance.demo.id
}

variable "revision" {
  description = "Reviewed public Git commit to deploy on first boot"
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.revision))
    error_message = "Use a full lowercase Git SHA."
  }
}

data "aws_ami" "ubuntu" {
  owners      = ["099720109477"]
  most_recent = true
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-arm64-server-*"]
  }
  filter {
    name   = "architecture"
    values = ["arm64"]
  }
  filter {
    name   = "state"
    values = ["available"]
  }
}

resource "aws_instance" "demo" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.public.id
  associate_public_ip_address = false
  vpc_security_group_ids      = [aws_security_group.demo.id]
  iam_instance_profile        = aws_iam_instance_profile.demo.name
  monitoring                  = false
  tags                        = { Name = "trading-lab-demo" }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  credit_specification {
    cpu_credits = "standard"
  }
  root_block_device {
    encrypted   = true
    kms_key_id  = data.aws_kms_alias.ebs.target_key_arn
    volume_size = 30
    volume_type = "gp3"
  }

  user_data = templatefile("${path.module}/boot.sh.tftpl", {
    region   = var.region
    ip       = aws_eip.demo.public_ip
    revision = var.revision
  })
  user_data_replace_on_change = true

  lifecycle {
    # Keep new Ubuntu releases from replacing a host with a live database.
    ignore_changes  = [ami]
    prevent_destroy = true
  }
}

data "aws_kms_alias" "ebs" {
  name = "alias/aws/ebs"
}
