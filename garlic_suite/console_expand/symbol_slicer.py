"""Token-Budgeted Symbol & Xref Context Slicer (<=1,500 tokens for 4K-8K PS4/Local LLMs) + ReXGlue TOML Exporter."""
from __future__ import annotations

import argparse
from typing import Any


class SymbolSlicerEngine:
    """Keeps Ghidra/ReXGlue function slices strictly inside 4K-8K local LLM context limits."""

    def __init__(self, max_chars: int = 4800) -> None:
        self.max_chars = max_chars

    def build_slice(self, func_name: str, entry_hex: str, disasm_lines: list[str], callers: list[str], callees: list[str]) -> dict[str, Any]:
        header = f"FUNC {func_name} @ {entry_hex}\nCALLERS: {', '.join(callers[:8])}\nCALLEES: {', '.join(callees[:12])}\n---\n"
        body = []
        used = len(header)
        truncated = False
        for line in disasm_lines:
            if used + len(line) + 1 > self.max_chars:
                truncated = True
                break
            body.append(line)
            used += len(line) + 1
        return {
            "func_name": func_name,
            "entry": entry_hex,
            "chars": used,
            "est_tokens": max(1, used // 4),
            "truncated": truncated,
            "slice_text": header + "\n".join(body),
        }

    @staticmethod
    def export_rexglue_toml(functions: list[dict[str, Any]]) -> str:
        lines = ["[functions]"]
        for fn in sorted(functions, key=lambda x: int(str(x["entry"]), 16)):
            lines.append(f'"{fn["entry"]}" = {{ name = "{fn["name"]}", size = {int(fn["size"])} }}')
        return "\n".join(lines) + "\n"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Generate 4K-8K safe symbol slice & ReXGlue TOML.")
    p.parse_args()
    eng = SymbolSlicerEngine()
    print(eng.export_rexglue_toml([{"entry": "0x82001000", "name": "sub_82001000", "size": 96}]))
