# Auto-deploy Windows dengan GitHub Actions + self-hosted runner

Dokumen ini menjelaskan cara memasang runner GitHub Actions di mesin Windows
pemilik, supaya setiap push ke branch `zagent-v1` otomatis diuji, di-build,
dan di-deploy ke instalasi Zagent Multi Platform — tanpa deploy manual lagi.

Workflow-nya ada di `.github/workflows/deploy-windows.yml`. Deploy-nya
dijalankan oleh `packaging/scripts/Deploy-ZagentMultiPlatform.ps1`.

> **Status produk tetap SOURCE INTEGRATION, NOT ACCEPTED**
> (lihat `docs/RELEASE-V1.md`). Workflow ini men-deploy build sumber yang
> lolos tes/build, bukan rilis yang sudah diterima. Signing/trust masih
> menjadi release blocker: jangan mempromosikan build unsigned sebagai
> rilis signed/publik.

## Alur otomatisnya

1. Tuan push ke `zagent-v1` (atau jalankan manual lewat `workflow_dispatch`).
2. GitHub memberi tahu runner di mesin Windows Tuan.
3. Runner menjalankan, berurutan:
   - checkout kode `zagent-v1`;
   - tes unit Python Router (`python -m unittest discover` di
     `agents/tunnel/engine`);
   - `Invoke-WindowsValidation.ps1 -RunHarnesses` (build semua project
     .NET + harness), bukti disimpan sebagai artifact;
   - `Publish-Core.ps1`, `Publish-Launcher.ps1`, `Publish-Setup.ps1`;
   - `Deploy-ZagentMultiPlatform.ps1` — backup, salin payload, verifikasi
     SHA256, lalu (kalau dikonfigurasi) start Core lagi dan cek dashboard.
4. Kalau ada langkah yang gagal, workflow berhenti dan **tidak** deploy.
   Kalau gagal setelah penyalinan tapi sebelum Core start, script deploy
   mengembalikan file lama dari backup.

Yang **tidak** otomatis: langkah payload penuh
(`Build-ProductionPayload.ps1` + `Build-SingleExeBundle.ps1`) sengaja
dimatikan di workflow — langkah itu butuh input runtime eksternal di bawah
`packaging\runtime` yang belum tentu ada di runner baru. Lihat TODO di
workflow; aktifkan hanya setelah input itu ada dan langkahnya pernah
dijalankan sekali secara manual di mesin ini.

## Prasyarat

- Windows 10/11, sesi interaktif pemilik (bukan Session0 service — repo
  menyatakan tidak ada service Session0 sebagai default, dan ArcMap /
  Desktop / dashboard butuh sesi interaktif).
- Git, PowerShell (workflow memakai `pwsh`), .NET SDK **10.0.401**
  sesuai `global.json` (script build menolak SDK yang tidak cocok).
- Python agent 3.11 dengan dependensi
  `agents/tunnel/engine/requirements.txt` terpasang, tersedia di PATH
  sebagai `python`.
- Instalasi Zagent yang sudah ada di
  `D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform`, dengan
  `data\config\dashboard.json` (atau `dev\data\config\dashboard.json`).
- Source checkout di `D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform`
  — runner tidak memakai checkout ini; runner checkout sendiri ke folder
  kerjanya dari GitHub.

## Langkah 1 — Buat runner di GitHub

1. Buka repo di GitHub → **Settings → Actions → Runners → New self-hosted
   runner → Windows**.
2. Salin **token registrasi** yang ditampilkan. Token ini hanya ditampilkan
   sekali, dan hanya berlaku sebentar.
3. **Jangan pernah menempel token itu di chat, di file, atau di commit.**
   Token hanya dipakai sekali saat menjalankan script instalasi di bawah,
   di sesi interaktif Tuan sendiri.

## Langkah 2 — Pasang runner di Windows

Di PowerShell, dari checkout sumber (atau dari mana saja, script ini tidak
bergantung pada checkout):

```powershell
.\packaging\scripts\Install-SelfHostedRunner.ps1 -Token '<token-dari-GitHub>'
```

Script ini mengunduh runner terbaru dari
`github.com/actions/runner/releases`, mengekstraknya ke
`%LOCALAPPDATA%\Zagent-Runner` (default), lalu mendaftarkannya dengan
label `windows,zagent`. Script ini **tidak** menyimpan token ke file atau
log, dan **tidak** memulai runner.

## Langkah 3 — Jalankan runner secara interaktif

```powershell
cd $env:LOCALAPPDATA\Zagent-Runner
.\run.cmd
```

Biarkan jendela itu terbuka selama Tuan ingin auto-deploy aktif.
Runner harus berjalan sebagai pemilik, di sesi interaktif — jangan
memasangnya sebagai Windows service.

## Langkah 4 — (Opsional) Variabel repo

Di GitHub → repo → **Settings → Secrets and variables → Actions →
Variables**:

| Variabel | Wajib? | Isi |
|---|---|---|
| `ZAGENT_INSTALL_ROOT` | Tidak | Path instalasi; default `D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform` |
| `ZAGENT_DOTNET_ROOT` | Tidak | Folder berisi `dotnet.exe` portable/SDK (mis. `C:\Program Files\dotnet`). Kalau tidak diisi, deploy hanya menyalin + memverifikasi, lalu berhenti dan meminta Tuan start Core via dashboard. Kalau diisi, workflow memakai `Start-OwnerCore.ps1` untuk start Core lagi lalu cek dashboard. |

## Cara menguji (lakukan ini dulu, sebelum mengandalkan push)

1. Pastikan runner berjalan (`.\run.cmd`, status Idle di GitHub →
   Settings → Actions → Runners).
2. Di GitHub → **Actions → Deploy Windows (self-hosted) → Run workflow**,
   pilih branch `zagent-v1`, jalankan.
3. Tonton run-nya di tab Actions. Unduh artifact
   `windows-validation-<sha>` untuk melihat log build/harness.
4. Kalau run pertama gagal di langkah tes Router, itu **sengaja**: gate
   itu memang harus hijau sebelum deploy. Perbaiki tesnya dulu, jangan
   mematikan gate-nya.
5. Alternatif: push perubahan kecil hanya-dokumen (mis. edit file `.md`)
   ke `zagent-v1` dan lihat workflow jalan otomatis.

Catatan penting soal stop/start: **tidak ada perintah stop otomatis** di
repo ini. Sebelum deploy, Core/Tunnel harus sudah berhenti. Script deploy
memeriksa proses `Zagent.Core` / `Zagent.Tunnel`: kalau masih berjalan,
deploy gagal dengan pesan agar Tuan menghentikannya lewat dashboard
https://localhost:19444 (#agents → stop system.tunnel / Core).
Script **tidak pernah** memakai `Stop-Process`. Jadi untuk run pertama,
hentikan Core/Tunnel lewat dashboard dulu, baru jalankan workflow.

## Cara menghentikan / menjeda auto-deploy

- **Jeda sementara:** tutup jendela `run.cmd`, atau hentikan proses
  runner. Deploy berhenti, tapi **Zagent Core tetap berjalan** — runner
  dan Core adalah dua hal yang berbeda.
- **Matikan workflow:** GitHub → Actions → Deploy Windows (self-hosted)
  → Disable workflow.
- **Hapus runner:** GitHub → Settings → Actions → Runners → hapus
  runner, lalu hapus folder `%LOCALAPPDATA%\Zagent-Runner`.

## Peringatan keamanan

- Siapa pun yang bisa push ke `zagent-v1` bisa menjalankan kode apa pun
  di mesin Windows ini lewat runner. Jaga akses push hanya untuk pemilik,
  dan pertimbangkan branch protection di `zagent-v1` (mis. wajib pull
  request / review) kalau repo ini nanti dipakai bersama orang lain.
- Jangan menambahkan runner ini ke repo lain.
- Token registrasi hanya dipakai sekali saat instalasi; kalau bocor,
  buat token baru dan hapus runner lama.
- Deploy otomatis tetap memakai backup + verifikasi SHA256 + rollback
  untuk kegagalan sebelum Core start. Kalau dashboard tidak merespons
  setelah Core start dengan payload baru, **jangan** mengembalikan file
  secara otomatis selagi Core berjalan — hentikan Core lewat dashboard,
  kembalikan file dari folder backup (jalurnya tercetak di log run),
  lalu start Core lagi.
