#!/usr/bin/env python3
"""Probe and drive a Feetech ST3215 bus servo via Waveshare Bus Servo Adapter.

Pure pyserial, no other deps. ST3215 protocol: FF FF ID LEN INST PARAMS CHK,
CHK = ~(ID+LEN+INST+PARAMS) & 0xFF. Default baud 1,000,000, default ID 1.

Usage:
  python3 servo_probe.py scan [port]            # ping IDs at common bauds
  python3 servo_probe.py read <id> [port]       # position/voltage/temp/load
  python3 servo_probe.py watch <id> [port]      # stream position (torque off, find end stops)
  python3 servo_probe.py torque <id> on|off [port]
  python3 servo_probe.py move <id> <pos 0-4095> [speed] [port]
"""
import sys
import time

import serial

INST_PING = 0x01
INST_READ = 0x02
INST_WRITE = 0x03

REG_TORQUE = 0x28
REG_GOAL_POS = 0x2A
REG_GOAL_TIME = 0x2C
REG_GOAL_SPEED = 0x2E
REG_PRESENT_POS = 0x38
REG_PRESENT_SPEED = 0x3A
REG_PRESENT_LOAD = 0x3C
REG_PRESENT_VOLT = 0x3E
REG_PRESENT_TEMP = 0x3F

BAUDS = [1000000, 500000, 115200, 57600]


def checksum(buf):
    return (~sum(buf)) & 0xFF


def txrx(ser, pkt, expect_len):
    ser.reset_input_buffer()
    ser.write(pkt)
    ser.flush()
    deadline = time.time() + 0.08
    buf = b''
    while len(buf) < expect_len and time.time() < deadline:
        chunk = ser.read(expect_len - len(buf))
        if chunk:
            buf += chunk
    return buf


def ping(ser, sid):
    pkt = bytes([0xFF, 0xFF, sid, 0x02, INST_PING])
    pkt += bytes([checksum(pkt[2:])])
    r = txrx(ser, pkt, 6)
    return len(r) == 6 and r[0] == 0xFF and r[1] == 0xFF and r[2] == sid


def write_reg(ser, sid, addr, data):
    params = bytes([addr]) + bytes(data)
    pkt = bytes([0xFF, 0xFF, sid, len(params) + 2, INST_WRITE]) + params
    pkt += bytes([checksum(pkt[2:])])
    ser.reset_input_buffer()
    ser.write(pkt)
    ser.flush()
    time.sleep(0.005)


def read_reg(ser, sid, addr, nbytes):
    params = bytes([addr, nbytes])
    pkt = bytes([0xFF, 0xFF, sid, 0x04, INST_READ]) + params
    pkt += bytes([checksum(pkt[2:])])
    r = txrx(ser, pkt, 6 + nbytes)
    if len(r) != 6 + nbytes or r[0] != 0xFF or r[1] != 0xFF or r[2] != sid:
        return None
    return r[5:5 + nbytes]


def scan(port):
    for baud in BAUDS:
        try:
            ser = serial.Serial(port, baud, timeout=0.05)
        except Exception as e:
            print(f'{port} 打开失败: {e}')
            return
        print(f'-- {baud} bps --')
        found = False
        for sid in range(0, 21):
            if ping(ser, sid):
                print(f'  舵机 ID={sid} @ {baud}')
                found = True
        if not found:
            print('  (0-20 无响应)')
        ser.close()


def status(ser, sid):
    pos = read_reg(ser, sid, REG_PRESENT_POS, 2)
    load = read_reg(ser, sid, REG_PRESENT_LOAD, 2)
    volt = read_reg(ser, sid, REG_PRESENT_VOLT, 1)
    temp = read_reg(ser, sid, REG_PRESENT_TEMP, 1)
    if pos is None:
        return None
    p = pos[0] | (pos[1] << 8)
    l = (load[0] | (load[1] << 8)) if load else 0
    v = volt[0] / 10.0 if volt else 0.0
    t = temp[0] if temp else 0
    return p, l, v, t


def open_port(port, baud=1000000):
    return serial.Serial(port, baud, timeout=0.05)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == 'scan':
        scan(sys.argv[2] if len(sys.argv) > 2 else '/dev/ttyACM2')
        return
    sid = int(sys.argv[2])
    port = sys.argv[-1] if sys.argv[-1].startswith('/dev/') else '/dev/ttyACM2'
    ser = open_port(port)
    if not ping(ser, sid):
        print(f'ID={sid} 在 {port} @1M 无响应，先跑 scan 确认波特率/ID')
        return
    if cmd == 'read':
        s = status(ser, sid)
        if s:
            print(f'位置={s[0]} (0-4095)  负载={s[1]}  电压={s[2]:.1f}V  温度={s[3]}C')
        else:
            print('读取失败')
    elif cmd == 'watch':
        write_reg(ser, sid, REG_TORQUE, [0])
        print('力矩已关，可用手掰舵机找两个端点，Ctrl+C 结束')
        try:
            while True:
                s = status(ser, sid)
                if s:
                    print(f'\r位置={s[0]:5d}  电压={s[2]:.1f}V  温度={s[3]}C   ', end='', flush=True)
                time.sleep(0.1)
        except KeyboardInterrupt:
            print()
    elif cmd == 'torque':
        on = sys.argv[3] == 'on'
        write_reg(ser, sid, REG_TORQUE, [1 if on else 0])
        print('力矩', '开' if on else '关')
    elif cmd == 'move':
        pos = int(sys.argv[3])
        speed = int(sys.argv[4]) if len(sys.argv) > 4 and not sys.argv[4].startswith('/dev/') else 0
        write_reg(ser, sid, REG_TORQUE, [1])
        data = [pos & 0xFF, (pos >> 8) & 0xFF, 0, 0, speed & 0xFF, (speed >> 8) & 0xFF]
        write_reg(ser, sid, REG_GOAL_POS, data)
        print(f'移动到 {pos} speed={speed}')
    else:
        print(__doc__)
    ser.close()


if __name__ == '__main__':
    main()
