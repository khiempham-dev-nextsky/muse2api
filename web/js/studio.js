/* ================= 创作工作室 ================= */
const ST_MAX_REFS = 10, ST_MIB = 1024 * 1024;
// 超过 40 MB 的视频由服务端自动压缩，合计大小按压缩后的上限计算
const ST_MAX_FILE = 40 * ST_MIB, ST_MAX_VIDEO = 150 * ST_MIB, ST_MAX_TOTAL = 100 * ST_MIB;
const ST_TAGS = {image:'Image', video:'Video', audio:'Audio'};
const ST_RATIOS = {
  image: ['1:1', '16:9', '9:16', '4:3', '3:4'],
  video: ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'],
};
const ST_ICONS = {
  open: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  ref: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 8v8M8 12h8"/>',
  link: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14L21 3"/>',
  del: '<path d="M3 6h18M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
  reuse: '<path d="M1 4v6h6"/><path d="M3.5 15a9 9 0 1 0 2.1-9.4L1 10"/>',
};
let stKind = 'image';
let stRefs = [];            // [{name, kind, blob, url}]，顺序即上传顺序
let stTasks = [];
let stLoading = false;

function stFileKind(file){
  const head = (file.type || '').split('/')[0];
  if (ST_TAGS[head]) return head;
  const ext = (file.name.split('.').pop() || '').toLowerCase();
  if (['heic', 'heif', 'avif'].includes(ext)) return 'image';
  if (['mp4', 'mov', 'webm', '3gp', 'm4v'].includes(ext)) return 'video';
  if (['mp3', 'wav', 'm4a', 'ogg', 'flac', 'aac', 'opus'].includes(ext)) return 'audio';
  return '';
}

/* 与服务端一致：按类型、按上传顺序编号 */
function stTagAt(kinds, index){
  return '@' + ST_TAGS[kinds[index]] + kinds.slice(0, index + 1).filter(k => k === kinds[index]).length;
}
const stTagOf = index => stTagAt(stRefs.map(r => r.kind), index);

/* 去掉一个素材的标记，同类型后面的标记依次前移 */
function stDropTag(text, tag){
  const [, name, removed] = tag.match(/^@(\D+)(\d+)$/);
  return text.replace(new RegExp('@' + name + '(\\d+)', 'gi'), (all, n) =>
    Number(n) === Number(removed) ? '' : '@' + name + (Number(n) > Number(removed) ? n - 1 : n));
}

/* 提示词里第一个没有对应素材的标记 */
function stMissingTag(prompt, tags){
  const known = new Set(tags.map(tag => tag.toLowerCase()));
  return (prompt.match(/@(?:Image|Video|Audio)\d+/gi) || []).find(tag => !known.has(tag.toLowerCase()));
}

/* 可用的素材返回其类型；类型不支持或超过大小时提示并返回空 */
function stCheckFile(file){
  const kind = stFileKind(file);
  const limit = kind === 'video' ? ST_MAX_VIDEO : ST_MAX_FILE;
  if (kind && file.size <= limit) return kind;
  toast(kind ? `素材超过 ${limit / ST_MIB} MB：${file.name}` : `不支持的素材类型：${file.name}`, 'warn');
  return '';
}
const stTooBig = blobs => blobs.reduce((n, b) => n + Math.min(b.size, ST_MAX_FILE), 0) > ST_MAX_TOTAL;

function stAddRefs(files){
  for (const file of files){
    const kind = stCheckFile(file);
    if (!kind) continue;
    if (stRefs.length >= ST_MAX_REFS){ toast('参考素材最多 10 个', 'warn'); break; }
    if (stTooBig([file, ...stRefs.map(r => r.blob)])){
      toast('参考素材合计不能超过 100 MB', 'warn'); break;
    }
    stRefs.push({name: file.name, kind, blob: file, url: URL.createObjectURL(file)});
  }
  stRenderForm();
}

/* 删除素材后其余素材会重新编号，提示词里的标记同步改写 */
function stRemoveRef(index){
  $('stPrompt').value = stDropTag($('stPrompt').value, stTagOf(index));
  URL.revokeObjectURL(stRefs[index].url);
  stRefs.splice(index, 1);
  stRenderForm();
}

function stInsertTag(tag, box = $('stPrompt')){
  const before = box.value.slice(0, box.selectionStart), after = box.value.slice(box.selectionEnd);
  const text = (before && !/\s$/.test(before) ? ' ' : '') + tag + (/^\s/.test(after) ? '' : ' ');
  box.setRangeText(text, box.selectionStart, box.selectionEnd, 'end');
  box.focus();
}

/* "16:9" -> 1.78；无法识别时返回 0 */
function stRatioOf(size){
  const [, w, h] = /^(\d+)[:x](\d+)$/i.exec(size || '') || [];
  return Number(h) ? w / h : 0;
}
/* 比例下拉框前面的小方框跟着所选比例变形 */
function stShowRatio(select){
  const icon = select.previousElementSibling, ratio = stRatioOf(select.value) || 1;
  icon.style.setProperty('--r', ratio);
  icon.classList.toggle('is-wide', ratio > 1);
}

/* 素材、时长等增减时，其余内容滑到新位置 */
function stRenderForm(){ glide(stDrawForm, $('stRefs'), $('stForm').querySelector('.composer-bar'), $('stForm').querySelector('.composer')); }
function stDrawForm(){
  document.querySelectorAll('[data-st-kind]').forEach(b => {
    const on = b.dataset.stKind === stKind;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on);
  });
  const isVideo = stKind === 'video';
  const ratio = $('stRatio').value;
  $('stRatio').innerHTML = ST_RATIOS[stKind].map(r => `<option>${r}</option>`).join('');
  if (ST_RATIOS[stKind].includes(ratio)) $('stRatio').value = ratio;
  stShowRatio($('stRatio'));
  $('stDurBox').hidden = !isVideo;
  $('stModeBox').hidden = !isVideo || !stRefs.some(r => r.kind === 'video');
  $('stKeepBox').hidden = isVideo || !stRefs.some(r => r.kind === 'image');
  $('stSubmit').textContent = isVideo ? '生成视频' : '生成图片';
  $('stRefRow').hidden = !stRefs.length;
  $('stRefCount').textContent = `${stRefs.length} / ${ST_MAX_REFS}`;
  $('stRefHint').textContent = !stRefs.length
    ? '可拖放或粘贴图片、视频、音频。单个不超过 40 MB；视频最长 120 秒，超过 40 MB 会自动压缩（最大 150 MB）。'
    : isVideo && stRefs.length === 1 && stRefs[0].kind === 'image'
      ? '只有一张图片时，它会作为视频的第一帧；点击素材插入标记，可改为内容参考。'
      : '点击素材，把它的标记插入提示词。';
  stSync($('stRefs'), stRefs.map((r, i) => ({...r, id: r.url, index: i, status: i + stTagOf(i)})), stRefChip, '');
}
/* 已有素材只改编号，缩略图不重新读取 */
function stRefChip(r, el){
  if (!el){
    const view = r.kind === 'image' ? `<img src="${esc(r.url)}" alt="">`
      : r.kind === 'video' ? `<video src="${esc(r.url)}" muted playsinline preload="metadata"></video>` : '♪';
    el = document.createElement('div');
    el.className = 'studio-ref';
    el.innerHTML = `<button type="button" class="ref-tag" title="${esc(r.name)}">
        <span class="ref-view">${view}</span><span class="ref-name"></span></button>
      <button type="button" class="ref-del" title="移除素材" aria-label="移除素材">×</button>`;
  }
  el.querySelector('.ref-tag').dataset.stTag = r.index;
  el.querySelector('.ref-del').dataset.stDel = r.index;
  el.querySelector('.ref-name').textContent = stTagOf(r.index);
  return el;
}

function stDataUrl(blob){
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('素材读取失败，请重新添加'));
    reader.readAsDataURL(blob);
  });
}

async function stSubmit(){
  const prompt = $('stPrompt').value.trim();
  if (!prompt){ $('stPrompt').focus(); return toast('请输入提示词', 'warn'); }
  const missing = stMissingTag(prompt, stRefs.map((_, i) => stTagOf(i)));
  if (missing) return toast(`提示词里的 ${missing} 没有对应的素材`, 'warn');

  const isVideo = stKind === 'video';
  const body = {prompt, size: $('stRatio').value};
  if (isVideo){
    if (!$('stDur').reportValidity()) return;
    body.duration = Number($('stDur').value) || 6;
    if (!$('stModeBox').hidden && $('stMode').value) body.video_mode = $('stMode').value;
  } else if (!$('stKeepBox').hidden) body.keep_text_logo = $('stKeep').checked;
  const refs = stRefs.map(r => r.blob);
  const btn = $('stSubmit');
  btn.disabled = true;
  btn.innerHTML = `<span class="spin"></span>${refs.some(b => b.size > ST_MAX_FILE) ? '正在压缩视频并提交…' : '正在提交…'}`;
  try{
    if (refs.length) body.images = await Promise.all(refs.map(stDataUrl));
    await api(isVideo ? '/v1/videos' : '/v1/images/tasks', {method:'POST', body: JSON.stringify(body)});
    toast('已提交，可以继续创作下一个', 'ok');
    await loadStudio();
  }catch(e){
    toast('提交失败：' + e.message, 'bad');
  }finally{
    btn.disabled = false;
    btn.textContent = stKind === 'video' ? '生成视频' : '生成图片';
  }
}

/* ---------- 作品 ---------- */
function stMediaOf(task){
  const url = task.url || (task.result && task.result.url) || '';
  const name = (task.result && task.result.filename) || url.split('?')[0].split('/').pop();
  // 同源地址：配置了 PUBLIC_BASE 时，返回的绝对地址可能跨域
  return name ? {name, kind: task.kind, url: '/v1/media/' + encodeURIComponent(name)} : null;
}

const stIcon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ST_ICONS[name]}</svg>`;
const stAct = (name, tip) => `<button type="button" class="tile-ic-btn" data-st-act="${name}" title="${tip}" aria-label="${tip}">${stIcon(name)}</button>`;
const stPromptHtml = task => `<div class="studio-prompt" data-no-i18n title="${esc(task.prompt)}">${esc(task.prompt)}</div>`;

function stWork(task){
  const media = stMediaOf(task), isVideo = media.kind === 'video', tip = isVideo ? '播放视频' : '打开';
  const el = document.createElement('div');
  el.className = 'tile';
  el.style.setProperty('--r', stRatioOf(task.size) || 1);
  el.innerHTML = `<button type="button" class="thumb" data-st-act="open" title="${tip}" aria-label="${tip}">
      <img src="${esc(media.url + (isVideo ? '/thumbnail' : ''))}" loading="lazy" decoding="async" alt="" onerror="this.hidden=true">
      ${isVideo ? '<span class="play-icon" aria-hidden="true">▶</span>' : ''}</button>
    <div class="meta">${stPromptHtml(task)}<div class="when">${fmtTime(task.created_at)}</div>
      <div class="ac"><a class="tile-ic-btn" href="${esc(media.url)}" download="${esc(media.name)}" title="下载" aria-label="下载">${stIcon('download')}</a>
        ${stAct('ref', '用作参考素材')}${stAct('reuse', '再次使用提示词')}</div></div>`;
  // 实际尺寸可能和所选比例不同，加载后以图片为准
  const img = el.querySelector('img');
  img.addEventListener('load', () => el.style.setProperty('--r', img.naturalWidth / img.naturalHeight));
  return el;
}

function stJob(task){
  const status = _normTaskStatus(task.status), failed = !isRunning(task), kind = task.kind === 'video' ? '视频' : '图片';
  const el = document.createElement('div');
  el.className = 'job ' + (failed ? 'is-fail' : status === 'queued' ? 'is-wait is-queued' : 'is-wait');
  el.innerHTML = `${stPromptHtml(task)}${failed ? stAct('reuse', '再次使用提示词') : ''}
    <div class="job-state"><span>${kind}</span> · ${failed ? fmtTime(task.created_at)
      : `<span>${status === 'queued' ? '排队中' : '生成中'}</span> <span data-st-elapsed></span>`}</div>
    ${failed ? `<div class="job-error" data-mt title="${esc(task.error || '生成失败')}">${esc(task.error || '生成失败')}</div>` : '<div class="job-bar"></div>'}`;
  return el;
}

/* 按任务 id 复用已有卡片，状态没变就不重建；make 也可以直接更新旧卡片并返回它 */
function stSync(box, tasks, make, empty){
  if (!tasks.length){ box.innerHTML = `<div class="empty">${empty}</div>`; return; }
  const old = new Map([...box.children].map(el => [el.dataset.stTask, el])), ids = new Set(tasks.map(task => task.id));
  old.forEach((el, id) => { if (!ids.has(id)) el.remove(); });   // 先移除，留下的卡片就不用在页面里挪动
  tasks.forEach((task, i) => {
    const sig = JSON.stringify([task.status, task.url, task.error, task.account]), prev = old.get(task.id);
    let el = prev;
    if (prev?.stSig !== sig){
      el = make(task, prev);
      el.stSig = sig;
      el.dataset.stTask = task.id;
      if (prev && prev !== el) prev.replaceWith(el);
    }
    if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null);
    const elapsed = el.querySelector('[data-st-elapsed]');
    if (elapsed) elapsed.textContent = fmtSpan(Date.now() / 1000 - task.created_at);
  });
}

function stRenderTasks(){
  const works = stTasks.filter(task => _normTaskStatus(task.status) === 'succeeded' && stMediaOf(task));
  // 队列：正在生成的，加上最近一天失败的；更早的失败记录在任务页
  const since = Date.now() / 1000 - 86400;
  const jobs = [...stTasks.filter(isRunning), ...stTasks.filter(task => !isRunning(task) && !works.includes(task) && task.created_at > since)];
  $('stQueueBox').classList.toggle('is-empty', !jobs.length);
  stSync($('stQueue'), jobs, stJob, '没有正在生成的任务，提交后可在这里查看进度');
  stSync($('stGrid'), works, stWork, '还没有作品，写一段提示词开始创作');
  setRunning(stTasks);
}

async function loadStudio(){
  if (stLoading) return;
  stLoading = true;
  try{
    const d = await api('/admin/tasks');
    stTasks = (d.tasks || []).filter(task => task.kind === 'image' || task.kind === 'video');
    glide(stRenderTasks, $('stQueue'), $('stGrid'));
  }catch(e){
    if (!stTasks.length) $('stGrid').innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`;
  }finally{ stLoading = false; }
  $('stNoAccount').hidden = authOK !== true || accounts.some(a => a.enabled);
}

async function stAddFromMedia(media){
  try{
    const r = await fetch(media.url);
    if (!r.ok) throw new Error();
    const blob = await r.blob();
    const count = stRefs.length;
    stAddRefs([new File([blob], media.name, {type: blob.type})]);
    if (stRefs.length > count) toast('已加入参考素材', 'ok');
  }catch(e){ toast('文件不存在或已被删除', 'warn'); }
}

let stLibPick = null;       // 选中媒体后的处理函数，工作室和画布共用同一个选择窗口
async function stOpenLibrary(onPick){
  stLibPick = onPick;
  const grid = $('stLibGrid');
  grid.innerHTML = '<div class="empty">读取中…</div>';
  $('stLibDialog').showModal();
  try{
    const media = (await api('/admin/media')).media || [];
    grid.innerHTML = media.map(m => {
      const url = '/v1/media/' + encodeURIComponent(m.name);
      return `<div class="tile"><span class="tile-kind ${m.kind === 'video' ? 'is-vid' : 'is-img'}">${m.kind === 'video' ? '视频' : '图片'}</span>
        <button type="button" class="thumb" data-name="${esc(m.name)}" data-kind="${esc(m.kind)}" data-url="${esc(url)}" title="用作参考素材" aria-label="用作参考素材">
          <img src="${esc(m.kind === 'video' ? m.thumbnail_url : url)}" loading="lazy" decoding="async" alt="" onerror="this.hidden=true"></button></div>`;
    }).join('') || '<div class="empty">还没有生成任何媒体文件</div>';
  }catch(e){ grid.innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`; }
}

/* ---------- 事件 ---------- */
$('stRatio').addEventListener('change', e => stShowRatio(e.target));
$('stForm').addEventListener('submit', e => { e.preventDefault(); stSubmit(); });
$('stForm').addEventListener('click', e => {
  const kind = e.target.closest('[data-st-kind]'), tag = e.target.closest('[data-st-tag]'), del = e.target.closest('[data-st-del]');
  if (kind){ stKind = kind.dataset.stKind; stRenderForm(); }
  else if (tag) stInsertTag(stTagOf(Number(tag.dataset.stTag)));
  else if (del) stRemoveRef(Number(del.dataset.stDel));
});
$('stPrompt').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing && !$('stSubmit').disabled){ e.preventDefault(); stSubmit(); }
});
$('stPick').addEventListener('click', () => $('stFile').click());
$('stFile').addEventListener('change', e => { stAddRefs([...e.target.files]); e.target.value = ''; });
$('stForm').addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])];
  if (files.length){ e.preventDefault(); stAddRefs(files); }
});
$('stForm').addEventListener('dragover', e => {
  if (![...e.dataTransfer.types].includes('Files')) return;
  e.preventDefault();
  $('stForm').classList.add('is-drop');
});
$('stForm').addEventListener('dragleave', e => {
  if (!$('stForm').contains(e.relatedTarget)) $('stForm').classList.remove('is-drop');
});
$('stForm').addEventListener('drop', e => {
  $('stForm').classList.remove('is-drop');
  if (!e.dataTransfer.files.length) return;
  e.preventDefault();
  stAddRefs([...e.dataTransfer.files]);
});
$('stLibrary').addEventListener('click', () => stOpenLibrary(stAddFromMedia));
$('stLibClose').addEventListener('click', () => $('stLibDialog').close());
$('stLibDialog').addEventListener('click', e => {
  const pick = e.target.closest('[data-url]');
  if (pick) stLibPick({...pick.dataset});
  if (pick || e.target === $('stLibDialog')) $('stLibDialog').close();
});
$('tab-studio').addEventListener('click', e => {
  const act = e.target.closest('[data-st-act]')?.dataset.stAct;
  if (!act) return;
  const task = stTasks.find(x => x.id === e.target.closest('[data-st-task]').dataset.stTask);
  if (!task) return;
  if (act === 'open') showMediaPreview(stMediaOf(task));
  if (act === 'ref') stAddFromMedia(stMediaOf(task));
  if (act === 'reuse'){
    stKind = task.kind;
    $('stPrompt').value = task.prompt;
    stRenderForm();
    $('stPrompt').focus();
    $('stForm').scrollIntoView({block: 'nearest'});
  }
});
stRenderForm();
setInterval(() => {
  if (!$('tab-studio').classList.contains('active') || document.hidden) return;
  if (stTasks.some(isRunning)) loadStudio();
}, 3000);
