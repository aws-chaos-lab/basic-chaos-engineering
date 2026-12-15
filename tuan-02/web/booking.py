from collections import Counter
from uuid import UUID


MAX_TICKETS = 8
DEFAULT_SETTINGS = {
    "tiers": [{"id": "standard", "name": "Tiêu chuẩn", "price": 0, "capacity": 100}],
    "questions": [],
    "seats": [],
}
CATEGORIES = ("Âm nhạc", "Sân khấu", "Thể thao", "Workshop", "Cộng đồng")


class BookingError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def settings(event):
    return event["settings"] or DEFAULT_SETTINGS


def clean_token(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise BookingError("Mã yêu cầu không hợp lệ.") from None


def inventory(connection, event, session):
    reserved = connection.execute(
        """SELECT items, confirmed FROM booking_holds
           WHERE session_id = %s AND (confirmed OR expires_at > clock_timestamp())""",
        (session["id"],),
    ).fetchall()
    held = set()
    booked = set()
    quantities = Counter()
    quantities["standard"] = connection.execute(
        """SELECT count(*) AS count FROM registrations
           WHERE session_id = %s AND items = '[]'::jsonb AND cancelled_at IS NULL""",
        (session["id"],),
    ).fetchone()["count"]
    for hold in reserved:
        for item in hold["items"]:
            if item.get("seat_id"):
                (booked if hold["confirmed"] else held).add(item["seat_id"])
            else:
                quantities[item["tier_id"]] += item["quantity"]

    current = settings(event)
    blocked = set(session["blocked_seats"]) & {seat["id"] for seat in current["seats"]}
    return {
        "status": event["status"],
        "quantities": {
            tier["id"]: max(0, tier["capacity"] - quantities[tier["id"]])
            for tier in current["tiers"]
        } if event["booking_mode"] == "quantity" else {},
        "taken": sorted(held | booked | blocked),
        "held": sorted(held),
        "booked": sorted(booked),
        "blocked": sorted(blocked),
        "allocated": dict(quantities),
    }


def summarize(event, selection, available):
    if not isinstance(selection, dict):
        raise BookingError("Yêu cầu chọn vé không hợp lệ.")
    current = settings(event)
    tiers = {tier["id"]: tier for tier in current["tiers"]}
    items = []
    if event["booking_mode"] == "quantity":
        values = selection.get("quantities")
        if set(selection) != {"quantities"} or not isinstance(values, dict):
            raise BookingError("Hãy chọn số lượng theo hạng vé.")
        if any(tier not in tiers or type(count) is not int or not 1 <= count <= MAX_TICKETS
               for tier, count in values.items()):
            raise BookingError("Hạng vé hoặc số lượng không hợp lệ.")
        if not 1 <= sum(values.values()) <= MAX_TICKETS:
            raise BookingError(f"Chọn từ 1 đến {MAX_TICKETS} vé.")
        for tier_id, count in sorted(values.items()):
            if count > available["quantities"][tier_id]:
                raise BookingError("Số lượng vé vừa thay đổi. Hãy chọn lại.", 409)
            tier = tiers[tier_id]
            items.append(dict(tier_id=tier_id, name=tier["name"], price=tier["price"], quantity=count))
    else:
        seat_ids = selection.get("seats")
        if set(selection) != {"seats"} or not isinstance(seat_ids, list) or not 1 <= len(seat_ids) <= MAX_TICKETS:
            raise BookingError(f"Chọn từ 1 đến {MAX_TICKETS} ghế.")
        if any(not isinstance(seat_id, str) for seat_id in seat_ids) or len(set(seat_ids)) != len(seat_ids):
            raise BookingError("Danh sách ghế không hợp lệ.")
        seats = {seat["id"]: seat for seat in current["seats"]}
        taken = set(available["taken"])
        for seat_id in sorted(seat_ids):
            if seat_id not in seats:
                raise BookingError("Ghế không thuộc sự kiện.")
            if seat_id in taken:
                raise BookingError("Một ghế vừa được giữ hoặc đặt. Hãy chọn lại.", 409)
            seat = seats[seat_id]
            tier = tiers[seat["tier"]]
            items.append(dict(tier_id=tier["id"], name=tier["name"], price=tier["price"], quantity=1,
                              seat_id=seat_id, location=f'{seat["section"]} · Hàng {seat["row"]} · Ghế {seat["number"]}'))
        selection = {"seats": sorted(seat_ids)}
    return selection, items, sum(item["price"] * item["quantity"] for item in items)


def collect_answers(form, event):
    answers = {}
    for question in settings(event)["questions"]:
        value = form.get(f'answer_{question["id"]}', "").strip()
        if (question["required"] and not value) or len(value) > 300 or "\x00" in value:
            raise BookingError(f'Kiểm tra câu trả lời cho «{question["label"]}».')
        if value and question["options"] and value not in question["options"]:
            raise BookingError(f'Chọn một phương án cho «{question["label"]}».')
        answers[question["id"]] = value
    return answers
