/* SI-AK Frontend Application */

const state = {
  user: null,
  pengaturan: { jam_masuk_standar: "08:00", jam_pulang_standar: "17:00", toleransi_telat: 15 },
  activeView: "dashboard",
  serverOffsetMs: 0,
  clockTimer: null,
  empReportCache: [],
};

const NAV_CONFIG = {
  karyawan: [
    { id: "dashboard", label: "Dashboard", subtitle: "Ringkasan kehadiran & aktivitas harian Anda" },
    { id: "absensi", label: "Absensi", subtitle: "Catat kehadiran masuk dan pulang hari ini" },
    { id: "riwayat", label: "Riwayat Absensi", subtitle: "Pantau riwayat serta status kehadiran Anda" },
    { id: "profil", label: "Profil", subtitle: "Informasi karyawan dan keamanan akun" },
  ],
  admin_it: [
    { id: "dashboard", label: "Dashboard", subtitle: "Pemantauan kehadiran perusahaan & aktivitas sistem" },
    { id: "karyawan", label: "Data Karyawan", subtitle: "Kelola master data karyawan perusahaan" },
    { id: "pengguna", label: "Data Pengguna", subtitle: "Kelola akun login, password, dan hak akses" },
    { id: "pengaturan", label: "Pengaturan Absensi", subtitle: "Atur jam kerja standar dan toleransi keterlambatan" },
    { id: "laporan", label: "Laporan Absensi", subtitle: "Rekapitulasi kehadiran dan ekspor laporan PDF" },
    { id: "logs", label: "Log Aktivitas", subtitle: "Jejak audit aktivitas pengguna dalam sistem" },
  ],
};

// ---- Helpers ----

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(message, type = "success") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

async function api(url, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(url, opts);
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `Request gagal (${res.status})`);
    }
    return data;
  }
  if (!res.ok) {
    throw new Error(`Request gagal (${res.status})`);
  }
  return res;
}

function syncServerClock(isoString) {
  if (!isoString) return;
  const parsed = Date.parse(isoString);
  if (!Number.isNaN(parsed)) {
    state.serverOffsetMs = parsed - Date.now();
  }
}

function getJakartaNowParts() {
  const now = new Date(Date.now() + state.serverOffsetMs);
  const timeFmt = new Intl.DateTimeFormat("id-ID", {
    timeZone: "Asia/Jakarta",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const dateFmt = new Intl.DateTimeFormat("id-ID", {
    timeZone: "Asia/Jakarta",
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  const isoDateFmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jakarta",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
  const timeStr = timeFmt.format(now).replace(/\./g, ":");
  const dateLong = dateFmt.format(now);
  const isoDate = isoDateFmt.format(now);
  return { timeStr, dateLong, isoDate, monthStr: isoDate.slice(0, 7) };
}

function startLiveClock() {
  if (state.clockTimer) clearInterval(state.clockTimer);
  const tick = () => {
    const { timeStr, dateLong } = getJakartaNowParts();
    const topEl = document.getElementById("live-clock");
    if (topEl) topEl.textContent = `${timeStr} WIB`;
    const heroClock = document.getElementById("hero-live-clock");
    if (heroClock) heroClock.textContent = `${timeStr} WIB`;
    const heroDate = document.getElementById("hero-live-date");
    if (heroDate) heroDate.textContent = dateLong;
  };
  tick();
  state.clockTimer = setInterval(tick, 1000);
}

function statusBadge(status) {
  switch (status) {
    case "Hadir":
      return '<span class="badge badge-success">Hadir</span>';
    case "Terlambat":
      return '<span class="badge badge-warning">Terlambat</span>';
    case "Izin":
      return '<span class="badge badge-info">Izin</span>';
    case "Sakit":
      return '<span class="badge badge-purple">Sakit</span>';
    case "Alpa":
      return '<span class="badge badge-danger">Alpa</span>';
    default:
      return '<span class="badge badge-neutral">Belum Absen</span>';
  }
}

function openModal(title, htmlContent) {
  document.getElementById("modal-title").textContent = title;
  document.getElementById("modal-body").innerHTML = htmlContent;
  document.getElementById("modal-overlay").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal-overlay").classList.add("hidden");
  document.getElementById("modal-body").innerHTML = "";
}

function toggleMobileSidebar(open) {
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (open) {
    sidebar.classList.add("open");
    backdrop.classList.remove("hidden");
  } else {
    sidebar.classList.remove("open");
    backdrop.classList.add("hidden");
  }
}

// ---- Auth & Shell ----

function showLogin() {
  state.user = null;
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("login-view").classList.remove("hidden");
}

function showShell() {
  document.getElementById("login-view").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");
  const u = state.user;
  const displayName = u.nama_karyawan || u.username;
  document.getElementById("sidebar-user-name").textContent = displayName;
  document.getElementById("sidebar-user-role").textContent = u.role === "admin_it" ? "Admin IT" : `${u.jabatan || "Karyawan"}`;
  document.getElementById("user-avatar").textContent = displayName.charAt(0).toUpperCase();
  startLiveClock();
  renderSidebar();
  navigate("dashboard");
}

function renderSidebar() {
  const nav = document.getElementById("sidebar-nav");
  const items = NAV_CONFIG[state.user.role] || [];
  nav.innerHTML = items
    .map(
      (item) => `
      <button type="button" class="nav-item ${state.activeView === item.id ? "active" : ""}" data-view="${item.id}">
        <span>${escapeHtml(item.label)}</span>
      </button>
    `
    )
    .join("");
  nav.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      toggleMobileSidebar(false);
      navigate(btn.dataset.view);
    });
  });
}

async function navigate(viewId) {
  state.activeView = viewId;
  const items = NAV_CONFIG[state.user.role] || [];
  const meta = items.find((i) => i.id === viewId) || items[0];
  if (meta) {
    state.activeView = meta.id;
    document.getElementById("page-title").textContent = meta.label;
    document.getElementById("page-subtitle").textContent = meta.subtitle;
  }
  renderSidebar();

  const main = document.getElementById("main-content");
  main.innerHTML = '<div class="card">Memuat data...</div>';

  try {
    if (state.user.role === "karyawan") {
      if (state.activeView === "dashboard") await renderKaryawanDashboard();
      else if (state.activeView === "absensi") await renderKaryawanAbsensi();
      else if (state.activeView === "riwayat") await renderKaryawanRiwayat();
      else if (state.activeView === "profil") await renderKaryawanProfil();
    } else {
      if (state.activeView === "dashboard") await renderAdminDashboard();
      else if (state.activeView === "karyawan") await renderAdminKaryawan();
      else if (state.activeView === "pengguna") await renderAdminUsers();
      else if (state.activeView === "pengaturan") await renderAdminPengaturan();
      else if (state.activeView === "laporan") await renderAdminLaporan();
      else if (state.activeView === "logs") await renderAdminLogs();
    }
  } catch (err) {
    main.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
  }
}

// ---- KARYAWAN VIEWS ----

function buildAttendanceHero(data) {
  const { timeStr, dateLong } = getJakartaNowParts();
  const rec = data.today_absensi;
  const cfg = data.pengaturan;
  const canClockIn = !rec;
  const canClockOut = Boolean(rec && rec.jam_masuk && !rec.jam_pulang);

  return `
    <div class="hero-attendance">
      <div class="hero-meta">
        <div id="hero-live-date" class="hero-date">${escapeHtml(dateLong)}</div>
        <div id="hero-live-clock" class="hero-clock">${escapeHtml(timeStr)} WIB</div>
        <div class="hero-schedule">
          Jam Kerja: <strong>${escapeHtml(cfg.jam_masuk_standar)} - ${escapeHtml(cfg.jam_pulang_standar)} WIB</strong>
          (Toleransi terlambat ${escapeHtml(cfg.toleransi_telat)} menit)
        </div>
      </div>
      <div class="hero-actions">
        <button type="button" id="btn-absen-masuk" class="btn btn-success btn-lg" ${canClockIn ? "" : "disabled"}>
          Absen Masuk
        </button>
        <button type="button" id="btn-absen-pulang" class="btn btn-primary btn-lg" ${canClockOut ? "" : "disabled"}>
          Absen Pulang
        </button>
      </div>
    </div>
  `;
}

function bindClockButtons(refreshFn) {
  const inBtn = document.getElementById("btn-absen-masuk");
  const outBtn = document.getElementById("btn-absen-pulang");
  const noteInput = document.getElementById("absen-note");

  if (inBtn) {
    inBtn.addEventListener("click", async () => {
      inBtn.disabled = true;
      try {
        const res = await api("/api/absensi/masuk", {
          method: "POST",
          body: JSON.stringify({ keterangan: noteInput ? noteInput.value : "" }),
        });
        showToast(res.message, res.verifikasi === "On Time" ? "success" : "warning");
        await refreshFn();
      } catch (err) {
        showToast(err.message, "error");
        inBtn.disabled = false;
      }
    });
  }
  if (outBtn) {
    outBtn.addEventListener("click", async () => {
      outBtn.disabled = true;
      try {
        const res = await api("/api/absensi/pulang", { method: "POST", body: "{}" });
        showToast(res.message, "success");
        await refreshFn();
      } catch (err) {
        showToast(err.message, "error");
        outBtn.disabled = false;
      }
    });
  }
}

async function renderKaryawanDashboard() {
  const data = await api("/api/karyawan/dashboard");
  syncServerClock(data.server_time);
  const u = data.user;
  const rec = data.today_absensi;
  const stats = data.month_stats;

  const main = document.getElementById("main-content");
  main.innerHTML = `
    ${buildAttendanceHero(data)}

    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Status Kehadiran Hari Ini</h2>
          ${statusBadge(rec ? rec.status_kehadiran : null)}
        </div>
        <div class="info-list">
          <div class="info-item"><div class="k">Nama Karyawan</div><div class="v">${escapeHtml(u.nama_karyawan || u.username)}</div></div>
          <div class="info-item"><div class="k">NIK / Departemen</div><div class="v">${escapeHtml(u.nik || "-")} • ${escapeHtml(u.departemen || "-")}</div></div>
          <div class="info-item"><div class="k">Jam Masuk</div><div class="v">${rec && rec.jam_masuk ? escapeHtml(rec.jam_masuk + " WIB") : "Belum tercatat"}</div></div>
          <div class="info-item"><div class="k">Jam Pulang</div><div class="v">${rec && rec.jam_pulang ? escapeHtml(rec.jam_pulang + " WIB") : "Belum tercatat"}</div></div>
        </div>
        ${rec && rec.keterangan ? `<p class="page-subtitle" style="margin-top:12px;">Keterangan: <strong>${escapeHtml(rec.keterangan)}</strong></p>` : ""}
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Rekap Bulan Ini</h2>
        </div>
        <div class="status-summary-grid">
          <div class="mini-stat"><div class="label">Hadir</div><div class="val">${stats.hadir}</div></div>
          <div class="mini-stat"><div class="label">Terlambat</div><div class="val">${stats.terlambat}</div></div>
          <div class="mini-stat"><div class="label">Izin / Sakit</div><div class="val">${stats.izin + stats.sakit}</div></div>
        </div>
        <div class="status-summary-grid" style="grid-template-columns: repeat(2, 1fr); margin-top: 10px;">
          <div class="mini-stat"><div class="label">Alpa</div><div class="val">${stats.alpa}</div></div>
          <div class="mini-stat"><div class="label">Jabatan</div><div class="val" style="font-size:0.92rem;">${escapeHtml(u.jabatan || "-")}</div></div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <h2 class="card-title">Riwayat Absensi Terbaru</h2>
        <button type="button" class="btn btn-secondary btn-sm" id="go-riwayat">Lihat Semua</button>
      </div>
      ${renderAttendanceHistoryTable(data.recent_absensi)}
    </div>
  `;
  bindClockButtons(renderKaryawanDashboard);
  document.getElementById("go-riwayat").addEventListener("click", () => navigate("riwayat"));
}

async function renderKaryawanAbsensi() {
  const data = await api("/api/karyawan/dashboard");
  syncServerClock(data.server_time);
  const rec = data.today_absensi;

  const main = document.getElementById("main-content");
  main.innerHTML = `
    ${buildAttendanceHero(data)}

    <div class="card">
      <div class="card-header">
        <h2 class="card-title">Detail Pencatatan Hari Ini (${escapeHtml(data.today)})</h2>
        ${statusBadge(rec ? rec.status_kehadiran : null)}
      </div>

      ${
        !rec
          ? `<div class="form-group" style="margin-bottom:14px;">
              <label for="absen-note">Catatan Kehadiran (Opsional)</label>
              <input id="absen-note" type="text" placeholder="Contoh: Hadir di kantor pusat / tugas lapangan" />
            </div>`
          : ""
      }

      <div class="status-summary-grid">
        <div class="mini-stat">
          <div class="label">Status Hari Ini</div>
          <div class="val">${rec ? escapeHtml(rec.status_kehadiran) : "Belum Absen Masuk"}</div>
        </div>
        <div class="mini-stat">
          <div class="label">Waktu Masuk</div>
          <div class="val">${rec && rec.jam_masuk ? escapeHtml(rec.jam_masuk + " WIB") : "-"}</div>
        </div>
        <div class="mini-stat">
          <div class="label">Waktu Pulang</div>
          <div class="val">${rec && rec.jam_pulang ? escapeHtml(rec.jam_pulang + " WIB") : "-"}</div>
        </div>
      </div>

      <div class="alert alert-info" style="margin-top:16px;">
        <strong>Aturan Verifikasi Otomatis:</strong> Kedatangan sampai dengan pukul
        <strong>${escapeHtml(data.pengaturan.jam_masuk_standar)} WIB</strong> + toleransi
        <strong>${escapeHtml(data.pengaturan.toleransi_telat)} menit</strong> dicatat sebagai <strong>On Time (Hadir)</strong>,
        sedangkan melewati batas tersebut dicatat sebagai <strong>Late (Terlambat)</strong>.
      </div>
    </div>
  `;
  bindClockButtons(renderKaryawanAbsensi);
}

function renderAttendanceHistoryTable(records) {
  if (!records || records.length === 0) {
    return '<div class="table-wrap"><table><thead><tr><th>Tanggal</th><th>Jam Masuk</th><th>Jam Pulang</th><th>Status</th><th>Keterangan</th></tr></thead><tbody><tr><td colspan="5" class="empty-cell">Belum ada data absensi untuk filter yang dipilih.</td></tr></tbody></table></div>';
  }
  return `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Tanggal</th>
            <th>Jam Masuk</th>
            <th>Jam Pulang</th>
            <th>Status Kehadiran</th>
            <th>Keterangan</th>
          </tr>
        </thead>
        <tbody>
          ${records
            .map(
              (r) => `
            <tr>
              <td><strong>${escapeHtml(r.tanggal)}</strong></td>
              <td>${r.jam_masuk ? escapeHtml(r.jam_masuk + " WIB") : "-"}</td>
              <td>${r.jam_pulang ? escapeHtml(r.jam_pulang + " WIB") : "-"}</td>
              <td>${statusBadge(r.status_kehadiran)}</td>
              <td>${escapeHtml(r.keterangan || "-")}</td>
            </tr>
          `
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

async function renderKaryawanRiwayat() {
  const { monthStr } = getJakartaNowParts();
  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="card">
      <div class="toolbar">
        <div class="form-group">
          <label for="f-bulan">Filter Bulan</label>
          <input id="f-bulan" type="month" value="${escapeHtml(monthStr)}" />
        </div>
        <div class="form-group">
          <label for="f-tanggal">Atau Tanggal Spesifik</label>
          <input id="f-tanggal" type="date" />
        </div>
        <div class="form-group">
          <label for="f-status">Status Kehadiran</label>
          <select id="f-status">
            <option value="">Semua Status</option>
            <option value="Hadir">Hadir</option>
            <option value="Terlambat">Terlambat</option>
            <option value="Izin">Izin</option>
            <option value="Sakit">Sakit</option>
            <option value="Alpa">Alpa</option>
          </select>
        </div>
        <button type="button" id="btn-filter-riwayat" class="btn btn-primary">Terapkan</button>
        <button type="button" id="btn-reset-riwayat" class="btn btn-secondary">Reset</button>
      </div>
      <div id="riwayat-summary" class="kpi-grid" style="margin-bottom:16px;"></div>
      <div id="riwayat-table"></div>
    </div>
  `;

  async function loadRiwayat() {
    const params = new URLSearchParams();
    const tgl = document.getElementById("f-tanggal").value;
    const bln = document.getElementById("f-bulan").value;
    const sts = document.getElementById("f-status").value;
    if (tgl) params.set("tanggal", tgl);
    else if (bln) params.set("bulan", bln);
    if (sts) params.set("status", sts);

    const res = await api(`/api/absensi/riwayat?${params.toString()}`);
    const s = res.summary;
    document.getElementById("riwayat-summary").innerHTML = `
      <div class="kpi-card green"><div class="kpi-label">Hadir</div><div class="kpi-value">${s.hadir}</div></div>
      <div class="kpi-card yellow"><div class="kpi-label">Terlambat</div><div class="kpi-value">${s.terlambat}</div></div>
      <div class="kpi-card"><div class="kpi-label">Izin</div><div class="kpi-value">${s.izin}</div></div>
      <div class="kpi-card navy"><div class="kpi-label">Sakit</div><div class="kpi-value">${s.sakit}</div></div>
      <div class="kpi-card red"><div class="kpi-label">Alpa</div><div class="kpi-value">${s.alpa}</div></div>
    `;
    document.getElementById("riwayat-table").innerHTML = renderAttendanceHistoryTable(res.records);
  }

  document.getElementById("btn-filter-riwayat").addEventListener("click", loadRiwayat);
  document.getElementById("btn-reset-riwayat").addEventListener("click", () => {
    document.getElementById("f-bulan").value = "";
    document.getElementById("f-tanggal").value = "";
    document.getElementById("f-status").value = "";
    loadRiwayat();
  });
  await loadRiwayat();
}

async function renderKaryawanProfil() {
  const me = await api("/api/auth/me");
  const u = me.user;
  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <div class="card-header"><h2 class="card-title">Identitas Karyawan</h2></div>
        <div class="info-list">
          <div class="info-item"><div class="k">NIK</div><div class="v">${escapeHtml(u.nik || "-")}</div></div>
          <div class="info-item"><div class="k">Nama Lengkap</div><div class="v">${escapeHtml(u.nama_karyawan || "-")}</div></div>
          <div class="info-item"><div class="k">Email</div><div class="v">${escapeHtml(u.email || "-")}</div></div>
          <div class="info-item"><div class="k">Jabatan</div><div class="v">${escapeHtml(u.jabatan || "-")}</div></div>
          <div class="info-item"><div class="k">Departemen</div><div class="v">${escapeHtml(u.departemen || "-")}</div></div>
          <div class="info-item"><div class="k">Status Kerja</div><div class="v">${escapeHtml(u.status_kerja || "-")}</div></div>
          <div class="info-item"><div class="k">Username</div><div class="v">${escapeHtml(u.username)}</div></div>
          <div class="info-item"><div class="k">Hak Akses</div><div class="v">${escapeHtml(u.role)}</div></div>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Ubah Password Akun</h2></div>
        <form id="pw-form" class="form-stack">
          <div class="form-group">
            <label for="cur-pw">Password Saat Ini</label>
            <input id="cur-pw" type="password" required />
          </div>
          <div class="form-group">
            <label for="new-pw">Password Baru (min. 4 karakter)</label>
            <input id="new-pw" type="password" minlength="4" required />
          </div>
          <button type="submit" class="btn btn-primary">Simpan Password Baru</button>
        </form>
      </div>
    </div>
  `;
  document.getElementById("pw-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/profil/password", {
        method: "PUT",
        body: JSON.stringify({
          current_password: document.getElementById("cur-pw").value,
          new_password: document.getElementById("new-pw").value,
        }),
      });
      showToast(res.message, "success");
      e.target.reset();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

// ---- ADMIN IT VIEWS ----

async function renderAdminDashboard() {
  const data = await api("/api/admin/dashboard");
  syncServerClock(data.server_time);
  const k = data.kpis;
  const main = document.getElementById("main-content");

  main.innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card navy"><div class="kpi-label">Karyawan Aktif</div><div class="kpi-value">${k.total_karyawan_aktif}</div><div class="kpi-sub">${k.total_pengguna_aktif} akun aktif</div></div>
      <div class="kpi-card green"><div class="kpi-label">Hadir Tepat Waktu</div><div class="kpi-value">${k.hadir}</div><div class="kpi-sub">Tanggal ${escapeHtml(data.today)}</div></div>
      <div class="kpi-card yellow"><div class="kpi-label">Terlambat Hari Ini</div><div class="kpi-value">${k.terlambat}</div><div class="kpi-sub">Batas: ${escapeHtml(data.pengaturan.jam_masuk_standar)} (+${data.pengaturan.toleransi_telat}m)</div></div>
      <div class="kpi-card"><div class="kpi-label">Belum Absen Pulang</div><div class="kpi-value">${k.belum_pulang}</div><div class="kpi-sub">Jam pulang: ${escapeHtml(data.pengaturan.jam_pulang_standar)} WIB</div></div>
      <div class="kpi-card red"><div class="kpi-label">Izin / Sakit / Alpa</div><div class="kpi-value">${k.tidak_hadir}</div><div class="kpi-sub">Tercatat hari ini</div></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Pemantauan Absensi Hari Ini (${escapeHtml(data.today)})</h2>
          <button type="button" id="btn-input-status" class="btn btn-primary btn-sm">Catat Izin / Sakit / Alpa</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>NIK</th>
                <th>Karyawan</th>
                <th>Masuk</th>
                <th>Pulang</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              ${data.today_attendance
                .map(
                  (r) => `
                <tr>
                  <td>${escapeHtml(r.nik)}</td>
                  <td><strong>${escapeHtml(r.nama_karyawan)}</strong><div style="font-size:0.75rem;color:#64748B;">${escapeHtml(r.departemen || "-")}</div></td>
                  <td>${r.jam_masuk ? escapeHtml(r.jam_masuk) : "-"}</td>
                  <td>${r.jam_pulang ? escapeHtml(r.jam_pulang) : "-"}</td>
                  <td>${statusBadge(r.status_kehadiran)}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Log Aktivitas Terbaru</h2>
          <button type="button" id="btn-all-logs" class="btn btn-secondary btn-sm">Semua Log</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Waktu (WIB)</th><th>Pengguna</th><th>Aktivitas</th></tr>
            </thead>
            <tbody>
              ${data.recent_logs
                .map(
                  (l) => `
                <tr>
                  <td style="white-space:nowrap;font-size:0.8rem;">${escapeHtml(l.waktu_aktivitas)}</td>
                  <td><strong>${escapeHtml(l.username || "system")}</strong></td>
                  <td>${escapeHtml(l.aktivitas)}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  document.getElementById("btn-all-logs").addEventListener("click", () => navigate("logs"));
  document.getElementById("btn-input-status").addEventListener("click", () => openAdminAttendanceModal(data.today_attendance, data.today));
}

function openAdminAttendanceModal(employees, defaultDate) {
  openModal(
    "Catat / Perbarui Status Kehadiran",
    `
      <form id="admin-abs-form" class="form-stack">
        <div class="form-group">
          <label for="abs-emp">Karyawan</label>
          <select id="abs-emp" required>
            ${employees.map((e) => `<option value="${e.id_karyawan}">${escapeHtml(e.nik)} - ${escapeHtml(e.nama_karyawan)}</option>`).join("")}
          </select>
        </div>
        <div class="form-grid">
          <div class="form-group">
            <label for="abs-tgl">Tanggal</label>
            <input id="abs-tgl" type="date" value="${escapeHtml(defaultDate)}" required />
          </div>
          <div class="form-group">
            <label for="abs-sts">Status Kehadiran</label>
            <select id="abs-sts" required>
              <option value="Izin">Izin</option>
              <option value="Sakit">Sakit</option>
              <option value="Alpa">Alpa</option>
              <option value="Hadir">Hadir</option>
              <option value="Terlambat">Terlambat</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label for="abs-ket">Keterangan</label>
          <input id="abs-ket" type="text" placeholder="Contoh: Surat izin dokter" />
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" id="m-cancel">Batal</button>
          <button type="submit" class="btn btn-primary">Simpan Status</button>
        </div>
      </form>
    `
  );
  document.getElementById("m-cancel").addEventListener("click", closeModal);
  document.getElementById("admin-abs-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/admin/absensi", {
        method: "POST",
        body: JSON.stringify({
          id_karyawan: Number(document.getElementById("abs-emp").value),
          tanggal: document.getElementById("abs-tgl").value,
          status_kehadiran: document.getElementById("abs-sts").value,
          keterangan: document.getElementById("abs-ket").value,
        }),
      });
      showToast(res.message, "success");
      closeModal();
      await renderAdminDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

async function renderAdminKaryawan() {
  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h2 class="card-title">Daftar Karyawan</h2>
        <button type="button" id="btn-add-emp" class="btn btn-primary btn-sm">+ Tambah Karyawan</button>
      </div>
      <div class="toolbar">
        <div class="form-group">
          <label for="emp-q">Cari NIK / Nama / Departemen</label>
          <input id="emp-q" type="text" placeholder="Ketik kata kunci..." />
        </div>
        <div class="form-group" style="max-width:200px;">
          <label for="emp-st">Status Kerja</label>
          <select id="emp-st">
            <option value="">Semua Status</option>
            <option value="Aktif">Aktif</option>
            <option value="Nonaktif">Nonaktif</option>
          </select>
        </div>
        <button type="button" id="btn-search-emp" class="btn btn-secondary">Cari</button>
      </div>
      <div id="emp-table-wrap"></div>
    </div>
  `;

  async function loadEmployees() {
    const q = document.getElementById("emp-q").value.trim();
    const status = document.getElementById("emp-st").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (status) params.set("status", status);
    const data = await api(`/api/admin/karyawan?${params.toString()}`);
    const list = data.karyawan;

    document.getElementById("emp-table-wrap").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>NIK</th><th>Nama Karyawan</th><th>Email</th><th>Jabatan</th><th>Departemen</th><th>Akun</th><th>Status</th><th>Aksi</th></tr>
          </thead>
          <tbody>
            ${
              list.length === 0
                ? '<tr><td colspan="8" class="empty-cell">Tidak ada data karyawan.</td></tr>'
                : list
                    .map(
                      (k) => `
                  <tr>
                    <td><strong>${escapeHtml(k.nik)}</strong></td>
                    <td>${escapeHtml(k.nama_karyawan)}</td>
                    <td>${escapeHtml(k.email || "-")}</td>
                    <td>${escapeHtml(k.jabatan || "-")}</td>
                    <td>${escapeHtml(k.departemen || "-")}</td>
                    <td>${k.username ? `<span class="badge badge-info">${escapeHtml(k.username)}</span>` : '<span class="badge badge-neutral">Belum ada</span>'}</td>
                    <td>${k.status_kerja === "Aktif" ? '<span class="badge badge-success">Aktif</span>' : '<span class="badge badge-danger">Nonaktif</span>'}</td>
                    <td>
                      <div class="actions-row">
                        <button type="button" class="btn btn-secondary btn-sm btn-edit-emp" data-id="${k.id_karyawan}">Ubah</button>
                        <button type="button" class="btn btn-danger btn-sm btn-del-emp" data-id="${k.id_karyawan}" data-name="${escapeHtml(k.nama_karyawan)}">Hapus</button>
                      </div>
                    </td>
                  </tr>
                `
                    )
                    .join("")
            }
          </tbody>
        </table>
      </div>
    `;

    document.querySelectorAll(".btn-edit-emp").forEach((b) => {
      b.addEventListener("click", () => {
        const emp = list.find((item) => item.id_karyawan === Number(b.dataset.id));
        if (emp) openEmployeeFormModal(emp, loadEmployees);
      });
    });

    document.querySelectorAll(".btn-del-emp").forEach((b) => {
      b.addEventListener("click", () => {
        openModal(
          "Konfirmasi Hapus Karyawan",
          `
            <p>Apakah Anda yakin ingin menghapus data karyawan <strong>${escapeHtml(b.dataset.name)}</strong>? Seluruh riwayat absensi terkait juga akan terhapus.</p>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" id="m-cancel">Batal</button>
              <button type="button" class="btn btn-danger" id="m-confirm-del">Ya, Hapus</button>
            </div>
          `
        );
        document.getElementById("m-cancel").addEventListener("click", closeModal);
        document.getElementById("m-confirm-del").addEventListener("click", async () => {
          try {
            const res = await api(`/api/admin/karyawan/${b.dataset.id}`, { method: "DELETE" });
            showToast(res.message, "success");
            closeModal();
            await loadEmployees();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      });
    });
  }

  document.getElementById("btn-add-emp").addEventListener("click", () => openEmployeeFormModal(null, loadEmployees));
  document.getElementById("btn-search-emp").addEventListener("click", loadEmployees);
  document.getElementById("emp-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadEmployees();
  });
  await loadEmployees();
}

function openEmployeeFormModal(emp, onSaved) {
  const isEdit = Boolean(emp);
  openModal(
    isEdit ? "Ubah Data Karyawan" : "Tambah Karyawan Baru",
    `
      <form id="emp-form" class="form-stack">
        <div class="form-grid">
          <div class="form-group">
            <label for="f-nik">NIK *</label>
            <input id="f-nik" type="text" value="${escapeHtml(emp?.nik || "")}" required />
          </div>
          <div class="form-group">
            <label for="f-nama">Nama Karyawan *</label>
            <input id="f-nama" type="text" value="${escapeHtml(emp?.nama_karyawan || "")}" required />
          </div>
          <div class="form-group">
            <label for="f-email">Email</label>
            <input id="f-email" type="email" value="${escapeHtml(emp?.email || "")}" />
          </div>
          <div class="form-group">
            <label for="f-jabatan">Jabatan</label>
            <input id="f-jabatan" type="text" value="${escapeHtml(emp?.jabatan || "")}" />
          </div>
          <div class="form-group">
            <label for="f-dept">Departemen</label>
            <input id="f-dept" type="text" value="${escapeHtml(emp?.departemen || "")}" />
          </div>
          <div class="form-group">
            <label for="f-status">Status Kerja</label>
            <select id="f-status">
              <option value="Aktif" ${emp?.status_kerja !== "Nonaktif" ? "selected" : ""}>Aktif</option>
              <option value="Nonaktif" ${emp?.status_kerja === "Nonaktif" ? "selected" : ""}>Nonaktif</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" id="m-cancel">Batal</button>
          <button type="submit" class="btn btn-primary">${isEdit ? "Simpan Perubahan" : "Tambah Karyawan"}</button>
        </div>
      </form>
    `
  );
  document.getElementById("m-cancel").addEventListener("click", closeModal);
  document.getElementById("emp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      nik: document.getElementById("f-nik").value,
      nama_karyawan: document.getElementById("f-nama").value,
      email: document.getElementById("f-email").value,
      jabatan: document.getElementById("f-jabatan").value,
      departemen: document.getElementById("f-dept").value,
      status_kerja: document.getElementById("f-status").value,
    };
    try {
      const res = await api(isEdit ? `/api/admin/karyawan/${emp.id_karyawan}` : "/api/admin/karyawan", {
        method: isEdit ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      showToast(res.message, "success");
      closeModal();
      await onSaved();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

async function renderAdminUsers() {
  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h2 class="card-title">Manajemen Akun Pengguna</h2>
        <button type="button" id="btn-add-usr" class="btn btn-primary btn-sm">+ Tambah Pengguna</button>
      </div>
      <div id="usr-table-wrap"></div>
    </div>
  `;

  async function loadUsers() {
    const [usrRes, empRes] = await Promise.all([api("/api/admin/users"), api("/api/admin/karyawan")]);
    const users = usrRes.users;
    const employees = empRes.karyawan;

    document.getElementById("usr-table-wrap").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Username</th><th>Hak Akses (Role)</th><th>Terhubung Karyawan</th><th>Departemen</th><th>Status Akun</th><th>Aksi</th></tr>
          </thead>
          <tbody>
            ${users
              .map(
                (u) => `
              <tr>
                <td><strong>${escapeHtml(u.username)}</strong></td>
                <td>${u.role === "admin_it" ? '<span class="badge badge-info">Admin IT</span>' : '<span class="badge badge-neutral">Karyawan</span>'}</td>
                <td>${u.nama_karyawan ? `${escapeHtml(u.nik)} - ${escapeHtml(u.nama_karyawan)}` : "-"}</td>
                <td>${escapeHtml(u.departemen || "-")}</td>
                <td>${u.is_active ? '<span class="badge badge-success">Aktif</span>' : '<span class="badge badge-danger">Nonaktif</span>'}</td>
                <td>
                  <div class="actions-row">
                    <button type="button" class="btn btn-secondary btn-sm btn-edit-usr" data-id="${u.id_user}">Ubah</button>
                    <button type="button" class="btn btn-danger btn-sm btn-del-usr" data-id="${u.id_user}" data-name="${escapeHtml(u.username)}" ${u.id_user === state.user.id_user ? "disabled" : ""}>Hapus</button>
                  </div>
                </td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;

    document.querySelectorAll(".btn-edit-usr").forEach((b) => {
      b.addEventListener("click", () => {
        const usr = users.find((x) => x.id_user === Number(b.dataset.id));
        if (usr) openUserFormModal(usr, employees, loadUsers);
      });
    });

    document.querySelectorAll(".btn-del-usr").forEach((b) => {
      b.addEventListener("click", () => {
        openModal(
          "Konfirmasi Hapus Pengguna",
          `
            <p>Apakah Anda yakin ingin menghapus akun pengguna <strong>${escapeHtml(b.dataset.name)}</strong>?</p>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" id="m-cancel">Batal</button>
              <button type="button" class="btn btn-danger" id="m-confirm-del">Ya, Hapus</button>
            </div>
          `
        );
        document.getElementById("m-cancel").addEventListener("click", closeModal);
        document.getElementById("m-confirm-del").addEventListener("click", async () => {
          try {
            const res = await api(`/api/admin/users/${b.dataset.id}`, { method: "DELETE" });
            showToast(res.message, "success");
            closeModal();
            await loadUsers();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      });
    });

    document.getElementById("btn-add-usr").onclick = () => openUserFormModal(null, employees, loadUsers);
  }

  await loadUsers();
}

function openUserFormModal(usr, employees, onSaved) {
  const isEdit = Boolean(usr);
  const availableEmps = employees.filter((e) => !e.id_user || (usr && e.id_karyawan === usr.id_karyawan));

  openModal(
    isEdit ? "Ubah Akun Pengguna" : "Tambah Akun Pengguna",
    `
      <form id="usr-form" class="form-stack">
        <div class="form-grid">
          <div class="form-group">
            <label for="u-name">Username *</label>
            <input id="u-name" type="text" value="${escapeHtml(usr?.username || "")}" required />
          </div>
          <div class="form-group">
            <label for="u-pass">${isEdit ? "Password Baru (opsional)" : "Password *"}</label>
            <input id="u-pass" type="password" ${isEdit ? "" : "required"} minlength="4" placeholder="${isEdit ? "Kosongkan jika tidak diubah" : "Min. 4 karakter"}" />
          </div>
          <div class="form-group">
            <label for="u-role">Hak Akses (Role)</label>
            <select id="u-role">
              <option value="karyawan" ${usr?.role !== "admin_it" ? "selected" : ""}>Karyawan</option>
              <option value="admin_it" ${usr?.role === "admin_it" ? "selected" : ""}>Admin IT</option>
            </select>
          </div>
          <div class="form-group">
            <label for="u-active">Status Akun</label>
            <select id="u-active">
              <option value="1" ${usr?.is_active !== 0 ? "selected" : ""}>Aktif</option>
              <option value="0" ${usr?.is_active === 0 ? "selected" : ""}>Nonaktif</option>
            </select>
          </div>
          <div class="form-group full">
            <label for="u-emp">Hubungkan ke Data Karyawan</label>
            <select id="u-emp">
              <option value="">-- Tidak terhubung karyawan --</option>
              ${availableEmps
                .map(
                  (e) => `<option value="${e.id_karyawan}" ${usr?.id_karyawan === e.id_karyawan ? "selected" : ""}>${escapeHtml(e.nik)} - ${escapeHtml(e.nama_karyawan)} (${escapeHtml(e.departemen || "-")})</option>`
                )
                .join("")}
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" id="m-cancel">Batal</button>
          <button type="submit" class="btn btn-primary">${isEdit ? "Simpan Perubahan" : "Buat Akun"}</button>
        </div>
      </form>
    `
  );
  document.getElementById("m-cancel").addEventListener("click", closeModal);
  document.getElementById("usr-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      username: document.getElementById("u-name").value,
      password: document.getElementById("u-pass").value,
      role: document.getElementById("u-role").value,
      is_active: document.getElementById("u-active").value === "1",
      id_karyawan: document.getElementById("u-emp").value || null,
    };
    try {
      const res = await api(isEdit ? `/api/admin/users/${usr.id_user}` : "/api/admin/users", {
        method: isEdit ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      showToast(res.message, "success");
      closeModal();
      await onSaved();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

async function renderAdminPengaturan() {
  const res = await api("/api/admin/pengaturan");
  const s = res.pengaturan;
  state.pengaturan = s;

  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <div class="card-header"><h2 class="card-title">Parameter Jam Kerja Perusahaan</h2></div>
        <form id="settings-form" class="form-stack">
          <div class="form-group">
            <label for="set-masuk">Jam Masuk Standar (WIB)</label>
            <input id="set-masuk" type="time" value="${escapeHtml(s.jam_masuk_standar.slice(0, 5))}" required />
          </div>
          <div class="form-group">
            <label for="set-pulang">Jam Pulang Standar (WIB)</label>
            <input id="set-pulang" type="time" value="${escapeHtml(s.jam_pulang_standar.slice(0, 5))}" required />
          </div>
          <div class="form-group">
            <label for="set-tol">Toleransi Keterlambatan (Menit)</label>
            <input id="set-tol" type="number" min="0" max="240" value="${escapeHtml(s.toleransi_telat)}" required />
          </div>
          <button type="submit" class="btn btn-primary">Simpan Pengaturan</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h2 class="card-title">Simulasi Verifikasi Otomatis</h2></div>
        <p class="page-subtitle" style="margin-bottom:14px;">Pratinjau bagaimana sistem memverifikasi kedatangan berdasarkan pengaturan saat ini:</p>
        <div id="settings-preview" class="form-stack"></div>
      </div>
    </div>
  `;

  function updatePreview() {
    const masuk = document.getElementById("set-masuk").value || "08:00";
    const pulang = document.getElementById("set-pulang").value || "17:00";
    const tol = parseInt(document.getElementById("set-tol").value || "0", 10) || 0;
    const [h, m] = masuk.split(":").map(Number);
    const totalMin = h * 60 + m + tol;
    const endH = String(Math.floor(totalMin / 60) % 24).padStart(2, "0");
    const endM = String(totalMin % 60).padStart(2, "0");

    document.getElementById("settings-preview").innerHTML = `
      <div class="info-item">
        <div class="k">Status On Time (Hadir)</div>
        <div class="v" style="color:#16A34A;">Absen masuk ≤ ${endH}:${endM} WIB</div>
      </div>
      <div class="info-item">
        <div class="k">Status Late (Terlambat)</div>
        <div class="v" style="color:#D97706;">Absen masuk &gt; ${endH}:${endM} WIB</div>
      </div>
      <div class="info-item">
        <div class="k">Jadwal Pulang Standar</div>
        <div class="v">${escapeHtml(pulang)} WIB</div>
      </div>
    `;
  }

  ["set-masuk", "set-pulang", "set-tol"].forEach((id) => {
    document.getElementById(id).addEventListener("input", updatePreview);
  });
  updatePreview();

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const updated = await api("/api/admin/pengaturan", {
        method: "PUT",
        body: JSON.stringify({
          jam_masuk_standar: document.getElementById("set-masuk").value,
          jam_pulang_standar: document.getElementById("set-pulang").value,
          toleransi_telat: Number(document.getElementById("set-tol").value),
        }),
      });
      state.pengaturan = updated.pengaturan;
      showToast(updated.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

async function renderAdminLaporan() {
  const empData = await api("/api/admin/karyawan");
  state.empReportCache = empData.karyawan;
  const { monthStr } = getJakartaNowParts();

  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="card">
      <div class="card-header">
        <h2 class="card-title">Filter Laporan &amp; Rekapitulasi Absensi</h2>
        <button type="button" id="btn-export-pdf" class="btn btn-navy btn-sm">Ekspor Laporan PDF</button>
      </div>
      <div class="toolbar">
        <div class="form-group">
          <label for="rep-emp">Karyawan</label>
          <select id="rep-emp">
            <option value="">Semua Karyawan</option>
            ${state.empReportCache.map((k) => `<option value="${k.id_karyawan}">${escapeHtml(k.nik)} - ${escapeHtml(k.nama_karyawan)}</option>`).join("")}
          </select>
        </div>
        <div class="form-group">
          <label for="rep-q">Cari Nama / NIK</label>
          <input id="rep-q" type="text" placeholder="Opsional..." />
        </div>
        <div class="form-group">
          <label for="rep-bulan">Periode Bulan</label>
          <input id="rep-bulan" type="month" value="${escapeHtml(monthStr)}" />
        </div>
        <div class="form-group">
          <label for="rep-start">Dari Tanggal</label>
          <input id="rep-start" type="date" />
        </div>
        <div class="form-group">
          <label for="rep-end">Sampai Tanggal</label>
          <input id="rep-end" type="date" />
        </div>
        <button type="button" id="btn-rep-apply" class="btn btn-primary">Tampilkan</button>
        <button type="button" id="btn-rep-reset" class="btn btn-secondary">Reset</button>
      </div>
      <div id="rep-kpis" class="kpi-grid" style="margin-bottom:18px;"></div>
      <h3 class="card-title" style="margin-bottom:10px;">Rekapitulasi Per Karyawan</h3>
      <div id="rep-summary-table" style="margin-bottom:22px;"></div>
      <h3 class="card-title" style="margin-bottom:10px;">Rincian Catatan Absensi</h3>
      <div id="rep-detail-table"></div>
    </div>
  `;

  function buildFilterParams() {
    const p = new URLSearchParams();
    const idK = document.getElementById("rep-emp").value;
    const q = document.getElementById("rep-q").value.trim();
    const bln = document.getElementById("rep-bulan").value;
    const s = document.getElementById("rep-start").value;
    const e = document.getElementById("rep-end").value;
    if (idK) p.set("id_karyawan", idK);
    if (q) p.set("q", q);
    if (s || e) {
      if (s) p.set("start_date", s);
      if (e) p.set("end_date", e);
    } else if (bln) {
      p.set("bulan", bln);
    }
    return p;
  }

  async function loadReport() {
    const p = buildFilterParams();
    const data = await api(`/api/admin/laporan?${p.toString()}`);
    const totHadir = data.summary.reduce((acc, r) => acc + r.hadir, 0);
    const totTelat = data.summary.reduce((acc, r) => acc + r.terlambat, 0);
    const totIzin = data.summary.reduce((acc, r) => acc + r.izin, 0);
    const totSakit = data.summary.reduce((acc, r) => acc + r.sakit, 0);
    const totAlpa = data.summary.reduce((acc, r) => acc + r.alpa, 0);

    document.getElementById("rep-kpis").innerHTML = `
      <div class="kpi-card green"><div class="kpi-label">Total Hadir Tepat Waktu</div><div class="kpi-value">${totHadir}</div></div>
      <div class="kpi-card yellow"><div class="kpi-label">Total Keterlambatan</div><div class="kpi-value">${totTelat}</div></div>
      <div class="kpi-card"><div class="kpi-label">Jumlah Izin</div><div class="kpi-value">${totIzin}</div></div>
      <div class="kpi-card navy"><div class="kpi-label">Jumlah Sakit</div><div class="kpi-value">${totSakit}</div></div>
      <div class="kpi-card red"><div class="kpi-label">Jumlah Alpa</div><div class="kpi-value">${totAlpa}</div></div>
    `;

    document.getElementById("rep-summary-table").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>NIK</th><th>Nama Karyawan</th><th>Departemen</th><th>Hadir</th><th>Terlambat</th><th>Izin</th><th>Sakit</th><th>Alpa</th><th>Total Kehadiran</th></tr>
          </thead>
          <tbody>
            ${
              data.summary.length === 0
                ? '<tr><td colspan="9" class="empty-cell">Tidak ada data rekapitulasi.</td></tr>'
                : data.summary
                    .map(
                      (r) => `
                  <tr>
                    <td>${escapeHtml(r.nik)}</td>
                    <td><strong>${escapeHtml(r.nama_karyawan)}</strong></td>
                    <td>${escapeHtml(r.departemen || "-")}</td>
                    <td>${r.hadir}</td>
                    <td>${r.terlambat}</td>
                    <td>${r.izin}</td>
                    <td>${r.sakit}</td>
                    <td>${r.alpa}</td>
                    <td><strong>${r.total_kehadiran}</strong></td>
                  </tr>
                `
                    )
                    .join("")
            }
          </tbody>
        </table>
      </div>
    `;

    document.getElementById("rep-detail-table").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Tanggal</th><th>NIK</th><th>Nama Karyawan</th><th>Jam Masuk</th><th>Jam Pulang</th><th>Status</th><th>Keterangan</th></tr>
          </thead>
          <tbody>
            ${
              data.details.length === 0
                ? '<tr><td colspan="7" class="empty-cell">Tidak ada catatan absensi pada periode ini.</td></tr>'
                : data.details
                    .map(
                      (d) => `
                  <tr>
                    <td>${escapeHtml(d.tanggal)}</td>
                    <td>${escapeHtml(d.nik)}</td>
                    <td><strong>${escapeHtml(d.nama_karyawan)}</strong></td>
                    <td>${d.jam_masuk ? escapeHtml(d.jam_masuk) : "-"}</td>
                    <td>${d.jam_pulang ? escapeHtml(d.jam_pulang) : "-"}</td>
                    <td>${statusBadge(d.status_kehadiran)}</td>
                    <td>${escapeHtml(d.keterangan || "-")}</td>
                  </tr>
                `
                    )
                    .join("")
            }
          </tbody>
        </table>
      </div>
    `;
  }

  document.getElementById("btn-rep-apply").addEventListener("click", loadReport);
  document.getElementById("btn-rep-reset").addEventListener("click", () => {
    document.getElementById("rep-emp").value = "";
    document.getElementById("rep-q").value = "";
    document.getElementById("rep-bulan").value = "";
    document.getElementById("rep-start").value = "";
    document.getElementById("rep-end").value = "";
    loadReport();
  });
  document.getElementById("btn-export-pdf").addEventListener("click", () => {
    const p = buildFilterParams();
    window.location.href = `/api/admin/laporan/pdf?${p.toString()}`;
    showToast("Mengunduh laporan absensi PDF...", "success");
  });

  await loadReport();
}

async function renderAdminLogs() {
  const main = document.getElementById("main-content");
  main.innerHTML = `
    <div class="card">
      <div class="card-header"><h2 class="card-title">Log Aktivitas Sistem</h2></div>
      <div class="toolbar">
        <div class="form-group">
          <label for="log-q">Cari Aktivitas / Username</label>
          <input id="log-q" type="text" placeholder="Contoh: login, absen, pengaturan..." />
        </div>
        <button type="button" id="btn-log-search" class="btn btn-primary">Cari</button>
      </div>
      <div id="logs-table-wrap"></div>
    </div>
  `;

  async function loadLogs() {
    const q = document.getElementById("log-q").value.trim();
    const params = new URLSearchParams({ limit: "150" });
    if (q) params.set("q", q);
    const res = await api(`/api/admin/logs?${params.toString()}`);
    document.getElementById("logs-table-wrap").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>ID</th><th>Waktu (WIB)</th><th>Pengguna</th><th>Role</th><th>Aktivitas</th></tr>
          </thead>
          <tbody>
            ${
              res.logs.length === 0
                ? '<tr><td colspan="5" class="empty-cell">Belum ada catatan aktivitas.</td></tr>'
                : res.logs
                    .map(
                      (l) => `
                  <tr>
                    <td>#${l.id_log}</td>
                    <td style="white-space:nowrap;">${escapeHtml(l.waktu_aktivitas)}</td>
                    <td><strong>${escapeHtml(l.username || "system")}</strong> ${l.nama_karyawan ? `(${escapeHtml(l.nama_karyawan)})` : ""}</td>
                    <td>${l.role ? `<span class="badge ${l.role === "admin_it" ? "badge-info" : "badge-neutral"}">${escapeHtml(l.role)}</span>` : "-"}</td>
                    <td>${escapeHtml(l.aktivitas)}</td>
                  </tr>
                `
                    )
                    .join("")
            }
          </tbody>
        </table>
      </div>
    `;
  }

  document.getElementById("btn-log-search").addEventListener("click", loadLogs);
  document.getElementById("log-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadLogs();
  });
  await loadLogs();
}

// ---- Boot & Events ----

document.addEventListener("DOMContentLoaded", async () => {
  // Demo quick-fill buttons
  document.querySelectorAll(".btn-demo").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("login-username").value = btn.dataset.user;
      document.getElementById("login-password").value = btn.dataset.pass;
    });
  });

  // Toggle password visibility
  document.getElementById("toggle-password").addEventListener("click", () => {
    const input = document.getElementById("login-password");
    const btn = document.getElementById("toggle-password");
    if (input.type === "password") {
      input.type = "text";
      btn.textContent = "Tutup";
    } else {
      input.type = "password";
      btn.textContent = "Lihat";
    }
  });

  // Login submit
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("login-error");
    errBox.classList.add("hidden");
    const submitBtn = document.getElementById("login-submit");
    submitBtn.disabled = true;

    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("login-username").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      state.user = data.user;
      showToast(`Selamat datang, ${state.user.nama_karyawan || state.user.username}!`, "success");
      showShell();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
    }
  });

  // Logout
  document.getElementById("logout-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST", body: "{}" });
    } catch (_) {
      // ignore
    }
    showToast("Anda telah keluar dari sistem.", "success");
    showLogin();
  });

  // Mobile sidebar & modal close
  document.getElementById("menu-toggle").addEventListener("click", () => toggleMobileSidebar(true));
  document.getElementById("sidebar-close").addEventListener("click", () => toggleMobileSidebar(false));
  document.getElementById("sidebar-backdrop").addEventListener("click", () => toggleMobileSidebar(false));
  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("modal-overlay").addEventListener("click", (e) => {
    if (e.target.id === "modal-overlay") closeModal();
  });

  // Check active session
  try {
    const me = await api("/api/auth/me");
    state.user = me.user;
    state.pengaturan = me.pengaturan;
    syncServerClock(me.server_time);
    showShell();
  } catch (_) {
    showLogin();
  }
});
