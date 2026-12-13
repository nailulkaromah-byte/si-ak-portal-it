"""SI-AK HTTP Server, REST API, Session Auth, and Business Logic."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from db import (
    DEFAULT_DB_PATH,
    evaluate_clock_in_status,
    get_connection,
    hash_password,
    init_db,
    log_activity,
    now_jakarta,
    verify_password,
)
from pdf_export import generate_attendance_report_pdf

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SECRET_PATH = BASE_DIR / ".siak_secret"
SESSION_COOKIE_NAME = "si_ak_session"
SESSION_TTL_SECONDS = 60 * 60 * 12  # 12 hours

VALID_ROLES = {"admin_it", "karyawan"}
VALID_WORK_STATUSES = {"Aktif", "Nonaktif"}
VALID_ATTENDANCE_STATUSES = {"Hadir", "Terlambat", "Izin", "Sakit", "Alpa"}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)(:[0-5]\d)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def load_or_create_secret(secret_file: Path = SECRET_PATH) -> bytes:
    """Load persistent HMAC signing key or generate one if absent."""
    env_secret = os.environ.get("SIAK_SECRET")
    if env_secret:
        return env_secret.encode("utf-8")
    if secret_file.exists():
        return secret_file.read_bytes().strip()
    key = secrets.token_hex(32).encode("utf-8")
    try:
        secret_file.write_bytes(key)
    except OSError:
        pass
    return key


def sign_token(payload: dict[str, Any], secret: bytes) -> str:
    """Create an HMAC-SHA256 signed session token."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_token(token: str, secret: bytes) -> dict[str, Any] | None:
    """Verify signed session token and check expiry."""
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def rows_to_list(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [{k: r[k] for k in r.keys()} for r in rows]


class SIAKApplication:
    """Encapsulates database path, secret key, and business logic for SI-AK."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH, secret: bytes | None = None) -> None:
        self.db_path = Path(db_path)
        self.secret = secret or load_or_create_secret()
        init_db(self.db_path, seed=True)

    def conn(self) -> sqlite3.Connection:
        return get_connection(self.db_path)

    def get_settings(self, conn: sqlite3.Connection) -> dict[str, Any]:
        row = conn.execute(
            "SELECT id_pengaturan, jam_masuk_standar, jam_pulang_standar, toleransi_telat "
            "FROM pengaturan_absensi ORDER BY id_pengaturan ASC LIMIT 1"
        ).fetchone()
        if row is None:
            return {"id_pengaturan": 1, "jam_masuk_standar": "08:00", "jam_pulang_standar": "17:00", "toleransi_telat": 15}
        return row_to_dict(row)  # type: ignore[return-value]

    def get_user_context(self, conn: sqlite3.Connection, id_user: int) -> dict[str, Any] | None:
        row = conn.execute(
            """
            SELECT u.id_user, u.username, u.role, u.id_karyawan, u.is_active,
                   k.nik, k.nama_karyawan, k.email, k.jabatan, k.departemen, k.status_kerja
            FROM users u
            LEFT JOIN karyawan k ON u.id_karyawan = k.id_karyawan
            WHERE u.id_user = ?
            """,
            (id_user,),
        ).fetchone()
        if row is None:
            return None
        data = row_to_dict(row)
        assert data is not None
        if not data["is_active"]:
            return None
        if data["role"] == "karyawan" and data.get("status_kerja") == "Nonaktif":
            return None
        return data

    def build_report_data(
        self,
        conn: sqlite3.Connection,
        id_karyawan: int | None = None,
        search_q: str = "",
        bulan: str = "",
        start_date: str = "",
        end_date: str = "",
    ) -> dict[str, Any]:
        """Compute employee attendance recapitulation and matching detail records."""
        date_clauses: list[str] = []
        date_params: list[Any] = []

        if bulan and MONTH_RE.match(bulan):
            date_clauses.append("strftime('%Y-%m', a.tanggal) = ?")
            date_params.append(bulan)
        if start_date and DATE_RE.match(start_date):
            date_clauses.append("a.tanggal >= ?")
            date_params.append(start_date)
        if end_date and DATE_RE.match(end_date):
            date_clauses.append("a.tanggal <= ?")
            date_params.append(end_date)

        emp_clauses: list[str] = []
        emp_params: list[Any] = []
        if id_karyawan is not None:
            emp_clauses.append("k.id_karyawan = ?")
            emp_params.append(id_karyawan)
        if search_q:
            emp_clauses.append("(LOWER(k.nama_karyawan) LIKE ? OR LOWER(k.nik) LIKE ? OR LOWER(COALESCE(k.departemen,'')) LIKE ?)")
            like = f"%{search_q.lower()}%"
            emp_params.extend([like, like, like])

        emp_where = ("WHERE " + " AND ".join(emp_clauses)) if emp_clauses else ""
        join_date_cond = ("AND " + " AND ".join(date_clauses)) if date_clauses else ""

        summary_sql = f"""
            SELECT
                k.id_karyawan,
                k.nik,
                k.nama_karyawan,
                k.jabatan,
                k.departemen,
                k.status_kerja,
                COALESCE(SUM(CASE WHEN a.status_kehadiran = 'Hadir' THEN 1 ELSE 0 END), 0) AS hadir,
                COALESCE(SUM(CASE WHEN a.status_kehadiran = 'Terlambat' THEN 1 ELSE 0 END), 0) AS terlambat,
                COALESCE(SUM(CASE WHEN a.status_kehadiran = 'Izin' THEN 1 ELSE 0 END), 0) AS izin,
                COALESCE(SUM(CASE WHEN a.status_kehadiran = 'Sakit' THEN 1 ELSE 0 END), 0) AS sakit,
                COALESCE(SUM(CASE WHEN a.status_kehadiran = 'Alpa' THEN 1 ELSE 0 END), 0) AS alpa,
                COALESCE(SUM(CASE WHEN a.status_kehadiran IN ('Hadir', 'Terlambat') THEN 1 ELSE 0 END), 0) AS total_kehadiran
            FROM karyawan k
            LEFT JOIN absensi a ON k.id_karyawan = a.id_karyawan {join_date_cond}
            {emp_where}
            GROUP BY k.id_karyawan
            ORDER BY k.nik ASC
        """
        summary_rows = rows_to_list(conn.execute(summary_sql, [*date_params, *emp_params]).fetchall())

        detail_clauses = list(emp_clauses) + list(date_clauses)
        detail_where = ("WHERE " + " AND ".join(detail_clauses)) if detail_clauses else ""
        detail_sql = f"""
            SELECT
                a.id_absensi,
                a.id_karyawan,
                k.nik,
                k.nama_karyawan,
                k.departemen,
                a.tanggal,
                a.jam_masuk,
                a.jam_pulang,
                a.status_kehadiran,
                a.keterangan
            FROM absensi a
            JOIN karyawan k ON a.id_karyawan = k.id_karyawan
            {detail_where}
            ORDER BY a.tanggal DESC, k.nik ASC
        """
        detail_rows = rows_to_list(conn.execute(detail_sql, [*emp_params, *date_params]).fetchall())

        return {"summary": summary_rows, "details": detail_rows}


class SIAKRequestHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler routing static assets and SI-AK JSON/PDF APIs."""

    server_version = "SIAK/1.0"

    @property
    def app(self) -> SIAKApplication:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Quiet clean logging during automated tests; enable if SIAK_DEBUG=1
        if os.environ.get("SIAK_DEBUG") == "1":
            super().log_message(format, *args)

    # ---- Helpers ----

    def send_json(self, status: int, payload: Any, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json(status, {"error": message})

    def read_json_body(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                return None
            return data
        except Exception:
            return None

    def get_session_user(self) -> dict[str, Any] | None:
        cookie_header = self.headers.get("Cookie", "")
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        if morsel is None:
            return None
        data = verify_token(morsel.value, self.app.secret)
        if data is None:
            return None
        id_user = data.get("id_user")
        if not isinstance(id_user, int):
            return None
        conn = self.app.conn()
        try:
            return self.app.get_user_context(conn, id_user)
        finally:
            conn.close()

    def require_auth(self, role: str | None = None) -> dict[str, Any] | None:
        user = self.get_session_user()
        if user is None:
            self.send_error_json(HTTPStatus.UNAUTHORIZED, "Sesi tidak valid atau telah berakhir. Silakan login kembali.")
            return None
        if role is not None and user["role"] != role:
            self.send_error_json(HTTPStatus.FORBIDDEN, "Anda tidak memiliki hak akses untuk fitur ini.")
            return None
        return user

    # ---- Routing ----

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path.startswith("/api/"):
            self.handle_api_get(path, qs)
            return
        self.serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint tidak ditemukan.")
            return
        self.handle_api_post(parsed.path)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint tidak ditemukan.")
            return
        self.handle_api_put(parsed.path)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint tidak ditemukan.")
            return
        self.handle_api_delete(parsed.path)

    # ---- Static File Serving ----

    def serve_static(self, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            # SPA fallback to index.html for client-side routes without file extension
            if "." not in Path(rel).name:
                target = STATIC_DIR / "index.html"
            else:
                self.send_response(HTTPStatus.NOT_FOUND)
                self.end_headers()
                return
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8" if (ctype or "").startswith("text/") or ctype == "application/javascript" else (ctype or "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ---- API GET ----

    def handle_api_get(self, path: str, qs: dict[str, list[str]]) -> None:
        if path == "/api/health":
            self.send_json(HTTPStatus.OK, {"status": "ok", "timezone": "Asia/Jakarta", "server_time": now_jakarta().isoformat()})
            return

        if path == "/api/auth/me":
            user = self.require_auth()
            if not user:
                return
            conn = self.app.conn()
            try:
                settings = self.app.get_settings(conn)
            finally:
                conn.close()
            self.send_json(
                HTTPStatus.OK,
                {
                    "user": user,
                    "pengaturan": settings,
                    "server_time": now_jakarta().isoformat(),
                },
            )
            return

        if path == "/api/karyawan/dashboard":
            user = self.require_auth()
            if not user:
                return
            id_karyawan = user.get("id_karyawan")
            now = now_jakarta()
            today_str = now.date().isoformat()
            month_str = now.strftime("%Y-%m")
            conn = self.app.conn()
            try:
                settings = self.app.get_settings(conn)
                today_record = None
                recent_records: list[dict[str, Any]] = []
                month_stats = {"hadir": 0, "terlambat": 0, "izin": 0, "sakit": 0, "alpa": 0}
                if id_karyawan is not None:
                    today_record = row_to_dict(
                        conn.execute(
                            "SELECT * FROM absensi WHERE id_karyawan = ? AND tanggal = ?",
                            (id_karyawan, today_str),
                        ).fetchone()
                    )
                    recent_records = rows_to_list(
                        conn.execute(
                            "SELECT * FROM absensi WHERE id_karyawan = ? ORDER BY tanggal DESC LIMIT 7",
                            (id_karyawan,),
                        ).fetchall()
                    )
                    stat_row = conn.execute(
                        """
                        SELECT
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Hadir' THEN 1 ELSE 0 END), 0) AS hadir,
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Terlambat' THEN 1 ELSE 0 END), 0) AS terlambat,
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Izin' THEN 1 ELSE 0 END), 0) AS izin,
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Sakit' THEN 1 ELSE 0 END), 0) AS sakit,
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Alpa' THEN 1 ELSE 0 END), 0) AS alpa
                        FROM absensi
                        WHERE id_karyawan = ? AND strftime('%Y-%m', tanggal) = ?
                        """,
                        (id_karyawan, month_str),
                    ).fetchone()
                    if stat_row is not None:
                        month_stats = row_to_dict(stat_row)  # type: ignore[assignment]
            finally:
                conn.close()
            self.send_json(
                HTTPStatus.OK,
                {
                    "user": user,
                    "today": today_str,
                    "server_time": now.isoformat(),
                    "pengaturan": settings,
                    "today_absensi": today_record,
                    "month_stats": month_stats,
                    "recent_absensi": recent_records,
                },
            )
            return

        if path == "/api/absensi/riwayat":
            user = self.require_auth()
            if not user:
                return
            id_karyawan = user.get("id_karyawan")
            bulan = (qs.get("bulan", [""])[0] or "").strip()
            tanggal = (qs.get("tanggal", [""])[0] or "").strip()
            status = (qs.get("status", [""])[0] or "").strip()

            if id_karyawan is None:
                self.send_json(HTTPStatus.OK, {"records": [], "summary": {"hadir": 0, "terlambat": 0, "izin": 0, "sakit": 0, "alpa": 0}})
                return

            clauses = ["id_karyawan = ?"]
            params: list[Any] = [id_karyawan]
            if tanggal and DATE_RE.match(tanggal):
                clauses.append("tanggal = ?")
                params.append(tanggal)
            elif bulan and MONTH_RE.match(bulan):
                clauses.append("strftime('%Y-%m', tanggal) = ?")
                params.append(bulan)
            if status in VALID_ATTENDANCE_STATUSES:
                clauses.append("status_kehadiran = ?")
                params.append(status)

            where_sql = " AND ".join(clauses)
            conn = self.app.conn()
            try:
                records = rows_to_list(
                    conn.execute(
                        f"SELECT * FROM absensi WHERE {where_sql} ORDER BY tanggal DESC",
                        params,
                    ).fetchall()
                )
                summary = {
                    "hadir": sum(1 for r in records if r["status_kehadiran"] == "Hadir"),
                    "terlambat": sum(1 for r in records if r["status_kehadiran"] == "Terlambat"),
                    "izin": sum(1 for r in records if r["status_kehadiran"] == "Izin"),
                    "sakit": sum(1 for r in records if r["status_kehadiran"] == "Sakit"),
                    "alpa": sum(1 for r in records if r["status_kehadiran"] == "Alpa"),
                }
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"records": records, "summary": summary})
            return

        # ---- Admin IT Endpoints ----
        if path == "/api/admin/dashboard":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            now = now_jakarta()
            today_str = now.date().isoformat()
            conn = self.app.conn()
            try:
                settings = self.app.get_settings(conn)
                total_emp = conn.execute("SELECT COUNT(*) FROM karyawan WHERE status_kerja = 'Aktif'").fetchone()[0]
                total_users = conn.execute("SELECT COUNT(*) FROM users WHERE is_active = 1").fetchone()[0]
                today_counts = row_to_dict(
                    conn.execute(
                        """
                        SELECT
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Hadir' THEN 1 ELSE 0 END), 0) AS hadir,
                            COALESCE(SUM(CASE WHEN status_kehadiran = 'Terlambat' THEN 1 ELSE 0 END), 0) AS terlambat,
                            COALESCE(SUM(CASE WHEN status_kehadiran IN ('Hadir', 'Terlambat') AND jam_pulang IS NULL THEN 1 ELSE 0 END), 0) AS belum_pulang,
                            COALESCE(SUM(CASE WHEN status_kehadiran IN ('Izin', 'Sakit', 'Alpa') THEN 1 ELSE 0 END), 0) AS tidak_hadir
                        FROM absensi
                        WHERE tanggal = ?
                        """,
                        (today_str,),
                    ).fetchone()
                )
                today_list = rows_to_list(
                    conn.execute(
                        """
                        SELECT k.id_karyawan, k.nik, k.nama_karyawan, k.jabatan, k.departemen,
                               a.id_absensi, a.tanggal, a.jam_masuk, a.jam_pulang, a.status_kehadiran, a.keterangan
                        FROM karyawan k
                        LEFT JOIN absensi a ON k.id_karyawan = a.id_karyawan AND a.tanggal = ?
                        WHERE k.status_kerja = 'Aktif'
                        ORDER BY k.nik ASC
                        """,
                        (today_str,),
                    ).fetchall()
                )
                recent_logs = rows_to_list(
                    conn.execute(
                        """
                        SELECT l.id_log, l.aktivitas, l.waktu_aktivitas, u.username, k.nama_karyawan
                        FROM log_aktivitas l
                        LEFT JOIN users u ON l.id_user = u.id_user
                        LEFT JOIN karyawan k ON u.id_karyawan = k.id_karyawan
                        ORDER BY l.id_log DESC
                        LIMIT 8
                        """
                    ).fetchall()
                )
            finally:
                conn.close()
            self.send_json(
                HTTPStatus.OK,
                {
                    "today": today_str,
                    "server_time": now.isoformat(),
                    "pengaturan": settings,
                    "kpis": {
                        "total_karyawan_aktif": total_emp,
                        "total_pengguna_aktif": total_users,
                        **(today_counts or {}),
                    },
                    "today_attendance": today_list,
                    "recent_logs": recent_logs,
                },
            )
            return

        if path == "/api/admin/karyawan":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            q = (qs.get("q", [""])[0] or "").strip().lower()
            status = (qs.get("status", [""])[0] or "").strip()
            clauses: list[str] = []
            params: list[Any] = []
            if q:
                clauses.append("(LOWER(k.nik) LIKE ? OR LOWER(k.nama_karyawan) LIKE ? OR LOWER(COALESCE(k.departemen,'')) LIKE ? OR LOWER(COALESCE(k.jabatan,'')) LIKE ?)")
                like = f"%{q}%"
                params.extend([like, like, like, like])
            if status in VALID_WORK_STATUSES:
                clauses.append("k.status_kerja = ?")
                params.append(status)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            conn = self.app.conn()
            try:
                rows = rows_to_list(
                    conn.execute(
                        f"""
                        SELECT k.*, u.id_user, u.username, u.role AS user_role, u.is_active AS user_active
                        FROM karyawan k
                        LEFT JOIN users u ON k.id_karyawan = u.id_karyawan
                        {where_sql}
                        ORDER BY k.nik ASC
                        """,
                        params,
                    ).fetchall()
                )
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"karyawan": rows})
            return

        if path == "/api/admin/users":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            conn = self.app.conn()
            try:
                rows = rows_to_list(
                    conn.execute(
                        """
                        SELECT u.id_user, u.username, u.role, u.id_karyawan, u.is_active,
                               k.nik, k.nama_karyawan, k.departemen, k.jabatan, k.status_kerja
                        FROM users u
                        LEFT JOIN karyawan k ON u.id_karyawan = k.id_karyawan
                        ORDER BY u.id_user ASC
                        """
                    ).fetchall()
                )
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"users": rows})
            return

        if path == "/api/admin/pengaturan":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            conn = self.app.conn()
            try:
                settings = self.app.get_settings(conn)
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"pengaturan": settings})
            return

        if path in ("/api/admin/laporan", "/api/admin/laporan/pdf"):
            user = self.require_auth(role="admin_it")
            if not user:
                return
            id_k_raw = (qs.get("id_karyawan", [""])[0] or "").strip()
            id_karyawan = int(id_k_raw) if id_k_raw.isdigit() else None
            q = (qs.get("q", [""])[0] or "").strip()
            bulan = (qs.get("bulan", [""])[0] or "").strip()
            start_date = (qs.get("start_date", [""])[0] or "").strip()
            end_date = (qs.get("end_date", [""])[0] or "").strip()

            conn = self.app.conn()
            try:
                report = self.app.build_report_data(conn, id_karyawan, q, bulan, start_date, end_date)
                emp_label = "Semua Karyawan"
                if id_karyawan is not None:
                    emp_row = conn.execute(
                        "SELECT nik, nama_karyawan FROM karyawan WHERE id_karyawan = ?", (id_karyawan,)
                    ).fetchone()
                    if emp_row:
                        emp_label = f"{emp_row['nik']} - {emp_row['nama_karyawan']}"
                elif q:
                    emp_label = f"Pencarian: {q}"

                if path == "/api/admin/laporan/pdf":
                    period_label = bulan or (
                        f"{start_date or '...'} s/d {end_date or '...'}" if (start_date or end_date) else "Semua Periode"
                    )
                    generated_at = now_jakarta().strftime("%Y-%m-%d %H:%M:%S")
                    pdf_bytes = generate_attendance_report_pdf(
                        summary_rows=report["summary"],
                        detail_rows=report["details"],
                        period_label=period_label,
                        generated_at=generated_at,
                        employee_filter_label=emp_label,
                    )
                    with conn:
                        log_activity(conn, user["id_user"], f"Mengunduh laporan absensi PDF ({period_label}, {emp_label})")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", 'attachment; filename="laporan-absensi-siak.pdf"')
                    self.send_header("Content-Length", str(len(pdf_bytes)))
                    self.end_headers()
                    self.wfile.write(pdf_bytes)
                    return
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, report)
            return

        if path == "/api/admin/logs":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            q = (qs.get("q", [""])[0] or "").strip().lower()
            limit_raw = (qs.get("limit", ["100"])[0] or "100").strip()
            limit = min(max(int(limit_raw) if limit_raw.isdigit() else 100, 1), 500)
            clauses = []
            params: list[Any] = []
            if q:
                clauses.append("(LOWER(l.aktivitas) LIKE ? OR LOWER(COALESCE(u.username,'')) LIKE ? OR LOWER(COALESCE(k.nama_karyawan,'')) LIKE ?)")
                like = f"%{q}%"
                params.extend([like, like, like])
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            conn = self.app.conn()
            try:
                logs = rows_to_list(
                    conn.execute(
                        f"""
                        SELECT l.id_log, l.id_user, l.aktivitas, l.waktu_aktivitas,
                               u.username, u.role, k.nama_karyawan
                        FROM log_aktivitas l
                        LEFT JOIN users u ON l.id_user = u.id_user
                        LEFT JOIN karyawan k ON u.id_karyawan = k.id_karyawan
                        {where_sql}
                        ORDER BY l.id_log DESC
                        LIMIT ?
                        """,
                        [*params, limit],
                    ).fetchall()
                )
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"logs": logs})
            return

        self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint GET tidak ditemukan.")

    # ---- API POST ----

    def handle_api_post(self, path: str) -> None:
        if path == "/api/auth/login":
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            username = str(body.get("username", "")).strip()
            password = str(body.get("password", ""))
            if not username or not password:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Username dan password wajib diisi.")
                return

            conn = self.app.conn()
            try:
                row = conn.execute(
                    """
                    SELECT u.*, k.status_kerja
                    FROM users u
                    LEFT JOIN karyawan k ON u.id_karyawan = k.id_karyawan
                    WHERE u.username = ?
                    """,
                    (username,),
                ).fetchone()
                if row is None or not verify_password(password, row["password_hash"]):
                    self.send_error_json(HTTPStatus.UNAUTHORIZED, "Username atau password salah.")
                    return
                if not row["is_active"]:
                    self.send_error_json(HTTPStatus.FORBIDDEN, "Akun pengguna dinonaktifkan. Hubungi Admin IT.")
                    return
                if row["role"] == "karyawan" and row["status_kerja"] == "Nonaktif":
                    self.send_error_json(HTTPStatus.FORBIDDEN, "Status karyawan nonaktif. Hubungi Admin IT.")
                    return

                user_ctx = self.app.get_user_context(conn, row["id_user"])
                with conn:
                    log_activity(conn, row["id_user"], f"Login berhasil sebagai {row['role']} ({username})")
            finally:
                conn.close()

            token = sign_token(
                {"id_user": row["id_user"], "role": row["role"], "exp": int(time.time()) + SESSION_TTL_SECONDS},
                self.app.secret,
            )
            cookie_val = f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"
            self.send_json(HTTPStatus.OK, {"user": user_ctx}, extra_headers={"Set-Cookie": cookie_val})
            return

        if path == "/api/auth/logout":
            user = self.get_session_user()
            if user is not None:
                conn = self.app.conn()
                try:
                    with conn:
                        log_activity(conn, user["id_user"], f"Logout dari sistem ({user['username']})")
                finally:
                    conn.close()
            cookie_val = f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            self.send_json(HTTPStatus.OK, {"message": "Berhasil logout."}, extra_headers={"Set-Cookie": cookie_val})
            return

        if path == "/api/absensi/masuk":
            user = self.require_auth()
            if not user:
                return
            id_karyawan = user.get("id_karyawan")
            if id_karyawan is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Akun ini belum terhubung dengan data karyawan.")
                return
            if user.get("status_kerja") == "Nonaktif":
                self.send_error_json(HTTPStatus.FORBIDDEN, "Karyawan berstatus Nonaktif tidak dapat melakukan absensi.")
                return

            body = self.read_json_body() or {}
            note = str(body.get("keterangan", "")).strip()

            now = now_jakarta()
            today_str = now.date().isoformat()
            time_str = now.strftime("%H:%M:%S")

            conn = self.app.conn()
            try:
                existing = conn.execute(
                    "SELECT id_absensi, status_kehadiran FROM absensi WHERE id_karyawan = ? AND tanggal = ?",
                    (id_karyawan, today_str),
                ).fetchone()
                if existing is not None:
                    self.send_error_json(
                        HTTPStatus.CONFLICT,
                        f"Anda sudah tercatat pada hari ini dengan status {existing['status_kehadiran']}. Absen masuk hanya dapat dilakukan 1 kali sehari.",
                    )
                    return

                settings = self.app.get_settings(conn)
                status_db, label = evaluate_clock_in_status(
                    now,
                    settings["jam_masuk_standar"],
                    int(settings["toleransi_telat"]),
                )
                ket_final = f"{label}" + (f" - {note}" if note else "")

                try:
                    with conn:
                        cur = conn.execute(
                            """
                            INSERT INTO absensi (id_karyawan, tanggal, jam_masuk, jam_pulang, status_kehadiran, keterangan)
                            VALUES (?, ?, ?, NULL, ?, ?)
                            """,
                            (id_karyawan, today_str, time_str, status_db, ket_final),
                        )
                        absensi_id = cur.lastrowid
                        log_activity(conn, user["id_user"], f"Absen masuk pukul {time_str} WIB ({status_db} / {label})")
                except sqlite3.IntegrityError:
                    self.send_error_json(HTTPStatus.CONFLICT, "Absensi masuk hari ini sudah tercatat.")
                    return

                record = row_to_dict(conn.execute("SELECT * FROM absensi WHERE id_absensi = ?", (absensi_id,)).fetchone())
            finally:
                conn.close()

            self.send_json(
                HTTPStatus.CREATED,
                {
                    "message": f"Absen masuk berhasil dicatat ({label}).",
                    "verifikasi": "On Time" if status_db == "Hadir" else "Late",
                    "label": label,
                    "absensi": record,
                },
            )
            return

        if path == "/api/absensi/pulang":
            user = self.require_auth()
            if not user:
                return
            id_karyawan = user.get("id_karyawan")
            if id_karyawan is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Akun ini belum terhubung dengan data karyawan.")
                return

            now = now_jakarta()
            today_str = now.date().isoformat()
            time_str = now.strftime("%H:%M:%S")

            conn = self.app.conn()
            try:
                existing = conn.execute(
                    "SELECT * FROM absensi WHERE id_karyawan = ? AND tanggal = ?",
                    (id_karyawan, today_str),
                ).fetchone()
                if existing is None:
                    self.send_error_json(
                        HTTPStatus.BAD_REQUEST,
                        "Anda belum melakukan absensi masuk hari ini. Lakukan Absen Masuk terlebih dahulu.",
                    )
                    return
                if not existing["jam_masuk"]:
                    self.send_error_json(
                        HTTPStatus.BAD_REQUEST,
                        f"Tidak dapat melakukan absen pulang karena status hari ini adalah {existing['status_kehadiran']}.",
                    )
                    return
                if existing["jam_pulang"]:
                    self.send_error_json(
                        HTTPStatus.CONFLICT,
                        f"Anda sudah melakukan absen pulang hari ini pada pukul {existing['jam_pulang']} WIB.",
                    )
                    return

                with conn:
                    conn.execute(
                        "UPDATE absensi SET jam_pulang = ? WHERE id_absensi = ?",
                        (time_str, existing["id_absensi"]),
                    )
                    log_activity(conn, user["id_user"], f"Absen pulang pukul {time_str} WIB")
                updated = row_to_dict(
                    conn.execute("SELECT * FROM absensi WHERE id_absensi = ?", (existing["id_absensi"],)).fetchone()
                )
            finally:
                conn.close()

            self.send_json(
                HTTPStatus.OK,
                {
                    "message": f"Absen pulang berhasil dicatat pukul {time_str} WIB.",
                    "absensi": updated,
                },
            )
            return

        if path == "/api/admin/karyawan":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            nik = str(body.get("nik", "")).strip()
            nama = str(body.get("nama_karyawan", "")).strip()
            email = str(body.get("email", "")).strip() or None
            jabatan = str(body.get("jabatan", "")).strip() or None
            departemen = str(body.get("departemen", "")).strip() or None
            status_kerja = str(body.get("status_kerja", "Aktif")).strip() or "Aktif"

            if not nik or not nama:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "NIK dan Nama Karyawan wajib diisi.")
                return
            if status_kerja not in VALID_WORK_STATUSES:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Status kerja harus 'Aktif' atau 'Nonaktif'.")
                return

            conn = self.app.conn()
            try:
                try:
                    with conn:
                        cur = conn.execute(
                            """
                            INSERT INTO karyawan (nik, nama_karyawan, email, jabatan, departemen, status_kerja)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (nik, nama, email, jabatan, departemen, status_kerja),
                        )
                        new_id = cur.lastrowid
                        log_activity(conn, user["id_user"], f"Menambahkan data karyawan {nik} - {nama}")
                except sqlite3.IntegrityError:
                    self.send_error_json(HTTPStatus.CONFLICT, f"NIK '{nik}' sudah terdaftar.")
                    return
                row = row_to_dict(conn.execute("SELECT * FROM karyawan WHERE id_karyawan = ?", (new_id,)).fetchone())
            finally:
                conn.close()
            self.send_json(HTTPStatus.CREATED, {"message": "Data karyawan berhasil ditambahkan.", "karyawan": row})
            return

        if path == "/api/admin/users":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            username = str(body.get("username", "")).strip()
            password = str(body.get("password", ""))
            role = str(body.get("role", "karyawan")).strip()
            id_k_raw = body.get("id_karyawan")
            id_karyawan = int(id_k_raw) if (id_k_raw not in (None, "", 0, "0")) else None
            is_active = 1 if body.get("is_active", True) else 0

            if not username or len(password) < 4:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Username wajib diisi dan password minimal 4 karakter.")
                return
            if role not in VALID_ROLES:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Role harus 'admin_it' atau 'karyawan'.")
                return

            conn = self.app.conn()
            try:
                if id_karyawan is not None:
                    emp = conn.execute("SELECT id_karyawan FROM karyawan WHERE id_karyawan = ?", (id_karyawan,)).fetchone()
                    if emp is None:
                        self.send_error_json(HTTPStatus.BAD_REQUEST, "Data karyawan yang dipilih tidak ditemukan.")
                        return
                try:
                    with conn:
                        cur = conn.execute(
                            """
                            INSERT INTO users (username, password_hash, role, id_karyawan, is_active)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (username, hash_password(password), role, id_karyawan, is_active),
                        )
                        new_id = cur.lastrowid
                        log_activity(conn, user["id_user"], f"Membuat akun pengguna '{username}' (role: {role})")
                except sqlite3.IntegrityError as exc:
                    msg = str(exc).lower()
                    if "username" in msg:
                        self.send_error_json(HTTPStatus.CONFLICT, f"Username '{username}' sudah digunakan.")
                    else:
                        self.send_error_json(HTTPStatus.CONFLICT, "Karyawan tersebut sudah memiliki akun pengguna.")
                    return
                created = row_to_dict(
                    conn.execute(
                        "SELECT id_user, username, role, id_karyawan, is_active FROM users WHERE id_user = ?",
                        (new_id,),
                    ).fetchone()
                )
            finally:
                conn.close()
            self.send_json(HTTPStatus.CREATED, {"message": "Akun pengguna berhasil dibuat.", "user": created})
            return

        if path == "/api/admin/absensi":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            try:
                id_karyawan = int(body.get("id_karyawan", 0))
            except (TypeError, ValueError):
                id_karyawan = 0
            tanggal = str(body.get("tanggal", "")).strip()
            status = str(body.get("status_kehadiran", "")).strip()
            jam_masuk = str(body.get("jam_masuk") or "").strip() or None
            jam_pulang = str(body.get("jam_pulang") or "").strip() or None
            keterangan = str(body.get("keterangan") or "").strip() or None

            if not id_karyawan or not DATE_RE.match(tanggal) or status not in VALID_ATTENDANCE_STATUSES:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Data absensi tidak lengkap atau status tidak valid.")
                return

            conn = self.app.conn()
            try:
                emp = conn.execute("SELECT nama_karyawan FROM karyawan WHERE id_karyawan = ?", (id_karyawan,)).fetchone()
                if emp is None:
                    self.send_error_json(HTTPStatus.NOT_FOUND, "Karyawan tidak ditemukan.")
                    return
                with conn:
                    conn.execute(
                        """
                        INSERT INTO absensi (id_karyawan, tanggal, jam_masuk, jam_pulang, status_kehadiran, keterangan)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id_karyawan, tanggal) DO UPDATE SET
                            jam_masuk = excluded.jam_masuk,
                            jam_pulang = excluded.jam_pulang,
                            status_kehadiran = excluded.status_kehadiran,
                            keterangan = excluded.keterangan
                        """,
                        (id_karyawan, tanggal, jam_masuk, jam_pulang, status, keterangan),
                    )
                    log_activity(conn, user["id_user"], f"Memperbarui absensi {emp['nama_karyawan']} ({tanggal}) -> {status}")
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Data absensi berhasil disimpan."})
            return

        self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint POST tidak ditemukan.")

    # ---- API PUT ----

    def handle_api_put(self, path: str) -> None:
        if path == "/api/profil/password":
            user = self.require_auth()
            if not user:
                return
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            current_pw = str(body.get("current_password", ""))
            new_pw = str(body.get("new_password", ""))
            if not current_pw or len(new_pw) < 4:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Password lama wajib diisi dan password baru minimal 4 karakter.")
                return
            conn = self.app.conn()
            try:
                row = conn.execute("SELECT password_hash FROM users WHERE id_user = ?", (user["id_user"],)).fetchone()
                if row is None or not verify_password(current_pw, row["password_hash"]):
                    self.send_error_json(HTTPStatus.UNAUTHORIZED, "Password lama tidak sesuai.")
                    return
                with conn:
                    conn.execute(
                        "UPDATE users SET password_hash = ? WHERE id_user = ?",
                        (hash_password(new_pw), user["id_user"]),
                    )
                    log_activity(conn, user["id_user"], f"Mengubah password akun ({user['username']})")
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Password berhasil diperbarui."})
            return

        if path == "/api/admin/pengaturan":
            user = self.require_auth(role="admin_it")
            if not user:
                return
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            jam_masuk = str(body.get("jam_masuk_standar", "")).strip()
            jam_pulang = str(body.get("jam_pulang_standar", "")).strip()
            try:
                toleransi = int(body.get("toleransi_telat", 0))
            except (TypeError, ValueError):
                toleransi = -1

            if not TIME_RE.match(jam_masuk) or not TIME_RE.match(jam_pulang) or toleransi < 0 or toleransi > 240:
                self.send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "Format jam kerja harus HH:MM (24 jam) dan toleransi telat antara 0 hingga 240 menit.",
                )
                return

            jam_masuk_fmt = jam_masuk[:5]
            jam_pulang_fmt = jam_pulang[:5]
            if jam_pulang_fmt <= jam_masuk_fmt:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Jam pulang standar harus lebih akhir daripada jam masuk standar.")
                return

            conn = self.app.conn()
            try:
                with conn:
                    existing = conn.execute("SELECT id_pengaturan FROM pengaturan_absensi LIMIT 1").fetchone()
                    if existing:
                        conn.execute(
                            """
                            UPDATE pengaturan_absensi
                            SET jam_masuk_standar = ?, jam_pulang_standar = ?, toleransi_telat = ?
                            WHERE id_pengaturan = ?
                            """,
                            (jam_masuk_fmt, jam_pulang_fmt, toleransi, existing["id_pengaturan"]),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO pengaturan_absensi (jam_masuk_standar, jam_pulang_standar, toleransi_telat)
                            VALUES (?, ?, ?)
                            """,
                            (jam_masuk_fmt, jam_pulang_fmt, toleransi),
                        )
                    log_activity(
                        conn,
                        user["id_user"],
                        f"Memperbarui pengaturan absensi: Masuk {jam_masuk_fmt}, Pulang {jam_pulang_fmt}, Toleransi {toleransi} menit",
                    )
                settings = self.app.get_settings(conn)
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Pengaturan jam kerja berhasil disimpan.", "pengaturan": settings})
            return

        m_emp = re.fullmatch(r"/api/admin/karyawan/(\d+)", path)
        if m_emp:
            user = self.require_auth(role="admin_it")
            if not user:
                return
            emp_id = int(m_emp.group(1))
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            nik = str(body.get("nik", "")).strip()
            nama = str(body.get("nama_karyawan", "")).strip()
            email = str(body.get("email", "")).strip() or None
            jabatan = str(body.get("jabatan", "")).strip() or None
            departemen = str(body.get("departemen", "")).strip() or None
            status_kerja = str(body.get("status_kerja", "Aktif")).strip()
            if not nik or not nama or status_kerja not in VALID_WORK_STATUSES:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "NIK, Nama Karyawan, dan Status Kerja valid wajib diisi.")
                return

            conn = self.app.conn()
            try:
                existing = conn.execute("SELECT id_karyawan FROM karyawan WHERE id_karyawan = ?", (emp_id,)).fetchone()
                if existing is None:
                    self.send_error_json(HTTPStatus.NOT_FOUND, "Data karyawan tidak ditemukan.")
                    return
                try:
                    with conn:
                        conn.execute(
                            """
                            UPDATE karyawan
                            SET nik = ?, nama_karyawan = ?, email = ?, jabatan = ?, departemen = ?, status_kerja = ?
                            WHERE id_karyawan = ?
                            """,
                            (nik, nama, email, jabatan, departemen, status_kerja, emp_id),
                        )
                        log_activity(conn, user["id_user"], f"Mengubah data karyawan {nik} - {nama} ({status_kerja})")
                except sqlite3.IntegrityError:
                    self.send_error_json(HTTPStatus.CONFLICT, f"NIK '{nik}' sudah digunakan oleh karyawan lain.")
                    return
                row = row_to_dict(conn.execute("SELECT * FROM karyawan WHERE id_karyawan = ?", (emp_id,)).fetchone())
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Data karyawan berhasil diperbarui.", "karyawan": row})
            return

        m_usr = re.fullmatch(r"/api/admin/users/(\d+)", path)
        if m_usr:
            user = self.require_auth(role="admin_it")
            if not user:
                return
            target_id = int(m_usr.group(1))
            body = self.read_json_body()
            if body is None:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Format JSON tidak valid.")
                return
            username = str(body.get("username", "")).strip()
            password = str(body.get("password", "") or "")
            role = str(body.get("role", "")).strip()
            id_k_raw = body.get("id_karyawan")
            id_karyawan = int(id_k_raw) if (id_k_raw not in (None, "", 0, "0")) else None
            is_active = 1 if body.get("is_active", True) else 0

            if not username or role not in VALID_ROLES:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Username dan role valid wajib diisi.")
                return
            if password and len(password) < 4:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Password baru minimal 4 karakter.")
                return
            if target_id == user["id_user"] and (not is_active or role != "admin_it"):
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Tidak dapat menonaktifkan atau menurunkan role akun yang sedang login.")
                return

            conn = self.app.conn()
            try:
                existing = conn.execute("SELECT id_user FROM users WHERE id_user = ?", (target_id,)).fetchone()
                if existing is None:
                    self.send_error_json(HTTPStatus.NOT_FOUND, "Pengguna tidak ditemukan.")
                    return
                try:
                    with conn:
                        if password:
                            conn.execute(
                                """
                                UPDATE users
                                SET username = ?, password_hash = ?, role = ?, id_karyawan = ?, is_active = ?
                                WHERE id_user = ?
                                """,
                                (username, hash_password(password), role, id_karyawan, is_active, target_id),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE users
                                SET username = ?, role = ?, id_karyawan = ?, is_active = ?
                                WHERE id_user = ?
                                """,
                                (username, role, id_karyawan, is_active, target_id),
                            )
                        log_activity(conn, user["id_user"], f"Memperbarui akun pengguna '{username}' (role: {role}, aktif: {bool(is_active)})")
                except sqlite3.IntegrityError as exc:
                    msg = str(exc).lower()
                    if "username" in msg:
                        self.send_error_json(HTTPStatus.CONFLICT, f"Username '{username}' sudah digunakan.")
                    else:
                        self.send_error_json(HTTPStatus.CONFLICT, "Karyawan yang dipilih sudah terhubung ke akun lain.")
                    return
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Data akun pengguna berhasil diperbarui."})
            return

        self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint PUT tidak ditemukan.")

    # ---- API DELETE ----

    def handle_api_delete(self, path: str) -> None:
        m_emp = re.fullmatch(r"/api/admin/karyawan/(\d+)", path)
        if m_emp:
            user = self.require_auth(role="admin_it")
            if not user:
                return
            emp_id = int(m_emp.group(1))
            if user.get("id_karyawan") == emp_id:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Tidak dapat menghapus data karyawan yang sedang digunakan oleh akun Anda.")
                return
            conn = self.app.conn()
            try:
                emp = conn.execute("SELECT nik, nama_karyawan FROM karyawan WHERE id_karyawan = ?", (emp_id,)).fetchone()
                if emp is None:
                    self.send_error_json(HTTPStatus.NOT_FOUND, "Data karyawan tidak ditemukan.")
                    return
                with conn:
                    conn.execute("DELETE FROM karyawan WHERE id_karyawan = ?", (emp_id,))
                    log_activity(conn, user["id_user"], f"Menghapus data karyawan {emp['nik']} - {emp['nama_karyawan']}")
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Data karyawan berhasil dihapus."})
            return

        m_usr = re.fullmatch(r"/api/admin/users/(\d+)", path)
        if m_usr:
            user = self.require_auth(role="admin_it")
            if not user:
                return
            target_id = int(m_usr.group(1))
            if target_id == user["id_user"]:
                self.send_error_json(HTTPStatus.BAD_REQUEST, "Tidak dapat menghapus akun yang sedang aktif digunakan.")
                return
            conn = self.app.conn()
            try:
                target = conn.execute("SELECT username FROM users WHERE id_user = ?", (target_id,)).fetchone()
                if target is None:
                    self.send_error_json(HTTPStatus.NOT_FOUND, "Akun pengguna tidak ditemukan.")
                    return
                with conn:
                    conn.execute("DELETE FROM users WHERE id_user = ?", (target_id,))
                    log_activity(conn, user["id_user"], f"Menghapus akun pengguna '{target['username']}'")
            finally:
                conn.close()
            self.send_json(HTTPStatus.OK, {"message": "Akun pengguna berhasil dihapus."})
            return

        self.send_error_json(HTTPStatus.NOT_FOUND, "Endpoint DELETE tidak ditemukan.")


def create_server(host: str = "127.0.0.1", port: int = 8080, db_path: Path | str = DEFAULT_DB_PATH) -> ThreadingHTTPServer:
    """Create and configure the SI-AK HTTP server."""
    app = SIAKApplication(db_path=db_path)
    server = ThreadingHTTPServer((host, port), SIAKRequestHandler)
    server.app = app  # type: ignore[attr-defined]
    return server


def main() -> None:
    host = os.environ.get("SIAK_HOST", "127.0.0.1")
    port = int(os.environ.get("SIAK_PORT", "8080"))
    server = create_server(host=host, port=port)
    print(f"SI-AK Server running at http://{host}:{port} (Timezone: Asia/Jakarta)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down SI-AK server...")
        server.server_close()


if __name__ == "__main__":
    main()
