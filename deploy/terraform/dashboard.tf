# CP3: dashboard CloudWatch + alarm latency.
#   - 1 dashboard "home-office": API, Lambda tra cứu, request theo model (canary), Lambda batch (sync/async), DLQ,
#     cold start, trạng thái alarm.
#   - Hàng "theo model" đọc metric EMF namespace HomeOffice/Lookup (Requests theo ModelVersion+Canary / ModelVersion+Status,
#     LatencyMs theo ModelVersion) và log lookup_request (Logs Insights). Chỉ có số liệu sau khi apply code log mới.
#   - 3 alarm mới (cùng gửi về SNS home-office-alerts trong monitoring.tf):
#       home-office-lookup-latency-p95  Lambda tra cứu chậm (p95 Duration)
#       home-office-batch-slow          một lần chạy batch quá lâu
#       home-office-batch-dlq           có việc async lỗi hẳn nằm trong DLQ
# Ngưỡng lấy từ số đo ngày 20/11/2026 (notes/ket_qua_do_sync_async.md):
#   tra cứu trong Lambda p50 18 ms, p95 32 ms -> ngưỡng 100 ms (khoảng 3 lần p95 lúc bình thường)
#   batch chậm nhất (user 153) 72 s       -> ngưỡng 300 s (khoảng 4 lần, còn xa timeout của Lambda)
# Chưa có alarm cho Latency của API Gateway: chưa đo số phía server lúc bình thường (265 ms phía client gồm cả mạng VN -> Singapore).
# Xem dashboard: terraform output dashboard_url

variable "lookup_p95_alarm_ms" {
  description = "Báo khi p95 thời gian chạy Lambda tra cứu vượt số ms này (3 trong 5 phút)."
  type        = number
  default     = 100
}

variable "batch_slow_alarm_s" {
  description = "Báo khi một lần chạy Lambda batch lâu hơn số giây này."
  type        = number
  default     = 300
}

locals {
  dash_api    = ["ApiId", aws_apigatewayv2_api.main.id, "Stage", aws_apigatewayv2_stage.default.name]
  lookup_name = aws_lambda_function.lookup.function_name
  batch_name  = aws_lambda_function.batch.function_name
  # Metric theo model do api/lookup_handler.py ghi bằng log EMF (event "lookup_request"), không cần resource nào tạo trước.
  # SEARCH tự gom mọi giá trị dimension đang có, nên thêm model mới (vd dbscan-v3) không phải sửa dashboard.
  model_ns         = "HomeOffice/Lookup"
  search_by_canary = "{${local.model_ns},ModelVersion,Canary} MetricName=\"Requests\""
  search_by_status = "{${local.model_ns},ModelVersion,Status} MetricName=\"Requests\""
  search_latency   = "{${local.model_ns},ModelVersion} MetricName=\"LatencyMs\""
}

# ---- Alarm mới ----

# Lambda tra cứu chậm: p95 của Duration vượt ngưỡng ở 3 trong 5 phút liền (tránh báo vì một gai nhọn).
resource "aws_cloudwatch_metric_alarm" "lookup_latency_p95" {
  alarm_name          = "home-office-lookup-latency-p95"
  alarm_description   = "p95 thời gian chạy Lambda tra cứu > ${var.lookup_p95_alarm_ms} ms ở 3/5 phút (bình thường p95 khoảng 32 ms, đo 20/11)"
  namespace           = "AWS/Lambda"
  metric_name         = "Duration"
  dimensions          = { FunctionName = local.lookup_name }
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  threshold           = var.lookup_p95_alarm_ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching" # không ai gọi thì không có số liệu, coi là bình thường
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# Một lần chạy batch quá lâu: dữ liệu user phình ra hoặc code chậm đi. Báo sớm trước khi chạm timeout.
resource "aws_cloudwatch_metric_alarm" "batch_slow" {
  alarm_name          = "home-office-batch-slow"
  alarm_description   = "Có lần chạy Lambda batch > ${var.batch_slow_alarm_s} s (user nặng nhất hiện tại khoảng 72 s, đo 20/11)"
  namespace           = "AWS/Lambda"
  metric_name         = "Duration"
  dimensions          = { FunctionName = local.batch_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = var.batch_slow_alarm_s * 1000 # Duration tính bằng ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# Có việc async lỗi hẳn (đã thử lại vẫn lỗi) nằm trong DLQ: cần người xem.
resource "aws_cloudwatch_metric_alarm" "batch_dlq" {
  alarm_name          = "home-office-batch-dlq"
  alarm_description   = "Hàng đợi lỗi home-office-batch-dlq có việc: một lần gọi batch bất đồng bộ đã lỗi hẳn"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.batch_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# ---- Dashboard ----
# Mỗi widget là một ô trên lưới rộng 24 cột. "metrics" là danh sách
# [namespace, tên metric, tên dimension, giá trị, ..., {tùy chọn}]; "..." nghĩa là lặp lại phần đầu của dòng trên.
resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = "home-office"
  dashboard_body = jsonencode({
    widgets = [
      # Hàng 0: giải thích
      {
        type = "text", x = 0, y = 0, width = 24, height = 3
        properties = {
          markdown = join("\n", [
            "## Home/Office: tra cứu sync + batch async",
            "Tra cứu: API Gateway -> Lambda **${local.lookup_name}** đọc kết quả tính sẵn trên S3. Batch: Lambda **${local.batch_name}** tính home/office cho từng user (gọi sync hoặc async, lỗi hẳn vào DLQ).",
            "Ngưỡng alarm từ số đo 20/11/2026: tra cứu p95 > **${var.lookup_p95_alarm_ms} ms** (bình thường 32 ms), batch > **${var.batch_slow_alarm_s} s** (chậm nhất 72 s), DLQ ≥ 1. Phía client từ VN còn cộng thêm khoảng 250 ms đường mạng.",
          ])
        }
      },
      # Hàng 1: API Gateway
      {
        type = "metric", x = 0, y = 3, width = 8, height = 6
        properties = {
          title   = "API: số request", region = var.region, view = "timeSeries", stat = "Sum", period = 60
          metrics = [concat(["AWS/ApiGateway", "Count"], local.dash_api, [{ label = "request / phút" }])]
        }
      },
      {
        type = "metric", x = 8, y = 3, width = 8, height = 6
        properties = {
          title = "API: latency phía server (ms)", region = var.region, view = "timeSeries", period = 60
          metrics = [
            concat(["AWS/ApiGateway", "Latency"], local.dash_api, [{ stat = "p50", label = "Latency p50" }]),
            concat(["AWS/ApiGateway", "Latency"], local.dash_api, [{ stat = "p95", label = "Latency p95" }]),
            concat(["AWS/ApiGateway", "IntegrationLatency"], local.dash_api, [{ stat = "p95", label = "chờ Lambda p95" }]),
          ]
        }
      },
      {
        type = "metric", x = 16, y = 3, width = 8, height = 6
        properties = {
          title = "API: lỗi 4xx / 5xx", region = var.region, view = "timeSeries", stat = "Sum", period = 300
          metrics = [
            concat(["AWS/ApiGateway", "4xx"], local.dash_api, [{ label = "4xx (401/403/404: thường là bình thường)" }]),
            concat(["AWS/ApiGateway", "5xx"], local.dash_api, [{ label = "5xx (lỗi server)", color = "#d62728" }]),
          ]
        }
      },
      # Hàng 2: Lambda tra cứu
      {
        type = "metric", x = 0, y = 9, width = 8, height = 6
        properties = {
          title = "Tra cứu: thời gian chạy Lambda (ms)", region = var.region, view = "timeSeries", period = 60
          metrics = [
            ["AWS/Lambda", "Duration", "FunctionName", local.lookup_name, { stat = "p50", label = "p50" }],
            ["...", { stat = "p95", label = "p95" }],
            ["...", { stat = "p99", label = "p99" }],
          ]
          annotations = { horizontal = [{ value = var.lookup_p95_alarm_ms, label = "ngưỡng alarm p95", color = "#d62728" }] }
        }
      },
      {
        type = "metric", x = 8, y = 9, width = 8, height = 6
        properties = {
          title = "Tra cứu: số lần gọi, lỗi, bị từ chối", region = var.region, view = "timeSeries", stat = "Sum", period = 300
          metrics = [
            ["AWS/Lambda", "Invocations", "FunctionName", local.lookup_name, { label = "Invocations" }],
            [".", "Errors", ".", ".", { label = "Errors", color = "#d62728" }],
            [".", "Throttles", ".", ".", { label = "Throttles", color = "#ff7f0e" }],
          ]
        }
      },
      {
        type = "log", x = 16, y = 9, width = 8, height = 6
        properties = {
          title = "Tra cứu: cold start mỗi giờ (từ log REPORT)", region = var.region, view = "timeSeries"
          query = "SOURCE '/aws/lambda/${local.lookup_name}' | filter @type = \"REPORT\" | stats count(*) as request, count(@initDuration) as cold_start by bin(1h)"
        }
      },
      # Hàng 3: theo model (log EMF từ Lambda tra cứu)
      {
        type = "metric", x = 0, y = 15, width = 8, height = 6
        properties = {
          title   = "Theo model: số request (tách canary)", region = var.region, view = "timeSeries", stacked = true, period = 60
          metrics = [[{ expression = "SEARCH('${local.search_by_canary}', 'Sum', 60)", id = "e1" }]]
        }
      },
      {
        type = "metric", x = 8, y = 15, width = 8, height = 6
        properties = {
          title   = "Theo model: status (200 / 403 / 404 / 500)", region = var.region, view = "timeSeries", stacked = true, period = 300
          metrics = [[{ expression = "SEARCH('${local.search_by_status}', 'Sum', 300)", id = "e1" }]]
        }
      },
      {
        type = "metric", x = 16, y = 15, width = 8, height = 6
        properties = {
          title   = "Theo model: thời gian xử lý p95 (ms, đo trong handler)", region = var.region, view = "timeSeries", period = 60
          metrics = [[{ expression = "SEARCH('${local.search_latency}', 'p95', 60)", id = "e1" }]]
        }
      },
      {
        type = "metric", x = 0, y = 21, width = 8, height = 6
        properties = {
          title = "Theo model: % request đi vào canary", region = var.region, view = "timeSeries", period = 300
          yAxis = { left = { min = 0, max = 100 } }
          metrics = [
            [{ expression = "SUM(SEARCH('${local.search_by_canary} Canary=\"true\"', 'Sum', 300))", id = "c", visible = false }],
            [{ expression = "SUM(SEARCH('${local.search_by_canary}', 'Sum', 300))", id = "t", visible = false }],
            [{ expression = "100 * FILL(c, 0) / t", id = "p", label = "% canary" }],
          ]
        }
      },
      {
        type = "log", x = 8, y = 21, width = 16, height = 6
        properties = {
          title = "Theo model: bảng tổng (Logs Insights, theo khoảng thời gian đang chọn)", region = var.region, view = "table"
          query = "SOURCE '/aws/lambda/${local.lookup_name}' | filter event = \"lookup_request\" | stats count(*) as request, count_distinct(user_id) as so_user, avg(LatencyMs) as ms_tb by model_version, canary, status | sort request desc"
        }
      },
      # Hàng 4: Lambda batch
      {
        type = "metric", x = 0, y = 27, width = 8, height = 6
        properties = {
          title = "Batch: thời gian chạy (giây)", region = var.region, view = "timeSeries", period = 300
          metrics = [
            [{ expression = "m1/1000", label = "trung bình", id = "e1" }],
            [{ expression = "m2/1000", label = "lâu nhất", id = "e2" }],
            ["AWS/Lambda", "Duration", "FunctionName", local.batch_name, { stat = "Average", id = "m1", visible = false }],
            ["...", { stat = "Maximum", id = "m2", visible = false }],
          ]
          annotations = { horizontal = [{ value = var.batch_slow_alarm_s, label = "ngưỡng alarm", color = "#d62728" }] }
        }
      },
      {
        type = "metric", x = 8, y = 27, width = 8, height = 6
        properties = {
          title = "Batch: số lần chạy, lỗi, chạy song song", region = var.region, view = "timeSeries", period = 60
          metrics = [
            ["AWS/Lambda", "Invocations", "FunctionName", local.batch_name, { stat = "Sum", label = "Invocations / phút" }],
            [".", "Errors", ".", ".", { stat = "Sum", label = "Errors", color = "#d62728" }],
            [".", "ConcurrentExecutions", ".", ".", { stat = "Maximum", label = "chạy song song (max)" }],
          ]
        }
      },
      {
        type = "metric", x = 16, y = 27, width = 8, height = 6
        properties = {
          title = "Batch async: chờ trong hàng (ms) và DLQ", region = var.region, view = "timeSeries", period = 60
          metrics = [
            ["AWS/Lambda", "AsyncEventAge", "FunctionName", local.batch_name, { stat = "Maximum", label = "chờ trong hàng (max, ms)" }],
            [".", "AsyncEventsDropped", ".", ".", { stat = "Sum", label = "bị bỏ", yAxis = "right" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.batch_dlq.name, { stat = "Maximum", label = "việc trong DLQ", yAxis = "right", color = "#d62728" }],
          ]
        }
      },
      # Hàng 5: trạng thái mọi alarm
      {
        type = "alarm", x = 0, y = 33, width = 24, height = 3
        properties = {
          title = "Trạng thái alarm"
          alarms = [
            aws_cloudwatch_metric_alarm.lookup_errors.arn,
            aws_cloudwatch_metric_alarm.lookup_latency_p95.arn,
            aws_cloudwatch_metric_alarm.api_5xx.arn,
            aws_cloudwatch_metric_alarm.batch_errors.arn,
            aws_cloudwatch_metric_alarm.batch_slow.arn,
            aws_cloudwatch_metric_alarm.batch_dlq.arn,
            aws_cloudwatch_metric_alarm.registry_sync_errors.arn,
          ]
        }
      },
    ]
  })
}

output "dashboard_url" {
  description = "Mở dashboard CloudWatch trên trình duyệt"
  value       = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${aws_cloudwatch_dashboard.main.dashboard_name}"
}
