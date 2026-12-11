"""Manual diagnostic script to inspect raw Polestar API responses."""

import asyncio
import os

from polestar_api import PolestarApi


async def fetch_polestar_data() -> None:
    username = os.environ['POLESTAR_USERNAME']
    password = os.environ['POLESTAR_PASSWORD']
    async with PolestarApi(email=username, password=password) as api:
        vehicles = await api.get_vehicles()
        car = vehicles[0]
        for name, coro in [
            ('battery', car.get_battery()),
            ('exterior', car.get_exterior()),
            ('location', car.get_location()),
            ('climate', car.get_climate()),
            ('odometer', car.get_odometer()),
            ('target_soc', car.get_target_soc()),
            ('amp_limit', car.get_amp_limit()),
            ('health', car.get_health()),
            ('availability', car.get_availability()),
            ('weather', car.get_weather()),
            ('software_info', car.get_software_info()),
        ]:
            print(f'=== {name} ===')
            print(await coro)


if __name__ == '__main__':
    asyncio.run(fetch_polestar_data())
