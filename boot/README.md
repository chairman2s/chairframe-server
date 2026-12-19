# ChairFrame on the frame's own screens

What the frame shows before the ChairFrame app starts, replacing Exibel's and
Frameo's branding:

1. **Power-on logo** — the "ChairFrame" wordmark U-Boot and the kernel show
   at power-on (was "exibel"). Lives in the `boot` partition. → `poweron/`
2. **Boot animation** — the ChairFrame logo fading in, then the drive wheel's
   hub spinning while Android starts (was Frameo's). Lives in `/system` on the
   `super` partition. → this folder

The app's launcher icon (`android/res/drawable-nodpi/icon.png`) is the same
badge, rendered from `badge.svg`.

## Files

- `badge.svg` — the framed power wheelchair (no text). Source of the app icon.
- `chairframe-logo.svg` — the badge plus the wordmark and tagline. Source of
  the boot animation. The drive wheel's hub is the group `id="hub"`; its
  rotation centre is in its `data-cx`/`data-cy` attributes.
- `make_logo.py` — builds `bootanimation.zip` from `chairframe-logo.svg`.
- `bootanimation.zip` — the boot animation, exactly as flashed to the frame
  (sha256 `56fb9b69…`).
- `poweron/wordmark.svg` — the power-on wordmark.
- `poweron/make_poweron.py` — builds `poweron/logo.bmp` and patches it into a
  stock `boot.img`.
- `poweron/logo.bmp` — the power-on logo, exactly as flashed.

## Boot animation

```sh
python3 make_logo.py        # needs rsvg-convert (librsvg) and Pillow
```

- 1280×800, the screen's own size (landscape, no rotation), white to the
  edges so there are no black bars.
- `part0` fades the logo in once; `part1` loops while Android boots. Each
  `part1` frame re-renders the SVG with only the hub rotated about its centre,
  so the chassis, tyre and footrest are pixel-identical in every frame and the
  wheel can't wobble. One full turn per loop, so the loop has no seam.
- Re-running gives a byte-different but visually identical zip (the PNG
  encoder isn't deterministic across versions). What matters is that it is a
  valid STORED zip of **exactly 446633 bytes**:

The frame's `/system` is a full ext4 filesystem with no allocatable free
blocks, so `bootanimation.zip` can only be replaced **in place** by a file of
the same size. `make_logo.py` picks the largest palette that fits and pads the
zip with a stored `zz_pad.bin` entry to match the stock file's size exactly.

### Flashing (offline, reversible)

The frame is a Rockchip RK3326 with no dm-verity, so `/system` is reflashed
offline:

1. Copy a pristine `super.img` backup to a working file.
2. Loop-mount its system region (offset 1048576) read-write.
3. Overwrite `/system/media/bootanimation.zip` in place with
   `dd conv=notrunc` (same size → same blocks; inode, owner, mode and the
   `u:object_r:system_file:s0` SELinux context are kept).
4. `e2fsck -fn` the region to confirm it's clean.
5. In loader mode (`adb reboot loader`), `rkdeveloptool write-partition super
   <working.img>`, then `rkdeveloptool reboot`.

## Power-on logo

```sh
cd poweron
python3 make_poweron.py bmp                                   # wordmark.svg -> logo.bmp
python3 make_poweron.py patch <stock boot.img> boot_chairframe.img
```

- The logo is two identical BMPs (`logo.bmp` for U-Boot, `logo_kernel.bmp`
  for the kernel) inside the Rockchip resource blob (`RSCE`), which is the
  boot image's second section.
- The panel scans out in portrait, so the BMP is 800×1280 and stored rotated
  90° clockwise. It is 8-bit with a 220-colour palette: exactly the stock
  entry size (1024934 bytes), so it is written in place and the resource
  table doesn't change.
- The boot header's `id` is a SHA-1 over kernel, ramdisk, resource and dtb.
  `patch` recomputes it, so the image stays self-consistent.

Flash with `rkdeveloptool write-partition boot boot_chairframe.img` in loader
mode. This frame's bootloader is unlocked (`ro.boot.flash.locked=0`,
verified-boot state orange) and vbmeta has verification disabled, so a
modified `boot` is accepted. If Android ever fails to boot, U-Boot drops into
rockusb (loader mode) by itself, so the stock `boot.img` can be flashed back
without adb.

## Undoing it

Flash the pristine `boot.img` and/or `super.img` from the firmware backup the
same way. Nothing else on the frame is touched by either change.
