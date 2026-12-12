"""页面与接口共用的分析记录访问规则。"""

from secrets import token_hex

from flask import session
from sqlalchemy import false

from app_pkg.models import AnalysisRecord, GuestRecordOwner


def visible_records():
    query = AnalysisRecord.query
    user_id = session.get("user_id")
    if user_id is not None:
        return query.filter(AnalysisRecord.user_id == user_id)

    token = session.get("guest_record_token")
    if token is None:
        return query.filter(false())
    return query.filter(
        AnalysisRecord.user_id.is_(None),
        AnalysisRecord.guest_owner.has(GuestRecordOwner.session_token == token),
    )


def ensure_guest_token() -> str:
    token = session.get("guest_record_token")
    if token is None:
        token = session["guest_record_token"] = token_hex(32)
    return token
