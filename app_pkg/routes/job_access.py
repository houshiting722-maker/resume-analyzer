"""页面与接口共用的岗位模板权限。"""

from flask import session

from app_pkg.models import JobPosition


def visible_job_templates():
    """系统预置模板公开，个人模板按账号或游客会话隔离。"""
    visible = JobPosition.is_preset.is_(True)
    user_id = session.get("user_id")
    guest_token = session.get("guest_record_token")
    if user_id is not None:
        visible |= JobPosition.user_id == user_id
    elif guest_token is not None:
        visible |= JobPosition.user_id.is_(None) & (JobPosition.guest_token == guest_token)
    return JobPosition.query.filter(visible)
