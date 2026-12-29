"""HTTP 路由表：路径 → (处理方法名, 是否免鉴权)。

只放数据，不 import webapp（避免循环依赖）。webapp 的 do_GET / do_POST 查表后调用
``getattr(self, 方法名)(path)``；处理方法仍在 webapp.py 里，所以测试对 webapp 模块级
对象的 patch 依然有效。

表里每一条都对应改造前 do_GET / do_POST 里的一条 ``if path == ...`` 分支，
tests/test_routes.py 会核对两边一一对应。
"""

from __future__ import annotations

GET_ROUTES: dict[str, tuple[str, bool]] = {
    '/': ('_route_get_', False),  # GET
    '/api/announcements': ('_route_get_api_announcements', False),  # GET
    '/api/app/qr.png': ('_route_get_api_app_qr_png', False),  # GET
    '/api/backup': ('_route_get_api_backup', False),  # GET
    '/api/cloud/status': ('_route_get_api_cloud_status', False),  # GET
    '/api/cloud/profile': ('_route_get_api_cloud_profile', False),  # GET
    '/api/chaoxing/cookie/status': ('_route_get_api_chaoxing_cookie_status', False),  # GET
    '/api/chaoxing/courses': ('_route_get_api_chaoxing_courses', False),  # GET
    '/api/chaoxing/status': ('_route_get_api_chaoxing_status', False),  # GET
    '/api/config/audit': ('_route_get_api_config_audit', False),  # GET
    '/api/dingtalk/groups': ('_route_get_api_dingtalk_groups', False),  # GET
    '/api/dingtalk/status': ('_route_get_api_dingtalk_status', False),  # GET
    '/api/donate/qr.png': ('_route_get_api_donate_qr_png', True),  # GET
    '/api/donate/alipay.png': ('_route_get_api_donate_alipay_png', True),  # GET
    '/api/firewall/status': ('_route_get_api_firewall_status', False),  # GET
    '/api/groups/suggest': ('_route_get_api_groups_suggest', False),  # GET
    '/api/health': ('_route_get_health', True),  # GET
    '/api/history/fetch/status': ('_route_get_api_history_fetch_status', False),  # GET
    '/api/history/floor': ('_route_get_api_history_floor', False),  # GET
    '/api/hosting/status': ('_route_get_api_hosting_status', False),  # GET
    '/api/inbox': ('_route_get_api_inbox', False),  # GET
    '/api/inbox/classify/status': ('_route_get_api_inbox_classify_status', False),  # GET
    '/api/inbox/image': ('_route_get_api_inbox_image', False),  # GET
    '/api/insights': ('_route_get_api_insights', False),  # GET
    '/api/lab/rules': ('_route_get_api_lab_rules', False),  # GET
    '/api/lab/search': ('_route_get_api_lab_search', False),  # GET
    '/api/lab/status': ('_route_get_api_lab_status', False),  # GET
    '/api/meta': ('_route_get_api_meta', False),  # GET
    '/api/engine/doctor': ('_route_get_api_engine_doctor', False),  # GET
    '/api/engine/groups': ('_route_get_api_engine_groups', False),  # GET
    '/api/engine/install/status': ('_route_get_api_engine_install_status', False),  # GET
    '/api/engine/status': ('_route_get_api_engine_status', False),  # GET
    '/api/notices': ('_route_get_api_notices', False),  # GET
    '/api/onboarding': ('_route_get_api_onboarding', True),  # GET
    '/api/onboarding/next': ('_route_get_api_onboarding_next', True),  # GET
    '/api/onboarding/status': ('_route_get_api_onboarding_status', True),  # GET
    '/api/overview': ('_route_get_api_overview', False),  # GET
    '/api/pair/info': ('_route_get_api_pair_info', False),  # GET
    '/api/pair/pending': ('_route_get_api_pair_pending', False),  # GET
    '/api/pair/status': ('_route_get_api_pair_status', True),  # GET
    '/api/ping': ('_route_get_api_ping', True),  # GET
    '/api/qq/groups/status': ('_route_get_api_qq_groups_status', False),  # GET
    '/api/selfcheck': ('_route_get_api_selfcheck', False),  # GET
    '/api/settings': ('_route_get_api_settings', False),  # GET
    '/api/setup/status': ('_route_get_api_setup_status', False),  # GET
    '/api/sync/info': ('_route_get_api_sync_info', False),  # GET
    '/api/sync/qr.png': ('_route_get_api_sync_qr_png', False),  # GET
    '/api/sync/test': ('_route_get_api_sync_test', False),  # GET
    '/api/tasks': ('_route_get_api_tasks', False),  # GET
    '/api/tunnel/status': ('_route_get_api_tunnel_status', False),  # GET
    '/api/update': ('_route_get_api_update', False),  # GET
    '/api/wechat/connect/status': ('_route_get_api_wechat_connect_status', False),  # GET
    '/api/wechat/groups': ('_route_get_api_wechat_groups', False),  # GET
    '/api/wechat/status': ('_route_get_api_wechat_status', False),  # GET
    '/api/wecom/status': ('_route_get_api_wecom_status', False),  # GET
    '/api/wecom/personas': ('_route_get_api_wecom_personas', False),  # GET
    '/api/wecom/kb/documents': ('_route_get_api_wecom_kb_documents', False),  # GET
    '/api/wecom/memory': ('_route_get_api_wecom_memory', False),  # GET
    '/wecom/ai/callback': ('_route_get_wecom_ai_callback', True),  # GET
    '/calendar': ('_route_get_calendar', False),  # GET
    '/calendar.ics': ('_route_get_calendar_ics', False),  # GET
    '/floatball': ('_route_get_floatball', False),  # GET
    '/floatball.html': ('_route_get_floatball', False),  # GET
    '/health': ('_route_get_health', True),  # GET
    '/icon.svg': ('_route_get_icon_svg', True),  # GET
    '/index.html': ('_route_get_', False),  # GET
    '/manifest.webmanifest': ('_route_get_manifest_webmanifest', True),  # GET
    '/setup': ('_route_get_setup', False),  # GET
    '/sw.js': ('_route_get_sw_js', True),  # GET
}

POST_ROUTES: dict[str, tuple[str, bool]] = {
    '/api/cloud/login': ('_route_post_api_cloud_login', False),  # POST
    '/api/cloud/register': ('_route_post_api_cloud_register', False),  # POST
    '/api/cloud/change-password': ('_route_post_api_cloud_change_password', False),  # POST
    '/api/cloud/logout': ('_route_post_api_cloud_logout', False),  # POST
    '/api/cloud/sync': ('_route_post_api_cloud_sync', False),  # POST
    '/api/cloud/profile': ('_route_post_api_cloud_profile', False),  # POST
    '/api/chaoxing/auto_cookie': ('_route_post_api_chaoxing_auto_cookie', False),  # POST
    '/api/chaoxing/cookie/validate': ('_route_post_api_chaoxing_cookie_validate', False),  # POST
    '/api/dingtalk/scan': ('_route_post_api_dingtalk_scan', False),  # POST
    '/api/firewall/allow': ('_route_post_api_firewall_allow', False),  # POST
    '/api/history/fetch': ('_route_post_api_history_fetch', False),  # POST
    '/api/history/fetch/cancel': ('_route_post_api_history_fetch_cancel', False),  # POST
    '/api/hosting/start': ('_route_post_api_hosting_start', False),  # POST
    '/api/hosting/stop': ('_route_post_api_hosting_start', False),  # POST
    '/api/inbox/classify': ('_route_post_api_inbox_classify', False),  # POST
    '/api/inbox/classify/cancel': ('_route_post_api_inbox_classify_cancel', False),  # POST
    '/api/inbox/delete': ('_route_post_api_inbox_delete', False),  # POST
    '/api/inbox/promote': ('_route_post_api_inbox_promote', False),  # POST
    '/api/lab/events': ('_route_post_api_lab_events', False),  # POST
    '/api/lab/rules': ('_route_post_api_lab_rules', False),  # POST
    '/api/lab/rules/test': ('_route_post_api_lab_rules_test', False),  # POST
    '/api/engine/install': ('_route_post_api_engine_install', False),  # POST
    '/api/engine/launch': ('_route_post_api_engine_launch', False),  # POST
    '/api/engine/open-qq': ('_route_post_api_engine_open_qq', False),  # POST
    '/api/engine/restart': ('_route_post_api_engine_restart', False),  # POST
    '/api/engine/stop': ('_route_post_api_engine_stop', False),  # POST
    '/api/onboarding/accept': ('_route_post_api_onboarding_accept', True),  # POST
    '/api/onboarding/run': ('_route_post_api_onboarding_run', False),  # POST
    '/api/pair/approve': ('_route_post_api_pair_approve', False),  # POST
    '/api/pair/deny': ('_route_post_api_pair_deny', False),  # POST
    '/api/pair/pending/clear': ('_route_post_api_pair_pending_clear', False),  # POST
    '/api/pair/public': ('_route_post_api_tunnel_start', False),  # POST
    '/api/pair/start': ('_route_post_api_pair_start', True),  # POST
    '/api/session/exchange': ('_route_post_api_session_exchange', True),  # POST
    '/api/settings': ('_route_post_api_settings', False),  # POST
    '/api/settings/test-llm': ('_route_post_api_settings_test_llm', False),  # POST
    '/api/settings/test-push': ('_route_post_api_settings_test_push', False),  # POST
    '/api/subscriptions': ('_route_post_api_subscriptions', False),  # POST
    '/api/tasks/create': ('_route_post_api_tasks_create', False),  # POST
    '/api/tasks/clear-finished': ('_route_post_api_tasks_clear_finished', False),  # POST
    '/api/tasks/pin': ('_route_post_api_tasks_pin', False),  # POST
    '/api/tasks/star': ('_route_post_api_tasks_star', False),  # POST
    '/api/tasks/urgent': ('_route_post_api_tasks_urgent', False),  # POST
    '/api/tunnel/start': ('_route_post_api_tunnel_start', False),  # POST
    '/api/tunnel/stop': ('_route_post_api_tunnel_stop', False),  # POST
    '/api/update/apply': ('_route_post_api_update_apply', False),  # POST
    '/api/update/download': ('_route_post_api_update_download', False),  # POST
    '/api/update/rollback': ('_route_post_api_update_rollback', False),  # POST
    '/api/wechat/connect': ('_route_post_api_wechat_connect', False),  # POST
    '/api/wechat/scan': ('_route_post_api_dingtalk_scan', False),  # POST
    '/api/wecom/test': ('_route_post_api_wecom_test', False),  # POST
    '/api/wecom/personas': ('_route_post_api_wecom_personas', False),  # POST
    '/api/wecom/kb/documents': ('_route_post_api_wecom_kb_documents', False),  # POST
    '/api/wecom/kb/search': ('_route_post_api_wecom_kb_search', False),  # POST
    '/api/wecom/kb/sync': ('_route_post_api_wecom_kb_sync', False),  # POST
    '/api/wecom/memory/clear': ('_route_post_api_wecom_memory_clear', False),  # POST
    '/api/wecom/chat/test': ('_route_post_api_wecom_chat_test', False),  # POST
    '/api/wecom/config': ('_route_post_api_wecom_config', False),  # POST
    '/wecom/ai/callback': ('_route_post_wecom_ai_callback', True),  # POST
}

# 前缀/模式路由：path 不是字面量，按前缀匹配。这些也必须登记在表里，别偷偷写回 if。
# (前缀, 处理方法名, 是否免鉴权, 基线里登记的名字)
GET_PATTERN_ROUTES: tuple[tuple[str, str, bool, str], ...] = (
    ("/js/", "_route_get_js", True, "/js/*"),
)

POST_PATTERN_ROUTES: tuple[tuple[str, str, bool, str], ...] = (
    ("/api/tasks/", "_route_post_tasks", False, "/api/tasks/<id>"),
)


def match_pattern(method: str, path: str) -> tuple[str, bool] | None:
    """按前缀找模式路由；找不到返回 None。"""
    table = GET_PATTERN_ROUTES if method == "GET" else POST_PATTERN_ROUTES
    for prefix, handler, public, _label in table:
        if path.startswith(prefix):
            return handler, public
    return None
