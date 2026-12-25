/* ================= 媒体库 ================= */
let _allMedia = [];
let _selectedMedia = new Set();
let _mediaKind = '';
let _mediaPage = 1;
let _mediaPageSize = 24;
const mediaRatios = new Map();    // 文件名 -> 宽高比，翻页回来时不再跳动

function releaseMediaPlayer(){
  const video = $('mediaPlayer').querySelector('video');
  if (video){
    video.pause();
    video.removeAttribute('src');
    video.load();
  }
  $('mediaPlayer').replaceChildren();
}

function closeMediaPreview(){
  releaseMediaPlayer();
  if ($('mediaDialog').open) $('mediaDialog').close();
}

// The close event arrives late; skip it if another preview has already been opened.
$('mediaDialog').addEventListener('close', () => { if (!$('mediaDialog').open) releaseMediaPlayer(); });
$('mediaDialog').addEventListener('click', e => {
  if (e.target === $('mediaDialog')) closeMediaPreview();
});

function showMediaPreview(media){
  releaseMediaPlayer();
  $('mediaPreviewTitle').textContent = media.name;
  $('mediaPreviewInfo').textContent = media.bytes ? `${fmtBytes(media.bytes)} · ${fmtTime(media.mtime)}` : '';
  if (media.kind === 'image'){
    const img = document.createElement('img');
    img.src = media.url;
    img.alt = media.name;
    $('mediaPlayer').appendChild(img);
    if (!$('mediaDialog').open) $('mediaDialog').showModal();
    return;
  }
  const video = document.createElement('video');
  video.controls = true;
  video.playsInline = true;
  video.preload = 'none';
  // The original video URL is assigned only after an explicit click.
  video.src = media.url;
  $('mediaPlayer').appendChild(video);
  if (!$('mediaDialog').open) $('mediaDialog').showModal();
  video.play().catch(() => {}); // Controls remain available if autoplay is blocked.
}

function getFilteredMedia(){
  if (!_mediaKind) return _allMedia;
  return _allMedia.filter(m => m.kind === _mediaKind);
}

function updateMediaSelectionUI(){
  const count = _selectedMedia.size, list = getFilteredMedia();
  $('mediaSelBar').hidden = !count;
  $('selMediaCount').textContent = `已选 ${count} 个文件`;
  $('btnSelectAllMedia').textContent = list.length && list.every(m => _selectedMedia.has(m.name)) ? '取消全选' : '全选';
  $('mediaGrid').classList.toggle('is-picking', count > 0);
  document.querySelectorAll('#mediaGrid .tile').forEach(el => {
    const on = _selectedMedia.has(el.dataset.stTask);
    el.classList.toggle('selected', on);
    el.querySelector('.tile-check').checked = on;
  });
}

function clearMediaSelection(){
  _selectedMedia.clear();
  updateMediaSelectionUI();
}

function toggleMediaSelect(name){
  if (_selectedMedia.has(name)) {
    _selectedMedia.delete(name);
  } else {
    _selectedMedia.add(name);
  }
  updateMediaSelectionUI();
}

function toggleSelectAllMedia(){
  const list = getFilteredMedia();
  if (!list.length) return;
  const allSelected = list.every(m => _selectedMedia.has(m.name));
  if (allSelected) {
    list.forEach(m => _selectedMedia.delete(m.name));
  } else {
    list.forEach(m => _selectedMedia.add(m.name));
  }
  updateMediaSelectionUI();
}

function setMediaKind(kind){
  _mediaKind = kind;
  _mediaPage = 1;
  renderMedia();
}

function goMediaPage(p){ _mediaPage = Math.max(1, p); renderMedia(); }
function onMediaPageSizeChange(){
  _mediaPageSize = Number($('mediaPageSize')?.value) || 24;
  _mediaPage = 1;
  renderMedia();
}

function renderMedia(){
  const list = getFilteredMedia();
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / _mediaPageSize));
  if (_mediaPage > pages) _mediaPage = pages;
  const start = (_mediaPage - 1) * _mediaPageSize;
  const slice = list.slice(start, start + _mediaPageSize);

  if ($('mediaPagerInfo')){
    $('mediaPagerInfo').textContent = _mediaKind
      ? (LANG === 'en' ? `Showing ${total} of ${_allMedia.length} files` : `筛选出 ${total} / ${_allMedia.length} 个文件`)
      : (LANG === 'en' ? `${total} files total` : `共 ${total} 个文件`);
  }

  $('mediaPagerBtns').innerHTML = pagerButtons(_mediaPage, pages, 'goMediaPage');
  document.querySelectorAll('[data-media-kind]').forEach(b => {
    const kind = b.dataset.mediaKind;
    b.setAttribute('aria-pressed', kind === _mediaKind);
    b.querySelector('b').textContent = kind ? _allMedia.filter(m => m.kind === kind).length : _allMedia.length;
  });

  stSync($('mediaGrid'), slice.map(m => ({...m, id: m.name})), mediaTile,
    _allMedia.length ? '该分类下暂无媒体文件' : '还没有生成任何媒体文件');
  updateMediaSelectionUI();
}

function mediaTile(m){
  const isVideo = m.kind === 'video', tip = isVideo ? '播放视频' : '打开';
  const el = document.createElement('div');
  el.className = 'tile';
  el.style.setProperty('--r', mediaRatios.get(m.name) || 1);
  el.innerHTML = `
    <label class="check-tag" title="勾选以批量操作"><input type="checkbox" class="tile-check" aria-label="勾选以批量操作"></label>
    <button type="button" class="thumb" data-media-act="open" title="${tip}" aria-label="${tip}">
      <img src="${esc(isVideo ? m.thumbnail_url : m.url)}" loading="lazy" decoding="async" alt="" onerror="this.hidden=true">
      ${isVideo ? '<span class="play-icon" aria-hidden="true">▶</span>' : ''}</button>
    <div class="meta"><div class="nm" data-no-i18n>${esc(m.name)}</div>
      <div class="when">${fmtBytes(m.bytes)} · ${fmtTime(m.mtime)}</div>
      <div class="ac"><a class="tile-ic-btn" href="${esc(m.url)}" target="_blank" title="在新标签页打开" aria-label="在新标签页打开">${stIcon('link')}</a>
        <a class="tile-ic-btn" href="${esc(m.url)}" download title="下载" aria-label="下载">${stIcon('download')}</a>
        <button type="button" class="tile-ic-btn" data-media-act="delete" title="删除" aria-label="删除">${stIcon('del')}</button></div></div>`;
  const img = el.querySelector('img');
  img.addEventListener('load', () => {
    mediaRatios.set(m.name, img.naturalWidth / img.naturalHeight);
    el.style.setProperty('--r', mediaRatios.get(m.name));
  });
  return el;
}

$('mediaGrid').addEventListener('click', e => {
  const act = e.target.closest('[data-media-act]')?.dataset.mediaAct;
  if (!act) return;
  const media = _allMedia.find(m => m.name === e.target.closest('.tile').dataset.stTask);
  if (act === 'open') showMediaPreview(media);
  else delSingleMedia(media.name);
});
$('mediaGrid').addEventListener('change', e => toggleMediaSelect(e.target.closest('.tile').dataset.stTask));
$('mediaKinds').addEventListener('click', e => {
  const btn = e.target.closest('[data-media-kind]');
  if (btn) setMediaKind(btn.dataset.mediaKind);
});

async function delSingleMedia(name){
  if (!confirm(`确定要删除媒体文件「${name}」？此操作无法撤销。`)) return;
  try{
    const r = await api('/admin/media/delete', {
      method: 'POST',
      body: JSON.stringify({ names: [name] })
    });
    if (r.removed > 0) {
      toast('删除成功', 'ok');
      _selectedMedia.delete(name);
      loadMedia();
    } else {
      toast('文件不存在或已被删除', 'warn');
      loadMedia();
    }
  }catch(e){
    toast('删除失败：' + e.message, 'bad');
  }
}

async function delSelectedMedia(){
  const count = _selectedMedia.size;
  if (!count) return toast('请先选择要删除的媒体文件', 'warn');
  if (!confirm(`确定要永久删除选中的 ${count} 个媒体文件？此操作无法撤销。`)) return;

  const names = Array.from(_selectedMedia);
  const btn = $('btnDelSelectedMedia');
  if (btn) btn.disabled = true;

  try{
    const r = await api('/admin/media/delete', {
      method: 'POST',
      body: JSON.stringify({ names })
    });
    toast(`已成功删除 ${r.removed || 0} 个文件`, 'ok');
    _selectedMedia.clear();
    loadMedia();
  }catch(e){
    toast('批量删除失败：' + e.message, 'bad');
  }finally{
    if (btn) btn.disabled = false;
  }
}

async function loadMedia(){
  closeMediaPreview();
  try{
    const d = await api('/admin/media');
    const ms = d.media || [];
    _allMedia = ms;
    const validNames = new Set(ms.map(m => m.name));
    for (const name of Array.from(_selectedMedia)) {
      if (!validNames.has(name)) _selectedMedia.delete(name);
    }
    $('sMedia').textContent = ms.length;
    renderMedia();
  }catch(e){ $('mediaGrid').innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`; }
}
