// Saves every function's decompiled C as its own text file, ready for garlic-queue (one function per file).
// Writes only into the folder you choose; it never changes the program or the Ghidra project.
//
// In Ghidra's window:  Window -> Script Manager -> (Script Directories: add this folder) -> run
//                      ExportFunctionsToFiles; it asks for the output folder.
// Without the window:  analyzeHeadless <project folder> <project name> -process <program name> -noanalysis
//                      -scriptPath <this folder> -postScript ExportFunctionsToFiles.java <output folder> [max chars]
//
// Arguments (headless): 1. output folder  2. optional: largest function to export, in characters (0 = all).
// Functions bigger than that are listed in too-large.txt instead, so nothing is too big for a small model.
// Part of garlic-queue, MIT license. Uses only Ghidra's public scripting API.
//@category garlic-queue

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;

public class ExportFunctionsToFiles extends GhidraScript {

    private static final int DECOMPILE_TIMEOUT_SECONDS = 60;

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File folder = args.length > 0 ? new File(args[0])
                : askDirectory("Folder for the function files (one .c file per function)", "Export here");
        int maxChars = 0;
        if (args.length > 1) {
            try {
                maxChars = Math.max(0, Integer.parseInt(args[1].trim()));
            } catch (NumberFormatException e) {
                printerr("the size limit must be a whole number of characters, like 8000; got: " + args[1]);
                return;
            }
        }
        if (!folder.isDirectory() && !folder.mkdirs()) {
            printerr("could not create the folder " + folder);
            return;
        }

        DecompInterface decompiler = new DecompInterface();
        if (!decompiler.openProgram(currentProgram)) {
            printerr("the decompiler could not open this program: " + decompiler.getLastMessage());
            return;
        }
        int written = 0;
        int skipped = 0;
        List<String> tooLarge = new ArrayList<>();
        List<String> failed = new ArrayList<>();
        try {
            FunctionIterator functions = currentProgram.getFunctionManager().getFunctions(true);
            while (functions.hasNext() && !monitor.isCancelled()) {
                Function function = functions.next();
                if (function.isThunk() || function.isExternal()) {
                    skipped++;      // a jump to another function: nothing of its own to read
                    continue;
                }
                String label = function.getName() + " at " + function.getEntryPoint();
                monitor.setMessage("decompiling " + label);
                DecompileResults result = decompiler.decompileFunction(function, DECOMPILE_TIMEOUT_SECONDS, monitor);
                if (result == null || !result.decompileCompleted() || result.getDecompiledFunction() == null) {
                    failed.add(label);
                    continue;
                }
                String code = result.getDecompiledFunction().getC();
                if (maxChars > 0 && code.length() > maxChars) {
                    tooLarge.add(label + " (" + code.length() + " characters)");
                    continue;
                }
                // The address keeps names unique (two functions can share a name); Ghidra's own names such as
                // FUN_00401a2c already end in it. Unsafe characters become _.
                String name = safe(function.getName());
                String address = safe(function.getEntryPoint().toString());
                String fileName = (name.endsWith(address) ? name : name + "_" + address) + ".c";
                Files.writeString(new File(folder, fileName).toPath(), code, StandardCharsets.UTF_8);
                written++;
            }
        } finally {
            decompiler.dispose();
        }
        if (!tooLarge.isEmpty()) {
            Files.write(new File(folder, "too-large.txt").toPath(), tooLarge, StandardCharsets.UTF_8);
        }
        if (!failed.isEmpty()) {
            Files.write(new File(folder, "failed.txt").toPath(), failed, StandardCharsets.UTF_8);
        }
        println("wrote " + written + " function files to " + folder + "; skipped " + skipped
                + " thunks; too large " + tooLarge.size() + "; failed " + failed.size());
    }

    private static String safe(String text) {
        String cleaned = text.replaceAll("[^A-Za-z0-9_.-]", "_");
        return cleaned.length() > 100 ? cleaned.substring(0, 100) : cleaned;
    }
}
