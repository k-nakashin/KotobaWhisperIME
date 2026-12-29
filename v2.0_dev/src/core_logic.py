import os
import sys
import queue
import threading
import time

import sounddevice as sd
import numpy as np
import keyboard
import pyperclip
import pyautogui
import winsound

import logger
import config_manager

log = logger.get_logger("CoreLogic")

# 開発時: nvidia CUDA DLL を PATH に追加（cublas等）
if not getattr(sys, 'frozen', False):
    import glob as _glob
    _venv_root = os.path.dirname(os.path.dirname(sys.executable))
    _registered = []
    for _dll_dir in _glob.glob(os.path.join(_venv_root, "Lib", "site-packages", "nvidia", "**", "bin"), recursive=True):
        if os.path.isdir(_dll_dir):
            os.environ["PATH"] = _dll_dir + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(_dll_dir)
                _registered.append(_dll_dir)
            except Exception:
                pass
    log.info(f"DLL dirs registered: {len(_registered)}")

# av ダミーは main.py で注入済み。念のため未注入の場合（直接実行など）にも対応。
try:
    import av  # noqa: F401
except ImportError:
    import types as _types
    class _UniversalEmpty:
        def __init__(self, *args, **kwargs): pass
        def __getattr__(self, name): return _UniversalEmpty
        def __call__(self, *args, **kwargs): return _UniversalEmpty()
        def close(self): pass
    _av = _types.ModuleType("av")
    _av.__version__ = "12.0.0"
    _av.audio = _UniversalEmpty()
    _av.container = _UniversalEmpty()
    _av.AudioFrame = _UniversalEmpty
    _av.InputContainer = _UniversalEmpty
    _av.OutputContainer = _UniversalEmpty
    sys.modules["av"] = _av
    sys.modules["av.audio"] = _av.audio
    sys.modules["av.container"] = _av.container
    log.info("DUMMY AV INJECTED in CoreLogic.")

from faster_whisper import WhisperModel

# ============================================================
# パス設定
# ============================================================
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    # 開発時: src/ → v2.0_dev/ → プロジェクトルート の順でmodels/を探す
    _src_dir = os.path.dirname(os.path.abspath(__file__))
    _root_dir = os.path.dirname(os.path.dirname(_src_dir))
    if os.path.isdir(os.path.join(_root_dir, "models")):
        BASE_DIR = _root_dir
    else:
        BASE_DIR = _src_dir

MODELS_DIR = os.path.join(BASE_DIR, "models")
os.makedirs(MODELS_DIR, exist_ok=True)

# 既知モデルの ID → 表示名マッピング
KNOWN_MODELS = [
    {"id": "K-Nakashin/kotoba-whisper-v2.1-faster-fp32", "name": "Kotoba-Whisper v2.1 FP32"},
    {"id": "K-Nakashin/kotoba-whisper-v2.1-faster-fp16", "name": "Kotoba-Whisper v2.1 FP16"},
    {"id": "kotoba-tech/kotoba-whisper-v1.0-faster",     "name": "Kotoba-Whisper v1.0 FP16"},
    {"id": "Systran/faster-whisper-large-v3",            "name": "Whisper Large-v3"},
]

MODEL_ID_TO_NAME = {m["id"]: m["name"] for m in KNOWN_MODELS}
MODEL_NAME_TO_ID = {m["name"]: m["id"] for m in KNOWN_MODELS}


def get_display_name(model_id: str, cfg: dict | None = None) -> str:
    """HF ID → 表示名。customはcustom_model_pathのフォルダ名を返す。"""
    if model_id == "custom":
        path = (cfg or {}).get("custom_model_path", "")
        return os.path.basename(path) if path else "カスタムモデル"
    if model_id in MODEL_ID_TO_NAME:
        return MODEL_ID_TO_NAME[model_id]
    if os.path.isabs(model_id):
        return os.path.basename(model_id)
    return model_id


def get_model_id(display_name: str) -> str:
    """表示名 → HF ID。マッピングにない場合はそのまま（カスタムパス）。"""
    return MODEL_NAME_TO_ID.get(display_name, display_name)


def scan_installed_models() -> list[str]:
    """
    models/ フォルダをスキャンし、インストール済みモデルの ID リストを返す。
    config の installed_models を上書きして保存する。
    """
    installed = []
    for m in KNOWN_MODELS:
        if check_model_exists(m["id"]):
            installed.append(m["id"])
    config["installed_models"] = installed
    import config_manager as _cm
    # installed_modelsのみ更新（他のキーを上書きしないようconfigをそのまま保存）
    _cm.save_config(config)
    return installed


_IGNORE_PATTERNS = {"*.msgpack", "*.h5", "flax_model*", "tf_model*", "rust_model*"}

def _should_ignore(filename: str) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(filename, p) for p in _IGNORE_PATTERNS)


def download_model(model_id: str):
    """モデルを HuggingFace から1ファイルずつダウンロード（進捗・キャンセル対応）"""
    import shutil
    from huggingface_hub import list_repo_files, hf_hub_download
    global abort_download
    abort_download = False

    name = get_display_name(model_id)
    folder = model_id.split("/")[-1]
    dest = os.path.join(MODELS_DIR, folder)
    log.info(f"Downloading model: {model_id} -> {dest}")

    try:
        # ファイル一覧取得
        all_files = [f for f in list_repo_files(model_id) if not _should_ignore(f)]
        total = len(all_files)
        log.info(f"Total files: {total}")
        if ui_progress_callback:
            ui_progress_callback(name, 0.0)

        for i, filename in enumerate(all_files):
            if abort_download:
                log.info("Download cancelled by user.")
                if os.path.isdir(dest):
                    shutil.rmtree(dest)
                if ui_progress_callback:
                    ui_progress_callback(name, -1.0)
                return

            log.info(f"Downloading [{i+1}/{total}]: {filename}")
            hf_hub_download(
                repo_id=model_id,
                filename=filename,
                local_dir=dest,
            )
            progress = (i + 1) / total * 99.0  # 99%まで（完了は100）
            if ui_progress_callback:
                ui_progress_callback(name, progress)

        log.info(f"Download complete: {model_id}")
        scan_installed_models()
        if ui_progress_callback:
            ui_progress_callback(name, 100.0)

    except Exception as e:
        log.error(f"Download failed: {e}")
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        if ui_progress_callback:
            ui_progress_callback(name, -1.0)


def delete_model(model_id: str):
    """ローカルのモデルフォルダを削除する。"""
    import shutil
    folder = model_id.split("/")[-1]
    path = os.path.join(MODELS_DIR, folder)
    if os.path.isdir(path):
        shutil.rmtree(path)
        log.info(f"Deleted model: {path}")
        scan_installed_models()
    else:
        raise FileNotFoundError(f"Model folder not found: {path}")


def resource_path(relative_path):
    """PyInstaller EXE / 通常スクリプト両対応のリソースパス取得"""
    try:
        base = sys._MEIPASS
    except AttributeError:
        base = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(base, relative_path)
    if not os.path.exists(path):
        path = os.path.join(os.path.abspath("."), relative_path)
    if not os.path.exists(path):
        path = os.path.join(os.path.dirname(base), relative_path)
    return path


SOUNDS_DIR = resource_path("sounds")

# ============================================================
# グローバル状態
# ============================================================
SAMPLE_RATE = 16000
CHANNELS = 1

audio_queue: queue.Queue = queue.Queue()
is_recording = False
model_loading = False
model: WhisperModel | None = None
current_model_id: str | None = None
current_device: str | None = None   # 実際にロードに使ったデバイス

# 常時オープンのオーディオストリーム
_persistent_stream: sd.InputStream | None = None
_persistent_stream_lock = threading.Lock()
_stream_generation = 0

# モデルロード・推論の排他ロック
_model_load_lock = threading.Lock()
_transcribe_lock = threading.Lock()

# ホットキーイベントの非同期ディスパッチ用キュー・ワーカースレッド
_hotkey_event_queue: queue.Queue = queue.Queue()
_hotkey_worker_started = False
_hotkey_worker_lock = threading.Lock()
_rec_key_down = False

# 音量UI更新の最小間隔（約30fps）
VOLUME_UPDATE_INTERVAL = 1.0 / 30.0

# 常時ストリームが安定するまで録音データを受け付けない猶予フラグ
_stream_ready = False

# 認識履歴（メモリ上、最大20件）
recognition_history: list[dict] = []
HISTORY_MAX = 20

# 性能ベンチマーク（完全固定の移動平均実績タイム）
transcription_ema_time = 15.0

# UIコールバック
ui_show_callback = None
ui_hide_callback = None
ui_update_volume_callback = None
ui_transcribe_callback = None
ui_transcribe_progress_callback = None
ui_ready_callback = None
ui_progress_callback = None
ui_splash_callback = None   # (message: str | None) — None で非表示

last_ui_update_time = 0.0
abort_download = False

config = config_manager.load_config()


def set_ui_callbacks(show_cb, hide_cb, update_vol_cb=None, transcribe_cb=None,
                     transcribe_progress_cb=None, ready_cb=None, progress_cb=None, splash_cb=None):
    global ui_show_callback, ui_hide_callback, ui_update_volume_callback
    global ui_transcribe_callback, ui_transcribe_progress_callback, ui_ready_callback, ui_progress_callback, ui_splash_callback
    ui_show_callback = show_cb
    ui_hide_callback = hide_cb
    ui_update_volume_callback = update_vol_cb
    ui_transcribe_callback = transcribe_cb
    ui_transcribe_progress_callback = transcribe_progress_cb
    ui_ready_callback = ready_cb
    ui_progress_callback = progress_cb
    ui_splash_callback = splash_cb


# ============================================================
# モデル管理
# ============================================================
def check_model_exists(model_id: str) -> bool:
    if os.path.isdir(model_id):
        return True
    model_folder_name = model_id.split("/")[-1]
    local_path = os.path.join(MODELS_DIR, model_folder_name)
    if os.path.exists(local_path):
        if any(os.path.exists(os.path.join(local_path, f))
               for f in ["config.json", "model.bin", "model.fp16.bin"]):
            return True
    return False


def _init_model_no_fallback():
    """フォールバック専用: 失敗しても再フォールバックしない"""
    global model, current_model_id, config, model_loading
    model_loading = True
    model_id = config.get("model_id", "")
    if not model_id:
        model_loading = False
        return
    if model_id == "custom":
        resolve_id = config.get("custom_model_path", "")
    else:
        resolve_id = model_id
    if not resolve_id or not check_model_exists(resolve_id):
        model_loading = False
        if ui_ready_callback:
            ui_ready_callback(error=f"フォールバック先モデルも見つかりません")
        return
    try:
        device_setting = config.get("device", "cuda")
        folder_name = os.path.basename(resolve_id) if os.path.isabs(resolve_id) else resolve_id.split("/")[-1]
        model_path = os.path.join(MODELS_DIR, folder_name)
        load_path = resolve_id if os.path.isabs(resolve_id) else (model_path if os.path.exists(model_path) else resolve_id)
        model = WhisperModel(load_path, device=device_setting, compute_type="auto", cpu_threads=4)
        current_model_id = resolve_id
        log.info(f"Fallback model loaded: {load_path}")
        model_loading = False
        if ui_ready_callback:
            ui_ready_callback()
    except Exception as e:
        log.error(f"Fallback model load failed: {e}")
        model = None
        model_loading = False
        if ui_ready_callback:
            ui_ready_callback(error=f"フォールバック失敗: {e}")


def init_model():
    global model, current_model_id, current_device, config, model_loading
    if not _model_load_lock.acquire(blocking=False):
        log.info("Model load already in progress, skipping duplicate request.")
        return False

    warmup_started = False
    try:
        model_loading = True
        model_id = config.get("model_id", "K-Nakashin/kotoba-whisper-v2.1-faster-fp32")
        previous_model_id = current_model_id  # ロード失敗時のフォールバック用
        device_setting = config.get("device", "cuda")
        if device_setting == "auto":
            try:
                import ctranslate2
                device_setting = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device_setting = "cpu"

        # カスタムモデルはパスで解決
        if model_id == "custom":
            custom_path = config.get("custom_model_path", "")
            if not custom_path or not os.path.isdir(custom_path):
                model_loading = False
                if ui_ready_callback:
                    ui_ready_callback(error="カスタムモデルのパスが未設定です")
                return False
            resolve_id = custom_path
        else:
            resolve_id = model_id

        if model is not None and current_model_id == resolve_id and current_device == device_setting:
            model_loading = False
            return True

        if ui_ready_callback:
            ui_ready_callback(error="LOADING")

        if ui_splash_callback:
            ui_splash_callback("初期化しています...")

        if not check_model_exists(resolve_id):
            log.warning(f"Model not found: {resolve_id}")
            model_loading = False
            if ui_ready_callback:
                ui_ready_callback(error=f"モデルが見つかりません: {os.path.basename(resolve_id)}")
            return False

        try:
            model_folder_name = resolve_id.split("/")[-1] if not os.path.isabs(resolve_id) else os.path.basename(resolve_id)
            model_path = os.path.join(MODELS_DIR, model_folder_name)
            load_path = resolve_id if os.path.isabs(resolve_id) else (model_path if os.path.exists(model_path) else resolve_id)
            log.info(f"Loading model: {load_path} on {device_setting} (compute_type=auto)")
            if ui_splash_callback:
                ui_splash_callback("モデルを読み込んでいます...")

            effective_device = device_setting
            try:
                with _transcribe_lock:
                    model = WhisperModel(load_path, device=effective_device, compute_type="auto", cpu_threads=4)
            except Exception as cuda_err:
                err_str = str(cuda_err).lower()
                if any(k in err_str for k in ["cublas", "cuda", "cudnn", "not found"]):
                    log.warning(f"CUDA unavailable ({cuda_err}). Falling back to CPU/int8.")
                    effective_device = "cpu"
                    config["device"] = "cpu"
                    config_manager.save_config(config)
                    with _transcribe_lock:
                        model = WhisperModel(load_path, device=effective_device, compute_type="int8", cpu_threads=4)
                else:
                    raise

            current_model_id = resolve_id
            current_device = effective_device
            log.info(f"Model loaded on {effective_device} (compute_type=auto).")

            # Whisper ウォームアップ＆オーディオデバイスprewarmをバックグラウンドで実行
            # ウォームアップ完了まで model_loading=True および _model_load_lock を保持する
            def _bg_warmup():
                global model_loading, transcription_ema_time
                try:
                    if ui_splash_callback:
                        ui_splash_callback("ウォームアップしています...")
                    log.info("Whisper warm-up start...")
                    benchmark_t0 = time.time()
                    dummy = np.zeros(16000, dtype=np.float32)
                    warmup_done = threading.Event()
                    def _do_warmup():
                        try:
                            with _transcribe_lock:
                                if model is not None:
                                    segments_gen, _ = model.transcribe(dummy)
                                    list(segments_gen)
                        except Exception as wex:
                            log.warning(f"Whisper warm-up error: {wex}")
                        finally:
                            warmup_done.set()
                    threading.Thread(target=_do_warmup, daemon=True).start()
                    if not warmup_done.wait(timeout=60):
                        log.warning("Whisper warm-up timed out (60s), continuing anyway.")
                    else:
                        benchmark_t1 = time.time()
                        elapsed = benchmark_t1 - benchmark_t0
                        # ウォームアップはメモリ確保などで「実処理の約2倍」かかる法則に基づき、半分（0.5倍）を初期予想値にセット
                        transcription_ema_time = max(5.0, min(30.0, elapsed * 0.5))
                        log.info(f"Benchmark completed: {elapsed:.3f}s for 1.0s dummy. Initial EMA={transcription_ema_time:.3f}")

                    try:
                        open_persistent_stream()
                        time.sleep(0.5)
                        close_persistent_stream(only_if_idle=True)
                        log.info("Audio device pre-warm done.")
                    except Exception as ex:
                        log.warning(f"Audio device pre-warm skipped: {ex}")
                finally:
                    model_loading = False
                    _model_load_lock.release()
                    if ui_ready_callback:
                        ui_ready_callback()

            warmup_started = True
            threading.Thread(target=_bg_warmup, daemon=True).start()
            return True

        except Exception as e:
            log.error(f"Model load failed: {e}", exc_info=True)
            model = None
            model_loading = False
            if ui_ready_callback:
                ui_ready_callback(error=f"モデルロード失敗: {e}")
            # 前のモデルに戻す（フォールバック、無限ループ防止のため1回のみ）
            if previous_model_id and previous_model_id != resolve_id:
                import config_manager as _cm
                prev_cfg_id = previous_model_id
                cfg = _cm.load_config()
                if previous_model_id == cfg.get("custom_model_path", ""):
                    prev_cfg_id = "custom"
                log.info(f"Reverting model_id to: {prev_cfg_id}")
                config["model_id"] = prev_cfg_id
                cfg["model_id"] = prev_cfg_id
                _cm.save_config(cfg)
                threading.Thread(target=_init_model_no_fallback, daemon=True).start()
            return False
    finally:
        if not warmup_started:
            _model_load_lock.release()


def _resolve_device(device_setting: str) -> str:
    """'auto'を実際のデバイス名に解決する"""
    if device_setting != "auto":
        return device_setting
    try:
        import ctranslate2
        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:
        return "cpu"


def reload_config(new_config, reload_model=False):
    global config
    stop_listening()
    config = new_config
    log.info(f"reload_config: hotkey={config.get('hotkey_modifier')}+{config.get('hotkey_key')}, reload_model={reload_model}")
    if reload_model:
        if ui_splash_callback:
            ui_splash_callback("モデルを読み込んでいます...")
        threading.Thread(target=init_model, daemon=True).start()
    # モデルが設定済みの場合のみホットキーを有効化
    if config.get("model_id"):
        start_listening()


# ============================================================
# サウンド
# ============================================================
def play_beep(start=True, force_type=None):
    if force_type is None and not config.get("sound_enabled", True):
        return

    sound_type = force_type if force_type else config.get("sound_type", "soft1")
    color_name = "soft" if "soft" in sound_type else "hard"
    num = "".join(filter(str.isdigit, sound_type)) or "1"
    suffix = "start" if start else "end"
    filename = f"sound_{suffix}_{color_name}{num}.wav"
    file_path = resource_path(os.path.join("sounds", filename))

    if not os.path.exists(file_path):
        log.warning(f"Sound file not found: {file_path}. Using fallback.")
        file_path = resource_path(os.path.join("sounds", f"sound_{suffix}_soft1.wav"))

    if os.path.exists(file_path):
        winsound.PlaySound(file_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    else:
        winsound.Beep(1000 if start else 500, 200)


# ============================================================
# 録音 — 常時オープンストリーム方式
# ============================================================
def audio_callback(indata, frames, time_info, status):
    global last_ui_update_time
    # overflow は常時ストリーム待機中にも出るためdebugレベルに落とす
    if status:
        log.debug(f"Audio status: {status}")

    if not is_recording or not _stream_ready:
        return  # 待機中 or ストリーム安定待ち: データは消費するがqueueには入れない

    if ui_update_volume_callback is not None:
        now = time.monotonic()
        if now - last_ui_update_time >= VOLUME_UPDATE_INTERVAL:
            last_ui_update_time = now
            rms = float(np.sqrt(np.mean(indata ** 2)))
            volume_level = min(1.0, rms * 15.0)
            ui_update_volume_callback(volume_level)

    audio_queue.put(indata.copy())


def open_persistent_stream():
    """常時オープンのオーディオストリームを開く。既に開いていれば何もしない。"""
    global _persistent_stream, _stream_ready, _stream_generation
    with _persistent_stream_lock:
        if _persistent_stream is not None and _persistent_stream.active:
            return
        _stream_ready = False
        _stream_generation += 1
        gen = _stream_generation
        try:
            # blocksize=1024: 約64ms分のバッファ（応答性と安定性のバランス）
            _persistent_stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=CHANNELS, dtype='float32',
                callback=audio_callback, latency='high', blocksize=1024
            )
            _persistent_stream.start()
            log.info("Persistent audio stream opened.")
        except Exception as e:
            log.error(f"Failed to open persistent stream: {e}")
            _persistent_stream = None
            return

    # ストリームが安定するまで少し待ってからreadyにする（世代一致時のみ有効化）
    def _mark_ready():
        global _stream_ready
        time.sleep(0.3)
        with _persistent_stream_lock:
            if _stream_generation == gen and _persistent_stream is not None and _persistent_stream.active:
                _stream_ready = True
                log.info("Persistent audio stream ready for recording.")
    threading.Thread(target=_mark_ready, daemon=True).start()


def close_persistent_stream(only_if_idle: bool = False):
    """常時オープンストリームを閉じる（終了時・設定変更時・推論完了時）。"""
    global _persistent_stream, _stream_ready, _stream_generation
    with _persistent_stream_lock:
        if only_if_idle and is_recording:
            log.debug("Skipping stream close because recording is active.")
            return
        _stream_generation += 1
        _stream_ready = False
        if _persistent_stream is not None:
            try:
                _persistent_stream.stop()
                _persistent_stream.close()
                log.info("Persistent audio stream closed.")
            except Exception as e:
                log.warning(f"Error closing persistent stream: {e}")
            finally:
                _persistent_stream = None


# ============================================================
# 推論・テキスト入力
# ============================================================
def transcribe_and_type(audio_data: np.ndarray):
    log.info(f"transcribe_and_type: shape={audio_data.shape}, dtype={audio_data.dtype}")
    if len(audio_data) == 0:
        log.warning("Empty audio. Aborting.")
        if ui_hide_callback:
            ui_hide_callback()
        return

    if model is None:
        log.error("Model not loaded. Aborting.")
        if ui_hide_callback:
            ui_hide_callback()
        return

    try:
        global transcription_ema_time
        audio_flat = audio_data.flatten()
        
        # 音響ドーピング: デジタルゲイン (1.5倍)
        # 音声が小さいことによる句読点消失や辞書無視を防ぐ
        audio_flat = np.clip(audio_flat * 1.5, -1.0, 1.0)
        
        audio_duration = len(audio_flat) / SAMPLE_RATE
        # 音声の長さに依存せず、前回の処理時間（EMA実績）をそのままプログレスバー目標とする
        estimated_time = transcription_ema_time
        log.info(f"Calling model.transcribe(), length={audio_duration:.2f}s, Estimated={estimated_time:.2f}s (EMA Constant)")

        if ui_transcribe_callback:
            ui_transcribe_callback(estimated_time)

        with _transcribe_lock:
            if model is None:
                log.error("Model unloaded before transcribe. Aborting.")
                return

            real_start_t = time.time()

            segments_gen, info = model.transcribe(
                audio_flat,
                beam_size=5,
                language="ja",
                vad_filter=False
            )

            segments = []
            for segment in segments_gen:
                segments.append(segment)
                if info.duration > 0:
                    progress = min(100.0, (segment.end / info.duration) * 100.0)
                    if ui_transcribe_progress_callback:
                        ui_transcribe_progress_callback(progress)
                    
        # 完了時は確実に100%を送信してUIのバーを満タンにする
        if ui_transcribe_progress_callback:
            ui_transcribe_progress_callback(100.0)
            
        real_end_t = time.time()
        actual_process_time = real_end_t - real_start_t
        
        # 処理時間の自己修正（移動平均による定数予測の完全化）
        if actual_process_time > 0.5:
            transcription_ema_time = (transcription_ema_time * 0.2) + (actual_process_time * 0.8)
            log.info(f"Performance calibrated: Actual={actual_process_time:.2f}s, New EMA Constant={transcription_ema_time:.2f}s")

        time.sleep(0.1)
        
        log.info(f"{len(segments)} segments, lang={info.language} prob={info.language_probability:.2f}")

        raw_text = "".join(seg.text for seg in segments).strip()
        log.info(f"Result (raw): '{raw_text}'")

        text = raw_text

        # 後置換処理
        use_regex = config.get("replace_regex", False)
        for entry in config.get("user_dict_replace", []):
            frm = entry.get("from", "")
            to = entry.get("to", "")
            if frm and frm != to:
                try:
                    if use_regex:
                        import re
                        text = re.sub(frm, to, text)
                    else:
                        text = text.replace(frm, to)
                except Exception as e:
                    log.warning(f"Replace error (from='{frm}'): {e}")
        log.info(f"Result: '{text}'")

        # 無音・ノイズ時にWhisperが出力しがちな定型ハルシネーションを破棄
        _HALLUCINATIONS = {
            "ご視聴ありがとうございました", "ご視聴ありがとうございます",
            "チャンネル登録お願いします", "チャンネル登録よろしくお願いします",
            "高評価よろしくお願いします", "thanks for watching",
            "thank you for watching", "please subscribe",
            "字幕は自動生成されています", "字幕",
        }
        if any(h in text.lower() for h in _HALLUCINATIONS):
            log.warning(f"Hallucination detected, discarding: '{text}'")
            if ui_hide_callback:
                ui_hide_callback()
            return

        if text:
            # 認識履歴に追加
            import datetime
            recognition_history.append({
                "time": datetime.datetime.now().strftime("%H:%M:%S"),
                "text": text,
            })
            if len(recognition_history) > HISTORY_MAX:
                recognition_history.pop(0)

            old_clipboard = pyperclip.paste()
            try:
                pyperclip.copy(text)
                time.sleep(0.05)
                pyautogui.hotkey('ctrl', 'v')
                time.sleep(0.3)
            finally:
                pyperclip.copy(old_clipboard)
            log.info("Text pasted via clipboard.")
        else:
            log.warning("No text recognized.")
    except Exception as e:
        log.error(f"transcribe_and_type exception: {e}", exc_info=True)
    finally:
        if ui_hide_callback:
            ui_hide_callback()


# ============================================================
# ホットキー処理
# ============================================================

# Enterショートカット用状態
_enter_press_count = 0
_enter_timer: threading.Timer | None = None
_enter_counting = False   # Enterカウント処理中（録音UIを抑制）
_press_start_time: float = 0.0
_record_timer: threading.Timer | None = None  # 0.5秒後に録音確定するタイマー

RECORD_THRESHOLD = 0.5   # 秒: これ以上押し続けたら録音
ENTER_TIMEOUT    = 0.35  # 秒: 次押しを待つ猶予


def _send_enter_action(action: str):
    """enter_press_N の設定値に応じてキー送信（修飾キーが離れるのをポーリングで待つ）"""
    if action == "none" or not action:
        return
    # 修飾キーが離れるまで待つ（最大500ms、10msポーリング）
    mod_keys = ["ctrl", "shift", "alt"]
    deadline = time.time() + 0.5
    while time.time() < deadline:
        if not any(keyboard.is_pressed(k) for k in mod_keys):
            break
        time.sleep(0.01)
    time.sleep(0.02)  # 念のため少し待つ
    log.info(f"Enter action: {action}")
    if action == "enter":
        pyautogui.press("enter")
    elif action == "shift-enter":
        pyautogui.hotkey("shift", "enter")
    elif action == "ctrl-enter":
        pyautogui.hotkey("ctrl", "enter")


def _execute_enter_count(count: int):
    global _enter_counting, _enter_press_count, _enter_timer
    if _enter_timer:
        _enter_timer.cancel()
        _enter_timer = None
    _enter_press_count = 0
    _enter_counting = False
    key = f"enter_press_{min(count, 3)}"
    action = config.get(key, "none")
    log.info(f"Enter count={count}, action={action}")
    # スレッドで実行してキーが離れるのを待つ
    threading.Thread(target=_send_enter_action, args=(action,), daemon=True).start()


def _start_enter_timer():
    global _enter_timer
    if _enter_timer:
        _enter_timer.cancel()
    _enter_timer = threading.Timer(ENTER_TIMEOUT, lambda: _execute_enter_count(_enter_press_count))
    _enter_timer.daemon = True
    _enter_timer.start()


def _cancel_recording_and_count():
    """0.5秒未満で離された → 録音中断してEnterカウントに移行"""
    global is_recording, _enter_press_count, _enter_counting, _enter_timer
    if not is_recording:
        return
    is_recording = False
    # キューを破棄
    while not audio_queue.empty():
        try:
            audio_queue.get_nowait()
        except Exception:
            break
    close_persistent_stream()
    if ui_hide_callback:
        ui_hide_callback()
    log.info("Recording cancelled (short press), switching to enter count.")

    # 既存タイマーをキャンセルしてカウント継続
    if _enter_timer:
        _enter_timer.cancel()
        _enter_timer = None

    _enter_counting = True
    _enter_press_count += 1
    log.info(f"Enter press count: {_enter_press_count}")
    if _enter_press_count >= 3:
        _execute_enter_count(_enter_press_count)
    else:
        _start_enter_timer()


def on_press(_e):
    global is_recording, _press_start_time, _record_timer

    if model_loading:
        log.info("Model is loading, ignoring hotkey.")
        return

    _press_start_time = time.time()

    open_persistent_stream()

    while not audio_queue.empty():
        try:
            audio_queue.get_nowait()
        except Exception:
            break

    is_recording = True
    log.info("Recording started (pending threshold).")

    if not _enter_counting:
        if ui_show_callback:
            ui_show_callback()
        threading.Thread(target=lambda: play_beep(start=True), daemon=True).start()

    # 録音ホットキーは常にEnterカウント機能あり: 0.5秒後に録音確定タイマーをセット
    if _record_timer:
        _record_timer.cancel()
    _record_timer = threading.Timer(RECORD_THRESHOLD, _on_record_confirmed)
    _record_timer.daemon = True
    _record_timer.start()


def _on_record_confirmed():
    """0.5秒経過 → 録音確定。Enterカウントはキャンセル済み扱い。"""
    global _enter_counting
    _enter_counting = False
    log.info("Recording confirmed (held >= 0.5s).")


def on_release(_e):
    global is_recording, _record_timer
    if not is_recording:
        return

    held = time.time() - _press_start_time

    if _record_timer:
        _record_timer.cancel()
        _record_timer = None

    if held < RECORD_THRESHOLD:
        # 短押し → 録音中断してEnterカウント
        _cancel_recording_and_count()
        return

    # 録音確定
    is_recording = False
    log.info("Recording stopped.")
    threading.Thread(target=lambda: play_beep(start=False), daemon=True).start()

    chunks = []
    while True:
        try:
            chunks.append(audio_queue.get_nowait())
        except queue.Empty:
            break

    if not chunks:
        log.info("No audio chunks captured, hiding overlay.")
        if ui_hide_callback:
            ui_hide_callback()
        close_persistent_stream(only_if_idle=True)
        return

    audio_data = np.concatenate(chunks, axis=0)
    duration = len(audio_data) / SAMPLE_RATE
    if duration < 0.3:
        log.info(f"Recording too short ({duration:.2f}s), skipping.")
        if ui_hide_callback:
            ui_hide_callback()
        close_persistent_stream(only_if_idle=True)
    else:
        threading.Thread(target=_transcribe_and_release, args=(audio_data,), daemon=True).start()


def _transcribe_and_release(audio_data: np.ndarray):
    """転写完了後にストリームを解放する（次回録音中なら解放しない）。"""
    try:
        transcribe_and_type(audio_data)
    finally:
        close_persistent_stream(only_if_idle=True)


def _hotkey_worker_loop():
    """低レベルキーボードフックから切り離された専用ワーカースレッドでホットキー処理を実行する。"""
    global _enter_press_count, _enter_counting
    while True:
        event_kind = _hotkey_event_queue.get()
        try:
            if event_kind == "rec_down":
                if _enter_counting:
                    _enter_press_count += 1
                    log.info(f"Enter press count (rec key): {_enter_press_count}")
                    if _enter_press_count >= 3:
                        _execute_enter_count(_enter_press_count)
                    else:
                        _start_enter_timer()
                elif not is_recording:
                    on_press(None)
            elif event_kind == "rec_up":
                if is_recording:
                    on_release(None)
            elif event_kind == "enter_down":
                _enter_press_count += 1
                _enter_counting = True
                log.info(f"Enter hotkey press count: {_enter_press_count}")
                if _enter_press_count >= 3:
                    _execute_enter_count(_enter_press_count)
                else:
                    _start_enter_timer()
        except Exception as ex:
            log.error(f"Hotkey worker error ({event_kind}): {ex}", exc_info=True)


def _ensure_hotkey_worker():
    global _hotkey_worker_started
    with _hotkey_worker_lock:
        if not _hotkey_worker_started:
            threading.Thread(target=_hotkey_worker_loop, daemon=True, name="HotkeyWorker").start()
            _hotkey_worker_started = True


def hook_fn(e):
    """Windows低レベルキーボードフック（軽量判定とキュー投入のみ行い、絶対にブロックしない）。"""
    global _rec_key_down
    rec_mod = config.get("hotkey_modifier", "ctrl").lower()
    rec_key = config.get("hotkey_key", "space").lower()

    pressed_key = (e.name or "").lower()

    def mod_pressed(mod_str):
        if not mod_str or mod_str == "none":
            return True
        return all(keyboard.is_pressed(m.strip()) for m in mod_str.split("+"))

    is_rec_key = (pressed_key == rec_key and mod_pressed(rec_mod))
    enter_dedicated = config.get("enter_dedicated", False)

    e_mod = (config.get("enter_hotkey_modifier") or "").lower()
    e_key = (config.get("enter_hotkey_key") or "").lower()
    is_enter_key = bool(enter_dedicated and e_key and pressed_key == e_key and mod_pressed(e_mod))

    # KEY_UPは録音開始済み（またはキー押下追跡中）なら主キーだけでマッチ
    is_rec_key_up = (pressed_key == rec_key and (_rec_key_down or is_recording))

    # --- 録音ホットキー（常にEnterカウントも兼ねる） ---
    if is_rec_key or is_rec_key_up:
        if e.event_type == keyboard.KEY_DOWN and is_rec_key:
            if not _rec_key_down:
                _rec_key_down = True
                _hotkey_event_queue.put_nowait("rec_down")
            return False  # リピートも抑制
        elif e.event_type == keyboard.KEY_UP and (is_rec_key or is_rec_key_up):
            _rec_key_down = False
            _hotkey_event_queue.put_nowait("rec_up")
            return False

    # --- 専用Enterホットキー（enter_dedicated=True のときのみ有効） ---
    if is_enter_key:
        if e.event_type == keyboard.KEY_DOWN:
            _hotkey_event_queue.put_nowait("enter_down")
            return False

    return True


def start_listening():
    global _rec_key_down
    _rec_key_down = False
    _ensure_hotkey_worker()
    hotkey_str = config_manager.get_hotkey_string(config)
    log.info(f"Listening for hotkey: {hotkey_str}")
    keyboard.unhook_all()
    keyboard.hook(hook_fn, suppress=True)


def stop_listening():
    global _rec_key_down
    _rec_key_down = False
    keyboard.unhook_all()
    close_persistent_stream()
    log.info("Listening stopped.")


if __name__ == "__main__":
    init_model()
    start_listening()
    try:
        keyboard.wait()
    except KeyboardInterrupt:
        stop_listening()
