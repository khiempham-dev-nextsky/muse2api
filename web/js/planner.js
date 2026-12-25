/* ================= 描述想法，自动搭好节点 =================
 * 方案由「系统设置」里选的模型来写，服务端检查后按模板格式返回；图片和视频仍由 Muse 生成。 */
const PLAN_MAX_PHOTOS = 10, PLAN_PHOTO_SIDE = 1280;
let planPhotos = [];                // 与节点素材相同的格式：{kind, name, blob?}
let planStop = null;                // 正在等待模型时的 AbortController
let planSettings = null;

/* ---------- 对话框 ---------- */
function planSay(text){ $('cvPlanError').textContent = text; }
function planShowPhotos(){
  $('cvPlanPhotos').innerHTML = planPhotos.map((m, i) => `<div class="studio-ref">
    <span class="ref-view"><img src="${esc(cvMediaUrl(m))}" alt=""></span>
    <button type="button" class="ref-del" data-plan-cut="${i}" title="移除照片" aria-label="移除照片">×</button></div>`).join('');
}
function planAddPhotos(items){
  const room = PLAN_MAX_PHOTOS - planPhotos.length;
  planSay(items.length > room ? '照片最多 10 张' : '');
  planPhotos.push(...items.slice(0, room));
  planShowPhotos();
}
function planAddFiles(files){
  const photos = files.filter(file => stFileKind(file) === 'image' && stCheckFile(file));
  planAddPhotos(photos.map(cvKeepFile));
  if (photos.length < files.length) planSay('这里只能添加图片，每张不超过 40 MB');
}
async function planOpen(){
  planSay('');
  planShowPhotos();
  $('cvPlanDialog').showModal();
  $('cvPlanIdea').focus();
  await plannerLoad();
}
/* 只用来让模型看懂照片，缩小后再发送 */
async function planPhotoUrl(media){
  try{
    const blob = media.blob ? cvBlobs.get(media.blob).blob : await (await fetch(cvMediaUrl(media))).blob();
    const image = await createImageBitmap(blob), scale = Math.min(1, PLAN_PHOTO_SIDE / Math.max(image.width, image.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const pen = canvas.getContext('2d');
    pen.fillStyle = '#fff';
    pen.fillRect(0, 0, canvas.width, canvas.height);
    pen.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', .88);
  }catch(e){ throw new Error('素材读取失败，请重新添加'); }
}
async function planSubmit(){
  const idea = $('cvPlanIdea').value.trim();
  if (planStop) return;
  if (!idea) return planSay('请先描述你的想法');
  const stop = planStop = new AbortController(), started = Date.now(), fields = $('cvPlanFields');
  const tick = () => { $('cvPlanTime').textContent = Math.floor((Date.now() - started) / 1000) + 's'; };
  const timer = setInterval(tick, 1000);
  tick();
  planSay('');
  fields.disabled = true;
  $('cvPlanBusy').hidden = false;
  try{
    const photos = [...planPhotos], images = await Promise.all(photos.map(planPhotoUrl));
    const plan = await api('/admin/canvas/plan', {method: 'POST', signal: stop.signal, body: JSON.stringify({idea, images})});
    if (!$('cvPlanDialog').open) return;   // 关闭事件可能晚于回复到达
    $('cvPlanIdea').value = '';
    planPhotos = [];
    cvPlace(plan.nodes.map(({photo, ...spec}) => photo ? {...spec, media: photos[photo - 1]} : spec));
    $('cvPlanDialog').close();
  }catch(e){
    if (!stop.signal.aborted) planSay(e.message);
  }finally{
    clearInterval(timer);
    planStop = null;
    fields.disabled = false;
    $('cvPlanBusy').hidden = true;
  }
}

/* ---------- 系统设置：规划模型 ---------- */
function plannerShow(){
  const provider = $('plannerProvider').value, saved = planSettings[provider];
  $('plannerFields').hidden = !saved;
  $('plannerTest').hidden = !saved;
  $('plannerResult').textContent = '';
  if (!saved) return;
  $('plannerBase').value = saved.base_url;
  $('plannerModel').value = saved.model;
  $('plannerKey').value = '';
  $('plannerKey').placeholder = t(saved.has_key ? '已保存，留空则继续使用' : '尚未填写');
  $('plannerClear').hidden = !saved.has_key;
}
function plannerApply(settings){
  planSettings = settings;
  const saved = settings[settings.provider];
  $('plannerProvider').value = settings.provider;
  plannerShow();
  $('cvPlanModel').textContent = t(saved ? `由 ${saved.model} 规划，描述和照片会发送到 ${new URL(saved.base_url).host}` : '由 Muse 规划，不需要 API Key');
  cvRenderPanel();                  // 文本节点的模型列表来自这里
}
function plannerGo(){ goTab('settings'); $('plannerForm').scrollIntoView({block: 'center'}); }
async function plannerLoad(){
  $('plannerProvider').disabled = true;   // 读取完成前的选择会被覆盖
  try{ plannerApply(await api('/admin/planner')); }
  catch(e){ toast(e.message, 'bad'); }
  $('plannerProvider').disabled = !planSettings;
}
async function plannerSend(path, method, more = {}){
  const body = {provider: $('plannerProvider').value, ...more};
  if (body.provider !== 'muse') Object.assign(body, {base_url: $('plannerBase').value, model: $('plannerModel').value, api_key: $('plannerKey').value});
  const buttons = $('plannerForm').querySelectorAll('button');
  buttons.forEach(b => { b.disabled = true; });
  try{ return await api(path, {method, body: JSON.stringify(body)}); }
  finally{ buttons.forEach(b => { b.disabled = false; }); }
}
async function plannerSave(more, done){
  try{
    plannerApply(await plannerSend('/admin/planner', 'PUT', more));
    toast(done, 'ok');
  }catch(e){ toast(e.message, 'bad'); }
}
async function plannerTest(){
  const result = $('plannerResult');
  result.className = 'hint';
  result.textContent = t('正在等待模型回复…');
  try{
    const d = await plannerSend('/admin/planner/test', 'POST');
    result.textContent = t(`✓ 连接成功，用时 ${d.elapsed} 秒`);
  }catch(e){
    result.className = 'hint planner-bad';
    result.textContent = t(e.message);
  }
}

/* ---------- 事件 ---------- */
$('cvPlanForm').addEventListener('submit', e => { e.preventDefault(); planSubmit(); });
$('cvPlanIdea').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing){ e.preventDefault(); planSubmit(); }
});
$('cvPlanDialog').addEventListener('close', () => planStop?.abort());
$('cvPlanDialog').addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])];
  if (files.length && !planStop){ e.preventDefault(); planAddFiles(files); }
});
$('cvPlanDialog').addEventListener('dragover', e => e.preventDefault());
$('cvPlanDialog').addEventListener('drop', e => {
  e.preventDefault();
  if (!planStop) planAddFiles([...e.dataTransfer.files]);
});
$('cvPlanPhotos').addEventListener('click', e => {
  const cut = e.target.closest('[data-plan-cut]');
  if (cut){ planPhotos.splice(Number(cut.dataset.planCut), 1); planSay(''); planShowPhotos(); }
});
$('cvPlanUpload').addEventListener('click', () => $('cvPlanFile').click());
$('cvPlanFile').addEventListener('change', e => { const files = [...e.target.files]; e.target.value = ''; planAddFiles(files); });
$('cvPlanLibrary').addEventListener('click', () => stOpenLibrary(({name, kind}) =>
  kind === 'image' ? planAddPhotos([{kind, name}]) : planSay('这里需要一张图片')));
$('cvPlanChange').addEventListener('click', () => { $('cvPlanDialog').close(); plannerGo(); });
$('plannerProvider').addEventListener('change', plannerShow);
$('plannerForm').addEventListener('submit', e => { e.preventDefault(); plannerSave({}, '规划模型已保存'); });
$('plannerTest').addEventListener('click', () => { if ($('plannerForm').reportValidity()) plannerTest(); });
$('plannerClear').addEventListener('click', () => plannerSave({clear_key: true, api_key: ''}, 'API Key 已删除'));
