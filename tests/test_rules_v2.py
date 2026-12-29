# -*- coding: utf-8 -*-
"""rules_v2 分层算法的动态测试：用真实样本片段验证时间、对象、合并与分流。"""

from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path

from noti.domain import rules_v2 as r

TZ = dt.timezone(dt.timedelta(hours=8))
USER = r.UserProfile(
    grade="2024",
    college="工商管理学院",
    class_name="工商242",
    roles=("团员", "入党积极分子", "学员"),
)


def msg(text: str, *, group_id: str = "387277659", name: str = "工商242通知群（新）",
        ts: str = "2026-11-15T10:00:00+08:00", sender: str = "殷梓瑜", role: str = "admin",
        message_id: str = "", segments=None) -> dict:
    return {
        "group_id": group_id,
        "group_name": name,
        "text": text,
        "ts": ts,
        "sender_name": sender,
        "sender_id": "1",
        "role": role,
        "message_id": message_id or text[:8],
        "segments": segments or [],
    }


class DeadlineTests(unittest.TestCase):
    def test_absolute_deadline(self):
        base = dt.datetime(2026, 11, 15, 10, 0, tzinfo=TZ)
        deadline = r.extract_deadline("请务必于11月18日（周三）下午16：00前填写此链接。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))
        self.assertEqual(deadline.precision, "minute")
        self.assertEqual(deadline.kind, "submit")

    def test_relative_hours(self):
        base = dt.datetime(2026, 11, 13, 22, 42, tzinfo=TZ)
        deadline = r.extract_deadline("若公示有问题，请于文件发出12h内反馈。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 14, 10, 42, tzinfo=TZ))

    def test_event_start_is_not_deadline(self):
        base = dt.datetime(2026, 11, 15, 10, 0, tzinfo=TZ)
        deadline = r.extract_deadline("党校第三课将于11月20日（周五）晚上18:30在910会议室召开。", base)
        self.assertIsNone(deadline.value)
        start, _ = r.extract_event_start("党校第三课将于11月20日（周五）晚上18:30在910会议室召开。", base)
        self.assertEqual(start, dt.datetime(2026, 11, 20, 18, 30, tzinfo=TZ))

    def test_unresolved_relative_event(self):
        deadline = r.extract_deadline("心得于下次党课开始前交给组长。", dt.datetime(2026, 11, 15, tzinfo=TZ))
        self.assertIsNone(deadline.value)
        self.assertTrue(deadline.unresolved)

    def test_time_only_deadline_uses_message_date(self):
        base = dt.datetime(2026, 11, 2, 10, 11, tzinfo=TZ)
        deadline = r.extract_deadline("有需要的同志可以在14：00之前填写在线表格。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 2, 14, 0, tzinfo=TZ))


class AudienceTests(unittest.TestCase):
    def test_grade_mismatch_is_unrelated(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["2025级"], action_class="mandatory")
        self.assertEqual(r.relevance_of(event, USER)[0], "unrelated")

    def test_role_unknown_needs_review(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["体委"], action_class="mandatory")
        self.assertEqual(r.relevance_of(event, USER)[0], "unknown")
        self.assertEqual(r.final_class(event), "B")

    def test_generic_audience_beats_role(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["各位同学", "体委"], action_class="mandatory")
        event.relevance, _ = r.relevance_of(event, USER)
        self.assertEqual(event.relevance, "related")
        self.assertEqual(r.final_class(event), "A")

    def test_optional_with_strict_eligibility_is_b(self):
        event = r.Event(event_id="x", category="volunteer", title="志愿者", action="报名",
                        action_class="optional", relevance="related", eligibility_strict=True)
        self.assertEqual(r.final_class(event), "B")

    def test_optional_role_only_is_c(self):
        event = r.Event(event_id="x", category="volunteer", title="青委活动", action="参加",
                        action_class="optional", relevance="unknown", audience=["青委"])
        self.assertEqual(r.final_class(event), "C")


class EventAggregationTests(unittest.TestCase):
    def test_deadline_update_merges_into_one_event(self):
        rows = [
            msg("请各体委通知到位：体测成绩有问题的同学请务必于10月28日（周三）下午17：00前填写此链接。",
                ts="2026-10-27T12:07:00+08:00", message_id="m1"),
            msg("请各位体育委员通知到位：体测成绩有问题的同学请务必于11月13日下午17：00前填写此链接。",
                ts="2026-11-12T18:31:00+08:00", message_id="m2"),
            msg("请各体委通知到位：体测成绩有问题的同学请务必于11月18日（周三）下午16：00前填写此链接。",
                ts="2026-11-15T20:18:00+08:00", message_id="m3"),
        ]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))
        self.assertEqual(len(event.source_ids), 3)
        self.assertEqual(event.status, "updated")

    def test_cancel_marks_event_cancelled(self):
        rows = [
            msg("请全体同学于11月20日18:00前提交材料。", ts="2026-11-15T10:00:00+08:00", message_id="m1"),
            msg("通知：本次材料收集取消，无需提交。", ts="2026-11-16T10:00:00+08:00", message_id="m2"),
        ]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].status, "cancelled")
        # 用户偏好：与本人相关的取消通知属于「必须知悉」，不是直接过滤。
        self.assertEqual(r.final_class(events[0]), "D")

    def test_volunteer_stays_optional_even_if_urgent(self):
        rows = [msg("【志愿者招募】现招募5名志愿者，明天18:00截止，欢迎报名。",
                     ts="2026-11-20T10:00:00+08:00", message_id="m1")]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 20, 12, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "C")

    def test_short_reminder_is_review_not_must_do(self):
        rows = [msg("还有5位团员，请尽快填写。", ts="2026-11-15T10:00:00+08:00", message_id="m1")]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 15, 12, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "B")


class SampleReplayTests(unittest.TestCase):
    """有真实样本时做一次回放，防止规则改动把 A 类放大或把事件合并打散。"""

    def test_sample_replay_shapes(self):
        path = Path(__file__).resolve().parents[2] / "_artifacts" / "qq-samples-rulesv2" / "watched_messages.jsonl"
        if not path.is_file():
            self.skipTest("样本不存在")
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        user = r.UserProfile(grade="2024", college="工商管理学院", roles=("团员", "入党积极分子", "学员"))
        now = r.parse_ts(rows[-1]["ts"])
        events, profiles = r.analyse(rows, user, now=now)
        self.assertGreater(len(events), 100)
        self.assertLess(len(events), len(rows))
        self.assertEqual(profiles["599288673"].role, "community")
        self.assertEqual(profiles["387277659"].role, "notice")
        classes = [r.final_class(event) for event in events]
        self.assertGreater(classes.count("A"), 0)
        # A 类不能占绝对多数：全体 9877 条消息里大量是闲聊/知悉型。
        self.assertLess(classes.count("A") / len(events), 0.35)


class RulesV3BehaviorTests(unittest.TestCase):
    """规则 v3：对象不被 @全体 盖掉、公示/可选/提醒分桶、按周隔离、附件归并。"""

    NOW = dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ)

    def test_at_all_does_not_override_specific_role_audience(self):
        audience = r.extract_audience("请各体委通知到位：体测成绩有问题的同学请于11月18日16:00前填写。@全体成员")
        self.assertIn("体委", audience)
        self.assertNotIn("全体成员", audience)

    def test_info_publicity_is_d_info_bucket(self):
        rows = [msg("【公示】本学期卫生检查结果已上传，可查阅。", message_id="info-1")]
        events, _ = r.analyse(rows, USER, now=self.NOW)
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "D")
        self.assertEqual(r.bucket_of(events[0]), "info")
        self.assertEqual(r.bucket_label(events[0]), "了解知悉")

    def test_optional_volunteer_recruitment_stays_c(self):
        rows = [msg("【志愿者招募】现招募5名志愿者，明天18:00截止，欢迎报名。", message_id="vol-1")]
        events, _ = r.analyse(rows, USER, now=self.NOW)
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "C")
        self.assertEqual(r.bucket_of(events[0]), "optional")

    def test_short_reminder_is_not_swallowed_by_previous_event(self):
        rows = [
            msg("请大家在今天下午16:00前将信息填写好", ts="2026-11-22T14:09:38+08:00", message_id="rem-1"),
            msg("还有5位团员，请尽快填写", ts="2026-11-22T16:05:22+08:00", message_id="rem-2"),
        ]
        events, _ = r.analyse(rows, USER, now=self.NOW)
        self.assertEqual(len(events), 2, [event.source_ids for event in events])
        reminder = next(event for event in events if "rem-2" in event.source_ids)
        self.assertEqual(r.final_class(reminder), "B")
        self.assertIsNone(reminder.deadline.value)

    def test_weekly_publicity_with_same_pattern_stays_separate(self):
        rows = [
            msg("【校风督察部查寝结果】现上传【校风督察部252学期第4周卫生检查情况通报及优秀寝室公示】"
                "若公示性文件存在问题请于文件发出12h内反馈，我们将统一进行更正。@全体成员",
                ts="2026-03-28T20:26:46+08:00", sender="刘彦睿", message_id="week-4"),
            msg("【校风督察部查寝结果】现上传【校风督察部252学期第7周卫生检查情况通报及优秀寝室公示】"
                "若公示性文件存在问题请于文件发出12h内反馈，我们将统一进行更正。@全体成员",
                ts="2026-04-17T18:10:11+08:00", sender="刘彦睿", message_id="week-7"),
        ]
        events, _ = r.analyse(rows, USER, now=r.parse_ts("2026-04-18T12:00:00+08:00"))
        self.assertEqual(len(events), 2, [event.source_ids for event in events])
        first = next(event for event in events if "week-4" in event.source_ids)
        self.assertEqual(first.deadline.value, dt.datetime(2026, 3, 29, 8, 26, 46, tzinfo=TZ))

    def test_attachment_follow_merges_into_parent_notice(self):
        rows = [
            msg("现上传第4周卫生检查公示，有问题请在文件发出12h内反馈。", ts="2026-03-28T20:26:46+08:00",
                sender="刘彦睿", message_id="att-1"),
            msg("[文件:校风督察部第四周卫生检查情况汇总及优秀寝室公示.docx]", ts="2026-03-28T20:26:54+08:00",
                sender="刘彦睿", message_id="att-2", segments=[{"type": "file"}]),
        ]
        events, _ = r.analyse(rows, USER, now=r.parse_ts("2026-03-29T12:00:00+08:00"))
        self.assertEqual(len(events), 1)
        self.assertIn("att-2", events[0].source_ids)

    def test_event_payload_roundtrip_and_bucket(self):
        rows = [msg("请全体同学于11月20日18:00前提交材料。", message_id="rt-1")]
        events, _ = r.analyse(rows, USER, now=self.NOW)
        payload = r.event_to_payload(events[0])
        restored = r.event_from_payload(json.loads(json.dumps(payload, ensure_ascii=False)))
        self.assertIsNotNone(restored)
        self.assertEqual(r.final_class(restored), r.final_class(events[0]))
        self.assertEqual(r.bucket_of(restored), "must")
        self.assertEqual(restored.audience, events[0].audience)
        self.assertEqual(restored.deadline.value, events[0].deadline.value)


class RulesV3AuditRegressionTests(unittest.TestCase):
    """真实样本审查确认的漏报/误报：年级写法、转发对象、公示、取消误判、周会合并、点名取消。"""

    NOW = dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ)

    def _events(self, rows):
        events, _ = r.analyse(rows, USER, now=self.NOW)
        return events

    def test_unicode_grade_ranges_and_lists_expand_to_all_years(self):
        self.assertEqual(
            r.extract_audience("2026年学生体质健康测试将对24—26级学生进行测试，测试对象：24、25、26 级全体本科生"),
            ["2024级", "2025级", "2026级", "全体本科生"],
        )
        self.assertEqual(
            r.extract_audience("24‑25级各班同学：现公示晨读时间选择情况。"),
            ["2024级", "2025级", "各班"],
        )
        self.assertEqual(
            r.extract_audience("招募对象：工商管理学院24-26级同学"),
            ["2024级", "2025级", "2026级", "工商管理学院"],
        )

    def test_college_name_in_audience_is_not_misread_as_class(self):
        text = "1 招募对象\n工商管理学院24-26级同学\n2 报名方式：填写报名链接"
        audience = r.extract_audience(text)
        self.assertIn("工商管理学院", audience)
        self.assertNotIn("工商管理学院24", audience)
        event = r.Event(event_id="x", category="activity", title="合唱招募", action="报名",
                        audience=audience, action_class="optional",
                        first_ts="2026-10-20T20:50:08+08:00")
        self.assertEqual(r.relevance_of(event, USER)[0], "related")

    def test_relayed_cancellation_reaches_class_students_as_info(self):
        events = self._events([
            msg("【本学期晨读晨点取消通知】各位纪委大大：晚上好，252学期晨读晨点于5月29日正式结束，"
                "请各位纪委大大将此通知转发至班群，提醒班级同学知悉，收到请回复。@全体成员",
                ts="2026-05-30T20:27:44+08:00", message_id="relay-1"),
        ])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].status, "cancelled")
        self.assertEqual(r.final_class(events[0]), "D")
        self.assertEqual(r.bucket_of(events[0]), "info")

    def test_retake_course_notice_is_not_filtered_for_upperclassman(self):
        rows = [msg("学习部：关于261学期《军事理论》线上必修课开课通知：学习对象：2026级全体新生、"
                    "需重修该课程的老生；课程学习截止2027年1月6日 23:59；请各位有需求同学提前完成学习任务。",
                    ts="2026-11-11T11:40:43+08:00", message_id="retake-1")]
        event = self._events(rows)[0]
        self.assertEqual(event.relevance, "related")
        self.assertNotEqual(r.final_class(event), "E")

    def test_community_technical_changelog_is_not_a_notice(self):
        profile = r.SourceProfile("599288673", "skp官方内部群", role="community", notice_prior=0.001)
        features = r.message_features(
            msg("1更新内容：解决部分机型安装失败问题；2 下载地址见群文件 @全体成员",
                group_id="599288673", name="skp官方内部群", message_id="tech-1"),
            profile, USER,
        )
        self.assertEqual(features.kind, "chat")

    def test_publicity_with_feedback_deadline_is_info_not_must(self):
        rows = [msg("【晨读自选时间公示②】24-25级各班同学：现将晨读时间选择情况公示如下，请各位同学及时查阅。"
                    "若对公示情况存疑，请于9月28日（明天）14:00前反馈给我。逾期将不再受理修改申请。@all",
                    ts="2026-09-28T21:38:40+08:00", message_id="pub-1")]
        event = self._events(rows)[0]
        self.assertEqual(r.final_class(event), "D")
        self.assertEqual(r.bucket_of(event), "info")
        self.assertEqual(event.deadline.value, dt.datetime(2026, 9, 28, 14, 0, tzinfo=TZ))

    def test_opt_out_clause_does_not_cancel_insurance_notice(self):
        rows = [msg("各位同学：24级学生参加大学生居民医保，个人无需缴纳费用。一、选择参加医保的同学，"
                    "无需填写相关附件表格，无需提交材料，由学校统一登记办理。二、选择放弃参保的同学，"
                    "须本人携带身份证前往办公室现场办理。", ts="2026-09-16T15:18:09+08:00", message_id="ins-1")]
        event = self._events(rows)[0]
        self.assertNotEqual(event.status, "cancelled")
        self.assertNotEqual(r.final_class(event), "E")

    def test_volunteer_blacklist_sentence_does_not_cancel_recruitment(self):
        rows = [msg("【第四届国际会议志愿者招募通知】各位青委大大：现需招募各个岗位的志愿者若干，"
                    "有意向的同学请填写该报名链接。报名后临时取消的同学将列入志愿者黑名单，"
                    "请各班青协委员积极转发此通知至班级群。@全体成员",
                    ts="2026-11-06T22:01:10+08:00", message_id="vol-2")]
        event = self._events(rows)[0]
        self.assertNotEqual(event.status, "cancelled")
        self.assertEqual(r.final_class(event), "C")
        self.assertEqual(r.bucket_of(event), "optional")

    def test_lecture_and_preference_internship_are_optional_not_must(self):
        events = self._events([
            msg("各位同学大家好：本期就业育人大讲堂将于4月9日本周四晚上19:00开讲，活动参加方式："
                "抖音扫描二维码签到预约观看。教育厅会对我校观看情况进行考核。",
                ts="2026-04-09T09:36:54+08:00", message_id="lect-1"),
            msg("高顿教育江西分公司2026年度暑期实习生招募：招聘条件：1、年级不限；3、有运营经验优先；"
                "4、学生会职务者优先。简历投递：https://example.com",
                ts="2026-06-09T19:14:08+08:00", message_id="intern-1"),
        ])
        self.assertEqual([r.final_class(event) for event in events], ["C", "C"])
        self.assertEqual({r.bucket_of(event) for event in events}, {"optional"})

    def test_weekly_class_meetings_stay_separate_by_iso_week(self):
        rows = [
            msg("本周班会将由8-510和8-513共同完成[表情]", ts=stamp, message_id=f"meet-{index}")
            for index, stamp in enumerate((
                "2026-09-15T09:13:00+08:00",
                "2026-09-22T08:44:00+08:00",
                "2026-09-29T09:00:00+08:00",
            ))
        ]
        events = self._events(rows)
        self.assertEqual(len(events), 3, [event.source_ids for event in events])

    def test_short_countermand_cancels_recent_rollcall_event(self):
        rows = [
            msg("@all 待会下课后纪律班长会点名，请大家不要先行离开，收到拍拍我",
                ts="2026-11-20T19:15:41+08:00", group_id="1077440701", name="党校培训第一组", message_id="call-1"),
            msg("又不点了", ts="2026-11-20T19:26:51+08:00",
                group_id="1077440701", name="党校培训第一组", message_id="call-2"),
            msg("大家待会直接走吧", ts="2026-11-20T19:26:55+08:00",
                group_id="1077440701", name="党校培训第一组", message_id="call-3"),
        ]
        events = self._events(rows)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].status, "cancelled")
        self.assertEqual(r.final_class(events[0]), "D")
        self.assertIn("call-2", events[0].source_ids)
        self.assertNotIn("@all", events[0].title)

    def test_attachment_number_is_not_parsed_as_clock_deadline(self):
        base = dt.datetime(2026, 10, 13, 13, 50, tzinfo=TZ)
        deadline = r.extract_deadline(
            "4 测试前必须 正反面复印 “ 附件1：体质健康安全承诺书”签字，测试当日将承诺书上交至工作人员。",
            base,
        )
        self.assertIsNone(deadline.value)
        self.assertIsNone(r.find_clock("附件1：体质健康安全承诺书"))
        self.assertEqual(r.find_clock("下午14：30前"), (14, 30, "下午"))

    def test_group_number_announcement_is_info_not_must(self):
        rows = [msg("光盘新群如下：11群:907062124；12群:1129550308。后续将不再进行新群组建，"
                    "请大家不要重复进群@全体成员", ts="2026-10-10T20:33:13+08:00", message_id="grp-1")]
        event = self._events(rows)[0]
        self.assertEqual(r.final_class(event), "D")
        self.assertEqual(r.bucket_of(event), "info")


class RulesV3CalibrationRegressionTests(unittest.TestCase):
    """多智能体复核补丁 P1-P14 的回归：邮箱、护栏、日期、合并、附件、输出清洗。"""

    NOW = dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ)

    def _events(self, rows):
        events, _ = r.analyse(rows, USER, now=self.NOW)
        return events

    def test_email_survives_clean_and_deadline_after_email(self):
        text = "请发送至邮箱 student@example.edu.cn，截止时间为3月18日（本周六）20:00。"
        self.assertIn("student@example.edu.cn", r.clean(text))
        base = dt.datetime(2026, 4, 13, 11, 37, tzinfo=TZ)
        self.assertEqual(
            r.extract_deadline(text, base).value,
            dt.datetime(2026, 3, 18, 20, 0, tzinfo=TZ),
        )
        self.assertEqual(r.extract_venue("提交地点：student@example.edu.cn\n填表核对身份证号"), "")
        event = self._events([msg(text, ts="2026-04-13T11:37:00+08:00", message_id="mail-1")])[0]
        self.assertIn("student@example.edu.cn", event.action + event.evidence)

    def test_small_non_notice_group_stays_community_and_reply_is_not_action(self):
        rows = [
            msg("今天发布 v2.1 更新日志，修了几个 boot 问题。", group_id="900001", name="数码闲聊",
                sender="阿明", role="member", message_id="c-1"),
            msg("[回复] 今晚发你 boot 修补不了了吗", group_id="900001", name="数码闲聊",
                sender="阿明", role="member", message_id="c-2"),
        ]
        profile = r.classify_source("900001", "数码闲聊", rows)
        self.assertEqual(profile.role, "community")
        self.assertEqual(profile.notice_prior, 0.0)
        event, features, _ = r.analyse_message(rows[1], USER)
        self.assertIsNone(event)
        self.assertFalse(features.has_action)

    def test_text_segments_do_not_add_media_bonus(self):
        row = msg("请于明天10:00前提交材料。", message_id="seg-1")
        plain = r.message_features(row, r.SourceProfile(group_id="387277659", name="通知群", role="notice"), USER)
        text_only = r.message_features(
            msg("请于明天10:00前提交材料。", message_id="seg-2", segments=[{"type": "text", "text": "x"}]),
            r.SourceProfile(group_id="387277659", name="通知群", role="notice"),
            USER,
        )
        rich = r.message_features(
            msg("请于明天10:00前提交材料。", message_id="seg-3", segments=[{"type": "image", "file": "a.jpg"}]),
            r.SourceProfile(group_id="387277659", name="通知群", role="notice"),
            USER,
        )
        self.assertEqual(text_only.score, plain.score)
        self.assertEqual(rich.score, plain.score + 1)

    def test_pure_info_and_passive_host_are_info_not_must(self):
        samples = [
            "这是分组情况，请大家查看。",
            "本周班会将由8-510和8-513共同组织完成。",
            "现对学年鉴定表填写中出现较多的问题进行统一解答：入党时间填写转预备党员的时间。",
            "恭喜以上班级投稿成功入选，入选的同学可加德育相关综测分，请各位查收并积极转发鼓励。",
        ]
        for index, text in enumerate(samples):
            event, _, _ = r.analyse_message(msg(text, message_id="info-%d" % index), USER)
            self.assertIsNotNone(event, text)
            self.assertEqual(event.action_class, "info", text)
            self.assertEqual(r.final_class(event), "D", text)

    def test_optional_and_required_boundaries(self):
        event, _, _ = r.analyse_message(msg("每位同学都需要报名参加哦，请尽快完成。", message_id="opt-1"), USER)
        self.assertEqual(event.action_class, "mandatory")
        self.assertIn(r.final_class(event), ("A", "B"))

        event, _, _ = r.analyse_message(
            msg("本次活动仅可参与一次，请全体同学务必按时提交报名表。", message_id="opt-2"), USER
        )
        self.assertEqual(event.action_class, "mandatory")
        self.assertIn(r.final_class(event), ("A", "B"))

        event, _, _ = r.analyse_message(
            msg("2026年春季普通话水平测试报名：请同学们于5月9日前登录网站报名，"
                "考试当天请务必带好身份证参加考试。", message_id="opt-3"),
            USER,
        )
        self.assertEqual(event.action_class, "optional")
        self.assertEqual(r.final_class(event), "C")

        event, _, _ = r.analyse_message(
            msg("请各班确认参与人员后扫码进群并填写链接，截止时间为9月15日20:00。", message_id="opt-4"),
            USER,
        )
        self.assertEqual(event.action_class, "optional")
        self.assertEqual(r.final_class(event), "C")

    def test_strict_eligibility_and_materials_extraction(self):
        for text in ("年级不限", "专业不限", "年龄不限", "每人限自愿修读一个微专业", "报名期限", "仅限pc端"):
            self.assertFalse(r._strict_eligibility(text, []), text)
        for text in ("限男生", "须持教师资格证", "专业前50%", "名额有限", "扎实的知识功底"):
            self.assertTrue(r._strict_eligibility(text, []), text)
        values = r.extract_eligibility("选课相关问题仅限9月21日可致电咨询，请同学们按时完成。")
        self.assertFalse(any("致电" in value or "月" in value for value in values))
        self.assertEqual(
            r.extract_materials(
                "需提前准备的材料如下：\n1 先进班集体简介（只交电子稿）\n2 班级材料（纸质稿电子稿各一份）\n"
                "3 班级打擂PPT（PPT版及PDF版）"
            ),
            ["先进班集体简介", "班级材料", "班级打擂PPT"],
        )
        self.assertIn("纸质缓考申请表", r.extract_materials("请准备相关材料附件，并手写纸质缓考申请表。"))
        self.assertEqual(r.extract_materials("请自备电动车、电瓶车。"), ["电动车", "电瓶车"])

    def test_date_ranges_24h_and_course_start(self):
        base = dt.datetime(2026, 9, 21, 17, 0, tzinfo=TZ)
        self.assertEqual(
            r.extract_deadline("报名时间：2026年9月19日至9月23日晚上20:00", base).value,
            dt.datetime(2026, 9, 23, 20, 0, tzinfo=TZ),
        )
        self.assertEqual(
            r.extract_deadline("报名时间：2026年10月19日（下周一）—10月22日（下周四）17:00", base).value,
            dt.datetime(2026, 10, 22, 17, 0, tzinfo=TZ),
        )
        self.assertIsNone(
            r.extract_deadline("2026年7月3日（明天）开启正式选课，请大家及时操作。", base).value
        )
        self.assertEqual(
            r.extract_deadline("截至9月26日下午情况如下，请于9月27日18:00前反馈。", base).value,
            dt.datetime(2026, 9, 27, 18, 0, tzinfo=TZ),
        )
        rows = [msg("报名时间：2025年10月20日-11月15日24点前，请同学们报名。",
                    ts="2026-10-20T08:56:17+08:00", message_id="roll-1")]
        event = self._events(rows)[0]
        self.assertEqual(event.deadline.value, dt.datetime(2026, 11, 15, 23, 59, tzinfo=TZ))
        self.assertTrue(event.needs_review)

    def test_fake_clock_and_soft_deadline(self):
        base = dt.datetime(2026, 10, 18, 12, 0, tzinfo=TZ)
        for text in (
            "[文件:附件2：XX班2026第三季度线下补缴团费人员信息汇总(1).xlsx]",
            "附件4：2026年秋季开学报到注册学生名单（上.xls",
            "5 点击观看课程开始观看学习内容，需连续学习2天以上，累计完成7天学习且获得100学习积分后，即可领取活动官方证书",
        ):
            self.assertIsNone(r.extract_deadline(text, base).value, text)
        self.assertEqual(
            r.extract_deadline("今晚8点交作业", base).value,
            dt.datetime(2026, 10, 18, 20, 0, tzinfo=TZ),
        )
        self.assertIsNone(r.extract_deadline("活动开始前30分钟内签到", base).value)

    def test_event_start_cross_line_and_deadline_exclusion(self):
        base = dt.datetime(2026, 9, 13, 9, 0, tzinfo=TZ)
        cases = [
            ("1️⃣缴纳时间：3月8日12:00前", None),
            ("⏰截止时间：9月23日（周三）晚上22:00", None),
            ("⏰活动时间：\n11月12日（周四）16:00-18:00", dt.datetime(2026, 11, 12, 16, 0, tzinfo=TZ)),
            ("📅 活动时间：\n2026年3月27-29日\n9：30-17：30", dt.datetime(2026, 3, 27, 9, 30, tzinfo=TZ)),
            ("⏰活动时间：\n 9月20号（今天）下午15:30-17:00", dt.datetime(2026, 9, 20, 15, 30, tzinfo=TZ)),
            ("⏰活动时间：\n 9月22日—10月12日", dt.datetime(2026, 9, 22, 0, 0, tzinfo=TZ)),
            ("⏰活动时间\n2026 年 10 月 16 日 —10 月 18 日，每日9:30-17:30",
             dt.datetime(2026, 10, 16, 9, 30, tzinfo=TZ)),
            ("时间：9月13日(今天）\n21:20-22:00", dt.datetime(2026, 9, 13, 21, 20, tzinfo=TZ)),
        ]
        for text, expected in cases:
            self.assertEqual(r.extract_event_start(text, base)[0], expected, text)

    def test_forced_verification_tasks_are_must(self):
        event, _, _ = r.analyse_message(
            msg("关于退改选后课程表核查提醒：请通知本班同学，9月20日务必登录教务系统查看最新课程表。",
                message_id="ver-1"),
            USER,
        )
        self.assertEqual(event.action_class, "mandatory")
        self.assertIn(r.final_class(event), ("A", "B"))
        self.assertEqual(r.bucket_of(event), "must")

        event, _, _ = r.analyse_message(
            msg("【相关文件】已上传，请同学们及时核对教材费用。", message_id="ver-2"), USER
        )
        self.assertEqual(event.action_class, "mandatory")
        self.assertEqual(r.final_class(event), "B")
        self.assertEqual(r.bucket_of(event), "must")

        event, _, _ = r.analyse_message(
            msg("【公示】本学期卫生检查结果已上传，可查阅。", message_id="ver-3"), USER
        )
        self.assertEqual(event.action_class, "info")
        self.assertEqual(r.final_class(event), "D")

        event, _, _ = r.analyse_message(msg("请登录系统查询个人补考成绩。", message_id="ver-4"), USER)
        self.assertNotEqual(r.final_class(event), "A")

    def test_merge_conservative_updates_and_online_class_meeting(self):
        rows = [
            msg("2025-2026学年企业奖助学金工作正在开展，申报的同学请于10月14日中午12:00前填写下方链接。",
                ts="2026-10-08T10:00:00+08:00", message_id="mg-1"),
            msg("单项奖先进个人工作正在进行，需申报单项奖的同学请于10月9日下午14:00前提交材料。",
                ts="2026-10-08T10:12:00+08:00", message_id="mg-2"),
            msg("因部分班级国家励志奖学金无符合条件同学，现收集候补同学信息，截止时间：9月21日晚21:00。",
                ts="2026-09-21T10:00:00+08:00", message_id="mg-3"),
            msg("请注意，由于放假时间调整，本科生学费减免工作截止时间到9月21号晚上19:00。",
                ts="2026-09-21T10:30:00+08:00", message_id="mg-4"),
            msg("261学期返校通知：请同学们于9月13日20:00前填写返校信息表。",
                ts="2026-09-12T10:00:00+08:00", message_id="mg-5"),
            msg("261学期返校报到注册通知：请同学们9月13日22:00前在宿舍等候登记。",
                ts="2026-09-13T10:00:00+08:00", message_id="mg-6"),
            msg("本周班会将由8-510和8-513共同完成。", ts="2026-09-15T09:13:00+08:00", message_id="mg-7"),
            msg("今天下午两点班会改为线上会议，腾讯会议：123-456-789，请全体同学互相转告@全体成员。",
                ts="2026-09-15T12:00:00+08:00", message_id="mg-8"),
        ]
        events = self._events(rows)
        by_source = {sid: event for event in events for sid in event.source_ids}
        self.assertIsNot(by_source["mg-1"], by_source["mg-2"])
        self.assertEqual(by_source["mg-1"].deadline.value, dt.datetime(2026, 10, 14, 12, 0, tzinfo=TZ))
        self.assertEqual(by_source["mg-2"].deadline.value, dt.datetime(2026, 10, 9, 14, 0, tzinfo=TZ))
        self.assertIsNot(by_source["mg-3"], by_source["mg-4"])
        self.assertEqual(by_source["mg-3"].deadline.value, dt.datetime(2026, 9, 21, 21, 0, tzinfo=TZ))
        self.assertEqual(by_source["mg-4"].deadline.value, dt.datetime(2026, 9, 21, 19, 0, tzinfo=TZ))
        self.assertEqual(by_source["mg-4"].category, "fee")
        self.assertIsNot(by_source["mg-5"], by_source["mg-6"])
        self.assertEqual(by_source["mg-5"].deadline.value, dt.datetime(2026, 9, 13, 20, 0, tzinfo=TZ))
        self.assertEqual(by_source["mg-6"].deadline.value, dt.datetime(2026, 9, 13, 22, 0, tzinfo=TZ))
        meeting = by_source["mg-7"]
        self.assertIs(meeting, by_source["mg-8"])
        self.assertEqual(meeting.status, "updated")
        self.assertEqual(meeting.venue, "腾讯会议")

    def test_pure_cancellation_notice_is_info_cancelled(self):
        event, _, _ = r.analyse_message(
            msg("由于天气原因，明日晨读晨点均取消，请各位同学注意。", message_id="cancel-info-1"), USER
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.status, "cancelled")
        self.assertEqual(event.action_class, "info")
        self.assertEqual(r.final_class(event), "D")

    def test_orphan_attachment_merges_into_following_notice(self):
        rows = [
            msg("[文件:操作说明.docx]", ts="2026-09-12T11:41:23+08:00", message_id="att-before",
                segments=[{"type": "file", "file_name": "操作说明.docx"}]),
            msg("注册流程请查看下方文件，于9月20日前完成。", ts="2026-09-12T11:41:24+08:00",
                message_id="att-parent"),
        ]
        events = self._events(rows)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertIn("att-before", event.source_ids)
        self.assertIn("att-parent", event.source_ids)
        self.assertIn("操作说明.docx", event.attachments)
        self.assertTrue(any("补充附件：操作说明.docx" in item for item in event.updates))
        self.assertTrue(r.is_attachment_only(rows[0]))

    def test_marketing_ad_filtered_and_role_narrative_not_audience(self):
        event, _, _ = r.analyse_message(
            msg("成长教练【情绪压力专项】课程报名：请于10月1日前扫码报名，扫码上车。", message_id="ad-1"),
            USER,
        )
        self.assertIsNotNone(event)
        self.assertEqual(event.relevance, "unrelated")
        self.assertEqual(r.final_class(event), "E")

        audience = r.extract_audience("本期特邀重磅嘉宾、某集团财经与运营部部长亲临现场，欢迎同学们参加。")
        self.assertNotIn("部长", audience)
        audience = r.extract_audience("现面向大家招募2026级迎新活动志愿者，请有意向的同学报名。")
        self.assertIn("大家", audience)
        self.assertNotEqual(audience, ["2026级"])
        audience = r.extract_audience("赛事仅面向在校女大学生，请报名。")
        self.assertTrue(any("女大学生" in item for item in audience))
        self.assertIn("留校学生", r.extract_audience("活动对象\n我院全体留校学生"))
        audience = r.extract_audience("各位班支大大：测评对象：在校学习一年及以上的在籍学生")
        self.assertIn("班支", audience)
        self.assertIn("在籍学生", audience)

    def test_url_action_and_title_cleanup(self):
        self.assertEqual(
            r.extract_links("报名 https://example.com/form/abc并加入群聊"),
            ["https://example.com/form/abc"],
        )
        self.assertEqual(
            r.extract_links("https://example.com/form/abc/@全体成员"),
            ["https://example.com/form/abc/"],
        )
        self.assertEqual(r.extract_links("https://example.com/form/abc/[表情]"), ["https://example.com/form/abc/"])
        action = r.action_of("4️⃣报名截止时间：\n请于9月18日24:00前将视频发送至邮箱 art@example.edu.cn")
        self.assertFalse(action.startswith("4"))
        self.assertIn("发送", action)
        action = r.action_of(
            "⭕检查人员工作情况可通过以下链接进行反馈：https://example.com/f/1\n"
            "🔥请提醒班级同学注意及时整理寝室内务，确保查寝时至少一人在寝。"
        )
        self.assertIn("整理寝室内务", action)
        self.assertNotIn("检查人员工作情况", action)
        self.assertNotIn("相关文件", r._title_from("【相关文件】\n关于2026年测试报名的通知"))
        self.assertIn("新闻稿", r._title_from("【2025版】工商管理学院新闻稿相关细则"))
        self.assertIn("第二次党课", r._title_from("【腾讯文档】【第二次党课】统计课程冲突情况"))
        title = r._title_from("【转校大委督查部】\n校文明寝室批次第10次查寝通知：")
        self.assertNotIn("转校大委", title)
        self.assertIn("查寝", title)
        self.assertEqual(r.extract_issuer("【关于举办测试活动的通知】"), "")
        self.assertEqual(r.extract_issuer("【非机动车办理通知】"), "")
        self.assertEqual(r.extract_issuer("学习部：各位同学你们好"), "学习部")

    def test_venue_extraction_excludes_time_scope_and_email(self):
        self.assertEqual(r.extract_venue("在查寝时间内要保证寝室有人，准备接受检查"), "")
        self.assertEqual(r.extract_venue("存在已选同一门课程、时间冲突、超学分上限或跨校区等任一情况者"), "")
        self.assertEqual(r.extract_venue("将对23-25级在校本科生寝室进行违规电器检查"), "")
        self.assertEqual(r.extract_venue("请在11月5日22:00前交于八栋楼下"), "八栋楼下")
        self.assertEqual(r.extract_venue("在6月1日14:00前提交至七栋一楼桌面处"), "七栋一楼桌面处")
        self.assertEqual(r.extract_venue("工作地点：线上\r\r2 志愿时长按实际计算"), "线上")
        self.assertEqual(r.extract_venue("纸质版将在9月16日班会现场发放"), "")
        self.assertEqual(r.extract_venue("明天12:00前填写完以下问卷哦"), "")
        self.assertEqual(r.extract_venue("提交地点：student@example.edu.cn"), "")
        self.assertEqual(r.extract_venue("讲座将于11月20日18:30在910会议室召开"), "910会议室")
        self.assertEqual(r.extract_venue("地点：麦庐大礼堂"), "麦庐大礼堂")

    def test_categories_multi_label_roundtrip(self):
        cats = r.categories_of("期末考试报名通知：请于12月30日前报名参加期末考试。")
        self.assertEqual(cats[0], "exam")
        self.assertIn("registration", cats)
        # 报告厅是场所不是作业类。
        self.assertEqual(r.category_of("就业讲座在报告厅举办，欢迎参加。"), "meeting")
        event = r.Event(event_id="x", category="exam", title="考试报名",
                        action="报名", categories=cats)
        restored = r.event_from_payload(r.event_to_payload(event))
        self.assertEqual(restored.categories, cats)
        # 旧 payload 无 categories 时由主类别兜底。
        legacy = r.event_to_payload(event)
        del legacy["categories"]
        self.assertEqual(r.event_from_payload(legacy).categories, ["exam"])

    def test_completed_event_not_reminded_or_absorbing(self):
        done = r.Event(event_id="d", category="homework", title="高数作业",
                       action="提交高数作业", action_class="mandatory",
                       relevance="related", status="completed",
                       first_ts="2026-12-28T09:00:00+08:00",
                       last_ts="2026-12-28T09:00:00+08:00", source_ids=["d1"])
        self.assertEqual(r.final_class(done), "E")
        now = dt.datetime(2026, 12, 28, 12, 0, tzinfo=TZ)
        self.assertNotIn("高数作业", r.render_push_text([done], now=now))
        self.assertEqual(r.select_current([done], now=now), [])


if __name__ == "__main__":
    unittest.main()
