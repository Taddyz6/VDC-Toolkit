"""Extra cues for the dialogue profile. Only original, local character offsets.

A script change, a plausible surname or a village name alone is insufficient.
Match a short grammatical link to a separate contact, role or destination.
"""

import re
from bisect import bisect_left

from . import speakers, utterance

# Only the *matching* view of these cues is normalized. Every replacement
# is 1:1, and all output and audit offsets still use the untouched source.
_VARIANTS = str.maketrans(
    "陳張劉黃趙吳孫楊鄭鄧謝馮蘇許馬葉簡盧羅蕭鍾賴顏莊邊鄺藍譚賈龍呂賀"
    "喬請車駛電話機聯絡郵遞發轉來達顧負責問簽師經維員戶說給寫這個與領"
    "內後無號樓棟區鎮縣鄉單層處鄰園門點東廣場項氣遲統計購約務廠幫見為"
    "時稱雲確認應還準備過續險業關塊訂棗蔣劍藝錢萬陸韓龔華溫優寧聞魯齊"
    "湯積學報險證編親長"
    "繫紀錄記會議開隊輛預參剛讓載貨檢協詢辦於訊訪間別銷費驗賬銀當輪駕連緊啟碼組誌們對帶隨實調麗畢龐聶嚴鈕閻駱顯變臺傳動態檔護結狀週總團趕條聽鐘係闆",
    "陈张刘黄赵吴孙杨郑邓谢冯苏许马叶简卢罗萧钟赖颜庄边邝蓝谭贾龙吕贺"
    "乔请车驶电话机联络邮递发转来达顾负责问签师经维员户说给写这个与领"
    "内后无号楼栋区镇县乡单层处邻园门点东广场项气迟统计购约务厂帮见为"
    "时称云确认应还准备过续险业关块订枣蒋剑艺钱万陆韩龚华温优宁闻鲁齐"
    "汤积学报险证编亲长"
    "系纪录记会议开队辆预参刚让载货检协询办于讯访间别销费验账银当轮驾连紧启码组志们对带随实调丽毕庞聂严钮阎骆显变台传动态档护结状周总团赶条听钟系板",
)
_SERVICE_VARIANTS = _VARIANTS | str.maketrans(
    "奧歐愛診課繳兩帳審討論裡進導煩從擔禮測設題現資誤類擬沒燈讀樂壓遷產級強貼",
    "奥欧爱诊课缴两账审讨论里进导烦从担礼测设题现资误类拟没灯读乐压迁产级强贴",
)
_HAS_VARIANT = re.compile("[" + "".join(chr(cp) for cp in _VARIANTS) + "]")
_HAS_SERVICE_VARIANT = re.compile("[" + "".join(chr(cp) for cp in _SERVICE_VARIANTS) + "]")

_ASCII = re.ASCII | re.IGNORECASE
_HAN = r"[\u3400-\u9fff]"
_BOUNDARY = r"(?<![A-Za-z0-9_\u3400-\u9fff])"
_SPACE = r"[ \t]{0,4}"
_SEPARATOR = r"[ \t,:=，、\-]{0,5}"
_REQUEST = re.compile(
    rf"(?:(?<![a-z0-9_])(?:contact|reach|call|notify|text|ping|e-?mail|cc|bcc)(?![a-z0-9_])"
    rf"|抄送|转发给|发给|请通知|请联系|请致电|寄给|收件人|收货人|联系人|回访人)"
    rf"{_SPACE}(?:一下|给|至|to\b)?{_SEPARATOR}(?P<name>{speakers.CONTACT_NAME})"
    rf"(?=$|[^\u3400-\u9fff]|的|手机|电话|邮箱|邮件|联系|电子邮箱)",
    _ASCII,
)
_CONTACT = (
    r"(?:contact(?:[ \t_-]{0,3}(?:info(?:rmation)?|details?))?|phone|mobile|tel(?:ephone)?|"
    r"e-?mail|cell|联系方式|电话|手机|邮箱|邮件地址|电子邮箱|联系号码|联系电话)"
    r"(?:[ \t]{0,2}(?:no\.?|number|号码?|是|为))?"
)
_BRIDGE = re.compile(rf"{_SEPARATOR}(?:的?{_SPACE}(?:at|via|{_CONTACT})){_SEPARATOR}", _ASCII)
_POSSESSIVE = re.compile(
    rf"(?:{_BOUNDARY}|这是|请确认|请核对|报修人|咨询人)(?P<name>{speakers.CONTACT_NAME}){_SPACE}的{_SPACE}{_CONTACT}{_SEPARATOR}",
    _ASCII,
)
_OWNED_BY = re.compile(
    rf"{_SEPARATOR}(?:(?:是|就是){_SPACE}(?P<owner>{speakers.CONTACT_NAME})的"
    rf"|(?:属于|归属人是|机主是){_SPACE}(?P<holder>{speakers.CONTACT_NAME}))"
    r"(?=$|[ \t,\r\n。!?;、~…]|手机|电话|邮箱|号码|联系方式)"
)
# Explicit delivery/location wording + a numbered destination. Don't consume
# a stop number, lane, version or a later field. Keep all unit suffixes.
_NUMBER = r"[0-9一二三四五六七八九十百千零〇两]{1,6}"
_HAS_BUILDING = re.compile(r"[号楼栋幢室层座]|单元")
_COMMUNITY = r"(?:村|屯|庄|小区|社区|花园|新村|苑)"
_HAS_COMMUNITY = re.compile(_COMMUNITY)
_HAS_STREET = re.compile(r"[路街道巷弄]")
_UNIT = r"(?:[A-Za-z0-9一二三四五六七八九十零〇两\-]{1,8}[ \t]{0,2}(?:号楼|单元|楼|栋|幢|室|层|座))"
_RESIDENT = r"(?:(?:居住|现住|常住|暂住)地址|(?:现住|常住|暂住)地(?!址)|居住于|居住在|现住在?|常住在?|住在|我住|家住|家在|住处|居住地(?!址)|住址)"
_HOUSE = rf"{_NUMBER}[ \t]{{0,2}}号(?:附{_NUMBER}号)?[院楼]?"
_BUILDING = rf"[ \t]{{0,2}}{_UNIT}"
_PLACE = (
    rf"(?P<place>{_HAN}{{1,24}}{_COMMUNITY}"
    rf"(?:(?:{_NUMBER}|[东南西北中])(?:组|队))?(?:[ \t]{{0,2}}{_HOUSE}(?:{_BUILDING}){{0,5}}|(?:{_BUILDING}){{1,5}}))"
    r"(?=$|[ \t,;。!?\r\n、~…]|收件|电话|联系|手机)"
)
_DESTINATION = re.compile(
    rf"(?:地址|交车点|取车点|送车点|取车地点|送车地点|{_RESIDENT}|我在|约在|停在|寄到|寄至|寄往|送到|送至|发往|发到|投递至|上门地点)"
    rf"[ \t:=是为在]{{0,4}}{_PLACE}"
)
_LOCATED = re.compile(
    rf"{_BOUNDARY}(?P<name>{_HAN}{{1,5}}){_SPACE}(?:在|住在|家在){_SPACE}{_PLACE}"
)
# 路三段12号 / 街北段8号. A section plus civic number and a
# district/street are jointly required outside a labelled address.
_STREET = r"(?:大道|大街|街道|路|街|巷|弄)"
_ROAD = rf"{_HAN}{{1,14}}{_STREET}"
_SECTION = rf"(?:[东南西北中上下]|{_NUMBER})段"
_COURT = rf"(?:{_HAN}{{1,10}}(?:小区|花园|家园|公寓|大厦|园|苑|广场))?"
_TOWER = rf"(?:[甲乙丙丁]?{_UNIT}){{0,5}}(?:[东西南北中]户|之{_NUMBER})?"
_PLACE_END = r"(?=$|[ \t,;。!?\r\n、~…]|收件|电话|联系|手机|门口|附近|对面|等你|对吧|这间)"
_LOCATION_LINK = (
    r"(?:(?:地址|住址|地点|定位|住处|位置|居住地(?!址)|户籍地(?!址))(?:是不是|写的是|写|是|为|在|位于)?"
    r"|住在|家住|在|送到|送至|寄到|寄至|发到|位于|前往|到达|到|去往|面交)"
)
_CIVIC = re.compile(
    rf"(?:{_LOCATION_LINK}|{_BOUNDARY}(?!{_HAN}{{0,12}}{_LOCATION_LINK}))"
    rf"(?P<place>{_HAN}{{1,12}}(?:区|县|市|镇){_ROAD}(?:{_SECTION})?(?:{_NUMBER}巷)?(?:{_NUMBER}弄)?{_NUMBER}号(?:院)?"
    rf"{_COURT}{_TOWER}){_PLACE_END}"
)
# A road name without a number is also an ordinary traffic reference.
# Require explicit personal or delivery context for those short phrases.
_SPECIFIC = re.compile(
    rf"(?:{_RESIDENT}|投递至|寄到|寄至|寄往|送到|送至|取车地点|送车地点|收车地点|交车点|"
    rf"上门地点|收货地址|联系地址|家庭地址|房屋地址|住宅位于)"
    rf"[ \t:=]{{0,3}}(?:均为|位于|是|为|在)?{_SPACE}"
    rf"(?P<place>(?!高速公路|道路|电路|线路|{_HAN}{{1,12}}(?:上路|赶路|绕路|修路|回路|短路))"
    rf"(?:{_HAN}{{1,8}}街道[ \t]{{1,3}})?{_ROAD}(?:{_SECTION})?(?:{_SPACE}{_HOUSE}(?:{_BUILDING}){{0,5}}|[A-Za-z]座{_TOWER})?)"
    rf"{_PLACE_END}"
)
_POSTAL_CUE = rf"(?:{_RESIDENT}|地址|寄到|寄至|寄往|送到|送至|收货地(?!址)|取车地点|上门地点)"

# A lettered block can identify a destination without a street number.
# Require both a place cue and a road or building name. Keep room/door
# components with the block, but don't turn a seat or circuit into a place.
_HAS_BLOCK = re.compile(r"[A-Za-z][ \t]{0,2}[座栋幢]")
_LANDMARK = r"(?:街道|大道|大街|路|街|巷|弄|大厦|公寓|花园|广场|小区|园区|苑)"
_NOT_COMPONENT = (
    rf"(?!{_HAN}{{0,16}}(?:电路|回路|线路|道路|公路|通道|检查|检修|排查|路测|测试|座椅|住址|地址))"
)
_LETTERED = r"[A-Za-z][ \t]{0,2}(?:座(?!椅|舱|位|垫|套|架|圈)|栋|幢)"
_BLOCK = re.compile(
    rf"(?:{_POSTAL_CUE}|交车点|交车地点|接车点|取车点|送车点|签收地点|(?:登记|户籍|所在|参保)地(?!址)|住所|"
    r"送往|搬到|我在|停在|约在|到了|抵达|前往|到|去)"
    rf"[ \t:=]{{0,3}}(?:均为|位于|是|为|在)?{_SPACE}"
    rf"(?P<place>{_NOT_COMPONENT}{_HAN}{{1,16}}{_LANDMARK}[ \t]{{0,2}}{_LETTERED}"
    rf"(?:{_BUILDING}){{0,4}}(?:{_HOUSE}(?:{_BUILDING}){{0,3}}|[0-9]{{3,6}}|[0-9]{{1,2}}-[0-9]{{2,5}})?)"
    rf"(?={_PLACE_END}|楼下|楼上|取车|还车|取件|签收|交车|见面|上门|送货|送件|送材料|已登记|已确认|已附)"
)

# Noisy dictation and transcribed forms: a road + tower letter is strong
# evidence, but only in a destination phrase. Limit corrections to the cue,
# keep compound towers together, and require a recognizable right boundary.
_RECORDED_PLACE = (
    rf"(?:{_POSTAL_CUE}|地点|场所|住所|房屋|住宅|公寓|宿舍|交车点|取车点|接车点|送车点|"
    rf"登记地|参保地|所在地|户籍地|送往|搬到|我在|停在|约在|前往|到达|抵达|去去?|"
    rf"址地|点地|屋房|配地送址|[住地]址址|[住地][是为]址|地(?=[是为]{_HAN}{{1,6}}[市县区]))"
)
# A common 0/O transcription error in a six-position postal suffix.
_POSTAL_DIGITS = r"(?![0-9]{0,4}[Oo][0-9]{0,4}[Oo])[0-9Oo]{6}"
_RECORDED_BLOCK = re.compile(
    rf"{_RECORDED_PLACE}(?!址)(?:[ ,]{{0,2}}{_HAN}{{0,6}}(?:写|填|记)(?:了|的是))?"
    rf"[ \t:=]{{0,3}}(?:均为|位于|[是为在]{{1,2}})?{_SPACE}"
    rf"(?P<place>(?:{_LETTERED}号号?楼)?{_NOT_COMPONENT}"
    rf"(?!{_HAN}{{0,16}}(?:地[是为]址|住[是为]址|址地|配地送址))"
    rf"(?:{_HAN}{{1,8}}[省市县区镇]{_HAN}{{0,3}}[ \t]{_NOT_COMPONENT})?"
    rf"{_HAN}{{1,16}}[ \t]?{_LANDMARK}"
    rf"[ \t]{{0,2}}{_LETTERED}座?(?:[ \t]{{0,2}}(?:{_LETTERED}|[0-9]{{1,3}}座))?"
    rf"(?:号楼?|[ \t]?室|座|单元[ \t]{{0,2}}(?i:apt)\.?[ \t]{{0,2}}[0-9]{{1,5}}室?)?"
    rf"(?:(?!所属|所在){_HAN}{{1,6}}[市县区省]){{0,2}}(?:{_POSTAL_DIGITS})?)"
    rf"(?={_PLACE_END}|所属|吗(?:$|[?,。!])|送(?:材料|资料|配件|车|件|传票|货|餐)|单元?(?:$|[。;]))"
)

# An explicit destination plus a physical address. A district alone, a
# route mention or a technical address is not enough for this rule.
_DESTINATION_CUE = re.compile(r"地址|住|家在|寄[到往至]|送[到至]|[取送交接]车地?点|上门地点")
_DETAIL_DESTINATION = re.compile(
    rf"(?:{_RESIDENT}|地址|寄到|寄往|寄至|送到|送至|[取送交接]车地?点|上门地点)"
    rf"[ \t:=]{{0,3}}(?:位于|就在|是|为|在)?{_SPACE}"
    rf"(?P<place>{_NOT_COMPONENT}(?!{_HAN}{{0,20}}(?:系统|设备|内存|虚拟|页面|数据|程序|模块|更新))"
    rf"(?:{_HAN}{{1,22}}(?:乡|镇|区|县){_HAN}{{1,10}}(?:村|屯|庄|小区|社区)"
    rf"|{_HAN}{{2,16}}(?:村|屯)(?:{_NUMBER}组)?"
    rf"|{_HAN}{{1,24}}(?:胡同|街道|大街|路|街|巷|弄|大道)[甲乙丙丁]?{_HOUSE}"
    rf"(?:{_BUILDING}){{0,4}}(?:[东西南北]门)?)){_PLACE_END}"
)


# A delivery confirmation may contain emphasis, a numbered lane with a
# parenthesized estate or a separately dictated apartment. Keep both the
# formatting and the connective outside the matched place. Never strip
# markup globally: doing so would invalidate the stored offsets.
_ESTATE = rf"{_HAN}{{1,10}}(?:小区|社区|公寓|家园|花园|大厦|苑)"
_PREMISES = (
    rf"{_HAN}{{1,22}}(?:[市区县镇]|{_STREET})(?:附近的?)?{_ESTATE}"
    rf"|{_ROAD}{_NUMBER}(?:号院?|弄)(?:\({_ESTATE}\)|{_ESTATE})?"
)
_HOME_END = rf"(?={_PLACE_END}|\*\*|__|[东南西北正]门|旁边|楼下)"
_HOME = re.compile(
    rf"(?:{_POSTAL_CUE}|交车点|取车点|送车点)"
    r"(?:已(?:经)?(?:为您|帮您|为你)?(?:登[记記]|确认|记录)(?:为|好)?)?"
    rf"[ \t:=是为在]{{0,4}}(?:(?:\*\*|__){_SPACE})?"
    rf"(?P<place>{_NOT_COMPONENT}(?!{_HAN}{{0,18}}(?:内存|数据|系统|设备|网络|虚拟|模块))"
    rf"(?:{_PREMISES}|(?P<local>{_ESTATE}))(?P<units>(?:{_BUILDING}){{0,4}})){_HOME_END}"
)
_SUITE = re.compile(
    rf"(?:\*\*|__)?[ \t]{{0,2}},[ \t]{{0,2}}(?:具[体體](?:是|为)|楼号是|房号是)"
    rf"[ \t:]{{0,2}}(?:\*\*|__)?(?P<unit>{_UNIT}(?:{_BUILDING}){{0,3}}){_HOME_END}"
)


def _residential(view):
    for match in _HOME.finditer(view):
        suite = _SUITE.match(view, match.end())
        # Without a district or a road, require a unit to corroborate a
        # community name. “我住在这个小区” supplies no actual location.
        if match["local"] and not match["units"] and not suite:
            continue
        yield *match.span("place"), "address", "dialogue.address"
        if suite:
            yield *suite.span("unit"), "address", "dialogue.address"


# Some forms put the house number first or separate each unit with a comma.
# Extend only a recognized destination, never arbitrary text after a comma.
_NUMBER_FIRST = re.compile(
    rf"{_POSTAL_CUE}[ \t:=是为在]{{0,4}}(?P<place>{_NUMBER}"
    rf"(?:[ \t]{{0,2}}号[ \t,]{{0,3}}|[ \t]{{0,2}},[ \t]{{0,2}})(?:位于)?{_ROAD}(?:{_SECTION})?)"
    rf"{_PLACE_END}"
)
_ADDRESS_GAP = r"(?:[ \t]{0,2},[ \t]{0,2}|[ \t]{1,3})"
_POSTCODE = re.compile(
    rf"{_ADDRESS_GAP}(?:邮编|邮政编码)[ :=为是]{{0,3}}(?P<code>[0-9]{{6}}){_PLACE_END}"
)
_COMPONENT = re.compile(
    rf"{_ADDRESS_GAP}(?:门牌号[ :=]{{0,3}}{_NUMBER}号?|{_UNIT}|{_HOUSE})"
    rf"(?:{_BUILDING}){{0,4}}{_PLACE_END}"
)
_DISTRICT = re.compile(rf",[ \t]{{0,3}}{_HAN}{{1,8}}(?:市|区|县|镇|乡){_PLACE_END}")


def _blocks(view, contacts, extended):
    # The end of the search slice is also an address boundary. A formatted
    # phone (including its initial group of three digits) or email belongs
    # entirely to its own recognizer, even without a separator.
    patterns = (_BLOCK, _RECORDED_BLOCK) if extended else (_BLOCK,)
    start = 0
    for i, j in contacts:
        if start < i:
            for rule in patterns:
                yield from rule.finditer(view, start, i)
        start = max(start, j)
    for rule in patterns:
        yield from rule.finditer(view, start)


def _address(view, match):
    i, end = match.span("place")
    for _ in range(5):
        part = _COMPONENT.match(view, end)
        if not part and match.re is _NUMBER_FIRST:
            part = _DISTRICT.match(view, end)
        if not part:
            break
        end = part.end()
    yield i, end, "address", "dialogue.address"
    # Preserve the delimiter and field label. The adjacent postal code
    # needs its own evidence rather than extending the street address.
    if code := _POSTCODE.match(view, end):
        yield *code.span("code"), "address", "dialogue.postcode"


# A postal code can precede a street in a residence field. Mask it only
# with a numbered destination and an explicit residence/delivery context.
_POSTCODE_FIRST = re.compile(
    rf"(?:{_POSTAL_CUE}|{_BOUNDARY}住)[ \t:=是为在]{{0,4}}"
    rf"(?P<place>(?:[0-9]{{3}}|[0-9]{{5,6}})[ \t]{{1,3}}"
    rf"{_ROAD}(?:{_SECTION})?(?:{_NUMBER}巷)?(?:{_NUMBER}弄)?{_HOUSE}{_TOWER}){_PLACE_END}"
)
_LEADING_CONTACT = re.compile(
    rf"{_BOUNDARY}(?P<name>{speakers.CONTACT_NAME})[ \t]{{0,2}}[,;][ \t]{{0,2}}"
    r"(?:手机号?|电话|联络电话|联系方式|邮箱)"
)
_CONTACT_NAME = re.compile(speakers.CONTACT_NAME)
_DIRECT = re.compile(_SEPARATOR)
_AFTER_PLACE = re.compile(r"[ \t]{1,4}(?:手机|电话|联系电话|邮箱|身份证|证件号)[ \t]{0,3}")
_EMAIL_FIELD = re.compile(r"(?:电子)?邮件地址[ :=为是\t]{1,5}$")
_NEXT_ADDRESS = re.compile(
    r"[ \t]{0,3}\|[ \t]{0,3}(?:户籍|通讯|家庭|联系|收货|居住)?地址[ \t:=是为]{1,4}"
)
_NEXT_PHONE = re.compile(r"[ \t]{0,3}\|[ \t]{0,3}(?:联系电话|手机|电话)[ \t:=是为]{1,4}")


# A field may consume a trailing question or a simple pickup instruction.
# Never return an arbitrary, previously redacted narrative to the output.
_CONFIRM = re.compile(
    rf"(?:{_NUMBER}(?:号|室)|[0-9]{{1,3}}-[0-9]{{1,3}}-[0-9]{{2,5}})"
    r"(?P<suffix>[ \t]{0,3}(?:对吧|对吗|是吧|是吗|没错吧|没错吗)"
    r"|[ \t]{1,3}(?:今[天晚]|明[天早晚]|周[一二三四五六日末])(?:再)?"
    r"(?:去|来|过去|过来|到店|上门)(?:取车|提车|交车|看车|送车|送货|取件|接车))$"
)
_NAMED_TITLE = re.compile(rf"(?P<name>{speakers.CONTACT_NAME})(?:先生|女士|师傅|老师)")


def _refine_fields(view, tagged, extra, signals, extended):
    """Split '地址：…村17号 电话…' only with proof of both complete values.

    The field scanner otherwise absorbs the contact label. No known value,
    unresolved tail or manual addition can be trimmed by this refinement.
    """
    addresses = {}
    for i, j, kind, _ in extra:
        if kind == "address":
            addresses[i] = max(j, addresses.get(i, 0))
    contacts = {(i, j) for i, j, kind, _ in signals if kind in {"phone", "email", "id_card"}}
    phones = {i for i, _, kind, _ in signals if kind == "phone"}
    mail = {i: j for i, j, kind, _ in signals if kind == "email"}
    address_fields = {i for i, _, kind, _ in tagged if kind == "address"}
    for i, j, label, rule in tagged:
        # The base field scanner reads the first 是 as the separator.
        if (
            label == "address"
            and addresses.get(i + 2) == j
            and view[max(0, i - 1) : i + 2] == "是不是"
        ):
            continue
        # 邮件地址 also matches the generic 地址 field. Split only an
        # independently matched email followed by an actual new field.
        if label == "address" and i in mail and _EMAIL_FIELD.search(view, max(0, i - 12), i):
            field = _NEXT_ADDRESS.match(view, mail[i])
            if mail[i] == j or (
                field and mail[i] < j < field.end() and field.end() in address_fields
            ):
                continue
        if label == "address" and i in addresses and addresses[i] < j:
            if extended and view[addresses[i] : j] == "吗":
                continue
            code = _POSTCODE.match(view, addresses[i])
            if code and code.end() == j and addresses.get(code.start("code")) == j:
                continue
            match = _AFTER_PLACE.match(view, addresses[i], j)
            if match and (match.end(), j) in contacts:
                continue
            field = _NEXT_PHONE.match(view, addresses[i])
            if field and j < field.end() and field.end() in phones:
                continue
        if label == "address":
            suffix = _CONFIRM.search(view, i, j)
            if suffix and suffix.start() > i:
                j = suffix.start("suffix")
                rule = "dialogue.address"
        elif label == "owner_name":
            match = _NAMED_TITLE.fullmatch(view, i, j)
            if match and speakers.possible(match["name"]):
                j = match.end("name")
                rule = "dialogue.owner_name"
        yield i, j, label, rule


_RESIDENCE_SUFFIX = re.compile(r"(?<=居住地)址[ :=为是]{0,4}")


def _residence_hints(view, hints, fields, extra):
    # The older 居住地 cue can swallow the end of 居住地址为. Prefer
    # the complete label only with independent proof of the same endpoint.
    verified = {(a, b) for a, b, k, _ in fields + extra if k == "address"}
    for span in hints:
        a, b, _, method = span
        if method == "context.address":
            label = _RESIDENCE_SUFFIX.match(view, a)
            if label and (label.end(), b) in verified:
                continue
        yield span


def additions(view, signals, tagged, hints, *, extended=False, known=None):
    """Refine only contextual suggestions after the previous policy has passed."""
    if extended:
        if _HAS_SERVICE_VARIANT.search(view):
            view = view.translate(_SERVICE_VARIANTS)
    elif _HAS_VARIANT.search(view):
        view = view.translate(_VARIANTS)
    extra = list(matches(view, signals, extended=extended, known=known))
    fields = list(_refine_fields(view, tagged, extra, signals, extended)) if tagged else tagged
    filtered = speakers.filter_context(view, hints) if hints else hints
    if filtered and "居住地址" in view:
        filtered = list(_residence_hints(view, filtered, fields, extra))
    if extra or fields != tagged or filtered != hints:
        return filtered + fields + extra
    return None


def _person(m, key="name"):
    name = m[key]
    if speakers.possible(name):
        yield *m.span(key), "owner_name", "dialogue.owner_name"


def matches(view, signals, *, extended=False, known=None):
    """Yield extra candidates only. The caller separately verifies prior holds."""
    contacts = (
        sorted({(i, j) for i, j, kind, _ in signals if kind in {"phone", "email"}})
        if signals
        else []
    )

    def followed_by_contact(end, *, direct=False):
        pos = bisect_left(contacts, (end,))
        if pos == len(contacts):
            return False
        start = contacts[pos][0]
        if start - end > 40:
            return False
        gap = view[end:start]
        return _BRIDGE.fullmatch(gap) or (direct and _DIRECT.fullmatch(gap))

    community = _HAS_COMMUNITY.search(view)
    if community and _HAS_BUILDING.search(view):
        for m in _DESTINATION.finditer(view):
            yield from _address(view, m)
        if contacts:
            for m in _LOCATED.finditer(view):
                if followed_by_contact(m.end(), direct=True):
                    yield from _address(view, m)
                    if _CONTACT_NAME.fullmatch(m["name"]):
                        yield from _person(m)

    if ("座" in view or "栋" in view or "幢" in view) and _HAS_BLOCK.search(view):
        for m in _blocks(view, contacts, extended):
            # The original block rule treats the second syllable of a
            # repeated motion verb as street text. Only narrow it if the
            # newer rule finds the same end and a complete second reading.
            if extended and m.re is _BLOCK and view.startswith("去去", m.start()):
                spoken = _RECORDED_BLOCK.match(view, m.start(), m.endpos)
                if spoken and spoken.span("place") == (m.start("place") + 1, m.end("place")):
                    continue
            yield from _address(view, m)
    if extended:
        residential = community or "弄" in view or "公寓" in view or "大厦" in view
        if (residential or "号" in view) and _DESTINATION_CUE.search(view):
            for m in _DETAIL_DESTINATION.finditer(view):
                yield from _address(view, m)
            if residential or "**" in view or "__" in view or "登记" in view:
                yield from _residential(view)
    if _HAS_STREET.search(view):
        for pattern in (_CIVIC, _SPECIFIC, _NUMBER_FIRST, _POSTCODE_FIRST):
            if (pattern is _CIVIC or pattern is _POSTCODE_FIRST) and "号" not in view:
                continue
            for m in pattern.finditer(view):
                yield from _address(view, m)
    wake = utterance.command_addressee(view) if extended else None
    if wake is not None:
        # The surface spelling can differ between the contact column
        # and a traditional/simplified note. A known person takes priority.
        if known and any(
            kind == "owner_name" and raw.strip().translate(_SERVICE_VARIANTS) == view[slice(*wake)]
            for raw, kind in known.items()
        ):
            yield *wake, "owner_name", "known"
    else:
        yield from speakers.matches(view, extended=extended)
        if extended:
            yield from utterance.references(view)
    if not contacts:
        return
    if "," in view or ";" in view:
        for m in _LEADING_CONTACT.finditer(view):
            pos = bisect_left(contacts, (m.end(),))
            if pos < len(contacts):
                gap = view[m.end() : contacts[pos][0]]
                if len(gap) <= 16 and not re.search(r"[。!?;\n]", gap):
                    yield from _person(m)
    for m in _REQUEST.finditer(view):
        if followed_by_contact(m.end(), direct=True):
            yield from _person(m)
    if "的" in view:
        for m in _POSSESSIVE.finditer(view):
            if followed_by_contact(m.end(), direct=True):
                yield from _person(m)
    for _, end in contacts:
        match = _OWNED_BY.match(view, end)
        if match:
            yield from _person(match, "owner" if match["owner"] else "holder")
