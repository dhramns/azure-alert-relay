"""Framework-free request handling, so it can be unit tested without the Functions host."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from relay.alert import InvalidAlert, parse_common_alert
from relay.formatters import FORMATTERS
from relay.sender import post_json

log = logging.getLogger(__name__)

WEBHOOK_SETTINGS = {"teams": "TEAMS_WEBHOOK_URL", "slack": "SLACK_WEBHOOK_URL", "discord": "DISCORD_WEBHOOK_URL"}


@dataclass
class Result:
    status: int
    body: dict


def configured_targets(env: Mapping[str, str]) -> dict[str, str]:
    return {name: env[key] for name, key in WEBHOOK_SETTINGS.items() if env.get(key, "").startswith("https://")}


def handle(raw_body: bytes, env: Mapping[str, str], send: Callable[[str, dict], int] = post_json) -> Result:
    try:
        payload = json.loads(raw_body or b"{}")
        alert = parse_common_alert(payload)
    except json.JSONDecodeError:
        return Result(400, {"error": "body must be JSON"})
    except InvalidAlert as exc:
        return Result(422, {"error": str(exc)})

    min_severity = int(env.get("MIN_SEVERITY", "4"))  # 0 = only Sev0, 4 = everything
    if alert.severity > min_severity:
        return Result(202, {"skipped": f"severity Sev{alert.severity} is below the Sev{min_severity} threshold"})
    if not alert.fired and env.get("NOTIFY_RESOLVED", "true").lower() != "true":
        return Result(202, {"skipped": "resolved notifications are disabled"})

    targets = configured_targets(env)
    if not targets:
        log.error("no webhook URLs configured")
        return Result(500, {"error": "no webhook targets configured"})

    delivered, failed = [], []
    for name, url in targets.items():
        try:
            send(url, FORMATTERS[name](alert))
            delivered.append(name)
        except Exception:  # noqa: BLE001 - one broken channel must not block the others
            log.exception("delivery to %s failed for %s", name, alert.rule)
            failed.append(name)

    status = 502 if not delivered else 202
    log.info("alert %s (%s): delivered=%s failed=%s", alert.rule, alert.condition, delivered, failed)
    return Result(status, {"rule": alert.rule, "delivered": delivered, "failed": failed})
