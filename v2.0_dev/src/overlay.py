"""
録音/解析状態を表示するフローティングオーバーレイ（PySide6版）
スプラッシュウィンドウも兼ねる。フォーカスを奪わない。
"""
import sys
import time
import math
import threading
import ctypes
import logger

from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QEasingCurve, QPropertyAnimation, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QBrush, QPainterPath, QPolygonF

log = logger.get_logger("Overlay")

WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080


def _set_noactivate(hwnd):
    """Windowsウィンドウがフォーカスを一切奪わないように設定"""
    try:
        GWL_EXSTYLE = -20
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                             style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


# ============================================================
# Qt アプリケーション（シングルトン）
# ============================================================
_app: QApplication | None = None
_overlay: "OverlayWindow | None" = None
_splash: "SplashWindow | None" = None


def _ensure_app():
    global _app
    if _app is None:
        _app = QApplication.instance() or QApplication(sys.argv)


# ============================================================
# シグナルブリッジ（スレッド → UI スレッド）
# ============================================================
class _Bridge(QObject):
    show_recording_sig    = Signal()
    show_transcribing_sig = Signal()
    hide_sig              = Signal()
    set_volume_sig        = Signal(float)
    show_splash_sig       = Signal(str)
    hide_splash_sig       = Signal()
    update_splash_sig     = Signal(str, float)
    update_transcribing_progress_sig = Signal(float)
    set_estimated_time_sig = Signal(float)


_bridge: _Bridge | None = None


# ============================================================
# 共通ベースウィンドウ
# ============================================================
class _BaseWindow(QWidget):
    def __init__(self, w, h, center=True):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        screen = QApplication.primaryScreen().geometry()
        if center:
            x = (screen.width() - w) // 2
            y = (screen.height() - h) // 2
        else:
            margin = 24
            x = screen.width() - w - margin
            y = screen.height() - h - margin - 48  # タスクバー分
        self.setGeometry(x, y, w, h)
        self._fade_in_anim: QPropertyAnimation | None = None
        self._fade_op_anim: QPropertyAnimation | None = None
        self._fade_geo_anim: QPropertyAnimation | None = None
        self._orig_geo = None

    def _stop_animations(self):
        """進行中のフェードイン・フェードアウトアニメーションを停止し、ジオメトリと不透明度を復元する。"""
        if self._fade_in_anim is not None:
            self._fade_in_anim.stop()
            self._fade_in_anim = None
        if self._fade_op_anim is not None:
            try:
                self._fade_op_anim.finished.disconnect()
            except Exception:
                pass
            self._fade_op_anim.stop()
            self._fade_op_anim = None
        if self._fade_geo_anim is not None:
            self._fade_geo_anim.stop()
            self._fade_geo_anim = None
        if self._orig_geo is not None:
            self.setGeometry(self._orig_geo)
            self._orig_geo = None
        self.setWindowOpacity(1.0)

    def showEvent(self, event):
        super().showEvent(event)
        self.setWindowOpacity(1.0)
        try:
            hwnd = int(self.winId())
            _set_noactivate(hwnd)
        except Exception:
            pass

    def fade_in(self, duration=300):
        self._stop_animations()
        self.setWindowOpacity(0.0)
        self.show()
        self._fade_in_anim = QPropertyAnimation(self, b"windowOpacity")
        self._fade_in_anim.setDuration(duration)
        self._fade_in_anim.setStartValue(0.0)
        self._fade_in_anim.setEndValue(1.0)
        self._fade_in_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_in_anim.start()

    def apple_fade_out(self, duration=350, callback=None):
        """opacity 0 + 少しスケールアップしながら消えるApple風アニメーション"""
        self._stop_animations()
        if not self.isVisible():
            if callback:
                callback()
            return

        orig_geo = self.geometry()
        self._orig_geo = orig_geo
        expand = 10
        target_geo = orig_geo.adjusted(-expand // 2, -expand // 2, expand // 2, expand // 2)

        self._fade_op_anim = QPropertyAnimation(self, b"windowOpacity")
        self._fade_op_anim.setDuration(duration)
        self._fade_op_anim.setStartValue(1.0)
        self._fade_op_anim.setEndValue(0.0)
        self._fade_op_anim.setEasingCurve(QEasingCurve.Type.OutQuart)

        self._fade_geo_anim = QPropertyAnimation(self, b"geometry")
        self._fade_geo_anim.setDuration(duration)
        self._fade_geo_anim.setStartValue(orig_geo)
        self._fade_geo_anim.setEndValue(target_geo)
        self._fade_geo_anim.setEasingCurve(QEasingCurve.Type.OutQuart)

        def _on_done():
            self.hide()
            if self._orig_geo is not None:
                self.setGeometry(self._orig_geo)
                self._orig_geo = None
            self.setWindowOpacity(1.0)
            if callback:
                callback()

        self._fade_op_anim.finished.connect(_on_done)
        self._fade_op_anim.start()
        self._fade_geo_anim.start()


# ============================================================
# 録音オーバーレイ（右下 or 中央）
# ============================================================
class OverlayWindow(_BaseWindow):
    W, H = 320, 100

    def __init__(self):
        super().__init__(self.W, self.H, center=True)
        self._state = "hidden"
        self._volume = 0.0
        self._display_volume = 0.0
        self._estimated_total_time = 1.0
        self._display_progress = 0.0
        self._start_time = 0.0
        self._t0 = time.time()
        self._easing = QEasingCurve(QEasingCurve.Type.OutCubic)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        # 非表示時はタイマーを停止し、表示時のみ30fpsで稼働させる

    def _tick(self):
        # 音量をイージングで補間（速く上がって、ゆっくり下がる）
        target = self._volume
        diff = target - self._display_volume
        if abs(diff) > 0.001:
            # 上昇は速く、下降はゆっくり
            speed = 0.25 if diff > 0 else 0.08
            self._display_volume += diff * speed
        else:
            self._display_volume = target
            
        # 解析進捗の推定アニメーション
        if self._state == "transcribing":
            elapsed = time.time() - self._start_time
            # 推定時間に基づく進捗（最大 99% まで）
            ratio = min(0.99, elapsed / max(0.1, self._estimated_total_time))
            target_p = ratio * 100.0
            
            # バーを滑らかに動かす
            diff = target_p - self._display_progress
            if diff > 0:
                self._display_progress += diff * 0.1  # 追従を少し滑らかに
            else:
                self._display_progress = target_p

        self.update()

    def set_state(self, state: str):
        self._stop_animations()
        self._state = state
        if state == "recording":
            self._start_time = time.time()
            self._volume = 0.0
            self._display_volume = 0.0
            if not self._timer.isActive():
                self._timer.start(33)
            self.show()
            self.raise_()
        elif state == "transcribing":
            self._start_time = time.time()
            self._display_progress = 0.0
            if not self._timer.isActive():
                self._timer.start(33)
            self.show()
            self.raise_()
        else:
            self._timer.stop()
            self.hide()

    def set_volume(self, vol: float):
        self._volume = vol

    def set_transcribing_progress(self, progress: float):
        # 实际の進捗（100%など）が来たらスナップさせる
        if progress > self._display_progress:
            self._display_progress = progress
        self.update()

    def set_estimated_time(self, seconds: float):
        self._estimated_total_time = seconds

    def paintEvent(self, _event):
        if self._state == "hidden":
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.W, self.H
        r = 16

        # 背景（半透明ダーク）
        p.setBrush(QBrush(QColor(20, 20, 28, 220)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(0, 0, w, h, r, r)

        # 枠線
        p.setPen(QPen(QColor(60, 60, 80, 180), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(1, 1, w-2, h-2, r, r)

        t = time.time() - self._t0

        if self._state == "recording":
            self._draw_recording(p, t)
        elif self._state == "transcribing":
            self._draw_transcribing(p, t)

        p.end()

    def _draw_recording(self, p, t):
        w, h = self.W, self.H
        # リング
        cx, cy = 52, h // 2
        ring_r = 30

        # 背景リング
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(40, 60, 60), 4))
        p.drawEllipse(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2)

        # 音量リング（グロー多層重ね）
        arc_len = max(30, int(self._display_volume * 300))
        angle_start = int((-t * 120) % 360) * 16
        glow_layers = [
            (20, 0, 255, 180, 20),   # 最外層: 太く・薄い
            (14, 0, 240, 165, 50),
            (10, 0, 230, 155, 90),
            (6,  0, 225, 150, 140),
            (4,  0, 220, 160, 255),  # 最内層: 細く・不透明
        ]
        for width, r, g, b, alpha in glow_layers:
            pen = QPen(QColor(r, g, b, alpha), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2, angle_start, arc_len * 16)

        # マイクアイコン
        mic_color = QColor(0, 220, 160)
        mw, mh = 10, 16
        mx = cx - mw // 2
        my = cy - mh // 2 - 4
        # グロー（マイク本体を大きめ・低透明度で重ねる）
        p.setPen(Qt.PenStyle.NoPen)
        for gw in [6, 4, 2]:
            glow_path = QPainterPath()
            glow_path.addRoundedRect(mx - gw, my - gw, mw + gw*2, mh + gw*2, (mw + gw*2) / 2, (mw + gw*2) / 2)
            p.setBrush(QBrush(QColor(0, 220, 160, 15)))
            p.drawPath(glow_path)
        # マイク本体（カプセル形）
        p.setBrush(QBrush(mic_color))
        path = QPainterPath()
        path.addRoundedRect(mx, my, mw, mh, mw / 2, mw / 2)
        p.drawPath(path)
        # マイクスタンド弧（U字）
        pen_mic = QPen(mic_color, 2.5)
        pen_mic.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen_mic)
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc_x = cx - 9
        arc_y = my + mh - 7
        p.drawArc(arc_x, arc_y, 18, 14, 0, -180 * 16)
        # スタンド縦棒
        p.drawLine(cx, arc_y + 14, cx, arc_y + 18)
        # スタンド台座
        p.drawLine(cx - 5, arc_y + 18, cx + 5, arc_y + 18)

        # テキスト
        elapsed = int(time.time() - self._start_time)
        mm, ss = divmod(elapsed, 60)
        time_str = f"{mm:02d}:{ss:02d}"

        p.setPen(QColor(220, 220, 230))
        font = QFont("Arial", 10, QFont.Weight.Bold)
        p.setFont(font)
        p.drawText(110, 22, w - 118, 24, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "録音中...")

        font2 = QFont("Arial", 18, QFont.Weight.Bold)
        p.setFont(font2)
        p.setPen(QColor(0, 220, 160))
        p.drawText(110, 44, w - 118, 32, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, time_str)

        # REC. テキスト（右寄せ）
        font3 = QFont("Arial", 18, QFont.Weight.Bold)
        p.setFont(font3)
        p.setPen(QColor(0, 220, 160, 180))
        p.drawText(110, 44, w - 118, 32, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "REC.")

        # 音量レベルゲージ
        bar_x, bar_y = 110, 76
        bar_w, bar_h = w - 122, 6
        # 背景
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(30, 60, 50)))
        p.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 3, 3)
        # レベル（同色系ネオングリーン）
        filled = int(bar_w * min(self._display_volume, 1.0))
        if filled > 0:
            p.setBrush(QBrush(QColor(0, 220, 160)))
            p.drawRoundedRect(bar_x, bar_y, filled, bar_h, 3, 3)

    def _draw_transcribing(self, p, t):
        w, h = self.W, self.H
        cx, cy = 52, h // 2
        ring_r = 30
        icon_color = QColor(0, 160, 255)

        # 背景リング
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(30, 50, 70), 4))
        p.drawEllipse(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2)

        # 回転ブルーリング（グロー多層）
        angle = int((-t * 150) % 360) * 16
        arc_len = 100 * 16
        glow_layers = [
            (20, 0, 140, 255, 20),
            (14, 0, 150, 255, 50),
            (10, 0, 155, 255, 90),
            (6,  0, 160, 255, 140),
            (4,  0, 160, 255, 255),
        ]
        for width, r, g, b, alpha in glow_layers:
            pen = QPen(QColor(r, g, b, alpha), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2, angle, arc_len)

        # 波形アイコン（縦棒5本、サイン波で高さが変わる）
        import math as _math
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(icon_color))
        bar_count = 5
        bar_w = 4
        bar_gap = 3
        total = bar_count * bar_w + (bar_count - 1) * bar_gap
        bx = cx - total // 2
        max_h = 18
        for i in range(bar_count):
            phase = t * 4 + i * 0.8
            bh = int(max_h * (0.3 + 0.7 * abs(_math.sin(phase))))
            x = bx + i * (bar_w + bar_gap)
            y = cy - bh // 2
            p.drawRoundedRect(x, y, bar_w, bh, 2, 2)

        # テキスト
        p.setPen(QColor(220, 220, 230))
        font = QFont("Arial", 10, QFont.Weight.Bold)
        p.setFont(font)
        p.drawText(110, 22, w - 118, 24, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "音声認識中...")

        font2 = QFont("Arial", 18, QFont.Weight.Bold)
        p.setFont(font2)
        p.setPen(icon_color)
        p.drawText(110, 44, w - 118, 32, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "AI 処理中")

        # 解析プログレスバー
        bar_x, bar_y = 110, 76
        bar_w, bar_h = w - 122, 6
        
        # 背景
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(30, 50, 70)))
        p.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 3, 3)
        # プログレス（明るいブルー）
        filled = int(bar_w * min(self._display_progress / 100.0, 1.0))
        if filled > 0:
            p.setBrush(QBrush(QColor(0, 160, 255)))
            p.drawRoundedRect(bar_x, bar_y, filled, bar_h, 3, 3)


# ============================================================
# スプラッシュウィンドウ（中央）
# ============================================================
class SplashWindow(_BaseWindow):
    W, H = 400, 120

    def __init__(self):
        super().__init__(self.W, self.H, center=True)
        self._message = "モデルを読み込んでいます..."
        self._progress = -1.0
        self._t0 = time.time()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        # 表示時のみ30fpsタイマーを稼働させる

    def showEvent(self, event):
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start(33)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def update_status(self, message: str, progress: float = -1.0):
        self._message = message
        self._progress = progress
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.W, self.H
        r = 16
        t = time.time() - self._t0
        icon_color = QColor(0, 160, 255)

        # 背景
        p.setBrush(QBrush(QColor(20, 20, 28, 230)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(0, 0, w, h, r, r)

        # 枠線
        p.setPen(QPen(QColor(60, 60, 80, 180), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(1, 1, w-2, h-2, r, r)

        # リング（グロー多層）
        cx, cy = 52, h // 2
        ring_r = 30
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(30, 50, 70), 4))
        p.drawEllipse(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2)

        angle = int((-t * 150) % 360) * 16
        arc_len = 100 * 16
        glow_layers = [
            (20, 0, 140, 255, 20),
            (14, 0, 150, 255, 50),
            (10, 0, 155, 255, 90),
            (6,  0, 160, 255, 140),
            (4,  0, 160, 255, 255),
        ]
        for width, r2, g2, b2, alpha in glow_layers:
            pen = QPen(QColor(r2, g2, b2, alpha), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(cx - ring_r, cy - ring_r, ring_r*2, ring_r*2, angle, arc_len)

        # 砂時計アイコン（リング内・砂が落ちてひっくり返るアニメ）
        hg_w, hg_h = 16, 20
        cycle = 3.0
        phase = (t % cycle) / cycle          # 0.0〜1.0
        flip_start = 0.85                    # 85%で砂が溜まり切り→回転開始
        if phase < flip_start:
            # 静止（砂が落ちる）
            rot_deg = 0.0
            sand_ratio = phase / flip_start  # 0→1で砂が増える
        else:
            # 素早く180度回転
            flip_phase = (phase - flip_start) / (1.0 - flip_start)  # 0→1
            rot_deg = flip_phase * 180.0
            sand_ratio = 1.0

        p.save()
        p.translate(cx, cy)
        p.rotate(rot_deg)

        hx = -hg_w // 2
        hy = -hg_h // 2
        mid_x = 0
        mid_y_top = -1
        mid_y_bot = 1

        # 砂時計輪郭（グロー多層）
        for gw, ga in [(6, 25), (4, 60), (2, 160), (1, 255)]:
            pen = QPen(QColor(0, 160, 255, ga), gw)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            # 上三角
            p.drawPolyline(QPolygonF([
                QPointF(hx,        hy),
                QPointF(hx + hg_w, hy),
                QPointF(mid_x,     mid_y_top),
                QPointF(hx,        hy),
            ]))
            # 下三角
            p.drawPolyline(QPolygonF([
                QPointF(mid_x,     mid_y_bot),
                QPointF(hx,        hy + hg_h),
                QPointF(hx + hg_w, hy + hg_h),
                QPointF(mid_x,     mid_y_bot),
            ]))
            # 上下の横線
            p.drawLine(int(hx - 1), int(hy),        int(hx + hg_w + 1), int(hy))
            p.drawLine(int(hx - 1), int(hy + hg_h), int(hx + hg_w + 1), int(hy + hg_h))

        # 砂の描画（上から減り、下に溜まる）
        # 座標系: translate(cx,cy)済み。hy=-10, hy+hg_h=10, mid_y_top=-1, mid_y_bot=1
        top_apex_y = mid_y_top   # 上三角の頂点（くびれ上）
        top_base_y = hy + 1      # 上三角の底辺
        bot_apex_y = mid_y_bot   # 下三角の頂点（くびれ下）
        bot_base_y = hy + hg_h - 1  # 下三角の底辺
        half_w = hg_w // 2 - 1   # 底辺の半幅

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(0, 180, 255, 200)))

        top_tri_h = abs(top_apex_y - top_base_y)  # 8
        bot_tri_h = bot_base_y - bot_apex_y        # 8

        # 上三角の砂（減る）— 三角形、頂点固定、残量(1-ratio)で高さ決定
        top_remain = 1.0 - sand_ratio
        top_sand_h = int(top_tri_h * top_remain)
        if top_sand_h > 0:
            sand_top_y = top_apex_y - top_sand_h
            frac = top_sand_h / top_tri_h
            spread = int(half_w * frac)
            p.drawPolygon(QPolygonF([
                QPointF(-spread, sand_top_y),
                QPointF( spread, sand_top_y),
                QPointF(0,       top_apex_y),
            ]))

        # 下三角の砂（増える）— 底辺固定、下から上に向かって台形で増える
        # 三角形の面積はh²に比例するので、面積を sand_ratio に比例させるには h = sqrt(ratio)
        bot_frac = math.sqrt(sand_ratio)
        bot_sand_h = int(bot_tri_h * bot_frac)
        if bot_sand_h > 0:
            sand_top_y = bot_base_y - bot_sand_h   # 下から上へ
            spread = int(half_w * bot_frac)
            p.drawPolygon(QPolygonF([
                QPointF(-spread, sand_top_y),
                QPointF( spread, sand_top_y),
                QPointF( half_w, bot_base_y),
                QPointF(-half_w, bot_base_y),
            ]))

        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)

        # タイトル（小）
        p.setPen(QColor(220, 220, 230))
        font = QFont("Arial", 10, QFont.Weight.Bold)
        p.setFont(font)
        p.drawText(110, 22, w - 118, 24, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Kotoba Whisper IME v2.0.1")

        # メッセージ（大）
        font2 = QFont("Arial", 14, QFont.Weight.Bold)
        p.setFont(font2)
        p.setPen(icon_color)
        p.drawText(110, 54, w - 118, 28, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._message)

        # プログレスバー
        bar_x, bar_y = 110, h - 20
        bar_w, bar_h = w - 122, 6

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(30, 50, 70)))
        p.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 3, 3)

        if self._progress >= 0:
            filled_w = int(bar_w * min(self._progress / 100.0, 1.0))
            fill_x = bar_x
        else:
            pos = (t * 0.7) % 1.2
            fill_start = max(0.0, pos - 0.35)
            fill_end = min(1.0, pos)
            filled_w = int(bar_w * (fill_end - fill_start))
            fill_x = bar_x + int(bar_w * fill_start)

        if filled_w > 0:
            p.setBrush(QBrush(icon_color))
            p.drawRoundedRect(fill_x, bar_y, filled_w, bar_h, 3, 3)

        p.end()


# ============================================================
# Qt イベントループ（バックグラウンドスレッド）
# ============================================================
_ready = threading.Event()


def _run_qt():
    global _app, _overlay, _splash, _bridge
    _ensure_app()

    _bridge = _Bridge()
    _overlay = OverlayWindow()
    _splash = SplashWindow()

    def _show_splash(msg: str):
        _splash.update_status(msg)
        if not _splash.isVisible() or _splash._fade_op_anim is not None:
            _splash.fade_in()
        _splash.raise_()

    _bridge.show_recording_sig.connect(lambda: _overlay.set_state("recording"))
    _bridge.show_transcribing_sig.connect(lambda: _overlay.set_state("transcribing"))
    _bridge.hide_sig.connect(lambda: _overlay.apple_fade_out(callback=lambda: _overlay.set_state("hidden")))
    _bridge.set_volume_sig.connect(_overlay.set_volume)
    _bridge.show_splash_sig.connect(_show_splash)
    _bridge.hide_splash_sig.connect(lambda: _splash.apple_fade_out())
    _bridge.update_splash_sig.connect(lambda msg, prog: _splash.update_status(msg, prog))
    _bridge.update_transcribing_progress_sig.connect(_overlay.set_transcribing_progress)
    _bridge.set_estimated_time_sig.connect(_overlay.set_estimated_time)

    _ready.set()
    _app.exec()


def _start():
    threading.Thread(target=_run_qt, daemon=True).start()
    _ready.wait(timeout=5)


_start()


# ============================================================
# 公開API（スレッドセーフ）
# ============================================================
def show_recording():
    if _bridge:
        _bridge.show_recording_sig.emit()


def show_transcribing():
    if _bridge:
        _bridge.show_transcribing_sig.emit()


def set_volume(vol: float):
    if _bridge:
        _bridge.set_volume_sig.emit(vol)


def hide():
    if _bridge:
        _bridge.hide_sig.emit()


def show_splash(message: str = "モデルを読み込んでいます..."):
    if _bridge:
        _bridge.show_splash_sig.emit(message)


def hide_splash():
    if _bridge:
        _bridge.hide_splash_sig.emit()


def update_splash(message: str, progress: float = -1.0):
    if _bridge:
        _bridge.update_splash_sig.emit(message, progress)


def update_transcribing_progress(progress: float):
    if _bridge:
        _bridge.update_transcribing_progress_sig.emit(progress)


def set_transcribing_estimated_time(seconds: float):
    if _bridge:
        _bridge.set_estimated_time_sig.emit(seconds)
