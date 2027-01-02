// Steering with your hands, through whatever camera there is. The camera is on only between H and leaving, and its pictures
// stay in this page (see handworker.js).
const PROGRAMS = /virtual|splitcam|unity|obs/i;     // pictures made by programs; without one, some send noise
const PHONES = /droidcam|iriun/i;                   // often there without a phone

// Camo first: it shares a camera that no other program can open while it runs. Then the one that worked the last time.
export function order(cameras, last) {
  const rank = c => /camo/i.test(c.label) ? 0 : c.deviceId === last ? 1 : PROGRAMS.test(c.label) ? 4 : PHONES.test(c.label) ? 3 : 2;
  return cameras.map((c, i) => [rank(c), i, c]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, , c]) => c);
}

export function createHands({ tell, place, state }) {
  let on = false, asking = false, offered = false, waiting = false, stream = null, video = null, worker = null, busy = false, ready = false;
  let skip = 0, round = 0;

  const fail = (text, seconds = 7) => { stop(); state('off'); tell(text, seconds); };
  function stop() {
    round++;
    on = asking = busy = ready = false;
    for (const track of stream?.getTracks() ?? []) track.stop();
    worker?.terminate();
    if (video) video.srcObject = null;
    stream = video = worker = null;
  }

  async function moving(film, patience) {            // a still picture that says "not connected" doesn't change; a real one always does
    const paper = document.createElement('canvas'), pen = paper.getContext('2d', { willReadFrequently: true });
    [paper.width, paper.height] = [64, 36];
    let before = null, changes = 0;
    for (const end = performance.now() + patience; performance.now() < end;) {
      await new Promise(done => setTimeout(done, 90));
      if (film.readyState < 2) continue;
      pen.drawImage(film, 0, 0, 64, 36);
      const now = pen.getImageData(0, 0, 64, 36).data;
      if (before) {
        let sum = 0;
        for (let i = 0; i < now.length; i += 4) sum += Math.abs(now[i] - before[i]) + Math.abs(now[i + 1] - before[i + 1]);
        if (sum / now.length > 0.02 && ++changes >= 3) return true;
      }
      before = now;
    }
    return false;
  }

  async function openCamera(mine) {
    const size = { width: { ideal: 640 }, height: { ideal: 360 }, frameRate: { ideal: 30 } };
    try {                                            // the browser asks you here; only then does it tell the cameras' names
      (await navigator.mediaDevices.getUserMedia({ video: size })).getTracks().forEach(track => track.stop());
    } catch (e) {
      if (e.name === 'NotAllowedError') throw new Error('You did not allow the camera. Click the camera sign in the title bar to change that, and press H again');
    }                                                // the usual camera is busy or missing: another one may do
    const cameras = order((await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput'), localStorage.getItem('tripCamera'));
    for (let i = 0; i < cameras.length; i++) {
      const camera = cameras[(i + skip) % cameras.length];
      if (mine !== round) return null;
      let taken = null;
      try {
        taken = await navigator.mediaDevices.getUserMedia({ video: { ...size, deviceId: { exact: camera.deviceId } } });
        const film = Object.assign(document.createElement('video'), { muted: true, playsInline: true, srcObject: taken });
        await film.play();
        if (await moving(film, i ? 4000 : 12000)) {  // the best one deserves a wait
          localStorage.setItem('tripCamera', camera.deviceId);
          skip = (i + skip) % cameras.length;
          return { taken, film, name: camera.label.replace(/ \([0-9a-f]{4}:[0-9a-f]{4}\)$/i, '') };
        }
      } catch { /* busy in another program: the next one */ }
      taken?.getTracks().forEach(track => track.stop());
    }
    throw new Error(cameras.length ? 'No camera gives a moving picture. Is it in use by another program?' : 'There is no camera');
  }

  async function begin() {
    const mine = ++round;
    on = asking = true;
    state('waking');
    tell('Waking the camera…', 30);
    try {
      worker = new Worker('handworker.js', { type: 'module' });
      worker.onerror = () => fail('The hand tracking did not start');
      worker.onmessage = ({ data }) => {
        busy = false;
        if (data.ready) ready = true;
        else if (data.hands) place(data.hands);
        else if (data.broken) fail(`The hand tracking stopped: ${data.broken}`);
      };
      worker.postMessage({ start: true });
      const camera = await openCamera(mine);
      if (!camera) return;
      if (mine !== round) { camera.taken.getTracks().forEach(track => track.stop()); return; }
      ({ taken: stream, film: video } = camera);
      asking = false;
      state('watching');
      tell(`Show your hands: move to steer, a fist holds the space, spreading both opens it   ·   ${camera.name}, Shift+H for another camera   ·   No picture is kept`, 9);
      const look = async () => {
        if (mine !== round || !video) return;
        video.requestVideoFrameCallback(look);
        if (busy || !ready) return;                  // it is still looking at the last one: this one is skipped
        busy = true;
        const picture = await createImageBitmap(video).catch(() => null);
        if (picture && worker) worker.postMessage({ picture, at: performance.now() }, [picture]);
        else busy = false;
      };
      video.requestVideoFrameCallback(look);
    } catch (e) {
      if (mine === round) fail(e.message);
    }
  }

  return {
    get asking() { return asking; },                 // the browser may leave the full screen to ask for the camera
    get on() { return on; },
    stop,
    async toggle(other = false) {
      if (on && !other) { stop(); state('off'); tell('The camera is off', 2); return; }
      if (on) { stop(); skip++; }
      const extras = await fetch('extras').then(r => r.json()).catch(() => null);
      if (!extras) return;
      if (extras.hands === 'ready') return begin();
      if (!offered) {
        offered = true;
        tell(`Hands need ${extras.megabytes} MB more: MediaPipe, by Google. It runs on this computer only. Press H again to get it`, 12);
      } else if (!waiting) {
        waiting = true;
        tell('Getting the hand tracking…', 60);
        fetch('get-hands', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
      }
    },
    news(text) {                                     // from musiclib, while it downloads
      if (!waiting) return;
      if (text === 'ready') { waiting = false; begin(); }
      else if (text.startsWith('failed')) { waiting = false; tell(`The hand tracking could not be downloaded. ${text.slice(7)}`, 9); }
      else tell(`Getting the hand tracking… ${text}`, 60);
    },
  };
}
