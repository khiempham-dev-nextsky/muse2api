/* ================= 排队设置与任务耗时 ================= */
let generationQueueLoaded = false;
function renderGenerationQueue(settings, config) {
  if (!settings) return;
  if (!generationQueueLoaded) { $('generationQueueTimeout').value = settings.queue_timeout; generationQueueLoaded = true; }
  $('generationQueueSummary').textContent = LANG === 'en'
    ? `Execution budget: video ${config.video_timeout}s · image ${config.image_timeout}s`
    : `实际生成时限：视频 ${config.video_timeout} 秒 · 图片 ${config.image_timeout} 秒`;
}
async function saveGenerationQueue() {
  if (!$('generationQueueForm').reportValidity()) return;
  const button=$('generationQueueSave');button.disabled=true;
  try { await api('/admin/generation-queue',{method:'PUT',body:JSON.stringify({queue_timeout:Number($('generationQueueTimeout').value)})}); generationQueueLoaded=false;await loadStatus();toast('排队设置已保存','ok'); }
  catch(e){toast(e.message,'bad');}finally{button.disabled=false;}
}
function taskDuration(task) {
  if (task.total_elapsed == null && task.queue_elapsed == null) return task.elapsed ? `${task.elapsed}s` : '—';
  const total = task.total_elapsed ?? Math.max(0, Date.now()/1000 - task.created_at);
  const queue = task.status === 'queued' ? total : task.queue_elapsed || 0;
  const generation = task.elapsed ?? (task.status === 'processing' ? Math.max(0, total - queue) : 0);
  return [[LANG === 'en' ? 'Queue' : '排队', queue], [LANG === 'en' ? 'Generate' : '生成', generation], [LANG === 'en' ? 'Total' : '总计', total]]
    .map(([name, seconds]) => `<span>${name} ${seconds.toFixed(1)}s</span>`).join(' · ');
}


/* ================= 总览刷新 ================= */
async function loadStatus(){
  try{
    const d = await api('/admin/status');
    renderGenerationQueue(d.generation_queue, d.config);
    serviceOK = true;
    renderConn();
    setRunning(d.tasks || []);
    $('pSvc').className = 'pill on';
    $('pSvc').innerHTML = '<span class="led"></span>服务 <b>正常</b>';
    $('pBr').className = 'pill ' + (d.browser_running ? 'on' : '');
    $('pBr').innerHTML = `<span class="led"></span>浏览器 <b>${d.browser_running ? '运行中' : '空闲'}</b>`;
    $('sMedia').textContent = d.media_count ?? 0;
    if (d.base_url){ $('dBase').textContent = d.base_url; $('inBase').value = d.base_url; }
  }catch(e){
    if (authOK === false){
      $('pSvc').className = 'pill';
      $('pSvc').innerHTML = '<span class="led"></span>服务 <b>待登录</b>';
    } else {
      serviceOK = false;
      renderConn();
      $('pSvc').className = 'pill off';
      $('pSvc').innerHTML = '<span class="led"></span>服务 <b>' + esc(e.message).slice(0,28) + '</b>';
    }
  }
}

function refreshAll(){
  loadStatus(); loadPool().then(() => { if ($('tab-studio').classList.contains('active')) loadStudio(); }); loadApikey();
}

refreshAll();
setInterval(() => {
  loadStatus(); loadPool();
  if ($('tab-tasks').classList.contains('active')) loadTasks();
}, 8000);
