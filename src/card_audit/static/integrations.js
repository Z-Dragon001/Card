/* Model/QCC settings: credentials stay in form memory, status polling never refills forms. */
(() => {
  const byId = id => document.getElementById(id);
  let tab = 'data', models = null, qcc = null, runtime = null, hardware = null;
  let source = 'local', modelDirty = false, qccDirty = false, busy = false;
  let modelTest = '', testSource = '', qccTests = {}, loadSequence = 0;
  let localStartTask = null;
  let deploymentFilled = false, deviceChosen = false, deployTouched = false;
  const interfaces = [['2001','企业主体核验'],['739','经营异常'],['740','失信被执行人'],['741','被执行人'],['410','企业基本信息']];
  const states = {stopped:'已停止',starting:'启动中',running:'运行中',stopping:'正在停止',stop_pending:'等待请求结束',error:'异常'};
  const stateTones = {running:'ok',starting:'info',stopping:'info',stop_pending:'info',error:'err'};
  const taskStates = {running:'进行中',completed:'已完成',failed:'失败',cancelled:'已取消',interrupted:'已中断'};
  const gb = bytes => typeof bytes === 'number' ? (bytes / 1024 ** 3).toFixed(1) + ' GB' : '无法读取';
  const esc = value => escapeHtml(String(value ?? ''));
  const value = id => byId(id).value.trim();
  const number = id => Number(byId(id).value);
  const count = value => Number.isFinite(Number(value)) ? Number(value).toLocaleString('zh-CN') : '—';
  function feedback(text, error = false, target = tab === 'qcc' ? 'qccFeedback' : 'modelFeedback') {
    byId(target).textContent = text;
    byId(target).classList.toggle('error', error);
  }
  function fact(label, text) { return `<div class="st-fact"><small>${esc(label)}</small><b>${esc(text)}</b></div>`; }
  function invalidateModel() {
    modelDirty = true;modelTest = '';testSource = '';
    byId('externalSavedState').textContent = '有未保存的修改';
    byId('externalSavedState').className = 'st-pill warn';
    updateSaveBars();controls();
  }
  function updateSaveBars() {
    const modelBar = byId('modelSaveBar'), qccBar = byId('qccSaveBar');
    if (modelBar) modelBar.hidden = !modelDirty;
    if (qccBar) qccBar.hidden = !qccDirty;
  }
  function deployStepStates(hardwareOk, runtimeReady, modelFile) {
    if (!hardwareOk) return ['cur','lock','lock','lock'];
    if (!runtimeReady) return ['done','cur','lock','lock'];
    if (!modelFile) return ['done','done','cur','lock'];
    return ['done','done','done','cur'];
  }
  function renderDeploySteps() {
    const hwErrors = hardware?.errors?.length || 0;
    const hardwareOk = Boolean(hardware) && hwErrors === 0;
    const selectedRuntime = runtime?.runtimes?.[value('runtimeBackend')];
    const runtimeReady = Boolean(selectedRuntime?.ready ?? runtime?.runtime_ready);
    const statesList = deployStepStates(hardwareOk, runtimeReady, byId('localModelFile').value);
    document.querySelectorAll('[data-deploy-step]').forEach((step, index) => {
      step.className = 'st-step ' + (statesList[index] || 'lock');
      const no = step.querySelector('.no');
      if (no) no.textContent = statesList[index] === 'done' ? '✓' : String(index + 1);
    });
    byId('modelHardwareState').textContent = !hardware ? '未检测' : (hwErrors ? '检测异常' : '已检测');
    byId('modelHardwareState').className = 'st-pill ' + (!hardware ? '' : (hwErrors ? 'err' : 'ok'));
    const deployed = Boolean(runtime?.deployment);
    byId('modelDeployBadge').textContent = deployed ? '已部署，可跳过' : '尚未部署';
    byId('modelDeployBadge').className = 'st-pill ' + (deployed ? 'ok' : 'warn');
    byId('modelDeployTitle').textContent = deployed ? '更换或重新部署模型' : '部署本地模型';
    if (!deployTouched) {
      byId('modelDeployBody').hidden = deployed;
      byId('modelDeployToggle').textContent = deployed ? '展开步骤' : '收起步骤';
    }
  }
  function externalPayload() {
    return {name:value('externalName'),base_url:value('externalUrl'),model:value('externalModel'),
      api_key:value('externalKey'),clear_api_key:byId('externalClearKey').checked,
      allow_http:byId('externalHttp').checked,timeout_seconds:number('externalTimeout'),concurrency:number('externalConcurrency')};
  }
  function modelPayload(selected = source, activate = false) {
    if (!models) throw new Error('请先读取配置');
    return {version:models.version,source:selected,external:selected === 'external' ? externalPayload() : null,
      auto_start:byId('modelAutoStart').checked,activate,test_id:modelTest};
  }
  function qccPayload() {
    if (!qcc) throw new Error('请先读取企查查配置');
    return {version:qcc.version,enabled:byId('qccEnabled').checked,api_key:value('qccApiKey'),secret_key:value('qccSecretKey'),
      clear_api_key:byId('qccClearKey').checked,clear_secret_key:byId('qccClearSecret').checked,
      timeout_seconds:number('qccTimeout'),max_pages:number('qccMaxPages'),cache_ttl_days:number('qccCacheDays')};
  }
  async function post(path, payload = {}) { return api(path,{method:'POST',body:JSON.stringify(payload)}); }
  function controls() {
    document.querySelectorAll('.integration-panel button').forEach(button => {button.disabled = busy;});
    const running = runtime?.state === 'running', operating = runtime?.task?.status === 'running';
    const usingLocal = running && models?.active_source === 'local' && models?.active_deployment_id === runtime?.loaded_id;
    byId('localStart').disabled = busy || operating || ['stopping','stop_pending'].includes(runtime?.state) ||
      usingLocal || !runtime?.deployment;
    byId('localStart').textContent = running && !usingLocal ? '切换到本地模型' : '启动模型';
    byId('localStop').disabled = busy || operating || !['running','stop_pending'].includes(runtime?.state);
    byId('localForceStop').hidden = !['stopping','stop_pending'].includes(runtime?.state);
    byId('localForceStop').disabled = busy;
    byId('localTest').disabled = busy || operating || !running;
    byId('externalActivate').disabled = busy || !modelTest || testSource !== 'external';
    const selectedRuntime = runtime?.runtimes?.[value('localDevice')];
    byId('modelDeployButton').disabled = busy || operating || !hardware || hardware.errors.length > 0 || !(selectedRuntime?.ready ?? runtime?.runtime_ready) || !value('localModelFile') || ['running','starting','stopping','stop_pending'].includes(runtime?.state);
    const install = document.querySelector('[data-integration-action="install"]');
    install.disabled = busy || operating || !runtime?.platform?.supported || (value('runtimeBackend') === 'cann' && runtime?.platform?.system !== 'Linux') || ['running','starting','stopping','stop_pending'].includes(runtime?.state);
    byId('cannInstallHint').hidden = value('runtimeBackend') !== 'cann';
    byId('localGpuIndex').disabled = value('localDevice') === 'cpu';
    byId('localDeviceIndexLabel').textContent = value('localDevice') === 'cann' ? 'NPU 逻辑序号' : '设备序号';
    byId('localDeviceIndexHint').textContent = value('localDevice') === 'cann' ? '填写检测结果中的 NPU 序号，系统会对应到具体卡和芯片。' : '使用硬件检测结果中的设备序号。';
    renderDeploySteps();
  }
  function chooseSource(selected, dirty = true) {
    if (selected !== source) feedback('',false,'modelFeedback');
    source = selected;
    document.querySelectorAll('[data-model-source]').forEach(button => button.setAttribute('aria-pressed',String(button.dataset.modelSource === source)));
    byId('localModelPane').hidden = source !== 'local';byId('externalModelPane').hidden = source !== 'external';
    if (dirty) invalidateModel();
  }
  function fillModels(data) {
    models = data;
    const c = data.external;
    for (const [id,v] of Object.entries({externalName:c.name,externalUrl:c.base_url,externalModel:c.model,
      externalTimeout:c.timeout_seconds,externalConcurrency:c.concurrency})) byId(id).value = v ?? '';
    byId('externalHttp').checked = c.allow_http;byId('externalKey').value = '';byId('externalClearKey').checked = false;
    byId('externalKeyState').textContent = c.api_key_set ? '已保存' : '未配置';
    byId('externalKeyState').className = 'st-pill ' + (c.api_key_set ? 'ok' : '');
    byId('modelAutoStart').checked = data.auto_start;
    byId('externalSavedState').textContent = data.version ? '已保存' : '初始配置';
    byId('externalSavedState').className = 'st-pill ' + (data.version ? 'ok' : '');
    modelDirty = false;modelTest = '';testSource = '';chooseSource(data.source, false);updateSaveBars();renderRuntime();
  }
  function fillQcc(data) {
    qcc = data;qccDirty = false;
    byId('qccEnabled').checked = data.enabled;
    for (const [id,v] of Object.entries({qccTimeout:data.timeout_seconds,qccMaxPages:data.max_pages,qccCacheDays:data.cache_ttl_days})) byId(id).value = v;
    byId('qccApiKey').value = '';byId('qccSecretKey').value = '';byId('qccClearKey').checked = false;byId('qccClearSecret').checked = false;
    byId('qccKeyState').textContent = data.api_key_set ? '已配置' : '未配置';
    byId('qccKeyState').className = 'st-pill ' + (data.api_key_set ? 'ok' : '');
    byId('qccSecretState').textContent = data.secret_key_set ? '已配置' : '未配置';
    byId('qccSecretState').className = 'st-pill ' + (data.secret_key_set ? 'ok' : '');
    byId('qccConfigState').textContent = data.enabled ? '已启用' : '已停用 · 待核验';
    byId('qccConfigState').className = 'st-pill ' + (data.enabled ? 'ok' : '');
    updateSaveBars();
    renderInterfaces();
  }
  function renderInterfaces() {
    byId('qccInterfaceList').innerHTML = `<table class="st-api"><thead><tr><th>接口</th><th>用途</th><th>最近测试</th><th class="right">操作</th></tr></thead><tbody>` +
      interfaces.map(([id,name]) => {
        const test = qccTests[id];
        const status = test ? (test.success ? '<span class="st-pill ok">最近测试通过</span>' : '<span class="st-pill err">最近测试失败</span>') : '<span class="st-pill">未测试</span>';
        return `<tr><td><b>${esc(name)}</b><small>${id}</small></td><td>${id === '410' ? '<span class="st-pill">手动查询</span>' : '<span class="st-pill info">审核必需</span>'}</td><td>${status}</td><td class="right"><button type="button" class="st-btn sm" data-qcc-test="${id}">测试</button></td></tr>`;
      }).join('') + '</tbody></table>';
  }
  function renderRuntime() {
    if (models) byId('modelActiveStatus').textContent = models.active_source ? `当前审核来源：${models.active_source === 'local' ? '本地部署' : '外部 API'} · ${models.active_model || ''}` : '尚未配置审核使用的模型';
    if (!runtime) {controls();return;}
    const d = runtime.deployment;
    byId('localRunName').textContent = d ? `· ${d.model_name}` : '';
    if (!deploymentFilled) {
      if (d) {
        for (const [id,v] of Object.entries({localDevice:d.device,runtimeBackend:d.device,localGpuIndex:d.gpu_index,localModelName:d.model_name,localContext:d.context_length,localConcurrency:d.concurrency,localPort:d.port})) byId(id).value = v;
      } else if (runtime.cann_runtime && !deviceChosen) {byId('runtimeBackend').value='cann';byId('localDevice').value='cann';}
      deploymentFilled = true;
    }
    byId('localRuntimeState').textContent = states[runtime.state] || runtime.state;
    byId('localRuntimeState').className = 'st-pill dot ' + (stateTones[runtime.state] || '');
    byId('localRuntimeInfo').innerHTML = d ? fact('运行设备',d.device === 'cann' ? `昇腾 NPU ${d.gpu_index} · CANN` : d.device === 'cuda' ? `GPU ${d.gpu_index}` : 'CPU') +
      fact('上下文长度',`${count(d.context_length)} tokens`) + fact('同时生成请求数',count(d.concurrency)) + fact('正在生成的请求',count(runtime.active_requests)) : '<div class="st-empty">尚未部署模型。请先检测设备并准备模型文件。</div>';
    byId('modelRuntimeLog').textContent = runtime.logs || '暂无日志';
    const evidencePanel = byId('modelOffloadEvidence'), report = runtime.offload_verification;
    evidencePanel.hidden = !report?.requested_device;
    if (report?.requested_device) {
      const observed = report.observed_offloaded_layers;
      evidencePanel.innerHTML = `<p><strong>最近一次 NPU 验证 · ${esc(report.status === 'confirmed' ? '找到权重加载日志' : '需要现场确认')}</strong></p>` +
        `<p class="muted-note">${esc(formatDate(report.checked_at * 1000))} · ${esc(report.requested_device)} · PID ${esc(report.pid ?? '未知')} · 日志提供的卸载层数：${esc(observed ?? '未知')}。这是最近一次验证记录，当前模型${runtime.state === 'running' ? '运行中' : '未处于运行状态'}。</p>` +
        (report.warning ? `<p class="st-feedback error">${esc(report.warning)}</p>` : '') +
        `<ul>${(report.evidence || []).map(item => `<li>${esc(item.detail)}</li>`).join('')}</ul>`;
    } else evidencePanel.textContent = '';
    if (runtime.error) byId('localRuntimeInfo').innerHTML += `<div class="st-feedback error wide">${esc(runtime.error)}</div>`;
    const selectedRuntime = runtime.runtimes?.[value('runtimeBackend')];
    const ready = selectedRuntime?.ready ?? runtime.runtime_ready, installed = selectedRuntime?.installed;
    byId('runtimeInstallState').textContent = ready ? `运行组件已就绪${installed?.version ? ' · ' + installed.version : ''}` : '尚未安装所选运行组件';
    byId('runtimeInstallState').className = 'st-pill ' + (ready ? 'ok' : 'warn');
    byId('runtimePlatform').textContent = runtime.platform ? `${runtime.platform.system} · ${runtime.platform.arch}${value('runtimeBackend') === 'cann' ? ' · 昇腾 CANN' : runtime.platform.supported ? ' · 自动匹配安装包' : ' · 暂不支持自动安装'}` : '';
    byId('cannInstallLog').textContent = runtime.install_logs || '暂无日志';
    const task = runtime.task || runtime.tasks?.[0];
    byId('modelTaskPanel').hidden = !task;
    if (task) {
      byId('modelTaskStatus').textContent = `${taskStates[task.status] || task.status} · ${task.phase} ${task.message || ''}`;
      byId('modelTaskProgress').hidden = !(task.total_bytes > 0 && task.status === 'running');
      byId('modelTaskProgress').value = task.total_bytes ? Math.min(100,100 * task.done_bytes / task.total_bytes) : 0;
      byId('modelTaskHistory').textContent = (runtime.tasks || []).slice(0,5).map(t => `${formatDate(t.created_at * 1000)} · ${taskStates[t.status] || t.status} · ${t.phase}`).join(' / ');
      document.querySelector('[data-integration-action="cancel-task"]').hidden = task.status !== 'running' || task.kind === 'stop';
    }
    if (runtime.state !== 'running' && testSource === 'local') {modelTest = '';testSource = '';}
    controls();
  }
  async function refreshRuntime() {
    const [status,config] = await Promise.all([api('/api/models/runtime'),api('/api/settings/models')]);
    runtime = status;
    if (models) {
      models.active_source = config.active_source;models.active_model = config.active_model;
      models.active_deployment_id = config.active_deployment_id;
      const ownStart = localStartTask && status.task?.id === localStartTask.id && status.task.status === 'completed' && config.version === localStartTask.version + 1;
      // Polling must not advance the version while preserving stale form fields.
      // Only our own successful start changes source/active without changing inputs.
      if (ownStart) models.version = config.version;
      if (localStartTask && status.task?.id === localStartTask.id && status.task.status !== 'running') localStartTask = null;
    }
    renderRuntime();
  }
  async function refreshCatalog() {
    const selected = value('localModelFile') || runtime?.deployment?.model_file || '';
    const catalog = await api('/api/models/catalog');
    const select = byId('localModelFile');
    select.innerHTML = `<option value="">${catalog.models.length ? '请选择模型' : '暂无模型，请放入 models 文件夹后刷新'}</option>` +
      catalog.models.map(item => `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(gb(item.size_bytes))}</option>`).join('');
    if (catalog.models.some(item => item.id === selected)) select.value = selected;
    byId('modelCatalogHint').textContent = `已发现 ${catalog.models.length} 个通过文件检查的模型。已过滤词表、损坏及分片文件；仍需部署验证。将单文件 GGUF 放入 models 文件夹（支持子目录）后刷新。`;
    controls();
  }
  async function load(selected = tab, force = false) {
    const sequence = ++loadSequence;
    try {
      if (selected === 'models') {
        const [config,status] = await Promise.all([api('/api/settings/models'),api('/api/models/runtime')]);
        if (sequence !== loadSequence) return;
        runtime = status;
        if (!modelDirty || force) fillModels(config);else renderRuntime();
        await refreshCatalog();
      } else if (selected === 'qcc') {
        const config = await api('/api/settings/qcc');
        if (sequence === loadSequence && (!qccDirty || force)) fillQcc(config);
      }
    } catch (error) {feedback(error.message,true,selected === 'qcc' ? 'qccFeedback' : 'modelFeedback');}
  }
  function open(selected) {
    if (!selected) selected = location.hash.match(/^#settings\/(data|models|qcc|account)$/)?.[1] || tab;
    tab = ['data','models','qcc','account'].includes(selected) ? selected : 'data';
    document.querySelectorAll('[data-settings-tab]').forEach(button => {
      const chosen = button.dataset.settingsTab === tab;
      button.setAttribute('aria-selected',String(chosen));byId(button.getAttribute('aria-controls')).hidden = !chosen;
    });
    if (state.view !== 'settings') {setView('settings');return;}
    if (tab === 'data') loadDataSync();else if (tab === 'models' || tab === 'qcc') load(tab);
  }
  async function run(work) {
    if (busy) return;busy = true;controls();
    try {await work();} catch (error) {feedback(error.message,true);} finally {busy = false;controls();}
  }
  async function saveModel(selected, activate) {
    if (selected === 'external' && !byId('externalModelForm').reportValidity()) return;
    const payload = modelPayload(selected,activate);
    const saved = await api('/api/settings/models',{method:'PUT',body:JSON.stringify(payload)});
    fillModels(saved);feedback(activate ? '配置已启用，新审核使用此来源；进行中的审核保持原配置。' : '配置已保存，当前审核来源未改变。');
  }
  async function testModel(selected) {
    if (selected === 'external' && !byId('externalModelForm').reportValidity()) return;
    const payload = modelPayload(selected), snapshot = JSON.stringify(payload);
    feedback('正在测试生成与 JSON 输出，请稍候…');
    const result = await post('/api/settings/models/test',payload);
    if (snapshot !== JSON.stringify(modelPayload(selected))) {feedback('配置已改变，请重新测试。',true);return;}
    modelTest = result.success ? result.test_id : '';testSource = result.success ? selected : '';
    feedback(`${result.message} · ${result.elapsed_ms} ms`,!result.success);
  }
  async function handle(action) {
    if (action === 'refresh-models' || action === 'refresh-qcc') {
      const dirty = action === 'refresh-models' ? modelDirty : qccDirty;
      if (dirty && !confirm('重新读取会放弃此表单尚未保存的更改，是否继续？')) return;
      return load(action === 'refresh-models' ? 'models' : 'qcc',true);
    }
    if (action === 'save-local') return saveModel('local',false);
    if (action === 'save-external') return saveModel('external',false);
    if (action === 'refresh-catalog') return refreshCatalog();
    if (action === 'test-local') return testModel('local');
    if (action === 'test-external') return testModel('external');
    if (action === 'hardware') {
      feedback('正在检测审核主机设备…');hardware = await post('/api/models/hardware/check');
      byId('modelHardware').innerHTML = fact('检测主机',hardware.hostname + ' · ' + hardware.system) +
        fact('处理器',`${hardware.cpu.name} · ${hardware.cpu.cores ?? '未知'} 核 / ${hardware.cpu.threads ?? '未知'} 线程`) +
        fact('内存可用 / 总量',`${gb(hardware.memory.available_bytes)} / ${gb(hardware.memory.total_bytes)}`) +
        fact('模型目录可用空间',gb(hardware.disk.free_bytes)) +
        fact('NVIDIA GPU',hardware.gpu.devices.length ? hardware.gpu.devices.map(g => `GPU ${g.index} · ${g.name} · 可用 ${gb(g.available_bytes)} / ${gb(g.total_bytes)}`).join('；') : hardware.gpu.message) +
        fact('昇腾 NPU',hardware.npu?.devices?.length ? hardware.npu.devices.map(n => `NPU ${n.index} · ${n.name} · 卡 ${n.npu_id} / 芯片 ${n.chip_id} · 估算可用 ${gb(n.available_bytes)} / ${gb(n.total_bytes)}`).join('；') : hardware.npu?.message || '未检测到昇腾设备') +
        fact('CANN 环境',hardware.npu?.toolkit?.ready ? `Toolkit ${hardware.npu.toolkit.version || '版本未知'} · ${hardware.npu.message}` : hardware.npu?.toolkit?.message || '未就绪');
      if (hardware.npu?.status === 'available' && !runtime?.deployment && !deviceChosen) {
        byId('runtimeBackend').value='cann';byId('localDevice').value='cann';byId('localGpuIndex').value=hardware.npu.devices[0].index;
      }
      renderRuntime();
      feedback(hardware.errors.length ? hardware.errors.join('；') : '硬件检查完成。请按检测结果选择设备，安装组件后再部署验证。',hardware.errors.length > 0);
      return;
    }
    if (action === 'install') {await post('/api/models/runtime/install',{backend:value('runtimeBackend')});feedback('已提交运行组件安装，可在任务区查看进度。');}
    if (action === 'start') {
      const version = models.version;
      const result = await post('/api/models/runtime/start');
      localStartTask = result.id ? {id:result.id,version} : null;
      if (!result.id) {
        const current = await api('/api/settings/models');
        if (current.version === version + 1) models.version = current.version;
      }
      modelTest = '';testSource = '';feedback('模型加载并验证成功后，新审核自动使用本地模型。');
    }
    if (action === 'stop') {await post('/api/models/runtime/stop');feedback('正在停止接收新请求，等待当前请求完成。');}
    if (action === 'force-stop') {
      if (!confirm('强制停止会中断正在生成的请求，审核将记录模型解释未完成。是否继续？')) return;
      await post('/api/models/runtime/stop',{force:true});
    }
    if (action === 'cancel-task') {await post('/api/models/tasks/cancel');feedback('已请求取消，正在等待当前步骤安全结束。');}
    await refreshRuntime();
  }
  window.IntegrationSettings = {open,deployStepStates};
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-settings-tab]').forEach(button => button.addEventListener('click', () => {
      const selected = button.dataset.settingsTab;
      history.replaceState(null,'',`#settings/${selected}`);open(selected);
    }));
    document.querySelectorAll('[data-model-source]').forEach(button => button.addEventListener('click', () => chooseSource(button.dataset.modelSource)));
    document.querySelectorAll('[data-integration-action]').forEach(button => button.addEventListener('click', () => run(() => handle(button.dataset.integrationAction))));
    byId('externalModelForm').addEventListener('input',invalidateModel);
    byId('modelAutoStart').addEventListener('change',invalidateModel);
    byId('externalModelForm').addEventListener('submit',event => {event.preventDefault();run(() => saveModel('external',true));});
    byId('localModelFile').addEventListener('change',() => {controls();renderDeploySteps();});
    byId('modelSave').addEventListener('click',() => run(() => handle(source === 'local' ? 'save-local' : 'save-external')));
    byId('modelDiscard').addEventListener('click',() => run(() => handle('refresh-models')));
    byId('modelDeployToggle').addEventListener('click',() => {
      deployTouched = true;
      const body = byId('modelDeployBody');
      body.hidden = !body.hidden;
      byId('modelDeployToggle').textContent = body.hidden ? '展开步骤' : '收起步骤';
    });
    byId('qccDiscard').addEventListener('click',() => run(() => handle('refresh-qcc')));
    byId('qccInterfaceList').addEventListener('click',event => {
      const button = event.target.closest('[data-qcc-test]');
      if (!button) return;
      byId('qccTestApi').value = button.dataset.qccTest;
      byId('qccTestQuery').focus();
    });
    for (const id of ['runtimeBackend','localDevice']) byId(id).addEventListener('change',() => {
      deviceChosen=true;
      byId(id === 'runtimeBackend' ? 'localDevice' : 'runtimeBackend').value=value(id);
      if (value(id)==='cann' && hardware?.npu?.devices?.length) byId('localGpuIndex').value=hardware.npu.devices[0].index;
      renderRuntime();
    });
    byId('modelDeployForm').addEventListener('submit',event => {
      event.preventDefault();run(async () => {
        if (!hardware) throw new Error('请先检测硬件');
        await post('/api/models/deployments',{check_id:hardware.check_id,
          model_file:value('localModelFile'),model_name:value('localModelName'),
          device:value('localDevice'),gpu_index:number('localGpuIndex'),context_length:number('localContext'),
          concurrency:number('localConcurrency'),port:number('localPort')});
        modelTest = '';testSource='';feedback('已提交部署，完成文件和生成验证后保持停止状态。');await refreshRuntime();
      });
    });
    byId('qccConfigForm').addEventListener('input',() => {
      qccDirty = true;qccTests = {};renderInterfaces();byId('qccTestResult').textContent = '';
      byId('qccConfigState').textContent = '有未保存的更改';
      byId('qccConfigState').className = 'st-pill warn';
      updateSaveBars();
    });
    byId('qccConfigForm').addEventListener('submit',event => {event.preventDefault();run(async () => {
      const result = await api('/api/settings/qcc',{method:'PUT',body:JSON.stringify(qccPayload())});
      fillQcc(result);feedback('企查查配置已保存，没有发起查询。');
    });});
    byId('qccTestForm').addEventListener('submit',event => {event.preventDefault();run(async () => {
      if (!byId('qccConfigForm').reportValidity()) return;
      const config = qccPayload(),snapshot = JSON.stringify(config);
      const payload = {...config,api_code:value('qccTestApi'),search_key:value('qccTestQuery')};
      feedback('正在查询所选接口第一页…',false,'qccTestResult');
      const result = await post('/api/settings/qcc/test',payload);
      if (snapshot !== JSON.stringify(qccPayload())) {feedback('配置已改变，请重新测试。',true,'qccTestResult');return;}
      qccTests[payload.api_code] = result;renderInterfaces();
      feedback(`${result.success ? '接口请求成功' : '核验未完成'} · ${result.message || result.error || ''}\n业务状态：${result.status ?? '未返回'} · 耗时：${result.elapsed_ms} ms · 请求单号：${result.order_number || '未返回'}\n查询时间：${formatDate(result.queried_at)} · 仅测试第一页，不代表完整风险核验。`,!result.success,'qccTestResult');
    });});
    window.addEventListener('hashchange',() => {if (location.hash.startsWith('#settings/')) open();});
    window.addEventListener('beforeunload',event => {if (modelDirty || qccDirty) {event.preventDefault();event.returnValue = '';}});
    renderInterfaces();updateSaveBars();renderDeploySteps();controls();
    if (location.hash.startsWith('#settings/')) open();
    setInterval(() => {if (state.view === 'settings' && tab === 'models' && !document.hidden && !busy) refreshRuntime().catch(error => feedback(error.message,true));},2500);
  });
})();
