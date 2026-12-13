"""Comprehensive unit and HTTP integration tests for SI-AK."""

from __future__ import annotations

import http.cookiejar
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from app import create_server
from db import (
    JAKARTA_TZ,
    evaluate_clock_in_status,
    get_connection,
    init_db,
    verify_password,
)


class TestSIAKCore(unittest.TestCase):
    def test_evaluate_clock_in_status(self) -> None:
        dt_early = datetime(2026, 11, 30, 7, 55, 0, tzinfo=JAKARTA_TZ)
        status, label = evaluate_clock_in_status(dt_early, "08:00", 15)
        self.assertEqual(status, "Hadir")
        self.assertEqual(label, "On Time")

        dt_tol = datetime(2026, 11, 30, 8, 15, 0, tzinfo=JAKARTA_TZ)
        status_tol, label_tol = evaluate_clock_in_status(dt_tol, "08:00", 15)
        self.assertEqual(status_tol, "Hadir")
        self.assertIn("On Time", label_tol)

        dt_late = datetime(2026, 11, 30, 8, 16, 0, tzinfo=JAKARTA_TZ)
        status_late, label_late = evaluate_clock_in_status(dt_late, "08:00", 15)
        self.assertEqual(status_late, "Terlambat")
        self.assertIn("Late", label_late)

    def test_schema_unique_attendance_constraint_and_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            init_db(db_path, seed=True)
            conn = get_connection(db_path)
            try:
                emp_count = conn.execute("SELECT COUNT(*) FROM karyawan").fetchone()[0]
                self.assertGreaterEqual(emp_count, 5)

                admin_row = conn.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
                emp_row = conn.execute("SELECT * FROM users WHERE username = 'karyawan'").fetchone()
                self.assertIsNotNone(admin_row)
                self.assertIsNotNone(emp_row)
                self.assertTrue(verify_password("admin123", admin_row["password_hash"]))
                self.assertTrue(verify_password("karyawan123", emp_row["password_hash"]))
                self.assertNotEqual(admin_row["password_hash"], "admin123")

                # Verify UNIQUE(id_karyawan, tanggal) prevents duplicate daily rows
                budi_id = conn.execute("SELECT id_karyawan FROM karyawan WHERE nik = '1002'").fetchone()[0]
                today_row = conn.execute(
                    "SELECT tanggal FROM absensi WHERE id_karyawan = ? ORDER BY tanggal DESC LIMIT 1",
                    (budi_id,),
                ).fetchone()
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO absensi (id_karyawan, tanggal, status_kehadiran) VALUES (?, ?, 'Hadir')",
                        (budi_id, today_row["tanggal"]),
                    )
            finally:
                conn.close()


class TestSIAKHTTPIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "int_test.db"
        self.server = create_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _new_client(self):
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def _req(self, opener, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with opener.open(req) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return resp.status, json.loads(raw.decode("utf-8")), resp.headers
                return resp.status, raw, resp.headers
        except urllib.error.HTTPError as err:
            raw = err.read()
            return err.code, json.loads(raw.decode("utf-8")), err.headers

    def test_full_karyawan_and_admin_flows(self) -> None:
        emp_client = self._new_client()

        # 1. Invalid login fails
        status, data, _ = self._req(emp_client, "POST", "/api/auth/login", {"username": "karyawan", "password": "wrong"})
        self.assertEqual(status, 401)
        self.assertIn("error", data)

        # 2. Valid karyawan login
        status, data, _ = self._req(emp_client, "POST", "/api/auth/login", {"username": "karyawan", "password": "karyawan123"})
        self.assertEqual(status, 200)
        self.assertEqual(data["user"]["role"], "karyawan")
        self.assertEqual(data["user"]["nama_karyawan"], "Andi Saputra")

        # 3. Role guard blocks admin endpoints for karyawan
        status, _, _ = self._req(emp_client, "GET", "/api/admin/karyawan")
        self.assertEqual(status, 403)

        # 4. Clock-out before clock-in rejected
        status, _, _ = self._req(emp_client, "POST", "/api/absensi/pulang", {})
        self.assertEqual(status, 400)

        # 5. Clock-in succeeds once and rejects duplicate
        status, in_data, _ = self._req(emp_client, "POST", "/api/absensi/masuk", {"keterangan": "Tes hadir"})
        self.assertEqual(status, 201)
        self.assertIn(in_data["verifikasi"], ("On Time", "Late"))

        status, _, _ = self._req(emp_client, "POST", "/api/absensi/masuk", {})
        self.assertEqual(status, 409)

        # 6. Clock-out succeeds once and rejects duplicate
        status, out_data, _ = self._req(emp_client, "POST", "/api/absensi/pulang", {})
        self.assertEqual(status, 200)
        self.assertIsNotNone(out_data["absensi"]["jam_pulang"])

        status, _, _ = self._req(emp_client, "POST", "/api/absensi/pulang", {})
        self.assertEqual(status, 409)

        # 7. Employee history returns records
        status, hist, _ = self._req(emp_client, "GET", "/api/absensi/riwayat")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(hist["records"]), 4)

        # 8. Admin login and full management flows
        admin_client = self._new_client()
        status, adm, _ = self._req(admin_client, "POST", "/api/auth/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(status, 200)
        self.assertEqual(adm["user"]["role"], "admin_it")

        # Create employee + linked user
        status, created_emp, _ = self._req(
            admin_client,
            "POST",
            "/api/admin/karyawan",
            {
                "nik": "1009",
                "nama_karyawan": "Fajar Nugroho",
                "email": "fajar@perusahaan.co.id",
                "jabatan": "QA Engineer",
                "departemen": "IT",
                "status_kerja": "Aktif",
            },
        )
        self.assertEqual(status, 201)
        new_emp_id = created_emp["karyawan"]["id_karyawan"]

        status, created_usr, _ = self._req(
            admin_client,
            "POST",
            "/api/admin/users",
            {
                "username": "fajar",
                "password": "fajar123",
                "role": "karyawan",
                "id_karyawan": new_emp_id,
                "is_active": True,
            },
        )
        self.assertEqual(status, 201)

        # Update work-hour settings
        status, upd_cfg, _ = self._req(
            admin_client,
            "PUT",
            "/api/admin/pengaturan",
            {"jam_masuk_standar": "08:30", "jam_pulang_standar": "17:30", "toleransi_telat": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(upd_cfg["pengaturan"]["jam_masuk_standar"], "08:30")
        self.assertEqual(upd_cfg["pengaturan"]["toleransi_telat"], 10)

        # Report JSON and PDF export
        status, rep, _ = self._req(admin_client, "GET", "/api/admin/laporan")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(rep["summary"]), 6)

        status, pdf_bytes, headers = self._req(admin_client, "GET", "/api/admin/laporan/pdf")
        self.assertEqual(status, 200)
        self.assertIn("application/pdf", headers.get("Content-Type", ""))
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf_bytes.strip().endswith(b"%%EOF"))

        # Activity logs captured everything
        status, logs, _ = self._req(admin_client, "GET", "/api/admin/logs")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(logs["logs"]), 6)

        # Static HTML served
        status, html_bytes, headers = self._req(admin_client, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn(b"SI-AK", html_bytes)


if __name__ == "__main__":
    unittest.main()
