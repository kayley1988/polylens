"""FastAPI 入口：文档、讲解、分支、收藏、音频。

启动：python -m uvicorn app.main:app --port 8765
"""
from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import audio, db, llm, tts
from .config import WEB_DIR, lang_name
from .segmenter import parse, strip_tags

app = FastAPI(title="PolyLens", version="0.1.0")


# ---------------- 模型 ----------------


class DocIn(BaseModel):
    title: str = "未命名材料"
    text: str
    lang: str = "en"


class ExplainIn(BaseModel):
    para_id: str
    level: str = "初级"


class AskIn(BaseModel):
    parent_id: str
    anchor: str
    question: str = "这是什么意思？"
    level: str = "初级"


class FavIn(BaseModel):
    node_id: str
    tags: str = ""


# ---------------- 工具 ----------------


CJK = re.compile(r"[\u4e00-\u9fff]")


def guess_lang(text: str, default: str = "en") -> str:
    if not text.strip():
        return default
    cjk = len(CJK.findall(text))
    return "zh" if cjk / max(1, len(text)) > 0.25 else default


def split_paras(text: str) -> list[str]:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) <= 1:
        long = blocks[0] if blocks else ""
        # 没有空行分隔时按句号成组，约 200 字一段
        chunks, buf = [], ""
        for s in re.split(r"(?<=[。！？.!?])\s+", long):
            if buf and len(buf) + len(s) > 220:
                chunks.append(buf.strip())
                buf = s
            else:
                buf += (" " if buf else "") + s
        if buf.strip():
            chunks.append(buf.strip())
        blocks = chunks or [text]
    return blocks


def node_dict(n: dict) -> dict:
    return {
        "id": n["id"],
        "parent_id": n["parent_id"],
        "para_id": n["para_id"],
        "anchor": n["anchor"],
        "lang": n["lang"],
        "question": n["question"],
        "answer": n["answer"],
        "summary": n["summary"],
        "audio_id": n["audio_id"],
        "depth": n["depth"],
    }


def make_node(
    para_id: str,
    parent_id: str | None,
    anchor: str,
    lang: str,
    question: str,
    summary: str,
    script: str,
    depth: int,
) -> dict:
    segs = parse(script, default_lang="zh")
    built = audio.build(segs)
    nid = uuid.uuid4().hex[:12]
    db.ex(
        "INSERT INTO nodes(id,parent_id,para_id,anchor,lang,question,answer,summary,audio_id,depth,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (nid, parent_id, para_id, anchor, lang, question, strip_tags(script),
         summary, built["audio_id"], depth, time.time()),
    )
    return {
        "id": nid,
        "parent_id": parent_id,
        "para_id": para_id,
        "anchor": anchor,
        "lang": lang,
        "question": question,
        "answer": strip_tags(script),
        "summary": summary,
        "audio_id": built["audio_id"],
        "depth": depth,
        "duration": built["duration"],
        "segments": [s.as_dict() for s in segs],
        "cached": built.get("cached", False),
        "degraded": built.get("degraded", []),
    }


# ---------------- 页面 ----------------


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    f = WEB_DIR / "index.html"
    if not f.exists():
        raise HTTPException(500, "前端文件缺失")
    return HTMLResponse(f.read_text(encoding="utf-8"))


app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


# ---------------- 状态 ----------------


@app.get("/api/status")
def status() -> dict:
    st = tts.status()
    st["llm"] = "real" if llm.available() else "mock"
    st["audio"] = audio.storage_stats()
    st["usage"] = db.q("SELECT * FROM usage ORDER BY day DESC LIMIT 1")
    return st


# ---------------- 文档 ----------------


@app.post("/api/docs")
def create_doc(body: DocIn) -> dict:
    if not body.text.strip():
        raise HTTPException(400, "内容为空")
    did = uuid.uuid4().hex[:12]
    db.ex("INSERT INTO docs(id,title,source_type,lang,created_at) VALUES(?,?,?,?,?)",
          (did, body.title.strip() or "未命名材料", "text", body.lang, time.time()))
    for i, para in enumerate(split_paras(body.text)):
        db.ex("INSERT INTO paras(id,doc_id,idx,lang,text,skip) VALUES(?,?,?,?,?,?)",
              (uuid.uuid4().hex[:12], did, i, guess_lang(para, body.lang), para, 0))
    return {"id": did, "paras": count_paras(did)}


def count_paras(doc_id: str) -> int:
    r = db.q1("SELECT COUNT(*) n FROM paras WHERE doc_id=?", (doc_id,))
    return int(r["n"]) if r else 0


@app.get("/api/docs")
def list_docs() -> list[dict]:
    rows = db.q("SELECT * FROM docs ORDER BY created_at DESC")
    for r in rows:
        r["paras"] = count_paras(r["id"])
        n = db.q1(
            "SELECT COUNT(*) c FROM nodes WHERE para_id IN (SELECT id FROM paras WHERE doc_id=?)",
            (r["id"],),
        )
        r["nodes"] = int(n["c"]) if n else 0
    return rows


@app.get("/api/docs/{doc_id}")
def get_doc(doc_id: str) -> dict:
    d = db.q1("SELECT * FROM docs WHERE id=?", (doc_id,))
    if not d:
        raise HTTPException(404, "材料不存在")
    d["paragraphs"] = db.q("SELECT * FROM paras WHERE doc_id=? ORDER BY idx", (doc_id,))
    return d


@app.delete("/api/docs/{doc_id}")
def del_doc(doc_id: str) -> dict:
    db.ex("DELETE FROM nodes WHERE para_id IN (SELECT id FROM paras WHERE doc_id=?)", (doc_id,))
    db.ex("DELETE FROM paras WHERE doc_id=?", (doc_id,))
    db.ex("DELETE FROM docs WHERE id=?", (doc_id,))
    return {"ok": True}


# ---------------- 讲解与分支 ----------------


@app.post("/api/explain")
def explain(body: ExplainIn) -> dict:
    p = db.q1("SELECT * FROM paras WHERE id=?", (body.para_id,))
    if not p:
        raise HTTPException(404, "段落不存在")

    # 同一段落已有主讲解则直接复用，不重复花 token
    root = db.q1("SELECT * FROM nodes WHERE para_id=? AND parent_id IS NULL ORDER BY created_at LIMIT 1",
                 (body.para_id,))
    if root:
        return {**node_dict(root), "cached": True, "segments": _segments_of(root)}

    lang = p["lang"] or "en"
    summary, script = llm.explain_paragraph(p["text"], lang, body.level)
    return make_node(p["id"], None, "", lang, "讲解本段", summary, script, 0)


def _segments_of(node: dict) -> list[dict]:
    from .segmenter import parse as _parse

    return [s.as_dict() for s in _parse(node["answer"] or "", "zh")]


@app.get("/api/paras/{para_id}/nodes")
def para_nodes(para_id: str) -> list[dict]:
    rows = db.q("SELECT * FROM nodes WHERE para_id=? ORDER BY created_at", (para_id,))
    return [node_dict(r) for r in rows]


@app.post("/api/ask")
def ask(body: AskIn) -> dict:
    parent = db.q1("SELECT * FROM nodes WHERE id=?", (body.parent_id,))
    if not parent:
        raise HTTPException(404, "上级节点不存在")
    para = db.q1("SELECT * FROM paras WHERE id=?", (parent["para_id"],))
    if not para:
        raise HTTPException(404, "段落不存在")

    anchor = body.anchor.strip()
    # 锚点去重：同一段落同一问法，直接复用
    dup = db.q1(
        "SELECT * FROM nodes WHERE para_id=? AND anchor=? AND question=? AND id<>?",
        (parent["para_id"], anchor, body.question, parent["id"]),
    )
    if dup:
        return {**node_dict(dup), "cached": True, "segments": _segments_of(dup)}

    siblings = [r["anchor"] for r in db.q(
        "SELECT DISTINCT anchor FROM nodes WHERE para_id=? AND anchor<>'' AND anchor IS NOT NULL",
        (parent["para_id"],),
    )]
    lang = parent["lang"] or "en"
    summary, script = llm.ask_branch(
        para_text=para["text"], lang=lang, anchor=anchor, question=body.question,
        parent_summary=parent["summary"] or "", siblings=siblings, level=body.level,
    )
    return make_node(parent["para_id"], parent["id"], anchor, lang,
                     body.question, summary, script, int(parent["depth"]) + 1)


# ---------------- 收藏 / 知识库 ----------------


def _clip(text: str, limit: int = 26) -> str:
    """按词边界截断，避免把单词切成两半。"""
    t = (text or "").strip().replace("\n", " ")
    if len(t) <= limit:
        return t
    cut = t[:limit]
    sp = cut.rfind(" ")
    if sp >= limit // 2:
        cut = cut[:sp]
    return cut.rstrip(",.;:，。；：") + "…"


@app.post("/api/fav")
def add_fav(body: FavIn) -> dict:
    n = db.q1("SELECT * FROM nodes WHERE id=?", (body.node_id,))
    if not n:
        raise HTTPException(404, "节点不存在")
    exists = db.q1("SELECT id FROM favs WHERE node_id=?", (body.node_id,))
    if exists:
        return {"ok": True, "id": exists["id"], "dup": True}

    para = db.q1("SELECT * FROM paras WHERE id=?", (n["para_id"],))
    fid = uuid.uuid4().hex[:12]
    db.ex(
        "INSERT INTO favs(id,node_id,doc_id,term,lang,quote,explain,tags,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (
            fid, n["id"], para["doc_id"] if para else None,
            ((n["anchor"] or "").strip() or _clip(para["text"] if para else "", 26)),
            n["lang"], (para["text"][:180] if para else ""),
            n["answer"], body.tags, time.time(),
        ),
    )
    return {"ok": True, "id": fid}


@app.get("/api/favs")
def list_favs(lang: str = "") -> list[dict]:
    if lang:
        return db.q("SELECT * FROM favs WHERE lang=? ORDER BY created_at DESC", (lang,))
    return db.q("SELECT * FROM favs ORDER BY created_at DESC")


@app.delete("/api/favs/{fav_id}")
def del_fav(fav_id: str) -> dict:
    db.ex("DELETE FROM favs WHERE id=?", (fav_id,))
    return {"ok": True}


@app.get("/api/favs/check/{node_id}")
def fav_check(node_id: str) -> dict:
    return {"fav": bool(db.q1("SELECT id FROM favs WHERE node_id=?", (node_id,)))}


# ---------------- 音频 ----------------


@app.get("/api/audio/{audio_id}")
def get_audio(audio_id: str) -> FileResponse:
    p = audio.path_of(audio_id)
    if not p:
        raise HTTPException(404, "音频不存在")
    return FileResponse(str(p), media_type="audio/ogg")


@app.on_event("startup")
def _startup() -> None:
    db.init_db()