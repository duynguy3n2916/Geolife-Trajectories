# Ngưỡng CP3 lấy từ p95 bootstrap trên 115 user validation (notebook 16).
locals {
  drift_namespace = "HomeOffice/Drift"
  drift_model     = "dbscan-v2"
  drift_period    = 60
  drift_alarms = {
    PsiNightShare = {
      name      = "night-share"
      title     = "Drift: tỷ lệ điểm GPS ban đêm"
      threshold = 0.02
      x         = 0
    }
    PsiPointsPerDay = {
      name      = "points-per-day"
      title     = "Drift: số điểm GPS mỗi ngày"
      threshold = 0.05
      x         = 8
    }
    FilteredDiffPts = {
      name      = "filtered-diff"
      title     = "Drift: chênh % điểm bị lọc (điểm %)"
      threshold = 1.0
      x         = 16
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "drift" {
  for_each = local.drift_alarms

  alarm_name          = "home-office-drift-${each.value.name}"
  alarm_description   = "${local.drift_model}: ${each.key} > ${each.value.threshold} (mốc validation CP3)"
  namespace           = local.drift_namespace
  metric_name         = each.key
  dimensions          = { ModelVersion = local.drift_model }
  statistic           = "Maximum"
  period              = local.drift_period
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "ignore" # Metric chỉ được gửi khi có kết quả kiểm tra drift.
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
