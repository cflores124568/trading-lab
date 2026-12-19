data "aws_caller_identity" "operator" {}

resource "aws_iam_role" "planner" {
  name = "TerraformReadOnly"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { AWS = data.aws_caller_identity.operator.arn }
    }]
  })

  lifecycle {
    precondition {
      condition     = can(regex("^arn:aws:iam::[0-9]{12}:user/.+$", data.aws_caller_identity.operator.arn))
      error_message = "Bootstrap must run as the operator's IAM user. Check trading-lab-admin with aws sts get-caller-identity."
    }
  }
}

resource "aws_iam_role_policy_attachment" "read_only" {
  role       = aws_iam_role.planner.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "lock" {
  role = aws_iam_role.planner.id
  name = "DemoStateLock"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:PutObject", "s3:DeleteObject"]
      Resource = "${aws_s3_bucket.state.arn}/demo/terraform.tfstate.tflock"
    }]
  })
}

output "planner_role_arn" {
  value = aws_iam_role.planner.arn
}
