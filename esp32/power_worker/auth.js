// Absolute Axis - 電源 Worker 的身分驗證（T-20261214-04）
//
// 1. Cloudflare Access JWT：/api/* 在程式內再驗一次 Cf-Access-Jwt-Assertion，
//    避免 Access 設定被誤改（或繞過）時，電源指令變成任何人都能送。
//    驗證項目：RS256 簽章（Access 公鑰）、iss、aud、exp、nbf。
// 2. DEVICE_TOKEN：/device/* 的 Bearer token 改用固定時間比較。
//
// 需要的環境變數（不寫進儲存庫，部署前用 wrangler 設定）：
//   ACCESS_TEAM_DOMAIN  例如 <team>.cloudflareaccess.com（不含 https://）
//   ACCESS_AUD          Access 應用程式的 Application Audience (AUD) Tag
//   DEVICE_TOKEN        ESP32 用的 token（wrangler secret put DEVICE_TOKEN）
// 任何一個沒設定時，對應的路由一律拒絕（fail closed）。

const JWKS_TTL_MS = 60 * 60 * 1000; // 公鑰快取 1 小時；遇到沒看過的 kid 會提早重抓
const CLOCK_SKEW_S = 60;

let jwksCache = { url: null, keys: null, at: 0 };

export function _resetJwksCache() {
  jwksCache = { url: null, keys: null, at: 0 };
}

function b64urlToBytes(s) {
  if (typeof s !== "string" || !/^[A-Za-z0-9_-]*$/.test(s)) throw new Error("bad base64url");
  const b64 = s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4);
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function b64urlToJson(s) {
  return JSON.parse(new TextDecoder().decode(b64urlToBytes(s)));
}

function normalizeTeamDomain(v) {
  return String(v || "")
    .trim()
    .replace(/^https?:\/\//, "")
    .replace(/\/+$/, "");
}

async function getKeys(certsUrl, fetchImpl, forceRefresh) {
  const now = Date.now();
  if (!forceRefresh && jwksCache.url === certsUrl && jwksCache.keys && now - jwksCache.at < JWKS_TTL_MS) {
    return jwksCache.keys;
  }
  const res = await fetchImpl(certsUrl, { cf: { cacheTtl: 300 } });
  if (!res.ok) throw new Error(`certs ${res.status}`);
  const body = await res.json();
  if (!body || !Array.isArray(body.keys)) throw new Error("certs: no keys");
  jwksCache = { url: certsUrl, keys: body.keys, at: now };
  return body.keys;
}

// 回傳 { ok: true, payload } 或 { ok: false, reason }；reason 只給 log／測試用，不回給用戶端細節
export async function verifyAccessJwt(request, env, fetchImpl = fetch) {
  const team = normalizeTeamDomain(env.ACCESS_TEAM_DOMAIN);
  const aud = String(env.ACCESS_AUD || "").trim();
  if (!team || !aud) return { ok: false, reason: "not-configured" };

  const token = request.headers.get("cf-access-jwt-assertion");
  if (!token) return { ok: false, reason: "missing" };

  const parts = token.split(".");
  if (parts.length !== 3) return { ok: false, reason: "malformed" };

  let header, payload, sig;
  try {
    header = b64urlToJson(parts[0]);
    payload = b64urlToJson(parts[1]);
    sig = b64urlToBytes(parts[2]);
  } catch {
    return { ok: false, reason: "malformed" };
  }
  if (header.alg !== "RS256" || typeof header.kid !== "string") return { ok: false, reason: "alg" };

  const certsUrl = `https://${team}/cdn-cgi/access/certs`;
  let jwk;
  try {
    let keys = await getKeys(certsUrl, fetchImpl, false);
    jwk = keys.find((k) => k.kid === header.kid);
    if (!jwk) {
      keys = await getKeys(certsUrl, fetchImpl, true); // 公鑰輪替
      jwk = keys.find((k) => k.kid === header.kid);
    }
  } catch {
    return { ok: false, reason: "certs-unavailable" };
  }
  if (!jwk) return { ok: false, reason: "unknown-kid" };

  let valid = false;
  try {
    const key = await crypto.subtle.importKey(
      "jwk",
      { kty: jwk.kty, n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
      { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
      false,
      ["verify"],
    );
    const data = new TextEncoder().encode(`${parts[0]}.${parts[1]}`);
    valid = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, sig, data);
  } catch {
    valid = false;
  }
  if (!valid) return { ok: false, reason: "signature" };

  if (payload.iss !== `https://${team}`) return { ok: false, reason: "iss" };
  const auds = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (!auds.includes(aud)) return { ok: false, reason: "aud" };
  const nowS = Math.floor(Date.now() / 1000);
  if (typeof payload.exp !== "number" || payload.exp + CLOCK_SKEW_S < nowS) return { ok: false, reason: "exp" };
  if (typeof payload.nbf === "number" && payload.nbf - CLOCK_SKEW_S > nowS) return { ok: false, reason: "nbf" };

  return { ok: true, payload };
}

// 固定時間比較：先各自 SHA-256，長度一定相同，再逐位元組 XOR，不提早結束
export async function timingSafeEqualStr(a, b) {
  const enc = new TextEncoder();
  const [ha, hb] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(String(a))),
    crypto.subtle.digest("SHA-256", enc.encode(String(b))),
  ]);
  const x = new Uint8Array(ha);
  const y = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

export async function deviceAuthorized(request, env) {
  if (!env.DEVICE_TOKEN) return false;
  const got = request.headers.get("authorization") || "";
  return timingSafeEqualStr(got, `Bearer ${env.DEVICE_TOKEN}`);
}
