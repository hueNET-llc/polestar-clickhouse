"""ClickHouse table schema definition, auto-creation, and validation."""

from __future__ import annotations

import logging
from typing import Any, Iterable

log = logging.getLogger(__name__)

# (column_name, clickhouse_type, optional_default_clause)
TABLE_SCHEMA: tuple[tuple[str, str, str | None], ...] = (
    ('car_name', 'LowCardinality(String)', None),
    ('car_model', 'Nullable(String)', None),
    ('car_year', 'Nullable(UInt16)', None),
    ('timestamp', "DateTime64(9, 'UTC')", 'DEFAULT now64(9)'),
    # Battery
    ('battery_charge_level', 'Nullable(Float32)', None),
    ('battery_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('battery_avg_consumption', 'Nullable(Float32)', None),
    ('battery_range_km', 'Nullable(UInt32)', None),
    ('battery_time_to_full', 'Nullable(UInt32)', None),
    ('battery_charger_connection_status', 'LowCardinality(Nullable(String))', None),
    ('battery_charging_status', 'LowCardinality(Nullable(String))', None),
    ('battery_range_miles', 'Nullable(UInt32)', None),
    ('battery_time_to_target', 'Nullable(UInt32)', None),
    ('battery_power_watts', 'Nullable(Float32)', None),
    ('battery_current_amps', 'Nullable(Float32)', None),
    ('battery_avg_consumption_auto', 'Nullable(Float32)', None),
    ('battery_avg_consumption_since_charge', 'Nullable(Float32)', None),
    ('battery_total_consumption_wh', 'Nullable(Float32)', None),
    ('battery_total_consumption_wh_auto', 'Nullable(Float32)', None),
    ('battery_total_consumption_wh_since_charge', 'Nullable(Float32)', None),
    ('battery_charging_type', 'LowCardinality(Nullable(String))', None),
    ('battery_voltage_volts', 'Nullable(Float32)', None),
    ('battery_time_to_min_soc', 'Nullable(UInt32)', None),
    ('battery_consumption_wh_manual', 'Nullable(Float32)', None),
    ('battery_consumption_wh_auto', 'Nullable(Float32)', None),
    ('battery_consumption_wh_since_charge', 'Nullable(Float32)', None),
    ('battery_consumption_pct_manual', 'Nullable(Float32)', None),
    ('battery_consumption_pct_auto', 'Nullable(Float32)', None),
    ('battery_consumption_pct_since_charge', 'Nullable(Float32)', None),
    ('battery_charger_power_status', 'LowCardinality(Nullable(String))', None),
    # Location
    ('location_longitude', 'Nullable(Float64)', None),
    ('location_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('location_latitude', 'Nullable(Float64)', None),
    ('location_altitude', 'Nullable(Float32)', None),
    ('location_heading', 'Nullable(Float32)', None),
    ('location_speed', 'Nullable(Float32)', None),
    # Climate
    ('climate_running_status', 'LowCardinality(Nullable(String))', None),
    ('climate_request_type', 'LowCardinality(Nullable(String))', None),
    ('climate_time_remaining', 'Nullable(UInt32)', None),
    ('climate_heat_or_cool_action', 'LowCardinality(Nullable(String))', None),
    # Odometer
    ('odometer_meters', 'Nullable(UInt64)', None),
    ('odometer_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('odometer_trip_meter_manual_km', 'Nullable(Float32)', None),
    ('odometer_trip_meter_automatic_km', 'Nullable(Float32)', None),
    # Target SOC & Amp Limit
    ('target_soc_response_status', 'Nullable(String)', None),
    ('target_soc_level', 'Nullable(UInt8)', None),
    ('amp_limit_response_status', 'Nullable(String)', None),
    ('amp_limit_amperage_limit', 'Nullable(UInt16)', None),
    # Exterior
    ('exterior_central_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_left_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_left_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_left_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_right_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_right_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_front_right_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_left_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_left_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_left_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_right_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_right_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_doors_rear_right_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_windows_front_left_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_windows_front_right_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_windows_rear_left_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_windows_rear_right_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_sunroof_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_hood_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_hood_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_hood_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_tailgate_lock_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_tailgate_open_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_tailgate_alarm_status', 'LowCardinality(Nullable(String))', None),
    ('exterior_tank_lid_open_status', 'LowCardinality(Nullable(String))', None),
    # Health
    ('health_engine_hours_to_service', 'Nullable(UInt32)', None),
    ('health_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('health_days_to_service', 'Nullable(UInt32)', None),
    ('health_distance_to_service_km', 'Nullable(UInt32)', None),
    ('health_service_warning', 'LowCardinality(Nullable(String))', None),
    ('health_brake_fluid_level_warning', 'LowCardinality(Nullable(String))', None),
    ('health_engine_coolant_level_warning', 'LowCardinality(Nullable(String))', None),
    ('health_oil_level_warning', 'LowCardinality(Nullable(String))', None),
    ('health_washer_fluid_level_warning', 'LowCardinality(Nullable(String))', None),
    ('health_front_left_tyre_pressure_warning', 'LowCardinality(Nullable(String))', None),
    ('health_front_right_tyre_pressure_warning', 'LowCardinality(Nullable(String))', None),
    ('health_rear_left_tyre_pressure_warning', 'LowCardinality(Nullable(String))', None),
    ('health_rear_right_tyre_pressure_warning', 'LowCardinality(Nullable(String))', None),
    ('health_brake_light_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_brake_light_center_warning', 'LowCardinality(Nullable(String))', None),
    ('health_brake_light_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_fog_light_front_warning', 'LowCardinality(Nullable(String))', None),
    ('health_fog_light_rear_warning', 'LowCardinality(Nullable(String))', None),
    ('health_position_light_front_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_position_light_front_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_position_light_rear_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_position_light_rear_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_high_beam_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_high_beam_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_low_beam_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_low_beam_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_daytime_running_light_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_daytime_running_light_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_turn_indication_front_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_turn_indication_front_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_turn_indication_rear_left_warning', 'LowCardinality(Nullable(String))', None),
    ('health_turn_indication_rear_right_warning', 'LowCardinality(Nullable(String))', None),
    ('health_registration_plate_light_warning', 'LowCardinality(Nullable(String))', None),
    ('health_side_mark_lights_warning', 'LowCardinality(Nullable(String))', None),
    ('health_low_voltage_battery_warning', 'LowCardinality(Nullable(String))', None),
    ('health_front_left_tyre_pressure_kpa', 'Nullable(Float32)', None),
    ('health_front_right_tyre_pressure_kpa', 'Nullable(Float32)', None),
    ('health_rear_left_tyre_pressure_kpa', 'Nullable(Float32)', None),
    ('health_rear_right_tyre_pressure_kpa', 'Nullable(Float32)', None),
    # Availability
    ('availability_status', 'LowCardinality(Nullable(String))', None),
    ('availability_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('availability_unavailable_reason', 'LowCardinality(Nullable(String))', None),
    ('availability_usage_mode', 'LowCardinality(Nullable(String))', None),
    # Weather
    ('weather_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
    ('weather_temperature_celsius', 'Nullable(Float32)', None),
    # Software
    ('software_id', 'Nullable(String)', None),
    ('software_description_name', 'Nullable(String)', None),
    ('software_description_short', 'Nullable(String)', None),
    ('software_description_long', 'Nullable(String)', None),
    ('software_qb_code', 'Nullable(String)', None),
    ('software_state', 'LowCardinality(Nullable(String))', None),
    ('software_new_sw_version', 'Nullable(String)', None),
    ('software_schedule_info', 'Nullable(String)', None),
    ('software_state_timestamp', "Nullable(DateTime64(9, 'UTC'))", None),
)

INSERT_COLUMNS: tuple[str, ...] = tuple(col for col, _, _ in TABLE_SCHEMA)


def _quote_ident(name: str) -> str:
    return '`' + name.replace('`', '``') + '`'


def build_create_table_sql(database: str, table: str) -> str:
    """Build a CREATE TABLE IF NOT EXISTS DDL statement for ClickHouse."""
    col_defs = []
    for name, ch_type, default_clause in TABLE_SCHEMA:
        if default_clause:
            col_defs.append(f'    {name} {ch_type} {default_clause}')
        else:
            col_defs.append(f'    {name} {ch_type}')
    cols_sql = ',\n'.join(col_defs)
    return (
        f'CREATE TABLE IF NOT EXISTS {_quote_ident(database)}.{_quote_ident(table)} (\n'
        f'{cols_sql}\n'
        f') ENGINE = MergeTree()\n'
        f'ORDER BY (car_name, timestamp)'
    )


def _normalize_type(ch_type: str) -> str:
    return ' '.join(ch_type.split())


def validate_table_schema(actual_columns: Iterable[tuple[str, str]]) -> list[str]:
    """Compare actual ``(name, type)`` rows from ClickHouse against ``TABLE_SCHEMA``.

    Returns a list of human-readable mismatch descriptions (empty if valid).
    """
    actual_map = {str(name): _normalize_type(str(ch_type)) for name, ch_type in actual_columns}
    expected_map = {name: _normalize_type(ch_type) for name, ch_type, _ in TABLE_SCHEMA}

    issues: list[str] = []
    missing = [name for name in expected_map if name not in actual_map]
    extra = [name for name in actual_map if name not in expected_map]
    mismatched = [
        f'{name}: expected {expected_map[name]}, got {actual_map[name]}'
        for name in expected_map
        if name in actual_map and actual_map[name] != expected_map[name]
    ]

    if missing:
        issues.append(f'Missing columns ({len(missing)}): {", ".join(missing)}')
    if extra:
        issues.append(f'Unexpected columns ({len(extra)}): {", ".join(extra)}')
    if mismatched:
        issues.append(f'Type mismatches ({len(mismatched)}): {"; ".join(mismatched)}')
    return issues


async def _fetch_table_columns(clickhouse: Any, database: str, table: str) -> list[tuple[str, str]]:
    rows = await clickhouse.fetch(
        'SELECT name, type FROM system.columns WHERE database = {db:String} AND table = {tbl:String}',
        params={'db': database, 'tbl': table},
    )
    return [(row['name'], row['type']) for row in rows]


async def ensure_table_and_validate(
    clickhouse: Any,
    database: str,
    table: str,
    strict: bool = True,
) -> None:
    """Create the target ClickHouse table if missing and validate its schema."""
    actual_columns = await _fetch_table_columns(clickhouse, database, table)

    if not actual_columns:
        create_sql = build_create_table_sql(database, table)
        try:
            await clickhouse.execute(create_sql)
        except Exception as err:
            err_text = str(err)
            if 'ACCESS_DENIED' in err_text or 'Code: 497' in err_text:
                if not strict:
                    log.warning(
                        'Skipping ClickHouse table creation/validation on %s.%s due to missing CREATE TABLE privilege: %s',
                        database,
                        table,
                        err,
                    )
                    return
            raise

        actual_columns = await _fetch_table_columns(clickhouse, database, table)
        if not actual_columns:
            raise RuntimeError(f'ClickHouse table {database}.{table} was not found after CREATE TABLE IF NOT EXISTS')

    issues = validate_table_schema(actual_columns)
    if issues:
        detail = ' | '.join(issues)
        msg = f'ClickHouse schema mismatch on {database}.{table}: {detail}'
        if strict:
            raise RuntimeError(msg)
        log.error(msg)
    else:
        log.info('Verified ClickHouse table schema for %s.%s (%d columns)', database, table, len(actual_columns))
