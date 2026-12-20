resource "aws_iam_role" "demo" {
  name_prefix = "trading-lab-demo-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# AmazonSSMManagedInstanceCore also grants account-wide parameter reads.
resource "aws_iam_role_policy" "session" {
  role = aws_iam_role.demo.id
  name = "session-and-demo-password"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:UpdateInstanceInformation",
          "ssmmessages:CreateControlChannel",
          "ssmmessages:CreateDataChannel",
          "ssmmessages:OpenControlChannel",
          "ssmmessages:OpenDataChannel"
        ]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/trading-lab/demo/POSTGRES_PASSWORD"
      }
    ]
  })
}

data "aws_caller_identity" "current" {}

resource "aws_iam_instance_profile" "demo" {
  name_prefix = "trading-lab-demo-"
  role        = aws_iam_role.demo.name
  depends_on  = [aws_iam_role_policy.session]
}
