"""Bounded personal references without a phone number or email.

Match the role or speech act and the following boundary together. A title,
a label ending in a colon, or a name-shaped string alone is not evidence.
"""

import re

from .context import FAMILY_NAMES, NAME_BOUNDARIES, NAME_PATTERN, original_span, plausible_name

_HAN = r"[\u3400-\u9fff]"
# Less common surnames are enabled for explicit speaker and role cues only.
_RARE = "佟郁卜谷冀尚骆屠钮仲左申庄艾丛苑蔺晏庾甯巩栗瞿辜狄闻邰岑暴薄饶郜厉姬贲党蒲茹韶芦禹蒙谌涂迟岳匡连郦裘"
_FAMILY = f"[{FAMILY_NAMES}{_RARE}]"
# Supplementary single surnames apply only with a close contact, explicit
# title or role. Don't expand weak sentence-initial cues with ambiguous words.
_MORE = "曲鞠麦佘敖尉区桂池封宫寇古管虞哈权鄢楚殳农咸幸牟索鄂战巫晁谬井燕晋全融阙蒯贡郏储景栾隽廉都终练沙满戎柴羊富展甘冼胥牛符惠国宗蔚"
STRONG_SURNAME = f"[{FAMILY_NAMES}{_RARE}{_MORE}]"
CONTACT_NAME = (
    rf"(?!(?:申请人|联系人|车主|顾问|家属|项目|司机|房东|同事|朋友|乘客|客户))"
    rf"(?:(?:司马|东方|诸葛|上官|夏侯|欧阳|司徒|慕容|尉迟|南宫){_HAN}{{1,3}}?|{STRONG_SURNAME}{_HAN}{{1,4}}?)"
)
_ALIAS = rf"(?:[阿小老]{_HAN}|(?P<repeat>{_HAN})(?P=repeat))"
_NAMED = rf"(?:{NAME_PATTERN}?|[{_RARE}]{_HAN}{{1,2}}?|{_ALIAS})"
_SPACED = (
    rf"(?:{_HAN}{{1,2}}[ \t]{{1,2}}{STRONG_SURNAME}|{STRONG_SURNAME}[ \t]{{1,2}}{_HAN}{{1,2}})"
)
_LATIN = r"(?:[A-Z]?[a-z]{3,10})(?![a-zA-Z0-9_.@\-])"
# These can look like plausible names even in a speaker position. Keep the
# distinctions local to weak conversational cues, never to explicit fields.
_TERMS = """
    日报 周报 月报 季报 年报 简报 报表 关系 老板 店主
    早班 晚班 夜班 白班 主持 付款人 收款人 记录人 安排 方位 水温 高速公路 雷达 特斯拉 迈凯伦 凯迪拉克 别克 奥迪 奥拓 斯柯达 后台 路程 车速 里程 胎压 机油 液温 冷媒 油温
    林肯 金龙 福特 江铃 长安 长城 金杯 阿里 阿里云 阿维塔 车友 车队 门店 工位 车间 地点
    马达 方向 方向灯 马力 车型 空挡 冷却 车载 路况 路口 路面 高速 高速路 高峰 高档 高端 高亮
    高温 高低压 电机 机油 车子 车主 司机 乘客 公司 服务站 平台 程序 接口 技术 班组 客服 售后
    助理 队长 主管 厂家 卡车 方案 安全 高效 当前 价值 时间 负责 地址 交车 反映 小程序 小伙伴 小米 小牛 小康 车况
    同事 同学 朋友 大家 本人 自己 我们 你们 弟弟 妹妹 哥哥 姐姐 叔叔 爸爸 妈妈 好好 先生
    高级 高中 明年 刚刚 看看 等等 明明 包裹 康复 方便 名字 周转 常规 偶尔 突然 通知 正常
    经常 周边 长途 白色 蓝色 城市 今天 每天 上海 北京 广州 常州 沈阳 宋代 宋朝
    customer agent driver passenger technician operator receiver sender recipient from dealer advisor
    department date employees employee cc bcc attn message subject target system source engine progress
    admin info note email phone mobile order service time error code version vin app wifi usb
    can cpu log debug status test user owner help support contact date ticket link team name url
    高音 安全带 安全锤 高尔夫 张紧轮 张紧器 陈旧 顾客 关门 关窗 安装 成功 成员 单元 项目 房东 爷爷 奶奶 阿姨 外婆 外公 姥姥 姥爷 媳妇 父母 老人 家人
    马力表 怠速 马自达 小客车 空调风 许可 传感器 小灯 常亮 明日 明晚 明早 高速上 高速挡
    关锁 高速档 安防 安全阀 时间表 变速箱 故障灯 高速跑 解锁 朝向 暂停 操作 客户端 高德地图 张紧轮组 供电系统 安全系统 方向盘

    """
_WORDS = frozenset(_TERMS.split())
_MODIFIER = re.compile(
    r"(?:明天|高压|方便|张贴|周[一二三四五六日末]).?|小[区组车型心时朋友孩哥姐店程路马雨灯计结号费票窗幅]|老[板师客户]"
)
_NOT_NAME = re.compile(
    r"^(?:待|暂|未|已|无|不明|不详|仅限|同上|未知|无须|不需要|谢谢|感谢)|"
    r"先生|女士|师傅|经理|工程师|老师|同学|主管|高级|技师|顾问|专员|客服|"
    r"公司|门店|中心|集团|服务|经销商|部门|车队|银行|工作室|联系人|地址|"
    r"安全|气囊|金属|异响|高架|高压|高温|车辆|电池|机械|控制|安装|时间|高速路|小程序|"
    r"房东|房屋|老友|司机|申请|用户|麻烦|迟到|小区|同事|统计|项目|管理员|顾客|车主|管理|权限|麦克风|曲轴|张紧|"
    r"还没|已经|暂时|开始|确认|交接|收到|提供|要求|通知|需要|提醒|联系|一个"
)
_TITLE = r"(?:先生|女士|太太|师傅|教授|技师|老师|医生|工程师|律师|经理)"
_HAS_TITLE = re.compile(_TITLE)
_TITLED = re.compile(
    rf"(?:{NAME_BOUNDARIES}|\(|这边是|本人是|协助|申请人|送修人|借款人|车主姓名|同乘人|请问|请找|叫|是|给|请|让|由|在|一下|咨询|与|和|向|的|建议|包括|告知|通知|尊敬的|邀请|致|"
    rf"客户|用户|车主|驾驶员|接车人|顾问|联系人|来电人|患者|负责人|原告|被告|房东|承租方|出租方|租客|拜访了|签收|请转告|这位|谢谢|感谢|多谢)"
    rf"[ :=]{{0,3}}(?P<name>(?!谢谢|感谢|多谢){CONTACT_NAME}|{_ALIAS}|{_FAMILY})(?={_TITLE})"
)
# English dashboard keys like "Battery: 正常" look like names. A Latin
# turn label needs evidence of conversation in the message as well.
_SPEAKER = re.compile(
    rf"(?:^|[ \t;。!?,\n、])(?P<name>{CONTACT_NAME}|{_ALIAS}|[A-Za-z][a-z]{{2,9}})"
    rf"[ \t]{{0,2}}:[ \t]{{0,3}}(?={_HAN})"
)
_SPOKEN_REPLY = re.compile(
    r"(?:[我你您他她咱好啊嗯哦喂欸嗨哈哎]|谢谢|麻烦|请问|不好意思|对了|是的|行了|"
    r"没事|没问题|放心|同意|收到|等等|明白|记得|大家|辛苦|抱歉|师傅|同学|同事|老师|早安|晚安|"
    rf"{_HAN}{{0,3}}(?:这个|那个))"
)
_ROLE = (
    r"客户|车主|用户|顾客|车友|房东|联络人|司机|乘客|驾驶员|送修人|接车人|售后顾问|维修顾问|技师|"
    r"同事|同学|同桌|朋友|同伴|邻居|室友|舍友|同乘人|同车人|同乡|同僚|老友|发小|同组|店长|组长|主管|志愿者|前辈|学姐|学长|"
    r"助理|顾问|经办人|实习生|负责人|接单人|经理|快递员|收货人|收件人|签收人|取件人|患者|对接人|申请人|签字人|登记人|报修人|驾驶人|送件人|"
    r"记录人|主持人|付款人|收款人|收车人|交车人|取货人|代办人|"
    r"家属|爱人|丈夫|妻子|老婆|老公|配偶|搭档|搭子|表哥|表姐|表弟|表妹|侄子|外甥|弟弟|妹妹|我爸|我妈|哥哥|姐姐|叔叔|阿姨|堂[兄弟姐妹]|同学代表"
)
# Keep a literal at the start of every alternative. The regex engine can
# then skip non-role characters before checking names and trailing verbs.
_ROLE_LINKS = "|".join(
    role + r"(?:的名字|名字|写的|叫|姓名)?(?:是|为)?" for role in _ROLE.split("|")
)
_LINK = (
    rf"{_ROLE_LINKS}|"
    r"我叫|我是|他叫|她叫|本人是|名字叫|名字是|姓名为|叫他|叫她|写着|登记为|刻着|人是|收款人显示|好像叫|叫做|"
    r"转交给|交接给|开车的是|驾驶的是|签收的是|代收的是|"
    r"请联系|联系了|联系行政|联系(?!方式)|签字人|请通知|请致电|转告|转给|请找|来电人|来电者|帮忙通知|麻烦联系"
)
_END = r"(?:$|[ \t;:。!?,\n、(]|(?<![A-Za-z])[0-9])"
# Keep the politeness marker with the request, including when a two-
# syllable name plus 请 could also look like a three-syllable name.
_REQUEST_VERB = r"请(?:给我|说(?!明)|告诉|帮忙|回电|确认|通知|联系|转达)"
_VERB = (
    rf"{_REQUEST_VERB}|说|问|帮|非要|已经|来|去|会|要|和|跟|今天|明天|昨天|刚|最近|上周|前几天|"
    r"一起|通知|到店|约|拼|打电话|表示|介绍|打算|给我|发来|电话|手机|联系|的|也|"
    r"反馈|正在|需要|在|你|我们|沟通|互相|上次|去年|每次|前段时间|当年|那天|负责|看[我了这]|"
    r"结婚|下单|有事|提到|看到|经常|前天|视频|找[我你他她了]|发[了给消微来]|提车|开车|送车|取车|还车|预约|准备|希望|打来|确认|告知|处理|推荐|签收|回电|拿车|取件|看完|统计好|回去"
)
_MENTION = re.compile(
    rf"(?:{_LINK})[ :=]{{0,3}}(?P<name>{_NAMED}|{_LATIN})(?={_END}|{_VERB}|了(?={_END}))"
)
_ACCOMPANIED = re.compile(
    rf"(?:跟|陪|带|给|转交|我和|和|邀请|看到|遇到|问了|找|收到|通知|转发给|同部门的|合租的|多亏|由)"
    rf"(?P<name>{NAME_PATTERN}?|{_ALIAS})(?={_VERB}|过去|交流|谈|商量|为我|配合)"
)
_SPEECH = re.compile(
    rf"(?:{NAME_BOUNDARIES}|负责人|客户|同事|技师|朋友|驾驶员|用户|经办人|申请人|接车人|房东|今天|昨天|刚刚|刚才|谢谢|感谢)"
    rf"(?P<name>(?!谢谢|感谢){STRONG_SURNAME}{_HAN}{{1,4}}?)(?={_REQUEST_VERB}|说(?!明)|打电话|打来|帮忙|来电|表示|通知我|发来|转达|告诉)"
)
# In a labelled field a syllable such as 来 or 会 can be the last
# character of a name. Require the next separator, not just a verb cue.
_PERSON_FIELD = re.compile(
    rf"(?:持卡人|户主|报案人|投保人|被保险人|申请人|委托人|收货人|签收人|驾驶人|"
    rf"经办人|接车人|报修人|送修人|(?:^|[ \t:;。!?,\n、|]|客户|本人|我的)名字)"
    rf"(?:[ \t:=]{{1,4}}|是|为)(?P<name>{CONTACT_NAME})(?=$|[ \t:;。!?,\n、|])"
)
# A service role plus a second personal attribute can identify names with
# uncommon surnames. Require two fields, exclude actions and status notes,
# and keep weekday-like names away from appointment sentences.
_WEEKDAY_NAME = re.compile(r"周[一二三四五六日][\u3400-\u9fff]")
_SCHEDULE = frozenset("来去到回见早晚前后上下取送约还改开交办提领报收接走出")
_RECORD = re.compile(
    rf"(?:签收人|签字人|收货人|户主|持卡人|报案人|联系人|联络人|参保人|投保人|申请人|驾驶员|经办人|授权人|"
    rf"负责人|患者|对接人|收件人|寄件人|委托人|受托人|激活人|取车人|接车人|送修人|"
    rf"驾驶人|交车人|收车人|发货人|取货人|咨询人|代办人|代理人|还车人|被保险人|索赔人|承租人|(?:客户|用户)[:=])"
    rf"(?:的?(?:姓名|名字))?[ :=是为]{{0,3}}(?P<name>(?!姓名|名字){_HAN}{{2,5}}|{_SPACED})"
    r"(?=[ \t]{0,3}(?:[,;、][ \t]{0,3}|的)(?:预留|个人|工作|紧急|绑定)?(?:联系)?"
    r"(?:手机|电话|电子邮箱|邮箱|住址|身份证|证件|性别|年龄|出生日期|出生年月|编号|员工号|员工工号|工单号|工号|住院号|授权|车牌|车架号|联系方式|登记地址))"
)
_RECORD_STATUS = re.compile(
    r"变更|更换|培训|反馈|投诉|抱怨|到店|不在|改为|信息|到达|签字|签收|通话|填报|到场|拒绝|同意|另附|需要|另行|复印件|离开|确认|出示"
)
_SALUTATION = re.compile(
    rf"(?:尊敬的|亲爱的|收件人|申请人|开发者|负责人|先生|女士|小姐|联系人)"
    rf"[ :=是为]{{0,3}}(?P<name>{_SPACED})(?={_END}|先生|女士)"
)
# Mixed-language service forms often use either order with a space between
# the two parts. Don't infer a name from a lone surname or two arbitrary words.
_ENGLISH = re.compile(
    rf"(?<![a-z0-9_])(?:customer|owner|driver|passenger|technician|recipient|sender|"
    rf"contact|name|from|to|cc|bcc|attn|employee|agent|call|reach|notify|hello|dear|mr\.?|mrs\.?|ms\.?|dr\.?)"
    rf"[ :=\t]{{1,4}}(?P<name>{_SPACED})(?=$|[ \t,;:。!?、(\r\n.'])",
    re.IGNORECASE | re.ASCII,
)
# Pair a human role with a concrete service action. A mere occurrence
# of 车 or an unqualified reference to a street is not enough.
_HANDOFF = re.compile(
    rf"(?:{NAME_BOUNDARIES}|\(|这是|是|请问|交给|安排|由|客户|朋友|同事|司机|家属|联系人)"
    rf"(?P<name>{_NAMED})"
    rf"(?=住在|居住于|签收|代收|负责接车|代为取车|的车(?:辆|钥匙|牌|架号|子|{_END}))"
)
_INTRODUCED = re.compile(
    rf"(?:叫|名字|刻着名字|写着名字)[ :=]{{0,2}}(?P<name>{_NAMED})"
    rf"(?=[ \t,]{{1,3}}(?:他|她|微信|电话|手机|联系|已经|刚才))"
)
_GREETING = re.compile(rf"(?:亲爱的|尊敬的)[ \t]{{0,2}}(?P<name>{_NAMED})(?=[,!:、。 \t])")
# A request for somebody's contact details need not contain the detail
# itself. Pair a plausible name with a speech act or a personal attribute.
_HAS_INTENT = re.compile(
    r"邮|短信|电话|手机|号码|微信|消息|回复|发送|聊天|联系|联络|生日|预约|会议|开会|见面|会面"
)
# A narrow set of common transliteration syllables, restricted to contact
# requests. Do not extend the general-purpose surname list to arbitrary nouns.
_TRANSLITERATED = r"[约迈彼玛杰詹艾汤托凯史丹莉琳莎芭露娜妮戴鲍蒂罗亚劳本吉][克翰尔丽姆莉夫娜德特森瑞迪妮斯西丝里拉伊]{1,2}?"
_ADDRESSEE = rf"(?:{_NAMED}|{_TRANSLITERATED})"
_MESSAGE = r"(?:(?:电子)?邮件|短信|微信|消息)"
_ACTIVITY = rf"(?:{_MESSAGE}|邮箱|电话|手机|号码|联系方式|联络方式|生日|预约|会议|开会|会面|见面|回复|聊天记录)"
_INTENT = re.compile(
    rf"(?:{NAME_BOUNDARIES}|\(|给|回复|来自于?|发自|发送给|发给|向|与|跟|和|我有|任何|查询|一下|"
    rf"有没有|查找|告诉我|显示|请问|帮我查|关于|收到|找到|打开|阅读|帮忙查|提醒我|安排|把|查看|看看|查查)"
    rf"[ \t]{{0,2}}(?P<name>{_ADDRESSEE})[ \t]{{0,2}}"
    rf"(?=的?(?:(?:最近|最新|新|未读|所有|下次|下一个)的?)?{_ACTIVITY}|"
    rf"发送|发(?:来|给我)?的{_MESSAGE}|有(?:个)?(?:会议|预约)|"
    rf"(?:发|写|转发)(?:一?[个条封]|一下)?{_MESSAGE}|打(?:一个|个)?电话)"
)
_RECIPIENT = re.compile(
    rf"(?:{_MESSAGE}(?:发|发送|转发|转)?给|打电话给|电话打给|抄送给)"
    rf"[ \t]{{0,2}}(?P<name>{_ADDRESSEE})(?={_END}|请|说|告诉|询问|关于|确认|重新|提醒)"
)
_SUBJECT = re.compile(
    rf"(?:{NAME_BOUNDARIES})(?P<name>{_NAMED})"
    rf"(?={_REQUEST_VERB}|你[把有在先看那要帮叫记好]|你(?:今天|明天|现在|方便|能否|今晚|下午|上午)|你的|负责|会提前|说|问[我他她您你]|来电|帮忙|表示|反馈|打来|转达|给我|告诉|通知我|发来|发了|昨天来|开车|要我|提醒|微信号|搬家|搬了|来接|这周|要去)"
)


def record_status(name):
    return _RECORD_STATUS.search(name)


def possible(name):
    name = name.replace(" ", "").replace("\t", "")
    return (
        name.lower() not in _WORDS
        and not _MODIFIER.fullmatch(name)
        and not _NOT_NAME.search(name)
        and plausible_name(name)
    )


_ROLE_PHRASES = ("高中同学", "高级工程师", "安排师傅", "安排技师", "安排工程师")


def filter_context(view, hints):
    """Exclude common role phrases from weak legacy name cues only."""
    if not any(term in view for term in _ROLE_PHRASES):
        return hints
    return [
        h
        for h in hints
        if not (h[3] == "context.owner_name" and view.startswith(_ROLE_PHRASES, h[0]))
    ]


# A label ending in a colon can begin with a common surname (e.g. 付).
# This exclusion is confined to speaker labels, not the value of a field.
_FIELD_ENDINGS = (
    "姓名",
    "名字",
    "名称",
    "编号",
    "号码",
    "状态",
    "说明",
    "结果",
    "金额",
    "日期",
    "型号",
)


def _turns(view):
    # The same speaker may post a short status as well as a spoken reply.
    # Carry evidence only to identical turn labels within this one message.
    turns = list(_SPEAKER.finditer(view))
    confirmed = {
        m["name"] for m in turns if m["name"].isascii() and _SPOKEN_REPLY.match(view, m.end())
    }
    for m in turns:
        if m["name"].endswith(_FIELD_ENDINGS):
            continue
        if (not m["name"].isascii() or m["name"] in confirmed) and possible(m["name"]):
            yield *m.span("name"), "owner_name", "dialogue.speaker"


_FORM_CUE = re.compile(r"人|户主|名字")
_ROLE_CUE = re.compile(r"人|驾驶员|患者|户主|户[:=]")
_HANDOFF_CUE = re.compile(r"[住收车]")
# A Latin field title only qualifies here with two separated Chinese
# name parts. Checking this shape avoids a full role scan on bilingual logs.
_ENGLISH_CUE = re.compile(rf"[A-Za-z][A-Za-z.][ :=\t]{{1,4}}{_HAN}{{1,2}}[ \t]{{1,2}}{_HAN}")
_SPACED_CUE = re.compile(rf"{_HAN}[ \t]{{1,2}}{_HAN}")
_SPEECH_CUE = re.compile(r"说|来电|表示|通知我|发来|转达|告诉|打电话|打来|帮忙")


# A role on the roster must be followed by a bounded, plausible name.
# Keep shift schedules, part lists and workflow labels out of the result.
_ROSTER = re.compile(
    rf"(?:主持(?:人)?|召集人|值班人|交接人|复核人|验收人|早班|晚班|夜班|白班)"
    rf"[ \t:=]{{0,3}}(?P<name>{_NAMED})(?={_END}|上班|值班|接班|换班|到岗)"
)
_ROSTER_CUE = re.compile(r"主持|召集人|值班人|交接人|复核人|验收人|[早晚夜白]班")
_LIST_CUE = re.compile(
    r"(?:参会(?:人员|人)?|随车人员|到场人员|同行人员|出席人员|值班人员|名单|"
    r"联系(?!方式)|联络|请找|交接给|交给|通知|转告|抄送(?:给)?)[ \t:=]{0,4}"
)
_CONJUNCTION = re.compile(r"[ \t]{0,2}(?:、|和|跟|与|及|或者?|以及)[ \t]{0,2}")
_LIST_END = rf"(?:{_END}|都(?:可以|行|要|能|在)|到店|处理|取车|还车|负责|接车|签收|确认|一起|一组|同时|参加)"
_LIST_MEMBER = re.compile(rf"(?P<name>{CONTACT_NAME})(?={_CONJUNCTION.pattern}|{_LIST_END})")
_COLLEAGUE = rf"(?:{NAME_PATTERN}|{STRONG_SURNAME}{_HAN}{{1,2}})"
_HAS_JOIN = re.compile(r"[、和跟与及或]")
_TOGETHER = re.compile(
    rf"(?:^|[ \t:;。!?,\n、])(?P<first>{_COLLEAGUE})[ \t]{{0,2}}(?:跟|和|与)[ \t]{{0,2}}"
    rf"(?P<second>{_COLLEAGUE})(?=一组|一起|一同|同组)"
)


def listed_names(view, pattern, accept):
    for cue in pattern.finditer(view):
        people = []
        pos = cue.end()
        while item := _LIST_MEMBER.match(view, pos):
            if not accept(item["name"]):
                break
            people.append(item.span("name"))
            join = _CONJUNCTION.match(view, item.end())
            if not join:
                break
            pos = join.end()
        if len(people) >= 2:
            for start, end in people:
                yield start, end, "owner_name", "dialogue.speaker"


def _lists(view):
    yield from listed_names(view, _LIST_CUE, possible)
    if "一" in view or "同组" in view:
        for m in _TOGETHER.finditer(view):
            if possible(m["first"]) and possible(m["second"]):
                for name in ("first", "second"):
                    yield *m.span(name), "owner_name", "dialogue.speaker"


def _patterns(view):
    """Avoid full name scans when a required role or verb is absent."""
    if _ROSTER_CUE.search(view):
        yield _ROSTER
    if _HAS_INTENT.search(view):
        yield _INTENT
        if "给" in view:
            yield _RECIPIENT
    if _HAS_TITLE.search(view):
        yield _TITLED
    yield _MENTION
    yield _ACCOMPANIED
    yield _SUBJECT
    if _HANDOFF_CUE.search(view):
        yield _HANDOFF
    if "亲爱的" in view or "尊敬的" in view:
        yield _GREETING
    if "叫" in view or "名字" in view:
        yield _INTRODUCED
    if _FORM_CUE.search(view):
        yield _PERSON_FIELD
    if ("," in view or ";" in view or "、" in view or "的" in view) and _ROLE_CUE.search(view):
        yield _RECORD
    if _SPEECH_CUE.search(view):
        yield _SPEECH
    if (" " in view or "\t" in view) and _SPACED_CUE.search(view):
        yield _SALUTATION
        if _ENGLISH_CUE.search(view):
            yield _ENGLISH


_TECHNICAL_TOPICS = frozenset(
    ("文档", "工单", "版本", "系统", "日志", "车机", "文件", "软件", "设备")
)


def matches(view, *, extended=False):
    if _HAS_JOIN.search(view):
        yield from _lists(view)
    if ":" in view:
        yield from _turns(view)
    padded = " " + view
    for pattern in _patterns(view):
        for match in pattern.finditer(padded):
            name = match["name"]
            # In “技师某某给我说话”, a longer speech candidate must
            # not absorb the request marker or beat the role boundary.
            if (
                extended
                and pattern is _SPEECH
                and len(name) >= 4
                and name.endswith("给我")
                and padded.startswith("说话", match.end("name"))
                and possible(name[:-2])
            ):
                a, b = original_span(match, "name")
                yield a, b - 2, "owner_name", "dialogue.speaker"
                continue
            if extended and pattern in (_SPEECH, _SUBJECT) and name == "方便的话":
                continue
            if extended and pattern is _INTENT and name in _TECHNICAL_TOPICS:
                continue
            if pattern is _RECORD and record_status(name):
                continue
            if possible(name) or (
                pattern is _RECORD and _WEEKDAY_NAME.fullmatch(name) and name[-1] not in _SCHEDULE
            ):
                yield *original_span(match, "name"), "owner_name", "dialogue.speaker"
