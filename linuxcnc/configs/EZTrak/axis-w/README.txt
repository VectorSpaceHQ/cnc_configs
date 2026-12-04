axis-w: AXIS with touch-off that works on the encoder-only W (quill) axis.

AXIS Touch Off sends G10 L20, which offsets against the COMMANDED position. W has no
drive, so its command stays 0 while the DRO (POSITION_FEEDBACK = ACTUAL) follows the
encoder, leaving a non-zero DRO after touch-off. bin/axis is the stock LinuxCNC 2.8.2
/usr/bin/axis with touch_off_system() corrected by (actual - commanded) for any axis that
has TOUCHOFF_ACTUAL set in its [AXIS_x] INI section (EZTrak.ini sets it for [AXIS_W]).
Other axes are unchanged.

EZTrak.ini selects it with [DISPLAY] DISPLAY = <abs path>/axis-w/bin/axis. lib/ and share/
symlinks are required: axis finds its libraries relative to its own location.
Stock axis is the fallback: set DISPLAY = axis again.

Sim-tested 2026-12-04 (6/6 pass; stock axis 6/6 fail). Not yet tried on the real hardware.
Upstream equivalent: LinuxCNC pull/3324 (TOUCHOFF_ACTUAL, in 2.10, not 2.9.x or 2.8).
Source: ~/eztrak-w-follow/axis-patch/ on the Hermes host (diff against stock in new/ vs orig/).
