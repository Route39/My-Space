import stampApi from "@/lib/api";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Camera, X } from "lucide-react";

const MAP_ZOOM = 16;

function loadImg(src) {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function tileOf(lat, lng, z) {
  const n = 2 ** z;
  const r = (lat * Math.PI) / 180;
  return {
    x: ((lng + 180) / 360) * n,
    y: ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n,
  };
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function wrap(ctx, text, maxW) {
  const words = String(text || "").split(/\s+/);
  const lines = [];
  let line = "";
  for (const w of words) {
    const test = line ? `${line} ${w}` : w;
    if (ctx.measureText(test).width > maxW && line) { lines.push(line); line = w; }
    else line = test;
  }
  if (line) lines.push(line);
  return lines;
}

function istStamp(ms) {
  const d = new Date(ms + 5.5 * 3600 * 1000);
  const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const p = (n) => String(n).padStart(2, "0");
  let h = d.getUTCHours();
  const ap = h >= 12 ? "PM" : "AM";
  h = h % 12 || 12;
  return `${days[d.getUTCDay()]}, ${p(d.getUTCDate())}/${p(d.getUTCMonth() + 1)}/${d.getUTCFullYear()} ${p(h)}:${p(d.getUTCMinutes())} ${ap} IST`;
}

async function drawStamp(video, info) {
  const W = 720;
  const H = Math.round((W * (video.videoHeight || video.naturalHeight)) / (video.videoWidth || video.naturalWidth));
  const c = document.createElement("canvas");
  c.width = W; c.height = H + 180;
  const ctx = c.getContext("2d");
  ctx.drawImage(video, 0, 0, W, H);

  // Route39 logo (top-right)
  const logo = await loadImg("/route39-logo.png");
  if (logo) {
    const lw = 130, lh = (lw * logo.height) / logo.width;
    ctx.fillStyle = "rgba(255,255,255,0.85)";
    roundRect(ctx, W - lw - 26, 14, lw + 12, lh + 12, 10);
    ctx.fill();
    ctx.drawImage(logo, W - lw - 20, 20, lw, lh);
  }

  // bottom band
  const bh = 180, by = H;
  ctx.fillStyle = "#111827";
  ctx.fillRect(0, by, W, bh);

  // map thumbnail
  const ms = 150, mx = 12, my = by + 8;
  ctx.fillStyle = "#e5e7eb";
  ctx.fillRect(mx, my, ms, ms);
  const t = tileOf(info.lat, info.lng, MAP_ZOOM);
  const tileX = Math.floor(t.x), tileY = Math.floor(t.y);
  const px = (t.x - tileX) * 256, py = (t.y - tileY) * 256;
  const tile = await loadImg(`${stampApi.defaults.baseURL}/map-tile/${MAP_ZOOM}/${tileX}/${tileY}.png`);
  let pinX = mx + ms / 2, pinY = my + ms / 2;
  if (tile) {
    const sx = Math.min(Math.max(px - 64, 0), 128), sy = Math.min(Math.max(py - 64, 0), 128);
    ctx.drawImage(tile, sx, sy, 128, 128, mx, my, ms, ms);
    pinX = mx + ((px - sx) / 128) * ms;
    pinY = my + ((py - sy) / 128) * ms;
  }
  ctx.beginPath(); ctx.arc(pinX, pinY, 9, 0, Math.PI * 2);
  ctx.fillStyle = "#ef4444"; ctx.fill();
  ctx.lineWidth = 3; ctx.strokeStyle = "#fff"; ctx.stroke();
  ctx.fillStyle = "#fff"; ctx.font = "10px sans-serif";
  ctx.fillText("© OpenStreetMap", mx, by + bh - 6);

  // text
  const tx = mx + ms + 14, maxW = W - tx - 12;
  let y = by + 30;
  ctx.font = "bold 21px sans-serif";
  for (const line of wrap(ctx, info.address || "Address unavailable", maxW).slice(0, 2)) { ctx.fillText(line, tx, y); y += 26; }
  ctx.font = "18px sans-serif";
  ctx.fillText(`Lat ${info.lat.toFixed(6)}°  Long ${info.lng.toFixed(6)}°`, tx, y); y += 26;
  ctx.fillText(istStamp(Date.now() + (info.skew || 0)), tx, y); y += 26;
  ctx.fillText(`${info.name || ""} · ${info.company || "Route39"}`, tx, y);
  return c.toDataURL("image/jpeg", 0.8);
}

export default function SelfieCheckIn({ open, info, onClose, onCapture }) {
  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setErr("");
    (async () => {
      try {
        const st = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 960 } }, audio: false,
        });
        if (cancelled) { st.getTracks().forEach((t) => t.stop()); return; }
        streamRef.current = st;
        if (videoRef.current) { videoRef.current.srcObject = st; await videoRef.current.play().catch(() => {}); }
      } catch (e) {
        setErr(`Live camera could not open (${window.isSecureContext ? e.name : "page is not https"}). Allow camera permission, or use the button below.`);
      }
    })();
    return () => {
      cancelled = true;
      streamRef.current?.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    };
  }, [open]);

  const capture = async () => {
    const v = videoRef.current;
    if (!v || !v.videoWidth || !info) return;
    setBusy(true);
    try {
      const url = await drawStamp(v, info);
      streamRef.current?.getTracks().forEach((t) => t.stop());
      await onCapture(url);
    } finally {
      setBusy(false);
    }
  };

  // Fallback when the live camera cannot open: use the phone's own camera app
  const captureFile = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !info) return;
    setBusy(true);
    const src = URL.createObjectURL(file);
    try {
      const img = await loadImg(src);
      if (!img) { setErr("Could not read the photo. Please take it again."); return; }
      await onCapture(await drawStamp(img, info));
    } finally {
      URL.revokeObjectURL(src);
      setBusy(false);
    }
  };

  if (!open) return null;
  return createPortal(
    <div className="fixed inset-0 z-[100] bg-black/90 flex items-center justify-center p-4">
      <div className="w-full max-w-md">
        <div className="flex items-center justify-between text-white mb-3">
          <p className="font-heading font-semibold">Take a selfie to check {info?.mode === "out" ? "out" : "in"}</p>
          <button onClick={onClose} className="p-2 rounded-full hover:bg-white/10" aria-label="Cancel"><X className="w-5 h-5" /></button>
        </div>
        {err ? (
          <p className="text-sm text-red-300 bg-red-500/10 rounded-xl p-3">{err}</p>
        ) : (
          <video ref={videoRef} playsInline muted autoPlay className="w-full rounded-2xl bg-black" style={{ transform: "scaleX(-1)" }} />
        )}
        <p className="text-xs text-slate-300 mt-2 truncate">📍 {info?.address || "Locating…"}</p>
        {err && (
          <label className="mt-4 w-full py-4 rounded-2xl bg-emerald-500 text-white font-heading font-semibold text-lg flex items-center justify-center gap-2 cursor-pointer">
            <Camera className="w-5 h-5" /> {busy ? "Please wait…" : "Open Front Camera"}
            <input type="file" accept="image/*" capture="user" className="hidden" disabled={busy} onChange={captureFile} />
          </label>
        )}
        <button style={err ? { display: "none" } : undefined} onClick={capture} disabled={busy || !!err}
          className="mt-4 w-full py-4 rounded-2xl bg-emerald-500 hover:bg-emerald-600 text-white font-heading font-semibold text-lg flex items-center justify-center gap-2 disabled:opacity-60">
          <Camera className="w-5 h-5" /> {info?.mode === "out"
            ? (busy ? "Checking out…" : "Capture & Check Out")
            : (busy ? "Checking in…" : "Capture & Check In")}
        </button>
      </div>
    </div>,
    document.body
  );
}
