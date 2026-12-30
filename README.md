# KotobaWhisperIME v2.0.1

ホットキーを押している間だけ録音し、話した内容をリアルタイムにテキスト入力する **Windows 向けローカル日本語音声入力ツール** です。  
`kotoba-whisper` + `faster-whisper (CTranslate2)` により、音声データを外部へ送信せずローカル環境で高精度・高速に文字起こしを行います。

- 公式WEBサイト: https://k-nakashin.github.io/KotobaWhisperIME/

---

## 主な特徴

- **完全ローカル動作**: モデルのダウンロード時を除きインターネット接続不要。音声・テキストを外部送信しません。
- **GPU / CPU 両対応**: NVIDIA GPU（CUDA 12）による高速推論に対応（CUDA環境がない場合は自動で CPU / int8 へフォールバック）。
- **直感的なオーバーレイ UI**: 録音中の音量リング・経過時間、解析中のプログレスバーをフォーカスを奪わずフローティング表示。
- **柔軟なホットキー & Enter 連打アクション**: ホットキー長押しで録音、短押し回数（1〜3回）で `Enter` / `Shift+Enter` / `Ctrl+Enter` などの送信操作を割り当て可能。
- **ユーザー置換辞書**: よく使う固有名詞や表現を通常置換または正規表現で自動補正。

---

## 動作環境

- **OS**: Windows 10 / 11（64bit）
- **RAM**: 8GB 以上推奨
- **ストレージ**: 約 2GB 以上の空き容量（使用するモデルサイズによる）
- **GPU**: NVIDIA GPU（CUDA 12 対応）推奨（CPU 動作も可）
- **Python（ソースから実行 / ビルドする場合）**: Python 3.10+

---

## 使い方

1. アプリを起動します（初回は設定ウィンドウが開きます）。
2. 「**モデル管理**」タブから使用する Whisper モデルをダウンロードし、「使用する」をクリックします。  
   ※ 句読点の出力は使用するモデルによります（句読点が必要な場合は `Kotoba-Whisper v2.1` など対応モデルを選択してください）。
3. デフォルトのホットキー **`Ctrl + Space`** を押したまま話し、離すとカーソル位置へ自動入力されます。
4. タスクトレイアイコンから「ホーム」「モデル管理」「設定」「ログ」「終了」へアクセスできます。

---

## 開発・ビルド手順

### 1. 仮想環境の作成と依存パッケージのインストール

```powershell
py -m venv venv
venv\Scripts\python.exe -m pip install -U pip
venv\Scripts\python.exe -m pip install faster-whisper sounddevice numpy keyboard pyperclip pyautogui pystray pillow pywebview PySide6 huggingface_hub pynvml pyinstaller
```

> GPU（CUDA 12）を利用する場合は、必要に応じて `nvidia-cublas-cu12` および `nvidia-cuda-runtime-cu12` をインストールしてください。

### 2. 開発モードでの起動

```powershell
venv\Scripts\python.exe v2.0_dev\src\main.py
```

### 3. 配布用 EXE のビルド（PyInstaller）

```powershell
cd v2.0_dev
..\venv\Scripts\python.exe -m PyInstaller KotobaWhisperIME.spec --noconfirm
```

ビルドが完了すると `v2.0_dev/dist/KotobaWhisperIME/KotobaWhisperIME.exe` が生成されます。  
配布前に用途に応じた README を配置してください：

- **ZIP版**: `v2.0_dev/readme_src/README_zip.txt` → `v2.0_dev/dist/KotobaWhisperIME/README.txt`
- **インストーラー版**: `v2.0_dev/readme_src/README_installer.txt` → `v2.0_dev/dist/KotobaWhisperIME/README.txt`

### 4. インストーラー作成（Inno Setup 6）

```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" "v2.0_dev\KotobaWhisperIME_Setup.iss"
```

---

## ライセンス・謝辞

- 本ソフトウェアのソースコードは **MIT License** の下で公開されています（詳細は [LICENSE](LICENSE) を参照）。
- 音声認識モデルは本リポジトリおよび配布バイナリには同梱されておらず、利用者がアプリ内から別途ダウンロードして使用します。各モデルには独自のライセンスが適用されます：
  - [kotoba-whisper](https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0)（Kotoba Technologies / rinna Co., Ltd.） — **CC BY-NC 4.0 License（非商用）**  
    ※ 商用利用される場合は、MIT License の `Whisper Large-v3` または商用利用可能なカスタムモデルをご利用ください。
- 本ソフトウェアは以下のオープンソースライブラリを利用しています：
  - [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（SYSTRAN） — MIT License
  - [PySide6 (Qt for Python)](https://doc.qt.io/qtforpython-6/)（The Qt Company） — LGPL v3 License
  - [pystray](https://github.com/moses-palmer/pystray) — LGPL v3 License

---

## 連絡先

- X (Twitter): [@usf_theory](https://x.com/usf_theory)
- Web: https://k-nakashin.github.io/KotobaWhisperIME/
