const $ = s => document.querySelector(s);
const workletCode = `class P extends AudioWorkletProcessor{constructor(){super();this.b=[];}
process(i){const c=i[0][0];if(c){for(let k=0;k<c.length;k++)this.b.push(c[k]);
if(this.b.length>=3200){const o=new Int16Array(this.b.length);
for(let k=0;k<o.length;k++){const s=Math.max(-1,Math.min(1,this.b[k]));o[k]=s<0?s*32768:s*32767;}
this.port.postMessage(o.buffer,[o.buffer]);this.b=[];}}return true;}}
registerProcessor('pcm',P);`;

let ws, ctx, stream, node, analyser, raf, recording = false, editingId = null;

function toast(msg) {
  const t = $('#toast'); t.textContent = msg; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2800);
}
const esc = s => (s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// ---------- Recording ----------
async function start() {
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  } catch { return toast('Microphone permission denied'); }
  ctx = new AudioContext({ sampleRate: 16000 });
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([workletCode], { type: 'application/javascript' })));
  const src = ctx.createMediaStreamSource(stream);
  node = new AudioWorkletNode(ctx, 'pcm');
  analyser = ctx.createAnalyser(); analyser.fftSize = 128;
  const mute = ctx.createGain(); mute.gain.value = 0;
  src.connect(analyser); src.connect(node); node.connect(mute).connect(ctx.destination);

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/transcribe?lang=${$('#lang').value}`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => {
    node.port.onmessage = e => ws.readyState === 1 && ws.send(e.data);
    recording = true; $('#mic').classList.add('rec');
    $('#status').textContent = '🔴 Listening… speak naturally';
    $('#live').innerHTML = '<span class="ph">Listening…</span>';
    draw();
  };
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.type === 'partial') {
      const text = `${esc(m.final)} <span class="tail">${esc(m.interim)}</span>`.trim();
      $('#live').innerHTML = text || '<span class="ph">Listening…</span>';
      $('#live').scrollTop = $('#live').scrollHeight;
    }
    if (m.type === 'final') {
      $('#status').textContent = 'Tap the mic and start speaking';
      if (m.item) { $('#live').textContent = m.item.text; toast('Saved to history ✓'); loadHistory(); }
      else { $('#live').innerHTML = '<span class="ph">No speech detected.</span>'; }
    }
    if (m.type === 'error') {
      cleanup();
      $('#status').textContent = 'Something went wrong';
      $('#live').innerHTML = `<span class="ph">⚠️ ${esc(m.message)}</span>`;
      toast('Gemini error – see message');
    }
  };
  ws.onclose = () => { if (recording) { cleanup(); $('#status').textContent = 'Connection closed'; } };
  ws.onerror = () => toast('Connection error');
}

function cleanup() {
  recording = false; cancelAnimationFrame(raf);
  $('#mic').classList.remove('rec');
  stream?.getTracks().forEach(t => t.stop());
  if (ctx && ctx.state !== 'closed') ctx.close();
  $('#viz').getContext('2d').clearRect(0, 0, 600, 120);
}

function stop() {
  cleanup();
  $('#status').textContent = '⏳ Finalizing transcript…';
  if (ws?.readyState === 1) ws.send(JSON.stringify({ type: 'stop' }));
}

$('#mic').onclick = () => recording ? stop() : start();

function draw() {
  const cv = $('#viz'), c = cv.getContext('2d'), n = analyser.frequencyBinCount, d = new Uint8Array(n);
  const loop = () => {
    analyser.getByteFrequencyData(d);
    c.clearRect(0, 0, cv.width, cv.height);
    const w = cv.width / n;
    const g = c.createLinearGradient(0, 0, cv.width, 0);
    g.addColorStop(0, '#7c5cff'); g.addColorStop(1, '#22d3ee'); c.fillStyle = g;
    for (let i = 0; i < n; i++) {
      const h = Math.max(4, d[i] / 255 * cv.height * 0.95);
      c.beginPath(); c.roundRect(i * w + 2, (cv.height - h) / 2, w - 4, h, 4); c.fill();
    }
    raf = requestAnimationFrame(loop);
  };
  loop();
}

// ---------- History (CRUD) ----------
async function loadHistory() {
  const q = encodeURIComponent($('#search').value.trim());
  const items = await (await fetch(`/api/transcriptions?q=${q}`)).json();
  const words = items.reduce((a, i) => a + i.text.split(/\s+/).filter(Boolean).length, 0);
  const secs = items.reduce((a, i) => a + i.duration, 0);
  $('#stats').innerHTML = `<div class="stat"><b>${items.length}</b><span>Transcripts</span></div>
    <div class="stat"><b>${words}</b><span>Words</span></div>
    <div class="stat"><b>${Math.round(secs)}s</b><span>Audio</span></div>`;
  $('#list').innerHTML = items.length ? items.map(i => `
    <div class="item" data-id="${i.id}">
      <h4>${esc(i.title)}</h4><p>${esc(i.text)}</p>
      <div class="meta"><span class="badge">${esc(i.language || 'auto')}</span>
        <span>${new Date(i.created_at).toLocaleString()}</span><span>${i.duration}s</span></div>
      <div class="btns">
        <button class="btn sm" data-a="copy">Copy</button>
        <button class="btn sm" data-a="edit">Edit</button>
        <button class="btn sm del" data-a="del">Delete</button>
      </div></div>`).join('') : '<div class="empty">No transcriptions yet. Record your first one 🎙️</div>';
  window._items = items;
}

$('#list').onclick = async e => {
  const a = e.target.dataset.a; if (!a) return;
  const id = +e.target.closest('.item').dataset.id;
  const item = window._items.find(i => i.id === id);
  if (a === 'copy') { await navigator.clipboard.writeText(item.text); toast('Copied'); }
  if (a === 'edit') openDlg(item);
  if (a === 'del' && confirm('Delete this transcription?')) {
    await fetch(`/api/transcriptions/${id}`, { method: 'DELETE' }); toast('Deleted'); loadHistory();
  }
};

function openDlg(item) {
  editingId = item?.id ?? null;
  $('#dtitle').textContent = item ? 'Edit transcription' : 'New transcription';
  $('#fTitle').value = item?.title ?? ''; $('#fText').value = item?.text ?? '';
  $('#dlg').showModal();
}
$('#newBtn').onclick = () => openDlg(null);
$('#cancel').onclick = () => $('#dlg').close();
$('#dform').onsubmit = async e => {
  e.preventDefault();
  const body = JSON.stringify({ title: $('#fTitle').value, text: $('#fText').value });
  const opts = { method: editingId ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body };
  await fetch(editingId ? `/api/transcriptions/${editingId}` : '/api/transcriptions', opts);
  $('#dlg').close(); toast(editingId ? 'Updated ✓' : 'Created ✓'); loadHistory();
};

let t; $('#search').oninput = () => { clearTimeout(t); t = setTimeout(loadHistory, 250); };
loadHistory();