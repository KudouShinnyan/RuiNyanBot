#!/usr/bin/env python3
"""动作标记解析器：本地解析校验模型回复里的 [[action:...]] 块。

cookie 网页版 / 官方 API 大脑没有 function calling，靠提示词协议
（providers/prompts/）让模型在回复文字之后带一个动作块，本地解析、
校验、兜底后再执行。模型只是出主意，执行与拍板在本地：
解析不过的动作一律不执行，绝不把模型输出直接当命令透传。

协议（标记前必须先有回复文字）：

    好呀，这就给你唱一小段～
    [[action:sing]]
    title: 示例小曲
    tempo: 120
    style: 欢快儿歌
    chords: C G Am F
    notes:
    大 E4 1
    叔 G4 1
    休 R 0.5
    [[/action]]

    [[action:arrange]] 字段 title/tempo/style/chords，另加 tracks:
    lead: C5:1 E5:1 G5:2
    bass: C3:2 G2:2

    [[action:image]] / [[action:video]] 字段 prompt / negative / ref
    （ref: attached 表示用用户这条消息带的参考图，ref: none 表示不用）

本地兜底（模型写得不严谨时不翻车）：
- 整句一个音：sing 的 notes 只有一行、歌词却是整句时，
  自动按字展开成逐字音符（同音高，拍数均分、每字至少 0.5 拍）。
- 缺文字补等待提示：标记前没有回复文字时，补一句等待提示，
  不让群里先收到一个光秃秃的动作。
- 标记格式错当纯聊天：块没闭合、动作名未知、音名/字段不合法时，
  整条回复按纯聊天处理、不执行任何动作，坏块从展示文本里去掉；
  若去掉后没剩文字，补一句兜底话，不把标记原文甩进群里。

离线自测：python3 providers/action_parse.py --selftest
"""
import re
import sys

KNOWN_ACTIONS = ("sing", "arrange", "image", "video")
MAX_ACTIONS = 2  # 一条回复最多带两个动作，防模型刷屏式连发

WAITING_TEXT = {
    "sing": "好呀，马上给你唱，稍等一下下～",
    "arrange": "好呀，马上给你编一段，稍等一下下～",
    "image": "好呀，马上给你画，稍等一下下～",
    "video": "好呀，马上给你做，稍等一下下～",
}
FALLBACK_CHAT = "刚才想整活没整明白，换个说法再跟我说一次嘛～"

_BLOCK_RE = re.compile(
    r"\[\[action:([a-z_]+)\]\](.*?)\[\[/action\]\]", re.S)
_NOTE_RE = re.compile(r"^[A-G](#|b)?[0-8]$")
_CHORD_RE = re.compile(r"^[A-G](#|b)?(m|maj7|m7|7|sus4|sus2|dim|aug|add9)?$")


class ActionError(ValueError):
    pass


def _parse_fields(body):
    """块内 `key: value` 行 + notes:/tracks: 段。返回 (fields, sections)。"""
    fields, sections, current = {}, {}, None
    for raw in body.strip().splitlines():
        line = raw.strip()
        if not line:
            continue
        if line in ("notes:", "tracks:"):
            current = line[:-1]
            sections[current] = []
            continue
        if current:
            sections[current].append(line)
            continue
        m = re.match(r"^([a-z_]+)\s*[:：]\s*(.*)$", line)
        if not m:
            raise ActionError(f"看不懂的行：{line!r}")
        fields[m.group(1)] = m.group(2).strip()
    return fields, sections


def _tempo(fields):
    raw = fields.get("tempo", "120")
    try:
        tempo = int(float(raw))
    except ValueError:
        raise ActionError(f"tempo 不是数字：{raw!r}")
    if not 40 <= tempo <= 240:
        raise ActionError(f"tempo 超出 40-240：{tempo}")
    return tempo


def _chords(fields):
    raw = fields.get("chords", "")
    chords = [c for c in re.split(r"[\s,，]+", raw) if c]
    for c in chords:
        if not _CHORD_RE.match(c):
            raise ActionError(f"和弦写错了：{c!r}")
    return chords


def _beats(raw):
    try:
        beats = float(raw)
    except (TypeError, ValueError):
        raise ActionError(f"拍数不是数字：{raw!r}")
    if not 0 < beats <= 8:
        raise ActionError(f"拍数超出 (0, 8]：{beats}")
    return beats


def _parse_sing(fields, sections, warnings):
    lines = sections.get("notes") or []
    if not lines:
        raise ActionError("sing 缺 notes 逐字音符表")
    notes = []
    for line in lines:
        parts = line.split()
        if len(parts) != 3:
            raise ActionError(f"音符行应为「字 音名 拍数」：{line!r}")
        lyric, note, beats = parts[0], parts[1], _beats(parts[2])
        if note != "R" and not _NOTE_RE.match(note):
            raise ActionError(f"音名不合法：{note!r}")
        notes.append({"lyric": lyric, "note": note, "beats": beats})
    # 兜底：整句一个音 -> 按字展开（假名拗音等 2 字词元不展开）
    if len(notes) == 1 and len(notes[0]["lyric"]) >= 3 and notes[0]["note"] != "R":
        lyric = notes[0]["lyric"]
        per = max(0.5, notes[0]["beats"] / len(lyric))
        notes = [{"lyric": ch, "note": notes[0]["note"], "beats": per}
                 for ch in lyric]
        warnings.append("expanded_single_note")
    return {
        "type": "sing",
        "title": fields.get("title") or "即兴小曲",
        "tempo": _tempo(fields),
        "style": fields.get("style") or "",
        "chords": _chords(fields),
        "notes": notes,
    }


def _parse_arrange(fields, sections, warnings):
    lines = sections.get("tracks") or []
    if not lines:
        raise ActionError("arrange 缺 tracks 音轨表")
    tracks = []
    for line in lines:
        m = re.match(r"^([A-Za-z_][\w-]*)\s*[:：]\s*(.+)$", line)
        if not m:
            raise ActionError(f"音轨行应为「轨名: 音名:拍数 ...」：{line!r}")
        notes = []
        for tok in m.group(2).split():
            if ":" not in tok and "：" not in tok:
                raise ActionError(f"音轨音符应为「音名:拍数」：{tok!r}")
            note, beats = re.split(r"[:：]", tok, maxsplit=1)
            if note != "R" and not _NOTE_RE.match(note):
                raise ActionError(f"音名不合法：{note!r}")
            notes.append({"note": note, "beats": _beats(beats)})
        tracks.append({"name": m.group(1), "notes": notes})
    return {
        "type": "arrange",
        "title": fields.get("title") or "即兴编曲",
        "tempo": _tempo(fields),
        "style": fields.get("style") or "",
        "chords": _chords(fields),
        "tracks": tracks,
    }


def _parse_media(kind, fields, sections, warnings):
    prompt = fields.get("prompt", "").strip()
    if not prompt:
        raise ActionError(f"{kind} 缺 prompt")
    ref = (fields.get("ref") or "none").strip().lower()
    if ref not in ("none", "attached"):
        raise ActionError(f"ref 只能是 none / attached：{ref!r}")
    return {
        "type": kind,
        "prompt": prompt,
        "negative": fields.get("negative", "").strip(),
        "ref": ref,
    }


_PARSERS = {"sing": _parse_sing, "arrange": _parse_arrange,
            "image": lambda f, s, w: _parse_media("image", f, s, w),
            "video": lambda f, s, w: _parse_media("video", f, s, w)}


def parse_reply(raw):
    """解析模型回复。返回 dict：
    {text: 展示给群里的文字, actions: [校验通过的动作...], warnings: [...]}
    格式错时 actions 为空、text 为纯聊天文本（坏块已去掉）。
    """
    raw = (raw or "").strip()
    warnings = []
    blocks = list(_BLOCK_RE.finditer(raw))

    # 有 [[action 但没配上闭合块 -> 格式错，当纯聊天
    if "[[action" in raw and not blocks:
        text = re.sub(r"\[\[/?action[^\]]*\]\]?", "", raw).strip()
        text = "\n".join(l for l in text.splitlines()
                         if not re.match(r"^(title|tempo|style|chords|notes|tracks|prompt|negative|ref)\s*[:：]", l.strip())
                         and len(l.split()) != 3).strip()
        return {"text": text or FALLBACK_CHAT, "actions": [],
                "warnings": ["malformed_action_as_chat"]}

    if not blocks:
        return {"text": raw, "actions": [], "warnings": warnings}

    text = raw[:blocks[0].start()].strip()
    # 标记之后若还有文字，并回展示文本（模型偶尔把话写在后面）
    tail = raw[blocks[-1].end():].strip()
    if tail:
        text = (text + "\n" + tail).strip() if text else tail

    actions = []
    try:
        for m in blocks[:MAX_ACTIONS]:
            kind, body = m.group(1), m.group(2)
            if kind not in KNOWN_ACTIONS:
                raise ActionError(f"未知动作：{kind!r}")
            fields, sections = _parse_fields(body)
            actions.append(_PARSERS[kind](fields, sections, warnings))
        if len(blocks) > MAX_ACTIONS:
            warnings.append("extra_actions_dropped")
    except ActionError as e:
        # 任一动作格式错 -> 整条当纯聊天，不执行（宁可漏做不要做错）
        return {"text": text or FALLBACK_CHAT, "actions": [],
                "warnings": warnings + [f"malformed_action_as_chat:{e}"]}

    if not text:
        text = WAITING_TEXT[actions[0]["type"]]
        warnings.append("waiting_text_filled")
    return {"text": text, "actions": actions, "warnings": warnings}


def _selftest():
    # 1) 唱歌示例原样解析：逐字音符 + chords + tempo + style
    r = parse_reply(
        "好呀，这就给你唱一小段～\n"
        "[[action:sing]]\n"
        "title: 示例小曲\ntempo: 120\nstyle: 欢快儿歌\nchords: C G Am F\n"
        "notes:\n大 E4 1\n叔 G4 1\n别 A4 1\n嘴 G4 1\n硬 E4 2\n休 R 0.5\n"
        "[[/action]]")
    assert r["text"].startswith("好呀"), r
    a = r["actions"][0]
    assert a["type"] == "sing" and a["tempo"] == 120 and a["style"] == "欢快儿歌"
    assert a["chords"] == ["C", "G", "Am", "F"]
    assert [n["lyric"] for n in a["notes"]] == list("大叔别嘴硬休")
    assert a["notes"][-1] == {"lyric": "休", "note": "R", "beats": 0.5}
    assert not r["warnings"], r

    # 2) 编曲示例原样解析
    r = parse_reply(
        "来啦，编一段给你听～\n[[action:arrange]]\n"
        "title: 示例编曲\ntempo: 100\nstyle: 抒情慢歌\nchords: C, G, Am, F\n"
        "tracks:\nlead: C5:1 E5:1 G5:2\nbass: C3:2 G2:2\n[[/action]]")
    a = r["actions"][0]
    assert a["type"] == "arrange" and a["chords"] == ["C", "G", "Am", "F"]
    assert a["tracks"][0]["name"] == "lead"
    assert a["tracks"][0]["notes"][2] == {"note": "G5", "beats": 2.0}

    # 3) 兜底：整句一个音自动展开
    r = parse_reply(
        "唱给你听～\n[[action:sing]]\ntitle: 展开示例\ntempo: 120\n"
        "notes:\n大叔大叔别嘴硬 E4 7\n[[/action]]")
    a = r["actions"][0]
    assert [n["lyric"] for n in a["notes"]] == list("大叔大叔别嘴硬")
    assert all(n["note"] == "E4" and n["beats"] == 1.0 for n in a["notes"])
    assert "expanded_single_note" in r["warnings"]

    # 4) 兜底：缺文字补等待提示
    r = parse_reply(
        "[[action:image]]\nprompt: 一只猫坐在窗边，午后阳光\nref: attached\n[[/action]]")
    assert r["text"] == WAITING_TEXT["image"], r
    assert r["actions"][0]["ref"] == "attached"
    assert "waiting_text_filled" in r["warnings"]

    # 5) 兜底：标记格式错（音名写错）当纯聊天、不执行
    r = parse_reply(
        "我本来想唱的……\n[[action:sing]]\ntempo: 120\n"
        "notes:\n大 H4 1\n[[/action]]")
    assert r["actions"] == [] and r["text"] == "我本来想唱的……"
    assert any(w.startswith("malformed_action_as_chat") for w in r["warnings"])

    # 6) 兜底：块没闭合当纯聊天，标记原文不进展示文本
    r = parse_reply("等我一下\n[[action:sing]]\ntitle: 没写完")
    assert r["actions"] == [] and "[[action" not in r["text"], r

    # 7) 纯聊天无标记、未知动作、超量动作截断
    assert parse_reply("今天天气不错")["actions"] == []
    r = parse_reply("好\n[[action:dance]]\nstyle: 随便\n[[/action]]")
    assert r["actions"] == []
    block = "[[action:image]]\nprompt: 猫\n[[/action]]\n"
    r = parse_reply("画三张\n" + block * 3)
    assert len(r["actions"]) == MAX_ACTIONS
    assert "extra_actions_dropped" in r["warnings"]

    print("action_parse selftest OK：唱歌/编曲示例解析、整句一音展开、"
          "缺文字补等待提示、格式错当纯聊天、未知/超量动作处理")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(__doc__)
