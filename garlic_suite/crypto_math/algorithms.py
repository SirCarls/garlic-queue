"""Pure-stdlib OOP Crypto, Checksum, Entropy & Decomp Math Modules (Zero External Deps)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import zlib
from typing import Any


class CryptoMathSuite:
    """Common game-binary crypto, hashing, entropy, and compiler-idiom math modules."""

    # --- Hashes & Checksums ---
    @staticmethod
    def crc32_ieee(data: bytes) -> int:
        return zlib.crc32(data) & 0xFFFFFFFF

    @staticmethod
    def adler32(data: bytes) -> int:
        return zlib.adler32(data) & 0xFFFFFFFF

    @staticmethod
    def fnv1a_32(data: bytes) -> int:
        h = 0x811C9DC5
        for b in data:
            h ^= b
            h = (h * 0x01000193) & 0xFFFFFFFF
        return h

    @staticmethod
    def fnv1a_64(data: bytes) -> int:
        h = 0xCBF29CE484222325
        for b in data:
            h ^= b
            h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        return h

    @staticmethod
    def murmur3_32(data: bytes, seed: int = 0) -> int:
        c1, c2 = 0xCC9E2D51, 0x1B873593
        h1 = seed & 0xFFFFFFFF
        length = len(data)
        nblocks = length // 4
        for i in range(nblocks):
            k1 = struct.unpack_from("<I", data, i * 4)[0]
            k1 = (k1 * c1) & 0xFFFFFFFF
            k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
            k1 = (k1 * c2) & 0xFFFFFFFF
            h1 ^= k1
            h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
            h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF
        tail = data[nblocks * 4 :]
        k1 = 0
        if len(tail) == 3:
            k1 ^= tail[2] << 16
        if len(tail) >= 2:
            k1 ^= tail[1] << 8
        if len(tail) >= 1:
            k1 ^= tail[0]
            k1 = (k1 * c1) & 0xFFFFFFFF
            k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
            k1 = (k1 * c2) & 0xFFFFFFFF
            h1 ^= k1
        h1 ^= length
        h1 ^= h1 >> 16
        h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
        h1 ^= h1 >> 13
        h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
        h1 ^= h1 >> 16
        return h1

    # --- Ciphers Commonly Found in Console Game Archives / Save Files ---
    @staticmethod
    def rc4(key: bytes, data: bytes) -> bytes:
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        i = j = 0
        out = bytearray(len(data))
        for idx, b in enumerate(data):
            i = (i + 1) & 0xFF
            j = (j + s[i]) & 0xFF
            s[i], s[j] = s[j], s[i]
            out[idx] = b ^ s[(s[i] + s[j]) & 0xFF]
        return bytes(out)

    @staticmethod
    def xtea_encrypt_block(v0: int, v1: int, key: tuple[int, int, int, int], rounds: int = 32) -> tuple[int, int]:
        v0 &= 0xFFFFFFFF
        v1 &= 0xFFFFFFFF
        total = 0
        delta = 0x9E3779B9
        for _ in range(rounds):
            v0 = (v0 + ((((v1 << 4) ^ (v1 >> 5)) + v1) ^ (total + key[total & 3]))) & 0xFFFFFFFF
            total = (total + delta) & 0xFFFFFFFF
            v1 = (v1 + ((((v0 << 4) ^ (v0 >> 5)) + v0) ^ (total + key[(total >> 11) & 3]))) & 0xFFFFFFFF
        return v0, v1

    @staticmethod
    def xtea_decrypt_block(v0: int, v1: int, key: tuple[int, int, int, int], rounds: int = 32) -> tuple[int, int]:
        v0 &= 0xFFFFFFFF
        v1 &= 0xFFFFFFFF
        delta = 0x9E3779B9
        total = (delta * rounds) & 0xFFFFFFFF
        for _ in range(rounds):
            v1 = (v1 - ((((v0 << 4) ^ (v0 >> 5)) + v0) ^ (total + key[(total >> 11) & 3]))) & 0xFFFFFFFF
            total = (total - delta) & 0xFFFFFFFF
            v0 = (v0 - ((((v1 << 4) ^ (v1 >> 5)) + v1) ^ (total + key[total & 3]))) & 0xFFFFFFFF
        return v0, v1

    @staticmethod
    def xor_bytes(data: bytes, key: bytes) -> bytes:
        if not key:
            raise ValueError("XOR key must be non-empty.")
        return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))

    # --- Entropy & Crypto Constant Fingerprinting ---
    @staticmethod
    def shannon_entropy(data: bytes) -> float:
        if not data:
            return 0.0
        counts = [0] * 256
        for b in data:
            counts[b] += 1
        n = len(data)
        ent = 0.0
        for c in counts:
            if c:
                p = c / n
                ent -= p * math.log2(p)
        return round(ent, 4)

    @staticmethod
    def detect_crypto_constants(blob: bytes) -> list[str]:
        """Scans raw binary sections for well-known crypto/compression constants (both LE & BE)."""
        sigs = {
            "TEA/XTEA_delta_0x9E3779B9": (b"\xb9\x79\x37\x9e", b"\x9e\x37\x79\xb9"),
            "AES_SBOX_head": (b"\x63\x7c\x77\x7b\xf2\x6b\x6f\xc5",),
            "SHA256_H0_0x6A09E667": (b"\x67\xe6\x09\x6a", b"\x6a\x09\xe6\x67"),
            "SHA1_K0_0x5A827999": (b"\x99\x79\x82\x5a", b"\x5a\x82\x79\x99"),
            "CRC32_IEEE_poly_0xEDB88320": (b"\x20\x83\xb8\xed", b"\xed\xb8\x83\x20"),
            "ZLIB_header_789C": (b"\x78\x9c",),
            "ZSTD_magic": (b"\x28\xb5\x2f\xfd",),
            "LZ4_frame_magic": (b"\x04\x22\x4d\x18",),
            "OODLE_Kraken_hint": (b"\x8c\x06",),
        }
        hits = []
        for name, patterns in sigs.items():
            if any(p in blob for p in patterns):
                hits.append(name)
        return hits

    # --- Compiler Idiom Math: Unsigned Magic-Multiplier Division Decoder ---
    @staticmethod
    def solve_magic_unsigned_div32(magic: int, shift: int) -> dict[str, Any]:
        """Recovers approximate divisor `d` from `(x * magic) >> (32 + shift)` compiler idiom."""
        denom = magic
        if denom <= 0:
            raise ValueError("magic must be positive")
        est = (1 << (32 + shift)) / denom
        cand = round(est)
        exact = all(((x * magic) >> (32 + shift)) == (x // cand) for x in (0, 1, cand - 1, cand, cand + 1, 1000, 65535))
        return {"magic": f"0x{magic:08X}", "shift": shift, "estimated_divisor": cand, "verified_sample_exact": exact}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pure-stdlib Crypto/Hash/Entropy/Math OOP helper.")
    parser.add_argument("--hash", default="", help="UTF-8 string to hash with CRC32/FNV1a/Murmur3/SHA256")
    parser.add_argument("--magic-div", default="", help="magic_hex,shift e.g. 0xCCCCCCCD,3")
    args = parser.parse_args(argv)
    cm = CryptoMathSuite()
    if args.hash:
        b = args.hash.encode("utf-8")
        print(json.dumps({
            "crc32": f"0x{cm.crc32_ieee(b):08X}",
            "fnv1a_32": f"0x{cm.fnv1a_32(b):08X}",
            "murmur3_32": f"0x{cm.murmur3_32(b):08X}",
            "sha256": hashlib.sha256(b).hexdigest(),
        }, indent=2))
    elif args.magic_div:
        m_hex, sh = args.magic_div.split(",")
        print(json.dumps(cm.solve_magic_unsigned_div32(int(m_hex, 16), int(sh)), indent=2))
    else:
        print(json.dumps({"modules": ["crc32_ieee", "fnv1a", "murmur3_32", "rc4", "xtea", "xor", "entropy", "detect_crypto_constants", "solve_magic_unsigned_div32"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
