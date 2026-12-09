"""全局配置：路径、LLM 端点、音色映射表。"""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:  # dotenv 可选
    pass

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
AUDIO_DIR = DATA_DIR / "audio"
TMP_DIR = DATA_DIR / "tmp"
WEB_DIR = BASE_DIR / "web"
for _d in (DATA_DIR, AUDIO_DIR, TMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "polylens.db"

# ---------- LLM ----------
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "doubao-seed-1-6-flash-250828")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "90"))

# ---------- 音频 ----------
SAMPLE_RATE = int(os.getenv("SAMPLE_RATE", "24000"))
OPUS_BITRATE = os.getenv("OPUS_BITRATE", "24k")
GAP_MS = int(os.getenv("GAP_MS", "320"))

# ---------- TTS ----------
# auto: 按 kokoro -> piper -> sapi 顺序探测可用引擎
TTS_ENGINE = os.getenv("TTS_ENGINE", "auto").strip().lower()
PIPER_EXE = os.getenv("PIPER_EXE", "").strip()
PIPER_MODEL_DIR = os.getenv("PIPER_MODEL_DIR", "").strip()

# 语种代码 -> 各引擎音色
# edge 覆盖最广（74 语种、322 音色，零成本），是默认主力；
# kokoro 覆盖 8 语种，作为离线兜底；piper 按语言前缀匹配 onnx 文件；sapi 最后兜底
VOICES: dict[str, dict[str, str]] = {
    "edge": {
        "zh": "zh-CN-XiaoxiaoNeural",
        "en": "en-US-AriaNeural",
        "ja": "ja-JP-NanamiNeural",
        "ko": "ko-KR-SunHiNeural",
        "id": "id-ID-GadisNeural",
        "vi": "vi-VN-HoaiMyNeural",
        "th": "th-TH-PremwadeeNeural",
        "ar": "ar-SA-ZariyahNeural",
        "fr": "fr-FR-DeniseNeural",
        "de": "de-DE-KatjaNeural",
        "es": "es-ES-ElviraNeural",
        "pt": "pt-BR-FranciscaNeural",
        "ru": "ru-RU-SvetlanaNeural",
        "tr": "tr-TR-EmelNeural",
        "hi": "hi-IN-SwaraNeural",
        "ms": "ms-MY-YasminNeural",
        "it": "it-IT-ElsaNeural",
        "sw": "sw-KE-ZuriNeural",
    },
    "kokoro": {
        "zh": "zf_xiaoxiao",
        "en": "af_heart",
        "ja": "jf_alpha",
        "fr": "ff_siwis",
        "it": "if_sara",
        "pt": "pf_dora",
        "es": "ef_dora",
        "hi": "hf_alpha",
    },
    "piper": {},  # 运行时按 PIPER_MODEL_DIR 里的文件扫描
    "sapi": {
        "zh": "Microsoft Huihui Desktop",
        "en": "Microsoft Zira Desktop",
    },
}

# 音色缺失时的兜底顺序
FALLBACK_LANG = {"zh": "en", "en": "zh"}

SUPPORTED_LANGS = {
    "zh": "中文", "en": "英语", "ko": "韩语", "ja": "日语", "id": "印尼语",
    "vi": "越南语", "th": "泰语", "ar": "阿拉伯语", "fr": "法语", "de": "德语",
    "es": "西班牙语", "pt": "葡萄牙语", "ru": "俄语", "tr": "土耳其语",
    "hi": "印地语", "sw": "斯瓦希里语", "ms": "马来语", "it": "意大利语",
}


def lang_name(code: str) -> str:
    return SUPPORTED_LANGS.get(code, code)