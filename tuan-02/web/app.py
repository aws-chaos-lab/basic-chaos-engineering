import logging
import os
import re
import secrets
import socket
import time
import uuid
from pathlib import Path

import click
import psycopg
from flask import Flask, abort, g, jsonify, redirect, render_template, request, url_for
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from admin import admin
from booking import BookingError, CATEGORIES, DEFAULT_SETTINGS, clean_token, collect_answers, inventory, settings, summarize
from seatmap import sample_map, sample_seats


app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=16 * 1024,
    SECRET_KEY=os.environ.get("TICKETS_SECRET_KEY"),
    ADMIN_PASSWORD=os.environ.get("TICKETS_ADMIN_PASSWORD"),
    SESSION_COOKIE_SAMESITE="Strict",
)
app.register_blueprint(admin)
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
    suffix = " FOR UPDATE" if lock else ""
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
    if request.endpoint in {"hold", "release", "availability", "register", "admin.detect"}:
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
    with connect() as connection:
        events = connection.execute(
            f"""SELECT {EVENT_FIELDS} FROM events WHERE status <> 'draft'
                AND (strpos(lower(name), lower(%s)) > 0 OR %s = '')
                AND (category = %s OR %s = '')
                ORDER BY event_date, event_time, id""",
            (query, query, category, category),
        ).fetchall()
        for event in events:
            current = inventory(connection, event)
            configs = settings(event)
            event["min_price"] = min(tier["price"] for tier in configs["tiers"])
            event["remaining"] = (sum(current["quantities"].values()) if event["booking_mode"] == "quantity"
                                  else len(configs["seats"]) - len(current["taken"]))
    featured = next((event for event in events if event["id"] == 10), None) if not query and not category else None
    return render_template("index.html", events=events, featured=featured, categories=CATEGORIES, query=query, category=category)


@app.get("/events/<int:event_id>")
def event_detail(event_id):
    with connect() as connection:
        event = event_from(connection, event_id)
        current = inventory(connection, event)
    return render_template("event.html", event=event, configs=settings(event), current=current)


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
        return jsonify(inventory(connection, event))


@app.post("/events/<int:event_id>/holds")
def hold(event_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BookingError("Yêu cầu giữ vé không hợp lệ.")
    token = clean_token(data.get("token"))
    selection = data.get("selection")
    with connect() as connection:
        event = event_from(connection, event_id, lock=True)
        previous = connection.execute(
            """SELECT *, expires_at > clock_timestamp() AS active
               FROM booking_holds WHERE token = %s""",
            (token,),
        ).fetchone()
        if previous is not None:
            # Normalize equivalent selections before comparing a retry.
            if isinstance(selection, dict) and isinstance(selection.get("seats"), list):
                if all(isinstance(seat, str) for seat in selection["seats"]):
                    selection = dict(selection, seats=sorted(selection["seats"]))
            if (previous["event_id"] != event_id or previous["selection"] != selection
                    or previous["confirmed"] or not previous["active"]):
                raise BookingError("Lượt giữ vé đã hết hạn hoặc đã được sử dụng.", 409)
            return hold_response(previous)
        if event["status"] != "published":
            raise BookingError("Sự kiện đã đóng đặt vé.", 409)
        selection, items, total = summarize(event, selection, inventory(connection, event))
        result = connection.execute(
            """INSERT INTO booking_holds (token, event_id, selection, items, total, expires_at)
               VALUES (%s, %s, %s, %s, %s, clock_timestamp() + interval '5 minutes')
               ON CONFLICT (token) DO NOTHING RETURNING *""",
            (token, event_id, Jsonb(selection), Jsonb(items), total),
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
        event_from(connection, event_id, lock=True)
        connection.execute(
            """UPDATE booking_holds SET expires_at = LEAST(expires_at, clock_timestamp())
               WHERE token = %s AND event_id = %s AND NOT confirmed""",
            (token, event_id),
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
        event = event_from(connection, event_id, lock=True)
        previous = connection.execute(
            """SELECT code, event_id, attendee_name, email, answers FROM registrations
               WHERE request_id = %s""",
            (token,),
        ).fetchone()
        answers = collect_answers(form, event)
        if previous is not None:
            if (previous["event_id"], previous["attendee_name"], previous["email"], previous["answers"]) != (
                    event_id, name, email, answers):
                raise BookingError("Biểu mẫu đã được dùng cho một đơn khác.", 409)
            code = previous["code"]
        else:
            reserved = connection.execute(
                """UPDATE booking_holds SET confirmed = true
                   WHERE token = %s AND event_id = %s AND NOT confirmed
                     AND expires_at > clock_timestamp()
                   RETURNING items, total""",
                (token, event_id),
            ).fetchone()
            if reserved is None:
                raise BookingError("Lượt giữ vé đã hết hạn. Hãy chọn vé lại.", 409)
            code = secrets.token_hex(10).upper()
            connection.execute(
                """INSERT INTO registrations (request_id, code, event_id, attendee_name, email, items, total, answers)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (token, code, event_id, name, email, Jsonb(reserved["items"]), reserved["total"], Jsonb(answers)),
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
            """SELECT r.code, r.items, r.total, e.name, e.event_date, e.event_time, e.venue
               FROM registrations AS r JOIN events AS e ON e.id = r.event_id
               WHERE r.code = %s""",
            (code,),
        ).fetchone()
    if ticket is None:
        return render_template("lookup.html", error="Không tìm thấy vé có mã này."), 404
    return render_template("ticket.html", ticket=ticket)
