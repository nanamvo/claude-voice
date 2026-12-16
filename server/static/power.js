// 휴대폰 홈 화면 'PC 전원' (위젯처럼 한 번 눌러 열기). 연결된 기기(열쇠가 있는 기기)만 동작.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const store = {
    get token() { return localStorage.getItem("cv_token") || ""; },
    set token(v) { v ? localStorage.setItem("cv_token", v) : localStorage.removeItem("cv_token"); },
  };
  let online = null, wake = null, busy = false;

  async function api(path, body) {
    const opt = { method: body === undefined ? "GET" : "POST",
                  headers: { Authorization: "Bearer " + store.token } };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    const r = await fetch(path, opt);
    if (r.status === 401) { store.token = ""; askPair(); throw new Error("auth"); }
    return r.json();
  }

  function say(text, warn) { $("msg").textContent = text || ""; $("msg").className = warn ? "warn" : ""; }

  function paint() {
    const st = $("state");
    st.className = online === null ? "unknown" : online ? "on" : "off";
    $("stateText").textContent = online === null ? "확인하는 중" : online ? "켜져 있어요" : "꺼져 있어요";
    $("bWake").classList.toggle("ready", online === false);
    for (const id of ["bOff", "bRestart", "bSleep", "bLock", "bCancel"]) $(id).disabled = !online || busy;
    for (const b of document.querySelectorAll("#quick button, #askForm button")) b.disabled = !online || busy;
  }

  async function refresh() {
    if (!store.token) return;
    try {
      const d = await api("/api/power");
      online = !!d.pc_online; wake = d.wake;
      $("stateSub").textContent = online && d.version ? d.version : "";
    } catch (e) { if (e.message !== "auth") { online = null; say("서버에 닿지 않아요.", true); } }
    paint();
  }

  const WORDS = {
    shutdown: ["정말 끌까요?", "30초 뒤에 꺼져요. 그 전에 '끄기 취소'를 누르면 멈춰요. 저장 안 한 작업은 사라질 수 있어요.", "끄기"],
    restart: ["다시 시작할까요?", "30초 뒤에 다시 시작해요. 그 전에 '끄기 취소'를 누르면 멈춰요.", "재시작"],
    sleep: ["절전 모드로 할까요?", "5초 뒤에 절전 모드로 들어가요. 다시 켜려면 '켜기'를 써요.", "절전"],
  };

  function confirmThen(action) {
    const [t, b, yes] = WORDS[action];
    $("cTitle").textContent = t; $("cBody").textContent = b; $("cYes").textContent = yes;
    const dlg = $("confirm");
    dlg.returnValue = "";
    dlg.onclose = () => { if (dlg.returnValue === "yes") send(action, true); };
    dlg.showModal();
  }

  async function send(action, confirmed) {
    busy = true; paint(); say("보내는 중…");
    try {
      const d = await api("/api/power", { action, confirm: !!confirmed });
      say(d.say || (d.ok ? "했어요." : "안 됐어요."), !d.ok);
    } catch (e) { if (e.message !== "auth") say("서버에 닿지 않아요.", true); }
    busy = false; setTimeout(refresh, 1500); paint();
  }

  async function wakeUp() {
    try {
      const d = await api("/api/power/wake", {});
      if (d.ok) { say(d.say || "이미 켜져 있어요."); return; }
      wake = d.wake || wake;
    } catch (e) { if (e.message === "auth") return; }
    $("wakeHow").textContent = (wake && wake.how) || "공유기의 원격 켜기(WOL)로 켤 수 있어요.";
    $("wakeHelp").showModal();
    // 켜고 나면 상태가 바뀌는지 잠깐 자주 봄
    let n = 0; const t = setInterval(() => { refresh(); if (++n > 18 || online) clearInterval(t); }, 5000);
  }

  async function ask(text) {
    text = (text || "").trim(); if (!text) return;
    busy = true; paint(); say("PC에 보내는 중…");
    try {
      const d = await api("/api/pc/run", { text });
      say((d.say || []).join(" ") || (d.ok ? "했어요." : "안 됐어요."), !d.ok);
    } catch (e) { if (e.message !== "auth") say("서버에 닿지 않아요.", true); }
    busy = false; paint();
  }

  function askPair() { if (!$("pair").open) $("pair").showModal(); }

  $("pairForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = $("codeBox").value.trim();
    $("codeBox").value = "";
    if (!/^\d{6}$/.test(code)) { $("pairMsg").textContent = "6자리 숫자를 넣어 주세요."; return; }
    const r = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify({ code }) });
    if (r.ok) { store.token = (await r.json()).token; $("pair").close(); refresh(); }
    else $("pairMsg").textContent = r.status === 429 ? "너무 많이 틀렸어요. 1분 뒤에 다시 해 주세요." : "번호가 맞지 않거나 시간이 지났어요.";
  });

  $("bWake").addEventListener("click", wakeUp);
  $("bOff").addEventListener("click", () => confirmThen("shutdown"));
  $("bRestart").addEventListener("click", () => confirmThen("restart"));
  $("bSleep").addEventListener("click", () => confirmThen("sleep"));
  $("bLock").addEventListener("click", () => send("lock", false));
  $("bCancel").addEventListener("click", () => send("cancel", false));
  $("askForm").addEventListener("submit", (e) => { e.preventDefault(); const v = $("askBox").value; $("askBox").value = ""; ask(v); });
  for (const b of document.querySelectorAll("#quick button")) b.addEventListener("click", () => ask(b.dataset.say));

  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refresh(); });
  setInterval(() => { if (document.visibilityState === "visible") refresh(); }, 10000);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  paint();
  if (!store.token) askPair(); else refresh();
})();
