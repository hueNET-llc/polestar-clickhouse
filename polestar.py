"""Polestar vehicle telemetry exporter for ClickHouse with Discord event notifications."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import aiochclient  # type: ignore[import-not-found]
import aiohttp  # type: ignore[import-not-found]
from polestar_api import PolestarApi  # type: ignore[import-not-found]

from events import DiscordNotifier, detect_events, parse_enabled_events
from schema import INSERT_COLUMNS, ensure_table_and_validate

try:
    import colorlog  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    colorlog = None


def setup_logging(level_name: str) -> logging.Logger:
    """Configure root/module logging with optional colorlog formatting."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)

    handler = logging.StreamHandler(stream=sys.stdout)
    if colorlog is not None:
        handler.setFormatter(
            colorlog.ColoredFormatter(
                '%(log_color)s%(asctime)s [%(levelname)s] %(name)s: %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S',
            )
        )
    else:
        handler.setFormatter(
            logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        )
    root.addHandler(handler)
    return logging.getLogger('polestar_clickhouse')


log = logging.getLogger('polestar_clickhouse')


def _require_env(name: str) -> str:
    val = os.getenv(name, '').strip()
    if not val:
        raise ValueError(f'Missing required environment variable: {name}')
    return val


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


@dataclass(frozen=True)
class Config:
    """Runtime configuration loaded from environment variables."""

    log_level: str
    polestar_username: str
    polestar_password: str
    car_name: str | None
    car_vin: str | None
    fetch_delay: int
    clickhouse_url: str
    clickhouse_username: str
    clickhouse_password: str
    clickhouse_database: str
    clickhouse_table: str
    clickhouse_queue_limit: int
    clickhouse_tls_verify: bool
    clickhouse_strict_schema: bool
    discord_webhook_url: str | None
    discord_events: set[str]
    discord_event_append: str | None

    @classmethod
    def from_env(cls) -> Config:
        fetch_delay = max(1, int(os.getenv('FETCH_DELAY', '600')))
        queue_limit = max(25, int(os.getenv('CLICKHOUSE_QUEUE_LIMIT', '1000')))
        return cls(
            log_level=os.getenv('LOG_LEVEL', 'INFO').strip() or 'INFO',
            polestar_username=_require_env('POLESTAR_USERNAME'),
            polestar_password=_require_env('POLESTAR_PASSWORD'),
            car_name=os.getenv('CAR_NAME', '').strip() or None,
            car_vin=os.getenv('CAR_VIN', '').strip().upper() or None,
            fetch_delay=fetch_delay,
            clickhouse_url=_require_env('CLICKHOUSE_URL'),
            clickhouse_username=_require_env('CLICKHOUSE_USERNAME'),
            clickhouse_password=_require_env('CLICKHOUSE_PASSWORD'),
            clickhouse_database=_require_env('CLICKHOUSE_DATABASE'),
            clickhouse_table=os.getenv('CLICKHOUSE_TABLE', 'polestar').strip() or 'polestar',
            clickhouse_queue_limit=queue_limit,
            clickhouse_tls_verify=_parse_bool(os.getenv('CLICKHOUSE_TLS_VERIFY'), True),
            clickhouse_strict_schema=_parse_bool(os.getenv('CLICKHOUSE_STRICT_SCHEMA'), True),
            discord_webhook_url=os.getenv('DISCORD_WEBHOOK_URL', '').strip() or None,
            discord_events=parse_enabled_events(os.getenv('DISCORD_EVENTS')),
            discord_event_append=os.getenv('DISCORD_EVENT_APPEND'),
        )


def enum_name(value: Any) -> Any:
    if value is None:
        return None
    return getattr(value, 'name', value)


def as_float(value: Any) -> float | None:
    return None if value is None else float(value)


def as_int(value: Any) -> int | None:
    return None if value is None else int(value)


def timestamp_to_clickhouse(value: Any) -> str | None:
    if value is None:
        return None

    if hasattr(value, 'seconds'):
        seconds = getattr(value, 'seconds', 0)
        nanos = getattr(value, 'nanos', 0)
        value = datetime.fromtimestamp(seconds + nanos / 1_000_000_000, tz=timezone.utc)
    elif isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value, tz=timezone.utc)

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)

    return value.strftime('%Y-%m-%d %H:%M:%S.%f')


def epoch_millis_to_clickhouse(value: Any) -> str | None:
    if value is None:
        return None
    return timestamp_to_clickhouse(float(value) / 1000.0)


def response_status_name(response_status: Any) -> Any:
    if response_status is None:
        return None
    return enum_name(getattr(response_status, 'status', None))


def schedule_info_string(schedule_info: Any) -> str | None:
    if schedule_info is None:
        return None
    return timestamp_to_clickhouse(getattr(schedule_info, 'scheduled_at', None))


def nested_attr(value: Any, *attrs: str) -> Any:
    current = value
    for attr in attrs:
        if current is None:
            return None
        current = getattr(current, attr, None)
    return current


def build_row_dict(
    car: Any,
    battery: Any,
    exterior: Any,
    location: Any,
    climate: Any,
    odometer: Any,
    target_soc: Any,
    amp_limit: Any,
    health: Any,
    availability: Any,
    weather: Any,
    software_info: Any,
    car_name_override: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Normalize Polestar API models into a flat ClickHouse/event snapshot dict."""
    coordinate = getattr(location, 'coordinate', None) if location is not None else None
    description = getattr(software_info, 'description', None) if software_info is not None else None
    car_model = getattr(car, 'model_name', None) if car is not None else None
    car_year = getattr(car, 'model_year', None) if car is not None else None
    car_name = car_name_override or (getattr(car, 'name', None) if car is not None else None) or car_model or 'Polestar'
    now_dt = now_utc or datetime.now(tz=timezone.utc)

    return {
        'car_name': car_name,
        'car_model': car_model,
        'car_year': as_int(car_year),
        'timestamp': timestamp_to_clickhouse(now_dt),
        'battery_charge_level': as_float(getattr(battery, 'charge_level', None)),
        'battery_timestamp': timestamp_to_clickhouse(getattr(battery, 'timestamp', None)),
        'battery_avg_consumption': as_float(getattr(battery, 'avg_consumption', None)),
        'battery_range_km': as_int(getattr(battery, 'range_km', None)),
        'battery_time_to_full': as_int(getattr(battery, 'time_to_full', None)),
        'battery_charger_connection_status': enum_name(getattr(battery, 'charger_connection_status', None)),
        'battery_charging_status': enum_name(getattr(battery, 'charging_status', None)),
        'battery_range_miles': as_int(getattr(battery, 'range_miles', None)),
        'battery_time_to_target': as_int(getattr(battery, 'time_to_target', None)),
        'battery_power_watts': as_float(getattr(battery, 'power_watts', None)),
        'battery_current_amps': as_float(getattr(battery, 'current_amps', None)),
        'battery_avg_consumption_auto': as_float(getattr(battery, 'avg_consumption_auto', None)),
        'battery_avg_consumption_since_charge': as_float(getattr(battery, 'avg_consumption_since_charge', None)),
        'battery_total_consumption_wh': as_float(getattr(battery, 'total_consumption_wh', None)),
        'battery_total_consumption_wh_auto': as_float(getattr(battery, 'total_consumption_wh_auto', None)),
        'battery_total_consumption_wh_since_charge': as_float(getattr(battery, 'total_consumption_wh_since_charge', None)),
        'battery_charging_type': enum_name(getattr(battery, 'charging_type', None)),
        'battery_voltage_volts': as_float(getattr(battery, 'voltage_volts', None)),
        'battery_time_to_min_soc': as_int(getattr(battery, 'time_to_min_soc', None)),
        'battery_consumption_wh_manual': as_float(getattr(battery, 'consumption_wh_manual', None)),
        'battery_consumption_wh_auto': as_float(getattr(battery, 'consumption_wh_auto', None)),
        'battery_consumption_wh_since_charge': as_float(getattr(battery, 'consumption_wh_since_charge', None)),
        'battery_consumption_pct_manual': as_float(getattr(battery, 'consumption_pct_manual', None)),
        'battery_consumption_pct_auto': as_float(getattr(battery, 'consumption_pct_auto', None)),
        'battery_consumption_pct_since_charge': as_float(getattr(battery, 'consumption_pct_since_charge', None)),
        'battery_charger_power_status': enum_name(getattr(battery, 'charger_power_status', None)),
        'location_longitude': as_float(getattr(coordinate, 'longitude', None)),
        'location_timestamp': timestamp_to_clickhouse(getattr(location, 'timestamp', None)),
        'location_latitude': as_float(getattr(coordinate, 'latitude', None)),
        'location_altitude': as_float(getattr(location, 'altitude', None)),
        'location_heading': as_float(getattr(location, 'heading', None)),
        'location_speed': as_float(getattr(location, 'speed', None)),
        'climate_running_status': enum_name(getattr(climate, 'running_status', None)),
        'climate_request_type': enum_name(getattr(climate, 'request_type', None)),
        'climate_time_remaining': as_int(getattr(climate, 'time_remaining', None)),
        'climate_heat_or_cool_action': enum_name(getattr(climate, 'heat_or_cool_action', None)),
        'odometer_meters': as_int(getattr(odometer, 'odometer_meters', None)),
        'odometer_timestamp': timestamp_to_clickhouse(getattr(odometer, 'timestamp', None)),
        'odometer_trip_meter_manual_km': as_float(getattr(odometer, 'trip_meter_manual_km', None)),
        'odometer_trip_meter_automatic_km': as_float(getattr(odometer, 'trip_meter_automatic_km', None)),
        'target_soc_response_status': response_status_name(getattr(target_soc, 'response_status', None)),
        'target_soc_level': as_int(getattr(target_soc, 'target_level', None)),
        'amp_limit_response_status': response_status_name(getattr(amp_limit, 'response_status', None)),
        'amp_limit_amperage_limit': as_int(getattr(amp_limit, 'amperage_limit', None)),
        'exterior_central_lock_status': enum_name(nested_attr(exterior, 'central_lock', 'lock_status')),
        'exterior_doors_front_left_lock_status': enum_name(nested_attr(exterior, 'doors', 'front_left', 'lock_status')),
        'exterior_doors_front_left_open_status': enum_name(nested_attr(exterior, 'doors', 'front_left', 'open_status')),
        'exterior_doors_front_left_alarm_status': enum_name(nested_attr(exterior, 'doors', 'front_left', 'alarm_status')),
        'exterior_doors_front_right_lock_status': enum_name(nested_attr(exterior, 'doors', 'front_right', 'lock_status')),
        'exterior_doors_front_right_open_status': enum_name(nested_attr(exterior, 'doors', 'front_right', 'open_status')),
        'exterior_doors_front_right_alarm_status': enum_name(nested_attr(exterior, 'doors', 'front_right', 'alarm_status')),
        'exterior_doors_rear_left_lock_status': enum_name(nested_attr(exterior, 'doors', 'rear_left', 'lock_status')),
        'exterior_doors_rear_left_open_status': enum_name(nested_attr(exterior, 'doors', 'rear_left', 'open_status')),
        'exterior_doors_rear_left_alarm_status': enum_name(nested_attr(exterior, 'doors', 'rear_left', 'alarm_status')),
        'exterior_doors_rear_right_lock_status': enum_name(nested_attr(exterior, 'doors', 'rear_right', 'lock_status')),
        'exterior_doors_rear_right_open_status': enum_name(nested_attr(exterior, 'doors', 'rear_right', 'open_status')),
        'exterior_doors_rear_right_alarm_status': enum_name(nested_attr(exterior, 'doors', 'rear_right', 'alarm_status')),
        'exterior_windows_front_left_open_status': enum_name(nested_attr(exterior, 'windows', 'front_left', 'open_status')),
        'exterior_windows_front_right_open_status': enum_name(nested_attr(exterior, 'windows', 'front_right', 'open_status')),
        'exterior_windows_rear_left_open_status': enum_name(nested_attr(exterior, 'windows', 'rear_left', 'open_status')),
        'exterior_windows_rear_right_open_status': enum_name(nested_attr(exterior, 'windows', 'rear_right', 'open_status')),
        'exterior_sunroof_open_status': enum_name(nested_attr(exterior, 'sunroof', 'open_status')),
        'exterior_hood_lock_status': enum_name(nested_attr(exterior, 'hood', 'status', 'lock_status')),
        'exterior_hood_open_status': enum_name(nested_attr(exterior, 'hood', 'status', 'open_status')),
        'exterior_hood_alarm_status': enum_name(nested_attr(exterior, 'hood', 'status', 'alarm_status')),
        'exterior_tailgate_lock_status': enum_name(nested_attr(exterior, 'tailgate', 'status', 'lock_status')),
        'exterior_tailgate_open_status': enum_name(nested_attr(exterior, 'tailgate', 'status', 'open_status')),
        'exterior_tailgate_alarm_status': enum_name(nested_attr(exterior, 'tailgate', 'status', 'alarm_status')),
        'exterior_tank_lid_open_status': enum_name(nested_attr(exterior, 'tank_lid', 'open_status')),
        'health_engine_hours_to_service': as_int(getattr(health, 'engine_hours_to_service', None)),
        'health_timestamp': timestamp_to_clickhouse(getattr(health, 'timestamp', None)),
        'health_days_to_service': as_int(getattr(health, 'days_to_service', None)),
        'health_distance_to_service_km': as_int(getattr(health, 'distance_to_service_km', None)),
        'health_service_warning': enum_name(getattr(health, 'service_warning', None)),
        'health_brake_fluid_level_warning': enum_name(getattr(health, 'brake_fluid_level_warning', None)),
        'health_engine_coolant_level_warning': enum_name(getattr(health, 'engine_coolant_level_warning', None)),
        'health_oil_level_warning': enum_name(getattr(health, 'oil_level_warning', None)),
        'health_washer_fluid_level_warning': enum_name(getattr(health, 'washer_fluid_level_warning', None)),
        'health_front_left_tyre_pressure_warning': enum_name(getattr(health, 'front_left_tyre_pressure_warning', None)),
        'health_front_right_tyre_pressure_warning': enum_name(getattr(health, 'front_right_tyre_pressure_warning', None)),
        'health_rear_left_tyre_pressure_warning': enum_name(getattr(health, 'rear_left_tyre_pressure_warning', None)),
        'health_rear_right_tyre_pressure_warning': enum_name(getattr(health, 'rear_right_tyre_pressure_warning', None)),
        'health_brake_light_left_warning': enum_name(getattr(health, 'brake_light_left_warning', None)),
        'health_brake_light_center_warning': enum_name(getattr(health, 'brake_light_center_warning', None)),
        'health_brake_light_right_warning': enum_name(getattr(health, 'brake_light_right_warning', None)),
        'health_fog_light_front_warning': enum_name(getattr(health, 'fog_light_front_warning', None)),
        'health_fog_light_rear_warning': enum_name(getattr(health, 'fog_light_rear_warning', None)),
        'health_position_light_front_left_warning': enum_name(getattr(health, 'position_light_front_left_warning', None)),
        'health_position_light_front_right_warning': enum_name(getattr(health, 'position_light_front_right_warning', None)),
        'health_position_light_rear_left_warning': enum_name(getattr(health, 'position_light_rear_left_warning', None)),
        'health_position_light_rear_right_warning': enum_name(getattr(health, 'position_light_rear_right_warning', None)),
        'health_high_beam_left_warning': enum_name(getattr(health, 'high_beam_left_warning', None)),
        'health_high_beam_right_warning': enum_name(getattr(health, 'high_beam_right_warning', None)),
        'health_low_beam_left_warning': enum_name(getattr(health, 'low_beam_left_warning', None)),
        'health_low_beam_right_warning': enum_name(getattr(health, 'low_beam_right_warning', None)),
        'health_daytime_running_light_left_warning': enum_name(getattr(health, 'daytime_running_light_left_warning', None)),
        'health_daytime_running_light_right_warning': enum_name(getattr(health, 'daytime_running_light_right_warning', None)),
        'health_turn_indication_front_left_warning': enum_name(getattr(health, 'turn_indication_front_left_warning', None)),
        'health_turn_indication_front_right_warning': enum_name(getattr(health, 'turn_indication_front_right_warning', None)),
        'health_turn_indication_rear_left_warning': enum_name(getattr(health, 'turn_indication_rear_left_warning', None)),
        'health_turn_indication_rear_right_warning': enum_name(getattr(health, 'turn_indication_rear_right_warning', None)),
        'health_registration_plate_light_warning': enum_name(getattr(health, 'registration_plate_light_warning', None)),
        'health_side_mark_lights_warning': enum_name(getattr(health, 'side_mark_lights_warning', None)),
        'health_low_voltage_battery_warning': enum_name(getattr(health, 'low_voltage_battery_warning', None)),
        'health_front_left_tyre_pressure_kpa': as_float(getattr(health, 'front_left_tyre_pressure_kpa', None)),
        'health_front_right_tyre_pressure_kpa': as_float(getattr(health, 'front_right_tyre_pressure_kpa', None)),
        'health_rear_left_tyre_pressure_kpa': as_float(getattr(health, 'rear_left_tyre_pressure_kpa', None)),
        'health_rear_right_tyre_pressure_kpa': as_float(getattr(health, 'rear_right_tyre_pressure_kpa', None)),
        'availability_status': enum_name(getattr(availability, 'availability_status', None)),
        'availability_timestamp': timestamp_to_clickhouse(getattr(availability, 'timestamp', None)),
        'availability_unavailable_reason': enum_name(getattr(availability, 'unavailable_reason', None)),
        'availability_usage_mode': enum_name(getattr(availability, 'usage_mode', None)),
        'weather_timestamp': epoch_millis_to_clickhouse(getattr(weather, 'timestamp_epoch_millis', None)),
        'weather_temperature_celsius': as_float(getattr(weather, 'temperature_celsius', None)),
        'software_id': getattr(software_info, 'software_id', None),
        'software_description_name': getattr(description, 'name', None),
        'software_description_short': getattr(description, 'short_desc', None),
        'software_description_long': getattr(description, 'long_desc', None),
        'software_qb_code': getattr(software_info, 'qb_code', None),
        'software_state': enum_name(getattr(software_info, 'state', None)),
        'software_new_sw_version': getattr(software_info, 'new_sw_version', None),
        'software_schedule_info': schedule_info_string(getattr(software_info, 'schedule_info', None)),
        'software_state_timestamp': timestamp_to_clickhouse(getattr(software_info, 'state_timestamp', None)),
    }


def row_dict_to_tuple(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row[column] for column in INSERT_COLUMNS)


def select_vehicle(vehicles: list[Any], target_vin: str | None) -> Any | None:
    if not vehicles:
        return None
    if not target_vin:
        return vehicles[0]
    for vehicle in vehicles:
        vin = str(getattr(vehicle, 'vin', '') or '').strip().upper()
        if vin == target_vin:
            return vehicle
    return None


class PolestarExporter:
    """Polls Polestar API, buffers ClickHouse inserts, and dispatches Discord events."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._insert_sql = f'INSERT INTO {config.clickhouse_table} ({", ".join(INSERT_COLUMNS)}) VALUES'
        self._queue: deque[tuple[Any, ...]] = deque(maxlen=config.clickhouse_queue_limit)
        self._prev_snapshot: dict[str, Any] | None = None
        self._schema_verified = False

    async def _flush_queue(self, clickhouse: aiochclient.ChClient) -> None:
        if not self._queue:
            return
        if not self._schema_verified:
            await ensure_table_and_validate(
                clickhouse,
                self._config.clickhouse_database,
                self._config.clickhouse_table,
                strict=self._config.clickhouse_strict_schema,
            )
            self._schema_verified = True
        batch = list(self._queue)
        await clickhouse.execute(self._insert_sql, *batch)
        self._queue.clear()
        log.info('Inserted %d Polestar snapshot(s) into ClickHouse', len(batch))

    async def _collect_once(
        self,
        api: PolestarApi,
        clickhouse: aiochclient.ChClient,
        notifier: DiscordNotifier,
    ) -> None:
        vehicles = await api.get_vehicles()
        car = select_vehicle(vehicles, self._config.car_vin)
        if car is None:
            log.warning('No matching vehicle found (CAR_VIN=%s)', self._config.car_vin or 'any')
            return

        (
            battery,
            exterior,
            location,
            climate,
            odometer,
            target_soc,
            amp_limit,
            health,
            availability,
            weather,
            software_info,
        ) = await asyncio.gather(
            car.get_battery(),
            car.get_exterior(),
            car.get_location(),
            car.get_climate(),
            car.get_odometer(),
            car.get_target_soc(),
            car.get_amp_limit(),
            car.get_health(),
            car.get_availability(),
            car.get_weather(),
            car.get_software_info(),
        )

        now_utc = datetime.now(tz=timezone.utc)
        snapshot = build_row_dict(
            car,
            battery,
            exterior,
            location,
            climate,
            odometer,
            target_soc,
            amp_limit,
            health,
            availability,
            weather,
            software_info,
            car_name_override=self._config.car_name,
            now_utc=now_utc,
        )

        events = detect_events(self._prev_snapshot, snapshot)
        self._prev_snapshot = snapshot

        if events and notifier.enabled:
            timestamp_iso = now_utc.isoformat()
            for event in events:
                await notifier.notify(event, timestamp_iso)

        self._queue.append(row_dict_to_tuple(snapshot))
        try:
            await self._flush_queue(clickhouse)
        except Exception as exc:
            log.error(
                'ClickHouse insert failed (queued %d/%d): %s',
                len(self._queue),
                self._config.clickhouse_queue_limit,
                exc,
            )

    async def run(self, stop_event: asyncio.Event) -> None:
        ch_connector = aiohttp.TCPConnector(ssl=self._config.clickhouse_tls_verify)
        timeout = aiohttp.ClientTimeout(total=30)
        async with (
            aiohttp.ClientSession(connector=ch_connector, timeout=timeout) as ch_session,
            aiohttp.ClientSession(timeout=timeout) as discord_session,
        ):
            clickhouse = aiochclient.ChClient(
                ch_session,
                url=self._config.clickhouse_url,
                database=self._config.clickhouse_database,
                user=self._config.clickhouse_username,
                password=self._config.clickhouse_password,
                json=json,
            )
            notifier = DiscordNotifier(
                session=discord_session,
                webhook_url=self._config.discord_webhook_url,
                enabled_events=self._config.discord_events,
                global_append=self._config.discord_event_append,
            )

            while not stop_event.is_set():
                try:
                    async with PolestarApi(
                        email=self._config.polestar_username,
                        password=self._config.polestar_password,
                    ) as api:
                        log.info('Connected to Polestar API (poll interval=%ds)', self._config.fetch_delay)
                        while not stop_event.is_set():
                            await self._collect_once(api, clickhouse, notifier)
                            try:
                                await asyncio.wait_for(stop_event.wait(), timeout=self._config.fetch_delay)
                            except asyncio.TimeoutError:
                                pass
                except Exception as exc:
                    log.exception('Polestar polling loop error (retrying in %ds): %s', min(self._config.fetch_delay, 30), exc)
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=min(self._config.fetch_delay, 30))
                    except asyncio.TimeoutError:
                        pass


async def main() -> None:
    config = Config.from_env()
    setup_logging(config.log_level)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await PolestarExporter(config).run(stop_event)
    log.info('Shutdown complete')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
