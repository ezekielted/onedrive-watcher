import os
from dotenv import load_dotenv

load_dotenv()
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
import threading
import requests
import json
import sys
import ctypes
from datetime import datetime
import winreg
import win32event
import win32api
import winerror
import pystray
from PIL import Image, ImageDraw
import uuid
import paho.mqtt.client as mqtt
import logging
from logging.handlers import TimedRotatingFileHandler

# ------------------- Configuration -------------------
MQTT_USERNAME = os.getenv("MQTT_USERNAME")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD")

APP_NAME = "OneDriveWatcher"
WEBHOOK_URL = os.getenv("WEBHOOK_URL")
CONFIG_DIR = os.path.join(os.getenv('APPDATA'), APP_NAME)
CONFIG_FILE = os.path.join(CONFIG_DIR, 'config.json')
LOG_FILE = os.path.join(CONFIG_DIR, f'{APP_NAME}.log')
MUTEX_NAME = f"Global\\{APP_NAME}AppMutex"

# --- Private MQTT & Communication Configuration ---
MQTT_BROKER = os.getenv("MQTT_BROKER")
MQTT_PORT = int(os.getenv("MQTT_PORT", 1883))
MQTT_TOPIC = os.getenv("MQTT_TOPIC")

# --- Application State Variables ---
DEBOUNCE_SECONDS = 3
raw_events_buffer = []
raw_events_lock = threading.Lock()
consolidated_pending_events = {}
consolidated_events_lock = threading.Lock()
processed_event_ids = set()
processed_event_ids_lock = threading.Lock()

# --- NEW: Standard Logging Setup with Rotation ---
def setup_logging():
    """Configures a rotating log file handler."""
    if not os.path.exists(CONFIG_DIR):
        os.makedirs(CONFIG_DIR, exist_ok=True)
    
    # Get the root logger for the application
    logger = logging.getLogger(APP_NAME)
    logger.setLevel(logging.INFO) # Set the minimum level of messages to handle

    # Create a formatter to define the log message structure
    formatter = logging.Formatter(
        '[%(asctime)s.%(msecs)03d] [%(levelname)s] %(message)s', 
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # Create a TimedRotatingFileHandler
    # This will create a new log file at midnight every day
    # and will keep the last 7 log files (backupCount=7)
    file_handler = TimedRotatingFileHandler(
        LOG_FILE, 
        when='midnight', 
        interval=1, 
        backupCount=7, 
        encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    
    # Create a handler to also print logs to the console (standard output)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    # Add both handlers to the logger
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

# --- REVISED: Logging function now uses the standard logging module ---
def log_event(level, message):
    """Logs a message using the configured logger."""
    logger = logging.getLogger(APP_NAME)
    level = level.upper()

    if level == "INFO":
        logger.info(message)
    elif level == "ERROR":
        logger.error(message)
    elif level == "WARNING":
        logger.warning(message)
    elif level == "DEBUG":
        logger.debug(message)
    else: # Handle custom log levels like "MQTT", "WEBHOOK", etc. as INFO
        logger.info(f"[{level}] {message}")


# --- MQTT Communicator Class ---
class MQTTCommunicator:
    def __init__(self, broker, port, topic, pc_id):
        self.broker = broker
        self.port = port
        self.topic = topic
        self.pc_id = pc_id
        self.client = mqtt.Client(client_id=f"{APP_NAME}-{self.pc_id}", clean_session=False)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            log_event("MQTT", f"Connected to MQTT Broker at {self.broker} (Session Present: {flags.get('session present', 'N/A')})")
            self.client.subscribe(self.topic, qos=1)
            log_event("MQTT", f"Subscribed to topic with QoS 1: {self.topic}")
        elif rc == 5:
            log_event("error", "MQTT Connection Refused: Not authorized. Check username/password.")
        else:
            log_event("error", f"Failed to connect to MQTT, return code {rc}")

    def on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode())
            sender_pc_id = payload.get("origin_pc_id")
            if sender_pc_id == self.pc_id: return

            event_id = payload.get("event_id")
            if event_id:
                log_event("MQTT", f"Received claim for event '{event_id}' from PC '{sender_pc_id}'")
                with processed_event_ids_lock:
                    processed_event_ids.add(event_id)
        except Exception as e:
            log_event("error", f"Failed to process MQTT message: {e}")

    def connect(self):
        try:
            self.client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
            self.client.connect_async(self.broker, self.port, 60)
            self.client.loop_start()
            log_event("MQTT", "MQTT client loop started.")
        except Exception as e: log_event("error", f"MQTT connection failed: {e}")

    def publish_event_claim(self, event_id):
        payload = {
            "event_id": event_id,
            "origin_pc_id": self.pc_id,
            "timestamp": datetime.now().isoformat()
        }
        self.client.publish(self.topic, json.dumps(payload), qos=1)
        log_event("MQTT", f"Published claim for event (QoS=1): {event_id}")

# --- Global instance ---
mqtt_communicator = None

# --- Machine-Independent Event ID Generator ---
def generate_machine_independent_event_id(event_type, dest_path, root_path, src_path=None):
    try:
        relative_dest = os.path.relpath(dest_path, root_path).replace('\\', '/')
        if event_type == "moved" and src_path:
            relative_src = os.path.relpath(src_path, root_path).replace('\\', '/')
            return f"{event_type}:{relative_src}->{relative_dest}"
        return f"{event_type}:{relative_dest}"
    except Exception as e:
        log_event("error", f"Could not generate relative path for event ID: {e}. Falling back to basename.")
        return f"{event_type}:{os.path.basename(dest_path)}"

# --- Webhook Sender ---
def send_to_webhook(event_type, folder_name, full_path, pc_id):
    try:
        payload = {"event": event_type, "folder_name": folder_name, "path": full_path, "timestamp": datetime.now().isoformat(), "processed_by_pc_id": pc_id}
        log_event("WEBHOOK", f"Sending: {payload}")
        response = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        response.raise_for_status()
        log_event("WEBHOOK", f"Successfully sent: {payload}")
    except requests.RequestException as e: log_event("error", f"Failed to send webhook for {full_path}: {e}")

# --- Watchdog Event Handler ---
class FolderChangeHandler(FileSystemEventHandler):
    def on_moved(self, event):
        if event.is_directory:
            timestamp, norm_src_path, norm_dest_path = datetime.now(), os.path.normpath(event.src_path), os.path.normpath(event.dest_path)
            if norm_src_path == norm_dest_path: return
            log_event("RAW_EVENT", f"MOVED (dir): \"{norm_src_path}\" -> \"{norm_dest_path}\"")
            with raw_events_lock: raw_events_buffer.append({"timestamp": timestamp, "type": "moved", "src_path": norm_src_path, "dest_path": norm_dest_path})
    def on_modified(self, event):
        if event.is_directory:
            timestamp, norm_path = datetime.now(), os.path.normpath(event.src_path)
            log_event("RAW_EVENT", f"MODIFIED (dir): \"{norm_path}\"")
            with raw_events_lock: raw_events_buffer.append({"timestamp": timestamp, "type": "modified", "path": norm_path})

# --- Debounce Worker ---
def debounce_worker():
    config = load_config()
    root_folder_path = config.get("folder_path")
    if not root_folder_path:
        log_event("error", "Root folder path not found in config. Cannot generate relative IDs.")
        return

    while True:
        time.sleep(1)
        now = datetime.now()
        with raw_events_lock:
            current_raw_batch = list(raw_events_buffer)
            raw_events_buffer.clear()
        
        if current_raw_batch:
            log_event("DEBOUNCE", f"Processing {len(current_raw_batch)} raw events.")
            with consolidated_events_lock:
                for raw_event in current_raw_batch:
                    timestamp, event_type = raw_event["timestamp"], raw_event["type"]
                    if event_type == "moved":
                        src_path, dest_path = raw_event["src_path"], raw_event["dest_path"]
                        is_child_of_pending_move = any(
                            p["type"] == "moved" and dest_path.startswith(p_dest + os.sep)
                            for p_dest, p in consolidated_pending_events.items()
                        )
                        if is_child_of_pending_move:
                            log_event("DEBOUNCE", f"Ignoring child move: {dest_path}")
                            continue
                        if src_path in consolidated_pending_events:
                            entry = consolidated_pending_events.pop(src_path)
                            entry.update({"last_activity": timestamp, "confirmed_by_sync_activity": False})
                            consolidated_pending_events[dest_path] = entry
                            log_event("DEBOUNCE", f"Updated move: {src_path} -> {dest_path}")
                            continue
                        consolidated_pending_events[dest_path] = {
                            "type": "moved", "folder_name": os.path.basename(dest_path),
                            "original_src_path": src_path, "timestamp": timestamp,
                            "last_activity": timestamp, "confirmed_by_sync_activity": False
                        }
                        log_event("DEBOUNCE", f"Tracking new move: {dest_path}")
                    elif event_type == "modified":
                        mod_path = raw_event["path"]
                        for dest_path_key, details in list(consolidated_pending_events.items()):
                            if details["type"] == "moved" and (mod_path == dest_path_key or mod_path.startswith(dest_path_key + os.sep)):
                                details["confirmed_by_sync_activity"] = True
                                details["last_activity"] = timestamp
                                log_event("DEBOUNCE", f"Confirmed move with sync activity: {dest_path_key}")
                                break
        
        events_to_send_now = []
        with consolidated_events_lock:
            paths_to_remove = [
                path for path, details in consolidated_pending_events.items()
                if details.get("confirmed_by_sync_activity", False) and \
                   (now - details["last_activity"]).total_seconds() >= DEBOUNCE_SECONDS
            ]
            
            for path in paths_to_remove:
                details = consolidated_pending_events.pop(path)
                events_to_send_now.append({
                    "event_type": "moved",
                    "folder_name": details["folder_name"],
                    "path": path,
                    "original_src": details["original_src_path"]
                })

        for event_data in events_to_send_now:
            event_id = generate_machine_independent_event_id(
                event_type=event_data["event_type"],
                dest_path=event_data["path"],
                root_path=root_folder_path,
                src_path=event_data.get("original_src")
            )

            is_already_processed = False
            with processed_event_ids_lock:
                if event_id in processed_event_ids:
                    is_already_processed = True
            
            if is_already_processed:
                log_event("info", f"Skipping webhook for '{event_id}'. Already claimed by another PC.")
                continue
            
            if not mqtt_communicator:
                log_event("error", "MQTT communicator not initialized. Cannot send claim.")
                continue

            log_event("info", f"This PC ({mqtt_communicator.pc_id}) is claiming and processing event '{event_id}'.")
            mqtt_communicator.publish_event_claim(event_id)
            send_to_webhook(event_data["event_type"], event_data["folder_name"], event_data["path"], mqtt_communicator.pc_id)

# --- Utility Functions (GUI, Startup, Mutex, Tray) ---
def ensure_config_dir_exists():
    if not os.path.exists(CONFIG_DIR):
        try: os.makedirs(CONFIG_DIR)
        except OSError as e: log_event("error", f"Error creating config directory {CONFIG_DIR}: {e}")
def choose_folder():
    root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
    folder_path = filedialog.askdirectory(title="Select your OneDrive root folder")
    root.destroy(); return folder_path
def load_config():
    ensure_config_dir_exists()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding="utf-8") as f: return json.load(f)
        except Exception: return {}
    return {}
def save_config(data):
    ensure_config_dir_exists()
    try:
        with open(CONFIG_FILE, 'w', encoding="utf-8") as f: json.dump(data, f, indent=4)
    except Exception as e: log_event("error", f"Error saving config file {CONFIG_FILE}: {e}")
def start_watching(path_to_watch):
    observer = Observer(); observer.schedule(FolderChangeHandler(), path=path_to_watch, recursive=True); observer.start()
    try:
        while observer.is_alive(): observer.join(timeout=1)
    finally: observer.stop(); observer.join()
def add_to_startup(exe_path):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{exe_path}"'); winreg.CloseKey(key)
    except Exception as e: log_event("error", f"Failed to add to startup: {e}")
_app_mutex = None
def prevent_multiple_instances():
    global _app_mutex
    _app_mutex = win32event.CreateMutex(None, True, MUTEX_NAME)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS: sys.exit(0)
def run_in_background():
    if getattr(sys, 'frozen', False): ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
_tray_icon_instance = None
def on_quit_tray(icon, item):
    if _tray_icon_instance: _tray_icon_instance.stop()
def create_tray_icon():
    global _tray_icon_instance
    image = Image.new('RGB', (64, 64), (0, 102, 204)); draw = ImageDraw.Draw(image); draw.rectangle([16, 16, 48, 48], fill=(255, 255, 255))
    _tray_icon_instance = pystray.Icon(APP_NAME, image, APP_NAME, menu=pystray.Menu(pystray.MenuItem("Quit", on_quit_tray)))
    _tray_icon_instance.run()

# --- Main Application Logic ---
def main():
    # Call setup_logging() at the very beginning
    setup_logging() 
    
    log_event("info", f"{APP_NAME} starting...")
    prevent_multiple_instances()
    config = load_config()

    if "pc_id" not in config:
        config["pc_id"] = str(uuid.uuid4())
        log_event("info", f"First run: generated new persistent PC ID: {config['pc_id']}")
    
    folder_path = config.get("folder_path")
    if not folder_path or not os.path.exists(folder_path):
        folder_path = choose_folder()
        if not folder_path: 
            messagebox.showerror(APP_NAME, "No folder selected. Application will exit.")
            sys.exit(1)
        config["folder_path"] = folder_path
        tk.Tk().withdraw()
        messagebox.showinfo(APP_NAME, f"Now watching folder: \"{folder_path}\"\n\nThe application runs in the background. Manage from system tray.")

    save_config(config)

    persistent_pc_id = config["pc_id"]
    log_event("info", f"This instance identified as PC ID: {persistent_pc_id}")

    global mqtt_communicator
    mqtt_communicator = MQTTCommunicator(MQTT_BROKER, MQTT_PORT, MQTT_TOPIC, persistent_pc_id)
    log_event("info", "Initializing and connecting to MQTT client...")
    mqtt_communicator.connect()

    run_in_background()
    if getattr(sys, 'frozen', False): add_to_startup(sys.executable)
    
    threading.Thread(target=debounce_worker, daemon=True, name="DebounceWorker").start()
    threading.Thread(target=start_watching, args=(folder_path,), daemon=True, name="FolderObserver").start()
    
    create_tray_icon()
    
    log_event("info", f"{APP_NAME} is shutting down.")
    if _app_mutex: win32api.CloseHandle(_app_mutex)

if __name__ == "__main__":
    main()