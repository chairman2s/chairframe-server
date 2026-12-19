# ChairFrame boot splash

The boot animation that plays while the frame starts up, replacing the stock
Frameo one.

## Files

- `chairframe-logo.svg` — the ChairFrame logo (power wheelchair framed in a
  camera viewfinder, with wordmark). Source of the splash and the app icon.
- `make_logo.py` — renders the SVG and builds `bootanimation.zip`.
- `bootanimation.zip` — the built splash, exactly as flashed to the frame
  (sha256 `ea3cb30c…`). Android boot-animation format: `desc.txt` plus
  `part0/` (fade-in, plays once) and `part1/` (loading sweep, loops).

## Rebuilding

```sh
python3 make_logo.py        # needs rsvg-convert (librsvg) and Pillow
```

Re-running produces a byte-different but visually identical zip — the PNG
encoder isn't deterministic across versions. What matters is that it is a
valid STORED zip of **exactly 446633 bytes** (see below).

## Why exactly 446633 bytes

The frame's `/system` is a full ext4 filesystem with no allocatable free
blocks, so `bootanimation.zip` can only be replaced **in place** by a file of
the same size and block count. `make_logo.py` pads the zip with a stored
`zz_pad.bin` entry to match the stock file's size exactly.

## Flashing (offline, reversible)

The frame is a Rockchip RK3326 with a single `super` partition. The system is
reflashed offline so nothing on the device has to be writable:

1. Copy a pristine `super.img` backup to a working file.
2. Loop-mount its system region (offset 1048576) read-write.
3. Overwrite `/system/media/bootanimation.zip` in place with
   `dd conv=notrunc` (same size → same blocks; inode, owner, mode and the
   `u:object_r:system_file:s0` SELinux context are preserved).
4. `e2fsck -fn` the region to confirm it's clean.
5. In loader mode (`adb reboot loader`), `rkdeveloptool write-partition super
   <working.img>`, then `rkdeveloptool reboot`.

To revert, flash the pristine `super.img` back the same way.
