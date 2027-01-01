# Install Alch3myOS 1.1 on the Pixel 10 Pro XL (mustang)

## Clean install (from stock or another ROM)

This wipes the phone, so back everything up first. Unlocking the bootloader erases it too.

1. Get the latest [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) (adb and fastboot), and download **Alch3myOS-1.1-mustang-OFFICIAL-20261231-1517.zip** and the .img files next to it.
2. Be on the stock build this ROM is based on: **CP2A.260805.005**. If your phone isn't, flash it first with the [Android Flash Tool](https://flash.android.com/build/15828068?target=mustang-user&signed) or the [factory image](https://dl.google.com/dl/android/aosp/mustang-cp2a.260805.005-factory-1be14b0e.zip).
3. Unlock the bootloader: Settings > About phone > tap Build number 7 times, then Developer options > turn on OEM unlocking and USB debugging.
   ```
   adb reboot bootloader
   fastboot flashing unlock
   ```
4. Download **boot.img**, **init_boot.img**, **vendor_boot.img**, **dtbo.img** and **vendor_kernel_boot.img** from the release folder into one folder, open a terminal in that folder, and with the phone in the bootloader run:
   ```
   fastboot flash --slot=all boot boot.img
   fastboot flash --slot=all init_boot init_boot.img
   fastboot flash --slot=all vendor_boot vendor_boot.img
   fastboot flash --slot=all dtbo dtbo.img
   fastboot flash --slot=all vendor_kernel_boot vendor_kernel_boot.img
   ```
   Don't skip vendor_kernel_boot: it has to match the kernel, or Wi-Fi and Bluetooth won't work.
5. With the volume keys choose **Recovery mode** and press power. In recovery: Factory reset > Format data/factory reset.
6. Choose Apply update > Apply from ADB, then on your computer:
   ```
   adb sideload Alch3myOS-1.1-mustang-OFFICIAL-20261231-1517.zip
   ```
   Stopping at 47% or "Total xfer: 1.00x" is normal. When it's done, choose Reboot system now.
7. The first boot takes a few minutes. Want root? Patch init_boot.img with Magisk and flash it.

## Updating from an older Alch3myOS build

No wipe needed: Settings > System > Updater, or sideload the new zip from recovery (step 6).

Stuck? Ask in the [Telegram group](https://t.me/Alch3myDiscussion) with your device, build and what you did.
