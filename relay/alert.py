"""Parse the Azure Monitor common alert schema into one tidy object."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SCHEMA_ID = "azureMonitorCommonAlertSchema"
_RUNBOOK_RE = re.compile(r"Runbook:\s*(https?://\S+)", re.IGNORECASE)
_SEV_RE = re.compile(r"^Sev([0-4])$", re.IGNORECASE)

SEVERITY_LABELS = {0: "Critical", 1: "Error", 2: "Warning", 3: "Informational", 4: "Verbose"}


class InvalidAlert(ValueError):
    """Payload isn't a common-schema alert we can understand."""


@dataclass
class Alert:
    rule: str
    severity: int
    condition: str  # Fired | Resolved
    signal_type: str
    service: str
    description: str
    targets: list[str]
    target_names: list[str]
    fired_at: str
    resolved_at: str | None
    alert_id: str
    details: dict[str, str] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)

    @property
    def fired(self) -> bool:
        return self.condition.lower() == "fired"

    @property
    def severity_label(self) -> str:
        return f"Sev{self.severity} {SEVERITY_LABELS.get(self.severity, '')}".strip()

    @property
    def headline(self) -> str:
        state = "🔥 FIRED" if self.fired else "✅ RESOLVED"
        where = f" on {', '.join(self.target_names)}" if self.target_names else ""
        return f"{state} · {self.rule}{where}"


def _fmt_number(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:g}" if abs(number) < 1e6 else f"{number:,.0f}"


def _extract_details(signal_type: str, context: dict) -> dict[str, str]:
    details: dict[str, str] = {}
    condition = context.get("condition") or {}
    criteria = (condition.get("allOf") or [{}])[0] if isinstance(condition, dict) else {}

    if signal_type in ("Metric", "Log") and criteria:
        name = criteria.get("metricName") or ("Search results" if signal_type == "Log" else "Metric")
        operator = {"GreaterThan": ">", "LessThan": "<", "GreaterThanOrEqual": ">=", "LessThanOrEqual": "<="}.get(
            criteria.get("operator", ""), criteria.get("operator", "")
        )
        if "metricValue" in criteria:
            details["Value"] = f"{name} = {_fmt_number(criteria['metricValue'])}"
        if "threshold" in criteria:
            details["Threshold"] = f"{operator} {_fmt_number(criteria['threshold'])}".strip()
        for dim in criteria.get("dimensions") or []:
            if dim.get("name") and dim.get("value"):
                details[dim["name"]] = str(dim["value"])
        if condition.get("windowSize"):
            details["Window"] = condition["windowSize"].replace("PT", "").lower()

    if signal_type == "Activity Log":
        for key, label in (("caller", "Caller"), ("operationName", "Operation"), ("status", "Status")):
            if context.get(key):
                details[label] = str(context[key])
        props = context.get("properties") or {}
        if isinstance(props, dict):
            for key, label in (("title", "Title"), ("incidentType", "Type"), ("region", "Region")):
                if props.get(key):
                    details[label] = str(props[key])
    return details


def parse_common_alert(payload: Any) -> Alert:
    if not isinstance(payload, dict) or payload.get("schemaId") != SCHEMA_ID:
        raise InvalidAlert("expected the Azure Monitor common alert schema (enable it on the action group)")
    try:
        essentials = payload["data"]["essentials"]
        context = payload["data"].get("alertContext") or {}
    except (KeyError, TypeError) as exc:
        raise InvalidAlert("payload is missing data.essentials") from exc

    sev = _SEV_RE.match(str(essentials.get("severity", "")))
    if not sev:
        raise InvalidAlert(f"unrecognised severity {essentials.get('severity')!r}")

    signal_type = essentials.get("signalType", "")
    description = essentials.get("description") or ""
    targets = essentials.get("alertTargetIDs") or []

    links: dict[str, str] = {}
    if targets:
        links["Open resource"] = f"https://portal.azure.com/#@/resource{targets[0]}"
    runbook = _RUNBOOK_RE.search(description)
    if runbook:
        links["Runbook"] = runbook.group(1).rstrip(".,)")
    condition = context.get("condition") if isinstance(context, dict) else None
    if isinstance(condition, dict):
        first = (condition.get("allOf") or [{}])[0]
        if isinstance(first, dict):
            search_link = first.get("linkToFilteredSearchResultsUI") or first.get("linkToSearchResultsUI")
            if search_link:
                links["Log results"] = search_link

    return Alert(
        rule=essentials.get("alertRule", "unknown rule"),
        severity=int(sev.group(1)),
        condition=essentials.get("monitorCondition", "Fired"),
        signal_type=signal_type,
        service=essentials.get("monitoringService", ""),
        description=_RUNBOOK_RE.sub("", description).strip().rstrip("."),
        targets=targets,
        target_names=essentials.get("configurationItems") or [],
        fired_at=essentials.get("firedDateTime", ""),
        resolved_at=essentials.get("resolvedDateTime"),
        alert_id=essentials.get("alertId", ""),
        details=_extract_details(signal_type, context if isinstance(context, dict) else {}),
        links=links,
    )
