"""音频后处理：分段合成 → 响度归一化 → 插入停顿 → 拼接 → Opus 编码。

存 Opus 24kbps，一小时约 11MB；同样内容存 WAV 是 158MB，差 15 倍。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import db, tts
from .config import AUDIO_DIR, GAP_MS, OPUS_BITRATE, SAMPLE_RATE
from .segmenter import Segment

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


def _run(cmd: list[str], timeout: int = 300) -> None:
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b"").decode("utf-8", "ignore")[-500:])


def _norm(src: Path, dst: Path) -> None:
    _run([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
        "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a", "pcm_s16le", str(dst),
    ])


def _silence(dst: Path, ms: int) -> None:
    if dst.exists():
        return
    _run([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=mono",
        "-t", f"{ms / 1000:.3f}", "-c:a", "pcm_s16le", str(dst),
    ])


def _duration(path: Path) -> float:
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, timeout=30,
        )
        return round(float(r.stdout.decode().strip()), 2)
    except Exception:
        return 0.0


def cache_key(segments: list[Segment]) -> str:
    raw = "|".join(f"{s.lang}:{s.rate}:{s.text}" for s in segments)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def build(segments: list[Segment]) -> dict:
    """返回 {audio_id, url, duration, degraded:[langs], cached:bool}"""
    if not segments:
        raise ValueError("没有可合成的片段")

    key = cache_key(segments)
    hit = db.q1("SELECT * FROM audios WHERE cache_key=?", (key,))
    if hit and Path(hit["path"]).exists():
        return {
            "audio_id": hit["id"],
            "duration": hit["duration"],
            "cached": True,
            "degraded": [],
        }

    degraded: list[str] = []
    with tempfile.TemporaryDirectory(dir=str(AUDIO_DIR.parent)) as td:
        td_path = Path(td)
        sil = td_path / "sil.wav"
        _silence(sil, GAP_MS)

        parts: list[Path] = []
        for i, seg in enumerate(segments):
            raw = td_path / f"raw_{i}.wav"
            fixed = td_path / f"fix_{i}.wav"
            try:
                was_degraded, _ = tts.synthesize(seg.text, seg.lang, seg.rate, raw)
                if was_degraded:
                    degraded.append(seg.lang)
            except Exception:
                continue
            try:
                _norm(raw, fixed)
            except Exception:
                shutil.copy(raw, fixed)
            parts.append(fixed)

        if not parts:
            raise RuntimeError("全部片段合成失败，检查音色配置")

        listfile = td_path / "list.txt"
        lines: list[str] = []
        for i, p in enumerate(parts):
            if i:
                lines.append(f"file '{sil.as_posix()}'")
            lines.append(f"file '{p.as_posix()}'")
        listfile.write_text("\n".join(lines), encoding="utf-8")

        audio_id = uuid.uuid4().hex[:12]
        out = AUDIO_DIR / f"{audio_id}.opus"
        _run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(listfile),
            "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-c:a", "libopus", "-b:a", OPUS_BITRATE,
            "-application", "voip", str(out),
        ])

    dur = _duration(out)
    if db.q1("SELECT id FROM audios WHERE cache_key=?", (key,)):
        db.ex("UPDATE audios SET id=?, path=?, duration=?, created_at=? WHERE cache_key=?",
              (audio_id, str(out), dur, time.time(), key))
    else:
        db.ex(
            "INSERT INTO audios(id,cache_key,path,duration,created_at) VALUES(?,?,?,?,?)",
            (audio_id, key, str(out), dur, time.time()),
        )

    return {"audio_id": audio_id, "duration": dur, "cached": False, "degraded": sorted(set(degraded))}


def path_of(audio_id: str) -> Path | None:
    row = db.q1("SELECT path FROM audios WHERE id=?", (audio_id,))
    if not row:
        return None
    p = Path(row["path"])
    return p if p.exists() else None


def storage_stats() -> dict:
    rows = db.q("SELECT COUNT(*) n, COALESCE(SUM(duration),0) d FROM audios")
    size = sum(f.stat().st_size for f in AUDIO_DIR.glob("*.opus"))
    return {
        "count": rows[0]["n"],
        "seconds": round(rows[0]["d"], 1),
        "mb": round(size / 1024 / 1024, 1),
    }