import sys
import os
import types
import threading

# --debug 引数でWebView2のDevToolsポート9223を有効化
if '--debug' in sys.argv:
    os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = '--remote-debugging-port=9223'

# ============================================================
# 脱 FFmpeg: av ダミーモジュール注入
# ============================================================
try:
    import av
except ImportError:
    class _UniversalEmpty:
        def __init__(self, *args, **kwargs): pass
        def __getattr__(self, name): return _UniversalEmpty
        def __call__(self, *args, **kwargs): return _UniversalEmpty()
        def close(self): pass

    _av = types.ModuleType("av")
    _av.__version__ = "12.0.0"
    _av.audio = _UniversalEmpty()
    _av.container = _UniversalEmpty()
    _av.AudioFrame = _UniversalEmpty
    _av.InputContainer = _UniversalEmpty
    _av.OutputContainer = _UniversalEmpty
    sys.modules["av"] = _av
    sys.modules["av.audio"] = _av.audio
    sys.modules["av.container"] = _av.container

# ============================================================
# DLL 検索パス設定（dev / frozen 共通）
# ============================================================
if not getattr(sys, 'frozen', False):
    # 開発時: venv の nvidia パッケージ内 DLL を PATH に追加
    import glob as _glob
    _venv_root = os.path.dirname(os.path.dirname(sys.executable))
    _nvidia_bins = _glob.glob(os.path.join(_venv_root, "Lib", "site-packages", "nvidia", "**", "bin"), recursive=True)
    for _dll_dir in _nvidia_bins:
        if os.path.isdir(_dll_dir):
            os.environ["PATH"] = _dll_dir + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(_dll_dir)
            except Exception:
                pass

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(sys.executable)
    os.chdir(exe_dir)
    internal_dir = os.path.join(exe_dir, "_internal")
    if os.path.isdir(internal_dir):
        registered = set()
        for root, dirs, files in os.walk(internal_dir):
            if any(f.lower().endswith('.dll') for f in files):
                if root not in registered:
                    try:
                        os.add_dll_directory(root)
                        registered.add(root)
                    except Exception:
                        os.environ["PATH"] = root + os.pathsep + os.environ.get("PATH", "")

import logger
import config_manager as _cm_early
if _cm_early.load_config().get("debug_log", False):
    logger.set_file_logging(True)
log = logger.get_logger("Main")
logger.log_system_info()

# 多重起動防止
import ctypes
_kernel32 = ctypes.windll.kernel32
_mutex = _kernel32.CreateMutexW(None, False, "WhisperIME_Global_Mutex_2026")
if _kernel32.GetLastError() == 183:
    log.warning("Another instance is already running. Exiting.")
    sys.exit(0)

import core_logic
import webview_api
import overlay as _overlay
import pystray
from pystray import MenuItem as item, Menu
from PIL import Image
import webview

# ============================================================
# パス設定
# ============================================================
if getattr(sys, 'frozen', False):
    BASE_DIR   = os.path.dirname(sys.executable)
    _internal  = os.path.join(BASE_DIR, "_internal")
    UI_DIR     = os.path.join(_internal, "ui")
    ASSETS_DIR = os.path.join(_internal, "assets")
else:
    BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
    UI_DIR     = os.path.join(BASE_DIR, "..", "ui")
    ASSETS_DIR = os.path.join(BASE_DIR, "..", "assets")

APP_HTML     = os.path.abspath(os.path.join(UI_DIR, "app.html"))

# ============================================================
# グローバル
# ============================================================
window: webview.Window | None = None
tray_icon: pystray.Icon | None = None
api = webview_api.API()

# ウィンドウが破棄されたかどうか（×ボタンで隠す vs 終了）
_quitting = False


# ============================================================
# ウィンドウ操作
# ============================================================
def show_window(page: str | None = None):
    """ウィンドウを表示し、指定ページへ遷移する。"""
    global window
    if window is None:
        return

    def _show():
        try:
            window.show()
            if page:
                window.evaluate_js(f"navigateTo('{page}')")
        except Exception as e:
            log.error(f"show_window error: {e}")

    # pywebview のメインスレッドで実行する必要がある
    # evaluate_js はどのスレッドからでも呼べるが show() はメインスレッド推奨
    threading.Thread(target=_show, daemon=True).start()


def hide_window():
    global window
    if window:
        try:
            window.hide()
        except Exception as e:
            log.error(f"hide_window error: {e}")


# ============================================================
# トレイメニュー
# ============================================================
def _tray_navigate(page):
    def _cb(_icon, _item):
        show_window(page)
    return _cb


def _tray_about(_icon, _item):
    show_window()
    def _open_modal():
        import time; time.sleep(0.3)
        try:
            window.evaluate_js("document.getElementById('modal-about').classList.add('open')")
        except Exception as e:
            log.error(f"about modal error: {e}")
    threading.Thread(target=_open_modal, daemon=True).start()


def quit_app(_icon=None, _item=None):
    global _quitting, tray_icon
    _quitting = True
    log.info("Quitting application.")
    core_logic.stop_listening()
    if tray_icon:
        tray_icon.stop()
    if window:
        try:
            window.destroy()
        except Exception:
            pass


def build_tray_menu():
    return Menu(
        item("ホーム",       _tray_navigate("home"), default=True),
        item("モデル管理",   _tray_navigate("models")),
        item("設定",         _tray_navigate("settings")),
        item("ログ",         _tray_navigate("log")),
        Menu.SEPARATOR,
        item("About",        _tray_about),
        Menu.SEPARATOR,
        item("終了",         quit_app),
    )


# ============================================================
# ============================================================
# オーバーレイウィンドウ制御
# ============================================================
def _js_notify(js_expr: str):
    """メインウィンドウへJS通知"""
    if window:
        try:
            window.evaluate_js(js_expr)
        except Exception:
            pass



def on_show_overlay():
    _overlay.show_recording()
    _js_notify("typeof onRecordingStart === 'function' && onRecordingStart()")


def on_hide_overlay():
    _overlay.hide()
    _js_notify("typeof onRecordingEnd === 'function' && onRecordingEnd()")


def on_update_volume(vol: float):
    # 音声コールバックからの負荷を避けるため、Qtオーバーレイのみ更新する
    _overlay.set_volume(vol)


def on_transcribing(estimated_duration: float = 1.0):
    _overlay.set_transcribing_estimated_time(estimated_duration)
    _overlay.show_transcribing()
    _js_notify("typeof onTranscribing === 'function' && onTranscribing()")


def on_update_transcribe_progress(progress: float):
    _overlay.update_transcribing_progress(progress)


def on_ready(error=None):
    if error != "LOADING":
        _overlay.hide_splash()
    cfg = _cm_early.load_config()
    if cfg.get("show_on_startup", True):
        show_window()
    if error and error != "LOADING":
        _js_notify(f"typeof onModelError === 'function' && onModelError({repr(error)})")
    elif not error:
        _js_notify("typeof onModelReady === 'function' && onModelReady()")


def on_progress(model_name: str, progress: float):
    _js_notify(f"typeof onDownloadProgress === 'function' && onDownloadProgress({repr(model_name)}, {progress:.2f})")


# ============================================================
# pywebview ウィンドウ on_closing
# ============================================================
def on_window_closing():
    """× ボタン: ウィンドウを隠してトレイに常駐。"""
    if _quitting:
        return True
    hide_window()
    return False


# ============================================================
# スクリーンショット自動撮影
# ============================================================
def _run_screenshot_mode():
    """--screenshot 引数で起動したとき、全画面・全ポップアップを自動撮影して終了する。"""
    import time
    import pyautogui
    import os as _os

    out_dir = _os.path.join(BASE_DIR, "screenshots")
    _os.makedirs(out_dir, exist_ok=True)

    def _wait(sec=0.6):
        time.sleep(sec)

    def _shot(name):
        _wait(1.0)
        x, y, w, h = window.x, window.y, window.width, window.height
        img = pyautogui.screenshot()
        img = img.crop((x, y, x + w, y + h))
        path = _os.path.join(out_dir, f"{name}.png")
        img.save(path)
        log.info(f"Screenshot saved: {path}")

    def _js(expr):
        window.evaluate_js(expr)
        _wait(0.4)

    def _go(page):
        window.evaluate_js(f"navigateTo('{page}')")
        _bring_to_front()
        _wait(0.8)
        # エラートースト・モーダルが自動表示された場合は非表示に
        window.evaluate_js("(function(){ var t=document.getElementById('toast'); if(t) t.style.opacity='0'; var m=document.getElementById('modal-model-error'); if(m) m.classList.remove('open'); })()")

    def _bring_to_front():
        import ctypes
        hwnd = ctypes.windll.user32.FindWindowW(None, "KotobaWhisperIME")
        if hwnd:
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE

    def _capture_all():
        _wait(2.0)  # 起動待ち
        window.show()
        _wait(1.5)
        # モーダル自動表示を抑制（スクショモード）
        window.evaluate_js("window._screenshotMode = true; sessionStorage.setItem('no-model-shown','1');")
        _bring_to_front()
        _wait(0.5)

        # ページ
        _go("home");     _shot("01_home")
        _go("models");   _shot("02_models")
        _go("settings"); _shot("03_settings")
        _go("log");      _shot("04_log")
        _go("dict");     _shot("05_dict")

        # モデル管理に戻してポップアップ
        _go("models")
        _js("document.getElementById('modal-model-guide').classList.add('open')")
        _shot("06_popup_model_guide")
        _js("document.getElementById('modal-model-guide').classList.remove('open')")

        # よく使う言葉ヘルプポップアップ
        _go("dict")
        _js("document.getElementById('modal-dict-guide').classList.add('open')")
        _shot("07_popup_dict_guide")
        _js("document.getElementById('modal-dict-guide').classList.remove('open')")

        # Aboutポップアップ
        _go("home")
        _js("document.getElementById('modal-about').classList.add('open')")
        _shot("08_popup_about")
        _js("document.getElementById('modal-about').classList.remove('open')")

        # モデル未設定ポップアップ
        _js("document.getElementById('modal-no-model').classList.add('open')")
        _shot("09_popup_no_model")
        _js("document.getElementById('modal-no-model').classList.remove('open')")

        # モデルエラートースト
        _js("(function(){ var t=document.getElementById('toast'); if(!t){ t=document.createElement('div'); t.id='toast'; t.style.cssText='position:fixed;bottom:24px;left:50%;transform:translateX(-50%);padding:12px 24px;border-radius:8px;font-size:0.9rem;font-weight:600;z-index:9999;'; document.body.appendChild(t); } t.style.background='#EF4444'; t.textContent='モデルエラー: モデルが見つかりません'; t.style.opacity='1'; })()")
        _shot("10_toast_model_error")
        _js("(function(){ var t=document.getElementById('toast'); if(t) t.style.opacity='0'; })()")

        from PySide6.QtWidgets import QApplication as _QApp
        _dpr = _QApp.primaryScreen().devicePixelRatio()

        def _shot_widget(name, widget, lx=None, ly=None):
            from PIL import ImageDraw as _ID, Image as _Img
            _wait(0.8)
            # 座標は引数で上書き可能（move後のgeometry()は遅延があるため）
            g = widget.geometry()
            gx = lx if lx is not None else g.x()
            gy = ly if ly is not None else g.y()
            x = int(gx * _dpr)
            y = int(gy * _dpr)
            w = int(g.width() * _dpr)
            h = int(g.height() * _dpr)
            log.info(f"{name}: logical=({g.x()},{g.y()},{g.width()},{g.height()}) physical=({x},{y},{w},{h}) dpr={_dpr}")
            img = pyautogui.screenshot()
            img = img.crop((x, y, x + w, y + h)).convert("RGBA")
            # 角丸透過処理
            mask = _Img.new("L", (w, h), 0)
            _ID.Draw(mask).rounded_rectangle((0, 0, w, h), radius=int(16 * _dpr), fill=255)
            img.putalpha(mask)
            img.save(_os.path.join(out_dir, f"{name}.png"))
            log.info(f"Screenshot saved: {name}.png")

        # スプラッシュ（ウォームアップ中）
        import overlay as _ov
        from PySide6.QtWidgets import QApplication as _QApp2
        _screen = _QApp2.primaryScreen().geometry()
        _overlay.show_splash("ウォームアップしています...")
        _sp = _ov._splash
        _sw = int(_screen.width() / _dpr)
        _sh = int(_screen.height() / _dpr)
        _cx = (_sw - _sp.W) // 2
        _cy = (_sh - _sp.H) // 2
        _sp.move(_cx, _cy)
        _wait(0.3)
        _shot_widget("11_splash_warmup", _sp, lx=_cx, ly=_cy)
        _overlay.hide_splash()
        _wait(0.3)

        # 録音中オーバーレイ
        _overlay.show_recording()
        _overlay.set_volume(0.6)
        _ov_win = _ov._overlay
        _ox = (_sw - _ov_win.W) // 2
        _oy = (_sh - _ov_win.H) // 2
        _ov_win.move(_ox, _oy)
        _wait(0.3)
        _shot_widget("12_overlay_recording", _ov_win, lx=_ox, ly=_oy)

        # 解析中オーバーレイ
        _overlay.show_transcribing()
        _ov_win.move(_ox, _oy)
        _wait(0.3)
        _shot_widget("13_overlay_transcribing", _ov_win, lx=_ox, ly=_oy)
        _overlay.hide()
        _wait(0.3)

        log.info("Screenshot mode done. Quitting.")
        _wait(0.5)
        quit_app()

    threading.Thread(target=_capture_all, daemon=True).start()


# ============================================================
# エントリポイント
# ============================================================
if __name__ == "__main__":
    # webview_api のナビゲートコールバック設定
    webview_api.set_navigate_callback(lambda page: show_window(page))

    # core_logic に UI コールバック登録
    core_logic.set_ui_callbacks(
        on_show_overlay,
        on_hide_overlay,
        on_update_volume,
        on_transcribing,
        on_update_transcribe_progress,
        on_ready,
        on_progress,
        splash_cb=_overlay.show_splash,
    )

    # モデルが存在すれば起動後すぐに読み込み開始
    cfg = _cm_early.load_config()
    model_id = cfg.get("model_id", "")
    screenshot_mode = "--screenshot" in sys.argv
    if screenshot_mode:
        pass  # スクショモードはモデルロードをスキップ
    elif core_logic.check_model_exists(model_id):
        log.info(f"Model {model_id} found. Initializing...")
        _overlay.show_splash("起動しています...")
        threading.Thread(target=core_logic.init_model, daemon=True).start()
        core_logic.start_listening()
    else:
        log.warning("Model not found.")
        # モデル未設定・未ダウンロードなら強制表示（設定しないと使えないため）
        def _show_delayed():
            import time; time.sleep(2)
            show_window()
        threading.Thread(target=_show_delayed, daemon=True).start()

    # pystray セットアップ
    try:
        tray_image = Image.open(os.path.join(ASSETS_DIR, "kotoba-whisper-ime.png"))
    except Exception:
        tray_image = Image.new("RGB", (64, 64), "black")

    tray_icon = pystray.Icon(
        "KotobaWhisperIME",
        tray_image,
        "KotobaWhisperIME",
        build_tray_menu(),
    )

    threading.Thread(target=tray_icon.run, daemon=True).start()

    # pywebview ウィンドウ作成
    window = webview.create_window(
        title="KotobaWhisperIME",
        url=f"file:///{APP_HTML.replace(os.sep, '/')}",
        js_api=api,
        width=1024,
        height=650,
        resizable=False,
        on_top=False,
        hidden=True,
    )
    window.events.closing += on_window_closing

    if screenshot_mode:
        _run_screenshot_mode()

    log.info("Starting KotobaWhisperIME v2.0.1...")
    webview.start(debug=cfg.get("debug_log", False))

    # webview.start() がリターンしたら終了処理
    if not _quitting:
        quit_app()
