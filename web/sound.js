// Rain and music, the same on every page: the track (loaded only when it plays) plus a light layer of
// rain made in the browser. The choice and the place in the track carry over to the next page of this
// tab. Where the browser won't play sound before a click on the new page, the button stays off, and one
// click picks the track up where it was.
(function () {
  var btn = document.querySelector(".sound");
  if (!btn) return;
  var KEY = "agentspa-sound", ctx = null, master = null, track = null, waiting = false;

  function saved() {
    try { return JSON.parse(sessionStorage.getItem(KEY)) || {}; } catch (e) { return {}; }
  }
  function save() {
    var t = track ? track.currentTime : (saved().t || 0);
    try { sessionStorage.setItem(KEY, JSON.stringify({ on: on() || waiting, t: t })); } catch (e) {}
  }
  function on() { return btn.getAttribute("aria-pressed") === "true"; }
  function show(state) {
    btn.setAttribute("aria-pressed", state);
    btn.setAttribute("aria-label", "Rain and music: " + (state ? "on" : "off"));
  }

  function rain() {  // brighter than the track's rain, quiet: the droplets on the glass
    var len = 2 * ctx.sampleRate, buf = ctx.createBuffer(1, len, ctx.sampleRate), d = buf.getChannelData(0);
    for (var i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
    var src = ctx.createBufferSource(); src.buffer = buf; src.loop = true;
    var hp = ctx.createBiquadFilter(); hp.type = "highpass"; hp.frequency.value = 1500;
    var lp = ctx.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = 7000;
    var g = ctx.createGain(); g.gain.value = 0.03;
    src.connect(hp).connect(lp).connect(g).connect(master); src.start();
  }

  function fade(to, seconds) {
    master.gain.cancelScheduledValues(ctx.currentTime);
    master.gain.setValueAtTime(master.gain.value, ctx.currentTime);
    master.gain.linearRampToValueAtTime(to, ctx.currentTime + seconds);
  }

  function start() {
    if (!ctx) {
      ctx = new (window.AudioContext || window.webkitAudioContext)();
      master = ctx.createGain(); master.gain.value = 0; master.connect(ctx.destination);
      track = new Audio("/audio/rain.mp3"); track.loop = true;
      var t = saved().t;
      if (t) track.addEventListener("loadedmetadata", function () { track.currentTime = t; }, { once: true });
      ctx.createMediaElementSource(track).connect(master);
      rain();
    }
    fade(0.8, 2.5);
    return Promise.all([ctx.resume(), track.play()]).then(function () {
      if (ctx.state !== "running") throw new Error("suspended");
    });
  }

  function stop() {
    fade(0, 1.2);
    setTimeout(function () { if (!on()) { track.pause(); ctx.suspend(); } }, 1400);
  }

  btn.addEventListener("click", function () {
    var next = !on();
    waiting = false;
    show(next);
    next ? start().catch(function () {}) : stop();
    save();
  });

  // Coming from another page with the sound on: try to carry on. If the browser says no, wait for a click.
  function resume() {
    if (saved().on && !on()) {
      show(true);
      start().catch(function () { show(false); track.pause(); waiting = true; });
    }
  }
  resume();
  window.addEventListener("pagehide", save);
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;            // back to a page kept in memory: follow what the other page chose
    if (saved().on) resume(); else if (on()) { show(false); stop(); }
  });
})();
