"""kindle_capture.py のユニットテスト"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from kindle_capture import crop_image, detect_page_region


# ---------------------------------------------------------------------------
# Helper: テスト用のKindle風画像を生成
# ---------------------------------------------------------------------------

def create_kindle_style_image(
    width: int = 800,
    height: int = 600,
    toolbar_height: int = 40,
    margin: int = 50,
    page_color: int = 255,
    bg_color: int = 30,
    toolbar_color: int = 220,
) -> str:
    """Kindleウィンドウを模したテスト画像を生成する。

    構造:
      - 上部: ツールバー (明るい)
      - 中央: 暗い背景 + 白いページ領域
      - 下部: 暗い背景

    Returns:
        生成した画像ファイルのパス
    """
    img = Image.new("L", (width, height), bg_color)

    # ツールバー（上部の明るい帯）
    for y in range(toolbar_height):
        for x in range(width):
            img.putpixel((x, y), toolbar_color)

    # ページ領域（中央の白い矩形）
    page_left = margin
    page_top = toolbar_height + margin
    page_right = width - margin
    page_bottom = height - margin

    for y in range(page_top, page_bottom):
        for x in range(page_left, page_right):
            img.putpixel((x, y), page_color)

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    img.save(tmp.name, "PNG")
    return tmp.name


# ---------------------------------------------------------------------------
# detect_page_region() のテスト
# ---------------------------------------------------------------------------

class TestDetectPageRegion:
    """detect_page_region() のユニットテスト"""

    def test_basic_detection(self):
        """基本的なページ領域検出が正しく動作すること"""
        image_path = create_kindle_style_image(
            width=800, height=600,
            toolbar_height=40, margin=50,
        )
        x, y, w, h = detect_page_region(image_path)

        # ページ領域: left=50, top=90, right=749, bottom=549
        expected_left = 50
        expected_top = 90   # toolbar(40) + margin(50)
        expected_w = 700    # 800 - 50*2
        expected_h = 460    # 600 - 50 - 90

        assert abs(x - expected_left) <= 2, f"左端: {x} (期待値: ~{expected_left})"
        assert abs(y - expected_top) <= 2, f"上端: {y} (期待値: ~{expected_top})"
        assert abs(w - expected_w) <= 4, f"幅: {w} (期待値: ~{expected_w})"
        assert abs(h - expected_h) <= 4, f"高さ: {h} (期待値: ~{expected_h})"

    def test_large_margins(self):
        """大きいマージンでも検出できること"""
        # 行平均輝度がthresholdを超えるよう、ページ幅の割合を十分大きくする
        image_path = create_kindle_style_image(
            width=1000, height=800,
            toolbar_height=60, margin=80,
        )
        x, y, w, h = detect_page_region(image_path)

        assert abs(x - 80) <= 2
        assert abs(y - 140) <= 2   # toolbar(60) + margin(80)
        assert abs(w - 840) <= 4   # 1000 - 80*2
        assert abs(h - 580) <= 4   # 800 - 80 - 140

    def test_small_margins(self):
        """小さいマージンでも検出できること"""
        image_path = create_kindle_style_image(
            width=600, height=400,
            toolbar_height=30, margin=20,
        )
        x, y, w, h = detect_page_region(image_path)

        assert abs(x - 20) <= 2
        assert abs(y - 50) <= 2  # toolbar(30) + margin(20)
        assert w > 500
        assert h > 300

    def test_uniform_dark_image_raises(self):
        """暗い画像ではRuntimeErrorが発生すること"""
        img = Image.new("L", (400, 300), 20)
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name, "PNG")

        with pytest.raises(RuntimeError):
            detect_page_region(tmp.name)

    def test_no_toolbar_uniform_bright_raises(self):
        """全体が明るい画像ではRuntimeErrorが発生すること
        （暗い領域がないのでtop検出できない）"""
        img = Image.new("L", (400, 300), 240)
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name, "PNG")

        with pytest.raises(RuntimeError):
            detect_page_region(tmp.name)

    def test_too_small_region_raises(self):
        """検出領域が小さすぎる場合にRuntimeErrorが発生すること"""
        # ツールバー + 暗い帯 + 幅は十分だが高さ20pxの白い帯（<50pxなので弾かれる）
        img = Image.new("L", (400, 300), 30)
        # ツールバー（上端の明るい帯）
        for y in range(30):
            for x in range(400):
                img.putpixel((x, y), 220)
        # 行平均が閾値を超えるよう、行全体を明るくする（高さ20px）
        for y in range(100, 120):
            for x in range(400):
                img.putpixel((x, y), 255)

        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name, "PNG")

        with pytest.raises(RuntimeError, match="小さすぎます"):
            detect_page_region(tmp.name)

    def test_custom_threshold(self):
        """カスタム閾値で検出できること"""
        # 中程度の明るさのページ（150）とデフォルト閾値（200）では検出失敗する
        image_path = create_kindle_style_image(page_color=150)

        # 閾値を下げれば検出できる
        x, y, w, h = detect_page_region(image_path, threshold=100)
        assert w > 100
        assert h > 100

    def test_return_type(self):
        """戻り値が (x, y, w, h) のタプルであること"""
        image_path = create_kindle_style_image()
        result = detect_page_region(image_path)

        assert isinstance(result, tuple)
        assert len(result) == 4
        assert all(isinstance(v, int) for v in result)

    def test_region_within_image_bounds(self):
        """検出領域が画像の境界内に収まること"""
        width, height = 800, 600
        image_path = create_kindle_style_image(width=width, height=height)
        x, y, w, h = detect_page_region(image_path)

        assert x >= 0
        assert y >= 0
        assert x + w <= width
        assert y + h <= height


# ---------------------------------------------------------------------------
# crop_image() のテスト
# ---------------------------------------------------------------------------

class TestCropImage:
    """crop_image() のユニットテスト"""

    def test_basic_crop(self):
        """基本的なトリミングが正しく動作すること"""
        img = Image.new("RGB", (200, 200), (255, 0, 0))
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name, "PNG")

        crop_image(tmp.name, (10, 10, 100, 80))

        cropped = Image.open(tmp.name)
        assert cropped.size == (100, 80)


# ---------------------------------------------------------------------------
# CLI引数のテスト
# ---------------------------------------------------------------------------

class TestCLIArgs:
    """CLI引数のテスト"""

    def test_crop_and_auto_crop_exclusive(self):
        """--crop と --auto-crop は排他であること"""
        result = subprocess.run(
            [
                sys.executable, "kindle_capture.py",
                "--name", "test",
                "--pages", "1",
                "--crop", "0,0,100,100",
                "--auto-crop",
            ],
            capture_output=True, text=True,
            cwd=str(Path(__file__).parent),
        )
        assert result.returncode != 0
        assert "not allowed with argument" in result.stderr

    def test_crop_alone_accepted(self):
        """--crop 単独は受け付けられること（パースのみ確認）"""
        # parse_args() だけの検証: パースは成功するがmainはKindle不在でエラー
        from kindle_capture import parse_args
        sys_argv_backup = sys.argv
        try:
            sys.argv = [
                "kindle_capture.py", "--name", "test",
                "--pages", "1", "--crop", "10,20,300,400",
            ]
            args = parse_args()
            assert args.crop == "10,20,300,400"
            assert args.auto_crop is False
        finally:
            sys.argv = sys_argv_backup

    def test_auto_crop_alone_accepted(self):
        """--auto-crop 単独は受け付けられること"""
        from kindle_capture import parse_args
        sys_argv_backup = sys.argv
        try:
            sys.argv = [
                "kindle_capture.py", "--name", "test",
                "--pages", "1", "--auto-crop",
            ]
            args = parse_args()
            assert args.auto_crop is True
            assert args.crop is None
        finally:
            sys.argv = sys_argv_backup
