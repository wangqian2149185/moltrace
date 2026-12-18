'use strict';
/* 页面不含任何写死的分子数据：查询走 /api/resolve，内容全部来自切片 JSON */

const CLASS_KEY = {metabolism:'met', transport:'met', pharmacodynamics:'pd', toxicology:'tox', other:'other'};
const CLS = {
  met:{c:'var(--met)',bg:'var(--met-bg)',zh:'代谢通路'},
  pd:{c:'var(--pd)',bg:'var(--pd-bg)',zh:'药效学通路'},
  tox:{c:'var(--tox)',bg:'var(--tox-bg)',zh:'毒理通路'},
  other:{c:'var(--ink-3)',bg:'var(--off-bg)',zh:'未分类通路'},
};
const CLASS_ZH = {metabolism:'代谢通路', toxicology:'毒理通路', transport:'转运'};
const KIND_ZH = {conversion:'转化', transport:'转运'};
const ROLE_ZH = {substrate:'底物', product:'产物', enzyme:'酶', transporter:'转运体'};
const TIER_ZH = {A:'A 数据库策展', B:'B 确定性遍历', C:'C 人工整理 / 仅文献', D:'D 无数据'};
const BASIS_ZH = {
  direct:'直接证据', by_similarity:'UniProt 依据同源蛋白注释',
  curator_inference:'UniProt 策展人推断', unspecified:'UniProt 未标明依据',
};
const GAP_ZH = {
  no_target_in_source:'来源记录没有指明靶点', no_action_type:'来源记录没有作用类型',
  target_not_human:'靶点不属于人类', target_not_protein:'靶点不是蛋白',
  target_without_members:'来源库未列出靶点的组成蛋白',
  member_not_in_uniprot:'成员不在 UniProt 人类审阅条目中',
  member_is_homologue:'来源库以同源蛋白代替，按规则不采用',
};
const REF_ZH = {pmid:'PubMed', pmcid:'PMC', doi:'DOI', patent:'专利', regulatory:'监管文件', db_record:'数据库记录'};
const OUTLINE = 'human_male_outline';

let ORGANS = null, TOPS = [], SNAPSHOT = '', slice = null, query = null, layout = null, request = 0;
let state = {organ:null, show:{met:true,pd:true,tox:true}, tier:{A:true,B:true,C:true}, pinned:null};

const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => '&#'+c.charCodeAt(0)+';');
const link = (url, text) => /^https?:\/\//.test(url||'')
  ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>` : esc(text);
const cut = (s, n) => s.length > n ? s.slice(0, n-1)+'…' : s;
const tierTag = t => `<span class="tier ${esc(t)}">${esc(TIER_ZH[t])}</span>`;
const organKey = ub => ub.replace(':','_');
const organZh = ub => ORGANS[organKey(ub)]?.label || ub;
const nodeOf = id => slice.nodes.find(n => n.id === id);

/* ---------------- 载入 ---------------- */
async function getJson(url){
  if(window.STATIC_DATA) return staticJson(url);
  const r = await fetch(url);
  if(!r.ok) throw new Error(`${r.status}`);
  return r.json();
}
/* 静态版：数据打包在页面里，没有服务也没有数据库。范围之外如实说明，不假装查不到 */
function staticJson(url){
  const S = window.STATIC_DATA;
  if(url.endsWith('assets/organs.json')) return S.organs;
  if(url.endsWith('assets/pathways.json')) return S.tops || [];
  if(url.startsWith('/api/meta')) return S.meta;
  if(url.startsWith('/api/resolve')){
    const q = decodeURIComponent((url.split('q=')[1] || '')).trim().toLowerCase();
    return S.resolve[q] || {resolution:{query:q, status:'failed', failure:'not_in_snapshot',
      message:`这是离线版，只打包了 ${S.listed.length} 个分子：${S.listed.join('、')}`,
      hint:'完整版可以查这份快照里的全部分子，需要连本地服务'}, has_slice:false, gaps:[]};
  }
  const key = (url.match(/([A-Z]{14}-[A-Z]{10}-[A-Z])\.json$/) || [])[1];
  if(key && S.slices[key]) return S.slices[key];
  throw new Error('404');
}
async function lookup(q){
  const mine = ++request;
  slice = null; layout = null; state.organ = null; state.pinned = null;
  query = null;
  message('查询中…', '');
  let res;
  try { res = await getJson('/api/resolve?q='+encodeURIComponent(q)); }
  catch(e){ if(mine===request) message('查询服务不可用', '无法完成分子解析，这不代表没有数据。请确认本地服务与数据库正在运行，然后重试。'); return; }
  if(mine !== request) return;
  query = res;
  const r = res.resolution;
  if(r.status === 'failed'){
    message('无数据 · 分子解析失败', `<p>${esc(r.message)}</p>${r.hint?`<p class="tip">${esc(r.hint)}</p>`:''}`);
  } else if(r.status === 'ambiguous'){
    message('请选择分子', `<p>${esc(r.message)}</p>` + r.candidates.map(c =>
      `<button class="cand" data-key="${esc(c.compound.inchikey)}"><b>${esc(c.compound.name_en || c.compound.source_record_id)}</b>
       <span>${esc(c.compound.source_record_id)} · ${esc(c.compound.inchikey)}</span><span>${c.basis.map(esc).join('；')}</span></button>`).join('')
      + (r.candidates_truncated ? '<p>候选过多，只列出前一部分，请输入更确切的名称或 CAS 号。</p>' : ''));
    document.querySelectorAll('.cand').forEach(b => b.onclick = () => lookup(b.dataset.key));
  } else if(r.needs_confirmation){
    message('请确认分子', `<p><b>${esc(r.compound.name_en || '（来源库未给出名称）')}</b> · ${esc(r.compound.source_record_id)} · ${esc(r.compound.inchikey)}<br>依据：${r.basis.map(esc).join('；')}</p>
      ${r.notes.map(n=>`<p>${esc(n)}</p>`).join('')}<button class="cand" id="confirm"><b>是这个分子，继续</b></button>`);
    $('confirm').onclick = () => chooseComponent(mine);
  } else await chooseComponent(mine);
}
/* 一条记录含多个不同结构时，由用户点选，不替用户判断主次，也不合并数据 */
async function chooseComponent(mine){
  const r = query.resolution;
  if(!r.components.length) return show(mine);
  message('该记录含多个组分', `<p><b>${esc(r.compound.name_en || r.compound.source_record_id)}</b>（${esc(r.compound.source_record_id)}）在来源库中由以下结构组成，数据分别记录，请选择要查看的组分：</p>`
    + r.components.map(c => c.compound
      ? `<button class="cand" data-key="${esc(c.inchikey)}"><b>${esc(c.compound.name_en || c.compound.source_record_id)}</b><span>${esc(c.compound.source_record_id)} · ${esc(c.inchikey)}</span></button>`
      : `<div class="nodata"><b>本快照未收录该组分</b><br>${esc(c.inchikey)}</div>`).join('')
    + '<button class="cand" id="whole"><b>查看这条记录本身</b><span>只含来源库直接记在该记录上的数据</span></button>');
  document.querySelectorAll('.cand[data-key]').forEach(b => b.onclick = () => lookup(b.dataset.key));
  $('whole').onclick = () => show(mine);
}
async function show(mine){
  const r = query.resolution;
  if(!query.has_slice){
    const name = `${esc(r.compound.name_en || '（来源库未给出名称）')}</b>（${esc(r.compound.source_record_id)}，依据：${r.basis.map(esc).join('；')}）<b>`;
    message('无数据 · 没有可作图的靶点', (query.gaps.length
      ? `<p>已识别为 <b>${name}</b>。ChEMBL 有作用机制记录，但无法画成“分子 → 人类蛋白”的关系：</p>` + query.gaps.map(gapHtml).join('')
      : `<p>已识别为 <b>${name}</b>，但 ChEMBL 中没有它的作用机制记录。</p>`)
      + '<p>药效学与代谢的来源已接入，但没有这个分子可作图的记录；毒理通路的数据源尚未接入。</p>');
    return;
  }
  let s;
  try { s = await getJson(`/data/slices/${encodeURIComponent(SNAPSHOT)}/${encodeURIComponent(r.data_inchikey)}.json`); }
  catch(e){ if(mine===request) message('切片载入失败', '该分子有数据，但文件未能载入。这不代表没有数据，请重试。'); return; }
  if(mine !== request) return;
  slice = s; layout = arrange();
  renderAll(); showMolecule();
}
function message(title, html){
  $('canvas').innerHTML = `<div class="msg"><h2>${esc(title)}</h2>${html}</div>`;
  $('detail').innerHTML = '<div class="empty">—</div>';
  renderAnat(); renderFilters();
}
function gapHtml(g){
  const about = [g.description, g.target_name && `靶点：${g.target_name}`, g.target_type, g.target_organism, g.member && `成员：${g.member}`];
  return `<div class="nodata"><b>${esc(GAP_ZH[g.reason] || g.reason)}</b><br>${about.filter(Boolean).map(esc).join(' · ')}
    <div class="src">ChEMBL 机制记录 ${esc(g.source_record_id)}</div></div>`;
}

/* ---------------- L1 ---------------- */
function organClass(key){
  if(!slice || !state.tier.C) return null;   // 器官数据均为 C 级
  const o = slice.organs.find(x => organKey(x.ub) === key);
  return o ? o.cls.find(c => state.show[c]) || null : null;
}
function renderAnat(){
  const keys = Object.keys(ORGANS).filter(k => k !== OUTLINE);
  let p = `<svg viewBox="0 0 106.00675 195.36273" role="img" aria-label="人体器官定位图"><path class="outline" d="${ORGANS[OUTLINE].p[0].d}"/>`;
  keys.forEach(k => {
    const c = organClass(k), cls = ['organ', c?'on-'+c:'off', state.organ===k?'sel':''].join(' ');
    ORGANS[k].p.forEach(pp => { p += `<path class="${cls}" data-ub="${k}" d="${pp.d}"><title>${ORGANS[k].label} · ${k.replace('_',':')}</title></path>`; });
  });
  $('anat').innerHTML = p + '</svg>';
  $('olist').innerHTML = `<div class="src note">${slice && !slice.organs.length ? '该分子的靶点均无器官数据。' : ''}点亮表示靶点蛋白在该器官有表达（C 级，人工整理），不表示药物已证实在此起效。</div>` + keys.map(k => {
    const c = organClass(k);
    return `<div class="orow ${state.organ===k?'sel':''} ${c?'':'inactive'}" data-ub="${k}">
      <span class="sw" style="background:${c?CLS[c].c:'#cdc9c1'}"></span><span>${ORGANS[k].label}</span><span class="ub">${k.replace('_',':')}</span></div>`;
  }).join('');
  document.querySelectorAll('.organ,.orow').forEach(el => el.onclick = () => {
    if(!slice) return;
    state.organ = state.organ===el.dataset.ub ? null : el.dataset.ub; renderAll();
  });
}

/* ---------------- 筛选 ---------------- */
function renderFilters(){
  if(!slice){ $('filters').innerHTML = '<span class="hint">当前没有通路图</span>'; return; }
  const missing = new Set((slice?.gaps||[]).filter(g => g.reason==='source_not_integrated').map(g => CLS[CLASS_KEY[g.class]]?.zh));
  const empty = new Set((slice?.no_record||[]).map(k => CLS[k].zh));
  $('filters').innerHTML = Object.keys(CLS).map(k => missing.has(CLS[k].zh) || empty.has(CLS[k].zh)
      ? `<span class="chip na"><span class="dot" style="background:var(--off)"></span>${CLS[k].zh} · ${missing.has(CLS[k].zh)?'尚未接入':'无记录'}</span>`
      : `<span class="chip ${state.show[k]?'':'off'}" data-show="${k}"><span class="dot" style="background:${CLS[k].c}"></span>${CLS[k].zh}</span>`).join('')
    + ['A','B','C'].map(t => `<span class="chip ${state.tier[t]?'':'off'}" data-tier="${t}">证据 ${t}</span>`).join('')
    + (state.organ ? `<span class="chip" data-clear="1" style="border-color:var(--ink)">器官筛选：${ORGANS[state.organ].label} ✕</span>` : '');
  document.querySelectorAll('.chip:not(.na)').forEach(el => el.onclick = () => {
    const d = el.dataset;
    if(d.clear) state.organ = null;
    else if(d.show) state.show[d.show] = !state.show[d.show];
    else state.tier[d.tier] = !state.tier[d.tier];
    renderAll();
  });
}

/* ---------------- L2 布局 ---------------- */
const W=900, LEFT=252, BOX=W-LEFT-14, COLS=4, NW=142, NH=44, GAP=10;
/* 定位取 UniProt 列出的第一条直接证据；没有则如实归入另一带 */
const mainLocation = n => n.locations.find(l => l.name && l.basis==='direct');
/* 代谢泳道：底物 → 反应 → 产物。反应单独画一个小节点，
   这样多底物多产物的一步不会被看成"每个底物各自变成每个产物"（来源库没这么说） */
function metLane(top){
  const steps = slice.reactions.filter(r => r.parts.some(p => p.kind==='compound'));
  const out = {pos:{}, rx:{}, arrows:[], h:0, label:'', top};
  if(!steps.length) return out;
  const main = slice.nodes[0].id;
  const subs = r => r.parts.filter(p => p.role==='substrate' && p.kind==='compound');
  const prods = r => r.parts.filter(p => p.role==='product' && p.kind==='compound');
  const layer = new Map([[main, 0]]);
  for(let pass=0; pass<6; pass++){
    steps.forEach(r => {
      const known = subs(r).filter(p => layer.has(p.id)).map(p => layer.get(p.id));
      if(!known.length) return;
      const at = Math.max(...known)+1;
      if(layer.get('rx:'+r.id) !== at) layer.set('rx:'+r.id, at);
      prods(r).forEach(p => { if(!layer.has(p.id) || layer.get(p.id) < at+1) layer.set(p.id, at+1); });
    });
  }
  steps.forEach(r => {
    if(!layer.has('rx:'+r.id)) layer.set('rx:'+r.id, 1);
    const at = layer.get('rx:'+r.id);
    // 还没落位的：底物排在这一步左边，产物排在右边
    subs(r).forEach(p => { if(!layer.has(p.id)) layer.set(p.id, at-0.5); });
    prods(r).forEach(p => { if(!layer.has(p.id)) layer.set(p.id, at+1); });
  });
  const cols = new Map();
  [...layer].sort((a,b) => a[1]-b[1] || a[0].localeCompare(b[0])).forEach(([id, col]) => {
    if(id===main) return;
    if(!cols.has(col)) cols.set(col, []);
    cols.get(col).push(id);
  });
  const ordered = [...cols.keys()].sort((a,b) => a-b);
  const rows = Math.max(1, ...[...cols.values()].map(c => c.length));
  const MW = NW+24, RW = 116, GAPX = 56;
  let x = LEFT+16;
  ordered.forEach(col => {
    const ids = cols.get(col), isRx = ids.every(i => i.startsWith('rx:'));
    const w = isRx ? RW : MW, h = isRx ? 30 : NH;
    ids.forEach((id, i) => {
      const y = top+30+i*(NH+22)+(rows-ids.length)*(NH+22)/2;
      const box = {x, y:y+(NH-h)/2, w, h};
      if(id.startsWith('rx:')) out.rx[id.slice(3)] = box; else out.pos[id] = box;
    });
    x += w+GAPX;
  });
  steps.forEach(r => {
    const box = out.rx[r.id];
    subs(r).forEach(p => out.arrows.push({r, from:p.id, to:'rx:'+r.id}));
    prods(r).forEach(p => out.arrows.push({r, from:'rx:'+r.id, to:p.id}));
    if(!subs(r).length && !prods(r).length && box) out.arrows.push({r, from:main, to:'rx:'+r.id});
  });
  const organs = [...new Set(steps.map(r => r.organ).filter(Boolean))];
  const cells = [...new Set(steps.map(r => r.cell_type).filter(c => c && c!=='null'))];
  const cc = [...new Set(steps.flatMap(r => r.cc_term ? [r.cc_term] : []))];
  out.label = (organs.map(organZh).join('、') || '来源库未给出器官')
    + (cells.length ? ` · ${cells.join('、')}` : '') + (cc.length ? ` · ${cc.join('、')}` : '');
  out.h = 30 + rows*(NH+22) + 8;
  return out;
}
/* 毒理泳道：按来源库给的生物组织层级分列，箭头是来源库策展的事件关系。
   层级只是标注，顺序由关系决定；相邻与非相邻、证据强度都按来源原值标出 */
const LEVELS = ['Molecular','Cellular','Tissue','Organ','Individual','Population'];
const LEVEL_ZH = {Molecular:'分子', Cellular:'细胞', Tissue:'组织', Organ:'器官', Individual:'个体', Population:'群体'};
const ROLE_TOX = {mie:'起始事件', ke:'关键事件', ao:'不良结局'};
const ADJ_ZH = {adjacent:'相邻', 'non-adjacent':'非相邻'};
const WOE_ZH = {High:'强', Moderate:'中', Low:'弱', 'Not Specified':'未指定'};
function toxLane(cas, top){
  /* 顺序由关系决定，不是由层级决定：层级只是来源库给每个事件的标注，
     同一层级可以有好几步。深度 = 从起始事件数过来的最长步数，并列的事件同一行。 */
  const out = {pos:{}, arrows:[], h:0, top, cas, label:''};
  if(!cas.events.length) return out;
  const depth = new Map(cas.events.filter(e => e.role==='mie').map(e => [e.id, 0]));
  const rel = cas.relations.filter(r => cas.events.some(e => e.id===r.up) && cas.events.some(e => e.id===r.down));
  for(let pass=0; pass<cas.events.length+1; pass++){
    rel.forEach(r => {
      if(!depth.has(r.up)) return;
      const at = depth.get(r.up)+1;
      if(!depth.has(r.down) || depth.get(r.down) < at) depth.set(r.down, at);
    });
  }
  // 接不上起始事件的（来源库没给关系），按层级排在后面，不丢
  const far = Math.max(0, ...depth.values())+1;
  cas.events.forEach(e => { if(!depth.has(e.id)) depth.set(e.id, far+Math.max(0, LEVELS.indexOf(e.level))); });
  const rows = new Map();
  cas.events.forEach(e => {
    const d = depth.get(e.id);
    if(!rows.has(d)) rows.set(d, []);
    rows.get(d).push(e);
  });
  const order = [...rows.keys()].sort((a,b) => a-b);
  order.forEach(d => rows.get(d).sort((a,b) => a.id.localeCompare(b.id)));
  const EH = 42, GAPY = 26, span = BOX-32;
  order.forEach((d, i) => {
    const list = rows.get(d), cell = span/list.length;
    const w = Math.max(140, Math.min(300, cell-20));
    list.forEach((e, j) => {
      out.pos[e.id] = {x:LEFT+16+cell*j+(cell-w)/2, y:top+34+i*(EH+GAPY), w, h:EH};
    });
  });
  rel.forEach(r => { if(out.pos[r.up] && out.pos[r.down]) out.arrows.push(r); });
  const organs = [...new Set(cas.events.map(e => e.display_organ).filter(Boolean))];
  const levels = [...new Set(cas.events.map(e => e.level))].sort((a,b) => LEVELS.indexOf(a)-LEVELS.indexOf(b));
  out.label = (organs.map(organZh).join('、') || '来源库未给出可落到解剖图的器官')
    + ` · ${levels.map(l => LEVEL_ZH[l]||l).join('、')}层级`;
  out.h = 34 + order.length*(EH+GAPY) - GAPY + 14;
  return out;
}
function arrange(){
  const groups = new Map();
  slice.nodes.filter(n => n.kind==='target' && slice.edges.some(e => e.t===n.id)).forEach(n => {
    const edges = slice.edges.filter(e => e.t===n.id);
    const sources = edges.flatMap(e => e.sources);
    const key = [...new Set(sources.map(s => s.target_id))].sort().join('|');
    if(!groups.has(key)) groups.set(key, {nodes:[], targets:new Map()});
    const g = groups.get(key);
    g.nodes.push(n);
    sources.forEach(s => g.targets.set(s.target_id, s));
  });
  const bands = new Map();
  for(const g of groups.values()){
    g.multi = [...g.targets.values()].some(s => s.target_type!=='SINGLE PROTEIN');
    const locs = new Set(g.nodes.map(n => { const l = mainLocation(n); return l ? l.name+(l.go.length?' · '+l.go[0]:'') : ''; }));
    const label = locs.size>1 ? '成员定位不同' : [...locs][0] || '没有直接证据的定位';
    if(!bands.has(label)) bands.set(label, []);
    bands.get(label).push(g);
  }
  const out = {pos:{}, bands:[], groups:[], h:0};
  out.met = metLane(16);
  let y = 16 + (out.met.h ? out.met.h+18 : 0);
  Object.assign(out.pos, out.met.pos);
  out.tox = (slice.cascades || []).map(cas => { const lane = toxLane(cas, y); y += lane.h+18; return lane; });
  for(const [label, gs] of [...bands].sort((a,b) => a[0].localeCompare(b[0],'zh'))){
    const top = y; y += 26;
    let x = LEFT+12, rowH = 0;
    const newRow = () => { if(rowH){ y += rowH+GAP; x = LEFT+12; rowH = 0; } };
    gs.sort((a,b) => a.nodes.length-b.nodes.length).forEach(g => {
      const cols = Math.min(COLS, g.nodes.length), rows = Math.ceil(g.nodes.length/cols);
      const head = g.multi?20:0, w = cols*(NW+GAP)-GAP+(g.multi?12:0), labels = new Set(slice.edges.filter(e => g.nodes.some(n => n.id===e.t)).map(e => e.label)).size;
      const h = rows*(NH+16)-16+head+(g.multi?14+labels*13:12);
      const gx = x+(g.multi?6:0), gy = y+head+(g.multi?10:12);
      g.nodes.forEach((n,i) => { out.pos[n.id] = {x:gx+(i%cols)*(NW+GAP), y:gy+Math.floor(i/cols)*(NH+16), w:NW, h:NH}; });
      if(g.multi) out.groups.push({x, y, w, h, g});
      g.box = {x, y, w, h};
      x += w+GAP+4; rowH = Math.max(rowH, h);
      newRow();   // 每组独占一行：并排时连线会穿过前一个靶点，看起来像靶点之间有作用
    });
    out.bands.push({label, y:top, h:y-top}); y += 10;
  }
  out.h = Math.max(y+6, 420);
  out.list = [...groups.values()];
  out.pos[slice.nodes[0].id] = {x:14, y:out.h/2-26, w:168, h:52};
  return out;
}
const edgeOn = e => state.show[e.cls] && state.tier[e.tier];
function nodeOn(n){
  if(n.kind==='compound') return true;
  if(n.kind==='metabolite') return n.cls.some(c => state.show[c]) && (!state.organ || slice.reactions.some(r => r.organ && organKey(r.organ)===state.organ && r.parts.some(p => p.id===n.id)));
  if(!slice.edges.some(e => e.t===n.id && edgeOn(e))) return false;
  return !state.organ || (state.tier.C && n.organs.some(o => organKey(o.ub)===state.organ));
}

/* ---------------- L2 ---------------- */
function renderCanvas(){
  const H = layout.h, a = layout.pos[slice.nodes[0].id];
  let s = `<svg viewBox="0 0 ${W} ${H}" style="height:auto;min-height:${Math.min(H,420)}px"><defs>` + Object.keys(CLS).map(k =>
    `<marker id="ar-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${CLS[k].c}"/></marker>`).join('') + '</defs>';
  const pick = slice.organs.find(o => o.cls.includes('met')) || (state.tier.C ? slice.organs[0] : null);
  const wm = state.organ || (pick && organKey(pick.ub));
  if(wm && ORGANS[wm]){
    const b = ORGANS[wm].bbox, tw = 520, th = Math.min(H-60, 420), sc = Math.min(tw/b.w, th/b.h), c = organClass(wm);
    s += `<g class="watermark" transform="translate(${LEFT+(BOX-b.w*sc)/2-b.x*sc},${(H-b.h*sc)/2-b.y*sc}) scale(${sc})">`
      + ORGANS[wm].p.map(p => `<path d="${p.d}" fill="${c?CLS[c].c:'var(--off)'}"/>`).join('') + '</g>'
      + `<text x="14" y="26" class="clabel">背景：${ORGANS[wm].label}</text>`;
  }
  const met = layout.met;
  if(met.h){
    const on = state.show.met && state.tier.A;
    const boxOf = id => id.startsWith('rx:') ? met.rx[id.slice(3)] : (layout.pos[id] || null);
    const enzName = p => p.symbol || p.en || p.id;
    const enzLabel = r => {
      const e = r.parts.filter(p => p.role==='enzyme' || p.role==='transporter');
      if(!e.length) return '来源库未给出酶';
      const names = [...new Set(e.map(enzName))];
      return names.slice(0,2).join('、') + (names.length>2 ? ` 等 ${names.length} 个` : '');
    };
    s += `<rect class="compartment sub ${on?'':'dim'}" x="${LEFT}" y="${met.top}" width="${BOX}" height="${met.h}" rx="10"/>`
      + `<text class="clabel" x="${LEFT+12}" y="${met.top+17}">代谢与转运 · ${esc(met.label)}</text>`;
    met.arrows.forEach(x => {
      const a2 = boxOf(x.from), b2 = boxOf(x.to);
      if(!a2 || !b2) return;
      const x1 = a2.x+a2.w, y1 = a2.y+a2.h/2, y2 = b2.y+b2.h/2, mx = Math.max((x1+b2.x)/2, LEFT+16);
      s += `<path class="edge ${on?'':'dim'}" data-rx="${esc(x.r.id)}" d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${b2.x-4} ${y2}" stroke="${CLS[x.r.cls].c}" stroke-width="2" marker-end="url(#ar-${x.r.cls})" stroke-opacity=".85"/>`;
    });
    Object.entries(met.rx).forEach(([id, b]) => {
      const r = slice.reactions.find(x => x.id===id);
      const cap = Math.floor((b.w-14)/6.2);
      s += `<g class="node rxnode ${on?'':'dim'}" data-rxid="${esc(id)}">`
        + `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="6" fill="#fff" stroke="${CLS[r.cls].c}" stroke-dasharray="4 3"/>`
        + `<text class="nsub" x="${b.x+b.w/2}" y="${b.y+12}" text-anchor="middle" fill="${CLS[r.cls].c}">${esc(KIND_ZH[r.kind]||r.kind)} · ${r.tier}</text>`
        + `<text class="nsub" x="${b.x+b.w/2}" y="${b.y+24}" text-anchor="middle">${esc(cut(enzLabel(r), cap))}</text>`
        + (r.agrees_with.length ? `<text class="nsub" x="${b.x+b.w-3}" y="${b.y-3}" text-anchor="end" fill="${CLS[r.cls].c}">2 个来源</text>` : '')
        + (r.opposite_direction.length ? `<text class="nsub" x="${b.x+3}" y="${b.y-3}" fill="var(--tox)">方向相反</text>` : '')
        + `<title>${esc(r.description || r.pathway.name || '')}</title></g>`;
    });
  }
  (layout.tox || []).forEach((lane, li) => {
    const cas = lane.cas, on = state.show.tox && state.tier[cas.tier];
    s += `<rect class="compartment sub ${on?'':'dim'}" x="${LEFT}" y="${lane.top}" width="${BOX}" height="${lane.h}" rx="10"/>`
      + `<text class="clabel" x="${LEFT+12}" y="${lane.top+17}">毒理级联 AOP ${esc(cas.id)} · ${esc(cut(cas.title, 46))} · ${esc(lane.label)}</text>`;
    lane.arrows.forEach(r => {
      const a2 = lane.pos[r.up], b2 = lane.pos[r.down];
      const x1 = a2.x+a2.w/2, y1 = a2.y+a2.h, x2 = b2.x+b2.w/2, y2 = b2.y-5, my = (y1+y2)/2;
      s += `<path class="edge ${on?'':'dim'}" data-ker="${li}:${esc(r.id)}" d="M ${x1} ${y1} C ${x1} ${my}, ${x2} ${my}, ${x2} ${y2}" fill="none" stroke="${CLS.tox.c}" stroke-width="2" marker-end="url(#ar-tox)" stroke-opacity=".85"${r.adjacency==='adjacent'?'':' stroke-dasharray="5 4"'}/>`
        + `<text class="elabel ${on?'':'dim'}" x="${(x1+x2)/2+9}" y="${my+4}" text-anchor="start">${esc(WOE_ZH[r.evidence]||r.evidence)}${r.adjacency==='adjacent'?'':' · 非相邻'}</text>`;
    });
    cas.events.forEach(e => {
      const b = lane.pos[e.id], cap = Math.floor((b.w-18)/6.4);
      const fill = e.role==='ao' ? 'var(--tox-bg)' : '#fff';
      s += `<g class="node toxnode ${on?'':'dim'}" data-ke="${li}:${esc(e.id)}">`
        + `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="6" fill="${fill}" stroke="${CLS.tox.c}" stroke-width="${e.role==='mie'?2.2:1.4}"${e.role==='ke'?' stroke-dasharray="4 3"':''}/>`
        + `<text class="nsub" x="${b.x+b.w/2}" y="${b.y+13}" text-anchor="middle" fill="${CLS.tox.c}">${esc(ROLE_TOX[e.role])} · ${esc(LEVEL_ZH[e.level]||e.level)}</text>`
        + `<text class="nlabel" x="${b.x+b.w/2}" y="${b.y+28}" text-anchor="middle">${esc(cut(e.title, cap))}</text>`
        + `<title>${esc(e.title)}</title></g>`;
    });
  });
  layout.bands.forEach(b => { s += `<rect class="compartment sub" x="${LEFT}" y="${b.y}" width="${BOX}" height="${b.h}" rx="10"/><text class="clabel" x="${LEFT+12}" y="${b.y+17}">${esc(b.label)}</text>`; });
  layout.groups.forEach((f,i) => {
    const t = [...f.g.targets.values()], title = t.map(x => `${x.target_name}（${x.target_type}，${x.target_members} 个成员）`).join('；');
    s += `<g class="group" data-gi="${i}"><rect x="${f.x}" y="${f.y}" width="${f.w}" height="${f.h}" rx="8" fill="var(--pd-bg)" fill-opacity=".35" stroke="var(--pd)" stroke-dasharray="4 3"/>
      <text class="glabel" x="${f.x+8}" y="${f.y+15}">${esc(cut(title, Math.floor((f.w-14)/7)))}</text><title>${esc(title)}</title></g>`;
  });
  const path = (x2,y2) => { const x1=a.x+a.w, y1=a.y+a.h/2, mx=(x1+LEFT)/2; return `M ${x1} ${y1} C ${mx+20} ${y1}, ${mx-10} ${y2}, ${x2-4} ${y2}`; };
  layout.list.forEach(g => {
    const edges = slice.edges.filter(e => g.nodes.some(n => n.id===e.t));
    /* 家族或复合物只画到整组：来源记录的对象本来就是整组，不是逐个成员 */
    const whole = g.multi;
    const drawn = whole ? [...new Map(edges.map(e => [e.label, e])).values()] : edges;
    drawn.forEach((e,i) => {
      const p = whole ? g.box : layout.pos[e.t], y2 = p.y+p.h/2+(whole||edges.filter(x=>x.t===e.t).length>1 ? i%3*8 : 0);
      const on = edgeOn(e) && (whole ? g.nodes.some(nodeOn) : nodeOn(nodeOf(e.t)));
      /* B 级画成虚线：它不是来源库直接写的，是走出来的（CLAUDE.md §4） */
      s += `<path class="edge ${on?'':'dim'}" ${whole ? `data-group="${layout.groups.findIndex(f => f.g===g)}"` : `data-eid="${esc(e.id)}"`} d="${path(p.x,y2)}" stroke="${CLS[e.cls].c}" stroke-width="2" marker-end="url(#ar-${e.cls})" stroke-opacity=".8"${e.tier==='B'?' stroke-dasharray="6 4"':''}/>`;
      if(!whole) s += `<text class="elabel ${on?'':'dim'}" x="${p.x+p.w+10}" y="${y2+3}">${esc(e.label)} · ${e.tier}</text>`;
      else s += `<text class="elabel ${on?'':'dim'}" x="${p.x+p.w-8}" y="${p.y+p.h-6-i*13}" text-anchor="end">${esc(e.label)} · ${e.tier}</text>`;
    });
  });
  slice.nodes.forEach(n => {
    const b = layout.pos[n.id]; if(!b) return;
    const comp = n.kind!=='target', c = n.kind==='compound' ? {c:'var(--ink)',bg:'#fff'} : CLS[n.cls[0]], k = 10, cy = b.y+b.h/2;
    s += `<g class="node ${nodeOn(n)?'':'dim'}" data-id="${esc(n.id)}">` + (comp
      ? `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${b.h/2}" fill="${c.bg}" stroke="${c.c}" stroke-width="1.6"/>`
      : `<polygon points="${b.x+k},${b.y} ${b.x+b.w-k},${b.y} ${b.x+b.w},${cy} ${b.x+b.w-k},${b.y+b.h} ${b.x+k},${b.y+b.h} ${b.x},${cy}" fill="${c.bg}" stroke="${c.c}" stroke-width="1.6"/>`);
    const name = comp ? n.en : n.symbol || n.id, sub = (comp ? n.ids.chembl : n.en) || n.id, cap = Math.floor((b.w-26)/5.4);
    s += `<text class="nlabel" x="${b.x+b.w/2}" y="${cy-2}" text-anchor="middle">${esc(cut(name, Math.floor((b.w-20)/8)))}</text>
      <text class="nsub" x="${b.x+b.w/2}" y="${cy+12}" text-anchor="middle">${esc(cut(sub, cap))}</text>
      <text class="ev-badge" x="${b.x+b.w-6}" y="${b.y-3}" text-anchor="end" fill="#145c2c">${esc(n.tier)}</text><title>${esc(name)} · ${esc(sub)}</title></g>`;
  });
  $('canvas').innerHTML = s + '</svg>';
  const bind = (sel, id, fn) => document.querySelectorAll(sel).forEach(el => {
    const key = sel+el.dataset[id];
    el.onmouseenter = () => { if(!state.pinned) fn(el.dataset[id]); };
    el.onclick = () => { state.pinned = state.pinned===key ? null : key; fn(el.dataset[id]); };
  });
  bind('.node', 'id', id => {
    const n = nodeOf(id);
    if(id===slice.nodes[0].id) showMolecule();
    else if(n.kind==='metabolite') showMetabolite(n);
    else showProtein(n);
  });
  bind('.edge[data-eid]', 'eid', id => showEdge(slice.edges.find(e => e.id===id)));
  bind('.edge[data-group]', 'group', i => showGroup(layout.groups[i].g));
  bind('.edge[data-rx]', 'rx', id => showReaction(slice.reactions.find(r => r.id===id)));
  bind('.rxnode', 'rxid', id => showReaction(slice.reactions.find(r => r.id===id)));
  const atLane = key => layout.tox[Number(key.split(':')[0])].cas;
  bind('.toxnode', 'ke', key => showEvent(atLane(key), key.split(':')[1]));
  bind('.edge[data-ker]', 'ker', key => showRelation(atLane(key), key.split(':')[1]));
  bind('.group', 'gi', i => showGroup(layout.groups[i].g));
}

/* ---------------- L3 ---------------- */
const sec = (h, body) => `<div class="sec"><div class="sec-h">${h}</div>${body}</div>`;
const kv = rows => `<dl class="kv">${rows.filter(r => r[1]).map(([k,v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`;
const refUrl = r => r.kind==='pmid' ? `https://pubmed.ncbi.nlm.nih.gov/${r.id}/` : r.url;
function refsHtml(e){
  const lit = e.refs.filter(r => r.kind!=='db_record');
  return sec(`证据 · ${lit.length ? lit.length+' 条' : '无文献引用'}`, tierTag(e.tier)
    + (lit.length ? lit.map(r => `<div class="ref"><span class="rt">${REF_ZH[r.kind]}</span> ${link(refUrl(r), (r.kind==='pmid'?'PMID ':'')+r.id)}</div>`).join('')
      : '<div class="nodata"><b>无文献引用</b><br>来源库有这条策展记录，但没有给出可采用的文献。证据为下方的来源记录编号。</div>'));
}
function sourceHtml(s){
  return `<div class="ref"><b>${esc(s.description)}</b>` + kv([
    ['记录', `ChEMBL 机制 ${esc(s.source_record_id)}`],
    ['原始靶点', `${esc(s.target_name)} · ${esc(s.target_id)}`],
    ['靶点类型', esc(s.target_type)+(s.target_type==='SINGLE PROTEIN'?'':`（${s.target_members} 个成员）`)],
    ['记录所属', s.molecule_record_id!==slice.molecule.ids.chembl ? `${esc(s.molecule_record_id)}（同一母体的其他形式）` : ''],
    ['限定突变', esc(s.variant)],
    ['直接作用', s.direct_interaction===false ? '来源标明为非直接作用' : ''],
    ['来源备注', esc(s.comment)],
  ]) + (s.target_type==='SINGLE PROTEIN' ? '' : '<div class="src">来源记录的对象是整组靶点，没有对每个成员分别下结论。</div>') + '</div>';
}
/* B 级：这条边不是来源库直接写的，是沿策展反应走出来的。把每一步原样列出来，
   让人能自己核对，而不是只给一个角标（CLAUDE.md §4） */
function pathHtml(e){
  const p = e.traversal_path;
  if(!p) return '';
  const nameOf = k => (nodeOf(k)||{}).en || k;
  const steps = p.steps.map((x,i) => `<div class="ref"><b>第 ${i+1} 步</b> ${esc(x.from_name||nameOf(x.from))} → ${esc(x.to_name||nameOf(x.to))}
      <div class="src">${esc(x.source_db)} 反应 ${esc(x.reaction)}${x.organ?` · ${esc(organZh(x.organ))}`:''}</div></div>`).join('');
  const last = `<div class="ref"><b>终点</b> ${esc(nameOf(p.a_edge.compound)||p.a_edge.compound)} 对该靶点有 A 级作用关系
      <div class="src">这一步是来源库直接策展的记录，不是走出来的</div></div>`;
  const r = p.rules;
  return sec(`遍历路径 · ${p.steps.length} 步`, steps + last
    + `<div class="src">规则：最多 ${r.max_hop} 步 · 只沿 ${r.follow_tiers.join('、')} 级反应 ·
        ${r.cross_organ?'允许跨器官':'不跨器官'} · ${r.cross_compartment?'允许跨区室':'不跨区室'} ·
        ${r.cofactors.length} 个辅因子不作落脚点。规则写在 etl/merge/traversal.toml。</div>`);
}
function showEdge(e){
  const n = nodeOf(e.t);
  $('detail').innerHTML = `<div class="d-kind">作用关系 · ${CLS[e.cls].zh}</div><div class="d-name">${esc(slice.molecule.en)} → ${esc(n.symbol||n.id)}</div>
    <div class="d-en">${esc(e.label)}</div>${e.conflict?'<div class="nodata"><b>来源之间结论不一致</b></div>':''}`
    + (e.tier==='B' ? `<div class="tip">这条关系来源库没有直接写。它是沿 ${e.hop_count} 步策展反应走出来的：
        ${esc(slice.molecule.en)} 经代谢生成 ${esc((nodeOf(e.traversal_path.a_edge.compound)||{}).en || e.traversal_path.a_edge.compound)}，
        而后者对该靶点有 A 级记录。每一步都列在下面，可逐条核对。</div>` : '')
    + pathHtml(e)
    + refsHtml(e) + sec(`来源记录 · ${e.sources.length} 条`, e.sources.map(sourceHtml).join(''))
    + (e.share_alike ? '<div class="src">ChEMBL 派生数据，CC BY-SA 3.0（ShareAlike）</div>' : '');
}
function showReaction(x){
  const by = role => x.parts.filter(p => p.role===role);
  const part = p => `<div class="ref"><b>${esc(p.symbol || p.en || p.source_name)}</b>` + kv([
    [p.kind==='protein'?'UniProt':'InChIKey', p.kind==='protein' ? link('https://www.uniprot.org/uniprotkb/'+p.id, p.id) : esc(p.id)],
    ['来源库原名', esc(p.source_name)],
  ]) + '</div>';
  const organ = x.organ
    ? `<div class="ref"><b>${esc(organZh(x.organ))}</b> ${esc(x.organ)}<div class="src">${x.organ_basis==='cell_type_ontology'
        ? `来源库给的是细胞类型「${esc(x.cell_type)}」，按本体向上得到该器官` : '来源库直接给出'}</div></div>`
    : `<div class="nodata"><b>无器官数据</b><br>${x.cell_type ? `来源库只给了细胞类型「${esc(x.cell_type)}」，本体中没有它到器官的归属` : '来源库没有给出细胞类型'}</div>`;
  $('detail').innerHTML = `<div class="d-kind">一步反应 · ${esc(CLS[x.cls].zh)}</div>
    <div class="d-name">${by('substrate').map(p=>esc(p.symbol||p.en||p.source_name)).join(' + ')} → ${by('product').map(p=>esc(p.symbol||p.en||p.source_name)).join(' + ')}</div>
    <div class="d-en">${esc(KIND_ZH[x.kind]||x.kind)}${x.description?' · '+esc(x.description):''}</div>`
    + (x.agrees_with.length ? `<div class="tip">另有 ${x.agrees_with.length} 个来源记录了同一个转化：${x.agrees_with.map(a=>esc(a.source_db)).join('、')}。两条记录各自保留，没有合并。</div>` : '')
    + (x.opposite_direction.length ? `<div class="nodata"><b>另有来源记录了相反的方向</b><br>${x.opposite_direction.map(a=>esc(a.source_db)+' · '+esc(a.id)).join('；')}。可能是可逆反应，也可能是来源之间不一致，本工具不替你判断。</div>` : '')
    + refsHtml(x)
    + ['substrate','product','enzyme','transporter'].map(role => by(role).length ? sec(ROLE_ZH[role], by(role).map(part).join('')) : '').join('')
    + sec('器官', organ)
    + sec('来源', `<div class="ref">${esc(x.pathway.name)}
        ${x.pathway.path.length ? `<div class="path">${x.pathway.path.map(esc).join(' › ')}</div>` : ''}
        <div class="src">${esc(x.source_db)} 通路 ${link(pathwayUrl(x), x.pathway.id)} · 记录 ${esc(x.source_record_id)}</div></div>`)
    + `<div class="src">${esc(x.source_db)} 派生数据，${esc(slice.licenses[x.source_db]?.license||'')}${x.no_sale?'，且不得出售':''}</div>`;
}
/* 毒理证据分两块显示：文献归文献，策展记录归策展记录。
   这个库八成条目抽不出 PMID/DOI，不分开写会让人以为每条级联背后都有论文 */
function toxRefsHtml(x){
  const lit = x.refs.filter(r => r.kind!=='db_record');
  const rec = x.refs.filter(r => r.kind==='db_record');
  return sec(`文献支持 · ${lit.length ? lit.length+' 条' : '无'}`, tierTag(x.tier)
      + (lit.length ? lit.map(r => `<div class="ref"><span class="rt">${REF_ZH[r.kind]}</span> ${link(refUrl(r), (r.kind==='pmid'?'PMID ':'')+r.id)}</div>`).join('')
        : '<div class="nodata"><b>没有可采用的文献</b><br>来源库的正文里可能提到过文献，但没有给出结构化的 PMID 或 DOI，本工具不把正文当作文献引用。</div>'))
    + sec('策展记录', rec.map(r => `<div class="ref">AOP-Wiki ${link(r.url, r.id)}<div class="src">这条记录本身就是证据来源，可点开核对原文</div></div>`).join(''));
}
function casHead(cas){
  return `<div class="tip">来源库把${esc(slice.molecule.en)}列为这条 AOP 的潜在应激源（按 InChIKey 精确命中），
    意思是"这个分子被策展在这条级联的起点上"，不是"这个分子会导致这个结局"。</div>`;
}
function showEvent(cas, id){
  const e = cas.events.find(x => x.id===id);
  const organ = e.organ
    ? `<div class="ref"><b>${esc(e.organ)}</b>${e.display_organ && e.display_organ!==e.organ ? `<div class="src">解剖图上归入${esc(organZh(e.display_organ))}（${esc(e.display_organ)}），这是沿本体向上得到的，不是来源库给的</div>` : '<div class="src">来源库直接给出</div>'}</div>`
    : `<div class="nodata"><b>无器官数据</b><br>${e.cell_type ? `来源库只给了细胞类型「${esc(e.cell_type)}」` : '来源库没有给出器官或细胞类型'}</div>`;
  $('detail').innerHTML = `<div class="d-kind">${esc(ROLE_TOX[e.role])} · 毒理通路</div><div class="d-name">${esc(e.title)}</div>
    <div class="d-en">生物组织层级：${esc(LEVEL_ZH[e.level]||e.level)} · AOP-Wiki 事件 ${esc(e.id)}</div>`
    + casHead(cas) + toxRefsHtml({refs:e.refs, tier:cas.tier})
    + sec('定位', organ + (e.cell_type_cl ? `<div class="ref">细胞类型 <b>${esc(e.cell_type||e.cell_type_cl)}</b> ${esc(e.cell_type_cl)}</div>` : ''))
    + sec('所属级联', `<div class="ref"><b>AOP ${esc(cas.id)}</b> ${esc(cas.title)}<div class="src">${link(cas.url, 'aopwiki.org/aops/'+cas.id)} · 许可 ${esc(cas.licence)}</div></div>`)
    + `<div class="src">AOP-Wiki 派生数据，${esc(slice.licenses.aopwiki?.license||'')}（ShareAlike）</div>`;
}
function showRelation(cas, id){
  const r = cas.relations.find(x => x.id===id);
  const name = t => cas.events.find(e => e.id===t)?.title || t;
  $('detail').innerHTML = `<div class="d-kind">事件关系 · 毒理通路</div>
    <div class="d-name">${esc(name(r.up))} → ${esc(name(r.down))}</div>
    <div class="d-en">AOP-Wiki 关系 ${esc(r.id)}</div>`
    + kv([
      ['相邻性', `${esc(ADJ_ZH[r.adjacency]||r.adjacency)}${r.adjacency==='adjacent'?'':'（中间还有未画出的事件）'}`],
      ['来源库评级', `${esc(WOE_ZH[r.evidence]||r.evidence)}　<span class="src">这是 AOP-Wiki 自己的定性评级，与本工具的 A/B/C/D 不是一回事</span>`],
    ])
    + casHead(cas) + toxRefsHtml({refs:r.refs, tier:cas.tier})
    + (r.note ? sec('来源库正文', `<div class="ref">${esc(cut(r.note.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim(), 400))}</div>`) : '')
    + sec('所属级联', `<div class="ref"><b>AOP ${esc(cas.id)}</b> ${esc(cas.title)}<div class="src">${link(cas.url, 'aopwiki.org/aops/'+cas.id)} · 许可 ${esc(cas.licence)}</div></div>`)
    + `<div class="src">AOP-Wiki 派生数据，${esc(slice.licenses.aopwiki?.license||'')}（ShareAlike）</div>`;
}
const pathwayUrl = x => x.source_db==='reactome'
  ? 'https://reactome.org/content/detail/'+x.pathway.id
  : 'https://www.clinpgx.org/pathway/'+x.pathway.id;
function showGroup(g){
  const sources = [...g.targets.values()];
  $('detail').innerHTML = `<div class="d-kind">靶点组</div><div class="d-name">${sources.map(s=>esc(s.target_name)).join('；')}</div>`
    + [...new Map(slice.edges.filter(e => g.nodes.some(n => n.id===e.t)).map(e => [e.label+JSON.stringify(e.refs), e])).values()].map(e => sec(`作用 · ${esc(e.label)}`, '')
        + (e.tier==='B' ? `<div class="tip">这条关系来源库没有直接写，是沿 ${e.hop_count} 步策展反应走出来的。</div>` + pathHtml(e) : '')
        + refsHtml(e)).join('')
    + sec('来源记录', sources.map(sourceHtml).join('')) + sec(`图中成员 · ${g.nodes.length} 个`, g.nodes.map(n => esc(n.symbol||n.id)).join('、'));
}
function locationHtml(l){
  const ev = l.evidence.filter(x => x.id).map(x => x.source==='PubMed' ? link(`https://pubmed.ncbi.nlm.nih.gov/${x.id}/`, 'PMID '+x.id) : esc(`${x.source} ${x.id}`));
  const extra = [l.topology, l.orientation, l.molecule].filter(Boolean).map(esc).join(' · ');
  return `<div class="ref">${l.name ? `<b>${esc(l.name)}</b> ${l.go.map(esc).join(' ') || '（词表未给出 GO 编号）'}` : esc(l.note)}
    ${extra?`<div class="src">${extra}</div>`:''}<div class="src">${BASIS_ZH[l.basis]}${ev.length?'：'+ev.join('、'):''}</div></div>`;
}
function showProtein(n){
  const direct = n.locations.filter(l => l.basis==='direct'), other = n.locations.filter(l => l.basis!=='direct');
  const none = (t, d) => `<div class="nodata"><b>${t}</b><br>${d}</div>`;
  $('detail').innerHTML = `<div class="d-kind">靶点蛋白 · ${n.cls.map(c=>CLS[c].zh).join('、')}</div><div class="d-name">${esc(n.symbol||n.id)}</div><div class="d-en">${esc(n.en)}</div>`
    + kv([['UniProt', link('https://www.uniprot.org/uniprotkb/'+n.id, n.id)], ['HGNC', (n.ids.hgnc||[]).map(esc).join('、')]])
    + slice.edges.filter(e => e.t===n.id).map(e => sec(`作用 · ${esc(e.label)}`, '')
        + (e.tier==='B' ? `<div class="tip">这条关系来源库没有直接写，是沿 ${e.hop_count} 步策展反应走出来的。</div>` + pathHtml(e) : '')
        + refsHtml(e) + sec('来源记录', e.sources.map(sourceHtml).join(''))).join('')
    + sec('器官', n.organs.length ? n.organs.map(o => `<div class="ref"><b>${esc(organZh(o.ub))}</b> ${esc(o.ub)} ${tierTag(o.tier)}<div class="src">人工整理，表示该蛋白在此器官有表达：${o.pmids.map(p=>link(`https://pubmed.ncbi.nlm.nih.gov/${p}/`,'PMID '+p)).join('、')}</div></div>`).join('')
      : none('无器官数据', '尚未整理该蛋白的器官文献。'))
    + sec('亚细胞定位 · 直接证据', direct.length ? direct.map(locationHtml).join('') : none('无直接证据的定位数据', n.locations_withheld ? `UniProt 另有 ${n.locations_withheld} 条仅由序列模型预测的记录，按规则不采用。` : 'UniProt 没有给出带直接证据的定位。'))
    + (other.length ? sec('亚细胞定位 · 其他依据', other.map(locationHtml).join('')) : '')
    + sec('结构', n.pdb_ids===null ? none('未查询', '本快照没有查询该蛋白的结构。') : n.pdb_ids.length
      ? `<div class="src">UniProt 收录 ${n.pdb_ids.length} 条 PDB</div>` + n.pdb_ids.slice(0,12).map(p=>link('https://www.rcsb.org/structure/'+p, p)).join(' ') + (n.pdb_ids.length>12?' …':'')
      : none('无结构数据', 'UniProt 没有该蛋白的 PDB 交叉引用。'));
}
function showMetabolite(n){
  const steps = slice.reactions.filter(r => r.parts.some(p => p.id===n.id));
  $('detail').innerHTML = `<div class="d-kind">反应中的化合物</div><div class="d-name">${esc(n.en)}</div>
    <div class="d-en">${(n.zh_names||[]).map(esc).join('、') || '无中文名记录'}</div>`
    + kv([['InChIKey', esc(n.ids.inchikey)], ['ChEMBL', n.ids.chembl ? link('https://www.ebi.ac.uk/chembl/explore/compound/'+n.ids.chembl, n.ids.chembl) : '']])
    + sec('参与的反应', steps.map(r => `<div class="ref">${esc(r.description || r.pathway.name)}<div class="src">${esc(ROLE_ZH[r.parts.find(p=>p.id===n.id).role])} · ${esc(r.pathway.name)}</div></div>`).join(''))
    + `<button class="cand" onclick="lookup('${esc(n.ids.inchikey)}')"><b>以它为查询分子</b><span>看它自己的通路与靶点</span></button>`;
}
function showMolecule(){
  const m = slice.molecule, r = query.resolution, c = r.compound;
  const own = slice.gaps.filter(g => g.reason!=='source_not_integrated'), missing = slice.gaps.filter(g => g.reason==='source_not_integrated');
  $('detail').innerHTML = `<div class="d-kind">查询分子</div><div class="d-name">${esc(m.en)}</div><div class="d-en">${m.zh_names.map(esc).join('、') || '无中文名记录'}</div>`
    + (c.inchikey!==m.ids.inchikey ? `<div class="nodata"><b>你输入的是 ${esc(c.name_en||c.source_record_id)}</b><br>以下数据记录在它的母体 ${esc(m.en)} 上。</div>` : '')
    + kv([['ChEMBL', link('https://www.ebi.ac.uk/chembl/explore/compound/'+m.ids.chembl, m.ids.chembl)], ['PubChem', (m.ids.pubchem_cid||[]).map(esc).join('、')], ['InChIKey', esc(m.ids.inchikey)], ['识别依据', r.basis.map(esc).join('；')]])
    + r.notes.map(n => `<div class="src">${esc(n)}</div>`).join('')
    + sec('药效学', slice.edges.length
        ? `${slice.edges.length} 条作用关系，${new Set(slice.edges.map(e=>e.t)).size} 个靶点蛋白`
        : '<div class="nodata"><b>无记录</b><br>已接入的来源里没有这个分子的作用机制记录。</div>')
    + sec('代谢与转运', slice.reactions.length
        ? `${slice.reactions.length} 步反应，来自 ${[...new Set(slice.reactions.map(r=>r.pathway.name))].length} 条策展通路`
        : '<div class="nodata"><b>无记录</b><br>已接入的通路库中没有这个分子的代谢或转运记录。</div>')
    + sec('毒理', (slice.cascades||[]).length
        ? `${slice.cascades.length} 条毒理级联，${slice.cascades.reduce((n,c)=>n+c.events.length,0)} 个事件`
          + `<div class="src">来源库把这个分子列为这些 AOP 的潜在应激源，不是"这个分子会导致这些结局"。</div>`
          + slice.cascades.map(c => `<div class="ref"><b>AOP ${esc(c.id)}</b> ${esc(c.title)}<div class="src">${link(c.url, 'aopwiki.org/aops/'+c.id)} · 许可 ${esc(c.licence)} · 人类适用性依据：${c.human_basis==='ncbi_taxon_9606'?'物种术语为 NCBI 9606':'来源库受控毒理物种表'}</div></div>`).join('')
        : '<div class="nodata"><b>无记录</b><br>AOP-Wiki 里没有把这个分子列为任何人类 AOP 的应激源。</div>')
    + (TOPS.length ? sec('通路归属（来源库的分类）',
        `<div class="tops">${TOPS.map(t => `<span class="top ${slice.top_pathways.includes(t.name)?'hit':''}" title="${esc(t.name)}：本快照有 ${t.reactions} 步反应">${esc(t.name)}</span>`).join('')}</div>`
        + `<div class="src">点亮的是这个分子出现过的顶层通路，共 ${slice.top_pathways.length} 个。
            灰色表示本快照在那条通路里有反应，但没有这个分子。
            本快照只收了有小分子参与的反应，所以这里不是 Reactome 的全部通路。</div>`) : '')
    + sec('已知缺口', (missing.length ? `<div class="nodata"><b>${missing.map(g=>CLASS_ZH[g.class]).join('、')}：尚未接入</b><br>相应数据源不在本快照中，不代表没有记录。</div>` : '')
        + (slice.no_record||[]).map(k => `<div class="nodata"><b>${esc(CLS[k].zh)}：无记录</b><br>已接入的来源里没有这个分子的记录。</div>`).join('')
        + own.map(gapHtml).join(''));
}
function renderAll(){ renderAnat(); renderFilters(); renderCanvas(); }

/* ---------------- 启动 ---------------- */
$('go').onclick = () => { if(ORGANS && SNAPSHOT) lookup($('q').value); };
$('q').addEventListener('keydown', e => { if(e.key==='Enter' && !e.isComposing) $('go').click(); });
(async () => {
  // 离线版把数据放在同目录的 data.json 里；线上版走本地服务
  if(window.STATIC_URL) window.STATIC_DATA = await (await fetch(window.STATIC_URL)).json();
  const [o, meta, tops] = await Promise.all([
    getJson('assets/organs.json'), getJson('/api/meta'),
    getJson('assets/pathways.json').catch(() => []),
  ]);
  ORGANS = o; TOPS = tops; SNAPSHOT = meta.snapshot_version;
  $('snapshot').textContent = SNAPSHOT;
  lookup($('q').value);
})().catch(() => { $('canvas').innerHTML = '<div class="msg"><h2>页面资源载入失败</h2><p>请用 ./dev.sh 启动本地服务后再打开，不要直接双击文件。</p></div>'; });
