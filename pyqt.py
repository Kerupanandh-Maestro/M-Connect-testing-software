from PyQt6.QtWidgets import *
from PyQt6.QtGui import QColor, QFont, QPixmap, QMovie
from PyQt6.QtCore import QTimer, QThread, pyqtSignal, Qt
import sys, time
import main_file

# ----------------- GLOBALS -----------------
port_found = None
ser = None
mac = None
c = None
conn = None
all_buttons = []
pending_log = []           
flash_worker = None
test_worker = None
stack = None
page1 = None
page2 = None
test_functions = []
mac_label = None
last_log = None

# ----------------- POPUP FUNCTIONS -----------------
def pop_box(window, message):
    parent = window if isinstance(window, QWidget) else None
    msg_box = QMessageBox(parent)
    msg_box.setWindowTitle("Message")
    msg_box.setText(message)
    msg_box.setIcon(QMessageBox.Icon.Information)
    msg_box.setStandardButtons(QMessageBox.StandardButton.Ok)
    msg_box.setStyleSheet("""
    QLabel { min-width: 400px; font-size: 15pt; }
    QPushButton { min-width: 120px; min-height: 50px; font-size: 14pt; }
""")
    for child in msg_box.findChildren(QLabel):
        child.setWordWrap(True)
    if parent:
        msg_box.setFixedSize(400,200)
        parent_center = parent.frameGeometry().center()
        msg_center = msg_box.frameGeometry().center()
        msg_box.move(parent_center - msg_center)
    msg_box.exec()
def handle_error(window, message, retry_callback=None):
    msg_box = QMessageBox(window)
    msg_box.setWindowTitle("Error")
    msg_box.setText(message)
    msg_box.setIcon(QMessageBox.Icon.Critical)
    ok_btn = msg_box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
    retry_btn = None
    if retry_callback:
        retry_btn = msg_box.addButton("Retry", QMessageBox.ButtonRole.RejectRole)
    msg_box.exec()
    clicked = msg_box.clickedButton()
    if clicked == ok_btn:
        wipe_and_restart()
    elif retry_btn and clicked == retry_btn:
        retry_callback()

def save_confirm_box(window, save_callback, discard_callback):
    msg_box = QMessageBox(window)
    msg_box.setWindowTitle("Save Logs")
    msg_box.setText("Some tests were performed. Do you want to save the pending logs?")
    msg_box.setIcon(QMessageBox.Icon.Question)
    yes_btn = msg_box.addButton("Yes", QMessageBox.ButtonRole.YesRole)
    no_btn = msg_box.addButton("No", QMessageBox.ButtonRole.NoRole)
    msg_box.exec()
    clicked = msg_box.clickedButton()
    if clicked == yes_btn:
        save_callback()
    elif clicked == no_btn:
        discard_callback()

# ----------------- BUTTON STYLING -----------------
def style_button(btn, role="default"):
    styles = {
        "test":      ("#4CAF50", "#A5D6A7"),   # green
        "stop":      ("#F44336", "#EF9A9A"),   # red
        "exit":      ("#9E9E9E", "#616161"),   # grey
        "log":       ("#0D47A1", "#90CAF9"),   # blue
        "connect":   ("#FF9800", "#FFCC80"),   # orange
        "newtest":   ("#8BC34A", "#C5E1A5"),   # lime
        "retest":    ("#00BCD4", "#80DEEA"),   # cyan
    }
    bg, disabled_bg = styles.get(role, ("#E0E0E0", "#BDBDBD"))
    hover = "#616161" if role=="exit" else bg
    btn.setStyleSheet(f"""
        QPushButton {{
            background-color: {bg};
            color: white;
            font-weight: bold;
            padding: 10px;
            border-radius: 10px;
        }}
        QPushButton:disabled {{
            background-color: {disabled_bg};
        }}
        QPushButton:hover {{
            background-color: {hover};
        }}
    """)

# ----------------- SHARED FUNCTIONS -----------------
def set_all_buttons(enabled: bool):
    for btn in all_buttons:
        btn.setEnabled(enabled)

def wipe_and_restart():
    global flash_worker, test_worker, all_buttons, pending_log, page1, page2, c, conn, ser, mac, stack, last_log, port_found
    # 1) Stop threads
    try:
        if test_worker and test_worker.isRunning():
            test_worker.request_abort()
            test_worker.wait(2000)  # short timeout
        if flash_worker and flash_worker.isRunning():
            flash_worker.request_abort()
            flash_worker.wait(2000)
    except Exception as e:
        print("Error stopping workers:", e)

    flash_worker = None
    test_worker = None

    # 2) Close existing serial (avoid zombie USB power states)
    try:
        if ser and getattr(ser, "is_open", False):
            ser.close()
    except Exception as e:
        print("Error closing serial:", e)
    ser = None
    mac = None

    # 3) Clear pending state & UI
    pending_log.clear()
    all_buttons.clear()
    while stack.count() > 0:
        w = stack.widget(0)
        stack.removeWidget(w)
        w.deleteLater()

    # 4) Try to re-init device (non-blocking attempt). If fails, stay on page1.
    try:
        c, conn, new_ser, new_mac, last_log = main_file.device(port_found)
        # If device successfully opened, update; otherwise leave ser None and show connect.
        if new_ser:
            ser = new_ser
            mac = new_mac
            # close serial now — build_page1 will handle showing connect state
            try:
                ser.close()
                ser = None
            except Exception:
                ser = None
    except Exception as e:
        print("device() re-init failed:", e)

    # 5) Rebuild pages and set to connect page
    page1, connect_btn, new_test_button, re_test_button, message_label = build_page1(ser, mac)
    page2, test_all_btn, test_buttons, log_button = build_page2()
    stack.addWidget(page1)
    stack.addWidget(page2)
    all_buttons.extend([new_test_button, re_test_button, test_all_btn, log_button] + test_buttons)
    stack.setCurrentWidget(page1)
    set_all_buttons(True)


#--------------simuntanious serial check-------------

def ensure_connected(suppress_popup=False):
    """
    Quick synchronous guard used right before starting a test.
    Returns False and triggers UI reset if serial is gone.
    """
    global ser
    try:
        if not ser or not getattr(ser, "is_open", False):
            if not suppress_popup:
                pop_box(stack, "Device not connected. Please reconnect.")
            set_all_buttons(False)
            wipe_and_restart()
            return False
    except Exception:
        # on any unexpected serial object state, treat as disconnected
        if not suppress_popup:
            pop_box(stack, "Device not connected. Please reconnect.")
        set_all_buttons(False)
        wipe_and_restart()
        return False
    return True


def monitor_device():
    global ser
    if ser and not ser.is_open:
        print("[WARNING] Device disconnected mid-app")
        wipe_and_restart()

# ----------------- THREAD CLASS -----------------
class WorkerThread(QThread):
    progress = pyqtSignal(int, bool)
    done = pyqtSignal(bool)

    def __init__(self, task, funcs=None, flash=False):
        super().__init__()
        self.task = task
        self.funcs = funcs
        self.flash = flash
        self._abort = False

    def request_abort(self):
        self._abort = True

    def run(self):
        global pending_log, mac, port_found
        try:
            if self.task == "single":
                func, idx = self.funcs
                if self._abort:
                    self.done.emit(False); return
                # quick guard: check connected
                if not ensure_connected(suppress_popup=True):
                    self.done.emit(False); return
                status = bool(func(ser))
                self.progress.emit(idx, status)
                pending_log.append({"idx": idx, "status": status})
                self.done.emit(status)

            elif self.task == "all":
                # Save initial mac for comparison
                initial_mac = mac
                for idx, func in enumerate(self.funcs):
                    if self._abort:
                        self.done.emit(False)
                        return
                    # check device hasn't changed
                    try:
                        current_mac = main_file.get_mac_address(ser)
                    except Exception:
                        current_mac = None
                    if current_mac != initial_mac:
                        # device changed mid-run: abort and inform UI
                        print("[WorkerThread] device changed mid-run, aborting all tests")
                        self.done.emit(False)
                        return

                    status = bool(func(ser))
                    pending_log.append({"idx": idx, "status": status})
                    self.progress.emit(idx, status)
                    # short cooperative pause
                    for _ in range(5):
                        if self._abort:
                            self.done.emit(False); return
                        time.sleep(0.01)
                self.done.emit(True)

            elif self.task == "flash":
                # flash should ideally accept an abort callback in main_file
                status = main_file.flash_firmware(port=port_found)
                self.done.emit(status)
        except Exception as e:
            print("WorkerThread exception:", e)
            self.done.emit(False)


# ----------------- NAVIGATION -----------------
def navigateP2():
    global page2
    stack.setCurrentWidget(page2)
    set_all_buttons(True)

# ---------------- FLASH HANDLERS ----------------
def flash_firmware(message_label, new_test_button, re_test_button, port_found):
    message_label.show()
    new_test_button.hide()
    re_test_button.hide()
    set_all_buttons(False)
    message_label.setText("Flashing firmware...")
    global flash_worker
    flash_worker = WorkerThread("flash")
    def flash_done(status):
        if status:
            message_label.setText("Firmware flashed successfully")
            main_file.cleaner(ser)
            QTimer.singleShot(1500, lambda: [navigateP2(), set_all_buttons(True)])
        else:
            main_file.cleaner(ser)
            handle_error(
                page1, 
                "Firmware flashing failed. Retry or go back to home?",
                retry_callback=lambda: flash_firmware(message_label, new_test_button, re_test_button, port_found)
            )
    flash_worker.done.connect(flash_done)
    flash_worker.start()

def skip_flash(message_label, new_test_button, re_test_button):
    message_label.show()
    new_test_button.hide()
    re_test_button.hide()
    message_label.setText("Firmware flashing skipped")
    main_file.cleaner(ser)
    QTimer.singleShot(1500, lambda: (navigateP2(), set_all_buttons(True)))

# ----------------- PAGE 1 -----------------
def build_page1(ser=None, mac=None):
    global mac_label
    page1 = QWidget()
    layout1 = QVBoxLayout(page1)
    layout1.addSpacing(20)
    logo_label1 = QLabel()
    logo_label2 = QLabel()
    pixmap1 = QPixmap("/home/maestro/pytest/images/maestro.png")
    pixmap2 = QPixmap("/home/maestro/pytest/images/m-connect-devices.png")  
    logo_label1.setPixmap(pixmap1)
    logo_label2.setPixmap(pixmap2)
    logo_label1.setScaledContents(True)
    logo_label1.setFixedSize(200, 200)  # size you want
    logo_label2.setScaledContents(True)
    logo_label2.setFixedSize(500, 300)  # size you want
    logo_layout = QHBoxLayout()
    logo_layout.addWidget(logo_label1)
    logo_layout.addSpacing(50)
    logo_layout.addWidget(logo_label2)
    layout1.addLayout(logo_layout)
    layout1.addSpacing(150)
    title = QLabel("Plug in the device and click Connect")
    title.setFont(QFont("Arial", 26, QFont.Weight.Bold))
    title.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
    layout1.addWidget(title)

    connect_button = QPushButton("Connect")
    connect_button.setMinimumSize(500, 200)
    style_button(connect_button, "connect")
    connect_button.setFont(QFont("Arial", 50, QFont.Weight.Bold))
    connect_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    new_test_button = QPushButton("New Test")
    new_test_button.setMinimumSize(300, 200)
    style_button(new_test_button, "newtest")
    re_test_button = QPushButton("Re Test")
    re_test_button.setMinimumSize(300, 200)
    style_button(re_test_button, "retest")
    for btn in (new_test_button, re_test_button):
        btn.setFont(QFont("Arial", 40, QFont.Weight.Bold))
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        btn.hide()

    btn_layout = QHBoxLayout()
    btn_layout.addWidget(new_test_button)
    btn_layout.addSpacing(15)
    btn_layout.addWidget(re_test_button)

    message_label = QLabel()
    message_label.setFont(QFont("Arial", 26, QFont.Weight.Bold))
    message_label.setStyleSheet("font-weight:bold; color: #455A64;")
    message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    message_label.hide()

    layout1.addStretch()
    layout1.addWidget(connect_button, alignment=Qt.AlignmentFlag.AlignCenter)
    layout1.addLayout(btn_layout)
    layout1.addSpacing(200)
    layout1.addWidget(message_label)
    layout1.addStretch()
    page1.setLayout(layout1)

    def try_connect():
        global port_found, ser, mac, c, conn, mac_label, last_log
        try:
            port_found = main_file.port_connection()
            if not port_found:
                pop_box(page1, "No device found. Check the connection and try again.")
                return
            c, conn, ser, mac, last_log = main_file.device(port_found)
            if ser:
                title.setText("Device connected and ready to test")
                connect_button.hide()
                new_test_button.show()
                re_test_button.show()
            else:
                pop_box(page1, "No device found. Check the connection and try again.")
            if mac_label and mac:
                mac_label.setText(f"Device MAC: {mac}")
        except Exception as e:
            pop_box(page1, f"Error connecting to device: {e}")

    connect_button.clicked.connect(try_connect)
    new_test_button.clicked.connect(lambda: flash_firmware(message_label, new_test_button, re_test_button, port_found))
    re_test_button.clicked.connect(lambda: skip_flash(message_label, new_test_button, re_test_button))

    return page1, connect_button, new_test_button, re_test_button, message_label

# ----------------- PAGE 2 -----------------
def build_page2():
    global mac_label, test_functions, pending_log, c, conn, test_buttons
    page2 = QWidget()
    layout2 = QVBoxLayout(page2)
    layout2.addSpacing(20)
    mac_label = QLabel(f"Device MAC: Not Found")
    mac_label.setFont(QFont("Arial", 25, QFont.Weight.Bold))
    layout2.addWidget(mac_label)
    layout2.addSpacing(60)

    test_all_btn = QPushButton("Test All")
    test_all_btn.setFont(QFont("Arial", 40, QFont.Weight.Bold))
    test_all_btn.setMinimumSize(300, 150)
    style_button(test_all_btn, "test")
    layout2.addWidget(test_all_btn)
    layout2.addSpacing(80)

    exit_button = QPushButton("Exit")
    exit_button.setFont(QFont("Arial", 30, QFont.Weight.Bold))
    exit_button.setMinimumSize(200, 100)
    style_button(exit_button, "exit")

    log_button = QPushButton("Log")
    log_button.setFont(QFont("Arial", 30, QFont.Weight.Bold))
    log_button.setMinimumSize(200, 100)
    style_button(log_button, "log")

    table = QTableWidget(5, 2)
    table.setFixedHeight(680)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setFont(QFont("Arial", 25, QFont.Weight.Bold))
    table.verticalHeader().setDefaultSectionSize(125)
    table.setFont(QFont("Arial", 13))
    table.setHorizontalHeaderLabels(["Test", "Result"])
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setColumnWidth(0, 400)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
    table.horizontalHeader().setStyleSheet("""
    QHeaderView::section {
        background-color: #009688;
        color: white;
        padding: 5px;
        border: 1px solid black;
    }
    """)
    layout2.addWidget(table)
    layout2.addSpacing(100)

    btn_layout = QHBoxLayout()
    btn_layout.addWidget(exit_button)
    btn_layout.addSpacing(15)
    btn_layout.addWidget(log_button)
    layout2.addLayout(btn_layout)
    page2.setLayout(layout2)

    tests = ["GPIO", "RELAY", "UART", "I2C", "SPI"]
    test_buttons = [QPushButton(name) for name in tests]
    for i, btn in enumerate(test_buttons):
        font = btn.font()
        font.setPointSize(20)
        btn.setFont(font)
        table.setCellWidget(i, 0, btn)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    test_functions = [main_file.test_gpio, main_file.test_relay, main_file.test_uart, main_file.test_i2c,
                      main_file.test_spi]

    def result_item(status):
        item = QTableWidgetItem(status)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        font = item.font()
        font.setPointSize(20)
        item.setFont(font)
        if status == "PASS": item.setBackground(QColor("lightgreen"))
        elif status == "FAIL":
            item.setBackground(QColor("red"))
            item.setForeground(QColor("white"))
        else:
            item.setBackground(QColor("lightyellow"))
        return item

    # --- Single test handler ---
    def run_single_test(func, idx):
        global test_worker, mac
        if not ensure_connected():
            return
        set_all_buttons(False)
        table.setItem(idx, 1, result_item("PENDING"))
        try:
            test_worker = WorkerThread(task="single", funcs=(func, idx))
            test_worker.progress.connect(lambda i, status: table.setItem(i, 1, result_item("PASS" if status else "FAIL")))
            test_worker.done.connect(lambda _: set_all_buttons(True))
            test_worker.start()
        except Exception as e:
            handle_error(page2, f"Error running test '{test_buttons[idx].text()}': {e}", lambda: run_single_test(func, idx))

    # --- Test All / Stop ---
    def toggle_test_all():
        global test_worker, pending_log, mac
        if not ensure_connected():
            return
        if test_all_btn.text() == "Test All":
            pending_log.clear()
            set_all_buttons(False)
            test_all_btn.setEnabled(True)
            test_all_btn.setText("Stop")
            style_button(test_all_btn, "stop")
            for i in range(len(test_functions)):
                table.setItem(i, 1, result_item("PENDING"))
            try:
                test_worker = WorkerThread(task="all", funcs=test_functions)
                test_worker.progress.connect(lambda idx, status: table.setItem(idx, 1, result_item("PASS" if status else "FAIL")))
                test_worker.done.connect(lambda success: test_all_done(success))
                test_worker.start()
            except Exception as e:
                handle_error(page2, f"Error running all tests: {e}", toggle_test_all)
        else:
            if test_worker:
                test_worker.request_abort()
                test_all_btn.setEnabled(False)

    def test_all_done(success):
        test_all_btn.setText("Test All")
        style_button(test_all_btn, "test")
        test_all_btn.setEnabled(True)
        set_all_buttons(True)
        if success:
            results_map = {entry['idx']: 1 if entry['status'] else 0 for entry in pending_log}
            results_list = [results_map.get(i, 0) for i in range(len(test_functions))]
            try:
                main_file.log_result(c, conn, mac, *results_list)
                pending_log.clear()
            except Exception as e:
                pop_box(page2, f"Error saving results: {e}")
                return
            pop_box(page2, "All tests completed and log saved!")
        else:
            pop_box(page2, "Test stopped early. Partial results are kept until exit (you can save then).")

    # --- Exit handling ---
    def do_exit():
        global test_worker, flash_worker
        if test_worker and test_worker.isRunning():
            test_worker.request_abort()
            test_worker.wait()
        if flash_worker and flash_worker.isRunning():
            flash_worker.request_abort()
            flash_worker.wait()
        set_all_buttons(False)

        def do_save():
            try:
                results_map = {entry['idx']: 1 if entry['status'] else 0 for entry in pending_log}
                results_list = [results_map.get(i, 0) for i in range(len(test_functions))]
                main_file.log_result(c, conn, mac, *results_list)
            except Exception as e:
                pop_box(page2, f"Error saving results: {e}")
            pending_log.clear()
            wipe_and_restart()

        def do_discard():
            pending_log.clear()
            wipe_and_restart()

        if pending_log:
            save_confirm_box(page2, do_save, do_discard)
        else:
            wipe_and_restart()

    for idx, func in enumerate(test_functions):
        test_buttons[idx].clicked.connect(lambda checked=False, f=func, i=idx: run_single_test(f, i))
    test_all_btn.clicked.connect(toggle_test_all)
    log_button.clicked.connect(lambda: pop_box(page2, last_log))
    exit_button.clicked.connect(do_exit)

    return page2, test_all_btn, test_buttons, log_button

# ----------------- MAIN -----------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = QWidget()
    window.setWindowTitle("M-Connect Test Framework")
    stack = QStackedWidget()
    # create a QTimer that repeats every 2000 ms to monitor device state
    monitor_timer = QTimer()
    monitor_timer.setInterval(2000)
    monitor_timer.timeout.connect(monitor_device)
    monitor_timer.start()


    page1, connect_btn, new_test_button, re_test_button, message_label = build_page1()
    page2, test_all_btn, test_buttons, log_button = build_page2()

    stack.addWidget(page1)
    stack.addWidget(page2)
    all_buttons = [new_test_button, re_test_button, test_all_btn, log_button] + test_buttons

    main_layout = QVBoxLayout(window)
    main_layout.addWidget(stack)
    window.setLayout(main_layout)
    window.setFixedSize(720, 1280)
    window.show()
    sys.exit(app.exec())
