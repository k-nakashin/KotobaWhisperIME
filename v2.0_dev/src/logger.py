import os
import sys
import logging
from datetime import datetime

log_dir = "logs"
_file_handler: logging.FileHandler | None = None
_log_file: str | None = None
_boot_handler: logging.FileHandler | None = None

# メモリバッファ（最新500件）
_memory_records: list[dict] = []
_MEMORY_MAX = 500


class _MemoryHandler(logging.Handler):
    def emit(self, record: logging.LogRecord):
        from datetime import datetime
        _memory_records.append({
            "time": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
            "level": record.levelname,
            "name": record.name,
            "msg": record.getMessage(),
        })
        if len(_memory_records) > _MEMORY_MAX:
            _memory_records.pop(0)


def get_memory_log() -> list[dict]:
    return list(_memory_records)

BOOT_LOG_FILE = "bootlog.txt"

# bootlog に書かない INFO メッセージのキーワード（音声認識結果など個人情報）
_BOOTLOG_SUPPRESS_KEYWORDS = ("Result:", "Text pasted", "transcribe_and_type", "segments,")


class _BootLogFilter(logging.Filter):
    """WARNING以上 + 起動・モデル関連のINFO のみ通過させる。認識結果は除外。"""
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        if record.levelno == logging.INFO:
            msg = record.getMessage()
            if any(kw in msg for kw in _BOOTLOG_SUPPRESS_KEYWORDS):
                return False
            return True
        return False


def _init_boot_log():
    """起動時に bootlog.txt を初期化（毎回上書き）。"""
    global _boot_handler
    try:
        _boot_handler = logging.FileHandler(BOOT_LOG_FILE, mode='w', encoding='utf-8')
        _boot_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
        _boot_handler.addFilter(_BootLogFilter())
        logging.getLogger().addHandler(_boot_handler)
    except Exception as e:
        print(f"bootlog init failed: {e}")


def _ensure_log_dir():
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)


logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

# 起動直後から bootlog を開始
_init_boot_log()

# メモリハンドラを登録
_memory_handler = _MemoryHandler()
_memory_handler.setLevel(logging.DEBUG)
logging.getLogger().addHandler(_memory_handler)


def set_file_logging(enabled: bool):
    """デバッグログのファイル保存をON/OFFする。設定変更時に呼び出す。"""
    global _file_handler, _log_file
    root = logging.getLogger()

    if enabled:
        if _file_handler is not None:
            return
        _ensure_log_dir()
        _log_file = os.path.join(log_dir, f"debug_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
        _file_handler = logging.FileHandler(_log_file, encoding='utf-8')
        _file_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
        root.addHandler(_file_handler)
    else:
        if _file_handler is None:
            return
        root.removeHandler(_file_handler)
        try:
            _file_handler.close()
        except Exception:
            pass
        _file_handler = None


def get_logger(name):
    return logging.getLogger(name)


def log_system_info():
    logger = get_logger("SystemInfo")
    logger.info(f"Python Version: {sys.version}")
    logger.info(f"Platform: {sys.platform}")
    logger.info(f"Executable: {sys.executable}")
    logger.info(f"CWD: {os.getcwd()}")
    if hasattr(sys, '_MEIPASS'):
        logger.info(f"MEIPASS: {sys._MEIPASS}")
