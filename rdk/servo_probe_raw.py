import serial, glob, time

def checksum(buf): return (~sum(buf)) & 0xFF

# broadcast ping at 1Mbps on each port, dump whatever comes back
for port in sorted(glob.glob('/dev/ttyACM*') + glob.glob('/dev/ttyUSB*')):
    try:
        ser = serial.Serial(port, 1000000, timeout=0.15, write_timeout=0.3)
    except Exception as e:
        print(f'{port}: cannot open ({e})', flush=True)
        continue
    try:
        pkt = bytes([0xFF,0xFF,0xFE,0x02,0x01]); pkt += bytes([checksum(pkt[2:])])
        ser.reset_input_buffer(); ser.write(pkt); ser.flush()
        time.sleep(0.15)
        data = ser.read(64)
        print(f'{port}: {len(data)}B {data.hex()}', flush=True)
    except Exception as e:
        print(f'{port}: error {e}', flush=True)
    finally:
        ser.close()
print('probe done', flush=True)
