export function fmtNum(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  return v.toFixed(digits);
}

export function fmtKt(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "–";
  const abs = Math.abs(n);
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (abs >= 10_000) return `${(n / 1_000).toFixed(1)}k`;
  if (abs >= 1_000) return `${(n / 1_000).toFixed(2)}k`;
  return String(Math.round(n));
}

export function fmtGiB(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return "–";
  const gib = bytes / 1_073_741_824;
  if (gib >= 100) return `${gib.toFixed(0)} GiB`;
  if (gib >= 10) return `${gib.toFixed(1)} GiB`;
  return `${gib.toFixed(2)} GiB`;
}

export function fmtBytes(bytes: number | null | undefined): string {
  if (!bytes || !Number.isFinite(bytes)) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
}

export function fmtSpeed(bps: number | null | undefined): string {
  if (!bps || bps <= 0) return "0 B/s";
  return `${fmtBytes(bps)}/s`;
}

export function fmtDur(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec < 0) return "–";
  const s = Math.floor(sec);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${r}s`;
  return `${r}s`;
}

export function fmtTime(ts: number | null | undefined): string {
  if (!ts) return "–";
  const d = new Date(ts > 1e12 ? ts : ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function fmtLogTs(ts: number | null | undefined): string {
  if (!ts) return "--:--:--";
  const d = new Date(ts > 1e12 ? ts : ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function modelDisplay(raw?: string | null): string {
  if (!raw) return "";
  let s = raw.trim().replace(/\\/g, "/");
  s = s.split("/").pop() || s;
  s = s.replace(/\.basalt$/i, "");
  s = s.replace(/-(nvfp4|fp8|fp16|int8|q4_k_m|q4_0|q8_0)$/i, "");
  if (s.toLowerCase().endsWith("-uncensored")) {
    s = s.slice(0, -"-uncensored".length) + "-abliterated";
  }
  return s;
}

export function fitVerdict(
  sizeGib: number,
  vramGib: number,
  ramGib: number
): { kind: "fast" | "ok" | "tight" | "no"; speedHint: string } {
  if (!sizeGib || sizeGib <= 0) return { kind: "ok", speedHint: "–" };
  const availVram = Math.max(0, vramGib - 2.5);
  const availRam = Math.max(0, ramGib - 6.0);
  if (vramGib > 0 && sizeGib <= availVram) {
    return { kind: "fast", speedHint: "80–160 tok/s" };
  }
  if (vramGib > 0 && sizeGib <= availVram + availRam * 0.85) {
    const ratio = availVram / Math.max(sizeGib, 1);
    const sp = ratio >= 0.45 ? "45–75 tok/s" : ratio >= 0.2 ? "20–45 tok/s" : "8–22 tok/s";
    return { kind: "ok", speedHint: sp };
  }
  if (availRam >= sizeGib * 0.12) {
    return { kind: "tight", speedHint: "4–12 tok/s" };
  }
  return { kind: "no", speedHint: "< 3 tok/s" };
}

export function extractPort(url: string): string {
  try {
    const u = new URL(url);
    return u.port || (u.protocol === "https:" ? "443" : "80");
  } catch {
    return "8080";
  }
}
