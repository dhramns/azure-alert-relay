from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from relay.alert import InvalidAlert, parse_common_alert
from relay.formatters import to_discord, to_slack, to_teams
from relay.handler import handle
from relay.sender import post_json

SAMPLES = Path(__file__).parent / "samples"


def sample(name: str) -> dict:
    return json.loads((SAMPLES / f"{name}.json").read_text())


# ---------------------------------------------------------------- parsing


def test_metric_alert_is_parsed():
    alert = parse_common_alert(sample("metric_fired"))

    assert alert.rule == "alert-platform-prod-vm-cpu-high"
    assert alert.severity == 2 and alert.severity_label == "Sev2 Warning"
    assert alert.fired
    assert alert.headline == "🔥 FIRED · alert-platform-prod-vm-cpu-high on vm-web01"
    assert alert.details["Value"] == "Percentage CPU = 93.42"
    assert alert.details["Threshold"] == "> 85"
    assert alert.details["Window"] == "15m"


def test_runbook_link_is_lifted_out_of_the_description():
    alert = parse_common_alert(sample("metric_fired"))

    assert alert.links["Runbook"].endswith("/runbooks/vm-cpu-high.md")
    assert "Runbook" not in alert.description
    assert alert.description == "Average CPU above 85% for 15 minutes"


def test_resource_link_points_at_the_portal():
    alert = parse_common_alert(sample("metric_fired"))

    assert alert.links["Open resource"].startswith("https://portal.azure.com/#@/resource/subscriptions/")


def test_log_alert_dimensions_and_resolution():
    alert = parse_common_alert(sample("log_resolved"))

    assert not alert.fired
    assert alert.headline.startswith("✅ RESOLVED")
    assert alert.details["Computer"] == "vm-sql01"
    assert alert.resolved_at == "2026-11-30T02:35:00.000Z"
    assert "Log results" in alert.links


def test_activity_log_alert_shows_who_did_what():
    alert = parse_common_alert(sample("activity_log_fired"))

    assert alert.details["Caller"] == "someone@example.com"
    assert alert.details["Operation"] == "Microsoft.Authorization/roleAssignments/write"


@pytest.mark.parametrize(
    "payload",
    [None, [], {"schemaId": "somethingElse"}, {"schemaId": "azureMonitorCommonAlertSchema"}],
)
def test_invalid_payloads_are_rejected(payload):
    with pytest.raises(InvalidAlert):
        parse_common_alert(payload)


def test_bad_severity_is_rejected():
    payload = sample("metric_fired")
    payload["data"]["essentials"]["severity"] = "Sev9"

    with pytest.raises(InvalidAlert):
        parse_common_alert(payload)


# ---------------------------------------------------------------- formatting


def test_teams_adaptive_card():
    message = to_teams(parse_common_alert(sample("metric_fired")))

    card = message["attachments"][0]["content"]
    assert message["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert card["type"] == "AdaptiveCard"
    assert card["body"][0]["color"] == "Warning"
    facts = {f["title"]: f["value"] for f in card["body"][-1]["facts"]}
    assert facts["Severity"] == "Sev2 Warning"
    assert {a["title"] for a in card["actions"]} == {"Open resource", "Runbook"}


def test_teams_resolved_is_green():
    card = to_teams(parse_common_alert(sample("log_resolved")))["attachments"][0]["content"]

    assert card["body"][0]["color"] == "Good"


def test_slack_blocks_have_buttons_and_at_most_ten_fields():
    message = to_slack(parse_common_alert(sample("log_resolved")))

    kinds = [b["type"] for b in message["blocks"]]
    assert kinds[0] == "header" and "actions" in kinds
    fields = next(b for b in message["blocks"] if b["type"] == "section" and "fields" in b)["fields"]
    assert len(fields) <= 10


def test_discord_embed_colour_and_links():
    fired = to_discord(parse_common_alert(sample("metric_fired")))["embeds"][0]
    resolved = to_discord(parse_common_alert(sample("log_resolved")))["embeds"][0]

    assert fired["color"] == 0xF2C200
    assert resolved["color"] == 0x2DA44E
    assert "[Runbook](" in fired["description"]
    assert fired["url"].startswith("https://portal.azure.com")


# ---------------------------------------------------------------- handler


ENV = {
    "TEAMS_WEBHOOK_URL": "https://teams.example/webhook",
    "DISCORD_WEBHOOK_URL": "https://discord.example/webhook",
    "SLACK_WEBHOOK_URL": "",
}


def body(name: str) -> bytes:
    return (SAMPLES / f"{name}.json").read_bytes()


def test_handler_fans_out_to_configured_channels():
    sent = []

    result = handle(body("metric_fired"), ENV, send=lambda url, payload: sent.append(url) or 204)

    assert result.status == 202
    assert sorted(result.body["delivered"]) == ["discord", "teams"]
    assert sorted(sent) == ["https://discord.example/webhook", "https://teams.example/webhook"]


def test_one_failing_channel_does_not_block_others():
    def send(url, _payload):
        if "teams" in url:
            raise RuntimeError("teams is down")
        return 204

    result = handle(body("metric_fired"), ENV, send=send)

    assert result.status == 202
    assert result.body == {"rule": "alert-platform-prod-vm-cpu-high", "delivered": ["discord"], "failed": ["teams"]}


def test_all_channels_failing_is_502():
    result = handle(body("metric_fired"), ENV, send=lambda *_: (_ for _ in ()).throw(RuntimeError("down")))

    assert result.status == 502


def test_severity_filter():
    result = handle(body("activity_log_fired"), {**ENV, "MIN_SEVERITY": "2"}, send=lambda *_: 204)

    assert result.status == 202
    assert "skipped" in result.body


def test_resolved_can_be_muted():
    result = handle(body("log_resolved"), {**ENV, "NOTIFY_RESOLVED": "false"}, send=lambda *_: 204)

    assert "skipped" in result.body


@pytest.mark.parametrize(("raw", "status"), [(b"not json", 400), (b'{"hello": "world"}', 422)])
def test_bad_requests(raw, status):
    assert handle(raw, ENV, send=lambda *_: 204).status == status


def test_no_targets_configured_is_500():
    assert handle(body("metric_fired"), {}, send=lambda *_: 204).status == 500


# ---------------------------------------------------------------- sender


class FakeResponse(io.BytesIO):
    status = 204

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    return urllib.error.HTTPError("https://x", code, "err", headers, None)


def test_sender_retries_throttling_then_succeeds():
    calls, sleeps = [], []
    outcomes = [http_error(429, "2"), http_error(503), FakeResponse()]

    def opener(request, timeout):
        calls.append(json.loads(request.data))
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    status = post_json("https://x", {"a": 1}, opener=opener, sleep=sleeps.append)

    assert status == 204
    assert len(calls) == 3
    assert sleeps == [2.0, 2]


def test_sender_does_not_retry_client_errors():
    def opener(request, timeout):
        raise http_error(400)

    with pytest.raises(urllib.error.HTTPError):
        post_json("https://x", {}, opener=opener, sleep=lambda _: None)
