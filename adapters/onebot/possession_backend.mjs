#!/usr/bin/env node
// Minimal go-cqhttp-compatible HTTP API (OneBot v11 subset) on top of the
// QQ official-bot bridge, for the owner's own client （锐喵CQ）. No dependencies.
//
// Inbound events are produced by qq.mjs into data/onebot_events.jsonl and
// served here via long-polling /get_updates (go-cqhttp extension).
// Outbound sends map numeric ids back to openids via data/onebot_idmap.json
// and call the official QQ Bot API directly.
//
// Security: binds 127.0.0.1 only. Every request needs the access token from
// data/onebot_token.txt (generated 0600 on first run), via
// "Authorization: Bearer <token>" or ?access_token=<token>.
// Private sends are restricted to the bound owner / users who have C2C'd
// the bot; group sends to owner-approved groups only. To expose this beyond
// localhost, put a tunnel/reverse proxy in front — do not bind 0.0.0.0.
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const DATA = process.env.QQ_DATA_DIR || path.join(ROOT, "..", "..", "data");
const CRED = path.join(DATA, "credentials.json");
const STATE = path.join(DATA, "state.json");
const ALLOW = path.join(DATA, "allow.json");
const CHATLOG = path.join(DATA, "chatlog.jsonl");
const EVENTS = path.join(DATA, "onebot_events.jsonl");
const IDMAP = path.join(DATA, "onebot_idmap.json");
const OFFSET_FILE = path.join(DATA, "onebot_offset.json");
const TOKEN_FILE = path.join(DATA, "onebot_token.txt");
const PROFILES = path.join(DATA, "onebot_profiles.json");
const SENT_MESSAGES = path.join(DATA, "sent_messages.jsonl");
// Bot's own avatar (锐喵 character art the owner provided); served by
// /get_avatar for self_id. Falls back to a generated initial avatar.
const SELF_AVATAR_CANDIDATES = [
  process.env.ONEBOT_SELF_AVATAR,
  path.join(DATA, "menu", "ruimiao-menu.png"),
].filter(Boolean);
// Known display names for seeding profiles before any inbound event.
// The official API exposes neither group names nor nicknames up front, so:
// owner nickname defaults to 主人 (owner's QQ nickname, ONEBOT_OWNER_NAME
// overrides); when exactly one group is approved its known name is used
// (ONEBOT_GROUP_NAME overrides), otherwise a 群<id> placeholder. Real
// sender nicknames from inbound events overwrite these seeds.
const OWNER_NAME = process.env.ONEBOT_OWNER_NAME || "主人";  // 部署方改自己的昵称
const KNOWN_GROUP_NAME = process.env.ONEBOT_GROUP_NAME || "示例群原铁&轻度玩机";
const HOST = "127.0.0.1";
const PORT = Number(process.env.ONEBOT_PORT) || 5700;
const NICKNAME = process.env.ONEBOT_NICKNAME || "锐喵";
// Virtual admin contact (2026-12-20): a fake friend in the client list.
// Messages sent to it are intercepted locally as owner admin commands
// (whitelist only, never arbitrary shell) and answered by injecting a
// private message event from this contact. ID 10000 is reserved: hash
// mappings live in 1..0x7fffffff but in practice are large; assign()
// below and qq.mjs numericIdFor() both skip this id so it cannot collide
// with a mapped user/group or the bot self_id (10-digit app_id).
const ADMIN_ID = 10000;
const ADMIN_NAME = process.env.ONEBOT_ADMIN_NAME || "锐喵管理";
const ADMIN_LOG = path.join(DATA, "onebot_admin.log");
const ADMIN_DRY_RUN = process.env.ONEBOT_ADMIN_DRY_RUN === "1";

const now = () => Math.floor(Date.now() / 1000);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function ensureData() {
  fs.mkdirSync(DATA, { recursive: true, mode: 0o700 });
}
function readJson(file, dflt = null) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return dflt;
  }
}
function writeJson(file, obj) {
  ensureData();
  const tmp = file + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(obj), { mode: 0o600 });
  fs.renameSync(tmp, file);
}

function loadToken() {
  ensureData();
  try {
    const t = fs.readFileSync(TOKEN_FILE, "utf8").trim();
    if (t) {
      try {
        fs.chmodSync(TOKEN_FILE, 0o600);
      } catch {}
      return t;
    }
  } catch {}
  const t = crypto.randomBytes(24).toString("hex");
  fs.writeFileSync(TOKEN_FILE, t + "\n", { mode: 0o600 });
  return t;
}
const ACCESS_TOKEN = loadToken();

function tokenOk(given) {
  if (!given || typeof given !== "string") return false;
  const a = Buffer.from(given);
  const b = Buffer.from(ACCESS_TOKEN);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

// ------------------------------------------------------------ QQ API send

let tokenCache = { value: null, exp: 0 };
async function accessToken() {
  if (tokenCache.value && tokenCache.exp > now() + 60) return tokenCache.value;
  const cred = readJson(CRED);
  if (!cred) throw new Error("not_bound");
  const res = await fetch("https://bots.qq.com/app/getAppAccessToken", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ appId: cred.app_id, clientSecret: cred.app_secret }),
    signal: AbortSignal.timeout(12000),
  });
  const json = await res.json().catch(() => ({}));
  if (!json.access_token) throw new Error(`token failed HTTP ${res.status}`);
  tokenCache = { value: json.access_token, exp: now() + (Number(json.expires_in) || 7200) };
  return tokenCache.value;
}

async function qqSend(pathname, content) {
  const token = await accessToken();
  const base = readJson(STATE, {}).api_base || "https://api.sgroup.qq.com";
  const res = await fetch(base + pathname, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `QQBot ${token}` },
    body: JSON.stringify(/<qqbot-at-(user|everyone)\b/.test(content)
      ? { msg_type: 2, markdown: { content } }
      : { content, msg_type: 0 }),
    signal: AbortSignal.timeout(30000),
  });
  const json = await res.json().catch(() => ({}));
  if (res.status >= 400 || (json.code && json.code !== 0)) {
    const err = new Error(json.message || `HTTP ${res.status}`);
    err.qqCode = json.code ?? null;
    throw err;
  }
  return json;
}

// ------------------------------------------------------------ id mapping

// Pre-seed mappings for the owner and approved groups so the client can
// send before those peers' next inbound message creates the mapping.
function seedIdmap() {
  const allow = readJson(ALLOW, {});
  const idmap = readJson(IDMAP, { users: {}, groups: {}, seen_msg_ids: [] });
  idmap.users = idmap.users || {};
  idmap.groups = idmap.groups || {};
  idmap.seen_msg_ids = Array.isArray(idmap.seen_msg_ids) ? idmap.seen_msg_ids : [];
  const assign = (table, openid, extra = {}) => {
    if (!openid) return;
    if (table[openid] && Number.isInteger(table[openid].id)) {
      Object.assign(table[openid], extra);
      return;
    }
    const taken = new Set(Object.values(table).map((v) => v && v.id));
    taken.add(ADMIN_ID); // reserved for the virtual admin contact
    let id =
      parseInt(crypto.createHash("sha256").update(String(openid)).digest("hex").slice(0, 8), 16) &
      0x7fffffff;
    if (!id) id = 1;
    while (taken.has(id)) id = id >= 0x7fffffff ? 1 : id + 1;
    table[openid] = { ...(table[openid] || {}), id, ...extra };
  };
  for (const openid of allow.owner_openids || []) assign(idmap.users, openid, { c2c: true });
  for (const g of allow.approved_groups || []) assign(idmap.groups, g);
  writeJson(IDMAP, idmap);
}
seedIdmap();

function reverseLookup(kind, numericId) {
  const idmap = readJson(IDMAP, { users: {}, groups: {} });
  const table = kind === "group" ? idmap.groups || {} : idmap.users || {};
  for (const [openid, v] of Object.entries(table)) {
    if (v && v.id === numericId) return { openid, meta: v };
  }
  return null;
}


// ------------------------------------------------------------ profiles

function loadProfiles() {
  const p = readJson(PROFILES, null);
  if (p && typeof p === "object") {
    p.users = p.users || {};
    p.groups = p.groups || {};
    return p;
  }
  return { users: {}, groups: {} };
}

// Seed owner + approved groups (and backfill from past events) so the
// client's friend/group lists are non-empty before the next message.
function seedProfiles() {
  const allow = readJson(ALLOW, {});
  const idmap = readJson(IDMAP, { users: {}, groups: {} });
  const profiles = loadProfiles();
  const t = now();
  // Virtual admin contact: always in the friend list.
  profiles.users[ADMIN_ID] = {
    ...(profiles.users[ADMIN_ID] || {}),
    nickname: ADMIN_NAME,
    name_source: "virtual-admin",
    friend: true,
    last_seen: profiles.users[ADMIN_ID]?.last_seen || t,
  };
  for (const openid of allow.owner_openids || []) {
    const id = idmap.users?.[openid]?.id;
    if (!id) continue;
    const u = profiles.users[id] || {};
    profiles.users[id] = {
      ...u,
      nickname: u.nickname || OWNER_NAME,
      name_source: u.name_source || "seed-owner-default",
      friend: true,
      last_seen: u.last_seen || t,
    };
  }
  const approved = allow.approved_groups || [];
  for (const openid of approved) {
    const id = idmap.groups?.[openid]?.id;
    if (!id) continue;
    const g = profiles.groups[id] || {};
    const seeded = approved.length === 1;
    profiles.groups[id] = {
      ...g,
      name: g.name && g.name_source !== "placeholder" ? g.name : seeded ? KNOWN_GROUP_NAME : g.name || `群${id}`,
      name_source: g.name_source && g.name_source !== "placeholder" ? g.name_source : seeded ? "seed-known-single-approved-group" : "placeholder",
      members: g.members || {},
      last_seen: g.last_seen || t,
    };
  }
  // Backfill users/members from already-recorded events (sender nicknames).
  try {
    for (const line of fs.readFileSync(EVENTS, "utf8").split("\n")) {
      if (!line.trim()) continue;
      let ev;
      try { ev = JSON.parse(line); } catch { continue; }
      const uid = ev.user_id;
      if (!uid) continue;
      const nick = ev.sender?.nickname || "";
      const u = profiles.users[uid] || {};
      profiles.users[uid] = {
        ...u,
        nickname: nick || u.nickname || `QQ用户${uid}`,
        ...(ev.message_type === "private" ? { friend: true } : {}),
        last_seen: Math.max(u.last_seen || 0, ev.time || 0),
      };
      if (ev.message_type === "group" && ev.group_id) {
        const g = profiles.groups[ev.group_id] || { name: ev.group_name || `群${ev.group_id}`, members: {} };
        g.members = g.members || {};
        const m = g.members[uid] || {};
        g.members[uid] = {
          ...m,
          nickname: nick || m.nickname || profiles.users[uid].nickname,
          card: ev.sender?.card || nick || m.card || "",
          role: ev.sender?.role || m.role || "member",
          last_seen: Math.max(m.last_seen || 0, ev.time || 0),
        };
        if (ev.group_name && (!g.name || g.name_source === "placeholder")) g.name = ev.group_name;
        g.last_seen = Math.max(g.last_seen || 0, ev.time || 0);
        profiles.groups[ev.group_id] = g;
      }
    }
  } catch {}
  writeJson(PROFILES, profiles);
}
seedProfiles();

function profileUser(id) {
  return loadProfiles().users[id] || null;
}
function profileGroup(id) {
  return loadProfiles().groups[id] || null;
}
function memberInfo(groupId, userId, m) {
  return {
    group_id: groupId,
    user_id: userId,
    nickname: m.nickname || `QQ用户${userId}`,
    card: m.card || "",
    sex: "unknown",
    age: 0,
    area: "",
    join_time: 0,
    last_sent_time: m.last_seen || 0,
    level: "",
    role: m.role || "member",
    unfriendly: false,
    title: "",
    title_expire_time: 0,
    card_changeable: false,
  };
}

// ------------------------------------------------------------ avatars
// Numeric ids here are hash mappings, NOT real QQ numbers, so the usual
// q1.qlogo.cn/g?b=qq&nk=<id> avatar URL would show a stranger's avatar.
// /get_avatar serves a locally generated initial-letter PNG instead
// (bot self_id gets the real 锐喵 artwork when present).

const AVATAR_COLORS = [
  [0x5b, 0x8d, 0xef], [0xef, 0x7d, 0x5b], [0x3f, 0xb8, 0x7f], [0x9b, 0x6d, 0xd6],
  [0xe0, 0x5a, 0x8a], [0x2f, 0xa8, 0xa0], [0xd9, 0x8a, 0x2b], [0x6b, 0x7f, 0xd9],
];

function initialAvatarPng(name, numericId, size) {
  const label = [...String(name || "?").trim()][0] || "?";
  const [r, g, b] = AVATAR_COLORS[Math.abs(numericId) % AVATAR_COLORS.length];
  // PIL renders the CJK initial properly; fall back to a plain colour
  // block PNG (pure Node, below) if python3/PIL is unavailable.
  const script = `
import sys, io
from PIL import Image, ImageDraw, ImageFont
label, size = sys.argv[1], int(sys.argv[2])
r, g, b = int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
img = Image.new("RGB", (size, size), (r, g, b))
d = ImageDraw.Draw(img)
font = None
for path in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
    try:
        font = ImageFont.truetype(path, int(size * 0.52)); break
    except Exception:
        pass
if font is None:
    font = ImageFont.load_default()
box = d.textbbox((0, 0), label, font=font)
d.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]),
       label, font=font, fill=(255, 255, 255))
buf = io.BytesIO(); img.save(buf, "PNG"); sys.stdout.buffer.write(buf.getvalue())
`;
  try {
    const out = spawnSync("python3", ["-c", script, label, String(size), String(r), String(g), String(b)],
      { maxBuffer: 4 * 1024 * 1024, timeout: 10000 });
    if (out.status === 0 && out.stdout?.length > 8) return out.stdout;
  } catch {}
  return solidPng(size, r, g, b);
}

// Minimal PNG encoder (solid colour) as avatar fallback.
function solidPng(size, r, g, b) {
  const crcTable = [];
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  const crc32 = (buf) => {
    let c = 0xffffffff;
    for (const byte of buf) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(body));
    return Buffer.concat([len, body, crc]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; ihdr[9] = 2; // 8-bit RGB
  const row = Buffer.alloc(1 + size * 3);
  for (let x = 0; x < size; x++) { row[1 + x * 3] = r; row[2 + x * 3] = g; row[3 + x * 3] = b; }
  const raw = Buffer.concat(Array.from({ length: size }, () => row));
  // zlib stored (uncompressed) blocks
  const blocks = [];
  for (let off = 0; off < raw.length; off += 65535) {
    const part = raw.subarray(off, off + 65535);
    const head = Buffer.alloc(5);
    head[0] = off + part.length >= raw.length ? 1 : 0;
    head.writeUInt16LE(part.length, 1);
    head.writeUInt16LE(0xffff - part.length, 3);
    blocks.push(head, part);
  }
  let a = 1, bb = 0;
  for (const byte of raw) { a = (a + byte) % 65521; bb = (bb + a) % 65521; }
  const adlerBuf = Buffer.alloc(4); adlerBuf.writeUInt32BE(((bb << 16) | a) >>> 0);
  const idat = Buffer.concat([Buffer.from([0x78, 0x01]), ...blocks, adlerBuf]);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr), chunk("IDAT", idat), chunk("IEND", Buffer.alloc(0)),
  ]);
}

function sendPng(res, buf) {
  res.writeHead(200, { "Content-Type": "image/png", "Content-Length": buf.length, "Cache-Control": "max-age=86400" });
  res.end(buf);
}

// ------------------------------------------------------------ message text

function cqUnescape(s) {
  return String(s)
    .replace(/&#91;/g, "[")
    .replace(/&#93;/g, "]")
    .replace(/&#44;/g, ",")
    .replace(/&amp;/g, "&");
}

// Classic QQ face id -> Unicode emoji. The official bot API has no face
// segment, so [CQ:face,id=N] from the J2ME client becomes the closest
// emoji instead of a "[face暂不支持]" placeholder in the group.
const QQ_FACE_EMOJI = {
  0: "🙂", 1: "😕", 2: "😍", 3: "😳", 4: "😎", 5: "😢", 6: "😊",
  7: "🤐", 8: "😴", 9: "😭", 10: "😅", 11: "😡", 12: "😜", 13: "😁",
  14: "😮", 15: "😞", 16: "🆒", 17: "😰", 18: "😱", 19: "🤮", 20: "🤭",
  21: "🥰", 22: "🙄", 23: "😤", 24: "🤤", 25: "🥱", 26: "😨", 27: "😓",
  28: "😄", 29: "🪖", 30: "💪", 31: "🤬", 32: "❓", 33: "🤫", 34: "😵",
  35: "😖", 36: "😩", 37: "💀", 38: "🔨", 39: "👋", 40: "😅", 41: "👃",
  42: "👏", 43: "😳", 44: "😏", 45: "😤", 46: "😤", 47: "🥱", 48: "👎",
  49: "🥺", 50: "😢", 51: "😈", 52: "😘", 53: "😱", 54: "🥺", 55: "🔪",
  56: "🍉", 57: "🍺", 58: "🏀", 59: "🏓", 60: "☕", 61: "🍚", 62: "🐷",
  63: "🌹", 64: "🥀", 65: "💋", 66: "❤️", 67: "💔", 68: "🎂", 69: "⚡",
  70: "💣", 71: "🔪", 72: "⚽", 73: "🐞", 74: "💩", 75: "🌙", 76: "☀️",
  77: "🎁", 78: "🤗", 79: "👍", 80: "👎", 81: "🤝", 82: "✌️", 83: "🙏",
  84: "🫰", 85: "✊", 86: "👎", 87: "🫶", 88: "🙅", 89: "👌", 90: "💕",
  91: "😘", 92: "🤸", 93: "🥶", 94: "😡", 95: "🔄", 96: "🙇", 97: "↩️",
  98: "🪢", 99: "👋", 100: "🤩", 101: "🕺", 102: "💋", 103: "☯️", 104: "☯️",
};

function faceText(id) {
  try { fs.appendFileSync(path.join(DATA, "onebot_face.log"), `${new Date().toISOString()} face id=${id}\n`); } catch {}
  return QQ_FACE_EMOJI[Number(id)] || "🙂";
}

// Convert an OneBot message (CQ string or segment array) to plain text the
// official API accepts. at-segments become <qqbot-at-user> mentions
// (markdown, group only renders that form) when the
// numeric id is known; face segments become Unicode emoji; other segment
// types (image/record/...) are dropped with a placeholder so the sender
// notices they did not go through.
function messageToText(message, autoEscape) {
  if (Array.isArray(message)) {
    let out = "";
    for (const seg of message) {
      const type = seg?.type;
      const data = seg?.data || {};
      if (type === "text") out += String(data.text || "");
      else if (type === "at") out += atText(data.qq);
      else if (type === "face") out += faceText(data.id);
      else if (type) out += `[${type}暂不支持]`;
    }
    return out.trim();
  }
  const raw = String(message ?? "");
  if (autoEscape) return raw.trim();
  let out = "";
  let last = 0;
  const re = /\[CQ:([a-zA-Z0-9_-]+)((?:,[^\]]*)?)\]/g;
  let m;
  while ((m = re.exec(raw))) {
    out += cqUnescape(raw.slice(last, m.index));
    const type = m[1];
    const params = {};
    for (const pair of (m[2] || "").split(",").filter(Boolean)) {
      const i = pair.indexOf("=");
      if (i > 0) params[pair.slice(0, i)] = cqUnescape(pair.slice(i + 1));
    }
    if (type === "at") out += atText(params.qq);
    else if (type === "face") out += faceText(params.id);
    else out += `[${type}暂不支持]`;
    last = m.index + m[0].length;
  }
  out += cqUnescape(raw.slice(last));
  return out.trim();
}

function atText(qq) {
  if (String(qq) === "all") return "<qqbot-at-everyone /> ";
  const hit = reverseLookup("user", Number(qq));
  return hit ? `<qqbot-at-user id="${hit.openid}" /> ` : `@${qq} `;
}

// ------------------------------------------------------------ get_updates

// Consumer state, persisted in onebot_offset.json so a restart does not
// replay old events. Single-consumer semantics, like go-cqhttp's
// long-polling: whoever polls first gets the events.
//   offset:  byte position in onebot_events.jsonl already consumed
//   pending: events kept by a backlog trim (below) that have not been
//            handed to the client yet, in original order
function loadConsumerState() {
  const o = readJson(OFFSET_FILE, {});
  return {
    offset: Number.isInteger(o.offset) && o.offset >= 0 ? o.offset : 0,
    pending: Array.isArray(o.pending) ? o.pending : [],
  };
}
function saveConsumerState(offset, pending) {
  writeJson(OFFSET_FILE, { offset, pending });
}
function loadOffset() {
  return loadConsumerState().offset;
}

// Backlog trim (2026-12-20, owner-set rule): the tunnel is opened on
// demand, so after a long offline stretch the unconsumed backlog can be
// thousands of events and would flood the client on connect. When the
// backlog exceeds BACKLOG_THRESHOLD events, keep only the most recent
// BACKLOG_PER_CHAT events per conversation (busy groups are cut, quiet
// chats keep everything; not time-based, since volume varies). Below
// the threshold nothing is dropped. The events file itself is never
// rewritten (qq.mjs keeps appending); the kept events move into the
// persisted pending queue above and the offset advances past the whole
// snapshot, so new appends after the snapshot are consumed normally
// once pending drains. Pending is served in limit-sized batches and
// survives restarts without re-sending batches already handed out
// (state is saved before each batch is returned: at-most-once, same
// as the plain offset behaviour).
const BACKLOG_THRESHOLD =
  Number(process.env.ONEBOT_BACKLOG_THRESHOLD) > 0
    ? Number(process.env.ONEBOT_BACKLOG_THRESHOLD) : 200;
const BACKLOG_PER_CHAT =
  Number(process.env.ONEBOT_BACKLOG_PER_CHAT) > 0
    ? Number(process.env.ONEBOT_BACKLOG_PER_CHAT) : 30;

function chatKey(ev) {
  if (ev.message_type === "group") return `g:${ev.group_id}`;
  if (ev.message_type === "private") {
    // Inbound private: peer is user_id. message_sent private: user_id
    // is the bot itself, peer is target_id. Pair them in one chat.
    const peer = ev.post_type === "message_sent"
      ? (ev.target_id ?? ev.user_id) : ev.user_id;
    return `p:${peer}`;
  }
  return `x:${ev.post_type || "unknown"}`;
}

function trimBacklog(events) {
  const counts = new Map();
  const kept = [];
  for (let i = events.length - 1; i >= 0; i--) {
    const key = chatKey(events[i]);
    const n = (counts.get(key) || 0) + 1;
    counts.set(key, n);
    if (n <= BACKLOG_PER_CHAT) kept.push(events[i]);
  }
  return kept.reverse();
}

// Read every complete line starting at `offset` as {event, end} entries
// (event is null for blank/unparseable lines, which are skipped but
// still consume bytes). A trailing partial line is left for later.
// Returns {entries, nextOffset, reset} where reset means the file was
// truncated/rotated and offset restarted from 0.
function readEventEntries(offset) {
  let size;
  try {
    size = fs.statSync(EVENTS).size;
  } catch {
    return { entries: [], nextOffset: 0, reset: offset !== 0 };
  }
  let reset = false;
  if (size < offset) { offset = 0; reset = true; }
  if (size === offset) return { entries: [], nextOffset: offset, reset };
  const fd = fs.openSync(EVENTS, "r");
  try {
    const buf = Buffer.alloc(size - offset);
    fs.readSync(fd, buf, 0, buf.length, offset);
    const lines = buf.toString("utf8").split("\n");
    // Last element is "" (file ends with newline) or a partial line.
    const complete = lines.slice(0, -1);
    const entries = [];
    let pos = offset;
    for (const line of complete) {
      pos += Buffer.byteLength(line, "utf8") + 1;
      let event = null;
      if (line.trim()) {
        try { event = JSON.parse(line); } catch {}
      }
      entries.push({ event, end: pos });
    }
    return { entries, nextOffset: pos, reset };
  } finally {
    fs.closeSync(fd);
  }
}

// Serialize long-polls so concurrent clients cannot double-consume.
let pollChain = Promise.resolve();
function getUpdates(timeoutSecs, limit) {
  const run = async () => {
    let { offset, pending } = loadConsumerState();
    const deadline = Date.now() + timeoutSecs * 1000;
    for (;;) {
      if (pending.length) {
        const batch = pending.slice(0, limit);
        pending = pending.slice(batch.length);
        saveConsumerState(offset, pending);
        return batch;
      }
      const { entries, nextOffset, reset } = readEventEntries(offset);
      if (reset) offset = 0;
      const events = entries.filter((e) => e.event).map((e) => e.event);
      if (events.length > BACKLOG_THRESHOLD) {
        pending = trimBacklog(events);
        offset = nextOffset;
        continue; // serve first batch from pending (and persist state)
      }
      if (events.length) {
        // Small backlog: hand out up to limit, advance offset only
        // past the lines actually walked.
        const batch = [];
        let walkedEnd = offset;
        for (const e of entries) {
          if (batch.length >= limit) break;
          walkedEnd = e.end;
          if (e.event) batch.push(e.event);
        }
        offset = walkedEnd;
        saveConsumerState(offset, pending);
        return batch;
      }
      if (nextOffset !== offset || reset) {
        // Only blank/bad lines (or a rotation): consume them so the
        // poll does not spin on the same bytes.
        offset = nextOffset;
        saveConsumerState(offset, pending);
      }
      if (Date.now() >= deadline) return [];
      await sleep(250);
    }
  };
  const p = pollChain.then(run, run);
  pollChain = p.catch(() => {});
  return p;
}

// ------------------------------------------------------------ admin contact
// Owner-only management window inside the client: messages to ADMIN_ID
// never reach QQ. Commands are a fixed whitelist; there is deliberately
// no arbitrary command execution. Replies are injected into the event
// stream as private messages from the virtual contact, so the client
// receives them via get_updates like any friend's message. qq.mjs only
// appends inbound events to the same file and never reads admin commands,
// so this cannot trigger the bot's chat logic.

const BRIDGES = {
  qq: {
    label: "QQ桥", unit: "qq-bridge",
    log: path.join(DATA, "daemon.log"),
    state: STATE,
  },
  tg: {
    label: "Telegram桥", unit: "telegram-bridge",
    log: path.join(ROOT, "..", "telegram-bridge", "data", "daemon.log"),
    state: path.join(ROOT, "..", "telegram-bridge", "data", "state.json"),
  },
  dc: {
    label: "Discord桥", unit: "discord-bridge",
    log: path.join(ROOT, "..", "discord-bridge", "data", "daemon.log"),
    state: path.join(ROOT, "..", "discord-bridge", "data", "state.json"),
  },
  onebot: {
    label: "夺舍后端", unit: "onebot-http",
    log: path.join(DATA, "onebot_http.log"),
    state: null,
  },
};
const BRIDGE_ALIASES = {
  qq: "qq", telegram: "tg", tg: "tg", discord: "dc", dc: "dc",
  onebot: "onebot", "夺舍": "onebot",
};

function auditAdmin(command, detail, result) {
  try {
    ensureData();
    fs.appendFileSync(ADMIN_LOG,
      JSON.stringify({ at: now(), command, detail, result }) + "\n",
      { mode: 0o600 });
    try { fs.chmodSync(ADMIN_LOG, 0o600); } catch {}
  } catch {}
}

// Strip anything credential-shaped before log text leaves this machine.
function sanitizeLogText(text) {
  let out = String(text || "");
  if (ACCESS_TOKEN) out = out.split(ACCESS_TOKEN).join("<redacted>");
  out = out
    .replace(/ROBOT1\.0_[A-Za-z0-9_\-]+/g, "<openid>")
    .replace(/\b[0-9A-Fa-f]{32}\b/g, "<openid>")
    .replace(/(access_token|app_secret|client_secret|token|secret|password|cookie|authkey|authorization)\s*[:=]\s*\S+/gi,
      "$1=<redacted>")
    .replace(/Bearer\s+\S+/gi, "Bearer <redacted>")
    .replace(/QQBot\s+\S+/gi, "QQBot <redacted>")
    .replace(/([?&](?:access_token|token|key)=)[^&\s]+/gi, "$1<redacted>");
  return out;
}

function unitActive(unit) {
  try {
    const r = spawnSync("systemctl", ["is-active", unit],
      { encoding: "utf8", timeout: 5000 });
    return (r.stdout || "").trim() || "unknown";
  } catch {
    return "unknown";
  }
}

function heartbeatAge(stateFile) {
  if (!stateFile) return null;
  const s = readJson(stateFile, {});
  return s.daemon_heartbeat_at ? now() - s.daemon_heartbeat_at : null;
}

// 夺舍隧道单次/持续 (2026-12-20): 模式文件与 possession.py 共用.
// 单次默认到期自动关不推新地址; 持续才自动重连推新地址.
const TUNNEL_MODE_FILE = path.join(DATA, "onebot_tunnel_mode.json");
function tunnelMode() {
  const d = readJson(TUNNEL_MODE_FILE, {});
  return d && ["single", "continuous", "off"].includes(d.mode) ? d : { mode: "off" };
}
function saveTunnelMode(mode, openedAt, expiresAt) {
  const d = { mode };
  if (openedAt) d.opened_at = openedAt;
  if (expiresAt) d.expires_at = expiresAt;
  writeJson(TUNNEL_MODE_FILE, d);
  return d;
}
function tunnelStatusText() {
  const active = unitActive("onebot-pinggy") === "active";
  if (!active) return "隧道关";
  const st = tunnelMode();
  if (st.mode === "continuous") return "隧道开（持续，过期自动换地址）";
  const mins = st.expires_at
    ? Math.max(0, Math.round((st.expires_at - now()) / 60)) : 60;
  return `隧道开（单次，约${mins}分钟后自动关）`;
}
function adminTunnelCmd(rest) {
  // rest: "开" | "开 持续" | "关"
  const active = unitActive("onebot-pinggy") === "active";
  if (rest === "关" || rest === "关闭") {
    // 关隧道会断开当前连接: 回复先注入队列, 延时5秒再停,
    // 给客户端拉到回执的机会.
    if (!ADMIN_DRY_RUN) {
      setTimeout(() => {
        spawnSync("systemctl", ["stop", "onebot-pinggy"],
          { encoding: "utf8", timeout: 30000 });
        saveTunnelMode("off");
      }, 5000);
    }
    return "夺舍隧道马上关，连接会断开。想再用去 QQ 私聊发 /夺舍 开。";
  }
  const mode = (rest === "开 持续" || rest === "持续") ? "continuous" : "single";
  const st = tunnelMode();
  const opened = st.opened_at || now();
  const exp = st.expires_at || opened + 3600;
  if (active) {
    // 已开着只切模式; 单次到期由 run_pinggy.sh 读模式文件自行停,
    // 另设 systemd-run 定时停作保险 (与 possession.py 同名 timer).
    if (!ADMIN_DRY_RUN) {
      saveTunnelMode(mode, opened, exp);
      spawnSync("systemctl", ["stop", "onebot-tunnel-single-stop.timer"],
        { encoding: "utf8", timeout: 10000 });
      if (mode === "single") {
        spawnSync("systemd-run",
          ["--unit=onebot-tunnel-single-stop",
           `--on-active=${Math.max(1, exp - now())}s`,
           "systemctl", "stop", "onebot-pinggy"],
          { encoding: "utf8", timeout: 15000 });
      }
    }
    return mode === "single"
      ? `已切单次模式，约${Math.max(0, Math.round((exp - now()) / 60))}分钟后自动关，不会再推新地址。`
      : "已切持续模式，过期会自动换新地址推你 QQ 私聊，发「隧道 关」停。";
  }
  // 隧道关着时管理联系人本就连不上, 走到这里多半是本地调用;
  // 真开隧道去 QQ 私聊 /夺舍 开, 地址回执在那边.
  return "隧道现在关着，去 QQ 私聊发 /夺舍 开（单次）或 /夺舍 开 持续，地址会发到私聊。";
}

function adminStatusText() {
  const lines = [`${ADMIN_NAME} · 状态`];
  for (const [key, b] of Object.entries(BRIDGES)) {
    const active = unitActive(b.unit);
    const age = heartbeatAge(b.state);
    lines.push(`${b.label}(${key}): ${active}` +
      (age !== null ? `，心跳 ${age} 秒前` : ""));
  }
  const tunnel = unitActive("onebot-pinggy");
  let addrAge = null;
  try {
    addrAge = now() - Math.floor(
      fs.statSync(path.join(DATA, "onebot_pinggy_addr.txt")).mtimeMs / 1000);
  } catch {}
  lines.push(`夺舍隧道: ${tunnel}，${tunnelStatusText()}` +
    (addrAge !== null ? `，地址 ${addrAge} 秒前更新` : "，暂无地址记录"));
  return lines.join("\n");
}

function adminLogText(key) {
  const b = BRIDGES[key];
  let raw = "";
  try {
    const size = fs.statSync(b.log).size;
    const fd = fs.openSync(b.log, "r");
    try {
      const len = Math.min(size, 64 * 1024);
      const buf = Buffer.alloc(len);
      fs.readSync(fd, buf, 0, len, size - len);
      raw = buf.toString("utf8");
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return `${b.label} 日志暂时读不到。`;
  }
  const lines = raw.split("\n").filter(Boolean).slice(-25)
    .map((l) => sanitizeLogText(l).slice(0, 300));
  const body = lines.join("\n").slice(-3500);
  return `${b.label} 最近日志（已脱敏）：\n${body || "（空）"}`;
}

const ADMIN_MENU = [
  `${ADMIN_NAME} · 菜单`,
  "状态 — 三桥+夺舍后端+隧道存活与心跳",
  "日志 qq / 日志 tg / 日志 dc / 日志 onebot — 最近日志（脱敏）",
  "重启 qq / 重启 tg / 重启 dc — 重启桥（需回「确认」）",
  "隧道 开 / 隧道 开 持续 / 隧道 关 — 单次默认，持续才推新地址",
  "qq/tg/dc/合并/qq+dc — 切换夺舍平台（模式 qq 也认）",
  "菜单 — 看这个",
].join("\n");

const ADMIN_WELCOME = [
  `我是${ADMIN_NAME}，夺舍后端的虚拟联系人，不是真人。`,
  "直接给我发指令就行：",
  "状态 — 看三桥和隧道活没活",
  "日志 qq / 日志 tg / 日志 dc / 日志 onebot — 最近日志",
  "重启 qq / 重启 tg / 重启 dc — 重启桥（会先让你确认）",
  "菜单 — 看全部指令",
].join("\n");
const ADMIN_WELCOMED = path.join(DATA, "onebot_admin_welcomed");

let pendingRestart = null; // {key, expires}

function injectAdminReply(text) {
  ensureData();
  const event = {
    time: now(),
    self_id: selfId(),
    post_type: "message",
    message_type: "private",
    sub_type: "friend",
    message_id:
      parseInt(crypto.createHash("sha256")
        .update(`admin:${Date.now()}:${crypto.randomBytes(4).toString("hex")}`)
        .digest("hex").slice(0, 8), 16) & 0x7fffffff,
    user_id: ADMIN_ID,
    message: text,
    raw_message: text,
    font: 0,
    sender: {
      user_id: ADMIN_ID, nickname: ADMIN_NAME, card: "",
      sex: "unknown", age: 0,
    },
  };
  fs.appendFileSync(EVENTS, JSON.stringify(event) + "\n", { mode: 0o600 });
  try { fs.chmodSync(EVENTS, 0o600); } catch {}
  return event.message_id;
}

// Proactively introduce the admin contact once (2026-12-20 owner request):
// on first startup after this feature lands, inject one welcome message so
// the client sees an explanation instead of a silent fake friend. Marker
// file in DATA prevents repeats across restarts.
function maybeAdminWelcome() {
  try {
    if (fs.existsSync(ADMIN_WELCOMED)) return;
    injectAdminReply(ADMIN_WELCOME);
    fs.writeFileSync(ADMIN_WELCOMED, String(now()) + "\n", { mode: 0o600 });
  } catch {}
}

function handleAdminSend(res, params) {
  const text = messageToText(params.message,
    params.auto_escape === true || params.auto_escape === "true").trim();
  const cmd = text.replace(/^\//, "").trim();
  const [head, argRaw] = cmd.split(/\s+/, 2);
  const arg = (argRaw || "").toLowerCase();
  let replyText;
  let auditResult = "ok";

  if (cmd === "确认" && pendingRestart && now() <= pendingRestart.expires) {
    const { key } = pendingRestart;
    pendingRestart = null;
    const b = BRIDGES[key];
    if (ADMIN_DRY_RUN) {
      replyText = `（演练模式）已模拟重启${b.label}，没有真执行。`;
      auditResult = "dry-run";
    } else {
      const r = spawnSync("systemctl", ["restart", b.unit],
        { encoding: "utf8", timeout: 30000 });
      replyText = r.status === 0
        ? `已重启${b.label}，当前状态 ${unitActive(b.unit)}。`
        : `重启${b.label}失败：${sanitizeLogText(r.stderr || r.stdout || "未知错误").slice(0, 200)}`;
      auditResult = r.status === 0 ? "restarted" : "restart-failed";
    }
    auditAdmin("重启确认", key, auditResult);
  } else if (cmd === "取消") {
    pendingRestart = null;
    replyText = "已取消。";
    auditAdmin("取消", "", "ok");
  } else if (["菜单", "帮助", "menu", "help"].includes(cmd.toLowerCase())) {
    pendingRestart = null;
    replyText = ADMIN_MENU;
    auditAdmin("菜单", "", "ok");
  } else if (["状态", "status"].includes(cmd.toLowerCase())) {
    pendingRestart = null;
    replyText = adminStatusText();
    auditAdmin("状态", "", "ok");
  } else if (head === "日志" && BRIDGE_ALIASES[arg]) {
    pendingRestart = null;
    replyText = adminLogText(BRIDGE_ALIASES[arg]);
    auditAdmin("日志", BRIDGE_ALIASES[arg], "ok");
  } else if (["qq", "tg", "dc", "合并", "qq+dc", "qq+tg", "tg+dc", "全部"]
      .includes(cmd.toLowerCase())
      || ((head === "模式" || head === "平台") && arg)) {
    // 平台切换主形式直接发平台名 (2026-12-20), 模式/平台 作别名;
    // 与日志/重启靠指令头区分, 不冲突.
    pendingRestart = null;
    const want = (head === "模式" || head === "平台")
      ? arg : cmd.toLowerCase();
    replyText = want === "qq"
      ? "当前夺舍平台：QQ。TG/DC 适配器还在规划中，做好了就能切。"
      : `「${want}」还没实装，TG/DC 适配器规划中，当前只有 QQ 能夺舍，先别切。`;
    auditAdmin("平台", want, "ok");
  } else if (head === "隧道") {
    pendingRestart = null;
    const rest = cmd.slice(head.length).trim();
    replyText = adminTunnelCmd(rest);
    auditAdmin("隧道", rest, "ok");
  } else if (head === "重启" && BRIDGE_ALIASES[arg]) {
    const key = BRIDGE_ALIASES[arg];
    if (key === "onebot") {
      pendingRestart = null;
      replyText = "夺舍后端重启会断开当前连接，第一版不提供。发「状态」可看它是否活着。";
      auditResult = "refused-onebot";
    } else {
      pendingRestart = { key, expires: now() + 60 };
      replyText = `确定要重启${BRIDGES[key].label}吗？60 秒内回「确认」执行，回「取消」放弃。`;
      auditResult = "awaiting-confirm";
    }
    auditAdmin("重启", key, auditResult);
  } else {
    pendingRestart = null;
    replyText = `没听懂「${cmd.slice(0, 50)}」。\n${ADMIN_MENU}`;
    auditAdmin("未知指令", cmd.slice(0, 50), "menu");
  }

  let messageId;
  try {
    messageId = injectAdminReply(replyText);
  } catch (e) {
    return fail(res, 500, 1500, `管理回复注入失败: ${e.message}`);
  }
  return ok(res, { message_id: messageId });
}

// ------------------------------------------------------------ HTTP server

function reply(res, httpStatus, status, retcode, data, extra = {}) {
  const body = JSON.stringify({ status, retcode, data, ...extra });
  res.writeHead(httpStatus, { "Content-Type": "application/json; charset=utf-8" });
  res.end(body);
}
const ok = (res, data) => reply(res, 200, "ok", 0, data);
const fail = (res, httpStatus, retcode, msg) =>
  reply(res, httpStatus, "failed", retcode, null, { msg, wording: msg });

function selfId() {
  const cred = readJson(CRED, {});
  return Number(cred.app_id) || 0;
}

// 自己发的消息落盘真实 id 供 qq.mjs recall-last 撤回 (2026-12-19),
// 与 qq.mjs recordSentMessage 同格式: 24小时/500条自动清理, 0600。
function recordSentMessage(isGroup, peerOpenid, messageId, text) {
  if (!messageId) return;
  try {
    ensureData();
    let entries = [];
    try {
      entries = fs.readFileSync(SENT_MESSAGES, "utf8").split("\n").filter(Boolean)
        .map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
    } catch {}
    const t = now();
    entries = entries.filter((e) => e.message_id && t - (e.at || 0) < 24 * 3600);
    entries.push({
      message_id: String(messageId), kind: isGroup ? "group" : "c2c",
      ...(isGroup ? { group_openid: peerOpenid } : { user_openid: peerOpenid }),
      at: t, msg_type: 0, type: "text", via: "onebot",
      summary: String(text || "").replace(/\s+/g, " ").trim().slice(0, 120),
    });
    entries = entries.slice(-500);
    const tmp = SENT_MESSAGES + ".tmp." + process.pid;
    fs.writeFileSync(tmp, entries.map((e) => JSON.stringify(e)).join("\n") + "\n",
      { mode: 0o600 });
    try { fs.chmodSync(tmp, 0o600); } catch {}
    fs.renameSync(tmp, SENT_MESSAGES);
  } catch {}
}

async function handleSend(res, params, isGroup) {
  const idParam = isGroup ? params.group_id : params.user_id;
  const numericId = Number(idParam);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    return fail(res, 400, 1400, isGroup ? "group_id 无效" : "user_id 无效");
  }
  // Virtual admin contact: intercept, never send to QQ.
  if (!isGroup && numericId === ADMIN_ID) {
    return handleAdminSend(res, params);
  }
  const hit = reverseLookup(isGroup ? "group" : "user", numericId);
  if (!hit) {
    return fail(res, 404, 1404, "未知 ID：对方还没给机器人发过消息，映射表里没有");
  }
  const allow = readJson(ALLOW, {});
  if (isGroup) {
    if (!(allow.approved_groups || []).includes(hit.openid)) {
      return fail(res, 403, 1403, "该群未批准，拒绝发送");
    }
  } else {
    const isOwner = (allow.owner_openids || []).includes(hit.openid);
    if (!isOwner && !hit.meta.c2c) {
      return fail(res, 403, 1403, "只能私聊绑定者或曾私聊过机器人的人");
    }
  }
  const text = messageToText(params.message, params.auto_escape === true || params.auto_escape === "true")
    .slice(0, 4000);
  if (!text) return fail(res, 400, 1400, "message 为空或只有不支持的段类型");
  const pathname = isGroup
    ? `/v2/groups/${encodeURIComponent(hit.openid)}/messages`
    : `/v2/users/${encodeURIComponent(hit.openid)}/messages`;
  let json;
  try {
    json = await qqSend(pathname, text);
  } catch (e) {
    return fail(res, 502, 1500, `QQ API 发送失败: ${e.message}${e.qqCode ? ` (code=${e.qqCode})` : ""}`);
  }
  recordSentMessage(isGroup, hit.openid, json.id, text);
  try {
    fs.appendFileSync(
      CHATLOG,
      JSON.stringify({
        role: "assistant",
        via: isGroup ? "qq-group" : "qq-c2c",
        ...(isGroup ? { group_openid: hit.openid } : {}),
        text,
        at: now(),
        onebot: true,
      }) + "\n",
      { mode: 0o600 }
    );
  } catch {}
  const messageId =
    parseInt(crypto.createHash("sha256").update(String(json.id || Date.now())).digest("hex").slice(0, 8), 16) &
    0x7fffffff;
  return ok(res, { message_id: messageId });
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://${HOST}:${PORT}`);
    const pathname = url.pathname.replace(/\/+$/, "") || "/";
    let params = Object.fromEntries(url.searchParams.entries());
    if (req.method === "POST") {
      const chunks = [];
      let total = 0;
      for await (const chunk of req) {
        total += chunk.length;
        if (total > 1024 * 1024) {
          return fail(res, 413, 1400, "请求体过大");
        }
        chunks.push(chunk);
      }
      const raw = Buffer.concat(chunks).toString("utf8");
      const ctype = req.headers["content-type"] || "";
      if (raw && ctype.includes("application/json")) {
        try {
          params = { ...params, ...JSON.parse(raw) };
        } catch {
          return fail(res, 400, 1400, "JSON 解析失败");
        }
      } else if (raw && ctype.includes("application/x-www-form-urlencoded")) {
        params = { ...params, ...Object.fromEntries(new URLSearchParams(raw).entries()) };
      }
    }
    const bearer = (req.headers.authorization || "").replace(/^Bearer\s+/i, "");
    if (!tokenOk(bearer) && !tokenOk(params.access_token)) {
      return fail(res, 401, 1401, "access_token 无效");
    }

    switch (pathname) {
      case "/get_updates": {
        const timeout = Math.min(60, Math.max(0, Number(params.timeout) || 0));
        const limit = Math.min(1000, Math.max(1, Number(params.limit) || 100));
        const events = await getUpdates(timeout, limit);
        return ok(res, events);
      }
      case "/send_group_msg":
        return await handleSend(res, params, true);
      case "/send_private_msg":
        return await handleSend(res, params, false);
      case "/send_msg": {
        const isGroup = params.message_type === "group" || (params.group_id && !params.user_id);
        return await handleSend(res, params, !!isGroup);
      }
      case "/get_login_info":
        return ok(res, { user_id: selfId(), nickname: NICKNAME });
      case "/get_status": {
        const state = readJson(STATE, {});
        const heartbeatAge = state.daemon_heartbeat_at ? now() - state.daemon_heartbeat_at : null;
        const online = !!state.gateway_connected && heartbeatAge !== null && heartbeatAge < 180;
        let pending = 0;
        try {
          pending = Math.max(0, fs.statSync(EVENTS).size - loadOffset());
        } catch {}
        return ok(res, {
          app_initialized: true,
          app_enabled: true,
          plugins_good: true,
          app_good: true,
          online,
          good: online,
          stat: { packet_received: 0, packet_sent: 0, packet_lost: 0, message_received: 0, message_sent: 0 },
          gateway_connected: !!state.gateway_connected,
          daemon_heartbeat_age_secs: heartbeatAge,
          events_pending_bytes: pending,
        });
      }
      case "/get_version_info":
        return ok(res, {
          app_name: "onebot-http (qq-bridge)",
          app_version: "1.0.0",
          protocol_version: "v11",
        });

      case "/get_friend_list": {
        const profiles = loadProfiles();
        // Exclude the bot itself: message_sent backfill marks self as a
        // private-chat "friend", which showed up as a second 锐喵 with
        // no owner in the list (2026-12-20). Owner display name is forced
        // to OWNER_NAME; the recorded sender nickname can collide with
        // the bot's name.
        const allowF = readJson(ALLOW, {});
        const idmapF = readJson(IDMAP, { users: {} });
        const ownerIds = new Set((allowF.owner_openids || [])
          .map((o) => idmapF.users?.[o]?.id).filter(Boolean));
        const list = Object.entries(profiles.users)
          .filter(([id, u]) => u.friend && Number(id) !== ADMIN_ID
            && Number(id) !== selfId())
          .map(([id, u]) => ({
            user_id: Number(id),
            nickname: ownerIds.has(Number(id))
              ? OWNER_NAME : u.nickname || `QQ用户${id}`,
            remark: "",
          }))
          .sort((a, b) => a.user_id - b.user_id);
        list.unshift({ user_id: ADMIN_ID, nickname: ADMIN_NAME, remark: "" });
        return ok(res, list);
      }
      case "/get_group_list": {
        const profiles = loadProfiles();
        const list = Object.entries(profiles.groups)
          .map(([id, g]) => ({
            group_id: Number(id),
            group_name: g.name || `群${id}`,
            member_count: Object.keys(g.members || {}).length,
            max_member_count: 0,
          }))
          .sort((a, b) => a.group_id - b.group_id);
        return ok(res, list);
      }
      case "/get_group_info": {
        const gid = Number(params.group_id);
        if (!Number.isInteger(gid) || gid <= 0) return fail(res, 400, 1400, "group_id 无效");
        const g = profileGroup(gid);
        if (!g && !reverseLookup("group", gid)) return fail(res, 404, 1404, "未知群 ID");
        return ok(res, {
          group_id: gid,
          group_name: g?.name || `群${gid}`,
          member_count: Object.keys(g?.members || {}).length,
          max_member_count: 0,
        });
      }
      case "/get_stranger_info": {
        const uid = Number(params.user_id);
        if (!Number.isInteger(uid) || uid <= 0) return fail(res, 400, 1400, "user_id 无效");
        if (uid === selfId()) {
          return ok(res, { user_id: uid, nickname: NICKNAME, sex: "unknown", age: 0, qid: "", level: 0, login_days: 0 });
        }
        if (uid === ADMIN_ID) {
          return ok(res, { user_id: uid, nickname: ADMIN_NAME, sex: "unknown", age: 0, qid: "", level: 0, login_days: 0 });
        }
        const u = profileUser(uid);
        if (!u && !reverseLookup("user", uid)) return fail(res, 404, 1404, "未知用户 ID：还没见过这个人");
        return ok(res, {
          user_id: uid,
          nickname: u?.nickname || `QQ用户${uid}`,
          sex: "unknown", age: 0, qid: "", level: 0, login_days: 0,
        });
      }
      case "/get_group_member_list": {
        const gid = Number(params.group_id);
        if (!Number.isInteger(gid) || gid <= 0) return fail(res, 400, 1400, "group_id 无效");
        const g = profileGroup(gid);
        if (!g && !reverseLookup("group", gid)) return fail(res, 404, 1404, "未知群 ID");
        const list = Object.entries(g?.members || {})
          .map(([id, m]) => memberInfo(gid, Number(id), m))
          .sort((a, b) => a.user_id - b.user_id);
        return ok(res, list);
      }
      case "/get_group_member_info": {
        const gid = Number(params.group_id);
        const uid = Number(params.user_id);
        if (!Number.isInteger(gid) || gid <= 0 || !Number.isInteger(uid) || uid <= 0) {
          return fail(res, 400, 1400, "group_id/user_id 无效");
        }
        const g = profileGroup(gid);
        if (!g && !reverseLookup("group", gid)) return fail(res, 404, 1404, "未知群 ID");
        const m = g?.members?.[uid];
        if (!m) {
          const u = profileUser(uid);
          if (!u) return fail(res, 404, 1404, "还没见过这个群成员");
          return ok(res, memberInfo(gid, uid, { nickname: u.nickname, card: "", role: "member", last_seen: u.last_seen }));
        }
        return ok(res, memberInfo(gid, uid, m));
      }
      case "/get_msg": {
        const mid = Number(params.message_id);
        if (!Number.isInteger(mid)) return fail(res, 400, 1400, "message_id 无效");
        let found = null;
        try {
          for (const line of fs.readFileSync(EVENTS, "utf8").split("\n")) {
            if (!line.trim()) continue;
            try {
              const ev = JSON.parse(line);
              if (ev.message_id === mid) found = ev;
            } catch {}
          }
        } catch {}
        if (!found) return fail(res, 404, 1404, "查不到这条消息（可能已被清理或不是入站消息）");
        return ok(res, {
          message_id: found.message_id,
          real_id: found.message_id,
          message_type: found.message_type,
          ...(found.group_id ? { group_id: found.group_id } : {}),
          sender: {
            user_id: found.user_id,
            nickname: found.sender?.nickname || "",
            card: found.sender?.card || "",
          },
          time: found.time,
          message: found.message,
          raw_message: found.raw_message ?? found.message,
        });
      }
      case "/get_avatar": {
        const size = Math.min(640, Math.max(40, Number(params.size) || 100));
        if (params.group_id) {
          const gid = Number(params.group_id);
          const g = profileGroup(gid);
          if (!g && !reverseLookup("group", gid)) return fail(res, 404, 1404, "未知群 ID");
          return sendPng(res, initialAvatarPng(g?.name || `群${gid}`, gid, size));
        }
        const uid = Number(params.user_id) || selfId();
        if (uid === selfId()) {
          for (const cand of SELF_AVATAR_CANDIDATES) {
            try {
              const buf = fs.readFileSync(cand);
              if (buf.length > 8) return sendPng(res, buf);
            } catch {}
          }
          return sendPng(res, initialAvatarPng(NICKNAME, uid, size));
        }
        if (uid === ADMIN_ID) {
          return sendPng(res, initialAvatarPng(ADMIN_NAME, uid, size));
        }
        const u = profileUser(uid);
        if (!u && !reverseLookup("user", uid)) return fail(res, 404, 1404, "未知用户 ID：还没见过这个人");
        return sendPng(res, initialAvatarPng(u?.nickname || `QQ用户${uid}`, uid, size));
      }
      default:
        return fail(res, 404, 1404, `未知接口 ${pathname}`);
    }
  } catch (e) {
    console.error(new Date().toISOString(), "request error", e.message);
    if (!res.headersSent) fail(res, 500, 1500, "内部错误");
  }
});

server.listen(PORT, HOST, () => {
  maybeAdminWelcome();
  console.log(
    new Date().toISOString(),
    `onebot-http listening on http://${HOST}:${PORT} (token file: ${TOKEN_FILE})`
  );
});
