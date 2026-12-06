#!/usr/bin/env python3
"""Standalone bleak test: find FMG-Band by address, connect, count frames ~8s."""
import asyncio
import time

from bleak import BleakClient, BleakScanner

UUID = '7fa40002-fa32-4c6a-99b4-599d4fe322ef'
ADDR = '8C:45:98:8A:76:FD'
count = 0


def on_notify(_, data):
    global count
    count += len(data) // 20


async def main():
    global count
    print('scanning by address...', flush=True)
    dev = await BleakScanner.find_device_by_address(ADDR, timeout=10)
    print('found:', dev, flush=True)
    target = dev if dev else ADDR
    print('connecting to', target, flush=True)
    async with BleakClient(target, timeout=15) as c:
        print('connected, mtu =', c.mtu_size, flush=True)
        await c.start_notify(UUID, on_notify)
        t0 = time.time()
        await asyncio.sleep(8)
        print(f'frames in {time.time()-t0:.1f}s: {count}', flush=True)
        await c.stop_notify(UUID)
    print('disconnected clean', flush=True)


asyncio.run(main())
