# Bad Update downloads go here (Xbox 360 only)

The builder's **Make the Bad Update stick** button does the README's "Bad Update, step 2" on any system (Linux too;
BadBuilder, which does the same, is a Windows program). Nothing here is included with this project: you download
each file yourself, once, from its own page, and put it in this folder **as downloaded** (a `.zip` or `.tar.gz`; an
unzipped folder works too). Download only from these pages.

0. **Only if the 360 isn't on dashboard 17559 yet** (Settings > System > Console Settings > System Info; Bad
   Update needs exactly 17559, the last one Microsoft made): Microsoft's own USB update,
   https://www.xbox.com/system-update-usb (the zip with the `$SystemUpdate` folder). The 360 installs it when the
   stick goes in; it can also update itself over Xbox Live instead.
1. **Bad Update:** https://github.com/grimdoomer/Xbox360BadUpdate/releases (newest release).
2. **XeUnshackle:** https://github.com/Byrom90/XeUnshackle/releases (newest release).
3. **Rock Band Blitz demo:** https://archive.org/download/rbblitz-trial
4. **XeLL Launch:** https://github.com/alex-free/xell-reloaded/releases (newest).
5. **Only if your 360 isn't a 360 E:** the older XeLL,
   https://github.com/Free60Project/Xell-reloaded/releases/download/v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz
   (if your browser unpacks the `.gz`, the `.tar` is fine too). On a 360 E, tick "360 E" in the builder instead.

Then, in the builder:

1. Format the USB stick **on the 360** (Settings > System > Storage, pick the stick, Y, Format). The builder never
   formats anything; it refuses a stick that isn't FAT32.
2. Plug the stick into this PC and set the 360's **USB stick folder** to it.
3. Press **Make the Bad Update stick**. It copies Bad Update's Rock Band Blitz files, XeUnshackle, the demo and XeLL
   Launch (into `Apps/XeLL Launch/`), swaps in the older XeLL on a non-E 360, and, when XeUnshackle's `launch.ini`
   is on the stick, makes XeLL Launch its default launch so XeLL starts by itself after Bad Update. It lists what it
   found and what is missing. Nothing on the stick is deleted.
4. Press **Copy to USB stick** (the oracle, `xenon.elf`), then follow the README: Bad Update, step 3.

Bad Update changes nothing permanently, and that is also its catch: **run it again every time the 360 is turned
on.**
