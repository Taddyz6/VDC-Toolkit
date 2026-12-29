"""Bounded personal references without a phone number or email.

Match the role or speech act and the following boundary together. A title,
a label ending in a colon, or a name-shaped string alone is not evidence.
"""

import re

from .context import FAMILY_NAMES, NAME_PATTERN, plausible_name

_HAN = r"[\u3400-\u9fff]"
# Less common surnames are enabled for explicit speaker and role cues only.
_RARE = "佟郁卜谷冀尚骆屠钮仲左申庄艾丛苑蔺晏庾甯巩栗瞿辜狄闻邰岑暴薄饶郜厉姬贲党蒲茹韶"
_FAMILY = f"[{FAMILY_NAMES}{_RARE}]"
_ALIAS = rf"(?:[阿小老]{_HAN}|(?P<repeat>{_HAN})(?P=repeat))"
_NAMED = rf"(?:{NAME_PATTERN}?|[{_RARE}]{_HAN}{{1,2}}?|{_ALIAS})"
_LATIN = r"(?:[A-Z]?[a-z]{3,10})(?![a-zA-Z0-9_.@\-])"
# These can look like plausible names even in a speaker position. Keep the
# distinctions local to weak conversational cues, never to explicit fields.
_TERMS = """
    林肯 金龙 福特 江铃 长安 长城 金杯 阿里 阿里云 阿维塔 车友 车队 门店 工位 车间 地点
    马达 方向 方向灯 马力 车型 空挡 冷却 车载 路况 路口 路面 高速 高速路 高峰 高档 高端 高亮
    高温 高低压 电机 机油 车子 车主 司机 乘客 公司 服务站 平台 程序 接口 技术 班组 客服 售后
    助理 队长 主管 厂家 卡车 方案 安全 高效 当前 价值 时间 负责 地址 交车 反映 小程序 小伙伴
    同事 同学 朋友 大家 本人 自己 我们 你们 弟弟 妹妹 哥哥 姐姐 叔叔 爸爸 妈妈 好好 先生
    高级 高中 明年 刚刚 看看 等等 明明 包裹 康复 方便 名字 周转 常规 偶尔 突然 通知 正常
    经常 周边 长途 白色 蓝色 城市 今天 每天 上海 北京 广州 常州 沈阳 宋代 宋朝
    admin info note email phone mobile order service time error code version vin app wifi usb
    can cpu log debug status test user owner help support contact date ticket link team name url
    高音 安全带 安全锤 高尔夫 张紧轮 张紧器 陈旧 顾客 关门 关窗 安装 成功 成员 单元 项目 房东 爷爷 奶奶 阿姨 外婆 外公 姥姥 姥爷 媳妇 父母 老人 家人
    马力表 怠速 马自达 小客车 空调风 许可 传感器 小灯 常亮 明日 明晚 明早 高速上 高速挡
    关锁 高速档 安防 安全阀 时间表 变速箱 故障灯 高速跑 解锁 朝向 暂停 操作 客户端 方向盘

    """
_WORDS = frozenset(_TERMS.split())
_MODIFIER = re.compile(
    r"(?:明天|高压|方便|张贴|周[一二三四五六日末]).?|小[区组车型心时朋友孩哥姐店程路马雨灯计结号费票窗幅]|老[板师客户]"
)
_TITLE = r"(?:先生|女士|师傅|教授|技师|老师|医生|工程师|律师|经理)"
_HAS_TITLE = re.compile(_TITLE)
_TITLED = re.compile(
    rf"(?:^|[ \t:;。!?,\n、]|这边是|本人是|协助|申请人|送修人|借款人|车主姓名|同乘人|请问|请找|叫|是|给|请|让|由|在|一下|咨询|"
    rf"客户|用户|车主|驾驶员|接车人|顾问|联系人|来电人|患者|负责人|原告|被告|房东|承租方|出租方|租客|拜访了|签收|请转告|这位)"
    rf"[ :=]{{0,3}}(?P<name>{_NAMED}|{_FAMILY})(?={_TITLE})"
)
_SPEAKER = re.compile(
    rf"(?:^|[ \t;。!?,\n、])(?P<name>{_NAMED}|{_LATIN})[ \t]{{0,2}}:[ \t]{{0,3}}(?={_HAN})"
)
_ROLE = (
    r"客户|车主|用户|顾客|车友|司机|乘客|驾驶员|送修人|接车人|售后顾问|维修顾问|技师|"
    r"同事|同学|同桌|朋友|同伴|邻居|室友|舍友|同乘人|同车人|同乡|同僚|老友|发小|同组|店长|组长|主管|志愿者|前辈|学姐|学长|"
    r"助理|顾问|经办人|实习生|负责人|接单人|经理|快递员|收货人|收件人|签收人|"
    r"家属|爱人|丈夫|妻子|配偶|搭档|搭子|表哥|表姐|表弟|表妹|侄子|外甥|弟弟|妹妹|我爸|我妈|哥哥|姐姐|叔叔|阿姨|堂[兄弟姐妹]|同学代表"
)
_LINK = (
    rf"(?:{_ROLE})(?:的名字|名字|写的|叫|姓名)?(?:是|为)?|"
    r"我叫|我是|他叫|她叫|本人是|名字叫|名字是|姓名为|写着|登记为|刻着|人是|收款人显示|好像叫|叫做|"
    r"请联系|联系了|联系(?!方式)|签字人|请通知|请致电|转告|转给|请找|来电人|来电者|帮忙通知|麻烦联系|转交给"
)
_END = r"(?:$|[ \t;:。!?,\n、(]|(?<![A-Za-z])[0-9])"
_VERB = (
    r"说|问|帮|非要|已经|来|去|会|要|和|跟|今天|明天|昨天|刚|最近|上周|前几天|"
    r"一起|通知|到店|约|拼|打电话|表示|介绍|打算|给我|发来|电话|手机|联系|的|也|"
    r"反馈|正在|需要|在|你|我们|沟通|互相|上次|去年|每次|前段时间|当年|那天|负责|看[我了这]|"
    r"结婚|下单|有事|提到|看到|经常|前天|视频|找[我你他她了]|发[了给消微来]|提车|开车|送车|取车|还车|预约|准备|希望|打来|确认"
)
_MENTION = re.compile(rf"(?:{_LINK})[ :=]{{0,3}}(?P<name>{_NAMED}|{_LATIN})(?={_END}|{_VERB})")
_ACCOMPANIED = re.compile(
    rf"(?:跟|陪|带|送给|转交|我和|和|邀请|看到|遇到|问了|找|收到|通知|转发给)"
    rf"(?P<name>{NAME_PATTERN}?|{_ALIAS})(?={_VERB}|过去|交流|谈|商量|为我|配合)"
)
_SUBJECT = re.compile(
    rf"(?:^|[ \t:;。!?,\n、])(?P<name>{NAME_PATTERN}?|{_ALIAS})"
    r"(?=你[把有在先看那要帮叫记好]|你的|负责|会提前|说|问[我他她您你]|来电|帮忙|表示|反馈|打来|转达|给我|告诉|通知我|发来|发了|昨天来|开车|要我|提醒|微信号|搬家|搬了|来接|这周|要去)"
)


def possible(name):
    return name.lower() not in _WORDS and not _MODIFIER.fullmatch(name) and plausible_name(name)


def filter_context(view, hints):
    """Exclude two modifiers of titles from *weak* legacy name cues only."""
    if "高中同学" not in view and "高级工程师" not in view:
        return hints
    return [
        h
        for h in hints
        if not (h[3] == "context.owner_name" and view.startswith(("高中同学", "高级工程师"), h[0]))
    ]


def matches(view):
    for pattern in (_TITLED, _SPEAKER, _MENTION, _ACCOMPANIED, _SUBJECT):
        if pattern is _TITLED and not _HAS_TITLE.search(view):
            continue
        if pattern is _SPEAKER and ":" not in view:
            continue
        for match in pattern.finditer(view):
            if possible(match["name"]):
                yield *match.span("name"), "owner_name", "dialogue.speaker"
