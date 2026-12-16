// 클로드 웹 앱: 휴대폰·PC 브라우저에서 같은 서버에 붙습니다.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const LABEL = { idle: "대기", listening: "듣는 중", thinking: "생각 중", speaking: "말하는 중", offline: "연결 중" };
  const store = {
    get token() { return localStorage.getItem("cv_token") || ""; },
    set token(v) { v ? localStorage.setItem("cv_token", v) : localStorage.removeItem("cv_token"); },
    flag(name, def) { const v = localStorage.getItem("cv_" + name); return v === null ? def : v === "1"; },
    setFlag(name, v) { localStorage.setItem("cv_" + name, v ? "1" : "0"); },
  };

  let ws = null, state = "offline", retry = 0, level = 0;
  let audioCtx = null, player = null, queue = [], playing = false;
  let rec = null, stream = null, analyser = null, recTimer = null;
  let followUp = false;
  let endTalk = false;     // "됐어", "ㅇㅋ" -> 다시 듣지 않음
  let waitMs = 6000;       // "잠깐만" -> 조금 더 길게 들음
  let muted = false, bargeTimer = null, holdMs = 850;

  // ---------------------------------------------------------------- 화면
  function setState(s) {
    state = s;
    $("notch").dataset.state = s;
    $("stateLabel").textContent = LABEL[s] || s;
    $("micBtn").classList.toggle("on", s === "listening");
  }
  function add(kind, text, shaky) {
    if (!text) return;
    const d = document.createElement("div");
    d.className = "msg " + kind;
    // 받아쓰기가 흔들린 낱말은 점선 밑줄 (글자는 textContent 로만 넣음)
    const marks = (shaky || []).filter((w) => w && text.includes(w));
    if (!marks.length) d.textContent = text;
    else {
      let rest = text;
      while (rest) {
        let at = -1, hit = "";
        for (const w of marks) { const i = rest.indexOf(w); if (i >= 0 && (at < 0 || i < at)) { at = i; hit = w; } }
        if (at < 0) { d.appendChild(document.createTextNode(rest)); break; }
        if (at) d.appendChild(document.createTextNode(rest.slice(0, at)));
        const s = document.createElement("span"); s.className = "shaky"; s.title = "잘 안 들린 부분"; s.textContent = hit;
        d.appendChild(s);
        rest = rest.slice(at + hit.length);
      }
    }
    $("log").appendChild(d);
    d.scrollIntoView({ block: "end", behavior: "smooth" });
  }
  function pcBadge(on) {
    const b = $("pcBadge");
    b.className = "badge " + (on ? "on" : "off");
    b.textContent = on ? "집 PC 연결됨" : "집 PC 꺼짐 · 대화·메모·알림은 돼요";
  }
  function showKeys(k) {
    const names = { DEEPGRAM_API_KEY: "받아쓰기", ANTHROPIC_API_KEY: "Claude", GEMINI_API_KEY: "Gemini" };
    $("keys").innerHTML = "";
    for (const [n, ok] of Object.entries(k || {})) {
      const s = document.createElement("span");
      s.className = ok ? "ok" : "";
      s.textContent = (names[n] || n) + (ok ? " 있음" : " 없음");
      $("keys").appendChild(s);
    }
  }

  // 빛 실: 상태에 따라 굵기와 흔들림이 바뀌는 선
  const cv = $("line"), g = cv.getContext("2d");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  function draw(t) {
    const w = cv.width, h = cv.height, mid = h / 2;
    g.clearRect(0, 0, w, h);
    const css = getComputedStyle(document.documentElement);
    const color = state === "thinking" ? css.getPropertyValue("--amber")
      : state === "offline" ? css.getPropertyValue("--sub") : css.getPropertyValue("--accent");
    const amp = state === "listening" ? 4 + level * 18 : state === "speaking" ? 9 : state === "thinking" ? 5 : 1.5;
    const strands = 3;
    for (let k = 0; k < strands; k++) {
      g.beginPath();
      g.lineWidth = k === 1 ? 2.2 : 1.2;
      g.globalAlpha = k === 1 ? 0.95 : 0.45;
      g.strokeStyle = color.trim();
      for (let x = 0; x <= w; x += 4) {
        const u = x / w, env = Math.sin(Math.PI * u);
        const ph = calm ? 0 : t / (state === "thinking" ? 260 : 420);
        const y = mid + env * amp * Math.sin(u * 9 + ph + k * 2.1);
        x ? g.lineTo(x, y) : g.moveTo(x, y);
      }
      g.stroke();
    }
    g.globalAlpha = 1;
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  // ---------------------------------------------------------------- 연결
  function connect() {
    if (!store.token) { $("login").showModal(); return; }
    if (ws && ws.readyState <= 1) return;   // 이미 붙어 있거나 붙는 중
    const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws";
    ws = new WebSocket(url);
    ws.onopen = () => ws.send(JSON.stringify({ t: "hello", token: store.token, role: "web", name: navigator.platform || "web" }));
    ws.onmessage = (e) => onMsg(JSON.parse(e.data));
    ws.onclose = () => {
      setState("offline");
      if (!store.token) return;
      const wait = Math.min(15000, 800 * 2 ** retry++);
      setTimeout(connect, wait);
    };
  }
  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }

  function onMsg(m) {
    switch (m.t) {
      case "denied":
        store.token = "";
        $("loginErr").textContent = "열쇠가 맞지 않아요. 다시 붙여 넣어 주세요.";
        $("login").showModal();
        break;
      case "welcome":
        retry = 0; setState("idle"); pcBadge(m.pc_online); showKeys(m.keys);
        send({ t: "voice", on: store.flag("voice", true) });
        if (!$("log").children.length) add("note", "‘클로드’를 부르지 않아도 돼요. 마이크를 누르고 말씀하세요.");
        break;
      case "status": pcBadge(m.pc_online); showKeys(m.keys); break;
      case "partial": {
        // 말하는 동안 받아쓰는 글자를 바로 보여 줌 (흐린 글씨)
        let d = $("log").querySelector(".msg.me.live");
        if (!d) { add("me", m.text); d = $("log").lastElementChild; d.classList.add("live"); }
        else { d.textContent = m.text; d.scrollIntoView({ block: "end" }); }
        if (m.hold) holdMs = m.hold;    // 끝난 말 같으면 빨리, 이어질 말 같으면 더 기다림
        break;
      }
      case "heard": {
        muted = false;
        const live = $("log").querySelector(".msg.me.live");
        if (live) live.remove();
        if (m.text) { add("me", m.text, m.unsure); setState("thinking"); }
        else { add("note", "아무 말도 안 들렸어요."); setState("idle"); }
        break;
      }
      case "link": {
        // 집 PC 가 꺼졌을 때 이 기기에서 누를 링크. https 주소만, 글자는 textContent 로만
        const inside = m.url === "/power";      // 이 서버의 'PC 전원' 화면
        if (typeof m.url === "string" && (inside || /^https:\/\/[a-z0-9.-]+(\/|$)/i.test(m.url))) {
          const a = document.createElement("a");
          a.className = "msg link";
          a.href = m.url;
          if (!inside) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
          a.textContent = m.label || "열기";
          $("log").appendChild(a);
          a.scrollIntoView({ block: "end", behavior: "smooth" });
        }
        break;
      }
      case "reply": {
        const prev = m.group && $("log").querySelector(`[data-group="${m.group}"]`);
        if (prev) { prev.textContent += " " + m.text; prev.scrollIntoView({ block: "end" }); }
        else { add("ai", m.text); if (m.group) $("log").lastElementChild.dataset.group = m.group; }
        break;
      }
      case "voice":
        if (muted) break;     // 끼어들어 멈춘 대답의 남은 문장은 버림 (다음 말을 들을 때까지)
        queue.push(m.mp3); playNext(); break;
      case "voice_fail":
        if (muted) break;
        queue.push({ say: m.text }); playNext(); break;
      case "notify": add("alert", m.text); if (navigator.vibrate) navigator.vibrate([120, 60, 120]); break;
      case "idle":
        if (muted || state === "listening") break;   // 끼어들어 이미 듣는 중이면 지난 대답의 끝 신호는 무시
        followUp = !!m.listen_again || !!m.wait;
        endTalk = !!m.end;
        waitMs = m.wait ? 15000 : (m.asked ? 10000 : 6000);   // 비서가 물어봤으면 대답할 시간을 더 줌
        if (!playing && !queue.length) afterTalk();
        break;
    }
  }

  // ---------------------------------------------------------------- 대답 듣기
  function ensureAudio() {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    if (!player) {
      player = new Audio();
      // 휴대폰(특히 아이폰)은 처음 누를 때 한 번 소리를 내 둬야 나중 대답이 들림
      player.src = "data:audio/wav;base64,UklGRrQBAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YZABAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA";
      player.play().catch(() => {});
      player.onended = () => { playing = false; playNext(); };
    }
  }
  function playNext() {
    if (playing) return;
    const b64 = queue.shift();
    if (!b64) { if (state === "speaking") afterTalk(); return; }
    ensureAudio();
    playing = true; setState("speaking"); watchBargeIn();
    if (typeof b64 === "object") {   // 서버 목소리가 안 될 때: 기기 안 한국어 목소리
      if (!window.speechSynthesis) { playing = false; playNext(); return; }
      const u = new SpeechSynthesisUtterance(b64.say);
      u.lang = "ko-KR"; u.rate = 1.1;
      u.onend = u.onerror = () => { playing = false; playNext(); };
      speechSynthesis.speak(u);
      return;
    }
    player.src = "data:audio/mpeg;base64," + b64;
    player.play().catch(() => { playing = false; afterTalk(); });
  }
  // 대답하는 중에 말하면 바로 멈추고 듣기 (기기의 에코 제거로 내 대답 소리는 대부분 걸러짐)
  function watchBargeIn() {
    if (bargeTimer || !stream || !audioCtx || !store.flag("bargeIn", true)) return;
    const src = audioCtx.createMediaStreamSource(stream);
    const an = audioCtx.createAnalyser(); an.fftSize = 1024; src.connect(an);
    const buf = new Float32Array(an.fftSize), started = performance.now();
    let base = 0.01, loudTicks = 0;
    bargeTimer = setInterval(() => {
      if (state !== "speaking") { clearInterval(bargeTimer); bargeTimer = null; src.disconnect(); return; }
      an.getFloatTimeDomainData(buf);
      let sum = 0; for (const v of buf) sum += v * v;
      const rms = Math.sqrt(sum / buf.length), now = performance.now();
      if (now - started < 350) { base = Math.max(base, rms); return; }     // 내 대답이 새어 들어오는 크기를 먼저 잼
      loudTicks = rms > Math.max(0.035, base * 3.5) ? loudTicks + 1 : 0;
      if (loudTicks >= 5) {           // 0.25초 넘게 또렷한 말소리
        clearInterval(bargeTimer); bargeTimer = null; src.disconnect();
        muted = true;
        stopTalking(); setState("idle");
        lastWasVoice = true;
        startListening(6000);
      }
    }, 50);
  }
  function stopTalking() {
    // 대답하는 중(생각·말하기)에 멈추면 서버에도 알려서 남은 대답 만들기를 바로 그만두게
    if (state === "speaking" || state === "thinking") send({ t: "stop" });
    queue = [];
    if (player) { player.pause(); player.removeAttribute("src"); }
    if (window.speechSynthesis) speechSynthesis.cancel();
    playing = false;
  }
  function afterTalk() {
    setState("idle");
    const end = endTalk;
    endTalk = false;
    if (!end && store.flag("autoListen", true) && (followUp || lastWasVoice)) startListening(waitMs);
  }

  // ---------------------------------------------------------------- 말하기 (말이 끝나면 저절로 보냄)
  let lastWasVoice = false;
  async function startListening(giveUpMs = 9000) {
    if (state === "listening") return;
    ensureAudio();
    stopTalking();
    try {
      stream = stream || await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) {
      add("note", "마이크를 쓸 수 없어요. 브라우저에서 마이크를 허용해 주세요.");
      return;
    }
    const src = audioCtx.createMediaStreamSource(stream);
    analyser = audioCtx.createAnalyser(); analyser.fftSize = 1024;
    src.connect(analyser);
    const mime = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
    rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks = [];
    // webm 이면 말하는 동안 조각을 바로 서버로 보내서 실시간으로 받아씀 (끝나자마자 대답 시작)
    const live = /webm/.test(rec.mimeType || mime) && ws && ws.readyState === 1;
    if (live) send({ t: "audio_start", mime: rec.mimeType || mime });
    rec.ondataavailable = (e) => {
      if (!e.data.size) return;
      if (live && ws && ws.readyState === 1) ws.send(e.data); else chunks.push(e.data);
    };
    rec.onstop = async () => {
      clearInterval(recTimer); level = 0;
      src.disconnect();
      if (!spoke) { if (live) send({ t: "audio_cancel" }); setState("idle"); return; }
      setState("thinking");
      lastWasVoice = true;
      if (live) { send({ t: "audio_end" }); return; }
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      send({ t: "audio", mime: blob.type });
      ws.send(await blob.arrayBuffer());
    };
    // 주변 소리 높이를 먼저 재고, 그보다 확실히 큰 소리를 말로 봅니다 (민감도는 저절로 맞춤)
    let floor = 0.01, spoke = false, lastLoud = 0;
    holdMs = 850;
    const started = performance.now();
    const buf = new Float32Array(analyser.fftSize);
    recTimer = setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      let sum = 0; for (const v of buf) sum += v * v;
      const rms = Math.sqrt(sum / buf.length), now = performance.now();
      level = Math.min(1, rms * 12);
      if (!spoke && now - started < 400) { floor = Math.max(floor, rms); return; }
      if (rms > Math.max(0.015, floor * 2.6)) { spoke = true; lastLoud = now; }
      else if (!spoke) floor = floor * 0.98 + rms * 0.02;
      const quiet = now - lastLoud;
      if ((spoke && quiet > holdMs) || (!spoke && now - started > giveUpMs) || now - started > 20000) {
        if (rec.state === "recording") rec.stop();
      }
    }, 50);
    rec.start(live ? 250 : undefined);
    setState("listening");
  }

  $("micBtn").addEventListener("click", () => {
    if (state === "listening") { if (rec && rec.state === "recording") rec.stop(); return; }
    if (state === "speaking") { stopTalking(); setState("idle"); }
    startListening();
  });
  $("notch").addEventListener("click", () => { if (state === "speaking") { stopTalking(); setState("idle"); } });
  $("typeForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("typeBox").value.trim();
    if (!text) return;
    ensureAudio(); stopTalking();
    lastWasVoice = false;
    send({ t: "say", text });
    $("typeBox").value = "";
  });

  // ---------------------------------------------------------------- 연결·설정 창
  $("loginForm").addEventListener("submit", async (e) => {
    const v = $("tokenBox").value.trim();
    $("tokenBox").value = "";
    if (!v) return;
    if (/^\d{6}$/.test(v)) {           // 6자리 연결 번호 -> 서버가 이 기기에 열쇠를 줌
      e.preventDefault();
      try {
        const r = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: v }) });
        if (!r.ok) throw new Error(r.status === 429 ? "busy" : "bad");
        store.token = (await r.json()).token;
        $("login").close();
      } catch (err) {
        $("loginErr").textContent = err.message === "busy" ? "잠깐 뒤에 다시 넣어 주세요." : "번호가 틀렸거나 5분이 지났어요. 새 번호를 받아 주세요.";
        return;
      }
    } else store.token = v;
    $("loginErr").textContent = ""; connect();
  });
  let pairTimer = null;
  $("pairBtn").addEventListener("click", async () => {
    clearInterval(pairTimer);
    try {
      const r = await fetch("/api/pair/new", { method: "POST", headers: { Authorization: "Bearer " + store.token } });
      if (!r.ok) throw new Error();
      const { code, sec } = await r.json();
      let left = sec;
      const show = () => { $("pairCode").textContent = left > 0 ? `${code.slice(0, 3)} ${code.slice(3)} (${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")})` : "시간이 지났어요"; };
      show();
      pairTimer = setInterval(() => { left -= 1; show(); if (left <= 0) clearInterval(pairTimer); }, 1000);
    } catch { $("pairCode").textContent = "번호를 못 받았어요"; }
  });
  $("checkBtn").addEventListener("click", async () => {
    const list = $("checkList");
    list.textContent = "";
    const wait = document.createElement("li"); wait.textContent = "점검하는 중…"; list.appendChild(wait);
    try {
      const r = await fetch("/api/check", { method: "POST", headers: { Authorization: "Bearer " + store.token } });
      if (!r.ok) throw new Error();
      const { items } = await r.json();
      list.textContent = "";
      for (const it of items) {
        const li = document.createElement("li");
        li.className = it.ok ? "ok" : "bad";
        li.textContent = `${it.ok ? "✓" : "✕"} ${it.name}: ${it.note}`;
        list.appendChild(li);
      }
    } catch { list.textContent = ""; const li = document.createElement("li"); li.className = "bad"; li.textContent = "점검을 못 했어요. 서버 연결을 확인해 주세요."; list.appendChild(li); }
  });
  $("menuBtn").addEventListener("click", () => {
    $("voiceOn").checked = store.flag("voice", true);
    $("autoListen").checked = store.flag("autoListen", true);
    $("bargeIn").checked = store.flag("bargeIn", true);
    pushState().catch(() => {});
    $("settings").showModal();
  });
  $("voiceOn").addEventListener("change", (e) => { store.setFlag("voice", e.target.checked); send({ t: "voice", on: e.target.checked }); });
  $("autoListen").addEventListener("change", (e) => store.setFlag("autoListen", e.target.checked));
  $("bargeIn").addEventListener("change", (e) => store.setFlag("bargeIn", e.target.checked));
  $("keySave").addEventListener("click", async () => {
    const value = $("keyValue").value.trim();
    $("keyValue").value = "";
    if (!value) return;
    try {
      const r = await fetch("/api/keys", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + store.token },
        body: JSON.stringify({ name: $("keyName").value, value }),
      });
      if (!r.ok) throw new Error(r.status);
      showKeys(await r.json());
      $("keyMsg").textContent = "저장했어요.";
    } catch (e) { $("keyMsg").textContent = "저장이 안 됐어요. 다시 해 주세요."; }
  });
  // 앱을 닫아도 알림 (웹 푸시). 내용은 이 기기만 풀 수 있게 암호화돼서 브라우저 회사의 푸시 서버를 거쳐 옴.
  const pushable = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  function b64ToBytes(s) {
    const b = atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(b, (c) => c.charCodeAt(0));
  }
  async function pushApi(path, body) {
    const r = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + store.token },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }
  async function pushState() {
    if (!pushable) {
      $("pushOn").disabled = true;
      $("pushMsg").textContent = /iP(hone|ad)/.test(navigator.userAgent)
        ? "아이폰은 공유 버튼에서 '홈 화면에 추가'로 연 앱에서만 돼요." : "이 브라우저는 알림을 못 받아요.";
      return;
    }
    const reg = await navigator.serviceWorker.ready;
    $("pushOn").checked = !!(await reg.pushManager.getSubscription()) && Notification.permission === "granted";
  }
  $("pushOn").addEventListener("change", async (e) => {
    $("pushMsg").textContent = "";
    try {
      const reg = await navigator.serviceWorker.ready;
      if (e.target.checked) {
        if ((await Notification.requestPermission()) !== "granted") throw new Error("denied");
        const { key } = await pushApi("/api/push/key");
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
        await pushApi("/api/push/sub", { sub: sub.toJSON() });
        $("pushMsg").textContent = "켰어요. 앱이 닫혀 있어도 알림이 와요.";
      } else {
        const sub = await reg.pushManager.getSubscription();
        if (sub) { await pushApi("/api/push/sub", { off: true, sub: sub.toJSON() }); await sub.unsubscribe(); }
        $("pushMsg").textContent = "껐어요.";
      }
    } catch (err) {
      e.target.checked = false;
      $("pushMsg").textContent = String(err.message) === "denied"
        ? "브라우저에서 알림이 막혀 있어요. 브라우저 설정에서 이 사이트 알림을 허용해 주세요." : "설정이 안 됐어요. 다시 해 주세요.";
    }
  });

  $("logout").addEventListener("click", () => { store.token = ""; if (ws) ws.close(); $("settings").close(); $("login").showModal(); });

  // 휴대폰 화면을 다시 켜면 바로 다시 붙기 (놓친 알림도 이때 받음)
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && store.token && (!ws || ws.readyState > 1)) { retry = 0; connect(); }
  });

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  setState("offline");
  connect();
})();
