# Mail báo alarm dạng HTML: alarm kêu thì gửi mail ALARM, hết kêu thì gửi mail OK trả lời (reply) vào đúng mail đó.
#
#   alarm CloudWatch (monitoring.tf, dashboard.tf, drift.tf, registry_sync.tf) đổi trạng thái
#     -> SNS topic home-office-alerts (alarm_actions + ok_actions)
#     -> Lambda home-office-alert-mailer (alert_mailer/alert_mailer_handler.py): dựng mail HTML, in đậm chỗ quan trọng
#     -> SES gửi tới alert_email (terraform.tfvars)
#
# Lambda nhớ mail ALARM của mỗi đợt ở s3://<bucket>/alerts/<tên alarm>.json để mail OK reply đúng chỗ, gửi OK xong thì xoá.
# SES đang ở sandbox: chỉ gửi được tới địa chỉ đã xác minh. Apply lần đầu, AWS gửi mail
# "Amazon Web Services – Email Address Verification Request" tới alert_email: bấm link trong đó một lần là xong.
# Chi phí: SES 0,10 USD / 1000 mail, Lambda và SNS nằm trong mức miễn phí; vài mail mỗi tháng coi như 0.
# Để trống alert_email thì không tạo gì trong file này (alarm vẫn chạy, chỉ không gửi mail).

resource "aws_sesv2_email_identity" "alert" {
  count          = local.has_email ? 1 : 0
  email_identity = var.alert_email
}

resource "aws_iam_role" "alert_mailer" {
  count              = local.has_email ? 1 : 0
  name               = "home-office-alert-mailer-role"
  assume_role_policy = local.lambda_trust
}

resource "aws_iam_role_policy_attachment" "alert_mailer_logs" {
  count      = local.has_email ? 1 : 0
  role       = aws_iam_role.alert_mailer[0].name
  policy_arn = local.basic_exec_policy
}

resource "aws_iam_role_policy" "alert_mailer" {
  count = local.has_email ? 1 : 0
  name  = "ses-send-alert-state"
  role  = aws_iam_role.alert_mailer[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Chỉ được gửi mail bằng đúng địa chỉ đã xác minh.
        Effect   = "Allow"
        Action   = "ses:SendRawEmail"
        Resource = aws_sesv2_email_identity.alert[0].arn
      },
      {
        # Sổ nhớ đợt alarm: chỉ thư mục alerts/ trong bucket.
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${data.aws_s3_bucket.main.arn}/alerts/*"
      },
    ]
  })
}

data "archive_file" "alert_mailer" {
  type        = "zip"
  source_file = "${path.module}/../../alert_mailer/alert_mailer_handler.py"
  output_path = "${path.module}/build/alert_mailer.zip"
}

resource "aws_lambda_function" "alert_mailer" {
  count            = local.has_email ? 1 : 0
  function_name    = "home-office-alert-mailer"
  runtime          = "python3.12"
  handler          = "alert_mailer_handler.lambda_handler"
  filename         = data.archive_file.alert_mailer.output_path
  source_code_hash = data.archive_file.alert_mailer.output_base64sha256
  role             = aws_iam_role.alert_mailer[0].arn
  memory_size      = 128
  timeout          = 30

  environment {
    variables = {
      MAIL_FROM    = var.alert_email
      MAIL_TO      = var.alert_email
      BUCKET       = data.aws_s3_bucket.main.id
      STATE_PREFIX = "alerts/"
    }
  }

  depends_on = [aws_iam_role_policy_attachment.alert_mailer_logs, aws_iam_role_policy.alert_mailer]
}

resource "aws_lambda_permission" "sns_alert_mailer" {
  count         = local.has_email ? 1 : 0
  statement_id  = "sns-invoke-alert-mailer"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.alert_mailer[0].function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.alerts.arn
}

resource "aws_sns_topic_subscription" "alerts_mailer" {
  count     = local.has_email ? 1 : 0
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.alert_mailer[0].arn

  depends_on = [aws_lambda_permission.sns_alert_mailer]
}

output "alert_mailer_function" {
  description = "Lambda gửi mail alarm. Log: /aws/lambda/home-office-alert-mailer"
  value       = local.has_email ? aws_lambda_function.alert_mailer[0].function_name : "(chưa đặt alert_email)"
}
