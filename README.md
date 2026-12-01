# Azure Alert Relay: Azure Monitor → Teams, Slack & Discord

[![ci](https://github.com/dhramns/azure-alert-relay/actions/workflows/ci.yml/badge.svg)](https://github.com/dhramns/azure-alert-relay/actions/workflows/ci.yml)
![Azure Functions](https://img.shields.io/badge/Azure%20Functions-Python%203.11-0062AD?logo=azurefunctions)

Azure Monitor alert emails are walls of JSON. This small Azure Function accepts alerts in the **common alert schema** and posts **readable, actionable chat messages** to Microsoft Teams, Slack and Discord, with one-click buttons to the resource, the runbook and the log query.

```
🔥 FIRED · alert-platform-prod-vm-cpu-high on vm-web01
Average CPU above 85% for 15 minutes
Severity  Sev2 Warning      Value      Percentage CPU = 93.42
Threshold > 85              Window     15m
[ Open resource ]  [ Runbook ]
```

## Features

- **Metric, log search and activity log alerts.** Values, thresholds, dimensions such as `Computer`, caller and operation are pulled out of the alert context.
- **Runbook buttons for free.** If the alert description contains `Runbook: https://...`, as every alert in my [monitoring-as-code](https://github.com/dhramns/azure-monitoring-as-code) repo does, it becomes a button.
- **Native formats.** Teams Adaptive Cards (Workflows webhooks), Slack Block Kit, and Discord embeds coloured by severity.
- **Noise control.** `MIN_SEVERITY` filters by severity, and `NOTIFY_RESOLVED` can mute "resolved" messages.
- **Resilient delivery.** Retries with backoff on 429/5xx, respects `Retry-After`, and one broken channel never blocks the others.
- **No secrets in config.** Webhook URLs live in **Key Vault** and are read through Key Vault references with the Function's **managed identity**.

## Architecture

![Architecture](docs/architecture.png)

<details><summary>Mermaid source</summary>

```mermaid
flowchart LR
  AM[Azure Monitor alert rules] --> AG[Action group<br/>webhook, common schema]
  AG -->|HTTPS + function key| F[Azure Function<br/>Python, consumption plan]
  KV[(Key Vault<br/>webhook URLs)] -. managed identity .-> F
  F --> T[Teams]
  F --> S[Slack]
  F --> D[Discord]
  F --> AI[App Insights]
```

</details>

## Code layout

```
function_app.py      # thin Azure Functions wrapper (HTTP trigger)
relay/
  alert.py           # parse common alert schema → Alert
  formatters.py      # Teams / Slack / Discord payloads
  sender.py          # POST with retry + backoff
  handler.py         # framework-free request handling (fully unit tested)
tests/               # 24 tests with real-shaped sample payloads
infra/main.tf        # Function App, Key Vault (RBAC), App Insights, storage
```

The Functions runtime is kept at the edge, so all the logic is plain Python. You can test it in milliseconds without the Functions host.

## Deploy

```bash
cd infra && terraform init -backend-config=backend.hcl && terraform apply
az keyvault secret set --vault-name <kv> --name teams-webhook-url --value 'https://...'
# (and/or slack-webhook-url, discord-webhook-url)
func azure functionapp publish <function-app-name>
```

Then add a **webhook** action to your action group, using `alerts_endpoint` plus `?code=<function key>`, with the common alert schema enabled. If you use the monitoring repo, set `enable_webhook = true` and pass the URL as `webhook_url`.

## Try it locally

```bash
cp local.settings.sample.json local.settings.json   # add a webhook URL
func start
./scripts/send-sample.sh                            # posts tests/samples/metric_fired.json
```
