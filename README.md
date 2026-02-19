# Kindle Capture

macOS の Kindle アプリからページを自動キャプチャし、PNG画像群 + PDF として出力するツール。

## 必要環境

- macOS
- Python 3.10+
- Kindle アプリ (Amazon Kindle)
- macOS 権限:
  - **画面収録** (Screen Recording): システム設定 → プライバシーとセキュリティ → 画面収録
  - **アクセシビリティ** (Accessibility): システム設定 → プライバシーとセキュリティ → アクセシビリティ

## インストール

```bash
pip install -r requirements.txt
```

依存パッケージ: `Pillow`, `pyautogui`, `img2pdf`

## 使い方

### 1. キャリブレーション（初回推奨）

テストキャプチャを1枚撮って、ウィンドウの座標やページ領域を確認します。

```bash
python kindle_capture.py --calibrate
```

### 2. キャプチャ実行

```bash
# ページ数を指定して実行
python kindle_capture.py --name "書籍名" --pages 300

# 自動停止モード（最終ページを重複検知で自動判定）
python kindle_capture.py --name "書籍名" --auto-stop

# ページ領域を自動検出してトリミング
python kindle_capture.py --name "書籍名" --pages 300 --auto-crop

# 手動でトリミング座標を指定
python kindle_capture.py --name "書籍名" --pages 300 --crop 100,90,700,460
```

キャプチャ中に `Ctrl+C` で安全に中断できます（現在のページ保存後に停止）。

## オプション一覧

| オプション | 説明 | デフォルト |
|---|---|---|
| `--name` | 書籍名（出力フォルダ名） | **必須** |
| `--pages` | 総ページ数 | - |
| `--auto-stop` | 重複検知で自動停止 | `false` |
| `--crop x,y,w,h` | トリミング座標（ピクセル単位） | - |
| `--auto-crop` | ページ領域を自動検出してトリミング | `false` |
| `--delay` | ページめくり間隔（秒） | `1.5` |
| `--start` | 開始ページ番号（途中再開用） | `1` |
| `--output` | 出力ディレクトリ | `./output` |
| `--calibrate` | テストキャプチャで座標確認 | - |
| `--no-pdf` | PDF 生成をスキップ | `false` |
| `--countdown` | 開始前カウントダウン秒数 | `5` |

`--pages` と `--auto-stop` のいずれかが必須です。`--crop` と `--auto-crop` は排他（同時指定不可）です。

## `--auto-crop` について

`--auto-crop` は、最初の1ページのスクリーンショットからページ領域（白い矩形）を自動検出し、以降全ページに同じトリミングを適用します。

Kindle ウィンドウのツールバーや黒い余白を自動で除去できるため、`--calibrate` で座標を調べて `--crop` に手入力する手間が省けます。

検出の仕組み:
1. 画像をグレースケールに変換
2. 行スキャンで「ツールバー（明るい）→ 暗い領域 → ページ上端（明るい）」を検出
3. 列スキャンでページの左端・右端を検出
4. 検出した矩形を全ページのトリミング座標として使用

自動検出がうまくいかない場合は `--calibrate` で確認し、`--crop` で手動指定してください。

## 出力

```
output/
  書籍名/
    page_0001.png
    page_0002.png
    ...
    書籍名.pdf
    capture.log
```

## テスト

```bash
pytest test_kindle_capture.py -v
```
