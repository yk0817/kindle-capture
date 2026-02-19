#!/usr/bin/env python3
"""
Kindle自炊キャプチャツール

Kindleアプリ（macOS）から自動でスクリーンショットを撮り、
一冊分のページをPNG画像群＋PDFとして出力する。

必要なmacOS権限:
  - Screen Recording: システム設定 → プライバシーとセキュリティ → 画面収録
  - Accessibility: システム設定 → プライバシーとセキュリティ → アクセシビリティ

使い方:
  python kindle_capture.py --name "書籍名" --pages 300
  python kindle_capture.py --name "書籍名" --auto-stop
  python kindle_capture.py --calibrate
"""

import argparse
import hashlib
import json
import logging
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Kindle window discovery & control
# ---------------------------------------------------------------------------

def find_kindle_window_id() -> int:
    """Quartz (CGWindowList) 経由でKindleウィンドウIDを取得する。"""
    import Quartz

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly
        | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )

    candidates = []
    for w in windows:
        owner = w.get(Quartz.kCGWindowOwnerName, "")
        if "Kindle" not in owner:
            continue
        wid = w.get(Quartz.kCGWindowNumber, 0)
        bounds = w.get(Quartz.kCGWindowBounds, {})
        area = bounds.get("Width", 0) * bounds.get("Height", 0)
        layer = w.get(Quartz.kCGWindowLayer, 0)
        candidates.append((wid, area, layer))

    if not candidates:
        raise RuntimeError(
            "Kindleウィンドウが見つかりません。Kindleアプリを起動してください。"
        )

    # layer 0（通常ウィンドウ）で最大面積のものを選択
    normal = [c for c in candidates if c[2] == 0]
    best = max(normal or candidates, key=lambda c: c[1])
    return best[0]


def activate_kindle():
    """KindleアプリをフォアグラウンドにしてフォーカスをKindleに移す。"""
    subprocess.run(
        ["osascript", "-e", 'tell application "Amazon Kindle" to activate'],
        capture_output=True, text=True, timeout=5,
    )


# ---------------------------------------------------------------------------
# Screenshot capture
# ---------------------------------------------------------------------------

def capture_window(window_id: int, output_path: str):
    """screencaptureコマンドでウィンドウをキャプチャする。"""
    result = subprocess.run(
        ["screencapture", "-x", "-o", "-l", str(window_id), output_path],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(f"screencapture失敗: {result.stderr.strip()}")
    if not Path(output_path).exists():
        raise RuntimeError(f"スクリーンショットが作成されませんでした: {output_path}")


def capture_region(region: str, output_path: str):
    """screencaptureコマンドで矩形領域をキャプチャする。"""
    result = subprocess.run(
        ["screencapture", "-x", "-R", region, output_path],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(f"screencapture失敗: {result.stderr.strip()}")


def crop_image(image_path: str, region: tuple[int, int, int, int]):
    """Pillowで画像をトリミングする（上書き保存）。"""
    x, y, w, h = region
    img = Image.open(image_path)
    cropped = img.crop((x, y, x + w, y + h))
    cropped.save(image_path, "PNG")


def detect_page_region(image_path: str, threshold: int = 200) -> tuple[int, int, int, int]:
    """キャプチャ画像から白いページ領域を自動検出する。

    Kindleウィンドウのスクリーンショットから、ツールバーや黒い余白を除いた
    本のページ部分（白い矩形）の座標を返す。

    Args:
        image_path: キャプチャ画像のパス
        threshold: 「明るい」と判定する輝度の閾値 (0-255、デフォルト: 200)

    Returns:
        (x, y, w, h) のタプル（crop_image と同じ形式）

    Raises:
        RuntimeError: ページ領域を検出できなかった場合
    """
    img = Image.open(image_path).convert("L")  # グレースケール変換
    width, height = img.size

    # ピクセルデータを2次元リストとして取得
    pixels = list(img.getdata())
    rows = []
    for y in range(height):
        row = pixels[y * width : (y + 1) * width]
        rows.append(row)

    # 行ごとの平均輝度を計算
    row_means = []
    for row in rows:
        row_means.append(sum(row) / len(row))

    # --- 行スキャン: 上端を検出 ---
    # ツールバー（明るい）→暗い領域→ページ上端（明るい）の順で探す
    top = None
    found_dark = False
    for y in range(height):
        if not found_dark and row_means[y] < threshold:
            found_dark = True
        elif found_dark and row_means[y] >= threshold:
            top = y
            break

    if top is None:
        raise RuntimeError("ページ上端を検出できませんでした")

    # --- 行スキャン: 下端を検出 ---
    # 下からスキャンして暗い→明るいの境界を探す
    bottom = None
    found_dark = False
    for y in range(height - 1, top, -1):
        if not found_dark and row_means[y] < threshold:
            found_dark = True
        elif found_dark and row_means[y] >= threshold:
            bottom = y
            break

    if bottom is None:
        raise RuntimeError("ページ下端を検出できませんでした")

    # --- 列スキャン: 検出済み上下範囲内で左端・右端を検出 ---
    # 列ごとの平均輝度を計算（上下範囲内）
    col_means = []
    for x in range(width):
        col_sum = 0
        for y in range(top, bottom + 1):
            col_sum += rows[y][x]
        col_means.append(col_sum / (bottom - top + 1))

    # 左端: 暗い→明るいの境界
    left = None
    for x in range(width):
        if col_means[x] >= threshold:
            left = x
            break

    if left is None:
        raise RuntimeError("ページ左端を検出できませんでした")

    # 右端: 右から暗い→明るいの境界
    right = None
    for x in range(width - 1, left, -1):
        if col_means[x] >= threshold:
            right = x
            break

    if right is None:
        raise RuntimeError("ページ右端を検出できませんでした")

    w = right - left + 1
    h = bottom - top + 1

    if w < 50 or h < 50:
        raise RuntimeError(
            f"検出された領域が小さすぎます: {w}x{h}px。"
            "Kindleのページが正しく表示されているか確認してください。"
        )

    return (left, top, w, h)


# ---------------------------------------------------------------------------
# Image comparison for auto-stop
# ---------------------------------------------------------------------------

def image_hash(image_path: str) -> str:
    """画像のピクセルデータからSHA256ハッシュを生成する。"""
    img = Image.open(image_path).convert("RGB")
    return hashlib.sha256(img.tobytes()).hexdigest()


def images_are_identical(path_a: str, path_b: str) -> bool:
    """2つの画像が同一かどうかハッシュで比較する。"""
    return image_hash(path_a) == image_hash(path_b)


# ---------------------------------------------------------------------------
# Page turning
# ---------------------------------------------------------------------------

def turn_page():
    """pyautoguiで右矢印キーを押してページをめくる。"""
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.1
    pyautogui.press("right")


# ---------------------------------------------------------------------------
# PDF generation
# ---------------------------------------------------------------------------

def generate_pdf(image_dir: Path, pdf_path: Path):
    """PNG画像群をimg2pdfでPDFに結合する。"""
    import img2pdf

    png_files = sorted(image_dir.glob("page_*.png"))
    if not png_files:
        logger.warning("PDF生成: PNG画像が見つかりません")
        return

    image_data = []
    for f in png_files:
        image_data.append(f.read_bytes())

    pdf_bytes = img2pdf.convert(image_data)
    pdf_path.write_bytes(pdf_bytes)
    logger.info(f"PDF生成完了: {pdf_path} ({len(png_files)}ページ)")


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def setup_logging(log_file: Path | None = None):
    """stdout + ファイルへのログ出力を設定する。"""
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(str(log_file), encoding="utf-8"))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


# ---------------------------------------------------------------------------
# Calibrate mode
# ---------------------------------------------------------------------------

def run_calibrate():
    """テストキャプチャを1枚撮ってウィンドウの座標を確認する。"""
    logger.info("=== キャリブレーションモード ===")

    logger.info("Kindleウィンドウを検出中...")
    window_id = find_kindle_window_id()
    logger.info(f"ウィンドウID: {window_id}")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        test_path = tmp.name

    activate_kindle()
    time.sleep(0.5)
    capture_window(window_id, test_path)

    img = Image.open(test_path)
    w, h = img.size
    logger.info(f"キャプチャサイズ: {w} x {h} ピクセル")
    logger.info(f"テスト画像: {test_path}")

    # ページ領域の自動検出
    logger.info("ページ領域を自動検出中...")
    try:
        region = detect_page_region(test_path)
        x, y, rw, rh = region
        logger.info(f"自動検出結果: x={x}, y={y}, w={rw}, h={rh}")
        logger.info(f"  → --auto-crop オプションで自動トリミングできます")
        logger.info(f"  → 手動指定: --crop {x},{y},{rw},{rh}")
    except RuntimeError as e:
        logger.warning(f"自動検出に失敗しました: {e}")
        logger.info("手動で --crop x,y,w,h を指定してください。")

    # Previewで開いて確認
    subprocess.run(["open", test_path], capture_output=True)
    logger.info("Previewで画像を確認してください。")
    logger.info("トリミングする場合は --crop x,y,w,h で座標を指定するか、--auto-crop を使用してください。")


# ---------------------------------------------------------------------------
# Main capture loop
# ---------------------------------------------------------------------------

def run_capture(args):
    """メインキャプチャループ。"""
    book_name = args.name
    output_dir = Path(args.output) / book_name
    output_dir.mkdir(parents=True, exist_ok=True)

    log_file = output_dir / "capture.log"
    setup_logging(log_file)

    logger.info(f"=== Kindleキャプチャ開始: {book_name} ===")

    # Crop設定のパース
    crop_region = None
    auto_crop = args.auto_crop
    if args.crop:
        parts = [int(x.strip()) for x in args.crop.split(",")]
        if len(parts) != 4:
            logger.error("--crop は x,y,w,h の4つの数値をカンマ区切りで指定してください")
            sys.exit(1)
        crop_region = tuple(parts)
        logger.info(f"トリミング領域: {crop_region}")
    elif auto_crop:
        logger.info("自動トリミング: 最初のページで領域を検出します")

    # ウィンドウ検出
    logger.info("Kindleウィンドウを検出中...")
    window_id = find_kindle_window_id()
    logger.info(f"ウィンドウID: {window_id}")

    # カウントダウン（Kindle画面に切り替える猶予）
    logger.info(f"キャプチャ開始まで{args.countdown}秒...")
    logger.info("Kindleアプリのページを表示してください。")
    for i in range(args.countdown, 0, -1):
        logger.info(f"  {i}...")
        time.sleep(1)

    # Kindleをフォーカス
    activate_kindle()
    time.sleep(0.5)

    # 中断ハンドリング
    interrupted = False

    def handle_interrupt(signum, frame):
        nonlocal interrupted
        logger.info("\n中断シグナルを受信。現在のページ保存後に停止します...")
        interrupted = True

    signal.signal(signal.SIGINT, handle_interrupt)

    # キャプチャループ
    start_page = args.start
    total_pages = args.pages
    delay = args.delay
    auto_stop = args.auto_stop
    duplicate_threshold = 3
    consecutive_duplicates = 0
    prev_hash = None

    page_num = start_page
    captured_count = 0

    while not interrupted:
        # ページ数指定時の終了チェック
        if total_pages and page_num >= start_page + total_pages:
            logger.info(f"指定ページ数({total_pages})に到達しました。")
            break

        page_path = output_dir / f"page_{page_num:04d}.png"

        # Kindleウィンドウにフォーカス
        activate_kindle()
        time.sleep(0.3)

        # スクリーンショット撮影
        capture_window(window_id, str(page_path))

        # 自動トリミング: 最初のページで領域を検出
        if auto_crop and crop_region is None:
            try:
                crop_region = detect_page_region(str(page_path))
                logger.info(f"自動検出されたページ領域: x={crop_region[0]}, y={crop_region[1]}, "
                            f"w={crop_region[2]}, h={crop_region[3]}")
            except RuntimeError as e:
                logger.error(f"ページ領域の自動検出に失敗しました: {e}")
                logger.error("--crop で手動指定するか、Kindleの表示を確認してください")
                sys.exit(1)

        # トリミング
        if crop_region:
            crop_image(str(page_path), crop_region)

        # 自動停止: 重複画像検知
        if auto_stop:
            current_hash = image_hash(str(page_path))
            if prev_hash is not None and current_hash == prev_hash:
                consecutive_duplicates += 1
                logger.warning(
                    f"重複検知 ({consecutive_duplicates}/{duplicate_threshold})"
                )
                if consecutive_duplicates >= duplicate_threshold:
                    logger.info("最終ページに到達しました（重複画像検知による自動停止）")
                    # 重複分のファイルを削除
                    for dup in range(
                        page_num - consecutive_duplicates + 1, page_num + 1
                    ):
                        dup_path = output_dir / f"page_{dup:04d}.png"
                        dup_path.unlink(missing_ok=True)
                        captured_count -= 1
                    break
            else:
                consecutive_duplicates = 0
            prev_hash = current_hash

        captured_count += 1

        # 進捗表示
        if total_pages:
            progress = page_num - start_page + 1
            pct = (progress / total_pages) * 100
            logger.info(f"ページ {progress}/{total_pages} ({pct:.1f}%) 完了 → {page_path.name}")
        else:
            logger.info(f"ページ {page_num} 完了 → {page_path.name}")

        # ページめくり
        turn_page()

        # 待機
        time.sleep(delay)
        page_num += 1

    # 完了サマリー
    actual_pages = len(list(output_dir.glob("page_*.png")))
    logger.info(f"キャプチャ完了: {actual_pages}ページ → {output_dir}")

    # PDF生成
    if not args.no_pdf and actual_pages > 0:
        pdf_path = output_dir / f"{book_name}.pdf"
        logger.info(f"PDF生成中: {pdf_path}")
        generate_pdf(output_dir, pdf_path)

    logger.info("=== 処理完了 ===")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Kindle自炊キャプチャツール - Kindleアプリからページを自動キャプチャしてPDFを生成",
    )

    parser.add_argument(
        "--name", type=str,
        help="書籍名（出力フォルダ名）",
    )
    parser.add_argument(
        "--pages", type=int, default=None,
        help="総ページ数",
    )
    parser.add_argument(
        "--auto-stop", action="store_true",
        help="重複検知で自動停止（ページ数不明時）",
    )
    crop_group = parser.add_mutually_exclusive_group()
    crop_group.add_argument(
        "--crop", type=str, default=None,
        help="トリミング座標 x,y,w,h（ピクセル単位）",
    )
    crop_group.add_argument(
        "--auto-crop", action="store_true",
        help="ページ領域を自動検出してトリミング（最初の1ページで検出し全ページに適用）",
    )
    parser.add_argument(
        "--delay", type=float, default=1.5,
        help="ページめくり間隔（秒、デフォルト: 1.5）",
    )
    parser.add_argument(
        "--start", type=int, default=1,
        help="開始ページ番号（途中再開用、デフォルト: 1）",
    )
    parser.add_argument(
        "--output", type=str, default="./output",
        help="出力ディレクトリ（デフォルト: ./output）",
    )
    parser.add_argument(
        "--calibrate", action="store_true",
        help="テストキャプチャ1枚撮って座標確認",
    )
    parser.add_argument(
        "--no-pdf", action="store_true",
        help="PDF生成をスキップ",
    )
    parser.add_argument(
        "--countdown", type=int, default=5,
        help="キャプチャ開始前のカウントダウン秒数（デフォルト: 5）",
    )

    return parser.parse_args()


def main():
    args = parse_args()

    if args.calibrate:
        setup_logging()
        run_calibrate()
        return

    if not args.name:
        print("エラー: --name（書籍名）を指定してください。", file=sys.stderr)
        print("使い方: python kindle_capture.py --name '書籍名' --pages 300", file=sys.stderr)
        print("        python kindle_capture.py --calibrate", file=sys.stderr)
        sys.exit(1)

    if not args.pages and not args.auto_stop:
        print(
            "エラー: --pages（ページ数）または --auto-stop を指定してください。",
            file=sys.stderr,
        )
        sys.exit(1)

    run_capture(args)


if __name__ == "__main__":
    main()
