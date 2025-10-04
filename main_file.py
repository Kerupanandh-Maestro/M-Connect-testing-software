"""
Raspberry Pi Hardware Test Framework for ESP32 M-Connect Devices
"""
from datetime import datetime, timedelta
import serial, time, sqlite3, subprocess
import smbus2
import RPi.GPIO as GPIO
import spidev
import serial.tools.list_ports
import os

DB_FILE = "test_log.db"
SERIAL_PORT = None
BAUDRATE = 9600
TIMEOUT = 2
TEST_STRING = "%^&*()_-+=';:><.,?"

# ---------------- Safety Reset ----------------
GPIO.setwarnings(False)   # silence warnings
GPIO.cleanup()            # reset all pins to default state

#------------------exit gpio cleanup-------------

import atexit

def safe_cleanup():
    try:
        GPIO.cleanup()
        print("GPIO cleaned up safely")
    except Exception as e:
        print(f"Cleanup error: {e}")

atexit.register(safe_cleanup)

# ---------------- Serial Port ----------------
def port_connection():
    global SERIAL_PORT
    ports = serial.tools.list_ports.comports()
    for port in ports:
        if "ACM" in port.device:
            SERIAL_PORT = port.device
            return port.device

# ---------------- Database ----------------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS test_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mac VARCHAR(50),
            gpio TINYINT DEFAULT 2,
            relay TINYINT DEFAULT 2,
            uart TINYINT DEFAULT 2,
            spi TINYINT DEFAULT 2,
            i2c TINYINT DEFAULT 2,
            overall_status TINYINT DEFAULT 2,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS firmware_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mac VARCHAR(50) UNIQUE,
            flash_status TINYINT DEFAULT 1,
            flashed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    print("db along with c and conn is established")
    return c, conn

def check_firmware_log(mac, c):
    c.execute("SELECT flash_status FROM firmware_log WHERE mac=?", (mac,))
    row = c.fetchone()
    print("firmware log status :" + ("1" if row and row["flash_status"] == 1 else "0"))
    return row and row["flash_status"] == 1

def log_firmware_status(mac, conn):
    c = conn.cursor()
    c.execute("""
        INSERT INTO firmware_log (mac, flash_status)
        VALUES (?, 1)
        ON CONFLICT(mac) DO UPDATE SET
            flash_status = excluded.flash_status,
            flashed_at = CURRENT_TIMESTAMP
    """, (mac,))
    conn.commit()
    print("logged frimware status to the db")

# ---------------- Firmware ----------------
FRIMWARE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "")  # current folder

def flash_firmware(port, firmware_path=FRIMWARE_FILE, baud=9600):

    try:
        # Erase flash
        print("Erasing flash...")
        subprocess.run(
            ["esptool.py", "--port", port, "erase_flash"],
            check=True
        )

        time.sleep(2)  

        # Firmware files
        fw_files = [
            "Mconnect_Code.ino.bootloader.bin",
            "Mconnect_Code.ino.partitions.bin",
            "Mconnect_Code.ino.bin"
        ]

        # Check files exist
        for f in fw_files:
            full_path = os.path.join(firmware_path, f)
            if not os.path.isfile(full_path):
                print(f"[ERROR] Missing firmware file: {full_path}")
                return 0

        # Build flash command
        cmd = [
            "python3", "-m", "esptool",
            "--chip", "esp32s3",
            "--port", port,
            "--baud", str(baud),
            "write_flash", "-z",
            "0x0000", os.path.join(firmware_path, fw_files[0]),
            "0x8000", os.path.join(firmware_path, fw_files[1]),
            "0x10000", os.path.join(firmware_path, fw_files[2])
        ]

        print("[INFO] Flashing firmware, please wait...")
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        print(result.stdout)
        print("[SUCCESS] Firmware flashed successfully ✅")
        time.sleep(1)
        return 1
    except subprocess.CalledProcessError as e:
        print("[ERROR] Flash failed! CalledProcessError:")
        print(e.stderr)
        return 0
    except FileNotFoundError as e:
        print("[ERROR] esptool.py not found! Try 'python3 -m esptool'")
        print(e)
        return 0
    except Exception as e:
        print("[ERROR] Unexpected error during flash:")
        print(e)
        return 0
# ---------------- Serial ----------------
def init_serial(port=None, baud=BAUDRATE, timeout=TIMEOUT):
    if port is None:
        port = port_connection()  # re-scan available ports
        if not port:
            print("No serial port found")
            return None

    try:
        ser = serial.Serial(port=port, baudrate=baud, timeout=timeout)
        time.sleep(1)
        ser.dtr = False
        ser.rts = False
        print(f"Serial connection established on {port}")
        return ser
    except serial.SerialException:
        print(f"Serial connection could not be established on {port}")
        return None

def get_mac_address(ser):
    ser.write(b"GET_MAC\n")
    time.sleep(0.2)
    for _ in range(15):
        line = ser.readline().decode().strip()
        if line.startswith("MAC:"):
            parts = line.split(":")
            print("mac addr obtained")
            return ":".join(parts[1:])
    print("mac addr not obtained")       
    return None

# ---------------- Tests ----------------

# ---------------- Relay Test ----------------
RELAY_PINS = [24, 23]  # GPIO Pins
PATTERNS = {"00", "01", "10"}
TIMEOUT = 5  # seconds per iteration
ITERATIONS = 3
def test_relay(ser):
    """Check relay patterns for 3 iterations (safe polling fallback)"""
    GPIO.cleanup()
    GPIO.setmode(GPIO.BCM)
    for pin in RELAY_PINS:
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)

    overall_pass = True

    for iter_num in range(1, ITERATIONS + 1):
        if not overall_pass:
            break
        print(f"\n--- Iteration {iter_num} ---")
        start_time = time.time()
        seen_patterns = set()
        last_pattern = None
        ser.write(b"RELAY\n")
        time.sleep(0.2)

        while True:
            states = [str(GPIO.input(pin)) for pin in RELAY_PINS]
            pattern = ''.join(states)

            if pattern != last_pattern:
                seen_patterns.add(pattern)
                print(f"Relay states: {pattern} | Seen so far: {seen_patterns}")
                last_pattern = pattern

            if seen_patterns == PATTERNS:
                print("✅ All patterns observed in this iteration.")
                break

            if time.time() - start_time > TIMEOUT:
                missing = PATTERNS - seen_patterns
                print(f"❌ Timeout! Missing patterns: {missing}.")
                overall_pass = False
                break

            time.sleep(0.01) 

        time.sleep(1)  

    GPIO.cleanup()
    return 1 if overall_pass else 0

# ---------------- GPIO Test ----------------
GPIO_PINS = [4, 17, 27, 22, 5, 6, 26, 16]
def test_gpio(ser, gpio_pins = GPIO_PINS):
    print(f"\n--- GPIO Test on ESP32 ({gpio_pins} Pins) ---")
    pass_all = True

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)

    for pin in gpio_pins:
        GPIO.setup(pin, GPIO.OUT)
        GPIO.output(pin, GPIO.LOW)

    for index, pin in enumerate(gpio_pins):
        for p in gpio_pins:
            GPIO.output(p, GPIO.LOW)

        GPIO.output(pin, GPIO.HIGH)
        time.sleep(0.2)  # reduced from 1.0

        ser.write(b"GPIO\n")
        time.sleep(0.1)  # reduced from 0.2

        serial_response = ser.readline().decode().strip()
        if len(serial_response) != len(gpio_pins) or not set(serial_response).issubset({'0','1'}):
            print(f"[ERROR] Invalid response from ESP: '{serial_response}'")
            pass_all = False
            continue

        response_bit = serial_response[index]
        print(f"Pin={pin}, Index={index}, BitResponse={response_bit}, FullResponse={serial_response}")

        if response_bit == '1' and serial_response.count('1') == 1:
            print(f"[PASS] GPIO {pin} of index {index}")
        else:
            print(f"[FAIL] GPIO {pin} of index {index}")
            pass_all = False

    for pin in gpio_pins:
        GPIO.output(pin, GPIO.LOW)
    GPIO.cleanup()

    return 1 if pass_all else 0


# ---------------- GPIO Test ----------------
PORTS = {"UART0":"/dev/serial0","UART1":"/dev/ttyAMA5"}
def test_uart(ser):
    status = 1
    for uart, port in PORTS.items():
        try:
            uart_ser = serial.Serial(port, 9600, timeout=1)
            ser.write(f"{uart}\n".encode())
            uart_ser.write((TEST_STRING+"\n").encode())
            resp = uart_ser.readline().decode().strip()
            uart_ser.close()
            print(f"{uart} REQUEST: {TEST_STRING}    RESPONSE: {resp}")
            if not resp.startswith(f"{uart}_OK:") or resp.split(":",1)[1].strip() != TEST_STRING:
                status = 0
        except:
            status = 0
    return status

# ---------------- SPI Test ----------------
def test_spi(ser):
    test_str = "Hello_from_RPI"
    BUF_SIZE = 64
    try:
        spi = spidev.SpiDev()
        spi.open(0, 0)
        spi.max_speed_hz = 1000000
        spi.mode = 0
        print("spi port is opened")
    except:
        print("SPI port is not open")
        return 0

    status = 0
    for i in range(4):
        tx = [ord(c) for c in test_str.ljust(BUF_SIZE, "\0")]
        print("tx sent")

        time.sleep(0.02) 
        rx2 = spi.xfer2(tx)
        spi_received = ''.join(chr(b) for b in rx2 if b != 0)
        print(f"ESP32 says: {spi_received}")

        if spi_received == test_str:
            print(f"[PASS] Iteration {i+1}: SPI reply confirmed")
            status = 1
            break
        else:
            print(f"[FAIL] Iteration {i+1}: SPI reply mismatch")

        time.sleep(0.2) 

    spi.close()
    if status:
        print("[FINAL RESULT] PASS ✅")
    else:
        print("[FINAL RESULT] FAIL ❌")
    return status

# ---------------- I2C Test ----------------
I2C_ADDR = 0x08 
bus = smbus2.SMBus(1) 
MAX_BYTES = 32
def test_i2c(ser, max_retries=20):
    try:
        ser.write(b"I2C\n")
        data = list(TEST_STRING.encode())

        for attempt in range(1, max_retries + 1):
            bus.write_i2c_block_data(I2C_ADDR, 0x00, data)
            time.sleep(0.1) 

            resp = bus.read_i2c_block_data(I2C_ADDR, 0x00, MAX_BYTES)

            resp_str = "".join(chr(b) for b in resp if b != 0).strip()

            if resp_str:
                print(f"[I2C Attempt {attempt}] EXPECTED: I2C_OK:{TEST_STRING}   RESPONSE: {resp_str}")
            else:
                print(f"[I2C Attempt {attempt}] EXPECTED: I2C_OK:Hello_From_ESP32-S3    RESPONSE: [EMPTY]")

            if resp_str.startswith("I2C_OK:") and resp_str[7:] == "Hello_From_ESP32-S3":
                return 1  

        return 0

    except Exception as e:
        print(f"[I2C ERROR] {e}")
        return 0


# ---------------- Logging ----------------
def log_result(c, conn, mac, gpio, relay, uart, spi, i2c):
    """
    Save individual test results and overall status to SQLite.
    
    overall = 1 → all tests passed
    overall = 0 → any test failed
    """
    try:
        overall = 1 if all([gpio, relay, uart, spi, i2c]) else 0
        c.execute("""
            INSERT INTO test_records (mac, gpio, relay, uart, spi, i2c, overall_status)
            VALUES (?,?,?,?,?,?,?)
        """, (mac, gpio, relay, uart, spi, i2c, overall))
        conn.commit()
        print("Test results logged successfully")
    except Exception as e:
        print(f"[Logging Error] Could not save test result: {e}")

# ---------------- Fetching the latest test result ----------------
def view_last_log(mac, c):
    c.execute(
        "SELECT * FROM test_records WHERE mac=? ORDER BY created_at DESC LIMIT 1",
        (mac,)
    )
    result = c.fetchone()
    if result:
        utc_time = result["created_at"]
        local_time = datetime.strptime(utc_time, "%Y-%m-%d %H:%M:%S") \
                           + timedelta(hours=5, minutes=30)  # adjust for IST
        return f'Last Test : {"PASS" if result["overall_status"] == 1 else "FAIL"}  Tested At : {local_time.strftime("%Y-%m-%d %H:%M:%S")}'
    else:
        return "No record found for this device"

# ---------------- cleaner function for default data's ----------------
def cleaner(ser):
    while ser.in_waiting:
        try:
            line = ser.readline().decode(errors="ignore").strip()
            print(f"Discarded: {line}") 
        except Exception:
            pass

# ---------------- Device Init ----------------
def device(serial_port):
    global SERIAL_PORT 
    SERIAL_PORT = serial_port
    c, conn = init_db()
    ser = init_serial()
    if not ser:
        return None, None, None, None, None
    mac = get_mac_address(ser)
    last_log = view_last_log(mac, c)
    print (last_log)
    return c, conn, ser, mac, last_log
