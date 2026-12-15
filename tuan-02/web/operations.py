import csv
import io
from uuid import UUID

from flask import abort, jsonify, make_response, redirect, render_template, request, url_for
from psycopg.types.json import Jsonb

from admin import bounded_int, clean_text, db, load_event
from booking import inventory, settings
from sessions import display_date, list_sessions, parse_form_date, session_event


def get_show(connection, show_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    show = connection.execute(
        f"SELECT *, clock_timestamp() AS current_time FROM event_sessions WHERE id = %s{suffix}", (show_id,),
    ).fetchone()
    if not show:
        abort(404)
    show.setdefault("sales_state", "open")
    return show


def session_page(event_id, show_id=None):
    with db() as connection:
        event = load_event(connection, event_id, lock="share" if request.method == "POST" else False)
        show = get_show(connection, show_id, lock=request.method == "POST") if show_id else None
        if show and show["event_id"] != event_id:
            abort(404)
        configurations = settings(event)
        shows = list_sessions(connection, event_id)
        error = None
        if request.method == "POST":
            supplied = request.form
            try:
                label = clean_text(supplied.get("label"), 80, "tên suất")
                starts = parse_form_date(supplied.get("starts_at", ""))
                opens = parse_form_date(supplied["sales_open_at"]) if supplied.get("sales_open_at") else None
                closes = parse_form_date(supplied["sales_close_at"]) if supplied.get("sales_close_at") else None
                if (opens and opens >= (closes or starts)) or (closes and closes > starts):
                    raise ValueError("Khung mở bán phải kết thúc trước hoặc đúng giờ diễn.")
                status = supplied.get("status")
                if status not in ("open", "closed"):
                    raise ValueError("Chọn trạng thái của suất.")
                offers = {}
                for tier in configurations["tiers"]:
                    price = supplied.get(f'price_{tier["id"]}', "")
                    capacity = supplied.get(f'capacity_{tier["id"]}', "")
                    offer = {}
                    if price:
                        offer["price"] = bounded_int(int(price), 0, 100_000_000)
                    if capacity and event["booking_mode"] == "quantity":
                        offer["capacity"] = bounded_int(int(capacity), 0, 100_000)
                    if offer:
                        offers[tier["id"]] = offer
                allowed = {seat["id"] for seat in configurations["seats"]}
                blocked = sorted(set(supplied.getlist("blocked_seats")))
                if set(blocked) - allowed:
                    raise ValueError("Danh sách ghế chặn có ghế không thuộc sơ đồ.")
                if show:
                    current = inventory(connection, session_event(event, show), show)
                    orders = connection.execute(
                        "SELECT 1 FROM registrations WHERE session_id = %s LIMIT 1", (show_id,),
                    ).fetchone()
                    has_reservations = bool(orders or current["held"] or any(current["allocated"].values()))
                    if has_reservations and (starts != show["starts_at"] or label != show["label"]):
                        raise ValueError("Giữ ngày giờ và tên suất khi đã có lượt giữ hoặc đơn.")
                    if set(blocked) & (set(current["held"]) | set(current["booked"])):
                        raise ValueError("Có ghế đang được giữ hoặc đã bán. Hãy bỏ chọn ghế đó.")
                    for tier in configurations["tiers"]:
                        limit = offers.get(tier["id"], {}).get("capacity", tier["capacity"])
                        if event["booking_mode"] == "quantity" and limit < current["allocated"].get(tier["id"], 0):
                            raise ValueError("Sức chứa cần đủ cho vé đã bán và đang giữ.")
            except (ValueError, TypeError, OverflowError) as exc:
                error = str(exc)
            else:
                values = (label, starts, opens, closes, status, Jsonb(offers), blocked)
                if show:
                    connection.execute(
                        """UPDATE event_sessions SET label = %s, starts_at = %s, sales_open_at = %s,
                                  sales_close_at = %s, status = %s, offers = %s, blocked_seats = %s
                           WHERE id = %s""", (*values, show_id),
                    )
                else:
                    row = connection.execute(
                        """INSERT INTO event_sessions (label, starts_at, sales_open_at, sales_close_at, status,
                                                      offers, blocked_seats, event_id)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (*values, event_id),
                    ).fetchone()
                    show_id = row["id"]
                return redirect(url_for("admin.edit_show", event_id=event_id, show_id=show_id), code=303)
    return render_template("admin_sessions.html", event=event, shows=shows, show=show,
                           configs=configurations, error=error), 400 if error else 200


def show_orders(connection, show_id, query="", limit=None):
    return connection.execute(
        """SELECT r.*, count(t.id) AS tickets, count(t.checked_in_at) AS attended
           FROM registrations AS r LEFT JOIN issued_tickets AS t ON t.registration_id = r.request_id
           WHERE r.session_id = %s AND (%s = '' OR strpos(lower(r.code), lower(%s)) > 0
                 OR strpos(lower(r.attendee_name), lower(%s)) > 0 OR strpos(lower(r.email), lower(%s)) > 0)
           GROUP BY r.request_id ORDER BY r.created_at DESC LIMIT %s""",
        (show_id, query, query, query, query, limit),
    ).fetchall()


def orders(show_id):
    query = request.args.get("q", "").strip()[:100]
    with db() as connection:
        show = get_show(connection, show_id)
        event = load_event(connection, show["event_id"])
        rows = show_orders(connection, show_id, query, 100)
        totals = connection.execute(
            """SELECT count(DISTINCT r.request_id) FILTER (WHERE r.cancelled_at IS NULL) AS orders,
                      count(t.id) FILTER (WHERE r.cancelled_at IS NULL) AS issued,
                      count(t.checked_in_at) AS attended
               FROM registrations AS r LEFT JOIN issued_tickets AS t ON t.registration_id = r.request_id
               WHERE r.session_id = %s""", (show_id,),
        ).fetchone()
    return render_template("admin_orders.html", event=event, show=show, orders=rows, totals=totals, query=query)


def safe_csv(value):
    text = str(value or "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r")) else text


def export_orders(show_id):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Mã đơn", "Tên", "Email", "Suất", "Giờ diễn", "Trạng thái", "Số vé", "Đã check-in", "Tổng VND"])
    with db() as connection:
        get_show(connection, show_id)
        for row in show_orders(connection, show_id):
            writer.writerow([safe_csv(row["code"]), safe_csv(row["attendee_name"]), safe_csv(row["email"]),
                             safe_csv(row["session_label"]), display_date(row["session_start"]),
                             "Đã hủy" if row["cancelled_at"] else "Đã xác nhận", row["tickets"],
                             row["attended"], row["total"]])
    result = make_response(output.getvalue().encode("utf-8-sig"))
    result.headers["Content-Type"] = "text/csv; charset=utf-8"
    result.headers["Content-Disposition"] = f'attachment; filename="vego-suat-{show_id}.csv"'
    return result


def order_detail(code):
    with db() as connection:
        entry = connection.execute("SELECT * FROM registrations WHERE code = %s", (code,)).fetchone()
        if not entry:
            abort(404)
        show = get_show(connection, entry["session_id"], lock=request.method == "POST")
        if request.method == "POST":
            entry = connection.execute("SELECT * FROM registrations WHERE code = %s", (code,)).fetchone()
        tickets = connection.execute(
            """SELECT position, tier_name, seat_location, checked_in_at FROM issued_tickets
               WHERE registration_id = %s ORDER BY position""", (entry["request_id"],),
        ).fetchall()
        can_cancel = (not entry["cancelled_at"] and show["starts_at"] > show["current_time"]
                      and not any(ticket["checked_in_at"] for ticket in tickets))
        if request.method == "POST":
            if entry["cancelled_at"]:
                return redirect(url_for("admin.order_detail", code=code), code=303)
            if can_cancel and request.form.get("confirm_cancel") == "yes":
                connection.execute("UPDATE registrations SET cancelled_at = clock_timestamp() WHERE request_id = %s",
                                   (entry["request_id"],))
                connection.execute(
                    """UPDATE booking_holds SET confirmed = false, expires_at = LEAST(expires_at, clock_timestamp())
                       WHERE token = %s""", (entry["request_id"],),
                )
                return redirect(url_for("admin.order_detail", code=code), code=303)
        event = load_event(connection, entry["event_id"])
    labels = {question["id"]: question["label"] for question in settings(event)["questions"]}
    answers = [(labels.get(key, key), value) for key, value in entry["answers"].items()]
    error = None
    if request.method == "POST":
        error = ("Xác nhận hủy toàn bộ vé." if can_cancel else "Đơn đã có vé check-in hoặc đã tới giờ diễn.")
    return render_template("admin_order.html", order=entry, show=show, tickets=tickets, can_cancel=can_cancel,
                           error=error, answer_rows=answers), 409 if error else 200


def scanner():
    with db() as connection:
        shows = connection.execute(
            """SELECT s.id, s.label, s.starts_at, e.name FROM event_sessions AS s JOIN events AS e ON e.id = s.event_id
               WHERE e.status <> 'draft' ORDER BY s.starts_at DESC, e.name""",
        ).fetchall()
    return render_template("admin_scanner.html", shows=shows)


def scan_result(state, message, status=200):
    return jsonify(state=state, message=message), status


def check_in():
    try:
        secret = UUID(request.form.get("ticket", "").strip())
        show_id = int(request.form.get("show", ""))
        if not 1 <= show_id < 2**63:
            raise ValueError
    except ValueError:
        return scan_result("invalid", "Nhập mã vé và chọn suất hợp lệ.", 400)
    with db() as connection:
        current = connection.execute(
            """SELECT t.id, r.session_id FROM issued_tickets AS t
               JOIN registrations AS r ON r.request_id = t.registration_id WHERE t.secret = %s""", (secret,),
        ).fetchone()
        if not current:
            return scan_result("invalid", "Mã vé không hợp lệ.", 404)
        if current["session_id"] != show_id:
            return scan_result("wrong_session", "Vé thuộc suất khác.", 409)
        get_show(connection, show_id, lock=True)
        ticket = connection.execute(
            """SELECT t.checked_in_at, t.tier_name, t.seat_location, r.cancelled_at
               FROM issued_tickets AS t JOIN registrations AS r ON r.request_id = t.registration_id
               WHERE t.id = %s""", (current["id"],),
        ).fetchone()
        if ticket["cancelled_at"]:
            return scan_result("cancelled", "Vé đã hủy.", 409)
        if ticket["checked_in_at"]:
            return scan_result("used", "Vé đã check-in lúc " + display_date(ticket["checked_in_at"]), 409)
        connection.execute("UPDATE issued_tickets SET checked_in_at = clock_timestamp() WHERE id = %s",
                           (current["id"],))
    location = " · " + ticket["seat_location"] if ticket["seat_location"] else ""
    return scan_result("accepted", "Đã check-in · " + ticket["tier_name"] + location)


def register_operations(blueprint):
    blueprint.add_url_rule("/events/<int:event_id>/sessions", "new_show", session_page, methods=["GET", "POST"])
    blueprint.add_url_rule("/events/<int:event_id>/sessions/<int:show_id>", "edit_show", session_page, methods=["GET", "POST"])
    blueprint.add_url_rule("/sessions/<int:show_id>/orders", "orders", orders)
    blueprint.add_url_rule("/sessions/<int:show_id>/orders.csv", "export_orders", export_orders)
    blueprint.add_url_rule("/orders/<code>", "order_detail", order_detail, methods=["GET", "POST"])
    blueprint.add_url_rule("/check-in", "scanner", scanner)
    blueprint.add_url_rule("/check-in", "check_in", check_in, methods=["POST"])
