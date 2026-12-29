"""Additional evidence for Chinese speech and service messages, local to one note."""

import re

from . import short_names, speakers

# Recurrent Chinese renderings of English wake words in independently aligned
# MASSIVE 1.1 domains (not audio or IoT). See docs/service.md for provenance.
# This is not a name exemption. A whole, bounded device operation is required.
_WAKE_WORDS = ("奥利", "小度", "欧丽")
_DEVICE_TERMS = frozenset(("开关", "华为", "路虎", "文心", "语音", "智能", "全车", "前排", "后排"))
_COMMAND_TAIL = (
    r"[ ,]{0,2}(?:请(?:帮忙|帮我|给我)?|给我)[ ]?"
    r"(?:(?:煮|做|冲|泡|制作|再来)(?:一?杯)?咖啡|说话|"
    r"(?:调高|调低|调大|调小|降低|提高)(?:一下)?音量|静音|取消静音|"
    r"把音量调[大小高低](?:一点|一些)?|把空调调到(?:1[6-9]|2[0-9]|30)度|"
    r"(?:打开|关闭|调暗|调亮|开|关)(?:一下)?(?:前排|后排|车内)?"
    r"(?:车灯|灯光|灯|阅读灯|空调|天窗|车窗)|"
    r"(?:播放|暂停)音乐|上一首|下一首)[!。?]{0,2}[ \t]{0,3}"
)
_DEVICE_COMMAND = re.compile(
    r"[ \t]{0,3}(?:(?:嘿|喂|嗨|你好)[ ,]{0,2})?"
    rf"(?P<wake>{'|'.join(_WAKE_WORDS)}){_COMMAND_TAIL}"
)


def command_addressee(view):
    """Disambiguate only a whole, bounded command. Retain the source span."""
    if len(view) > 36 or ("请" not in view and "给我" not in view):
        return None
    match = _DEVICE_COMMAND.fullmatch(view)
    return match.span("wake") if match else None


_HAN = r"[\u3400-\u9fff]"


def _labels(words, *, omitted=False, transcribed=False):
    """Generate one edit per label at import time, never edit the value."""
    labels = set(words.split())
    for key in tuple(labels):
        for i in range(len(key) - 1):
            labels.add(key[:i] + key[i + 1] + key[i] + key[i + 2 :])
            if transcribed:
                labels.add(key[: i + 1] + " " + key[i + 1 :])
                labels.add(key[: i + 1] + key[i:])
        if transcribed and key.endswith(("人", "者", "员", "客", "师", "儿")):
            labels.add(key + key[-1])
        if omitted and len(key) >= 4:
            for i in range(len(key)):
                labels.add(key[:i] + key[i + 1 :])
    return "|".join(sorted(labels, key=lambda key: (-len(key), key)))


# A field label may be noisy. Require the next personal attribute on the
# same record and never treat a plausible surname by itself as sufficient.
_PERSON_LABEL = _labels(
    "缴款人 签收人 付款人 查询人 咨询人 申请人 委托人 抵押权人 联系人 负责人姓名 经办人姓名 车主姓名 "
    "参保人 投保人 取货人 收款人 报修人 接车人 驾驶人 受托人 授权人 承租人 乘客 租客 客人 患者 入住人 患儿 医师",
    transcribed=True,
)
_DETAIL_LABEL = _labels(
    "身份证号 身份证复印件 护照号 护照号码 证件号 住院号 性别 出生日期 员工编号 联系电话 手机号码 "
    "手机 电话 工号 员工号 员工工号 账号 绑定手机 预留联系电话 车架号 车牌号 纳税人识别号 登记住址",
    omitted=True,
    transcribed=True,
)
_ATTRIBUTES = re.compile(
    rf"(?:[ \t]{{0,3}}[,;、|][ \t]{{0,3}}|\r?\n[ \t-]{{0,5}}(?:负责人|本人)?|的)"
    rf"(?:工作|个人|预留|紧急|绑定)?(?:{_DETAIL_LABEL}|年龄|邮箱|"
    r"配药员|开方机构|收款银行|联系(?:方式|邮箱)|医保个人编号|"
    r"[MF][ ,;]{1,3}(?:年龄|出生日期))"
)
# Allow a single repeated syllable on common form labels (e.g. 患者者).
# Start each alternative with a literal so the regex engine can skip
# non-matching characters even with a large field vocabulary.
_STAFF_NUMBER = "|".join(
    k + r"[ :=为]{0,3}[A-Za-z0-9-]{3,22}的的?" for k in ("员工号", "工号", "员工编号")
)
_CASE_NUMBER = "|".join(
    k + r"[ :=为]{0,3}[A-Za-z0-9-]{3,22}, ?(?:者患|[者人])"
    for k in ("病案号", "订单号", "就诊号", "登记号")
)
_RECORD = re.compile(
    rf"(?:{_PERSON_LABEL}|巡检人员|检查人员|检修人员|维修人员|随车人员|同行人员|验收人员|"
    r"客户|顾客|员工|车主|本人|孕妇|医生|护士|医护人员|处方人|用户|账户名|"
    rf"{_STAFF_NUMBER}|{_CASE_NUMBER})"
    rf"(?:全称|姓名|名姓|名字)?[ \t:=为是叫]{{0,4}}(?P<name>{_HAN}{{2,4}})(?=[ \t,;、|\r\n的])"
)
_SIGN_OFF = re.compile(
    rf"(?:员|技师|工程师|检查人|检验人|交车人|负责人|复核人|经办人)[ ]{{0,2}}签名"
    rf"[ ]?:[ \t]{{0,3}}(?P<name>{_HAN}{{2,4}})(?=$|[ \t;。!?,\n])"
)
_PHOTO_LIST = re.compile(
    rf"(?:照片|证件|档案|资料|名片)[^。!?\n]{{0,12}}[他她我]的(?P<name>{_HAN}{{2,4}})"
    r"(?=、[12][0-9]{3}[-/.年][01]?[0-9][-.月/][0-3]?[0-9])"
)
_STATUS = re.compile(
    r"信息|记录|名单|换班|提交|已经|值班|签名|登记|预约|核实|资料|工单|分组|"
    r"缺席|到岗|到齐|清单|查询|询问|登录|注册|绑定|交费|售后|销售|[部组队站厂]$|"
    r"[上下本这每]周|周[一二三四五六日天末](?:上午|下午|早上|早晨|之前|[一二三四五六七八九十]点)|"
    r"[本上当下个]月|[当明今昨前后每]天|人数|全称|安排|本人|等待|通知|有效|报修|完成|交付|服务|"
    r"回访|不在|待处理|座椅|保养|维修|车钥匙"
)
# A topic in “关于…的保养预约” can refer to a model, a part or a time.
# Do not blacklist these strings in explicit person records or known values.
_TOPIC = re.compile(
    r"明[早晨晚]|计划|高风险|[红黄白蓝绿]灯|环路|皮卡|张力|[左右][前后]轮|成本|公里数|"
    r"蔚来|雪铁龙|丰田|本田|方程豹|高合|哈弗"
)
_RECORD_CUE = re.compile(r"[人号医者儿妇客工员主士师户]")
# These rarer family names are scoped to the paired cues below. Do not
# promote them into the detector for bare sentence-initial speaker names.
_FAMILY = re.compile(speakers.STRONG_SURNAME + "|[阚闵邢禚荀鄞覃解公冉眭应谯嵇湛封汲宣甄宓蔺乐佴]")
# A declared surname can stand alone. Require an explicit person,
# a recognized surname and an end delimiter, excluding ordinary questions.
_DECLARED = re.compile(
    rf"(?:本人|我|他|她|车主|客户|联系人|司机|驾驶员|乘客|收件人)姓[ \t]{{0,2}}"
    rf"(?P<name>欧阳|诸葛|上官|司马|东方|夏侯|{_FAMILY.pattern})"
    r"(?=$|[ \t]{0,2}[,;。!\r\n、])"
)
_GIVEN_AFTER = re.compile(
    rf"[ \t]{{0,2}},[ \t]{{0,2}}(?P<name>{speakers.CONTACT_NAME})"
    r"(?=$|[ \t]{0,2}[。!;\r\n])"
)
_NOT_INTRODUCTION = re.compile(
    r"不够|不行|不用|没有|马上|关(?:灯|空调|机)|有事|[总哥姐叔姨吗呢啊]$"
)
_ASKED_NAME = re.compile(r"怎么称呼|怎麼称呼|如何称呼|请问.{0,5}姓名|叫什么名字|[贵貴]姓")
_SALUTATION = re.compile(
    rf"(?:尊敬的?|亲爱的|各位)[\u3400-\u9fff0-9A-Za-z]{{0,23}}?"
    rf"(?:人员|同事|新生生?|学员|会员|车友|客户|乘客|驾驶员|"
    rf"同 ?学学?|{_labels('员工 患者 用户 顾客 业主', transcribed=True)})"
    rf"(?P<name>{_HAN}{{2,4}})(?=[:,!][ \t\r\n]{{0,4}}(?:您|你|恭喜|祝贺|感谢|欢迎))"
)
_GREETING = re.compile(
    rf"(?:同学|员工|学员|同事|亲爱的的?|尊敬的的?|客户|会员|乘客)[ ]?"
    rf"(?P<name>{_HAN}{{2,4}})(?=您好|同学[:!,]|[0-9]{{4}}届)"
)
_OPERATOR = re.compile(
    rf"(?:[早晚夜白]班|技师|接车人|值班员|司机|同事|随车人员|驾驶员|客户|车主|乘客)"
    rf"[ :\t]{{0,2}}(?P<name>{_HAN}{{2,4}}?)"
    rf"(?=给我|请给|请帮忙|请说话|{_COMMAND_TAIL}(?:$|[。!,?;\n]))"
)
_TITLED = re.compile(
    rf"(?:岗位的|负责您|应聘的|来访的|前来取车的|等候的|联系的|预约的|签收的|请问是是?|尊敬的的?|亲爱的的?|承租人)"
    rf"(?P<name>{_HAN}{{2,4}})(?=先生(?!效|产|成|活)|女士|老师|师傅)"
)
_SELF = re.compile(
    rf"(?:我是[男女]?|我叫|授权书:[ ]?我)(?P<name>{_HAN}{{2,4}})"
    r"(?=,[ ]?今年[0-9]{1,3}岁|授权(?:银行|公司|贵方))"
)
# A possessive alone cannot distinguish a person from a topic. Require
# an application or appointment, or specific time/action in quoted speech.
_APPLICATION = re.compile(
    rf"(?:关于|核实|确认)(?P<name>{_HAN}{{2,4}})的"
    rf"(?=求职|应聘|入职|{_HAN}{{0,6}}岗位申请|(?:保养|维修|试驾|取车|交车)预约)"
)
_SCHEDULE = re.compile(
    rf'[“"](?P<name>{_HAN}{{2,4}})的(?:[下本这]周[一二三四五六日天]|[今明后]天)'
    rf"(?=[0-9:一二两三四五六七八九十点时分半上下午夜晚 ]{{0,12}}(?:开庭|接车|取车|提车|试驾|交车|面试|预约))"
)
_SERVICE = re.compile(
    rf"(?:租客|乘客|客户|顾客|客人|员工|试驾员|随车人员|同事|学员|会员)[ ]?"
    rf"(?P<name>{_HAN}{{2,4}}?)(?=(?:额 ?外|已经|已)?(?:租赁|预约了|预预?[订定]了|"
    rf",您的(?:年|本|岗|工)|的{_HAN}{{0,4}}(?:预[订定]|订预)|(?:将于|于将)(?:[今明后]天|[0-9])|"
    r"提交了?(?:自己的|本人的)?(?:员工编号|工号|身份证|驾驶证)))"
)
_BOOKING = re.compile(
    rf"[0-9A-Za-z]下的(?P<name>{_HAN}{{2,4}}?)"
    r"(?=(?:的?预预?[订定]|预的[订定])(?:已|待|将|信息))"
)
_EVENT_CUE = re.compile(r"预[订定约]|订预|租赁|将于|于将|提交|,您的")
_ACTIVITY = re.compile(r"您|先生|女士|老师|师傅|届|同学")
_COURTESY = re.compile(rf"(?:^|[ \t:;。!?,\n]|尊敬的|亲爱的)(?P<name>{_HAN}{{2,4}})(?=君[, ]?您好)")
# Staff notices. Require a second field, cause or action. A department
# or activity on its own is not enough to identify an individual.
_ATTENDEES = re.compile(r"出席[ \t]{0,2}:[ \t]{0,2}")
_MEETING = re.compile(
    rf"(?:记录人?|纪要)[ ]?:[ ]?(?P<scribe>{_HAN}{{2,4}})[ ,;、\t]{{1,4}}"
    rf"(?:主席|主持人?)[ ]?:[ ]?(?P<chair>{_HAN}{{2,4}})(?=$|[ \t,;。!?\n])"
)
_OFFICE = re.compile(
    rf"(?:承办人|经办人|联络人|值班人|联系人)[ :=]{{0,4}}(?P<name>{_HAN}{{2,4}})"
    r"(?=[ ,;]{1,3}分机号?[ 为:=]{0,4}[0-9]{2,6}(?![0-9]))"
)
_LEAVE = re.compile(
    rf"请假[ :为]{{1,3}}(?P<name>{_HAN}{{2,4}})(?=[ (]{{1,3}}(?:病假|事假|年假|婚假|调休))"
)
_CARE = re.compile(
    rf"(?:患者|病患|病人|乘客|客户|学生|学员|家长)(?P<name>{_HAN}{{2,4}}?)"
    r"(?=(?:于?(?:[昨今明][日天]|[上本这下]周)[一二三四五六日]?(?:上[午课]|下午|早上)?|已)"
    r"(?:回诊|复诊|到诊|缺课|请假|缴费|办理入住))"
)
_REVIEW = re.compile(
    rf"(?:PR|MR|代码|补丁|合并请求)[ ]{{0,2}}等(?:待)?[ ]?(?P<name>{_HAN}{{2,4}})"
    r"(?=[ ]{0,2}(?:review\b|审[核查]))",
    re.IGNORECASE | re.ASCII,
)
_HANDOVER = re.compile(
    rf"(?:handover|hand over|交班|转交|交接)[ ]{{0,2}}给[ ]?(?P<name>{_HAN}{{2,4}}?)"
    r"(?=了?[, ]{1,3}[他她](?!们))",
    re.IGNORECASE | re.ASCII,
)
_NOTICE = re.compile(r"分机|请假|诊|课|缴费|入住|等|[他她]")


def _patterns(view):
    if "给我" in view or "请" in view:
        yield _OPERATOR
    if _ACTIVITY.search(view):
        if "尊敬" in view or "亲" in view or "各位" in view:
            yield _SALUTATION
        if "您好" in view or "届" in view or "同学" in view:
            yield _GREETING
            if "君" in view:
                yield _COURTESY
        if "的" in view or "请问是" in view or "承租人" in view:
            yield _TITLED
    if "我" in view and ("岁" in view or "授权" in view):
        yield _SELF
    if "的" in view:
        if "关于" in view or "核实" in view or "确认" in view:
            yield _APPLICATION
        if "“" in view or '"' in view:
            yield _SCHEDULE
        if "下的" in view:
            yield _BOOKING
    if _EVENT_CUE.search(view):
        yield _SERVICE
    if _NOTICE.search(view):
        if "分机" in view:
            yield _OFFICE
        if "请假" in view:
            yield _LEAVE
        if "诊" in view or "课" in view or "缴费" in view or "入住" in view:
            yield _CARE
        if "等" in view:
            yield _REVIEW
        if "给" in view:
            yield _HANDOVER


def _candidate(name):
    return (
        speakers.possible(name)
        and not speakers.record_status(name)
        and not _STATUS.search(name)
        and (_FAMILY.match(name) or _FAMILY.match(name, len(name) - 1))
    )


def _addressee(pattern, name):
    if pattern is _APPLICATION and _TOPIC.search(name):
        return False
    if pattern is _OPERATOR:
        # An explicit role changes who is addressed, even when the name
        # sounds like a wake word. Guard against vehicle and device terms.
        if name in _WAKE_WORDS:
            return True
        if not _FAMILY.match(name) or _TOPIC.search(name) or name in _DEVICE_TERMS:
            return False
    return _candidate(name)


def references(view):
    if "姓" in view:
        for m in _DECLARED.finditer(view):
            yield *m.span("name"), "owner_name", "dialogue.addressee"
            # Some callers give a second name in response to a question.
            # Protect both statements without assuming the identities match.
            full = _GIVEN_AFTER.match(view, m.end())
            if (
                full
                and (
                    full["name"].startswith(m["name"])
                    or _ASKED_NAME.search(view, max(0, m.start() - 30), m.start())
                )
                and not _NOT_INTRODUCTION.search(full["name"])
                and _candidate(full["name"])
            ):
                yield *full.span("name"), "owner_name", "dialogue.addressee"
    if " " in view or "\t" in view or "嗨" in view or "欸" in view:
        yield from short_names.mentions(view)
    for pattern in _patterns(view):
        for m in pattern.finditer(view):
            if _addressee(pattern, m["name"]):
                yield *m.span("name"), "owner_name", "dialogue.addressee"
    if _RECORD_CUE.search(view) and (
        "," in view or ";" in view or "的" in view or "\n" in view or "、" in view or "|" in view
    ):
        for m in _RECORD.finditer(view):
            if _ATTRIBUTES.match(view, m.end()) and _candidate(m["name"]):
                start, end = m.span("name")
                # A single surname can force a two-character regex to
                # backtrack into the field verb. Keep a literal separator
                # in “姓名为王”, but not in an explicit value like “姓名：为陈”.
                if (
                    end - start == 2
                    and view[start] in "为是叫"
                    and view[start - 2 : start] in ("全称", "姓名", "名姓", "名字")
                    and _FAMILY.match(view, end - 1)
                ):
                    start += 1
                yield start, end, "owner_name", "dialogue.record"
    if "签名" in view:
        for m in _SIGN_OFF.finditer(view):
            if _candidate(m["name"]):
                yield *m.span("name"), "owner_name", "dialogue.record"
    if ":" in view and "出席" in view:
        yield from speakers.listed_names(view, _ATTENDEES, _candidate)
    if ":" in view and ("主席" in view or "主持" in view):
        for m in _MEETING.finditer(view):
            if _candidate(m["scribe"]) and _candidate(m["chair"]):
                for key in ("scribe", "chair"):
                    yield *m.span(key), "owner_name", "dialogue.record"
    if "、" in view:
        for m in _PHOTO_LIST.finditer(view):
            if _candidate(m["name"]):
                yield *m.span("name"), "owner_name", "dialogue.record"
