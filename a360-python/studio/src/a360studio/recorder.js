// a360studio 녹화기. 모든 페이지와 iframe에 미리 심어 두고, 사람이(또는 도구가) 한 조작을
// window.__a360rec(이벤트)로 Python에 넘긴다. 요소 정보는 a360kit 자동 복구와 같은 수집 함수(COLLECT_JS)로
// 만들어서, 녹화 때 저장한 '지문'이 실행 때 자동 복구 점수 계산과 그대로 맞는다.
(() => {
  if (window.__a360recInstalled) return;
  window.__a360recInstalled = true;
  const collect = /*COLLECT_JS*/;
  const TARGET = 'a,button,input,select,textarea,[role],[onclick],[contenteditable=true],label';
  const TEXTLIKE = ['', 'text', 'password', 'email', 'number', 'search', 'tel', 'url', 'date', 'datetime-local', 'month', 'time', 'week'];

  const send = (ev) => {
    try {
      if (typeof window.__a360rec !== 'function') return;
      ev.url = location.href; ev.title = document.title; ev.top = (window === window.top); ev.t = Date.now();
      window.__a360rec(ev);
    } catch (e) { /* 녹화 실패가 업무 화면을 멈추면 안 된다 */ }
  };

  const xpathOf = (el) => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) return '//*[@id="' + el.id + '"]';
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && n !== document.documentElement; n = n.parentElement) {
      let i = 1;
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) if (s.tagName === n.tagName) i++;
      parts.unshift(n.tagName.toLowerCase() + '[' + i + ']');
    }
    return '/html/' + parts.join('/');
  };

  const pick = (target) => {
    let el = target && target.closest ? (target.closest(TARGET) || target) : target;
    if (el && el.tagName === 'LABEL' && el.control) el = el.control;  // 라벨을 누르면 실제 입력칸을 기록
    return el;
  };

  const describe = (el) => {
    let facts = null;
    try {
      const all = collect(document);
      const idx = el.getAttribute('data-a360kit-idx');
      if (idx !== null) facts = Object.assign({}, all[Number(idx)]);
      document.querySelectorAll('[data-a360kit-idx]').forEach(x => x.removeAttribute('data-a360kit-idx'));
    } catch (e) { facts = null; }
    if (!facts) {
      facts = { tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '', role: el.getAttribute('role') || '',
        label: el.getAttribute('aria-label') || '', text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
        placeholder: el.getAttribute('placeholder') || '', name: el.getAttribute('name') || '', id: el.id || '', css: '' };
    }
    delete facts.idx;
    const cls = (typeof el.className === 'string' ? el.className.trim().split(/\s+/)[0] : '') || '';
    facts.cls = cls;
    if (!facts.css && cls) {  // id, name 등이 없으면 클래스로 고유한 css를 만들어 본다
      const s = el.tagName.toLowerCase() + '.' + CSS.escape(cls);
      try { if (document.querySelectorAll(s).length === 1) facts.css = s; } catch (e) { }
    }
    facts.xpath = xpathOf(el);
    facts.data_test = el.getAttribute('data-testid') || el.getAttribute('data-test') || '';
    facts.input_type = (el.tagName === 'INPUT' ? (el.type || 'text') : '').toLowerCase();
    return facts;
  };

  // 글자 입력은 한 글자마다 이벤트가 오므로 요소 정보는 처음 한 번만 만든다
  const cache = new WeakMap();
  const factsOf = (el) => { if (!cache.has(el)) cache.set(el, describe(el)); return cache.get(el); };

  // Alt를 누른 채 클릭: 누르는 대신 '이 값을 읽기'로 기록한다 (금액, 문서 번호 등). 화면에는 클릭이 전달되지 않는다
  const flash = (el) => {
    try {
      const old = el.style.outline;
      el.style.outline = '3px solid #2f6fed';
      setTimeout(() => { el.style.outline = old; }, 900);
    } catch (e) { }
  };
  for (const type of ['mousedown', 'mouseup']) {
    document.addEventListener(type, (e) => { if (e.isTrusted && e.altKey) { e.preventDefault(); e.stopPropagation(); } }, true);
  }

  document.addEventListener('click', (e) => {
    if (!e.isTrusted) return;  // 화면 스크립트가 만든 가짜 클릭은 기록하지 않는다
    if (e.altKey) {
      e.preventDefault(); e.stopPropagation();
      const t = e.target;
      if (!t || t === document.body || t === document.documentElement) return;
      flash(t);
      send({ kind: 'read', el: describe(t), what: e.shiftKey ? 'table' : 'text' });  // Alt+Shift: 표 전체
      return;
    }
    const el = pick(e.target);
    if (!el || el === document.body || el === document.documentElement) return;
    send({ kind: 'click', el: describe(el) });
  }, true);

  document.addEventListener('input', (e) => {
    const el = e.target;
    if (!el || !(el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
    if (el.tagName === 'INPUT' && !TEXTLIKE.includes((el.type || '').toLowerCase())) return;
    const secret = el.tagName === 'INPUT' && el.type === 'password';
    send({ kind: 'input', el: factsOf(el), secret: secret, value: secret ? null : (el.isContentEditable ? el.innerText : el.value) });
  }, true);

  document.addEventListener('change', (e) => {
    const el = e.target;
    if (el && el.tagName === 'INPUT' && el.type === 'file') {  // 파일 고르기: 파일 이름만 남긴다 (경로와 내용은 안 읽는다)
      send({ kind: 'upload', el: describe(el), files: Array.from(el.files || []).map((f) => f.name) });
      return;
    }
    if (!el || el.tagName !== 'SELECT') return;
    const opt = el.options[el.selectedIndex];
    send({ kind: 'select', el: describe(el), value: el.value, label: opt ? opt.text.trim() : '' });
  }, true);

  document.addEventListener('keydown', (e) => {
    if (!e.isTrusted || e.key !== 'Enter' || e.isComposing) return;
    const el = e.target;
    if (!el || el.tagName !== 'INPUT') return;
    send({ kind: 'press', el: factsOf(el), key: 'Enter' });
  }, true);
})();
