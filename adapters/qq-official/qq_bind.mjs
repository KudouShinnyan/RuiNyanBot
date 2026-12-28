#!/usr/bin/env node
// QQ 官方机器人扫码绑定（腾讯官方 scan-to-bind 协议 q.qq.com/lite/*，
// 同 @tencent-connect/qqbot-connector 的做法）：本地生成 AES-256 密钥
// 发给 create_bind_task，主人用手机 QQ 扫码选机器人，AppSecret 以
// AES-256-GCM 加密返回、本地解密存 credentials.json（0600）。
// 密钥不经聊天、不进仓库；主人不用手动抄 AppID/AppSecret。
//
// 用法：
//   node qq_bind.mjs qrcode      # 生成绑定二维码链接（存 bind_qr_url.txt）
//   node qq_bind.mjs bind-wait   # 等主人扫码确认（默认等 280 秒）
//   node qq_bind.mjs --selftest  # 离线自测加解密往返
// 扫码链接只给主人本人看；确认后 pending 与链接文件自动删除。
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DATA = process.env.QQ_DATA_DIR || HERE;
const CRED = path.join(DATA, "credentials.json");
const PENDING = path.join(DATA, "pending_bind.json");
const QR_URL_FILE = path.join(DATA, "bind_qr_url.txt");
const UA = "Mozilla/5.0 (compatible; RuiNyanBot qq-bind)";

function writeJson0600(file, obj) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(obj, null, 2), { mode: 0o600 });
  try { fs.chmodSync(file, 0o600); } catch {}
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let cookieHeader = "";
async function prefetchCookies() {
  try {
    const res = await fetch("https://q.qq.com/", {
      headers: { "User-Agent": UA }, redirect: "manual",
      signal: AbortSignal.timeout(20000),
    });
    const cookies = res.headers.getSetCookie?.() || [];
    cookieHeader = cookies.map((c) => c.split(";")[0]).join("; ");
  } catch { cookieHeader = ""; }
}

async function litePost(pathname, body) {
  const res = await fetch("https://q.qq.com" + pathname, {
    method: "POST",
    headers: {
      "Content-Type": "application/json", "User-Agent": UA,
      Referer: "https://q.qq.com/",
      ...(cookieHeader ? { Cookie: cookieHeader } : {}),
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  });
  const text = await res.text();
  let json;
  try { json = JSON.parse(text); }
  catch { throw new Error(`non-JSON response (HTTP ${res.status})`); }
  if (json.retcode !== 0 && json.retcode !== undefined) {
    throw new Error(`retcode=${json.retcode} msg=${json.msg || ""}`);
  }
  return json.data;
}

async function cmdQrcode() {
  await prefetchCookies();
  const key = crypto.randomBytes(32);
  const data = await litePost("/lite/create_bind_task", {
    key: key.toString("base64"),
  });
  const taskId = typeof data === "string" ? data : data?.task_id;
  if (!taskId) throw new Error("no task_id in response");
  writeJson0600(PENDING, {
    task_id: taskId, key_b64: key.toString("base64"),
    created_at: Math.floor(Date.now() / 1000),
  });
  const url = `https://q.qq.com/qqbot/openclaw/connect.html?task_id=${encodeURIComponent(taskId)}&_wv=2`;
  fs.writeFileSync(QR_URL_FILE, url, { mode: 0o600 });
  console.log(JSON.stringify({ status: "qr_ready", qr_url_file: QR_URL_FILE }));
}

export function decryptSecret(keyB64, encryptedB64) {
  const key = Buffer.from(keyB64, "base64");
  const buf = Buffer.from(encryptedB64, "base64");
  const iv = buf.subarray(0, 12);
  const tag = buf.subarray(buf.length - 16);
  const ciphertext = buf.subarray(12, buf.length - 16);
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString("utf8");
}

async function cmdBindWait(timeoutSecs = 280) {
  let pending;
  try { pending = JSON.parse(fs.readFileSync(PENDING, "utf8")); }
  catch { console.log(JSON.stringify({ status: "error", detail: "no pending bind" })); return 1; }
  await prefetchCookies();
  const deadline = Date.now() + timeoutSecs * 1000;
  let lastStatus = 0;
  while (Date.now() < deadline) {
    let data;
    try {
      data = await litePost("/lite/poll_bind_result", { task_id: pending.task_id });
    } catch { await sleep(2000); continue; }
    const obj = Array.isArray(data) ? data[0] : data;
    const status = obj?.status ?? 0;
    lastStatus = status;
    if (status === 2) {
      const appId = String(obj.bot_appid || "");
      const secret = decryptSecret(pending.key_b64, obj.bot_encrypt_secret);
      if (!appId || !secret) {
        console.log(JSON.stringify({ status: "error", detail: "missing credentials" }));
        return 1;
      }
      writeJson0600(CRED, {
        app_id: appId, app_secret: secret,
        owner_openid: obj.user_openid || null,
        created_at: Math.floor(Date.now() / 1000),
      });
      for (const f of [PENDING, QR_URL_FILE]) {
        try { fs.unlinkSync(f); } catch {}
      }
      console.log(JSON.stringify({
        status: "confirmed", app_id: appId,
        owner_bound: !!obj.user_openid, credentials_file: CRED,
      }));
      return 0;
    }
    if (status === 3) {
      console.log(JSON.stringify({ status: "expired" }));
      return 3;
    }
    await sleep(2000);
  }
  console.log(JSON.stringify({ status: "timeout", last_status: lastStatus }));
  return 4;
}

function selftest() {
  const key = crypto.randomBytes(32);
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
  const ct = Buffer.concat([cipher.update("test-secret", "utf8"), cipher.final()]);
  const packed = Buffer.concat([iv, ct, cipher.getAuthTag()]).toString("base64");
  const out = decryptSecret(key.toString("base64"), packed);
  if (out !== "test-secret") { console.error("selftest FAIL"); process.exit(1); }
  console.log("selftest ok");
}

const cmd = process.argv[2];
if (cmd === "--selftest") selftest();
else if (cmd === "qrcode") cmdQrcode().catch((e) => { console.error(e.message); process.exit(1); });
else if (cmd === "bind-wait") cmdBindWait(Number(process.argv[3]) || 280).then((c) => process.exit(c));
else { console.error("usage: qq_bind.mjs qrcode|bind-wait [secs]|--selftest"); process.exit(2); }
