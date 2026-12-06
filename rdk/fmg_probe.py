#!/usr/bin/env python3
"""Probe a serial port for the FMG binary stream (send 'u', look for AA55).

Unbuffered prints + bounded write so we can see exactly where it hangs.
"""
import sys
import time

import serial

port = sys.argv[1] if len(sys.argv) > 1 else '/dev/ttyACM3'
print('opening', port, flush=True)
s = serial.Serial()
s.port = port
s.baudrate = 115200
s.timeout = 0.2
s.write_timeout = 1
s.open()
print('opened, dtr =', s.dtr, flush=True)
for attempt in range(3):
    s.reset_input_buffer()
    try:
        s.write(b'u')
        s.flush()
        print(f'attempt {attempt}: wrote u', flush=True)
    except serial.SerialTimeoutException:
        print(f'attempt {attempt}: WRITE TIMEOUT', flush=True)
        break
    time.sleep(0.6)
    d = s.read(400)
    tag = 'AA55!' if b'\xAA\x55' in d else 'no-sync'
    print(f'attempt {attempt}: {len(d)} bytes {tag} head={d[:24].hex()}', flush=True)
    if b'\xAA\x55' in d:
        break
s.close()
print('done', flush=True)
