# [polestar-clickhouse](https://github.com/hueNET-llc/polestar-clickhouse)
[![GitHub Workflow Status](https://img.shields.io/github/actions/workflow/status/huenet-llc/polestar-clickhouse/master.yml?branch=master)](https://github.com/hueNET-llc/polestar-clickhouse/actions/workflows/master.yml)
[![Docker Image Version (latest by date)](https://img.shields.io/docker/v/rafaelwastaken/polestar-clickhouse)](https://hub.docker.com/r/rafaelwastaken/polestar-clickhouse)

A Polestar vehicle telemetry exporter for ClickHouse with Discord webhook event notifications.

## Requirements
Python requirements are listed in `requirements.txt`. The exporter automatically creates the ClickHouse table on startup if it does not exist, or you can pre-create it using [`tables.sql`](tables.sql).

## Environment Variables
Configuration is done via environment variables. Any values with `N/A` default are required.

| Name | Description | Type | Default | Example |
| ---- | ----------- | ---- | ------- | ------- |
| `LOG_LEVEL` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) | `str` | `INFO` | `INFO` |
| `POLESTAR_USERNAME` | Polestar account email | `str` | `N/A` | `example@example.com` |
| `POLESTAR_PASSWORD` | Polestar account password | `str` | `N/A` | `hunter3` |
| `CAR_NAME` | Override vehicle name stored in ClickHouse and Discord alerts | `str` | Vehicle name | `Polestar 2` |
| `CAR_VIN` | Optional VIN to select when multiple vehicles exist on the account | `str` | First vehicle | `LPS00000000000000` |
| `FETCH_DELAY` | Polestar status poll interval in seconds (minimum `1`) | `int` | `600` | `60` |
| `CLICKHOUSE_URL` | ClickHouse HTTP/HTTPS URL | `str` | `N/A` | `http://10.0.0.1:8123` |
| `CLICKHOUSE_USERNAME` | ClickHouse login username | `str` | `N/A` | `exporter` |
| `CLICKHOUSE_PASSWORD` | ClickHouse login password | `str` | `N/A` | `hunter2` |
| `CLICKHOUSE_DATABASE` | ClickHouse database name | `str` | `N/A` | `homelab` |
| `CLICKHOUSE_TABLE` | ClickHouse table name | `str` | `polestar` | `polestar` |
| `CLICKHOUSE_QUEUE_LIMIT` | Max buffered snapshots queued during ClickHouse outages (minimum `25`) | `int` | `1000` | `1000` |
| `CLICKHOUSE_TLS_VERIFY` | Verify TLS certificates for `CLICKHOUSE_URL` (`true`/`false`) | `bool` | `true` | `true` |
| `CLICKHOUSE_STRICT_SCHEMA` | Fail insert if existing ClickHouse table schema mismatches `tables.sql` (`true`/`false`) | `bool` | `true` | `true` |
| `DISCORD_WEBHOOK_URL` | Optional Discord webhook URL for state-change event alerts | `str` | Disabled | `https://discord.com/api/webhooks/...` |
| `DISCORD_EVENTS` | Comma-separated event keys to notify on, or `all` | `str` | `all` | `car_unlocked,car_charging_done,car_charging_error` |
| `DISCORD_EVENT_APPEND` | Global text appended to Discord event `content` (supports `<@USER_ID>` / `<@&ROLE_ID>`) | `str` | None | `<@123456789012345678>` |
| `DISCORD_EVENT_APPEND_<EVENT>` | Per-event override for `DISCORD_EVENT_APPEND` (set to `""` to suppress global append) | `str` | Unset | `<@&987654321098765432> Urgent!` |

## Discord Event Notifications

When `DISCORD_WEBHOOK_URL` is set, the exporter compares each poll against the previous snapshot and sends a rich Discord embed on state transitions (initial startup never fires false alerts):

| Event Key | Trigger |
| --------- | ------- |
| `car_unlocked` | Central lock transitions from `LOCKED` to `UNLOCKED` |
| `car_locked` | Central lock transitions from `UNLOCKED` to `LOCKED` |
| `car_plugged_in` | Charger connection transitions to `CONNECTED` |
| `car_charging_started` | Charging status enters `CHARGING` or `SMART_CHARGING` |
| `car_charging_done` | Charging status transitions to `DONE` |
| `car_unplugged_prematurely` | Charger disconnects while charging/scheduled or below target SoC before `DONE` |
| `car_unplugged` | Charger disconnects after charging finished / idle |
| `car_charging_error` | Charging status becomes `ERROR`, or connection/power status becomes `FAULT` |
| `car_alarm_triggered` | Any door, hood, or tailgate alarm transitions to `TRIGGERED` |
| `car_climate_started` | Climatization transitions into an active state |
| `car_climate_stopped` | Climatization returns to `IDLE` |
| `car_software_update` | OTA software state transitions to a ready, completed, scheduled, or failed state |

### Global Append & Per-Event Overrides

- `DISCORD_EVENT_APPEND` sets the default `content` above every event embed (useful for Discord mentions like `<@USER_ID>`).
- Setting `DISCORD_EVENT_APPEND_<EVENT_KEY>` (uppercase, e.g. `DISCORD_EVENT_APPEND_CAR_CHARGING_ERROR`) overrides the global value for that specific event.
- Setting `DISCORD_EVENT_APPEND_<EVENT_KEY>=""` clears the global append for that event so it posts quietly without pinging.

## Docker

```bash
docker run -d \
  --name polestar-clickhouse \
  --restart unless-stopped \
  -e POLESTAR_USERNAME="example@example.com" \
  -e POLESTAR_PASSWORD="your-password" \
  -e FETCH_DELAY="60" \
  -e CLICKHOUSE_URL="http://clickhouse:8123" \
  -e CLICKHOUSE_USERNAME="exporter" \
  -e CLICKHOUSE_PASSWORD="your-ch-password" \
  -e CLICKHOUSE_DATABASE="homelab" \
  -e DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..." \
  -e DISCORD_EVENT_APPEND="<@123456789012345678>" \
  -e DISCORD_EVENT_APPEND_CAR_LOCKED="" \
  -e DISCORD_EVENT_APPEND_CAR_CHARGING_ERROR="<@&987654321098765432> Charging fault!" \
  rafaelwastaken/polestar-clickhouse:latest
```
