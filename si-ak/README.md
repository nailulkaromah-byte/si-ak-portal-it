# Sistem Informasi Absensi Karyawan (SI-AK)

Aplikasi web **Sistem Informasi Absensi Karyawan (SI-AK)** untuk Departemen Information Technology (IT) yang dibangun menggunakan Python (standard library), SQLite, dan antarmuka web responsif desktop & mobile.

## Fitur Utama

- **Autentikasi & Hak Akses Berbasis Peran (`admin_it` & `karyawan`)** dengan password hashing `PBKDF2-HMAC-SHA256` dan sesi cookie bertanda tangan HMAC-SHA256.
- **Dashboard & Absensi Karyawan:** Jam server live `Asia/Jakarta` (WIB), tombol **Absen Masuk** (verifikasi otomatis `On Time` vs `Late` sesuai pengaturan jam kerja & toleransi) dan **Absen Pulang**, serta validasi pencegahan absensi ganda.
- **Riwayat Kehadiran:** Filter berdasarkan bulan, tanggal spesifik, dan status (`Hadir`, `Terlambat`, `Izin`, `Sakit`, `Alpa`).
- **Manajemen Data oleh Admin IT:** CRUD Data Karyawan, Manajemen Akun Pengguna, Pengaturan Jam Kerja & Toleransi, Pemantauan Kehadiran Harian, dan Log Aktivitas.
- **Laporan & Ekspor PDF:** Rekapitulasi kehadiran per karyawan dan periode, dilengkapi ekspor langsung ke file `.pdf`.

## Akun Demo (Seed Data Otomatis)

Saat aplikasi dijalankan pertama kali, database `si_ak.db` dibuat dan diisi data awal secara otomatis:

- **Admin IT:** `admin` / `admin123`
- **Karyawan:** `karyawan` / `karyawan123`

## Cara Menjalankan

```bash
python app.py
```

Buka browser dan akses `http://127.0.0.1:8080`.

## Menjalankan Pengujian

```bash
python -m unittest test_siak.py -v
```
