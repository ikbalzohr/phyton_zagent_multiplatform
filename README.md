> **README utama repo.** Dokumen ini adalah panduan fresh install terbaru (1 laptop, 1 Zagent, 1 orang, 1 user).
> Arsitektur target dan aturan kerja tetap ada di [docs/ARCHITECTURE_TARGET.md](docs/ARCHITECTURE_TARGET.md), [docs/WORKING_AGREEMENT.md](docs/WORKING_AGREEMENT.md), dan status rilis di [docs/RELEASE-V1.md](docs/RELEASE-V1.md). README sebelumnya masih tersimpan di riwayat git.

# Panduan Fresh Install Zagent Multi Platform di Laptop Baru

Disusun 2026-12-11 dari README dan dokumen repo `ikbalzohr/phyton_zagent_multiplatform` (branch `zagent-v1`, HEAD `4cc2a73`). Bahasa Indonesia; nama file, path, URL, dan perintah dipertahankan apa adanya.

## Model yang dipakai: 1 laptop, 1 Zagent, 1 orang, 1 user

Setiap orang memasang Zagent di laptopnya sendiri, dengan user-nya sendiri. Bukan banyak orang memakai satu laptop.

Yang **dipakai bersama** (pusat): repo GitHub (source), realm Keycloak `zagent` di VPS (penyedia identitas), dan akun/domain Cloudflare.

Yang **milik tiap orang sendiri**: laptop Windows, instalasi Zagent, dashboard + sertifikat, tunnel + hostname MCP, user Keycloak, owner grant di Router-nya sendiri, login AI client-nya sendiri, dan profil/workspace Files-nya sendiri. Tidak ada yang berbagi file atau akun pemilik lain.

## Apakah kode di GitHub sudah mumpuni untuk digunakan?

**Ya, untuk dipakai pemilik sendiri — dengan catatan.** Jalur fresh install ini sudah terbukti di mesin referensi: fresh install selesai 2026-12-04, health stage-3 lolos 2026-12-06 (10 acceptance gate). Keadaan 2026-12-11: Core terpasang di commit `73539b0` (transfer file Fase 1 + 2), Web sudah pairing dan terverifikasi live, kursor takeover-only terverifikasi live, dan perbaikan orphan recovery (`zagent_task_recover`) sudah masuk di commit `4cc2a73`.

Tapi status repo masih **`SOURCE INTEGRATION, NOT ACCEPTED`** (README + `docs/RELEASE-V1.md`). Full client/live/installer acceptance masih butuh bukti terpisah, dan signing/trust masih menjadi release blocker. Jadi ini **bukan rilis final yang sudah diterima** — ini kode yang terbukti jalan di mesin pemilik, dengan panduan ini dan beberapa perbaikan manual yang mungkin diperlukan. Ekspektasi yang benar: **bisa jalan, dengan 1–2 hari verifikasi.**

Ada tiga hal yang membuat laptop baru tidak bisa plug-and-play:

1. Banyak hal terikat ke mesin referensi dan tidak ada di repo: sertifikat CurrentUser, DPAPI vault, `data/config`, kredensial tunnel, owner grant Keycloak (dibuat dari token `sub` pemilik — harus di-enroll ulang untuk mesin/principal baru), pairing extension Chrome, lisensi ArcMap.
2. Ada celah yang sudah terbukti di lapangan: update dashboard tidak menyalin Web engine dist (harus salin manual), update dashboard juga tidak menyalin file Python Router/Files (kemungkinan perlu salin manual + restart), dan 2026-12-10 malam seluruh jalur MCP sempat 502 karena tugas macet.
3. Input eksternal tertentu tidak ada di checkout source (lihat Prasyarat) — input hilang = BLOCKED, bukan sukses palsu.

---

## Prasyarat laptop baru

- Windows 10/11, sesi interaktif pemilik (bukan service Session0 — ArcMap, Desktop, dan dashboard butuh sesi interaktif).
- Akun Windows pemilik. Instalasi terikat ke pengguna ini: sertifikat CurrentUser, DPAPI, dan owner grant.
- Git, PowerShell (`pwsh`).
- .NET SDK **10.0.401** sesuai `global.json` (script build menolak SDK yang tidak cocok).
- Node/npm sesuai `agents/web/engine/package.json` + lock file.
- Python 3.11 modern, terpisah per agent (Files/Tunnel/ArcMap). Jangan sentuh interpreter ArcGIS Python 2.7.
- Google Chrome (eksternal, untuk extension Zagent Web).
- ArcMap Desktop + Python 2.7 + ArcPy + lisensi yang sah — hanya kalau butuh ArcMap. Tanpa ini, ArcMap tidak jalan.
- QGIS 3.44.2 + plugin server (hanya kalau butuh QGIS; saat ini QGIS ditunda karena plugin server `127.0.0.1:9876` tidak jalan).
- Koneksi internet ke GitHub, Cloudflare, dan VPS Keycloak.

Yang **tidak** ada di checkout source saja (menurut `docs/TOOLCHAIN_REQUIREMENTS.md` dan `docs/RELEASE-V1.md`):

- Resolved hash lock Windows + wheelhouse untuk Files/Tunnel/ArcMap (`files.requirements.lock`, `tunnel.requirements.lock`, `arcmap.requirements.lock`).
- Arsip baseline Python/Node ber-hash, transport executable + provenance/digest/license, FFmpeg helper.
- AddIn ArcMap lengkap (`Install/zagent_arcmap_addin.py` + dependencies).
- Signing identity/tool + verifikasi trust-chain sebelum Setup dieksekusi.

Kalau salah satu di atas belum ada di laptop baru, ambil dulu dari mesin referensi / arsip yang sudah terverifikasi — jangan memalsukan lock atau menggabung environment modern dengan ArcGIS Python 2.7.

---

## Tahap 0 — Ambil source

```powershell
git clone https://github.com/ikbalzohr/phyton_zagent_multiplatform.git D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform
cd D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform
git checkout zagent-v1
git log --oneline -3
```

Baca dulu: `README.md`, `docs/TOOLCHAIN_REQUIREMENTS.md`, `docs/RELEASE-V1.md`, `docs/WORKING_AGREEMENT.md`.

---

## Tahap 1 — Validasi dan build (di Windows, dari source root)

Siapkan satu folder evidence **baru di luar source**, misalnya `D:\3-Ikbalzohr\Agent\evidence-fresh-20261211`.

```powershell
& .\packaging\scripts\Invoke-WindowsValidation.ps1 -Dotnet 'dotnet' -EvidenceRoot D:\3-Ikbalzohr\Agent\evidence-fresh-20261211 -RunHarnesses
```

Script ini menginventarisasi semua `.csproj`, build TestChild dulu, build project satu per satu, dan menjalankan console harness. Hasil subset bukan full acceptance; SKIP/BLOCKED yang tidak terduga adalah error.

Lalu build runtime portable (butuh `-CacheRoot`, `-BootstrapPython`, `-LockRoot`, `-Wheelhouse` yang sudah disiapkan di prasyarat):

```powershell
& .\packaging\scripts\Build-PortableRuntimes.ps1 -CacheRoot <archive-cache> -BootstrapPython <python.exe> -LockRoot <resolved-lock-directory> -Wheelhouse <verified-wheelhouse>
```

Lalu publish:

```powershell
& .\packaging\scripts\Publish-Core.ps1 -Dotnet 'dotnet'
& .\packaging\scripts\Publish-Launcher.ps1 -Dotnet 'dotnet'
& .\packaging\scripts\Publish-Setup.ps1 -Dotnet 'dotnet'
& .\packaging\scripts\Publish-Bundle.ps1 -Dotnet 'dotnet'
```

Hanya `Publish-Core.ps1` yang mem-publish Core dan Web Dashboard. Output publish Core harus ditransfer lengkap (Razor + wwwroot), bukan hanya `Zagent.Core.exe`.

Terakhir, payload dan bundle (staging harus folder kosong yang baru):

```powershell
& .\packaging\scripts\Build-ProductionPayload.ps1 -OutputRoot <fresh-staging>
& .\packaging\scripts\Build-SingleExeBundle.ps1 -PayloadRoot <fresh-staging> -OutputFile <fresh-bundle>
```

Catatan: `Build-ProductionPayload.ps1` tetap menjalankan known-bug + Chrome consent gates, dan mengecualikan tests/probes/docs dari engine yang dicopy. `Build-SingleExeBundle.ps1` memverifikasi hash/count/path dan menolak file extra yang tidak dideklarasikan.

---

## Tahap 2 — Install

Jalankan Setup/Bundle hasil build ke folder instalasi baru, misalnya `D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform`. Installer memakai engine backup/stage/hash/reconcile yang ada. Jangan install dua produk Zagent sekaligus untuk rollback; dan jangan pakai executable lama ke data baru.

Fresh install sengaja berstatus **NOT_CONFIGURED** sampai sertifikat TLS CurrentUser dan direktori private owner diprovision. Itu Tahap 3.

---

## Tahap 3 — First run: provisioning dashboard (interaktif, sekali saja)

Dari console Windows pemilik (interaktif, bukan remote non-interaktif), di folder instalasi:

```powershell
.\FirstRun-ZagentMultiPlatform.ps1
```

Yang terjadi:

1. Script memeriksa `data\config\dashboard.json` — kalau sudah ada, tidak ada perubahan.
2. Pemilik mengetik `YES` untuk menyetujui pembuatan dan trust sertifikat localhost **satu kali**. Ini mengubah CurrentUser certificate trust store, **bukan** trust machine-wide.
3. `setup\Provision-WindowsDashboard.ps1` mengikat Dashboard ke identitas pengguna Windows interaktif, tanpa username/password browser. WorkspaceId `zagent-mp-test`, DashboardUrl `https://localhost:19444/`.
4. Kalau ada, `setup\Install-ArcMapIntegration.ps1` menyiapkan Add-In ArcMap Multi Platform untuk startup otomatis.

Setelah ini, buka dashboard `https://localhost:19444`. Management remote default OFF. Menutup browser tidak menghentikan Core.

Verifikasi lokal yang harus hijau sebelum lanjut:

- Dashboard terbuka lewat HTTPS loopback tanpa error sertifikat.
- Core berjalan (satu lifecycle owner per user).
- Router di `127.0.0.3:19110` merespons (alamat Router di mesin referensi).
- `Zagent.Core.exe`, `Zagent.Launcher.exe`, `agents/tunnel/engine/router/server.py` ada di folder instalasi.
- Health/stage-3 lolos seperti yang pernah dicapai 2026-12-06 (10 acceptance gate).

---

## Tahap 4 — Cloudflare Tunnel + domain publik

**Jujur: bagian ini tidak ada langkah detailnya di README repo.** Pencarian kode repo untuk `cloudflared` menghasilkan nol. Yang diketahui dari instalasi yang sudah berjalan:

- Host MCP publik: `https://zagent.ikbalzohr.web.id/mcp`.
- Host ini berada di belakang Cloudflare Tunnel, dan request Python tanpa User-Agent yang dikenal diblokir Cloudflare (error 1010) — klien harus mengirim User-Agent yang dikenal.
- Konfigurasi tunnel di mesin referensi ada di `data\tunnel\config\tunnel.json` (file ini berisi kredensial — jangan disalin mentah ke chat atau commit).

Langkah yang harus dilakukan (di luar repo, perlu verifikasi di mesin baru):

1. Di akun Cloudflare pemilik domain: buat tunnel baru untuk laptop baru.
2. Pasang `cloudflared` di laptop baru dan jalankan tunnel itu, mengarah ke endpoint MCP lokal (Router/Core) di laptop baru.
3. Arahkan DNS subdomain ke tunnel tersebut. **Satu hostname hanya bisa dilayani satu tunnel aktif** — tiap laptop butuh subdomain sendiri (misalnya `zagent-nama.ikbalzohr.web.id`), bukan memakai hostname laptop lain.
4. Uji dari internet: `GET https://<host>/.well-known/oauth-protected-resource/mcp` harus HTTP 200 dengan `resource` dan `authorization_servers` yang benar; `POST /mcp` tanpa bearer harus HTTP 401 dengan `WWW-Authenticate`.

---

## Tahap 5 — Keycloak (VPS, sudah berjalan — tidak perlu install ulang)

Keycloak sudah berjalan di VPS dan **tidak perlu dipasang ulang** untuk laptop baru. Yang harus dilakukan adalah pendaftaran/enrollment untuk instalasi baru:

- Issuer: `https://vmi3669591.contaboserver.net/realms/zagent` (Keycloak 26.8.1, fitur `cimd,resource-indicators`, HTTPS + PostgreSQL).
- Realm: `zagent`. Dynamic Client Registration anonim **tetap ditutup** (`registrationAllowed: false`) — jangan dibuka.
- Klien pre-registered public PKCE S256 (tanpa secret) yang sudah ada: `muse-zagent-mp` (Muse), `chatgpt-zagent-mp` (ChatGPT), `hermes-zagent` (Hermes). Claude memakai CIMD dengan satu client policy untuk `claude.ai`.
- Buatkan **1 user Keycloak per orang** (oleh admin; registrasi ditutup, tidak bisa daftar sendiri).
- Redirect URI tiap klien harus persis seperti yang terdaftar (Muse: `https://agent.meta.ai/api/hatch/oauth/callback`; ChatGPT: `https://chatgpt.com/connector_platform_oauth_redirect`).
- Parameter `resource` **wajib** menyertai authorize dan token request; token harus punya `aud` persis hostname MCP instalasi itu.
- Access token 300 detik, refresh rotation aktif (`refreshTokenMaxReuse=0`), SSO online maksimal 8 jam / idle 30 menit. Minta scope `offline_access` supaya sesi bertahan (offline idle 30 hari, tanpa batas umur maksimal) — terbukti bekerja: sesi Muse dari 2026-12-04 masih hidup 2026-12-10.
- **Owner grant: ini langkah yang paling mudah terlewat.** Router memvalidasi introspection (`active/iss/sub/exp/nbf/aud/scope`) **dan** grant per-owner yang terpisah. Token/klien saja tidak memberi grant; grant yang hilang/dicabut menolak semua tool. Grant diturunkan dari `sub` token akses yang sebenarnya, di konfigurasi Router privat yang dikelola Core — jangan menebak atau menyalin grant instalasi lain. Untuk laptop baru, buat owner grant baru untuk principal baru itu.
- Uji kesiapan tanpa kredensial:

```bash
python3 packaging/oauth/check_mcp_readiness.py "https://<mcp-host>/mcp" "https://<issuer-host>/realms/zagent"
```

Harus: metadata GET 200, OIDC discovery PKCE S256, dan POST initialize tanpa auth = HTTP 401.

---

## Tahap 6 — Hubungkan keempat klien (Muse, ChatGPT, Hermes, Claude)

Keempatnya memakai server MCP Multi Platform yang sama — satu desain untuk semua. Yang berbeda hanya sisi klien.

- **Muse (Jarvis):** OAuth dengan klien `muse-zagent-mp`, scope `files:read files:write files:execute web:control arcmap:inspect arcmap:execute offline_access`, resource `https://<mcp-host>/mcp`. Verifikasi: `zagent_access_status` ok, 6 scope tool.
- **ChatGPT:** dua jalur — Production (tunnel OpenAI, jangan disentuh) dan Multi Platform (Cloudflare + Keycloak, klien `chatgpt-zagent-mp`). Mulai dari `files:read` + satu tool read-only.
- **Hermes:** klien `hermes-zagent` (atau CIMD via dokumen `nousresearch.github.io`).
- **Claude:** CIMD, satu policy untuk `claude.ai` (Code + Desktop).

Urutan uji untuk tiap klien: browser consent → callback `iss/state` → PKCE S256 → resource di authorize dan token → refresh rotation → introspection token → `tools/list` → satu tool read-only.

---

## Tahap 7 — Extension Chrome + pairing Web

1. Pasang extension dari folder instalasi baru (`agents\web\engine\extension`) — **jangan** load dari checkout source (konfigurasi bridge-nya basi).
2. Extension Multi Platform bernama **"Zagent Multi Platform Bridge"** — bedakan dari Production ("Zagent Chrome Bridge").
3. Pairing di dashboard `https://localhost:19444` (#agents): pilih profil Chrome yang benar, setujui di popup extension.
4. Verifikasi: `web_ping` berhasil, `web_screenshot` menghasilkan file PNG asli di `data\web\artifacts\screenshots\`.

Catatan yang terbukti: update dashboard **tidak** menyalin Web engine dist — harus disalin manual dari checkout yang sudah di-build (ambil backup tiap kali). Hal yang sama berlaku untuk file Python Router/Files.

---

## Tahap 8 — ArcMap dan QGIS (opsional)

- **ArcMap:** butuh ArcMap Desktop + lisensi sah di laptop baru. Add-In disiapkan `Install-ArcMapIntegration.ps1` di Tahap 3. Dua mode: headless (tanpa buka MXD) dan edit MXD aktif.
- **QGIS:** butuh QGIS 3.44.2 + plugin server jalan di `127.0.0.1:9876`. Di mesin referensi ini masih gagal dan ditunda — jangan anggap otomatis jalan di laptop baru.

---

## Tahap 9 — Transfer file

Sejak commit `f3de49c` (Fase 1) dan `73539b0` (Fase 2), Zagent punya transfer file biner untuk keempat harness agent: `files_write_bytes_b64` + chunked upload (init/append/finalize/abort, verifikasi SHA-256), `files_read_bytes_b64` dengan offset/length, dan tautan unduh/unggah bertanda tangan (token HMAC-SHA256, 15 menit, sekali pakai). Batas Cloudflare Free/Pro: upload dibatasi 100 MB per request (HTTP 413 di atas itu); download tidak kena batas ini.

---

## Tahap 10 — Auto-deploy (opsional, setelah instalasi stabil)

Supaya push ke `zagent-v1` otomatis ter-deploy (lihat `docs/SELF_HOSTED_RUNNER_WINDOWS.md`):

1. GitHub → repo → Settings → Actions → Runners → New self-hosted runner → Windows; salin token registrasi (sekali tampil, jangan ditempel di chat/file/commit).
2. Di PowerShell laptop baru: `.\packaging\scripts\Install-SelfHostedRunner.ps1 -Token '<token>'` (mengunduh runner ke `%LOCALAPPDATA%\Zagent-Runner`, label `windows,zagent`, tidak menyimpan token).
3. Jalankan interaktif: `cd $env:LOCALAPPDATA\Zagent-Runner; .\run.cmd` — biarkan jendela terbuka; jangan pasang sebagai Windows service.
4. Uji dulu lewat Actions → Deploy Windows (self-hosted) → Run workflow sebelum mengandalkan push.
5. Catatan: sebelum deploy, Core/Tunnel harus sudah berhenti lewat dashboard — script deploy tidak pernah `Stop-Process`.

---

## Daftar masalah yang sudah diketahui (jangan kaget kalau muncul lagi)

- Update dashboard tidak menyalin Web engine dist dan file Python Router/Files — salin manual + restart service terkait.
- `dotnet build` di sesi PowerShell Zagent gagal di NuGet restore ("Value cannot be null (Parameter 'path1')") — validasi Windows di environment yang benar yang akan memverifikasi fail-closed.
- Perintah `& git` / `& dotnet` langsung di PowerShell Zagent tidak andal — pakai `Start-Process` dengan redirect output dan baca file hasilnya.
- Tugas macet (orphan) bisa memblokir alat Web dan eksekusi PowerShell; pada 2026-12-10 malam seluruh MCP sempat 502. Sejak commit `4cc2a73`, tool `zagent_task_recover` (plan/apply) tersedia untuk membersihkan stale Files writers — halaman Jobs di dashboard sendiri hanya menawarkan "Request cancel" yang kooperatif, bukan bukti rollback.
- Zagent Files berorientasi teks: `files_read` gagal pada PDF biner; `files_write` tidak bisa mengedit PDF biner; `files_read_bytes_b64` yang bekerja (dan sejak Fase 1 ada `files_write_bytes_b64`).
- Cloudflare Free/Pro membatasi upload 100 MB per request (HTTP 413 di atas itu) — berlaku untuk upload lewat signed link; download tidak kena batas ini.
- Jangan pernah me-restart Files engine dari dalam task PowerShell Files itu sendiri — menghentikannya akan membuat task itu orphan; pakai restart lewat dashboard.

---

## Checklist akhir (semua harus hijau)

- [ ] Dashboard `https://localhost:19444` terbuka, Core berjalan.
- [ ] `GET /.well-known/oauth-protected-resource/mcp` = 200; `POST /mcp` tanpa bearer = 401.
- [ ] OIDC discovery 200, PKCE S256, `iss` cocok.
- [ ] Owner grant aktif untuk principal baru.
- [ ] Keempat klien: `tools/list` + satu tool read-only berhasil.
- [ ] `web_ping` + `web_screenshot` berhasil; pairing profil Chrome.
- [ ] `files_write_bytes_b64` round-trip biner berhasil (kalau butuh transfer file).
- [ ] Health/stage-3 lolos; tidak ada orphan yang memblokir (`zagent_task_recover` tersedia bila perlu).
- [ ] (Opsional) Runner self-hosted jalan, satu workflow manual hijau.
