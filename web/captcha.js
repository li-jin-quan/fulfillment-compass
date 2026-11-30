/* 滑块拼图：拖对了才给登录凭证。决策页和看板页共用这一份。 */
(function(){
  const state = { id:'', voucher:'', busy:false };

  function box(){
    let el = document.getElementById('puzzle');
    if(el) return el;
    el = document.createElement('div');
    el.id = 'puzzle';
    el.style.cssText = 'margin:0 0 12px;padding:12px;max-width:340px;' +
      'background:var(--panel,#161b22);border:1px solid var(--line,#30363d);border-radius:10px;';
    const anchor = document.getElementById('gate') || document.getElementById('lock');
    if(anchor) anchor.insertBefore(el, anchor.firstChild);
    else document.body.appendChild(el);
    return el;
  }

  function msg(text, color){
    const el = document.getElementById('pz-msg');
    if(el){ el.textContent = text; el.style.color = color || 'var(--sub,#8b949e)'; }
  }

  function render(el, c){
    el.innerHTML =
      '<div style="font-size:12.5px;color:var(--sub,#8b949e);margin-bottom:8px">' +
        '拖动方块补上缺口，拖到位置松手</div>' +
      '<div style="position:relative;width:' + c.w + 'px;height:160px;overflow:hidden;' +
        'border:1px solid var(--line,#30363d);border-radius:8px;background:#16223c">' +
        '<img src="' + c.bg + '" alt="拼图背景" style="position:absolute;left:0;top:0;width:100%;height:100%">' +
        '<img id="pz-piece" src="' + c.piece + '" alt="拼图块" style="position:absolute;left:0;top:' +
          c.y + 'px;width:' + c.piece_w + 'px;height:48px;pointer-events:none">' +
      '</div>' +
      '<input id="pz-range" type="range" min="0" max="' + (c.w - c.piece_w) +
        '" value="0" style="width:100%;margin-top:9px;cursor:grab">' +
      '<div id="pz-msg" style="font-size:12px;margin-top:5px;color:var(--sub,#8b949e)">' +
        '拖到缺口松手</div>';
    const range = document.getElementById('pz-range');
    range.addEventListener('input', function(){
      document.getElementById('pz-piece').style.left = range.value + 'px';
    });
    range.addEventListener('change', verify);
  }

  async function verify(){
    if(state.busy) return;
    const x = parseInt(document.getElementById('pz-range').value, 10);
    state.busy = true;
    msg('校核中…');
    try {
      const r = await fetch('/api/captcha/verify', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({id:state.id, x:x})
      });
      const c = await r.json();
      if(r.ok && c.voucher){
        state.voucher = c.voucher;
        document.getElementById('pz-range').disabled = true;
        msg('解锁成功，可以登录了', '#7ee2a8');
        window.dispatchEvent(new Event('captcha-solved'));
      } else {
        msg(c.detail || '没对上，换一张', '#f87171');
        setTimeout(init, 900);
      }
    } catch(e){
      msg('服务没连上，先启动后端', '#f87171');
    }
    state.busy = false;
  }

  async function init(){
    state.voucher = '';
    state.id = '';
    const el = box();
    try {
      const c = await (await fetch('/api/captcha')).json();
      state.id = c.id;
      render(el, c);
    } catch(e){
      el.innerHTML = '<div style="color:#f87171;font-size:12px">拼图服务没连上，先启动后端服务</div>';
    }
  }

  window.Captcha = {
    init: init,
    get voucher(){ return state.voucher; }
  };

  if(document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', init);
  else
    init();
})();
