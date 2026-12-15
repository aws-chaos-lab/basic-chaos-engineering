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
        patch.dict(web.app.config, TESTING=True, SECRET_KEY="integration-test", ADMIN_PASSWORD="fixture-password").start()
        with cls.database() as connection:
            original = Path(web.__file__).with_name("schema.sql").read_text(encoding="utf-8")
            connection.execute(original.split("ALTER TABLE events", 1)[0])
            connection.execute(
                """INSERT INTO registrations (request_id, code, event_id, attendee_name, email)
                   VALUES (%s, %s, 1, 'Legacy Demo', 'legacy@example.test')""",
                (uuid.uuid4(), "A" * 20),
            )

        runner = web.app.test_cli_runner()
        for _ in range(2):
            result = runner.invoke(args=["init-db"])
            if result.exception:
                raise result.exception
            assert result.exit_code == 0, result.output

    @classmethod
    def drop_schema(cls):
        with cls.connect() as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(cls.schema))

    def setUp(self):
        self.client = web.app.test_client()
        with self.database() as connection:
            connection.execute("DELETE FROM registrations WHERE code <> %s", ("A" * 20,))
            connection.execute("DELETE FROM booking_holds")

    def hold(self, event, selection, token=None, client=None):
        return (client or self.client).post(f"/events/{event}/holds",
                                            json={"token": token or str(uuid.uuid4()), "selection": selection})

    def confirm(self, event, token, **overrides):
        body = dict(request_token=token, name="Khách Demo", email="demo@example.test", **overrides)
        return self.client.post(f"/events/{event}/registrations", data=body, headers={"Accept": "application/json"})

    def test_migrated_ticket_and_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/db").status_code, 200)
        self.assertEqual(self.client.get("/events/1/availability").json["quantities"]["standard"], 99)
        lookup = self.client.post("/lookup", data={"code": "a" * 20}, follow_redirects=True)
        self.assertEqual(lookup.status_code, 200)
        self.assertIn("Cloud Lab Day", lookup.text)
        self.assertNotIn("legacy@example.test", lookup.text)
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


if __name__ == "__main__":
    unittest.main()
