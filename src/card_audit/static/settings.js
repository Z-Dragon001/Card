/* Data alignment controls. Configuration edits are never overwritten by status polling. */
const syncStateLabels={STOPPED:'已停止',STARTING:'启动中',WAITING_LOGIN:'等待登录',RUNNING:'正在同步',WAITING:'等待下轮',COOLDOWN:'源站频控冷却',STOPPING:'正在停止',ERROR:'运行异常',INTERRUPTED:'已中断'};
const syncFieldMap={hot_interval_seconds:'syncHotInterval',warm_interval_seconds:'syncWarmInterval',recent_interval_seconds:'syncRecentInterval',recent_days:'syncRecentDays',history_interval_seconds:'syncHistoryInterval',active_detail_interval_seconds:'syncActiveDetailInterval',final_detail_interval_seconds:'syncFinalDetailInterval',resume_overlap_days:'syncResumeDays',min_request_interval_seconds:'syncRequestInterval',pause_every:'syncPauseEvery',pause_seconds:'syncPauseSeconds',page_size:'syncPageSize',max_pages:'syncMaxPages',retry_limit:'syncRetryLimit'};
let syncLoaded=false,syncDirty=false,syncDefaults=null,syncSnapshot=null,syncRecordKind='logs',syncRecordPage=1,syncRecordSequence=0,syncBusy=false,syncRevision=null;

function fillSyncSettings(settings) {
  $('#syncStartDate').value=settings.start_date || '';$('#syncBrowser').value=settings.browser;
  $('#syncAutoResume').checked=settings.auto_resume;
  Object.entries(syncFieldMap).forEach(([key,id])=>{$(`#${id}`).value=settings[key];});
  $('#syncBusinessScope').innerHTML=Object.entries(businessLabels).map(([key,label])=>`<label><input type="checkbox" name="syncBusiness" value="${key}" ${settings.business_types.includes(key)?'checked':''}/>${label}</label>`).join('');
  $('#syncStatusScope').innerHTML=allApplicationStatuses.map(status=>`<label><input type="checkbox" name="syncStatus" value="${escapeHtml(status)}" ${settings.statuses.includes(status)?'checked':''}/>${escapeHtml(status)}</label>`).join('');
  syncDirty=false;$('#syncConfigState').textContent='配置已保存';$('#syncConfigState').classList.remove('dirty');
}

function readSyncSettings() {
  const settings={start_date:$('#syncStartDate').value || null,browser:$('#syncBrowser').value,auto_resume:$('#syncAutoResume').checked,
    business_types:$$('#syncBusinessScope input:checked').map(input=>input.value),statuses:$$('#syncStatusScope input:checked').map(input=>input.value)};
  Object.entries(syncFieldMap).forEach(([key,id])=>{settings[key]=Number($(`#${id}`).value);});
  if (!settings.business_types.length || !settings.statuses.length) throw new Error('请至少选择一类业务和一种状态');
  return settings;
}

async function saveSyncSettings(quiet=false) {
  if (!$('#syncSettingsForm').reportValidity())throw new Error('请检查同步配置中的日期和数值');
  const data=await api('/api/settings/data-sync',{method:'PUT',body:JSON.stringify(readSyncSettings())});
  syncDirty=false;$('#syncConfigState').textContent='配置已保存';$('#syncConfigState').classList.remove('dirty');
  $('#syncSettingsFeedback').textContent='配置已保存，运行中的调度会读取新频率。浏览器选择在下次启动时生效。';
  if (!quiet)toast('同步配置已保存');
  return data;
}

function renderSyncStatus(data) {
  syncSnapshot=data;
  const runtime=data.runtime,running=Boolean(runtime.desired_running),state=runtime.state;
  $('#syncStateBadge').textContent=syncStateLabels[state] || state;$('#syncStateBadge').className=`sync-state sync-state-${state}`;
  $('#syncStateMessage').textContent=runtime.message || '保存同步配置后，点击启动同步。';
  $('#syncStart').disabled=syncBusy || running;$('#syncStop').disabled=syncBusy || !running;
  $('#syncReconcile').disabled=syncBusy || !running;$('#syncRelogin').disabled=syncBusy || !running;
  const history=data.history,historyValue=history.total_days?`${history.completed_days} / ${history.total_days}`:'未配置';
  $('#syncMetrics').innerHTML=[['业务申请',data.total_applications,'当前数据库'],['资料待补',data.live_enabled?data.detail_pending:'—','详情与操作员资料'],['待执行任务',data.tasks.PENDING || 0,'含定期复核任务'],['异常待重试',data.retry_pending,'断点与旧资料保留'],['历史覆盖',historyValue,'已完成天数 / 总天数']].map(([label,value,note])=>`<div><span>${label}</span><strong>${escapeHtml(value)}</strong><small>${note}</small></div>`).join('');
  const work=data.current;
  $('#syncCurrentWork').textContent=work ? `当前任务：${businessTypeText(work.business_type)} · ${work.status || ({DETAIL:'申请详情',OPERATORS:'操作员资料',FINISH:'办结资料',FACE:'人脸核验',CHECK:'状态核对'})[work.kind] || work.kind} · ${work.day || work.application_no || '不限申请日期'}${work.page?` · 第 ${work.page} 页`:''}` : `最近心跳：${runtime.heartbeat?formatDate(runtime.heartbeat):'尚未启动'} · ${data.scope_note}`;
  $('#syncHistorySummary').textContent=history.start_date ? `起始 ${history.start_date} · 已完成 ${history.completed_days} / ${history.total_days} 天 · 连续覆盖至 ${history.continuous_through || '尚未形成完整日期段'}` : '尚未配置历史起始日期；当前已有数据全部保留';
  $('#syncCoverageHead').innerHTML='<tr><th>业务 / 状态</th>'+allApplicationStatuses.map(status=>`<th>${status}</th>`).join('')+'</tr>';
  $('#syncCoverageBody').innerHTML=Object.entries(businessLabels).map(([business,label])=>`<tr><th>${label}</th>${allApplicationStatuses.map(status=>{
    const cell=data.coverage.find(item=>item.business_type===business && item.status===status);
    if (!cell?.enabled)return '<td><span class="sync-cell disabled">未纳入</span></td>';
    if (!cell.last_success_at)return `<td><span class="sync-cell ${cell.errors?'error':'pending'}">${cell.errors?'待重试':'待核对'}</span></td>`;
    return `<td><span class="sync-cell ${cell.errors?'error':'complete'}" title="${escapeHtml(formatDate(cell.last_success_at))}">${cell.errors?'待重试':'已核对'}</span><time>${escapeHtml(new Date(cell.last_success_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}))}</time></td>`;
  }).join('')}</tr>`).join('');
}

async function loadDataSync() {
  try {
    const calls=[api('/api/data-sync/status')];
    if (!syncLoaded)calls.push(api('/api/settings/data-sync'));
    const [status,config]=await Promise.all(calls);
    if (config){syncDefaults=config.defaults;fillSyncSettings(config.settings);syncLoaded=true;}
    renderSyncStatus(status);await loadSyncRecords();
  } catch(error){$('#syncStateMessage').textContent=error.message;$('#syncStateBadge').textContent='读取失败';}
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
      const cells=syncRecordKind==='logs'?[formatDate(item.created_at),item.level==='ERROR'?'异常与重试':'运行信息',item.epoch || '—',item.message]:syncRecordKind==='runs'?[item.epoch,formatDate(item.started_at),item.finished_at?formatDate(item.finished_at):'进行中',syncStateLabels[item.state] || item.state,item.message || '按日期分区与资料队列执行']:[formatDate(item.observed_at),item.application_no,businessTypeText(item.business_type),`${item.old_status || '首次发现'} → ${item.new_status}`];
      return '<tr>'+cells.map(value=>`<td>${escapeHtml(value)}</td>`).join('')+'</tr>';
    }).join(''):`<tr><td colspan="${headers.length}" class="sync-record-empty">暂无${({logs:'运行日志',runs:'运行任务',changes:'状态变化记录'})[syncRecordKind]}</td></tr>`;
    $('#syncRecordsPager').innerHTML=historyPagerHtml(syncRecordPage,data.total,20,'sync-record').replace(' 张',' 条');
    $$('[data-sync-record-page]').forEach(button=>button.addEventListener('click',()=>{syncRecordPage=Number(button.dataset.syncRecordPage);loadSyncRecords();}));
  } catch(error){if(sequence===syncRecordSequence)$('#syncRecordsBody').innerHTML=`<tr><td colspan="4" class="sync-record-empty">${escapeHtml(error.message)}</td></tr>`;}
}

function bindSettingsEvents() {
  $('#syncSettingsForm').addEventListener('input',()=>{syncDirty=true;$('#syncConfigState').textContent='有未保存的更改';$('#syncConfigState').classList.add('dirty');});
  $('#syncSettingsForm').addEventListener('submit',async event=>{event.preventDefault();const button=$('#syncSaveSettings');button.disabled=true;try{await saveSyncSettings();await loadDataSync();}catch(error){toast(error.message);$('#syncSettingsFeedback').textContent=error.message;}finally{button.disabled=false;}});
  $('#syncResetFrequency').addEventListener('click',()=>{if(!syncDefaults)return;Object.entries(syncFieldMap).forEach(([key,id])=>{$(`#${id}`).value=syncDefaults[key];});syncDirty=true;$('#syncConfigState').textContent='默认频率已填入，保存后生效';$('#syncConfigState').classList.add('dirty');});
  [['syncStart','start'],['syncStop','stop'],['syncReconcile','reconcile'],['syncRelogin','relogin'],['syncRetry','retry']].forEach(([id,action])=>$(`#${id}`).addEventListener('click',()=>syncControl(action)));
  $('#syncRefresh').addEventListener('click',loadDataSync);
  $('#syncReloadRecords').addEventListener('click',loadSyncRecords);
  $('#syncQueryRecords').addEventListener('click',()=>{syncRecordPage=1;loadSyncRecords();});
  $$('[data-sync-record]').forEach(button=>button.addEventListener('click',()=>{syncRecordKind=button.dataset.syncRecord;syncRecordPage=1;$$('[data-sync-record]').forEach(tab=>tab.classList.toggle('active',tab===button));loadSyncRecords();}));
  $('#syncImportHistory').addEventListener('click',async()=>{const button=$('#syncImportHistory');button.disabled=true;try{const info=await api('/api/data-sync/import-history',{method:'POST'});toast(`历史数据已合并，当前 ${info.record_count} 张申请单`);await loadDataSync();await loadHealth();}catch(error){toast(error.message);}finally{button.disabled=false;}});
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  $('#syncStartDate').max=['year','month','day'].map(kind=>parts.find(part=>part.type===kind).value).join('-');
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
