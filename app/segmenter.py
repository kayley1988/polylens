"""把 LLM 输出的标签脚本解析成可合成的语音片段。

脚本约定：
    [zh]这句是“谢谢”。[/zh][en rate=-30]Thank you.[/en]

- 方括号内第一个 token 是语种代码，可选 `rate=-30` 控制语速（百分比，负数变慢）
- 标签外裸文本按 default_lang 处理
- 未闭合的标签按「到结尾」处理，不抛错，保证链路不中断
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TAG_RE = re.compile(r"\[([a-zA-Z]{2,3})([^\]]*)\](.*?)\[/\1\]", re.S)
OPEN_RE = re.compile(r"\[([a-zA-Z]{2,3})([^\]]*)\](.*)$", re.S)
RATE_RE = re.compile(r"rate\s*=\s*(-?\d+)")

MAX_CHARS = 220  # 单段太长会拖慢首字出声，超过就按句子再切


@dataclass
class Segment:
    lang: str
    text: str
    rate: int = 0

    def as_dict(self) -> dict:
        return {"lang": self.lang, "text": self.text, "rate": self.rate}


def parse(script: str, default_lang: str = "zh") -> list[Segment]:
    script = (script or "").strip()
    if not script:
        return []

    out: list[Segment] = []
    pos = 0
    for m in TAG_RE.finditer(script):
        if m.start() > pos:
            _push_text(out, default_lang, script[pos:m.start()], 0)
        _push_text(out, m.group(1).lower(), m.group(3), _rate_of(m.group(2)))
        pos = m.end()

    rest = script[pos:]
    if rest:
        m = OPEN_RE.match(rest)
        if m:  # 未闭合标签
            _push_text(out, m.group(1).lower(), m.group(3), _rate_of(m.group(2)))
        else:
            _push_text(out, default_lang, rest, 0)

    return [s for s in out if s.text.strip()]


def _rate_of(attrs: str) -> int:
    m = RATE_RE.search(attrs or "")
    if not m:
        return 0
    return max(-60, min(60, int(m.group(1))))


def _push_text(out: list[Segment], lang: str, text: str, rate: int = 0) -> None:
    """长文本按句子再切，避免单段合成过慢。"""
    text = (text or "").strip()
    if not text:
        return
    if len(text) <= MAX_CHARS:
        out.append(Segment(lang, text, rate))
        return
    buf = ""
    for piece in re.split(r"(?<=[。！？.!?；;])\s*", text):
        if not piece:
            continue
        if buf and len(buf) + len(piece) > MAX_CHARS:
            out.append(Segment(lang, buf.strip(), rate))
            buf = piece
        else:
            buf += piece
    if buf.strip():
        out.append(Segment(lang, buf.strip(), rate))


def strip_tags(script: str, default_lang: str = "zh") -> str:
    """给界面展示用的纯文本版：目标语片段用「」括起来，读起来有层次。"""
    out: list[str] = []
    for seg in parse(script, default_lang):
        t = seg.text.strip()
        if not t:
            continue
        if seg.lang != "zh" and len(t) > 6:
            out.append("「" + t + "」")
        else:
            out.append(t)
    text = "".join(out)
    # 中文夹拉丁字母时补空格，避免“你问的barang，在这里”这种粘连
    text = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z])", " ", text)
    text = re.sub(r"(?<=[A-Za-z])(?=[\u4e00-\u9fff])", " ", text)
    text = re.sub(r"」(?=[\u4e00-\u9fff])", "」 ", text)
    return text