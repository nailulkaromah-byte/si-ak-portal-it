"""Pure-Python A4 PDF report generator for SI-AK attendance recapitulation."""

from __future__ import annotations

from typing import Any


def _pdf_escape(text: str) -> str:
    """Escape special characters and coerce to WinAnsi/Latin-1 safe text for PDF Type1 Helvetica."""
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


class _PdfCanvas:
    """Minimal A4 (595x842 pt) vector + text PDF builder supporting multiple pages."""

    PAGE_W = 595
    PAGE_H = 842

    def __init__(self) -> None:
        self.pages: list[list[str]] = [[]]
        self.y = self.PAGE_H - 48

    @property
    def current(self) -> list[str]:
        return self.pages[-1]

    def new_page(self) -> None:
        self.pages.append([])
        self.y = self.PAGE_H - 48

    def rect(self, x: float, y: float, w: float, h: float, fill_rgb: tuple[float, float, float] | None = None,
             stroke_rgb: tuple[float, float, float] | None = None, line_w: float = 0.6) -> None:
        ops = ["q"]
        if fill_rgb:
            ops.append(f"{fill_rgb[0]:.3f} {fill_rgb[1]:.3f} {fill_rgb[2]:.3f} rg")
        if stroke_rgb:
            ops.append(f"{stroke_rgb[0]:.3f} {stroke_rgb[1]:.3f} {stroke_rgb[2]:.3f} RG")
            ops.append(f"{line_w:.2f} w")
        op = "B" if (fill_rgb and stroke_rgb) else ("f" if fill_rgb else "S")
        ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")
        ops.append("Q")
        self.current.append(" ".join(ops))

    def line(self, x1: float, y1: float, x2: float, y2: float,
             rgb: tuple[float, float, float] = (0.85, 0.88, 0.92), width: float = 0.6) -> None:
        self.current.append(
            f"q {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} RG {width:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q"
        )

    def text(self, x: float, y: float, s: str, size: float = 10, bold: bool = False,
             rgb: tuple[float, float, float] = (0.08, 0.12, 0.2)) -> None:
        font = "/F2" if bold else "/F1"
        esc = _pdf_escape(s)
        self.current.append(
            f"BT {font} {size:.1f} Tf {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg 1 0 0 1 {x:.2f} {y:.2f} Tm ({esc}) Tj ET"
        )

    def build(self) -> bytes:
        # Objects:
        # 1: Catalog
        # 2: Pages
        # 3: Font F1 (Helvetica)
        # 4: Font F2 (Helvetica-Bold)
        # 5+: Page & Content stream pairs
        objects: list[bytes] = []

        # Placeholder for 1 and 2
        objects.append(b"")
        objects.append(b"")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

        page_obj_nums: list[int] = []
        for idx, ops in enumerate(self.pages):
            # Page footer
            footer_text = f"Sistem Informasi Absensi Karyawan (SI-AK) - Departemen IT | Halaman {idx + 1} dari {len(self.pages)}"
            ops_with_footer = list(ops)
            ops_with_footer.append(
                f"BT /F1 8.0 Tf 0.450 0.500 0.580 rg 1 0 0 1 40.00 24.00 Tm ({_pdf_escape(footer_text)}) Tj ET"
            )
            stream_bytes = "\n".join(ops_with_footer).encode("latin-1", errors="replace")
            content_num = len(objects) + 1
            page_num = len(objects) + 2
            content_obj = (
                f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                + stream_bytes
                + b"\nendstream"
            )
            page_obj = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.PAGE_W} {self.PAGE_H}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_num} 0 R >>"
            ).encode("ascii")
            objects.append(content_obj)
            objects.append(page_obj)
            page_obj_nums.append(page_num)

        kids = " ".join(f"{n} 0 R" for n in page_obj_nums)
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>".encode("ascii")

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for obj_id, obj_bytes in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
            out.extend(obj_bytes)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        return bytes(out)


def generate_attendance_report_pdf(
    summary_rows: list[dict[str, Any]],
    detail_rows: list[dict[str, Any]],
    period_label: str,
    generated_at: str,
    employee_filter_label: str,
) -> bytes:
    """Generate a clean multi-section A4 PDF report for attendance recapitulation."""
    c = _PdfCanvas()
    navy = (0.059, 0.173, 0.349)  # #0F2C59
    blue = (0.145, 0.388, 0.922)  # #2563EB
    slate_bg = (0.973, 0.980, 0.988)  # #F8FAFC
    white = (1.0, 1.0, 1.0)
    border = (0.85, 0.88, 0.92)
    muted = (0.39, 0.45, 0.55)

    def draw_header() -> None:
        c.rect(40, c.PAGE_H - 96, c.PAGE_W - 80, 62, fill_rgb=navy)
        c.text(54, c.PAGE_H - 58, "SISTEM INFORMASI ABSENSI KARYAWAN (SI-AK)", size=13, bold=True, rgb=white)
        c.text(54, c.PAGE_H - 76, "Laporan Rekapitulasi Kehadiran Karyawan - Departemen IT", size=9.5, rgb=(0.82, 0.88, 0.98))
        c.y = c.PAGE_H - 116
        c.text(40, c.y, f"Periode: {period_label}", size=9.5, bold=True)
        c.text(280, c.y, f"Filter Karyawan: {employee_filter_label}", size=9.5, bold=True)
        c.y -= 15
        c.text(40, c.y, f"Dicetak pada: {generated_at} WIB", size=8.5, rgb=muted)
        c.y -= 16

    draw_header()

    # Totals summary bar
    tot_hadir = sum(r["hadir"] for r in summary_rows)
    tot_terlambat = sum(r["terlambat"] for r in summary_rows)
    tot_izin = sum(r["izin"] for r in summary_rows)
    tot_sakit = sum(r["sakit"] for r in summary_rows)
    tot_alpa = sum(r["alpa"] for r in summary_rows)

    box_w = (c.PAGE_W - 80 - 24) / 5
    metrics = [
        ("Hadir", str(tot_hadir), (0.086, 0.639, 0.290)),
        ("Terlambat", str(tot_terlambat), (0.800, 0.540, 0.016)),
        ("Izin", str(tot_izin), blue),
        ("Sakit", str(tot_sakit), (0.45, 0.35, 0.78)),
        ("Alpa", str(tot_alpa), (0.863, 0.149, 0.149)),
    ]
    for i, (label, val, col) in enumerate(metrics):
        bx = 40 + i * (box_w + 6)
        c.rect(bx, c.y - 38, box_w, 38, fill_rgb=slate_bg, stroke_rgb=border)
        c.text(bx + 8, c.y - 14, label, size=8, bold=True, rgb=muted)
        c.text(bx + 8, c.y - 30, val, size=13, bold=True, rgb=col)
    c.y -= 56

    # Section 1: Recapitulation per employee
    c.text(40, c.y, "1. Rekapitulasi Per Karyawan", size=10.5, bold=True, rgb=navy)
    c.y -= 14

    sum_cols = [
        ("NIK", 40, 52),
        ("Nama Karyawan", 92, 130),
        ("Dept", 222, 68),
        ("Hadir", 290, 42),
        ("Telat", 332, 42),
        ("Izin", 374, 38),
        ("Sakit", 412, 40),
        ("Alpa", 452, 40),
        ("Total Hadir", 492, 63),
    ]

    def draw_summary_table_header() -> None:
        c.rect(40, c.y - 20, c.PAGE_W - 80, 20, fill_rgb=navy)
        for title, x, _ in sum_cols:
            c.text(x + 4, c.y - 14, title, size=8.5, bold=True, rgb=white)
        c.y -= 20

    draw_summary_table_header()
    if not summary_rows:
        c.rect(40, c.y - 22, c.PAGE_W - 80, 22, fill_rgb=white, stroke_rgb=border)
        c.text(48, c.y - 15, "Tidak ada data rekapitulasi pada periode ini.", size=8.5, rgb=muted)
        c.y -= 22
    else:
        for idx, row in enumerate(summary_rows):
            if c.y < 85:
                c.new_page()
                draw_header()
                c.text(40, c.y, "1. Rekapitulasi Per Karyawan (Lanjutan)", size=10.5, bold=True, rgb=navy)
                c.y -= 14
                draw_summary_table_header()
            bg = white if idx % 2 == 0 else slate_bg
            c.rect(40, c.y - 18, c.PAGE_W - 80, 18, fill_rgb=bg, stroke_rgb=border, line_w=0.4)
            vals = [
                str(row["nik"]),
                _truncate(str(row["nama_karyawan"]), 23),
                _truncate(str(row.get("departemen") or "-"), 11),
                str(row["hadir"]),
                str(row["terlambat"]),
                str(row["izin"]),
                str(row["sakit"]),
                str(row["alpa"]),
                str(row["total_kehadiran"]),
            ]
            for val, (_, x, _) in zip(vals, sum_cols):
                c.text(x + 4, c.y - 13, val, size=8.5)
            c.y -= 18

    c.y -= 22
    if c.y < 110:
        c.new_page()
        draw_header()

    # Section 2: Detailed attendance log
    c.text(40, c.y, "2. Rincian Catatan Absensi", size=10.5, bold=True, rgb=navy)
    c.y -= 14

    det_cols = [
        ("Tanggal", 40, 68),
        ("Nama Karyawan", 108, 132),
        ("Masuk", 240, 56),
        ("Pulang", 296, 56),
        ("Status", 352, 68),
        ("Keterangan", 420, 135),
    ]

    def draw_detail_table_header() -> None:
        c.rect(40, c.y - 20, c.PAGE_W - 80, 20, fill_rgb=blue)
        for title, x, _ in det_cols:
            c.text(x + 4, c.y - 14, title, size=8.5, bold=True, rgb=white)
        c.y -= 20

    draw_detail_table_header()
    if not detail_rows:
        c.rect(40, c.y - 22, c.PAGE_W - 80, 22, fill_rgb=white, stroke_rgb=border)
        c.text(48, c.y - 15, "Tidak ada catatan absensi pada filter yang dipilih.", size=8.5, rgb=muted)
        c.y -= 22
    else:
        for idx, row in enumerate(detail_rows):
            if c.y < 60:
                c.new_page()
                draw_header()
                c.text(40, c.y, "2. Rincian Catatan Absensi (Lanjutan)", size=10.5, bold=True, rgb=navy)
                c.y -= 14
                draw_detail_table_header()
            bg = white if idx % 2 == 0 else slate_bg
            c.rect(40, c.y - 17, c.PAGE_W - 80, 17, fill_rgb=bg, stroke_rgb=border, line_w=0.4)
            vals = [
                str(row["tanggal"]),
                _truncate(str(row["nama_karyawan"]), 23),
                str(row.get("jam_masuk") or "-"),
                str(row.get("jam_pulang") or "-"),
                str(row["status_kehadiran"]),
                _truncate(str(row.get("keterangan") or "-"), 26),
            ]
            for val, (_, x, _) in zip(vals, det_cols):
                c.text(x + 4, c.y - 12, val, size=8)
            c.y -= 17

    return c.build()
