// Shared by the Live run page and the landing hero: server-sent events over fetch, and float32 pose decoding.

export const f32 = (b64: string): Float32Array => {
  const s = atob(b64), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return new Float32Array(u.buffer);
};

/** Server-sent events over fetch (cancellable; failures surface as errors, not silent retries). */
export async function stream(url: string, signal: AbortSignal, on: (ev: string, data: any) => void): Promise<void> {
  const r = await fetch(url, { signal });
  if (!r.ok || !r.body) throw new Error((await r.json().catch(() => null))?.error ?? `HTTP ${r.status}`);
  const rd = r.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await rd.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = /^event: (.*)$/m.exec(block)?.[1], data = /^data: (.*)$/m.exec(block)?.[1];
      if (ev && data) on(ev, JSON.parse(data));
    }
  }
}
