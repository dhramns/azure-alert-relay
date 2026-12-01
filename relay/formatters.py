"""Render an Alert for each chat platform's webhook format."""

from __future__ import annotations

from relay.alert import Alert

# Discord embed colours (int) and Teams Adaptive Card colour names by severity.
_DISCORD_COLOURS = {0: 0xD13438, 1: 0xE8590C, 2: 0xF2C200, 3: 0x2B88D8, 4: 0x8A8886}
_RESOLVED_COLOUR = 0x2DA44E
_TEAMS_COLOURS = {0: "Attention", 1: "Attention", 2: "Warning", 3: "Accent", 4: "Default"}


def _facts(alert: Alert) -> list[tuple[str, str]]:
    facts = [("Severity", alert.severity_label), ("Signal", alert.signal_type or "n/a")]
    if alert.service:
        facts.append(("Service", alert.service))
    facts += list(alert.details.items())
    facts.append(("Fired", alert.fired_at))
    if alert.resolved_at:
        facts.append(("Resolved", alert.resolved_at))
    return facts


def to_teams(alert: Alert) -> dict:
    """Adaptive Card for a Teams Workflows ('Post to a channel when a webhook request is received') webhook."""
    body = [
        {
            "type": "TextBlock",
            "text": alert.headline,
            "weight": "Bolder",
            "size": "Medium",
            "wrap": True,
            "color": _TEAMS_COLOURS.get(alert.severity, "Default") if alert.fired else "Good",
        },
        {"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in _facts(alert)]},
    ]
    if alert.description:
        body.insert(1, {"type": "TextBlock", "text": alert.description, "wrap": True, "isSubtle": True})

    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": title, "url": url} for title, url in alert.links.items()],
    }
    return {
        "type": "message",
        "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}],
    }


def to_slack(alert: Alert) -> dict:
    fields = [{"type": "mrkdwn", "text": f"*{k}*\n{v}"} for k, v in _facts(alert)][:10]  # Slack allows 10
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": alert.headline[:150], "emoji": True}},
    ]
    if alert.description:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": alert.description}})
    blocks.append({"type": "section", "fields": fields})
    if alert.links:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {"type": "button", "text": {"type": "plain_text", "text": title}, "url": url}
                    for title, url in alert.links.items()
                ],
            }
        )
    return {"text": alert.headline, "blocks": blocks}


def to_discord(alert: Alert) -> dict:
    colour = _DISCORD_COLOURS.get(alert.severity, 0x8A8886) if alert.fired else _RESOLVED_COLOUR
    link_text = " · ".join(f"[{title}]({url})" for title, url in alert.links.items())
    description = "\n\n".join(part for part in (alert.description, link_text) if part)
    embed = {
        "title": alert.headline[:256],
        "description": description[:4096],
        "color": colour,
        "fields": [{"name": k, "value": v[:1024] or "-", "inline": True} for k, v in _facts(alert)][:25],
        "footer": {"text": "Azure Monitor"},
    }
    if alert.fired_at:
        embed["timestamp"] = alert.resolved_at or alert.fired_at
    if "Open resource" in alert.links:
        embed["url"] = alert.links["Open resource"]
    return {"username": "Azure Monitor", "embeds": [embed]}


FORMATTERS = {"teams": to_teams, "slack": to_slack, "discord": to_discord}
