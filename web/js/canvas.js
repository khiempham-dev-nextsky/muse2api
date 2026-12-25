/* ================= 创作画布 =================
 * cvDoc 是画布结构（可撤销）；cvRuns 是各节点的生成状态与成品，撤销不会丢掉已经生成的内容。
 * 两者连同上传的素材都存在本机浏览器的 IndexedDB 里。 */
const CV_W = 300, CV_GAP = 110, CV_ROW = 450, CV_HEAD = 42;   // CV_HEAD 是节点标题的高度
const CV_NAMES = {asset:'素材', text:'文本', image:'图片', video:'视频'};
const CV_ICONS = {
  asset: '<path d="M12 15V4M7 9l5-5 5 5M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
  library: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  text: '<path d="M5 6h14M5 12h14M5 18h8"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  video: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M10 9l5 3-5 3z"/>',
  plan: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 16v4M17 18h4"/>',
  time: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  template: '<rect x="3" y="4" width="7" height="6" rx="1.5"/><rect x="14" y="14" width="7" height="6" rx="1.5"/><path d="M10 7h3a2 2 0 0 1 2 2v5"/>',
  open: ST_ICONS.open, download: ST_ICONS.download,
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4V4h11v1"/>',
  del: '<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>',
};
CV_TEMPLATES.forEach((tpl, i) => { CV_ICONS['tpl' + i] = tpl.icon; });
let cvDoc = {nodes: [], edges: []};
let cvRuns = {};                    // 节点 id -> {versions, cur, task, busy, started, error}
let cvView = {x: 0, y: 0, z: 1};
let cvSel = null;                   // {kind:'node'|'edge', id}
let cvUndo = [], cvRedo = [], cvUndoKey = '';
let cvReady = null, cvSaveTimer = 0, cvPolling = false, cvMenuDo = [], cvMapOn = false;
let cvPanelSig = '', cvFileDo = null;
const cvEls = new Map();            // 节点 id -> {sig, el}
const cvBlobs = new Map();          // 素材 id -> {blob, url}
const cvTabs = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('muse2api_canvas');

const cvId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const cvNode = id => cvDoc.nodes.find(n => n.id === id);
const cvRun = id => cvRuns[id] || (cvRuns[id] = {versions: [], cur: 0});
const cvIcon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${CV_ICONS[name]}</svg>`;
const cvStageBox = () => $('cvStage').getBoundingClientRect();
const cvToWorld = (x, y) => { const b = cvStageBox(); return {x: (x - b.left - cvView.x) / cvView.z, y: (y - b.top - cvView.y) / cvView.z}; };
const cvCenter = () => { const b = cvStageBox(); return cvToWorld(b.left + b.width / 2 - CV_W * cvView.z / 2, b.top + b.height / 3); };

/* ---------- 本机存储 ---------- */
const cvDb = () => cvDb.p || (cvDb.p = new Promise((resolve, reject) => {
  const r = indexedDB.open('muse2api_canvas', 1);
  r.onupgradeneeded = () => { r.result.createObjectStore('board'); r.result.createObjectStore('blobs'); };
  r.onsuccess = () => resolve(r.result);
  r.onerror = () => reject(r.error);
}));
async function cvStore(store, mode, work){
  const tx = (await cvDb()).transaction(store, mode);
  const req = work(tx.objectStore(store));
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = tx.onabort = () => reject(tx.error);
  });
}
async function cvSaveNow(){
  if (!cvSaveTimer) return;
  clearTimeout(cvSaveTimer); cvSaveTimer = 0;
  const runs = {};
  for (const n of cvDoc.nodes) if (cvRuns[n.id]) runs[n.id] = cvRuns[n.id];
  try{
    await cvStore('board', 'readwrite', s => s.put({doc: cvDoc, runs, view: cvView}, 'main'));
    cvTabs?.postMessage('saved');
  }catch(e){ toast('画布保存失败，请检查浏览器的存储空间', 'bad'); }
}
function cvSave(){ clearTimeout(cvSaveTimer); cvSaveTimer = setTimeout(cvSaveNow, 250); }

/* 没改过的模板提示词跟随当前界面语言；用户改过的保持原样 */
function cvLocalizePrompts(){
  const known = new Map(CV_TEMPLATES.flatMap(tpl => tpl.nodes).filter(n => n.prompt)
    .flatMap(({prompt}) => [prompt, I18N_EN[prompt], I18N_VI_UI[prompt]].map(text => [text, prompt])));
  for (const node of cvDoc.nodes) if (known.has(node.prompt)) node.prompt = t(known.get(node.prompt));
}
async function cvReadBoard(keepView){
  const saved = await cvStore('board', 'readonly', s => s.get('main'));
  for (const id of await cvStore('blobs', 'readonly', s => s.getAllKeys())){
    if (cvBlobs.has(id)) continue;
    const blob = await cvStore('blobs', 'readonly', s => s.get(id));
    if (blob) cvBlobs.set(id, {blob, url: URL.createObjectURL(blob)});
  }
  if (!saved) return;
  cvDoc = saved.doc;
  const local = cvRuns;             // 文本生成没有任务编号，只有发起它的页面知道结果
  cvRuns = saved.runs;
  for (const [id, run] of Object.entries(cvRuns)){
    if (!run.busy || run.task) continue;
    if (local[id]?.busy) cvRuns[id] = local[id];
    else if (!keepView) Object.assign(run, {busy: false, error: '页面已刷新，请重新生成'});
  }
  if (!keepView){ cvView = saved.view; cvLocalizePrompts(); }
  cvUndo = []; cvRedo = []; cvUndoKey = '';
}

/* 打开画布页时调用；素材文件只在首次载入时清理，保证撤销期间仍能找回 */
function loadCanvas(){
  cvReady = cvReady || (async () => {
    try{
      await cvReadBoard(false);
      const used = new Set(cvDoc.nodes.map(n => n.media?.blob));
      for (const id of cvBlobs.keys()) if (!used.has(id)){
        URL.revokeObjectURL(cvBlobs.get(id).url);
        cvBlobs.delete(id);
        await cvStore('blobs', 'readwrite', s => s.delete(id));
      }
    }catch(e){ toast('浏览器不允许本地存储，画布不会被保存', 'warn'); }
  })();
  return cvReady.then(() => { cvRender(); cvPoll(); });
}
cvTabs?.addEventListener('message', async () => {
  if (!cvReady) return;
  await cvReady;
  await cvReadBoard(true);
  if (cvSel && !(cvNode(cvSel.id) || cvDoc.edges.some(e => e.id === cvSel.id))) cvSel = null;
  cvPanelSig = '';
  cvRender();
});

/* ---------- 撤销 ---------- */
function cvMark(key = ''){            // 在修改 cvDoc 之前调用；相同的 key 连续修改只记一次
  if (key && key === cvUndoKey) return;
  cvUndoKey = key;
  cvUndo.push(JSON.stringify(cvDoc));
  if (cvUndo.length > 80) cvUndo.shift();
  cvRedo = [];
}
function cvStep(from, to){
  if (!from.length) return;
  to.push(JSON.stringify(cvDoc));
  cvDoc = JSON.parse(from.pop());
  cvUndoKey = '';
  cvSel = cvSel && cvNode(cvSel.id) ? cvSel : null;
  cvPanelSig = '';
  cvChanged();
}
function cvChanged(){ cvRender(); cvSave(); }

/* ---------- 节点与连线 ---------- */
function cvMediaUrl(m){ return m.blob ? cvBlobs.get(m.blob)?.url || '' : '/v1/media/' + encodeURIComponent(m.name); }
function cvMediaOf(node){
  const m = node.type === 'asset' ? node.media : cvRuns[node.id]?.versions[cvRuns[node.id].cur];
  return m ? {...m, url: cvMediaUrl(m)} : null;
}
const cvKindOf = node => node.type === 'asset' ? node.media?.kind || node.want : node.type;

/* 连入节点的素材（带 @标记，编号规则与服务端一致）和文本 */
function cvInputs(node){
  const list = cvDoc.edges.filter(e => e.to === node.id).map(edge => {
    const src = cvNode(edge.from);
    return {edge, src, kind: cvKindOf(src), media: cvMediaOf(src)};
  });
  const refs = list.filter(i => i.kind !== 'text');
  refs.forEach((r, i) => { r.tag = stTagAt(refs.map(x => x.kind), i); });
  return {refs, texts: list.filter(i => i.kind === 'text')};
}

function cvLinkError(from, to){
  const src = cvNode(from), dst = cvNode(to);
  if (!src || !dst || from === to || dst.type === 'asset') return '不能连接到这个节点';
  if (cvDoc.edges.some(e => e.from === from && e.to === to)) return '这两个节点已经连接';
  const reaches = id => id === from || cvDoc.edges.some(e => e.from === id && reaches(e.to));
  if (reaches(to)) return '不能连成循环';
  const kind = cvKindOf(src);
  if (dst.type === 'text' && kind !== 'text' && kind !== 'image') return '文本节点只能参考图片和文本';
  if (kind !== 'text' && cvInputs(dst).refs.length >= ST_MAX_REFS) return '参考素材最多 10 个';
  return '';
}
/* 调用前先 cvMark() */
function cvLink(from, to){
  const error = cvLinkError(from, to);
  if (error) toast(error, 'warn');
  else cvDoc.edges.push({id: cvId(), from, to});
}
/* 断开的素材仍留着标记，编号排到最后；下一个接上的同类素材正好用这个编号，换素材不必改提示词 */
function cvFreeTag(text, tag, count){
  const [, name, digits] = tag.match(/^@(\D+)(\d+)$/), freed = Number(digits), find = new RegExp('@' + name + '(\\d+)', 'gi');
  const last = Math.max(count, ...[...text.matchAll(find)].map(m => Number(m[1])));
  return text.replace(find, (all, n) => '@' + name + (Number(n) === freed ? last : Number(n) > freed ? n - 1 : n));
}
function cvUnlink(edgeId){
  const edge = cvDoc.edges.find(e => e.id === edgeId);
  const node = cvNode(edge.to), {refs} = cvInputs(node), ref = refs.find(r => r.edge.id === edgeId);
  if (ref) node.prompt = cvFreeTag(node.prompt, ref.tag, refs.filter(r => r.kind === ref.kind).length);
  cvDoc.edges = cvDoc.edges.filter(e => e.id !== edgeId);
  cvPanelSig = '';
}

function cvMake(type, at, more = {}){
  const node = {id: cvId(), type, x: Math.round(at.x), y: Math.round(at.y),
    no: 1 + Math.max(0, ...cvDoc.nodes.filter(n => n.type === type).map(n => n.no)), ...more};
  if (type !== 'asset') node.prompt = node.prompt || '';
  if (type === 'text') node.text = node.text || '';
  if (type === 'image') Object.assign(node, {ratio: node.ratio || '1:1', keep: true});
  if (type === 'video') Object.assign(node, {ratio: node.ratio || '16:9', duration: node.duration || 6, mode: ''});
  const under = n => n.y + cvBox(n).h + CV_HEAD + 20;
  for (let hit; hit = cvDoc.nodes.find(n => Math.abs(n.x - node.x) < CV_W && node.y < under(n) && n.y < node.y + 240);) node.y = Math.round(under(hit));
  cvDoc.nodes.push(node);
  return node;
}
function cvSelect(kind, id){
  cvSel = id ? {kind, id} : null;
  cvRender();
}
/* 新节点不在可视范围内时移动画布 */
function cvReveal(node){
  const b = cvStageBox(), x = cvView.x + node.x * cvView.z, y = cvView.y + node.y * cvView.z;
  const right = b.width - (CV_W * cvView.z + 80), bottom = b.height - 460;
  if (x > right || x < 20) cvView.x += Math.max(20, right) / (x < 20 ? 1 : 1.6) - x;
  if (y > bottom || y < 50) cvView.y += Math.max(50, bottom / 2) - y;
}
/* link: {from} 或 {to}，新建后立即连线 */
function cvAddNode(type, at, link = {}){
  cvMark();
  const node = cvMake(type, at);
  if (link.from) cvLink(link.from, node.id);
  if (link.to) cvLink(node.id, link.to);
  cvReveal(node);
  cvSel = {kind: 'node', id: node.id};
  cvChanged();
  $('cvPanel').querySelector('textarea')?.focus({preventScroll: true});
}
function cvDelete(){
  if (!cvSel) return;
  const {kind, id} = cvSel;
  cvMark();
  if (kind === 'edge') cvUnlink(id);
  else {
    cvDoc.edges.filter(e => e.from === id || e.to === id).forEach(e => cvUnlink(e.id));
    cvDoc.nodes = cvDoc.nodes.filter(n => n.id !== id);
  }
  cvSel = null;
  cvChanged();
}
function cvDuplicate(id){
  const src = cvNode(id);
  cvMark();
  const copy = cvMake(src.type, src);
  Object.assign(copy, {...JSON.parse(JSON.stringify(src)), id: copy.id, x: copy.x, y: copy.y, no: copy.no});
  cvDoc.edges.filter(e => e.to === id).forEach(e => cvLink(e.from, copy.id));
  cvReveal(copy);
  cvSel = {kind: 'node', id: copy.id};
  cvChanged();
}
/* [[分组, [[模板, 序号], …]], …] */
function cvTemplateGroups(){
  const groups = new Map();
  CV_TEMPLATES.forEach((tpl, i) => groups.set(tpl.group, [...groups.get(tpl.group) || [], [tpl, i]]));
  return [...groups];
}
/* 模板缩略图：按真实的节点和连线画一张小图，成品节点填亮，里面是模板图标 */
function cvTemplateArt({nodes, icon}){
  const boxes = nodes.map((n, i) => {
    const r = n.type === 'text' ? 1.2 : stRatioOf(n.ratio) || 4 / 3, w = 84 * Math.min(1, r), h = w / r;
    return {x: (n.col ?? i) * 132 + 42 - w / 2, y: (n.row || 0) * 100 - h / 2, w, h, n};
  });
  const used = new Set(nodes.flatMap(n => n.from || [])), wires = [], done = boxes.filter((b, i) => !used.has(i));
  for (const b of boxes) for (const i of b.n.from || []){
    const a = boxes[i], x = a.x + a.w, y = a.y + a.h / 2, y2 = b.y + b.h / 2, mid = (x + b.x) / 2;
    wires.push(`<path class="wire" d="M${x},${y}C${mid},${y} ${mid},${y2} ${b.x},${y2}"/>`);
  }
  const left = Math.min(...boxes.map(b => b.x)), top = Math.min(...boxes.map(b => b.y));
  const w = Math.max(...boxes.map(b => b.x + b.w)) - left, h = Math.max(...boxes.map(b => b.y + b.h)) - top;
  const vw = Math.max(330, w + 40, (h + 36) * 1.9), vh = vw / 1.9;
  const put = (body, b, size) => `<svg x="${b.x + (b.w - size) / 2}" y="${b.y + (b.h - size) / 2}" width="${size}" height="${size}" viewBox="0 0 24 24">${body}</svg>`;
  return `<svg class="tpl-art" viewBox="${left - (vw - w) / 2} ${top - (vh - h) / 2} ${vw} ${vh}" aria-hidden="true">${wires.join('')}${boxes.map(b =>
    `<g class="${done.includes(b) ? 'done' : b.n.type}"><rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="11"/>${
      b === done[0] ? put(icon, b, 36) : done.includes(b) ? '' : put(CV_ICONS[b.n.type], b, 26)}</g>`).join('')}</svg>`;
}
function cvTemplateCard(tpl, i){
  const count = type => tpl.nodes.filter(n => n.type === type).length;
  const bits = [['asset', n => `需要 ${n} 张照片`], ['image', n => `生成 ${n} 张图`], ['video', n => `${n} 段视频`]]
    .filter(([type]) => count(type)).map(([type, say]) => `<span>${say(count(type))}</span>`).join('');
  return `<button type="button" class="tpl" data-cv-template="${i}">${cvTemplateArt(tpl)}<b>${tpl.name}</b><small>${bits}</small></button>`;
}
const cvUseTemplate = index => cvPlace(CV_TEMPLATES[index].nodes.map(n => ({...n, prompt: t(n.prompt || '')})));
/* 按模板格式放入一组节点并连线，返回新节点 */
function cvPlace(specs){
  cvMark();
  const boxes = cvDoc.nodes.map(cvBox), made = [];
  // 画布已有内容时放在最下方
  const at = boxes.length
    ? {x: Math.min(...boxes.map(b => b.x)), y: Math.max(...boxes.map(b => b.y + b.h)) + 120 - Math.min(0, ...specs.map(n => n.row || 0)) * CV_ROW}
    : cvCenter();
  for (const {from = [], col = made.length, row = 0, ...spec} of specs){
    const node = cvMake(spec.type, {x: at.x + col * (CV_W + CV_GAP), y: at.y + row * CV_ROW}, spec);
    from.forEach(i => cvLink(made[i].id, node.id));
    made.push(node);
  }
  cvSel = null;
  cvRender();
  cvFit(made);
  cvSave();
  return made;
}

/* ---------- 素材 ---------- */
function cvKeepFile(file){
  const id = cvId();
  cvBlobs.set(id, {blob: file, url: URL.createObjectURL(file)});
  cvStore('blobs', 'readwrite', s => s.put(file, id)).catch(() => toast('画布保存失败，请检查浏览器的存储空间', 'bad'));
  return {kind: stFileKind(file), name: file.name, blob: id};
}
async function cvAddFiles(files, at, {to, into} = {}){
  const items = [];
  for (const file of files){
    const kind = stCheckFile(file);
    if (!kind) continue;
    if (into && cvNode(into)?.want !== kind){ toast('这里需要一张图片', 'warn'); continue; }
    items.push(cvKeepFile(file));
    if (into) break;
  }
  cvPlaceMedia(items, at, {to, into});
}
function cvPlaceMedia(items, at, {to, into} = {}){
  if (!items.length || into && !cvNode(into)) return;
  cvMark();
  let node;
  for (const media of items){
    if (into){ node = cvNode(into); node.media = media; }
    else {
      node = cvMake('asset', at, {media});
      if (to) cvLink(node.id, to);
    }
  }
  cvReveal(node);
  if (!to) cvSel = {kind: 'node', id: node.id};
  cvChanged();
}
function cvPickFiles(at, opts){
  cvFileDo = files => cvAddFiles(files, at, opts);
  $('cvFile').click();
}
function cvPickLibrary(at, opts = {}){
  stOpenLibrary(({name, kind}) => {
    if (opts.into && cvNode(opts.into)?.want !== kind) return toast('这里需要一张图片', 'warn');
    cvPlaceMedia([{kind, name}], at, opts);
  });
}

/* ---------- 生成 ---------- */
async function cvGenerate(id){
  const node = cvNode(id), run = cvRun(id);
  if (run.busy) return;
  const {refs, texts} = cvInputs(node);
  if (refs.some(r => !r.media) || texts.some(i => !i.src.text.trim())) return toast('上游节点还没有内容，请先完成它', 'warn');
  const prompt = [node.prompt, ...texts.map(i => i.src.text)].map(s => s.trim()).filter(Boolean).join('\n\n');
  if (!prompt) return toast('请输入提示词', 'warn');
  const missing = stMissingTag(prompt, refs.map(r => r.tag));
  if (missing) return toast(`提示词里的 ${missing} 没有对应的素材`, 'warn');
  const body = {prompt, size: node.ratio};
  if (node.type === 'video'){
    if (!$('cvPanel').reportValidity()) return;
    body.duration = node.duration;
    if (node.mode && refs.some(r => r.kind === 'video')) body.video_mode = node.mode;
  } else if (refs.some(r => r.kind === 'image')) body.keep_text_logo = node.keep;

  Object.assign(run, {busy: true, error: '', task: '', started: Date.now()});
  cvChanged();
  try{
    const blobs = await Promise.all(refs.map(async r => {
      if (r.media.blob && cvBlobs.has(r.media.blob)) return cvBlobs.get(r.media.blob).blob;
      const res = await fetch(r.media.url);
      if (!r.media.url || !res.ok) throw new Error('参考素材已被删除，请重新选择');
      return res.blob();
    }));
    if (stTooBig(blobs)) throw new Error('参考素材合计不能超过 100 MB');
    const urls = await Promise.all(node.model ? refs.map(r => planPhotoUrl(r.media)) : blobs.map(stDataUrl));
    if (node.type === 'text'){
      const content = [{type: 'text', text: prompt + '\n\n' + t('只输出最终内容，不要解释。')},
        ...urls.map(url => ({type: 'image_url', image_url: {url}}))];
      const d = node.model
        ? await api('/admin/canvas/text', {method: 'POST', body: JSON.stringify({provider: node.model, prompt, images: urls})})
        : await api('/v1/chat/completions', {method: 'POST',
          body: JSON.stringify({model: 'muse-spark', messages: [{role: 'user', content}]})});
      const text = (node.model ? d.text : d.choices?.[0]?.message?.content || '').trim();
      if (!text) throw new Error('没有收到回复，请重试');
      const target = cvNode(id);
      if (target){ cvMark(); target.text = text; }
      Object.assign(cvRun(id), {busy: false});
    } else {
      if (urls.length) body.images = urls;
      const task = await api(node.type === 'video' ? '/v1/videos' : '/v1/images/tasks', {method: 'POST', body: JSON.stringify(body)});
      Object.assign(cvRun(id), {busy: true, task: task.id, type: node.type});
      loadStatus();
    }
  }catch(e){ Object.assign(cvRun(id), {busy: false, error: e.message}); }
  cvQueueNext();
  cvChanged();
}

/* 一次生成后面的所有步骤：按连线顺序，上一步完成后自动开始下一步 */
const cvQueue = new Set();
const cvDone = node => node.type === 'text' ? !!node.text.trim() : !!cvMediaOf(node);
const cvTodo = ids => ids.filter(x => cvNode(x) && !cvDone(cvNode(x)) && !cvRuns[x]?.busy && !cvQueue.has(x) && cvNode(x).type !== 'asset');
function cvPending(id){
  const found = new Set([id]);
  for (const from of found) for (const e of cvDoc.edges) if (e.from === from) found.add(e.to);
  return cvTodo([...found]);
}
const cvRunAll = id => cvRunMany(cvPending(id));
/* 生成这个节点所需的全部节点：自己和前面还没完成的步骤 */
function cvNeeds(id){
  const need = new Set([id]);
  for (const to of need) for (const e of cvDoc.edges) if (e.to === to && !cvDone(cvNode(e.from))) need.add(e.from);
  return [...need];
}
/* 画布上还有多个节点没有成品时，在底部显示「全部生成」 */
let cvAllIds = [];
function cvShowAll(){
  const waiting = cvTodo(cvDoc.nodes.map(n => n.id)).filter(id => cvHasPrompt(cvNode(id)));
  const missing = new Set();
  cvAllIds = waiting.filter(id => {
    const stuck = cvNeeds(id).map(cvNode).filter(n => n.type === 'asset' || !cvHasPrompt(n));
    stuck.filter(n => n.type === 'asset').forEach(n => missing.add(n.id));
    return !stuck.length;
  });
  const ready = cvAllIds.length > 1;
  $('cvAllBar').hidden = !ready && !(missing.size && waiting.length > 1);
  $('cvAllText').textContent = t(ready ? `有 ${cvAllIds.length} 个节点待生成` : `还差 ${missing.size} 张照片，补上后就能全部生成`);
  $('cvAllRun').disabled = !ready;
}
function cvRunMany(ids){
  const todo = cvTodo(ids);
  if (!todo.length) return toast('后面的步骤都已经有成品', 'warn');
  for (const x of todo){ cvQueue.add(x); cvRun(x).error = ''; }
  cvQueueNext();
  cvChanged();
}
function cvQueueNext(){
  let size;
  do {
    size = cvQueue.size;
    for (const id of cvQueue){
      const node = cvNode(id);
      const sources = node ? cvDoc.edges.filter(e => e.to === id).map(e => cvNode(e.from)) : [];
      const ready = sources.every(cvDone);
      if (!ready && sources.every(n => cvDone(n) || cvQueue.has(n.id) || cvRuns[n.id]?.busy)) continue;
      cvQueue.delete(id);
      if (!node || cvDone(node)) continue;
      if (ready) cvGenerate(id);
      else if (sources.some(n => n.type === 'asset' && !cvDone(n))) toast('上游节点还没有内容，请先完成它', 'warn');
    }
  } while (cvQueue.size !== size);
}

async function cvPoll(){
  const running = Object.entries(cvRuns).filter(([, run]) => run.busy && run.task);
  if (cvPolling || document.hidden || !running.length) return;
  cvPolling = true;
  let changed = false;
  await Promise.all(running.map(async ([id, {task, type}]) => {
    let done;
    try{
      const d = await api((type === 'video' ? '/v1/videos/' : '/v1/images/tasks/') + encodeURIComponent(task));
      const status = _normTaskStatus(d.status);
      const media = status === 'succeeded' ? stMediaOf({...d, kind: type}) : null;
      if (media) done = {media: {kind: type, name: media.name}};
      else if (status === 'failed' || status === 'succeeded') done = {error: d.error || '生成失败'};
    }catch(e){
      if (/不存在/.test(e.message)) done = {error: '任务记录已被删除，请重新生成'};
      // 其余多为网络或重启造成的短暂失败，下次继续查询
    }
    const run = cvRuns[id];           // 等待期间其他标签页可能已更新画布
    if (!done || !run || run.task !== task) return;
    Object.assign(run, {busy: false, task: '', error: done.error || ''});
    if (done.media) run.cur = run.versions.push(done.media) - 1;
    changed = true;
  }));
  cvPolling = false;
  if (changed){ cvQueueNext(); cvChanged(); loadStatus(); }
}

/* ---------- 渲染 ---------- */
function cvNodeHtml(node){
  const run = cvRuns[node.id] || {versions: [], cur: 0}, media = cvMediaOf(node), kind = cvKindOf(node);
  const act = (name, tip) => `<button type="button" data-cv-act="${name}" title="${tip}" aria-label="${tip}">${cvIcon(name)}</button>`;
  let body;
  if (node.type === 'text') body = `<textarea data-cv-text data-no-i18n aria-label="${t('文本内容')}" placeholder="${t('直接输入，或在下方让 AI 来写')}"></textarea>`;
  else if (!media) body = node.type === 'asset'
    ? `<div class="cv-fill">${node.label ? `<b>${esc(node.label)}</b>` : ''}<button type="button" class="ghost mini" data-cv-act="upload">上传图片</button>
       <button type="button" class="ghost mini" data-cv-act="library">从媒体库选择</button></div>`
    : cvIcon(node.type).replace('<svg', '<svg class="cv-ph"');
  else if (media.kind === 'audio') body = `<audio controls preload="metadata" src="${esc(media.url)}"></audio>`;
  else if (media.kind === 'image') body = `<img src="${esc(media.url)}" alt="" draggable="false">`;
  else body = (media.blob ? `<video src="${esc(media.url)}" muted playsinline preload="metadata"></video>`
    : `<img src="${esc(media.url)}/thumbnail" alt="" draggable="false" onerror="this.hidden=true">`)
    + '<button type="button" class="cv-play" data-cv-act="open" title="播放视频" aria-label="播放视频">▶</button>';
  const ratio = node.ratio ? `aspect-ratio:${node.ratio.replace(':', '/')}` : !media && node.type === 'asset' ? 'aspect-ratio:4/3'
    : kind === 'video' ? 'aspect-ratio:16/9' : '';
  const vers = run.versions.length > 1 && !run.busy ? `<div class="cv-vers"><button type="button" data-cv-act="prev" title="上一个版本" aria-label="上一个版本">‹</button>
    <span data-no-i18n>${run.cur + 1}/${run.versions.length}</span><button type="button" data-cv-act="next" title="下一个版本" aria-label="下一个版本">›</button></div>` : '';
  return `<div class="cv-node-head"><span class="cv-node-ic">${cvIcon(node.type)}</span><span class="cv-node-name"><span>${CV_NAMES[node.type]}</span> <span data-no-i18n>${node.no}${node.media ? ' · ' + esc(node.media.name) : ''}</span>${node.label && node.type !== 'asset' ? ` · <span>${esc(node.label)}</span>` : ''}</span>
      <span class="cv-node-acts">${media && media.kind !== 'audio' ? act('open', media.kind === 'video' ? '播放视频' : '打开') : ''}
        ${media ? `<a href="${esc(media.url)}" download="${esc(media.name)}" title="下载" aria-label="下载">${cvIcon('download')}</a>` : ''}
        ${act('copy', '创建副本')}${act('del', '删除节点')}</span></div>
    <div class="cv-body" style="${ratio}">${body}${vers}
      ${run.busy ? '<div class="cv-state is-busy" role="status"><span>生成中</span> <span data-cv-elapsed data-no-i18n></span><div class="job-bar"></div></div>'
        : cvQueue.has(node.id) ? '<div class="cv-state" role="status">排队中</div>' : ''}${media && cvAskAll(node) ? '<button type="button" class="cv-all" data-cv-act="all">生成后面的所有步骤</button>' : ''}${
        cvCanMake(node) ? `<button type="button" class="cv-all cv-make" data-cv-act="make">${CV_MAKE[node.type]}</button>` : ''}</div>
    ${run.error ? `<div class="cv-fail" role="alert" data-mt>${esc(run.error)}</div>` : ''}
    ${node.type === 'asset' ? '' : '<button type="button" class="cv-dot in" data-cv-dot="in" title="添加参考" aria-label="添加参考"></button>'}
    <button type="button" class="cv-dot out" data-cv-dot="out" title="用它继续创作" aria-label="用它继续创作"></button>`;
}

const CV_MAKE = {text: '生成文本', image: '生成图片', video: '生成视频'};
const cvHasPrompt = node => !!(node.prompt.trim() || cvDoc.edges.some(e => e.to === node.id && cvNode(e.from).type === 'text'));
/* 已经有提示词、还没有成品的节点直接显示生成按钮；文本节点里已有文字时由样式隐藏，避免打字时重建输入框 */
const cvCanMake = node => node.type !== 'asset' && !cvRuns[node.id]?.busy && !cvQueue.has(node.id) && (node.type === 'text' || !cvMediaOf(node))
  && cvHasPrompt(node);
const cvAskAll = node => node.type === 'asset' && cvPending(node.id).length > 1;
/* 成品没变时沿用已经读好的图片或视频，避免闪一下 */
function cvFillNode(el, node){
  const shown = () => el.querySelector('.cv-body>:is(img,video)'), old = shown();
  el.innerHTML = cvNodeHtml(node);
  if (old && shown()?.src === old.src) shown().replaceWith(old);
}
const cvResize = new ResizeObserver(() => { cvDrawEdges(); cvPlacePanel(); });
function cvRender(){
  if (!$('tab-canvas').classList.contains('active')) return;
  const ids = new Set(cvDoc.nodes.map(n => n.id));
  for (const [id, c] of cvEls) if (!ids.has(id)){
    cvResize.unobserve(c.el);
    cvEls.delete(id);
    c.el.classList.add('is-leaving');
    setTimeout(() => c.el.remove(), 140);
  }
  for (const node of cvDoc.nodes){
    const run = cvRuns[node.id];
    const sig = JSON.stringify([node.media, node.ratio, run?.versions.length, run?.cur, run?.busy, run?.error, cvQueue.has(node.id), cvAskAll(node), cvCanMake(node)]);
    let c = cvEls.get(node.id);
    if (!c){
      const el = document.createElement('div');
      el.className = 'cv-node';
      el.dataset.id = node.id;
      el.tabIndex = 0;
      $('cvNodes').append(el);
      cvEls.set(node.id, c = {el});
      cvResize.observe(el);
    }
    if (c.sig !== sig){ c.sig = sig; cvFillNode(c.el, node); }
    const box = c.el.querySelector('[data-cv-text]');
    if (box && box.value !== node.text) box.value = node.text;
    c.el.classList.toggle('is-tall', ['9:16', '3:4'].includes(node.ratio));
    c.el.classList.toggle('on', cvSel?.id === node.id);
    c.el.classList.toggle('is-busy', !!run?.busy);
    c.el.style.transform = `translate(${node.x}px,${node.y}px)`;
  }
  $('cvEmpty').hidden = cvDoc.nodes.length > 0;
  $('cvNoAccount').hidden = authOK !== true || accounts.some(a => a.enabled);
  document.querySelector('[data-cv-cmd=undo]').disabled = !cvUndo.length;
  document.querySelector('[data-cv-cmd=redo]').disabled = !cvRedo.length;
  document.querySelector('[data-cv-cmd=clear]').disabled = !cvDoc.nodes.length;
  cvRenderPanel();
  cvShowAll();
  cvMove();
  cvTick();
}
/* 点按钮缩放、定位时，数据立即更新，画面平滑地移过去；之后的平移或滚轮会直接接管 */
let cvFlying = [];
function cvFly(change){
  const parts = [$('cvWorld'), $('cvStage')];
  const look = () => parts.map(el => { const s = getComputedStyle(el); return {transform: s.transform, backgroundSize: s.backgroundSize, backgroundPosition: s.backgroundPosition}; });
  const from = look();
  change();
  if (calm.matches) return;
  const to = look();
  cvFlying = parts.map((el, i) => el.animate([from[i], to[i]], {duration: 240, easing: EASE_OUT}));
}
/* 只更新位置，不重建内容：平移、缩放、拖动时调用 */
function cvMove(){
  cvFlying.forEach(a => a.cancel());
  cvFlying = [];
  const {x, y, z} = cvView, dot = 24 * z;
  $('cvWorld').style.transform = `translate(${x}px,${y}px) scale(${z})`;
  $('cvStage').style.backgroundSize = `${dot}px ${dot}px`;
  $('cvStage').style.backgroundPosition = `${x}px ${y}px`;
  $('cvZoomTxt').textContent = Math.round(z * 100) + '%';
  cvDrawEdges();
  cvPlacePanel();
  cvDrawMap();
}
const cvBox = node => { const el = cvEls.get(node.id)?.el; return {x: node.x, y: node.y, w: el?.offsetWidth || CV_W, h: el?.offsetHeight || 200}; };
const cvCurve = (a, b) => { const d = Math.max(40, Math.abs(b.x - a.x) / 2); return `M${a.x},${a.y}C${a.x + d},${a.y} ${b.x - d},${b.y} ${b.x},${b.y}`; };
function cvAnchor(id, side){ const b = cvBox(cvNode(id)); return {x: side === 'out' ? b.x + b.w : b.x, y: b.y + b.h / 2}; }
let cvWire = null;                  // 正在拖出的连线 {a, b}
function cvDrawEdges(){
  $('cvEdges').innerHTML = cvDoc.edges.map(e => {
    const d = cvCurve(cvAnchor(e.from, 'out'), cvAnchor(e.to, 'in'));
    const on = cvSel && [e.id, e.from, e.to].includes(cvSel.id);
    return `<path class="hit" data-edge="${e.id}" d="${d}"/><path class="${cvRuns[e.to]?.busy ? 'busy' : on ? 'on' : ''}" d="${d}"/>`;
  }).join('') + (cvWire ? `<path class="on" d="${cvCurve(cvWire.a, cvWire.b)}"/>` : '');
}
function cvBounds(nodes = cvDoc.nodes){
  const boxes = nodes.map(cvBox);
  const x = Math.min(...boxes.map(b => b.x)), y = Math.min(...boxes.map(b => b.y)) - CV_HEAD;
  return {x, y, w: Math.max(...boxes.map(b => b.x + b.w)) - x, h: Math.max(...boxes.map(b => b.y + b.h)) - y};
}
function cvDrawMap(){
  const map = $('cvMap');
  const off = !cvMapOn || !cvDoc.nodes.length;
  map.toggleAttribute('hidden', off);   // SVG 元素没有 hidden 属性接口
  if (off) return;
  const s = cvStageBox(), v = {x: -cvView.x / cvView.z, y: -cvView.y / cvView.z, w: s.width / cvView.z, h: s.height / cvView.z}, b = cvBounds();
  const x = Math.min(b.x, v.x), y = Math.min(b.y, v.y), w = Math.max(b.x + b.w, v.x + v.w) - x, h = Math.max(b.y + b.h, v.y + v.h) - y;
  map.setAttribute('viewBox', `${x - w * .04} ${y - h * .04} ${w * 1.08} ${h * 1.08}`);
  const rect = (r, cls) => `<rect class="${cls}" x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}"/>`;
  map.innerHTML = cvDoc.nodes.map(n => rect(cvBox(n), cvSel?.id === n.id ? 'on' : '')).join('') + rect(v, 'view');
}
function cvZoom(z, cx, cy){
  const b = cvStageBox();
  cx = cx ?? b.left + b.width / 2; cy = cy ?? b.top + b.height / 2;
  z = Math.min(2, Math.max(.15, z));
  const p = cvToWorld(cx, cy);
  cvView = {z, x: cx - b.left - p.x * z, y: cy - b.top - p.y * z};
  cvMove();
  cvSave();
}
function cvFit(nodes = cvDoc.nodes){
  if (!nodes.length) return;
  const s = cvStageBox(), b = cvBounds(nodes);
  const z = Math.min(1, Math.max(.15, Math.min((s.width - 150) / b.w, (s.height - 130) / b.h)));
  cvView = {z, x: (s.width - b.w * z) / 2 - b.x * z, y: (s.height - b.h * z) / 2 - b.y * z};
  cvMove();
  cvSave();
}
function cvTick(){
  for (const [id, {el}] of cvEls){
    const box = el.querySelector('[data-cv-elapsed]');
    if (box) box.textContent = fmtSpan((Date.now() - cvRuns[id].started) / 1000);
  }
}

/* ---------- 参数面板 ---------- */
/* 文本节点可用的模型：Muse，以及「系统设置」里填好的服务 */
function cvTextModels(node){
  const names = ['claude', 'openai'].filter(name => planSettings?.[name].ready || node.model === name);
  return [['', 'Muse'], ...names.map(name => [name, esc(planSettings?.[name].model || name)]), ['setup', '添加或更换模型…']];
}
function cvRenderPanel(){
  const node = cvSel?.kind === 'node' ? cvNode(cvSel.id) : null, panel = $('cvPanel');
  panel.hidden = !node || node.type === 'asset';
  if (panel.hidden){ cvPanelSig = ''; return; }
  const {refs, texts} = cvInputs(node), busy = !!cvRuns[node.id]?.busy;
  const has = kind => refs.some(r => r.kind === kind);
  const models = node.type === 'text' ? cvTextModels(node) : [];
  const sig = JSON.stringify([node.id, busy, models, refs.map(r => [r.edge.id, r.tag, r.media?.url]), texts.map(i => i.edge.id)]);
  if (sig === cvPanelSig) return;
  cvPanelSig = sig;
  const chip = (edge, view, name, tag) => `<div class="studio-ref">
    <button type="button" class="ref-tag" ${tag ? `data-cv-tag="${tag}"` : 'disabled'}><span class="ref-view">${view}</span><span class="ref-name">${name}</span></button>
    <button type="button" class="ref-del" data-cv-cut="${edge.id}" title="断开连接" aria-label="断开连接">×</button></div>`;
  const view = ({kind, media}) => !media ? cvIcon(kind === 'audio' ? 'asset' : kind)
    : kind === 'image' ? `<img src="${esc(media.url)}" alt="">`
    : kind === 'audio' ? '♪' : media.blob ? `<video src="${esc(media.url)}" muted playsinline preload="metadata"></video>` : `<img src="${esc(media.url)}/thumbnail" alt="">`;
  const isVideo = node.type === 'video', options = (list, value) => list.map(([v, label]) => `<option value="${v}" ${v === value ? 'selected' : ''}>${label}</option>`).join('');
  panel.innerHTML = `<div class="cv-refs">${refs.map(r => chip(r.edge, view(r), r.tag, r.tag)).join('')}
      ${texts.map(i => chip(i.edge, cvIcon('text'), '文本')).join('')}
      <button type="button" class="ghost ref-add" data-cv-ref title="添加参考" aria-label="添加参考">+</button></div>
    <textarea data-cv-field="prompt" data-no-i18n rows="3" aria-label="${t('提示词')}" placeholder="${t(node.type === 'text' ? '想写什么？' : isVideo ? '描述镜头里发生的事；点击素材可插入标记' : '描述你想要的画面；点击素材可插入标记')}"></textarea>
    <div class="composer-bar">
      ${node.type === 'text' ? `<label class="chip" title="使用哪个模型">${cvIcon('plan')}<select data-cv-field="model" aria-label="使用哪个模型">${options(models, node.model || '')}</select></label>`
        : `<label class="chip" title="比例"><i class="ratio-ic"></i><select data-cv-field="ratio" aria-label="比例">${options(ST_RATIOS[node.type].map(r => [r, r]), node.ratio)}</select></label>`}
      ${isVideo ? `<label class="chip chip-time" title="时长(秒)">${cvIcon('time')}<input type="number" data-cv-field="duration" value="${node.duration}" min="4" max="30" step="1" required aria-label="时长(秒)">s</label>` : ''}
      ${isVideo && has('video') ? `<label class="chip" title="参考视频用途"><select data-cv-field="mode" aria-label="参考视频用途">${options([['', '按提示词理解'], ['edit', '修改参考视频'], ['extend', '接着参考视频往下拍']], node.mode)}</select></label>` : ''}
      ${node.type === 'image' && has('image') ? `<label class="studio-keep"><span class="switch"><input type="checkbox" data-cv-field="keep" ${node.keep ? 'checked' : ''}><span class="slider"></span></span><span>保留文字和 Logo</span></label>` : ''}
      <button type="submit" class="primary-lg" ${busy ? 'disabled' : ''}>${busy ? '生成中' : CV_MAKE[node.type]}</button>
    </div>`;
  panel.querySelector('textarea').value = node.prompt;
  if (node.ratio) stShowRatio(panel.querySelector('[data-cv-field=ratio]'));
}
/* 在节点的下、右、左、上四个位置里，选遮住节点最少的一个 */
function cvPlacePanel(){
  const panel = $('cvPanel');
  if (panel.hidden || !cvSel) return;
  const s = cvStageBox(), z = cvView.z, w = panel.offsetWidth, h = panel.offsetHeight, gap = 20, head = CV_HEAD * z;
  const onScreen = node => { const b = cvBox(node); return {x: cvView.x + b.x * z, y: cvView.y + b.y * z, w: b.w * z, h: b.h * z}; };
  const n = onScreen(cvNode(cvSel.id)), boxes = cvDoc.nodes.map(onScreen), mid = n.x + n.w / 2 - w / 2;
  const span = (a, aw, b, bw) => Math.max(0, Math.min(a + aw, b + bw) - Math.max(a, b));
  const spots = [[mid, n.y + n.h + gap], [n.x + n.w + 34, n.y], [n.x - w - 34, n.y], [mid, n.y - h - head - gap]].map(([x, y]) => {
    x = Math.max(12, Math.min(s.width - w - 76, x));
    y = Math.max(12, Math.min(s.height - h - 12, y));
    return {x, y, cover: boxes.reduce((sum, b) => sum + span(x, w, b.x, b.w) * span(y, h, b.y - head, b.h + head), 0)};
  });
  // 窄屏放不下时固定在底部，上方留给画布
  const best = s.width < 600 ? {x: 12, y: s.height - h - 12} : spots.reduce((a, b) => b.cover < a.cover ? b : a);
  panel.style.left = best.x + 'px';
  panel.style.top = best.y + 'px';
}

/* ---------- 菜单 ---------- */
/* before：菜单放在 x 的左边，用于贴着右侧的工具栏 */
function cvOpenMenu(x, y, items, before){
  const menu = $('cvMenu'), b = $('tab-canvas').getBoundingClientRect();
  cvMenuDo = items.map(i => i[2]);
  // 先翻译再测量宽度，菜单才不会超出边缘
  menu.innerHTML = items.map(([icon, label], i) => !icon ? `<div class="cv-menu-head" role="presentation">${t(label)}</div>` : `<button type="button" role="menuitem" data-cv-item="${i}">${cvIcon(icon)}<span>${t(label)}</span></button>`).join('');
  menu.hidden = false;
  if (before) x -= menu.offsetWidth;
  const left = Math.max(8, Math.min(x - b.left, b.width - menu.offsetWidth - 8)), top = Math.max(8, Math.min(y - b.top, b.height - menu.offsetHeight - 8));
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';
  menu.style.transformOrigin = before ? '100% 0' : `${x - b.left - left}px ${y - b.top - top}px`;
  menu.querySelector('button').focus({preventScroll: true});
}
function cvCloseMenu(){
  if ($('cvMenu').hidden) return;
  $('cvMenu').hidden = true;
  cvWire = null;
  cvDrawEdges();
}
/* link 为空是普通新建；{from} 从节点往后接；{to} 给节点添加参考 */
function cvAddMenu(x, y, at, link = {}, before = false){
  const make = type => [type, link.to ? CV_NAMES[type] : CV_MAKE[type], () => cvAddNode(type, at, link)];
  const src = link.from && cvKindOf(cvNode(link.from));
  const types = ['text', 'image', 'video'].filter(type =>
    !(type === 'text' && (src === 'video' || src === 'audio')) && !(type === 'video' && link.to && cvNode(link.to).type === 'text'));
  cvOpenMenu(x, y, [...(link.from || link.to ? [] : [['plan', '描述想法，自动搭好节点', planOpen]]), ...(link.from ? [] : [
    ['asset', '上传文件', () => cvPickFiles(at, link)],
    ['library', '从媒体库选择', () => cvPickLibrary(at, link)]]), ...types.map(make),
    ...(link.from || link.to ? [] : [['template', '使用模板', () => cvTemplateMenu(x, y, before)]])], before);
}
function cvTemplateMenu(x, y, before){
  cvOpenMenu(x, y, cvTemplateGroups().flatMap(([group, list]) =>
    [['', group], ...list.map(([tpl, i]) => ['tpl' + i, tpl.name, () => cvUseTemplate(i)])]), before);
}
const cvBeside = (id, side) => { const n = cvNode(id); return {x: n.x + (side === 'out' ? 1 : -1) * (CV_W + CV_GAP), y: n.y}; };
function cvDotMenu(id, side, x, y, at){ cvAddMenu(x, y, at || cvBeside(id, side), side === 'out' ? {from: id} : {to: id}); }

/* ---------- 指针操作 ---------- */
$('cvStage').addEventListener('pointerdown', e => {
  cvCloseMenu();
  if (e.button > 1 || !e.isPrimary || e.target.closest('.cv-empty')) return;
  const stage = $('cvStage'), dot = e.target.closest('[data-cv-dot]'), nodeEl = e.target.closest('.cv-node'), edge = e.target.closest('[data-edge]');
  const id = nodeEl?.dataset.id, start = {x: e.clientX, y: e.clientY}, view = {...cvView};
  if (e.target.closest('.cv-all')) return cvSelect();   // 直接生成时不打开面板，免得挡住旁边的节点
  if (id && !dot) cvSelect('node', id);
  if (!dot && e.target.closest('button,a,textarea,audio,.cv-fail')) return;
  if (!id){
    document.activeElement?.blur();
    cvSelect('edge', edge?.dataset.edge);
  }
  const node = id && cvNode(id), from = node && {x: node.x, y: node.y};
  let moved = false, target = null;
  const move = ev => {
    if (ev.pointerId !== e.pointerId) return;
    const dx = ev.clientX - start.x, dy = ev.clientY - start.y;
    if (!moved){
      if (Math.hypot(dx, dy) < 4) return;
      moved = true;
      stage.setPointerCapture(e.pointerId);
      if (node && !dot) cvMark();
      if (!node) stage.classList.add('is-pan');
    }
    if (dot){
      const side = dot.dataset.cvDot, p = cvToWorld(ev.clientX, ev.clientY), own = cvAnchor(id, side);
      cvWire = side === 'out' ? {a: own, b: p} : {a: p, b: own};
      target?.classList.remove('is-target');
      target = document.elementFromPoint(ev.clientX, ev.clientY)?.closest('.cv-node');
      if (target?.dataset.id === id) target = null;
      target?.classList.add('is-target');
      cvDrawEdges();
    } else if (node){
      node.x = Math.round(from.x + dx / cvView.z);
      node.y = Math.round(from.y + dy / cvView.z);
      nodeEl.style.transform = `translate(${node.x}px,${node.y}px)`;
      cvDrawEdges(); cvPlacePanel(); cvDrawMap();
    } else {
      cvView = {...view, x: view.x + dx, y: view.y + dy};
      cvMove();
    }
  };
  const end = ev => {
    if (ev.pointerId !== e.pointerId) return;
    for (const [type, fn] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) removeEventListener(type, fn);
    stage.classList.remove('is-pan');
    target?.classList.remove('is-target');
    if (ev.type === 'pointercancel'){ cvWire = null; return cvRender(); }
    if (dot && moved){
      const side = dot.dataset.cvDot;
      if (target){
        const pair = side === 'out' ? [id, target.dataset.id] : [target.dataset.id, id], error = cvLinkError(...pair);
        cvWire = null;
        if (error){ toast(error, 'warn'); return cvRender(); }
        cvMark();
        cvLink(...pair);
        cvSel = {kind: 'node', id: pair[1]};   // 接下来通常是给接收参考的节点写提示词
        cvChanged();
      } else {
        const p = cvToWorld(ev.clientX, ev.clientY);
        cvDotMenu(id, side, ev.clientX, ev.clientY, {x: side === 'out' ? p.x : p.x - CV_W, y: p.y - 90});
      }
    } else if (moved) cvChanged();
  };
  for (const [type, fn] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) addEventListener(type, fn);
});
$('cvStage').addEventListener('wheel', e => {
  // 正在编辑的文本框自己滚动；其余位置：滚动平移，捏合或按住 Ctrl/⌘ 缩放
  if (!e.ctrlKey && !e.metaKey && e.target === document.activeElement && e.target.matches('textarea')) return;
  if (e.target.closest('.cv-empty')) return;   // 模板列表自己滚动
  e.preventDefault();
  const unit = e.deltaMode === 1 ? 16 : 1;
  if (e.ctrlKey || e.metaKey) return cvZoom(cvView.z * Math.exp(-Math.max(-60, Math.min(60, e.deltaY * unit)) * .008), e.clientX, e.clientY);
  cvView.x -= (e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX) * unit;
  cvView.y -= (e.shiftKey && !e.deltaX ? 0 : e.deltaY) * unit;
  cvCloseMenu();
  cvMove();
  cvSave();
}, {passive: false});
$('cvStage').addEventListener('contextmenu', e => {
  if (e.target.closest('textarea,.cv-fail')) return;
  e.preventDefault();
  const id = e.target.closest('.cv-node')?.dataset.id, edge = e.target.closest('[data-edge]')?.dataset.edge;
  if (id || edge){
    cvSelect(id ? 'node' : 'edge', id || edge);
    return cvOpenMenu(e.clientX, e.clientY, [...(id && cvPending(id).length > 1 ? [['template', '生成后面的所有步骤', () => cvRunAll(id)]] : []),
      ...(id ? [['copy', '创建副本', () => cvDuplicate(id)]] : []), ['del', id ? '删除节点' : '断开连接', cvDelete]]);
  }
  cvAddMenu(e.clientX, e.clientY, cvToWorld(e.clientX, e.clientY));
});
$('cvStage').addEventListener('dblclick', e => {
  if (e.target.closest('button,a,textarea,audio,.cv-fail,[data-edge]')) return;
  const id = e.target.closest('.cv-node')?.dataset.id;
  if (!id) return cvAddMenu(e.clientX, e.clientY, cvToWorld(e.clientX, e.clientY));
  const media = cvMediaOf(cvNode(id));
  if (media && media.kind !== 'audio') showMediaPreview(media);
});
$('cvStage').addEventListener('click', e => {
  const id = e.target.closest('.cv-node')?.dataset.id, act = e.target.closest('[data-cv-act]')?.dataset.cvAct, dot = e.target.closest('[data-cv-dot]');
  if (!id) return;
  if (dot){ const b = dot.getBoundingClientRect(); return cvDotMenu(id, dot.dataset.cvDot, b.right, b.top); }
  const node = cvNode(id), run = cvRuns[id];
  if (act === 'open') showMediaPreview(cvMediaOf(node));
  if (act === 'copy') cvDuplicate(id);
  if (act === 'del'){ cvSel = {kind: 'node', id}; cvDelete(); }
  if (act === 'upload') cvPickFiles(null, {into: id});
  if (act === 'library') cvPickLibrary(null, {into: id});
  if (act === 'all') cvRunAll(id);
  if (act === 'make') cvRunMany(cvNeeds(id));
  if (act === 'prev' || act === 'next'){
    run.cur = (run.cur + (act === 'next' ? 1 : -1) + run.versions.length) % run.versions.length;
    cvChanged();
  }
});
$('cvStage').addEventListener('focusin', e => {
  const el = !e.target.closest('.cv-all') && e.target.closest('.cv-node');
  if (el && cvSel?.id !== el.dataset.id) cvSelect('node', el.dataset.id);
});
$('cvStage').addEventListener('input', e => {
  if (!e.target.matches('[data-cv-text]')) return;
  const id = e.target.closest('.cv-node').dataset.id;
  cvMark('text:' + id);
  cvNode(id).text = e.target.value;
  cvShowAll();
  cvSave();
});

/* ---------- 面板、工具栏与菜单事件 ---------- */
$('cvPanel').addEventListener('input', e => {
  const field = e.target.dataset.cvField, node = cvNode(cvSel?.id);
  if (!field || !node) return;
  if (e.target.value === 'setup' && field === 'model'){ e.target.value = node.model || ''; return goSection('set-planner'); }
  if (field === 'ratio') stShowRatio(e.target);
  cvMark(field + ':' + node.id);
  node[field] = field === 'keep' ? e.target.checked : field === 'duration' ? Number(e.target.value) : e.target.value;
  cvChanged();
});
$('cvPanel').addEventListener('click', e => {
  const tag = e.target.closest('[data-cv-tag]'), cut = e.target.closest('[data-cv-cut]'), add = e.target.closest('[data-cv-ref]');
  if (tag){
    const box = $('cvPanel').querySelector('textarea');
    stInsertTag(tag.dataset.cvTag, box);
    box.dispatchEvent(new Event('input', {bubbles: true}));
  }
  if (cut){ cvMark(); cvUnlink(cut.dataset.cvCut); cvChanged(); }
  if (add){ const b = add.getBoundingClientRect(); cvDotMenu(cvSel.id, 'in', b.left, b.bottom + 6); }
});
$('cvPanel').addEventListener('submit', e => { e.preventDefault(); cvGenerate(cvSel.id); });
$('cvPanel').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing){ e.preventDefault(); cvGenerate(cvSel.id); }
});
$('cvMenu').addEventListener('click', e => {
  const item = e.target.closest('[data-cv-item]');
  if (!item) return;
  cvCloseMenu();
  cvMenuDo[item.dataset.cvItem]();
});
$('cvMenu').addEventListener('keydown', e => {
  const step = {ArrowDown: 1, ArrowUp: -1}[e.key], items = [...$('cvMenu').querySelectorAll('button')];
  if (!step) return;
  e.preventDefault();
  items[(items.indexOf(document.activeElement) + step + items.length) % items.length].focus();
});
document.addEventListener('pointerdown', e => { if (!e.target.closest('#cvMenu')) cvCloseMenu(); }, true);
$('cvAllRun').addEventListener('click', () => cvRunMany(cvAllIds));
$('cvAdd').addEventListener('click', e => { const b = e.currentTarget.getBoundingClientRect(); cvAddMenu(b.left - 13, b.top - 5, cvCenter(), {}, true); });
$('cvEmptyAdd').addEventListener('click', e => { const b = e.currentTarget.getBoundingClientRect(); cvAddMenu(b.left, b.bottom + 8, cvCenter()); });
$('cvFile').addEventListener('change', e => { const files = [...e.target.files]; e.target.value = ''; cvFileDo(files); });
const CV_CMDS = {
  undo: () => cvStep(cvUndo, cvRedo), redo: () => cvStep(cvRedo, cvUndo),
  in: () => cvFly(() => cvZoom(cvView.z * 1.25)), out: () => cvFly(() => cvZoom(cvView.z / 1.25)),
  reset: () => cvFly(() => cvZoom(1)), fit: () => cvFly(() => cvFit()),
  library: () => cvPickLibrary(cvCenter()), plan: planOpen,
  map: () => { cvMapOn = !cvMapOn; document.querySelector('[data-cv-cmd=map]').setAttribute('aria-pressed', cvMapOn); cvDrawMap(); },
  clear: () => { cvMark(); cvDoc = {nodes: [], edges: []}; cvSel = null; cvChanged(); toast('画布已清空，可以撤销', 'ok'); },
};
$('tab-canvas').addEventListener('click', e => { const cmd = e.target.closest('[data-cv-cmd]'); if (cmd) CV_CMDS[cmd.dataset.cvCmd](); });
$('cvMap').addEventListener('click', e => {
  const m = $('cvMap').getScreenCTM().inverse(), s = cvStageBox(), p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m);
  cvView = {...cvView, x: s.width / 2 - p.x * cvView.z, y: s.height / 2 - p.y * cvView.z};
  cvFly(cvMove);
  cvSave();
});
$('cvTemplates').innerHTML = cvTemplateGroups().map(([group, list]) => `<div class="cv-tpl-group"><h2>${group}</h2>${
  list.map(([tpl, i]) => cvTemplateCard(tpl, i)).join('')}</div>`).join('');
$('cvTemplates').addEventListener('click', e => { const b = e.target.closest('[data-cv-template]'); if (b) cvUseTemplate(Number(b.dataset.cvTemplate)); });

const cvActive = () => $('tab-canvas').classList.contains('active') && !document.querySelector('dialog[open]');
document.addEventListener('keydown', e => {
  if (!cvActive()) return;
  if (e.key === 'Escape'){ if ($('cvMenu').hidden) cvSelect(); else cvCloseMenu(); return; }
  if (e.target.closest('input,textarea,select')) return;
  const mod = e.metaKey || e.ctrlKey, key = e.key.toLowerCase();
  let run;
  if (key === 'delete' || key === 'backspace') run = cvDelete;
  else if (mod && key === 'z') run = e.shiftKey ? CV_CMDS.redo : CV_CMDS.undo;
  else if (mod && key === 'y') run = CV_CMDS.redo;
  else if (mod && key === 'd' && cvSel?.kind === 'node') run = () => cvDuplicate(cvSel.id);
  if (run){ e.preventDefault(); run(); }
});
document.addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])];
  if (!cvActive() || !files.length) return;
  e.preventDefault();
  cvAddFiles(files, cvCenter());
});
for (const type of ['dragover', 'dragleave', 'drop']) $('cvStage').addEventListener(type, e => {
  if (![...e.dataTransfer.types].includes('Files')) return;
  e.preventDefault();
  $('cvStage').classList.toggle('is-drop', type === 'dragover');
  if (type === 'drop') cvAddFiles([...e.dataTransfer.files], cvToWorld(e.clientX, e.clientY));
});
new ResizeObserver(() => { if (cvActive()) cvMove(); }).observe($('cvStage'));
document.addEventListener('visibilitychange', () => { if (document.hidden) cvSaveNow(); else cvPoll(); });
setInterval(cvPoll, 3000);
setInterval(() => { if (cvActive() && !document.hidden) cvTick(); }, 1000);
