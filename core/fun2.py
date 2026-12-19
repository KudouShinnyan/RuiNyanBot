#!/usr/bin/env python3
"""More light entertainment tools for QQ 锐喵 (NoneBot/真寻 style behaviours).

Pure local, no network, no credentials.

Usage:
  python3 fun2.py tarot [--name 昵称] [--question 问题]   抽一张大阿卡纳
  python3 fun2.py suangua [--name 昵称]                   周易算卦（三枚铜钱法）
  python3 fun2.py point24 [--seed 文本]                  24 点出题（保证有解）
  python3 fun2.py point24-check --nums a,b,c,d --expr 算式  24 点验算
  python3 fun2.py life [--name 昵称]                      人生重开模拟器（简化版）
  python3 fun2.py moyu                                    摸鱼日历
  python3 fun2.py kfc                                     疯狂星期四文案
  python3 fun2.py 114514 --num N                          恶臭数字论证器
  python3 fun2.py ascii --file 图片路径 [--width 60]       图片转字符画

Output: one line of JSON, {ok:true, text, ...} or {ok:false, error}.
Deterministic results key on nickname + date in Asia/Shanghai.
"""
import argparse
import ast
import hashlib
import itertools
import json
import os
import random
import sys
from datetime import datetime
from fractions import Fraction
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def fail(msg):
    emit({"ok": False, "error": msg})


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        fail(f"参数错误：{message}")


def today_str():
    return datetime.now(TZ).strftime("%Y-%m-%d")


def seeded_rng(*parts):
    seed = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return random.Random(seed)


def check_name(name, required=False):
    if name is None:
        if required:
            fail("--name 不能为空")
        return None
    name = name.strip()
    if not name:
        fail("--name 不能为空")
    if len(name) > 30:
        fail("--name 太长了（≤30字）")
    return name


# ---------------------------------------------------------------- tarot
# (牌名, 正位关键词, 正位解读, 逆位关键词, 逆位解读)
TAROT = [
    ("愚者", "新的开始、自由、冒险", "放下包袱轻装上阵，好奇心会带你去没去过的地方，先迈出第一步再说。",
     "鲁莽、犹豫、逃避", "先看清脚下的路再跳，冲动之前多想三秒，或者别再原地纠结了。"),
    ("魔术师", "行动力、资源、创造", "你手里的牌其实够用了，缺的是动手，今天适合把想法落成第一步。",
     "分心、空谈、被忽悠", "小心只说不做的人（包括自己），把精力收回到一件正事上。"),
    ("女祭司", "直觉、沉静、洞察", "答案不在吵闹处，安静下来听听直觉，它比你想的更准。",
     "忽略直觉、秘密、浮躁", "有些事还没到揭晓的时候，别被表面的信息牵着走。"),
    ("女皇", "丰盛、滋养、享受", "适合犒劳自己、享受生活，创造力也在高点，种什么长什么。",
     "过度依赖、停滞、自我忽视", "先照顾好自己再照顾别人，别把电量耗光了才想起充电。"),
    ("皇帝", "秩序、掌控、稳定", "立规矩、定计划、说一不二，今天你的话比较有分量。",
     "固执、控制欲、僵化", "规矩是为人服务的，别让计划反过来绑架生活，松一点。"),
    ("教皇", "传统、指引、学习", "适合请教前辈或按老办法来，稳扎稳打不会错。",
     "打破常规、质疑、叛逆", "老路子未必适合你，该质疑的就质疑，走自己的路。"),
    ("恋人", "选择、契合、心动", "面临一个要用心选的岔路口，选那个让你心跳加速的。",
     "纠结、失衡、逃避选择", "拖着不选也是一种选择，而且通常是最差的那种。"),
    ("战车", "前进、意志、胜利", "油门踩到底，方向盘握稳，今天适合一鼓作气拿下目标。",
     "失控、方向不明、内耗", "先停下来确认方向，再快也怕跑反了。"),
    ("力量", "耐心、柔韧、勇气", "以柔克刚的时候到了，温和而坚定比硬碰硬管用。",
     "自我怀疑、急躁、硬撑", "累了就歇会儿，承认脆弱不丢人，硬撑只会透支。"),
    ("隐者", "独处、内省、寻找", "适合关掉通知、一个人想想，答案在安静里。",
     "孤立、逃避、想太多", "独处够了就出来透透气，别把自己关成一座孤岛。"),
    ("命运之轮", "转机、周期、好运", "轮子在往上转，抓住这波顺风，好事正在排队。",
     "低谷、反复、时运不济", "低谷也是周期的一部分，稳住，别在谷底做重大决定。"),
    ("正义", "公平、因果、决断", "种什么得什么，今天适合把账算清楚、把话说明白。",
     "偏颇、逃避责任、不公", "先把自己的那份责任认领了，事情才好往下走。"),
    ("倒吊人", "等待、换位思考、放下", "换个角度看，卡住的地方也许正是转机，急不来。",
     "无谓牺牲、拖延、钻牛角尖", "别为不值得的人事倒挂太久，该放手就放手。"),
    ("死神", "结束、蜕变、新生", "一段旧章节要合上了，别怕，腾出位置才有新的来。",
     "抗拒改变、拖泥带水", "你舍不得放下的，可能正是拖住你的那件东西。"),
    ("节制", "平衡、调和、耐心", "不急不缓、刚刚好，今天适合调配节奏、细水长流。",
     "失衡、过度、急于求成", "某件事用力过猛了，往回收一收，留点余地。"),
    ("恶魔", "欲望、诱惑、束缚", "看清是什么在牵着你走，奶茶、游戏还是执念，适可而止。",
     "挣脱、觉醒、戒断", "好消息：锁链其实没锁上，你已经在挣脱的路上了。"),
    ("高塔", "突变、崩塌、真相", "计划可能被打乱，但塌掉的是危房，正好重建。",
     "勉强维持、害怕改变", "与其等它自己塌，不如主动拆掉重来，还能选个好日子。"),
    ("星星", "希望、治愈、灵感", "许个愿吧，今天的星星格外亮，适合相信未来。",
     "失望、灵感枯竭、自我怀疑", "暂时看不见星星不代表它不在，先好好睡一觉。"),
    ("月亮", "不安、梦境、潜意识", "雾里看花的时候，别急着下结论，让子弹飞一会儿。",
     "迷雾散开、真相浮现", "困扰你的事正在慢慢清晰，耐心等最后一块拼图。"),
    ("太阳", "快乐、成功、活力", "阳光普照的一天，适合出门、社交、把好消息说出来。",
     "小小阴霾、快乐打折", "快乐被打了个折，但底子还是晴天，别放大那点阴云。"),
    ("审判", "觉醒、召唤、复盘", "适合复盘过去、响应内心的召唤，旧账清完轻装出发。",
     "自我批判、迟迟不行动", "别光在心里开庭了，判完就执行，行动治内耗。"),
    ("世界", "圆满、完成、整合", "一个阶段圆满收官，给自己记一功，然后看看更大的地图。",
     "差临门一脚、未完成", "就差最后一步了，把尾收好再开启新篇章。"),
]


# 日文展示: 与 TAROT 同序一一对应, 抽牌/正逆位种子不因语言改变
TAROT_JA = [
    ("愚者", "新しい始まり、自由、冒険", "荷物を下ろして身軽に進もう。好奇心が未知の場所へ連れて行ってくれるはず。まずは一歩踏み出して。",
     "無謀、迷い、逃避", "跳ぶ前に足元をよく見て。衝動の前に三秒考えよう。あるいは、その場で悩み続けるのはやめよう。"),
    ("魔術師", "行動力、資源、創造", "手持ちのカードは実は十分。足りないのは行動だけ。今日はアイデアを最初の一歩に落とし込むのに向いている。",
     "散漫、空論、惑わされる", "口だけで動かない人（自分も含む）に注意。エネルギーを一つの本題に集めよう。"),
    ("女教皇", "直感、静けさ、洞察", "答えは騒がしい場所にはない。静かになって直感に耳を澄ませて。思ったより当たるはず。",
     "直感を無視、秘密、落ち着きのなさ", "まだ明かされる時ではないこともある。表面の情報に振り回されないで。"),
    ("女帝", "豊かさ、慈しみ、楽しむこと", "自分を労って人生を楽しむのに向いている日。創造力も高まっていて、蒔いたものが育つ。",
     "過度な依存、停滞、自分を後回し", "他人を世話する前にまず自分を大切に。電池が切れてから充電を思い出さないで。"),
    ("皇帝", "秩序、掌握、安定", "ルールを決め、計画を立て、言ったことを貫く。今日はあなたの言葉に重みがある。",
     "頑固、支配欲、硬直", "ルールは人のためにある。計画に生活を縛らせないで、少し緩めよう。"),
    ("教皇", "伝統、導き、学び", "先輩に教わるか、昔ながらのやり方で進むのが吉。着実に進めば間違いない。",
     "常識を破る、疑う、反抗", "古いやり方が合うとは限らない。疑うべきは疑って、自分の道を行こう。"),
    ("恋人", "選択、相性、ときめき", "心で選ぶべき分かれ道に立っている。胸が高鳴るほうを選んで。",
     "迷い、不均衡、選択からの逃避", "選ばずに引き延ばすのも一つの選択で、たいてい一番悪い選択になる。"),
    ("戦車", "前進、意志、勝利", "アクセル全開、ハンドルはしっかり。今日は一気に目標を取りに行くのに向いている。",
     "暴走、方向不明、内耗", "まず止まって方向を確認して。速くても逆向きでは困る。"),
    ("力", "忍耐、しなやかさ、勇気", "柔よく剛を制す時。穏やかで揺るがない態度が、正面衝突より効く。",
     "自信のなさ、焦り、無理をする", "疲れたら休もう。弱さを見せるのは恥じゃない。無理は消耗するだけ。"),
    ("隠者", "独り時間、内省、探求", "通知を切って一人で考えるのに向いている。答えは静けさの中にある。",
     "孤立、逃避、考えすぎ", "独り時間は十分。外に出て息抜きしよう。自分を孤島に閉じ込めないで。"),
    ("運命の輪", "転機、周期、幸運", "車輪は上向きに回っている。この追い風を掴もう。良いことが順番待ちをしている。",
     "低迷、繰り返し、運の悪さ", "低迷も周期の一部。落ち着いて、底で大きな決断はしないで。"),
    ("正義", "公平、因果、決断", "蒔いたものを刈り取る日。帳簿をはっきりさせ、言いたいことをはっきり言おう。",
     "偏り、責任逃れ、不公平", "まず自分の分の責任を引き受けよう。そうすれば物事は前に進む。"),
    ("吊るされた男", "待つこと、視点を変える、手放す", "角度を変えて見てみよう。詰まっている場所こそ転機かもしれない。急げないこともある。",
     "無駄な犠牲、先延ばし、意地になる", "価値のない人や事のために長く逆さまでいないで。手放すべき時は手放そう。"),
    ("死神", "終わり、変容、新生", "古い章が閉じようとしている。怖がらないで。場所を空ければ新しいものが入ってくる。",
     "変化への抵抗、未練", "手放せないものこそ、あなたを引き止めているものかもしれない。"),
    ("節制", "バランス、調和、忍耐", "急がず緩めず、ちょうどよく。今日はリズムを整えて長く続けるのに向いている。",
     "不均衡、過剰、急ぎすぎ", "何かに力を入れすぎている。少し引いて、余白を残そう。"),
    ("悪魔", "欲望、誘惑、束縛", "何に引っ張られているか見極めよう。ミルクティー、ゲーム、それとも執着。ほどほどに。",
     "解放、目覚め、断ち切る", "朗報：鎖は実は掛かっていない。あなたはもう抜け出し始めている。"),
    ("塔", "急変、崩壊、真実", "計画は乱れるかもしれない。でも崩れるのは危ない建物。建て直す好機だ。",
     "無理に維持、変化への恐れ", "自然に崩れるのを待つより、自分で壊して建て直すほうが日も選べる。"),
    ("星", "希望、癒し、ひらめき", "願い事をしよう。今日の星は格別に明るい。未来を信じるのに向いている。",
     "失望、ひらめき枯れ、自信のなさ", "今星が見えなくても、星がないわけじゃない。まずはよく眠ろう。"),
    ("月", "不安、夢、潜在意識", "霧の中で花を見るような時。結論を急がず、少し様子を見よう。",
     "霧が晴れる、真実が現れる", "悩みの種は少しずつ明らかになっている。最後のピースを待とう。"),
    ("太陽", "喜び、成功、活力", "日差しの強い一日。外出、交流、良い知らせを伝えるのに向いている。",
     "小さな陰り、喜びの割引", "喜びは少し割引されているけど、土台は晴れ。あの小さな雲を大きくしないで。"),
    ("審判", "目覚め、呼びかけ、振り返り", "過去を振り返り、心の呼びかけに応えるのに向いている。古い帳簿を清算して身軽に出発しよう。",
     "自己批判、なかなか動けない", "心の中で裁判ばかり開かないで。判決が出たら実行を。行動が内耗を治す。"),
    ("世界", "円満、完成、統合", "一つの段階が円満に幕を閉じる。自分に功績を一つ記して、もっと大きな地図を見よう。",
     "あと一歩、未完成", "あと最後の一歩だけ。締めをきちんとしてから新しい章を開こう。"),
]
assert len(TAROT_JA) == len(TAROT) == 22


def normalize_question(q):
    """Punctuation/space/fullwidth variants must not reroll the draw."""
    import unicodedata
    q = unicodedata.normalize("NFKC", q or "")
    return "".join(ch for ch in q if ch.isalnum())


def cmd_tarot(args):
    name = check_name(args.name)
    question = (args.question or "").strip()
    if len(question) > 100:
        fail("--question 太长了（≤100字）")
    if name:
        rng = seeded_rng("tarot", args.seed_id or name, today_str(), normalize_question(question))
    else:
        rng = random.Random()  # 无昵称则随机
    idx = rng.randrange(len(TAROT))
    reversed_ = rng.random() < 0.5
    ja = getattr(args, "lang", "zh") == "ja"
    card_name, kw_up, read_up, kw_rev, read_rev = (TAROT_JA if ja else TAROT)[idx]
    position = (("逆位置" if reversed_ else "正位置") if ja
                else ("逆位" if reversed_ else "正位"))
    keywords = kw_rev if reversed_ else kw_up
    reading = read_rev if reversed_ else read_up
    lines = []
    if ja:
        if name:
            lines.append(f"🔮 {name}の今日のタロット" + (f"（質問：{question}）" if question else ""))
        else:
            lines.append("🔮 タロットを1枚引きました" + (f"（質問：{question}）" if question else ""))
        lines.append(f"「{card_name}」{position}")
        lines.append(f"キーワード：{keywords}")
        lines.append(reading)
        lines.append("（お遊びなので、カードは参考程度に。道は自分で歩くものだよ）")
    else:
        if name:
            lines.append(f"🔮 {name} 的今日塔罗" + (f"（问：{question}）" if question else ""))
        else:
            lines.append("🔮 抽到一张塔罗牌" + (f"（问：{question}）" if question else ""))
        lines.append(f"「{card_name}」{position}")
        lines.append(f"关键词：{keywords}")
        lines.append(reading)
        lines.append("（娱乐一下，牌面仅供参考，路还是自己走）")
    emit({"ok": True, "text": "\n".join(lines), "card": card_name,
          "position": position, "keywords": keywords})


# ---------------------------------------------------------------- suangua
# 三爻卦（下→上）：1=阳爻，0=阴爻
TRIGRAMS = {
    (1, 1, 1): "乾", (1, 1, 0): "兑", (1, 0, 1): "离", (1, 0, 0): "震",
    (0, 1, 1): "巽", (0, 1, 0): "坎", (0, 0, 1): "艮", (0, 0, 0): "坤",
}
# 六十四卦名：行=上卦，列=下卦，顺序均为 乾兑离震巽坎艮坤
TRIGRAM_ORDER = ["乾", "兑", "离", "震", "巽", "坎", "艮", "坤"]
HEXAGRAM_TABLE = [
    ["乾为天", "天泽履", "天火同人", "天雷无妄", "天风姤", "天水讼", "天山遁", "天地否"],
    ["泽天夬", "兑为泽", "泽火革", "泽雷随", "泽风大过", "泽水困", "泽山咸", "泽地萃"],
    ["火天大有", "火泽睽", "离为火", "火雷噬嗑", "火风鼎", "火水未济", "火山旅", "火地晋"],
    ["雷天大壮", "雷泽归妹", "雷火丰", "震为雷", "雷风恒", "雷水解", "雷山小过", "雷地豫"],
    ["风天小畜", "风泽中孚", "风火家人", "风雷益", "巽为风", "风水涣", "风山渐", "风地观"],
    ["水天需", "水泽节", "水火既济", "水雷屯", "水风井", "坎为水", "水山蹇", "水地比"],
    ["山天大畜", "山泽损", "山火贲", "山雷颐", "山风蛊", "山水蒙", "艮为山", "山地剥"],
    ["地天泰", "地泽临", "地火明夷", "地雷复", "地风升", "地水师", "地山谦", "坤为地"],
]
HEXAGRAM_NAMES = {}
for _upper_i, _upper in enumerate(TRIGRAM_ORDER):
    for _lower_i, _lower in enumerate(TRIGRAM_ORDER):
        HEXAGRAM_NAMES[(_lower, _upper)] = HEXAGRAM_TABLE[_upper_i][_lower_i]
assert len(HEXAGRAM_NAMES) == 64

# 卦名 → 一句卦辞风格解读（娱乐向）
HEXAGRAM_READINGS = {
    "乾为天": "天行健，君子以自强不息，今日宜进取。",
    "坤为地": "地势坤，君子以厚德载物，宜稳扎稳打、顺势而为。",
    "水雷屯": "万事开头难，宜耐心布局，勿急于求成。",
    "山水蒙": "蒙以养正，宜虚心请教，先学后行。",
    "水天需": "需者待也，时机未到，宜蓄势等待。",
    "天水讼": "讼则终凶，宜息事宁人，少与人争。",
    "地水师": "师出以律，宜团结众人、按计划行事。",
    "水地比": "比者亲也，宜亲近贤者、抱团取暖。",
    "风天小畜": "小有积蓄，宜攒钱攒人品，密云不雨。",
    "天泽履": "履虎尾而不咥人，谨慎行事可保无虞。",
    "地天泰": "天地交泰，小往大来，诸事顺遂的好卦。",
    "天地否": "天地不交，宜收敛锋芒、韬光养晦。",
    "天火同人": "同人于野，宜与人合作、广结善缘。",
    "火天大有": "大有者丰也，宜乘势而上、收获满满。",
    "地山谦": "谦谦君子，卑以自牧，低调有福。",
    "雷地豫": "豫者乐也，宜顺势而动、适度享乐。",
    "泽雷随": "随者从也，宜顺应时势、跟对队伍。",
    "山风蛊": "蛊者事也，宜整治积弊、亡羊补牢。",
    "地泽临": "临者大也，宜亲临一线、把握机会。",
    "风地观": "观者看也，宜多看少动、审时度势。",
    "火雷噬嗑": "噬嗑者合也，宜果断处理障碍、明辨是非。",
    "山火贲": "贲者饰也，宜注重形象、小事可成。",
    "山地剥": "剥者落也，宜守不宜攻，静待转机。",
    "地雷复": "复者返也，一阳来复，好运正在回头。",
    "天雷无妄": "无妄之灾莫慌，守正待时自会过去。",
    "山天大畜": "大畜者积也，宜蓄积实力、厚积薄发。",
    "山雷颐": "颐者养也，宜养生养德、谨言慎食。",
    "泽风大过": "大过者颠也，担子偏重，宜量力而行。",
    "坎为水": "习坎重险，宜诚信待人、涉水而过。",
    "离为火": "离者丽也，宜依附正道、光明磊落。",
    "泽山咸": "咸者感也，心有灵犀，宜真诚相待。",
    "雷风恒": "恒者久也，宜持之以恒、细水长流。",
    "天山遁": "遁者退也，宜适时退避、以退为进。",
    "雷天大壮": "大壮者盛也，气势正盛，忌恃强凌人。",
    "火地晋": "晋者进也，宜积极进取、步步高升。",
    "地火明夷": "明夷者伤也，宜韬光养晦、保存实力。",
    "风火家人": "家人者齐也，宜顾家睦亲、内外分明。",
    "火泽睽": "睽者乖也，求同存异，小事可吉。",
    "水山蹇": "蹇者难也，宜止步反思、另寻蹊径。",
    "雷水解": "解者散也，难题将解，宜宽容待人。",
    "山泽损": "损者减也，宜做减法、损有余补不足。",
    "风雷益": "益者增也，宜乘势增益、利人利己。",
    "泽天夬": "夬者决也，宜当机立断、清除小人。",
    "天风姤": "姤者遇也，邂逅之机，宜谨慎把握。",
    "泽地萃": "萃者聚也，宜聚人聚财、未雨绸缪。",
    "地风升": "升者上也，宜顺势攀升、积小成大。",
    "泽水困": "困者穷也，困境之中守正，终有出路。",
    "水风井": "井者养也，宜修身养性、惠及他人。",
    "泽火革": "革者变也，宜革故鼎新、顺天应人。",
    "火风鼎": "鼎者新也，宜革新图强、稳重行事。",
    "震为雷": "震来虩虩，临危不乱，反得福气。",
    "艮为山": "艮者止也，宜知止而止、静心沉淀。",
    "风山渐": "渐者进也，循序渐进，终达高峰。",
    "雷泽归妹": "归妹者嫁也，宜顺其自然、勿强求。",
    "雷火丰": "丰者大也，盛极之时，宜居安思危。",
    "火山旅": "旅者行也，宜谨慎低调、随遇而安。",
    "巽为风": "巽者入也，宜柔顺渗透、见机行事。",
    "兑为泽": "兑者悦也，宜和颜悦色、以诚待人。",
    "风水涣": "涣者散也，宜化解隔阂、凝聚人心。",
    "水泽节": "节者止也，宜节制有度、量入为出。",
    "风泽中孚": "中孚者信也，诚信为本，可涉大川。",
    "雷山小过": "小过者小也，宜小事可为、大事勿为。",
    "水火既济": "既济者成也，事已成，宜守成防变。",
    "火水未济": "未济者未成，宜继续努力、慎终如始。",
}
assert len(HEXAGRAM_READINGS) == 64

# 日文展示: 中文卦名 -> (日文卦名（读音）, 日文卦辞)。起卦种子不因语言改变
HEXAGRAM_JA = {
    "乾为天": ("乾為天（けんいてん）", "天の動きは健やか。君子は自ら強く努める。今日は進取に良い。"),
    "坤为地": ("坤為地（こんいち）", "地の勢いは順う。君子は厚い徳で万物を載せる。着実に、流れに沿って進もう。"),
    "水雷屯": ("水雷屯（すいらいちゅん）", "万事はじめが難しい。焦らず布石を打とう。"),
    "山水蒙": ("山水蒙（さんすいもう）", "蒙を養って正す。謙虚に教わり、学んでから行おう。"),
    "水天需": ("水天需（すいてんじゅ）", "需は待つこと。時が来ていないので、力を蓄えて待とう。"),
    "天水讼": ("天水訟（てんすいしょう）", "争えば結局凶。事を収めて人と争わないのが良い。"),
    "地水师": ("地水師（ちすいし）", "師は規律をもって出る。人を束ね、計画通りに行おう。"),
    "水地比": ("水地比（すいちひ）", "比は親しむこと。賢者に近づき、助け合おう。"),
    "风天小畜": ("風天小畜（ふうてんしょうちく）", "小さく蓄える時。お金も徳も貯めよう。密雲あれど雨はまだ。"),
    "天泽履": ("天沢履（てんたくり）", "虎の尾を踏んでも噛まれない。慎重に行えば無事でいられる。"),
    "地天泰": ("地天泰（ちてんたい）", "天地が交わって泰らか。小さく去って大きく来る、万事順調な吉卦。"),
    "天地否": ("天地否（てんちひ）", "天地が交わらない。鋭さを収め、力を養おう。"),
    "天火同人": ("天火同人（てんかどうじん）", "人と野に同ず。人と協力し、広く縁を結ぼう。"),
    "火天大有": ("火天大有（かてんたいゆう）", "大有は豊かさ。勢いに乗って進み、収穫を得よう。"),
    "地山谦": ("地山謙（ちざんけん）", "謙虚な君子は自らを卑くして養う。控えめが福を呼ぶ。"),
    "雷地豫": ("雷地豫（らいちよ）", "豫は楽しむこと。流れに沿って動き、適度に楽しもう。"),
    "泽雷随": ("沢雷随（たらいずい）", "随は従うこと。時勢に順い、良い隊列につこう。"),
    "山风蛊": ("山風蠱（さんぷうこ）", "蠱は事を治めること。積弊を整え、過ちを改めよう。"),
    "地泽临": ("地沢臨（ちたくりん）", "臨は大きく臨むこと。現場に赴き、機会を掴もう。"),
    "风地观": ("風地観（ふうちかん）", "観は見ること。よく見て動きは少なく、時勢を見極めよう。"),
    "火雷噬嗑": ("火雷噬嗑（からいぜいごう）", "噬嗑は合すること。障害を果断に処理し、是非を明らかにしよう。"),
    "山火贲": ("山火賁（さんかひ）", "賁は飾ること。見た目を整えれば、小事は成る。"),
    "山地剥": ("山地剥（さんちはく）", "剥は落ちること。攻めずに守り、転機を静かに待とう。"),
    "地雷复": ("地雷復（ちらいふく）", "復は返ること。一陽が来て復る。幸運が戻りつつある。"),
    "天雷无妄": ("天雷無妄（てんらいむぼう）", "思いがけない災いに慌てないで。正しく守って時を待てば過ぎ去る。"),
    "山天大畜": ("山天大畜（さんてんたいちく）", "大畜は蓄えること。実力を蓄え、厚く積んで薄く発しよう。"),
    "山雷颐": ("山雷頤（さんらいい）", "頤は養うこと。体と徳を養い、言葉と食事を慎もう。"),
    "泽风大过": ("沢風大過（たくふうたいか）", "大過は傾くこと。荷が重いので、力相応に行おう。"),
    "坎为水": ("坎為水（かんいすい）", "坎を重ねる険しさ。誠実に人と接し、水を渡ろう。"),
    "离为火": ("離為火（りいか）", "離は麗しく付くこと。正しい道に寄り、明るく正々堂々と。"),
    "泽山咸": ("沢山咸（たくざんかん）", "咸は感じること。心が通じ合う。誠実に向き合おう。"),
    "雷风恒": ("雷風恒（らいふうこう）", "恒は久しいこと。粘り強く、細く長く続けよう。"),
    "天山遁": ("天山遁（てんざんとん）", "遁は退くこと。時に退いて、退くことで進もう。"),
    "雷天大壮": ("雷天大壮（らいてんたいそう）", "大壮は盛んなこと。勢いは盛んでも、強さで人を圧しないで。"),
    "火地晋": ("火地晋（かちしん）", "晋は進むこと。積極的に進み、段々と昇ろう。"),
    "地火明夷": ("地火明夷（ちかめいい）", "明夷は傷つくこと。光を収め、実力を守ろう。"),
    "风火家人": ("風火家人（ふうかかじん）", "家人は家を整えること。家族を大切に、内外を明らかに。"),
    "火泽睽": ("火沢睽（かたくけい）", "睽は背くこと。違いを認めて共通点を探せば、小事は吉。"),
    "水山蹇": ("水山蹇（すいざんけん）", "蹇は難いこと。立ち止まって考え、別の道を探そう。"),
    "雷水解": ("雷水解（らいすいかい）", "解は散ること。難題は解ける。人に寛容であろう。"),
    "山泽损": ("山沢損（さんたくそん）", "損は減らすこと。引き算をして、余りを不足に回そう。"),
    "风雷益": ("風雷益（ふうらいえき）", "益は増えること。勢いに乗って増やし、人にも自分にも益を。"),
    "泽天夬": ("沢天夬（たくてんかい）", "夬は決すること。機を見て断ち切り、小人を除こう。"),
    "天风姤": ("天風姤（てんぷうこう）", "姤は遇うこと。邂逅の機会は慎重に掴もう。"),
    "泽地萃": ("沢地萃（たくちすい）", "萃は集まること。人と財を集め、備えよう。"),
    "地风升": ("地風升（ちふうしょう）", "升は上ること。流れに沿って昇り、小を積んで大となそう。"),
    "泽水困": ("沢水困（たくすいこん）", "困は窮すること。困窮の中でも正しく守れば、必ず出口がある。"),
    "水风井": ("水風井（すいふうせい）", "井は養うこと。身を修め性を養い、他者にも恵もう。"),
    "泽火革": ("沢火革（たくかかく）", "革は変えること。古きを改めて新しくし、天と人に順おう。"),
    "火风鼎": ("火風鼎（かふうてい）", "鼎は新しいこと。革新して強くなり、重厚に行おう。"),
    "震为雷": ("震為雷（しんいらい）", "震が来て恐れても、危うさに乱れなければ福を得る。"),
    "艮为山": ("艮為山（ごんいざん）", "艮は止まること。止まるべきを知って止まり、心を静めよう。"),
    "风山渐": ("風山漸（ふうざんぜん）", "漸は進むこと。順を追って進めば、やがて高峰に達する。"),
    "雷泽归妹": ("雷沢帰妹（らいたくきまい）", "帰妹は嫁ぐこと。自然に任せ、無理に求めないで。"),
    "雷火丰": ("雷火豊（らいかほう）", "豊は大きいこと。盛んな時こそ、安きに居て危うさを思おう。"),
    "火山旅": ("火山旅（かざんりょ）", "旅は行くこと。慎重に控えめに、その場に安んじよう。"),
    "巽为风": ("巽為風（そんいふう）", "巽は入ること。柔らかく入り込み、機を見て行おう。"),
    "兑为泽": ("兌為沢（だいたく）", "兌は悦ぶこと。和やかな顔で、誠実に人と接しよう。"),
    "风水涣": ("風水渙（ふうすいかん）", "渙は散ること。隔たりを溶かし、人心を集めよう。"),
    "水泽节": ("水沢節（すいたくせつ）", "節は止まること。節度を持ち、収入に応じて出そう。"),
    "风泽中孚": ("風沢中孚（ふうたくちゅうふ）", "中孚は信じること。誠信を本とすれば、大川も渡れる。"),
    "雷山小过": ("雷山小過（らいざんしょうか）", "小過は小さいこと。小事はしてよいが、大事はしないで。"),
    "水火既济": ("水火既済（すいかきせい）", "既済は成ること。事は成った。守りを固めて変化に備えよう。"),
    "火水未济": ("火水未済（かすいびせい）", "未済は未だ成らざること。努力を続け、終わりまで慎もう。"),
}
assert set(HEXAGRAM_JA) == set(HEXAGRAM_READINGS) and len(HEXAGRAM_JA) == 64


def hexagram_name(lines):
    """lines: 自下而上 6 个 0/1。"""
    lower = TRIGRAMS[tuple(lines[0:3])]
    upper = TRIGRAMS[tuple(lines[3:6])]
    return HEXAGRAM_NAMES[(lower, upper)]


def render_lines(lines, changing, ja=False):
    """自上而下渲染爻象，变爻标注。"""
    out = []
    for i in range(5, -1, -1):
        symbol = "⚊" if lines[i] else "⚋"
        mark = ("  ← 変爻" if ja else "  ← 变爻") if i in changing else ""
        out.append(f"  {symbol}{mark}")
    return out


def cmd_suangua(args):
    name = check_name(args.name)
    question = (getattr(args, "question", None) or "").strip()
    if len(question) > 100:
        fail("--question 太长了（≤100字）")
    if name:
        rng = seeded_rng("suangua", args.seed_id or name, today_str(),
                         normalize_question(question))
    else:
        rng = random.Random()
    # 三枚铜钱法：每爻掷三枚，字=2、背=3，总和 6老阴(变) 7少阳 8少阴 9老阳(变)
    lines, changing = [], []
    for i in range(6):
        total = sum(rng.choice((2, 3)) for _ in range(3))
        lines.append(1 if total in (7, 9) else 0)
        if total in (6, 9):
            changing.append(i)
    base_name = hexagram_name(lines)
    ja = getattr(args, "lang", "zh") == "ja"
    def disp(zh_name):
        return HEXAGRAM_JA[zh_name][0] if ja else zh_name
    def reading(zh_name):
        return HEXAGRAM_JA[zh_name][1] if ja else HEXAGRAM_READINGS[zh_name]
    out = []
    if ja:
        out.append((f"☯️ {name}の今日の卦" if name else "☯️ 卦を立てました")
                   + (f"（質問：{question}）" if question else ""))
    else:
        out.append((f"☯️ {name} 的今日卦象" if name else "☯️ 为你起了一卦")
                   + (f"（问：{question}）" if question else ""))
    out.extend(render_lines(lines, set(changing), ja))
    out.append(f"本卦：{disp(base_name)}")
    out.append(reading(base_name))
    changed_name = None
    if changing:
        changed = list(lines)
        for i in changing:
            changed[i] = 1 - changed[i]
        changed_name = hexagram_name(changed)
        if ja:
            pos = "、".join(f"第{i + 1}爻" for i in changing)
            out.append(f"変爻：{pos}、変卦：{disp(changed_name)}")
            out.append(f"変卦の意味：{reading(changed_name)}")
        else:
            pos = "、".join(f"第{i + 1}爻" for i in changing)
            out.append(f"变爻：{pos}，变卦：{changed_name}")
            out.append(f"变卦之意：{HEXAGRAM_READINGS[changed_name]}")
    else:
        out.append("六爻は静かで変爻なし。事は本卦の意味の通りに進みます。" if ja
                   else "六爻安静，无变爻，事情按本卦之意走。")
    out.append("（お遊びの占いなので、卦は参考程度に）" if ja
               else "（娱乐算卦，卦象仅供参考）")
    emit({"ok": True, "text": "\n".join(out), "hexagram": disp(base_name),
          "changed_hexagram": disp(changed_name) if changed_name else None,
          "changing_lines": [i + 1 for i in changing]})


# ---------------------------------------------------------------- point24
def solve24(nums):
    """返回一个解表达式字符串，无解返回 None。用 Fraction 精确运算。"""
    items = [(Fraction(n), str(n)) for n in nums]

    def rec(items):
        if len(items) == 1:
            return items[0][1] if items[0][0] == 24 else None
        for i in range(len(items)):
            for j in range(len(items)):
                if i == j:
                    continue
                a, b = items[i], items[j]
                rest = [items[k] for k in range(len(items)) if k not in (i, j)]
                candidates = [
                    (a[0] + b[0], f"({a[1]}+{b[1]})"),
                    (a[0] - b[0], f"({a[1]}-{b[1]})"),
                    (a[0] * b[0], f"({a[1]}*{b[1]})"),
                ]
                if b[0] != 0:
                    candidates.append((a[0] / b[0], f"({a[1]}/{b[1]})"))
                for value, expr in candidates:
                    found = rec(rest + [(value, expr)])
                    if found is not None:
                        return found
        return None

    return rec(items)


def cmd_point24(args):
    seed = (args.seed or "").strip()
    if len(seed) > 100:
        fail("--seed 太长了（≤100字）")
    rng = seeded_rng("point24", seed, today_str()) if seed else random.Random()
    nums = [3, 3, 8, 8]
    for _ in range(1000):
        cand = [rng.randint(1, 13) for _ in range(4)]
        if solve24(cand) is not None:
            nums = cand
            break
    text = (f"🃏 24 点挑战：{'、'.join(str(n) for n in nums)}\n"
            "用加减乘除和括号，每个数字恰好用一次，算出 24。\n"
            "把算式发给我，我来验算对不对！")
    emit({"ok": True, "text": text, "nums": nums})


def safe_eval_expr(expr):
    """AST 白名单求值：只允许数字与 + - * / ( ) 和一元正负号。

    返回 (Fraction 值, 用到的数字列表)。禁止 eval 任意代码。
    """
    if len(expr) > 200:
        raise ValueError("算式太长了")
    tree = ast.parse(expr, mode="eval")

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ValueError("算式里只能用数字")
            if isinstance(node.value, float) and not node.value.is_integer():
                raise ValueError("算式里只能用整数")
            return Fraction(int(node.value))
        if isinstance(node, ast.BinOp) and isinstance(
                node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if right == 0:
                raise ValueError("除数不能为 0")
            return left / right
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = walk(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        raise ValueError("算式里只能用数字和 + - * / ( )")

    numbers = []

    def collect(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            numbers.append(int(node.value))
        for child in ast.iter_child_nodes(node):
            collect(child)

    collect(tree)
    return walk(tree), numbers


def cmd_point24_check(args):
    try:
        nums = [int(x.strip()) for x in args.nums.split(",")]
    except (ValueError, AttributeError):
        fail("--nums 格式不对，应为 a,b,c,d 四个整数")
    if len(nums) != 4 or any(n < 1 or n > 13 for n in nums):
        fail("--nums 应为 4 个 1-13 的整数")
    expr = (args.expr or "").strip().replace("×", "*").replace("÷", "/").replace(" ", "")
    if not expr:
        fail("--expr 不能为空")
    try:
        value, used = safe_eval_expr(expr)
    except (ValueError, SyntaxError) as e:
        emit({"ok": True, "text": f"❌ 算式不合法：{e}", "correct": False})
    if sorted(used) != sorted(nums):
        emit({"ok": True,
              "text": f"❌ 数字对不上：题目是 {nums}，你的算式用了 {sorted(used)}，每个数字要恰好用一次。",
              "correct": False})
    if value == 24:
        emit({"ok": True, "text": f"✅ 答对了！{expr} = 24，漂亮！", "correct": True})
    shown = str(value.numerator) if value.denominator == 1 else f"{value}（≈{float(value):.2f}）"
    emit({"ok": True, "text": f"❌ 还差一点：{expr} = {shown}，不是 24，再想想？",
          "correct": False})


# ---------------------------------------------------------------- life
# (天赋名, 稀有度, 说明, 属性修正 dict)
TALENTS = [
    ("天生丽质", "稀有", "从小就是人群焦点", {"颜值": 2}),
    ("过目不忘", "稀有", "看一遍就记住", {"智力": 2}),
    ("钢筋铁骨", "稀有", "很少生病，恢复力惊人", {"体质": 2}),
    ("含着金汤匙", "传说", "出生就在罗马", {"家境": 3}),
    ("学霸附体", "稀有", "考试如喝水", {"智力": 2}),
    ("运动健将", "普通", "校运会常客", {"体质": 1}),
    ("社交达人", "普通", "朋友遍天下", {"颜值": 1}),
    ("投资眼光", "稀有", "买啥涨啥（大部分时候）", {"家境": 2}),
    ("夜猫子", "普通", "越夜越精神", {"体质": -1, "智力": 1}),
    ("干饭人", "普通", "吃饭第一名", {"体质": 1}),
    ("欧皇附体", "传说", "抽卡从不歪", {"家境": 1, "颜值": 1}),
    ("非酋本酋", "普通", "保底是宿命", {"家境": -1}),
    ("音乐天才", "稀有", "听一遍就能哼出来", {"智力": 1, "颜值": 1}),
    ("绘画天赋", "普通", "涂鸦都被夸", {"颜值": 1}),
    ("代码圣体", "稀有", "写代码没有 bug（才怪）", {"智力": 2}),
    ("厨艺精湛", "普通", "做饭好吃到开店", {"体质": 1}),
    ("力大无穷", "普通", "能徒手开罐头", {"体质": 1}),
    ("记忆力差", "普通", "转头就忘", {"智力": -1}),
    ("路痴晚期", "普通", "导航都救不了", {"智力": -1, "体质": 1}),
    ("招猫体质", "普通", "走到哪猫跟到哪", {"颜值": 1}),
    ("早起困难户", "普通", "闹钟是摆设", {"体质": -1}),
    ("语言天赋", "稀有", "学外语像母语", {"智力": 2}),
    ("商业头脑", "稀有", "天生会做生意", {"家境": 2}),
    ("颜值平平", "普通", "泯然众人矣", {"颜值": -1}),
    ("体弱多病", "普通", "医院常客", {"体质": -2, "智力": 1}),
    ("长寿基因", "传说", "家族里个个高寿", {"体质": 3}),
    ("锦鲤本鲤", "稀有", "转发你的人都好运", {"家境": 1}),
    ("手残党", "普通", "手工活绝缘体", {"智力": -1}),
    ("电竞天赋", "稀有", "反应速度拉满", {"智力": 1, "体质": 1}),
    ("写作天赋", "普通", "作文常被当范文", {"智力": 1}),
    ("舞蹈天赋", "普通", "律动感十足", {"颜值": 1, "体质": 1}),
    ("数学天才", "稀有", "心算比计算器快", {"智力": 2}),
    ("家道中落", "普通", "曾经阔过", {"家境": -2, "智力": 1}),
    ("白手起家", "稀有", "靠自己闯出一片天", {"家境": 2}),
    ("万人迷", "传说", "人见人爱花见花开", {"颜值": 3}),
    ("天煞孤星", "普通", "习惯了一个人", {"颜值": -1, "智力": 1}),
    ("养生达人", "普通", "保温杯里泡枸杞", {"体质": 2}),
    ("熬夜冠军", "普通", "修仙到天亮", {"体质": -2, "智力": 1}),
    ("幸运观众", "普通", "总被抽中上台", {"家境": 1}),
    ("学渣逆袭", "稀有", "后期发力型选手", {"智力": 2}),
    ("美食家舌头", "普通", "一口吃出调料表", {"体质": 1}),
    ("方向感极强", "普通", "自带 GPS", {"智力": 1}),
    ("收藏家", "普通", "什么都想集齐", {"家境": -1}),
    ("乐天派", "普通", "天塌下来当被盖", {"体质": 1}),
    ("完美主义", "普通", "细节控晚期", {"智力": 1, "体质": -1}),
]
RARITY_WEIGHT = {"普通": 70, "稀有": 25, "传说": 5}

# (年龄段, 条件属性或 None, 事件文案池)
LIFE_EVENTS = [
    ((0, 3), None, ["在摇篮里学会了翻身，家里人高兴坏了", "抓周抓了个计算器，长辈们若有所思",
                    "第一次开口叫人，全家沸腾", "学会走路后满屋子探险，磕磕绊绊"]),
    ((4, 6), "智力", ["幼儿园里认字最快，被老师夸聪明", "背唐诗张口就来，成了小明星",
                      "拼图玩得飞起，专注力惊人"]),
    ((4, 6), "颜值", ["幼儿园文艺汇演站 C 位", "被邻居夸像小童星，拍照停不下来"]),
    ((4, 6), None, ["在幼儿园交到了第一个好朋友", "学会了骑小三轮车，满小区溜达",
                    "把玩具拆了又装不回去，被批评了一顿"]),
    ((7, 12), "智力", ["小学奥数拿了奖，成了别人家的孩子", "作文被当范文全班朗读",
                       "自学编程做了个小游戏，同学都来围观"]),
    ((7, 12), "体质", ["校运会短跑冠军，风一样的少年", "爬树掏鸟窝（未遂）被逮个正着"]),
    ((7, 12), None, ["迷上了集卡，零花钱全砸进去", "和同桌传纸条被老师没收",
                     "暑假在乡下疯玩，晒得黢黑", "第一次养小动物，责任感拉满"]),
    ((13, 18), "智力", ["中考超常发挥，考入重点高中", "物理竞赛获奖，保送消息传来",
                        "高考发挥稳定，去了心仪的大学"]),
    ((13, 18), "颜值", ["青春期颜值开挂，情书收到手软", "校草/校花评选榜上有名"]),
    ((13, 18), None, ["和朋友组了个乐队（只排练过三次）", "沉迷游戏被家长断网，斗智斗勇",
                      "暗恋同桌三年，毕业才敢说", "叛逆期染了头发，被教导主任谈话"]),
    ((19, 25), "智力", ["大学拿了奖学金，还发了论文", "毕业进了大厂，起薪羡煞旁人",
                        "考研上岸，继续深造"]),
    ((19, 25), "家境", ["家里支持了一笔启动资金，开始创业", "毕业旅行环游了半个中国"]),
    ((19, 25), None, ["毕业季和室友抱头痛哭", "第一份工作干了三个月就跑路",
                      "在出租屋里学会了做饭", "谈了场轰轰烈烈的恋爱"]),
    ((26, 35), "家境", ["事业起飞，买房买车一步到位", "投资眼光毒辣，资产翻了几倍"]),
    ((26, 35), "颜值", ["成了朋友圈里的颜值担当，约拍不断", "靠颜值在职场如鱼得水"]),
    ((26, 35), None, ["结了婚，婚礼上哭成泪人", "升职加薪，成了团队骨干",
                      "裸辞去旅行，找回了自己", "养了只猫，从此有了软肋和铠甲"]),
    ((36, 50), None, ["孩子出生，正式升级为家长", "事业进入平台期，开始养生",
                      "老朋友聚会，聊的都是房贷和体检", "培养了个新爱好，乐在其中",
                      "父母老了，开始学着照顾他们"]),
    ((51, 65), "体质", ["广场舞领队，身体倍儿棒", "爬山比年轻人还快"]),
    ((51, 65), None, ["退休了，种花养鸟下棋", "带孙辈，含饴弄孙",
                      "和老伴去旅行，补上年轻时的遗憾", "成了小区里德高望重的长辈"]),
    ((66, 85), None, ["儿孙绕膝，享受天伦之乐", "写回忆录，把一生讲给后人听",
                      "依旧耳聪目明，每天散步五公里", "成了家族聚会的主心骨"]),
    ((86, 110), None, ["高寿老人，街道办送来寿桃", "五代同堂，人生圆满"]),
]



def cmd_life(args):
    name = check_name(args.name)
    rng = random.Random()
    attrs = {"颜值": 0, "智力": 0, "体质": 0, "家境": 0}
    # 总点数固定 20 点随机分配（每项至少 1）
    keys = list(attrs)
    for k in keys:
        attrs[k] = 1
    for _ in range(20 - len(keys)):
        attrs[rng.choice(keys)] += 1
    # 抽 3 个不重复天赋（按稀有度加权）
    pool = list(TALENTS)
    talents = []
    for _ in range(3):
        weights = [RARITY_WEIGHT[t[1]] for t in pool]
        pick = rng.choices(pool, weights=weights, k=1)[0]
        talents.append(pick)
        pool.remove(pick)
        for k, v in pick[3].items():
            attrs[k] = max(0, attrs[k] + v)
    # 享年：体质影响
    lifespan = int(rng.gauss(72 + attrs["体质"] * 2.2, 9))
    lifespan = max(35, min(108, lifespan))
    # 事件：每个年龄段挑一条，优先与最高属性相关
    top_attr = max(attrs, key=lambda k: attrs[k])
    events = []
    seen_ranges = []
    for (lo, hi), cond, pool_texts in LIFE_EVENTS:
        if lo > lifespan:
            continue
        if (lo, hi) in seen_ranges:
            continue
        if cond is not None and cond != top_attr and rng.random() < 0.75:
            continue
        seen_ranges.append((lo, hi))
        age = rng.randint(lo, min(hi, lifespan))
        events.append((age, rng.choice(pool_texts)))
    events.sort()
    total = sum(attrs.values())
    if total >= 30:
        verdict = "天胡开局，人生赢家剧本"
    elif total >= 26:
        verdict = "顺风顺水，令人羡慕的一生"
    elif total >= 22:
        verdict = "有起有落，精彩纷呈"
    elif total >= 18:
        verdict = "平平淡淡才是真"
    else:
        verdict = "逆风局，但依然活出了自己的样子"
    who = name or "你"
    lines = [f"🎲 {who} 的人生重开模拟"]
    lines.append("属性：" + " ".join(f"{k}{v}" for k, v in attrs.items()))
    lines.append("天赋：" + "、".join(f"【{t[1]}】{t[0]}（{t[2]}）" for t in talents))
    for age, text in events:
        lines.append(f"{age}岁：{text}")
    lines.append(f"享年 {lifespan} 岁。总评：{verdict}。")
    lines.append("（纯属娱乐，重开请再 @ 我）")
    emit({"ok": True, "text": "\n".join(lines), "attrs": attrs,
          "talents": [t[0] for t in talents], "lifespan": lifespan})


# ---------------------------------------------------------------- moyu
MOYU_QUOTES = [
    "摸鱼一时爽，一直摸鱼一直爽。",
    "工作是老板的，身体是自己的。",
    "只要我摸得够快，KPI 就追不上我。",
    "带薪拉屎是打工人的基本权利。",
    "今天的班就上到这里，剩下的明天再说。",
    "摸鱼不是偷懒，是给大脑放个假。",
    "工资里包含了摸鱼的钱，不摸就亏了。",
    "开会时点头，散会后摸鱼，这叫节奏感。",
    "人生苦短，及时摸鱼。",
    "摸鱼使我快乐，快乐使我长寿。",
    "假装忙碌也是一种忙碌。",
    "下班倒计时，是打工人最伟大的发明。",
    "茶水间是摸鱼者的圣地。",
    "工作再忙，也要记得喝水上厕所看窗外。",
    "摸鱼的最高境界：看起来在思考人生。",
    "今天摸的鱼，是明天活下去的力气。",
    "不要和摸鱼的人比效率，他们在保存实力。",
    "周五下午的摸鱼，叫战略性休整。",
    "摸鱼一分钟，快乐六十秒。",
    "打工人的尊严，从准时下班开始。",
    "屏幕上是表格，心里是诗和远方。",
    "摸鱼不是目的，活着才是。",
]


def cmd_moyu(args):
    now = datetime.now(TZ)
    today = now.date()
    weekday_names = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    weekday = today.weekday()  # 0=周一
    days_to_weekend = 0 if weekday >= 5 else 5 - weekday
    if today.month == 12:
        next_month = today.replace(year=today.year + 1, month=1, day=1)
    else:
        next_month = today.replace(month=today.month + 1, day=1)
    days_to_month_end = (next_month - today).days - 1
    new_year = today.replace(year=today.year + 1, month=1, day=1)
    days_to_new_year = (new_year - today).days
    rng = seeded_rng("moyu", today.isoformat())
    index = rng.randint(55, 100) if weekday < 5 else rng.randint(90, 100)
    quote = rng.choice(MOYU_QUOTES)
    lines = [f"🐟 摸鱼日历 · {today.year}年{today.month}月{today.day}日 {weekday_names[weekday]}"]
    if weekday >= 5:
        lines.append("今天是周末，还摸什么鱼，光明正大地躺！")
    else:
        lines.append(f"距周末还有 {days_to_weekend} 天")
    lines.append(f"距月底还有 {days_to_month_end} 天 · 距元旦还有 {days_to_new_year} 天")
    lines.append(f"今日摸鱼指数：{index}/100")
    lines.append(f"摸鱼语录：{quote}")
    emit({"ok": True, "text": "\n".join(lines), "moyu_index": index,
          "days_to_weekend": days_to_weekend})


# ---------------------------------------------------------------- kfc
KFC_TEMPLATES = [
    "今天是疯狂星期四，谁请我吃肯德基？V我50，聆听我的复仇计划。",
    "我本是豪门少爷，却被诡计多端的奸人所害。家人弃我、师门逐我，甚至断我灵脉。重生一世，今天肯德基疯狂星期四，谁请我吃？",
    "长话短说，今天疯狂星期四，V我50看看实力。",
    "本人刚从国外回来，对国内不太了解。今天是疯狂星期四吗？如果是，请我吃肯德基，谢谢。",
    "你知道吗，今天是肯德基疯狂星期四。不知道也没关系，现在你知道了，该请我吃了。",
    "别问，问就是疯狂星期四。V我50，咱们就是异父异母的亲兄弟。",
    "我正在参加一个挑战：疯狂星期四不花自己钱吃肯德基。成败在此一举，V我50助我通关。",
    "今天疯狂星期四，肯德基的蛋挞在向我招手，而我的钱包在向我摇头。谁来救救孩子？",
    "算命的说我今天有口福，掐指一算，原来是疯狂星期四。V我50，应验天机。",
    "我宣布个事：今天疯狂星期四。没了，就这事。哦对，请我吃肯德基。",
    "别人在疯狂星期四吃肯德基，我在疯狂星期四发文案。差距在哪？差你V我50。",
    "疯狂星期四，疯狂的是价格，星期的是四，V我50的是你。",
    "我有个朋友说今天请我吃肯德基，我等了一天，他还没出现。你愿意当这个朋友吗？",
    "人生无常，大肠包小肠。今天疯狂星期四，V我50，吃顿好的。",
    "听说在疯狂星期四请人吃肯德基的人，下辈子会变成有钱人。机会给你了，把握住。",
    "我已经三天没吃饭了，就等疯狂星期四这一顿。V我50，救人一命胜造七级浮屠。",
    "疯狂星期四文案写了这么多条，肯德基还没给我打钱。但你V我50，我立刻请你吃。",
]


def cmd_kfc(args):
    now = datetime.now(TZ)
    rng = random.Random()
    text = rng.choice(KFC_TEMPLATES)
    if now.weekday() != 3:  # 不是周四
        weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        prefix = f"（虽然今天是{weekday_names[now.weekday()]}，但疯狂的心不分星期几）\n"
        text = prefix + text
    emit({"ok": True, "text": "🍗 " + text})


# ---------------------------------------------------------------- 114514
def _all_values(ds):
    """ds 中数字各用一次能拼出的 {整数值: 表达式}（拼接多位数 + 四则运算）。

    只用于 ≤4 个数字的子集，搜索量可控。
    """
    results = {}

    def rec(items):
        if len(items) == 1:
            value, expr = items[0]
            if value.denominator == 1 and int(value) not in results:
                results[int(value)] = expr
            return
        for i in range(len(items)):
            for j in range(len(items)):
                if i == j:
                    continue
                a, b = items[i], items[j]
                rest = tuple(items[k] for k in range(len(items)) if k not in (i, j))
                cands = [(a[0] + b[0], f"({a[1]}+{b[1]})"),
                         (a[0] - b[0], f"({a[1]}-{b[1]})"),
                         (a[0] * b[0], f"({a[1]}*{b[1]})")]
                if b[0] != 0:
                    cands.append((a[0] / b[0], f"({a[1]}/{b[1]})"))
                if a[1].isdigit() and b[1].isdigit():
                    cands.append((Fraction(int(a[1] + b[1])), a[1] + b[1]))
                for value, expr in cands:
                    if abs(value) > 300000:
                        continue
                    rec(rest + ((value, expr),))

    rec(tuple((Fraction(d), str(d)) for d in ds))
    return results


def _build_114514_exact(n):
    """用 1,1,4,5,1,4 各恰好一次拼 n（顶层拆成两组搜索），找不到返回 None。"""
    digits = [1, 1, 4, 5, 1, 4]
    cache = {}

    def values(ds_tuple):
        if ds_tuple not in cache:
            cache[ds_tuple] = _all_values(list(ds_tuple))
        return cache[ds_tuple]

    for k in (3, 2, 4):
        seen_splits = set()
        for combo in itertools.combinations(range(6), k):
            rest_idx = tuple(i for i in range(6) if i not in combo)
            left_key = tuple(sorted(digits[i] for i in combo))
            right_key = tuple(sorted(digits[i] for i in rest_idx))
            if (left_key, right_key) in seen_splits:
                continue
            seen_splits.add((left_key, right_key))
            left, right = values(left_key), values(right_key)
            for a_val, a_expr in left.items():
                if n - a_val in right:
                    return f"{a_expr}+{right[n - a_val]}"
                if a_val - n in right:
                    return f"{a_expr}-{right[a_val - n]}"
                if a_val != 0 and n % a_val == 0 and n // a_val in right:
                    return f"{a_expr}*{right[n // a_val]}"
                if n != 0 and a_val % n == 0 and a_val // n in right and a_val // n != 0:
                    return f"{a_expr}/{right[a_val // n]}"
                # 拼接：a 的字面量 + b 的字面量 = n 的十进制写法
                if a_expr.isdigit() and str(n).startswith(a_expr) and len(str(n)) > len(a_expr):
                    suffix = str(n)[len(a_expr):]
                    if right.get(int(suffix)) == suffix:
                        return str(n)
    return None


# 只用 1/4/5 拼十进制数字（恒等式兜底，数字可重复使用）
_DIGIT_EXPR = {
    0: "(1-1)", 1: "1", 2: "(1+1)", 3: "(4-1)", 4: "4",
    5: "5", 6: "(5+1)", 7: "(5+1+1)", 8: "(4+4)", 9: "(5+4)",
}


def _build_number_horner(m):
    """用 1/4/5 以 Horner 形式拼出非负整数 m，如 42 = ((4)*(5+4+1)+(1+1))。"""
    digits = [int(c) for c in str(m)]
    expr = _DIGIT_EXPR[digits[0]]
    for d in digits[1:]:
        if d == 0:
            expr = f"({expr}*(5+4+1))"
        else:
            expr = f"({expr}*(5+4+1)+{_DIGIT_EXPR[d]})"
    return expr


def cmd_114514(args):
    n = args.num
    if n is None:
        fail("--num 不能为空")
    if n < 0 or n > 100000:
        fail("--num 范围是 0-100000")
    expr = _build_114514_exact(n)
    exact = expr is not None
    if not exact:
        # 恒等式兜底：直接拼 n，或 114514 - (114514-n)，取较短者
        direct = _build_number_horner(n)
        via = f"114514-{_build_number_horner(114514 - n)}"
        expr = direct if len(direct) <= len(via) else via
    # 验算（安全求值，不用 eval）
    try:
        value, _used = safe_eval_expr(expr)
    except (ValueError, SyntaxError):
        fail("内部验算失败，换个数字试试？")
    if value != n:
        fail("内部验算失败，换个数字试试？")
    if exact:
        used_digits = sorted(int(c) for c in expr if c.isdigit())
        if used_digits != [1, 1, 1, 4, 4, 5]:
            fail("内部验算失败，换个数字试试？")
        note = "1、1、4、5、1、4 每个数字恰好用一次！"
    else:
        note = "（用 114514 的数字分解论证，数字可重复使用）"
    text = (f"😤 {n}？这还不简单：\n{n} = {expr}\n"
            f"验算：{expr} = {n}。{note}\n哼哼哼啊啊啊啊啊！")
    emit({"ok": True, "text": text, "expr": expr, "num": n, "exact": exact})


# ---------------------------------------------------------------- ascii
def cmd_ascii(args):
    path = (args.file or "").strip()
    if not path:
        fail("--file 不能为空")
    width = args.width if args.width is not None else 60
    if width < 10:
        fail("--width 太小了（至少 10）")
    if width > 80:
        width = 80
    if not os.path.isfile(path):
        fail(f"文件不存在：{path}")
    try:
        from PIL import Image
    except ImportError:
        fail("缺少 Pillow，字符画暂时用不了")
    try:
        with Image.open(path) as img:
            img = img.convert("L")
            orig_w, orig_h = img.size
            if orig_w == 0 or orig_h == 0:
                fail("图片尺寸异常")
            # 字符高宽比约 2:1，高度减半修正
            height = max(1, int(width * orig_h / orig_w * 0.5))
            if height > 100:
                height = 100
                width = max(10, int(height * orig_w / orig_h * 2))
                if width > 80:
                    width = 80
            small = img.resize((width, height))
            pixels = list(small.getdata())
    except SystemExit:
        raise
    except Exception:
        fail("这不是一张能打开的图片")
    chars = "@%#*+=-:. "  # 由暗到亮
    lines = []
    for y in range(height):
        row = pixels[y * width:(y + 1) * width]
        lines.append("".join(chars[min(len(chars) - 1, p * len(chars) // 256)]
                             for p in row).rstrip())
    emit({"ok": True, "text": "\n".join(lines), "width": width, "height": height})


# ---------------------------------------------------------------- main
def main():
    parser = JsonArgumentParser(prog="fun2.py")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("tarot")
    p.add_argument("--name")
    p.add_argument("--question")
    p.add_argument("--seed-id", default=None)
    p.add_argument("--lang", default="zh", choices=["zh", "ja"])

    p = sub.add_parser("suangua")
    p.add_argument("--name")
    p.add_argument("--seed-id", default=None)
    p.add_argument("--question", default=None)
    p.add_argument("--lang", default="zh", choices=["zh", "ja"])

    p = sub.add_parser("point24")
    p.add_argument("--seed")

    p = sub.add_parser("point24-check")
    p.add_argument("--nums", required=True)
    p.add_argument("--expr", required=True)

    p = sub.add_parser("life")
    p.add_argument("--name")

    sub.add_parser("moyu")
    sub.add_parser("kfc")

    p = sub.add_parser("114514")
    p.add_argument("--num", type=int, required=True)

    p = sub.add_parser("ascii")
    p.add_argument("--file", required=True)
    p.add_argument("--width", type=int, default=60)

    args = parser.parse_args()
    handlers = {
        "tarot": cmd_tarot,
        "suangua": cmd_suangua,
        "point24": cmd_point24,
        "point24-check": cmd_point24_check,
        "life": cmd_life,
        "moyu": cmd_moyu,
        "kfc": cmd_kfc,
        "114514": cmd_114514,
        "ascii": cmd_ascii,
    }
    handler = handlers.get(args.cmd)
    if handler is None:
        fail("用法：fun2.py tarot|suangua|point24|point24-check|life|moyu|kfc|114514|ascii ...")
    handler(args)


if __name__ == "__main__":
    main()
