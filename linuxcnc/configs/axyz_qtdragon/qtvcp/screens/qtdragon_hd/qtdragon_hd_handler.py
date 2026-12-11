# Local handler for AXYZ: subclasses the stock qtdragon_hd handler (LinuxCNC 2.9.4).
# Same improvements as the Phoenix router's handler, written as small overrides:
#   - GO TO ZERO button (relabeled laser toggle)
#   - blinking HOME ALL after the machine is turned on
#   - pendant macro-9 key starts the Touch Plate routine
#   - DRO starts in G54 (REL) mode, re-applied once after first homing
#   - file manager: double-click to enter folders, typed-path preview, Tab completion,
#     jump button opens its menu on a plain click
#   - middle mouse button pans the G-code preview
#   - old REF LASER button in the OFFSETS page (tooltip "Set laser crosshair
#     reference", shown as UNUSED) is now the VACUUM pump toggle; the OFFSETS
#     tab itself is left untouched
#   - tool 1 is auto-loaded when none is loaded (touch-off, pendant key, after homing);
#     tool 0 is remapped to tool 1; the tool display shows 1 while the controller reports T0
# Every customization is wrapped so a failure prints a message and the stock screen keeps working.
import os
import sys
import importlib
from PyQt5 import QtCore, QtWidgets
from qtvcp.core import Path, Status, Action, Qhal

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
QHAL = getattr(_stock, 'QHAL', None) or Qhal()


class PathTabCompleter:
    """Shell style Tab completion for a path QLineEdit.
    Tab key presses are routed here from processed_key_event__."""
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


def make_touchplate_pin(callback=None):
    """HAL input pin the pendant's macro-9 key is wired to (custom/postgui HAL)."""
    pin = QHAL.newpin("touchplate-start", QHAL.HAL_BIT, QHAL.HAL_IN)
    if callback is not None:
        pin.value_changed.connect(callback)
    return pin


class UserHandlerClass(HandlerClass):
    print('\nAXYZ local handler loaded (GO TO ZERO, HOME ALL blink, tool 1, touchplate pin, file manager, pan).\n')

    # ------------------------------------------------------------------ setup
    def init_pins(self):
        super().init_pins()
        # pendant macro-9 -> same as clicking the TOUCH PLATE button.
        # Must be created here: the stock __init__ calls init_pins() before the HAL
        # component is made ready; pins created later are rejected.
        try:
            make_touchplate_pin(self.touchplate_pin_changed)
        except Exception as e:
            print("AXYZ handler: touchplate-start pin failed: {}".format(e))

    def init_preferences(self):
        super().init_preferences()
        # Hard-code startup tool selection (loaded by the stock all_homed after first homing
        # when "Reload tool" is checked), instead of the saved 'Tool to load' preference.
        self.reload_tool = 1

    def initialized__(self):
        super().initialized__()
        QtCore.QTimer.singleShot(250, self.force_startup_tool_display)
        self._safe("GO TO ZERO setup", self._setup_goto_zero)
        self._safe("VACUUM button", self._setup_vacuum_button)
        self._safe("file manager setup", self._setup_filemanagers)
        self._safe("middle-mouse pan", self.configure_gcodegraphics_middle_pan)
        QtCore.QTimer.singleShot(200, self.apply_startup_dro_mode)

    def _safe(self, what, func, *args):
        try:
            func(*args)
        except Exception as e:
            print("AXYZ handler: {} failed: {}".format(what, e))

    def _setup_goto_zero(self):
        btn = self.w.btn_laser_on
        btn.setCheckable(False)
        btn.setChecked(False)
        # The stock button shows its "state strings" (LASER ON/OFF) and
        # ignores setText(), so set both strings (this also redraws it).
        btn.set_true_string("GO TO\nZERO")
        btn.set_false_string("GO TO\nZERO")
        btn.setText("GO TO\nZERO")
        btn.setToolTip("Raise Z to machine zero, then move to work X0 Y0")
        btn.clicked.connect(self.btn_goto_zero_clicked)

    def _setup_vacuum_button(self):
        # Repurpose the old REF LASER button in the OFFSETS page (the one that
        # was labeled UNUSED; tooltip "Set laser crosshair reference") as the
        # vacuum pump toggle. The OFFSETS tab itself (btn_offsets) is left
        # untouched, so the OFFSETS page still switches normally.
        # The button drives the same HAL pin as the USER tab's "Toggle Vacuum
        # Pump" button (qtdragon.vs-custom.vacuum-pump); no new pin.
        btn = self.w.btn_ref_laser
        try:
            btn.clicked.disconnect()   # drop the old laser-crosshair slot
        except Exception:
            pass
        btn.setCheckable(True)
        btn.setChecked(False)
        btn.setText("VACUUM")
        btn.setToolTip("Toggle the vacuum pump (only runs while the machine is on)")
        btn.toggled.connect(self.btn_vacuum_toggled)
        self._vacuum_btn = btn
        self._vs_vacuum_sync = None
        self._start_vacuum_blink()

    def _user_tab_vacuum_button(self):
        """The USER tab's "Toggle Vacuum Pump" button, if the embedded tab is loaded."""
        return self.w.btn_ref_laser.window().findChild(QtWidgets.QAbstractButton, "startVacuum")

    def btn_vacuum_toggled(self, state):
        # Drive the existing qtdragon.vs-custom.vacuum-pump pin that the USER
        # tab's "Toggle Vacuum Pump" button uses, and mirror its state here.
        # No new HAL pin and no extra OR gate are involved.
        state = bool(state)
        try:
            QHAL.setp("qtdragon.vs-custom.vacuum-pump", state)
        except Exception as e:
            print("AXYZ handler: vacuum pin write failed: {}".format(e))
        btn = self._user_tab_vacuum_button()
        if btn is not None and btn.isCheckable():
            if self._vs_vacuum_sync is not btn:
                try:
                    btn.toggled.connect(self._sync_vacuum_button)
                except Exception:
                    pass
                self._vs_vacuum_sync = btn
            if btn.isChecked() != state:
                btn.toggle()

    def _sync_vacuum_button(self, state):
        btn = getattr(self, "_vacuum_btn", None)
        if btn is None or btn.isChecked() == bool(state):
            return
        btn.blockSignals(True)
        try:
            btn.setChecked(bool(state))
        finally:
            btn.blockSignals(False)

    # ------------------------------------------------------------ VACUUM blink
    def _vacuum_blink_timer(self):
        t = getattr(self, '_vac_blink_timer', None)
        if t is None:
            self._vac_blink_state = False
            t = self._vac_blink_timer = QtCore.QTimer()
            t.setInterval(500)
            t.timeout.connect(self._toggle_vacuum_blink)
        return t

    def _start_vacuum_blink(self):
        try:
            if getattr(self, '_vacuum_btn', None) is None:
                return
            timer = self._vacuum_blink_timer()
            if timer.isActive():
                return
            self._vac_blink_state = False
            self._toggle_vacuum_blink()
            timer.start()
        except Exception as e:
            print("AXYZ handler: VACUUM blink failed: {}".format(e))

    def _stop_vacuum_blink(self):
        try:
            self._vacuum_blink_timer().stop()
            self._vac_blink_state = False
            btn = getattr(self, '_vacuum_btn', None)
            if btn is not None:
                btn.setStyleSheet('')
        except Exception as e:
            print("AXYZ handler: VACUUM blink stop failed: {}".format(e))

    def _toggle_vacuum_blink(self):
        try:
            running = bool(QHAL.getvalue("vacuum_and.out"))
        except Exception:
            running = False
        if not running:
            self._vac_blink_state = False
            btn = getattr(self, '_vacuum_btn', None)
            if btn is not None:
                btn.setStyleSheet('')
            return
        self._vac_blink_state = not self._vac_blink_state
        btn = getattr(self, '_vacuum_btn', None)
        if btn is None:
            return
        if self._vac_blink_state:
            btn.setStyleSheet('background-color: rgb(255, 0, 0); color: black;')
        else:
            btn.setStyleSheet('')

    def _setup_filemanagers(self):
        for fm in (self.w.filemanager, self.w.filemanager_usb):
            # require double click to enter a directory
            self._safe("double-click selection", fm.setDoubleClickSelection, True)
            self._safe("path entry", self.configure_filemanager_path_entry, fm)
            self._safe("jump button", self.configure_jump_button_left_click, fm)

    # -------------------------------------------- HOME ALL blink (see Phoenix)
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
        if state:
            QtCore.QTimer.singleShot(100, self.force_startup_tool_display)
            self._start_vacuum_blink()
        if state and not self.home_all:
            self._start_home_blink()
        else:
            self._stop_home_blink()
            self._stop_vacuum_blink()

    def all_homed(self, obj):
        first = getattr(self, 'first_turnon', False)
        super().all_homed(obj)
        self._stop_home_blink()
        if first:
            # retry once after first homing: early startup timing can race DRO updates
            QtCore.QTimer.singleShot(200, self.apply_startup_dro_mode)

    def btn_home_all_clicked(self, obj):
        self._stop_home_blink()
        super().btn_home_all_clicked(obj)

    # ------------------------------------------------------------ GO TO ZERO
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

    # ------------------------------------------------- pendant touch plate key
    def touchplate_pin_changed(self, state):
        # rising edge only; the routine needs the touchplate option enabled
        if not state:
            return
        if not self.w.btn_touchplate.isEnabled():
            self.add_status("Touchplate not enabled - macro-9 ignored", WARNING)
            return
        if STATUS.get_current_tool() == 0:
            self.add_status("No tool loaded - loading tool 1 (M61 Q1)")
            ACTION.CALL_MDI_WAIT("M61 Q1")
        if not STATUS.is_all_homed():
            self.add_status("Must be homed to perform tool touchoff", WARNING)
            return
        # pendant macro-9: run the touchplate routine directly, no OK/Cancel dialog
        self.touchoff("touchplate")

    # ------------------------------------------------------- tool 1 (see Phoenix)
    def btn_touchoff_clicked(self):
        if STATUS.get_current_tool() == 0:
            # tool numbers don't matter for touch-off: load tool 1 instead of refusing
            self.add_status("No tool loaded - loading tool 1 (M61 Q1)")
            ACTION.CALL_MDI_WAIT("M61 Q1")
        super().btn_touchoff_clicked()

    def _coerce_tool_number(self, tool):
        try:
            tool = int(tool)
        except (TypeError, ValueError):
            return 1
        return 1 if tool == 0 else tool

    def btn_m61_clicked(self):
        checked = self.w.tooloffsetview.get_checked_list()
        if len(checked) > 1:
            self.add_status("Select only 1 tool to load", 2)
        elif checked:
            selected_tool = int(checked[0])
            load_tool = self._coerce_tool_number(selected_tool)
            if selected_tool == 0:
                self.add_status("Tool 0 remapped to tool 1")
            else:
                self.add_status("Loaded tool {}".format(load_tool))
            ACTION.CALL_MDI("M61 Q{} G43".format(load_tool))
        else:
            self.add_status("No tool selected", WARNING)

    def force_startup_tool_display(self):
        try:
            try:
                current_tool = int(STATUS.get_current_tool())
            except (TypeError, ValueError):
                current_tool = 0
            # keep the display on tool 1 whenever the controller reports T0
            if current_tool == 0:
                self.w.lbl_tool_in_spindle.setText("1")
        except Exception as e:
            print("AXYZ handler: tool display failed: {}".format(e))

    def periodic_update(self):
        self.force_startup_tool_display()
        super().periodic_update()

    # --------------------------------------------------- startup DRO mode
    def apply_startup_dro_mode(self):
        # Phoenix's screen file selects G54 (REL) by default; axyz uses the stock screen
        # file, which selects ABS. Select REL here, then use click events (not setChecked
        # alone) because the DRO action handlers are signal-driven.
        try:
            self.w.actionbutton_rel.setChecked(True)
            self.w.actionbutton_abs.click()
            self.w.actionbutton_rel.click()
        except Exception as e:
            print("AXYZ handler: startup DRO mode failed: {}".format(e))

    # ------------------------------------------------------------ file manager
    def processed_key_event__(self, receiver, event, is_pressed, key, code, shift, cntrl):
        # Tab completion in file manager path entries
        if code == QtCore.Qt.Key_Tab:
            completer = getattr(receiver, 'tab_completer', None)
            if completer is not None:
                if is_pressed:
                    completer.complete()
                event.accept()
                return True
        return super().processed_key_event__(receiver, event, is_pressed, key, code, shift, cntrl)

    def configure_filemanager_path_entry(self, file_manager):
        path_line = getattr(file_manager, 'textLine', None)
        if path_line is None:
            return
        path_line.returnPressed.connect(
            lambda fm=file_manager: self.navigate_filemanager_to_typed_path(fm)
        )
        # show the typed directory as soon as it is a valid path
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
        # changing the view rewrites the entry with the normalized path,
        # so restore what the user typed and the cursor position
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
        # Detach the toolbutton menu to prevent long-press expansion.
        jump_button.setMenu(None)
        jump_button.setToolTip('Jump to User directory.\nClick for Options.')
        jump_button.clicked.connect(
            lambda checked=False, btn=jump_button, menu=jump_menu: menu.exec_(btn.mapToGlobal(btn.rect().bottomLeft()))
        )

    # ------------------------------------------------ middle-mouse pan (G-code view)
    def configure_gcodegraphics_middle_pan(self):
        viewer = self.w.gcodegraphics
        if getattr(viewer, '_middle_pan_patched', False):
            return

        original_press = viewer.mousePressEvent
        original_move = viewer.mouseMoveEvent
        original_release = viewer.mouseReleaseEvent

        def middle_pan_press(event):
            buttons = event.buttons()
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


class FallbackHandler(HandlerClass):
    """Stock behavior, plus the HAL pins custom_postgui.hal connects to, so LinuxCNC still starts."""
    def init_pins(self):
        super().init_pins()
        try:
            make_touchplate_pin()
        except Exception as e:
            print("AXYZ handler: fallback touchplate-start pin failed: {}".format(e))


def get_handlers(halcomp, widgets, paths):
    try:
        return [UserHandlerClass(halcomp, widgets, paths)]
    except Exception as e:
        print("AXYZ handler failed ({}); using stock handler".format(e))
        return [FallbackHandler(halcomp, widgets, paths)]
