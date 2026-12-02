"""Tests for INGRES Groundwater Assistant."""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app
import build_db


class IngresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_db = Path(__file__).with_name("test_ingres.db")
        count = build_db.build_db(db_path=cls.tmp_db)
        assert count == 207
        app.DB_PATH = cls.tmp_db
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if cls.tmp_db.exists():
            cls.tmp_db.unlink()

    def test_extract_filters_aliases_and_all_states(self):
        with app.connect_db(self.tmp_db) as conn:
            states, _ = app.list_states_and_years(conn)
        self.assertEqual(len(states), 37)

        matched_states, matched_years = app.extract_filters(
            "Compare Tamil Nadu, Uttar Pradesh and Lakshadweep in 2023 and 2024",
            states,
        )
        self.assertEqual(matched_states, ["LAKSHDWEEP", "TAMILNADU", "UTTAR PRADESH"])
        self.assertEqual(matched_years, [2023, 2024])

    def test_query_returns_full_columns_and_fallback(self):
        with app.connect_db(self.tmp_db) as conn:
            rows, states, years = app.query_for_question(conn, "Punjab 2024")
            self.assertEqual((states, years, len(rows)), (["PUNJAB"], [2024], 1))
            self.assertIn("Extractable_Resource_ham", rows[0])
            self.assertAlmostEqual(rows[0]["Extraction_Percentage"], 159.58179, places=4)

            all_rows, s2, y2 = app.query_for_question(conn, "Which state had highest extraction?")
            self.assertEqual((s2, y2, len(all_rows)), ([], [], 207))

    def test_http_get_index_and_api_data(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INGRES Groundwater Assistant", html)

        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/data?state=PUNJAB") as resp:
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(data["states"]), 37)
            self.assertEqual([r["Year"] for r in data["rows"]], [2016, 2019, 2021, 2022, 2023, 2024])

    def test_http_ask_validation_and_mocked_gemini(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/ask",
            data=json.dumps({"query": "Punjab 2024"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 400)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}, clear=False), \
             patch("app.call_gemini", return_value="Punjab is Over-Exploited at 159.6% in 2024.") as mock_call:
            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/ask",
                data=json.dumps({"query": "Punjab 2024"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_ok) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(body["matched_states"], ["PUNJAB"])
                self.assertEqual(body["matched_years"], [2024])
                self.assertEqual(body["rows_used"], 1)
                self.assertIn("159.6%", body["response"])
                mock_call.assert_called_once()


if __name__ == "__main__":
    unittest.main()
