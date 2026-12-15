import io
import logging
import os
import re
import secrets
import socket
import time
import uuid
from pathlib import Path
from datetime import date

import click
import psycopg
from flask import Flask, abort, g, jsonify, redirect, render_template, request, url_for
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from admin import admin
from operations import register_operations
from booking import BookingError, CATEGORIES, DEFAULT_SETTINGS, clean_token, collect_answers, inventory, settings, summarize
from seatmap import sample_map, sample_seats
from sessions import LOCAL_TIME, display_date, form_date, list_sessions, selected_session, session_event


app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=16 * 1024,
    SECRET_KEY=os.environ.get("TICKETS_SECRET_KEY"),
    ADMIN_PASSWORD=os.environ.get("TICKETS_ADMIN_PASSWORD"),
    CHECKIN_PASSWORD=os.environ.get("TICKETS_CHECKIN_PASSWORD"),
    SESSION_COOKIE_SAMESITE="Strict",
)
register_operations(admin)
app.register_blueprint(admin)
app.add_template_filter(display_date, "local_date")
app.add_template_filter(form_date, "form_date")
app.logger.setLevel(logging.INFO)
INSTANCE = socket.gethostname()
TICKET_CODE = re.compile(r"[A-F0-9]{20}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
DB_UNAVAILABLE = (
    psycopg.OperationalError,
    psycopg.errors.QueryCanceled,
    psycopg.errors.LockNotAvailable,
    psycopg.errors.UndefinedTable,
    psycopg.errors.UndefinedColumn,
)
EVENT_FIELDS = (
    "id, name, event_date, event_time, venue, description, category, booking_mode, status, "
    "settings, cover, draft_version"
)


def connect():
    options = {}
    password_file = os.environ.get("DB_PASSWORD_FILE")
    if password_file:
        options["password"] = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")
    return psycopg.connect(
        connect_timeout=3,
        options="-c statement_timeout=1500 -c lock_timeout=1000",
        row_factory=dict_row,
        **options,
    )


def event_from(connection, event_id, lock=False, internal=False):
    suffix = " FOR SHARE" if lock == "share" else " FOR UPDATE" if lock else ""
    event = connection.execute(
        f"SELECT {EVENT_FIELDS}, map_png IS NOT NULL AS has_map FROM events WHERE id = %s{suffix}",
        (event_id,),
    ).fetchone()
    if event is None or (not internal and event["status"] == "draft"):
        abort(404)
    return event


@app.template_filter("vnd")
def format_price(amount):
    return "Miễn phí" if amount == 0 else f"{amount:,} đ".replace(",", ".")


@app.cli.command("init-db")
def init_db():
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    png = sample_map()
    seats = sample_seats(png)
    assigned = {
        "tiers": [
            {"id": "vip", "name": "VIP", "price": 780000, "capacity": 0},
            {"id": "standard", "name": "Tiêu chuẩn", "price": 420000, "capacity": 0},
        ],
        "questions": [],
        "seats": seats,
    }
    sport = {
        "tiers": [
            {"id": "stand", "name": "Khán đài", "price": 100000, "capacity": 60},
            {"id": "sideline", "name": "Sát sân", "price": 200000, "capacity": 16},
        ],
        "questions": [{"id": "team", "label": "Bạn cổ vũ đội nào?", "required": False, "options": ["Saigon", "Mekong"]}],
        "seats": [],
    }
    with connect() as connection:
        connection.execute(schema)
        connection.execute(
            """UPDATE events SET settings = %s, cover = 'workshop'
               WHERE id IN (1, 2, 3) AND settings = '{}'::jsonb""",
            (Jsonb(DEFAULT_SETTINGS),),
        )
        connection.cursor().executemany(
            """INSERT INTO events (id, name, event_date, event_time, venue, description, category,
                                   booking_mode, settings, cover, map_png)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (id) DO NOTHING""",
            [
                (10, "Đêm nhạc Tần Số", "2027-01-16", "19:30", "Nhà hát Thành phố",
                 "Một đêm nhạc indie cùng các ban nhạc trẻ, với hai khu ghế hướng về sân khấu.",
                 "Âm nhạc", "seating", Jsonb(assigned), "music", png),
                (11, "Sau Màn Nhung", "2027-01-24", "20:00", "Sân khấu Kịch",
                 "Vở kịch đương đại về những câu chuyện phía sau một buổi diễn.",
                 "Sân khấu", "seating", Jsonb(assigned), "theater", png),
                (12, "Saigon Courtside", "2027-01-31", "17:00", "Nhà thi đấu Phú Thọ",
                 "Theo dõi trận bóng rổ giao hữu giữa Saigon và Mekong.",
                 "Thể thao", "quantity", Jsonb(sport), "sport", None),
            ],
        )
        connection.execute(Path(__file__).with_name("migration_v3.sql").read_text(encoding="utf-8"))
        connection.execute(
            """INSERT INTO event_sessions (event_id, label, starts_at)
               SELECT 10, 'Suất tối thứ hai', starts_at + interval '1 day'
               FROM event_sessions WHERE event_id = 10 AND is_default
               AND NOT EXISTS (SELECT 1 FROM event_sessions WHERE event_id = 10 AND NOT is_default)"""
        )
    click.echo("Database schema and demo events are ready.")


@app.before_request
def begin_request():
    g.started = time.monotonic()
    g.request_id = uuid.uuid4().hex


@app.after_request
def finish_request(response):
    response.headers["X-Request-Id"] = g.request_id
    response.headers["X-App-Instance"] = INSTANCE
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    if request.endpoint != "health":
        app.logger.info(
            "request_id=%s instance=%s route=%s method=%s status=%s latency_ms=%.1f",
            g.request_id, INSTANCE, request.endpoint, request.method,
            response.status_code, (time.monotonic() - g.started) * 1000,
        )
    return response


def unavailable(error):
    app.logger.warning("database_unavailable request_id=%s sqlstate=%s", g.request_id, error.sqlstate)
    message = "Cơ sở dữ liệu đang gián đoạn. Hãy thử lại sau ít phút."
    if request.endpoint == "db_probe":
        return jsonify(status="unavailable", instance=INSTANCE), 503
    if request.endpoint in {"hold", "release", "availability", "register", "admin.detect", "admin.check_in"}:
        return jsonify(error=message), 503
    return render_template("message.html", heading="Tạm thời chưa kết nối được", message=message), 503


for db_error in DB_UNAVAILABLE:
    app.register_error_handler(db_error, unavailable)


@app.errorhandler(BookingError)
def booking_failed(error):
    return jsonify(error=str(error)), error.status


@app.errorhandler(404)
def missing(_error):
    return render_template("message.html", heading="Không tìm thấy trang",
                           message="Hãy kiểm tra lại địa chỉ hoặc mã vé."), 404


@app.get("/health")
def health():
    return jsonify(status="ok", instance=INSTANCE)


@app.get("/db")
def db_probe():
    with connect() as connection:
        event = connection.execute("SELECT id FROM events ORDER BY id LIMIT 1").fetchone()
    if event is None:
        return jsonify(status="no_sample_events", instance=INSTANCE), 503
    return jsonify(status="ok", instance=INSTANCE, event_id=event["id"])


@app.get("/")
def index():
    query = request.args.get("q", "").strip()[:100]
    category = request.args.get("category", "")
    if category not in CATEGORIES:
        category = ""
    try:
        event_date = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        event_date = None
    only_open = request.args.get("available") == "1"
    with connect() as connection:
        events = connection.execute(
            f"""SELECT {EVENT_FIELDS} FROM events WHERE status <> 'draft'
                AND (strpos(lower(name), lower(%s)) > 0 OR %s = '')
                AND (category = %s OR %s = '')
                ORDER BY event_date, event_time, id""",
            (query, query, category, category),
        ).fetchall()
        visible = []
        for event in events:
            options = []
            for show in list_sessions(connection, event["id"]):
                if event_date and show["starts_at"].astimezone(LOCAL_TIME).date() != event_date:
                    continue
                configured = session_event(event, show)
                current = inventory(connection, configured, show)
                configs = settings(configured)
                remaining = (sum(current["quantities"].values()) if event["booking_mode"] == "quantity"
                             else len(configs["seats"]) - len(current["taken"]))
                options.append((show, configured["status"] == "published", remaining,
                                min(tier["price"] for tier in configs["tiers"])))
            active = [option for option in options if option[1] and option[2] > 0]
            if not options or (only_open and not active):
                continue
            primary = (active or options)[0][0]
            event.update(min_price=min(option[3] for option in active or options),
                         available=bool(active), remaining=sum(option[2] for option in options if option[1]),
                         session_state=primary["sales_state"], show_at=primary["starts_at"], session_id=primary["id"])
            visible.append(event)
    featured = next((event for event in visible if event["id"] == 10 and event["available"]), None)
    if query or category or event_date or only_open:
        featured = None
    return render_template("index.html", events=visible, featured=featured, categories=CATEGORIES, query=query,
                           category=category, filter_date=event_date.isoformat() if event_date else "",
                           only_open=only_open)


@app.get("/events/<int:event_id>")
def event_detail(event_id):
    with connect() as connection:
        event = event_from(connection, event_id)
        show = selected_session(connection, event_id)
        shows = list_sessions(connection, event_id)
        configured = session_event(event, show)
        current = inventory(connection, configured, show)
        for option in shows:
            info = inventory(connection, session_event(event, option), option)
            remaining = (sum(info["quantities"].values()) if event["booking_mode"] == "quantity"
                         else len(settings(event)["seats"]) - len(info["taken"]))
            option["sold_out"] = remaining == 0
    return render_template("event.html", event=event, configs=settings(configured), current=current,
                           show=show, shows=shows, booking_open=configured["status"] == "published")


@app.get("/events/<int:event_id>/map.png")
def seat_image(event_id):
    with connect() as connection:
        row = connection.execute(
            "SELECT map_png FROM events WHERE id = %s AND status <> 'draft'", (event_id,)
        ).fetchone()
    if row is None or row["map_png"] is None:
        abort(404)
    return app.response_class(bytes(row["map_png"]), mimetype="image/png")


@app.get("/events/<int:event_id>/availability")
def availability(event_id):
    with connect() as connection:
        event = event_from(connection, event_id)
        show = selected_session(connection, event_id)
        return jsonify(inventory(connection, session_event(event, show), show))


@app.post("/events/<int:event_id>/holds")
def hold(event_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BookingError("Yêu cầu giữ vé không hợp lệ.")
    token = clean_token(data.get("token"))
    selection = data.get("selection")
    with connect() as connection:
        event = event_from(connection, event_id, lock="share")
        show = selected_session(connection, event_id, lock=True)
        previous = connection.execute(
            """SELECT *, expires_at > clock_timestamp() AS active
               FROM booking_holds WHERE token = %s""",
            (token,),
        ).fetchone()
        if previous is not None:
            if isinstance(selection, dict) and isinstance(selection.get("seats"), list):
                if all(isinstance(seat, str) for seat in selection["seats"]):
                    selection = dict(selection, seats=sorted(selection["seats"]))
            if (previous["session_id"] != show["id"] or previous["selection"] != selection
                    or previous["confirmed"] or not previous["active"]):
                raise BookingError("Lượt giữ vé đã hết hạn hoặc đã được sử dụng.", 409)
            return hold_response(previous)
        configured = session_event(event, show)
        if configured["status"] != "published":
            raise BookingError("Suất này hiện chưa nhận đặt vé.", 409)
        selection, items, total = summarize(configured, selection, inventory(connection, configured, show))
        result = connection.execute(
            """INSERT INTO booking_holds (token, event_id, session_id, selection, items, total, expires_at)
               VALUES (%s, %s, %s, %s, %s, %s, LEAST(clock_timestamp() + interval '5 minutes', %s))
               ON CONFLICT (token) DO NOTHING RETURNING *""",
            (token, event_id, show["id"], Jsonb(selection), Jsonb(items), total, show["starts_at"]),
        ).fetchone()
        if result is None:
            raise BookingError("Mã yêu cầu đã được sử dụng.", 409)
    return hold_response(result), 201


def hold_response(row):
    return jsonify(token=str(row["token"]), items=row["items"], total=row["total"],
                   expires_at=row["expires_at"].isoformat())


@app.delete("/events/<int:event_id>/holds/<token>")
def release(event_id, token):
    token = clean_token(token)
    with connect() as connection:
        event_from(connection, event_id)
        show = selected_session(connection, event_id, lock=True)
        connection.execute(
            """UPDATE booking_holds SET expires_at = LEAST(expires_at, clock_timestamp())
               WHERE token = %s AND session_id = %s AND NOT confirmed""",
            (token, show["id"]),
        )
    return "", 204


@app.post("/events/<int:event_id>/registrations")
def register(event_id):
    form = request.form
    token = clean_token(form.get("request_token"))
    name = form.get("name", "").strip()
    email = form.get("email", "").strip().lower()
    if not (0 < len(name) <= 100 and len(email) <= 254 and EMAIL.fullmatch(email)) or "\x00" in name + email:
        raise BookingError("Nhập họ tên và email hợp lệ.")
    with connect() as connection:
        event = event_from(connection, event_id, lock="share")
        show = selected_session(connection, event_id, lock=True)
        previous = connection.execute(
            """SELECT code, session_id, attendee_name, email, answers FROM registrations
               WHERE request_id = %s""",
            (token,),
        ).fetchone()
        answers = collect_answers(form, event)
        if previous is not None:
            if (previous["session_id"], previous["attendee_name"], previous["email"], previous["answers"]) != (
                    show["id"], name, email, answers):
                raise BookingError("Biểu mẫu đã được dùng cho một đơn khác.", 409)
            code = previous["code"]
        else:
            reserved = connection.execute(
                """SELECT items, total FROM booking_holds
                   WHERE token = %s AND session_id = %s AND NOT confirmed AND expires_at > clock_timestamp()""",
                (token, show["id"]),
            ).fetchone()
            if reserved is None:
                raise BookingError("Lượt giữ vé đã hết hạn. Hãy chọn vé lại.", 409)
            method = "free"
            if reserved["total"]:
                outcome = form.get("payment_result")
                if outcome == "fail":
                    raise BookingError("Thanh toán mô phỏng thất bại. Bạn có thể thử lại trong thời gian giữ vé.", 402)
                if outcome != "success":
                    raise BookingError("Chọn kết quả thanh toán mô phỏng.")
                method = "simulated"
            connection.execute("UPDATE booking_holds SET confirmed = true WHERE token = %s", (token,))
            code = secrets.token_hex(10).upper()
            connection.execute(
                """INSERT INTO registrations (request_id, code, event_id, session_id, attendee_name, email,
                           items, total, answers, session_label, session_start, event_name, event_venue, payment_method)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (token, code, event_id, show["id"], name, email, Jsonb(reserved["items"]), reserved["total"],
                 Jsonb(answers), show["label"], show["starts_at"], event["name"], event["venue"], method),
            )
            tickets = [(item["name"], item.get("location")) for item in reserved["items"] for _ in range(item["quantity"])]
            connection.cursor().executemany(
                "INSERT INTO issued_tickets (registration_id, position, tier_name, seat_location) VALUES (%s, %s, %s, %s)",
                [(token, position, tier_name, location) for position, (tier_name, location) in enumerate(tickets, 1)],
            )
    target = url_for("confirmation", code=code)
    if request.accept_mimetypes.best == "application/json":
        return jsonify(confirmation_url=target)
    return redirect(target, code=303)


@app.route("/lookup", methods=["GET", "POST"])
def lookup():
    if request.method == "GET":
        return render_template("lookup.html")
    code = re.sub(r"[\s-]", "", request.form.get("code", "")).upper()
    if not TICKET_CODE.fullmatch(code):
        return render_template("lookup.html", error="Nhập mã vé gồm 20 ký tự từ trang xác nhận."), 400
    return redirect(url_for("confirmation", code=code), code=303)


@app.get("/confirmation/<code>")
def confirmation(code):
    if not TICKET_CODE.fullmatch(code):
        abort(404)
    with connect() as connection:
        ticket = connection.execute(
            """SELECT request_id, code, items, total, event_name AS name, event_venue AS venue,
                      session_label, session_start, cancelled_at, payment_method
               FROM registrations WHERE code = %s""",
            (code,),
        ).fetchone()
        issued = connection.execute(
            """SELECT position, secret, tier_name, seat_location, checked_in_at FROM issued_tickets
               WHERE registration_id = %s ORDER BY position""",
            (ticket["request_id"],),
        ).fetchall() if ticket else []
    if ticket is None:
        return render_template("lookup.html", error="Không tìm thấy vé có mã này."), 404
    return render_template("ticket.html", ticket=ticket, issued=issued)


@app.get("/confirmation/<code>/tickets/<int:position>.png")
def ticket_qr(code, position):
    import qrcode

    if not TICKET_CODE.fullmatch(code) or not 1 <= position <= 10000:
        abort(404)
    with connect() as connection:
        ticket = connection.execute(
            """SELECT t.secret FROM issued_tickets AS t JOIN registrations AS r ON r.request_id = t.registration_id
               WHERE r.code = %s AND t.position = %s AND r.cancelled_at IS NULL""",
            (code, position),
        ).fetchone()
    if ticket is None:
        abort(404)
    png = io.BytesIO()
    qrcode.make(str(ticket["secret"]), box_size=5).save(png, format="PNG")
    return app.response_class(png.getvalue(), mimetype="image/png")
