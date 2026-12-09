/** Display-only capture mirror. Controls never forward clicks to the app. */
export const computerUsePreviewHTML = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Clariti preview</title><style>
:root{color-scheme:light;--ink:#1e293b;--muted:#64748b;--primary:#8b5cf6;--line:rgba(226,232,240,.8)}
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent}
body{font:12px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink);user-select:none}
#viewport{position:absolute;inset:0;border-radius:14px;overflow:hidden;background:#f1f5f9}
#screen{position:absolute;inset:0;margin:auto}#frame{display:block;width:100%;height:100%;object-fit:contain;pointer-events:none}
#empty{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;color:var(--muted);background:linear-gradient(145deg,#fff,#f5f3ff)}
#empty svg{width:28px;height:28px;color:var(--primary)}body[data-ready=true] #empty{display:none}
#cursor{position:absolute;width:18px;height:25px;pointer-events:none;display:none;filter:drop-shadow(0 1px 2px #33415566)}
.chrome{position:absolute;z-index:2;opacity:0;transition:opacity .16s ease;pointer-events:none}
body:hover .chrome,body:focus-within .chrome,body[data-ready=false] .chrome,body[data-status=paused] .chrome,body[data-status=needs_input] .chrome,body[data-status=error] .chrome{opacity:1;pointer-events:auto}
.glass{background:rgba(255,255,255,.92);backdrop-filter:blur(18px) saturate(140%);border:1px solid var(--line);box-shadow:0 2px 12px #0f172a12}
header{top:8px;left:8px;right:8px;display:flex;align-items:center;justify-content:space-between;gap:8px;-webkit-app-region:drag}
#identity{display:flex;align-items:center;gap:6px;min-width:0;max-width:calc(100% - 36px);padding:6px 9px;border-radius:9px}
#identity svg{width:14px;height:14px;flex-shrink:0;color:var(--primary)}#title{font-size:11px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
button{-webkit-app-region:no-drag;display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;flex-shrink:0;padding:0;border:0;border-radius:7px;color:var(--ink);background:transparent;cursor:pointer}
button svg{width:14px;height:14px;stroke:currentColor;stroke-width:1.8;fill:none;stroke-linecap:round;stroke-linejoin:round}
button:hover{background:#f1f5f9}button:focus-visible{outline:2px solid var(--primary);outline-offset:1px}button:disabled{opacity:.4;cursor:default}
button[hidden]{display:none}#hide{border-radius:9px}#stop:hover{color:#dc2626;background:#fef2f2}
footer{left:8px;right:8px;bottom:8px;display:flex;align-items:center;justify-content:space-between;gap:6px}
#status{display:flex;align-items:center;gap:6px;min-width:0;max-width:calc(100% - 102px);border-radius:9px;padding:7px 9px}
#dot{width:6px;height:6px;flex-shrink:0;border-radius:50%;background:var(--primary)}body[data-status=paused] #dot,body[data-status=needs_input] #dot{background:#f59e0b}body[data-status=error] #dot{background:#ef4444}body[data-status=completed] #dot{background:#10b981}body[data-status=stopped] #dot{background:#94a3b8}
#phase{font-size:11px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#controls{display:flex;align-items:center;gap:2px;margin-left:auto;border-radius:10px;padding:3px}
body[data-status=paused] #pause{color:var(--primary);background:#f5f3ff}
@media(max-width:220px){#phase{display:none}#status{padding:9px}#identity{padding:6px}#identity svg{display:none}}
@media(max-width:180px){#fit,#status{display:none}}
@media(max-height:120px){header{top:4px;left:4px;right:4px}#identity{display:none}#hide{margin-left:auto}footer{bottom:4px;left:4px;right:40px}#status{display:none}#controls{padding:1px}button{width:24px;height:24px}}
@media(prefers-reduced-motion:reduce){.chrome{transition:none}}
</style></head><body data-status="running" data-ready="false">
<div id="viewport"><div id="screen"><img id="frame" alt="Live capture of the selected application" draggable="false"><svg id="cursor" viewBox="0 0 20 28"><path d="M1 1 L1 22 L6 16 L11 27 L16 24 L10 14 L19 14 Z" fill="#8b5cf6" stroke="white" stroke-width="1.5"/></svg></div>
<div id="empty"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="4" width="18" height="13" rx="3"/><path d="M8 21h8m-4-4v4"/></svg><span>Connecting to app…</span></div></div>
<header class="chrome"><div id="identity" class="glass"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg><span id="title">Clariti preview</span></div>
<button id="hide" class="glass" aria-label="Hide preview" title="Hide preview"><svg viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header>
<footer class="chrome"><div id="status" class="glass" role="status" aria-live="polite"><span id="dot"></span><span id="phase">Connecting…</span></div>
<div id="controls" class="glass"><button id="fit" aria-label="Fit preview to app" title="Fit preview to app"><svg viewBox="0 0 24 24"><path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/></svg></button>
<button id="pause" aria-label="Pause task" title="Pause task"><svg id="pause-icon" viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg></button>
<button id="stop" aria-label="Stop task" title="Stop task"><svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg></button></div></footer>
<script>
const $=id=>document.getElementById(id);let status='running',frame=null,busy=false;
const fit=()=>{if(!frame)return;const scale=Math.min(innerWidth/frame.width,innerHeight/frame.height);$('screen').style.width=frame.width*scale+'px';$('screen').style.height=frame.height*scale+'px';};
const friendlyName=w=>/^qemu-system/.test(w?.app_name||'')&&/Android Emulator/.test(w?.title||'')?'Android Emulator':w?.app_name||'Clariti preview';
const phases={left_click:'Clicking',right_click:'Clicking',double_click:'Clicking',mouse_move:'Moving pointer',set_text_field:'Editing field',type:'Typing',key:'Using keyboard',scroll:'Scrolling',left_click_drag:'Swiping',wait:'Waiting'};
const labels={paused:'Paused',needs_input:'Input needed',completed:'Finished',stopped:'Stopped',error:'Needs attention'};
window.addEventListener('resize',fit);
window.computerUsePreview.onState(s=>{
status=s.status||'running';document.body.dataset.status=status;
const label=labels[status]||phases[s.phase]||s.phase||'Working';$('phase').textContent=label;$('status').title=s.phase||label;
$('title').textContent=friendlyName(s.window);$('identity').title=s.window?.title||'Clariti preview';
const paused=status==='paused';$('pause').setAttribute('aria-label',paused?'Resume task':'Pause task');$('pause').title=paused?'Resume task':'Pause task';
$('pause-icon').innerHTML=paused?'<path d="m9 5 10 7-10 7Z"/>':'<path d="M8 5v14M16 5v14"/>';
const terminal=['completed','stopped','error'].includes(status);$('pause').hidden=terminal;$('stop').hidden=terminal;
$('pause').disabled=busy||!['running','paused'].includes(status);$('stop').disabled=busy||!['running','paused','needs_input'].includes(status);
if(s.frame&&s.frame.width>0&&s.frame.height>0){frame=s.frame;document.body.dataset.ready='true';$('frame').src='data:image/png;base64,'+frame.image;fit();
const c=frame.cursor;$('cursor').style.display=c?'block':'none';if(c){$('cursor').style.left=(100*c.x/frame.window.bounds.width)+'%';$('cursor').style.top=(100*c.y/frame.window.bounds.height)+'%';}}
});
async function control(command){if(busy)return;busy=true;$('pause').disabled=true;$('stop').disabled=true;
try{await window.computerUsePreview.control(command);}catch(e){$('phase').textContent='Control unavailable';$('status').title=String(e);}
finally{busy=false;$('pause').disabled=!['running','paused'].includes(status);$('stop').disabled=!['running','paused','needs_input'].includes(status);}}
$('pause').onclick=()=>control(status==='paused'?'resume':'pause');$('stop').onclick=()=>control('stop');$('fit').onclick=()=>control('fit');$('hide').onclick=()=>control('hide');
</script></body></html>`;
