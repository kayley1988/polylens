import time
from pathlib import Path
from app import tts
from app.config import SUPPORTED_LANGS

print("engines:", tts.available_engines())
samples = {
    "zh": "这句中文你可以听一下，讲的是报价还能再谈。",
    "ko": "이 조항은 가격 협상이 가능하다는 뜻입니다.",
    "th": "ข้อนี้หมายความว่าราคายังต่อรองได้",
    "id": "Pasal ini berarti harga masih bisa ditawar.",
    "vi": "Điều này có nghĩa là giá vẫn có thể thương lượng.",
    "ar": "هذا يعني أن السعر قابل للتفاوض.",
}
out = Path("data/tmp")
for lang, text in samples.items():
    t0 = time.time()
    try:
        degraded, engine = tts.synthesize(text, lang, 0, out / f"t_{lang}.wav")
        size = (out / f"t_{lang}.wav").stat().st_size
        print(f"{lang}: engine={engine} degraded={degraded} size={size/1024:.0f}KB {time.time()-t0:.1f}s")
    except Exception as e:
        print(f"{lang}: FAIL {type(e).__name__} {e}")
