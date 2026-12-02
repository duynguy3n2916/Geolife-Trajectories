"""Test Lambda gửi mail alarm (alert_mailer/alert_mailer_handler.py) với SES và S3 giả. Chạy: pytest tests/test_alert_mailer.py"""
import email
import email.policy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "alert_mailer"))

import alert_mailer_handler as h  # noqa: E402

ENV = {"MAIL_FROM": "a@example.com", "MAIL_TO": "a@example.com", "BUCKET": "b", "AWS_REGION": "ap-southeast-1"}


class FakeS3:
    def __init__(self):
        self.store = {}

    def get_object(self, Bucket, Key):
        if Key not in self.store:
            err = Exception("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err

        class Body:
            def __init__(s, d):
                s.d = d

            def read(s):
                return s.d

        return {"Body": Body(self.store[Key])}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.store[Key] = Body

    def delete_object(self, Bucket, Key):
        self.store.pop(Key, None)


class FakeSES:
    def __init__(self):
        self.sent = []

    def send_raw_email(self, Source, Destinations, RawMessage):
        self.sent.append(email.message_from_bytes(RawMessage["Data"], policy=email.policy.default))
        return {"MessageId": f"0100-ses-{len(self.sent)}"}


def alarm(state, old, t, reason="Threshold Crossed: 1 datapoint [3.0 (02/12/26 02:10:00)] was greater than or equal to the threshold (1.0)."):
    return {
        "AlarmName": "home-office-lookup-errors",
        "AlarmDescription": "Lambda tra cứu có lỗi trong 5 phút gần nhất",
        "AWSAccountId": "451071929893",
        "NewStateValue": state,
        "OldStateValue": old,
        "NewStateReason": reason,
        "StateChangeTime": t,
        "Region": "Asia Pacific (Singapore)",
        "Trigger": {
            "MetricName": "Errors", "Namespace": "AWS/Lambda", "Statistic": "SUM",
            "Dimensions": [{"name": "FunctionName", "value": "home-office-lookup"}],
            "Period": 300, "EvaluationPeriods": 1, "ComparisonOperator": "GreaterThanOrEqualToThreshold",
            "Threshold": 1.0,
        },
    }


def html_of(msg):
    return msg.get_body(preferencelist=("html",)).get_content()


def test_alarm_then_ok_is_threaded_reply():
    s3, ses = FakeS3(), FakeSES()
    r1 = h.handle_alarm(alarm("ALARM", "OK", "2026-12-02T02:10:23.456+0000"), ses, s3, ENV)
    assert r1["sent"]
    a = ses.sent[0]
    assert a["Subject"] == "🔴 ALARM · home-office-lookup-errors · 09:10 02/12"
    body = html_of(a)
    assert "<b>home-office-lookup-errors</b>" in body
    assert "<b>OK → ALARM</b>" in body
    assert "<b>09:10:23 02/12/2026</b>" in body
    assert "<b>3</b>" in body and "<b>≥ 1</b>" in body
    assert "alerts/home-office-lookup-errors.json" in s3.store

    reason_ok = "Threshold Crossed: 1 datapoint [0.0 (02/12/26 02:25:00)] was not greater than or equal to the threshold (1.0)."
    r2 = h.handle_alarm(alarm("OK", "ALARM", "2026-12-02T02:27:23.456+0000", reason_ok), ses, s3, ENV)
    assert r2["sent"]
    ok = ses.sent[1]
    assert ok["Subject"] == "Re: " + a["Subject"]
    assert ok["In-Reply-To"] == a["Message-ID"]
    assert a["Message-ID"] in ok["References"]
    assert "<0100-ses-1@ap-southeast-1.amazonses.com>" in ok["References"]
    assert "kéo dài 17 phút 0 giây" in html_of(ok)
    assert s3.store == {}  # đợt đã đóng


def test_ok_without_alarm_is_skipped():
    s3, ses = FakeS3(), FakeSES()
    r = h.handle_alarm(alarm("OK", "INSUFFICIENT_DATA", "2026-12-02T02:10:23.456+0000"), ses, s3, ENV)
    assert r == {"sent": False, "reason": "ok_without_alarm"}
    assert ses.sent == []


def test_lambda_handler_reads_sns_records(monkeypatch):
    s3, ses = FakeS3(), FakeSES()
    monkeypatch.setattr(h, "_clients", {"s3": s3, "ses": ses})
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    event = {"Records": [{"Sns": {"Message": json.dumps(alarm("ALARM", "OK", "2026-12-02T02:10:23Z"))}},
                         {"Sns": {"Message": "không phải json"}}]}
    out = h.lambda_handler(event)
    assert len(out["results"]) == 1 and len(ses.sent) == 1


def test_helpers():
    assert h.observed_values("x [0.0712 (02/12/26 02:10:00), 2.0 (02/12/26 02:11:00)] y") == ["0.0712", "2"]
    assert h.observed_values("no brackets") == []
    assert h.state_key("a b/c") == "alerts/a_b_c.json"
    assert h.fmt_num(0.05) == "0.05" and h.fmt_num(30000.0) == "30000"
