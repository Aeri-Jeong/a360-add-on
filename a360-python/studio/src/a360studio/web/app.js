// A360 스튜디오 화면. 서버(엔진)에 명령을 보내고, 0.7초마다 상태를 받아 그린다.
(() => {
  const TOKEN = window.STUDIO_TOKEN;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let S = { version: -1 };
  let lastNote = 0, lastShot = 0, view = "home", fileTab = "main.py", stoppedPolling = false;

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
  function show(v) {
    view = v;
    for (const id of ["viewHome", "viewWork", "viewResult"]) $(id).hidden = id !== "view" + v[0].toUpperCase() + v.slice(1);
  }

  function render(prev) {
    const p = S.project;
    $("projName").textContent = p ? `${p.name} · ${p.mode === "record" ? "시연 녹화" : "말로 지시하기"}` : "";
    $("btnNew").hidden = !p;
    $("busy").hidden = !S.busy;
    $("busyText").textContent = S.busy || "";
    document.querySelectorAll("button").forEach((b) => { if (!b.closest("dialog")) b.disabled = !!S.busy; });
    if (S.llm) { $("llmBadge").textContent = "LLM: " + S.llm; $("llmBadge").className = "badge ok"; }

    for (const n of S.notes || []) if (n.t > lastNote) { toast(n.text, n.kind); lastNote = n.t; }

    if (!p) { show("home"); return; }
    if (S.result && (!prev.result || prev.result.dir !== S.result.dir || prev.result.files?.["main.py"] !== S.result.files?.["main.py"])) {
      renderResult(); show("result");
    } else if (view === "home") {
      show("work");
    }
    if (S.test !== prev.test) renderTest();
    renderWork();
    if (S.shot_at && S.shot_at !== lastShot) { lastShot = S.shot_at; loadShot(); }
  }

  function renderWork() {
    const rec = S.project.mode === "record";
    $("panelRecord").hidden = !rec || S.phase === "done";
    $("panelGuide").hidden = rec;
    $("btnUndo").hidden = rec;
    $("workBar").hidden = rec;
    $("stepsTitle").textContent = rec ? "녹화된 조작" : "만든 단계";
    const list = $("stepList");
    if (rec) {
      list.className = "step-list live";
      list.innerHTML = (S.live || []).map((t, i) => `<li><span class="num">${i + 1}</span> ${esc(t)}</li>`).join("");
      $("stepsEmpty").hidden = (S.live || []).length > 0;
    } else {
      list.className = "step-list";
      list.innerHTML = (S.steps || []).map((s, i) => `<li><div class="sname"><span class="num">${i + 1}</span>${esc(s.name)}</div>
        <ul>${s.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></li>`).join("");
      $("stepsEmpty").hidden = (S.steps || []).length > 0;
    }
    // 가운데 카드
    $("cardPlan").hidden = S.phase !== "planned" || !S.plan;
    $("cardConfirm").hidden = S.phase !== "executed";
    $("cardManual").hidden = S.phase !== "manual";
    $("cardPaste").hidden = S.phase !== "paste" || !S.paste;
    if (S.phase === "planned" && S.plan) renderPlan();
    if (S.phase === "executed" && S.pending && document.activeElement !== $("stepName")) $("stepName").value = S.pending.name;
    if (S.phase === "paste" && S.paste && $("pasteQ").value !== S.paste.question) { $("pasteQ").value = S.paste.question; $("pasteA").value = ""; }
    // 지금 화면
    $("scrTitle").textContent = S.screen?.title || "";
    $("scrUrl").textContent = S.screen?.url || "";
    renderElements();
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
        else if (typing) btns = `<input data-val="${e.idx}" placeholder="넣을 글자"><button class="ghost" data-act="fill" data-el="${e.idx}">입력</button>`;
        else if (sel) btns = `<input data-val="${e.idx}" placeholder="고를 항목"><button class="ghost" data-act="select" data-el="${e.idx}">선택</button>`;
        else btns = `<button class="ghost" data-act="click" data-el="${e.idx}">클릭</button>`;
      }
      return `<li><span class="t" title="${esc(e.text)}">${esc(e.text)}</span>${btns}</li>`;
    }).join("") || `<li class="muted">'불러오기'를 누르면 지금 화면의 버튼, 입력칸이 나옵니다.</li>`;
  }

  function renderResult() {
    const r = S.result;
    $("resDir").textContent = r.dir;
    $("resTodos").innerHTML = (r.todos || []).map((t) => `<li>확인 필요: ${esc(t)}</li>`).join("");
    $("fileTabs").innerHTML = Object.keys(r.files).map((n) => `<button data-file="${esc(n)}" class="${n === fileTab ? "on" : ""}">${esc(n)}</button>`).join("");
    $("fileView").textContent = r.files[fileTab] || "";
    $("testSecrets").innerHTML = (r.secrets || []).map((s) => `
      <label>${esc(s)} 시험 계정 ID<input data-sec="${esc(s)}" data-f="user" autocomplete="off"></label>
      <label>${esc(s)} 시험 비밀번호<input data-sec="${esc(s)}" data-f="password" type="password" autocomplete="off"></label>`).join("");
    $("sysName").textContent = (r.secrets || [])[0] || (S.project.system || "시스템 이름");
    $("btnBackWork").hidden = S.project.mode === "record";
    renderTest();
  }

  function renderTest() {
    const t = S.test;
    $("testList").innerHTML = !t ? "" :
      t.steps.map((s) => `<li class="${s.ok ? "ok" : "bad"}">${s.ok ? "성공" : "실패"} · ${esc(s.name)}${s.error ? "<br>" + esc(s.error) : ""}</li>`).join("") +
      `<li class="${t.ok ? "ok" : "bad"}"><b>${t.ok ? "시험 실행 성공" : "시험 실행 실패"}</b>${t.error ? "<br>" + esc(t.error) : ""}</li>`;
  }

  // ---- 버튼 ----------------------------------------------------------------------
  let startMode = "guide";
  document.querySelectorAll(".mode").forEach((b) => b.addEventListener("click", () => (startMode = b.dataset.mode)));
  $("startForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const fd = new FormData($("startForm"));
    lastShot = 0;
    cmd("start", { name: fd.get("name"), url: fd.get("url"), system: fd.get("system"), out: fd.get("out"), mode: startMode });
    show("work");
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
  $("btnYes").onclick = () => cmd("confirm", { ok: true, name: $("stepName").value });
  $("btnNo").onclick = () => cmd("confirm", { ok: false });
  $("btnManual").onclick = () => cmd("manual");
  $("btnManualYes").onclick = () => cmd("confirm", { ok: true, name: $("manualName").value });
  $("btnManualNo").onclick = () => cmd("confirm", { ok: false });
  $("btnCopyQ").onclick = async () => {
    try { await navigator.clipboard.writeText($("pasteQ").value); toast("질문을 복사했습니다"); }
    catch (e) { $("pasteQ").select(); document.execCommand("copy"); toast("질문을 복사했습니다"); }
  };
  $("btnPasteSend").onclick = () => cmd("paste_answer", { answer: $("pasteA").value });
  $("btnPasteCancel").onclick = () => cmd("cancel_plan");
  $("btnUndo").onclick = () => cmd("undo");
  $("btnSave").onclick = () => cmd("save");
  $("btnShot").onclick = () => cmd("shot");
  $("btnEls").onclick = () => cmd("elements");
  $("elFilter").addEventListener("input", () => renderElements());
  $("elList").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-act]");
    if (!b) return;
    const el = Number(b.dataset.el), act = b.dataset.act;
    const val = $("elList").querySelector(`input[data-val="${el}"]`)?.value || "";
    if (act === "secret") cmd("direct", { do: "fill", el, secret: true });
    else cmd("direct", { do: act, el, value: val });
  });
  $("btnNew").onclick = () => { if (confirm("지금 과제를 닫고 새 과제를 시작할까요? 코드 만들기를 하지 않은 단계는 사라집니다.")) { cmd("close"); show("home"); } };
  $("fileTabs").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-file]");
    if (b) { fileTab = b.dataset.file; renderResult(); }
  });
  $("btnTest").onclick = () => {
    const secrets = {};
    document.querySelectorAll("#testSecrets input[data-sec]").forEach((i) => {
      (secrets[i.dataset.sec] = secrets[i.dataset.sec] || {})[i.dataset.f] = i.value;
    });
    cmd("test", { secrets });
  };
  $("btnFolder").onclick = () => api("/api/open_folder", {}).catch((e) => toast(e.message, "error"));
  $("btnBackWork").onclick = () => show("work");

  // ---- LLM 설정 -------------------------------------------------------------------
  const CFG_FIELDS = ["api.base_url", "api.model", "api.api_key_env", "claude.cmd", "claude.model", "opencode.cmd", "opencode.model", "llm"];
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
    $("checkOut").innerHTML = '<div class="muted">연결을 시험하는 중... (최대 몇 분)</div>';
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
