/* ================= 接口测试 ================= */
const PLAY_WAIT = 3000;           // 查询间隔

function playState(status, note, more = ''){
  return `<div class="play-state is-${status}"><span class="led"></span><b>${TASK_STATES[status]}</b><span>${note}</span>${more}</div>`;
}
async function playRun(kind){
  const isVideo = kind === 'video', pre = isVideo ? 'vid' : 'img';
  const btn = $(pre + 'Btn'), box = $(pre + 'Res'), prompt = $(pre + 'Prompt').value.trim();
  if (btn.disabled) return;
  if (!prompt) return toast('请输入提示词', 'warn');
  const path = isVideo ? '/v1/videos' : '/v1/images/tasks', started = Date.now();
  const more = isVideo ? {duration: parseInt($('vidDur').value) || 5} : {timeout: 600};
  let task = {status: 'queued'}, shown = '';
  const tick = () => {
    const status = _normTaskStatus(task.status);
    if (status !== shown) box.innerHTML = playState(shown = status, '') + '<div class="job-bar"></div>';
    box.querySelector('.play-state span:last-child').textContent = fmtSpan((Date.now() - started) / 1000);
  };
  btn.disabled = true;
  box.hidden = false;
  tick();
  const timer = setInterval(tick, 1000);
  try{
    task = await api(path, {method: 'POST', body: JSON.stringify({prompt, size: $(pre + 'Size').value, ...more})});
    loadStatus();
    for (let misses = 0; isRunning(task);){
      await new Promise(resolve => setTimeout(resolve, PLAY_WAIT));
      try{ task = await api(`${path}/${encodeURIComponent(task.id)}`); misses = 0; }
      catch(e){ if (++misses >= 6) throw new Error('状态查询暂时失败，请在任务记录查看，勿重复提交'); }
    }
    if (_normTaskStatus(task.status) !== 'succeeded') throw new Error(task.error || '生成失败');
    const media = stMediaOf(task), bytes = isVideo ? task.result.bytes : task.data[0].bytes;
    box.innerHTML = playState('succeeded', `${fmtSpan((Date.now() - started) / 1000)} · ${fmtBytes(bytes)}`,
        '<button type="button" class="ghost mini" onclick="goTab(\'tasks\')">打开任务记录</button>')
      + (isVideo ? `<video src="${esc(media.url)}" controls playsinline></video>` : `<img src="${esc(media.url)}" alt="">`)
      + `<details open><summary>返回的 JSON</summary><pre data-no-i18n>${esc(JSON.stringify(task, null, 2))}</pre></details>`;
  }catch(e){
    box.innerHTML = playState('failed', '') + `<p class="play-err" data-mt>${esc(e.message)}</p>`;
  }finally{
    clearInterval(timer);
    btn.disabled = false;
    loadStatus();
  }
}

document.querySelectorAll('[data-play]').forEach(form => {
  const ratio = form.querySelector('select');
  stShowRatio(ratio);
  ratio.addEventListener('change', () => stShowRatio(ratio));
  form.addEventListener('submit', e => { e.preventDefault(); playRun(form.dataset.play); });
  form.querySelector('textarea').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing){ e.preventDefault(); form.requestSubmit(); }
  });
});
