/* 多语镜 PolyLens 前端 */

const LANGS = {
  en: '英语', id: '印尼语', vi: '越南语', th: '泰语', ko: '韩语', ja: '日语',
  ar: '阿拉伯语', fr: '法语', de: '德语', es: '西班牙语', pt: '葡萄牙语',
  ru: '俄语', tr: '土耳其语', hi: '印地语', sw: '斯瓦希里语', ms: '马来语',
  it: '意大利语', zh: '中文'
};

const $ = (s) => document.querySelector(s);
const el = (tag, cls, html) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (html != null) n.innerHTML = html;
  return n;
};

const state = {
  doc: null,
  path: [],        // 当前分支路径（节点数组）
  paraIdByUnit: null,
  audioId: null,
  kbFilter: ''
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(t.slice(0, 200) || res.statusText);
  }
  return res.json();
}

function toast(msg) {
  let t = $('.toast');
  if (!t) { t = el('div', 'toast'); document.body.appendChild(t); }
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove('on'), 2200);
}

/* ---------------- 视图切换 ---------------- */

document.querySelectorAll('.nav-item').forEach(btn => {
  btn.onclick = () => switchView(btn.dataset.view);
});

function switchView(name) {
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  if (name === 'kb') loadFavs();
  if (name === 'shelf') loadDocs();
}

/* ---------------- 状态 ---------------- */

async function loadStatus() {
  try {
    const s = await api('/api/status');
    const engines = s.engines.length ? s.engines.join(' · ') : '无可用引擎';
    const llm = s.llm === 'real' ? '已接模型' : '演示模式';
    $('#status-text').textContent = `${llm} · ${engines}`;
    $('#status').classList.toggle('bad', !s.engines.length);
  } catch (e) {
    $('#status-text').textContent = '服务未连接';
    $('#status').classList.add('bad');
  }
}

/* ---------------- 书架 ---------------- */

async function loadDocs() {
  const grid = $('#doc-grid');
  const empty = $('#doc-empty');
  try {
    const docs = await api('/api/docs');
    grid.innerHTML = '';
    empty.hidden = docs.length > 0;
    docs.forEach(d => {
      const card = el('div', 'doc-card');
      card.innerHTML = `
        <h3>${escapeHtml(d.title)}</h3>
        <div class="doc-meta">
          <span>${LANGS[d.lang] || d.lang}</span>
          <i class="sep"></i>
          <span>${d.paras} 段</span>
          <i class="sep"></i>
          <span>问过 ${d.nodes} 处</span>
        </div>`;
      const del = el('button', 'doc-del', '✕');
      del.onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm('删除这份材料？')) return;
        await api('/api/docs/' + d.id, { method: 'DELETE' });
        loadDocs();
      };
      card.appendChild(del);
      card.onclick = () => openDoc(d.id);
      grid.appendChild(card);
    });
  } catch (e) {
    toast('书架加载失败');
  }
}

$('#btn-new').onclick = () => { $('#newform').hidden = false; $('#nf-title').focus(); };
$('#btn-cancel').onclick = () => { $('#newform').hidden = true; };

const sel = $('#nf-lang');
Object.entries(LANGS).filter(([k]) => k !== 'zh').forEach(([k, v]) => {
  const o = el('option', null, v);
  o.value = k;
  sel.appendChild(o);
});
sel.value = 'id';

$('#btn-save').onclick = async () => {
  const title = $('#nf-title').value.trim();
  const text = $('#nf-text').value.trim();
  if (!text) return toast('正文不能为空');
  $('#btn-save').textContent = '处理中…';
  try {
    const r = await api('/api/docs', {
      method: 'POST',
      body: JSON.stringify({ title: title || '未命名材料', text, lang: sel.value })
    });
    $('#nf-title').value = '';
    $('#nf-text').value = '';
    $('#newform').hidden = true;
    toast(`已拆成 ${r.paras} 段`);
    loadDocs();
    openDoc(r.id);
  } catch (e) {
    toast('保存失败：' + e.message);
  } finally {
    $('#btn-save').textContent = '放进书架';
  }
};

/* ---------------- 阅读 ---------------- */

$('#btn-back').onclick = () => { switchView('shelf'); };

const UNIT_RE = /[^\s，。！？；：、,.!?;:"“”‘’()（）]+[\s，。！？；：、,.!?;:"“”‘’()（）]*/g;

function splitUnits(text) {
  const out = (text.match(UNIT_RE) || [text]);
  return out.filter(s => s.trim());
}

function cleanAnchor(s) {
  return s.replace(/[\s，。！？；：、,.!?;:"“”‘’()（）]+$/, '').trim();
}

async function openDoc(id) {
  try {
    const d = await api('/api/docs/' + id);
    state.doc = d;
    $('#read-title').textContent = d.title;
    $('#read-meta').textContent = `${LANGS[d.lang] || d.lang} · ${d.paragraphs.length} 段`;

    const reader = $('#reader');
    reader.innerHTML = '';

    d.paragraphs.forEach(p => {
      const wrap = el('div', 'para');
      wrap.dataset.para = p.id;
      const txt = el('div', 'para-text');
      if (p.lang === 'zh') {
        txt.textContent = p.text;
      } else {
        splitUnits(p.text).forEach(u => {
          const s = el('span', 'u');
          s.textContent = u;
          s.dataset.anchor = cleanAnchor(u);
          s.onclick = (ev) => { ev.stopPropagation(); askUnit(p, s.dataset.anchor, s); };
          txt.appendChild(s);
        });
      }
      wrap.appendChild(txt);

      const tools = el('div', 'para-tools');
      const bMain = el('button', 'mini solid', '讲解本段');
      bMain.onclick = () => explainPara(p);
      tools.appendChild(bMain);
      wrap.appendChild(tools);

      reader.appendChild(wrap);
    });

    switchView('read');
    $('.main').scrollTop = 0;
    markAsked();
  } catch (e) {
    toast('打开失败');
  }
}

async function markAsked() {
  if (!state.doc) return;
  for (const p of state.doc.paragraphs) {
    try {
      const nodes = await api(`/api/paras/${p.id}/nodes`);
      if (!nodes.length) continue;
      const wrap = document.querySelector(`.para[data-para="${p.id}"]`);
      if (!wrap) continue;
      wrap.classList.add('asked');
      const terms = nodes.filter(n => n.anchor).map(n => n.anchor);
      if (terms.length) {
        const tagBox = el('div', 'tags');
        [...new Set(terms)].slice(0, 6).forEach(t => {
          const tag = el('span', 'tag', escapeHtml(t));
          tag.style.cursor = 'pointer';
          tag.onclick = () => {
            const node = nodes.find(n => n.anchor === t);
            if (node) openNode(node, []);
          };
          tagBox.appendChild(tag);
        });
        wrap.appendChild(tagBox);
      }
    } catch (_) { }
  }
}

/* ---------------- 抽屉 ---------------- */

function openDrawer() {
  $('#drawer').classList.add('open');
  $('#drawer').setAttribute('aria-hidden', 'false');
  $('#scrim').classList.add('on');
}

function closeDrawer() {
  $('#drawer').classList.remove('open');
  $('#drawer').setAttribute('aria-hidden', 'true');
  $('#scrim').classList.remove('on');
  stopAudio();
  document.querySelectorAll('.u.on').forEach(n => n.classList.remove('on'));
}

$('#drawer-close').onclick = closeDrawer;
$('#scrim').onclick = closeDrawer;

async function explainPara(p) {
  openDrawer();
  $('#anchor-term').textContent = '本段讲解';
  $('#anchor-lang').textContent = LANGS[p.lang] || p.lang;
  $('#crumbs').innerHTML = '';
  $('#answer').innerHTML = '<div class="skeleton"></div><div class="skeleton" style="width:70%"></div>';
  $('#children').innerHTML = '';
  $('#fav-btn').disabled = true;
  try {
    const node = await api('/api/explain', {
      method: 'POST',
      body: JSON.stringify({ para_id: p.id })
    });
    showNode(node, []);
  } catch (e) {
    $('#answer').textContent = '讲解失败：' + e.message;
  }
}

async function askUnit(p, anchor, spanEl) {
  if (!anchor) return;
  openDrawer();
  $('#anchor-term').textContent = anchor;
  $('#anchor-lang').textContent = LANGS[p.lang] || p.lang;
  $('#crumbs').innerHTML = '';
  $('#answer').innerHTML = '<div class="skeleton"></div><div class="skeleton" style="width:76%"></div><div class="skeleton" style="width:40%"></div>';
  $('#children').innerHTML = '';
  if (spanEl) spanEl.classList.add('on');
  try {
    const root = await api('/api/explain', {
      method: 'POST',
      body: JSON.stringify({ para_id: p.id })
    });
    const clean = anchor.replace(/\s+/g, '');
    if (clean && root.answer && clean.length > 2 && !root.answer.includes(clean)) {
      const node = await api('/api/ask', {
        method: 'POST',
        body: JSON.stringify({ parent_id: root.id, anchor, question: '这个说法是什么意思？' })
      });
      showNode(node, [root]);
    } else {
      showNode(root, []);
    }
  } catch (e) {
    $('#answer').textContent = '解释失败：' + e.message;
  }
}

function showNode(node, ancestors) {
  state.path = [...(ancestors || []), node];
  const nodePath = state.path;

  $('#anchor-term').textContent = node.anchor || '本段讲解';
  $('#anchor-lang').textContent = LANGS[node.lang] || node.lang || '';
  renderCrumbs(nodePath);

  $('#answer').innerHTML = renderAnswer(node.answer || '');

  // 音频
  state.audioId = node.audio_id || null;
  if (state.audioId) {
    const player = $('#player');
    player.src = '/api/audio/' + state.audioId;
    player.currentTime = 0;
    player.play().then(() => setPlaying(true)).catch(() => setPlaying(false));
  } else {
    setPlaying(false);
  }

  // 收藏状态
  const favBtn = $('#fav-btn');
  favBtn.disabled = false;
  favBtn.classList.remove('on');
  favBtn.textContent = '☆ 收藏到知识库';
  if (node.id) {
    api('/api/favs/check/' + node.id).then(r => {
      if (r.fav) { favBtn.classList.add('on'); favBtn.textContent = '★ 已在知识库'; }
    }).catch(() => { });
  }

  // 子节点
  loadChildren(node);
  markAsked();
}

function renderAnswer(text) {
  if (!text) return '';
  // 把目标语句子稍微高亮一下，用简单规则：含拉丁字母或非中文的短句
  return text.split(/\n+/).map(p => {
    return `<p>${escapeHtml(p)}</p>`;
  }).join('');
}

function renderCrumbs(path) {
  const box = $('#crumbs');
  box.innerHTML = '';
  path.forEach((n, i) => {
    if (i) box.appendChild(el('span', 'crumb-sep', '›'));
    const b = el('button', 'crumb' + (i === path.length - 1 ? ' cur' : ''),
      escapeHtml(n.anchor || (i === 0 ? '本段讲解' : '解释')));
    b.onclick = () => {
      // 回到祖先：重建路径
      const sliced = path.slice(0, i + 1);
      showNode(sliced[sliced.length - 1], sliced.slice(0, -1));
    };
    box.appendChild(b);
  });
}

async function loadChildren(node) {
  const box = $('#children');
  box.innerHTML = '';
  if (!node.para_id) return;
  try {
    const all = await api(`/api/paras/${node.para_id}/nodes`);
    const kids = all.filter(n => n.parent_id === node.id);
    if (!kids.length) return;
    box.appendChild(el('h4', null, '从这里展开的追问'));
    kids.forEach(k => {
      const b = el('button', 'child',
        `${escapeHtml(k.anchor || k.question || '')} <span>· ${escapeHtml((k.summary || '').slice(0, 24))}</span>`);
      b.onclick = async () => {
        const full = await api(`/api/paras/${node.para_id}/nodes`);
        const hit = full.find(x => x.id === k.id) || k;
        showNode(hit, [...state.path].slice(0, state.path.length));
      };
      box.appendChild(b);
    });
  } catch (_) { }
}

/* ---------------- 播放器 ---------------- */

const player = $('#player');
const barFill = $('#bar-fill');
const timeLabel = $('#time-label');

function setPlaying(on) {
  const btn = $('#play-btn');
  btn.textContent = on ? '❚❚' : '▶';
  btn.classList.toggle('playing', on);
}

$('#play-btn').onclick = () => {
  if (!player.src) return;
  if (player.paused) player.play(); else player.pause();
};

player.onplay = () => setPlaying(true);
player.onpause = () => setPlaying(false);
player.onended = () => { setPlaying(false); barFill.style.width = '0'; };
player.ontimeupdate = () => {
  const d = player.duration || 0;
  if (d) barFill.style.width = (player.currentTime / d * 100) + '%';
  timeLabel.textContent = fmt(player.currentTime) + ' / ' + fmt(d);
};

function stopAudio() {
  try { player.pause(); player.removeAttribute('src'); player.load(); } catch (_) { }
  setPlaying(false);
  barFill.style.width = '0';
  timeLabel.textContent = '0:00';
}

function fmt(s) {
  if (!s || isNaN(s)) return '0:00';
  const m = Math.floor(s / 60);
  return m + ':' + String(Math.floor(s % 60)).padStart(2, '0');
}

/* ---------------- 追问 ---------------- */

$('#ask-send').onclick = sendAsk;
$('#ask-input').addEventListener('keydown', e => { if (e.key === 'Enter') sendAsk(); });

async function sendAsk() {
  const q = $('#ask-input').value.trim();
  const cur = state.path[state.path.length - 1];
  if (!q || !cur) return;
  if (!cur.id) return toast('先点「讲解本段」建立上下文');

  $('#ask-input').value = '';
  const box = $('#children');
  const loading = el('div', 'skeleton');
  box.appendChild(loading);
  try {
    const node = await api('/api/ask', {
      method: 'POST',
      body: JSON.stringify({
        parent_id: cur.id,
        anchor: cur.anchor || '',
        question: q
      })
    });
    showNode(node, state.path);
    $('#ask-input').value = '';
  } catch (e) {
    toast('追问失败：' + e.message);
  }
}

/* ---------------- 收藏 ---------------- */

$('#fav-btn').onclick = async () => {
  const cur = state.path[state.path.length - 1];
  if (!cur || !cur.id) return;
  try {
    await api('/api/fav', { method: 'POST', body: JSON.stringify({ node_id: cur.id }) });
    $('#fav-btn').classList.add('on');
    $('#fav-btn').textContent = '★ 已在知识库';
    toast('已收藏');
  } catch (e) {
    toast('收藏失败');
  }
};

/* ---------------- 知识库 ---------------- */

async function loadFavs() {
  const grid = $('#kb-grid');
  const empty = $('#kb-empty');
  const filters = $('#kb-filters');
  try {
    const favs = await api('/api/favs' + (state.kbFilter ? '?lang=' + state.kbFilter : ''));
    const all = await api('/api/favs');

    // 筛选条
    const langs = [...new Set(all.map(f => f.lang))];
    filters.innerHTML = '';
    const mk = (label, val) => {
      const c = el('button', 'chip' + (state.kbFilter === val ? ' on' : ''), label);
      c.onclick = () => { state.kbFilter = val; loadFavs(); };
      return c;
    };
    filters.appendChild(mk('全部', ''));
    langs.forEach(l => filters.appendChild(mk(LANGS[l] || l, l)));

    grid.innerHTML = '';
    empty.hidden = favs.length > 0;
    if (!favs.length) return;

    favs.forEach(f => {
      const card = el('div', 'kb-card');
      card.innerHTML = `
        <div class="kb-term">${escapeHtml(f.term || '未命名')}</div>
        <div class="kb-quote">${escapeHtml(f.quote || '')}</div>
        <div class="kb-explain">${escapeHtml(f.explain || '')}</div>
        <div class="kb-foot">
          <button class="mini" data-act="play">▶ 听</button>
          <button class="mini" data-act="del">移除</button>
          <span class="pill">${LANGS[f.lang] || f.lang || ''}</span>
        </div>`;
      card.querySelector('[data-act="play"]').onclick = async () => {
        try {
          const nodes = await api(`/api/paras/${f.node_id}/nodes`).catch(() => null);
          const node = await findNode(f.node_id);
          if (!node || !node.audio_id) return toast('音频已失效');
          player.src = '/api/audio/' + node.audio_id;
          player.play();
          toast('播放中');
        } catch (e) { toast('播放失败'); }
      };
      card.querySelector('[data-act="del"]').onclick = async () => {
        await api('/api/favs/' + f.id, { method: 'DELETE' });
        loadFavs();
        toast('已移除');
      };
      grid.appendChild(card);
    });
  } catch (e) {
    toast('知识库加载失败');
  }
}

async function findNode(nodeId) {
  try {
    const docs = await api('/api/docs');
    for (const d of docs) {
      const doc = await api('/api/docs/' + d.id);
      for (const p of doc.paragraphs) {
        const nodes = await api(`/api/paras/${p.id}/nodes`);
        const hit = nodes.find(n => n.id === nodeId);
        if (hit) return hit;
      }
    }
  } catch (_) { }
  return null;
}

/* ---------------- 工具 ---------------- */

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/* ---------------- 启动 ---------------- */

loadStatus();
loadDocs();