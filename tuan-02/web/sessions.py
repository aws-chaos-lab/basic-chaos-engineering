from datetime import datetime
from zoneinfo import ZoneInfo

from flask import abort, request

from booking import settings


LOCAL_TIME = ZoneInfo("Asia/Ho_Chi_Minh")
SESSION_COLUMNS = """s.*, clock_timestamp() AS current_time,
    CASE WHEN s.status = 'closed' OR clock_timestamp() >= COALESCE(s.sales_close_at, s.starts_at)
         THEN 'closed' WHEN clock_timestamp() < s.sales_open_at THEN 'upcoming' ELSE 'open' END AS sales_state"""


def list_sessions(connection, event_id):
    return connection.execute(
        f"SELECT {SESSION_COLUMNS} FROM event_sessions AS s WHERE s.event_id = %s ORDER BY s.starts_at, s.id",
        (event_id,),
    ).fetchall()


def selected_session(connection, event_id, lock=False):
    value = request.args.get("session")
    suffix = " FOR UPDATE OF s" if lock else ""
    if value is None:
        session = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM event_sessions AS s WHERE s.event_id = %s AND s.is_default{suffix}",
            (event_id,),
        ).fetchone()
    else:
        if not value.isascii() or not value.isdecimal() or len(value) > 18:
            abort(404)
        session = connection.execute(
            f"SELECT {SESSION_COLUMNS} FROM event_sessions AS s WHERE s.event_id = %s AND s.id = %s{suffix}",
            (event_id, int(value)),
        ).fetchone()
    if session is None:
        abort(404)
    return session


def session_event(event, session):
    current = settings(event)
    configured = [dict(tier, **session["offers"].get(tier["id"], {})) for tier in current["tiers"]]
    return dict(event, settings=dict(current, tiers=configured),
                status="published" if event["status"] == "published" and session["sales_state"] == "open" else "closed")


def display_date(value):
    return value.astimezone(LOCAL_TIME).strftime("%d/%m/%Y · %H:%M")


def form_date(value):
    return value.astimezone(LOCAL_TIME).strftime("%Y-%m-%dT%H:%M") if value else ""


def parse_form_date(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo or "T" not in value:
        raise ValueError("Ngày giờ dùng định dạng giờ Việt Nam.")
    return parsed.replace(tzinfo=LOCAL_TIME)
