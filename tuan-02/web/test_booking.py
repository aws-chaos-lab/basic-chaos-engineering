import io
import json
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from psycopg import sql

import app as web
from seatmap import propose_seats, sample_map


class BookingIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = sql.Identifier("tickets_test_" + uuid.uuid4().hex[:12])
        cls.connect = staticmethod(web.connect)
        with cls.connect() as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(cls.schema))
        cls.addClassCleanup(cls.drop_schema)

        def connect_in_schema():
            connection = cls.connect()
            connection.execute(sql.SQL("SET search_path TO {}, public").format(cls.schema))
            return connection

        cls.database = staticmethod(connect_in_schema)
        cls.addClassCleanup(patch.stopall)
        patch.object(web, "connect", connect_in_schema).start()
        patch.dict(web.app.config, TESTING=True, SECRET_KEY="integration-test", ADMIN_PASSWORD="fixture-password",
                   CHECKIN_PASSWORD="fixture-staff").start()
        with cls.database() as connection:
            original = Path(web.__file__).with_name("schema.sql").read_text(encoding="utf-8")
            connection.execute(original.split("ALTER TABLE events", 1)[0])
            connection.execute(
                """INSERT INTO registrations (request_id, code, event_id, attendee_name, email)
                   VALUES (%s, %s, 1, 'Legacy Demo', 'legacy@example.test')""",
                (uuid.uuid4(), "A" * 20),
            )
            connection.execute(original)
            v2_token = uuid.uuid4()
            v2_items = '[{"name":"Tiêu chuẩn","tier_id":"standard","price":0,"quantity":2}]'
            connection.execute(
                """INSERT INTO registrations (request_id, code, event_id, attendee_name, email, items)
                   VALUES (%s, %s, 1, 'Legacy v2', 'legacy-v2@example.test', %s::jsonb)""",
                (v2_token, "B" * 20, v2_items),
            )
            connection.execute(
                """INSERT INTO booking_holds (token, event_id, selection, items, total, expires_at, confirmed)
                   VALUES (%s, 1, '{"quantities":{"standard":2}}'::jsonb, %s::jsonb, 0, now(), true)""",
                (v2_token, v2_items),
            )

        runner = web.app.test_cli_runner()
        for _ in range(2):
            result = runner.invoke(args=["init-db"])
            if result.exception:
                raise result.exception
            assert result.exit_code == 0, result.output
        with cls.database() as connection:
            connection.execute("UPDATE event_sessions SET starts_at = starts_at + interval '70 years'")

    @classmethod
    def drop_schema(cls):
        with cls.connect() as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(cls.schema))

    def setUp(self):
        self.client = web.app.test_client()
        with self.database() as connection:
            connection.execute(
                """DELETE FROM issued_tickets WHERE registration_id IN
                   (SELECT request_id FROM registrations WHERE code NOT IN (%s, %s))""",
                ("A" * 20, "B" * 20),
            )
            connection.execute("DELETE FROM registrations WHERE code NOT IN (%s, %s)", ("A" * 20, "B" * 20))
            connection.execute("DELETE FROM booking_holds WHERE token NOT IN (SELECT request_id FROM registrations)")
            connection.execute(
                """UPDATE event_sessions SET sales_open_at = NULL, sales_close_at = NULL,
                          offers = '{}'::jsonb, blocked_seats = '{}', status = 'open'
                   WHERE event_id IN (10, 12)"""
            )

    def hold(self, event, selection, token=None, client=None, show=None):
        url = f"/events/{event}/holds" + (f"?session={show}" if show else "")
        return (client or self.client).post(url,
                                            json={"token": token or str(uuid.uuid4()), "selection": selection})

    def confirm(self, event, token, show=None, **overrides):
        body = dict(request_token=token, name="Khách Demo", email="demo@example.test", payment_result="success")
        body.update(overrides)
        url = f"/events/{event}/registrations" + (f"?session={show}" if show else "")
        return self.client.post(url, data=body, headers={"Accept": "application/json"})

    def sign_in(self, client, role="organizer"):
        client.get("/admin/login")
        with client.session_transaction() as session:
            csrf = session["csrf"]
        password = "fixture-staff" if role == "checkin" else "fixture-password"
        login = client.post("/admin/login", data={"csrf": csrf, "password": password, "role": role})
        self.assertEqual(login.status_code, 303)
        with client.session_transaction() as session:
            return session["csrf"]

    def two_shows(self):
        with self.database() as connection:
            return [row["id"] for row in connection.execute(
                "SELECT id FROM event_sessions WHERE event_id = 10 ORDER BY is_default DESC",
            ).fetchall()]

    def test_migrated_ticket_and_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/db").status_code, 200)
        self.assertEqual(self.client.get("/events/1/availability").json["quantities"]["standard"], 97)
        lookup = self.client.post("/lookup", data={"code": "a" * 20}, follow_redirects=True)
        self.assertEqual(lookup.status_code, 200)
        self.assertIn("Cloud Lab Day", lookup.text)
        self.assertNotIn("legacy@example.test", lookup.text)
        self.assertEqual(self.client.get("/confirmation/" + "A" * 20 + "/tickets/1.png").mimetype, "image/png")
        self.assertEqual(self.client.get("/confirmation/" + "B" * 20).text.count('class="issued-ticket"'), 2)
        self.assertEqual(self.client.get("/events/10/map.png").mimetype, "image/png")

    def test_quantity_confirmation_replay_and_conflicting_payload(self):
        received = self.hold(12, {"quantities": {"sideline": 2, "stand": 1}})
        self.assertEqual(received.status_code, 201)
        token = received.json["token"]
        self.assertEqual(received.json["total"], 500000)
        self.assertEqual(self.hold(12, {"quantities": {"stand": 1, "sideline": 2}}, token).json, received.json)
        self.assertEqual(self.confirm(12, token, answer_team="Invalid").status_code, 400)
        first = self.confirm(12, token, answer_team="Saigon")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json, self.confirm(12, token, answer_team="Saigon").json)
        self.assertEqual(self.confirm(12, token, answer_team="Mekong").status_code, 409)
        ticket = self.client.get(first.json["confirmation_url"])
        self.assertIn("500.000", ticket.text)
        self.assertIn("Sát sân", ticket.text)
        self.assertEqual(self.client.get("/events/12/availability").json["quantities"]["sideline"], 14)

    def test_seat_race_expiry_and_release(self):
        barrier = Barrier(2)

        def compete():
            barrier.wait(timeout=5)
            return self.hold(10, {"seats": ["s1"]}, client=web.app.test_client())

        with ThreadPoolExecutor(2) as pool:
            replies = [future.result() for future in [pool.submit(compete), pool.submit(compete)]]
        self.assertEqual(sorted(reply.status_code for reply in replies), [201, 409])
        token = next(reply.json["token"] for reply in replies if reply.status_code == 201)
        self.assertEqual(self.client.get("/events/10/availability").json["held"], ["s1"])
        with self.database() as connection:
            connection.execute("UPDATE booking_holds SET expires_at = clock_timestamp() WHERE token = %s", (token,))
        self.assertEqual(self.confirm(10, token).status_code, 409)
        new_hold = self.hold(10, {"seats": ["s1"]})
        self.assertEqual(new_hold.status_code, 201)
        self.assertEqual(self.client.delete("/events/10/holds/" + new_hold.json["token"]).status_code, 204)
        final = self.hold(10, {"seats": ["s1"]})
        self.assertEqual(final.status_code, 201)
        ticket = self.confirm(10, final.json["token"])
        self.assertIn("Ghế 1", self.client.get(ticket.json["confirmation_url"]).text)
        self.assertEqual(self.client.get("/events/10/availability").json["booked"], ["s1"])

    def test_detector_returns_expected_grid_for_each_section(self):
        points = propose_seats(sample_map(), [0.12, 0.25, 0.49, 0.94], 12, 32)
        self.assertEqual([(point["row"], point["number"]) for point in points],
                         [(str(row), str(number)) for row in range(1, 7) for number in range(1, 7)])
        self.assertEqual(propose_seats(sample_map(), [0.01, 0.1, 0.09, 0.8], 12, 32), [])

    def test_admin_upload_review_required_publish_and_close(self):
        self.assertEqual(self.client.get("/admin/").status_code, 303)
        self.client.get("/admin/login")
        with self.client.session_transaction() as session:
            csrf = session["csrf"]
        self.assertEqual(self.client.post("/admin/login", data={"password": "fixture-password"}).status_code, 403)
        self.assertEqual(self.client.post("/admin/login", data={"password": "fixture-password", "csrf": csrf}).status_code, 303)
        with self.client.session_transaction() as session:
            csrf = session["csrf"]
        draft = self.client.post("/admin/events", data={"csrf": csrf})
        editor = draft.location
        public = editor.removeprefix("/admin")
        self.assertEqual(self.client.get(editor).status_code, 200)
        self.assertEqual(self.client.get(public).status_code, 404)
        invalid = self.client.post(editor + "/map",
                                   data={"image": (io.BytesIO(b"bad"), "map.png")}, headers={"X-CSRF-Token": csrf})
        self.assertEqual(invalid.status_code, 400)
        uploaded = self.client.post(editor + "/map", headers={"X-CSRF-Token": csrf},
                                    data={"image": (io.BytesIO(sample_map()), "map.png"), "draft_version": "0"})
        self.assertEqual(uploaded.status_code, 200)
        found = self.client.post(editor + "/detect", headers={"X-CSRF-Token": csrf},
                                 json={"region": [0.12, 0.25, 0.49, 0.94], "min_size": 12, "max_size": 32,
                                       "draft_version": str(uploaded.json["draft_version"])})
        self.assertEqual(found.status_code, 200)
        config = {
            "tiers": [dict(id="general", name="Thường", price=10000, capacity=0)],
            "questions": [dict(id="team", label="Đội của bạn", required=True, options=["A", "B"])],
            "seats": [dict(found.json["seats"][0], id="seat1", section="Khu A", tier="general")],
        }
        form = dict(csrf=csrf, action="publish", name="Chiếu thử", event_date="2027-02-14", event_time="18:00",
                    venue="Hội trường", description="Sự kiện thử", category="Sân khấu", booking_mode="seating",
                    settings=json.dumps(config), draft_version=str(uploaded.json["draft_version"]))
        self.assertEqual(self.client.post(editor, data=dict(form, draft_version="0")).status_code, 409)
        self.assertEqual(self.client.post(editor, data=form).status_code, 400)
        self.assertEqual(self.client.post(editor, data=dict(form, reviewed="yes")).status_code, 303)
        self.assertEqual(self.client.get(public).status_code, 200)
        event = int(public.rsplit("/", 1)[-1])
        held = self.hold(event, {"seats": ["seat1"]})
        self.assertEqual(held.status_code, 201)
        self.assertEqual(self.confirm(event, held.json["token"]).status_code, 400)
        self.assertEqual(self.confirm(event, held.json["token"], answer_team="A").status_code, 200)
        self.assertEqual(self.client.post(editor, data={"csrf": csrf, "action": "close"}).status_code, 303)
        self.assertEqual(self.hold(event, {"seats": ["seat1"]}).status_code, 409)

    def test_db_outage_leaves_liveness_independent(self):
        import psycopg

        with patch.object(web, "connect", side_effect=psycopg.OperationalError("offline")):
            self.assertEqual(self.client.get("/health").status_code, 200)
            self.assertEqual(self.client.get("/db").status_code, 503)
            self.assertEqual(self.hold(10, {"seats": ["s1"]}).status_code, 503)

    def test_two_sessions_payment_retry_cancellation_and_role(self):
        first, second = self.two_shows()
        self.assertIn("Suất tối thứ hai", self.client.get(f"/events/10?session={second}").text)
        self.assertEqual(self.client.get("/?date=2097-01-17&available=1").text.count("event-card"), 1)
        primary = self.hold(10, {"seats": ["s2", "s3"]}, show=first)
        other = self.hold(10, {"seats": ["s2"]}, show=second)
        self.assertEqual((primary.status_code, other.status_code), (201, 201))
        token = primary.json["token"]
        self.assertEqual(self.confirm(10, token, show=second).status_code, 409)
        self.assertEqual(self.confirm(10, token, show=first, payment_result="fail").status_code, 402)
        self.assertEqual(self.client.get(f"/events/10/availability?session={first}").json["held"], ["s2", "s3"])
        result = self.confirm(10, token, show=first)
        self.assertEqual(result.status_code, 200)
        path = result.json["confirmation_url"]
        code = path.rsplit("/", 1)[-1]
        self.assertEqual(self.confirm(10, token, show=first).json, result.json)
        with self.database() as connection:
            passes = connection.execute(
                "SELECT secret FROM issued_tickets WHERE registration_id = %s ORDER BY position", (token,)
            ).fetchall()
        self.assertEqual(len({row["secret"] for row in passes}), 2)
        self.assertEqual(self.client.get(path + "/tickets/2.png").mimetype, "image/png")

        staff = web.app.test_client()
        staff_csrf = self.sign_in(staff, "checkin")
        self.assertEqual(staff.get(f"/admin/sessions/{first}/orders.csv").status_code, 403)
        self.assertEqual(staff.get("/admin/check-in").status_code, 200)
        wrong = staff.post("/admin/check-in", data={"csrf": staff_csrf, "show": second, "ticket": passes[0]["secret"]})
        self.assertEqual(wrong.json["state"], "wrong_session")
        csrf = self.sign_in(self.client)
        admin_path = f"/admin/orders/{code}"
        self.assertEqual(self.client.post(admin_path, data={"csrf": csrf, "confirm_cancel": "yes"}).status_code, 303)
        self.assertIn("Đơn đã hủy", self.client.get(path).text)
        self.assertEqual(self.client.get(path + "/tickets/1.png").status_code, 404)
        cancelled = staff.post("/admin/check-in", data={"csrf": staff_csrf, "show": first, "ticket": passes[1]["secret"]})
        self.assertEqual(cancelled.json["state"], "cancelled")
        self.assertEqual(self.hold(10, {"seats": ["s2"]}, show=first).status_code, 201)

    def test_same_pass_concurrent_check_in_and_csv_totals(self):
        first, _ = self.two_shows()
        reserved = self.hold(10, {"seats": ["s5"]}, show=first)
        token = reserved.json["token"]
        path = self.confirm(10, token, show=first).json["confirmation_url"]
        code = path.rsplit("/", 1)[-1]
        with self.database() as connection:
            ticket = connection.execute("SELECT secret FROM issued_tickets WHERE registration_id = %s", (token,)).fetchone()
        barrier = Barrier(2)

        def scan():
            client = web.app.test_client()
            csrf = self.sign_in(client, "checkin")
            barrier.wait(timeout=5)
            return client.post("/admin/check-in", data={"csrf": csrf, "show": first, "ticket": ticket["secret"]})

        with ThreadPoolExecutor(2) as pool:
            replies = [future.result() for future in [pool.submit(scan), pool.submit(scan)]]
        self.assertEqual(sorted(reply.json["state"] for reply in replies), ["accepted", "used"])
        csrf = self.sign_in(self.client)
        self.assertEqual(self.client.post(f"/admin/orders/{code}", data={"csrf": csrf, "confirm_cancel": "yes"}).status_code, 409)
        page = self.client.get(f"/admin/sessions/{first}/orders?q=Khách")
        self.assertIn("1 đã check-in", page.text)
        report = self.client.get(f"/admin/sessions/{first}/orders.csv")
        self.assertEqual(report.mimetype, "text/csv")
        self.assertIn(code, report.text)
        self.assertIn(",1,1,780000", report.text)

    def test_session_settings_control_price_capacity_schedule_and_blocked_seats(self):
        first, second = self.two_shows()
        csrf = self.sign_in(self.client)
        values = dict(csrf=csrf, label="Suất tối thứ hai", starts_at="2097-01-17T19:30",
                      sales_open_at="2097-01-01T10:00", sales_close_at="2097-01-17T18:00",
                      status="open", price_vip="111000", blocked_seats="s5")
        update = self.client.post(f"/admin/events/10/sessions/{second}", data=values)
        self.assertEqual(update.status_code, 303)
        self.assertEqual(self.hold(10, {"seats": ["s4"]}, show=second).status_code, 409)
        values["sales_open_at"] = "2020-01-01T10:00"
        self.assertEqual(self.client.post(f"/admin/events/10/sessions/{second}", data=values).status_code, 303)
        self.assertEqual(self.hold(10, {"seats": ["s5"]}, show=second).status_code, 409)
        self.assertEqual(self.hold(10, {"seats": ["s5"]}, show=first).status_code, 201)
        self.assertEqual(self.hold(10, {"seats": ["s4"]}, show=second).json["total"], 111000)

        with self.database() as connection:
            quantity_show = connection.execute("SELECT id FROM event_sessions WHERE event_id = 12").fetchone()["id"]
        form = dict(csrf=csrf, label="Suất chính", starts_at="2097-01-31T17:00", status="open", capacity_stand="1")
        self.assertEqual(self.client.post(f"/admin/events/12/sessions/{quantity_show}", data=form).status_code, 303)
        self.assertEqual(self.hold(12, {"quantities": {"stand": 1}}).status_code, 201)
        self.assertEqual(self.hold(12, {"quantities": {"stand": 1}}).status_code, 409)
        form["capacity_stand"] = "0"
        self.assertEqual(self.client.post(f"/admin/events/12/sessions/{quantity_show}", data=form).status_code, 400)


if __name__ == "__main__":
    unittest.main()
