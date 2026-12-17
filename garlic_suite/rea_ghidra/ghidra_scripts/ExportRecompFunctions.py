# Export Ghidra Functions to ReXGlue TOML + PS2Recomp CSV + Generic JSONL
# @category GarlicSuite
# @menupath GarlicSuite.Export Recomp Function Maps
import json
import os

def run_export():
    if "currentProgram" not in globals():
        print("Run inside Ghidra Script Manager or analyzeHeadless -postScript ExportRecompFunctions.py")
        return
    prog = currentProgram  # noqa: F821
    fm = prog.getFunctionManager()
    rows = []
    for fn in fm.getFunctions(True):
        rows.append({
            "entry": "0x" + str(fn.getEntryPoint()),
            "name": fn.getName(),
            "size": int(fn.getBody().getNumAddresses()),
        })
    base = os.path.join(os.getcwd(), prog.getName())
    with open(base + "_functions.toml", "w") as f:
        f.write("[functions]\n")
        for r in rows:
            f.write('"%s" = { name = "%s", size = %d }\n' % (r["entry"], r["name"], r["size"]))
    with open(base + "_functions.csv", "w") as f:
        f.write("entry,name,size\n")
        for r in rows:
            f.write("%s,%s,%d\n" % (r["entry"], r["name"], r["size"]))
    with open(base + "_functions.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print("[GarlicSuite] Exported %d functions (.toml/.csv/.jsonl) with base %s" % (len(rows), base))

if __name__ == "__main__":
    run_export()
