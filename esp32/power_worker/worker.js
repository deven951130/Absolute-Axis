// Absolute Axis - 伺服器電源控制 Cloudflare Worker
//
// 路由：
//   GET  /               控制網頁：public/ 靜態檔，由 Workers Static Assets 直接回應，不經過這支程式（Cloudflare Access 保護）
//   GET  /api/status     目前狀態（Cloudflare Access 保護，程式內再驗 Cf-Access-Jwt-Assertion）
//   POST /api/power?action=press|force   排入電源指令（同上）
//   POST /device/sync    ESP32 定時回報狀態、取得指令（Bearer DEVICE_TOKEN，Access 需對此路徑 Bypass）
//   所有 /api/* 都要通過 Access JWT 驗證、所有 /device/* 都要 DEVICE_TOKEN，驗證過才看路由（見 auth.js）
//
// 狀態與指令佇列存在 Durable Object (PowerState)，避免 KV 最終一致性造成延遲。

import { DurableObject } from "cloudflare:workers";
import { verifyAccessJwt, deviceAuthorized } from "./auth.js";

const PENDING_TTL_MS = 60_000; // 超過 60 秒未被執行的指令自動作廢（防止 ESP32 重開機後誤按）
const ONLINE_WINDOW_MS = 15_000;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });

export class PowerState extends DurableObject {
  async load() {
    return (
      (await this.ctx.storage.get("s")) ?? {
        pc_on: null,
        temp: null,
        humid: null,
        rssi: null,
        lastSeen: 0,
        pending: null, // { id, action, at }
        seq: 0,
        lastAction: null,
        lastActionAt: 0,
      }
    );
  }

  async save(s) {
    await this.ctx.storage.put("s", s);
  }

  // 過期的待執行指令直接作廢
  expirePending(s) {
    if (s.pending && Date.now() - s.pending.at > PENDING_TTL_MS) s.pending = null;
  }

  async status() {
    const s = await this.load();
    this.expirePending(s);
    const now = Date.now();
    return {
      pc_on: s.pc_on,
      temp: s.temp,
      humid: s.humid,
      rssi: s.rssi,
      pending: s.pending !== null,
      device_online: s.lastSeen > 0 && now - s.lastSeen < ONLINE_WINDOW_MS,
      last_seen_s_ago: s.lastSeen ? Math.floor((now - s.lastSeen) / 1000) : null,
      last_action: s.lastAction,
      last_action_ago_s: s.lastActionAt ? Math.floor((now - s.lastActionAt) / 1000) : null,
    };
  }

  async queue(action) {
    const s = await this.load();
    this.expirePending(s);
    if (s.pending) return { error: "busy" };
    s.seq += 1;
    const now = Date.now();
    s.pending = { id: s.seq, action, at: now };
    s.lastAction = action;
    s.lastActionAt = now;
    await this.save(s);
    return { ok: true, id: s.seq };
  }

  // ESP32 每 2 秒呼叫一次：回報狀態、確認已執行的指令，並取回待執行指令
  async sync(report) {
    const s = await this.load();
    const now = Date.now();
    s.lastSeen = now;
    if (report.pc_on === true || report.pc_on === false || report.pc_on === null) s.pc_on = report.pc_on;
    s.temp = typeof report.temp === "number" ? report.temp : null;
    s.humid = typeof report.humid === "number" ? report.humid : null;
    s.rssi = typeof report.rssi === "number" ? report.rssi : null;

    this.expirePending(s);
    if (s.pending && typeof report.ack === "number" && report.ack >= s.pending.id) {
      s.pending = null; // 裝置已執行
    }
    await this.save(s);
    return { cmd: s.pending ? { id: s.pending.id, action: s.pending.action } : null };
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const stub = env.POWER.get(env.POWER.idFromName("main"));

    if (url.pathname === "/api" || url.pathname.startsWith("/api/")) {
      const auth = await verifyAccessJwt(request, env);
      if (!auth.ok) {
        console.warn(`access jwt rejected: ${auth.reason}`);
        return json({ error: "forbidden" }, 403);
      }
    }

    if (url.pathname === "/device" || url.pathname.startsWith("/device/")) {
      if (!(await deviceAuthorized(request, env))) return json({ error: "unauthorized" }, 401);
    }

    if (request.method === "GET" && url.pathname === "/api/status") {
      return json(await stub.status());
    }

    if (request.method === "POST" && url.pathname === "/api/power") {
      // 其他網站不能借用已登入的瀏覽器按電源鍵（worker-channel.md §3）
      const origin = request.headers.get("origin");
      if (origin !== null && origin !== url.origin) return json({ error: "bad origin" }, 403);
      const action = url.searchParams.get("action");
      if (action !== "press" && action !== "force") {
        return json({ error: "action must be press or force" }, 400);
      }
      const result = await stub.queue(action);
      return result.error ? json(result, 409) : json(result);
    }

    if (request.method === "POST" && url.pathname === "/device/sync") {
      let report;
      try {
        report = await request.json();
      } catch {
        return json({ error: "invalid json" }, 400);
      }
      return json(await stub.sync(report));
    }

    return new Response("Not found", { status: 404 });
  },
};
