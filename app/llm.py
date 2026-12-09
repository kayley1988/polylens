"""LLM 客户端。默认走 OpenAI 兼容接口（豆包 / Gemini 兼容网关 / DeepSeek 均可）。

返回统一为两段：<summary> 一句话摘要（供下级分支当上下文）与 <script> 标签脚本。
没有配 Key 时进入 mock 模式，用模板产出脚本，保证整条语音链路可验证。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from . import db
from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_TIMEOUT, lang_name

SYS_PROMPT = """你是我的多语种外教。你的任务是把我正在读的原文讲明白，并且让我听到正宗的发音。

输出必须严格是下面两段，不要有任何多余文字：

<summary>一句话概括这段讲了什么，30 字以内，只用中文</summary>
<script>讲解脚本</script>

讲解脚本的硬性规则：
1. 每个片段必须用语言标签包裹，格式 [语言代码]内容[/语言代码]，例如 [zh]…[/zh]、[en]…[/en]。
2. 中文讲解一律用 [zh]，目标语示范一律用目标语代码，绝不在中文标签里塞整句目标语。
3. 单个术语可以在中文讲解中间单独用目标语标签切开。
4. 需要放慢示范时写 [en rate=-30]…[/en]，rate 取 -60 到 60。
5. 讲解顺序固定：中文说这句在讲什么 → 目标语正常语速读原句 → 中文拆一到两个关键词 → 目标语慢速重读 → 一句中文提示（怎么用、注意什么）。
6. 目标语单句不超过 15 个词。
7. 最后追加一段纯目标语复述，正常语速，3 到 5 句，不用中文解释。这一段不加任何前缀说明。
8. 中文讲解合计不超过 200 字。"""

ASK_PROMPT = """你是我的多语种外教。我正在读一段原文，现在对里面的一个说法产生了疑问，请针对这个疑问讲清楚。

输出必须严格是下面两段，不要有任何多余文字：

<summary>一句话概括你的回答，30 字以内，只用中文</summary>
<script>讲解脚本</script>

讲解脚本的硬性规则：
1. 每个片段必须用语言标签包裹，格式 [语言代码]内容[/语言代码]。
2. 中文讲解一律用 [zh]，目标语示范一律用目标语代码。
3. 直接回答疑问，不要重复整段原文。
4. 给一到两个目标语例句，正常语速先读一遍，再用 [xx rate=-30] 慢速读一遍。
5. 中文讲解合计不超过 120 字。
6. 如果这个说法和目标语无关（比如是英文术语），就用 [en] 示范。"""


def _cfg() -> tuple[bool, str]:
    if LLM_API_KEY:
        return True, LLM_API_KEY
    return False, ""


def available() -> bool:
    return bool(LLM_API_KEY)


def chat(messages: list[dict[str, str]], temperature: float = 0.6, max_tokens: int = 1200) -> str:
    ok, key = _cfg()
    if not ok:
        raise RuntimeError("mock")

    url = LLM_BASE_URL.rstrip("/") + "/chat/completions"
    payload = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=LLM_TIMEOUT) as c:
                r = c.post(url, json=payload, headers=headers)
                r.raise_for_status()
                data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            db.add_usage(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))
            return text
        except Exception as e:  # 网络抖动重试
            last_err = e
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"LLM 调用失败: {last_err}")


def split_result(raw: str) -> tuple[str, str]:
    """拆出 summary 与 script，容错处理模型不听话的情况。"""
    raw = (raw or "").strip()
    summary = ""
    script = ""

    m = re.search(r"<summary>(.*?)</summary>", raw, re.S)
    if m:
        summary = m.group(1).strip()
    m2 = re.search(r"<script>(.*?)</script>", raw, re.S)
    if m2:
        script = m2.group(1).strip()

    if not script:
        cleaned = re.sub(r"</?summary>", "", raw)
        cleaned = re.sub(r"</?script>", "", cleaned).strip()
        script = cleaned
    if not summary:
        plain = re.sub(r"\[[^\]]*\]", "", script)
        summary = plain.strip().replace("\n", " ")[:30]

    return summary, script


def explain_paragraph(para_text: str, lang: str, level: str = "初级") -> tuple[str, str]:
    """主讲解：返回 (summary, script)。"""
    if not available():
        return _mock_explain(para_text, lang)

    user = (
        f"目标语种：{lang_name(lang)}（代码 {lang}）\n"
        f"我的水平：{level}\n"
        f"原文：\n{para_text}\n\n"
        f"请按规则输出讲解脚本。目标语用 {lang} 标签。"
    )
    raw = chat([{"role": "system", "content": SYS_PROMPT}, {"role": "user", "content": user}])
    return split_result(raw)


def ask_branch(
    para_text: str,
    lang: str,
    anchor: str,
    question: str,
    parent_summary: str = "",
    siblings: list[str] | None = None,
    level: str = "初级",
) -> tuple[str, str]:
    """分支追问：返回 (summary, script)。上下文只带必要三层。"""
    if not available():
        return _mock_ask(anchor, question, lang)

    sib = "、".join(siblings or []) or "无"
    user = (
        f"目标语种：{lang_name(lang)}（代码 {lang}）\n"
        f"我的水平：{level}\n"
        f"所在段落原文：{para_text[:400]}\n"
        f"上一层的解释摘要：{parent_summary or '无'}\n"
        f"同段已问过的词：{sib}\n\n"
        f"我现在问的是「{anchor}」：{question}"
    )
    raw = chat(
        [{"role": "system", "content": ASK_PROMPT}, {"role": "user", "content": user}],
        temperature=0.5,
        max_tokens=800,
    )
    return split_result(raw)


# ---------------- mock ----------------


def _mock_explain(text: str, lang: str) -> tuple[str, str]:
    snippet = re.sub(r"\s+", " ", text).strip()
    short = snippet[:60]
    code = lang if lang != "zh" else "en"
    script = (
        f"[zh]这段话在说明一件事，先听原文。[/zh]"
        f"[{code} rate=-10]{short}[/{code}]"
        f"[zh]这里的关键是{_guess_term(short)}，它决定了整句的意思。再听一遍慢速。[/zh]"
        f"[{code} rate=-35]{short}[/{code}]"
        f"[zh]记住这个说法，在你的业务场景里会经常碰到。[/zh]"
        f"[{code}]{short}[/{code}]"
    )
    return "这段话在说明一个业务要点，重点是核心术语的用法", script


def _mock_ask(anchor: str, question: str, lang: str) -> tuple[str, str]:
    code = lang if lang != "zh" else "en"
    script = (
        f"[zh]你问的{anchor}，在这里表示一个具体动作。先听示范。[/zh]"
        f"[{code} rate=-15]{anchor}[/{code}]"
        f"[zh]注意结尾的语气，它是这类表达的关键。慢速再听一次。[/zh]"
        f"[{code} rate=-35]{anchor}[/{code}]"
    )
    return f"{anchor} 是这段里的关键说法，表示一个具体动作", script


def _guess_term(text: str) -> str:
    m = re.findall(r"[A-Za-z]{3,}", text)
    if m:
        return m[0]
    return "这个词"