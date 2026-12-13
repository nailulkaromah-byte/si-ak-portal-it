"""Database layer, password hashing, timezone utilities, and seed data for SI-AK."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore
    ZoneInfoNotFoundError = Exception  # type: ignore

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "si_ak.db"


def get_jakarta_tz():
    """Return Asia/Jakarta tzinfo, falling back to fixed UTC+7 (WIB) if tzdata is absent."""
    if ZoneInfo is not None:
        try:
            return ZoneInfo("Asia/Jakarta")
        except ZoneInfoNotFoundError:
            pass
    return timezone(timedelta(hours=7), name="Asia/Jakarta")


JAKARTA_TZ = get_jakarta_tz()


def now_jakarta() -> datetime:
    """Return current timezone-aware datetime in Asia/Jakarta."""
    return datetime.now(JAKARTA_TZ)


def hash_password(password: str, iterations: int = 200_000) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash."""
    try:
        scheme, iter_str, salt, hex_digest = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Create a SQLite connection with foreign keys enabled and dict-like rows."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH, seed: bool = True) -> None:
    """Initialize relational tables per ERD and optionally seed demo data."""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS karyawan (
                    id_karyawan INTEGER PRIMARY KEY AUTOINCREMENT,
                    nik VARCHAR(20) UNIQUE NOT NULL,
                    nama_karyawan VARCHAR(100) NOT NULL,
                    email VARCHAR(100),
                    jabatan VARCHAR(50),
                    departemen VARCHAR(50),
                    status_kerja TEXT NOT NULL DEFAULT 'Aktif'
                        CHECK (status_kerja IN ('Aktif', 'Nonaktif'))
                );

                CREATE TABLE IF NOT EXISTS users (
                    id_user INTEGER PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR(50) UNIQUE NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('admin_it', 'karyawan')),
                    id_karyawan INTEGER UNIQUE,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (id_karyawan) REFERENCES karyawan(id_karyawan) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS absensi (
                    id_absensi INTEGER PRIMARY KEY AUTOINCREMENT,
                    id_karyawan INTEGER NOT NULL,
                    tanggal DATE NOT NULL,
                    jam_masuk TIME,
                    jam_pulang TIME,
                    status_kehadiran TEXT NOT NULL
                        CHECK (status_kehadiran IN ('Hadir', 'Terlambat', 'Izin', 'Sakit', 'Alpa')),
                    keterangan TEXT,
                    FOREIGN KEY (id_karyawan) REFERENCES karyawan(id_karyawan) ON DELETE CASCADE,
                    UNIQUE (id_karyawan, tanggal)
                );

                CREATE TABLE IF NOT EXISTS pengaturan_absensi (
                    id_pengaturan INTEGER PRIMARY KEY AUTOINCREMENT,
                    jam_masuk_standar TIME NOT NULL,
                    jam_pulang_standar TIME NOT NULL,
                    toleransi_telat INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS log_aktivitas (
                    id_log INTEGER PRIMARY KEY AUTOINCREMENT,
                    id_user INTEGER,
                    aktivitas VARCHAR(255) NOT NULL,
                    waktu_aktivitas DATETIME NOT NULL,
                    FOREIGN KEY (id_user) REFERENCES users(id_user) ON DELETE SET NULL
                );
                """
            )
        if seed:
            seed_data(conn)
    finally:
        conn.close()


def seed_data(conn: sqlite3.Connection) -> None:
    """Populate initial realistic seed data when database is empty."""
    existing_settings = conn.execute("SELECT COUNT(*) FROM pengaturan_absensi").fetchone()[0]
    if existing_settings == 0:
        with conn:
            conn.execute(
                """
                INSERT INTO pengaturan_absensi (jam_masuk_standar, jam_pulang_standar, toleransi_telat)
                VALUES ('08:00', '17:00', 15)
                """
            )

    existing_emp = conn.execute("SELECT COUNT(*) FROM karyawan").fetchone()[0]
    if existing_emp > 0:
        return

    today = now_jakarta().date()
    d_1 = (today - timedelta(days=1)).isoformat()
    d_2 = (today - timedelta(days=2)).isoformat()
    d_3 = (today - timedelta(days=3)).isoformat()
    d_4 = (today - timedelta(days=4)).isoformat()
    d_today = today.isoformat()

    employees = [
        ("1001", "Andi Saputra", "andi.saputra@perusahaan.co.id", "Staff Produksi", "Produksi", "Aktif"),
        ("1002", "Budi Santoso", "budi.santoso@perusahaan.co.id", "Staff Gudang", "Gudang", "Aktif"),
        ("1003", "Citra Amelia", "citra.amelia@perusahaan.co.id", "Staff HRD", "HRD", "Aktif"),
        ("1004", "Dimas Pratama", "dimas.pratama@perusahaan.co.id", "Staff IT", "IT", "Aktif"),
        ("1005", "Eka Putri", "eka.putri@perusahaan.co.id", "Staff Keuangan", "Finance", "Aktif"),
    ]

    with conn:
        conn.executemany(
            """
            INSERT INTO karyawan (nik, nama_karyawan, email, jabatan, departemen, status_kerja)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            employees,
        )

        nik_to_id: dict[str, int] = {
            row["nik"]: row["id_karyawan"]
            for row in conn.execute("SELECT id_karyawan, nik FROM karyawan").fetchall()
        }

        users = [
            ("admin", hash_password("admin123"), "admin_it", nik_to_id["1004"], 1),
            ("karyawan", hash_password("karyawan123"), "karyawan", nik_to_id["1001"], 1),
            ("budi", hash_password("budi123"), "karyawan", nik_to_id["1002"], 1),
            ("citra", hash_password("citra123"), "karyawan", nik_to_id["1003"], 1),
            ("eka", hash_password("eka123"), "karyawan", nik_to_id["1005"], 1),
        ]
        conn.executemany(
            """
            INSERT INTO users (username, password_hash, role, id_karyawan, is_active)
            VALUES (?, ?, ?, ?, ?)
            """,
            users,
        )

        # Seed diverse attendance records covering all PRD conditions:
        # - On Time (Hadir)
        # - Late (Terlambat)
        # - Clocked in today, not yet clocked out (Budi & Dimas)
        # - Izin and Sakit
        # Note: Andi Saputra ('karyawan') intentionally has NO record for today
        # so demo testers can immediately test Absen Masuk & Absen Pulang.
        attendance_rows = [
            # Today's records for other employees
            (nik_to_id["1002"], d_today, "07:54:12", None, "Hadir", "On Time - Belum absen pulang"),
            (nik_to_id["1003"], d_today, "08:27:45", None, "Terlambat", "Late (+12 menit melewati toleransi)"),
            (nik_to_id["1004"], d_today, "07:48:05", None, "Hadir", "On Time - Monitoring sistem"),
            (nik_to_id["1005"], d_today, None, None, "Izin", "Izin keperluan keluarga"),
            # Yesterday
            (nik_to_id["1001"], d_1, "07:55:10", "17:04:22", "Hadir", "On Time"),
            (nik_to_id["1002"], d_1, "08:22:30", "17:10:00", "Terlambat", "Late - Kemacetan pagi"),
            (nik_to_id["1003"], d_1, "07:59:41", "17:01:15", "Hadir", "On Time"),
            (nik_to_id["1004"], d_1, "07:50:00", "17:30:11", "Hadir", "On Time"),
            (nik_to_id["1005"], d_1, "08:05:18", "17:02:40", "Hadir", "On Time (dalam toleransi 15 menit)"),
            # 2 days ago
            (nik_to_id["1001"], d_2, "08:31:05", "17:15:00", "Terlambat", "Late (+16 menit melewati toleransi)"),
            (nik_to_id["1002"], d_2, "07:52:19", "17:00:55", "Hadir", "On Time"),
            (nik_to_id["1003"], d_2, None, None, "Sakit", "Sakit demam - surat dokter terlampir"),
            (nik_to_id["1004"], d_2, "07:49:10", "17:05:12", "Hadir", "On Time"),
            (nik_to_id["1005"], d_2, "07:58:00", "17:01:30", "Hadir", "On Time"),
            # 3 days ago
            (nik_to_id["1001"], d_3, None, None, "Izin", "Izin mengurus dokumen administrasi"),
            (nik_to_id["1002"], d_3, "07:57:40", "17:03:18", "Hadir", "On Time"),
            (nik_to_id["1003"], d_3, "08:03:11", "17:00:40", "Hadir", "On Time"),
            (nik_to_id["1004"], d_3, "07:45:00", "17:12:00", "Hadir", "On Time"),
            (nik_to_id["1005"], d_3, None, None, "Alpa", "Tanpa keterangan"),
            # 4 days ago
            (nik_to_id["1001"], d_4, "07:51:22", "17:02:10", "Hadir", "On Time"),
            (nik_to_id["1002"], d_4, "07:59:00", "17:01:00", "Hadir", "On Time"),
            (nik_to_id["1003"], d_4, "07:56:15", "17:04:00", "Hadir", "On Time"),
            (nik_to_id["1004"], d_4, "07:47:30", "17:20:00", "Hadir", "On Time"),
            (nik_to_id["1005"], d_4, "08:19:00", "17:05:00", "Terlambat", "Late"),
        ]
        conn.executemany(
            """
            INSERT INTO absensi (id_karyawan, tanggal, jam_masuk, jam_pulang, status_kehadiran, keterangan)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            attendance_rows,
        )

        admin_id = conn.execute("SELECT id_user FROM users WHERE username = 'admin'").fetchone()["id_user"]
        emp_id = conn.execute("SELECT id_user FROM users WHERE username = 'karyawan'").fetchone()["id_user"]
        ts_now = now_jakarta().strftime("%Y-%m-%d %H:%M:%S")
        ts_prev = (now_jakarta() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        logs = [
            (admin_id, "Inisialisasi sistem & konfigurasi jam kerja standar (08:00 - 17:00, toleransi 15 menit)", ts_prev),
            (emp_id, "Sinkronisasi data absensi historis karyawan", ts_now),
        ]
        conn.executemany(
            "INSERT INTO log_aktivitas (id_user, aktivitas, waktu_aktivitas) VALUES (?, ?, ?)",
            logs,
        )


def log_activity(conn: sqlite3.Connection, id_user: int | None, aktivitas: str) -> None:
    """Insert an activity log entry with Asia/Jakarta timestamp."""
    ts = now_jakarta().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO log_aktivitas (id_user, aktivitas, waktu_aktivitas) VALUES (?, ?, ?)",
        (id_user, aktivitas[:255], ts),
    )


def evaluate_clock_in_status(clock_in_dt: datetime, jam_masuk_standar: str, toleransi_telat: int) -> tuple[str, str]:
    """
    Determine attendance status ('Hadir' or 'Terlambat') and label ('On Time' or 'Late')
    by comparing clock_in_dt against jam_masuk_standar + toleransi_telat minutes.
    """
    parts = jam_masuk_standar.strip().split(":")
    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) > 2 else 0

    standard_dt = clock_in_dt.replace(hour=hour, minute=minute, second=second, microsecond=0)
    deadline_dt = standard_dt + timedelta(minutes=int(toleransi_telat))

    if clock_in_dt <= deadline_dt:
        if clock_in_dt <= standard_dt:
            return "Hadir", "On Time"
        diff_min = int((clock_in_dt - standard_dt).total_seconds() // 60)
        return "Hadir", f"On Time (dalam toleransi +{diff_min} menit)"
    late_min = max(1, int((clock_in_dt - deadline_dt).total_seconds() // 60))
    return "Terlambat", f"Late (+{late_min} menit melewati batas toleransi)"
