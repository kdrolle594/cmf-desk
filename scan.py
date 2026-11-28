"""Step 1 test: find the watch and print every BLE service + characteristic.

Usage:
  python scan.py              # list nearby devices
  python scan.py <ADDRESS>    # dump services of one device
"""
import asyncio
import sys

from bleak import BleakClient, BleakScanner


async def list_devices():
    print("Scanning 10s... (turn phone Bluetooth OFF so the watch is free)")
    found = await BleakScanner.discover(timeout=10, return_adv=True)
    for dev, adv in sorted(found.values(), key=lambda x: -x[1].rssi):
        name = dev.name or adv.local_name or "?"
        print(f"{dev.address}  rssi={adv.rssi:4}  {name}")


async def dump(address: str):
    async with BleakClient(address, timeout=20) as c:
        print(f"Connected. MTU={c.mtu_size}")
        for s in c.services:
            print(f"\n[service] {s.uuid}  {s.description}")
            for ch in s.characteristics:
                print(f"   {ch.uuid}  {','.join(ch.properties)}")


if __name__ == "__main__":
    asyncio.run(dump(sys.argv[1]) if len(sys.argv) > 1 else list_devices())
