/* Data alignment controls. Configuration edits are never overwritten by status polling. */
const syncStateLabels={STOPPED:'已停止',STARTING:'启动中',WAITING_LOGIN:'等待登录',RUNNING:'正在同步',WAITING:'等待下轮',COOLDOWN:'源站频控冷却',STOPPING:'正在停止',ERROR:'运行异常',INTERRUPTED:'已中断'};
const syncFieldMap={hot_interval_seconds:'syncHotInterval',warm_interval_seconds:'syncWarmInterval',recent_interval_seconds:'syncRecentInterval',terminal_scan_interval_seconds:'syncTerminalInterval',recent_days:'syncRecentDays',history_interval_seconds:'syncHistoryInterval',active_detail_interval_seconds:'syncActiveDetailInterval',final_detail_interval_seconds:'syncFinalDetailInterval',face_refresh_interval_seconds:'syncFaceInterval',resume_overlap_days:'syncResumeDays',min_request_interval_seconds:'syncRequestInterval',pause_every:'syncPauseEvery',pause_seconds:'syncPauseSeconds',page_size:'syncPageSize',max_pages:'syncMaxPages',retry_limit:'syncRetryLimit'};
let syncLoaded=false,syncDirty=false,syncDefaults=null,syncSnapshot=null,syncRecordKind='logs',syncRecordPage=1,syncRecordSequence=0,syncBusy=false,syncRevision=null,syncPane='config';

/* —— 纯函数：设置页的展示换算，单独可测 —— */
function stNumber(value) {
  const number=Number(value);
  if (!Number.isFinite(number)) return '—';
  const rounded=Math.round(number*100)/100;
  const [integer,decimal]=String(rounded).split('.');
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(decimal?'.'+decimal:'');
}

function stDuration(value) {
  const number=Number(value);
  if (!Number.isFinite(number) || number<=0) return '';
  if (number<60) return `${stNumber(number)} 秒`;
  if (number<3600) return `${stNumber(number/60)} 分钟`;
  if (number<604800) return `${stNumber(number/3600)} 小时`;
  return `${stNumber(number/86400)} 天`;
}

function stDurationHint(value) {
  const text=stDuration(value);
  return text?`= ${text}`:'';
}

function stCoverageStats(coverage) {
  const stats={total:0,checked:0,pending:0,retry:0,off:0};
  (coverage || []).forEach(cell=>{
    stats.total+=1;
    if (!cell?.enabled) {stats.off+=1;return;}
    if (cell.errors || !cell.last_success_at) {
      if (cell.errors) stats.retry+=1;else stats.pending+=1;
      return;
    }
    stats.checked+=1;
  });
  return stats;
}

function stCoverageLabel(stats) {
  if (!stats || !stats.total) return '';
  const parts=[`已核对 ${stNumber(stats.checked)} 项`];
  if (stats.retry) parts.push(`待重试 ${stNumber(stats.retry)} 项`);
  return parts.join(' · ');
}

function fillSyncSettings(settings) {
  $('#syncStartDate').value=settings.start_date || '';$('#syncBrowser').value=settings.browser;
  $('#syncAutoResume').checked=settings.auto_resume;
  Object.entries(syncFieldMap).forEach(([key,id])=>{$(`#${id}`).value=settings[key];});
  $('#syncBusinessScope').innerHTML=Object.entries(businessLabels).map(([key,label])=>`<label><input type="checkbox" name="syncBusiness" value="${key}" ${settings.business_types.includes(key)?'checked':''}/>${label}</label>`).join('');
  $('#syncStatusScope').innerHTML=allApplicationStatuses.map(status=>`<label><input type="checkbox" name="syncStatus" value="${escapeHtml(status)}" ${settings.statuses.includes(status)?'checked':''}/>${escapeHtml(status)}</label>`).join('');
  setSyncDirty(false);updateDurationHints();updateAutoResumeLabel();
}

function readSyncSettings() {
  const settings={start_date:$('#syncStartDate').value || null,browser:$('#syncBrowser').value,auto_resume:$('#syncAutoResume').checked,
    business_types:$$('#syncBusinessScope input:checked').map(input=>input.value),statuses:$$('#syncStatusScope input:checked').map(input=>input.value)};
  Object.entries(syncFieldMap).forEach(([key,id])=>{settings[key]=Number($(`#${id}`).value);});
  if (!settings.business_types.length || !settings.statuses.length) throw new Error('请至少选择一类业务和一种状态');
  return settings;
}

function setSyncDirty(dirty, message) {
  syncDirty=dirty;
  const bar=$('#syncSaveBar');if (bar) bar.hidden=!dirty;
  const state=$('#syncConfigState');
  if (state) {
    state.textContent=message || (dirty?'有未保存的更改':'配置已保存');
    state.className='st-pill '+(dirty?'warn':'ok');
  }
}

function updateDurationHints() {
  $$('[data-duration-for]').forEach(span=>{
    const input=$(`#${span.dataset.durationFor}`);
    span.textContent=input?stDurationHint(input.value):'';
  });
}

function updateAutoResumeLabel() {
  const toggle=$('#syncAutoResume'),label=$('#syncAutoResumeLabel');
  if (toggle && label) label.textContent=toggle.checked?'已开启':'已关闭';
}

function showSyncPane(name) {
  syncPane=['config','coverage','records'].includes(name)?name:'config';
  $$('[data-sync-pane]').forEach(button=>{
    const chosen=button.dataset.syncPane===syncPane;
    button.classList.toggle('on',chosen);
    button.setAttribute('aria-selected',String(chosen));
  });
  $$('[data-sync-panel]').forEach(panel=>{panel.hidden=panel.dataset.syncPanel!==syncPane;});
}

async function saveSyncSettings(quiet=false) {
  if (!$('#syncSettingsForm').reportValidity())throw new Error('请检查同步配置中的日期和数值');
  const data=await api('/api/settings/data-sync',{method:'PUT',body:JSON.stringify(readSyncSettings())});
  setSyncDirty(false);
  $('#syncSettingsFeedback').textContent=data.message || '配置已保存，运行中的调度会读取新频率。浏览器选择在下次启动时生效。';
  if (!quiet)toast('同步配置已保存');
  return data;
}

async function discardSyncChanges() {
  if (!syncDirty) return;
  if (!confirm('放弃尚未保存的更改，重新读取已保存的配置？')) return;
  const config=await api('/api/settings/data-sync');
  syncDefaults=config.defaults;syncLoaded=true;
  fillSyncSettings(config.settings);
  $('#syncSettingsFeedback').textContent='已恢复为已保存的配置。';
}

function renderSyncStatus(data) {
  syncSnapshot=data;
  const runtime=data.runtime,running=Boolean(runtime.desired_running),state=runtime.state;
  $('#syncStateBadge').textContent=syncStateLabels[state] || state;$('#syncStateBadge').className=`st-pill dot sync-state sync-state-${state}`;
  $('#syncStateMessage').textContent=runtime.message || '保存同步配置后，点击启动同步。';
  $('#syncStart').disabled=syncBusy || running;$('#syncStop').disabled=syncBusy || !running;
  $('#syncReconcile').disabled=syncBusy || !running;$('#syncRelogin').disabled=syncBusy || !running;
  const history=data.history,total=Number(history.total_days) || 0,completed=Number(history.completed_days) || 0;
  const percent=total?Math.max(0,Math.min(100,100*completed/total)):0;
  const coverageNote=history.total_days?`连续覆盖至 ${escapeHtml(history.continuous_through || '尚未形成完整日期段')}`:'尚未配置历史起始日期';
  const coverageValue=history.total_days?`${stNumber(completed)}<em> / ${stNumber(total)} 天</em>`:'未配置';
  const retryPending=Number(data.retry_pending) || 0;
  const metrics=[
    {label:'业务申请',value:stNumber(data.total_applications),note:'当前数据库'},
    {label:'资料待补',value:data.live_enabled?stNumber(data.detail_pending):'—',note:'详情与操作员资料'},
    {label:'待执行任务',value:stNumber(data.tasks.PENDING || 0),note:'含定期复核任务'},
    {label:'异常待重试',value:stNumber(data.retry_pending),note:'断点与旧资料保留',tone:retryPending>0?'warn':''},
    {label:'历史覆盖',value:coverageValue,note:coverageNote,bar:history.total_days?`<div class="st-bar"><i style="width:${percent}%"></i></div>`:''},
  ];
  $('#syncMetrics').innerHTML=metrics.map(metric=>`<div class="${metric.tone || ''}"><small>${escapeHtml(metric.label)}</small><b>${metric.value}</b>${metric.bar || ''}<em>${escapeHtml(metric.note)}</em></div>`).join('');
  const work=data.current;
  $('#syncCurrentWork').textContent=work ? `当前任务：${businessTypeText(work.business_type)} · ${work.status || ({DETAIL:'申请详情',OPERATORS:'操作员资料',FINISH:'办结资料',FACE:'人脸核验',CHECK:'状态核对'})[work.kind] || work.kind} · ${work.day || work.application_no || '不限申请日期'}${work.page?` · 第 ${work.page} 页`:''}` : `最近心跳：${runtime.heartbeat?formatDate(runtime.heartbeat):'尚未启动'} · ${data.scope_note}`;
  $('#syncHistorySummary').textContent=history.start_date ? `起始 ${history.start_date} · 已完成 ${completed} / ${total} 天 · 连续覆盖至 ${history.continuous_through || '尚未形成完整日期段'}` : '尚未配置历史起始日期；当前已有数据全部保留';
  const fill=$('#syncCoverageFill');if (fill) fill.style.width=`${percent}%`;
  const stats=stCoverageStats(data.coverage),counts=$('#syncCoverageCounts');
  if (counts) {counts.textContent=stCoverageLabel(stats);counts.className='st-pill '+(stats.retry?'warn':'');}
  $('#syncCoverageHead').innerHTML='<tr><th>业务 / 状态</th>'+allApplicationStatuses.map(status=>`<th>${status}</th>`).join('')+'</tr>';
  $('#syncCoverageBody').innerHTML=Object.entries(businessLabels).map(([business,label])=>`<tr><th>${label}</th>${allApplicationStatuses.map(status=>{
    const cell=data.coverage.find(item=>item.business_type===business && item.status===status);
    if (!cell?.enabled)return '<td><span class="st-cell off">未纳入</span></td>';
    if (!cell.last_success_at)return `<td><span class="st-cell ${cell.errors?'err':'wait'}">${cell.errors?'待重试':'待核对'}</span></td>`;
    const time=escapeHtml(new Date(cell.last_success_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}));
    return `<td><span class="st-cell ${cell.errors?'err':'ok'}" title="${escapeHtml(formatDate(cell.last_success_at))}">${cell.errors?'待重试':'已核对'}<small>${time}</small></span></td>`;
  }).join('')}</tr>`).join('');
}

async function loadDataSync() {
  try {
    const calls=[api('/api/data-sync/status')];
    if (!syncLoaded)calls.push(api('/api/settings/data-sync'));
    const [status,config]=await Promise.all(calls);
    if (config){syncDefaults=config.defaults;fillSyncSettings(config.settings);syncLoaded=true;}
    renderSyncStatus(status);await loadSyncRecords();
  } catch(error){$('#syncStateMessage').textContent=error.message;$('#syncStateBadge').textContent='读取失败';$('#syncStateBadge').className='st-pill dot err';}
}

async function syncControl(action) {
  if (syncBusy)return;
  syncBusy=true;if(syncSnapshot)renderSyncStatus(syncSnapshot);
  try {
    if(action==='start')await saveSyncSettings(true);
    await api(`/api/data-sync/${action}`,{method:'POST'});
    toast(({start:'已启动，等待本机插卡登录',stop:'已请求停止，正在保存进度',reconcile:'已加入立即对齐队列',relogin:'已请求打开登录页面',retry:'已安排重试失败项'})[action]);
    await loadDataSync();await loadHealth();
  } catch(error){toast(error.message);$('#syncSettingsFeedback').textContent=error.message;}
  finally{syncBusy=false;if(syncSnapshot)renderSyncStatus(syncSnapshot);}
}

async function loadSyncRecords() {
  const sequence=++syncRecordSequence,params=new URLSearchParams({page:syncRecordPage,page_size:20});
  if($('#syncRecordFrom').value)params.set('date_from',$('#syncRecordFrom').value);
  if($('#syncRecordTo').value)params.set('date_to',$('#syncRecordTo').value);
  if($('#syncRecordEpoch').value)params.set('epoch',$('#syncRecordEpoch').value);
  if(syncRecordKind==='logs' && $('#syncRecordLevel').value)params.set('level',$('#syncRecordLevel').value);
  if(syncRecordKind==='changes' && $('#syncRecordBusiness').value)params.set('business_type',$('#syncRecordBusiness').value);
  $('#syncRecordBusiness').disabled=syncRecordKind!=='changes';$('#syncRecordLevel').disabled=syncRecordKind!=='logs';
  try {
    const data=await api(`/api/data-sync/${syncRecordKind}?${params}`);if(sequence!==syncRecordSequence)return;
    const headers=syncRecordKind==='logs'?['时间','类型','运行序号','记录']:syncRecordKind==='runs'?['运行序号','开始时间','结束时间','状态','说明']:['观察时间','申请单号','业务','状态变化'];
    $('#syncRecordsHead').innerHTML='<tr>'+headers.map(label=>`<th>${label}</th>`).join('')+'</tr>';
    $('#syncRecordsBody').innerHTML=data.items.length?data.items.map(item=>{
      if (syncRecordKind==='logs') {
        const level=item.level==='ERROR'?'<span class="st-pill warn">异常与重试</span>':'<span class="st-pill">运行信息</span>';
        return `<tr><td>${escapeHtml(formatDate(item.created_at))}</td><td>${level}</td><td>${escapeHtml(item.epoch || '—')}</td><td>${escapeHtml(item.message)}</td></tr>`;
      }
      const cells=syncRecordKind==='runs'?[item.epoch,formatDate(item.started_at),item.finished_at?formatDate(item.finished_at):'进行中',syncStateLabels[item.state] || item.state,item.message || '按日期分区与资料队列执行']:[formatDate(item.observed_at),item.application_no,businessTypeText(item.business_type),`${item.old_status || '首次发现'} → ${item.new_status}`];
      return '<tr>'+cells.map(value=>`<td>${escapeHtml(value)}</td>`).join('')+'</tr>';
    }).join(''):`<tr><td colspan="${headers.length}" class="sync-record-empty">暂无${({logs:'运行日志',runs:'运行任务',changes:'状态变化记录'})[syncRecordKind]}</td></tr>`;
    $('#syncRecordsPager').innerHTML=historyPagerHtml(syncRecordPage,data.total,20,'sync-record').replace(' 张',' 条');
    $$('[data-sync-record-page]').forEach(button=>button.addEventListener('click',()=>{syncRecordPage=Number(button.dataset.syncRecordPage);loadSyncRecords();}));
  } catch(error){if(sequence===syncRecordSequence)$('#syncRecordsBody').innerHTML=`<tr><td colspan="4" class="sync-record-empty">${escapeHtml(error.message)}</td></tr>`;}
}

function bindSettingsEvents() {
  $('#syncSettingsForm').addEventListener('input',()=>{setSyncDirty(true);updateDurationHints();});
  $('#syncSettingsForm').addEventListener('submit',async event=>{event.preventDefault();const button=$('#syncSaveSettings');button.disabled=true;try{await saveSyncSettings();await loadDataSync();}catch(error){toast(error.message);$('#syncSettingsFeedback').textContent=error.message;}finally{button.disabled=false;}});
  $('#syncResetFrequency').addEventListener('click',()=>{if(!syncDefaults)return;Object.entries(syncFieldMap).forEach(([key,id])=>{$(`#${id}`).value=syncDefaults[key];});setSyncDirty(true,'默认频率已填入，保存后生效');updateDurationHints();});
  $('#syncDiscard').addEventListener('click',async()=>{try{await discardSyncChanges();}catch(error){toast(error.message);$('#syncSettingsFeedback').textContent=error.message;}});
  $('#syncAutoResume').addEventListener('change',updateAutoResumeLabel);
  $$('[data-sync-pane]').forEach(button=>button.addEventListener('click',()=>showSyncPane(button.dataset.syncPane)));
  [['syncStart','start'],['syncStop','stop'],['syncReconcile','reconcile'],['syncRelogin','relogin'],['syncRetry','retry']].forEach(([id,action])=>$(`#${id}`).addEventListener('click',()=>syncControl(action)));
  $('#syncRefresh').addEventListener('click',loadDataSync);
  $('#syncReloadRecords').addEventListener('click',loadSyncRecords);
  $('#syncQueryRecords').addEventListener('click',()=>{syncRecordPage=1;loadSyncRecords();});
  $$('[data-sync-record]').forEach(button=>button.addEventListener('click',()=>{syncRecordKind=button.dataset.syncRecord;syncRecordPage=1;$$('[data-sync-record]').forEach(tab=>tab.classList.toggle('active',tab===button));loadSyncRecords();}));
  $('#syncImportHistory').addEventListener('click',async()=>{const button=$('#syncImportHistory');button.disabled=true;try{const info=await api('/api/data-sync/import-history',{method:'POST'});toast(`历史数据已合并，当前 ${info.record_count} 张申请单`);await loadDataSync();await loadHealth();}catch(error){toast(error.message);}finally{button.disabled=false;}});
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  $('#syncStartDate').max=['year','month','day'].map(kind=>parts.find(part=>part.type===kind).value).join('-');
  updateDurationHints();updateAutoResumeLabel();showSyncPane(syncPane);
  setInterval(async()=>{
    if(!state.syncAvailable || document.hidden)return;
    try {
      const data=await api('/api/data-sync/status');
      if(state.view==='settings'){renderSyncStatus(data);loadSyncRecords();}
      if(syncRevision!==null && syncRevision!==data.revision){await loadHealth();if(state.view==='businessStats')renderBusinessStats();if(state.view==='batch')loadBatchApplications();}
      syncRevision=data.revision;
    } catch(error){if(state.view==='settings')$('#syncStateMessage').textContent=`读取状态失败：${error.message}`;}
  },10000);
}
