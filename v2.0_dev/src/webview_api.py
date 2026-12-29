"""
pywebview JS API
JS側から window.pywebview.api.xxx() で呼び出す。
"""
import threading
import json

import config_manager
import core_logic
import logger
from version import __version__

log = logger.get_logger("WebviewAPI")

# UIからのナビゲーション要求を main.py に伝えるコールバック
_navigate_callback = None


def set_navigate_callback(cb):
    global _navigate_callback
    _navigate_callback = cb


class API:
    # --------------------------------------------------------
    # 設定
    # --------------------------------------------------------
    def debug_log(self, msg: str):
        log.info(f"[JS] {msg}")
        return "ok"

    def get_config(self):
        return json.dumps(config_manager.load_config())

    def preview_sound(self, sound_type: str):
        import threading, time
        def _play():
            core_logic.play_beep(start=True, force_type=sound_type)
            time.sleep(1)
            core_logic.play_beep(start=False, force_type=sound_type)
        threading.Thread(target=_play, daemon=True).start()

    def save_config(self, config_json: str):
        try:
            new_config = json.loads(config_json)
            # 既存configとマージしてキー欠損を防ぐ
            base = config_manager.load_config()
            base.update(new_config)
            new_config = base
            config_manager.save_config(new_config)
            core_logic.reload_config(new_config, reload_model=(
                new_config.get("model_id") != core_logic.current_model_id or
                new_config.get("device")   != core_logic.current_device
            ))
            log.info("Config saved via WebviewAPI.")
            return json.dumps({"ok": True})
        except Exception as e:
            log.error(f"save_config error: {e}")
            return json.dumps({"ok": False, "error": str(e)})

    # --------------------------------------------------------
    # モデル情報
    # --------------------------------------------------------
    def get_models(self):
        """既知モデル + インストール状況 + 使用中モデルを返す"""
        log.info("get_models called")
        cfg = config_manager.load_config()
        active_id = cfg.get("model_id", "")
        installed = core_logic.scan_installed_models()
        log.info(f"get_models: installed={installed}, active={active_id}")
        result = []
        for m in core_logic.KNOWN_MODELS:
            result.append({
                "id":       m["id"],
                "name":     m["name"],
                "installed": m["id"] in installed,
                "active":   m["id"] == active_id,
            })
        # カスタムモデル（固定ID: "custom"）
        import os as _os
        custom_path = cfg.get("custom_model_path", "")
        result.append({
            "id":        "custom",
            "name":      _os.path.basename(custom_path) if custom_path else "カスタムモデル",
            "installed": bool(custom_path and _os.path.isdir(custom_path)),
            "active":    active_id == "custom",
            "custom":    True,
            "path":      custom_path,
        })
        return json.dumps(result)

    def switch_model(self, model_id: str):
        try:
            cfg = config_manager.load_config()
            if model_id == "custom":
                custom_path = cfg.get("custom_model_path", "")
                if not custom_path or not __import__("os").path.isdir(custom_path):
                    return json.dumps({"ok": False, "error": "カスタムモデルのパスが設定されていません"})
            else:
                installed = core_logic.scan_installed_models()
                if model_id not in installed:
                    return json.dumps({"ok": False, "error": "モデルがインストールされていません"})
            cfg["model_id"] = model_id
            config_manager.save_config(cfg)
            import overlay
            overlay.show_splash("モデルを読み込んでいます...")
            core_logic.reload_config(cfg, reload_model=True)
            log.info(f"Model switched to: {model_id}")
            return json.dumps({"ok": True})
        except Exception as e:
            log.error(f"switch_model error: {e}")
            return json.dumps({"ok": False, "error": str(e)})

    def download_model(self, model_id: str):
        """バックグラウンドでモデルダウンロード開始"""
        threading.Thread(
            target=core_logic.download_model,
            args=(model_id,),
            daemon=True
        ).start()
        return json.dumps({"ok": True})

    def cancel_download(self):
        core_logic.abort_download = True
        return json.dumps({"ok": True})

    def delete_model(self, model_id: str):
        try:
            cfg = config_manager.load_config()
            if cfg.get("model_id") == model_id:
                return json.dumps({"ok": False, "error": "使用中のモデルは削除できません。先に別のモデルに切り替えてください。"})
            core_logic.delete_model(model_id)
            return json.dumps({"ok": True})
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)})

    def browse_folder(self):
        import webview
        result = webview.windows[0].create_file_dialog(
            webview.FileDialog.FOLDER
        )
        path = result[0] if result else None
        if path:
            import os as _os
            # モデルファイルの存在チェック
            valid = any(_os.path.exists(_os.path.join(path, f))
                        for f in ["config.json", "model.bin", "model.fp16.bin"])
            if not valid:
                return json.dumps({"path": None, "error": "有効なモデルフォルダではありません（model.bin等が見つかりません）"})
            cfg = config_manager.load_config()
            cfg["custom_model_path"] = path
            config_manager.save_config(cfg)
            core_logic.config["custom_model_path"] = path
            log.info(f"custom_model_path saved: {path}")
        return json.dumps({"path": path})

    def validate_custom_model(self, path: str):
        import os
        ok = os.path.isdir(path) and any(
            os.path.exists(os.path.join(path, f))
            for f in ["config.json", "model.bin", "model.fp16.bin"]
        )
        return json.dumps({"ok": ok})

    # --------------------------------------------------------
    # ステータス
    # --------------------------------------------------------
    def get_status(self):
        log.info("get_status called")
        cfg = config_manager.load_config()
        import sounddevice as sd
        try:
            devices = sd.query_devices()
            input_devices = [
                {"index": i, "name": d["name"]}
                for i, d in enumerate(devices)
                if d["max_input_channels"] > 0
            ]
        except Exception:
            input_devices = []

        # GPU VRAM情報
        gpu_info = None
        nvml_initialized = False
        try:
            import pynvml
            pynvml.nvmlInit()
            nvml_initialized = True
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem = pynvml.nvmlDeviceGetMemoryInfo(h)
            gpu_info = {
                "name": pynvml.nvmlDeviceGetName(h),
                "vram_used_mb": mem.used // 1024**2,
                "vram_total_mb": mem.total // 1024**2,
            }
        except Exception:
            pass
        finally:
            if nvml_initialized:
                try:
                    pynvml.nvmlShutdown()
                except Exception:
                    pass

        return json.dumps({
            "model_id":       cfg.get("model_id", ""),
            "model_name":     core_logic.get_display_name(cfg.get("model_id", "")),
            "device":         core_logic.current_device or core_logic._resolve_device(cfg.get("device", "cpu")),
            "hotkey_modifier": cfg.get("hotkey_modifier", "ctrl"),
            "hotkey_key":     cfg.get("hotkey_key", "space"),
            "model_loaded":   core_logic.model is not None,
            "input_devices":  input_devices,
            "gpu_info":       gpu_info,
            "first_run":      cfg.get("first_run", False),
            "version":        __version__,
        })

    # --------------------------------------------------------
    # 認識履歴
    # --------------------------------------------------------
    def get_history(self):
        return json.dumps(list(reversed(core_logic.recognition_history)))

    def get_debug_log(self):
        return json.dumps(list(reversed(logger.get_memory_log())))

    # --------------------------------------------------------
    # ナビゲーション（トレイ→ウィンドウ連携用）
    # --------------------------------------------------------
    def set_hotkey_listening(self, enabled: bool):
        if enabled:
            core_logic.start_listening()
        else:
            core_logic.stop_listening()
        return json.dumps({"ok": True})

    def open_url(self, url: str):
        import webbrowser
        webbrowser.open(url)

    def navigate(self, page: str):
        if _navigate_callback:
            _navigate_callback(page)
