import os
import sys

try:
    from .local_decomp_tools import register_local_tools
    from .local_decomp_extras import register_extra_tools
    from .local_decomp_re import register_re_tools
except ImportError:  # pragma: no cover - supports standalone script execution
    from local_decomp_tools import register_local_tools
    from local_decomp_extras import register_extra_tools
    from local_decomp_re import register_re_tools


def resolve_target(target: str | None = None) -> str:
    """Resolve active console profile from argument, CLI --target, or DECOMP_TARGET env var."""
    if target:
        t = target.lower().strip()
    else:
        t = os.environ.get("DECOMP_TARGET", "all").lower().strip()
        for i, arg in enumerate(sys.argv):
            if arg == "--target" and i + 1 < len(sys.argv):
                t = sys.argv[i + 1].lower().strip()
            elif arg.startswith("--target="):
                t = arg.split("=", 1)[1].lower().strip()
    if t not in ("xbox", "xbox360", "all"):
        raise ValueError(f"Invalid DECOMP_TARGET '{t}': expected 'xbox', 'xbox360', or 'all'")
    return t


def register_all_decomp_tools(mcp, target: str | None = None) -> dict:
    """
    One-line registrar for your existing FastMCP bridge.
    - target='xbox':    Registers Original Xbox x86/x87 + shared tools (hides VMX128 & PPC tools).
    - target='xbox360': Registers Xbox 360 Xenon VMX128 + PPC + shared tools (hides x87 tool).
    - target='all':     Registers all 13 local tools.
    """
    active = resolve_target(target)
    tools = []
    tools.extend(register_local_tools(mcp, target=active))
    tools.extend(register_extra_tools(mcp, target=active))
    tools.extend(register_re_tools(mcp, target=active))
    return {"target": active, "tool_count": len(tools), "tools": tools}
