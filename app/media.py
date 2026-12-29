"""Giọng đọc (ElevenLabs API), video (Google Veo API) và ghép video (ffmpeg).

Luồng credit:
- Báo giá trước (quote / redo_quote) dựa trên billing.config()["media_pricing"].
- Người dùng đồng ý -> billing.hold() giữ tạm credit -> chạy nền.
- Xong -> lưu asset vào data/media/<workspace_id>/, billing.capture() trừ thật.
- Lỗi / timeout -> billing.release() hoàn 100% credit tự động.
- Làm lại: lần 1 tính phí, lần 2 miễn phí nếu giữ nguyên độ dài & chất lượng (và tùy chọn giọng đọc), từ lần 3 tính phí.
"""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import billing
from .config import BASE_DIR, DATA_DIR
from .db import execute, log, now_iso, one, query, tx

MEDIA_DIR = DATA_DIR / "media"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

ELEVENLABS_MODEL = os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2")
VEO_MODEL_STANDARD = os.getenv("VEO_MODEL_STANDARD", "veo-3.0-fast-generate-001")
VEO_MODEL_HIGH = os.getenv("VEO_MODEL_HIGH", "veo-3.0-generate-001")
MAX_CONCURRENT_PER_WS = 2
MAX_MEDIA_VERSIONS = 10

# Giá USD ước tính để thống kê chi phí thật ở trang quản trị
ELEVENLABS_USD_PER_CHAR = 0.00022       # ~$0.22 / 1.000 ký tự
VEO_USD_PER_SEC = {"standard": 0.15, "high": 0.35}

SCHEMA = """
CREATE TABLE IF NOT EXISTS media_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    brand_id TEXT NOT NULL,
    work_id INTEGER,
    content_id INTEGER,
    kind TEXT NOT NULL,                      -- voice|video
    title TEXT NOT NULL,
    script_text TEXT NOT NULL DEFAULT '',
    scenes_json TEXT NOT NULL DEFAULT '[]',
    config_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'quoted',   -- quoted|running|review|approved|error|cancelled
    progress TEXT,
    quote_credits INTEGER NOT NULL DEFAULT 0,
    is_free_redo INTEGER NOT NULL DEFAULT 0,
    hold_id INTEGER,
    paid_runs INTEGER NOT NULL DEFAULT 0,
    free_redo_used INTEGER NOT NULL DEFAULT 0,
    base_duration INTEGER,
    base_quality TEXT,
    base_include_voice INTEGER NOT NULL DEFAULT 1,
    pending_feedback TEXT,
    versions TEXT NOT NULL DEFAULT '[]',     -- [{n, asset_id, duration_sec, credits, cost_usd, feedback, config, created_at, created_by}]
    approved_version INTEGER,
    approved_by TEXT,
    approved_at TEXT,
    error TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_jobs_brand ON media_jobs(brand_id, id);
CREATE INDEX IF NOT EXISTS idx_media_jobs_ws ON media_jobs(workspace_id, status);
CREATE TABLE IF NOT EXISTS media_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    brand_id TEXT NOT NULL,
    job_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    kind TEXT NOT NULL,                      -- voice|video
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mime TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    duration_sec REAL NOT NULL DEFAULT 0,
    expires_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_assets_job ON media_assets(job_id, version);
"""

_schema_done = False


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    with tx() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(media_jobs)").fetchall()}
        if "task_id" not in cols:
            c.execute("ALTER TABLE media_jobs ADD COLUMN task_id INTEGER")
        if "request_id" not in cols:
            c.execute("ALTER TABLE media_jobs ADD COLUMN request_id INTEGER")
    _schema_done = True


class MediaError(Exception):
    pass


# ---------- tùy chọn cấu hình (cho người không chuyên) ----------

GOALS = {
    "auto": "Để tool chọn",
    "sales": "Bán hàng / chốt đơn",
    "intro": "Giới thiệu thương hiệu",
    "story": "Kể chuyện / chia sẻ",
    "guide": "Hướng dẫn / mẹo hay",
}

PLATFORMS = {
    "auto": {"label": "Để tool chọn (dọc 9:16)", "ratio": "9:16"},
    "tiktok": {"label": "TikTok (9:16)", "ratio": "9:16"},
    "reels": {"label": "Facebook / Instagram Reels (9:16)", "ratio": "9:16"},
    "shorts": {"label": "YouTube Shorts (9:16)", "ratio": "9:16"},
    "square": {"label": "Bài đăng vuông (1:1)", "ratio": "1:1"},
    "youtube": {"label": "YouTube ngang (16:9)", "ratio": "16:9"},
}

DURATIONS = [15, 24, 30, 60]

STYLES = {
    "auto": {"label": "Để tool chọn", "prompt": "clean modern commercial look, natural lighting, sharp focus"},
    "cinematic": {"label": "Điện ảnh", "prompt": "cinematic film look, warm color grading, shallow depth of field, smooth camera movement"},
    "ugc": {"label": "Đời thường (UGC)", "prompt": "authentic handheld smartphone style, natural daylight, relatable everyday setting"},
    "minimal": {"label": "Tối giản sang trọng", "prompt": "minimalist studio aesthetic, soft diffused lighting, clean uncluttered composition"},
    "energetic": {"label": "Năng động, nhịp nhanh", "prompt": "vibrant colors, dynamic camera motion, upbeat commercial energy"},
    "warm": {"label": "Ấm áp, gần gũi", "prompt": "cozy warm tones, soft golden light, friendly inviting atmosphere"},
}

MUSICS = {
    "auto": "Để tool chọn",
    "none": "Không nhạc nền",
    "upbeat": "Tươi vui, năng động",
    "chill": "Nhẹ nhàng, thư giãn",
    "corporate": "Chuyên nghiệp, hiện đại",
}

QUALITIES = {
    "standard": "Tiêu chuẩn (720p)",
    "high": "Cao (1080p)",
}

EDGE_VOICES = [
    {"id": "edge:vi-VN-HoaiMyNeural:+0%", "edge_name": "vi-VN-HoaiMyNeural", "rate": "+0%",
     "name": "Hoài My — Nữ Việt tự nhiên (Microsoft Edge)", "gender": "Nữ", "accent": "Tiếng Việt · Miễn phí", "provider": "edge", "preview_url": ""},
    {"id": "edge:vi-VN-HoaiMyNeural:+12%", "edge_name": "vi-VN-HoaiMyNeural", "rate": "+12%",
     "name": "Hoài My — Nữ năng động / Review (Microsoft Edge)", "gender": "Nữ", "accent": "Tiếng Việt · Nhịp nhanh", "provider": "edge", "preview_url": ""},
    {"id": "edge:vi-VN-HoaiMyNeural:-8%", "edge_name": "vi-VN-HoaiMyNeural", "rate": "-8%",
     "name": "Hoài My — Nữ nhẹ nhàng / Kể chuyện (Microsoft Edge)", "gender": "Nữ", "accent": "Tiếng Việt · Nhịp chậm", "provider": "edge", "preview_url": ""},
    {"id": "edge:vi-VN-NamMinhNeural:+0%", "edge_name": "vi-VN-NamMinhNeural", "rate": "+0%",
     "name": "Nam Minh — Nam Việt trầm ấm (Microsoft Edge)", "gender": "Nam", "accent": "Tiếng Việt · Miễn phí", "provider": "edge", "preview_url": ""},
    {"id": "edge:vi-VN-NamMinhNeural:+12%", "edge_name": "vi-VN-NamMinhNeural", "rate": "+12%",
     "name": "Nam Minh — Nam năng động / Bán hàng (Microsoft Edge)", "gender": "Nam", "accent": "Tiếng Việt · Nhịp nhanh", "provider": "edge", "preview_url": ""},
    {"id": "edge:vi-VN-NamMinhNeural:-8%", "edge_name": "vi-VN-NamMinhNeural", "rate": "-8%",
     "name": "Nam Minh — Nam chuyên gia / Chia sẻ (Microsoft Edge)", "gender": "Nam", "accent": "Tiếng Việt · Nhịp chậm", "provider": "edge", "preview_url": ""},
    {"id": "edge:en-US-AriaNeural:+0%", "edge_name": "en-US-AriaNeural", "rate": "+0%",
     "name": "Aria — Nữ tiếng Anh US (Microsoft Edge)", "gender": "Nữ", "accent": "English US · Miễn phí", "provider": "edge", "preview_url": ""},
    {"id": "edge:en-US-GuyNeural:+0%", "edge_name": "en-US-GuyNeural", "rate": "+0%",
     "name": "Guy — Nam tiếng Anh US (Microsoft Edge)", "gender": "Nam", "accent": "English US · Miễn phí", "provider": "edge", "preview_url": ""},
]

DEFAULT_VOICES = EDGE_VOICES + [
    {"id": "auto", "name": "Để tool tự chọn", "gender": "", "accent": "Tự động", "provider": "edge", "preview_url": ""},
]

STATUS_VI = {
    "quoted": "Chờ đồng ý báo giá",
    "running": "Đang tạo",
    "review": "Chờ duyệt",
    "approved": "Đã chốt",
    "error": "Lỗi (đã hoàn credit)",
    "cancelled": "Đã hủy",
}

RESOLUTIONS = {
    ("9:16", "standard"): (720, 1280),
    ("9:16", "high"): (1080, 1920),
    ("16:9", "standard"): (1280, 720),
    ("16:9", "high"): (1920, 1080),
    ("1:1", "standard"): (720, 720),
    ("1:1", "high"): (1080, 1080),
}


def elevenlabs_key():
    return os.getenv("ELEVENLABS_API_KEY", "").strip()


def veo_key():
    return (os.getenv("GEMINI_API_KEY") or os.getenv("VEO_API_KEY") or "").strip()


def local_voice_url():
    return os.getenv("LOCAL_VOICE_URL", "").strip()


def google_flow_url():
    return os.getenv("GOOGLE_FLOW_URL", "").strip()


def edge_tts_enabled():
    try:
        import edge_tts  # noqa: F401
        return True
    except ImportError:
        return False


def elevenlabs_enabled():
    return bool(elevenlabs_key() or local_voice_url() or edge_tts_enabled())


def veo_enabled():
    return bool(veo_key() or google_flow_url())


def ffmpeg_path():
    p = os.getenv("FFMPEG_PATH", "").strip()
    if p and Path(p).exists():
        return p
    return shutil.which("ffmpeg") or ""


def ffprobe_path():
    ff = ffmpeg_path()
    if ff:
        cand = Path(ff).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if cand.exists():
            return str(cand)
    return shutil.which("ffprobe") or ""


def inspect_video_file(local_path):
    """Soi thông số kỹ thuật video nguồn bằng ffprobe & đánh giá xem đã đạt chuẩn để edit/đăng chưa."""
    p = Path((local_path or "").strip()).expanduser()
    if not p.is_file():
        raise MediaError(f"Không tìm thấy file video: {local_path}")
    size_mb = round(p.stat().st_size / (1024 * 1024), 2)
    info = {
        "path": str(p.resolve()),
        "filename": p.name,
        "size_mb": size_mb,
        "width": 0,
        "height": 0,
        "aspect_ratio": "",
        "fps": 0.0,
        "duration_sec": 0.0,
        "video_codec": "",
        "audio_codec": "",
        "has_audio": False,
        "bitrate_kbps": 0,
        "ffprobe_used": False,
    }
    fp = ffprobe_path()
    if fp:
        try:
            cmd = [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            if r.returncode == 0 and r.stdout.strip():
                meta = json.loads(r.stdout)
                info["ffprobe_used"] = True
                fmt = meta.get("format") or {}
                info["duration_sec"] = round(float(fmt.get("duration") or 0), 1)
                if fmt.get("bit_rate"):
                    info["bitrate_kbps"] = round(float(fmt["bit_rate"]) / 1000)
                for st in meta.get("streams") or []:
                    if st.get("codec_type") == "video" and not info["width"]:
                        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
                        info["width"], info["height"] = w, h
                        info["video_codec"] = st.get("codec_name") or ""
                        fr = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
                        if "/" in fr:
                            a, b = fr.split("/", 1)
                            info["fps"] = round(float(a) / float(b), 1) if float(b or 0) else 0.0
                        if w and h:
                            ratio = w / h
                            if abs(ratio - 9 / 16) < 0.08:
                                info["aspect_ratio"] = "9:16 (dọc)"
                            elif abs(ratio - 16 / 9) < 0.08:
                                info["aspect_ratio"] = "16:9 (ngang)"
                            elif abs(ratio - 1.0) < 0.08:
                                info["aspect_ratio"] = "1:1 (vuông)"
                            else:
                                info["aspect_ratio"] = f"{w}:{h} (lệch chuẩn)"
                    elif st.get("codec_type") == "audio":
                        info["has_audio"] = True
                        info["audio_codec"] = st.get("codec_name") or ""
        except Exception as e:
            log("WARNING", f"ffprobe inspect lỗi: {e}")

    passed, issues, recs = [], [], []
    if info["ffprobe_used"]:
        short_side = min(info["width"], info["height"]) if info["width"] and info["height"] else 0
        if short_side >= 720:
            passed.append(f"Độ phân giải đạt chuẩn ({info['width']}×{info['height']})")
        else:
            issues.append(f"Độ phân giải thấp ({info['width']}×{info['height']}, khuyến nghị tối thiểu 720p)")
            recs.append("Upscale hoặc quay/xuất lại tối thiểu 720p (tốt nhất 1080p)")
        if "lệch chuẩn" in info["aspect_ratio"]:
            issues.append(f"Tỷ lệ khung hình lệch chuẩn ({info['aspect_ratio']})")
            recs.append("Crop/pad về đúng 9:16 (TikTok/Reels/Shorts) hoặc 16:9 (YouTube)")
        elif info["aspect_ratio"]:
            passed.append(f"Tỷ lệ khung hình chuẩn {info['aspect_ratio']}")
        if info["fps"] >= 24:
            passed.append(f"Tốc độ khung hình mượt ({info['fps']} fps)")
        elif info["fps"] > 0:
            issues.append(f"FPS thấp ({info['fps']} fps, nên >= 24 fps)")
            recs.append("Chuẩn hóa lên 30 fps khi render")
        if info["has_audio"]:
            passed.append(f"Có kênh âm thanh ({info['audio_codec']})")
        else:
            issues.append("Video không có âm thanh gốc")
            recs.append("Cần lồng giọng đọc (voiceover) và/hoặc nhạc nền")
        if info["duration_sec"] > 0:
            passed.append(f"Thời lượng {info['duration_sec']}s")
    else:
        issues.append("Máy chủ chưa có ffprobe để đo chi tiết độ phân giải/FPS (chỉ đọc được dung lượng file)")
        recs.append("Cài ffmpeg/ffprobe đầy đủ để tự kiểm tra chuẩn video")

    info["standards"] = {
        "ok": len(issues) == 0,
        "summary": "Đạt chuẩn" if not issues else f"Chưa đạt ({len(issues)} lưu ý)",
        "passed": passed,
        "issues": issues,
        "recommendations": recs,
    }
    return info


_MAGIC = {
    ".mp4": lambda b: b[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"),
    ".webm": lambda b: b[:4] == b"\x1a\x45\xdf\xa3",
    ".mp3": lambda b: b[:3] == b"ID3" or (len(b) > 1 and b[0] == 0xFF and b[1] & 0xE0 == 0xE0),
    ".wav": lambda b: b[:4] in (b"RIFF", b"RF64"),
    ".ogg": lambda b: b[:4] == b"OggS",
}
_MAGIC[".mov"] = _MAGIC[".m4a"] = _MAGIC[".mp4"]
_MAGIC[".mkv"] = _MAGIC[".webm"]


def _mp4_cut(b):
    """File mp4/mov/m4a bị cụt (tải dở): có khối dữ liệu khai dài hơn phần còn lại của file."""
    pos, n = 0, len(b)
    while pos + 8 <= n:
        size, kind = int.from_bytes(b[pos:pos + 4], "big"), b[pos + 4:pos + 8]
        if size == 1:
            size = int.from_bytes(b[pos + 8:pos + 16], "big")
        if size < 8:                    # 0 = kéo tới hết file
            return False
        if pos + size > n:
            return kind in (b"moov", b"mdat")
        pos += size
    return False


def check_media_bytes(data, ext, kind):
    """Chặn file hỏng hoặc file khác đổi đuôi thành .mp4/.mp3... trước khi lưu."""
    what = "video" if kind == "video" else "âm thanh"
    bad = MediaError(f"File này không phải {what} hợp lệ hoặc đã bị hỏng. Mở thử trên máy, xuất lại rồi tải lên.")
    if _MAGIC[".mp4"](data[:16]) and _mp4_cut(data):
        raise MediaError(f"File {what} bị thiếu phần cuối (có thể tải về chưa xong). Tải lại file gốc rồi gửi lên.")
    fp = ffprobe_path()
    if not fp:                          # máy không có ffprobe: chỉ xem được phần đầu file
        if not _MAGIC[ext](data[:16]):
            raise bad
        return
    fd, tmp = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        r = _ff_run([fp, "-v", "error", "-print_format", "json", "-show_entries", "format=format_name:stream=codec_type", tmp], 60)
        meta = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log("WARNING", f"Không kiểm được file media bằng ffprobe: {e}")
        if not _MAGIC[ext](data[:16]):
            raise bad
        return
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    fmt = (meta.get("format") or {}).get("format_name") or ""
    types = {s.get("codec_type") for s in meta.get("streams") or []}
    image = fmt.endswith("_pipe") or fmt in ("image2", "gif", "apng")          # ảnh đổi đuôi thành video
    if image or ("video" if kind == "video" else "audio") not in types:
        raise bad


def save_source_video(data_bytes, filename):
    """Lưu video nguồn nhân viên tải lên để Claude kiểm tra chuẩn và edit."""
    if not data_bytes:
        raise MediaError("File video rỗng.")
    if len(data_bytes) > MAX_ATTACH_BYTES:
        raise MediaError(f"File vượt quá giới hạn {MAX_ATTACH_BYTES // (1024 * 1024)} MB.")
    ext = Path(filename or "").suffix.lower()
    if ext not in ATTACH_EXT_MAP:
        raise MediaError("Chỉ hỗ trợ file video (.mp4, .mov, .webm, .mkv) hoặc âm thanh (.mp3, .wav, .m4a).")
    check_media_bytes(data_bytes, ext, ATTACH_EXT_MAP[ext][0])
    src_dir = MEDIA_DIR / "sources"
    src_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(filename).stem)[:40] or "source"
    out = src_dir / f"{int(time.time())}_{safe_stem}{ext}"
    out.write_bytes(data_bytes)
    info = inspect_video_file(str(out))
    return info


def capabilities():
    return {
        "elevenlabs": elevenlabs_enabled(),
        "veo": veo_enabled(),
        "ffmpeg": bool(ffmpeg_path()),
        "elevenlabs_model": ELEVENLABS_MODEL,
        "veo_models": {"standard": VEO_MODEL_STANDARD, "high": VEO_MODEL_HIGH},
        "options": {
            "goals": GOALS,
            "platforms": PLATFORMS,
            "durations": DURATIONS,
            "styles": {k: v["label"] for k, v in STYLES.items()},
            "musics": MUSICS,
            "qualities": QUALITIES,
        },
        "pricing": billing.config()["media_pricing"],
    }


# ---------- kiểm duyệt & giới hạn ----------

_BANNED_RE = re.compile(
    r"\b(deepfake|giả\s*mạo\s*người\s*thật|khiêu\s*dâm|sex\s*video|porn|khủng\s*bố|chế\s*tạo\s*bom|ma\s*túy|lừa\s*đảo\s*ngân\s*hàng)\b",
    re.I,
)


def check_safety(text):
    if text and _BANNED_RE.search(text):
        raise MediaError("Nội dung có từ khóa vi phạm chính sách an toàn (giả mạo người thật hoặc nội dung cấm). Vui lòng chỉnh sửa.")


def check_concurrency(wid):
    n = one("SELECT COUNT(*) n FROM media_jobs WHERE workspace_id=? AND status='running'", (wid,))["n"]
    if n >= MAX_CONCURRENT_PER_WS:
        raise MediaError(f"Workspace đang có {n} việc tạo giọng/video chạy cùng lúc (tối đa {MAX_CONCURRENT_PER_WS}). Chờ xong rồi tạo tiếp.")


# ---------- báo giá & làm lại miễn phí ----------

def estimate_voice_seconds(text):
    words = len(re.findall(r"\S+", text or ""))
    if words <= 0:
        return 15
    return max(5, min(180, math.ceil(words / 2.6)))


def _int(v):
    try:
        return int(float(v or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def normalize_config(kind, cfg, text=""):
    c = {k: v for k, v in dict(cfg or {}).items() if isinstance(v, (str, int, float))}      # bỏ giá trị sai kiểu
    goal = c.get("goal") if c.get("goal") in GOALS else "auto"
    platform = c.get("platform") if c.get("platform") in PLATFORMS else "auto"
    ratio = PLATFORMS[platform]["ratio"]
    style = c.get("style") if c.get("style") in STYLES else "auto"
    music = c.get("music") if c.get("music") in MUSICS else "auto"
    quality = c.get("quality") if c.get("quality") in QUALITIES else "standard"
    voice_id = str(c.get("voice_id") or "auto").strip()[:80] or "auto"
    include_voice = True if kind == "voice" else bool(c.get("include_voice", True))
    subtitles = bool(c.get("subtitles", True))
    use_logo = bool(c.get("use_logo", False))
    cta_text = str(c.get("cta_text") or "").strip()[:140]
    if kind == "voice":
        dur = _int(c.get("duration")) or estimate_voice_seconds(text)
        dur = max(5, min(180, dur))
    else:
        dur = _int(c.get("duration")) or 24
        if dur not in DURATIONS:
            dur = min(DURATIONS, key=lambda x: abs(x - dur))
    return {
        "goal": goal,
        "platform": platform,
        "aspect_ratio": ratio,
        "duration": dur,
        "style": style,
        "voice_id": voice_id,
        "include_voice": include_voice,
        "music": music,
        "subtitles": subtitles,
        "use_logo": use_logo,
        "cta_text": cta_text,
        "quality": quality,
    }


def quote(kind, cfg, text=""):
    """Tính báo giá credit minh bạch theo bảng giá hiện tại của quản trị."""
    if kind not in ("voice", "video"):
        raise MediaError("Loại media chỉ nhận: voice hoặc video")
    nc = normalize_config(kind, cfg, text=text)
    mp = billing.config()["media_pricing"]
    dur = nc["duration"]
    breakdown = []
    voice_credits = 0
    video_credits = 0
    if kind == "voice":
        rate = float(mp.get("voice_per_sec", 0.2))
        voice_credits = max(1, math.ceil(dur * rate)) if rate > 0 else 0
        breakdown.append(f"Giọng đọc ({dur}s × {rate} cr/s): {voice_credits} credit")
    else:
        vrate = float(mp.get("video_high_per_sec", 2.0) if nc["quality"] == "high" else mp.get("video_standard_per_sec", 1.0))
        video_credits = max(1, math.ceil(dur * vrate)) if vrate > 0 else 0
        breakdown.append(f"Video {QUALITIES[nc['quality']]} ({dur}s × {vrate} cr/s): {video_credits} credit")
        if nc["include_voice"]:
            srate = float(mp.get("voice_per_sec", 0.2))
            voice_credits = max(1, math.ceil(dur * srate)) if srate > 0 else 0
            breakdown.append(f"Giọng đọc ({dur}s × {srate} cr/s): {voice_credits} credit")
    total = voice_credits + video_credits
    return {
        "kind": kind,
        "config": nc,
        "duration": dur,
        "quality": nc["quality"],
        "voice_credits": voice_credits,
        "video_credits": video_credits,
        "total_credits": total,
        "is_free_redo": False,
        "reason": "",
        "breakdown": breakdown,
        "free_redo_limit": int(mp.get("free_redo", 1)),
    }


def redo_quote(job, new_cfg=None):
    """Tính báo giá cho lần làm lại: lần 2 miễn phí nếu giữ nguyên độ dài & chất lượng."""
    old_cfg = json.loads(job["config_json"] or "{}")
    merged = {**old_cfg, **(new_cfg or {})}
    q = quote(job["kind"], merged, text=job["script_text"])
    mp = billing.config()["media_pricing"]
    free_lim = int(mp.get("free_redo", 1))
    same_spec = (
        q["duration"] == (job["base_duration"] or old_cfg.get("duration"))
        and q["quality"] == (job["base_quality"] or old_cfg.get("quality", "standard"))
        and bool(q["config"]["include_voice"]) == bool(job["base_include_voice"])
    )
    if job["paid_runs"] >= 1 and job["free_redo_used"] < free_lim and same_spec:
        q["total_credits"] = 0
        q["voice_credits"] = 0
        q["video_credits"] = 0
        q["is_free_redo"] = True
        q["reason"] = f"Miễn phí làm lại (lần {job['free_redo_used'] + 2}, giữ nguyên độ dài & chất lượng)"
        q["breakdown"] = [q["reason"] + ": 0 credit"]
    elif job["paid_runs"] >= 1 and not same_spec:
        q["reason"] = "Đã đổi độ dài, chất lượng hoặc giọng đọc — tính phí như bản mới"
    elif job["paid_runs"] >= 1 and job["free_redo_used"] >= free_lim:
        q["reason"] = f"Đã dùng hết {free_lim} lần làm lại miễn phí — từ lần này tính phí"
    return q


# ---------- ElevenLabs API ----------

_voices_cache = {"ts": 0.0, "data": None}


def list_voices():
    """Danh sách giọng đọc: luôn có sẵn các giọng Microsoft Edge miễn phí (+ thêm ElevenLabs nếu có key)."""
    if not elevenlabs_key():
        return DEFAULT_VOICES
    if _voices_cache["data"] and time.time() - _voices_cache["ts"] < 900:
        return _voices_cache["data"]
    try:
        r = httpx.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": elevenlabs_key()}, timeout=15)
        r.raise_for_status()
        out = list(DEFAULT_VOICES)
        for v in (r.json().get("voices") or [])[:40]:
            lbl = v.get("labels") or {}
            g = {"female": "Nữ", "male": "Nam"}.get(str(lbl.get("gender", "")).lower(), lbl.get("gender", ""))
            acc = lbl.get("accent") or lbl.get("description") or "Đa ngôn ngữ"
            out.append({
                "id": v["voice_id"],
                "name": f"{v.get('name', v['voice_id'])}" + (f" — {g}" if g else ""),
                "gender": g,
                "accent": str(acc)[:40],
                "provider": "elevenlabs",
                "preview_url": v.get("preview_url") or "",
            })
        _voices_cache["ts"] = time.time()
        _voices_cache["data"] = out
        return out
    except Exception as e:  # noqa: BLE001
        log("WARNING", f"ElevenLabs list_voices lỗi: {e}")
        return DEFAULT_VOICES


def _record_usage(wid, uid, purpose, model, units, cost_usd):
    execute(
        "INSERT INTO ai_usage(workspace_id, user_id, purpose, model, input_tokens, output_tokens, cache_read, cache_write, "
        "web_searches, cost_usd, ok, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (wid, uid, purpose, model, int(units), 0, 0, 0, 0, round(float(cost_usd), 6), 1, now_iso()),
    )


def _parse_edge_voice(voice_id):
    """Phân tích voice_id kiểu 'edge:vi-VN-HoaiMyNeural:+12%' hoặc 'vi-VN-HoaiMyNeural' -> (edge_name, rate)."""
    v = (voice_id or "").strip()
    if not v or v == "auto":
        return "vi-VN-HoaiMyNeural", "+0%"
    if v.startswith("edge:"):
        parts = v.split(":")
        name = parts[1] if len(parts) > 1 and parts[1] else "vi-VN-HoaiMyNeural"
        rate = parts[2] if len(parts) > 2 and re.match(r"^[+-]\d{1,2}%$", parts[2]) else "+0%"
        return name, rate
    if "Neural" in v:
        return v, "+0%"
    return None, None


def synthesize_edge_voice(text, voice_id="edge:vi-VN-HoaiMyNeural:+0%"):
    """Tạo giọng đọc MP3 miễn phí bằng Microsoft Edge Neural TTS (edge-tts)."""
    try:
        import asyncio
        import edge_tts
    except ImportError:
        raise MediaError("Máy chủ chưa cài thư viện edge-tts (chạy: pip install edge-tts).")
    clean_text = re.sub(r"\s+", " ", (text or "").strip())[:5000]
    if not clean_text:
        raise MediaError("Không có lời đọc để tạo giọng.")
    if clean_text[-1] not in ".!?…":
        clean_text += "."
    edge_name, rate = _parse_edge_voice(voice_id)
    edge_name = edge_name or "vi-VN-HoaiMyNeural"
    rate = rate or "+0%"

    async def _gen():
        kw = {"voice": edge_name}
        if rate and rate != "+0%":
            kw["rate"] = rate
        comm = edge_tts.Communicate(clean_text[:5000], **kw)
        chunks = []
        async for ch in comm.stream():
            if ch["type"] == "audio":
                chunks.append(ch["data"])
        return b"".join(chunks)

    last_err = None
    for attempt in range(4):
        try:
            try:
                asyncio.get_running_loop()
                res = {}
                def _t():
                    try:
                        res["data"] = asyncio.run(_gen())
                    except Exception as ex:  # noqa: BLE001
                        res["err"] = ex
                th = threading.Thread(target=_t)
                th.start()
                th.join(timeout=45)
                if "err" in res:
                    raise res["err"]
                data = res.get("data") or b""
            except RuntimeError:
                data = asyncio.run(_gen())
            if data:
                return data
            last_err = MediaError("Microsoft Edge TTS không trả dữ liệu âm thanh.")
        except Exception as e:  # noqa: BLE001
            last_err = e
        if attempt < 3:
            time.sleep(0.5 * (attempt + 1))
    raise MediaError(f"Lỗi tạo giọng Microsoft Edge TTS: {str(last_err)[:200]}")


def preview_voice(voice_id, text=""):
    """Tạo (và cache) đoạn nghe thử MP3 ngắn bằng Microsoft Edge TTS."""
    import hashlib
    edge_name, rate = _parse_edge_voice(voice_id)
    if not edge_name:
        edge_name, rate = "vi-VN-HoaiMyNeural", "+0%"
    is_en = edge_name.lower().startswith("en-")
    sample = (text or "").strip()[:260]
    if not sample:
        sample = ("Hello! This is a preview of the Microsoft Edge neural voice for your video."
                  if is_en else "Xin chào, đây là giọng đọc mẫu Microsoft Edge miễn phí trên SocialHub để bạn nghe thử trước khi xuất video.")
    key = hashlib.sha1(f"{edge_name}|{rate}|{sample}".encode("utf-8")).hexdigest()[:20]
    prev_dir = MEDIA_DIR / "previews"
    prev_dir.mkdir(parents=True, exist_ok=True)
    fp = prev_dir / f"prev_{key}.mp3"
    if fp.exists() and fp.stat().st_size > 200:
        return fp.read_bytes()
    data = synthesize_edge_voice(sample, f"edge:{edge_name}:{rate}")
    try:
        fp.write_bytes(data)
    except OSError:
        pass
    return data


def _resolve_voice_id(voice_id):
    if not voice_id or voice_id == "auto":
        return EDGE_VOICES[0]["id"]
    return voice_id


def synthesize_voice(text, voice_id, wid, uid):
    """Tạo giọng đọc MP3: ưu tiên Microsoft Edge miễn phí (nếu chọn giọng Edge hoặc chưa cấu hình key),
    hoặc Voice GPU local (LOCAL_VOICE_URL), hoặc ElevenLabs TTS -> (mp3_bytes, cost_usd)."""
    clean_text = (text or "").strip()
    if not clean_text:
        raise MediaError("Không có lời đọc để tạo giọng.")
    vid = _resolve_voice_id(voice_id)
    edge_name, _ = _parse_edge_voice(vid)
    lv = local_voice_url()
    # Nếu người dùng chọn rõ giọng Microsoft Edge (edge:...) -> dùng Edge TTS miễn phí luôn
    if vid.startswith("edge:") or "Neural" in vid:
        data = synthesize_edge_voice(clean_text, vid)
        _record_usage(wid, uid, "edge_tts", edge_name or "edge-tts", len(clean_text), 0.0)
        return data, 0.0
    if lv:
        try:
            r = httpx.post(lv, json={"input": clean_text[:5000], "text": clean_text[:5000], "voice": vid, "model": "tts-1", "response_format": "mp3"}, timeout=180)
            if r.status_code >= 400:
                raise MediaError(f"Voice GPU local lỗi ({r.status_code}): {r.text[:200]}")
            _record_usage(wid, uid, "local_voice_gpu", "voice-gpu-local", len(clean_text), 0.0)
            return r.content, 0.0
        except MediaError:
            raise
        except httpx.HTTPError as e:
            raise MediaError(f"Không kết nối được server Voice GPU local ({lv}): {e}")
    if not elevenlabs_key():
        # Fallback sang Microsoft Edge TTS miễn phí khi không có ElevenLabs key
        data = synthesize_edge_voice(clean_text, EDGE_VOICES[0]["id"])
        _record_usage(wid, uid, "edge_tts", "vi-VN-HoaiMyNeural", len(clean_text), 0.0)
        return data, 0.0
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"
    headers = {"xi-api-key": elevenlabs_key(), "Accept": "audio/mpeg", "Content-Type": "application/json"}
    payload = {
        "text": clean_text[:5000],
        "model_id": ELEVENLABS_MODEL,
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }
    try:
        r = httpx.post(url, headers=headers, json=payload, timeout=120)
        if r.status_code == 401:
            raise MediaError("ELEVENLABS_API_KEY không đúng hoặc đã bị thu hồi.")
        if r.status_code == 429:
            raise MediaError("ElevenLabs API đang quá tải hoặc hết hạn mức. Thử lại sau.")
        if r.status_code >= 400:
            raise MediaError(f"ElevenLabs API lỗi ({r.status_code}): {r.text[:250]}")
        cost = round(len(clean_text) * ELEVENLABS_USD_PER_CHAR, 6)
        _record_usage(wid, uid, "elevenlabs_tts", ELEVENLABS_MODEL, len(clean_text), cost)
        return r.content, cost
    except MediaError:
        raise
    except httpx.TimeoutException:
        raise MediaError("ElevenLabs API quá thời gian phản hồi.")
    except httpx.HTTPError as e:
        raise MediaError(f"Không kết nối được ElevenLabs API: {e}")


# ---------- Google Veo API ----------

def generate_veo_clip(prompt, aspect_ratio, duration_sec, quality, wid, uid):
    """Gọi Google Flow local bridge (nếu cấu hình GOOGLE_FLOW_URL) hoặc Google Gemini/Veo API -> (mp4_bytes, cost_usd)."""
    veo_ratio = aspect_ratio if aspect_ratio in ("16:9", "9:16") else "9:16"
    clip_dur = max(5, min(8, int(duration_sec or 6)))
    gf = google_flow_url()
    if gf:
        try:
            r = httpx.post(gf, json={"prompt": prompt[:2000], "aspect_ratio": veo_ratio, "duration": clip_dur, "quality": quality}, timeout=480)
            if r.status_code >= 400:
                raise MediaError(f"Google Flow local lỗi ({r.status_code}): {r.text[:200]}")
            ct = (r.headers.get("content-type") or "").lower()
            if "json" in ct:
                u = (r.json() or {}).get("video_url") or ""
                if not u:
                    raise MediaError("Google Flow local không trả file video.")
                vr = httpx.get(u, follow_redirects=True, timeout=180)
                vr.raise_for_status()
                data = vr.content
            else:
                data = r.content
            _record_usage(wid, uid, "google_flow_local", "google-flow-local", clip_dur, 0.0)
            return data, 0.0
        except MediaError:
            raise
        except httpx.HTTPError as e:
            raise MediaError(f"Không kết nối được Google Flow local ({gf}): {e}")
    if not veo_enabled():
        raise MediaError("Máy chủ chưa có GOOGLE_FLOW_URL hoặc GEMINI_API_KEY trong .env.")
    key = veo_key()
    model = VEO_MODEL_HIGH if quality == "high" else VEO_MODEL_STANDARD
    base = "https://generativelanguage.googleapis.com/v1beta"
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    payload = {
        "instances": [{"prompt": prompt[:2000]}],
        "parameters": {
            "aspectRatio": veo_ratio,
            "durationSeconds": clip_dur,
            "personGeneration": "allow_adult",
        },
    }
    try:
        r = httpx.post(f"{base}/models/{model}:predictLongRunning", headers=headers, json=payload, timeout=60)
        if r.status_code in (401, 403):
            raise MediaError("GEMINI_API_KEY / VEO_API_KEY không hợp lệ hoặc chưa bật quyền Veo API.")
        if r.status_code == 429:
            raise MediaError("Veo API đang quá tải hoặc hết hạn mức. Thử lại sau.")
        if r.status_code >= 400:
            raise MediaError(f"Veo API lỗi ({r.status_code}): {r.text[:250]}")
        op_name = (r.json() or {}).get("name")
        if not op_name:
            raise MediaError("Veo API không trả mã tiến trình.")
        deadline = time.time() + 480
        op = {}
        while time.time() < deadline:
            time.sleep(5)
            pr = httpx.get(f"{base}/{op_name}", headers={"x-goog-api-key": key}, timeout=30)
            pr.raise_for_status()
            op = pr.json() or {}
            if op.get("done"):
                break
        if not op.get("done"):
            raise MediaError("Veo API tạo video quá thời gian cho phép (8 phút).")
        if op.get("error"):
            msg = op["error"].get("message") if isinstance(op["error"], dict) else str(op["error"])
            raise MediaError(f"Veo API báo lỗi: {msg[:250]}")
        resp = op.get("response") or {}
        samples = (resp.get("generateVideoResponse") or {}).get("generatedSamples") or resp.get("predictions") or []
        uri = ""
        if samples:
            s0 = samples[0]
            uri = ((s0.get("video") or {}).get("uri") or s0.get("uri") or "")
        if not uri:
            raise MediaError("Veo API không trả link video.")
        vr = httpx.get(uri, headers={"x-goog-api-key": key}, follow_redirects=True, timeout=180)
        vr.raise_for_status()
        cost = round(clip_dur * VEO_USD_PER_SEC.get(quality, 0.15), 6)
        _record_usage(wid, uid, "veo_video", model, clip_dur, cost)
        return vr.content, cost
    except MediaError:
        raise
    except httpx.TimeoutException:
        raise MediaError("Veo API quá thời gian phản hồi.")
    except httpx.HTTPError as e:
        raise MediaError(f"Không kết nối được Veo API: {e}")


# ---------- ghép video (ffmpeg) ----------

def _fmt_srt_time(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(scenes, total_duration, fallback_text=""):
    """Tạo nội dung phụ đề .srt từ danh sách cảnh hoặc lời đọc."""
    entries = []
    if scenes:
        secs = [max(1.0, float(sc.get("seconds") or 4)) for sc in scenes]
        k = float(total_duration) / sum(secs) if total_duration else 1.0      # khớp phụ đề với độ dài thật
        t = 0.0
        for sc, sec in zip(scenes, secs):
            dur = sec * k
            txt = (sc.get("on_screen_text") or sc.get("voiceover") or "").strip()
            if txt:
                entries.append((t, t + dur, txt))
            t += dur
    elif fallback_text:
        parts = [p.strip() for p in re.split(r"[.!?\n]+", fallback_text) if p.strip()]
        if parts:
            step = max(1.5, float(total_duration or 15) / len(parts))
            for i, p in enumerate(parts):
                entries.append((i * step, (i + 1) * step, p))
    lines = []
    for i, (a, b, txt) in enumerate(entries, 1):
        lines += [str(i), f"{_fmt_srt_time(a)} --> {_fmt_srt_time(b)}", txt, ""]
    return "\n".join(lines)


def _ff_escape_path(p):
    s = str(p).replace("\\", "/")
    return s.replace(":", "\\:").replace("'", "\\'")


def _ff_run(cmd, timeout):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def media_seconds(path):
    """Độ dài thật của file âm thanh/video (giây), 0 nếu không đọc được."""
    fp = ffprobe_path()
    if not fp:
        return 0.0
    try:
        r = _ff_run([fp, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 60)
        v = float((r.stdout or "").strip() or 0)
        return v if math.isfinite(v) and v > 0 else 0.0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


MAX_TEMPO = 1.15          # đọc nhanh hơn mức này nghe không tự nhiên


def fit_voice(voice_sec, duration):
    """Lời đọc dài hơn video: đọc nhanh hơn một chút, vẫn dài thì kéo dài video. -> (tempo, độ dài video, cảnh báo)"""
    if voice_sec <= duration + 0.3:
        return 1.0, duration, ""
    tempo = voice_sec / duration
    if tempo <= MAX_TEMPO:
        return round(tempo, 4), duration, f"Lời đọc dài {voice_sec:.0f}s nên đã đọc nhanh hơn {round((tempo - 1) * 100)}% cho vừa {duration}s."
    new = math.ceil(voice_sec + 0.5)
    return 1.0, new, f"Lời đọc dài {voice_sec:.0f}s nên video được kéo dài từ {duration}s thành {new}s. Muốn đúng {duration}s, hãy rút ngắn lời đọc."


def _find_brand_logo(brand_id):
    """Tìm ảnh logo gần nhất của dự án (nếu người dùng đã tải lên khi phỏng vấn hoặc tạo dự án)."""
    d = DATA_DIR / "uploads"
    if not d.exists():
        return None
    for ext in ("png", "jpg", "jpeg", "webp"):
        cand = sorted(d.glob(f"*{brand_id}*logo*.{ext}"), key=lambda x: x.stat().st_mtime, reverse=True)
        if cand:
            return str(cand[0])
    return None


def compose_video(clip_paths, voice_path, out_path, aspect_ratio, quality, duration,
                  music="none", srt_path=None, logo_path=None, cta_text="", voice_tempo=1.0):
    """Ghép các clip video + giọng đọc + nhạc nền + phụ đề + logo/CTA bằng ffmpeg. Trả về danh sách cảnh báo."""
    ff = ffmpeg_path()
    if not ff:
        raise MediaError("Máy chủ chưa cài ffmpeg nên không ghép được video.")
    if not clip_paths:
        raise MediaError("Không có clip video để ghép.")
    w, h = RESOLUTIONS.get((aspect_ratio, quality), (720, 1280))
    dur = max(3, int(duration or 15))

    with tempfile.TemporaryDirectory(prefix="sh_ff_") as tmp:
        tmp_p = Path(tmp)
        # 1) Chuẩn hóa và nối các clip thành 1 video nền đúng kích thước & thời lượng
        norm_clips = []
        for idx, cp in enumerate(clip_paths):
            nc = tmp_p / f"c{idx}.mp4"
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30,format=yuv420p"
            cmd = [ff, "-y", "-i", str(cp), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(nc)]
            r = _ff_run(cmd, 300)
            if r.returncode != 0:
                raise MediaError(f"ffmpeg lỗi chuẩn hóa clip {idx + 1}: {r.stderr[-250:]}")
            norm_clips.append(nc)

        concat_txt = tmp_p / "list.txt"
        concat_txt.write_text("\n".join(f"file '{str(c).replace(chr(92), '/')}'" for c in norm_clips), encoding="utf-8")
        joined = tmp_p / "joined.mp4"
        cmd = [ff, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(joined)]
        r = _ff_run(cmd, 180)
        if r.returncode != 0:
            raise MediaError(f"ffmpeg lỗi ghép clip: {r.stderr[-250:]}")

        # 2) Chuẩn bị bộ lọc video (logo, phụ đề, CTA)
        inputs = ["-y", "-stream_loop", "-1", "-i", str(joined)]
        audio_idx = None
        music_idx = None
        logo_idx = None
        next_idx = 1

        if voice_path and Path(voice_path).exists():
            inputs += ["-i", str(voice_path)]
            audio_idx = next_idx
            next_idx += 1

        music_file = None
        if music and music not in ("none",):
            mf = BASE_DIR / "static" / "music" / f"{'upbeat' if music == 'auto' else music}.mp3"
            if mf.exists():
                music_file = mf
                inputs += ["-stream_loop", "-1", "-i", str(mf)]
                music_idx = next_idx
                next_idx += 1

        if logo_path and Path(logo_path).exists():
            inputs += ["-i", str(logo_path)]
            logo_idx = next_idx
            next_idx += 1

        def _find_font():
            for cand in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
                         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"):
                if Path(cand).exists():
                    return _ff_escape_path(cand)
            return ""

        font_esc = _find_font()

        def _run_final(with_subs=True, with_cta=True):
            fc = []
            v_cur = "[0:v]"
            v_filtered = False
            if logo_idx is not None:
                lw = max(64, int(w * 0.14))
                fc.append(f"[{logo_idx}:v]scale={lw}:-1[lg]")
                fc.append(f"{v_cur}[lg]overlay=W-w-24:24[vlg]")
                v_cur = "[vlg]"
                v_filtered = True
            if with_subs and srt_path and Path(srt_path).exists() and Path(srt_path).stat().st_size > 0:
                sp = _ff_escape_path(srt_path)
                fc.append(f"{v_cur}subtitles='{sp}':force_style='FontName=Arial,FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,MarginV=36'[vsub]")
                v_cur = "[vsub]"
                v_filtered = True
            if with_cta and cta_text:
                # chữ đặt trong file riêng: dấu % ' : trong CTA không làm hỏng lệnh ffmpeg
                fsize = max(24, w // 22)
                cta_file = tmp_p / "cta.txt"
                cta_file.write_bytes("\n".join(textwrap.wrap(cta_text[:140], max(16, int(w * 0.85 / (fsize * 0.55))))[:4]).encode("utf-8"))
                t_start = max(0, dur - 4)
                ffont = f"fontfile='{font_esc}':" if font_esc else ""
                fc.append(
                    f"{v_cur}drawtext={ffont}textfile='{_ff_escape_path(cta_file)}':expansion=none:fontcolor=white:fontsize={fsize}:"
                    f"box=1:boxcolor=black@0.6:boxborderw=12:x=(w-text_w)/2:y=h-text_h-80:enable='gte(t,{t_start})'[vcta]"
                )
                v_cur = "[vcta]"
                v_filtered = True

            a_map = None
            tempo = f"atempo={voice_tempo}" if voice_tempo and voice_tempo > 1 else "anull"
            if audio_idx is not None and music_idx is not None:
                # nhạc chạy tới hết video, không tắt theo lời đọc; normalize=0 để lời đọc không bị nhỏ đi
                fc.append(f"[{audio_idx}:a]{tempo}[vo]")
                fc.append(f"[{music_idx}:a]volume=0.14[mus]")
                fc.append("[vo][mus]amix=inputs=2:duration=longest:normalize=0[aout]")
                a_map = "[aout]"
            elif audio_idx is not None:
                fc.append(f"[{audio_idx}:a]{tempo}[aout]")
                a_map = "[aout]"
            elif music_idx is not None:
                fc.append(f"[{music_idx}:a]volume=0.25[aout]")
                a_map = "[aout]"

            cmd_f = [ff] + inputs
            if fc:
                cmd_f += ["-filter_complex", ";".join(fc)]
            cmd_f += ["-map", v_cur if v_filtered else "0:v"]
            if a_map:
                cmd_f += ["-map", a_map, "-c:a", "aac", "-b:a", "128k"]
            else:
                cmd_f += ["-an"]
            cmd_f += ["-t", str(dur), "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                      "-movflags", "+faststart", str(out_path)]
            return _ff_run(cmd_f, 900)

        warns = []
        tries = [(True, True, "")]
        if srt_path and cta_text:             # chỉ bỏ đúng phần bị lỗi, không bỏ cả hai
            tries += [(True, False, "Không ghi được dòng kêu gọi (CTA) lên video."), (False, True, "Không ghi được phụ đề lên video.")]
        if srt_path or cta_text:
            tries += [(False, False, "Không ghi được phụ đề / dòng kêu gọi (CTA) lên video.")]
        for subs, cta, warn in tries:
            res = _run_final(with_subs=subs, with_cta=cta)
            if res.returncode == 0:
                if warn:
                    warns.append(warn)
                break
            log("WARNING", f"ffmpeg lỗi (phụ đề={subs}, CTA={cta}): {res.stderr[-300:]}")
        else:
            raise MediaError(f"ffmpeg lỗi xuất video: {res.stderr[-250:]}")
        return warns


# ---------- xây prompt cho Veo ----------

def _build_scene_prompts(job, cfg, feedback=""):
    scenes = json.loads(job["scenes_json"] or "[]")
    style_p = STYLES.get(cfg["style"], STYLES["auto"])["prompt"]
    goal_p = GOALS.get(cfg["goal"], "")
    dur = cfg["duration"]
    # Veo mỗi clip tối đa 8s: 15s -> 2 clip, 24s -> 3, 30s -> 4, 60s -> 8 (đủ độ dài, không phải lặp lại cảnh đầu)
    target_clips = max(2, math.ceil(dur / 8))
    clip_sec = max(5, min(8, math.ceil(dur / target_clips)))
    prompts = []
    if scenes:
        # Gom cảnh vào target_clips đoạn
        n = len(scenes)
        for i in range(target_clips):
            # nhiều cảnh hơn clip: gom đều; ít hơn: một cảnh quay nhiều góc
            group = scenes[i * n // target_clips:max((i + 1) * n // target_clips, i * n // target_clips + 1)]
            vis = "; ".join((g.get("visual") or g.get("voiceover") or "").strip() for g in group if (g.get("visual") or g.get("voiceover")))
            p = f"Commercial short video scene. {vis}. Style: {style_p}. Goal: {goal_p}. No text overlays or watermarks."
            if n < target_clips:
                p += f" Camera angle variation {i + 1}."
            if feedback:
                p += f" Revision notes: {feedback}."
            prompts.append((p, clip_sec))
    if not prompts:
        base_desc = (job["script_text"] or job["title"])[:600]
        for i in range(target_clips):
            p = f"Commercial short video shot {i + 1} of {target_clips} about: {base_desc}. Style: {style_p}. No text overlays or watermarks."
            if feedback:
                p += f" Revision notes: {feedback}."
            prompts.append((p, clip_sec))
    return prompts


# ---------- chạy nền + quản lý credit ----------

def _set_progress(job_id, text):
    execute("UPDATE media_jobs SET progress=?, updated_at=? WHERE id=?", (text, now_iso(), job_id))


def _save_asset(wid, brand_id, job_id, ver, kind, data_bytes, duration_sec, ext=None, mime=None):
    ext = (ext or ("mp3" if kind == "voice" else "mp4")).lstrip(".").lower()
    mime = mime or ("audio/mpeg" if kind == "voice" else "video/mp4")
    ws_dir = MEDIA_DIR / str(wid)
    ws_dir.mkdir(parents=True, exist_ok=True)
    fname = f"media_{job_id}_v{ver}.{ext}"
    rel = f"{wid}/{fname}"
    full = MEDIA_DIR / rel
    full.write_bytes(data_bytes)
    days = int(billing.config()["media_pricing"].get("asset_days", 90))
    exp = (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat() if days > 0 else None
    aid = execute(
        "INSERT INTO media_assets(workspace_id, brand_id, job_id, version, kind, filename, rel_path, mime, size_bytes, duration_sec, expires_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (wid, brand_id, job_id, ver, kind, fname, rel, mime, len(data_bytes), float(duration_sec or 0), exp, now_iso()),
    )
    return aid, full


ATTACH_EXT_MAP = {
    ".mp4": ("video", "video/mp4"),
    ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"),
    ".mkv": ("video", "video/x-matroska"),
    ".mp3": ("voice", "audio/mpeg"),
    ".wav": ("voice", "audio/wav"),
    ".m4a": ("voice", "audio/mp4"),
    ".ogg": ("voice", "audio/ogg"),
}
MAX_ATTACH_BYTES = int(os.getenv("MAX_MEDIA_UPLOAD_MB", "500")) * 1024 * 1024


def attach_file_bytes(wid, brand_id, data_bytes, filename, kind="", title="", content_id=None,
                      task_id=None, work_id=None, request_id=None, who="Claude", source="attach"):
    """Gắn file video (.mp4/.mov/.webm) hoặc giọng đọc (.mp3/.wav/.m4a) đã tạo xong vào task/bài/yêu cầu."""
    ensure_schema()
    if not data_bytes:
        raise MediaError("File media rỗng.")
    if len(data_bytes) > MAX_ATTACH_BYTES:
        raise MediaError(f"File media vượt quá giới hạn {MAX_ATTACH_BYTES // (1024 * 1024)} MB.")
    ext = Path(filename or "").suffix.lower()
    if ext not in ATTACH_EXT_MAP:
        raise MediaError("Chỉ hỗ trợ file video (.mp4, .mov, .webm, .mkv) hoặc âm thanh (.mp3, .wav, .m4a, .ogg).")
    auto_kind, mime = ATTACH_EXT_MAP[ext]
    kind = kind if kind in ("video", "voice") else auto_kind
    check_media_bytes(data_bytes, ext, kind)
    ttl = (title or Path(filename).stem or ("Video" if kind == "video" else "Giọng đọc"))[:120]

    # Tìm media_jobs cùng loại gắn với content_id / task_id / work_id để thêm phiên bản mới (hoặc tạo job mới)
    job = None
    if content_id:
        job = one("SELECT * FROM media_jobs WHERE brand_id=? AND kind=? AND content_id=? ORDER BY id DESC LIMIT 1",
                  (brand_id, kind, content_id))
    if not job and task_id:
        job = one("SELECT * FROM media_jobs WHERE brand_id=? AND kind=? AND task_id=? ORDER BY id DESC LIMIT 1",
                  (brand_id, kind, task_id))
    if not job and work_id:
        job = one("SELECT * FROM media_jobs WHERE brand_id=? AND kind=? AND work_id=? ORDER BY id DESC LIMIT 1",
                  (brand_id, kind, work_id))

    now = now_iso()
    if job and job["status"] == "running":
        raise MediaError("Video/giọng đọc của mục này đang được tạo, đợi xong rồi tải file lên.")
    if job:
        jid = job["id"]
        vs = json.loads(job["versions"] or "[]")
        ver = (vs[-1]["n"] + 1) if vs else 1
    else:
        vs = []
        ver = 1
        cfg = {"source": source, "original_filename": Path(filename).name[:120]}
        jid = execute(
            "INSERT INTO media_jobs(workspace_id, brand_id, work_id, content_id, task_id, request_id, kind, title, "
            "script_text, scenes_json, config_json, status, versions, created_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (wid, brand_id, work_id, content_id, task_id, request_id, kind, ttl, "", "[]",
             json.dumps(cfg, ensure_ascii=False), "review", "[]", who, now, now),
        )

    aid, full = _save_asset(wid, brand_id, jid, ver, kind, data_bytes, 0, ext=ext, mime=mime)
    sec = round(media_seconds(full), 1)
    execute("UPDATE media_assets SET duration_sec=? WHERE id=?", (sec, aid))
    vs.append({
        "n": ver,
        "asset_id": aid,
        "duration_sec": sec,
        "credits": 0,
        "is_free_redo": False,
        "cost_usd": 0.0,
        "feedback": "",
        "config": {"source": source, "original_filename": Path(filename).name[:120]},
        "created_at": now,
        "created_by": who,
    })
    execute(
        "UPDATE media_jobs SET status='review', versions=?, approved_version=NULL, approved_by=NULL, approved_at=NULL, error=NULL, "
        "content_id=COALESCE(content_id, ?), task_id=COALESCE(task_id, ?), "
        "work_id=COALESCE(work_id, ?), request_id=COALESCE(request_id, ?), updated_at=? WHERE id=?",
        (json.dumps(vs, ensure_ascii=False), content_id, task_id, work_id, request_id, now, jid),
    )
    log("INFO", f"Đã gắn {kind} '{Path(filename).name}' -> media_job #{jid} (asset #{aid}) bởi {who}")
    return {
        "ok": True,
        "job_id": jid,
        "asset_id": aid,
        "version": ver,
        "kind": kind,
        "title": ttl,
        "filename": f"media_{jid}_v{ver}{ext}",
        "size_bytes": len(data_bytes),
        "url": f"/api/media/assets/{aid}",
        "download_url": f"/api/media/assets/{aid}?download=1",
    }


def asset_path(asset):
    p = (MEDIA_DIR / asset["rel_path"]).resolve()
    if not str(p).startswith(str(MEDIA_DIR.resolve())):
        return None
    return p


def run_job_async(job_id, cfg, feedback, who, uid, hold_id, credits_charged, is_free_redo):
    """Chạy tạo giọng đọc / video trong thread nền; thành công -> capture credit, lỗi -> release 100%."""
    def go():
        job = one("SELECT * FROM media_jobs WHERE id=?", (job_id,))
        if not job:
            return
        wid = job["workspace_id"]
        vs = json.loads(job["versions"] or "[]")
        ver = (vs[-1]["n"] + 1) if vs else 1
        total_cost, warns, real_dur = 0.0, [], cfg["duration"]
        try:
            if job["kind"] == "voice":
                _set_progress(job_id, "Đang tạo giọng đọc bằng ElevenLabs…")
                audio_bytes, cost = synthesize_voice(job["script_text"], cfg["voice_id"], wid, uid)
                total_cost += cost
                aid, full = _save_asset(wid, job["brand_id"], job_id, ver, "voice", audio_bytes, cfg["duration"])
                real_dur = round(media_seconds(full), 1) or real_dur
                execute("UPDATE media_assets SET duration_sec=? WHERE id=?", (real_dur, aid))
            else:
                with tempfile.TemporaryDirectory(prefix=f"sh_job_{job_id}_") as tmp:
                    tmp_p = Path(tmp)
                    voice_file, tempo, spoken = None, 1.0, 0
                    if cfg.get("include_voice") and (job["script_text"] or "").strip():
                        _set_progress(job_id, "Bước 1/3: Đang tạo giọng đọc (ElevenLabs)…")
                        ab, c1 = synthesize_voice(job["script_text"], cfg["voice_id"], wid, uid)
                        total_cost += c1
                        voice_file = tmp_p / "voice.mp3"
                        voice_file.write_bytes(ab)
                        sec = media_seconds(voice_file)
                        tempo, real_dur, w = fit_voice(sec, cfg["duration"])
                        spoken = sec / tempo
                        if w:
                            warns.append(w)

                    prompts = _build_scene_prompts(job, {**cfg, "duration": real_dur}, feedback=feedback)
                    clip_paths = []
                    for i, (pr, sec) in enumerate(prompts, 1):
                        _set_progress(job_id, f"Bước 2/3: Đang tạo cảnh video {i}/{len(prompts)} (Veo)…")
                        vb, c2 = generate_veo_clip(pr, cfg["aspect_ratio"], sec, cfg["quality"], wid, uid)
                        total_cost += c2
                        cp = tmp_p / f"clip_{i}.mp4"
                        cp.write_bytes(vb)
                        clip_paths.append(cp)

                    _set_progress(job_id, "Bước 3/3: Đang ghép video, âm thanh & phụ đề (ffmpeg)…")
                    srt_file = None
                    if cfg.get("subtitles"):
                        srt_txt = build_srt(json.loads(job["scenes_json"] or "[]"), spoken or real_dur, job["script_text"])
                        if srt_txt.strip():
                            srt_file = tmp_p / "sub.srt"
                            srt_file.write_text(srt_txt, encoding="utf-8")
                    logo_p = _find_brand_logo(job["brand_id"]) if cfg.get("use_logo") else None
                    out_mp4 = tmp_p / "final.mp4"
                    warns += compose_video(
                        clip_paths=clip_paths,
                        voice_path=str(voice_file) if voice_file else None,
                        out_path=str(out_mp4),
                        aspect_ratio=cfg["aspect_ratio"],
                        quality=cfg["quality"],
                        duration=real_dur,
                        voice_tempo=tempo,
                        music=cfg.get("music", "none"),
                        srt_path=str(srt_file) if srt_file else None,
                        logo_path=logo_p,
                        cta_text=cfg.get("cta_text", ""),
                    )
                    aid, _ = _save_asset(wid, job["brand_id"], job_id, ver, "video", out_mp4.read_bytes(), real_dur)

            if hold_id:
                billing.capture(hold_id)

            cur = one("SELECT versions, paid_runs, free_redo_used, base_duration, base_quality, base_include_voice FROM media_jobs WHERE id=?", (job_id,))
            cur_vs = json.loads(cur["versions"] or "[]")
            cur_vs.append({
                "n": ver,
                "asset_id": aid,
                "duration_sec": real_dur,
                "warnings": warns,
                "credits": int(credits_charged),
                "is_free_redo": bool(is_free_redo),
                "cost_usd": round(total_cost, 6),
                "feedback": feedback or "",
                "config": cfg,
                "created_at": now_iso(),
                "created_by": who,
            })
            paid_runs = cur["paid_runs"] + (0 if is_free_redo else 1)
            free_used = cur["free_redo_used"] + (1 if is_free_redo else 0)
            base_dur = cur["base_duration"] or cfg["duration"]
            base_qual = cur["base_quality"] or cfg["quality"]
            base_iv = cur["base_include_voice"] if cur["paid_runs"] > 0 else (1 if cfg.get("include_voice", True) else 0)
            execute(
                "UPDATE media_jobs SET status='review', progress=NULL, hold_id=NULL, config_json=?, versions=?, "
                "paid_runs=?, free_redo_used=?, base_duration=?, base_quality=?, base_include_voice=?, "
                "pending_feedback=NULL, error=NULL, updated_at=? WHERE id=?",
                (json.dumps(cfg, ensure_ascii=False), json.dumps(cur_vs, ensure_ascii=False),
                 paid_runs, free_used, base_dur, base_qual, base_iv, now_iso(), job_id),
            )
            log("INFO", f"Media job #{job_id} ({job['kind']}) xong bản {ver} · {credits_charged} credit · ${total_cost:.4f}")
            try:
                from . import mailer
                mailer.notify_media_ready(uid, job["title"], job["kind"], ver)
            except Exception:
                pass
        except Exception as e:  # noqa: BLE001
            if hold_id:
                billing.release(hold_id, reason=f"Hoàn credit do lỗi tạo {job['kind']} #{job_id}")
            msg = str(e) if isinstance(e, MediaError) else f"Lỗi hệ thống: {str(e)[:200]}"
            if hold_id and credits_charged > 0:
                msg += f" — Đã hoàn {credits_charged} credit."
            if not isinstance(e, MediaError):
                log("ERROR", f"Media job #{job_id}: {e!r}")
            new_status = "review" if vs else "error"
            execute(
                "UPDATE media_jobs SET status=?, progress=NULL, hold_id=NULL, error=?, updated_at=? WHERE id=?",
                (new_status, msg, now_iso(), job_id),
            )

    threading.Thread(target=go, daemon=True).start()


def cleanup_expired():
    """Xóa file media đã quá hạn lưu trữ (mặc định 90 ngày). Bản đã chốt thì giữ lại."""
    ensure_schema()
    now = now_iso()
    rows = query("SELECT id, rel_path FROM media_assets WHERE expires_at IS NOT NULL AND expires_at <= ? "
                 "AND NOT EXISTS (SELECT 1 FROM media_jobs j WHERE j.id=media_assets.job_id AND j.status='approved' "
                 "AND j.approved_version=media_assets.version)", (now,))
    removed = 0
    for r in rows:
        p = asset_path(r)
        if p and p.exists():
            try:
                p.unlink()
            except OSError:
                pass
        execute("DELETE FROM media_assets WHERE id=?", (r["id"],))
        removed += 1
    if removed:
        log("INFO", f"Đã dọn {removed} file media hết hạn lưu trữ")
    return removed


def recover_stale():
    """Khi máy chủ khởi động lại: gỡ mọi media_jobs kẹt ở 'running' và hoàn 100% credit đang giữ tạm."""
    ensure_schema()
    recovered = 0
    for j in query("SELECT id, kind, hold_id, quote_credits, versions FROM media_jobs WHERE status='running'"):
        refunded = False
        if j["hold_id"]:
            refunded = billing.release(j["hold_id"], reason=f"Hoàn credit do máy chủ khởi động lại khi đang tạo {j['kind']} #{j['id']}")
        vs = json.loads(j["versions"] or "[]")
        msg = "Máy chủ khởi động lại giữa chừng." + (f" Đã hoàn {j['quote_credits']} credit." if refunded and j["quote_credits"] else "")
        execute(
            "UPDATE media_jobs SET status=?, progress=NULL, hold_id=NULL, error=?, updated_at=? WHERE id=?",
            ("review" if vs else "error", msg, now_iso(), j["id"]),
        )
        recovered += 1
    if recovered:
        log("INFO", f"Đã phục hồi {recovered} việc giọng/video bị ngắt khi khởi động lại (đã hoàn credit nếu có)")
    return recovered
