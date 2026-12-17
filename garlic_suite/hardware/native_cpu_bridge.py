"""In-Process ctypes Bridge to Real Native Host Silicon (x87 CW, SSE2 MXCSR, rcpss/rsqrtss, EFLAGS, CPUID).

Automatically compiles `pc_oracle_core.c` into `.garlic_portable/native/` if a C compiler is present,
loads it via `ctypes`, and degrades cleanly to marked software fallback only when no compiler exists.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import platform
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any


class _NativeFlagsResult(ctypes.Structure):
    _fields_ = [
        ("res_u32", ctypes.c_uint32),
        ("carry", ctypes.c_uint32),
        ("overflow", ctypes.c_uint32),
        ("zero", ctypes.c_uint32),
        ("sign", ctypes.c_uint32),
    ]


class _NativeX87Result(ctypes.Structure):
    _fields_ = [
        ("result_f64", ctypes.c_double),
        ("result_bits", ctypes.c_uint64),
        ("cw_used", ctypes.c_uint16),
        ("sw_after", ctypes.c_uint16),
    ]


_X87_OPS = {"add": 0, "sub": 1, "mul": 2, "div": 3, "fsin": 4, "fcos": 5, "fpatan": 6}


class NativeCpuBridge:
    """Loads compiled native host x87/SSE2/EFLAGS C library via ctypes."""

    def __init__(self, suite_root: str | Path | None = None, *, auto_build: bool = True) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.src_path = self.suite_root / "garlic_suite" / "oracles" / "console_apps" / "pc_oracle_core.c"
        ext = ".dll" if platform.system().lower() == "windows" else ".so"
        self.lib_path = self.suite_root / ".garlic_portable" / "native" / f"libpc_oracle_core{ext}"
        self._lib: ctypes.CDLL | None = None
        self.build_error: str = ""
        if auto_build and not self.lib_path.is_file() and self.src_path.is_file():
            self.compile_library()
        if self.lib_path.is_file():
            self._load_library()

    def compile_library(self) -> bool:
        cc = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
        if not cc:
            self.build_error = "no_c_compiler_found"
            return False
        self.lib_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [cc, "-std=c99", "-O2", "-shared"]
        if platform.system().lower() != "windows":
            cmd.append("-fPIC")
        cmd.extend(["-Wall", "-Wextra", "-Werror", str(self.src_path), "-o", str(self.lib_path), "-lm"])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            self.build_error = r.stderr.strip() or f"exit_{r.returncode}"
            return False
        self.build_error = ""
        return True

    def _load_library(self) -> None:
        lib = ctypes.CDLL(str(self.lib_path))
        lib.native_cpu_vendor.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.native_cpu_vendor.restype = None
        lib.native_adc32.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        lib.native_adc32.restype = _NativeFlagsResult
        lib.native_sbb32.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        lib.native_sbb32.restype = _NativeFlagsResult
        lib.native_x87_eval.argtypes = [ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_uint16]
        lib.native_x87_eval.restype = _NativeX87Result
        lib.native_sse_cvttss2si.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        lib.native_sse_cvttss2si.restype = ctypes.c_int32
        lib.native_sse_approx_f32.argtypes = [ctypes.c_uint32, ctypes.c_int]
        lib.native_sse_approx_f32.restype = ctypes.c_uint32
        self._lib = lib

    @property
    def is_native_hardware(self) -> bool:
        return self._lib is not None

    def cpu_vendor(self) -> dict[str, Any]:
        if self._lib is None:
            return {"vendor": platform.processor() or platform.machine(), "hardware_status": "Not assessed (native lib not built)"}
        buf = ctypes.create_string_buffer(32)
        self._lib.native_cpu_vendor(buf, 32)
        return {"vendor": buf.value.decode("ascii", errors="replace"), "machine": platform.machine(), "hardware_status": "native_host_silicon"}

    def x87_eval(self, op: str, a: float, b: float = 0.0, cw_hex: int = 0x027F) -> dict[str, Any]:
        key = op.strip().lower()
        if key not in _X87_OPS:
            raise ValueError(f"Unsupported x87 op {op!r}. Allowed: {sorted(_X87_OPS)}")
        if self._lib is None:
            raise RuntimeError(f"Native x87 library unavailable ({self.build_error}); compile pc_oracle_core.c first.")
        r = self._lib.native_x87_eval(_X87_OPS[key], float(a), float(b), int(cw_hex) & 0xFFFF)
        return {
            "op": key,
            "result_f64": r.result_f64,
            "result_hex": f"0x{r.result_bits:016X}",
            "cw_used": f"0x{r.cw_used:04X}",
            "sw_after": f"0x{r.sw_after:04X}",
            "cpu_vendor": self.cpu_vendor()["vendor"],
            "hardware_status": "native_host_silicon",
        }

    def sse_cvttss2si(self, f32_val: float, mxcsr: int = 0x1F80) -> dict[str, Any]:
        bits = struct.unpack("<I", struct.pack("<f", float(f32_val)))[0]
        if self._lib is None:
            raise RuntimeError("Native SSE library unavailable.")
        iv = int(self._lib.native_sse_cvttss2si(bits, int(mxcsr) & 0xFFFF))
        return {
            "input_f32_hex": f"0x{bits:08X}",
            "mxcsr": f"0x{mxcsr & 0xFFFF:04X}",
            "result_i32": iv,
            "result_hex": f"0x{iv & 0xFFFFFFFF:08X}",
            "hardware_status": "native_host_silicon",
        }

    def sse_approx(self, f32_val: float, *, rsqrt: bool = False) -> dict[str, Any]:
        bits = struct.unpack("<I", struct.pack("<f", float(f32_val)))[0]
        if self._lib is None:
            raise RuntimeError("Native SSE library unavailable.")
        out_bits = int(self._lib.native_sse_approx_f32(bits, 1 if rsqrt else 0))
        out_val = struct.unpack("<f", struct.pack("<I", out_bits))[0]
        return {
            "op": "rsqrtss" if rsqrt else "rcpss",
            "input_hex": f"0x{bits:08X}",
            "result_f32": out_val,
            "result_hex": f"0x{out_bits:08X}",
            "cpu_vendor": self.cpu_vendor()["vendor"],
            "hardware_status": "native_host_silicon",
        }

    def eflags_adc_sbb(self, op: str, a: int, b: int, cin: int = 0) -> dict[str, Any]:
        if self._lib is None:
            raise RuntimeError("Native EFLAGS library unavailable.")
        fn = self._lib.native_sbb32 if op.lower() == "sbb32" else self._lib.native_adc32
        r = fn(int(a) & 0xFFFFFFFF, int(b) & 0xFFFFFFFF, 1 if cin else 0)
        return {
            "op": op.lower(),
            "res_u32": f"0x{r.res_u32:08X}",
            "cf": r.carry,
            "of": r.overflow,
            "zf": r.zero,
            "sf": r.sign,
            "hardware_status": "native_host_silicon",
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute real host silicon x87/SSE2/EFLAGS checks via ctypes.")
    parser.add_argument("--op", default="div", choices=sorted(_X87_OPS))
    parser.add_argument("--a", type=float, default=1.0)
    parser.add_argument("--b", type=float, default=3.0)
    parser.add_argument("--cw", default="0x027F")
    args = parser.parse_args(argv)
    br = NativeCpuBridge()
    print(json.dumps({
        "vendor": br.cpu_vendor(),
        "x87": br.x87_eval(args.op, args.a, args.b, int(args.cw, 16)),
        "sse_rcpss_3": br.sse_approx(3.0, rsqrt=False),
        "adc32": br.eflags_adc_sbb("adc32", 0xFFFFFFFF, 1, 0),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
