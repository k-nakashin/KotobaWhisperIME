======================================
 KotobaWhisperIME v2.0.1
 Copyright (c) 2026 K.Nakashin
======================================

■ 概要
------
ホットキーを押している間だけ録音し、話した内容をテキストとして入力する
Windows向け日本語音声入力ツールです。
kotoba-whisper による高精度な日本語認識をローカルで処理します。
GPU対応（CUDA12)＆FasterWhisper(CT2)対応で超高速処理。
インターネット接続は不要です（モデルのダウンロード時を除く）。
音声データや認識データをネットに送らないので安全。

■ 動作要件
----------
- Windows 10 / 11（64bit）
- RAM: 8GB 以上推奨
- ストレージ: 約2GB以上の空き容量（モデルサイズによる）
- GPU: NVIDIA GPU（CUDA対応）推奨、CPU動作も可


■ インストール方法
------------------
1. KotobaWhisperIME_Setup.exe を実行してください。
2. 画面の指示に従ってインストールします。
   ※ 管理者権限は不要です。
3. 初回起動後、「モデル管理」タブからWhisperモデルをダウンロードしてください。
   (モデル選択はGPU/CPUにより異なります、上部の選び方も参考にしてください。)
4. 必要に応じて「設定」タブ下部から「Windows起動時に自動的に実行する」をオンオフできます。

■ 使い方
---------
1. Ctrl+Space を押している間録音して話せば入力されます。
2. タスクトレイのアイコンからアプリのメイン画面を開けます。
3. 設定画面でホットキーを確認・変更できます。
4. その他設定もメイン画面から行えます。

■ アンインストール方法
----------------------
【重要】アンインストール前に以下の手順を行ってください。

1. アプリを起動し、「設定」→「Windows起動時に自動起動」をオフにする。
   ※ オフにしないとアンインストール後もスタートアップに登録が残る場合があります。
2. アプリを終了する（タスクトレイアイコンを右クリック→「終了」）。
3. Windowsの「設定」→「アプリ」→「KotobaWhisperIME」からアンインストールする。

■ ライセンス
------------
本ソフトウェア本体は MIT License の下で公開されています。
なお、アプリ内からダウンロードする音声認識モデルおよび以下の依存ライブラリには
それぞれのライセンスが適用されます。

- kotoba-whisper（Kotoba Technologies / rinna Co., Ltd.）
  ライセンス: Creative Commons Attribution Non Commercial 4.0（非商用）
  https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0
  ※ 商用利用時は MIT License の Whisper Large-v3 等をご利用ください。

- faster-whisper（Guillaume Klein ほか）
  ライセンス: MIT License
  https://github.com/SYSTRAN/faster-whisper

- PySide6 / Qt for Python（The Qt Company）
  ライセンス: LGPL v3 License
  https://doc.qt.io/qtforpython-6/

- pystray（Moses Palmér）
  ライセンス: LGPL v3 License
  https://github.com/moses-palmer/pystray


■ 連絡先
---------
nakashin.usf@gmail.com
https://x.com/usf_theory
https://k-nakashin.github.io/KotobaWhisperIME/

======================================
