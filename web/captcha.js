/* 滑块拼图：拖对了才给登录凭证。决策页和看板页共用这一份。 */
(function(){
  const state = { id:'', voucher:'', busy:false };

  function box(){
    let el = document.getElementById('puzzle');
    if(el) return el;
    el = document.createElement('div');
    el.id = 'puzzle';
    el.style.cssText = 'margin:6px 0 16px;padding:18px;' +
      'background:linear-gradient(155deg,#f2fbff,#dff2fc);border:2px solid #a9cfe6;border-radius:22px;' +
      'box-shadow:inset 0 1px 0 rgba(255,255,255,.6);';
    /* 优先放进账号密码下方的占位区; 没有就退回旧位置 */
    const slot = document.getElementById('puzzle-slot');
    if(slot) slot.appendChild(el);
    else {
      const anchor = document.getElementById('gate') || document.getElementById('lock');
      if(anchor) anchor.insertBefore(el, anchor.firstChild);
      else document.body.appendChild(el);
    }
    return el;
  }

  /* 大号滑条样式只注入一次; 两处页面共用, 不依赖 index.html 的配色 */
  function ensureStyle(){
    if(document.getElementById('pz-style')) return;
    const s = document.createElement('style');
    s.id = 'pz-style';
    s.textContent =
      '#puzzle #pz-range{-webkit-appearance:none;appearance:none;display:block;box-sizing:border-box;' +
        'width:100%;height:58px;padding:0;margin:14px 0 0;border-radius:29px;' +
        'background:linear-gradient(180deg,#f4fcff,#d3edfa);border:2px solid #1a1096;cursor:grab;' +
        'box-shadow:inset 0 2px 8px rgba(26,16,150,.14)}' +
      '#puzzle #pz-range:focus-visible{outline:2px solid #2a1ac8;outline-offset:3px}' +
      '#pz-range::-webkit-slider-thumb{-webkit-appearance:none;width:50px;height:50px;border-radius:50%;' +
        'background-color:#2a1ac8;' +
        'background-image:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 24 24\' fill=\'none\' stroke=\'white\' stroke-width=\'3\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E%3Cpath d=\'M5 12h14M13 6l6 6-6 6\'/%3E%3C/svg%3E");' +
        'background-repeat:no-repeat;background-position:center;background-size:24px 24px;' +
        'border:3px solid #fff;box-shadow:0 6px 16px rgba(26,16,150,.45);cursor:grab}' +
      '#pz-range::-moz-range-thumb{width:50px;height:50px;border-radius:50%;' +
        'background:linear-gradient(180deg,#2c2178,#191048);border:3px solid #fff;' +
        'box-shadow:0 6px 16px rgba(26,16,150,.45);cursor:grab}' +
      '#pz-range:disabled{opacity:.65;cursor:default}';
    document.head.appendChild(s);
  }

  function msg(text, color){
    const el = document.getElementById('pz-msg');
    if(el){ el.textContent = text; el.style.color = color || 'var(--onice-sub,#4a3fa8)'; }
  }

  function render(el, c){
    ensureStyle();
    // 百分比 margin-top 也按画板宽度计算，纵向坐标与背景图等比缩放。
    const pieceTop = c.y / c.w * 100;
    const pieceWidth = c.piece_w / c.w * 100;
    el.innerHTML =
      '<div style="font-size:13px;color:var(--onice-sub,#4a3fa8);margin-bottom:10px;font-weight:700">' +
        '拖动下面的大滑块, 让方块补上缺口</div>' +
      '<div style="position:relative;box-sizing:border-box;width:100%;overflow:hidden;' +
        'border:2px solid #1a1096;border-radius:18px;background:#16223c">' +
        '<img src="' + c.bg + '" alt="拼图背景" style="display:block;width:100%;height:auto">' +
        '<img id="pz-piece" src="' + c.piece + '" alt="拼图块" style="position:absolute;left:0;top:0;margin-top:' +
          pieceTop + '%;width:' + pieceWidth + '%;height:auto;pointer-events:none;' +
          'filter:drop-shadow(0 2px 6px rgba(0,0,0,.6))">' +
      '</div>' +
      '<input id="pz-range" type="range" min="0" max="' + (c.w - c.piece_w) + '" value="0">' +
      '<div id="pz-msg" style="font-size:12.5px;margin-top:10px;color:var(--onice-sub,#4a3fa8);font-weight:600">' +
        '拖到缺口位置, 松手即验证</div>';
    const range = document.getElementById('pz-range');
    const piece = document.getElementById('pz-piece');
    range.addEventListener('input', function(){
      piece.style.left = (range.valueAsNumber / c.w * 100) + '%';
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
        msg('解锁成功, 可以登录了', '#128050');
        window.dispatchEvent(new Event('captcha-solved'));
      } else {
        msg(c.detail || '没对上, 换一张', '#c22148');
        setTimeout(init, 900);
      }
    } catch(e){
      msg('服务没连上, 先启动后端', '#c22148');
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
      el.innerHTML = '<div style="color:#f87171;font-size:12px">拼图服务没连上, 先启动后端服务</div>';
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
