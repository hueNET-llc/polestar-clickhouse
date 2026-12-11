"""Unit tests for polestar-clickhouse event detection, append overrides, and row building."""

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import aiohttp

from events import DiscordNotifier, detect_events, parse_enabled_events, resolve_event_append
from polestar import INSERT_COLUMNS, build_row_dict, row_dict_to_tuple
from schema import TABLE_SCHEMA, build_create_table_sql, validate_table_schema


def _base_snapshot(**overrides):
    snap = {
        'car_name': 'Polestar 2',
        'battery_charge_level': 65.0,
        'target_soc_level': 90,
        'battery_range_km': 200,
        'battery_range_miles': 120,
        'battery_charger_connection_status': 'DISCONNECTED',
        'battery_charging_status': 'IDLE',
        'battery_charger_power_status': 'NO_POWER',
        'exterior_central_lock_status': 'LOCKED',
        'climate_running_status': 'IDLE',
        'software_state': 'INSTALLATION_COMPLETED',
    }
    snap.update(overrides)
    return snap


class TestEventDetection(unittest.TestCase):
    def test_initial_snapshot_produces_no_events(self):
        self.assertEqual(detect_events(None, _base_snapshot()), [])

    def test_lock_unlock_events(self):
        prev = _base_snapshot(exterior_central_lock_status='LOCKED')
        curr = _base_snapshot(exterior_central_lock_status='UNLOCKED')
        self.assertEqual([e.key for e in detect_events(prev, curr)], ['car_unlocked'])
        self.assertEqual([e.key for e in detect_events(curr, prev)], ['car_locked'])

    def test_plug_in_and_charging_done(self):
        s1 = _base_snapshot()
        s2 = _base_snapshot(battery_charger_connection_status='CONNECTED', battery_charging_status='CHARGING')
        self.assertEqual([e.key for e in detect_events(s1, s2)], ['car_plugged_in', 'car_charging_started'])

        s3 = _base_snapshot(
            battery_charger_connection_status='CONNECTED',
            battery_charging_status='DONE',
            battery_charge_level=90.0,
        )
        self.assertEqual([e.key for e in detect_events(s2, s3)], ['car_charging_done'])

        s4 = _base_snapshot(
            battery_charger_connection_status='DISCONNECTED',
            battery_charging_status='IDLE',
            battery_charge_level=90.0,
        )
        self.assertEqual([e.key for e in detect_events(s3, s4)], ['car_unplugged'])

    def test_unplugged_prematurely(self):
        prev = _base_snapshot(
            battery_charger_connection_status='CONNECTED',
            battery_charging_status='CHARGING',
            battery_charge_level=55.0,
            target_soc_level=90,
        )
        curr = _base_snapshot(
            battery_charger_connection_status='DISCONNECTED',
            battery_charging_status='IDLE',
            battery_charge_level=55.0,
            target_soc_level=90,
        )
        self.assertEqual([e.key for e in detect_events(prev, curr)], ['car_unplugged_prematurely'])

    def test_charging_error(self):
        prev = _base_snapshot(battery_charger_connection_status='CONNECTED', battery_charging_status='CHARGING')
        curr = _base_snapshot(
            battery_charger_connection_status='FAULT',
            battery_charging_status='ERROR',
            battery_charger_power_status='FAULT',
        )
        self.assertEqual([e.key for e in detect_events(prev, curr)], ['car_charging_error'])

    def test_global_append_and_per_event_override(self):
        env = {
            'DISCORD_EVENT_APPEND_CAR_CHARGING_ERROR': '<@&999> URGENT',
            'DISCORD_EVENT_APPEND_CAR_LOCKED': '',
        }
        self.assertEqual(resolve_event_append('car_unlocked', '<@123>', env), '<@123>')
        self.assertEqual(resolve_event_append('car_charging_error', '<@123>', env), '<@&999> URGENT')
        self.assertIsNone(resolve_event_append('car_locked', '<@123>', env))

    def test_parse_enabled_events(self):
        self.assertIn('car_unlocked', parse_enabled_events(None))
        self.assertEqual(parse_enabled_events('car_locked, car_charging_done'), {'car_locked', 'car_charging_done'})

    def test_row_dict_matches_insert_columns(self):
        row = build_row_dict(None, None, None, None, None, None, None, None, None, None, None, None)
        self.assertEqual(len(row_dict_to_tuple(row)), len(INSERT_COLUMNS))
        self.assertEqual(set(row.keys()), set(INSERT_COLUMNS))

    def test_notifier_payload_includes_append_override(self):
        async def _check():
            async with aiohttp.ClientSession() as session:
                notifier = DiscordNotifier(
                    session=session,
                    webhook_url='https://example.invalid/webhook',
                    global_append='<@123>',
                    environ={'DISCORD_EVENT_APPEND_CAR_LOCKED': ''},
                )
                ev_unlock = detect_events(
                    _base_snapshot(exterior_central_lock_status='LOCKED'),
                    _base_snapshot(exterior_central_lock_status='UNLOCKED'),
                )[0]
                ev_lock = detect_events(
                    _base_snapshot(exterior_central_lock_status='UNLOCKED'),
                    _base_snapshot(exterior_central_lock_status='LOCKED'),
                )[0]
                self.assertEqual(notifier.build_payload(ev_unlock, '2026-12-05T00:00:00+00:00')['content'], '<@123>')
                self.assertNotIn('content', notifier.build_payload(ev_lock, '2026-12-05T00:00:00+00:00'))

        import asyncio
        asyncio.run(_check())

    def test_schema_matches_tables_sql_and_validates(self):
        with open(REPO_ROOT / 'tables.sql', encoding='utf-8') as f:
            sql = f.read()
        body = sql.split('(', 1)[1].split(') ENGINE =', 1)[0]
        sql_cols = []
        for raw_line in body.splitlines():
            line = raw_line.strip().rstrip(',')
            if not line or line.startswith('--'):
                continue
            name, rest = line.split(None, 1)
            if ' DEFAULT ' in rest:
                ch_type = rest.split(' DEFAULT ', 1)[0]
            else:
                ch_type = rest
            sql_cols.append((name, ch_type))

        expected = [(name, ch_type) for name, ch_type, _ in TABLE_SCHEMA]
        self.assertEqual(expected, sql_cols)
        self.assertEqual(validate_table_schema(expected), [])

        missing = expected[:-1]
        self.assertTrue(any('Missing columns (1)' in msg for msg in validate_table_schema(missing)))

        extra = expected + [('bogus_col', 'String')]
        self.assertTrue(any('Unexpected columns (1)' in msg for msg in validate_table_schema(extra)))

        wrong_type = [('car_name', 'String')] + expected[1:]
        self.assertTrue(any('Type mismatches (1)' in msg for msg in validate_table_schema(wrong_type)))

        ddl = build_create_table_sql('homelab', 'polestar')
        self.assertIn('CREATE TABLE IF NOT EXISTS `homelab`.`polestar`', ddl)

    def test_ensure_table_skips_create_when_table_already_exists(self) -> None:
        from aiochclient.client import ChClient
        from schema import ensure_table_and_validate

        class FakeClickHouse:
            def __init__(self) -> None:
                self.executed: list[str] = []
                self.fetched: list[str] = []

            async def fetch(self, query: str, params: dict | None = None):
                formatted = query.format(**ChClient._prepare_query_params(params)) if params else query
                self.fetched.append(formatted)
                return [{'name': name, 'type': ch_type} for name, ch_type, _ in TABLE_SCHEMA]

            async def execute(self, query: str) -> None:
                self.executed.append(query)
                raise RuntimeError('Code: 497. ACCESS_DENIED: CREATE TABLE ON homelab.polestar')

        ch = FakeClickHouse()
        asyncio.run(ensure_table_and_validate(ch, 'homelab', 'polestar', strict=True))
        self.assertEqual(ch.executed, [])
        self.assertEqual(
            ch.fetched,
            ["SELECT name, type FROM system.columns WHERE database = 'homelab' AND table = 'polestar'"],
        )


if __name__ == '__main__':
    unittest.main()
