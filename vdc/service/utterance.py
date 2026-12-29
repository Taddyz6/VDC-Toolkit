"""Additional evidence for Chinese speech and service messages, local to one note."""

import re

from . import speakers

# Recurrent Chinese renderings of English wake words in independently aligned
# MASSIVE 1.1 domains (not audio or IoT). See docs/service.md for provenance.
# This is not a name exemption. A whole, bounded device operation is required.
_WAKE_WORDS = frozenset(("奥利", "小度", "欧丽"))
_DEVICE_COMMAND = re.compile(
    r"[ ,]{0,2}(?:请(?:帮忙|帮我|给我)?|给我)"
    r"(?:(?:煮|做|冲|泡|制作)(?:一?杯)?咖啡|"
    r"说话|(?:调高|调低|调大|调小|降低|提高)(?:一下)?音量|静音|取消静音|"
    r"(?:打开|关闭|调暗|调亮)(?:车灯|灯光|灯|阅读灯|空调|天窗|车窗)|"
    r"(?:播放|暂停)音乐|上一首|下一首)[!。? ]{0,2}"
)


def device_command(view):
    """Only disambiguate a weak speaker cue. Known values and manual matches stand."""
    if len(view) > 24 or not view.startswith(("奥", "小", "欧")):
        return False
    return view[:2] in _WAKE_WORDS and _DEVICE_COMMAND.fullmatch(view, 2) is not None


_HAN = r"[\u3400-\u9fff]"


def _labels(words, *, omitted=False):
    """One adjacent transposition in a field label, never in the value."""
    labels = set(words.split())
    for key in tuple(labels):
        for i in range(len(key) - 1):
            labels.add(key[:i] + key[i + 1] + key[i] + key[i + 2 :])
        if omitted and len(key) >= 4:
            for i in range(len(key)):
                labels.add(key[:i] + key[i + 1 :])
    return "|".join(sorted(labels, key=lambda key: (-len(key), key)))


# A field label may be noisy. Require the next personal attribute on the
# same record and never treat a plausible surname by itself as sufficient.
_PERSON_LABEL = _labels(
    "缴款人 签收人 付款人 查询人 咨询人 申请人 委托人 抵押权人 联系人 负责人姓名 经办人姓名 车主姓名"
)
_DETAIL_LABEL = _labels(
    "身份证号 护照号 证件号 住院号 性别 出生日期 员工编号 联系电话 手机号码",
    omitted=True,
)
_ATTRIBUTES = re.compile(
    rf"(?:[ \t]{{0,3}}[,;、|][ \t]{{0,3}}|\r?\n[ \t-]{{0,5}}(?:负责人|本人)?|的)"
    rf"(?:工作|个人|预留|紧急|绑定)?(?:{_DETAIL_LABEL}|年龄|手机|电话|邮箱|工号|员工号|"
    r"配药员|开方机构|账 ?号|车架号|车牌号|登记住址|联系(?:方式|邮箱)|纳税人识别号|医保个人编号|"
    r"[MF][ ,;]{1,3}(?:年龄|出生日期))"
)
# Allow a single repeated syllable on common form labels (e.g. 患者者).
# Start each alternative with a literal so the regex engine can skip
# non-matching characters even with a large field vocabulary.
_STAFF_NUMBER = "|".join(
    k + r"[ :=为]{0,3}[A-Za-z0-9-]{3,22}的的?" for k in ("员工号", "工号", "员工编号")
)
_CASE_NUMBER = "|".join(
    k + r"[ :=为]{0,3}[A-Za-z0-9-]{3,22}, ?[者人]" for k in ("病案号", "订单号", "就诊号", "登记号")
)
_RECORD = re.compile(
    rf"(?:{_PERSON_LABEL}|巡检人员|检查人员|检修人员|维修人员|随车人员|同行人员|验收人员|"
    r"投保人|驾驶人|乘客|租客|承租人|客户|顾客|客人人?|员工|车主|联系人|接车人|"
    r"申请人|本人|患者者?|患儿|孕妇|医师|医生|护士|医护人员|处方人|入住人|用户|账户名|"
    rf"{_STAFF_NUMBER}|{_CASE_NUMBER})"
    rf"(?:全称|姓名|名姓|名字)?[ \t:=为是叫]{{0,4}}(?P<name>{_HAN}{{2,4}})(?=[ \t,;、|\r\n的])"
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
_SALUTATION = re.compile(
    rf"(?:尊敬的?|亲爱的|各位)[\u3400-\u9fff0-9A-Za-z]{{0,23}}?"
    rf"(?:员工|人员|同事|同学学?|新生生?|学员|会员|车友|客户|乘客|驾驶员|"
    rf"{_labels('患者 用户 顾客 业主')})"
    rf"(?P<name>{_HAN}{{2,4}})(?=[:,!][ \t\r\n]{{0,4}}(?:您|你|恭喜|祝贺|感谢|欢迎))"
)
_GREETING = re.compile(
    rf"(?:同学|员工|学员|同事|亲爱的|尊敬的|客户|会员|乘客)"
    rf"(?P<name>{_HAN}{{2,4}})(?=您好|同学[:!,]|[0-9]{{4}}届)"
)
_TITLED = re.compile(
    rf"(?:岗位的|应聘的|来访的|前来取车的|等候的|联系的|预约的|签收的|请问是是?|尊敬的的?|亲爱的的?|承租人)"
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
    rf"(?:租客|乘客|客户|顾客|客人|员工|试驾员|随车人员|同事|学员|会员)"
    rf"(?P<name>{_HAN}{{2,4}}?)(?=(?:额外|已经|已)?(?:租赁|预约了|预[订定]了|"
    rf"的{_HAN}{{0,4}}预[订定]|(?:将于|于将)(?:[今明后]天|[0-9])|"
    r"提交了?(?:自己的|本人的)?(?:员工编号|工号|身份证|驾驶证)))"
)
_BOOKING = re.compile(
    rf"[0-9A-Za-z]下的(?P<name>{_HAN}{{2,4}}?)"
    r"(?=(?:的?预预?[订定]|预的[订定])(?:已|待|将|信息))"
)
_EVENT_CUE = re.compile(r"预[订定约]|租赁|将于|于将|提交")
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


def references(view):
    for pattern in _patterns(view):
        for m in pattern.finditer(view):
            if pattern is _APPLICATION and _TOPIC.search(m["name"]):
                continue
            if _candidate(m["name"]):
                yield *m.span("name"), "owner_name", "dialogue.addressee"
    if _RECORD_CUE.search(view) and (
        "," in view or ";" in view or "的" in view or "\n" in view or "、" in view or "|" in view
    ):
        for m in _RECORD.finditer(view):
            if _ATTRIBUTES.match(view, m.end()) and _candidate(m["name"]):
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
