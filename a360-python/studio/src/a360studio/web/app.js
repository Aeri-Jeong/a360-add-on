// A360 스튜디오 화면. 서버(엔진)에 명령을 보내고, 0.7초마다 상태를 받아 그린다.
(() => {
  const TOKEN = window.STUDIO_TOKEN;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let S = { version: -1 };
  let lastNote = 0, lastShot = 0, view = "home", fileTab = "main.py", stoppedPolling = false;
  let wantResult = false;  // 과제를 다시 열었을 때: 결과 화면을 보여 준다

  async function api(path, body) {
    const opt = { headers: { "X-Studio-Token": TOKEN } };
    if (body !== undefined) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    const r = await fetch(path, opt);
    if (!r.ok) {
      let msg = r.status + "";
      try { msg = (await r.json()).error || msg; } catch (e) { }
      throw new Error(msg);
    }
    return r.headers.get("content-type")?.includes("json") ? r.json() : r;
  }
  const cmd = (name, body = {}) => api("/api/cmd/" + name, body).catch((e) => toast(e.message, "error"));

  function toast(text, kind = "info") {
    const d = document.createElement("div");
    d.className = "toast " + kind;
    d.textContent = text;
    $("toasts").appendChild(d);
    while ($("toasts").children.length > 3) $("toasts").firstChild.remove();
    setTimeout(() => d.remove(), kind === "error" ? 9000 : 5000);
  }

  // ---- 상태 받기 -------------------------------------------------------------------
  async function poll() {
    try {
      const st = await api("/api/state");
      if (st.version !== S.version) { const prev = S; S = st; render(prev); }
    } catch (e) {
      if (!stoppedPolling) { stoppedPolling = true; toast("스튜디오와 연결이 끊겼습니다. 앱을 다시 열어 주세요.", "error"); }
      return;
    }
    setTimeout(poll, 700);
  }

  async function loadShot() {
    try {
      const r = await api("/api/shot?t=" + Date.now());
      const blob = await r.blob();
      const old = $("shot").src;
      $("shot").src = URL.createObjectURL(blob);
      if (old.startsWith("blob:")) URL.revokeObjectURL(old);
    } catch (e) { /* 아직 화면 없음 */ }
  }

  // ---- 그리기 --------------------------------------------------------------------
  let stage = 3;  // 결과 화면 안의 단계: 3 단계별 설정, 4 TEST 실행과 고치기, 5 완성
  function showStage() {
    document.querySelectorAll("#viewResult [data-st]").forEach((el) => { el.hidden = Number(el.dataset.st) !== stage; });
    if (stage === 5 && S.result) {
      const t = S.test, ok = t && !t.running && (t.ok || t.stopped);
      $("doneBox").innerHTML = ok
        ? (t.stopped ? "<b>제출 직전까지 TEST에 성공한 과제입니다.</b> 되돌릴 수 없는 버튼은 아직 실제로 눌러 보지 않았습니다. 아래 폴더를 A360에서 돌리면 됩니다. TEST 영상은 끝까지 성공한 TEST만 저장하므로 아직 없습니다."
                     : "<b>TEST 실행에 성공한 과제입니다.</b> 아래 폴더를 A360에서 돌리면 됩니다."
                       + ((t.videos || []).length ? " 폴더에 TEST 영상(" + esc(t.videos.join(", ")) + ")과 과제 설명서(과제_설명서.md)가 같이 있습니다." : " 폴더에 과제 설명서(과제_설명서.md)가 같이 있습니다."))
        : "<b>아직 TEST 실행에 성공하지 않았습니다.</b> 4. TEST 실행으로 돌아가 먼저 돌려 보는 것이 좋습니다.";
    }
  }
  async function goStage(n) {
    if (!S.result) return;
    if (n >= 4 && S.result.dirty) await cmd("save");  // 설정을 바꿨으면 코드에 먼저 넣는다
    stage = n;
    show("result");
    document.querySelector("#viewResult .col").scrollTop = 0;
  }
  function show(v) {
    view = v;
    showStage();
    for (const id of ["viewHome", "viewWork", "viewResult"]) $(id).hidden = id !== "view" + v[0].toUpperCase() + v.slice(1);
    renderFlow();
  }

  function render(prev) {
    const p = S.project;
    $("projName").textContent = p ? `${p.name} · ${p.mode === "record" ? "직접 해 보이기" : "말로 시키기"}${p.targets && p.targets.length > 1 ? " · 대상 " + p.targets.length + "개" : ""}` : "";
    $("btnNew").hidden = !p;
    $("busy").hidden = !S.busy;
    $("busyText").textContent = S.busy || "";
    document.querySelectorAll("button").forEach((b) => { if (!b.closest("dialog")) b.disabled = !!S.busy; });
    if (S.llm) { $("llmBadge").textContent = "LLM: " + S.llm; $("llmBadge").className = "badge ok"; }
    renderFlow();

    for (const n of S.notes || []) if (n.t > lastNote) { toast(n.text, n.kind); lastNote = n.t; }

    if (S.proposal) $("btnApply").disabled = $("btnApplyOnly").disabled = (S.proposal.errors || []).length > 0 || !!S.busy;
    if (!p) { show("home"); return; }
    if (S.result && (wantResult || !prev.result || prev.result.dir !== S.result.dir || prev.result.files?.["main.py"] !== S.result.files?.["main.py"])) {
      if (!prev.result || prev.result.dir !== S.result.dir) stage = 3;
      builtSteps = JSON.stringify(S.steps || []);
      wantResult = false;
      renderResult(); show("result");
    } else if (view === "home") {
      show("work");
    }
    if (JSON.stringify(S.test) !== JSON.stringify(prev.test)) renderTest();
    if (JSON.stringify(S.proposal) !== JSON.stringify(prev.proposal)) renderProposal();
    renderPaste2();
    if (S.result && prev.result && JSON.stringify(S.result) !== JSON.stringify(prev.result)) renderResult();
    if (S.result && JSON.stringify(S.excel) !== JSON.stringify(prev.excel)) renderResult();
    renderWork();
    if (S.shot_at && S.shot_at !== lastShot) { lastShot = S.shot_at; loadShot(); }
    renderFlow();
  }

  // 위쪽 진행 순서: 지금 어디에 있는지. 눌러서 그 단계로 갈 수 있다
  function renderFlow() {
    const has = typeof S !== "undefined" && S && S.project;
    const at = !has ? 1 : view === "result" ? stage : 2;
    document.querySelectorAll("#flow [data-flow]").forEach((el) => {
      const n = Number(el.dataset.flow);
      el.className = n < at ? "done" : n === at ? "on" : "";
      el.disabled = !!(has && S.busy) || (n === 1) || (n === 2 && !has) || (n >= 3 && !(has && S.result));
    });
    if (view === "result") showStage();
  }
  $("flow").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-flow]");
    if (!b || b.disabled) return;
    const n = Number(b.dataset.flow);
    if (n === 2) show("work"); else if (n >= 3) goStage(n);
  });

  let autoEls = "";
  let builtSteps = "";  // 지금 코드가 만들어질 때의 단계 (그 뒤로 단계가 바뀌었는지 보려고)
  function renderWork() {
    const rec = S.project.mode === "record";
    renderTargets(rec);
    const live = S.phase !== "done" || !S.result;  // 대상이 열려 있어 단계를 더 만들 수 있는지
    const recording = rec && S.phase === "recording";
    $("panelRecord").hidden = !recording;
    $("panelGuide").hidden = rec || !live;
    $("btnUndo").hidden = recording;
    $("workBar").hidden = recording;
    const stepsChanged = !S.result || S.result.dirty || JSON.stringify(S.steps || []) !== builtSteps;
    $("saveHint").textContent = !S.result ? "지금까지 만든 단계로 과제를 만들고 다음 화면으로 갑니다"
      : stepsChanged ? "바뀐 단계로 코드를 새로 만들고 다음 화면으로 갑니다 (이전 코드는 .studio/history에 남습니다)" : "단계가 그대로라 코드는 건드리지 않고 다음 화면으로 갑니다";
    $("panelClosed").hidden = rec ? recording : live;
    $("stepsTitle").textContent = recording ? "녹화된 조작" : "만든 단계";
    const list = $("stepList");
    if (recording) {
      list.className = "step-list live";
      list.innerHTML = (S.live || []).map((t, i) => `<li><span class="num">${i + 1}</span> ${esc(t)}</li>`).join("");
      $("stepsEmpty").hidden = (S.live || []).length > 0;
    } else {
      list.className = "step-list";
      renderSteps();
    }
    // 가운데 카드
    $("cardPlan").hidden = S.phase !== "planned" || !S.plan;
    $("cardConfirm").hidden = S.phase !== "executed";
    $("cardManual").hidden = S.phase !== "manual";
    $("cardPaste").hidden = S.phase !== "paste" || !S.paste || !!S.paste.purpose;
    if (S.phase === "planned" && S.plan) renderPlan();
    if (S.phase === "executed" && S.pending && document.activeElement !== $("stepName")) $("stepName").value = S.pending.name;
    if (S.phase === "executed" || S.phase === "manual") {
      const names = (S.steps || []).map((st) => st.name);
      const opts = `<option value="">맨 끝에 (보통)</option>` + names.map((n, i) => `<option value="s:${esc(n)}">${i + 1}. ${esc(n)} 뒤에</option>`).join("")
        + (names.length ? `<option value="@first">맨 앞에</option>` : "");
      for (const id of ["insertAt", "insertAt2"]) {
        if ($(id).dataset.key !== opts) { $(id).dataset.key = opts; $(id).innerHTML = opts; }
        $(id).closest("label").hidden = names.length < 2;
      }
    }
    if (S.phase === "executed") $("didList").innerHTML = ((S.pending && S.pending.did) || []).map((d) => `<li>${esc(d)}</li>`).join("");
    // 직접 고르기 목록은 말로 시키기에서만 쓴다. 화면이 바뀔 때마다 알아서 다시 불러온다
    $("elBox").hidden = rec || !live;
    const elsKey = [S.project.out, (S.steps || []).length, (S.targets || []).filter((t) => t.active).map((t) => t.name).join(), S.screen?.url, S.phase].join("|");
    if (!rec && live && $("elBox").open && S.phase === "guiding" && !S.busy && elsKey !== autoEls) { autoEls = elsKey; cmd("elements"); }
    // 읽어 둔 값: 넣을 글자 칸에서 고를 수 있게
    const names = [...new Set((S.steps || []).flatMap((st) => st.actions).map((a) => (/값 읽기: .*-> '([^']+)'/.exec(a) || [])[1]).filter(Boolean))];
    $("varList").innerHTML = names.map((n) => `<option value="{{var:${esc(n)}}}">읽어 둔 값 '${esc(n)}'</option>`).join("");
    $("varHint").hidden = !names.length;
    $("varHint").textContent = names.length ? `읽어 둔 값(${names.join(", ")})을 입력칸에 넣으려면 '넣을 글자' 칸을 눌러 목록에서 고르세요.` : "";
    if (S.phase === "paste" && S.paste && $("pasteQ").value !== S.paste.question) { $("pasteQ").value = S.paste.question; $("pasteA").value = ""; }
    // 지금 화면
    $("scrTitle").textContent = S.screen?.title || "";
    $("scrUrl").textContent = S.screen?.url || "";
    renderElements();
  }

  let stepsKey = "";
  function renderSteps() {
    const key = JSON.stringify(S.steps || []) + (S.phase || "");
    if (key === stepsKey) return;
    stepsKey = key;
    const list = $("stepList");
    list.className = "step-list";
    const n = (S.steps || []).length;
    list.innerHTML = (S.steps || []).map((s, i) => `<li data-step="${esc(s.name)}"><div class="sname"><span class="num">${i + 1}</span><span class="sn">${esc(s.name)}</span>
        <span class="sops"><button class="ghost xs" data-sop="up" title="위로" ${i === 0 ? "disabled" : ""}>▲</button><button class="ghost xs" data-sop="down" title="아래로" ${i === n - 1 ? "disabled" : ""}>▼</button><button class="ghost xs" data-sop="rename" title="이름 바꾸기">이름</button><button class="ghost xs" data-sop="drop" title="이 단계 빼기">빼기</button></span></div>
        <ul>${s.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></li>`).join("");
    $("stepsEmpty").hidden = n > 0;
  }

  let planKey = "";
  function renderPlan() {
    const key = JSON.stringify(S.plan);
    if (key === planKey) return;
    planKey = key;
    $("planSay").textContent = S.plan.say || "";
    $("planSay").hidden = !S.plan.say;
    $("planList").innerHTML = S.plan.desc.map((d) => `<li>${esc(d)}</li>`).join("");
    $("planNeeds").innerHTML = S.plan.needs.map((n) =>
      `<label>${esc(n.label)}<input data-need="${n.i}" type="${n.secret ? "password" : "text"}" autocomplete="off"></label>`).join("");
    setTimeout(() => ($("planNeeds").querySelector("input") || $("btnRun")).focus(), 0);
  }

  let elKey = "";
  function renderElements() {
    const f = $("elFilter").value.trim().toLowerCase();
    const els = (S.elements || []).filter((e) => !f || e.text.toLowerCase().includes(f));
    const key = f + "|" + JSON.stringify(S.elements) + "|" + S.project.mode;
    if (key === elKey) return;
    elKey = key;
    const rec = S.project.mode === "record";
    $("elList").innerHTML = els.slice(0, 200).map((e) => {
      const typing = e.role === "textbox" || e.tag === "textarea";
      const sel = e.role === "combobox" || e.tag === "select";
      const pw = e.text.includes("(비밀번호");
      let btns = "";
      if (!rec) {
        if (pw) btns = `<button class="ghost" data-act="secret" data-el="${e.idx}">비밀 값 넣기</button>`;
        else if (typing) btns = `<input data-val="${e.idx}" placeholder="넣을 글자" list="varList"><button class="ghost" data-act="fill" data-el="${e.idx}">입력</button><button class="ghost" data-act="read" data-el="${e.idx}">읽기</button>`;
        else if (sel) btns = `<input data-val="${e.idx}" placeholder="고를 항목"><button class="ghost" data-act="select" data-el="${e.idx}">선택</button>`;
        else btns = `<button class="ghost" data-act="click" data-el="${e.idx}">클릭</button><button class="ghost" data-act="read" data-el="${e.idx}">읽기</button>`;
      }
      return `<li><span class="t" title="${esc(e.text)}">${esc(e.text)}</span>${btns}</li>`;
    }).join("") || `<li class="muted">${f ? "찾는 글자가 들어간 요소가 없습니다." : "지금 화면에서 찾은 버튼이나 입력칸이 없습니다. 화면이 다 뜬 뒤 '다시 불러오기'를 눌러 보세요."}</li>`;
  }

  let chipsKey = "";
  function renderTargets(rec) {
    const ts = S.targets || [];
    // 계획을 보여 준 뒤나 실행 뒤 확인을 기다리는 동안에는 대상을 못 바꾼다 (엉뚱한 대상에서 실행되지 않게)
    const locked = ["planned", "executed", "manual", "paste"].includes(S.phase);
    $("btnAddTarget").hidden = S.phase === "done";
    $("btnAddTarget").disabled = locked;
    const key = JSON.stringify(ts) + rec + locked;
    if (key === chipsKey) return;
    chipsKey = key;
    $("targetChips").innerHTML = "";
    for (const t of ts) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (t.active ? " on" : "");
      b.dataset.name = t.name;
      b.title = t.where || "";
      b.textContent = (t.kind === "desktop" ? "▣ " : "◍ ") + t.name;
      b.disabled = locked && !t.active;
      $("targetChips").appendChild(b);
    }
  }

  function renderResult() {
    $("testHint").textContent = S.project && (S.project.targets || []).some((t) => t.kind === "desktop")
      ? "프로그램을 처음 화면으로 돌려 놓은 뒤 누르세요. 새 브라우저와 실제 프로그램에서 처음부터 한 단계씩 실행합니다. TEST용 계정은 저장하지 않습니다."
      : "새 브라우저로 처음부터 한 단계씩 실행합니다. TEST용 계정은 저장하지 않습니다.";
    const r = S.result;
    $("resDir").textContent = r.dir;
    $("resTodos").innerHTML = (r.todos || []).map((t) => `<li>확인 필요: ${esc(t)}</li>`).join("");
    $("fileTabs").innerHTML = Object.keys(r.files).map((n) => `<button data-file="${esc(n)}" class="${n === fileTab ? "on" : ""}">${esc(n)}</button>`).join("");
    $("fileView").textContent = r.files[fileTab] || "";
    const secKey = JSON.stringify(r.secrets || []);
    if ($("testSecrets").dataset.key !== secKey) $("testSecrets").dataset.key = secKey, $("testSecrets").innerHTML = (r.secrets || []).map((s) => `
      <label>${esc(s)} TEST 계정 ID<input data-sec="${esc(s)}" data-f="user" autocomplete="off"></label>
      <label>${esc(s)} TEST 비밀번호<input data-sec="${esc(s)}" data-f="password" type="password" autocomplete="off"></label>`).join("");
    $("sysName").textContent = (r.secrets || [])[0] || (S.project.system || "시스템 이름");
    $("cardRebuild").hidden = !r.dirty;
    renderPlanEdit();
    renderValues();
    renderTestInputs();
    showStage();
    if (document.activeElement !== $("taskDesc") && !$("taskDesc").value) $("taskDesc").value = S.description || "";
    renderTest();
    renderProposal();
  }

  function renderTest() {
    const t = S.test;
    const cls = (s) => (s.ok === null ? "run" : s.ok ? "ok" : "bad");
    const word = (s) => (s.ok === null ? "실행 중" : s.ok ? "성공" : "실패");
    const last = !t || t.running ? "" : t.stopped
      ? `<li class="ok"><b>제출 직전까지 성공</b><br>'${esc(t.stopped_at || "")}' 단계의 되돌릴 수 없는 버튼은 누르지 않고 멈췄습니다. 끝까지 해 보려면 위 체크를 켜고 다시 실행하세요.</li>`
      : `<li class="${t.ok ? "ok" : "bad"}"><b>${t.ok ? "TEST 실행 성공" : "TEST 실행 실패"}</b>${t.error ? "<br>" + esc(t.error) : ""}${
          t.ok && (t.videos || []).length ? "<br>이번 TEST의 브라우저 화면 영상을 과제 폴더에 저장했습니다: " + esc(t.videos.join(", ")) : ""}</li>`;
    $("testList").innerHTML = !t ? "" :
      t.steps.map((s) => `<li class="${cls(s)}">${word(s)} · ${esc(s.name)}${s.error ? "<br>" + esc(s.error) : ""}</li>`).join("") + last;
    $("btnRepair").hidden = !(t && t.can_repair);
    const failed = !!(t && !t.running && !t.ok && t.cause);
    $("failBox").hidden = !failed;
    if (failed) {
      $("failCause").textContent = (t.failed_step ? `'${t.failed_step}' 단계: ` : "") + t.cause;
      $("failHint").textContent = t.hint || "";
      $("failShot").hidden = !t.shot;
      if (t.shot && $("failShot").dataset.at !== String(t.shot)) {
        $("failShot").dataset.at = String(t.shot);
        api("/api/fail_shot?t=" + t.shot).then((r) => r.blob()).then((b) => { $("failShot").src = URL.createObjectURL(b); }).catch(() => { $("failShot").hidden = true; });
      }
    }
    const res = t && !t.running && t.ok && t.result ? t.result : null;
    $("testResult").hidden = !res;
    if (res) $("testResult").textContent = "돌려준 결과 (bot이 받는 값)\n" + JSON.stringify(res, null, 2);
  }

  // ---- 값 정하기 -------------------------------------------------------------------
  const SRC_LABEL = { input: "실행 때 받는 값", fixed: "고정값", "var": "화면에서 읽은 값", row: "엑셀 열", secret: "비밀 값" };
  let valuesKey = "";
  function renderValues() {
    const r = S.result;
    const cols = (S.excel && S.excel.columns) || [];
    const key = JSON.stringify([r.actions, r.vars, cols]);
    if (key === valuesKey) return;
    valuesKey = key;
    const rows = r.actions || [];
    const byGroup = {};
    rows.forEach((a) => {
      let ctl = "", sub = "";
      if (a.do === "click") {
        ctl = `<label class="check-line"><input type="checkbox" data-crit="${esc(a.id)}" ${a.critical ? "checked" : ""}> 되돌릴 수 없는 버튼 <small>TEST 실행 때 누르기 직전에 멈춥니다</small></label>`;
      } else if (a.do === "read") {
        ctl = `<input data-var="${esc(a.id)}" value="${esc(a.var || "")}" placeholder="이름 (예: 금액)" title="읽은 값의 이름. bot에 돌려주는 결과의 이름이기도 합니다">
          <select data-what="${esc(a.id)}"><option value="text" ${a.what !== "table" && !a.match ? "selected" : ""}>글자 (누른 자리)</option><option value="row" ${a.what !== "table" && a.match ? "selected" : ""}>표에서 줄을 찾아서</option><option value="table" ${a.what === "table" ? "selected" : ""}>표 전체</option></select>`;
        if (a.what !== "table" && a.match) {
          const ms = a.match.src || {}, mt = ms.type || "input";
          const pool = mt === "var" ? (r.vars || []) : mt === "row" ? cols : null;
          sub = `<div class="vrow sub" data-mid="${esc(a.id)}"><span class="vt">└ 어느 줄을 읽을까요?</span><span class="vc">
            <input data-mcol value="${esc(a.match.col || "")}" placeholder="기준 열 제목 (예: 문서번호)" title="표의 열 제목 글자, 또는 왼쪽부터 몇 번째 열인지 숫자">
            <select data-msrc>${["input", "fixed", "var", "row"].map((k) => `<option value="${k}" ${k === mt ? "selected" : ""}>${SRC_LABEL[k]}</option>`).join("")}</select>
            ${pool && pool.length ? `<select data-mname><option value="">(고르기)</option>${pool.map((v) => `<option ${v === ms.name ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`
              : mt === "fixed" ? `<input data-mval value="${esc(ms.value ?? "")}" placeholder="찾을 값">`
              : `<input data-mname value="${esc(ms.name || "")}" placeholder="${mt === "input" ? "입력 이름 (비우면 match_value)" : "이름"}">`}</span></div>`;
        }
      } else if (["fill", "select", "upload"].includes(a.do)) {
        const t = (a.src && a.src.type) || "input";
        const opts = Object.keys(SRC_LABEL).filter((k) => a.do !== "upload" || k !== "secret")
          .map((k) => `<option value="${k}" ${k === t ? "selected" : ""}>${SRC_LABEL[k]}</option>`).join("");
        let extra = "";
        if (t === "fixed") extra = `<input data-srcval="${esc(a.id)}" value="${esc(a.src.value ?? a.value ?? "")}" placeholder="항상 넣을 값">`;
        else if (t === "var") extra = `<select data-srcname="${esc(a.id)}"><option value="">(읽은 값 고르기)</option>${(r.vars || []).map((v) => `<option ${v === a.src.name ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`;
        else if (t === "row") extra = cols.length
          ? `<select data-srcname="${esc(a.id)}"><option value="">(열 고르기)</option>${cols.map((v) => `<option ${v === a.src.name ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`
          : `<input data-srcname="${esc(a.id)}" value="${esc(a.src.name || "")}" placeholder="열 제목 (아래에서 엑셀 파일의 제목 줄을 읽으면 고를 수 있습니다)">`;
        else if (t === "input") extra = `<input data-srcname="${esc(a.id)}" value="${esc(a.src.name || "")}" placeholder="bot이 넘겨줄 값의 이름 (영어, 비우면 자동)" pattern="[A-Za-z_][A-Za-z0-9_]*" title="A360 bot이 이 이름으로 값을 넘겨줍니다 (영어)">`;
        ctl = `<select data-src="${esc(a.id)}">${opts}</select>${extra}`;
      }
      (byGroup[a.group] = byGroup[a.group] || []).push(`<div class="vrow" data-id="${esc(a.id)}"><span class="vt" title="${esc(a.text)}">${esc(a.text)}</span><span class="vc">${ctl}</span></div>${sub}`);
    });
    document.querySelectorAll("#stepRules [data-vals]").forEach((box) => { box.innerHTML = (byGroup[box.dataset.vals] || []).join("") || `<p class="muted small">이 단계에는 조작이 없습니다.</p>`; });
  }
  function sendSrc(id) {
    const row = [...document.querySelectorAll("#valueRows .vrow")].find((x) => x.dataset.id === id);
    if (!row) return;
    const type = row.querySelector("select[data-src]").value;
    const name = row.querySelector("[data-srcname]")?.value.trim() || "";
    const value = row.querySelector("[data-srcval]")?.value ?? "";
    const a = (S.result.actions || []).find((x) => x.id === id) || {};
    const typeChanged = type !== ((a.src && a.src.type) || "input");
    if (!typeChanged && (type === "var" || type === "row") && !name) return;
    if (typeChanged && (type === "var" || type === "row")) {
      // 종류만 먼저 바꾸면 이름을 고를 칸이 없다: 고를 수 있는 것이 하나면 그것으로, 아니면 칸만 보여 준다
      const pool = type === "var" ? (S.result.vars || []) : ((S.excel && S.excel.columns) || []);
      if (pool.length === 1) return cmd("set_edit", { id, src: { type, name: pool[0] } });
      a.src = { type, name: "" }; valuesKey = ""; renderValues(); return;
    }
    cmd("set_edit", { id, src: { type, name: typeChanged ? "" : name, value: type === "fixed" ? (typeChanged ? (a.value ?? "") : value) : undefined } });
  }
  $("valueRows").addEventListener("change", (ev) => {
    const t = ev.target;
    if (!t.closest(".vrow")) return;  // 조건, 반복, 실패 처리 칸은 아래에서 따로 받는다
    if (t.dataset.crit) cmd("set_edit", { id: t.dataset.crit, critical: t.checked });
    else if (t.dataset.var) cmd("set_edit", { id: t.dataset.var, var: t.value.trim() });
    else if (t.dataset.what) {
      if (t.value === "row") cmd("set_edit", { id: t.dataset.what, what: "text", match: { col: "1", src: { type: "input" } } });
      else cmd("set_edit", { id: t.dataset.what, what: t.value, match: null });
    } else if (t.closest("[data-mid]")) {
      const row = t.closest("[data-mid]"), type = row.querySelector("[data-msrc]").value;
      const src = { type };
      if (!t.matches("[data-msrc]")) {
        src.name = row.querySelector("[data-mname]")?.value.trim() || "";
        src.value = row.querySelector("[data-mval]")?.value ?? "";
      }
      cmd("set_edit", { id: row.dataset.mid, match: { col: row.querySelector("[data-mcol]").value.trim() || "1", src } });
    }
    else if (t.dataset.src || t.dataset.srcname || t.dataset.srcval) sendSrc(t.dataset.src || t.dataset.srcname || t.dataset.srcval);
  });

  // ---- 단계마다 정하기: 언제 진행하나, 반복하나, 문제가 생기면 --------------------------
  let planEditKey = "";
  const OPS = { eq: "같을 때", ne: "다를 때", contains: "들어 있을 때", ge: "이상일 때 (숫자)", le: "이하일 때 (숫자)" };
  const sel = (attr, opts, cur) => `<select ${attr}>${opts.map(([v, t]) => `<option value="${esc(v)}" ${String(v) === String(cur ?? "") ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
  function loopRange(r) {
    const lp = (r.plan || {}).loop || {}, g = r.groups || [];
    const i = g.indexOf(lp.from);
    if (i < 0) return [-1, -1];
    return [i, Math.max(i, g.indexOf(lp.to || lp.from))];
  }
  function ruleSummary(r, g, i) {
    const plan = r.plan || {}, c = (plan.conds || {})[g], e = (plan.errors || {})[g], [li, lj] = loopRange(r);
    const out = [];
    if (c) out.push("조건");
    if (i === li) out.push("반복 시작"); else if (i > li && i <= lj) out.push("반복 안");
    if (e) out.push(e.retries ? `다시 시도 ${e.retries}번` : "실패 처리");
    return out.join(" · ");
  }
  function renderPlanEdit() {
    const r = S.result, plan = r.plan || {}, lp = plan.loop || {};
    const key = JSON.stringify([r.groups, plan, r.keys, r.vars, r.actions, S.excel]);
    if (key === planEditKey) return;
    planEditKey = key;
    if (document.activeElement !== $("loopPath")) $("loopPath").value = (S.excel && S.excel.path) || lp.sample || $("loopPath").value || "";
    $("loopCols").textContent = S.excel ? (S.excel.error ? "읽지 못했습니다: " + S.excel.error
      : (S.excel.file ? `지금 맞는 가장 최근 파일: ${S.excel.file} · ` : "") + "열: " + (S.excel.columns || []).join(", ")) : "";
    const groups = r.groups || [], conds = plan.conds || {}, errs = plan.errors || {}, [li, lj] = loopRange(r);
    const closed = new Set([...document.querySelectorAll("#stepRules details:not([open])")].map((d) => d.dataset.group));
    const keyOpts = [["", "(요소 고르기)"]].concat((r.keys || []).map((k) => [k.key, `${k.text} · ${k.key}`]));
    const varOpts = [["", "(읽은 값 고르기)"]].concat((r.vars || []).map((v) => [v, v]));
    $("stepRules").innerHTML = groups.map((g, i) => {
      const c = conds[g] || {}, e = errs[g] || {}, inLoop = i >= li && i <= lj && li >= 0;
      const crit = (r.actions || []).some((a) => a.group === g && a.critical);
      const elseOpts = [["skip", "이 단계만 건너뛰기"], ["stop", "과제를 멈추기 (업무 오류)"]].concat(inLoop ? [["next", "이 건은 그만두고 다음 건으로"]] : []);
      const actOpts = [["stop", "멈춤"], ["skip", "이 단계만 건너뜀"]].concat(inLoop ? [["next", "이 건은 그만두고 다음 건으로"]] : []);
      let loopQ;
      if (i > li && i <= lj) loopQ = `<span class="muted small">'${esc(lp.from)}' 단계에서 시작한 반복 안에 있습니다.</span>`;
      else loopQ = sel("data-loop", [["", "한 번만"], ["rows", "여러 건을 하나씩 (엑셀 줄마다)"]], i === li ? "rows" : "") +
        `<span data-loopbox ${i === li ? "" : "hidden"}>이 단계부터 ${sel("data-loopto", groups.slice(i).map((x) => [x, x]), lp.to || lp.from)} 까지 묶어서, 한 번에 최대
         <input data-loopmax type="number" min="0" max="100000" value="${esc(i === li ? lp.max || "" : "")}" placeholder="전부"> 건</span>`;
      return `<details class="stepq" data-group="${esc(g)}" ${closed.has(g) ? "" : "open"}>
        <summary><b>${i + 1}. ${esc(g)}</b> <small>${esc(ruleSummary(r, g, i))}</small></summary>
        <div class="q"><b>이 단계에서 하는 일과 넣는 값</b>
          <div class="vals" data-vals="${esc(g)}"></div></div>
        <div class="q"><b>언제 진행하나요?</b><div class="qa">
          ${sel("data-when", [["", "항상"], ["value", "읽은 값이 조건에 맞을 때만"], ["exists", "이 요소가 보일 때만"], ["missing", "이 요소가 안 보일 때만"]], c.when)}
          <span data-keybox ${c.when === "exists" || c.when === "missing" ? "" : "hidden"}>${sel("data-key", keyOpts, c.key)}</span>
          <span data-valbox ${c.when === "value" ? "" : "hidden"}>${sel("data-var", varOpts, c.var)} 이(가)
            <input data-val value="${esc(c.value ?? "")}" placeholder="비교할 값 (예: PASS)"> ${sel("data-op", Object.entries(OPS), c.op || "eq")}</span>
          <span data-elsebox ${c.when ? "" : "hidden"}>아니면 ${sel("data-else", elseOpts, c.else || "skip")}</span></div></div>
        <div class="q"><b>반복하나요?</b><div class="qa">${loopQ}</div></div>
        <div class="q"><b>문제가 생기면?</b><div class="qa">다시 시도 ${sel("data-retries", [0, 1, 2, 3].map((n) => [n, n + "번"]), e.retries || 0)}
          그래도 안 되면 ${sel("data-action", actOpts, e.action || "stop")}
          ${crit && e.retries ? `<span class="warn-line">이 단계에는 되돌릴 수 없는 버튼이 있습니다. 다시 시도하면 같은 제출이 두 번 될 수 있습니다.</span>` : ""}</div></div>
      </details>`;
    }).join("") || `<p class="muted">단계가 없습니다.</p>`;
    valuesKey = "";  // 단계 칸을 새로 그렸으니 그 안의 값 줄도 다시 채운다
    // 과제 설명과 성공 기준
    const d = plan.done || {}, webs = ((S.project && S.project.targets) || []).filter((t) => t.kind === "web");
    const fill = (id, opts, v) => { $(id).innerHTML = opts.map(([a, b]) => `<option value="${esc(a)}" ${String(a) === String(v ?? "") ? "selected" : ""}>${esc(b)}</option>`).join(""); };
    fill("doneTarget", webs.map((t) => [t.name, t.name + " 화면에"]), d.target || (webs[webs.length - 1] || {}).name);
    $("doneTarget").hidden = webs.length < 2;
    fill("doneKey", keyOpts, d.key);
    fill("doneVar", varOpts, d.var);
    fill("doneOp", Object.entries(OPS), d.op || "eq");
    $("doneWhen").value = d.when || "";
    if (document.activeElement !== $("doneText")) $("doneText").value = d.when === "text" ? d.text || "" : $("doneText").value;
    if (document.activeElement !== $("doneVal")) $("doneVal").value = d.when === "value" ? d.value ?? "" : $("doneVal").value;
    if (document.activeElement !== $("aboutText")) $("aboutText").value = plan.about || "";
    showDone();
  }
  function showDone() {
    document.querySelectorAll("#doneBox2 [data-d]").forEach((el) => { el.hidden = el.dataset.d !== $("doneWhen").value; });
  }
  $("cardDone").addEventListener("change", (ev) => {
    if (ev.target.id === "aboutText") return cmd("set_plan", { about: $("aboutText").value });
    showDone();
    const when = $("doneWhen").value;
    if (!when) return cmd("set_plan", { done: null });
    if (when === "text") { if ($("doneText").value.trim()) cmd("set_plan", { done: { when, text: $("doneText").value, target: $("doneTarget").value } }); }
    else if (when === "exists") { if ($("doneKey").value) cmd("set_plan", { done: { when, key: $("doneKey").value } }); }
    else if ($("doneVar").value) cmd("set_plan", { done: { when, var: $("doneVar").value, op: $("doneOp").value, value: $("doneVal").value } });
  });
  $("btnHeaders").onclick = () => cmd("excel_headers", { path: $("loopPath").value });
  $("stepRules").addEventListener("change", (ev) => {
    const box = ev.target.closest("details.stepq");
    if (!box || ev.target.closest(".vrow")) return;  // 값 정하기 줄은 위에서 따로 받는다
    const g = box.dataset.group, q = (s) => box.querySelector(s), plan = S.result.plan || {};
    const t = ev.target;
    if (t.matches("[data-loop],[data-loopto],[data-loopmax]")) {
      if (!q("[data-loop]").value) return cmd("set_plan", { loop: null });
      const path = $("loopPath").value.trim().replace(/^"|"$/g, "");
      if (!path) {
        q("[data-loop]").value = "";
        $("loopPath").focus();
        $("loopPath").scrollIntoView({ block: "center" });
        return toast("먼저 아래 '반복에 쓸 엑셀 또는 CSV 파일'에 파일 경로를 넣어 주세요", "error");
      }
      q("[data-loopbox]").hidden = false;
      cmd("set_plan", { loop: { from: g, to: q("[data-loopto]").value || g, input: "excel_path", sample: path, max: parseInt(q("[data-loopmax]").value, 10) || 0 } });
      if (!S.excel) cmd("excel_headers", { path });
      return;
    }
    if (t.matches("[data-retries],[data-action]")) {
      const errors = Object.assign({}, plan.errors || {});
      errors[g] = { retries: parseInt(q("[data-retries]").value, 10) || 0, action: q("[data-action]").value };
      return cmd("set_plan", { errors });
    }
    const when = q("[data-when]").value;
    q("[data-keybox]").hidden = !(when === "exists" || when === "missing");
    q("[data-valbox]").hidden = when !== "value";
    q("[data-elsebox]").hidden = !when;
    const conds = Object.assign({}, plan.conds || {});
    if (!when) delete conds[g];
    else if (when === "value") {
      if (!q("[data-var]").value) return;  // 읽은 값을 고를 때까지 기다린다
      conds[g] = { when, var: q("[data-var]").value, op: q("[data-op]").value, value: q("[data-val]").value, else: q("[data-else]").value };
    } else {
      if (!q("[data-key]").value) return;
      conds[g] = { when, key: q("[data-key]").value, else: q("[data-else]").value };
    }
    cmd("set_plan", { conds });
  });

  // ---- TEST 입력값 -----------------------------------------------------------------
  function renderTestInputs() {
    const inputs = S.result.inputs || {};
    const key = JSON.stringify([Object.keys(inputs), S.result.input_labels]);
    const box = $("testInputs");
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.innerHTML = Object.keys(inputs).map((k) =>
      `<label>${esc((S.result.input_labels || {})[k] || k)} <small>TEST에 쓸 값 · 입력 이름 ${esc(k)}</small><input data-inp="${esc(k)}" value="${esc(inputs[k])}" autocomplete="off"></label>`).join("");
  }
  const testInputs = () => {
    const out = {};
    document.querySelectorAll("#testInputs input[data-inp]").forEach((i) => (out[i.dataset.inp] = i.value));
    return out;
  };
  const testBody = () => ({ secrets: testSecrets(), inputs: testInputs(), real: $("testReal").checked });

  let propView = "diff";
  function renderProposal() {
    const p = S.proposal;
    $("propBox").hidden = !p;
    $("filesBox").hidden = !!p;
    if (!p) return;
    $("propTitle").textContent = p.kind === "draft" ? "LLM이 쓴 초안" : "LLM이 고친 코드";
    $("propNotes").textContent = p.notes || "";
    $("propQs").innerHTML = (p.questions || []).map((q) => `<li>LLM 질문: ${esc(q)}</li>`).join("");
    $("propErrs").innerHTML = (p.errors || []).map((e) => `<li>막힘: ${esc(e)}</li>`).join("");
    $("propWarns").innerHTML = (p.warns || []).map((e) => `<li>주의: ${esc(e)}</li>`).join("") +
      (p.new_selectors || []).map((k) => `<li>새 셀렉터: ${esc(k)}</li>`).join("");
    $("btnApply").disabled = $("btnApplyOnly").disabled = (p.errors || []).length > 0 || !!S.busy;
    document.querySelectorAll("#propTabs button").forEach((b) => b.classList.toggle("on", b.dataset.pv === propView));
    if (propView === "code") $("propView").textContent = p.code;
    else $("propView").innerHTML = (p.diff || "(바뀐 곳 없음)").split("\n").map((l) =>
      `<span class="${l.startsWith("@@") ? "hunk" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : ""}">${esc(l)}</span>`).join("\n");
  }

  function renderPaste2() {
    const on = S.phase === "paste" && S.paste && !!S.paste.purpose;
    $("cardPaste2").hidden = !on;
    if (on && $("pasteQ2").value !== S.paste.question) { $("pasteQ2").value = S.paste.question; $("pasteA2").value = ""; }
  }

  // ---- 버튼 ----------------------------------------------------------------------
  let startMode = "guide";
  document.querySelectorAll(".mode").forEach((b) => b.addEventListener("click", () => (startMode = b.dataset.mode)));
  $("startForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const fd = new FormData($("startForm"));
    lastShot = 0;
    const targets = [...document.querySelectorAll("#targetRows .trow")].map((r) => ({
      kind: r.dataset.kind, name: r.querySelector(".t-name").value.trim(),
      [r.dataset.kind === "desktop" ? "path" : "url"]: r.querySelector(".t-where").value.trim() }));
    cmd("start", { name: fd.get("name"), out: fd.get("out"), mode: startMode, targets });
    show("work");
  });

  // 대상 목록 (사이트, 프로그램). 첫 줄은 지울 수 없다
  function addTargetRow(kind) {
    const first = !document.querySelector("#targetRows .trow");
    const row = document.createElement("div");
    row.className = "trow";
    row.dataset.kind = kind;
    const desk = kind === "desktop";
    row.innerHTML = `<span class="t-kind">${desk ? "프로그램" : "사이트"}</span>
      <input class="t-name" ${first ? 'name="system"' : ""} placeholder="${desk ? "이름 (예: SAP)" : "이름 (예: ERP)"}" pattern="[A-Za-z][A-Za-z0-9_\\-]*" title="영어로 시작하는 영어, 숫자, _">
      <input class="t-where" ${first ? 'name="url"' : ""} placeholder="${desk ? "C:\\Program Files\\...\\app.exe" : "https://..."}" required>
      <button type="button" class="ghost sm t-del" title="이 대상 빼기" ${first ? "hidden" : ""}>빼기</button>`;
    row.querySelector(".t-del").onclick = () => row.remove();
    $("targetRows").appendChild(row);
    if (!first) row.querySelector(".t-name").focus();
  }
  $("btnAddWeb").onclick = () => addTargetRow("web");
  $("btnAddDesk").onclick = () => addTargetRow("desktop");
  addTargetRow("web");

  // 작업 화면의 대상: 누르면 그 대상으로 바꾼다 (말로 시키기). 녹화 중에는 마지막으로 만진 대상이 표시된다
  $("targetChips").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-name]");
    if (b && S.project.mode !== "record") cmd("use_target", { name: b.dataset.name });
  });
  $("btnAddTarget").onclick = () => { $("addTargetForm").hidden = !$("addTargetForm").hidden; };
  $("btnAddTargetCancel").onclick = () => { $("addTargetForm").hidden = true; };
  $("addTargetForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = ev.target.elements;
    const kind = f.kind.value;
    cmd("add_target", { kind, name: f.name.value.trim(), [kind === "desktop" ? "path" : "url"]: f.where.value.trim() });
    ev.target.reset();
    ev.target.hidden = true;
  });

  $("btnRecDone").onclick = () => cmd("save");
  $("askForm").addEventListener("submit", (ev) => { ev.preventDefault(); sendAsk(); });
  $("askText").addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); sendAsk(); } });
  function sendAsk() {
    const t = $("askText").value.trim();
    if (!t) return;
    cmd("instruct", { text: t });
    $("askText").value = "";
  }
  $("btnRun").onclick = () => {
    const values = {};
    $("planNeeds").querySelectorAll("input[data-need]").forEach((i) => (values[i.dataset.need] = i.value));
    planKey = "";
    cmd("run_plan", { values });
  };
  $("btnCancelPlan").onclick = () => { planKey = ""; cmd("cancel_plan"); };
  const insertAfter = (id) => { const v = $(id).value; return v === "@first" ? { after: "" } : v.startsWith("s:") ? { after: v.slice(2) } : {}; };
  $("btnYes").onclick = () => cmd("confirm", Object.assign({ ok: true, name: $("stepName").value }, insertAfter("insertAt")));
  $("btnNo").onclick = () => cmd("confirm", { ok: false });
  $("btnManual").onclick = () => cmd("manual");
  $("btnManualYes").onclick = () => cmd("confirm", Object.assign({ ok: true, name: $("manualName").value }, insertAfter("insertAt2")));
  $("btnManualNo").onclick = () => cmd("confirm", { ok: false });
  $("btnCopyQ").onclick = async () => {
    try { await navigator.clipboard.writeText($("pasteQ").value); toast("질문을 복사했습니다"); }
    catch (e) { $("pasteQ").select(); document.execCommand("copy"); toast("질문을 복사했습니다"); }
  };
  $("btnPasteSend").onclick = () => cmd("paste_answer", { answer: $("pasteA").value });
  $("btnPasteCancel").onclick = () => cmd("cancel_plan");
  $("btnUndo").onclick = () => cmd("undo");
  $("btnSave").onclick = () => {
    const changed = !S.result || S.result.dirty || JSON.stringify(S.steps || []) !== builtSteps;
    stage = 3;
    if (changed) { wantResult = true; cmd("save"); } else show("result");
  };
  $("btnShot").onclick = () => cmd("shot");
  $("btnEls").onclick = () => cmd("elements");
  $("elBox").addEventListener("toggle", () => { if ($("elBox").open) render(); });
  $("elFilter").addEventListener("input", () => renderElements());
  $("elList").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-act]");
    if (!b) return;
    const el = Number(b.dataset.el), act = b.dataset.act;
    const val = $("elList").querySelector(`input[data-val="${el}"]`)?.value || "";
    if (act === "read") {
      const row = b.closest("li");
      let box = row.querySelector(".read-name");
      if (!box) {  // 먼저 이름을 묻는다: 이 이름으로 다른 칸에 넣거나 bot에 돌려준다
        row.insertAdjacentHTML("beforeend", `<span class="read-name"><input placeholder="읽은 값에 붙일 이름 (예: 금액)"><button class="primary xs" data-act="read" data-el="${el}">읽기</button></span>`);
        row.querySelector(".read-name input").focus();
        return;
      }
      const name = box.querySelector("input").value.trim();
      if (!name) { box.querySelector("input").focus(); return toast("읽은 값에 붙일 이름을 적어 주세요 (예: 금액, 결과)", "error"); }
      cmd("direct", { do: "read", el, name });
    }
    else if (act === "secret") cmd("direct", { do: "fill", el, secret: true });
    else cmd("direct", { do: act, el, value: val });
  });
  $("btnNew").onclick = () => { if (confirm("지금 과제를 닫고 새 과제를 시작할까요? '다음: 단계별 설정'을 누르지 않은 단계는 사라집니다.")) { cmd("close"); show("home"); } };
  $("fileTabs").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-file]");
    if (b) { fileTab = b.dataset.file; renderResult(); }
  });
  $("btnTest").onclick = () => cmd("test", testBody());
  $("stepList").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-sop]");
    if (!b) return;
    const li = b.closest("li[data-step]"), name = li.dataset.step, op = b.dataset.sop;
    if (op === "rename") {
      const sn = li.querySelector(".sn");
      const inp = document.createElement("input");
      inp.value = name; inp.className = "rename";
      sn.replaceWith(inp); inp.focus(); inp.select();
      const done = (ok) => { stepsKey = ""; if (ok && inp.value.trim() && inp.value.trim() !== name) cmd("step_op", { op: "rename", name, new: inp.value.trim() }); else renderSteps(); };
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); done(true); } else if (e.key === "Escape") done(false); });
      inp.addEventListener("blur", () => done(true), { once: true });
      return;
    }
    cmd("step_op", { op, name });
  });
  $("openForm").addEventListener("submit", (ev) => { ev.preventDefault(); lastShot = 0; wantResult = true; cmd("open", { dir: ev.target.elements.dir.value }); });
  $("btnResume").onclick = async () => { await cmd("resume"); show("work"); };
  $("btnDraft").onclick = () => cmd("draft", { description: $("taskDesc").value });
  $("btnRepair").onclick = () => cmd("repair");
  $("propTabs").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-pv]");
    if (b) { propView = b.dataset.pv; renderProposal(); }
  });
  const testSecrets = () => {
    const secrets = {};
    document.querySelectorAll("#testSecrets input[data-sec]").forEach((i) => {
      (secrets[i.dataset.sec] = secrets[i.dataset.sec] || {})[i.dataset.f] = i.value;
    });
    return secrets;
  };
  $("btnApply").onclick = async () => { await cmd("apply_proposal"); cmd("test", testBody()); };
  $("btnApplyOnly").onclick = () => cmd("apply_proposal");
  $("btnDiscard").onclick = () => cmd("discard_proposal");
  $("btnCopyQ2").onclick = async () => {
    try { await navigator.clipboard.writeText($("pasteQ2").value); toast("질문을 복사했습니다"); }
    catch (e) { $("pasteQ2").select(); document.execCommand("copy"); toast("질문을 복사했습니다"); }
  };
  $("btnPasteSend2").onclick = () => cmd("paste_answer", { answer: $("pasteA2").value });
  $("btnPasteCancel2").onclick = () => cmd("cancel_plan");
  $("btnFolder").onclick = () => api("/api/open_folder", {}).catch((e) => toast(e.message, "error"));
  $("btnBackWork").onclick = () => show("work");
  $("btnToTest").onclick = () => goStage(4);
  $("viewResult").addEventListener("click", (ev) => { const b = ev.target.closest("button[data-go]"); if (b) goStage(Number(b.dataset.go)); });

  // ---- 허용 주소 ------------------------------------------------------------------
  $("btnHosts").onclick = async () => {
    const r = await api("/api/hosts");
    $("hostsText").value = (r.hosts || []).join("\n");
    $("hostsPath").textContent = "저장 위치: " + r.path;
    $("dlgHosts").showModal();
  };
  $("btnHostsSave").onclick = async () => {
    try {
      const hosts = $("hostsText").value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
      const r = await api("/api/hosts", { hosts });
      toast(`허용 주소 ${r.hosts.length}개를 저장했습니다`);
      $("dlgHosts").close();
    } catch (e) { toast(e.message, "error"); }
  };

  // ---- LLM 설정 -------------------------------------------------------------------
  const CFG_FIELDS = ["inhouse.url", "inhouse.model", "inhouse.key_env", "inhouse.system_name", "inhouse.user_id", "inhouse.user_type", "api.base_url", "api.model", "api.api_key_env", "claude.cmd", "claude.model", "opencode.cmd", "opencode.model", "llm"];
  $("btnSettings").onclick = async () => {
    const r = await api("/api/config");
    const f = $("settingsForm");
    for (const name of CFG_FIELDS) {
      const [a, b] = name.split(".");
      f.elements[name].value = (b ? (r.config[a] || {})[b] : r.config[a]) || (name === "llm" ? "auto" : "");
    }
    $("foundLine").textContent = "이 PC에서 찾은 것: " + (r.found.length ? r.found.join(", ") : "없음 (채팅창 붙여 넣기로 동작)");
    $("cfgPath").textContent = "설정 파일: " + (r.path || r.save_path + " (아직 없음)");
    $("checkOut").innerHTML = "";
    $("dlgSettings").showModal();
  };
  function readCfg() {
    const f = $("settingsForm"), cfg = {};
    for (const name of CFG_FIELDS) {
      const v = f.elements[name].value.trim();
      const [a, b] = name.split(".");
      if (!b) { if (v) cfg[a] = v; continue; }
      if (v) (cfg[a] = cfg[a] || {})[b] = v;
    }
    return cfg;
  }
  async function runCheck() {
    $("checkOut").innerHTML = '<div class="muted">연결을 TEST하는 중... (최대 몇 분)</div>';
    await cmd("llm_check");
    const until = Date.now() + 600000;
    const before = JSON.stringify(S.llm_check);
    const wait = () => {
      if (JSON.stringify(S.llm_check) !== before && S.llm_check) {
        const res = S.llm_check.results;
        $("checkOut").innerHTML = res.length ? res.map((x) => `<div class="${x.ok ? "ok" : "bad"}"><b>${esc(x.name)}</b> ${x.ok ? "연결됨" : "실패"}: ${esc(x.detail)}</div>`).join("")
          : '<div class="bad">자동으로 연결되는 LLM이 없습니다. 말로 지시할 때 채팅창 붙여 넣기 방식으로 동작합니다.</div>';
        const ok = res.find((x) => x.ok);
        $("llmBadge").textContent = ok ? "LLM: " + ok.name : "LLM: 붙여 넣기";
        $("llmBadge").className = "badge " + (ok ? "ok" : "bad");
      } else if (Date.now() < until) setTimeout(wait, 500);
    };
    wait();
  }
  $("btnCfgSave").onclick = async () => {
    try { const r = await api("/api/config", { config: readCfg() }); $("cfgPath").textContent = "설정 파일: " + r.path; runCheck(); }
    catch (e) { toast(e.message, "error"); }
  };
  $("btnCfgCheck").onclick = runCheck;

  poll();
})();
