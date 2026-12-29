import copy
import json
import os
import sys
import tempfile
import threading

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
_config_lock = threading.Lock()

DEFAULT_CONFIG = {
    "hotkey_modifier": "ctrl",
    "hotkey_key": "space",
    "model_id": "",
    "device": "cuda",
    "sound_enabled": True,
    "sound_type": "soft1",
    "debug_log": False,
    "show_on_startup": True,
    "installed_models": [],
    "custom_model_path": "",
    "enter_hotkey_modifier": "",
    "enter_hotkey_key": "",
    "enter_dedicated": False,
    "enter_press_1": "none",
    "enter_press_2": "enter",
    "enter_press_3": "shift-enter",
    "user_dict": [],
    "user_dict_recognize": [],
    "user_dict_replace": [{"from": "言葉ウィスパー", "to": "kotoba-whisper"}],
    "replace_regex": False,
}


def load_config():
    with _config_lock:
        if not os.path.exists(CONFIG_FILE):
            first_run_cfg = copy.deepcopy(DEFAULT_CONFIG)
            first_run_cfg["first_run"] = True
            _save_config_unlocked(first_run_cfg)
            return first_run_cfg
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
            for k, v in DEFAULT_CONFIG.items():
                if k not in config:
                    config[k] = copy.deepcopy(v)
            return config
        except Exception as e:
            print(f"Error loading config: {e}")
            return copy.deepcopy(DEFAULT_CONFIG)


def _save_config_unlocked(config):
    """一時ファイル経由の原子的書き込みで config.json を保存する（呼び出し元でロック取得済み）。"""
    tmp_path = None
    try:
        config_dir = os.path.dirname(CONFIG_FILE) or "."
        os.makedirs(config_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".config_", suffix=".tmp", dir=config_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONFIG_FILE)
        return True
    except Exception as e:
        print(f"Error saving config: {e}")
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return False


def save_config(config):
    with _config_lock:
        return _save_config_unlocked(config)


def get_hotkey_string(config):
    mod = config.get("hotkey_modifier", "")
    key = config.get("hotkey_key", "")
    if mod and mod != "none":
        return f"{mod}+{key}"
    return key
