"""Bounded Chinese service-note cues shared by the Chinese context profiles."""

import re

from .patterns import CURRENT_DIALOGUE

# A surname is only a plausibility check, not a standalone name recognizer.
_SURNAME = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻"
    "柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费薛雷贺倪汤滕殷"
    "罗毕郝邬安常乐于傅皮卞齐康伍余元顾孟黄穆萧尹姚邵汪祁毛米贝明臧计伏成戴"
    "宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱"
    "高夏蔡田胡霍凌柯卢莫房缪丁邓单杭洪包诸崔吉龚程邢裴陆翁段焦侯刘龙"
    "万石白廖谭易肖赖温文樊辛覃向乔武付查欧叶黎曾闫翟詹隋"
    "聂甄阎卓冉邝宁关兰耿靳仇简谈游商解"
)
_NAME = rf"(?:[{_SURNAME}]|欧阳|诸葛|上官|司马|东方|夏侯)[\u3400-\u9fff]{{1,2}}"
_BOUNDARY = r"(?:^|[,;:。!?\n、 \t])"
# Use a single leading space as the start boundary for name scans. A
# flat set of literal prefixes lets the regex engine skip unrelated text.
# Return source coordinates immediately and never expose the padded string.
NAME_BOUNDARIES = "|".join(re.escape(c) for c in ",;:。!?\n、 \t")
_PERSON_ROLES = "|".join(
    role + r"[ :=]{0,3}"
    for role in [
        "客户",
        "车主",
        "用户",
        "联系人",
        "收件人",
        "寄件人",
        "登记人",
        "报修人",
        "送修人",
        "驾驶员",
        "驾驶人",
        "司机",
        "请联系",
        "经办人",
        "患者",
        "核实",
        "交接给",
        "移交给",
        "转交给",
    ]
)


def original_span(match, group):
    start, end = match.span(group)
    return start - 1, end - 1


_PERSON = re.compile(
    rf"(?:{NAME_BOUNDARIES}|{_PERSON_ROLES}|\)和)"
    rf"(?P<value>{_NAME})(?<!的)(?=[ \t]{{0,3}}(?:[,;。(\n]|$|的?(?:身份证|证件号|手机号|联系电话|联系方式|住址|户籍地址|车牌|名下车辆)|住在|完成实名|身份[,;]|同学的|将[^,。;]{{1,6}}交接给))"
)
_NO_NAME = re.compile(
    r"先生|女士|同学|师傅|老师|经理|工单|登记|未填|联系|车主|电话|客户|系统|车辆|测试|工厂|公司|服务|故障|重启|车机|配件|版本|用户|提供|反馈|问题|维修|表示|高温|低温|冷车|蓝牙|方向盘|白屏|路测|回访|定位|配对|车灯|导航|充电|制动|电池|断开|空调|升级|加速|正常|异常|已知|待定"
)
# A bare family name at a word boundary is never sufficient. Clear
# introductions and forms of address work without a second identifier.
# Conversational fragments need an independent, nearby contact/vehicle match.
_TITLE = r"(?:先生|女士|师傅|老师|经理|工程师|技师|同学)"
_CONTACT_CUE = r"(?:手机|电话|号码?|邮箱|邮件|车牌|身份证|证件|住址|姓名|微信|联系方式|联系号码)"
_ACTION_WORDS = r"联系人|请联系|联系(?!方式)|找|回访|致电|打给|寄给|发给|转交给|交给|给|询问|问了|问一下|确认一下|核实一下|帮|通知|转告|接听人|回访人|收件人|收货人|来电人|驾驶员|车主|司机|叫|名字|姓名|技师|顾问|微信加|加微信"
_ACTION = rf"(?:{_ACTION_WORDS})"
_HAS_TITLE = re.compile(_TITLE)
_HUMAN = re.compile(
    rf"(?:{NAME_BOUNDARIES}|尊敬的|您好|请问|{_ACTION_WORDS})[ :=]{{0,2}}(?P<value>{_NAME})(?={_TITLE})"
)
_INTRO = re.compile(
    rf"(?:我叫|本人姓名|我的名字(?:是|叫)|我的姓名是|姓名(?:是|为)|名字叫)[ :=]{{0,3}}"
    rf"(?P<value>{_NAME})(?=[,;:。!?\n、 \t]|$)"
)
_SPOKEN = re.compile(
    rf"(?:{NAME_BOUNDARIES}|0|1|2|3|4|5|6|7|8|9|{_ACTION_WORDS}|我是|他是|她是|这是|那位|那个|就是|是)[ :=]{{0,3}}"
    rf"(?P<value>{_NAME}?)(?=[^\u3400-\u9fff]|$|的?(?:{_CONTACT_CUE}|[0-9]|$)|打电话|发邮件|打这个|说[他她]|查一下)"
)
_EXCLUDE = re.compile(
    r"(?:吉利|江淮|金杯|马自达|宝马|大众|长安|长城|荣威|小鹏|理想|红旗|五菱|王朝|蓝屏|黑屏|白色|蓝色|高压|高频|高德|高架|高配|"
    r"周[一二三四五六日末]|王者|关机|关闭|陆续|张贴|明天|明早|升级后|地址|收到|过来|绑定|填错|用户|名字|另外|麻烦|给我|一下|"
    r"先生|女士|加我|再发|及时|来电|已修复|尚未|经销商|订单|门店|客服|技师|试驾|总成|处理|电话|车牌|尾号|还有|转给|已知|"
    r"维修站|可以|支付|支持|系统|回电|联系|谢谢|方式|加油|花费|金属|单号|问题|配件|成品|常见|已知|登记|维修|温度|[^的]+的)"
)


FAMILY_NAMES = _SURNAME
NAME_PATTERN = _NAME


def plausible_name(value):
    return not (_NO_NAME.search(value) or _EXCLUDE.fullmatch(value))


def _spoken(view, padded, found):
    for pattern in (_HUMAN, _INTRO) if _HAS_TITLE.search(view) else (_INTRO,):
        if pattern is _INTRO and "叫" not in view and "名" not in view:
            continue
        for m in pattern.finditer(padded):
            if plausible_name(m["value"]):
                yield *original_span(m, "value"), "owner_name", "context.owner_name"
    if not found:
        return
    for m in _SPOKEN.finditer(padded):
        if not plausible_name(m["value"]):
            continue
        a, b = original_span(m, "value")
        left, right = view[max(0, a - 10) : a], view[b : b + 13]
        cue = re.search(_ACTION + r"[ :=]{0,3}$", left) or re.match(
            r"[ ,:]{0,3}(?:的?" + _CONTACT_CUE + r"|发邮件|打电话|打这个|说[他她]|查一下)", right
        )
        for start, end in found:
            if b <= start <= b + 32:
                gap = view[b:start]
            elif a - 28 <= end <= a:
                gap = view[end:a]
            else:
                continue
            if re.search(r"[。!?\n]", gap):
                continue
            if cue or re.fullmatch(r"[ ,:-]{0,3}(?:的|的号码?|是|就是)?[ ,:-]{0,3}", gap):
                yield a, b, "owner_name", "context.owner_name"
                break


_LOCATION = re.compile(
    rf"(?:{_BOUNDARY}(?![^,。;]{{0,10}}(?:居住地|住址|住在|住处|地址|交车点|送车点))|(?:居住地|住址|住在|住处|地址|交车点|送车点)[ :=为是]{{0,3}})"
    r"(?P<value>[\u3400-\u9fff]{2,12}(?:省|市|自治区)[\u3400-\u9fff]{1,16}(?:区|县|市|镇)"
    r"[\u3400-\u9fff0-9]{1,16}(?:路|街|大道|巷|弄)[0-9一二三四五六七八九十]{1,6}号"
    r"(?:[A-Za-z0-9一二三四五六七八九十-]{1,8}(?:楼|栋|幢|单元|室|层)){0,4})"
    r"(?=[ \t]{0,3}(?:$|[,。;!?、\r\n]))"
)
_CUE = re.compile(
    r"(?:手机|电话|身份证|邮箱|车牌|姓名|证件号|联系人|联系方式|号牌|住址|户籍地址|地址|名下车辆)"
)
_ROLE = re.compile(
    r"(?:客户|车主|用户|联系人|收件人|寄件人|登记人|报修人|送修人|驾驶员|驾驶人|司机|请联系|经办人|患者|核实|交接给|移交给|转交给)[ :=]{0,3}$"
)


_UNRESOLVED = re.compile(
    r"(?:登记人|收件人|寄件人|收货人|回访人|报修人|来电人|驾驶员|送修人|客户姓名|经办人|我叫|本人姓名|我的名字(?:是|叫)|姓名(?:是|为)|名字叫)[ :=]{0,3}"
    r"(?P<value>[\u3400-\u9fff·]{2,6})(?=[ \t]{0,3}(?:[,;。(\n]|$))"
)


def needs_review(view):
    """After substitution, stop rather than release a possible unhandled name."""
    if "人" not in view and "名" not in view and "叫" not in view and "驾驶员" not in view:
        return False
    return any(not _NO_NAME.search(m["value"]) for m in _UNRESOLVED.finditer(view))


def matches(view, anchors):
    """Require another independently recognized entity near a candidate name."""
    possible_location = "号" in view and ("市" in view or "省" in view or "自治区" in view)
    locations = [m.span("value") for m in _LOCATION.finditer(view)] if possible_location else []
    for start, end in locations:
        yield start, end, "address", "context.address"
    found = [(i, j) for i, j, k, _ in anchors if k in {"plate", "phone", "id_card", "email", "vin"}]
    found.extend(locations)
    padded = " " + view
    yield from _spoken(view, padded, found)
    if not found:
        return
    for match in _PERSON.finditer(padded):
        start, end = original_span(match, "value")
        if not plausible_name(match["value"]):
            continue
        left = view[max(0, start - 10) : start]
        right = view[end : end + 14]
        if not (
            _ROLE.search(left)
            or _CUE.search(right)
            or right.startswith(("(", "住在"))
            or re.match(r"将[^,。;]{1,6}交接给", right)
        ):
            continue
        if any(end <= i <= end + 32 and not re.search(r"[。!?\n]", view[end:i]) for i, _ in found):
            yield start, end, "owner_name", "context.owner_name"


# A labelled out-of-scope number is a review signal. No inference of
# document validity, issuer, balance or identity is supported here.
_NUMERIC = r"[ :=为是#]{0,5}(?:[A-Z0-9][ \t-]?){5,34}[A-Z0-9]"
_DOCUMENT = re.compile(
    r"(?:护照|港澳通行证|驾驶证|居住证|通行证|passport|driver[ '’s]*licen[sc]e)"
    r"(?:号码?|编号|[ \t]+(?:no\.?|number))?" + _NUMERIC,
    re.IGNORECASE | re.ASCII,
)
_PAYMENT = re.compile(
    r"(?:银行卡|信用卡|储蓄卡|借记卡|开户账号|银行账户|银行账号|credit[ _-]*card|bank[ _-]*account)"
    r"(?:号码?|编号|[ \t]+(?:no\.?|number))?" + _NUMERIC,
    re.IGNORECASE | re.ASCII,
)


_ACCOUNT_CHAR = re.compile("[0-9a-zA-Z]")
# Every legacy document/payment label contains one of these substrings.
_SCOPE_CUE = re.compile(r"[证照卡账]|[Pp][Aa][Ss]|[Dd][Rr][Ii]|[Cc][Rr][Ee]|[Bb][Aa][Nn]")


# Only the new dialogue profile can extend an unsupported-document hold.
# These are review signals, not assertions that a number is authentic.
_SENT_DOCUMENT = re.compile(
    r"[护護]照(?:[号號][码碼]?)?[ ,:]{0,3}(?:我)?(?:已[经經]?|[刚剛]才?)?"
    r"(?:[发發]送?|[传傳])(?:[给給])?[你您](?:了)?[ ,:]{0,3}[A-Za-z]{1,2}[0-9]{7,8}(?![0-9])"
)
_ACCOUNT_NUMBER = r"(?<![0-9])(?:[0-9]{15,19}|(?:[0-9]{4}[ -]){3}[0-9]{3,7})(?![0-9])"
_REMITTANCE = re.compile(
    r"(?:[转轉](?:[账帳帐]|到|[给給])|[汇匯](?:款|到|[给給])|打[钱錢])"
    r"[\u3400-\u9fff ]{0,10}(?<!存储|存儲|内存|記憶|门禁|門禁|流量)卡(?:[号號][码碼]?)?[ :=]{0,3}"
    + _ACCOUNT_NUMBER
)
_ACCOUNT_HOLDER = re.compile(
    _ACCOUNT_NUMBER
    + r"[ ,:]{0,3}(?:[户戶]名|[\u3400-\u9fff]{1,5}的(?:[银銀]行|信用|[储儲]蓄|借[记記])卡)"
)
# Some forwarded summaries replace field names with separators. Require
# all three adjacent formats so a long order or serial number alone is safe.
_IDENTITY_ROW = re.compile(
    r"(?<![0-9])1[3-9][0-9][ -]?[0-9]{4}[ -]?[0-9]{4}"
    r"[ /,;|\t]{1,3}[0-9]{6}(?:19|20)[0-9]{9}[0-9Xx]"
    r"[ /,;|\t]{1,3}" + _ACCOUNT_NUMBER
)

_SERIAL_PREFIX = re.compile(
    r"(?:工[单單]|[设設][备備]|车架|車架|VIN|内存卡|存[储儲]卡|[门門]禁卡)(?:[编編]?[号號][码碼]?)?[ :=-]{0,3}$",
    re.IGNORECASE | re.ASCII,
)


def _payment_cues(view):
    if len(view) >= 46 and "1" in view and _IDENTITY_ROW.search(view):
        return True
    if "卡" in view:
        if _REMITTANCE.search(view):
            return True
    elif "户名" not in view and "戶名" not in view:
        return False
    for m in _ACCOUNT_HOLDER.finditer(view):
        if not _SERIAL_PREFIX.search(view, max(0, m.start() - 14), m.start()):
            return True
    return False


def outside_scope(view, *, profile=None):
    if not _ACCOUNT_CHAR.search(view):
        return set()
    hits = set()
    if _SCOPE_CUE.search(view):
        if _DOCUMENT.search(view):
            hits.add("other_document")
        if _PAYMENT.search(view):
            hits.add("payment_account")
    if profile == CURRENT_DIALOGUE:
        if "照" in view and _SENT_DOCUMENT.search(view):
            hits.add("other_document")
        if len(view) >= 15 and _payment_cues(view):
            hits.add("payment_account")
    return hits
