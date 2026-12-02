"""Lambda gửi mail báo alarm dạng HTML (chữ đậm chỗ quan trọng), mail OK trả lời (reply) vào mail ALARM của cùng đợt.

Chuỗi sự kiện:
    alarm CloudWatch đổi trạng thái (sang ALARM hoặc về OK)
      -> SNS topic home-office-alerts (alarm_actions / ok_actions)
      -> Lambda này (deploy/terraform/alerts.tf)
      -> SES SendRawEmail -> hộp thư MAIL_TO

Cách nối mail OK vào mail ALARM (một "đợt" = từ lúc alarm kêu tới lúc hết kêu):
    1. Có ALARM: gửi mail tiêu đề "🔴 ALARM · <tên alarm> · <giờ VN>", Message-ID do Lambda tự đặt.
       Ghi s3://BUCKET/alerts/<tên alarm>.json: tiêu đề, Message-ID, Message-ID SES trả về, giờ kêu.
    2. Về OK: đọc file đó, gửi mail tiêu đề "Re: <tiêu đề ALARM>" kèm In-Reply-To / References trỏ tới mail ALARM
       -> Gmail, Outlook gom vào cùng một cuộc hội thoại. Gửi xong thì xoá file (đợt đã kết thúc).
    3. Về OK mà không có file (ví dụ alarm vừa tạo đi từ INSUFFICIENT_DATA sang OK): không gửi, chỉ ghi log.
    4. ALARM lần nữa khi file cũ vẫn còn (đợt trước chưa có OK): mở đợt mới, ghi đè file.
    SES có thể thay Message-ID bằng mã của nó, nên References ghi cả mã tự đặt lẫn mã SES (hai dạng tên miền).

Biến môi trường: MAIL_FROM, MAIL_TO (bắt buộc), BUCKET (bắt buộc), STATE_PREFIX (mặc định "alerts/").
"""
from __future__ import annotations

import html
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from urllib.parse import quote

VN = timezone(timedelta(hours=7), "UTC+7")

OPERATORS = {
    "GreaterThanOrEqualToThreshold": "≥",
    "GreaterThanThreshold": ">",
    "LessThanThreshold": "<",
    "LessThanOrEqualToThreshold": "≤",
    "LessThanLowerOrGreaterThanUpperThreshold": "ngoài dải",
    "LessThanLowerThreshold": "< cận dưới",
    "GreaterThanUpperThreshold": "> cận trên",
}

STYLE = {
    "ALARM": {"emoji": "🔴", "color": "#b42318", "bg": "#fef3f2", "label": "ALARM: đang kêu"},
    "OK": {"emoji": "🟢", "color": "#067647", "bg": "#ecfdf3", "label": "OK: đã hết kêu"},
    "INSUFFICIENT_DATA": {"emoji": "⚪", "color": "#475467", "bg": "#f2f4f7", "label": "Thiếu dữ liệu"},
}

_clients: dict = {}


def _client(name: str):
    if name not in _clients:
        import boto3  # có sẵn trong runtime Lambda; import muộn để test chạy không cần boto3

        _clients[name] = boto3.client(name)
    return _clients[name]


# ---------------------------------------------------------------- đọc thông báo alarm

def parse_time(s: str | None) -> datetime:
    """'2026-12-02T02:10:23.456+0000' -> datetime có múi giờ. Thiếu thì lấy giờ hiện tại."""
    if not s:
        return datetime.now(timezone.utc)
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s.strip())
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


def vn(dt: datetime, with_date: bool = True) -> str:
    d = dt.astimezone(VN)
    return d.strftime("%H:%M:%S %d/%m/%Y") if with_date else d.strftime("%H:%M %d/%m")


def fmt_num(x) -> str:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    if f == int(f) and abs(f) < 1e12:
        return str(int(f))
    return f"{f:.4g}"


def observed_values(reason: str) -> list[str]:
    """Lấy các giá trị đo trong NewStateReason, ví dụ '... 1 datapoint [3.0 (02/12/26 02:10:00)] was ...' -> ['3']."""
    m = re.search(r"\[([^\]]*)\]", reason or "")
    if not m:
        return []
    return [fmt_num(v) for v in re.findall(r"(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)\s*\(", m.group(1))]


def describe_metric(trigger: dict) -> str:
    if not trigger:
        return ""
    if trigger.get("MetricName"):
        dims = ", ".join(f"{d.get('name') or d.get('Name')}={d.get('value') or d.get('Value')}"
                         for d in trigger.get("Dimensions") or [])
        stat = trigger.get("Statistic") or trigger.get("ExtendedStatistic") or ""
        name = f"{trigger.get('Namespace', '')}/{trigger['MetricName']}"
        return f"{name} ({dims})" + (f", {stat.lower()}" if stat else "")
    return "biểu thức nhiều số đo"


def period_text(trigger: dict) -> str:
    p = trigger.get("Period")
    n = trigger.get("EvaluationPeriods")
    if not p:
        return ""
    unit = f"{int(p) // 60} phút" if int(p) % 60 == 0 else f"{p} giây"
    m = trigger.get("DatapointsToAlarm") or n
    return f"mỗi {unit}, kêu khi {m}/{n} lần vượt" if n and n > 1 else f"mỗi {unit}"


def duration_text(start: datetime, end: datetime) -> str:
    secs = max(0, int((end - start).total_seconds()))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} giờ {m} phút"
    if m:
        return f"{m} phút {s} giây"
    return f"{s} giây"


def console_url(region: str, alarm_name: str) -> str:
    return (f"https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}"
            f"#alarmsV2:alarm/{quote(alarm_name, safe='')}")


# ---------------------------------------------------------------- dựng nội dung mail

def build_rows(alarm: dict, state_time: datetime, episode: dict | None) -> list[tuple[str, str, bool]]:
    """Các dòng (nhãn, giá trị, in đậm giá trị?) hiện trong bảng của mail."""
    trigger = alarm.get("Trigger") or {}
    new, old = alarm.get("NewStateValue", ""), alarm.get("OldStateValue", "")
    op = OPERATORS.get(trigger.get("ComparisonOperator", ""), trigger.get("ComparisonOperator", ""))
    thr = trigger.get("Threshold")
    values = observed_values(alarm.get("NewStateReason", ""))

    rows = [
        ("Alarm", alarm.get("AlarmName", "?"), True),
        ("Trạng thái", f"{old} → {new}", True),
        ("Lúc (giờ VN)", vn(state_time), True),
    ]
    if new == "OK" and episode and episode.get("alarm_time"):
        start = parse_time(episode["alarm_time"])
        rows.append(("Kêu từ", f"{vn(start)} (kéo dài {duration_text(start, state_time)})", True))
    if values:
        rows.append(("Giá trị đo", ", ".join(values), True))
    if thr is not None:
        rows.append(("Ngưỡng", f"{op} {fmt_num(thr)}".strip(), True))
    if alarm.get("AlarmDescription"):
        rows.append(("Ý nghĩa", alarm["AlarmDescription"], False))
    metric = describe_metric(trigger)
    if metric:
        rows.append(("Số đo", metric, False))
    pt = period_text(trigger)
    if pt:
        rows.append(("Chu kỳ", pt, False))
    rows.append(("Lý do (AWS)", alarm.get("NewStateReason", ""), False))
    return rows


def render_html(alarm: dict, rows, url: str) -> str:
    new = alarm.get("NewStateValue", "")
    st = STYLE.get(new, STYLE["INSUFFICIENT_DATA"])
    headline = {
        "ALARM": "Alarm <b>đang kêu</b>, cần xem ngay.",
        "OK": "Alarm <b>đã hết kêu</b>, hệ thống trở lại bình thường.",
    }.get(new, f"Alarm chuyển sang <b>{html.escape(new)}</b>.")
    trs = "".join(
        f'<tr><td style="padding:6px 12px 6px 0;color:#667085;white-space:nowrap;vertical-align:top">'
        f"{html.escape(k)}</td>"
        f'<td style="padding:6px 0;color:#101828">{"<b>" if bold else ""}{html.escape(str(v))}'
        f'{"</b>" if bold else ""}</td></tr>'
        for k, v, bold in rows
    )
    return f"""<!doctype html>
<html><body style="margin:0;padding:16px;background:#f9fafb;font-family:Segoe UI,Roboto,Arial,sans-serif;font-size:14px">
<div style="max-width:640px;margin:0 auto;background:#fff;border:1px solid #eaecf0;border-radius:8px;overflow:hidden">
  <div style="background:{st['bg']};border-left:6px solid {st['color']};padding:14px 18px">
    <div style="font-size:18px;font-weight:700;color:{st['color']}">{st['emoji']} {html.escape(st['label'])}</div>
    <div style="margin-top:4px;color:#344054">{headline}</div>
  </div>
  <div style="padding:14px 18px">
    <table style="border-collapse:collapse;width:100%">{trs}</table>
    <p style="margin:16px 0 4px"><a href="{html.escape(url)}" style="color:#1570ef;font-weight:600">Mở alarm trên CloudWatch</a></p>
  </div>
  <div style="padding:10px 18px;border-top:1px solid #eaecf0;color:#98a2b3;font-size:12px">
    Home/Office · tài khoản {html.escape(str(alarm.get('AWSAccountId', '')))} · {html.escape(str(alarm.get('Region', '')))}
  </div>
</div></body></html>"""


def render_text(alarm: dict, rows, url: str) -> str:
    st = STYLE.get(alarm.get("NewStateValue", ""), STYLE["INSUFFICIENT_DATA"])
    lines = [f"{st['emoji']} {st['label']}", ""]
    lines += [f"{k}: {'**' + str(v) + '**' if bold else v}" for k, v, bold in rows]
    lines += ["", f"Mở alarm: {url}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- trạng thái đợt alarm (S3)

def state_key(alarm_name: str) -> str:
    prefix = os.environ.get("STATE_PREFIX", "alerts/")
    return prefix + re.sub(r"[^A-Za-z0-9._-]", "_", alarm_name) + ".json"


def load_episode(s3, bucket: str, key: str) -> dict | None:
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
    except Exception as e:  # NoSuchKey hoặc chưa có quyền đọc: coi như không có đợt nào đang mở
        code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
        if code not in ("NoSuchKey", "404", "AccessDenied"):
            print(json.dumps({"event": "state_read_error", "key": key, "error": str(e)}))
        return None
    return json.loads(obj["Body"].read())


def ses_refs(ses_id: str | None, region: str) -> list[str]:
    if not ses_id:
        return []
    return [f"<{ses_id}@{region}.amazonses.com>", f"<{ses_id}@email.amazonses.com>"]


# ---------------------------------------------------------------- xử lý một thông báo

def handle_alarm(alarm: dict, ses=None, s3=None, env=None) -> dict:
    env = env or os.environ
    ses = ses or _client("ses")
    s3 = s3 or _client("s3")
    mail_from, mail_to, bucket = env["MAIL_FROM"], env["MAIL_TO"], env["BUCKET"]
    name = alarm.get("AlarmName", "?")
    new = alarm.get("NewStateValue", "")
    region = env.get("AWS_REGION", "ap-southeast-1")
    state_time = parse_time(alarm.get("StateChangeTime"))
    key = state_key(name)
    url = console_url(region, name)

    episode = None
    msg = EmailMessage()
    if new == "ALARM":
        subject = f"{STYLE['ALARM']['emoji']} ALARM · {name} · {vn(state_time, with_date=False)}"
        my_id = f"<alarm.{uuid.uuid4().hex}@home-office.alerts>"
    elif new == "OK":
        episode = load_episode(s3, bucket, key)
        if not episode:
            print(json.dumps({"event": "ok_without_alarm", "alarm": name, "action": "skip"}))
            return {"sent": False, "reason": "ok_without_alarm"}
        subject = "Re: " + episode["subject"]
        my_id = f"<ok.{uuid.uuid4().hex}@home-office.alerts>"
        refs = [episode["message_id"]] + ses_refs(episode.get("ses_message_id"), region)
        msg["In-Reply-To"] = episode["message_id"]
        msg["References"] = " ".join(refs)
    else:
        subject = f"{STYLE.get(new, STYLE['INSUFFICIENT_DATA'])['emoji']} {new} · {name}"
        my_id = f"<state.{uuid.uuid4().hex}@home-office.alerts>"

    rows = build_rows(alarm, state_time, episode)
    msg["Subject"] = subject
    msg["From"] = formataddr(("Home/Office Alarm", mail_from))
    msg["To"] = mail_to
    msg["Date"] = format_datetime(datetime.now(timezone.utc))
    msg["Message-ID"] = my_id
    msg.set_content(render_text(alarm, rows, url))
    msg.add_alternative(render_html(alarm, rows, url), subtype="html")

    resp = ses.send_raw_email(Source=mail_from, Destinations=[mail_to], RawMessage={"Data": msg.as_bytes()})
    ses_id = resp.get("MessageId")

    if new == "ALARM":
        s3.put_object(
            Bucket=bucket, Key=key, ContentType="application/json",
            Body=json.dumps({"alarm": name, "subject": subject, "message_id": my_id,
                             "ses_message_id": ses_id, "alarm_time": alarm.get("StateChangeTime")},
                            ensure_ascii=False).encode(),
        )
    elif new == "OK":
        s3.delete_object(Bucket=bucket, Key=key)

    print(json.dumps({"event": "mail_sent", "alarm": name, "state": new, "subject": subject,
                      "ses_message_id": ses_id}, ensure_ascii=False))
    return {"sent": True, "subject": subject, "ses_message_id": ses_id}


def lambda_handler(event, context=None):
    results = []
    for record in event.get("Records", []):
        raw = record.get("Sns", {}).get("Message", "")
        try:
            alarm = json.loads(raw)
        except json.JSONDecodeError:
            print(json.dumps({"event": "not_alarm_json", "message": raw[:500]}, ensure_ascii=False))
            continue
        if "AlarmName" not in alarm:
            print(json.dumps({"event": "not_alarm", "keys": sorted(alarm)[:20]}))
            continue
        results.append(handle_alarm(alarm))
    return {"results": results}
