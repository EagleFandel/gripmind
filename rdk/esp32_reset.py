#!/usr/bin/env python3
"""Reset an ESP32-S3 via the USB-Serial-JTAG control lines (RTS -> EN).

DTR is held False so GPIO9 stays high: normal boot, not download mode.
"""
import sys
import time

import serial

port = sys.argv[1] if len(sys.argv) > 1 else '/dev/ttyACM3'
s = serial.Serial()
s.port = port
s.baudrate = 115200
s.dtr = False
s.rts = False
s.open()
print('opened', flush=True)
s.rts = True
time.sleep(0.3)
s.rts = False
print('reset pulse sent', flush=True)
time.sleep(1)
s.close()
print('done', flush=True)
