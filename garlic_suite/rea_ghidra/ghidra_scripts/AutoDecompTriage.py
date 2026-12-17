# Automated Ghidra Headless/GUI Triage: Engine Detection, High-Risk Math/Carry Tagging & JSONL Export
# @category GarlicSuite
# @menupath GarlicSuite.Auto Decomp Triage
import json
import os

HIGH_RISK_MNEMONICS = {
    "addc", "adde", "subfc", "subfe", "addic", "subfic", "addme", "addze", "subfme", "subfze",
    "rlwinm.", "rlwnm.", "vpkd3d", "vupkd3d", "fmadd", "fmsub", "fsin", "fcos", "fpatan",
    "madd.s", "fmac", "fcvtzs",
}

def run_ghidra_triage():
    # Runs inside Ghidra Jython/PyGhidra; safe no-op message if invoked outside Ghidra
    if "currentProgram" not in globals():
        print("Run inside Ghidra Script Manager or analyzeHeadless -postScript AutoDecompTriage.py")
        return
    prog = currentProgram  # noqa: F821
    fm = prog.getFunctionManager()
    listing = prog.getListing()
    out_rows = []
    for fn in fm.getFunctions(True):
        risky = set()
        ins_count = 0
        it = listing.getInstructions(fn.getBody(), True)
        while it.hasNext():
            ins = it.next()
            ins_count += 1
            mn = ins.getMnemonicString().lower()
            if mn in HIGH_RISK_MNEMONICS:
                risky.add(mn)
        out_rows.append({
            "name": fn.getName(),
            "entry": str(fn.getEntryPoint()),
            "size_bytes": int(fn.getBody().getNumAddresses()),
            "instructions": ins_count,
            "escalate_to_oracle": sorted(risky),
        })
    out_path = os.path.join(os.getcwd(), prog.getName() + "_garlic_triage.jsonl")
    with open(out_path, "w") as f:
        for r in out_rows:
            f.write(json.dumps(r) + "\n")
    print("[GarlicSuite] Exported %d functions to %s" % (len(out_rows), out_path))

if __name__ == "__main__":
    run_ghidra_triage()
