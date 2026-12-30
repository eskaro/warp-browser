"""Минимальный crypto_box (X25519 + XSalsa20-Poly1305), совместимый с NaCl/libsodium.
Нужен для протокола браузерной интеграции KeePassXC; чистый Python, без сторонних библиотек."""
import hmac
import os
import struct

P = 2 ** 255 - 19
A24 = 121665
M32 = 0xFFFFFFFF


# ---------------- X25519 (RFC 7748)
def x25519(k, u):
    k = bytearray(k)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    kn = int.from_bytes(k, "little")
    x1 = int.from_bytes(u, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        kt = (kn >> t) & 1
        swap ^= kt
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = kt
        a = (x2 + z2) % P
        aa = a * a % P
        b = (x2 - z2) % P
        bb = b * b % P
        e = (aa - bb) % P
        c = (x3 + z3) % P
        d = (x3 - z3) % P
        da = d * a % P
        cb = c * b % P
        x3 = (da + cb) % P
        x3 = x3 * x3 % P
        z3 = (da - cb) % P
        z3 = z3 * z3 % P * x1 % P
        x2 = aa * bb % P
        z2 = e * (aa + A24 * e) % P
    if swap:
        x2, x3, z2, z3 = x3, x2, z3, z2
    return (x2 * pow(z2, P - 2, P) % P).to_bytes(32, "little")


def keypair():
    sk = os.urandom(32)
    return x25519(sk, b"\x09" + b"\x00" * 31), sk  # (public, secret)


# ---------------- Salsa20 / HSalsa20 / XSalsa20
def _rotl(v, n):
    return ((v << n) & M32) | (v >> (32 - n))


def _rounds(x):
    for _ in range(10):
        for a, b, c, d in ((0, 4, 8, 12), (5, 9, 13, 1), (10, 14, 2, 6), (15, 3, 7, 11),
                           (0, 1, 2, 3), (5, 6, 7, 4), (10, 11, 8, 9), (15, 12, 13, 14)):
            x[b] ^= _rotl((x[a] + x[d]) & M32, 7)
            x[c] ^= _rotl((x[b] + x[a]) & M32, 9)
            x[d] ^= _rotl((x[c] + x[b]) & M32, 13)
            x[a] ^= _rotl((x[d] + x[c]) & M32, 18)
    return x


_SIGMA = struct.unpack("<4I", b"expand 32-byte k")


def _hsalsa20(key, nonce16):
    k = struct.unpack("<8I", key)
    n = struct.unpack("<4I", nonce16)
    x = [_SIGMA[0], k[0], k[1], k[2], k[3], _SIGMA[1], n[0], n[1], n[2], n[3], _SIGMA[2], k[4], k[5], k[6], k[7], _SIGMA[3]]
    x = _rounds(x)
    return struct.pack("<8I", x[0], x[5], x[10], x[15], x[6], x[7], x[8], x[9])


def _salsa20_block(key, nonce8, counter):
    k = struct.unpack("<8I", key)
    n = struct.unpack("<2I", nonce8)
    c0, c1 = counter & M32, counter >> 32
    s = [_SIGMA[0], k[0], k[1], k[2], k[3], _SIGMA[1], n[0], n[1], c0, c1, _SIGMA[2], k[4], k[5], k[6], k[7], _SIGMA[3]]
    x = _rounds(list(s))
    return struct.pack("<16I", *[(x[i] + s[i]) & M32 for i in range(16)])


def _stream(key, nonce24, length):
    sub = _hsalsa20(key, nonce24[:16])
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += _salsa20_block(sub, nonce24[16:24], counter)
        counter += 1
    return bytes(out[:length])


# ---------------- Poly1305
def _poly1305(key, msg):
    r = int.from_bytes(key[:16], "little") & 0x0ffffffc0ffffffc0ffffffc0fffffff
    s = int.from_bytes(key[16:32], "little")
    acc, p = 0, (1 << 130) - 5
    for i in range(0, len(msg), 16):
        block = msg[i:i + 16]
        acc = (acc + int.from_bytes(block + b"\x01", "little")) * r % p
    return ((acc + s) & ((1 << 128) - 1)).to_bytes(16, "little")


# ---------------- crypto_box
def _shared(pk, sk):
    return _hsalsa20(x25519(sk, pk), b"\x00" * 16)


def box(message, nonce, their_pk, my_sk):
    key = _shared(their_pk, my_sk)
    ks = _stream(key, nonce, 32 + len(message))
    ct = bytes(a ^ b for a, b in zip(message, ks[32:]))
    return _poly1305(ks[:32], ct) + ct


def box_open(data, nonce, their_pk, my_sk):
    key = _shared(their_pk, my_sk)
    tag, ct = data[:16], data[16:]
    ks = _stream(key, nonce, 32 + len(ct))
    if not hmac.compare_digest(tag, _poly1305(ks[:32], ct)):
        raise ValueError("Подпись сообщения не сошлась")
    return bytes(a ^ b for a, b in zip(ct, ks[32:]))


def increment_nonce(nonce):
    """Как sodium_increment: +1 в little-endian."""
    out = bytearray(nonce)
    for i in range(len(out)):
        out[i] = (out[i] + 1) & 0xFF
        if out[i]:
            break
    return bytes(out)
