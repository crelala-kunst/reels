"""WOFF 1.0 -> TTF/OTF (stdlib only). Usage: python woff2ttf.py in.woff out.ttf"""
import struct, zlib, sys
d = open(sys.argv[1], 'rb').read()
sig, flavor, length, num, _, _, _, _, _, _, _, _, _ = struct.unpack('>4sIIHHI HH IIIII'.replace(' ', ''), d[:44])
assert sig == b'wOFF'
tables = []
for i in range(num):
    tag, off, clen, olen, chk = struct.unpack('>4sIIII', d[44 + i * 20:64 + i * 20])
    data = d[off:off + clen]
    tables.append((tag, chk, zlib.decompress(data) if clen < olen else data))
es = 1; 
while es * 2 <= num: es *= 2
sr = es * 16; out = struct.pack('>IHHHH', flavor, num, sr, es.bit_length() - 1, num * 16 - sr)
off = 12 + num * 16; body = b''; recs = b''
for tag, chk, data in tables:
    recs += struct.pack('>4sIII', tag, chk, off + len(body), len(data))
    body += data + b'\0' * ((4 - len(data) % 4) % 4)
open(sys.argv[2], 'wb').write(out + recs + body)
