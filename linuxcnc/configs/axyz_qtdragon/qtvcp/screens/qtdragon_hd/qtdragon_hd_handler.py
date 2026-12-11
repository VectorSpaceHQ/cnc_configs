# Local handler for AXYZ: subclasses the stock qtdragon_hd handler.
# Adds a GO TO ZERO button (relabeled laser toggle) and a blinking HOME ALL button
# after the machine is turned on (both same as the Phoenix router).
# If anything in the customization fails, the stock handler is used unchanged.
import sys
import importlib
from PyQt5 import QtCore
from qtvcp.core import Path, Status, Action

PATH = Path()
STATUS = Status()
ACTION = Action()

# load the stock handler so we can subclass it
sys.path.insert(0, PATH.SCREENDIR)
try:
    _stock = importlib.import_module("qtdragon_hd.qtdragon_hd_handler")
finally:
    sys.path.remove(PATH.SCREENDIR)
HandlerClass = _stock.HandlerClass
WARNING = getattr(_stock, 'WARNING', 1)


class UserHandlerClass(HandlerClass):
    print('\nAXYZ local handler (GO TO ZERO, HOME ALL blink) loaded.\n')

    def initialized__(self):
        super().initialized__()
        try:
            # the stock laser toggle is unused on this machine: relabel it
            btn = self.w.btn_laser_on
            btn.setCheckable(False)
            btn.setChecked(False)
            # The stock button shows its "state strings" (LASER ON/OFF) and
            # ignores setText(), so set both strings (this also redraws it).
            btn.set_true_string("GO TO\nZERO")
            btn.set_false_string("GO TO\nZERO")
            btn.setText("GO TO\nZERO")
            btn.setToolTip("Raise Z to machine zero, then move to work X0 Y0")
            self.w.btn_laser_on.clicked.connect(self.btn_goto_zero_clicked)
        except Exception as e:
            print("AXYZ handler: GO TO ZERO setup failed: {}".format(e))

    # --- blink HOME ALL after the machine is turned on, until homing starts ---
    def _blink_timer(self):
        t = getattr(self, '_home_blink_timer', None)
        if t is None:
            self._home_blink_state = False
            t = self._home_blink_timer = QtCore.QTimer()
            t.setInterval(500)
            t.timeout.connect(self._toggle_home_blink)
        return t

    def _start_home_blink(self):
        try:
            timer = self._blink_timer()   # create first: creation resets the state
            self._home_blink_state = False
            self._toggle_home_blink()
            timer.start()
        except Exception as e:
            print("AXYZ handler: HOME ALL blink failed: {}".format(e))

    def _stop_home_blink(self):
        try:
            self._blink_timer().stop()
            self._home_blink_state = False
            self.w.btn_home_all.setStyleSheet('')
        except Exception as e:
            print("AXYZ handler: HOME ALL blink stop failed: {}".format(e))

    def _toggle_home_blink(self):
        self._home_blink_state = not self._home_blink_state
        if self._home_blink_state:
            self.w.btn_home_all.setStyleSheet('background-color: rgb(255, 170, 0); color: black;')
        else:
            self.w.btn_home_all.setStyleSheet('')

    def enable_onoff(self, state):
        super().enable_onoff(state)
        if state and not self.home_all:
            self._start_home_blink()
        else:
            self._stop_home_blink()

    def all_homed(self, obj):
        super().all_homed(obj)
        self._stop_home_blink()

    def btn_home_all_clicked(self, obj):
        self._stop_home_blink()
        super().btn_home_all_clicked(obj)

    def btn_goto_zero_clicked(self, *args):
        if not STATUS.machine_is_on():
            self.add_status("Machine must be ON to go to zero", WARNING)
            return
        if not STATUS.is_all_homed():
            self.add_status("Must be homed to go to zero", WARNING)
            return
        self.add_status("Moving to work zero: Z up to safe height, then X0 Y0")
        ACTION.CALL_MDI("G90")
        ACTION.CALL_MDI_WAIT("G53 G0 Z0", 30)
        ACTION.CALL_MDI_WAIT("G0 X0 Y0", 60)


def get_handlers(halcomp, widgets, paths):
    try:
        return [UserHandlerClass(halcomp, widgets, paths)]
    except Exception as e:
        print("AXYZ handler failed ({}); using stock handler".format(e))
        return [HandlerClass(halcomp, widgets, paths)]
