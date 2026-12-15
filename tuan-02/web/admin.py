import hmac
import json
import re
import secrets
from datetime import date, datetime, time

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, session, url_for
from psycopg.types.json import Jsonb

from booking import CATEGORIES, DEFAULT_SETTINGS, BookingError
from seatmap import normalize_image, propose_seats
from sessions import LOCAL_TIME


admin = Blueprint("admin", __name__, url_prefix="/admin")
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,29}")
COVERS = {"Âm nhạc": "music", "Sân khấu": "theater", "Thể thao": "sport"}


def db():
    from app import connect
    return connect()


def load_event(connection, event_id, lock=False):
    from app import event_from
    return event_from(connection, event_id, lock=lock, internal=True)


@admin.before_request
def protect_admin():
    if not current_app.config["SECRET_KEY"] or not current_app.config["ADMIN_PASSWORD"]:
        abort(404)
    role = session.get("role")
    if request.endpoint != "admin.login" and not role:
        return redirect(url_for("admin.login"), code=303)
    if role == "checkin" and request.endpoint not in {"admin.scanner", "admin.check_in", "admin.logout", "admin.login"}:
        abort(403)
    if request.endpoint == "admin.upload":
        request.max_content_length = 5 * 1024 * 1024 + 8192
    elif request.endpoint == "admin.edit":
        request.max_content_length = 400 * 1024
        request.max_form_memory_size = 400 * 1024
    elif request.endpoint in {"admin.new_show", "admin.edit_show"}:
        request.max_content_length = 64 * 1024
        request.max_form_memory_size = 64 * 1024
    if request.method == "POST":
        expected = session.get("csrf", "")
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(403)


@admin.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        role = request.form.get("role", "organizer")
        key = {"organizer": "ADMIN_PASSWORD", "checkin": "CHECKIN_PASSWORD"}.get(role)
        expected = current_app.config.get(key) if key else None
        if expected and hmac.compare_digest(password.encode(), expected.encode()):
            session.clear()
            session.update(role=role, csrf=secrets.token_urlsafe(24))
            return redirect(url_for("admin.scanner" if role == "checkin" else "admin.dashboard"), code=303)
        error = "Mật khẩu quản trị chưa đúng."
    session.setdefault("csrf", secrets.token_urlsafe(24))
    return render_template("admin_login.html", error=error), 401 if error else 200


@admin.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("admin.login"), code=303)


@admin.get("/")
def dashboard():
    with db() as connection:
        rows = connection.execute(
            """SELECT id, name, event_date, venue, category, status FROM events ORDER BY id DESC"""
        ).fetchall()
    return render_template("admin_index.html", events=rows)


@admin.post("/events")
def create():
    with db() as connection:
        row = connection.execute(
            """INSERT INTO events (id, name, event_date, event_time, venue, description, status, settings)
               VALUES (nextval('custom_event_ids'), 'Sự kiện mới', CURRENT_DATE, '19:00', '', '', 'draft', %s)
               RETURNING id""",
            (Jsonb(DEFAULT_SETTINGS),),
        ).fetchone()
        connection.execute(
            """INSERT INTO event_sessions (event_id, is_default, label, starts_at)
               SELECT id, true, 'Suất chính', (event_date + event_time) AT TIME ZONE 'Asia/Ho_Chi_Minh'
               FROM events WHERE id = %s""",
            (row["id"],),
        )
    return redirect(url_for("admin.edit", event_id=row["id"]), code=303)


def clean_text(value, maximum, label, optional=False):
    if not isinstance(value, str) or len(value.strip()) > maximum or "\x00" in value or not (optional or value.strip()):
        raise ValueError(f"Kiểm tra trường «{label}» (tối đa {maximum} ký tự).")
    return value.strip()


def identifier(value):
    value = clean_text(value, 30, "mã")
    if not SLUG.fullmatch(value):
        raise ValueError("Mã phải bắt đầu bằng chữ thường hoặc số và chỉ chứa chữ thường, số, _ hoặc -.")
    return value


def list_of_objects(raw, key, limit):
    items = raw.get(key)
    if not isinstance(items, list) or len(items) > limit or any(not isinstance(item, dict) for item in items):
        raise ValueError(f"Dữ liệu cấu hình không hợp lệ (tối đa {limit} mục).")
    return items


def unique(records):
    ids = {item["id"] for item in records}
    if len(ids) != len(records):
        raise ValueError("Các mã trong cùng danh sách phải duy nhất.")
    return ids


def bounded_int(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"Nhập số nguyên từ {lower} đến {upper}.")
    return value


def coordinate(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError("Tọa độ ghế phải nằm trong ảnh.")
    return round(value, 6)


def parse_settings(raw, mode):
    if not isinstance(raw, dict):
        raise ValueError("Cấu hình sự kiện chưa hợp lệ.")
    tiers = [
        {"id": identifier(item.get("id")), "name": clean_text(item.get("name"), 60, "hạng vé"),
         "price": bounded_int(item.get("price"), 0, 100_000_000),
         "capacity": bounded_int(item.get("capacity"), 1, 100_000) if mode == "quantity" else 0}
        for item in list_of_objects(raw, "tiers", 12)
    ]
    tier_ids = unique(tiers)
    if not tiers:
        raise ValueError("Thêm ít nhất một hạng vé.")
    questions = []
    for item in list_of_objects(raw, "questions", 10):
        options = item.get("options")
        if not isinstance(options, list) or len(options) > 12:
            raise ValueError("Mỗi câu hỏi có tối đa 12 phương án.")
        options = [clean_text(option, 100, "phương án") for option in options]
        if len(set(options)) != len(options):
            raise ValueError("Các phương án của một câu hỏi phải khác nhau.")
        questions.append({"id": identifier(item.get("id")), "label": clean_text(item.get("label"), 150, "câu hỏi"),
                          "required": item.get("required") is True, "options": options})
    unique(questions)
    seats = []
    locations = set()
    points = set()
    if mode == "seating":
        for item in list_of_objects(raw, "seats", 500):
            tier = identifier(item.get("tier"))
            if tier not in tier_ids:
                raise ValueError("Mỗi ghế phải thuộc một hạng vé đang có.")
            location = tuple(clean_text(item.get(key), 30, label) for key, label in (
                ("section", "khu"), ("row", "hàng"), ("number", "số ghế"),
            ))
            x, y = coordinate(item.get("x")), coordinate(item.get("y"))
            key = tuple(part.casefold() for part in location)
            if key in locations or (x, y) in points:
                raise ValueError("Sơ đồ có nhãn ghế trùng hoặc hai ghế nằm cùng tọa độ.")
            locations.add(key)
            points.add((x, y))
            seats.append(dict(id=identifier(item.get("id")), section=location[0], row=location[1], number=location[2],
                              tier=tier, x=x, y=y, break_after=item.get("break_after") is True))
    unique(seats)
    return {"tiers": tiers, "questions": questions, "seats": seats}


def editor(event, error=None):
    return render_template("admin_event.html", event=event, categories=CATEGORIES, error=error)


@admin.route("/events/<int:event_id>", methods=["GET", "POST"])
def edit(event_id):
    with db() as connection:
        event = load_event(connection, event_id, lock=request.method == "POST")
        if request.method == "GET":
            return editor(event)
        action = request.form.get("action")
        if action == "close" and event["status"] == "published":
            connection.execute("UPDATE events SET status = 'closed' WHERE id = %s", (event_id,))
            return redirect(url_for("admin.edit", event_id=event_id), code=303)
        if event["status"] != "draft" or action not in ("save", "publish"):
            abort(409)
        if request.form.get("draft_version") != str(event["draft_version"]):
            return editor(event, "Bản nháp đã thay đổi ở cửa sổ khác. Hãy kiểm tra bản hiện tại."), 409

        values = {key: request.form.get(key, "") for key in (
            "name", "event_date", "event_time", "venue", "description", "category", "booking_mode",
        )}
        try:
            raw = json.loads(request.form.get("settings", ""))
        except ValueError:
            return editor(event, "Cấu hình sự kiện chưa hợp lệ."), 400
        try:
            if values["booking_mode"] not in ("quantity", "seating") or values["category"] not in CATEGORIES:
                raise ValueError("Chọn thể loại và chế độ đặt vé.")
            configs = parse_settings(raw, values["booking_mode"])
            event_date = date.fromisoformat(values["event_date"])
            event_time = time.fromisoformat(values["event_time"])
            if event_time.tzinfo is not None:
                raise ValueError("Giờ sự kiện dùng giờ Việt Nam.")
            name = clean_text(values["name"], 120, "tên sự kiện")
            venue = clean_text(values["venue"], 150, "địa điểm", optional=action == "save")
            description = clean_text(values["description"], 1500, "mô tả", optional=action == "save")
            if action == "publish" and values["booking_mode"] == "seating":
                if not event["has_map"] or not configs["seats"] or request.form.get("reviewed") != "yes":
                    raise ValueError("Cần có ảnh, ít nhất một ghế và xác nhận đã duyệt sơ đồ.")
            if (event_date, event_time) != (event["event_date"], event["event_time"]):
                show = connection.execute(
                    """SELECT sales_open_at, sales_close_at FROM event_sessions
                       WHERE event_id = %s AND is_default FOR UPDATE""", (event_id,),
                ).fetchone()
                start = datetime.combine(event_date, event_time, tzinfo=LOCAL_TIME)
                if ((show["sales_open_at"] and show["sales_open_at"] >= start)
                        or (show["sales_close_at"] and show["sales_close_at"] > start)):
                    raise ValueError("Chỉnh lại khung bán vé của suất chính trước khi đổi giờ sự kiện.")
                connection.execute(
                    "UPDATE event_sessions SET starts_at = %s WHERE event_id = %s AND is_default", (start, event_id),
                )
        except ValueError as error:
            # Preserve form data and edited seats so invalid input can be corrected in place.
            if isinstance(raw, dict):
                raw = {key: [item for item in raw.get(key, []) if isinstance(item, dict)]
                       if isinstance(raw.get(key), list) else [] for key in ("tiers", "questions", "seats")}
            else:
                raw = event["settings"]
            return editor(dict(event, **values, settings=raw), str(error)), 400

        connection.execute(
            """UPDATE events SET name = %s, event_date = %s, event_time = %s, venue = %s, description = %s,
                      category = %s, booking_mode = %s, settings = %s, cover = %s, status = %s,
                      draft_version = draft_version + 1
               WHERE id = %s""",
            (name, event_date, event_time, venue, description, values["category"], values["booking_mode"],
             Jsonb(configs), COVERS.get(values["category"], "workshop"),
             "published" if action == "publish" else "draft", event_id),
        )
    return redirect(url_for("admin.edit", event_id=event_id), code=303)


def image_for(connection, event_id):
    row = connection.execute("SELECT map_png FROM events WHERE id = %s", (event_id,)).fetchone()
    if row is None or row["map_png"] is None:
        abort(404)
    return bytes(row["map_png"])


@admin.get("/events/<int:event_id>/map.png")
def image(event_id):
    with db() as connection:
        return current_app.response_class(image_for(connection, event_id), mimetype="image/png")


@admin.post("/events/<int:event_id>/map")
def upload(event_id):
    uploaded = request.files.get("image")
    if uploaded is None:
        raise BookingError("Chọn ảnh PNG hoặc JPEG.")
    raw = uploaded.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise BookingError("Ảnh tối đa 5 MB.", 413)
    try:
        png = normalize_image(raw)
    except ValueError as error:
        raise BookingError(str(error)) from error
    with db() as connection:
        event = load_event(connection, event_id, lock=True)
        if event["status"] != "draft":
            raise BookingError("Sơ đồ đã chốt khi mở bán.", 409)
        if request.form.get("draft_version") != str(event["draft_version"]):
            raise BookingError("Bản nháp đã thay đổi. Tải lại trang rồi thử lại.", 409)
        connection.execute(
            """UPDATE events SET map_png = %s, settings = jsonb_set(settings, '{seats}', '[]'::jsonb),
                      draft_version = draft_version + 1
               WHERE id = %s""",
            (png, event_id),
        )
    return jsonify(url=url_for("admin.image", event_id=event_id), draft_version=event["draft_version"] + 1)


@admin.post("/events/<int:event_id>/detect")
def detect(event_id):
    data = request.get_json(silent=True)
    try:
        region = [coordinate(value) for value in data["region"]]
        if len(region) != 4 or region[0] >= region[2] or region[1] >= region[3]:
            raise ValueError("Khoanh vùng trên ảnh.")
        lower = bounded_int(data["min_size"], 3, 200)
        upper = bounded_int(data["max_size"], lower, 200)
    except (KeyError, TypeError, ValueError) as error:
        raise BookingError("Kiểm tra vùng quét và kích thước ghế theo pixel.") from error
    with db() as connection:
        event = load_event(connection, event_id, lock=True)
        if event["status"] != "draft":
            raise BookingError("Sự kiện đã mở hoặc đóng đặt vé.", 409)
        if data.get("draft_version") != str(event["draft_version"]):
            raise BookingError("Bản nháp đã thay đổi. Tải lại trang rồi thử lại.", 409)
        png = image_for(connection, event_id)
    try:
        return jsonify(seats=propose_seats(png, region, lower, upper))
    except ValueError as error:
        raise BookingError(str(error)) from error
