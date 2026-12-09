/** A display-only native-capture mirror. No Claude credentials enter this view. */
export const computerUsePreviewHTML = `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>
*{box-sizing:border-box}body{margin:0;height:100vh;display:flex;flex-direction:column;background:#15161a;color:#eee;font:12px system-ui;overflow:hidden}
header{height:38px;flex-shrink:0;display:flex;align-items:center;gap:8px;padding:0 12px;-webkit-app-region:drag}
header b{flex:1;font-size:12px}button{-webkit-app-region:no-drag;background:#30323b;color:white;border:0;border-radius:6px;padding:5px 9px;cursor:pointer}
#viewport{flex:1;min-height:0;display:flex;align-items:center;justify-content:center;margin:0 8px;overflow:hidden}
#screen{position:relative;background:#23252b}img{display:block;width:100%;height:100%}
#cursor{position:absolute;width:20px;height:28px;pointer-events:none;display:none;filter:drop-shadow(0 1px 2px #111)}
footer{flex-shrink:0;padding:9px 12px;display:flex;align-items:center;gap:8px}#phase{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
</style><header><b id="title">Computer Use · Clariti</b><button id="hide" aria-label="Hide preview">×</button></header>
<div id="viewport"><div id="screen"><img id="frame" alt="Live capture of the selected application"><svg id="cursor" viewBox="0 0 20 28"><path d="M1 1 L1 22 L6 16 L11 27 L16 24 L10 14 L19 14 Z" fill="#548cff" stroke="white" stroke-width="1.5"/></svg></div></div>
<footer><span id="phase">Connecting…</span><button id="pause">Pause</button><button id="stop">Stop</button></footer>
<script>
const $=id=>document.getElementById(id);let status='running',frame=null;
const fit=()=>{if(!frame)return;const r=$('viewport').getBoundingClientRect(),scale=Math.min(r.width/frame.width,r.height/frame.height);$('screen').style.width=frame.width*scale+'px';$('screen').style.height=frame.height*scale+'px';};
window.addEventListener('resize',fit);
window.computerUsePreview.onState(s=>{
status=s.status;$('phase').textContent=s.phase;$('title').textContent=(s.window?.app_name||'Computer Use')+' · Clariti';
$('pause').textContent=status==='paused'?'Resume':'Pause';$('pause').disabled=!['running','paused'].includes(status);
$('stop').disabled=!['running','paused','needs_input'].includes(status);
if(s.frame){const f=s.frame;frame=f;$('frame').src='data:image/png;base64,'+f.image;fit();
const c=f.cursor;$('cursor').style.display=c?'block':'none';if(c){$('cursor').style.left=(100*c.x/f.window.bounds.width)+'%';$('cursor').style.top=(100*c.y/f.window.bounds.height)+'%';}}
});
$('pause').onclick=()=>window.computerUsePreview.control(status==='paused'?'resume':'pause');
$('stop').onclick=()=>window.computerUsePreview.control('stop');$('hide').onclick=()=>window.computerUsePreview.control('hide');
</script>`;
