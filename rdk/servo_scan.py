import serial, glob, time

def checksum(buf): return (~sum(buf)) & 0xFF

def txrx(ser, pkt, n):
    try:
        ser.reset_input_buffer(); ser.write(pkt); ser.flush()
        dl = time.time() + 0.1; buf = b''
        while len(buf) < n and time.time() < dl:
            c = ser.read(n - len(buf))
            if c: buf += c
        return buf
    except Exception:
        return b''

found = []
for port in sorted(glob.glob('/dev/ttyACM*') + glob.glob('/dev/ttyUSB*')):
    for baud in (1000000, 115200, 57600, 38400, 19200, 9600, 500000, 250000):
        try:
            ser = serial.Serial(port, baud, timeout=0.05, write_timeout=0.5)
        except Exception:
            continue
        for sid in range(0, 21):
            pkt = bytes([0xFF,0xFF,sid,0x02,0x01]); pkt += bytes([checksum(pkt[2:])])
            r = txrx(ser, pkt, 6)
            if len(r)==6 and r[0]==0xFF and r[1]==0xFF and r[2]==sid:
                print(f'FOUND port={port} baud={baud} id={sid} raw={r.hex()}', flush=True)
                found.append((port,baud,sid))
        ser.close()
print('scan done.', len(found), 'servo(s)')
