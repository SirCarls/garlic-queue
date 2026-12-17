<!-- local-llm-suite -->
# Run your own model on a Windows PC

Scripts that turn a Windows PC with an NVIDIA graphics card (6 GB is enough) into a model server that
garlic-queue, Cline or any OpenAI-compatible program can use, on that PC or from another one on your home network.
They download pinned, hash-checked files only, change nothing that can't be undone (`UNINSTALL.bat`) and keep
everything in this folder.

1. Copy this folder to `C:\Users\<you>\llm-suite` (not into OneDrive, Desktop or Documents: models are large).
2. Double-click **SETUP.bat**, wait for the downloads, and click **Yes** when Windows asks.
3. Double-click **START.bat** whenever you want the model on; close its window to turn it off.
4. Optional, once: close START and double-click **BENCH.bat**. It tries the models that fit this card on the same
   questions (hands-off, about 1 to 2 hours), and START uses the best one from then on.

Everything else (profiles, using it from another PC, using it beside a second server, undoing it) is in
[README-local-llm.md](README-local-llm.md). The key the setup makes (`secrets\api.key`) is yours: copy it only to
the computers that use this server, and never into a settings file or a shared folder. If it was ever pasted or
shown anywhere, double-click **ROTATE-KEY.bat**: it makes a new key, and the old copy stops working once START is
restarted. On a laptop, START runs only while it's plugged in and keeps the card cool by itself: from 76 C it slows the
model down a little (answers keep coming, only slower), and only at 82 C does it stop the model, wait until it's
under 74 C and start it again in a cooler mode. Other computers can read its heat (`/thermal.json`, with the key)
so garlic-queue sends questions to a cooler server first (`thermal_path`, garlic-queue README section 9e).
