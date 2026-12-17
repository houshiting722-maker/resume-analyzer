"""页面与接口共用的分析记录访问规则。"""

from collections import defaultdict
from secrets import token_hex

from flask import session
from sqlalchemy import false
from sqlalchemy.orm import selectinload

from app_pkg.models import AnalysisRecord, GuestRecordOwner, Resume


def _guest_records(token: str):
    return AnalysisRecord.query.filter(
        AnalysisRecord.user_id.is_(None),
        AnalysisRecord.guest_owner.has(GuestRecordOwner.session_token == token),
    )


def visible_records():
    query = AnalysisRecord.query
    user_id = session.get("user_id")
    if user_id is not None:
        return query.filter(AnalysisRecord.user_id == user_id)

    token = session.get("guest_record_token")
    if token is None:
        return query.filter(false())
    return _guest_records(token)


def transfer_guest_records(token: str, user_id: int) -> int:
    """在调用方的事务内，把此游客会话的记录及其简历归到新账号。"""
    records = (
        _guest_records(token).options(selectinload(AnalysisRecord.resume))
        .with_for_update().all()
    )
    by_resume = defaultdict(list)
    for record in records:
        by_resume[record.resume_id].append(record)

    for related_records in by_resume.values():
        resume = related_records[0].resume
        if resume is not None:
            if resume.user_id is None and resume.records.count() == len(related_records):
                resume.user_id = user_id
            else:
                # 旧数据中同一份简历可能关联其他记录，保留那些记录的简历归属。
                resume = Resume(
                    user_id=user_id,
                    filename=resume.filename,
                    file_type=resume.file_type,
                    file_size=resume.file_size,
                    raw_text=resume.raw_text,
                    masked_text=resume.masked_text,
                    privacy_masked=resume.privacy_masked,
                    mask_stats_json=resume.mask_stats_json,
                    parsed_json=resume.parsed_json,
                    upload_time=resume.upload_time,
                )
        for record in related_records:
            record.user_id = user_id
            record.guest_owner = None
            if resume is not None:
                record.resume = resume
    return len(records)


def ensure_guest_token() -> str:
    token = session.get("guest_record_token")
    if token is None:
        token = session["guest_record_token"] = token_hex(32)
    return token
