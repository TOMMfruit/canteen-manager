"""菜品图片处理：真实格式校验 → 压缩 → 缩略图 → 落盘。

只依赖 Pillow；所有失败都抛 ServiceError，界面直接显示人话。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from core.errors import ServiceError

MAX_BYTES = 5 * 1024 * 1024
MAX_EDGE = 1280
THUMB_EDGE = 220
ALLOWED = {"JPEG", "PNG", "WEBP", "BMP"}


def thumb_rel(dish_id: int) -> str:
    return f"thumbs/dish_{int(dish_id)}.jpg"


def save(media_dir: Path, dish_id: int, src: str) -> tuple[str, dict]:
    """返回 (数据库存的相对路径, 压缩统计)。"""
    src_path = Path(src)
    if not src_path.is_file():
        raise ServiceError("图片文件不存在")
    if src_path.stat().st_size > MAX_BYTES:
        raise ServiceError("图片超过 5 MB 限制，请先压缩")

    # 校验真实文件头，而不是只看后缀
    try:
        with Image.open(src_path) as probe:
            fmt = probe.format
            probe.verify()
    except Exception:
        raise ServiceError("无法识别的图片文件（已按文件头校验）")
    if fmt not in ALLOWED:
        raise ServiceError(f"不支持的图片格式：{fmt}（可用 JPG / PNG / WEBP）")

    before = src_path.stat().st_size
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)

        now = datetime.now()
        rel = f"dishes/{now:%Y/%m}/dish_{int(dish_id)}_{now:%H%M%S}.jpg"
        out = media_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out, "JPEG", quality=85, optimize=True)

        thumb = im.copy()
        thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
        thumb_path = media_dir / thumb_rel(dish_id)
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        thumb.save(thumb_path, "JPEG", quality=82)

    after = out.stat().st_size
    with Image.open(out) as chk:
        size = chk.size
    return rel, {
        "before": before,
        "after": after,
        "saved_pct": round((1 - after / before) * 100, 1) if before else 0.0,
        "size": size,
    }


def remove(media_dir: Path, dish_id: int, image_path: str) -> None:
    """删除原图与缩略图，忽略不存在的文件。"""
    for rel in (image_path, thumb_rel(dish_id)):
        if not rel:
            continue
        p = media_dir / rel
        try:
            if p.is_file():
                p.unlink()
        except OSError:
            pass


def find_thumbnail(media_dir: Path, dish_id: int, image_path: str) -> Path | None:
    """优先缩略图，退化为原图；都没有返回 None。"""
    th = media_dir / thumb_rel(dish_id)
    if th.is_file():
        return th
    if image_path:
        full = media_dir / image_path
        if full.is_file():
            return full
    return None
