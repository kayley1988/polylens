"""语音合成适配层。四个引擎按可用性自动降级：

1. edge    微软 Edge 朗读接口，74 语种 322 音色，发音最正、零成本（需联网）
2. kokoro  纯本地零成本，中文 zf_xiaoxiao，断网时的主力
3. piper   CPU 极快、语种多，补长尾（无韩语/泰语）
4. sapi    Windows 本机语音，开箱即用，适合先验证链路

对外只暴露 synthesize(text, lang, rate) -> Path(24k wav)
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import (
    PIPER_EXE,
    PIPER_MODEL_DIR,
    SAMPLE_RATE,
    TTS_ENGINE,
    VOICES,
    FALLBACK_LANG,
)

_piper_cache: dict[str, Path] = {}
_kokoro_cache: dict[str, object] = {}
_engine_state: dict[str, bool | None] = {
    "edge": None, "kokoro": None, "piper": None, "sapi": None,
}
ORDER = ["edge", "kokoro", "piper", "sapi"]


class NoVoiceError(RuntimeError):
    pass


# ---------------- 探测 ----------------


def engine_ok(name: str) -> bool:
    st = _engine_state.get(name)
    if st is not None:
        return st
    ok = False
    if name == "edge":
        try:
            import edge_tts  # noqa: F401

            ok = True
        except Exception:
            ok = False
    elif name == "kokoro":
        try:
            import kokoro  # noqa: F401

            ok = True
        except Exception:
            ok = False
    elif name == "piper":
        ok = bool(PIPER_EXE and Path(PIPER_EXE).exists() and _scan_piper())
    elif name == "sapi":
        ok = sys.platform == "win32" and bool(_sapi_voices())
    _engine_state[name] = ok
    return ok


def available_engines() -> list[str]:
    return [n for n in ORDER if engine_ok(n)]


def status() -> dict:
    return {
        "configured": TTS_ENGINE,
        "engines": available_engines(),
        "sapi_voices": _sapi_voices() if sys.platform == "win32" else [],
        "piper_voices": sorted(_scan_piper().keys()),
    }


# ---------------- 路由 ----------------


def _order() -> list[str]:
    if TTS_ENGINE != "auto" and TTS_ENGINE in ORDER:
        return [TTS_ENGINE] + [n for n in ORDER if n != TTS_ENGINE]
    return list(ORDER)


def _voice_for(name: str, lang: str) -> str | None:
    if name == "piper":
        p = _piper_model(lang)
        return str(p) if p else None
    v = VOICES[name].get(lang)
    if name == "sapi":
        return v if (v and v in _sapi_voices()) else None
    return v or None


def candidates(lang: str) -> list[tuple[str, str]]:
    """按优先级列出该语种可用的 (引擎, 音色)。"""
    out: list[tuple[str, str]] = []
    for name in _order():
        if not engine_ok(name):
            continue
        v = _voice_for(name, lang)
        if v:
            out.append((name, v))
    return out


def pick(lang: str) -> tuple[str, str] | None:
    """返回 (引擎名, 音色名)。找不到就返回 None。"""
    c = candidates(lang)
    return c[0] if c else None


def pick_with_fallback(lang: str) -> tuple[str, str, bool]:
    """返回 (引擎, 音色, 是否发生了语种降级)。"""
    c = candidates(lang)
    if c:
        return c[0][0], c[0][1], False

    fb = FALLBACK_LANG.get(lang, "en")
    c = candidates(fb)
    if c:
        return c[0][0], c[0][1], True

    # 最后兜底：系统任意音色
    if engine_ok("sapi"):
        for v in _sapi_voices():
            return "sapi", v, True
    raise NoVoiceError(f"没有可用于 {lang} 的音色")


# ---------------- 合成 ----------------


def _dispatch(name: str, text: str, lang: str, voice: str, rate: int, out_wav: Path) -> None:
    if name == "edge":
        _edge(text, voice, rate, out_wav)
    elif name == "kokoro":
        _kokoro(text, lang, voice, rate, out_wav)
    elif name == "piper":
        _piper(text, voice, rate, out_wav)
    else:
        _sapi(text, voice, rate, out_wav, lang)


def synthesize(text: str, lang: str, rate: int, out_wav: Path) -> tuple[bool, str]:
    """合成到 24k 单声道 wav。返回 (是否发生语种降级, 引擎名)。

    候选逐个尝试：edge 断网或限流失败时自动退到 kokoro/sapi，不打断整段讲解。
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("空文本")
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    plan = [(n, v, False) for n, v in candidates(lang)]
    plan += [(n, v, True) for n, v in candidates(FALLBACK_LANG.get(lang, "en"))]

    last_err: object = None
    for name, voice, degraded in plan:
        try:
            _dispatch(name, text, lang, voice, rate, out_wav)
            if out_wav.exists() and out_wav.stat().st_size > 1000:
                return degraded, name
            last_err = NoVoiceError(f"{name} 产出为空")
        except Exception as e:  # noqa: BLE001 任何引擎异常都换下一个
            last_err = e
    raise NoVoiceError(f"{lang} 合成失败: {last_err}")


# ---------------- edge ----------------

_FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _edge(text: str, voice: str, rate: int, out_wav: Path) -> None:
    import edge_tts

    mp3 = out_wav.with_suffix(".mp3")
    rate_str = f"{rate:+d}%" if rate else "+0%"

    async def _go() -> None:
        await edge_tts.Communicate(text, voice, rate=rate_str).save(str(mp3))

    try:
        asyncio.run(_go())
    except RuntimeError:  # 已在事件循环里（理论上不会走到）
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_go())
        finally:
            loop.close()

    if not mp3.exists() or mp3.stat().st_size < 500:
        raise NoVoiceError("edge 未返回音频")
    try:
        subprocess.run(
            [_FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(mp3),
             "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(out_wav)],
            check=True, capture_output=True, timeout=120,
        )
    finally:
        mp3.unlink(missing_ok=True)


# ---------------- kokoro ----------------


def _kokoro_lang(lang: str) -> str:
    return {
        "zh": "z", "en": "a", "ja": "j", "fr": "f",
        "es": "e", "it": "i", "pt": "p", "hi": "h",
    }.get(lang, "a")


def _kokoro(text: str, lang: str, voice: str, rate: int, out_wav: Path) -> None:
    import numpy as np
    import soundfile as sf
    from kokoro import KPipeline

    key = _kokoro_lang(lang)
    pipe = _kokoro_cache.get(key)
    if pipe is None:
        pipe = KPipeline(lang_code=key)
        _kokoro_cache[key] = pipe

    speed = max(0.5, min(1.6, 1.0 + rate / 100.0))
    chunks = []
    for _, _, audio in pipe(text, voice=voice, speed=speed):
        chunks.append(np.asarray(audio, dtype="float32"))
    if not chunks:
        raise NoVoiceError("kokoro 未产出音频")
    sf.write(str(out_wav), np.concatenate(chunks), SAMPLE_RATE)


# ---------------- piper ----------------


def _scan_piper() -> dict[str, Path]:
    global _piper_cache
    if _piper_cache:
        return _piper_cache
    d = Path(PIPER_MODEL_DIR) if PIPER_MODEL_DIR else None
    if not d or not d.exists():
        return {}
    found: dict[str, Path] = {}
    for f in sorted(d.glob("*.onnx")):
        code = f.name.split("_")[0].lower()
        found.setdefault(code, f)
    _piper_cache = found
    return found


def _piper_model(lang: str) -> Path | None:
    return _scan_piper().get(lang)


def _piper(text: str, model: str, rate: int, out_wav: Path) -> None:
    length_scale = max(0.6, min(2.0, 1.0 / max(0.4, 1.0 + rate / 100.0)))
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
        txt_path = f.name
    try:
        cmd = [
            PIPER_EXE, "--model", model, "--output_file", str(out_wav),
            "--length_scale", f"{length_scale:.3f}",
        ]
        subprocess.run(
            cmd, input=text.encode("utf-8"), check=True,
            capture_output=True, timeout=120,
        )
    finally:
        Path(txt_path).unlink(missing_ok=True)


# ---------------- sapi ----------------


_sapi_cache: list[str] | None = None

PS_SCRIPT = r"""
param([string]$Voice,[int]$Rate,[string]$TextFile,[string]$OutFile)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($Voice) { try { $s.SelectVoice($Voice) } catch {} }
$s.Rate = [Math]::Max(-10, [Math]::Min(10, $Rate))
$s.SetOutputToWaveFile($OutFile)
$t = Get-Content -LiteralPath $TextFile -Raw -Encoding UTF8
$s.Speak($t)
$s.Dispose()
"""


def _sapi_voices() -> list[str]:
    global _sapi_cache
    if _sapi_cache is not None:
        return _sapi_cache
    if sys.platform != "win32":
        _sapi_cache = []
        return _sapi_cache
    sh = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    if not sh:
        _sapi_cache = []
        return _sapi_cache
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "(New-Object System.Speech.Synthesis.SpeechSynthesizer)"
        ".GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
    )
    try:
        r = subprocess.run([sh, "-NoProfile", "-Command", script],
                           capture_output=True, timeout=25)
        out = r.stdout.decode("utf-8", "ignore")
        _sapi_cache = [l.strip() for l in out.splitlines() if l.strip()]
    except Exception:
        _sapi_cache = []
    return _sapi_cache


def _sapi(text: str, voice: str, rate: int, out_wav: Path, lang: str) -> None:
    sh = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    if not sh:
        raise NoVoiceError("找不到 PowerShell，无法调用系统语音")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        ps1 = td_path / "tts.ps1"
        txt = td_path / "in.txt"
        ps1.write_text(PS_SCRIPT, encoding="utf-8")
        txt.write_text(text, encoding="utf-8")
        sapi_rate = int(round(rate / 10.0))
        r = subprocess.run(
            [sh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1),
             "-Voice", voice, "-Rate", str(sapi_rate),
             "-TextFile", str(txt), "-OutFile", str(out_wav)],
            capture_output=True, timeout=180,
        )
        if r.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size < 1000:
            err = (r.stderr or b"").decode("utf-8", "ignore")[-400:]
            raise NoVoiceError(f"系统语音合成失败: {err}")