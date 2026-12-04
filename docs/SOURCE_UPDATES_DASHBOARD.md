# Check update dari dashboard

Dokumen ini menjelaskan tombol **Updates** di dashboard Zagent Core
(`https://localhost:19444`), yang membandingkan commit terinstal dengan
`origin/zagent-v1` di checkout source lokal pemilik, lalu — hanya bila
pemilik mengklik **Update &amp; Install** — menjalankan pipeline
test + validasi + publish + deploy lewat worker independen.

> **Status:** fitur ini dibuat di source pada 2026-12-04 dan **belum
> diuji di Windows**. Tes Router, validasi Windows, harness, publish,
> dan deploy harus dijalankan di Windows sebelum instalasi baru yang
> berisi tombol ini dipakai. Jangan klaim tombol ini sudah terinstal
> atau sudah berfungsi sebelum pengujian itu selesai.

## Yang sudah ada sebelumnya (jangan tertukar)

- `DashboardCoreSelfUpdate` (`/api/management/v1/core-updates`) hanya
  mengganti **satu file** `Zagent.Core.exe` dari kandidat yang sudah
  di-stage, lewat `maintenance/core_self_update.py`. Endpoint itu tetap
  ada dan tidak diubah oleh fitur ini.
- Fitur baru ini (`/api/management/v1/source-updates`) adalah untuk
  **update dari source**: pull, tes, validasi, publish, dan deploy
  seluruh payload. Keduanya memakai pola yang sama (worker independen,
  journal hasil, backup, restart via Launcher), tapi sasarannya beda.

## Cara kerja

### 1. Check for updates — hanya baca

Tombol **Check for updates** di halaman Updates memanggil:

```
GET /api/management/v1/source-updates/check   (Administrator)
```

Yang dilakukan endpoint, berurutan:

1. Baca `INSTALLED_VERSION.json` di root instalasi. Kalau file belum
   ada (instalasi lama), `installed_commit` adalah `null` — bukan
   asumsi, dan itu dilaporkan apa adanya.
2. Cari checkout source, urutannya:
   `ZAGENT_SOURCE_ROOT` → `data/config/source-checkout.json`
   (`{"source_root": "..."}`) → path terdokumentasi
   `D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform`.
   Checkout hanya dihitung kalau ada folder `.git`. Kalau tidak ada,
   endpoint gagal dengan `SOURCE_NOT_FOUND` (fail closed).
3. `git fetch origin`, lalu `git rev-parse HEAD`,
   `git rev-parse origin/zagent-v1`, `git rev-list --count
   HEAD..origin/zagent-v1`, `git diff --name-only
   HEAD...origin/zagent-v1`, dan `git log --oneline -50
   HEAD..origin/zagent-v1`. Tidak ada pull, tidak ada tulis.

Jawabannya berisi `installed_commit`, `source_head`,
`latest_commit`, `behind_count`, `update_available`,
`changed_files`, dan `commits`. Tombol **Update &amp; Install**
hanya aktif kalau `update_available` benar.

### 2. Update & Install — hanya bila diklik

```
POST /api/management/v1/source-updates/apply   (Administrator, CSRF, rate limit "commands")
{ "updateId": "src-xxxxxxxx", "expectedLatestCommit": "<40 hex>" }
```

Gate sebelum worker di-spawn (semua gagal = tidak ada yang dijalankan):

- `updateId` cocok regex `[A-Za-z0-9_-]{8,60}`, commit cocok 40 hex.
- Checkout source ditemukan, dan file worker, Python runtime,
  `Zagent.Core.exe`, `Zagent.Launcher.exe`, `payload-manifest.json`
  ada; belum ada hasil/backup untuk `updateId` itu.
- `git fetch` ulang dan `origin/zagent-v1` **masih sama** dengan
  commit yang disetujui. Kalau sudah berubah, gagal dengan
  `SOURCE_LATEST_CHANGED` — pemilik harus check lagi.
- Tidak ada job aktif (`monitoring.snapshot` — pola yang sama dengan
  core-updates). Kalau ada, gagal dengan `SOURCE_UPDATE_ACTIVE_JOBS`.

Kalau lolos, Core men-spawn worker `maintenance/source_update.py`
sebagai proses Python independen, lalu Core shutdown. Status bisa
di-poll lewat:

```
GET /api/management/v1/source-updates/{id}   (Administrator)
```

Isi journal-nya ada di `data/source-updates/results/<id>.json`.

### 3. Worker — `maintenance/source_update.py`

Worker melakukan ini, berurutan, dan satu langkah gagal berarti
berhenti dan **tidak deploy**:

1. `git fetch` + verifikasi head, `git status` harus bersih,
   `git pull --ff-only origin zagent-v1`, verifikasi HEAD sama
   dengan commit yang disetujui.
2. Tes Router: `python -m unittest discover -s tests -v` di
   `agents/tunnel/engine` (Python runtime Tunnel dulu, lalu PATH).
   Tanpa `-t .`: `tests/` tidak punya `__init__.py`, jadi top-level
   discovery harus folder `tests` sendiri; yang membuat impor `router`
   bekerja adalah `PYTHONPATH` ke `agents/tunnel/engine`. Dengan
   `-t .` discovery gagal dengan "Start directory is not importable".
3. `Invoke-WindowsValidation.ps1 -RunHarnesses` dengan EvidenceRoot
   baru di TEMP.
4. `Publish-Core.ps1`, `Publish-Launcher.ps1`, `Publish-Setup.ps1`
   ke PublishRoot baru di TEMP; ketiga exe harus ada.
5. Tunggu Core keluar (tanpa force-kill), lalu
   `Deploy-ZagentMultiPlatform.ps1 -InstalledCommit <commit>`
   — backup di luar instalasi, salin payload, verifikasi SHA256.
6. Verifikasi `INSTALLED_VERSION.json` (commit + hash manifest)
   dan hash ketiga exe, restart lewat `Zagent.Launcher.exe`,
   health-check dashboard.

Kalau langkah 1–4 gagal, belum ada file yang berubah: worker
menunggu Core keluar lalu me-restart payload lama dan mencatat
`failed_restarted`. Kalau deploy/verifikasi gagal setelah penyalinan,
worker mengembalikan file dari backup Deploy dan me-restart payload
lama (`rolled_back`); kalau rollback pun gagal, statusnya
`manual_recovery_required` — jangan klaim sukses.

### 4. `INSTALLED_VERSION.json`

`Deploy-ZagentMultiPlatform.ps1` mendapat parameter opsional
`-InstalledCommit`. Bila diisi (40 hex), setelah salin + verifikasi
berhasil script menulis file ini di root instalasi:

```json
{
  "installed_commit": "<40 hex>",
  "installed_at": "<UTC ISO>",
  "payload_manifest_sha256": "<sha256 payload-manifest.json>",
  "suite_version": "1.0.0"
}
```

Catatan jujur: `Deploy` tidak memperbarui `payload-manifest.json`
(manifest itu ditulis oleh `Build-ProductionPayload.ps1` saat staging
payload, bukan saat deploy). Jadi hash manifest yang tercatat adalah
hash manifest yang ada di instalasi setelah deploy — bukan hash
manifest dari payload baru. `Build-ProductionPayload.ps1` sengaja
**tidak** diubah untuk menulis file ini: output-nya adalah staging
payload, bukan instalasi, jadi ia tidak tahu commit terinstal mana
yang akan dipakai. Yang menulis `INSTALLED_VERSION.json` adalah
langkah deploy/instalasi, bukan langkah build.

## UI dashboard

- Nav baru **Updates** di `Index.cshtml`, section `#updates` dengan
  tombol **Check for updates** dan **Update &amp; Install**
  (disabled sampai check menunjukkan update tersedia), plus area
  status dan hasil.
- `dashboard.js` memakai pola `request` / `mutate` (fetch +
  `X-CSRF-TOKEN`) yang sudah ada. Halaman Updates **tidak** di-poll
  tiap 3 detik seperti halaman lain — check menjalankan `git fetch`
  dan tidak boleh berulang otomatis. Setelah apply diterima, UI
  mem-poll hasil sebentar; putusnya koneksi saat Core shutdown adalah
  hal yang diharapkan, bukan kegagalan, dan apply **tidak** dikirim
  ulang otomatis.

## Yang TIDAK dilakukan fitur ini

- Tidak auto-update. Tidak ada yang berjalan tanpa klik pemilik.
- Tidak menyentuh `data/` atau config, kecuali journal hasil di
  `data/source-updates/` dan `INSTALLED_VERSION.json` di root
  instalasi. Kredensial, TLS, dan enrollment tidak disentuh.
- Tidak menggantikan `core-updates` untuk `Zagent.Core.exe`.
- Tidak menghapus backup lama dan tidak membersihkan instalasi.
- Tidak commit/push ke GitHub.

## Urutan setelah fitur ini

1. Jalankan di Windows: tes Router, validasi Windows + harness,
   publish, dan deploy dari source terbaru (atau instalasi baru
   yang bersih, sesuai rencana pemilik).
2. Instalasi baru harus berisi tombol ini, dan
   `INSTALLED_VERSION.json` harus terisi oleh langkah deploy.
3. Uji tombol: **Check for updates** di instalasi baru harus
   melaporkan "sudah terbaru" (`behind_count` 0,
   `update_available` false). Baru setelah itu, uji alur update
   dengan satu commit kecil di `zagent-v1` dan pastikan tombol
   **Update &amp; Install** menerapkan commit itu lalu dashboard
   kembali hidup dengan commit baru.
