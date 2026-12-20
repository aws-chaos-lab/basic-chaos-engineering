import io
import json
import os
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import call, patch

import psycopg
from psycopg import sql

import app as web
from seatmap import propose_seats, sample_map


class BookingUnit(unittest.TestCase):
    def test_payment_fields_and_decline_rules(self):
        card = {"payment_method": "card", "card_number": "4242 4242 4242 4242",
                "card_expiry": "12/30", "card_cvv": "123"}
        self.assertEqual(web.sandbox_payment(card), "card_sandbox")
        self.assertEqual(web.sandbox_payment({"payment_method": "qr"}), "qr_sandbox")
        self.assertEqual(web.sandbox_payment({"payment_result": "success"}), "simulated")
        for number in ("4000123412341234", "4242424242420002"):
            with self.subTest(number=number), self.assertRaises(web.BookingError) as rejected:
                web.sandbox_payment(dict(card, card_number=number))
            self.assertEqual(rejected.exception.status, 402)
        for invalid in ({"card_expiry": "13/30"}, {"card_number": "4242"}, {"card_cvv": "abc"}):
            with self.subTest(invalid=invalid), self.assertRaises(web.BookingError) as rejected:
                web.sandbox_payment(dict(card, **invalid))
            self.assertEqual(rejected.exception.status, 400)

    def test_db_control_file_ttl_and_timeout(self):
        with TemporaryDirectory() as directory:
            control = Path(directory) / "slow-db.json"
            with patch.dict(os.environ, SLOW_DB_CONTROL_FILE=str(control)), patch.object(web, "connect") as connect:
                connection = connect.return_value.__enter__.return_value
                connection.execute.return_value.fetchone.return_value = {"id": 1, "name": "Demo"}
                client = web.app.test_client()
                self.assertEqual(web.slow_db_delay(), 0)
                for invalid in ("{", "[]", '{"sleep_seconds":NaN,"expires_at":Infinity}', "{}"):
                    control.write_text(invalid, encoding="utf-8")
                    self.assertEqual(web.slow_db_delay(), 0)
                valid = json.dumps(dict(sleep_seconds=2, expires_at=time.time() + 60))
                control.write_text(valid.ljust(1025), encoding="utf-8")
                self.assertEqual(web.slow_db_delay(), 0)
                control.write_text(json.dumps(dict(sleep_seconds=2, expires_at=time.time() + 3700)),
                                   encoding="utf-8")
                self.assertEqual(web.slow_db_delay(), 0)
                for delay, clamped in ((-1, 0), (30, 10), (2, 2)):
                    control.write_text(json.dumps(dict(sleep_seconds=delay, expires_at=time.time() + 60)),
                                       encoding="utf-8")
                    self.assertEqual(web.slow_db_delay(), clamped)
                connection.execute.side_effect = psycopg.errors.QueryCanceled("statement timeout")
                with self.assertLogs(web.app.logger, level="WARNING") as messages:
                    self.assertEqual(client.get("/db").status_code, 503)
                self.assertIn("slow_query_injected=true", "\n".join(messages.output))
                self.assertEqual(connection.execute.call_args_list, [call("SELECT pg_sleep(%s)", (2,))])
                self.assertEqual(client.get("/health").status_code, 200)

                control.write_text(json.dumps(dict(sleep_seconds=2, expires_at=time.time() - 1)), encoding="utf-8")
                connection.execute.reset_mock(side_effect=True)
                self.assertEqual(client.get("/db").json["event_id"], 1)
                connection.execute.assert_called_once_with("SELECT id, name FROM events ORDER BY id LIMIT 1")

    def test_account_without_key_and_public_admin(self):
        client = web.app.test_client()
        with patch.dict(web.app.config, SECRET_KEY=None):
            self.assertIn("SECRET_KEY_FILE", client.get("/login").text)
            self.assertEqual(client.get("/register").status_code, 503)
            self.assertEqual(client.get("/my-tickets").location, "/login?next=/my-tickets")
        with patch.dict(web.app.config, SECRET_KEY="public-test", ADMIN_PASSWORD=None):
            self.assertEqual(client.get("/admin/login").status_code, 404)
        with web.app.test_request_context():
            self.assertEqual(web.safe_next("/my-tickets?sort=new"), "/my-tickets?sort=new")
            for unsafe in ("https://example.test", "//example.test", "/%2fexample.test", "/\\example.test", "/\t/example.test"):
                self.assertEqual(web.safe_next(unsafe), "/")

    def test_auth_posts_require_csrf(self):
        with patch.dict(web.app.config, SECRET_KEY="fixture-csrf", SESSION_COOKIE_SECURE=True):
            client = web.app.test_client()
            response = client.get("/login", base_url="https://localhost")
            cookie = client.get_cookie(web.app.config["SESSION_COOKIE_NAME"])
            self.assertEqual(response.status_code, 200)
            self.assertTrue(cookie.secure and cookie.http_only)
            self.assertEqual(cookie.same_site, "Lax")
            for route in ("/register", "/login", "/logout"):
                for form in ({}, {"csrf": "invalid"}):
                    with self.subTest(route=route, form=form):
                        self.assertEqual(client.post(route, data=form, base_url="https://localhost").status_code, 403)

    def test_checkout_with_lost_session_cannot_book_as_guest(self):
        client = web.app.test_client()
        with patch.object(web, "connect") as connect:
            response = client.post("/events/1/registrations/v3", data={
                "request_token": str(uuid.uuid4()), "name": "Demo", "email": "demo@example.test", "csrf": "stale",
            })
            self.assertEqual(response.status_code, 401)
            connect.assert_not_called()


class BookingIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = sql.Identifier("tickets_test_" + uuid.uuid4().hex[:12])
        cls.connect = staticmethod(web.connect)
        try:
            connection = cls.connect()
        except psycopg.OperationalError as error:
            raise unittest.SkipTest("PostgreSQL connection unavailable") from error
        with connection:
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
            connection.execute("DELETE FROM users")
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

    def confirm(self, event, token, show=None, client=None, checkout=False, **overrides):
        body = dict(request_token=token, name="Khách Demo", email="demo@example.test", payment_result="success")
        body.update(overrides)
        url = f"/events/{event}/registrations" + ("/v3" if checkout else "") + (f"?session={show}" if show else "")
        return (client or self.client).post(url, data=body, headers={"Accept": "application/json"})

    def account_token(self, path=None):
        if path:
            self.assertEqual(self.client.get(path).status_code, 200)
        with self.client.session_transaction() as session:
            return session["csrf_token"]

    def test_account_booking_and_guest_lookup(self):
        self.assertEqual(self.client.get("/my-tickets").location, "/login?next=/my-tickets")
        csrf = self.account_token("/register")
        credentials = dict(email="Fan@Example.TEST", password="fixture-user-password", csrf=csrf)
        signup = dict(credentials, name="Khách Có Tài Khoản")
        self.assertEqual(self.client.post("/register", data=dict(signup, password="short")).status_code, 400)
        self.assertEqual(self.client.post("/register", data=signup).status_code, 303)
        csrf = self.account_token()
        self.assertEqual(self.client.post("/register", data=dict(signup, csrf=csrf)).status_code, 409)
        with self.client.session_transaction() as session:
            self.assertTrue(session.permanent)
            user_id = session["user_id"]
            session["role"] = "checkin"
        with self.database() as connection:
            user = connection.execute("SELECT email, password_hash FROM users WHERE id = %s", (user_id,)).fetchone()
        self.assertEqual(user["email"], "fan@example.test")
        self.assertNotEqual(user["password_hash"], credentials["password"])
        event_page = self.client.get("/events/1").text
        self.assertIn('value="fan@example.test"', event_page)
        self.assertIn('value="Khách Có Tài Khoản"', event_page)
        self.assertIn('action="/events/1/registrations/v3?', event_page)
        self.assertIn('src="/static/v3/booking.js"', event_page)
        with self.client.get("/static/v3/booking.js") as bundle:
            self.assertIn("#sandbox-payment", bundle.text)

        first = self.hold(1, {"quantities": {"standard": 1}}).json["token"]
        cancelled = self.confirm(1, first, csrf=csrf).json["confirmation_url"]
        second = self.hold(12, {"quantities": {"stand": 1}}).json["token"]
        paid = self.confirm(12, second, checkout=True, csrf=csrf, payment_method="qr").json["confirmation_url"]
        with self.database() as connection:
            connection.execute("UPDATE registrations SET cancelled_at = now() WHERE request_id = %s", (first,))

        guest = web.app.test_client()
        guest_token = self.hold(1, {"quantities": {"standard": 1}}, client=guest).json["token"]
        guest_path = self.confirm(1, guest_token, client=guest, email="fan@example.test").json["confirmation_url"]
        guest_code = guest_path.rsplit("/", 1)[-1]
        self.assertEqual(guest.post("/lookup", data={"code": guest_code}, follow_redirects=True).status_code, 200)
        self.assertEqual(self.confirm(12, second, client=guest, payment_method="qr").status_code, 409)

        self.assertEqual(self.client.post("/logout", data={"csrf": csrf}).status_code, 303)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)
            self.assertEqual(session["role"], "checkin")
        self.assertEqual(self.client.get("/my-tickets").status_code, 303)
        credentials["csrf"] = self.account_token("/login")
        self.assertEqual(self.client.post("/login", data=dict(credentials, password="wrong")).status_code, 401)
        login = self.client.post("/login?next=/my-tickets", data=credentials, follow_redirects=True)
        self.assertEqual(login.status_code, 200)
        self.assertIn("Saigon Courtside", login.text)
        self.assertIn("Đã hủy", login.text)
        self.assertIn("Có hiệu lực", login.text)
        self.assertLess(login.text.index(paid), login.text.index(cancelled))
        self.assertNotIn(guest_code, login.text)
        credentials["csrf"] = self.account_token()
        self.assertEqual(self.client.post("/login?next=//example.test", data=credentials).location, "/")

    def test_checkout_rejects_stale_form_after_account_switch(self):
        password = "fixture-user-password"
        guest_csrf = self.account_token("/register")
        for name, email in (("User B", "b@example.test"), ("User A", "a@example.test")):
            csrf = self.account_token()
            self.assertEqual(self.client.post("/register", data=dict(
                csrf=csrf, name=name, email=email, password=password,
            )).status_code, 303)
            self.assertNotEqual(self.account_token(), csrf)

        page = self.client.get("/events/12")
        tab_a_csrf = self.account_token()
        self.assertNotEqual(tab_a_csrf, guest_csrf)
        self.assertIn(f'name="csrf" value="{tab_a_csrf}"', page.text)
        token = self.hold(12, {"quantities": {"stand": 1}}).json["token"]

        # Both tabs use the same cookie jar, but Tab 1 still has User A's form.
        self.assertEqual(self.client.post("/logout", data={"csrf": tab_a_csrf}).status_code, 303)
        signed_out_csrf = self.account_token("/login")
        self.assertNotEqual(signed_out_csrf, tab_a_csrf)
        self.assertEqual(self.client.post("/login", data=dict(
            csrf=signed_out_csrf, email="b@example.test", password=password,
        )).status_code, 303)
        tab_b_csrf = self.account_token()
        self.assertNotEqual(tab_b_csrf, signed_out_csrf)

        stale = self.confirm(12, token, checkout=True, csrf=tab_a_csrf, payment_method="qr")
        self.assertEqual(stale.status_code, 403)
        self.assertIn("tải lại trang", stale.json["error"])
        with self.database() as connection:
            self.assertIsNone(connection.execute(
                "SELECT user_id FROM registrations WHERE request_id = %s", (token,)
            ).fetchone())
        self.assertEqual(self.confirm(12, token, checkout=True, csrf=tab_b_csrf, payment_method="qr").status_code, 200)

    def test_logout_revokes_previous_cookie(self):
        credentials = {"name": "Khách Đăng Xuất", "email": "logout@example.test", "password": "fixture-password"}
        self.assertEqual(self.client.post("/register", data=dict(
            credentials, csrf=self.account_token("/register"),
        )).status_code, 303)
        cookie_name = web.app.config["SESSION_COOKIE_NAME"]
        csrf = self.account_token()
        cookie = self.client.get_cookie(cookie_name)
        for path in ("/my-tickets", "/events/12"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("Set-Cookie", response.headers)
        token = self.hold(12, {"quantities": {"stand": 1}}).json["token"]

        self.assertEqual(self.client.post("/logout", data={"csrf": csrf}).status_code, 303)
        replay = web.app.test_client()
        replay.set_cookie(cookie_name, cookie.value)
        self.assertEqual(replay.get("/my-tickets").location, "/login?next=/my-tickets")
        with replay.session_transaction() as session:
            self.assertNotIn("user_id", session)
            self.assertNotIn("sv", session)
        replay.set_cookie(cookie_name, cookie.value)
        response = self.confirm(12, token, checkout=True, client=replay, csrf=csrf, payment_method="qr")
        self.assertEqual(response.status_code, 401)
        with self.database() as connection:
            self.assertIsNone(connection.execute(
                "SELECT user_id FROM registrations WHERE request_id = %s", (token,)
            ).fetchone())

    def test_sandbox_card_retry_and_payment_qr(self):
        selection = {"quantities": {"stand": 1}}
        token = self.hold(12, selection).json["token"]
        card = dict(payment_method="card", card_expiry="12/30", card_cvv="123")
        self.assertEqual(self.confirm(12, token, card_number="1234", **card).status_code, 400)
        self.assertEqual(self.confirm(12, token, card_number="4000 0000 0000 0002", **card).status_code, 402)
        approved = self.confirm(12, token, card_number="4242 4242 4242 4242", **card)
        self.assertEqual(approved.status_code, 200)
        self.assertIn("Thẻ thanh toán (Sandbox)", self.client.get(approved.json["confirmation_url"]).text)
        self.assertEqual(self.confirm(12, token, payment_method="card").json, approved.json)

        held = self.hold(12, selection).json
        token = held["token"]
        qr_path = f"/events/12/holds/{token}/payment-qr.png"
        with patch.object(web, "qr_png", wraps=web.qr_png) as png:
            response = self.client.get(qr_path)
            self.assertEqual(response.mimetype, "image/png")
            self.assertTrue(response.data.startswith(b"\x89PNG"))
            png.assert_called_once_with(f"VEGO|HOLD|{token[:8]}|{held['total']}")
        self.assertEqual(self.client.get(qr_path.replace("/12/", "/10/")).status_code, 404)
        qr = self.confirm(12, token, payment_method="qr")
        self.assertEqual(qr.status_code, 200)
        self.assertIn("Chuyển khoản QR (Sandbox)", self.client.get(qr.json["confirmation_url"]).text)
        self.assertEqual(self.client.get(qr_path).status_code, 404)

    def test_release_confirmed_hold_returns_existing_order(self):
        held = self.hold(12, {"quantities": {"stand": 1}})
        token = held.json["token"]
        first = self.confirm(12, token, checkout=True, payment_method="qr")
        release = self.client.delete(f"/events/12/holds/{token}")
        self.assertEqual(release.status_code, 409)
        self.assertEqual(release.json, {
            "error": "Đơn đặt vé đã được xác nhận.", "confirmation_url": first.json["confirmation_url"],
        })
        self.assertEqual(self.confirm(12, token, checkout=True, payment_method="qr").json, first.json)
        self.assertEqual(self.client.get("/events/12/availability").json["quantities"]["stand"], 59)

    def test_slow_query_in_postgres(self):
        with TemporaryDirectory() as directory:
            control = Path(directory) / "slow-db.json"
            with patch.dict(os.environ, SLOW_DB_CONTROL_FILE=str(control)):
                control.write_text(json.dumps(dict(sleep_seconds=2, expires_at=time.time() + 60)), encoding="utf-8")
                with self.assertLogs(web.app.logger, level="WARNING") as messages:
                    self.assertEqual(self.client.get("/db").status_code, 503)
                self.assertIn("sqlstate=57014 slow_query_injected=true", "\n".join(messages.output))
                self.assertEqual(self.client.get("/health").status_code, 200)
                control.write_text(json.dumps(dict(sleep_seconds=2, expires_at=time.time() - 1)), encoding="utf-8")
                self.assertEqual(self.client.get("/db").status_code, 200)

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
