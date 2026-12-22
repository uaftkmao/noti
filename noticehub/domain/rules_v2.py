# -*- coding: utf-8 -*-
"""通知识别 / 事件提取 / 相关性 / 合并 / 优先级（内置规则 v3，模块名沿用 rules_v2）。

设计目标不是「给每条消息打一个标签」，而是把消息还原成**事件**：

    message recognition -> event extraction -> personal relevance
    -> event aggregation -> priority -> report

v3 在 v2 的基础上补了三件事：
1. 召回护栏：@全体、emoji 结构符、附件文件名、口语化的「交/填/带/记得」、
   合并转发、追问和补充都能进入识别；权威只认通知群里的管理员/老师，社区群不滥发。
2. 对象与内容：对象（年级/角色/学院/班级/群体，含 @全体）扫全文，内容抽出标题、
   动作、截止、活动时间、地点、资格、材料、链接、发布方。
3. 规范分类：A/B 归「必看」，C 归「可选参加」，D 归「了解知悉」，E 归「已过滤」；
   推送、收件箱、最近推送、聊天机器人都用同一份事件结果。

这里只做确定性的本地部分：正则、词表、画像匹配、事件版本合并、打分。
LLM 精炼放在报告层之后，只允许改写措辞，不允许新增事实或删掉 A 类事件。

输入是 ``tools/fetch_watched_samples.py`` 归一化后的消息 dict：
    group_id/group_name/ts/sender_id/sender_name/role/text/segments/message_id

不读数据库、不联网、不依赖 noticehub 其它模块，方便单测和回放。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import re
from typing import Any, Iterable, Mapping, Sequence

TZ = dt.timezone(dt.timedelta(hours=8))
RULES_VERSION = "3.0"

# --------------------------------------------------------------------------
# 词表
# --------------------------------------------------------------------------

ACTION_VERBS = (
    "提交", "上交", "交到", "交至", "交给", "交于", "回传", "上传", "报送", "上报",
    "填写", "填好", "填报", "填写好", "补填", "确认", "回复", "接龙", "报名", "申报",
    "签到", "签退", "打卡", "参加", "参会", "出席", "到场", "集合", "开会",
    "领取", "缴纳", "缴费", "补缴", "支付", "转账", "收缴", "交费",
    "打印", "签字", "盖章", "核对", "查看", "查阅", "学习", "完成", "撰写", "书写",
    "准备", "携带", "带上", "带好", "下载", "安装", "注册", "预约", "投票", "反馈",
    "转发", "通知到位", "统计", "汇总", "登记", "收集", "提交材料", "发到", "发给",
    "发送", "扫码", "观看", "收看", "参与", "填表", "收齐", "交作业", "交材料", "交团费",
    "办理", "认证", "选课", "评教", "测评", "查询", "复印", "签署", "补充", "完善",
    "修改", "进群", "加入", "签订", "报名参加",
)

MANDATORY_WORDS = (
    "请", "务必", "必须", "须", "需", "需要", "要求", "统一", "按时", "及时",
    "不得", "禁止", "逾期", "否则", "后果", "麻烦", "记得", "尽快", "抓紧",
    "最晚", "不晚于", "截至", "截止", "注意",
)

# 真正需要用户「动手」的动词；「查看/学习/查阅」只算知悉，不算待办。
TASK_VERBS = (
    "提交", "上交", "交到", "交至", "交给", "交于", "回传", "上传", "报送", "上报",
    "填写", "填好", "填报", "补填", "确认", "回复", "接龙", "报名", "申报",
    "签到", "签退", "打卡", "参加", "参会", "出席", "到场", "集合", "开会",
    "领取", "缴纳", "缴费", "补缴", "支付", "转账", "收缴", "交费",
    "打印", "签字", "盖章", "核对", "完成", "撰写", "书写", "携带", "带上", "带好",
    "下载", "安装", "注册", "预约", "投票", "反馈", "转发", "通知到位", "统计",
    "汇总", "登记", "收集", "发到", "发给", "发送", "扫码", "观看", "收看", "参与",
    "绑定", "填表", "收齐", "交作业", "交材料", "交团费", "办理", "认证", "选课",
    "评教", "测评", "签署", "补充", "完善", "修改", "进群", "加入", "报名参加",
)

# 「交作业 / 交心得 / 填一下表」这类动宾短语没有统一的「提交」二字，用正则兜底。
_HAND_IN_RE = re.compile(
    r"交(?:一下|个|份|齐|完|好)?(?:团费|党费|费|作业|材料|表|心得|体会|报告|论文|申请|"
    r"照片|截图|回执|名单|作品|稿件|证明|手册|本子|档案|登记表|汇总表|承诺书|纸质版|电子版|"
    r"报名表|申请表|假条|材料费|学费|住宿费)"
    r"|填(?:一下|个|份|好|写|报|完)(?:表|信息|问卷|资料|内容|数据)?"
    r"|(?:收齐|收缴|催交|催填|补交|补填|补办|上交|扫码|签到|签退|打卡|评教|选课)"
)

# 只表示「人要到场」的软动作：活动/讲座类没有硬任务词时归可选，不硬塞成必须处理。
SOFT_PARTICIPATE_WORDS = (
    "参加", "参会", "出席", "到场", "集合", "开会", "观看", "收看", "参与", "签到",
)

# 表示「该动手交/填/办了」的硬任务词；口语里的「交」由 _HAND_IN_RE 兜底。
HARD_TASK_WORDS = (
    "提交", "上交", "交到", "交至", "交给", "回传", "上传", "报送", "上报", "填写", "填好",
    "填报", "补填", "确认", "回复", "接龙", "报名", "申报", "签退", "打卡", "领取", "缴纳",
    "缴费", "补缴", "支付", "转账", "收缴", "交费", "打印", "签字", "盖章", "核对", "完成",
    "撰写", "书写", "携带", "带上", "带好", "下载", "安装", "注册", "预约", "投票", "反馈",
    "转发", "通知到位", "统计", "汇总", "登记", "收集", "发到", "发给", "发送", "扫码",
    "绑定", "填表", "收齐", "交作业", "交材料", "交团费", "办理", "认证", "选课", "评教",
    "测评", "签署", "补充", "完善", "修改", "进群", "加入", "报名参加", "截图",
)

# 明确表达「自愿/可选/招募」的词：只有命中这些才判可选，且没有强义务词时成立。
OPTIONAL_WORDS = (
    "自愿", "有意向", "有意愿", "欢迎报名", "欢迎参加", "欢迎大家", "欢迎广大", "欢迎同学",
    "欢迎踊跃", "可报名", "可以报名", "鼓励", "有兴趣", "感兴趣", "想参加", "想写",
    "自愿参加", "自主", "可选", "名额有限", "先到先得", "招募", "征集", "征稿", "投稿",
    "招新", "纳新", "踊跃", "积极参加", "积极报名", "积极报名参与",
    "踊跃报名", "开放报名", "可申请", "可参与", "等你来",
    "期待你的", "邀请参加", "诚邀", "积极发动", "组织同学参加", "组织学生", "均可参加",
    "有兴趣的同学", "有意愿的同学", "感兴趣的同学", "有意向的同学", "欢迎参与", "欢迎报名参与",
    "积极参与", "开始报名", "报名进行中", "收集意向", "意向收集", "广而告之",
)

# 附带的好处或客套话：单独出现时不能把硬性任务降成可选。
WEAK_OPTIONAL_WORDS = (
    "欢迎", "期待", "等你", "赴约", "即可", "可领取", "可获得", "可加", "加分", "名额",
    "可选择", "可选修", "自愿报名",
)

REMIND_WORDS = (
    "记得", "别忘了", "不要忘记", "尽快", "抓紧", "及时", "还没", "未交", "未填",
    "未完成", "未提交", "补交", "补填", "没交", "没填", "催交", "催填", "提醒",
)

CANCEL_WORDS = (
    "取消", "不再", "无需", "不用", "作废", "撤销", "终止", "停止收集", "活动取消",
    "暂停", "停办", "停课", "取消通知", "取消本次",
)

UPDATE_WORDS = (
    "延期", "推迟", "提前", "改至", "改为", "改成", "改到", "更改", "调整", "调整为",
    "调整到", "调整至", "更正通知", "更正说明", "更正公告", "更正如下", "补充通知",
    "补充说明", "更新", "时间变", "地点变", "以最新", "以此为准",
    "最新通知", "重新", "延长", "延至", "延期至", "推迟到", "推迟至", "顺延", "顺延至",
    "提前至", "提前到", "变更为", "更新为", "最新安排", "时间调整", "地点调整",
)

DEADLINE_MARKERS = (
    "截止", "截止到", "截至", "之前", "以前", "前完成", "前提交", "前交", "前填", "前报名",
    "前反馈", "前回复", "前确认", "前上传", "前发送", "前缴纳", "前缴费", "前选课", "前预约",
    "前到", "最晚", "不晚于", "不迟于", "最迟", "请于", "务必于", "须于", "需于",
    "限于", "前将", "前把", "前发", "前传", "前报", "DDL",
)

EVENT_START_HINTS = (
    "将于", "定于", "时间：", "时间:", "活动时间", "开始时间", "开讲", "召开", "举行",
    "举办", "开始", "上课时间", "授课时间", "会议时间", "培训时间", "集合时间", "讲座时间",
    "考试时间", "面试时间", "答辩时间", "返校时间", "报到时间", "开播",
    "上课", "培训", "考试", "面试", "答辩", "出发", "返校", "报到", "体检", "典礼",
    "晚会", "比赛", "班会", "例会",
)

ACK_ONLY = {"收到", "好的", "好", "嗯", "嗯嗯", "ok", "OK", "1", "收到谢谢", "谢谢", "谢谢老师", "👌", "好滴", "行", "明白", "知道了", "可以", "是的", "对", "嗯呢", "好哒", "okk", "OKK"}

STRUCTURE_MARKERS = ("【", "】", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "①", "②", "③", "④", "✅", "⏰", "📍", "❗", "⚠️", "👉", "📌", "⭐", "✨", "🔗", "📅", "👥", "📢", "🌟", "♻️", "🔴", "🟢")

_CATEGORY_LEXICON: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fee", ("团费", "党费", "缴费", "缴纳", "收缴", "补缴", "交费", "费用", "教材费", "学费", "住宿费", "转账", "支付", "扣费", "收款")),
    ("exam", ("考试", "测验", "期中", "期末", "补考", "缓考", "重修", "体测", "测评", "考核", "成绩", "查分", "四六级", "普通话", "计算机等级", "教师资格", "考研", "测试", "竞赛", "大赛", "比赛")),
    ("volunteer", ("志愿活动", "志愿者", "志愿者招募", "志愿服务", "志愿时长", "义工", "社会实践", "三下乡", "返家乡", "支教", "服务队")),
    ("homework", ("作业", "习题", "实验报告", "论文", "心得", "体会", "课程设计", "大作业", "课设", "读书报告", "新闻稿", "稿件", "征文", "读后感", "思想汇报", "学习笔记", "调研报告", "报告", "总结")),
    ("meeting", ("班会", "会议", "开会", "党课", "团课", "讲座", "培训", "大讲堂", "开讲", "召开", "路演", "宣讲", "座谈", "例会", "分享会", "直播", "授课", "上课")),
    ("material", ("材料", "表格", "信息收集", "统计", "名单", "申报", "申请", "汇总", "回执", "截图", "文件", "花名册", "登记", "收集", "资料", "证明", "申请表", "登记表", "汇总表", "综测", "测评", "信息填写", "数据", "附件", "学年鉴定表")),
    ("survey", ("问卷", "调查", "反馈", "意见", "投票", "评教", "满意度", "填写", "收集表")),
    ("activity", ("活动", "晚会", "比赛", "竞赛", "训练营", "招新", "社团", "演出", "沙龙", "运动会", "篮球赛", "足球赛", "音乐节", "迎新", "献血", "纳新", "节目", "联欢", "校运会", "艺术节", "文化节")),
    ("announcement", ("公示", "结果", "通报", "名单", "出勤", "查寝", "卫生检查", "成绩分析", "已上传", "可查阅", "决定", "表彰", "评选", "评议", "放假", "调休", "停课", "调课", "返校", "开学", "安排", "通知", "提醒", "公告", "说明", "解答", "答疑")),
)

# 年级：支持「2024级」「24级」「24-26级」「24、25、26级」。
# 真实群消息里连字符常被替换成各种 Unicode 破折号/不换行连字符，统一按范围处理。
_GRADE_DASH = r"[\-‐‑‒–—―~～至]"
_GRADE_RANGE_RE = re.compile(
    rf"(?<![\d])(?P<a>(?:20)?\d{{2}})\s*{_GRADE_DASH}\s*(?P<b>(?:20)?\d{{2}})\s*级"
)
_GRADE_LIST_RE = re.compile(
    r"(?<![\d])(?P<seq>(?:20)?\d{2}(?:\s*[、,，/]\s*(?:20)?\d{2})+)\s*级"
)
_GRADE_RE = re.compile(r"(?<![\d])(?:(?P<y>20)(?P<g>\d{2})|(?P<g2>\d{2}))\s*级")
_WEEK_RE = re.compile(r"第\s*(?P<w>\d{1,2}|[一二三四五六七八九十]{1,3})\s*周")
_DATE_CN_RE = re.compile(
    r"(?:(?P<y>20\d{2})\s*年\s*)?(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]?"
    r"|(?P<y2>20\d{2})\s*[-/]\s*(?P<m2>\d{1,2})\s*[-/]\s*(?P<d2>\d{1,2})"
)
_DATE_RANGE_RE = re.compile(
    r"(?:(?P<y1>20\d{2})\s*年\s*)?(?P<m1>\d{1,2})\s*月\s*(?P<d1>\d{1,2})\s*[日号]?"
    r"(?:\s*[（(][^）)]{1,12}[）)])?\s*(?:[-—–~～至到])\s*"
    r"(?:(?P<y2>20\d{2})\s*年\s*)?(?:(?P<m2>\d{1,2})\s*月\s*)?(?P<d2>\d{1,2})\s*[日号]"
    r"(?:\s*[（(][^）)]{1,12}[）)])?"
)
_WEEKDAY_RE = re.compile(
    r"(?:(?P<prefix>下下周|下周|下星期|本周|这周|本星期|这星期)|(?P<unit>周|星期|礼拜))"
    r"\s*(?:周|星期|礼拜)?\s*(?P<day>[一二三四五六日天])"
)
_CLOCK_RE = re.compile(
    r"(?P<merid>凌晨|早晨|早上|上午|中午|下午|傍晚|晚上|今晚|明晚|夜里|夜间|晚)?\s*"
    r"(?P<h>\d{1,2}|[一二两三四五六七八九十]{1,3})\s*"
    r"(?:(?:[:：]\s*(?P<m>\d{2})(?!\d)\s*分?)|(?:(?:点(?![击名滴子儿数])|时)\s*"
    r"(?:(?P<half>半)|(?P<m2>\d{1,2})\s*分?)?))"
)
_REL_HOURS_RE = re.compile(r"(?P<n>\d{1,2})\s*(?:个)?\s*(?:小时|h)\s*内", re.I)
_DAY_ONLY_RE = re.compile(r"(?<![\d月])(?P<d>[12]?\d|3[01])\s*[日号]")

_ROLE_WORDS_RE = (
    r"入党申请人|发展对象|入党积极分子|预备党员|正式党员|党员|团员|团干部|团支书|团支部书记|支书|"
    r"副班长|班长|学习委员|学委|体育委员|体委|纪律委员|纪委|生活委员|生委|心理委员|心委|"
    r"宣传委员|宣委|组织委员|青协委员|文艺委员|权益委员|劳动委员|青委|寝室长|班支委|班委成员|班委|各班班委|各组组长|组长|"
    r"学员|学生会干部|学生干部|干事|部长|副部长|志愿者|教职工|班主任|辅导员|教师|老师|"
    r"评委|主持人|负责同志"
)
_CLASS_WORDS_RE = (
    r"(?:工商|会计|营销|管理|工管|计算机|软件|金融|国贸|经济|法学|新闻|外语|英语|统计|数学|"
    r"财管|审计|电商|物流|旅游|公管|财税|保险|投资|人力资源)[\u4e00-\u9fff]{0,4}\d{2,4}班"
    r"|20\d{2}级[\u4e00-\u9fff]{0,8}班|[\u4e00-\u9fff]{1,4}\d{3}班|\d{3}班"
    r"|第[一二三四五六七八九十\d]+组"
)
_COHORT_WORDS_RE = (
    r"全体本科生|全体研究生|全体专科生|全体学生|全体同学|全体成员|全体学员|全体新生|全体团员|"
    r"全体青委|全体教职工|全校学生|全院学生|全校师生|全院师生|所有学生|所有同学|所有学员|"
    r"各位同学|各位学员|各位同志|在校女大学生|女大学生|在校本科生|在校学生|在籍学生|留校学生|"
    r"各班班支|班支|各高校学生|大学生|同学们|本科生|研究生|专科生|专升本|学员|新生|毕业生|"
    r"应届毕业生|各班|各班级|各团支部|各支部|各小组|全校|全院|师生|大家|所有人|全体"
)
_ORG_WORDS_RE = (
    r"江西财经大学|[\u4e00-\u9fff]{2,10}学院|[\u4e00-\u9fff]{2,8}学部|校团委|校学生会|校风督察部|"
    r"党委|团委|党支部|团支部|学生会|研究生会|研究生院|教务处|学工处|保卫处|后勤处|图书馆"
)

_AUDIENCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grade_range", _GRADE_RANGE_RE),
    ("grade", _GRADE_RE),
    ("role", re.compile(r"(" + _ROLE_WORDS_RE + r")")),
    ("org", re.compile(r"(" + _ORG_WORDS_RE + r")")),
    ("class", re.compile(r"(" + _CLASS_WORDS_RE + r")")),
    ("cohort", re.compile(r"(" + _COHORT_WORDS_RE + r")")),
)

_REQUIREMENT_RE = re.compile(
    r"(?:(?:申请|报名|招募|参赛|参与|评选|培训|评教|测评)?(?:条件|要求|资格|对象|主体)[：:]?\s*(?:\n\s*)?|"
    r"仅限\s*|限于\s*|须为\s*|须有\s*|需具备\s*|需满足\s*|需持有\s*|要求为\s*|条件为\s*)"
    r"([^\n。；]{2,70})"
)
_CONDITIONAL_RE = re.compile(
    r"(?:如果|若(?![干]))[^。；\n]{0,24}|"
    r"(?:如有|若有|如需|如遇|有需要|需要[^。；\n]{0,10}的同学|需要[^。；\n]{0,10}的同志|"
    r"若[^。；\n]{0,12}存在|不能到场|未正常出勤|有问题的同学|符合[^。；\n]{0,12}条件|"
    r"已通过初选|参加过[^。；\n]{0,8}培训|想要|想写|想参加|愿意|还未|尚未|未提交|没交|"
    r"未交|未填|没填|需要销假|需要请假|有课程冲突|有冲突|有需要|感兴趣|有意向|有意愿|"
    r"自愿|按需|选择放弃|选择参加|需重修|有需求|未通过|不及格|有异议|"
    r"如对[^。；\n]{0,14}(?:有异议|异议|存疑))"
)
_EVENT_SUBJECT = (
    r"活动|会议|讲座|培训|课程|党课|团课|晨读|晨点|班会|考试|体测|体检|面试|宣讲|比赛|演出|晚会|"
    r"仪式|安排|收集|点名|查寝|检查|工作|事项|座谈|分享会|招聘|招新|典礼|答辩|测评|测评活动"
)
_NEGATIVE_CLAUSE_RE = re.compile(r"(?:不要|请勿|勿|无需|不用|不必|不再|不予)[^，,。；\n]{0,20}")
_CANCEL_STRONG_RE = re.compile(
    rf"(?:本次|该次|此次|原定|今天|明天|今晚|本周|下周|本学期|原计划)?[^。；\n]{{0,6}}"
    rf"(?:{_EVENT_SUBJECT})[^。；，\n]{{0,8}}(?:取消|暂停|停办|终止|停课|作废|撤销|不举行|不开了|不举办了|不再举行)"
    rf"|取消(?:本次|原定|今天的|今天)?(?:{_EVENT_SUBJECT})"
    rf"|(?:{_EVENT_SUBJECT})\s*(?:已|将|正式|全部)?\s*(?:取消|暂停|停办|停课|停止|终止|作废|撤销)"
    rf"|(?:取消|暂停|停办|停课|停止|终止)\s*(?:本次|原定|今天|明天|今晚|本周|下周|本学期)?(?:{_EVENT_SUBJECT})"
)
_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])@(?!(?:全体成员|all\b|所有人))[^\s@，。；,;：:（）()【】\[\]<>“”\"']{1,16}",
    re.I,
)
_EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d\u20e3]+")
_FILE_PLACEHOLDER_RE = re.compile(r"\[文件[:：]([^\]]{1,160})\]")
_NUMBERED_LINE_RE = re.compile(r"(?:^|\n)\s*(?:\d{1,2}\s*[.、)）]|[一二三四五六七八九十]+\s*、|[①-⑳])")

_ATTACHMENT_WORDS = (
    "通知", "公示", "公告", "名单", "报名", "申请", "评选", "评议", "汇总表", "登记表",
    "统计表", "花名册", "安排", "方案", "办法", "决定", "表彰", "招募", "招新", "征集",
    "比赛", "大赛", "竞赛", "活动", "讲座", "培训", "会议", "班会", "放假", "调休",
    "停课", "调课", "补课", "开学", "返校", "报到", "选课", "考试", "补考", "缓考",
    "重修", "成绩", "体测", "测评", "综测", "四六级", "普通话", "教材", "缴费", "缴纳",
    "收缴", "团费", "党费", "奖助学金", "奖学金", "助学金", "困难", "认定", "资助",
    "贷款", "回执", "实习", "就业", "招聘", "晚会", "演出", "音乐节", "运动会", "篮球赛",
    "足球赛", "社会实践", "志愿", "党校", "团校", "团员", "入党", "须知", "要求", "说明会",
    "附件", "承诺书", "报名表", "登记", "统计", "材料", "审批", "证明", "评优", "推免",
)
_ATTACHMENT_STRONG_WORDS = (
    "通知", "公示", "公告", "决定", "名单", "报名表", "申请表", "汇总表", "登记表", "安排",
    "方案", "表彰", "评议", "评选", "招募", "招新", "征集", "开学", "返校", "选课", "考试",
    "缴费", "缴纳", "收缴", "团费", "党费", "奖助学金", "奖学金", "助学金", "困难",
)
_ATTACHMENT_SKIP_WORDS = (
    "细则", "手册", "操作说明", "格式", "模板", "示例", "草稿", "介绍", "大纲", "制度",
    "软件", "安装", "固件", "源码", "接口", "教程", "题库", "答案", "课件", "讲义",
)
_ATTACHMENT_ACTION_WORDS = (
    "报名", "申请", "缴费", "缴纳", "提交", "评选", "征集", "招募", "参加", "核对", "填写",
    "确认", "领取", "选课", "考试", "登记", "上报", "报送", "登记表", "申请表", "报名表",
)

# 口语里只写「今晚/明天 + 交作业/交材料」也算截止；这里只认真正要交/填/办的动作。
_INFER_TASK_RE = re.compile(
    r"交(?:一下|个|份|齐|完|好)?(?:团费|党费|费|作业|材料|表|心得|体会|报告|论文|申请|照片|截图|回执|名单|作品|稿件|证明|假条)|"
    r"填(?:写|报|好|一下|表)|提交|上交|交到|交至|上传|发送|回复|确认|完成|缴纳|缴费|收缴|"
    r"报名|申报|登记|统计|汇总|收集|收齐|打印|签字|盖章|领取|预约|投票|反馈|选课|评教|测评|"
    r"携带|带上|带好|准备|撰写|书写|扫码|截图|注册|绑定|办理|认证"
)


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------


@dataclasses.dataclass
class SourceProfile:
    group_id: str
    name: str
    role: str = "social"          # notice / org / community / social / test
    notice_prior: float = 0.0
    message_count: int = 0
    authority_senders: dict[str, int] = dataclasses.field(default_factory=dict)

    def threshold(self) -> int:
        return {"notice": 3, "org": 3, "community": 5, "social": 5, "test": 3}.get(self.role, 5)


@dataclasses.dataclass
class UserProfile:
    grade: str = ""
    college: str = ""
    class_name: str = ""
    roles: tuple[str, ...] = ()
    organizations: tuple[str, ...] = ()
    courses: tuple[str, ...] = ()
    confirmed_flags: tuple[str, ...] = ()  # 例如「已通过初选」「参加过培训」


@dataclasses.dataclass
class Features:
    kind: str = "chat"
    score: int = 0
    structured: bool = False
    has_action: bool = False
    has_audience: bool = False
    has_deadline: bool = False
    authority: bool = False
    attachment_only: bool = False
    filename_notice: bool = False
    at_all: bool = False
    filename: str = ""
    reasons: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Deadline:
    value: dt.datetime | None = None
    kind: str = ""                # submit / register / feedback / attend / unknown
    text: str = ""
    precision: str = "unknown"    # minute / day / unknown
    unresolved: str = ""          # 「下次党课开始前」这类无法落地的表达


@dataclasses.dataclass
class Event:
    event_id: str
    category: str
    title: str
    action: str
    audience: list[str] = dataclasses.field(default_factory=list)
    eligibility: list[str] = dataclasses.field(default_factory=list)
    eligibility_strict: bool = False
    action_class: str = "info"    # mandatory / optional / info / unknown
    relevance: str = "unknown"    # related / unrelated / unknown
    deadline: Deadline = dataclasses.field(default_factory=Deadline)
    event_start: dt.datetime | None = None
    event_start_text: str = ""
    venue: str = ""
    status: str = "active"        # active / updated / cancelled
    updates: list[str] = dataclasses.field(default_factory=list)
    source_ids: list[str] = dataclasses.field(default_factory=list)
    groups: list[str] = dataclasses.field(default_factory=list)
    senders: list[str] = dataclasses.field(default_factory=list)
    first_ts: str = ""
    last_ts: str = ""
    evidence: str = ""
    confidence: float = 0.5
    needs_review: bool = False
    notice_kind: str = ""
    signature: str = ""
    topic: str = ""
    week: str = ""
    priority: int = 0
    reasons: list[str] = dataclasses.field(default_factory=list)
    content: str = ""
    issuer: str = ""
    materials: list[str] = dataclasses.field(default_factory=list)
    links: list[str] = dataclasses.field(default_factory=list)
    attachments: list[str] = dataclasses.field(default_factory=list)
    at_all: bool = False


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------


def parse_ts(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def _minutes_between(left: str, right: str) -> float | None:
    first, second = parse_ts(left), parse_ts(right)
    if first is None or second is None:
        return None
    return abs((second - first).total_seconds()) / 60


def clean(text: str) -> str:
    body = str(text or "")
    body = body.replace("\u200b", "").replace("\xa0", " ")
    body = _EMOJI_RE.sub(" ", body)
    body = _MENTION_RE.sub(" ", body)
    body = re.sub(r"[ \t]+", " ", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def _strip_reply_prefix(text: str) -> str:
    """\u53bb\u6389 QQ \u56de\u590d\u7684\u300c[\u56de\u590d]\u300d\u524d\u7f00\uff0c\u53ea\u4fdd\u7559\u6b63\u6587\u3002"""
    body = str(text or "")
    while True:
        updated = re.sub(r"^\s*\[\u56de\u590d\]\s*", "", body)
        if updated == body:
            return body
        body = updated


def has_action_text(text: str) -> bool:
    """\u6587\u672c\u91cc\u6709\u6ca1\u6709\u8981\u52a8\u624b\u7684\u52a8\u4f5c\uff08\u8bcd\u8868 + \u300c\u4ea4/\u586b\u300d\u53e3\u8bed\u6b63\u5219\uff09\u3002"""
    body = str(text or "")
    return any(verb in body for verb in ACTION_VERBS) or bool(_HAND_IN_RE.search(body))


def has_task_text(text: str) -> bool:
    """\u6587\u672c\u91cc\u6709\u6ca1\u6709\u771f\u6b63\u8981\u7528\u6237\u4ea4/\u586b/\u529e\u7684\u4efb\u52a1\u52a8\u4f5c\u3002"""
    body = str(text or "")
    return any(verb in body for verb in TASK_VERBS) or bool(_HAND_IN_RE.search(body))


def has_hard_task_text(text: str) -> bool:
    body = str(text or "")
    return any(verb in body for verb in HARD_TASK_WORDS) or bool(_HAND_IN_RE.search(body))


_URL_HOST_RE = re.compile(r"^https?://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?(?:[/?#]|$)", re.I)


def extract_links(text: str) -> list[str]:
    found: list[str] = []
    for match in _URL_RE.finditer(str(text or "")):
        url = match.group(0)
        while url:
            trimmed = url.rstrip(".,;:!?)]}'\"@")
            if trimmed.endswith("[") or trimmed.count("[") > trimmed.count("]"):
                index = trimmed.rfind("[")
                trimmed = trimmed[:index] if index >= 0 else trimmed
                url = trimmed
                continue
            url = trimmed
            break
        if not url or not _URL_HOST_RE.match(url):
            continue
        if url not in found:
            found.append(url)
    return found[:5]


def _attachment_from_message(message: Mapping[str, Any], raw_text: str) -> str:
    for segment in message.get("segments") or ():
        if not isinstance(segment, Mapping):
            continue
        kind = str(segment.get("type") or "")
        if kind not in ("file", "image", "video", "record"):
            continue
        data = segment.get("data") if isinstance(segment.get("data"), Mapping) else {}
        candidate = (
            segment.get("file_name")
            or segment.get("name")
            or segment.get("file")
            or data.get("file_name")
            or data.get("file")
            or data.get("name")
            or segment.get("text")
            or ""
        )
        candidate = str(candidate or "").strip()
        if candidate and (kind != "file" or re.search(r"\.[A-Za-z0-9]{2,5}$", candidate)):
            return candidate[:160]
    match = _FILE_PLACEHOLDER_RE.search(str(raw_text or ""))
    return match.group(1).strip()[:160] if match else ""


def filename_is_notice(name: str) -> bool:
    """\u9644\u4ef6\u6587\u4ef6\u540d\u672c\u8eab\u662f\u4e0d\u662f\u4e00\u4efd\u901a\u77e5/\u516c\u793a/\u62a5\u540d\u8868\uff1b\u666e\u901a\u8d44\u6599\u3001\u8349\u7a3f\u3001\u5b89\u88c5\u5305\u4e0d\u7b97\u3002"""
    base = str(name or "").strip()
    if not base:
        return False
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base)
    base = re.sub(r"\.(?:apk|zip|rar|tar)\.\d+$", "", base, flags=re.I)
    if any(word in base for word in _ATTACHMENT_SKIP_WORDS) and not any(
        word in base for word in _ATTACHMENT_STRONG_WORDS
    ):
        return False
    return any(word in base for word in _ATTACHMENT_WORDS)


def _parse_grade_token(token: str) -> str:
    digits = re.sub(r"\D", "", str(token or ""))
    if not digits:
        return ""
    if len(digits) <= 2:
        digits = "20" + digits.zfill(2)
    return digits[-4:] + "\u7ea7"


def _expand_grade_range(match: re.Match[str]) -> list[str]:
    start = _parse_grade_token(match.group("a"))
    end = _parse_grade_token(match.group("b"))
    if not start or not end:
        return []
    first, last = int(start[:-1]), int(end[:-1])
    if first > last:
        first, last = last, first
    if last - first > 8:
        return [f"{first}\u7ea7", f"{last}\u7ea7"]
    return [f"{value}\u7ea7" for value in range(first, last + 1)]


def normalize(text: str) -> str:
    body = clean(text)
    body = re.sub(r"[【】\[\]（）()「」『』<>《》:：,，。；;!！?？、·—\-~～\s]", "", body)
    return body.lower()


def week_token(text: str) -> str:
    match = _WEEK_RE.search(text)
    if not match:
        return ""
    value = match.group("w")
    if not value.isdigit():
        value = str(_cn_number(value))
    return f"W{value}"


def event_week(text: str, ts: Any) -> str:
    explicit = week_token(text)
    if explicit:
        return explicit
    if re.search(r"本周|下周|这周|每周", str(text or "")):
        stamp = parse_ts(ts)
        if stamp is not None:
            iso = stamp.isocalendar()
            return f"{iso[0]}W{iso[1]:02d}"
    return ""


def _same_iso_week(left_ts: str, right_ts: str) -> bool:
    left, right = parse_ts(left_ts), parse_ts(right_ts)
    if left is None or right is None:
        return False
    return left.isocalendar()[:2] == right.isocalendar()[:2]


def _cn_number(token: str) -> int:
    table = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
             "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
             "十三": 13, "十四": 14, "十五": 15, "十六": 16}
    if token.isdigit():
        return int(token)
    return table.get(token, 0)


def _day_of_week(date: dt.datetime) -> int:
    return date.weekday()


def _nearest_weekday(base: dt.datetime, prefix: str, day_char: str) -> dt.datetime:
    target = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}[day_char]
    current = _day_of_week(base)
    delta = (target - current) % 7
    if prefix in ("下周", "下星期", "下礼拜"):
        delta += 7
    elif prefix in ("下下周",):
        delta += 14
    elif prefix in ("本周", "这周", "本星期", "这星期") and delta == 0:
        delta = 0
    elif not prefix and delta == 0 and base.hour >= 18:
        delta = 7
    return (base + dt.timedelta(days=delta)).replace(hour=0, minute=0, second=0, microsecond=0)


def _apply_clock(date: dt.datetime, merid: str, hour: int, minute: int) -> dt.datetime:
    if hour == 24:
        return (date + dt.timedelta(days=1)).replace(hour=0, minute=min(minute, 59), second=0, microsecond=0)
    if merid in ("下午", "傍晚", "晚上", "今晚", "明晚", "夜里", "夜间", "晚"):
        if hour < 12:
            hour += 12
        elif hour == 12:
            # 「今晚十二点」= 次日 0 点，不是中午 12 点。
            hour = 0
            date = date + dt.timedelta(days=1)
    if merid == "中午" and hour < 11:
        hour += 12
    if merid == "凌晨" and hour == 12:
        hour = 0
    return date.replace(hour=min(hour, 23), minute=min(minute, 59), second=0, microsecond=0)


def find_date(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    """在文本里找日期；返回（日期, 精度）。"""
    match = _DATE_CN_RE.search(text)
    if match:
        explicit_year = match.group("y") or match.group("y2")
        year = int(explicit_year or base.year)
        month = int(match.group("m") or match.group("m2") or 1)
        day = int(match.group("d") or match.group("d2") or 1)
        try:
            value = dt.datetime(year, month, day, tzinfo=TZ)
        except ValueError:
            return None, "unknown"
        if explicit_year and value < base - dt.timedelta(days=1) and year != base.year:
            # 「2025年10月」写在 2026 年 10 月的通知里通常是旧年份笔误，按消息年重算。
            try:
                value = value.replace(year=base.year)
            except ValueError:
                pass
        return value, "day"
    if re.search(r"今天|今晚|今日", text):
        return base.replace(hour=0, minute=0, second=0, microsecond=0), "day"
    if re.search(r"明天|明晚|明日", text):
        return (base + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0), "day"
    if "后天" in text:
        return (base + dt.timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0), "day"
    match = _WEEKDAY_RE.search(text)
    if match:
        return _nearest_weekday(base, match.group("prefix") or "", match.group("day")), "day"
    return None, "unknown"


def find_clock(text: str) -> tuple[int, int, str] | None:
    position = 0
    while True:
        match = _CLOCK_RE.search(text, position)
        if not match:
            return None
        before = text[max(0, match.start() - 14):match.start()]
        if re.search(r"(?:附件|活动|项目|阶段|步骤|流程|任务|第)\s*\d{1,2}\s*[:：]\s*$", before):
            position = match.start() + 1
            continue
        hour = _cn_number(match.group("h"))
        if not 0 <= hour <= 24:
            position = match.start() + 1
            continue
        minute = 30 if match.group("half") else int(match.group("m") or match.group("m2") or 0)
        return hour, minute, (match.group("merid") or "")


def _sentences(text: str) -> list[str]:
    return [item.strip(" ，、") for item in re.split(r"[。；;\n]", clean(text)) if item.strip(" ，、")]


def _deadline_kind(sentence: str) -> str:
    if re.search(r"报名|申请|选课|预约|登记|注册|申报", sentence):
        return "register"
    if re.search(r"反馈|意见|修改|更正|核对|确认|异议", sentence):
        return "feedback"
    if re.search(r"参加|出席|到场|集合|签到|开会|活动", sentence) and not re.search(
        r"提交|上交|交|填|缴|上传|完成", sentence
    ):
        return "attend"
    return "submit"


def _day_only_spans(sentence: str, base: dt.datetime) -> list[tuple[int, int, dt.datetime, str]]:
    """「21日前交」这种只写几号、没写月份的说法。"""
    spans: list[tuple[int, int, dt.datetime, str]] = []
    for match in _DAY_ONLY_RE.finditer(sentence):
        day = int(match.group("d"))
        if not 1 <= day <= 31:
            continue
        try:
            candidate = base.replace(day=day, hour=0, minute=0, second=0, microsecond=0)
        except ValueError:
            continue
        if candidate.date() < base.date() - dt.timedelta(days=2):
            month = base.month + 1
            year = base.year + (1 if month > 12 else 0)
            month = 1 if month > 12 else month
            try:
                candidate = candidate.replace(year=year, month=month)
            except ValueError:
                continue
        spans.append((match.start(), match.end(), candidate, "day"))
    return spans


def _deadline_marker_in(sentence: str) -> str:
    for word in DEADLINE_MARKERS:
        if word not in sentence:
            continue
        if word == "截至":
            if re.search(r"截至[^。；\n]{0,30}(?:情况|名单|结果|统计|公示)[^。；\n]{0,4}如下", sentence):
                continue
            if not re.search(r"截至[^。；\n]{0,20}(?:前|为止|截止|结束)", sentence) and not any(
                token in sentence for token in ("请于", "务必", "须于", "需于", "截止")
            ):
                continue
        return word
    if re.search(r"(?:\d|日|点|分|：|:)\s*前", sentence):
        return "前"
    return ""


def _range_end_date(sentence: str, match: re.Match[str], base: dt.datetime) -> dt.datetime | None:
    try:
        year1 = int(match.group("y1") or base.year)
        month1 = int(match.group("m1"))
        day1 = int(match.group("d1"))
        year2 = int(match.group("y2") or year1)
        month2 = int(match.group("m2") or month1)
        day2 = int(match.group("d2"))
        start = dt.datetime(year1, month1, day1, tzinfo=TZ)
        end = dt.datetime(year2, month2, day2, tzinfo=TZ)
        if end < start and not match.group("y2"):
            if not match.group("m2") and day2 < day1:
                month2 = month1 + 1
                year2 = year1 + (1 if month2 > 12 else 0)
                month2 = 1 if month2 > 12 else month2
            end = dt.datetime(year2, month2, day2, tzinfo=TZ)
        if end < start:
            end = end.replace(year=start.year + 1)
        if end < base - dt.timedelta(days=1) and (match.group("y2") or match.group("y1")):
            try:
                end = end.replace(year=end.year + 1)
            except ValueError:
                pass
        return end
    except ValueError:
        return None


def _date_spans(sentence: str, base: dt.datetime) -> list[tuple[int, int, dt.datetime, str]]:
    """找出句子里所有日期/时刻片段，返回（起, 止, 日期, 精度）。"""
    spans: list[tuple[int, int, dt.datetime, str]] = []
    ranges: list[tuple[int, int]] = []
    for match in _DATE_RANGE_RE.finditer(sentence):
        end_date = _range_end_date(sentence, match, base)
        if end_date is not None:
            ranges.append((match.start(), match.end()))
            spans.append((match.start(), match.end(), end_date, "day"))
    for pattern in (_DATE_CN_RE, _WEEKDAY_RE):
        for match in pattern.finditer(sentence):
            if any(start <= match.start() < end for start, end in ranges):
                continue
            if pattern is _WEEKDAY_RE and match.start() > 0 and sentence[match.start() - 1] in "（(":
                continue
            date, precision = find_date(match.group(0), base)
            if date is not None:
                spans.append((match.start(), match.end(), date, precision))
    if not spans:
        date, precision = find_date(sentence, base)
        if date is not None:
            token = next(
                (word for word in ("大后天", "后天", "明天", "明日", "明晚", "明早", "今天", "今日", "今晚", "今早") if word in sentence),
                "",
            )
            if token:
                start = sentence.find(token)
                spans.append((start, start + len(token), date, precision))
    if not spans and _deadline_marker_in(sentence):
        spans = _day_only_spans(sentence, base)
    return spans


def _infer_soft_deadline(body: str, base: dt.datetime) -> Deadline | None:
    """口语通知只写「今晚交心得」「明天下午四点交作业」时，把口语时间落成截止。"""
    tokens = (
        ("大后天", 3), ("后天", 2), ("明天", 1), ("明日", 1), ("明晚", 1), ("明早", 1),
        ("今天", 0), ("今日", 0), ("今晚", 0), ("今早", 0),
    )
    for sentence in _sentences(body):
        if any(word in sentence for word in ("示例", "参考方向", "模板", "例如")):
            continue
        if re.search(r"将于|开播|(?:活动|讲座|会议|比赛|班会)时间|报名时间[^。；\n]{0,12}(?:开始|开启)", sentence):
            continue
        if (
            re.search(r"(?:开启|开始)(?:正式)?(?:选课|报名|活动|上课|讲座|会议|培训|考试|班会|比赛|课程)", sentence)
            and not _deadline_marker_in(sentence)
        ):
            continue
        if not _INFER_TASK_RE.search(sentence):
            continue
        if re.search(r"开会|会议|讲座|党课|团课|上课|培训|班会|集合|参加|出席|到场", sentence) and not re.search(
            r"交|填|提交|上交|上传|发送|报名|缴费|缴纳|注册|预约|领取|打印|签字|盖章|确认", sentence
        ):
            continue
        day_offset: int | None = None
        for word, offset in tokens:
            if word in sentence:
                day_offset = offset
                break
        clock = find_clock(sentence)
        marker = _deadline_marker_in(sentence)
        if clock and day_offset is not None:
            hour, minute, merid = clock
            date = _apply_clock(
                base.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=day_offset),
                merid,
                hour,
                minute,
            )
            if hour == 24 and marker:
                date = date - dt.timedelta(minutes=1)
            return Deadline(date, _deadline_kind(sentence), sentence.strip()[:80], "minute")
        if clock and day_offset is None and marker:
            hour, minute, merid = clock
            moment = _apply_clock(
                base.replace(hour=0, minute=0, second=0, microsecond=0), merid, hour, minute
            )
            if moment < base:
                moment = moment + dt.timedelta(days=1)
            return Deadline(moment, _deadline_kind(sentence), sentence.strip()[:80], "minute")
        if day_offset is not None:
            date = (base + dt.timedelta(days=day_offset)).replace(hour=23, minute=59, second=0, microsecond=0)
            return Deadline(date, _deadline_kind(sentence), sentence.strip()[:80], "day")
    return None


def extract_deadline(text: str, base: dt.datetime) -> Deadline:
    """抽取截止时间；认「日期/时刻附近有截止词」，也认口语里的「今晚交作业」。"""
    body = clean(text)
    if not body or re.fullmatch(r"\[(?:文件|图片|视频|语音|合并转发)[^\]]*\]", body.strip()):
        return Deadline()
    rel = _REL_HOURS_RE.search(body)
    if rel and re.search(r"(?:内|以内)", body):
        rel_sentence = next((s for s in _sentences(body) if rel.group(0) in s), body)
        task_context = bool(re.search(r"(?:请于|务必于|须于|需于|截止|之前|以前|最晚)", rel_sentence))
        submit_context = bool(re.search(r"反馈|提交|填写|上交|交|完成", rel_sentence))
        bad_context = bool(re.search(r"开始前|成功后|逾期|黑名单|资格|报名后", rel_sentence))
        if task_context or (submit_context and not bad_context):
            hours = int(rel.group("n"))
            moment = base + dt.timedelta(hours=hours)
            return Deadline(moment, "feedback" if "反馈" in body else "submit", rel.group(0), "minute")

    # 「下次党课开始前」「活动开始前」这类相对事件时间。
    if re.search(r"(?:下次|活动|会议|党课|课程|上课|开班|培训)[^。；\n]{0,10}(?:开始|前)", body) and not re.search(r"\d", body):
        return Deadline(None, "submit", "以活动开始时间为准", "unknown", "相对事件时间，未给出绝对时刻")

    candidates: list[Deadline] = []
    for sentence in _sentences(body):
        if any(word in sentence for word in ("示例", "参考方向", "模板", "例如")):
            continue
        if re.search(
            r"(?:报名时间|活动时间|选课时间)[^。；\n]{0,20}(?:开始|开启|开始于|起)\s*[。；]?\s*$",
            sentence,
        ) and not re.search(r"截止|之前|以前|前|最晚|不晚于", sentence):
            continue
        if (
            re.search(r"(?:开启|开始)(?:正式)?选课|(?:正式)?选课[^，。；\n]{0,4}(?:开始|开启)", sentence)
            and not re.search(r"截止|截至|之前|以前|最晚|不晚于|不迟于|前报名|前选课|前完成|前提交", sentence)
        ):
            continue
        sentence_marker = ""
        if (
            _DATE_RANGE_RE.search(sentence)
            and re.search(r"(?:报名|申请|预约|登记|选课)时间", sentence)
        ):
            sentence_marker = "报名时间"
        spans = _date_spans(sentence, base)
        if not spans:
            clock = find_clock(sentence)
            marker = _deadline_marker_in(sentence)
            if clock and marker:
                hour, minute, merid = clock
                date = _apply_clock(base.replace(hour=0, minute=0, second=0, microsecond=0), merid, hour, minute)
                if hour == 24:
                    date = date - dt.timedelta(minutes=1)
                candidates.append(Deadline(date, _deadline_kind(sentence), sentence.strip()[:80], "minute"))
            continue
        ordered_spans = sorted(spans, key=lambda item: item[0])
        for span_index, (start, end, date, precision) in enumerate(ordered_spans):
            left = max(0, start - 36)
            right = min(len(sentence), end + 36)
            if span_index > 0:
                left = max(left, ordered_spans[span_index - 1][1])
            if span_index + 1 < len(ordered_spans):
                next_start = ordered_spans[span_index + 1][0]
                right = min(right, next_start)
                between = sentence[end:right]
                cut_pos = max((between.rfind(ch) for ch in "，,；;"), default=-1)
                if cut_pos >= 0:
                    right = end + cut_pos
            window = sentence[left:right]
            marker = _deadline_marker_in(window) or sentence_marker
            if not marker:
                continue
            # 「下次党课开始前」这类笼统说法不当作具体时刻。
            if re.search(r"下次[^，。；]{0,8}开始前", window):
                candidates.append(Deadline(None, "submit", window.strip()[:80], "unknown", "相对事件时间，未给出绝对时刻"))
                continue
            # 「活动时间：」「将于」这类是开始时间，不是截止。
            clock = find_clock(window)
            if clock:
                hour, minute, merid = clock
                if hour == 24:
                    day_base = date.replace(hour=0, minute=0, second=0, microsecond=0)
                    if any(word in window for word in ("前", "之前", "以前", "截止", "截至", "最晚", "不晚于", "不迟于")):
                        date = day_base + dt.timedelta(days=1) - dt.timedelta(minutes=1)
                    else:
                        date = _apply_clock(day_base, merid, hour, minute)
                else:
                    date = _apply_clock(date, merid, hour, minute)
                precision = "minute"
            else:
                date = date.replace(hour=23, minute=59)
                precision = "day"
            candidates.append(Deadline(date, _deadline_kind(window), window.strip()[:80], precision))
    if not candidates:
        inferred = _infer_soft_deadline(body, base)
        if inferred is not None:
            return inferred
        return Deadline()
    # 多个候选时取最早的「非活动开始」时间。
    candidates.sort(key=lambda item: item.value or dt.datetime.max.replace(tzinfo=TZ))
    return candidates[0]


def extract_moment(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    """聊天场景的直接时间点：只要句子里有「明天下午3点」就认，不要求截止词。

    与 extract_deadline 的区别：后者专给群通知做截止识别，必须出现
    「截止 / 之前 / 前提交」等标记，否则宁可返回空；聊天里的
    「提醒我明天下午3点交材料」本身就是一个明确的提醒时刻。

    返回（时刻，命中语句）。只有日期没有时刻时按当天 09:00。
    """
    body = clean(text)
    for sentence in _sentences(body):
        date, _ = find_date(sentence, base)
        if date is None:
            continue
        clock = find_clock(sentence)
        if clock:
            hour, minute, merid = clock
            return _apply_clock(date, merid, hour, minute), sentence.strip()[:80]
        return date.replace(hour=9, minute=0), sentence.strip()[:80]
    # 只有时刻没有日期（「下午3点提醒我」）：取今天，已过则顺延一天。
    clock = find_clock(body)
    if clock:
        hour, minute, merid = clock
        moment = _apply_clock(base.replace(hour=0, minute=0, second=0, microsecond=0), merid, hour, minute)
        if moment <= base:
            moment += dt.timedelta(days=1)
        return moment, body.strip()[:80]
    return None, ""


_START_LABEL_RE = re.compile(
    r"(?:活动|会议|讲座|考试|测试|比赛|面试|答辩|上课|培训|班会|集合|体检|接种|返校|报到)时间|"
    r"开始时间|将于|定于|举行|举办|召开|开播|开启|开始|返校时间|报到时间|上课时间|集合时间"
)
_START_FORBIDDEN_RE = re.compile(
    r"截止|截至|缴纳|缴费|报名|提交|反馈|销假|延期|延长|期限|志愿时长|工作地点"
)
_CLOCK_LINE_RE = re.compile(r"^\s*\d{1,2}\s*[:：]\s*\d{2}")
_TIME_LABEL_ONLY_RE = re.compile(
    r"^(?:活动|会议|讲座|考试|测试|比赛|面试|答辩|上课|培训|班会|集合|体检|接种|报名|截止|缴纳|缴费|"
    r"提交|反馈|销假|返校|报到|工作|志愿)?\s*时间\s*[:：]?\s*$"
)


def _event_start_units(text: str) -> list[str]:
    body = clean(text).replace("\r", "\n")
    raw_lines = [line.strip() for line in body.splitlines() if line.strip()]
    units: list[str] = []
    index = 0
    while index < len(raw_lines):
        line = raw_lines[index]
        bare = _LEAD_NOISE_RE.sub("", line)
        bare = _EMOJI_RE.sub("", bare).strip()
        if _TIME_LABEL_ONLY_RE.match(bare) and index + 1 < len(raw_lines):
            combined = f"{bare} {raw_lines[index + 1].strip()}"
            consumed = 2
            if index + 2 < len(raw_lines):
                next_line = raw_lines[index + 2].strip()
                has_date_first = bool(_DATE_CN_RE.search(raw_lines[index + 1]))
                if _CLOCK_LINE_RE.match(next_line) and (not has_date_first or not find_clock(raw_lines[index + 1])):
                    combined += " " + next_line
                    consumed = 3
            units.append(combined)
            index += consumed
            continue
        if (
            _DATE_CN_RE.search(line)
            and not find_clock(line)
            and index + 1 < len(raw_lines)
            and _CLOCK_LINE_RE.match(raw_lines[index + 1])
        ):
            units.append(line + " " + raw_lines[index + 1].strip())
            index += 2
            continue
        units.append(line)
        index += 1
    return units


def extract_event_start(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    for unit in _event_start_units(text):
        if _START_FORBIDDEN_RE.search(unit):
            continue
        bare_line = _EMOJI_RE.sub("", _LEAD_NOISE_RE.sub("", unit)).strip()
        has_label = bool(_START_LABEL_RE.search(unit))
        if re.match(r"^时间\s*[:：]", bare_line):
            has_label = True
        if not has_label:
            continue
        matches: list[tuple[int, re.Match[str], str]] = []
        for pattern in (_DATE_CN_RE, _WEEKDAY_RE):
            for match in pattern.finditer(unit):
                matches.append((match.start(), match, match.group(0)))
        if not matches:
            date, _ = find_date(unit, base)
            if date is not None and not re.search(r"前|之前|以前|截止|截至|最晚|不晚于|不迟于", unit):
                return date, unit.strip()[:80]
            continue
        matches.sort(key=lambda item: item[0])
        for _, match, token in matches:
            before = unit[max(0, match.start() - 34):match.start()]
            after = unit[match.end():match.end() + 20]
            if re.search(r"截止|截至|之前|以前|前提交|前交|前完成|前填|最晚|不晚于|不迟于|前开始|前集合", after):
                continue
            if re.search(r"截止|截至|缴纳|缴费|报名|提交|反馈|销假|延期|期限", before):
                continue
            date, _ = find_date(token, base)
            if date is None:
                continue
            clock = find_clock(unit[match.start():match.end() + 28]) or find_clock(unit)
            if clock:
                if clock[0] == 24:
                    date = _apply_clock(date, clock[2], 23, 59)
                else:
                    date = _apply_clock(date, clock[2], clock[0], clock[1])
            return date, unit.strip()[:80]
    return None, ""


_VENUE_LABEL_RE = re.compile(
    r"(?:活动|讲座|会议|上课|培训|提交|工作|测试|体检|报到|集合|考试|面试|宣讲|笔试|答辩)?"
    r"(?:地点|地址|教室|会场)[:：]\s*([^\n。；]{2,60})"
)
_VENUE_TRIGGER_RE = re.compile(r"(?:在(?![存现正校实])|交于|交至|提交至|交到|送到|集合于|位于|前往)")
_VENUE_SUFFIX_END_RE = re.compile(
    r"(?:楼(?:下|上|前|后|门口)?|会议室|报告厅|教室|宣讲室|桌面处|室|厅|馆|场|校区|礼堂|中心|广场|操场|体育馆|食堂|大活|门口|前台)$"
)
_VENUE_SUFFIX_ANY_RE = re.compile(
    r"楼(?:下|上|前|后|门口)?|会议室|报告厅|教室|宣讲室|桌面处|室|厅|馆|场|校区|礼堂|中心|广场|操场|体育馆|食堂|大活|门口|前台"
)
_VENUE_BAD_RE = re.compile(
    r"@|https?://|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+|"
    r"(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*[日号]?|(?<![0-9A-Za-z])\d{1,2}\s*日|"
    r"\d{1,2}\s*[:：]\s*\d{2}|时间|前提交|截止|填写|问卷|班会|查寝|范围|检查|邮箱|电话|QQ群|群号|线上会议号"
)


def _venue_clean(value: str) -> str:
    text = re.sub(r"[\x00-\x1f]+", " ", str(value or ""))
    text = text.replace("\u200b", "").strip(" ，、。；;:：!！?？~～\t\r\n")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _venue_valid(value: str) -> bool:
    if not value or len(value) < 2 or len(value) > 40:
        return False
    if _VENUE_BAD_RE.search(value):
        return False
    return True


def extract_venue(text: str) -> str:
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    body = clean(raw)
    for match in _VENUE_LABEL_RE.finditer(body):
        value = _venue_clean(match.group(1))
        if not _venue_valid(value):
            continue
        if value.lower().startswith("http") or "@" in value:
            continue
        return value[:40]
    for match in _VENUE_TRIGGER_RE.finditer(body):
        tail = body[match.end():match.end() + 40]
        value = _venue_clean(re.split(r"[，,。；;\n]", tail)[0])
        value = re.sub(r"(?:召开|举行|举办|上课|集合|体检|考试|培训|开会|开展|进行|领取|办理|发放).*$", "", value).strip()
        if not _venue_valid(value):
            continue
        if not _VENUE_SUFFIX_END_RE.search(value):
            found = _VENUE_SUFFIX_ANY_RE.search(value)
            if not found:
                continue
            value = value[:found.end()].strip()
        if _venue_valid(value):
            return value[:40]
    for word in ("腾讯会议", "线上直播", "线上开展", "线上线下", "学习通", "钉钉直播", "雨课堂"):
        if word in body:
            return word
    return ""


def _extract_grades_from_text(text: str) -> list[str]:
    """把「24—26级」「24、25、26级」「2024级」统一展开成 2024级 这种规范写法。"""
    found: list[str] = []
    spans: list[tuple[int, int]] = []

    def add(grade: str) -> None:
        if grade and grade not in found:
            found.append(grade)

    for match in _GRADE_RANGE_RE.finditer(text):
        start = _parse_grade_token(match.group("a"))
        end = _parse_grade_token(match.group("b"))
        spans.append((match.start(), match.end()))
        if not start or not end:
            continue
        first, last = int(start[:-1]), int(end[:-1])
        if first > last:
            first, last = last, first
        if last - first > 8:
            add(start)
            add(end)
            continue
        for value in range(first, last + 1):
            add(f"{value}级")
    for match in _GRADE_LIST_RE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        spans.append((match.start(), match.end()))
        for token in re.findall(r"(?:20)?\d{2}", match.group("seq")):
            add(_parse_grade_token(token))
    for match in _GRADE_RE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        add(_parse_grade_token(match.group(0)))
    return found


_ORG_NOISE_RE = re.compile(
    r"上报|通知|要求|统计|收集|填写|提交|转发|发布|安排|工作|信息|活动|相关|文件|精神|"
    r"组织|主办|承办|规定|同学|学生|团员|班级|年级|全体|各位|面向|报至|交至|发给|学院通知"
)
_ORG_LEAD_CUE_RE = re.compile(
    r"(?:面向|对象|范围|招募|仅限|限|参加人员|参与人员|报名对象|适用|服务对象|测试对象|活动对象)"
    r"[^。；\n]{0,12}$"
)


def _org_match_allowed(scope: str, match: re.Match[str]) -> bool:
    value = match.group(0)
    if _ORG_NOISE_RE.search(value):
        return False
    before = scope[max(0, match.start() - 18):match.start()]
    return bool(_ORG_LEAD_CUE_RE.search(before)) or bool(re.search(r"(?:面向|对象)[:：\s]*$", before))


def _role_match_allowed(scope: str, match: re.Match[str]) -> bool:
    word = match.group(0)
    start, end = match.span()
    clause_start = max(scope.rfind(ch, 0, start) for ch in "，,。；;\n：:") + 1
    before_clause = scope[clause_start:start]
    before = scope[max(0, start - 14):start]
    after = scope[end:end + 10]
    if re.search(r"特邀|邀请到?|主讲|授课|导师|指导|由|采访|致敬|带领|联系|咨询|来自|嘉宾|化身", before_clause):
        return False
    if word in ("老师", "教师", "部长", "副部长", "校友", "评委", "主持人", "负责同志"):
        if not re.search(r"(?:各位|请各?|面向|全体|所有|欢迎|每|各|对象[:：]?|招募|给)[^，。；\n]{0,6}$", before):
            return False
    if word == "志愿者" and re.search(r"招募[^，。；\n]{0,12}$", before):
        return False
    if word == "毕业生" and (before.endswith("高校") or after.startswith("就业")):
        return False
    address = (
        bool(re.search(r"(?:各位|请|面向|对象|主体|招募|全体|所有|欢迎|每|各|给|仅限|限|通知到位)[^，。；：:\n]{0,8}$", before))
        or bool(after.startswith(("：", ":")))
        or bool(re.match(r"^[，,、\s]*(?:同学|们|大大)", after))
    )
    if not address:
        line_start = scope.rfind("\n", 0, start) + 1
        line_end = scope.find("\n", start)
        line = scope[line_start: line_end if line_end != -1 else len(scope)]
        if re.search(r"(?:对象|主体|面向|招募)\s*[:：]", line):
            address = True
    return address


def extract_audience(text: str) -> list[str]:
    raw = str(text or "")
    body = _strip_reply_prefix(clean(raw))
    lines = body.splitlines()
    sentences = [
        sentence for sentence in _sentences(body)
        if not re.fullmatch(r"【[^】]{2,80}】\s*[:：]?", sentence.strip())
    ]
    parts: list[str] = []
    has_cue = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if re.fullmatch(r"【[^】]{2,80}】\s*[:：]?", stripped):
            continue
        cue_colon = re.search(
            r"(?:对象|主体|面向|适用|参加人员|参与人员|招募对象|范围|参会人员|参加对象|服务对象|报名对象|"
            r"评教主体|测评对象|参赛对象|参与对象|培训对象|活动对象)[:：]",
            line,
        )
        cue_tail = re.search(
            r"(?:招募对象|参加对象|报名对象|测试对象|活动对象|面向对象|服务对象|范围|测评对象|参赛对象|"
            r"参与对象|培训对象|评教主体|对象|主体)\s*[：:]?\s*$",
            stripped,
        )
        if cue_colon:
            parts.append(line)
            has_cue = True
        elif cue_tail:
            has_cue = True
            parts.append(line)
            if index + 1 < len(lines) and lines[index + 1].strip():
                parts.append(lines[index + 1])
    parts.extend(sentences[:2])
    forced_generic: list[str] = []
    for sentence in sentences:
        match = re.search(r"现?面向(大家|同学们?|全体|全校|所有)", sentence)
        if not match:
            continue
        if sentence not in parts:
            parts.append(sentence)
        has_cue = True
        forced_generic.append(match.group(1))
    if not has_cue:
        for sentence in sentences[2:]:
            if re.match(r"^(?:请|麻烦|面向|各位|全体|所有|每|各|仅限|限|招募|欢迎)", sentence) and re.search(
                r"同学|学生|学员|团员|党员|成员|老师|同志|干事|部长|新生|毕业生|志愿者|师生|大家|全体|本科生|研究生|专科生",
                sentence,
            ):
                parts.append(sentence)
    scope = "\n".join(parts) or body
    scope = re.sub(r"@(?:全体成员|all\b|所有人)", " ", scope, flags=re.I)
    found: list[str] = []

    def add(value: str) -> None:
        value = str(value or "").strip()
        if value and value not in found:
            found.append(value)

    for grade in _extract_grades_from_text(scope):
        add(grade)
    for kind, pattern in _AUDIENCE_PATTERNS:
        if kind in ("grade_range", "grade"):
            continue
        for match in pattern.finditer(scope):
            value = match.group(0).strip()
            if value == "毕业生":
                before = scope[max(0, match.start() - 4):match.start()]
                after = scope[match.end():match.end() + 2]
                if before.endswith("高校") or after.startswith("就业"):
                    continue
            if kind == "org" and not _org_match_allowed(scope, match):
                continue
            if kind == "role" and not _role_match_allowed(scope, match):
                continue
            if kind == "class":
                add(re.sub(r"\s+", "", value))
                continue
            add(value)
    for value in forced_generic:
        add(value)
    if re.search(
        r"(?:转发|通知到位|传达到|告知|提醒)[^。；\n]{0,18}(?:班级同学|班群|各班群|同学们)",
        body,
    ) or re.search(r"(?:班级同学|班群)[^。；\n]{0,8}(?:知悉|查看|了解)", body):
        add("班级同学")
    if not found and re.search(r"@(?:全体成员|all\b|所有人)", raw, re.I):
        add("全体成员")
    return found[:10]


def extract_eligibility(text: str) -> list[str]:
    body = clean(text)
    result: list[str] = []
    noise = re.compile(
        r"填写|提交|上传|发送|扫描|打印|报名链接|@|https?://|致电|咨询|电话|"
        r"\d{1,2}\s*月|\d{1,2}\s*日|"
        r"^(?:如下|通知|详见|参考|相关|以下|见附|另行|：|:)"
    )
    for match in _REQUIREMENT_RE.finditer(body):
        value = match.group(1).strip(" ，、。：:")
        value = re.sub(r"^[\d️⃣①-⑳\s.、）)]+", "", value).strip()
        value = re.split(r"[，,；;]", value)[0].strip(" ，、。：:")
        if not (2 <= len(value) <= 50) or noise.search(value):
            continue
        if value.startswith(("要", "的", "及", "并", "其", "和", "或", "是", "为", "可", "需", "须")):
            continue
        if value not in result:
            result.append(value)
    for phrase in (
        "已通过初选", "通过初选", "参加过培训", "完成相关培训",
        "限男生", "限女生", "中共党员", "党员优先", "有经验者优先",
        "获奖经历", "获奖证书",
    ):
        if phrase in body and phrase not in result:
            result.append(phrase)
    return result[:5]


def extract_materials(text: str) -> list[str]:
    """需携带/自备的物品与明确列出的准备材料。"""
    body = clean(text)
    found: list[str] = []

    def add_piece(piece: str) -> None:
        piece = piece.strip(" ，、。；;：:]】")
        piece = re.sub(r"[（(][^（()）)]{0,24}[）)]\s*$", "", piece).strip(" ，、。；;：:]】")
        piece = piece.strip(" ，、。；;：:）)]】")
        piece = re.sub(r"^(?:准备|附上)?\s*[：:]+", "", piece).strip(" ，、。；;：:")
        if not piece or piece in ("它们", "这些", "那些", "以下", "如下", "上述", "的材料如下"):
            return
        if piece.startswith(("它们", "这些", "那些", "以下", "如下", "上述")):
            return
        if re.match(r"^(?:是|以|为)", piece):
            return
        if 2 <= len(piece) <= 24 and piece not in found:
            found.append(piece)

    list_marker = re.search(r"准备[^。；\n]{0,12}材料[^。；\n]{0,10}如下", body)
    if list_marker:
        tail = body[list_marker.end(): list_marker.end() + 360]
        tail = re.split(r"⚠️|注意[:：]|✨|请各位|请同学", tail)[0]
        for line in tail.splitlines():
            match = re.match(r"^\s*\d{1,2}\s*[、.．]?\s*([^\n；;]+)", line)
            if match:
                add_piece(match.group(1))

    pattern = re.compile(
        r"(?P<trigger>携带|带上|带好|自备|需带|请带|准备|附上)[：:]?\s*([^，,。；\n]{2,40})"
    )
    bad_soft = re.compile(r"检查|填写|提交|申请(?!表)|通知|礼品|完备|扫描|动员|考研")
    for match in pattern.finditer(body):
        trigger = match.group("trigger")
        value = match.group(2).strip(" ，、。：:")
        sentence_start = max(body.rfind(ch, 0, match.start()) for ch in "。；;\n") + 1
        sentence = body[sentence_start:match.end() + 12]
        if trigger in ("准备", "附上"):
            if not re.match(r"^(?:好)?\s*(?:相关)?\s*(?:材料|证件|物品|表格|文件|证明|表)", value):
                continue
            if bad_soft.search(sentence):
                continue
        if re.match(r"^(?:材料|物品|证件|表格)[是以为]", value):
            continue
        value = re.sub(r"^(?:好|以下材料|以下物品|以下证件|材料|物品|证件)[：:]?", "", value).strip()
        if not value or value in ("它们", "这些", "那些", "以下", "如下", "上述"):
            continue
        for piece in re.split(r"[、，,]", value):
            add_piece(piece)

    for match in re.finditer(
        r"((?:纸质|电子版|原件|复印件)[\u4e00-\u9fffA-Za-z0-9]{0,10}(?:申请表|登记表|报名表|承诺书|证明|表格?|材料))",
        body,
    ):
        add_piece(match.group(1))
    return found[:5]


def _strict_eligibility(text: str, eligibility: Sequence[str]) -> bool:
    """资格条件会不会直接决定「我能不能参加」；偏好、泛化要求、微专业不算门槛。"""
    def drop_soft(value: str) -> str:
        cleaned = re.sub(r"[^，,。；;\n]{0,14}优先(?:考虑)?", "", str(value or ""))
        cleaned = re.sub(
            r"(?:专业|经验|年龄|年级|学历|性别|名额)?\s*不限|不限\s*(?:专业|经验|年龄|年级|学历|性别)|"
            r"无\s*(?:相关)?经验|(?:无需|不需要|无)\s*(?:相关)?经验(?:要求)?|无需经验|"
            r"每人限[^，,。；;\n]{0,16}|报完即止|报名期限|微专业|限额\s*\d+\s*人?|"
            r"仅限\s*(?:pc|电脑|线上|手机|现场|平台|系统|网络|微信)(?:端)?",
            "",
            cleaned,
            flags=re.I,
        )
        return re.sub(r"欢迎[^，,。；;\n]{0,16}", "", cleaned)

    joined = drop_soft(" ".join(eligibility))
    body = drop_soft(text)
    hard = re.compile(
        r"仅限|限男|限女|只限|限(?:中共)?党员|限(?:共青团)?团员|专业对口|教师资格|教资|"
        r"须持[^，,。；;\n]{0,8}证|需持[^，,。；;\n]{0,8}证|持证上岗|需持证|持有[^，,。；;\n]{0,8}证书|"
        r"名额有限|限额\s*\d+|限\s*\d+\s*人|年龄限|学历要求|本科及以上|硕士及以上|"
        r"英语[四六]级|计算机[二三四]级|专业前\s*\d+%|扎实[^，,。；;\n]{0,8}功底|功底扎实|"
        r"限[^，,。；;\n]{0,6}专业|限[^，,。；;\n]{0,6}年级",
        re.I,
    )
    return bool(hard.search(joined) or hard.search(body))


def _issuer_name(raw: str) -> str:
    candidate = re.sub(r"^(?:转发?|关于转发)\s*", "", str(raw or "").strip())
    candidate = candidate.strip(" ：:，,。；;")
    if not candidate or len(candidate) > 16:
        return ""
    if re.search(r"关于|举办|办理|俱乐部|活动|通知|面试|比赛|方案|招募|培训|讲座|大赛|评选|工作|会议", candidate):
        return ""
    if not re.search(r"(?:部|处|办|中心|团委|学生会|学院|协会|社团|委员会|支队|大队|教研室|工作组)$", candidate):
        return ""
    return candidate


def extract_issuer(text: str) -> str:
    """发布方：优先取开头的「XX部：」或落款里的机构名。"""
    body = clean(text)
    match = re.match(r"^(?:转发?|关于转发)?\s*([\u4e00-\u9fff]{2,14})[:：]", body)
    if match:
        name = _issuer_name(match.group(1))
        if name:
            return name
    for match in re.finditer(r"【([^】]{2,24})】", body):
        name = _issuer_name(match.group(1))
        if name and not re.search(r"查寝|成绩|招募|权|迎新|班会", name):
            return name
    return ""


def category_of(text: str) -> str:
    body = clean(text)
    best = ("other", 0)
    for name, words in _CATEGORY_LEXICON:
        score = 0
        for word in words:
            if word in body:
                score += 2 if len(word) >= 3 else 1
        # 泛泛的「通知/安排」只在没有更具体类别时兜底。
        if name == "announcement":
            score = int(score * 0.6)
        if score > best[1]:
            best = (name, score)
    return best[0]


_LEAD_NOISE_RE = re.compile(
    r"^(?:\[回复\]\s*|\d{1,2}\s*[.、）)]\s*|[①-⑳]\s*|[⭐✅⏰📍❗️📌👉☀️✨🔗📅👥📢🌟♻️🔴🟢]+\s*)+"
)
_SALUTATION_RE = re.compile(
    r"^(?:各位|各位同学|同学们?|大家|同志|同志们|老师|亲爱的)[^，。！？\n]{0,14}(?:好|上午好|下午好|晚上好|大家好|你们好)[！!，,。~\s]*$"
)


def _trim_action(text: str, limit: int = 200) -> str:
    body = text.strip()
    if len(body) <= limit:
        return body
    protected = [(m.start(), m.end()) for m in re.finditer(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", body)]
    cut = limit
    for start, end in protected:
        if start < cut < end:
            cut = max(1, start)
            break
    head = body[:cut]
    for sep in ("。", "！", "？", "；", ";", "\n", "，", ","):
        index = head.rfind(sep)
        if index >= max(40, cut // 2):
            head = head[:index]
            break
    else:
        space = head.rfind(" ")
        if space >= max(40, cut // 2):
            head = head[:space]
    return head.strip(" ，,；;：:")[:limit]


def _clean_action(sentence: str) -> str:
    text = _strip_reply_prefix(str(sentence or "").strip(" ，、"))
    text = _PLACEHOLDER_INLINE_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", text)
    text = _LEAD_NOISE_RE.sub("", text).strip()
    text = re.sub(r"^[⭕•·\-—\s]+", "", text).strip()
    text = re.sub(r"^(?:各位同学|各位|同学们|大家|麻烦|请|务必|需要|须|需)[，,：:\s]*", "", text).strip()
    text = re.sub(r"@(?:全体成员|all\b|所有人)\s*", "", text, flags=re.I).strip()
    text = re.sub(r"^[）)】\]】>》.,，。;；:：、\s\-—]+", "", text).strip()
    text = re.sub(r"[，,\s]+$", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return _trim_action(text, 200)


_LABEL_ONLY_RE = re.compile(
    r"^[\d\s️⃣①-⑳]*(?:报名|最终材料上交|材料上交|补充)?"
    r"(?:截止时间|截止日期|通知|接种对象)[:：]?$"
)
_ACTION_SOFT_RE = re.compile(r"整理|保持|确保|注意|提醒|按时|准时|提前|准备|打扫|清理|卫生|安静|等候|遵守|配合|完成|参加|召开|举行|暂停")
_GREETING_LINE_RE = re.compile(
    r"^(?:各位|同学们?|大家|同志|同志们|老师|亲爱的)[^，。！？\n]{0,14}(?:好|上午好|下午好|晚上好|大家好|你们好)[！!，,。~\s]*$"
)


def action_of(text: str) -> str:
    """挑一句真正带动作的话，去掉称呼和客套；没有动作时回退到信息句。"""
    body = _strip_reply_prefix(clean(text))
    candidates: list[tuple[int, str]] = []
    fallback: list[tuple[int, str]] = []
    for sentence in re.split(r"[。；;\n]", body):
        sentence = sentence.strip(" ，、")
        if len(sentence) < 4:
            continue
        if _SALUTATION_RE.fullmatch(sentence) or _GREETING_LINE_RE.fullmatch(sentence):
            continue
        if re.fullmatch(r"【[^】]{2,80}】", sentence.strip()):
            continue
        bare = _LEAD_NOISE_RE.sub("", sentence).strip()
        if _LABEL_ONLY_RE.match(bare) or re.match(r"^[\d\s️⃣①-⑳]*接种对象[:：]", bare):
            continue
        if re.fullmatch(r"[\d\s️⃣①-⑳]*[^，。；\n]{1,16}[:：]", bare) and not re.search(
            r"请|务必|记得|尽快|提交|填写|报名|截止.*前", bare
        ):
            continue
        if re.match(r"^(?:各位|同学们?|大家|同志)[^，。！？]{0,8}[，。！？]$", sentence) and not any(
            word in sentence for word in ("请于", "务必于", "前提交", "前交", "前填写", "截止", "尽快", "记得")
        ):
            continue
        cleaned = _clean_action(sentence)
        if not cleaned:
            continue
        action_hit = has_action_text(sentence) or bool(
            re.search(r"请|务必|记得|尽快", sentence) and _ACTION_SOFT_RE.search(sentence)
        )
        info_hit = bool(re.search(r"将于|召开|举行|举办|暂停|调整|取消|地址|地点|会议室|报告厅|礼堂|广场|校区|线上", sentence))
        if not action_hit and not info_hit:
            continue
        if not action_hit and info_hit:
            fallback.append((len(cleaned), cleaned))
            continue
        score = 0
        if has_hard_task_text(sentence):
            score += 3
        if re.search(r"填写|提交|上交|交作业|交材料|交团费|交费|报名|缴费|缴纳|确认|上传|领取|签到|回复|接龙|绑定|收齐|填表|带上|带好|携带|发送|发到", sentence):
            score += 3
        if any(word in sentence for word in ("请于", "务必于", "前提交", "前交", "前填写", "截止", "截至")):
            score += 3
        if any(word in sentence for word in ("截止", "之前", "以前", "前完成", "前提交", "前交", "最晚", "不晚于")):
            score += 2
        if re.search(r"请|务必|记得|尽快", sentence) and _ACTION_SOFT_RE.search(sentence):
            score += 3
        if len(sentence) >= 20:
            score += 1
        if re.match(r"^(?:请)?各(?:体委|青委|组长|班长|学委|支书|纪委|生委)通知到位", sentence):
            score -= 4
        if re.search(r"检查人员|工作人员|检查组|督查", sentence) and "反馈" in sentence:
            score -= 5
        if re.search(r"召开|举行|举办|开讲|开始|开播|将于|定于", sentence) and not re.search(
            r"请|务必|记得|尽快|参加|报名|提交|填|交|扫码|预约|观看|携带|带上", sentence
        ):
            score -= 3
        candidates.append((score, cleaned))
    if candidates:
        candidates.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
        if candidates[0][0] > 0:
            return candidates[0][1]
    if fallback:
        fallback.sort(key=lambda item: item[0], reverse=True)
        return fallback[0][1]
    return ""


def is_attachment_only(message: Mapping[str, Any]) -> bool:
    raw = str(message.get("text") or "")
    segments = message.get("segments") or []
    placeholder = re.sub(r"\[(?:文件|图片|视频|语音|合并转发)(?:[:：][^\]]*)?\]", "", raw).strip()
    if segments:
        kinds = {str(segment.get("type") or "") for segment in segments if isinstance(segment, Mapping)}
        return bool(kinds) and kinds <= {"file", "image", "video", "record"} and len(placeholder) <= 20
    return bool(_FILE_PLACEHOLDER_RE.search(raw)) and len(placeholder) <= 20


def is_ack(text: str) -> bool:
    body = _strip_reply_prefix(clean(text))
    if not body:
        return True
    if len(body) <= 4 and body in ACK_ONLY:
        return True
    if re.fullmatch(r"@(?:全体成员|all|所有人)", body, re.I):
        return True
    return bool(re.fullmatch(r"[收到好的嗯哦啊哈6+\-—okOK明白知道了可以是的对！!。.~～\s]{1,10}", body))


def is_link_only(text: str) -> bool:
    body = clean(text)
    return bool(re.fullmatch(r"(?:【[^】]{0,20}】\s*)?https?://\S+", body)) or bool(
        re.fullmatch(r"https?://\S+", body)
    )


_RICH_SEGMENT_TYPES = frozenset({"image", "file", "video", "record", "voice", "card", "merge", "forward", "share", "music", "ark", "xml", "json"})


def _has_rich_media(segments: Any) -> bool:
    if not segments:
        return False
    if isinstance(segments, str):
        return any(f"'{kind}'" in segments or f'"{kind}"' in segments for kind in _RICH_SEGMENT_TYPES)
    for segment in segments:
        if isinstance(segment, Mapping) and str(segment.get("type") or "").lower() in _RICH_SEGMENT_TYPES:
            return True
    return False


def message_features(
    message: Mapping[str, Any],
    source: SourceProfile,
    user: UserProfile | None = None,
) -> Features:
    raw = str(message.get("text") or "")
    raw_clean = clean(raw)
    display = _strip_reply_prefix(raw_clean)
    ts = parse_ts(message.get("ts")) or dt.datetime.now(TZ)
    features = Features()
    sender = str(message.get("sender_name") or "")
    role = str(message.get("role") or "")
    features.at_all = bool(re.search(r"@(?:全体成员|all\b|所有人)", raw, re.I))
    filename = _attachment_from_message(message, raw)
    attachment = is_attachment_only(message)
    features.filename = filename
    features.attachment_only = attachment or (bool(filename) and not re.sub(r"\[[^\]]*\]", "", raw).strip())

    placeholder_body = re.sub(r"\[(?:文件|图片|视频|语音|合并转发|表情|卡片消息)[^\]]*\]", "", display).strip()
    if not placeholder_body and not filename:
        features.kind = "ack"
        features.score = 0
        return features
    if not re.sub(r"[\s@]", "", display) or re.fullmatch(r"@(?:全体成员|all|所有人)", display, re.I):
        features.kind = "ack"
        features.score = 0
        return features

    filename_notice = bool(filename) and filename_is_notice(filename)
    features.filename_notice = filename_notice
    caption = placeholder_body
    if filename and (not caption or len(caption) < 6):
        signal_text = filename
    elif filename_notice:
        signal_text = f"{caption} {filename}"
    else:
        signal_text = display or caption or filename

    features.authority = (
        (source.role in ("notice", "org", "test") and role in ("admin", "owner"))
        or sender in source.authority_senders
        or any(word in sender for word in ("老师", "辅导员", "班长", "学委", "学习委员", "支书", "主任", "部长"))
    )
    features.structured = any(marker in raw for marker in STRUCTURE_MARKERS) or bool(_NUMBERED_LINE_RE.search(raw))
    features.has_action = has_action_text(signal_text) or (
        filename_notice and any(word in filename for word in _ATTACHMENT_ACTION_WORDS)
    )
    features.has_audience = bool(extract_audience(signal_text)) or features.at_all or any(
        word in signal_text for word in ("全体成员", "各位同学", "全体同学", "所有人", "大家")
    )
    deadline = extract_deadline(signal_text, ts)
    features.has_deadline = bool(deadline.value) or bool(deadline.unresolved)

    if attachment and not caption and filename and not filename_notice:
        features.kind = "attachment"
        features.score = 0
        return features

    if features.structured:
        features.score += 2
        features.reasons.append("结构化通知")
    if features.has_action:
        features.score += 2
        features.reasons.append("有动作要求")
    if features.has_audience:
        features.score += 1
        features.reasons.append("有适用对象")
    if features.has_deadline:
        features.score += 2
        features.reasons.append("有时间约束")
    if features.authority:
        features.score += 1
        features.reasons.append("发送者有权威")
    if features.at_all:
        features.score += 1
        features.reasons.append("@全体成员")
    if len(signal_text) >= 60:
        features.score += 1
    if source.role in ("notice", "org", "test"):
        features.score += 1
    if _has_rich_media(message.get("segments")):
        features.score += 1
    if filename_notice:
        features.score += 4
        features.reasons.append("文件名是通知类")
    if features.has_action and any(word in signal_text for word in REMIND_WORDS):
        features.score += 1
        features.reasons.append("提醒/催办")

    if _is_cancel(signal_text):
        features.score += 1
        features.reasons.append("取消/停办通知")
    if is_ack(display):
        features.score -= 5
        features.kind = "ack"
    if features.attachment_only and not filename_notice and not features.has_action and not features.structured:
        features.score -= 2
    if display.rstrip().endswith(("?", "？")) and not features.has_action:
        features.score -= 2
        features.kind = "chat"
        return features
    if len(display) <= 8 and not features.has_action and not filename_notice:
        features.score -= 2
    if (
        len(display) <= 30
        and not features.has_deadline
        and not features.structured
        and not features.has_action
        and display.endswith(("哦", "了", "呢", "吧", "哈", "啦", "嘛", "呀"))
    ):
        features.score -= 2
    if source.role in ("social", "community") and not (
        features.authority
        or features.structured
        or (features.has_action and (features.has_audience or features.has_deadline))
    ):
        features.score -= 4

    strong_pair = (
        (features.has_action and (features.has_audience or features.has_deadline))
        or (features.has_deadline and (features.has_audience or features.structured))
        or (features.structured and features.has_action)
    )
    if filename_notice:
        passed = features.score >= 3
    elif source.role in ("community", "social"):
        # 技术/兴趣社群里的版本更新日志、刷机教程也会带编号和 @all，不能按通知群放行。
        passed = features.score >= source.threshold() and (
            features.authority
            or filename_notice
            or (features.has_deadline and (features.has_action or features.has_audience))
        )
    else:
        passed = features.score >= source.threshold() and (
            source.role in ("notice", "org", "test") or features.authority or strong_pair
        )
    if features.score <= 0 and features.attachment_only and not filename_notice:
        features.kind = "attachment"
    elif passed:
        length = len(caption) if filename else len(display)
        features.kind = "notice_fragment" if (features.attachment_only or length < 12) else "notice"
    else:
        features.kind = "chat"
    return features


# --------------------------------------------------------------------------
# 来源画像 / 个人画像
# --------------------------------------------------------------------------


def classify_source(group_id: str, name: str, messages: Sequence[Mapping[str, Any]]) -> SourceProfile:
    total = len(messages) or 1
    notice_hits = 0
    authority: dict[str, int] = {}
    for message in messages:
        raw = _strip_reply_prefix(str(message.get("text") or ""))
        text = clean(raw)
        filename = _attachment_from_message(message, raw)
        filename_notice = bool(filename) and filename_is_notice(filename)
        action = has_action_text(text) or (filename_notice and any(word in filename for word in _ATTACHMENT_ACTION_WORDS))
        if action and (
            any(marker in raw for marker in STRUCTURE_MARKERS)
            or bool(_NUMBERED_LINE_RE.search(raw))
            or extract_audience(text)
            or extract_deadline(text, dt.datetime.now(TZ)).value
            or filename_notice
        ):
            notice_hits += 1
        if str(message.get("role") or "") in ("admin", "owner"):
            sender = str(message.get("sender_name") or "")
            if sender:
                authority[sender] = authority.get(sender, 0) + 1
    prior = round(notice_hits / total, 3)
    notice_name = any(word in name for word in ("通知", "党校", "培训", "班级", "团员", "班会", "支部", "学院", "年级", "班群"))
    if "测试" in name:
        role = "test"
    elif total < 10:
        # 单条消息/小样本的「通知密度」没有统计意义：只认群名，其余先按社群处理。
        role = "notice" if notice_name else "community"
        prior = 0.0
    elif prior >= 0.15 or notice_name:
        role = "notice"
    elif prior >= 0.05:
        role = "org"
    else:
        # 低通知密度的一律按社群处理，必须靠权威发送者/结构化格式/完整通知要素才放行。
        role = "community"
    # 社区群的管理员只是群管理员，不是通知权威；只有通知/组织/测试群才记权威发送者。
    top = (
        dict(sorted(authority.items(), key=lambda pair: -pair[1])[:12])
        if role in ("notice", "org", "test")
        else {}
    )
    return SourceProfile(group_id=group_id, name=name, role=role, notice_prior=prior, message_count=len(messages), authority_senders=top)


def build_source_profiles(rows: Iterable[Mapping[str, Any]]) -> dict[str, SourceProfile]:
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("group_id") or ""), []).append(row)
    return {
        group_id: classify_source(group_id, str(items[0].get("group_name") or group_id), items)
        for group_id, items in grouped.items()
    }


_LEVEL_BY_GRADE = {1: "大一", 2: "大二", 3: "大三", 4: "大四", 5: "大五"}
_GENERIC_AUDIENCE = (
    "全体", "各位", "所有", "全体成员", "全体同学", "全体学生", "各位同学", "各位学员",
    "全体学员", "大家", "所有人", "本科生", "研究生", "专科生", "专升本", "学员",
    "同学们", "各班", "各班级", "全校", "全院", "师生", "全体教职工", "班级同学",
)
_ROLE_TOKENS = {
    "团员", "党员", "入党积极分子", "入党申请人", "发展对象", "预备党员", "正式党员",
    "团干部", "团支书", "团支部书记", "支书", "班长", "副班长", "学委", "学习委员",
    "体委", "体育委员", "纪委", "纪律委员", "生委", "生活委员", "心委", "心理委员",
    "宣委", "宣传委员", "组织委员", "青协委员", "文艺委员", "权益委员", "劳动委员",
    "寝室长", "班委", "班支委", "班委成员", "组长",
    "各组组长", "青委", "学员", "学生干部", "学生会干部", "干事", "部长", "副部长",
    "志愿者", "教职工", "班主任", "辅导员", "教师", "老师",
}


def _user_level(event: Event, user: UserProfile) -> str:
    grade = str(user.grade or "").strip()
    if not grade.isdigit():
        return ""
    stamp = parse_ts(event.first_ts)
    year = stamp.year if stamp else dt.datetime.now(TZ).year
    return _LEVEL_BY_GRADE.get(year - int(grade) + 1, "")


_AD_SIGNAL_PATTERNS = (
    r"成长教练", r"情绪压力专项", r"首考\s*\d+\s*分", r"扫码上车",
    r"前\s*\d+\s*名送", r"备考时间轴", r"不灌鸡汤", r"45天[^\n]{0,20}SOP",
)


def _is_marketing_ad(text: str, event: Event) -> bool:
    body = str(text or "")
    hits = sum(1 for pattern in _AD_SIGNAL_PATTERNS if re.search(pattern, body, re.I))
    if hits >= 2:
        return True
    if (
        "vip.chaojibiaoge.com" in body
        and re.search(r"报名链接|点击|扫码|领取", body)
        and not event.issuer
        and not event.audience
        and not event.deadline.value
    ):
        return True
    return False


def relevance_of(event: Event, user: UserProfile) -> tuple[str, list[str]]:
    reasons: list[str] = []
    audience_text = " ".join(event.audience)
    if not audience_text:
        # 群本身就是用户所在的班级/组织群，没写对象时按「群内通知」处理；
        # 但角色专属群（如「各体委」）不会走到这里，因为 audience 已抽出角色词。
        return "related", ["群内通知，未单独写明对象"]

    generic = any(phrase in audience_text for phrase in _GENERIC_AUDIENCE)
    evidence = f"{audience_text} {getattr(event, 'evidence', '')}"
    inclusive = any(
        word in evidence
        for word in (
            "高年级", "均可参加", "不限年级", "年级不限", "全校", "全院",
            "所有年级", "面向全体", "面向大家", "面向全校", "面向所有", "全体师生", "全校师生",
            "欢迎全校", "欢迎广大", "均可报名", "皆可", "重修", "补修", "老生", "有需求",
            "面向同学们", "面向所有", "面向大家", "面向全校", "面向全体",
        )
    )
    grades = set(re.findall(r"(20\d{2})级", audience_text))
    grade_matched = False
    if grades and user.grade:
        if user.grade in grades:
            reasons.append(f"年级匹配（{user.grade}级）")
            grade_matched = True
        elif inclusive:
            reasons.append("对象含高年级/感兴趣等开放条件")
        else:
            return "unrelated", [f"对象是 {'/'.join(sorted(grades))}，本人是 {user.grade} 级"]

    level = _user_level(event, user)
    levels = {word for word in ("大一", "大二", "大三", "大四", "大五") if word in audience_text}
    level_matched = False
    if levels and level:
        if level in levels:
            reasons.append(f"年级匹配（{level}）")
            level_matched = True
        elif inclusive:
            reasons.append("对象含高年级/感兴趣等开放条件")
        else:
            return "unrelated", [f"对象是 {'/'.join(sorted(levels))}，本人是 {level}"]

    if "新生" in audience_text and user.grade and not inclusive and not generic and not grade_matched and not level_matched:
        stamp = parse_ts(event.first_ts)
        year = stamp.year if stamp else dt.datetime.now(TZ).year
        freshman_grade = str(year - 1)
        if str(user.grade) != freshman_grade:
            return "unrelated", [f"对象是新生，本人是 {user.grade} 级"]

    college_tokens = [
        token for token in event.audience
        if token.endswith(("学院", "学部")) and len(token) <= 12 and not _ORG_NOISE_RE.search(token)
    ]
    if college_tokens and not generic:
        if user.college and any(token in user.college or user.college in token for token in college_tokens):
            reasons.append("学院匹配")
        elif user.college:
            return "unrelated", [f"对象是 {'/'.join(sorted(set(college_tokens)))}，本人属于 {user.college}"]

    mentioned_roles = {token for token in _ROLE_TOKENS if token in audience_text}
    # 「全体成员」等泛称常与角色词同现（如「各位青委」），泛称优先。
    if mentioned_roles and not generic:
        mine = set(user.roles)
        matched = mentioned_roles & mine
        if matched:
            reasons.append("身份匹配（%s）" % "、".join(sorted(matched)))
        else:
            return "unknown", ["对象是 %s，本人是否属于未确认" % "、".join(sorted(mentioned_roles))]

    if "已通过初选" in audience_text or "通过初选" in audience_text:
        if "通过初选" in user.confirmed_flags:
            reasons.append("已确认通过初选")
        else:
            return "unknown", ["是否通过初选未知"]

    class_tokens = [
        token for token in event.audience
        if re.search(r"班$", token) or re.fullmatch(r"[\u4e00-\u9fff]{1,6}\d{2,4}", token)
    ]
    if class_tokens and user.class_name and not generic:
        if any(token in user.class_name or user.class_name in token for token in class_tokens):
            reasons.append("班级匹配（%s）" % user.class_name)
        else:
            return "unrelated", [f"对象是 {'/'.join(class_tokens)}，本人属于 {user.class_name}"]
    if any(token.startswith("第") and token.endswith("组") for token in event.audience) and not generic:
        reasons.append("按组指定对象，需确认本人是否在组内")

    if generic:
        reasons.append("面向全体成员")
    if not reasons:
        reasons.append("对象与画像无冲突")
    return "related", reasons


# --------------------------------------------------------------------------
# 事件抽取
# --------------------------------------------------------------------------


def _event_id(*parts: str) -> str:
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:10]
    return "EV_" + digest


def _signature(event: Event, text: str) -> str:
    title = event.topic or event.title or normalize(action_of(text))[:24]
    core = normalize(title)[:40]
    return f"{event.category}|{core}|{event.week}"


_TITLE_PLACEHOLDER_RE = re.compile(
    r"^(?:相关(?:文件|链接|附件|通知|材料)|附件|文件|链接|"
    r"(?:腾讯文档|金山文档|WPS云文档)(?:\s*[|｜丨·]\s*(?:腾讯文档|金山文档|WPS云文档|在线文档))*|"
    r"校青协|校红会|学术讲座|思想引领|"
    r"(?:20\d{2}|\d+(?:\.\d+)*)\s*版(?:本)?|"
    r"[vV]?\d+(?:\.\d+)+)$",
    re.I,
)


def _is_placeholder_title(value: str) -> bool:
    candidate = re.sub(r"\s+", "", str(value or "")).strip("【】")
    return bool(_TITLE_PLACEHOLDER_RE.match(candidate))


def _looks_like_issuer_heading(value: str) -> bool:
    core = re.sub(r"^(?:转发?|关于转发)\s*", "", str(value or "").strip())
    if not core or re.search(r"关于|举办|办理|俱乐部|活动|通知|面试|比赛|方案|招募|培训|讲座|大赛|查寝|成绩|选举|班会", core):
        return False
    return bool(re.search(r"(?:部|处|办|中心|团委|学生会|学院|协会|社团|委员会|支队|大队|教研室|工作组)$", core))


def topic_of(text: str) -> str:
    """从「关于 X 的通知/安排/工作」里抽主题；抽不到再用标题。"""
    body = clean(text)
    match = re.search(r"关于(.{2,40}?)(?:的)?(?:通知|安排|工作|事项|说明|提醒|方案|办法|决定|公示|公告)", body)
    if match:
        return match.group(1).strip(" ：:，,。")
    for match in re.finditer(r"【([^】]{2,40})】", body):
        candidate = match.group(1).strip()
        if _is_placeholder_title(candidate) or _looks_like_issuer_heading(candidate):
            continue
        return candidate
    return ""


_TITLE_PREFIX_RE = re.compile(r"^(?:重要通知|紧急通知|温馨提示|通知如下|通知|提醒|公告)[：:\s]*")
_TITLE_SKIP_RE = re.compile(r"^(?:请)?各?[\u4e00-\u9fff]{0,6}通知到位$|^(?:各位|同学们?|大家|同志们?|亲爱的)[^，。！？]{0,12}(?:好|上午好|下午好|晚上好|大家好)[！!~～]*$")
_PLACEHOLDER_INLINE_RE = re.compile(r"\[(?:表情|动画表情|图片|视频|文件|语音|合并转发)(?:[:：][^\]]*)?\]\s*")


def _title_from(text: str) -> str:
    body = clean(text)
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in lines:
        for match in re.finditer(r"【([^】]{2,40})】", line):
            candidate = match.group(1).strip()
            if _is_placeholder_title(candidate) or _looks_like_issuer_heading(candidate):
                continue
            if _is_generic_topic(candidate):
                continue
            return candidate[:40]
    for line in lines:
        topic = topic_of(line)
        if (
            topic
            and not _is_placeholder_title(topic)
            and not _looks_like_issuer_heading(topic)
            and not _is_generic_topic(topic)
        ):
            return topic[:40]
    for raw in re.split(r"[。！!？?\n]", body):
        clause = raw.strip(" ，、:：")
        if not clause:
            continue
        clause = re.sub(r"@(?:全体成员|all\b|所有人)\s*", "", clause, flags=re.I)
        clause = re.sub(r"【[^】]*】\s*", "", clause)
        clause = _LEAD_NOISE_RE.sub("", clause).strip()
        clause = _EMOJI_RE.sub("", clause)
        clause = _PLACEHOLDER_INLINE_RE.sub("", clause).strip()
        clause = re.sub(r"^(?:转发?|关于转发)?[\u4e00-\u9fff]{1,8}(?:部|处|办|中心|团委|学生会|学院)[:：]\s*", "", clause)
        clause = _TITLE_SKIP_RE.sub("", clause).strip(" ，、:：")
        clause = _TITLE_PREFIX_RE.sub("", clause).strip(" ，、:：")
        if not clause or _TITLE_SKIP_RE.fullmatch(clause):
            continue
        clause = re.sub(r"^(?:各位同学|各位|同学们|大家|同志们|亲爱的)[^，。！？]{0,12}[，,：:]\s*", "", clause).strip(" ，、:：")
        if len(clause) < 2:
            continue
        head = re.split(r"[，,]", clause)[0].strip(" ，、:：")
        candidate = head or clause
        if _is_generic_topic(candidate) or _is_placeholder_title(candidate) or _looks_like_issuer_heading(candidate):
            continue
        return candidate[:40]
    return ""


def extract_event(
    message: Mapping[str, Any],
    features: Features,
    source: SourceProfile,
    user: UserProfile,
) -> Event | None:
    raw_text = str(message.get("text") or "")
    if features.kind in ("chat", "ack", "attachment"):
        return None
    base = parse_ts(message.get("ts")) or dt.datetime.now(TZ)
    filename = features.filename or _attachment_from_message(message, raw_text)
    raw_clean = _strip_reply_prefix(clean(raw_text))
    caption = re.sub(r"\[(?:文件|图片|视频|语音|合并转发)[^\]]*\]", "", raw_clean).strip()
    filename_notice = features.filename_notice or (bool(filename) and filename_is_notice(filename))
    filename_base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename).strip() if filename else ""
    if filename and (not caption or len(caption) < 6):
        label = filename_base or filename
        text = label if re.match(r"^【[^】]+】", label) else f"【{label}】"
    else:
        text = caption if filename else raw_clean
        if filename_notice and filename and filename not in text:
            text = f"{text} 【{filename}】"
    evidence_text = raw_clean if raw_clean else raw_text.strip()
    emails = list(dict.fromkeys(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_clean)))
    if emails:
        missing_emails = [email for email in emails if email not in evidence_text]
        if missing_emails:
            evidence_text = evidence_text[:300].rstrip() + " 联系邮箱：" + "、".join(missing_emails)
    deadline = extract_deadline(text, base)
    if filename and (not caption or len(caption) < 6):
        deadline = Deadline()
    start, start_text = extract_event_start(text, base)
    action = action_of(text)
    category = category_of(text)
    if category == "other" and filename_notice:
        category = category_of(filename_base)
    audience = extract_audience(text)
    if not audience and filename:
        audience = extract_audience(filename)
    eligibility = extract_eligibility(text)
    materials = extract_materials(text)
    links = extract_links(raw_text)
    issuer = extract_issuer(raw_clean if raw_clean else raw_text)

    sentences = _sentences(text)
    task_hit = has_task_text(text)

    def positive_mandatory_sentence(sentence: str) -> bool:
        if re.search(r"现对[^。；\n]{0,30}(?:问题|情况|疑问)[^。；\n]{0,16}(?:统一)?(?:解答|答疑|说明)", sentence):
            return False
        if not has_task_text(sentence) or not any(word in sentence for word in MANDATORY_WORDS):
            return False
        if re.match(r"^(?:逾期|过期|否则|如未|未按时|一经)", sentence.strip()):
            return False
        if _NEGATIVE_CLAUSE_RE.search(sentence):
            remainder = _NEGATIVE_CLAUSE_RE.sub("", sentence)
            if not has_task_text(remainder):
                return False
        return True

    mandatory_sentence = ""
    for sentence in sentences:
        if any(word in sentence for word in ("已上传", "已发布", "已发送", "已下发", "已公示", "已结束")):
            continue
        if positive_mandatory_sentence(sentence):
            mandatory_sentence = sentence
            break
    mandatory = bool(mandatory_sentence)
    optional_text = re.sub(r"仅可参与|只可参与|最多参与", "", text)
    strong_optional = any(word in optional_text for word in OPTIONAL_WORDS)
    weak_optional = any(word in text for word in WEAK_OPTIONAL_WORDS)
    optional = strong_optional or (weak_optional and not mandatory_sentence)
    strong_required = any(
        word in text
        for word in ("务必参加", "必须参加", "全体必须", "不得缺席", "务必到场", "全员参加", "必须完成", "务必完成", "所有人必须")
    ) or bool(re.search(r"必须[^。；\n]{0,6}(?:参加|报名|完成|提交|上交|到场)", text))
    class_level_quota = bool(re.search(
        r"每班(?:至少|至多)?\s*\d+\s*人|"
        r"(?:各班|每班)[^。；\n]{0,8}(?:确认|统计|安排|上报|推荐)[^。；\n]{0,6}(?:参与)?(?:人员|名单|人选)?|"
        r"每班至少",
        text,
    ))
    optional = optional or (class_level_quota and not strong_required)

    def core_unconditional_task(sentence: str) -> bool:
        return (
            positive_mandatory_sentence(sentence)
            and not _CONDITIONAL_RE.search(sentence)
            and bool(re.search(
                r"提交|上交|交到|交至|交给|回传|上传|报送|上报|填写|填好|填报|报名|申报|"
                r"缴纳|缴费|支付|打印|签字|盖章|登记|汇总|截图|接龙|回复|截止|截至",
                sentence,
            ))
        )

    core_task = any(core_unconditional_task(sentence) for sentence in sentences)
    info_words = ("公示", "结果", "通报", "已上传", "可查阅", "名单", "通知如下", "说明如下", "总结", "已公布", "请查阅", "成绩")
    short_info = len(text) <= 40 and any(word in text for word in ("分组", "情况", "群号", "新群", "如下")) and not positive_mandatory_sentence(text)
    info_extra = bool(re.search(r"(?:新群|群号|分组|名单|安排|情况|制度|标准|入口)[^。；\n]{0,12}(?:如下|已发布|已上传|已发出|见下方|见附件)", text)) and not positive_mandatory_sentence(text)
    passive_host = bool(re.search(r"由[^。；\n]{0,30}(?:共同)?(?:组织|负责|完成|承办)", text)) and not deadline.value and not any(
        positive_mandatory_sentence(sentence) for sentence in sentences
    )
    if filename_notice and not caption:
        action_class = "info"
    elif optional and not strong_required:
        action_class = "optional"
    elif mandatory:
        action_class = "mandatory"
    elif task_hit and deadline.value:
        action_class = "mandatory"
    elif any(word in text for word in info_words) or short_info or info_extra or passive_host:
        action_class = "info"
    else:
        action_class = "unknown"

    # 纯信息型通知（成绩/公示/结果/已上传）优先按知悉处理，除非有不带条件的强制任务。
    head = "\n".join(sentences[:2])
    info_head = any(word in head for word in info_words) or short_info or info_extra or passive_host
    unconditional_task = any(
        positive_mandatory_sentence(sentence) and not _CONDITIONAL_RE.search(sentence)
        for sentence in sentences
    )
    if info_head and not core_task:
        action_class = "info"
    soft_info = bool(re.search(
        r"这是[^。；\n]{0,24}(?:情况|制度|标准|入口|分组|名单|安排)|"
        r"(?:情况|制度|标准|入口|分组|名单|安排)如下|以[^。；\n]{0,20}为准|"
        r"^补发[:：]|注意查收|请查收|已发出|已发布|已上传|已结束|成功入选|入选名单|结果公布|名单公示|"
        r"恭喜[^。；\n]{0,12}入选|现对[^。；\n]{0,30}(?:统一)?(?:解答|答疑|说明)",
        text,
    )) and not core_task and not strong_required
    if soft_info:
        action_class = "info"

    def is_verification_sentence(sentence: str) -> bool:
        if re.search(r"(?:各班|每班)[^。；\n]{0,10}(?:确认|统计|安排|上报)[^。；\n]{0,8}(?:参与)?(?:人员|名单)", sentence):
            return False
        strong_verify = re.search(
            r"(?:务必|必须|须)[^。；\n]{0,12}(?:登录|查看|查阅|核查|核对|确认|查询)", sentence
        )
        polite_verify = re.search(
            r"请[^。；\n]{0,12}(?:查看|查阅|核查|核对|确认|查询)", sentence
        )
        if not (strong_verify or polite_verify):
            return False
        if re.search(r"可查阅|可以查阅|欢迎|自愿", sentence):
            return False
        if re.search(r"(?:查询|查看|查阅|核对)[^。；\n]{0,10}(?:个人)?[^。；\n]{0,6}成绩", sentence):
            return False
        return bool(re.search(r"教务系统|课表|课程表|教材|教材费|费用|余额|明细|名单|材料|信息|学分|系统", sentence))

    verification_task = any(is_verification_sentence(sentence) for sentence in sentences)
    if verification_task:
        action_class = "mandatory"

    # 讲座/比赛/招募类：没有必须到场的强制说法和硬性提交要求时，归可选参加。
    optional_activity_signal = bool(re.search(
        r"讲座|讲堂|宣讲会|宣讲|分享会|沙龙|路演|直播|公开课|比赛|大赛|评选|招募|征集|补考报名|"
        r"微专业|社团|招新|纳新|晚会|演出|音乐节|运动会|篮球赛|足球赛|志愿服务|志愿者|社会实践|"
        r"分享会|经验分享|公益|pu绩点|第二课堂|即可领取|即可获得|即可打卡|扫码登录",
        text,
        re.I,
    ))
    hard_requirement = any(word in text for word in (
        "提交", "上交", "交到", "交至", "交给", "回传", "报送", "上报", "缴费", "缴纳",
        "打印", "签字", "盖章", "承诺书", "纸质版", "报名表", "申请表", "登记表", "汇总表",
        "截图", "汇总", "销假", "假条",
    ))
    self_exam_signal = bool(re.search(
        r"(?:普通话|四六级|英语四六级|计算机等级|补考|缓考|教师资格|入团考试)[^。；\n]{0,16}报名|"
        r"报名[^。；\n]{0,16}(?:普通话|四六级|计算机等级|补考|缓考|教师资格|入团考试)",
        text,
    )) and not re.search(r"全体|每人都|所有同学都|必须|务必参加", text)
    if category in ("activity", "volunteer", "meeting") and action_class in ("mandatory", "unknown"):
        if not strong_required and not hard_requirement and optional_activity_signal:
            action_class = "optional"
    if self_exam_signal and action_class in ("mandatory", "unknown"):
        action_class = "optional"
    if source.role in ("community", "social"):
        # 技术/兴趣社群永远不进必看；最多作为了解知悉。
        action_class = "info"

    title = _title_from(text)
    topic = topic_of(text)
    if filename_notice and not caption and filename:
        title = _title_from(filename_base) or filename_base[:60]
        topic = topic or filename_base[:60]
        action = filename_base[:120]
    event = Event(
        event_id=_event_id(str(message.get("message_id") or ""), evidence_text[:60]),
        category=category,
        title=title or (action or evidence_text)[:40],
        topic=topic,
        action=(action or title or evidence_text[:60])[:120],
        audience=audience,
        eligibility=eligibility,
        action_class=action_class,
        deadline=deadline,
        event_start=start,
        event_start_text=start_text,
        venue=extract_venue(text),
        source_ids=[str(message.get("message_id") or "")],
        groups=[str(message.get("group_name") or message.get("group_id") or "")],
        senders=[str(message.get("sender_name") or "")],
        first_ts=str(message.get("ts") or ""),
        last_ts=str(message.get("ts") or ""),
        evidence=evidence_text[:600],
        notice_kind=features.kind,
        week=event_week(text, message.get("ts")),
        issuer=issuer,
        materials=materials,
        links=links,
        attachments=[filename] if filename else [],
        at_all=features.at_all,
    )
    event.eligibility_strict = _strict_eligibility(text, eligibility)
    if _is_cancel(text):
        event.status = "cancelled"
        event.action_class = "info"
    if not event.topic and re.match(r"^[\s\d①-⑳⭐✅⏰📍❗️]+", event.action or ""):
        event.action = event.title[:80]
    content_head = (event.topic or event.title or "").strip()
    content_action = (action or "").strip()
    if content_head and content_action and normalize(content_head) not in normalize(content_action):
        event.content = f"{content_head}：{content_action}"[:120]
    else:
        event.content = (content_action or content_head or event.action)[:120]
    event.signature = _signature(event, text)
    event.relevance, relevance_reasons = relevance_of(event, user)
    event.reasons.extend(relevance_reasons)
    event.reasons.extend(features.reasons)
    if event.relevance != "unrelated" and _is_marketing_ad(text, event):
        event.relevance = "unrelated"
        event.reasons.append("疑似商业推广/广告")

    confidence = 0.35
    confidence += 0.15 if features.has_action else 0
    confidence += 0.15 if deadline.value else 0
    confidence += 0.10 if audience else 0
    confidence += 0.10 if features.authority else 0
    confidence += 0.05 if features.structured else 0
    if deadline.unresolved:
        confidence -= 0.10
    if event.relevance == "unknown":
        confidence -= 0.05
    event.confidence = round(max(0.05, min(0.97, confidence)), 2)
    conditional = bool(_CONDITIONAL_RE.search(text))
    high_stakes = any(
        word in text for word in ("销假", "假条", "请假", "通报", "批评", "处分", "扣分", "无效", "逾期", "后果")
    )
    short_reminder = (
        len(text) <= 30
        and not deadline.value
        and not filename_notice
        and action_class != "info"
    )
    explicit_years = [int(value) for value in re.findall(r"(20\d{2})\s*[年/-]", text)]
    rolled_year = (
        bool(deadline.value)
        and deadline.value.year == base.year
        and any(year < base.year for year in explicit_years)
    )
    event.needs_review = (
        event.relevance != "related"
        or action_class == "unknown"
        or bool(deadline.unresolved)
        or rolled_year
        or (action_class == "mandatory" and conditional and not high_stakes)
        or short_reminder
    )
    if rolled_year:
        event.reasons.append("年份早于消息时间，已按消息年推算")
    if conditional and action_class in ("optional", "unknown"):
        event.reasons.append("条件参与：需要本人判断是否符合")
    return event


# --------------------------------------------------------------------------
# 事件合并
# --------------------------------------------------------------------------


def _bigrams(text: str) -> set[str]:
    body = normalize(text)
    if not body:
        return set()
    if len(body) == 1:
        return {body}
    return {body[index:index + 2] for index in range(len(body) - 1)}


def _similarity(left: str, right: str) -> float:
    "二元字组 Jaccard：比单字集合更能区分「同一模板不同事项」和「不同通知」。" 
    a, b = normalize(left), normalize(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 8 and shorter in longer:
        return 0.85
    first, second = _bigrams(left), _bigrams(right)
    return len(first & second) / max(1, len(first | second))


_ORDINAL_RE = re.compile(
    r"第\s*(?P<n>\d{1,3}|[一二三四五六七八九十百零两]{1,4})\s*(?P<unit>讲|期|届|次|批|课|场|组|阶段)"
)
_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
              "七": 7, "八": 8, "九": 9}


def _ordinal_number(token: str) -> str:
    raw = str(token or "").strip()
    if raw.isdigit():
        return str(int(raw))
    if "百" in raw:
        head, _, tail = raw.partition("百")
        hundred = _CN_DIGITS.get(head, 1) if head else 1
        rest = raw[raw.index("百") + 1:]
        return str(hundred * 100 + int(_ordinal_number(rest) or 0))
    if "十" in raw:
        head, _, tail = raw.partition("十")
        tens = _CN_DIGITS.get(head, 1) if head else 1
        ones = _CN_DIGITS.get(tail[0], 0) if tail else 0
        return str(tens * 10 + ones)
    if len(raw) == 1 and raw in _CN_DIGITS:
        return str(_CN_DIGITS[raw])
    return raw


def _ordinals(text: str) -> set[str]:
    result: set[str] = set()
    for match in _ORDINAL_RE.finditer(clean(text)):
        result.add(f"{_ordinal_number(match.group('n'))}{match.group('unit')}")
    return result


_GENERIC_TOPICS = {
    "各位同学", "各位", "同学们", "大家", "各位老师", "各位团员", "各位学员", "全体同学",
    "通知", "提醒", "公告", "各位同学大家好", "各位体委大大", "各位青委大大", "各位班委",
    "各位同志", "各位同学好", "同学们好",
}


def _is_generic_topic(text: str) -> bool:
    raw = clean(text)
    raw = re.sub(r"(?:大家好|上午好|下午好|晚上好|同学们好|好)[!！~。，,\s]*$", "", raw).strip()
    core = normalize(raw)
    if not core or len(core) < 3:
        return True
    if core in {normalize(item) for item in _GENERIC_TOPICS}:
        return True
    return bool(re.fullmatch(
        r"(?:各位|全体|所有)?(?:同学|老师|团员|学员|同志|青委|体委|班委|大家|文艺委员|体育委员|"
        r"学习委员|生活委员|纪律委员|心理委员|宣传委员|组织委员|班长|副班长|支书|团支书|"
        r"寝室长|组长|干事|部长)(?:们|大大)?",
        core,
    ))


def _same_event(left: Event, right: Event) -> bool:
    if left.category != right.category:
        return False
    # 每周重复的通知（查寝/晨读）必须按周分开。
    if left.week != right.week and (left.week or right.week):
        return False
    # 党校第 1 讲/第 2 讲、第 1 期/第 2 期是不同事项，编号不同不许合并。
    left_ordinals = _ordinals(left.evidence or left.topic or left.title)
    right_ordinals = _ordinals(right.evidence or right.topic or right.title)
    if left_ordinals and right_ordinals and left_ordinals != right_ordinals:
        return False
    left_topic = left.topic or left.title
    right_topic = right.topic or right.title
    action_score = _similarity(left.action, right.action)
    if _is_generic_topic(left_topic) or _is_generic_topic(right_topic):
        # 「各位同学」这类泛标题不能互相吸；只有动作高度一致且同发送者/同截止才认。
        same_sender = bool(set(left.senders) & set(right.senders))
        same_deadline = bool(
            left.deadline.value and right.deadline.value and left.deadline.value == right.deadline.value
        )
        return (
            len(normalize(left.action)) >= 8
            and action_score >= 0.72
            and (same_sender or same_deadline)
        )
    topic_score = _similarity(left_topic, right_topic)
    if topic_score >= 0.72 and action_score >= 0.35:
        return True
    shared_ordinal = bool(left_ordinals & right_ordinals)
    same_deadline = bool(
        left.deadline.value and right.deadline.value and left.deadline.value == right.deadline.value
    )
    if action_score >= 0.55 and bool(set(left.senders) & set(right.senders)) and (
        topic_score >= 0.50 or same_deadline or shared_ordinal
    ):
        return True
    score = topic_score * 0.65 + action_score * 0.35
    return score >= 0.62 and (topic_score >= 0.48 or action_score >= 0.58)


def _is_cancel(text: str) -> bool:
    body = str(text or "")
    for match in _CANCEL_STRONG_RE.finditer(body):
        before = body[max(0, match.start() - 10):match.start()]
        after = body[match.end():match.end() + 8]
        # 「报名后临时取消的同学会进黑名单」是在罚则里提取消，不是取消整场活动。
        if re.search(r"(?:报名后|临时|中途|个人原因|自行)\s*$", before):
            continue
        if re.match(r"(?:的同学|的志愿者|的成员|者|人员|将|会|则|按|视为|列入)", after):
            continue
        # 「审核不合格将取消考试资格」「取消报名信息/成绩」是后果，不是取消活动。
        if "取消" in match.group(0) and re.match(
            r"(?:资格|成绩|报名信息|评优|评先|录用|参赛|获奖|录取|入党)", after
        ):
            continue
        return True
    return False


def _is_countermand(text: str) -> bool:
    body = re.sub(r"[\s，,。！!~～]+", "", str(text or ""))
    return bool(re.fullmatch(
        r"(?:又)?(?:不点了|不查了|不集合了|不用等了|不用集合了|取消点名|不点名了|"
        r"(?:大家)?待会?直接走吧?|直接走吧?|不用来了|今天不点了)",
        body,
    ))


def _is_update(text: str) -> bool:
    body = clean(text)
    return bool(
        re.search(
            r"(?:时间|日期|截止|安排|地点|活动|会议|班会|报名|返校|培训|材料|作业|提交|上课|考试)"
            r"[^。；\n]{0,12}(?:延期|推迟|提前|调整|更改|改期|变更|延长|改到|改为|改至|变更为|变为)|"
            r"(?:延期|推迟|提前|调整|改为|改成|改到|改至|变更|顺延|延长)(?:至|到|为|成)|"
            r"更正通知|补充通知|以此为准|最新通知",
            body,
        )
    )


_CANCEL_STOP_BIGRAMS = frozenset({"通知", "本次", "取消", "无需", "不用", "请各", "各位", "同学", "全体"})


def _cancel_topic_overlap(left: str, right: str) -> int:
    """取消消息和原事项共有的实义二字词数量。"""
    def grams(text: str) -> set[str]:
        body = re.sub(r"[^\u4e00-\u9fff]", "", str(text or ""))
        return {body[index:index + 2] for index in range(max(0, len(body) - 1))}

    return len((grams(left) & grams(right)) - _CANCEL_STOP_BIGRAMS)


def _deadline_only_update(text: str) -> bool:
    body = clean(text)
    if len(body) > 100:
        return False
    return bool(
        re.search(
            r"(?:截止(?:时间|日期)?|截至|ddl|deadline)[^。；\n]{0,12}"
            r"(?:延期|推迟|延长|提前|改到|改为|改至|调整|变更|延至|推至|顺延|变更为)",
            body,
            re.I,
        )
        or re.search(r"(?:延期|推迟|提前|顺延|改期)[^。；\n]{0,14}(?:截止|时间|日期)", body)
    )


def aggregate(events: Sequence[Event], *, merge_window_days: int = 21) -> list[Event]:
    merged: list[Event] = []
    for event in sorted(events, key=lambda item: item.first_ts):
        target = None
        for candidate in reversed(merged):
            if candidate.status == "cancelled":
                continue
            try:
                delta = parse_ts(event.first_ts) - parse_ts(candidate.last_ts)  # type: ignore[operator]
                gap = abs(delta.days)
                gap_hours = abs(delta.total_seconds()) / 3600
            except TypeError:
                gap = 0
                gap_hours = 0.0
            if gap > merge_window_days:
                continue
            if _is_cancel(event.evidence) and bool(set(candidate.groups) & set(event.groups)) and gap <= 10:
                candidate_topic = candidate.topic or candidate.title
                cancel_core = re.sub(
                    r"(?:取消通知|取消|暂停|停办|停止|终止|停课|作废|撤销|本学期|本次|原定|通知|公告|安排)",
                    "",
                    event.evidence or event.topic or event.title,
                ).strip()
                cancel_core = cancel_core or event.topic or event.title
                topic_sim = _similarity(candidate_topic, event.topic or event.title)
                core_sim = _similarity(candidate_topic, cancel_core)
                overlap = _cancel_topic_overlap(candidate_topic or candidate.action, cancel_core)
                same_sender = bool(set(candidate.senders) & set(event.senders))
                strong_topic = max(topic_sim, core_sim) >= 0.42
                same_thread = (
                    same_sender
                    and gap_hours <= 24
                    and (
                        overlap >= 2
                        or (overlap >= 1 and (bool(candidate.deadline.value) or len(normalize(candidate_topic)) <= 12))
                    )
                )
                if strong_topic or same_thread:
                    target = candidate
                    break
            candidate_topic = candidate.topic or candidate.title
            event_topic = event.topic or event.title
            topic_sim = _similarity(candidate_topic, event_topic)
            action_sim = _similarity(candidate.action, event.action)
            same_sender = bool(set(candidate.senders) & set(event.senders))
            same_category = candidate.category == event.category
            same_deadline = bool(
                candidate.deadline.value and event.deadline.value
                and candidate.deadline.value == event.deadline.value
            )
            shared_ordinal = bool(
                _ordinals(candidate.evidence) & _ordinals(event.evidence)
            )
            meeting_online = bool(
                same_category and candidate.category == "meeting" and same_sender
                and _same_iso_week(candidate.first_ts, event.first_ts)
                and "班会" in f"{candidate.evidence} {event.evidence}"
                and re.search(r"班会[^。；\n]{0,10}(?:改为|改到|调整|线上|腾讯会议|线下)", event.evidence)
            )
            weeks_compatible = not (
                (candidate.week or event.week)
                and candidate.week != event.week
                and not (
                    same_sender and not (candidate.week and event.week)
                    and (topic_sim >= 0.5 or meeting_online)
                )
            )
            update_match = (
                (same_category and (
                    topic_sim >= 0.42
                    or (action_sim >= 0.55 and (same_sender or shared_ordinal or same_deadline))
                ))
                or (
                    same_sender
                    and gap_hours <= 6
                    and _deadline_only_update(event.evidence)
                    and bool(event.deadline.value)
                )
                or meeting_online
            )
            if (
                _is_update(event.evidence)
                and bool(set(candidate.groups) & set(event.groups))
                and gap_hours <= 96
                and weeks_compatible
                and update_match
            ):
                target = candidate
                break
            if event.status != "cancelled" and _same_event(candidate, event):
                target = candidate
                break
        if target is None:
            merged.append(event)
            continue

        text = event.evidence
        target.source_ids = list(dict.fromkeys(target.source_ids + event.source_ids))
        target.groups = list(dict.fromkeys(target.groups + event.groups))
        target.senders = list(dict.fromkeys(target.senders + event.senders))
        target.last_ts = max(target.last_ts, event.last_ts)
        if _is_cancel(text):
            target.status = "cancelled"
            target.updates.append("取消：%s" % text[:60])
            continue
        explicit_update = _is_update(text)
        deadline_changed = bool(
            event.deadline.value and target.deadline.value and event.deadline.value != target.deadline.value
        )
        extends_deadline = bool(
            event.deadline.value and target.deadline.value and event.deadline.value > target.deadline.value
        )
        fills_empty_deadline = bool(event.deadline.value and not target.deadline.value)
        if explicit_update or extends_deadline or fills_empty_deadline:
            old = target.deadline.value.isoformat(timespec="minutes") if target.deadline.value else "未写明"
            new = event.deadline.value.isoformat(timespec="minutes") if event.deadline.value else "未写明"
            target.deadline = event.deadline if event.deadline.value or event.deadline.unresolved else target.deadline
            if event.event_start:
                target.event_start = event.event_start
                target.event_start_text = event.event_start_text
            if event.venue:
                target.venue = event.venue
            elif re.search(r"线上会议|腾讯会议", text):
                target.venue = "腾讯会议"
            target.status = "updated"
            target.updates.append("截止 %s → %s" % (old, new) if new != "未写明" else "更新：%s" % text[:60])
            target.evidence = event.evidence
            if (extends_deadline or fills_empty_deadline) and event.action:
                target.action = event.action
            if (extends_deadline or fills_empty_deadline) and event.title:
                target.title = event.title
        elif deadline_changed:
            # 没有「提前/改为」这类明确说法时，不因一条更早的提醒把原截止改短。
            target.updates.append("收到更早的截止提醒，保留原截止 %s" % target.deadline.value.isoformat(timespec="minutes"))
        else:
            target.updates.append("重复提醒")
        if not target.action or len(target.action) < 8 or (
            event.action and len(target.action) > 60 and len(event.action) < len(target.action)
        ):
            target.action = event.action
            if event.title and len(target.title) > 60 and len(event.title) < len(target.title):
                target.title = event.title
        target.audience = list(dict.fromkeys(target.audience + event.audience))
        target.eligibility = list(dict.fromkeys(target.eligibility + event.eligibility))
        target.materials = list(dict.fromkeys(target.materials + event.materials))
        target.links = list(dict.fromkeys(target.links + event.links))
        target.attachments = list(dict.fromkeys(target.attachments + event.attachments))
        if not target.issuer and event.issuer:
            target.issuer = event.issuer
        if event.content and (not target.content or target.status == "updated"):
            target.content = event.content
        if not target.venue and event.venue:
            target.venue = event.venue
        if event.at_all:
            target.at_all = True
        if event.confidence > target.confidence:
            target.confidence = event.confidence
    return merged


# --------------------------------------------------------------------------
# 优先级
# --------------------------------------------------------------------------


CLASS_WEIGHT = {"A": 50, "B": 35, "C": 20, "D": 10, "E": 0}


def final_class(event: Event) -> str:
    if event.status == "cancelled":
        # 取消一条与本人相关的安排，属于必须知悉；对象不明确进核验，无关取消才过滤。
        if event.relevance == "related":
            return "D"
        if event.relevance == "unknown":
            return "B"
        return "E"
    if event.relevance == "unrelated":
        return "E"
    if event.action_class == "optional":
        # 可选活动即使对象是青委/体委，也只是「折叠可查」；
        # 但带教师资格/证书/名额等硬资格时，进 B 让用户确认。
        if event.eligibility_strict:
            return "B"
        return "C"
    if event.action_class == "info":
        return "D"
    if event.relevance == "unknown" or event.needs_review:
        return "B"
    if event.action_class == "mandatory":
        return "A"
    return "B"


def priority_of(event: Event, now: dt.datetime) -> int:
    cls = final_class(event)
    score = CLASS_WEIGHT[cls]
    deadline = event.deadline.value
    if deadline:
        delta = (deadline - now).total_seconds() / 3600
        if delta < 0:
            score += 30
        elif delta <= 24:
            score += 25
        elif delta <= 72:
            score += 15
        elif delta <= 168:
            score += 8
    if any(word in event.evidence for word in ("务必", "逾期", "扣分", "处分", "无效", "后果")):
        score += 8
    if any(word in event.evidence for word in ("学分", "毕设", "毕业", "评优", "奖学金")):
        score += 6
    if any(word in " ".join(event.senders) for word in ("老师", "辅导员", "班长", "学委", "支书")):
        score += 4
    if event.status == "updated":
        score += 3
    score += int(round(event.confidence * 5))
    return score


# --------------------------------------------------------------------------
# 三类规范分桶与事件序列化
# --------------------------------------------------------------------------

_BUCKET_BY_CLASS = {"A": "must", "B": "must", "C": "optional", "D": "info", "E": "filtered"}
BUCKET_TITLES = {
    "must": "必看",
    "optional": "可选参加",
    "info": "了解知悉",
    "filtered": "已过滤",
}
BUCKET_HINTS = {
    "must": "必须处理或需要核验",
    "optional": "自愿报名或参加",
    "info": "知悉即可",
    "filtered": "不适用或闲聊",
}


def bucket_of(value: "Event | str") -> str:
    """规范三桶：必看（A/B）、可选参加（C）、了解知悉（D）、已过滤（E）。"""
    class_name = final_class(value) if isinstance(value, Event) else str(value or "")
    return _BUCKET_BY_CLASS.get(class_name, "info")


def bucket_label(value: "Event | str") -> str:
    return BUCKET_TITLES.get(bucket_of(value), "了解知悉")


def _list_of_text(value: Any, limit: int = 20) -> list[str]:
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
    elif isinstance(value, str) and value.strip():
        items = [value.strip()]
    else:
        items = []
    return list(dict.fromkeys(items))[:limit]


def event_to_payload(event: Event) -> dict[str, Any]:
    """事件 → 可 JSON 序列化的稳定结构（digest payload 与跨窗口合并共用）。"""
    return {
        "event_id": event.event_id,
        "category": event.category,
        "title": event.title,
        "topic": event.topic,
        "content": event.content,
        "action": event.action,
        "audience": list(event.audience),
        "eligibility": list(event.eligibility),
        "eligibility_strict": bool(event.eligibility_strict),
        "action_class": event.action_class,
        "relevance": event.relevance,
        "deadline": event.deadline.value.isoformat(timespec="minutes") if event.deadline.value else "",
        "deadline_kind": event.deadline.kind,
        "deadline_text": event.deadline.text,
        "deadline_precision": event.deadline.precision,
        "deadline_unresolved": event.deadline.unresolved,
        "event_start": event.event_start.isoformat(timespec="minutes") if event.event_start else "",
        "event_start_text": event.event_start_text,
        "venue": event.venue,
        "status": event.status,
        "updates": list(event.updates[-5:]),
        "source_ids": list(event.source_ids),
        "groups": list(event.groups),
        "senders": list(event.senders),
        "first_ts": event.first_ts,
        "last_ts": event.last_ts,
        "evidence": event.evidence,
        "confidence": event.confidence,
        "needs_review": bool(event.needs_review),
        "week": event.week,
        "issuer": event.issuer,
        "materials": list(event.materials),
        "links": list(event.links),
        "attachments": list(event.attachments),
        "at_all": bool(event.at_all),
        "priority": event.priority,
        "signature": event.signature,
        "reasons": list(event.reasons[-6:]),
    }


def event_from_payload(data: Mapping[str, Any] | None) -> Event | None:
    if not isinstance(data, Mapping) or not data.get("category"):
        return None
    deadline_value = parse_ts(data.get("deadline")) if data.get("deadline") else None
    deadline = Deadline(
        value=deadline_value,
        kind=str(data.get("deadline_kind") or ""),
        text=str(data.get("deadline_text") or ""),
        precision=str(data.get("deadline_precision") or ("minute" if deadline_value else "unknown")),
        unresolved=str(data.get("deadline_unresolved") or ""),
    )
    source_ids = _list_of_text(data.get("source_ids"))
    event = Event(
        event_id=str(data.get("event_id") or _event_id(",".join(source_ids), str(data.get("evidence") or "")[:60])),
        category=str(data.get("category") or "other"),
        title=str(data.get("title") or ""),
        action=str(data.get("action") or ""),
        audience=_list_of_text(data.get("audience")),
        eligibility=_list_of_text(data.get("eligibility"), 10),
        eligibility_strict=bool(data.get("eligibility_strict")),
        action_class=str(data.get("action_class") or "unknown"),
        relevance=str(data.get("relevance") or "related"),
        deadline=deadline,
        event_start=parse_ts(data.get("event_start")) if data.get("event_start") else None,
        event_start_text=str(data.get("event_start_text") or ""),
        venue=str(data.get("venue") or ""),
        status=str(data.get("status") or "active"),
        updates=_list_of_text(data.get("updates"), 10),
        source_ids=source_ids,
        groups=_list_of_text(data.get("groups")),
        senders=_list_of_text(data.get("senders")),
        first_ts=str(data.get("first_ts") or ""),
        last_ts=str(data.get("last_ts") or ""),
        evidence=str(data.get("evidence") or ""),
        confidence=float(data.get("confidence") or 0.5),
        needs_review=bool(data.get("needs_review")),
        notice_kind="notice",
        signature=str(data.get("signature") or ""),
        topic=str(data.get("topic") or ""),
        week=str(data.get("week") or ""),
        priority=int(data.get("priority") or 0),
        reasons=_list_of_text(data.get("reasons"), 10),
        content=str(data.get("content") or ""),
        issuer=str(data.get("issuer") or ""),
        materials=_list_of_text(data.get("materials")),
        links=_list_of_text(data.get("links")),
        attachments=_list_of_text(data.get("attachments")),
        at_all=bool(data.get("at_all")),
    )
    return event


def merge_with_prior(current: Sequence[Event], prior: Sequence[Event]) -> list[Event]:
    """把本窗口事件和最近归档的旧事件合并。

    返回「本窗口确实有变化」的事件：新事件照常出现；延期/改期/取消保留并带
    updated/cancelled 状态；纯重复提醒不再重复推送，避免同一通知每个窗口刷一遍。
    """
    if not prior:
        return list(current)
    fresh_ids = {source_id for event in current for source_id in event.source_ids}
    combined = aggregate(list(prior) + list(current))
    result: list[Event] = []
    for event in combined:
        if not (set(event.source_ids) & fresh_ids):
            continue
        if event.status in ("updated", "cancelled"):
            result.append(event)
            continue
        if event.updates and all(
            str(item).startswith(("重复提醒", "补充")) for item in event.updates
        ):
            continue
        result.append(event)
    return result


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------


SECTION_TITLES = {
    "A": "A 必须处理",
    "B": "B 需要核验",
    "C": "C 可选参与",
    "D": "D 仅需知悉",
    "E": "E 已过滤",
}


def _clock(value: dt.datetime | None, now: dt.datetime) -> str:
    if not value:
        return ""
    days = (value.date() - now.date()).days
    relative = {0: "今天", 1: "明天", 2: "后天"}.get(days, f"{days}天后" if days > 0 else f"{-days}天前")
    return f"{value.strftime('%m-%d %H:%M')}（{relative}）"


def _deadline_line(event: Event, now: dt.datetime) -> str:
    deadline = event.deadline
    if deadline.unresolved:
        return f"截止：未写明（{deadline.unresolved}）"
    if not deadline.value:
        return "截止：未写明"
    kind = {"register": "报名", "feedback": "反馈", "attend": "活动", "submit": "提交"}.get(deadline.kind, "")
    precision = "（仅日期）" if deadline.precision == "day" else ""
    return f"截止：{_clock(deadline.value, now)}{precision}" + (f" · {kind}" if kind else "")


_REPORT_ROLES = {"体委", "体育委员", "青委", "支书", "班长", "学委", "学习委员", "纪委", "生委", "组长", "班委"}


def _short_action(event: Event, limit: int = 46) -> str:
    text = re.sub(r"^(?:各位|学员|同学们?|大家|同志)[^，。！？]{0,10}[，。！？]\s*", "", event.action or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _role_variants(event: Event) -> list[tuple[str, str]]:
    """角色专属通知给两套说法：角色本人做什么，其他人看什么。"""
    if event.action_class != "mandatory" or not event.action:
        return []
    if not re.search(r"请各(?:体委|体育委员|青委|支书|班长|学委|学习委员|纪委|生委|组长|班委)[^。；\n]{0,12}(?:通知到位|转发|提醒)", event.evidence):
        return []
    roles = [role for role in event.audience if role in _REPORT_ROLES]
    if not roles:
        return []
    role_label = "/".join(dict.fromkeys(roles))
    action = _short_action(event)
    if not action:
        return []
    return [
        (role_label, f"转发/通知到位；{action}"),
        ("其他人", f"如符合条件，{action}"),
    ]


def _one_line(event: Event, now: dt.datetime) -> str:
    group = event.groups[0] if event.groups else "群"
    sender = event.senders[0] if event.senders else "有人"
    action = _short_action(event, 60) or event.title[:60]
    bits = [f"{group}的{sender}发了：{action}"]
    if event.deadline.value:
        bits.append(_clock(event.deadline.value, now))
    if event.venue:
        bits.append(event.venue)
    links = re.findall(r"https?://[^\s，。；)）]+", event.evidence)
    if links:
        bits.append(links[0])
    return "；".join(bits)


def one_line(event: Event, now: dt.datetime | None = None) -> str:
    return _one_line(event, now or dt.datetime.now(TZ))


def render_push_text(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    max_items: int = 30,
    message_count: int = 0,
) -> str:
    """给推送用的纯文本：A/B/C/D 分节，一句话 + 关键字段 + 角色变体。"""
    moment = now or dt.datetime.now(TZ)
    active = [event for event in select_current(events, now=moment) if final_class(event) != "E"]
    active.sort(key=lambda event: (-priority_of(event, moment), event.deadline.value or dt.datetime.max.replace(tzinfo=TZ)))
    buckets: dict[str, list[Event]] = {key: [] for key in ("A", "B", "C", "D")}
    for event in active:
        buckets[final_class(event)].append(event)
    lines = [f"【通知汇总】{moment.strftime('%Y-%m-%d %H:%M')} · {message_count} 条消息"]
    for key, title in (("A", "A 必须处理"), ("B", "B 需要核验"), ("C", "C 可选参与"), ("D", "D 仅需知悉")):
        items = buckets[key]
        if not items:
            continue
        lines.append("")
        lines.append(f"{title}（{len(items)}）")
        for index, event in enumerate(items[:max_items], 1):
            flags = []
            if event.deadline.value and event.deadline.value < moment:
                flags.append("已逾期")
            if event.status == "updated":
                flags.append("有更新")
            if event.status == "cancelled":
                flags.append("已取消")
            flag = f"［{'·'.join(flags)}］" if flags else ""
            lines.append(f"{index}. {one_line(event, moment)}{flag}")
            if event.deadline.value or event.deadline.unresolved:
                lines.append(f"   {_deadline_line(event, moment)}")
            if event.audience:
                lines.append(f"   对象：{'、'.join(event.audience[:6])}")
            if event.materials:
                lines.append(f"   需带：{'、'.join(event.materials[:3])}")
            elif event.eligibility:
                lines.append(f"   要求：{'；'.join(event.eligibility[:2])}")
            if key == "B":
                reason_bits = [item for item in event.reasons if item][-2:]
                if reason_bits:
                    lines.append(f"   待确认：{'；'.join(reason_bits)}")
            for label, text in _role_variants(event):
                lines.append(f"   如果你是{label}：{text}")
            source = " · ".join(event.groups[:2]) or "来源未知"
            sender = "、".join(event.senders[:2]) or "发送者未知"
            lines.append(f"   {source} · {sender}")
    return "\n".join(lines).rstrip() + "\n"


def select_current(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    active_days: int = 10,
    future_days: int = 30,
    overdue_days: int = 7,
) -> list[Event]:
    """日报窗口：最近消息 + 未来截止；超过 overdue_days 的逾期只归档。"""
    moment = now or dt.datetime.now(TZ)
    window_start = moment - dt.timedelta(days=active_days)
    future_end = moment + dt.timedelta(days=future_days)
    overdue_start = moment - dt.timedelta(days=overdue_days)

    def in_window(event: Event) -> bool:
        deadline = event.deadline.value
        if deadline:
            if deadline < overdue_start:
                return False
            if deadline <= future_end:
                return True
        if event.event_start:
            if event.event_start < moment - dt.timedelta(days=2):
                return False
            if event.event_start <= future_end:
                return True
        last = parse_ts(event.last_ts)
        return bool(last and window_start <= last <= future_end)

    return [event for event in events if in_window(event)]


def render_report(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    max_per_section: int = 40,
    active_days: int = 10,
    future_days: int = 30,
    overdue_days: int = 7,
) -> str:
    moment = now or dt.datetime.now(TZ)
    active = select_current(
        events, now=moment, active_days=active_days, future_days=future_days, overdue_days=overdue_days
    )
    scored = sorted(active, key=lambda item: (-priority_of(item, moment), item.deadline.value or dt.datetime.max.replace(tzinfo=TZ)))
    buckets: dict[str, list[Event]] = {key: [] for key in SECTION_TITLES}
    for event in scored:
        buckets[final_class(event)].append(event)

    lines = [f"# 关注源通知汇总 · {moment.strftime('%Y-%m-%d %H:%M')}", ""]
    counts = " · ".join(f"{key} {len(buckets[key])}" for key in ("A", "B", "C", "D", "E"))
    lines.append(f"统计：{counts}（窗口内 {len(scored)} 个事件；历史归档 {len(events) - len(active)} 个未展示）")
    lines.append("")
    for key in ("A", "B", "C", "D"):
        items = buckets[key][:max_per_section]
        if not items:
            continue
        lines.append(f"## {SECTION_TITLES[key]}")
        lines.append("")
        for index, event in enumerate(items, 1):
            flags = []
            if event.status == "updated":
                flags.append("有更新")
            if event.status == "cancelled":
                flags.append("已取消")
            if event.relevance == "unknown":
                flags.append("适用性待确认")
            if event.deadline.unresolved:
                flags.append("时间待确认")
            if event.deadline.value and event.deadline.value < moment:
                flags.append("已逾期")
            flag_text = f"［{' · '.join(flags)}］" if flags else ""
            lines.append(f"{index}. **{event.action or event.title}**{flag_text}")
            lines.append(f"   - 一句话：{_one_line(event, moment)}")
            lines.append(f"   - {_deadline_line(event, moment)}")
            if event.event_start:
                lines.append(f"   - 活动时间：{_clock(event.event_start, moment)}")
            if event.venue:
                lines.append(f"   - 地点：{event.venue}")
            if event.issuer:
                lines.append(f"   - 发布：{event.issuer}")
            if event.audience:
                lines.append(f"   - 适用：{'、'.join(event.audience)}")
            if event.materials:
                lines.append(f"   - 需带：{'、'.join(event.materials)}")
            if event.links:
                lines.append(f"   - 链接：{' '.join(event.links[:2])}")
            for label, text in _role_variants(event):
                lines.append(f"   - 如果你是{label}：{text}")
            if event.eligibility:
                lines.append(f"   - 资格/要求：{'；'.join(event.eligibility)}")
            if key == "B":
                lines.append(f"   - 待确认：{'；'.join(event.reasons[-2:]) or '证据不足'}")
            if event.updates:
                lines.append(f"   - 变更：{'；'.join(event.updates[-3:])}")
            source = " · ".join(event.groups[:3]) or "来源未知"
            who = "、".join(event.senders[:3]) or "发送者未知"
            lines.append(f"   - 依据：{source} · {who} · `{event.first_ts[:16]}` · {event.source_ids[0] if event.source_ids else ''}")
            if event.evidence:
                snippet = re.sub(r"\s+", " ", event.evidence)[:120]
                lines.append(f"   - 原文：{snippet}")
            lines.append("")
    if buckets["E"]:
        lines.append(f"## {SECTION_TITLES['E']}")
        lines.append("")
        lines.append(f"- 已过滤 {len(buckets['E'])} 个事件（闲聊 / 不适用 / 已取消）。")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------
# 一键分析
# --------------------------------------------------------------------------


def analyse(
    rows: Sequence[Mapping[str, Any]],
    user: UserProfile,
    *,
    now: dt.datetime | None = None,
) -> tuple[list[Event], dict[str, SourceProfile]]:
    profiles = build_source_profiles(rows)
    events: list[Event] = []
    pending_files: list[dict[str, Any]] = []

    def references_attachment(event: Event) -> bool:
        haystack = f"{event.title} {event.action} {event.evidence}"
        return any(word in haystack for word in ("文件", "附件", "下方", "流程", "查看", "要求", "材料"))

    def attach(parent: Event, item: dict[str, Any]) -> None:
        filename = str(item.get("filename") or "")
        if filename and filename not in parent.attachments:
            parent.attachments.append(filename)
        source_event = item.get("event")
        ids = list(source_event.source_ids) if source_event is not None else []
        message_id = str(item.get("message_id") or "")
        if message_id:
            ids.append(message_id)
        if ids:
            parent.source_ids = list(dict.fromkeys(parent.source_ids + ids))
        note = ("补充附件：%s" % (filename or "附件"))[:80]
        if note not in parent.updates:
            parent.updates.append(note)
        if source_event is not None:
            parent.links = list(dict.fromkeys(parent.links + source_event.links))
            parent.last_ts = max(parent.last_ts, source_event.last_ts)

    def previous_target(group: str, sender: str, stamp: dt.datetime | None) -> Event | None:
        if stamp is None:
            return None
        for previous in reversed(events):
            if group and previous.groups and group not in previous.groups:
                continue
            if sender and previous.senders and sender not in previous.senders:
                continue
            prev_stamp = parse_ts(previous.last_ts)
            if prev_stamp is None:
                continue
            gap = (stamp - prev_stamp).total_seconds() / 60
            if gap < 0 or gap > (300 if references_attachment(previous) else 180):
                return None
            if group and previous.groups and group not in previous.groups:
                return None
            if sender and previous.senders and sender not in previous.senders:
                return None
            return previous
        return None

    for row in sorted(rows, key=lambda item: str(item.get("ts") or "")):
        group_id = str(row.get("group_id") or "")
        group_label = str(row.get("group_name") or group_id)
        profile = profiles.get(group_id) or SourceProfile(group_id=group_id, name=group_id)
        display_text = clean(row.get("text") or "")
        if _is_countermand(display_text) and events:
            for previous in reversed(events):
                if group_label and previous.groups and group_label not in previous.groups:
                    continue
                wait_minutes = _minutes_between(previous.last_ts, row.get("ts") or "")
                if wait_minutes is None or wait_minutes > 240 or wait_minutes < 0:
                    continue
                haystack = f"{previous.title} {previous.action} {previous.evidence}"
                if not any(word in haystack for word in ("点名", "查寝", "集合", "等待", "别走", "留下", "签到", "到场")):
                    continue
                previous.status = "cancelled"
                previous.last_ts = max(previous.last_ts, str(row.get("ts") or ""))
                previous.source_ids = list(dict.fromkeys(previous.source_ids + [str(row.get("message_id") or "")]))
                previous.updates.append("取消：%s" % display_text[:40])
                break
            continue
        features = message_features(row, profile, user)
        event = extract_event(row, features, profile, user)
        raw_text = str(row.get("text") or "")
        sender = str(row.get("sender_name") or "")
        stamp = parse_ts(row.get("ts"))
        filename = features.filename or _attachment_from_message(row, raw_text)
        has_file_segment = any(
            isinstance(segment, Mapping) and str(segment.get("type") or "") == "file"
            for segment in (row.get("segments") or ())
        )
        pure_file = bool(filename) and is_attachment_only(row) and (
            bool(_FILE_PLACEHOLDER_RE.search(raw_text)) or has_file_segment
        )
        file_item: dict[str, Any] | None = None
        if pure_file:
            file_item = {
                "group": group_label,
                "sender": sender,
                "stamp": stamp,
                "filename": filename,
                "message_id": str(row.get("message_id") or ""),
                "event": event,
            }
        if event is None:
            if file_item is not None:
                target = previous_target(group_label, sender, stamp)
                if target is not None:
                    attach(target, file_item)
                else:
                    pending_files.append(file_item)
            continue
        if pure_file:
            target = previous_target(group_label, sender, stamp)
            if target is not None:
                attach(target, file_item or {})
                continue
            pending_files.append(file_item or {"group": group_label, "sender": sender, "stamp": stamp, "event": event})
            continue
        if pending_files:
            remaining: list[dict[str, Any]] = []
            for item in pending_files:
                item_stamp = item.get("stamp")
                item_group = str(item.get("group") or "")
                item_sender = str(item.get("sender") or "")
                gap = None
                if stamp is not None and item_stamp is not None:
                    gap = (stamp - item_stamp).total_seconds()
                same_place = (not item_group or item_group == group_label) and (item_sender == sender)
                if gap is not None and 0 <= gap <= 30 and same_place:
                    attach(event, item)
                    continue
                if gap is not None and gap > 30:
                    if item.get("event") is not None:
                        events.append(item["event"])
                    continue
                remaining.append(item)
            pending_files = remaining
        if events:
            previous = events[-1]
            gap = _minutes_between(previous.last_ts, event.first_ts)
            same_sender = bool(set(previous.senders) & set(event.senders))
            same_group = bool(set(previous.groups) & set(event.groups))
            continuation = event.evidence.startswith(("这个", "上述", "以上", "补充", "另外", "具体", "补发", "附件"))
            # 独立短提醒（如「还有5位团员，请尽快填写」）必须保留为单独一条待核验，
            # 只有链接/附件/明确的接续语才并回上一条事件。
            attachment_follow = event.evidence.lstrip().startswith(("[文件", "[图片", "[视频", "[语音", "[合并"))
            supplement = (
                same_group
                and gap is not None
                and gap <= 180
                and (is_link_only(event.evidence) or continuation or (attachment_follow and gap <= 15))
            )
            if same_group and gap is not None and (
                (same_sender and gap <= 30 and continuation)
                or (supplement and (same_sender or attachment_follow or is_link_only(event.evidence)))
            ):
                previous.source_ids = list(dict.fromkeys(previous.source_ids + event.source_ids))
                previous.updates.append("补充：%s" % event.evidence[:40])
                if not previous.venue and event.venue:
                    previous.venue = event.venue
                if not previous.deadline.value and event.deadline.value:
                    previous.deadline = event.deadline
                    previous.status = "updated"
                    previous.content = event.content or previous.content
                previous.audience = list(dict.fromkeys(previous.audience + event.audience))
                previous.eligibility = list(dict.fromkeys(previous.eligibility + event.eligibility))
                previous.links = list(dict.fromkeys(previous.links + event.links))
                previous.materials = list(dict.fromkeys(previous.materials + event.materials))
                previous.attachments = list(dict.fromkeys(previous.attachments + event.attachments))
                previous.last_ts = max(previous.last_ts, event.last_ts)
                continue
        # 普通附件（文件名也不是通知类）不单独成条：只会在汇报里制造噪声。
        if features.kind == "attachment":
            continue
        events.append(event)
    for item in pending_files:
        if item.get("event") is not None:
            events.append(item["event"])
    merged = aggregate(events)
    for event in merged:
        event.priority = priority_of(event, now or dt.datetime.now(TZ))
    return merged, profiles


def analyse_message(
    message: Mapping[str, Any],
    user: UserProfile,
    *,
    group_name: str = "",
    now: dt.datetime | None = None,
) -> tuple[Event | None, Features, SourceProfile]:
    """单条消息的确定性抽取（收件箱/逐条判定用）。"""
    row = dict(message)
    if group_name and not row.get("group_name"):
        row["group_name"] = group_name
    group_id = str(row.get("group_id") or "")
    name = str(row.get("group_name") or group_id)
    profile = classify_source(group_id, name, [row])
    features = message_features(row, profile, user)
    event = extract_event(row, features, profile, user)
    if event is not None:
        event.priority = priority_of(event, now or dt.datetime.now(TZ))
    return event, features, profile


def report(
    rows: Sequence[Mapping[str, Any]],
    user: UserProfile | None = None,
    *,
    now: dt.datetime | None = None,
) -> str:
    profile = user or UserProfile(grade="2024", college="工商管理学院", roles=("团员", "入党积极分子", "学员"))
    events, _profiles = analyse(rows, profile, now=now)
    return render_report(events, now=now)
