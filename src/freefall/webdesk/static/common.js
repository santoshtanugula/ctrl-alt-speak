// Shared by the practice web apps: load the made-up data, report state to the local app
// (which writes the same state file the Tk apps write), and screen boxes for "show me".
window.desk = (() => {
  const dpr = () => window.devicePixelRatio || 1;

  // Where an element is on the screen, in real pixels: left, top, right, bottom.
  function box(el) {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const side = Math.max(0, (window.outerWidth - window.innerWidth) / 2);
    const top = window.outerHeight - window.innerHeight - side;
    const k = dpr();
    const x0 = (window.screenX + side + r.left) * k, y0 = (window.screenY + top + r.top) * k;
    return [Math.round(x0), Math.round(y0), Math.round(x0 + r.width * k), Math.round(y0 + r.height * k)];
  }

  function boxes(map) {
    const out = {};
    for (const [k, el] of Object.entries(map)) { const b = box(el); if (b) out[k] = b; }
    return out;
  }

  async function data() {
    const r = await fetch("/data.json", { cache: "no-store" });
    return r.json();
  }

  function report(snapshot) {
    const send = () => {
      let s;
      try { s = snapshot(); } catch (e) { return; }
      fetch("/state", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(s) })
        .catch(() => {});
    };
    send();
    setInterval(send, 200);
  }

  const initials = (name) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
  // A steady colour per person, from a small calm set.
  const tones = ["#2E6F95", "#8A4F7D", "#B0603A", "#3F7D4E", "#6B5BA8", "#9A7A2E", "#3A6E73"];
  const tone = (name) => tones[[...name].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % tones.length];

  function el(tag, attrs = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) if (k !== null && k !== undefined) e.append(k.nodeType ? k : document.createTextNode(k));
    return e;
  }

  return { box, boxes, data, report, initials, tone, el };
})();
