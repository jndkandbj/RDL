'use strict';

const $ = id => document.getElementById(id);
const fields = {id: '端点编号（序号）', net: '网络名称（连接依据）', x: 'X 坐标 *', y: 'Y 坐标 *', width: '端点宽度', height: '端点高度', diameter: '端点直径',type:'端点类型',thicken:'RDL 加粗标记'};
const aliases = {id:['id','序号','name','pin','pinname','bumpid','padid','bump','pad','名称','编号','引脚'],net:['net','netname','ballname','padname','signal','signalname','网络','网络名','信号','信号名'],x:['x','posx','centerx','xcoord','xcoordinate','x坐标','横坐标'],y:['y','posy','centery','ycoord','ycoordinate','y坐标','纵坐标'],width:['width','w','宽','宽度'],height:['height','h','高','高度'],diameter:['diameter','dia','直径'],type:['padtype','type','类型'],thicken:['是否加粗rdl線寬','是否加粗rdl线宽','加粗']};
const state = {bump:null, pad:null, result:null, preview:[], busy:false, job:null, selected:null, logs:[], box:null, fitBox:null, drag:null,aliases:null,analysis:null,revision:0,advice:null,adviceBusy:false,bundleUrl:null,reportUrl:null,pdfUrl:null,ai:null};
let analyzeTimer, runTimer, runStarted=null;
let focusBackground=[];
let workspaceView='canvas';
let workflowStep=1;
const workspaceViews=['canvas','diagnosis','details'];
function showStep(step, focus=true) {
  step=Number(step);
  if(![1,2,3,4].includes(step)) return;
  if(state.busy && step!==4) return;
  if(step>1 && !(state.bump&&state.pad) && !(step===4&&state.logs.length)) return;
  if($('canvasPanel').classList.contains('focused')) setCanvasFocus(false);
  const changed=workflowStep!==step;
  workflowStep=step;
  document.querySelectorAll('[data-step-panel]').forEach(el=>el.hidden=Number(el.dataset.stepPanel)!==step);
  updateWorkflow();
  if(changed && !state.busy) {
    const a=state.analysis,s=state.result?.stats;
    const hints={
      1:state.bump&&state.pad?'两份文件已载入，可更换文件，或点击“下一步”核对连接。':'请选择 Bump 和 Pad 两份表格，或载入示例。',
      2:a?`已匹配 ${a.net_count} 个网络${a.unmatched_endpoints?`，还有 ${a.unmatched_endpoints} 个端点未匹配，请检查名称对应`:'，请核对坐标列与网络名称'}。`:'正在核对表格，请检查网络名和 X / Y 坐标列。',
      3:'核对线宽、间距等参数后，点击“开始自动布线”。',
      4:s?`已布通 ${s.routed} / ${s.total} 条分支${s.failed?'，可点击“查看未布通线路”定位问题':'，可查看布线图、诊断或下载结果'}。`:state.logs.length?'可查看运行日志，或返回参数设置。':'当前显示端点预览，请在第 3 步设置规则并开始布线。'
    };
    message(hints[step],step===2&&a?.unmatched_endpoints||step===4&&s?.failed?'warning':'');
  }
  if(step===4) requestAnimationFrame(()=>{if(!state.box) fitView();else applyBox();});
  if(changed && focus) {
    window.scrollTo({top:0,behavior:'instant'});
    $({1:'importHeading',2:'reviewHeading',3:'rulesHeading',4:'resultHeading'}[step]).focus({preventScroll:true});
  }
}
function updateWorkflow() {
  const ready=!!(state.bump&&state.pad),a=state.analysis;
  const running=state.busy&&runStarted!==null;
  document.querySelectorAll('[data-step]').forEach(button=>{
    const step=Number(button.dataset.step);
    button.disabled=state.busy?step!==4:step>1&&!ready&&!(step===4&&(state.logs.length||state.advice));
    if(button.closest('.workflow-nav')) {
      button.classList.toggle('current',step===workflowStep);
      button.classList.toggle('completed',step===1&&ready||step===2&&!!a||step===3&&!!state.result);
      if(step===workflowStep) button.setAttribute('aria-current','step');else button.removeAttribute('aria-current');
    }
  });
  $('importStepStatus').textContent=ready?'两份表格已就绪':state.bump||state.pad?'还缺一份文件':'需要两份文件';
  $('checkStepStatus').textContent=a?`${a.net_count} 个网络 · ${a.unmatched_endpoints} 个端点未匹配`:ready?'等待检查结果':'确认名称与坐标';
  $('rulesStepStatus').textContent=`线宽 / 间距 ${$('width').value} / ${$('spacing').value} ${$('unit').value}`;
  $('resultStepStatus').textContent=state.result?`${state.result.stats.routed} / ${state.result.stats.total} 条布通`:running?'正在布线…':state.logs.length?'任务已停止 · 查看日志':'布线图与导出';
  $('uploadReadiness').textContent=ready?'✓ 两份表格已载入。点击底部“下一步：核对连接”。':state.bump?'Bump 已载入，请继续选择 Pad 文件。':state.pad?'Pad 已载入，请继续选择 Bump 文件。':'请先选择 Bump 和 Pad 文件。';
  $('uploadReadiness').classList.toggle('ready',ready);
  $('taskRecap').textContent=a?`${a.bump_count} 个 Bump · ${a.pad_count} 个 Pad\n${a.net_count} 个匹配网络 · ${a.branch_count} 条分支\n坐标单位：${$('unit').value}\n${a.unmatched_endpoints?`${a.unmatched_endpoints} 个端点未匹配，暂不布线`:'所有端点名称均已匹配'}`:ready?'两份表格已载入，连接关系检查中。':'请先上传 Bump 和 Pad 表格。';
  $('backStep').hidden=workflowStep===1||workflowStep===4||state.busy;
  $('nextStep').hidden=workflowStep>2||state.busy;
  $('nextStep').disabled=!ready||state.busy;
  $('nextStep').textContent=workflowStep===1?'下一步：核对连接 →':'下一步：设置布线规则 →';
  $('routeBtn').hidden=workflowStep!==3||state.busy;
  $('routeBtn').disabled=!ready||state.busy;
  $('resultBack').hidden=workflowStep!==4||state.busy;
  $('runningLogs').hidden=!running;
  $('cancelBtn').hidden=!running;
  $('failedShortcut').hidden=!state.result?.stats.failed;
  $('failedShortcut').textContent=`查看 ${state.result?.stats.failed || 0} 条未布通线路 →`;
}
function showWorkspace(name, focus=false) {
  if(name==='checks') {showStep(2);if(focus) $('checksPanel').focus({preventScroll:true});return;}
  if(!workspaceViews.includes(name)) return;
  if($('canvasPanel').classList.contains('focused')) setCanvasFocus(false);
  showStep(4,false);
  workspaceView=name;
  document.querySelectorAll('[data-workspace-view]').forEach(el=>el.hidden=el.dataset.workspaceView!==name);
  document.querySelectorAll('[data-workspace-tab]').forEach(el=>{
    const active=el.dataset.workspaceTab===name;
    el.classList.toggle('active',active);el.setAttribute('aria-selected',String(active));el.tabIndex=active?0:-1;
  });
  if(name==='canvas') requestAnimationFrame(()=>{if(!state.box) fitView();else applyBox();});
  if(name==='details' && !$('logsPane').hidden) $('logsPane').scrollTop=$('logsPane').scrollHeight;
  if(focus) $(name==='canvas'?'canvasPanel':name+'Panel').focus({preventScroll:true});
}
function updateNavigation() {
  const a=state.analysis;
  const pending=a?(a.alias_suggestions?.length || 0)+(a.unmatched_endpoints || 0)+(a.pending_thickening?.length || 0)+(a.warnings?.length || 0)+(a.agent?.can_route===false?1:0):0;
  $('checksBadge').textContent=a?(pending?'有待确认':'已检查'):state.bump&&state.pad?'检查中':'待导入';
  $('checksBadge').classList.toggle('attention',pending>0);
  const failed=state.result?.stats.failed || 0;
  $('diagnosisBadge').textContent=state.result?(failed?`${failed} 条未通`:'已完成'):state.busy?'运行中':state.logs.length?'查看日志':'待运行';
  $('diagnosisBadge').classList.toggle('attention',failed>0);
  $('detailsBadge').textContent=state.result?`${state.result.routes.length} 条`:state.logs.length?`${state.logs.length} 条日志`:'0';
  $('diagnosisEmpty').hidden=!$('agentOutcome').hidden || !$('resultAgentAdvice').hidden;
  const shortcut=$('taskShortcut');
  shortcut.dataset.openView=state.result?'diagnosis':state.logs.length||state.busy&&state.job?'details':'checks';
  shortcut.toggleAttribute('data-open-logs',shortcut.dataset.openView==='details');
  shortcut.textContent=state.result?(failed?'查看未布通原因 →':'查看诊断报告 →'):shortcut.dataset.openView==='details'?(state.busy?'查看实时日志 →':'查看运行日志 →'):'查看表格检查 →';
  shortcut.disabled=state.busy&&shortcut.dataset.openView==='checks';
  updateWorkflow();
}
const netColor = net => {
  if ($('colorMode').value==='uniform') return '#b4ef87';
  const hash=Array.from(String(net)).reduce((h,c)=>Math.imul(h^c.codePointAt(0),16777619)>>>0,2166136261);
  return `hsl(${hash%360}, ${62+(hash>>>9)%17}%, ${68+(hash>>>17)%10}%)`;
};
const num = v => Number.isFinite(Number(v)) ? Number(v) : 0;
const fmt = (v, digits=1) => Number(v).toLocaleString('en-US',{maximumFractionDigits:digits});
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const norm = s => String(s).toLowerCase().trim().replace(/\([^)]*\)|（[^）]*）/g,'').replace(/[\s_\-./]/g,'');

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  let data;
  try { data = await response.json(); } catch { throw new Error('本地服务响应异常，请检查启动窗口。'); }
  if (!response.ok) throw new Error(data.error || `请求失败 (${response.status})`);
  return data;
}

function message(text, type='') { $('message').textContent=text; $('message').className=`message ${type}`; }
function viewStatus(text,status='idle') {
  $('viewBadge').textContent=text;
  $('viewBadge').dataset.status=$('canvasFooter').dataset.status=status;
}
function renderDisplayOptions() {
  const uniform=$('colorMode').value==='uniform';
  $('routeLegend').classList.toggle('uniform',uniform);
  $('routeLegendText').textContent=uniform?'绿色实线 · 已布通':'彩色实线 · 已布通';
  $('colorHint').textContent=uniform?'所有已布通线路为绿色；点击可突出显示整个网络。':'同一网络同色；颜色接近时，点击查看网络。';
  $('failedLegend').hidden=!$('showFailed').checked;
  $('dieLegend').hidden=!dieBounds();
}
function download(name, text, type) {
  const url=URL.createObjectURL(new Blob([text],{type})), a=document.createElement('a');
  a.href=url; a.download=name; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
}

async function checkService() {
  $('serviceStatus').dataset.status='checking';
  $('serviceLabel').textContent='正在连接引擎';
  try {
    const data=await api('/api/health');
    state.ai=data.ai || {configured:false};
    if(state.ai.configured) {
      $('llmProvider').value=state.ai.provider === 'deepseek'?'deepseek':'openai-compatible';
      $('llmApiFormat').value=state.ai.api_format || 'chat_completions';
      $('llmReasoningEffort').value=state.ai.reasoning_effort || 'high';
      $('llmEndpoint').value=state.ai.endpoint || 'https://api.openai.com/v1';
      $('llmFullUrl').checked=state.ai.full_url === true;
      $('llmModel').value=state.ai.model || '';
      $('llmConfigStatus').textContent=`已配置 · ${state.ai.model || '模型已就绪'}`;
    }
    else $('llmConfigStatus').textContent='尚未配置模型';
    $('assistantMode').textContent=state.ai.configured && $('useAi').checked?'AI 模型 + 本地助手':'本地规则助手';
    $('aiDisclosure').textContent=state.ai.configured?'勾选后按功能发送摘要或少量表格样例；AI 只提供建议。':'配置模型后可使用 AI；布线与检查仍在本地完成。';
    const ready=data.diagnostic_logging && data.engine_available && data.upstream && data.agent_available;
    $('serviceStatus').dataset.status=ready?'ready':'error';
    $('serviceLabel').textContent=ready?'本地引擎就绪':'引擎未就绪';
    $('serviceStatus').title=ready?`OpenROAD ${data.upstream.slice(0,12)} · 服务 ${data.version} · 点击重新检查`:'请重新运行 start.cmd，并确认本地引擎文件存在';
    if (!state.job) $('logSaveStatus').textContent=ready?`OpenROAD ${data.upstream.slice(0,12)} · 服务 ${data.version} · 日志：${data.log_directory}`:'当前服务缺少新版智能体或本地引擎，请重新运行 start.cmd 后刷新。';
    return data;
  } catch(e) {
    $('serviceStatus').dataset.status='error';
    $('serviceLabel').textContent='服务未连接';
    $('serviceStatus').title='请运行 start.cmd 启动本地服务，再点击重试';
    throw e;
  }
}

function updateProgress(completed=0,total=0) {
  const percent=total?Math.max(0,Math.min(100,100*completed/total)):0;
  $('progressBar').style.width=`${percent}%`;
  document.querySelector('.progress').setAttribute('aria-valuenow',String(Math.round(percent)));
  $('progressText').textContent=total?`已布通 ${completed} / ${total} 条分支`:'正在准备布线…';
}

function setCanvasFocus(value) {
  const panel=$('canvasPanel');
  if (value===panel.classList.contains('focused')) return;
  panel.classList.toggle('focused',value);
  document.body.classList.toggle('canvas-focused',value);
  $('focusBtn').setAttribute('aria-pressed',String(value));
  $('focusBtn').innerHTML=value?'⛶ <span>退出放大</span>':'⛶ <span>放大画布</span>';
  if(value) {
    focusBackground=[document.querySelector('.topbar'),document.querySelector('.workflow-nav'),document.querySelector('.workflow-actions'),...document.querySelectorAll('.workspace > :not(#canvasPanel)')].map(el=>({el,inert:el.inert}));
    focusBackground.forEach(({el})=>el.inert=true);
    panel.setAttribute('role','dialog');panel.setAttribute('aria-modal','true');
  } else {
    focusBackground.forEach(({el,inert})=>el.inert=inert);focusBackground=[];
    panel.setAttribute('role','tabpanel');panel.removeAttribute('aria-modal');
  }
  $('focusBtn').focus({preventScroll:true});
}

function currentSheet(kind) {
  const data=state[kind];
  return data ? data.sheets[data.sheet] : null;
}
function headersFor(kind) {
  const data=state[kind], sheet=currentSheet(kind);
  if (!sheet) return [];
  const rows=sheet.rows, header=rows[data.header] || [];
  const cols=Math.min(100, Math.max(header.length,...rows.slice(data.header+1,data.header+10).map(r=>r.length),0));
  return Array.from({length:cols},(_,i)=>String(header[i] ?? '').trim() || `列 ${i+1}`);
}
function guessMapping(kind) {
  const headers=headersFor(kind);
  state[kind].mapping=Object.fromEntries(Object.entries(aliases).map(([k,names])=>[k,headers.findIndex(h=>names.includes(norm(h)))]).map(([k,v])=>[k,v<0?null:v]));
  const sheet=currentSheet(kind);
  if(state[kind].header===sheet.header && sheet.guesses) Object.assign(state[kind].mapping,sheet.guesses);
}
function renderMapping(kind) {
  const data=state[kind], area=$(kind+'Mapping');
  if (!data) {area.hidden=true;return;}
  const headers=headersFor(kind);
  area.hidden=false;
  const sheet=currentSheet(kind),meta=sheet.metadata || {}, column=k=>data.mapping[k]===null?'未识别':headers[data.mapping[k]];
  area.innerHTML=`<div class="map-heading"><span>已自动识别 · ${esc(currentSheet(kind).name)}</span><button type="button" data-preview="${kind}">预览数据 ↗</button></div>
    <div class="import-summary">编号 ← <strong>${esc(column('id'))}</strong><br>网络 ← <strong>${esc(column('net'))}</strong><br>坐标 ← ${esc(column('x'))} / ${esc(column('y'))}<br>端点形状：圆形${meta.size?`<br>表旁尺寸：<strong>${meta.size.map(v=>fmt(v)).join(' × ')} ${esc(meta.unit || '')}</strong><br>默认圆直径：<strong>Ø ${fmt(Math.max(...meta.size))} ${esc(meta.unit || '')}</strong>`:''}${meta.die_width&&meta.die_height?`<br>Die：${fmt(meta.die_width)} × ${fmt(meta.die_height)} ${esc(meta.unit || '')}`:''}${meta.origin==='die_center'?'<br>原点：Die 框中心':''}</div>
    <details><summary>高级：列对应 / 表头设置</summary><div class="advanced-grid">
    <label>工作表<select data-sheet="${kind}">${data.sheets.map((s,i)=>`<option value="${i}" ${i===data.sheet?'selected':''}>${esc(s.name)}</option>`).join('')}</select></label>
    <label>表头行（从 1 起）<input type="number" min="1" max="${Math.max(1,currentSheet(kind).rows.length)}" value="${data.header+1}" data-header="${kind}"></label>
    ${Object.entries(fields).map(([field,label])=>`<label>${label}<select data-map="${kind}" data-field="${field}"><option value="">${field==='width'||field==='height'||field==='diameter'?'使用默认 / 其他尺寸':'未选择'}</option>${headers.map((h,i)=>`<option value="${i}" ${data.mapping[field]===i?'selected':''}>${i+1}. ${esc(h)}</option>`).join('')}</select></label>`).join('')}
    </div></details><div class="map-note">${sheet.cleanup?`已清理 ${sheet.cleanup.trimmed_cells} 个单元格首尾空白；保留所有行。<br>`:''}${sheet.ambiguous_headers?.length?`<span class="pending">存在重复表头：${sheet.ambiguous_headers.map(esc).join('、')}，请核对列对应。</span><br>`:''}${data.warnings?.length?esc(data.warnings.join(' ')):'序号用于标识端点，网络名称用于决定连接。尺寸是端点大小，不是 RDL 线宽。'}</div>`;
  $(kind+'FileInfo').textContent=data.name;
  $(kind+'FileInfo').title=data.name;
  document.querySelector(`[data-kind="${kind}"]`).classList.add('loaded');
  document.querySelector(`[data-upload="${kind}"]`).textContent=`更换 ${kind==='bump'?'Bump':'Pad'} 文件`;
}
function loadTable(kind, data) {
  if (!data.sheets?.length) throw new Error('文件中没有可用的工作表。');
  const sheet=Number.isInteger(data.recommended_sheet)?data.recommended_sheet:0;
  state[kind]={...data,sheet,header:data.sheets[sheet].header || 0,mapping:{}};
  $('rulesConfirmed').checked=false;
  state.aliases=null;
  guessMapping(kind); applyMetadata(kind);renderMapping(kind);
}
function applyMetadata(kind) {
  const meta=currentSheet(kind)?.metadata || {};
  if (meta.size) $(kind+'_size').value=Math.max(...meta.size);
  if (meta.unit) $('unit').value=meta.unit;
}
function getTable(kind, requireCoordinates=true) {
  const data=state[kind], sheet=currentSheet(kind);
  if (!data || !sheet) throw new Error('请先上传 Bump 和 Pad 两份文件。');
  if (requireCoordinates && (data.mapping.x===null || data.mapping.y===null)) throw new Error(`请为 ${kind} 选择 X 和 Y 坐标列。`);
  return {headers:headersFor(kind),rows:sheet.rows.slice(data.header+1),mapping:{...data.mapping},metadata:sheet.metadata || {}};
}
function rules() {
  const result={};
  for (const key of ['width','spacing','pitch','margin','bump_size','pad_size','bend_penalty']) {
    const input=$(key);
    if (!input.value || !input.checkValidity()) throw new Error(`请检查参数：${input.parentElement.firstChild.textContent.trim()}。`);
    result[key]=Number(input.value);
  }
  result.diagonal=$('diagonal').value==='true';result.unit=$('unit').value;
  result.profile_name=$('profileName').value.trim();
  const thick=$('thick_width');
  if (thick.value && !thick.checkValidity()) throw new Error('请检查加粗网络线宽。');
  result.thick_width=thick.value?Number(thick.value):null;
  for(const kind of ['bump','pad']) {
    const size=currentSheet(kind)?.metadata?.size;
    if(size && result[kind+'_size']===size[0]) result[kind+'_height']=size[1];
  }
  return result;
}
function agentOptions() {return {enabled:$('agentEnabled').checked,max_passes:Number($('maxPasses').value),use_ai:$('useAi').checked,rules_confirmed:$('rulesConfirmed').checked,profile_name:$('profileName').value.trim()};}
function inputPayload() {return {bump:getTable('bump'),pad:getTable('pad'),rules:rules(),pairing:$('pairing').value,aliases:state.aliases,agent:agentOptions()};}
function agentStage(stage, pass=0) {
  const steps={import:0,checking:1,queued:2,routing:2,diagnosing:3,advising:3,exporting:4,done:5,error:-1};
  const titles={import:'等待导入两份表格',checking:'检查表格与工艺规则',queued:'任务已排队',routing:`正在进行第 ${pass || 1} 次布线`,diagnosing:'正在诊断布线结果',advising:'正在请求 AI 解释',exporting:'正在保存完整结果',done:'任务完成 · 结果已复核',error:'任务已停止 · 查看日志'};
  $('agentTitle').textContent=titles[stage] || stage;
  [...$('agentSteps').children].forEach((el,i)=>{el.classList.toggle('complete',i<steps[stage]);el.classList.toggle('active',i===steps[stage]);});
}
function renderAgentPlan(plan) {
  if(!plan) return;
  const open=$('agentFunctions')?.open;
  $('agentPlan').innerHTML=`<div class="category-chips">${plan.categories.map(c=>`<span>${esc(c.label)} <b>${c.count}</b></span>`).join('')}</div>
    <div class="agent-findings">${plan.findings.map(f=>`<p class="${esc(f.level)}"><span>${f.level==='error'?'需处理':f.level==='warning'?'待确认':'提示'}</span>${esc(f.text)} <small>${esc(f.action)}</small></p>`).join('')}</div>
    <details id="agentFunctions" ${open?'open':''}><summary>查看各网络的功能说明 · 按名称推测</summary><div class="function-list">${plan.functions.map(f=>`<p><strong>${esc(f.net)}</strong><span>${esc(f.label)}</span><small>${esc(f.explanation)}</small></p>`).join('')}</div></details>`;
  if(!state.busy) $('agentTitle').textContent=plan.can_route?(plan.rules_confirmed?'检查完成 · 工艺规则已确认':'检查完成 · 当前为预览规则'):'单位检查未通过 · 请先处理';
}
function renderHistory(history, selected) {
  const node=$('agentOutcome');
  const markup=history?.length?`<div class="attempt-list">${history.map(h=>`<div class="${h.selected || h.pass===selected?'chosen':''}"><strong>第 ${h.pass} 次${h.selected || h.pass===selected?' · 已采用':''}</strong><span>${h.strategy==='local_reroute'?'局部重布':'完整布线'} · 网格 ${fmt(h.pitch,3)} · 转弯惩罚 ${fmt(h.bend_penalty,2)}</span><span>${h.stats?`${h.stats.routed}/${h.stats.total} 条 · ${h.stats.net_routed}/${h.stats.net_total} 网络 · DRC ${h.drc?.errors ?? '—'} 错误`:esc(h.error || '处理中')}</span>${h.strategy==='local_reroute'?`<span>重布 ${h.reroute_nets?.length ?? 0} 个网络 · 冻结 ${h.frozen_routes ?? 0} 条线路</span>`:''}</div>`).join('')}</div>`:'';
  node.hidden=!markup;if(node.innerHTML!==markup) node.innerHTML=markup;
  updateNavigation();
}
function renderAgentResult(result) {
  const info=result.agent || {};
  renderAgentPlan(info.plan);agentStage('done');
  renderHistory(info.history,info.selected_pass);
  const diagnosis=info.diagnosis;
  if(diagnosis) {
    $('agentOutcome').hidden=false;
    const block=document.createElement('div');block.className='diagnosis';
    block.innerHTML=`<p>${esc(diagnosis.summary)}</p>${diagnosis.items.length?`<details open><summary>未布通原因与下一步</summary>${diagnosis.items.map(d=>`<p><strong>${esc(d.net)} · ${esc(d.title)}</strong><br>${esc(d.bump)} → ${esc(d.pad)}：${esc(d.evidence)}<br><small>${esc(d.action)}</small></p>`).join('')}</details>`:''}`;
    $('agentOutcome').append(block);
  }
  if(info.advice) renderAdvice(info.advice,'resultAgentAdvice');
  const seconds=info.seconds ?? result.stats.seconds;
  $('agentTitle').textContent=`${info.history?.length || 1} 次布线完成 · 累计 ${fmt(seconds,1)} 秒${info.rules_confirmed?'':' · 预览规则'}`;
}
function renderAdvice(advice, targetId='agentAdvice') {
  state.advice={...advice,revision:state.revision};
  const node=$(targetId);node.hidden=false;node.replaceChildren();
  const title=document.createElement('strong');title.textContent=advice.mode==='model'?`AI 解释 · ${advice.model}`:'本地助手';node.append(title);
  const text=document.createElement('p');text.textContent=advice.text;node.append(text);
  const accepted=new Set(advice.accepted_suggestions || []);
  for(const [index,s] of (advice.mapping_suggestions || []).entries()) {
    const row=document.createElement('div');row.className='advice-mapping';
    row.innerHTML=`<span>${esc(s.kind)} · ${esc(fields[s.field])} ← 第 ${s.column+1} 列「${esc(headersFor(s.kind)[s.column])}」<small>${esc(s.reason)}</small></span><button data-apply-advice="${index}" class="${accepted.has(index)?'adopted':''}" aria-pressed="${accepted.has(index)}" ${state.busy?'disabled':''}>${accepted.has(index)?'已采用':'采用建议'}</button>`;
    node.append(row);
  }
  updateNavigation();
}
async function requestAdvice() {
  if(state.busy || state.adviceBusy) return;
  if(!$('useAi').checked) {message('先勾选允许使用 AI；本地网络功能和工艺检查已自动显示。');return;}
  if(!state.ai?.configured) {message('尚未配置模型，请先到第 2 步打开模型设置。');return;}
  const revision=state.revision;
  try {
    // Advice can help review imported table columns and data before routing.
    const payload={bump:getTable('bump',false),pad:getTable('pad',false),rules:rules(),pairing:$('pairing').value,aliases:state.aliases,agent:agentOptions()};
    for(const kind of ['bump','pad']) payload[kind].rows=payload[kind].rows.slice(0,3);
    state.adviceBusy=true;$('adviceBtn').disabled=true;$('adviceBtn').textContent='正在检查表格…';
    const advice=await api('/api/agent/advice',payload);
    if(revision===state.revision && !state.busy) {renderAdvice(advice);updateNavigation();message('表格检查建议已生成；列对应请逐项核对后再采纳。','success');}
  } catch(e) {if(revision===state.revision && !state.busy) message(e.message,'error');}
  finally {state.adviceBusy=false;$('adviceBtn').disabled=state.busy;$('adviceBtn').textContent='AI 检查表格与列对应';}
}
async function requestRuleAdvice() {
  if(state.busy || state.adviceBusy) return;
  if(!$('useAi').checked) {message('请先到第 2 步勾选“允许本次任务使用 AI”。');return;}
  if(!state.ai?.configured) {message('尚未配置模型，请先到第 2 步打开模型设置。');return;}
  const revision=state.revision;
  try {
    const payload=inputPayload();
    $('ruleAdviceStatus').hidden=true;
    state.adviceBusy=true;$('ruleAdviceBtn').disabled=true;$('ruleAdviceBtn').textContent='正在生成规则建议…';
    const advice=await api('/api/agent/rule-suggestions',payload);
    if(advice.mode!=='model') throw new Error(advice.text || 'AI 未能生成有效建议，请检查模型设置。');
    if(revision!==state.revision || state.busy) return;
    const allowed=['pitch','margin','bend_penalty','diagonal'];
    const suggestions=advice.rule_suggestions || {};
    for(const key of Object.keys(suggestions)) if(!allowed.includes(key)) throw new Error('模型返回了不支持的规则字段，未应用任何建议。');
    for(const [key,value] of Object.entries(suggestions)) {
      if(key==='diagonal') {if(typeof value!=='boolean') throw new Error('模型返回的方向建议无效，未应用任何建议。');}
      else if(typeof value!=='number' || !Number.isFinite(value) || value<0 || ((key==='pitch'||key==='margin')&&value===0)) throw new Error('模型返回了无效数值，未应用任何建议。');
      if(key!=='diagonal') {const min=Number($(key).min);if(Number.isFinite(min) && value<min) throw new Error('建议值超出页面允许范围，未应用任何建议。');}
    }
    for(const [key,value] of Object.entries(suggestions)) $(key).value=key==='diagonal'?String(value):String(value);
    $('rulesConfirmed').checked=false;
    invalidate();
    const node=$('ruleAdviceStatus');node.replaceChildren();node.hidden=false;
    const title=document.createElement('strong');title.textContent=`AI 规则建议 · ${advice.model}`;node.append(title);
    const text=document.createElement('p');text.textContent=advice.text;node.append(text);
    const names={pitch:'网格步长',margin:'边界余量',bend_penalty:'转弯惩罚',diagonal:'允许 45° 斜线'};
    const list=document.createElement('p');list.textContent=Object.entries(suggestions).map(([key,value])=>`${names[key]}：${value}`).join('；') || '模型没有给出可应用的参数，本页参数保持不变。';node.append(list);
    message('规则建议已填入参数框。请按工艺文件核对线宽、间距及尺寸，再决定是否确认并布线。','success');
  } catch(e) {if(revision===state.revision && !state.busy) message(e.message,'error');}
  finally {state.adviceBusy=false;$('ruleAdviceBtn').disabled=state.busy;$('ruleAdviceBtn').textContent='AI 生成规则建议 ✨';}
}
const profileKeys=['width','spacing','thick_width','pitch','margin','bump_size','pad_size','bend_penalty','unit','diagonal'];
function profiles() {
  try {const data=JSON.parse(localStorage.getItem('rdl.ruleProfiles.v1') || '[]');return Array.isArray(data)?data.filter(p=>p && typeof p.name==='string' && p.values && typeof p.values==='object').slice(0,50):[];}catch{return [];}
}
function renderProfiles(selected='') {
  $('ruleProfile').innerHTML='<option value="">选择本机模板</option>'+profiles().map(p=>`<option value="${esc(p.name)}" ${p.name===selected?'selected':''}>${esc(p.name)}</option>`).join('');
}
function saveProfile() {
  if(state.busy) return;
  try {
    rules();const name=$('profileName').value.trim();if(!name) throw new Error('请先填写模板名称。');
    const data=profiles().filter(p=>p.name!==name);
    if(data.length>=50) throw new Error('最多保存 50 个模板，请先删除不使用的模板。');
    data.push({name,values:Object.fromEntries(profileKeys.map(k=>[k,$(k).value]))});
    localStorage.setItem('rdl.ruleProfiles.v1',JSON.stringify(data));renderProfiles(name);
    message('规则模板已保存到当前浏览器。用于新项目时仍需重新确认工艺。');
  }catch(e){message(e.message,'error');}
}
function loadProfile() {
  if(state.busy) return;
  const profile=profiles().find(p=>p.name===$('ruleProfile').value);
  if(!profile) {message('请先选择规则模板。');return;}
  for(const k of profileKeys) if(profile.values[k]!==undefined) $(k).value=String(profile.values[k]);
  $('profileName').value=profile.name;$('rulesConfirmed').checked=false;
  invalidate();message('已载入规则模板，请核对本项目工艺后勾选确认。');
}
function renderAnalysis(a) {
  state.analysis=a;$('preflightSection').hidden=false;
  if ($('pairing').value==='net') state.aliases=a.accepted_aliases;
  const confirmations=[...a.accepted_aliases,...a.alias_suggestions],checked=(b,p)=>(state.aliases || []).some(x=>x.bump===b&&x.pad===p);
  const intent=a.design_intent;
  const roleNames={power:'Power',ground:'GND',signal:'Signal',clock:'时钟候选',reset:'复位候选',spi:'SPI 候选',receive:'接收候选',test:'测试候选',program:'OTP / 编程候选',other:'待识别'};
  const counts=o=>Object.entries(o||{}).map(([k,v])=>`${roleNames[k]||k} ${v}`).join(' · ') || '未识别';
  $('preflight').innerHTML=`<p class="network-counts">${a.bump_count} 个 Bump · ${a.pad_count} 个 Pad<br>${a.net_count} 个已匹配网络 · ${a.branch_count} 条树分支</p>
    ${confirmations.length?`<details ${a.alias_suggestions.length?'open':''}><summary>名称对应：已采用 ${a.accepted_aliases.length} 组${a.alias_suggestions.length?` · ${a.alias_suggestions.length} 组待确认`:''}</summary><p>已勾选项参与连接。项目中你已确认的 13 组关系在导入时自动采用，可取消勾选；其他候选仍需确认。</p>${confirmations.map(x=>`<label class="alias-row"><input type="checkbox" data-alias-bump="${esc(x.bump)}" data-alias-pad="${esc(x.pad)}" ${checked(x.bump,x.pad)?'checked':''}>${esc(x.bump)} ↔ ${esc(x.pad)}</label>`).join('')}</details>`:''}
    ${a.unmatched.length?`<details open><summary class="pending">${a.unmatched_endpoints} 个端点名称未匹配，暂不布线</summary>${a.unmatched.map(x=>`<p>${esc(x.kind)} · ${esc(x.net)} × ${x.count}</p>`).join('')}</details>`:'<p>所有端点名称均已匹配。</p>'}
    ${intent?`<details open><summary>自动识别的设计意图与数据风险</summary>
      <p><strong>表格显式 Type：</strong>${esc(counts(intent.declared_type_counts))}<br><strong>网名推测：</strong>${esc(counts(intent.name_inference_counts))}</p>
      ${intent.type_conflicts.length?`<p class="pending"><strong>类型冲突：</strong>${intent.type_conflicts.map(x=>esc(x.message)).join('；')}</p>`:'<p>未发现同一网络的 Pad Type 冲突。</p>'}
      ${intent.critical_candidates.length?`<p><strong>需重点复核的候选网络：</strong>${intent.critical_candidates.slice(0,16).map(x=>esc(x.net)).join('、')}${intent.critical_candidates.length>16?' 等':''}</p>`:''}
      ${intent.recommendations.map(x=>`<p class="${x.priority==='high'?'pending':''}"><strong>${x.priority==='high'?'优先处理':'规则建议'}：</strong>${esc(x.text)}<br><small>依据：${esc(x.basis)}</small></p>`).join('')}
      <p><small>${esc(intent.disclaimer)}</small></p></details>`:''}
    ${a.thickened_nets.length?`<details><summary class="pending">${a.thickened_nets.length} 个网络要求加粗${a.pending_thickening.length?' · 线宽待设置':''}</summary><p>${a.thickened_nets.map(esc).join('、')}</p><p>${a.pending_thickening.length?'当前仅用基础线宽预览。':'采用指定固定加粗线宽。'}尚未实现自动加粗到 space 极限。</p></details>`:''}
    ${a.warnings.map(w=>`<p class="pending">${esc(w)}</p>`).join('')}`;
  $('preflight').querySelectorAll('input').forEach(el=>el.disabled=state.busy);
  renderAgentPlan(a.agent);
  $('networkSummary').textContent=`${a.net_count} 个匹配网络，${a.branch_count} 条树分支；${a.unmatched_endpoints} 个端点未匹配${a.pending_thickening.length?`；${a.pending_thickening.length} 个网络的加粗线宽待设置`:''}。`;
  updateNavigation();
}
async function analyze() {
  if (!state.bump || !state.pad || state.busy) return;
  const revision=state.revision;
  try {const a=await api('/api/analyze',inputPayload());if(revision===state.revision) {renderAnalysis(a);state.preview=a.terminals;renderDrawing(true);}}
  catch(e) {if(revision===state.revision) {$('preflightSection').hidden=false;$('preflight').textContent=e.message;$('checksBadge').textContent='检查失败';$('checksBadge').classList.add('attention');}}
}
function previewTerminals() {
  const terminals=[];
  for (const kind of ['bump','pad']) {
    const data=state[kind], sheet=currentSheet(kind);
    if (!data || !sheet || data.mapping.x===null || data.mapping.y===null) continue;
    const get=(r,k)=>data.mapping[k]===null?'':r[data.mapping[k]] ?? '';
    sheet.rows.slice(data.header+1).forEach((r,i)=>{
      const xv=get(r,'x'), yv=get(r,'y');
      if (String(xv).trim()==='' || String(yv).trim()==='') return;
      const x=Number(xv),y=Number(yv),fallback=Number($(kind+'_size').value);
      const size=sheet.metadata?.size,fallbackH=size&&size[0]===fallback?size[1]:fallback;
      const width=Number(get(r,'width')||get(r,'diameter')||fallback),height=Number(get(r,'height')||get(r,'diameter')||fallbackH);
      const diameter=String(get(r,'diameter')).trim()?Number(get(r,'diameter')):Math.max(width,height);
      if ([x,y,diameter].every(Number.isFinite) && Math.max(Math.abs(x),Math.abs(y),diameter)<=1e7 && diameter>0)
        terminals.push({kind,id:String(get(r,'id')||`${kind}${i+1}`),net:String(get(r,'net')),x,y,width:diameter,height:diameter,diameter,shape:'circle'});
    });
  }
  return terminals.slice(0,1000);
}
function invalidate() {
  if (state.busy) return;
  state.result=null;state.selected=null;state.logs=[];
  state.bundleUrl=null;state.reportUrl=null;state.pdfUrl=null;state.advice=null;state.job=null;
  $('exportBundle').disabled=true;$('openProfessionalReport').disabled=true;$('downloadReportHtml').disabled=true;$('downloadProfessionalPdf').disabled=true;$('agentOutcome').hidden=true;$('agentAdvice').hidden=true;$('ruleAdviceStatus').hidden=true;$('resultAgentAdvice').hidden=true;
  $('artifactStatus').textContent='完成后自动保存报告、SVG、路径 CSV、JSON 和日志。';
  $('agentPlan').innerHTML='<p class="field-note">请导入两份表格并检查规则。</p>';
  agentStage(state.bump&&state.pad?'checking':'import');
  $('runMeta').hidden=true;
  state.analysis=null;state.revision++;clearTimeout(analyzeTimer);
  $('preflightSection').hidden=!(state.bump&&state.pad);
  if(state.bump&&state.pad) {$('preflight').textContent='正在检查表格…';analyzeTimer=setTimeout(analyze,250);}
  $('networkSummary').textContent='导入后自动检查同名网络、待确认名称及加粗要求。';
  state.preview=previewTerminals();
  viewStatus(state.preview.length?'端点预览 · 未布线':'等待输入');
  $('metricTotal').textContent='—';$('metricRouted').textContent='—';$('metricFailed').textContent='—';$('metricFailed').style.color='';$('metricLength').textContent='—';$('metricRate').textContent='ROUTED';
  $('unitLabel').textContent='单位 '+$('unit').value;$('lengthUnit').textContent=$('unit').value;
  $('sizeExplanation').textContent=`当前默认圆直径：Bump Ø${fmt($('bump_size').value,3)} ${$('unit').value}、Pad Ø${fmt($('pad_size').value,3)} ${$('unit').value}；表内直径或尺寸列优先。加粗值用于表中标“是”的整个网络，按固定线宽执行，尚不支持自动加粗到 space 极限。Die 外形仅作参考，当前允许布线超出 Die。`;
  $('canvasStatus').textContent=state.preview.length?'端点预览 · 修改后需重新生成布线':'就绪 · 滚轮缩放，拖拽平移';
  $('elapsed').textContent='本地布线引擎';$('gridInfo').textContent='单层 · 2D';
  ['exportSvg','exportJson','exportCsv'].forEach(id=>$(id).disabled=true);
  renderRows();renderDrawing(true);renderLogs();renderSelection();updateNavigation();
}
function setBusy(value) {
  state.busy=value;
  document.querySelectorAll('#importStep input,#importStep button,#reviewStep input,#reviewStep select,#reviewStep button,#rulesStep input,#rulesStep select,#rulesStep button').forEach(el=>el.disabled=value);
  $('adviceBtn').disabled=value || state.adviceBusy;
  $('ruleAdviceBtn').disabled=value || state.adviceBusy;
  $('agentAdvice').querySelectorAll('button').forEach(el=>el.disabled=value);
  $('cancelBtn').disabled=false;$('cancelBtn').hidden=!value;
  $('emptyDemo').disabled=value;
  $('routeBtn').innerHTML=value?'<span>正在处理…</span><span>◌</span>':`<span>${$('agentEnabled').checked?'开始自动布线':'开始布线'}</span><span>→</span>`;
  document.querySelector('.progress').hidden=!value || runStarted===null;
  updateNavigation();
}

async function importFile(kind, file) {
  if (!file || state.busy) return;
  if (file.size>8*1024*1024) {message('单个文件不能超过 8 MB。','error');return;}
  setBusy(true);$('cancelBtn').hidden=true;message(`正在读取 ${file.name}…`);
  try {
    const data=new Uint8Array(await file.arrayBuffer());
    let binary='';for (let i=0;i<data.length;i+=32768) binary+=String.fromCharCode(...data.subarray(i,i+32768));
    loadTable(kind,await api('/api/import',{name:file.name,data:btoa(binary)}));
    setBusy(false);invalidate();message(state.bump&&state.pad?'两份表格已就绪，点击“下一步”核对连接。':`已读取 ${file.name}，请继续上传另一份表格。`);
  } catch(e) {message(e.message,'error');}
  finally {setBusy(false);}
}
async function loadDemo() {
  if (state.busy) return;
  try {
    const data=await api('/api/demo');
    loadTable('bump',data.bump);loadTable('pad',data.pad);
    const defaults={width:4,spacing:4,pitch:10,margin:100,bump_size:20,pad_size:30,bend_penalty:15,unit:'µm',diagonal:'true',pairing:'net',thick_width:''};
    Object.entries(defaults).forEach(([k,v])=>$(k).value=v);
    $('rulesConfirmed').checked=false;invalidate();showStep(2);message('已载入 20 对连接示例，请核对连接，再进入参数设置。');
  } catch(e) {message(e.message,'error');}
}
async function run() {
  if (state.busy) return;
  if(!state.bump||!state.pad) {showStep(1);message('请先上传 Bump 和 Pad 两份表格。','error');return;}
  for(const kind of ['bump','pad']) {
    if(state[kind].mapping.x===null||state[kind].mapping.y===null) {
      showStep(2);$(kind+'Mapping').querySelector('details').open=true;
      message(`未识别 ${kind==='bump'?'Bump':'Pad'} 的坐标列，请选择 X 和 Y 对应列。`,'error');return;
    }
  }
  const invalid=[...$('rulesStep').querySelectorAll('input[type=number]')].find(el=>!el.checkValidity()||el.id!=='thick_width'&&!el.value);
  if(invalid) {showStep(3);const details=invalid.closest('details');if(details) details.open=true;invalid.focus();invalid.reportValidity();message('请检查标出的布线参数。','error');return;}
  try {
    const payload=inputPayload();
    invalidate();showWorkspace('canvas');runStarted=performance.now();setBusy(true);
    $('runMeta').hidden=false;updateProgress();$('runTime').textContent='0 s';
    runTimer=setInterval(()=>$('runTime').textContent=`${Math.floor((performance.now()-runStarted)/1000)} s`,1000);
    viewStatus('正在布线','running');
    state.logs=['提交布线任务…'];renderLogs();message('正在创建网格并搜索路径…');
    const health=await checkService();
    if (!health.diagnostic_logging || !health.engine_available || !health.upstream || !health.agent_available) throw new Error('当前服务未启用新版智能体或 OpenROAD 本地引擎。请关闭旧服务窗口，重新运行 start.cmd，再刷新网页；确认 native/bin/rdl_router.exe 存在。');
    renderAnalysis(await api('/api/analyze',payload));
    const job=await api('/api/route',payload);state.job=job.id;
    $('logSaveStatus').textContent=`日志保存位置：${job.log_path || job.log_file}`;
    $('logSaveStatus').style.color='';
    let failures=0;
    for (;;) {
      let data;
      try {data=await api('/api/jobs/'+job.id);failures=0;}
      catch(e) {if (++failures>=4) throw e;await new Promise(r=>setTimeout(r,500));continue;}
      state.logs=data.logs || [];renderLogs();
      $('logSaveStatus').textContent=data.log_error || `日志已自动保存：${data.log_path || data.log_file}`;
      $('logSaveStatus').style.color=data.log_error?'var(--red)':'';
      updateProgress(data.completed,data.total);
      agentStage(data.agent_stage || 'routing',data.agent_pass);renderHistory(data.agent_history);
      $('canvasStatus').textContent=`正在布线 ${data.current || ''} · ${data.completed}/${data.total} 条已布通`;
      message(`正在处理 ${data.current || '网格'} · 已布通 ${data.completed}/${data.total} · 尝试 ${data.attempts} 次`);
      if (data.status==='done') {
        showResult(data.result);state.bundleUrl=data.bundle_url || null;$('exportBundle').disabled=!state.bundleUrl;
        state.reportUrl=data.professional_report_url || `/api/jobs/${job.id}/professional_report.html`;
        state.pdfUrl=data.professional_report_pdf_url || `/api/jobs/${job.id}/professional_report.pdf`;
        const reportInfo=data.result?.professional_report || data.professional_report || {};
        $('openProfessionalReport').disabled=!reportInfo.html;
        $('downloadReportHtml').disabled=!reportInfo.html;
        $('downloadProfessionalPdf').disabled=!reportInfo.pdf;
        $('artifactStatus').textContent=data.artifact_error || (reportInfo.status==='ready'
          ? `专业评审报告（HTML + PDF）和布线结果已保存：${data.artifact_directory}。完整结果包：${state.bundleUrl}`
          : `布线结果已保存：${data.artifact_directory}。专业报告状态：${reportInfo.error || 'HTML 已生成，PDF 未生成'}；可先查看 HTML。`);
        showReportStatus(data,reportInfo);
        if(reportInfo.status==='pending_pdf') watchProfessionalReport(job.id);
        break;
      }
      if (data.status==='error' || data.status==='cancelled') throw new Error(data.error || '任务已结束。');
      await new Promise(r=>setTimeout(r,350));
    }
  } catch(e) {message(e.message,'error');agentStage('error');$('canvasStatus').textContent=e.message;viewStatus(runStarted!==null?'布线未完成':'请检查输入','error');if(runStarted!==null) {state.logs.push(`任务停止：${e.message}`);renderLogs();$('progressText').textContent='任务已停止 · 详见运行日志';showWorkspace('details');showTab('logs');}}
  finally {clearInterval(runTimer);if(runStarted!==null) $('runTime').textContent=`${fmt((performance.now()-runStarted)/1000)} s`;runStarted=null;state.job=null;setBusy(false);}
}
function showReportStatus(data,reportInfo) {
  const status=reportInfo.status;
  const label=status==='ready'?'HTML + PDF 已就绪':status==='pending_pdf'?'HTML 已就绪，PDF 正在后台生成':status==='html_only'?'HTML 已就绪，PDF 生成失败':'专业报告生成状态：'+(status||'不可用');
  $('openProfessionalReport').disabled=!reportInfo.html;
  $('downloadReportHtml').disabled=!reportInfo.html;
  $('downloadProfessionalPdf').disabled=!reportInfo.pdf;
  $('exportBundle').disabled=!state.bundleUrl || status==='pending_pdf';
  $('artifactStatus').textContent=data.artifact_error || `${label}${reportInfo.error?`：${reportInfo.error}`:''}。结果位置：${data.artifact_directory || ''}。结果包：${state.bundleUrl || '暂不可用'}`;
  $('artifactStatus').classList.toggle('pending',!!data.artifact_error || status!=='ready');
}
async function watchProfessionalReport(jobId) {
  for(let i=0;i<120;i++) {
    await new Promise(r=>setTimeout(r,1000));
    if(state.reportUrl!==`/api/jobs/${jobId}/professional_report.html`) return;
    try {
      const data=await api('/api/jobs/'+jobId);
      const reportInfo=data.result?.professional_report || data.professional_report || {};
      showReportStatus(data,reportInfo);
      if(reportInfo.status!=='pending_pdf') return;
    } catch(_e) {}
  }
}
function showResult(result) {
  state.result=result;state.selected=null;state.logs=result.logs || [];
  const s=result.stats;
  renderAnalysis({...result.analysis,terminals:result.terminals,rules:result.rules,agent:result.agent?.plan});
  renderAgentResult(result);
  $('networkSummary').textContent=`完整布通 ${s.net_routed}/${s.net_total} 个匹配网络；分支 ${s.routed}/${s.total}；另有 ${s.unmatched_endpoints} 个端点未匹配${result.analysis.pending_thickening.length?'；加粗要求尚未设置完成':''}。${result.rules.die?'Die 框仅为参考，当前允许布线超出 Die。':''}`;
  $('metricTotal').textContent=s.total;$('metricRouted').textContent=s.routed;$('metricFailed').textContent=s.failed;
  $('metricFailed').style.color=s.failed?'var(--red)':'';
  $('metricRate').textContent=`${fmt(s.total?s.routed/s.total*100:0)}% ROUTED`;
  $('metricLength').textContent=fmt(s.total_length);$('lengthUnit').textContent=result.rules.unit;
  const pending=s.unmatched_endpoints || result.analysis.pending_thickening.length || !result.agent?.rules_confirmed;
  const drcErrors=result.drc?.summary?.errors || 0;
  viewStatus(drcErrors?'DRC 未通过':!s.total?'无可布线分支':s.failed?'存在未布通分支':pending?'已连通 · 要求待确认':'匹配网络已布通',drcErrors||s.failed?'error':pending||!s.total?'warning':'success');
  $('gridInfo').textContent=`${result.rules.grid.join(' × ')} · ${result.rules.diagonal?'45° / 90°':'90°'}`;
  $('elapsed').textContent=`${fmt(s.seconds,2)} s · ${fmt(s.bends,0)} 次转弯`;
  $('canvasStatus').textContent=`${s.routed}/${s.total} 条分支已布通 · 独立 DRC ${drcErrors?'未通过':'无错误'}${pending?' · 仍有待确认项':''}${s.timed_out?' · 已达搜索时限':''}`;
  message(`匹配网络中已布通 ${s.routed}/${s.total} 条分支，完整网络 ${s.net_routed}/${s.net_total}。${!result.agent?.rules_confirmed?'工艺未确认，当前为预览。':''}${s.unmatched_endpoints?'仍有未匹配端点。':''}${result.analysis.pending_thickening.length?'加粗要求待设置。':''}${s.timed_out?'达到时间上限，保留部分结果。':''}`,s.failed?'error':pending||!s.total?'warning':'success');
  ['exportSvg','exportJson','exportCsv'].forEach(id=>$(id).disabled=false);
  updateProgress(s.routed,s.total);
  renderRows();renderDrawing(true);renderLogs();renderSelection();
}

function renderLogs() {
  const pane=$('logsPane'),follow=pane.scrollHeight-pane.scrollTop-pane.clientHeight<45;
  const content=state.logs.length?state.logs.map((s,i)=>`${String(i+1).padStart(2,'0')}  ${s}`).join('\n'):'等待开始布线…';
  if(pane.textContent!==content) pane.textContent=content;
  if(follow) pane.scrollTop=pane.scrollHeight;
  $('logCount').textContent=state.logs.length;
  $('downloadLogs').disabled=!state.logs.length;
  updateNavigation();
}
function renderRows() {
  const routes=state.result?.routes || [], query=$('netSearch').value.toLowerCase(),filter=$('statusFilter').value;
  $('routeCount').textContent=routes.length;
  const items=routes.map((r,i)=>({r,i})).filter(({r})=>(filter==='all'||r.status===filter)&&`${r.net} ${r.bump} ${r.pad}`.toLowerCase().includes(query));
  $('visibleCount').textContent=routes.length?`显示 ${items.length} / ${routes.length} 条分支`:'尚无连接结果';
  $('routeRows').innerHTML=items.length?items.map(({r,i})=>`<tr data-index="${i}" tabindex="0" aria-label="${esc(r.net)}，${r.status==='routed'?'已布通':'未布通'}，按回车查看详情" class="${state.selected===i?'selected':''}"><td><i class="net-swatch" style="background:${netColor(r.net)}"></i>${esc(r.net)}</td><td>${esc(r.source_kind)} ${esc(r.bump)} <span style="color:#526d83">→</span> ${esc(r.target_kind)} ${esc(r.pad)}</td><td><span class="status-pill ${r.status==='failed'?'failed':''}">${r.status==='routed'?'已布通':'未布通'}</span></td><td>${r.status==='routed'?fmt(r.length)+' '+esc(state.result.rules.unit):'—'}</td><td>${r.status==='routed'?r.bends:'—'}</td><td title="${esc(r.reason)}">${esc(r.reason || '几何净距复核通过')} · W ${fmt(r.width,3)} ${esc(state.result.rules.unit)}</td></tr>`).join(''):`<tr><td colspan="6" class="empty-row">${routes.length?'没有匹配的连接':'连接与布线结果将在这里显示'}</td></tr>`;
}
function selectRoute(index) {
  if(!state.result?.routes[index]) return;
  state.selected=state.selected===index?null:index;
  const fromList=workspaceView==='details';
  if(fromList) showWorkspace('canvas',true);
  renderRows();renderDrawing();renderSelection();
}
function renderSelection() {
  const route=state.selected===null?null:state.result?.routes[state.selected];
  $('selectionPanel').hidden=!route;
  if(!route) return;
  const branches=state.result.routes.filter(r=>r.net===route.net),routed=branches.filter(r=>r.status==='routed'),unit=esc(state.result.rules.unit);
  $('selectedNet').textContent=route.net;
  $('selectedNet').style.color=netColor(route.net);
  $('selectedSwatch').style.background=netColor(route.net);
  $('selectionDetails').innerHTML=`网络分支 ${routed.length} / ${branches.length} 已布通 · 已布通总线长 ${fmt(routed.reduce((sum,r)=>sum+r.length,0))} ${unit}<br>当前分支：${esc(route.source_kind)} ${esc(route.bump)} → ${esc(route.target_kind)} ${esc(route.pad)} · ${route.status==='routed'?'实际':'目标'}线宽 ${fmt(route.width,3)} ${unit}${route.status==='routed'?` · ${route.bends} 次转弯`:`<br><span class="selection-reason">未布通：${esc(route.reason || '请查看运行日志')}</span>`}${state.result.analysis.pending_thickening.includes(route.net)?'<br><span class="selection-reason">本网络要求加粗，当前仍以基础线宽预览。</span>':''}<br>已突出显示整个网络，其他网络暂时变淡；取消选择可恢复。`;
}
function showTab(name) {
  for(const tab of ['routes','logs']) {
    const active=tab===name;
    $(tab+'Pane').hidden=!active;
    $(tab+'Tab').classList.toggle('active',active);
    $(tab+'Tab').setAttribute('aria-selected',String(active));
    $(tab+'Tab').tabIndex=active?0:-1;
  }
  document.querySelector('.route-filters').hidden=name!=='routes';
  $('listFooter').hidden=name!=='routes';
  $('downloadLogs').hidden=name!=='logs';
  if(name==='logs') $('logsPane').scrollTop=$('logsPane').scrollHeight;
}
function dieBounds() {
  if(state.result?.rules.die) return state.result.rules.die;
  const m=currentSheet('bump')?.metadata || currentSheet('pad')?.metadata;
  return m?.origin==='die_center'&&m.die_width&&m.die_height?[-m.die_width/2,-m.die_height/2,m.die_width/2,m.die_height/2]:null;
}
function routingBounds(ts) {
  if (state.result) return state.result.boundary;
  const margin=num($('margin').value)||100;
  return [Math.min(...ts.map(t=>t.x-t.width/2))-margin,Math.min(...ts.map(t=>t.y-t.height/2))-margin,
          Math.max(...ts.map(t=>t.x+t.width/2))+margin,Math.max(...ts.map(t=>t.y+t.height/2))+margin];
}
function drawingBounds(ts) {
  const b=routingBounds(ts),d=dieBounds();
  return d?[Math.min(b[0],d[0]),Math.min(b[1],d[1]),Math.max(b[2],d[2]),Math.max(b[3],d[3])]:b;
}
function renderDrawing(fit=false) {
  renderDisplayOptions();
  const ts=state.result?.terminals || state.preview, svg=$('drawing');
  $('emptyState').hidden=ts.length>0;
  if (!ts.length) {svg.replaceChildren();state.box=null;return;}
  const [x0,y0,x1,y1]=routingBounds(ts), pitch=state.result?.rules.pitch || Math.max(1,num($('pitch').value)), w=state.result?.rules.width || num($('width').value);
  const routes=state.result?.routes || [], selected=state.selected===null?null:routes[state.selected], showLabels=$('showLabels').checked;
  const dim=i=>selected&&routes[i].net!==selected.net?' dim':'';
  const path=pts=>pts.map((p,i)=>`${i?'L':'M'}${p[0]},${-p[1]}`).join(' ');
  let content=`<rect x="${x0}" y="${-y1}" width="${x1-x0}" height="${y1-y0}" fill="#0c141e" fill-opacity=".7" stroke="#34485b" stroke-width="1" stroke-dasharray="5 6" vector-effect="non-scaling-stroke"/><text x="${x0}" y="${-y1-pitch*.6}" fill="#627d93" font-size="${pitch*.7}" font-family="monospace">ROUTING BOUNDARY · ${esc(state.result?.rules.unit || $('unit').value)}</text>`;
  const die=dieBounds();
  if(die) content+=`<rect x="${die[0]}" y="${-die[3]}" width="${die[2]-die[0]}" height="${die[3]-die[1]}" fill="none" stroke="#c9a4ef" stroke-width="1" vector-effect="non-scaling-stroke"/><text x="${die[0]+pitch}" y="${-die[3]+pitch*2}" fill="#c9a4ef" font-size="${pitch*1.5}">Die ${fmt(die[2]-die[0])} × ${fmt(die[3]-die[1])} · 中心原点（参考外形）</text>`;
  if($('enhanceLines').checked) routes.forEach((r,i)=>{
    if(r.status==='routed') content+=`<path class="route-guide${dim(i)}" data-route="${i}" d="${path(r.points)}" fill="none" stroke="${netColor(r.net)}" stroke-width="1.1" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round"><title>${esc(r.net)} · 屏幕细线增强；实际线宽 ${r.width} ${esc(state.result.rules.unit)}</title></path>`;
  });
  routes.forEach((r,i)=>{
    if (r.status==='routed') content+=`<path class="route-shape${dim(i)}${selected?.net===r.net?' selected':''}" data-route="${i}" d="${path(r.points)}" fill="none" stroke="${netColor(r.net)}" stroke-width="${r.width}" stroke-linecap="round" stroke-linejoin="round"><title>${esc(r.net)} · ${fmt(r.length)} ${esc(state.result.rules.unit)} · W ${r.width}</title></path>`;
    else if ($('showFailed').checked) content+=`<path class="airwire${dim(i)}" data-route="${i}" d="${path([r.source,r.target])}" fill="none" stroke="#f28d91" stroke-width="${Math.max(w*.3,pitch*.08)}" stroke-dasharray="${pitch*.7} ${pitch*.55}" opacity=".7"><title>${esc(r.net)} · 未布通：${esc(r.reason)}</title></path>`;
  });
  ts.forEach(t=>{
    const isSelected=!selected || t.net===selected.net,color=t.kind==='bump'?'#73c4e8':'#f2b67d';
    const r=routes.findIndex(r=>r.net===t.net);
    content+=`<g class="terminal${isSelected?'':' dim'}"${r>=0?` data-route="${r}"`:''}><circle cx="${t.x}" cy="${-t.y}" r="${t.diameter/2}" fill="${color}" fill-opacity=".22" stroke="${color}" stroke-width="1" vector-effect="non-scaling-stroke"/><circle cx="${t.x}" cy="${-t.y}" r="${t.diameter*.08}" fill="${color}"/><title>${esc(t.kind)} ${esc(t.id)} · ${esc(t.original_net || t.net)}${t.original_net&&t.original_net!==t.net?' → '+esc(t.net):''}\n(${t.x}, ${t.y}) · 圆形 Ø ${t.diameter}\n${esc(t.type || '')} ${esc(t.thicken_note || '')}</title>${showLabels?`<text x="${t.x}" y="${-t.y-t.diameter/2-pitch*.4}" text-anchor="middle" fill="${color}" font-family="monospace" font-size="${pitch*.75}">${esc(t.net)} / ${esc(t.id)}</text>`:''}</g>`;
  });
  svg.innerHTML=content;
  if (fit || !state.box) fitView(); else applyBox();
}
function fitView() {
  const ts=state.result?.terminals || state.preview;
  if (!ts.length || !$('viewport').clientWidth || !$('viewport').clientHeight) return;
  const [x0,y0,x1,y1]=drawingBounds(ts),a=$('viewport').clientWidth/Math.max(1,$('viewport').clientHeight);
  let width=(x1-x0)*1.13,height=(y1-y0)*1.13;
  if (width/height<a) width=height*a;else height=width/a;
  state.box=[(x0+x1-width)/2,(-y0-y1-height)/2,width,height];state.fitBox=[...state.box];applyBox();
}
function applyBox() {if (!state.box) return;$('drawing').setAttribute('viewBox',state.box.join(' '));$('zoomValue').textContent=`${Math.round(state.fitBox[2]/state.box[2]*100)}%`;}
function localPoint(event) {
  const point=$('drawing').createSVGPoint();point.x=event.clientX;point.y=event.clientY;
  const matrix=$('drawing').getScreenCTM();return matrix?point.matrixTransform(matrix.inverse()):null;
}
function zoom(factor, p) {
  if (!state.box) return;
  const [x,y,w,h]=state.box,nw=w*factor,nh=h*factor;
  if (nw<state.fitBox[2]/80 || nw>state.fitBox[2]*8) return;
  p=p||{x:x+w/2,y:y+h/2};state.box=[p.x-(p.x-x)*factor,p.y-(p.y-y)*factor,nw,nh];applyBox();
}

function exportSvg() {
  if (!state.result) return;
  const clone=$('drawing').cloneNode(true),[x0,y0,x1,y1]=drawingBounds(state.result.terminals),pad=(x1-x0)*.035;
  clone.setAttribute('viewBox',[x0-pad,-y1-pad,x1-x0+2*pad,y1-y0+2*pad].join(' '));
  clone.setAttribute('width','1800');clone.setAttribute('height',String(Math.round(1800*(y1-y0+2*pad)/(x1-x0+2*pad))));
  clone.removeAttribute('id');clone.querySelectorAll('.dim').forEach(el=>el.classList.remove('dim'));clone.querySelectorAll('.selected').forEach(el=>el.classList.remove('selected'));
  clone.querySelectorAll('.route-guide').forEach(el=>el.remove());
  const desc=document.createElementNS('http://www.w3.org/2000/svg','desc');
  desc.textContent=`RDL preview; unit ${state.result.rules.unit}. ${state.result.stats.routed}/${state.result.stats.total} tree branches routed. ${state.result.stats.unmatched_endpoints} unmatched endpoints. Pending thickening: ${state.result.analysis.pending_thickening.join(', ')}. Color mode: ${$('colorMode').value}; solid lines are routed copper with physical widths. Cyan circles: Bump; orange circles: Pad. Red dashed lines are UNROUTED intentions, not copper; shown: ${$('showFailed').checked}. Labels shown: ${$('showLabels').checked}. Die outline is reference only. Full layout exported without selection dimming. ${state.result.algorithm}`;
  clone.prepend(desc);
  download('rdl-routing.svg','<?xml version="1.0" encoding="UTF-8"?>\n'+new XMLSerializer().serializeToString(clone),'image/svg+xml;charset=utf-8');
}
function csvCell(v) {
  const s=typeof v==='number'?String(v):String(v ?? '').replace(/^[=+@\-\t\r]/,"'$&");
  return '"'+s.replace(/"/g,'""')+'"';
}
function exportCsv() {
  if (!state.result) return;
  const rows=[['net','status','source_kind','source_id','target_kind','target_id','width','vertex','x','y','unit','length','bends','reason']];
  state.result.routes.forEach(r=>(r.points.length?r.points:[['','']]).forEach((p,i)=>rows.push([r.net,r.status,r.source_kind,r.bump,r.target_kind,r.pad,r.width,r.points.length?i+1:'',...p,state.result.rules.unit,r.length,r.bends,r.reason+(state.result.analysis.pending_thickening.includes(r.net)?' 加粗线宽待设置':'')])));
  state.result.analysis.unmatched.forEach(u=>rows.push([u.net,'unmatched',u.kind,'','','','','','','',state.result.rules.unit,'','','名称未匹配：'+u.count+' 个端点，详见 JSON']));
  download('rdl-paths.csv','\ufeff'+rows.map(r=>r.map(csvCell).join(',')).join('\r\n'),'text/csv;charset=utf-8');
}
function template(kind) {
  const coords=kind==='bump'?[[0,0],[70,0],[0,70],[70,70]]:[[-100,-100],[170,-100],[-100,170],[170,170]];
  const size=kind==='bump'?20:30;
  const rows=[['ID','Net','X','Y','Width','Height'],...coords.map((p,i)=>[`${kind==='bump'?'B':'P'}${i+1}`,`NET_${i+1}`,...p,size,size])];
  download(`${kind}_template.csv`,'\ufeff'+rows.map(r=>r.map(csvCell).join(',')).join('\r\n'),'text/csv;charset=utf-8');
}
function preview(kind) {
  const data=state[kind], sheet=currentSheet(kind), dialog=document.createElement('dialog');
  dialog.innerHTML=`<button class="dialog-close" aria-label="关闭">×</button><span class="eyebrow">DATA PREVIEW / ${kind.toUpperCase()}</span><h2>${esc(sheet.name)}</h2><div class="preview-caption">表头行 ${data.header+1} · 最多预览前 8 行数据；映射后的数值会在生成时严格校验。</div><div class="preview-wrap"><table><thead><tr>${headersFor(kind).map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${sheet.rows.slice(data.header+1,data.header+9).map(r=>`<tr>${headersFor(kind).map((_,i)=>`<td>${esc(r[i])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  document.body.append(dialog);dialog.querySelector('button').onclick=()=>dialog.close();dialog.onclose=()=>dialog.remove();dialog.showModal();
}

document.querySelectorAll('[data-upload]').forEach(b=>b.onclick=()=>$(b.dataset.upload+'File').click());
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-step]');
  if(button&&!button.disabled) showStep(button.dataset.step);
});
$('backStep').onclick=()=>showStep(workflowStep-1);
$('nextStep').onclick=()=>showStep(workflowStep+1);
$('failedShortcut').onclick=()=>{
  $('statusFilter').value='failed';$('netSearch').value='';
  showWorkspace('details',true);showTab('routes');renderRows();
};
for (const kind of ['bump','pad']) {
  $(kind+'File').addEventListener('change',e=>{importFile(kind,e.target.files[0]);e.target.value='';});
  const card=document.querySelector(`[data-kind="${kind}"]`);
  card.addEventListener('dragover',e=>{e.preventDefault();if (!state.busy) card.classList.add('dragover');});
  card.addEventListener('dragleave',()=>card.classList.remove('dragover'));
  card.addEventListener('drop',e=>{e.preventDefault();card.classList.remove('dragover');importFile(kind,e.dataTransfer.files[0]);});
}
document.addEventListener('change',e=>{
  const el=e.target;
  if(state.busy && el.closest('#importStep,#reviewStep,#rulesStep')) return;
  if (el.dataset.aliasBump) {
    state.aliases=state.aliases.filter(x=>x.bump!==el.dataset.aliasBump);
    if(el.checked) state.aliases.push({bump:el.dataset.aliasBump,pad:el.dataset.aliasPad});
    $('rulesConfirmed').checked=false;invalidate();
  }
  else if (el.dataset.sheet) {const kind=el.dataset.sheet;state.aliases=null;state[kind].sheet=Number(el.value);state[kind].header=currentSheet(kind).header || 0;guessMapping(kind);applyMetadata(kind);$('rulesConfirmed').checked=false;renderMapping(kind);invalidate();}
  else if (el.dataset.header) {const kind=el.dataset.header;state.aliases=null;state[kind].header=Math.max(0,Math.min(currentSheet(kind).rows.length-1,(Number(el.value)||1)-1));guessMapping(kind);$('rulesConfirmed').checked=false;renderMapping(kind);invalidate();}
  else if (el.dataset.map) {state.aliases=null;state[el.dataset.map].mapping[el.dataset.field]=el.value===''?null:Number(el.value);$('rulesConfirmed').checked=false;renderMapping(el.dataset.map);invalidate();}
  else if (el.closest('.form-grid')) {$('rulesConfirmed').checked=false;invalidate();message('规则已更新，请核对工艺并重新生成布线。');}
  else if(['rulesConfirmed','agentEnabled','maxPasses','useAi','profileName'].includes(el.id)) {
    invalidate();setBusy(false);
    $('assistantMode').textContent=state.ai?.configured && $('useAi').checked?'AI 模型 + 本地助手':'本地规则助手';
  }
});
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-apply-advice]');if(!button || state.busy) return;
  if(state.advice?.revision!==state.revision) {message('表格已变化，请重新生成列建议。');return;}
  const index=Number(button.dataset.applyAdvice),s=state.advice.mapping_suggestions[index];if(!s || state.advice.accepted_suggestions?.includes(index)) return;
  const anchorTop=button.getBoundingClientRect().top;
  const advice={...state.advice,accepted_suggestions:[...(state.advice.accepted_suggestions || []),index]};
  state[s.kind].mapping[s.field]=s.column;state.aliases=null;$('rulesConfirmed').checked=false;
  renderMapping(s.kind);invalidate();renderAdvice(advice);message('已采用列对应建议，请查看更新后的表格检查。');
  const updatedButton=$(`agentAdvice`).querySelector(`[data-apply-advice="${index}"]`);
  if(updatedButton) updatedButton.focus({preventScroll:true});
  requestAnimationFrame(()=>{
    const current=$('agentAdvice').querySelector(`[data-apply-advice="${index}"]`);
    if(current) window.scrollBy({top:current.getBoundingClientRect().top-anchorTop,behavior:'instant'});
  });
});
document.addEventListener('click',e=>{const previewBtn=e.target.closest('[data-preview]');if (previewBtn) preview(previewBtn.dataset.preview);const templateBtn=e.target.closest('[data-template]');if(templateBtn) template(templateBtn.dataset.template);});
document.querySelectorAll('[data-workspace-tab]').forEach(tab=>{
  tab.onclick=()=>showWorkspace(tab.dataset.workspaceTab);
  tab.onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
    e.preventDefault();const i=workspaceViews.indexOf(tab.dataset.workspaceTab);
    const next=e.key==='Home'?0:e.key==='End'?workspaceViews.length-1:(i+(e.key==='ArrowRight'?1:-1)+workspaceViews.length)%workspaceViews.length;
    showWorkspace(workspaceViews[next]);$(workspaceViews[next]+'ViewTab').focus();
  };
});
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-open-view]');if(!button) return;
  showWorkspace(button.dataset.openView,true);
  if(button.hasAttribute('data-open-logs')) showTab('logs');
});
document.addEventListener('click',e=>{
  const menu=document.querySelector('.export-menu');
  if(menu.open && (!menu.contains(e.target) || e.target.closest('.exports button:not(:disabled)'))) menu.open=false;
});
document.addEventListener('keydown',e=>{
  const menu=document.querySelector('.export-menu');
  if(e.key==='Escape' && menu.open) {menu.open=false;menu.querySelector('summary').focus();}
});
$('demoBtn').onclick=loadDemo;$('emptyDemo').onclick=loadDemo;$('routeBtn').onclick=run;
$('analyzeBtn').onclick=analyze;
$('adviceBtn').onclick=requestAdvice;
$('ruleAdviceBtn').onclick=requestRuleAdvice;
$('llmSettingsBtn').onclick=$('openLlmSettings').onclick=()=>$('llmDialog').showModal();
$('llmProvider').onchange=()=>{
  if($('llmProvider').value==='deepseek') {
    $('llmEndpoint').value='https://api.deepseek.com';
    $('llmModel').value='deepseek-chat';
    $('llmFullUrl').checked=false;
  }
};
$('testLlmConfig').onclick=async()=>{
  const button=$('testLlmConfig'), old=button.textContent;button.disabled=true;button.textContent='正在测试…';
  setLlmStatus('正在连接模型服务，请稍候…');
  try {
    const result=await api('/api/llm-test',{provider:$('llmProvider').value,api_format:$('llmApiFormat').value,reasoning_effort:$('llmReasoningEffort').value,endpoint:$('llmEndpoint').value.trim(),full_url:$('llmFullUrl').checked,
      model:$('llmModel').value.trim(),api_key:$('llmApiKey').value,
      keep_api_key:!$('llmApiKey').value && state.ai?.has_api_key});
    setLlmStatus(result.message,'success');
    message(result.message,'success');
  } catch(e) {setLlmStatus(e.message,'error');message(e.message,'error');}
  finally {button.disabled=false;button.textContent=old;}
};
$('saveLlmConfig').onclick=async()=>{
  const button=$('saveLlmConfig'), old=button.textContent;button.disabled=true;button.textContent='正在保存…';
  setLlmStatus('正在保存模型配置…');
  try {
    const result=await api('/api/llm-config',{provider:$('llmProvider').value,api_format:$('llmApiFormat').value,reasoning_effort:$('llmReasoningEffort').value,endpoint:$('llmEndpoint').value.trim(),full_url:$('llmFullUrl').checked,
      model:$('llmModel').value.trim(),api_key:$('llmApiKey').value,
      keep_api_key:!$('llmApiKey').value && state.ai?.has_api_key});
    state.ai=result;$('llmApiKey').value='';
    const savedText=`已保存模型配置：${result.endpoint} · ${result.model}；密钥已隐藏。`;
    $('llmConfigStatus').textContent=`已配置 · ${result.model || '模型已就绪'}`;
    setLlmStatus(savedText,'success');
    $('assistantMode').textContent=$('useAi').checked?'AI 模型 + 本地助手':'本地规则助手';
    $('aiDisclosure').textContent='勾选后按功能发送摘要或少量表格样例；AI 只提供建议。';
    $('llmDialog').close();
    message('模型配置已保存，现可勾选“启用 AI 模型解释与列识别建议”。','success');
  } catch(e) {setLlmStatus(e.message,'error');message(e.message,'error');}
  finally {button.disabled=false;button.textContent=old;}
};
function setLlmStatus(text,type='') {
  const status=$('llmDialogStatus');status.textContent=text;status.className=`llm-dialog-status ${type}`;
  if(type==='error') $('llmConfigStatus').textContent=text;
}
$('saveProfile').onclick=saveProfile;$('loadProfile').onclick=loadProfile;
$('deleteProfile').onclick=()=>{
  if(state.busy || !$('ruleProfile').value) return;
  try {localStorage.setItem('rdl.ruleProfiles.v1',JSON.stringify(profiles().filter(p=>p.name!==$('ruleProfile').value)));renderProfiles();message('已删除浏览器中的规则模板。');}catch(e){message(e.message,'error');}
};
$('exportBundle').onclick=()=>{if(state.bundleUrl) {const link=document.createElement('a');link.href=state.bundleUrl;link.download='';link.click();}};
$('openProfessionalReport').onclick=()=>{
  if(!state.reportUrl) return;
  $('professionalReportFrame').src=state.reportUrl;
  $('professionalReportDialog').showModal();
};
$('reportDialogClose').onclick=()=>$('professionalReportDialog').close();
$('professionalReportDialog').addEventListener('close',()=>{$('professionalReportFrame').removeAttribute('src');});
$('downloadReportHtml').onclick=()=>{if(state.reportUrl) {const link=document.createElement('a');link.href=state.reportUrl;link.download='professional_report.html';link.click();}};
$('downloadProfessionalPdf').onclick=()=>{if(state.pdfUrl) {const link=document.createElement('a');link.href=state.pdfUrl;link.download='professional_report.pdf';link.click();}};
renderProfiles();setBusy(false);
$('cancelBtn').onclick=async()=>{if (!state.job) return;try{await api('/api/jobs/'+state.job+'/cancel',{});message('已请求取消，正在结束当前搜索…');$('cancelBtn').disabled=true;}catch(e){message(e.message,'error');}};
$('helpBtn').onclick=()=>$('helpDialog').showModal();$('closeHelp').onclick=$('helpDone').onclick=()=>$('helpDialog').close();
$('closeLlmDialog').onclick=()=>$('llmDialog').close();
$('showLabels').onchange=$('showFailed').onchange=$('enhanceLines').onchange=()=>renderDrawing();
$('colorMode').onchange=()=>{renderDrawing();renderRows();renderSelection();};
$('netSearch').oninput=renderRows;$('statusFilter').onchange=renderRows;
$('routeRows').onclick=e=>{const row=e.target.closest('[data-index]');if (row) selectRoute(Number(row.dataset.index));};
$('routeRows').onkeydown=e=>{const row=e.target.closest('[data-index]');if(row && (e.key==='Enter'||e.key===' ')) {e.preventDefault();selectRoute(Number(row.dataset.index));}};
for(const name of ['routes','logs']) {
  $(name+'Tab').onclick=()=>showTab(name);
  $(name+'Tab').onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
    e.preventDefault();const next=e.key==='Home'?'routes':e.key==='End'?'logs':name==='routes'?'logs':'routes';showTab(next);$(next+'Tab').focus();
  };
}
$('downloadLogs').onclick=()=>download('rdl-run-log.txt',state.logs.join('\r\n'),'text/plain;charset=utf-8');
$('clearSelection').onclick=()=>{state.selected=null;renderRows();renderDrawing();renderSelection();};
$('focusBtn').onclick=()=>setCanvasFocus(!$('canvasPanel').classList.contains('focused'));
document.addEventListener('keydown',e=>{
  if(!$('canvasPanel').classList.contains('focused') || document.querySelector('dialog[open]')) return;
  if(e.key==='Escape') {e.preventDefault();setCanvasFocus(false);}
  if(e.key==='Tab') {
    const controls=[...$('canvasPanel').querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)')].filter(el=>el.getClientRects().length);
    const first=controls[0],last=controls[controls.length-1];
    if(e.shiftKey && document.activeElement===first) {e.preventDefault();last.focus();}
    else if(!e.shiftKey && document.activeElement===last) {e.preventDefault();first.focus();}
  }
});
$('fitBtn').onclick=fitView;$('zoomIn').onclick=()=>zoom(.8);$('zoomOut').onclick=()=>zoom(1.25);
$('exportSvg').onclick=exportSvg;$('exportJson').onclick=()=>state.result&&download('rdl-routing.json',JSON.stringify(state.result,null,2),'application/json');$('exportCsv').onclick=exportCsv;
const svg=$('drawing');
svg.addEventListener('wheel',e=>{if (!state.box) return;e.preventDefault();zoom(e.deltaY>0?1.12:1/1.12,localPoint(e));},{passive:false});
svg.addEventListener('pointerdown',e=>{if (!state.box || e.button!==0) return;state.drag={x:e.clientX,y:e.clientY,box:[...state.box],moved:false,target:e.target.closest('[data-route]')};svg.setPointerCapture(e.pointerId);});
svg.addEventListener('pointermove',e=>{
  const p=localPoint(e);if(p) $('cursorPosition').textContent=`X ${fmt(p.x)}   Y ${fmt(-p.y)} ${state.result?.rules.unit || $('unit').value}`;
  if(!state.drag) return;const d=state.drag,dx=e.clientX-d.x,dy=e.clientY-d.y;
  if(Math.abs(dx)+Math.abs(dy)>4) d.moved=true;
  const scale=d.box[2]/svg.clientWidth;state.box=[d.box[0]-dx*scale,d.box[1]-dy*scale,d.box[2],d.box[3]];applyBox();
});
svg.addEventListener('pointerup',e=>{const d=state.drag;state.drag=null;if (d&&!d.moved&&d.target) selectRoute(Number(d.target.dataset.route));if(svg.hasPointerCapture(e.pointerId)) svg.releasePointerCapture(e.pointerId);});
svg.addEventListener('pointercancel',()=>state.drag=null);
new ResizeObserver(()=>{if(state.box) fitView();}).observe($('viewport'));
const serviceError=()=>message('未连接本地服务。请运行 start.cmd 启动后刷新页面。','error');
$('serviceStatus').onclick=()=>checkService().catch(serviceError);
checkService().then(data=>{
  if (!data.diagnostic_logging || !data.engine_available || !data.upstream || !data.agent_available) {
    $('logSaveStatus').textContent='当前是旧版服务，请关闭旧服务窗口，重新运行 start.cmd，再刷新网页。';
    message('新版智能体或本地引擎未就绪，请重启服务并确认引擎文件存在。','error');
  } else {
    $('logSaveStatus').textContent=`OpenROAD ${data.upstream.slice(0,12)} · 服务 ${data.version} · 日志：${data.log_directory}`;
  }
}).catch(serviceError);
