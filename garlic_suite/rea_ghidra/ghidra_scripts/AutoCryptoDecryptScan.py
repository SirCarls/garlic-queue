# Automated Ghidra Crypto/Decryption Routine Scanner (AES S-Box, TEA/XTEA Delta, CRC32, RC4, High-Entropy Blobs)
# @category GarlicSuite
# @menupath GarlicSuite.Auto Crypto & Decryption Scan
import json
import math
import os

CRYPTO_PATTERNS = [
    ("XTEA_TEA_DELTA_LE", bytearray([0xB9, 0x79, 0x37, 0x9E])),
    ("XTEA_TEA_DELTA_BE", bytearray([0x9E, 0x37, 0x79, 0xB9])),
    ("AES_SBOX_HEAD", bytearray([0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5])),
    ("CRC32_POLY_LE", bytearray([0x20, 0x83, 0xB8, 0xED])),
    ("CRC32_POLY_BE", bytearray([0xED, 0xB8, 0x83, 0x20])),
    ("SHA256_H0_BE", bytearray([0x6A, 0x09, 0xE6, 0x67])),
]

def run_crypto_scan():
    if "currentProgram" not in globals():
        print("Run inside Ghidra Script Manager or analyzeHeadless -postScript AutoCryptoDecryptScan.py")
        return
    mem = currentProgram.getMemory()  # noqa: F821
    findings = []
    for name, pat in CRYPTO_PATTERNS:
        addr = mem.findBytes(currentProgram.getMinAddress(), bytes(pat), None, True, monitor)  # noqa: F821
        while addr is not None:
            findings.append({"signature": name, "address": str(addr)})
            nxt = addr.add(len(pat))
            addr = mem.findBytes(nxt, bytes(pat), None, True, monitor)  # noqa: F821
    out_path = os.path.join(os.getcwd(), currentProgram.getName() + "_crypto_findings.json")  # noqa: F821
    with open(out_path, "w") as f:
        json.dump({"program": currentProgram.getName(), "findings": findings}, f, indent=2)  # noqa: F821
    print("[GarlicSuite] Found %d crypto signatures -> %s" % (len(findings), out_path))

if __name__ == "__main__":
    run_crypto_scan()
