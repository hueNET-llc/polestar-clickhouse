"""State-transition event detection and Discord webhook notifications."""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Any, Mapping

import aiohttp

log = logging.getLogger(__name__)

# Supported event keys and their (title, color, default description)
EVENT_DEFINITIONS: dict[str, tuple[str, int, str]] = {
    'car_unlocked': ('Car Unlocked', 0xF39C12, 'Vehicle central lock changed to **UNLOCKED**.'),
    'car_locked': ('Car Locked', 0x2ECC71, 'Vehicle central lock changed to **LOCKED**.'),
    'car_plugged_in': ('Charger Plugged In', 0x3498DB, 'Charger cable connected.'),
    'car_charging_started': ('Charging Started', 0x3498DB, 'Vehicle started charging.'),
    'car_charging_done': ('Charging Complete', 0x2ECC71, 'Vehicle finished charging.'),
    'car_unplugged_prematurely': (
        'Unplugged Prematurely',
        0xE67E22,
        'Charger was disconnected before charging completed.',
    ),
    'car_unplugged': ('Charger Unplugged', 0x95A5A6, 'Charger cable disconnected.'),
    'car_charging_error': ('Charging Error / Fault', 0xE74C3C, 'A charging or charger fault was detected.'),
    'car_alarm_triggered': ('Vehicle Alarm Triggered', 0xE74C3C, 'One or more vehicle alarms triggered.'),
    'car_climate_started': ('Climate Control Started', 0x1ABC9C, 'Climatization / preconditioning became active.'),
    'car_climate_stopped': ('Climate Control Stopped', 0x95A5A6, 'Climatization / preconditioning stopped.'),
    'car_software_update': ('Software Update Status', 0x9B59B6, 'Vehicle OTA software status changed.'),
}

_ACTIVE_CHARGING_STATES = {'CHARGING', 'SMART_CHARGING'}
_INCOMPLETE_CHARGING_STATES = {'CHARGING', 'SMART_CHARGING', 'SCHEDULED', 'SMART_CHARGING_PAUSED'}
_ACTIVE_CLIMATE_STATES = {'ACTIVE', 'ACTIVE_WITH_PRECLEANING', 'PRECLEANING_ONLY', 'HEATER_ACTIVE'}
_ALARM_COLUMNS = (
    'exterior_doors_front_left_alarm_status',
    'exterior_doors_front_right_alarm_status',
    'exterior_doors_rear_left_alarm_status',
    'exterior_doors_rear_right_alarm_status',
    'exterior_hood_alarm_status',
    'exterior_tailgate_alarm_status',
)
_SIGNIFICANT_SOFTWARE_STATES = {
    'DOWNLOAD_READY',
    'DOWNLOAD_COMPLETED',
    'DOWNLOAD_FAILED',
    'INSTALLATION_STARTED',
    'INSTALLATION_COMPLETED',
    'INSTALLATION_FAILED',
    'INSTALLATION_FAILED_CRITICAL',
    'INSTALLATION_SCHEDULED',
}


@dataclass(frozen=True)
class CarEvent:
    """Represents a detected vehicle state transition."""

    key: str
    title: str
    color: int
    description: str
    fields: tuple[tuple[str, str, bool], ...] = ()


def parse_enabled_events(raw: str | None) -> set[str]:
    """Parse DISCORD_EVENTS env var into a set of enabled event keys."""
    if not raw or raw.strip().lower() in ('', 'all', '*'):
        return set(EVENT_DEFINITIONS)
    selected = {part.strip().lower() for part in raw.split(',') if part.strip()}
    unknown = selected - set(EVENT_DEFINITIONS)
    if unknown:
        log.warning('Ignoring unknown DISCORD_EVENTS entries: %s', ', '.join(sorted(unknown)))
    return selected & set(EVENT_DEFINITIONS)


def resolve_event_append(
    event_key: str,
    global_append: str | None,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve the append string for an event, honoring per-event env overrides.

    If ``DISCORD_EVENT_APPEND_<EVENT_KEY>`` is present in ``environ`` (even if empty),
    it overrides ``global_append``. Otherwise ``global_append`` is used.
    """
    env = os.environ if environ is None else environ
    override_key = f'DISCORD_EVENT_APPEND_{event_key.upper()}'
    if override_key in env:
        value = env[override_key].strip()
        return value or None
    if global_append is None:
        return None
    value = global_append.strip()
    return value or None


def _snapshot_fields(curr: Mapping[str, Any]) -> list[tuple[str, str, bool]]:
    fields: list[tuple[str, str, bool]] = []
    soc = curr.get('battery_charge_level')
    target = curr.get('target_soc_level')
    if soc is not None:
        soc_text = f'{soc:.0f}%' if target is None else f'{soc:.0f}% (target {target}%)'
        fields.append(('Battery', soc_text, True))
    range_km = curr.get('battery_range_km')
    range_mi = curr.get('battery_range_miles')
    if range_mi is not None or range_km is not None:
        if range_mi is not None and range_km is not None:
            fields.append(('Range', f'{range_mi} mi ({range_km} km)', True))
        elif range_mi is not None:
            fields.append(('Range', f'{range_mi} mi', True))
        else:
            fields.append(('Range', f'{range_km} km', True))
    charging = curr.get('battery_charging_status')
    if charging:
        fields.append(('Charging', str(charging), True))
    conn = curr.get('battery_charger_connection_status')
    if conn:
        fields.append(('Charger', str(conn), True))
    lock = curr.get('exterior_central_lock_status')
    if lock:
        fields.append(('Lock Status', str(lock), True))
    return fields


def _make_event(
    key: str,
    curr: Mapping[str, Any],
    description: str | None = None,
    extra_fields: list[tuple[str, str, bool]] | None = None,
) -> CarEvent:
    default_title, color, default_desc = EVENT_DEFINITIONS[key]
    car_name = curr.get('car_name') or 'Polestar'
    fields = _snapshot_fields(curr)
    if extra_fields:
        fields.extend(extra_fields)
    return CarEvent(
        key=key,
        title=f'{car_name}: {default_title}',
        color=color,
        description=description or default_desc,
        fields=tuple(fields[:25]),
    )


def detect_events(prev: Mapping[str, Any] | None, curr: Mapping[str, Any]) -> list[CarEvent]:
    """Detect vehicle state-transition events between ``prev`` and ``curr`` snapshots."""
    if prev is None:
        return []

    events: list[CarEvent] = []

    # 1. Central lock transitions
    prev_lock = prev.get('exterior_central_lock_status')
    curr_lock = curr.get('exterior_central_lock_status')
    if prev_lock != curr_lock:
        if curr_lock == 'UNLOCKED' and prev_lock == 'LOCKED':
            events.append(_make_event('car_unlocked', curr))
        elif curr_lock == 'LOCKED' and prev_lock == 'UNLOCKED':
            events.append(_make_event('car_locked', curr))

    # 2. Charger connection transitions (plugged in / unplugged / unplugged prematurely)
    prev_conn = prev.get('battery_charger_connection_status')
    curr_conn = curr.get('battery_charger_connection_status')
    prev_chg = prev.get('battery_charging_status')
    curr_chg = curr.get('battery_charging_status')

    if prev_conn != curr_conn:
        if curr_conn == 'CONNECTED' and prev_conn in ('DISCONNECTED', 'FAULT'):
            events.append(_make_event('car_plugged_in', curr))
        elif curr_conn == 'DISCONNECTED' and prev_conn == 'CONNECTED':
            soc = curr.get('battery_charge_level')
            target = curr.get('target_soc_level')
            below_target = (
                soc is not None
                and target is not None
                and float(soc) < float(target) - 1.0
                and prev_chg != 'DONE'
            )
            if prev_chg in _INCOMPLETE_CHARGING_STATES or below_target:
                events.append(
                    _make_event(
                        'car_unplugged_prematurely',
                        curr,
                        description=(
                            f'Charger was disconnected while previous charging state was **{prev_chg or "UNKNOWN"}**.'
                        ),
                    )
                )
            else:
                events.append(_make_event('car_unplugged', curr))

    # 3. Charging status transitions (started / done / error)
    prev_pwr = prev.get('battery_charger_power_status')
    curr_pwr = curr.get('battery_charger_power_status')

    if prev_chg != curr_chg:
        if curr_chg in _ACTIVE_CHARGING_STATES and prev_chg not in _ACTIVE_CHARGING_STATES:
            events.append(_make_event('car_charging_started', curr))
        elif curr_chg == 'DONE':
            events.append(_make_event('car_charging_done', curr))

    error_triggered = (
        (curr_chg == 'ERROR' and prev_chg != 'ERROR')
        or (curr_conn == 'FAULT' and prev_conn != 'FAULT')
        or (curr_pwr == 'FAULT' and prev_pwr != 'FAULT')
    )
    if error_triggered:
        events.append(
            _make_event(
                'car_charging_error',
                curr,
                description=(
                    f'Charging fault detected (charging={curr_chg}, connection={curr_conn}, power={curr_pwr}).'
                ),
            )
        )

    # 4. Alarm transitions
    prev_alarms = {col for col in _ALARM_COLUMNS if prev.get(col) == 'TRIGGERED'}
    curr_alarms = {col for col in _ALARM_COLUMNS if curr.get(col) == 'TRIGGERED'}
    newly_triggered = curr_alarms - prev_alarms
    if newly_triggered:
        sources = ', '.join(sorted(col.removeprefix('exterior_').removesuffix('_alarm_status') for col in newly_triggered))
        events.append(
            _make_event(
                'car_alarm_triggered',
                curr,
                description=f'Alarm triggered on: **{sources}**.',
            )
        )

    # 5. Climate control transitions
    prev_clim = prev.get('climate_running_status')
    curr_clim = curr.get('climate_running_status')
    if prev_clim != curr_clim:
        if curr_clim in _ACTIVE_CLIMATE_STATES and prev_clim not in _ACTIVE_CLIMATE_STATES:
            events.append(_make_event('car_climate_started', curr))
        elif curr_clim == 'IDLE' and prev_clim in _ACTIVE_CLIMATE_STATES:
            events.append(_make_event('car_climate_stopped', curr))

    # 6. OTA software state transitions
    prev_sw = prev.get('software_state')
    curr_sw = curr.get('software_state')
    if prev_sw != curr_sw and curr_sw in _SIGNIFICANT_SOFTWARE_STATES:
        new_ver = curr.get('software_new_sw_version')
        desc = f'Software state changed from **{prev_sw}** to **{curr_sw}**.'
        extra = [('Target Version', str(new_ver), True)] if new_ver else None
        events.append(_make_event('car_software_update', curr, description=desc, extra_fields=extra))

    return events


class DiscordNotifier:
    """Sends detected CarEvent notifications to a Discord webhook."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        webhook_url: str | None,
        enabled_events: set[str] | None = None,
        global_append: str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._session = session
        self._webhook_url = webhook_url.strip() if webhook_url else ''
        self._enabled_events = enabled_events if enabled_events is not None else set(EVENT_DEFINITIONS)
        self._global_append = global_append
        self._environ = os.environ if environ is None else environ

    @property
    def enabled(self) -> bool:
        return bool(self._webhook_url)

    def build_payload(self, event: CarEvent, timestamp_iso: str) -> dict[str, Any]:
        embed: dict[str, Any] = {
            'title': event.title[:256],
            'description': event.description[:4096],
            'color': event.color,
            'timestamp': timestamp_iso,
            'fields': [
                {'name': name[:256], 'value': value[:1024], 'inline': inline}
                for name, value, inline in event.fields[:25]
            ],
        }
        payload: dict[str, Any] = {
            'username': 'Polestar Monitor',
            'embeds': [embed],
        }
        append_text = resolve_event_append(event.key, self._global_append, self._environ)
        if append_text:
            payload['content'] = append_text[:2000]
        return payload

    async def notify(self, event: CarEvent, timestamp_iso: str) -> bool:
        if not self.enabled or event.key not in self._enabled_events:
            return False

        payload = self.build_payload(event, timestamp_iso)
        for attempt in range(1, 5):
            try:
                async with self._session.post(self._webhook_url, json=payload) as resp:
                    if 200 <= resp.status < 300:
                        log.info('Sent Discord notification for event %s', event.key)
                        return True
                    if resp.status == 429:
                        data = await resp.json(content_type=None)
                        retry_after = float(data.get('retry_after', 2.0)) if isinstance(data, dict) else 2.0
                        log.warning('Discord rate limited (attempt %d/4); sleeping %.2fs', attempt, retry_after)
                        await asyncio.sleep(max(retry_after, 0.5))
                        continue
                    body = await resp.text()
                    log.error('Discord webhook returned %d for %s: %s', resp.status, event.key, body[:500])
                    return False
            except Exception as exc:
                log.warning('Discord webhook request failed (attempt %d/4) for %s: %s', attempt, event.key, exc)
                if attempt < 4:
                    await asyncio.sleep(1.5 * attempt)
        return False
