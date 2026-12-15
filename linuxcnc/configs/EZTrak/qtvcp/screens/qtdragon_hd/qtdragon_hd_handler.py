# Local handler for EZTrak QtDragon HD (LinuxCNC 2.9.10, python3).
# Subclasses the stock qtdragon_hd handler (loaded by path from the installed
# screen dir) and adds the axyz/Phoenix router improvements that make sense on
# EZTrak, plus EZTrak's encoder-only W (quill) axis handling:
#   - GO TO ZERO button (relabeled stock laser toggle): G90 then X0 Y0 in work
#     coordinates (no Z move: EZTrak Z homes in place, so machine Z0 is not a
#     known safe height; set GOTO_ZERO_SAFE_Z once a height is chosen)
#   - blinking HOME ALL after the machine is turned on until clicked/homed
#   - DRO starts in G54 (REL) mode, re-applied once after first homing
#   - middle mouse button pans the G-code preview
#   - file manager: typed path entry with Tab completion, left-click jump menu,
#     double-click to enter directories
#   - exit dialog wording "Do you want to Exit now?"
#   - W axis: stock 2.9 already adds the W row as 4th axis; zeroing W is
#     corrected by (actual - commanded) because G10 L20 offsets against the
#     commanded position while the DRO shows ACTUAL (W has no drive).
#   - W has no drive: its jog buttons and A-axis keyboard jog keys are disabled.
# Not ported: touch plate / tool sensor / vacuum / tool-1 auto-load (EZTrak has
# no probe or pump), shared linuxcnc.var + cnc-launch + idle logout (single user).
# Every customization is wrapped so a failure prints a message and the stock
# screen keeps working.
import importlib.util
import os
from PyQt5 import QtCore
from qtvcp.core import Path, Status, Action, Info

PATH = Path()
STATUS = Status()
ACTION = Action()
INFO = Info()

# Load the stock handler by file path (our file has the same basename).
_stock_path = os.path.join(PATH.SCREENDIR, 'qtdragon_hd', 'qtdragon_hd_handler.py')
_spec = importlib.util.spec_from_file_location('eztrak_stock_qtdragon_hd_handler', _stock_path)
_stock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_stock)
HandlerClass = _stock.HandlerClass
DEFAULT = getattr(_stock, 'DEFAULT', 0)
WARNING = getattr(_stock, 'WARNING', 1)
CRITICAL = getattr(_stock, 'CRITICAL', 2)

# GO TO ZERO moves X/Y only unless a machine-coordinate Z height is set here.
# EZTrak Z has no home switch (it homes where it stands), so machine Z0 is not
# a known safe height. Set e.g. GOTO_ZERO_SAFE_Z = 0.0 only after checking.
GOTO_ZERO_SAFE_Z = None

W_JOINT = 3          # joint number of W in [KINS] trivkins coordinates=XYZW
W_STAT_INDEX = 8     # stat.position / actual_position are indexed XYZABCUVW


def _w_gap_gcode_units():
    """(actual - commanded) W position in the current G20/G21 program units."""
    s = STATUS.stat
    s.poll()
    gap_mm = (s.actual_position[W_STAT_INDEX] - s.position[W_STAT_INDEX]) / s.linear_units
    return gap_mm if 210 in s.gcodes else gap_mm / 25.4


_orig_set_axis_origin = None
_w_origin_patched = False


def _set_axis_origin(axis, value):
    # Used by the ZERO button and the axis tool button's Zero/Set menu.
    if str(axis).upper() == 'W':
        try:
            value = value - _w_gap_gcode_units()
        except Exception as e:
            print("EZTrak handler: W gap correction failed ({}); using uncorrected origin".format(e))
    return _orig_set_axis_origin(axis, value)


def _install_w_origin_patch():
    global _orig_set_axis_origin, _w_origin_patched
    if _w_origin_patched:
        return
    _orig_set_axis_origin = ACTION.SET_AXIS_ORIGIN
    ACTION.SET_AXIS_ORIGIN = _set_axis_origin
    _w_origin_patched = True


class PathTabCompleter:
    """Shell style Tab completion for a path QLineEdit (same as Phoenix)."""
    def __init__(self, line_edit, status_callback=None, completed_callback=None):
        self.line_edit = line_edit
        self.status_callback = status_callback
        self.completed_callback = completed_callback
        line_edit.tab_completer = self

    def complete(self):
        text = self.line_edit.text()
        head, prefix = os.path.split(text)
        search_dir = os.path.expandvars(os.path.expanduser(head)) if head else os.getcwd()
        try:
            entries = os.listdir(search_dir)
        except OSError:
            return
        show_hidden = prefix.startswith('.')
        matches = sorted(e for e in entries
                         if e.startswith(prefix) and (show_hidden or not e.startswith('.')))
        if not matches:
            return
        common = os.path.commonprefix(matches)
        completed = os.path.join(head, common)
        if len(matches) == 1 and os.path.isdir(os.path.join(search_dir, common)):
            completed += os.sep
        self.line_edit.setText(completed)
        if self.completed_callback is not None:
            self.completed_callback(completed)
        if len(matches) > 1 and common == prefix and self.status_callback is not None:
            self.status_callback('  '.join(matches))


class UserHandlerClass(HandlerClass):
    print('\nEZTrak local handler loaded (W axis row, GO TO ZERO, HOME ALL blink, REL DRO, pan).\n')

    def __init__(self, halcomp, widgets, paths):
        HandlerClass.__init__(self, halcomp, widgets, paths)
        self.home_blink_state = False
        self.home_blink_timer = QtCore.QTimer()
        self.home_blink_timer.setInterval(500)
        self.home_blink_timer.timeout.connect(self.toggle_home_all_blink)

    def initialized__(self):
        HandlerClass.initialized__(self)
        self._safe("W axis setup", self._setup_w_axis)
        self._safe("GO TO ZERO setup", self._setup_goto_zero)
        self._safe("middle-mouse pan", self.configure_gcodegraphics_middle_pan)
        self._safe("exit dialog wording", self._setup_exit_dialog)
        QtCore.QTimer.singleShot(200, self.apply_startup_dro_mode)
        QtCore.QTimer.singleShot(2000, self.apply_startup_dro_mode)

    def _safe(self, what, func, *args):
        try:
            func(*args)
        except Exception as e:
            print("EZTrak handler: {} failed: {}".format(what, e))

    def init_widgets(self):
        HandlerClass.init_widgets(self)
        self._safe("file manager setup", self._configure_filemanagers)

    # ------------------------------------------------------------ file manager
    def _configure_filemanagers(self):
        for fm_name in ("filemanager", "filemanager_usb"):
            fm = getattr(self.w, fm_name, None)
            if fm is None:
                continue
            try:
                fm.setDoubleClickSelection(True)
            except Exception as e:
                print("EZTrak handler: {}.setDoubleClickSelection failed: {}".format(fm_name, e))
            self.configure_filemanager_path_entry(fm)
            self.configure_jump_button_left_click(fm)

    def configure_filemanager_path_entry(self, file_manager):
        path_line = getattr(file_manager, 'textLine', None)
        if path_line is None:
            return
        path_line.returnPressed.connect(
            lambda fm=file_manager: self.navigate_filemanager_to_typed_path(fm)
        )
        path_line.textEdited.connect(
            lambda text, fm=file_manager: self.preview_filemanager_typed_path(fm, text)
        )
        PathTabCompleter(path_line, self.add_status,
            lambda text, fm=file_manager: self.preview_filemanager_typed_path(fm, text))

    def preview_filemanager_typed_path(self, file_manager, text):
        raw_path = text.strip()
        if not raw_path:
            return
        typed_path = os.path.normpath(os.path.expandvars(os.path.expanduser(raw_path)))
        if not os.path.isdir(typed_path):
            return
        if typed_path == os.path.normpath(file_manager.model.rootPath()):
            return
        path_line = file_manager.textLine
        cursor = path_line.cursorPosition()
        file_manager.updateDirectoryView(typed_path, quiet=True)
        path_line.setText(text)
        path_line.setCursorPosition(cursor)

    def navigate_filemanager_to_typed_path(self, file_manager):
        path_line = getattr(file_manager, 'textLine', None)
        if path_line is None:
            return
        raw_path = path_line.text().strip()
        if not raw_path:
            return
        typed_path = os.path.normpath(os.path.expandvars(os.path.expanduser(raw_path)))
        if not os.path.isdir(typed_path):
            self.add_status("Directory not found: {}".format(typed_path), WARNING)
            return
        file_manager.updateDirectoryView(typed_path)

    def configure_jump_button_left_click(self, file_manager):
        jump_button = getattr(file_manager, 'jumpButton', None)
        jump_menu = getattr(file_manager, 'settingMenu', None)
        if jump_button is None or jump_menu is None:
            return
        jump_button.setMenu(None)
        jump_button.setToolTip('Jump to User directory.\nClick for Options.')
        jump_button.clicked.connect(
            lambda checked=False, btn=jump_button, menu=jump_menu: menu.exec_(btn.mapToGlobal(btn.rect().bottomLeft()))
        )

    def processed_key_event__(self, receiver, event, is_pressed, key, code, shift, cntrl):
        if code == QtCore.Qt.Key_Tab:
            completer = getattr(receiver, 'tab_completer', None)
            if completer is not None:
                if is_pressed:
                    completer.complete()
                event.accept()
                return True
        return HandlerClass.processed_key_event__(self, receiver, event, is_pressed, key, code, shift, cntrl)

    # ------------------------------------------------------------ W axis row
    def _setup_w_axis(self):
        if 'W' not in INFO.AVAILABLE_AXES:
            return
        # stock 2.9 already added the W row as 4th axis (dro_axis_4 etc.)
        # W has no drive: hide its jog buttons
        for name in ("plus_jogbutton_4", "minus_jogbutton_4"):
            try:
                self.w[name].hide()
            except Exception as e:
                print("EZTrak handler: hide {} failed: {}".format(name, e))
        try:
            self.w.action_zero_4.setToolTip("Zero axis W (quill), corrected for encoder-only axis")
        except Exception:
            pass
        _install_w_origin_patch()

    # W has no drive: keyboard A-jog keys must not jog it
    def on_keycall_APOS(self, event, state, shift, cntrl):
        pass

    def on_keycall_ANEG(self, event, state, shift, cntrl):
        pass

    # ------------------------------------------------------------ GO TO ZERO
    def _setup_goto_zero(self):
        btn = self.w.btn_laser_on
        btn.setCheckable(False)
        btn.setChecked(False)
        # stock button shows its state strings and ignores setText(); set both
        try:
            btn.set_true_string("GO TO\nZERO")
            btn.set_false_string("GO TO\nZERO")
        except Exception:
            pass
        btn.setText("GO TO\nZERO")
        btn.setToolTip("Move to work X0 Y0")
        btn.clicked.connect(self.btn_goto_zero_clicked)

    def btn_goto_zero_clicked(self, *args):
        if not STATUS.machine_is_on():
            self.add_status("Machine must be ON to go to zero", WARNING)
            return
        if not STATUS.is_all_homed():
            self.add_status("Must be homed to go to zero", WARNING)
            return
        ACTION.CALL_MDI("G90")
        if GOTO_ZERO_SAFE_Z is not None:
            self.add_status("Moving to work zero: Z to safe height, then X0 Y0")
            ACTION.CALL_MDI_WAIT("G53 G0 Z{}".format(GOTO_ZERO_SAFE_Z), 30)
        else:
            self.add_status("Moving to work zero: X0 Y0")
        ACTION.CALL_MDI_WAIT("G0 X0 Y0", 60)

    # ------------------------------------------------------- HOME ALL blink
    def start_home_all_blink(self):
        self.home_blink_state = False
        self.toggle_home_all_blink()
        self.home_blink_timer.start()

    def stop_home_all_blink(self):
        self.home_blink_timer.stop()
        self.home_blink_state = False
        try:
            self.w.btn_home_all.setStyleSheet('')
        except Exception:
            pass

    def toggle_home_all_blink(self):
        self.home_blink_state = not self.home_blink_state
        try:
            if self.home_blink_state:
                self.w.btn_home_all.setStyleSheet('background-color: rgb(255, 170, 0); color: black;')
            else:
                self.w.btn_home_all.setStyleSheet('')
        except Exception as e:
            print("EZTrak handler: HOME ALL blink failed: {}".format(e))

    def enable_onoff(self, state):
        HandlerClass.enable_onoff(self, state)
        if state and not self.home_all:
            self.start_home_all_blink()
        else:
            self.stop_home_all_blink()

    def all_homed(self, obj):
        first = getattr(self, 'first_turnon', False)
        HandlerClass.all_homed(self, obj)
        self.stop_home_all_blink()
        if first:
            # retry once after first homing: early startup timing can race DRO updates
            QtCore.QTimer.singleShot(200, self.apply_startup_dro_mode)

    def btn_home_all_clicked(self, obj):
        self.stop_home_all_blink()
        HandlerClass.btn_home_all_clicked(self, obj)

    # --------------------------------------------------- startup DRO mode
    def apply_startup_dro_mode(self):
        # stock screen file selects ABS; select G54/REL here. Use click events
        # (not setChecked alone) because the DRO action handlers are
        # signal-driven.
        try:
            self.w.actionbutton_abs.click()
            self.w.actionbutton_rel.click()
            STATUS.emit('dro-reference-change-request', 1)
            self.w.actionbutton_rel.setChecked(True)
        except Exception as e:
            print("EZTrak handler: startup DRO mode failed: {}".format(e))

    # ------------------------------------------------ middle-mouse pan
    def configure_gcodegraphics_middle_pan(self):
        viewer = self.w.gcodegraphics
        if getattr(viewer, '_middle_pan_patched', False):
            return
        original_press = viewer.mousePressEvent
        original_move = viewer.mouseMoveEvent
        original_release = viewer.mouseReleaseEvent

        def middle_pan_press(event):
            buttons = event.buttons()
            if buttons & QtCore.Qt.LeftButton and buttons & QtCore.Qt.MiddleButton:
                viewer._mousemoved = False
                viewer.recordMouse(event.pos().x(), event.pos().y())
                event.accept()
                return
            if buttons & QtCore.Qt.MiddleButton:
                viewer._mousemoved = False
                viewer.recordMouse(event.pos().x(), event.pos().y())
                event.accept()
                return
            original_press(event)

        def middle_pan_move(event):
            buttons = event.buttons()
            if buttons & QtCore.Qt.LeftButton and buttons & QtCore.Qt.MiddleButton:
                viewer._mousemoved = True
                if not viewer.cancel_rotate:
                    viewer.set_prime(event.pos().x(), event.pos().y())
                    viewer.rotateOrTranslate(event.pos().x(), event.pos().y())
                event.accept()
                return
            if buttons & QtCore.Qt.MiddleButton:
                viewer._mousemoved = True
                viewer.translateOrRotate(event.pos().x(), event.pos().y())
                event.accept()
                return
            original_move(event)

        def middle_pan_release(event):
            if event.button() & QtCore.Qt.MiddleButton:
                event.accept()
                return
            original_release(event)

        viewer.mousePressEvent = middle_pan_press
        viewer.mouseMoveEvent = middle_pan_move
        viewer.mouseReleaseEvent = middle_pan_release
        viewer._middle_pan_patched = True

    def _setup_exit_dialog(self):
        self.w.screen_options.shutdown_msg_title = 'Do you want to Exit now?'


def get_handlers(halcomp, widgets, paths):
    try:
        return [UserHandlerClass(halcomp, widgets, paths)]
    except Exception as e:
        print("EZTrak handler failed ({}); using stock handler".format(e))
        return [HandlerClass(halcomp, widgets, paths)]
