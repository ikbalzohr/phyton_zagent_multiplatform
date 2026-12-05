# Provisioning OAuth Otomatis Setelah Fresh Install

`packaging/scripts/Provision-OwnerOAuth.ps1` mem-provision ulang OAuth ChatGPT
untuk instalasi Zagent Multi Platform yang baru dalam **satu perintah**.
Skrip ini menggantikan prompt manual 10 langkah (baca identitas, hitung
principal, buat paket RSA dengan tangan, impor, adaptasi skrip lama, tulis
`tunnel.json`, aktivasi, verifikasi).

## Masalah yang diselesaikan

Fresh install menghapus seluruh folder `data/`, sehingga hilang:

- `resource_server` (+ `tool_policy`) di `data/tunnel/config/tunnel.json`,
- kredensial introspection DPAPI (`data/config/oauth-introspection.dpapi.json`),
- grant ChatGPT (principal, scopes, tools, `files_resource`).

Akibatnya Router menjawab `/mcp` dengan HTTP 503 `NOT_CONFIGURED`.
Jalur fresh install (`Build-ProductionPayload` → `Setup` → `FirstRun`) tidak
pernah menyentuh OAuth, dan skrip lama `Configure-OwnerOAuth.ps1` tidak bisa
dipakai untuk instalasi baru: ia meng-hardcode identitas instalasi lama,
`workspace-local`, dan Core Debug dari source checkout. Skrip baru ini
membaca semua identitas dari instalasi yang baru dan membangun sendiri paket
RSA yang dibutuhkan `OAuthIntrospectionCredentialStore.Import` (tidak ada
skrip repo lain yang membuatnya).

## Yang dilakukan skrip

1. **Baca identitas baru** (read-only): `device_id`/`installation_id` dari
   `data/config/device_identity.json`, `WorkspaceId` dari
   `data/config/dashboard.json` (diharapkan `zagent-mp-test`, dipakai apa
   adanya — tidak di-hardcode), profil `appBridge` dari
   `data/files/config/profiles.json` (harus aktif, read-only, root
   `<InstallRoot>\workspace`). Menolak bila `tunnel.json` sudah punya
   `resource_server` — tidak pernah menimpa konfigurasi yang sudah ada.
2. **Hitung principal** dari `sub` asli dengan kode
   (`principal_v1_` + SHA256 dari JSON kompak `[issuer, sub]`), sama
   persis dengan `router/access.py`.
3. **Minta secret introspection** (64 hex) lewat prompt tersembunyi
   (`SecureString`) atau parameter; secret tidak pernah ditampilkan,
   dicatat di log, atau ditulis ke file.
4. **Temukan sertifikat dashboard** di `Cert:\CurrentUser\My` (dibuat
   FirstRun, RSA 3072-bit non-exportable) dan hitung `cert_sha256`-nya.
5. **Bangun paket RSA** (enkripsi OAEP-SHA256 atas secret dengan public key
   sertifikat) dan **impor** lewat `OAuthCredentialImport` resmi
   (`dotnet run --project ...`). File paket hanya berisi ciphertext dan
   dihapus setelah impor. Bila kredensial sudah ada, impor dilewati.
6. **Minta pemilik menghentikan Core** lewat dashboard (tidak pernah
   force-kill), verifikasi 0 proses Core, lalu **tulis `resource_server`
   + `tool_policy`** secara atomik (temp file + cek concurrent-change +
   `File.Replace` + backup `.bak` + read-back). Grant ditulis dalam
   keadaan **REVOKED** dulu.
7. **Aktivasi grant** (kecuali `-StageOnly`): verifikasi staged policy
   persis, lalu balik `revoked=false` (grant + `files_resource`),
   `expires_at` baru, `policy_revision` baru, tulis atomik + read-back.
8. **Minta pemilik me-restart Core**, lalu verifikasi: `/healthz` →
   `CONFIGURED`, `/.well-known/oauth-protected-resource/mcp` → 200,
   POST `/mcp` tanpa bearer → 401 + header `WWW-Authenticate`.

Nilai-nilai yang ditulis (dari konfigurasi live yang terverifikasi):

| Field | Nilai |
| --- | --- |
| `issuer` | `https://vmi3669591.contaboserver.net/realms/zagent` |
| `resource_uri` | `https://zagent.ikbalzohr.web.id/mcp` |
| `introspection_endpoint` | `<issuer>/protocol/openid-connect/token/introspect` |
| `introspection_client_id` | `zagent-resource-server` |
| `introspection_secret_env` | `ZAGENT_OAUTH_INTROSPECTION_SECRET` |
| `workspace_id` | dari `dashboard.json` |
| `scopes` / `tools` | `files:read` / `files_stat`, `files_read` |
| `files_resource` | `workspace:<workspace>:approved-repository`, `appBridge` |

## Prasyarat

- Konsol Windows interaktif milik pemilik instalasi (bukan service atau
  shell yang input-nya di-redirect).
- .NET SDK 10.0.401 (`dotnet` di PATH, atau lewat `-DotnetExe`).
- **Keycloak `sub` pemilik**: Keycloak Admin Console → realm `zagent` →
  Users → `ikbal` → ID. Ini BUKAN username atau email — harus ID user
  yang asli, karena principal dihitung darinya.
- **Secret introspection** (tepat 64 karakter hex lowercase): masih tersimpan
  di VPS (`/root/zagent-oauth-runtime/secrets/introspection_secret`) bila
  belum dirotasi; bila hilang, regenerate di Keycloak Admin Console →
  Clients → `zagent-resource-server` → Credentials. Jangan pernah
  menampilkan nilainya di chat, log, atau dokumen.
- Sertifikat dashboard di `Cert:\CurrentUser\My` (dibuat FirstRun).
- Source checkout untuk proyek `OAuthCredentialImport` (default: root repo
  di atas skrip ini).
- Core harus sedang jalan saat skrip dimulai (skrip yang akan meminta
  penghentian di langkah 7); Zagent Production tidak disentuh sama sekali.

## Contoh perintah

Jalankan dari `D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform\packaging\scripts`
(atau dengan path lengkap):

```powershell
.\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>'
```

Secret diminta lewat prompt tersembunyi. Variasi:

```powershell
# Bila ada lebih dari satu sertifikat dashboard, pilih lewat thumbprint (40 hex)
.\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -CertificateThumbprint '<40 hex>'

# Bila dotnet tidak ada di PATH
.\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -DotnetExe 'D:\3-Ikbalzohr\Agent\appBridge\toolchain\dotnet10\dotnet.exe'

# Hanya staging (grant REVOKED), tanpa aktivasi
.\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -StageOnly

# Lewati verifikasi pasca-restart (restart + verifikasi manual)
.\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -SkipVerify
```

## Output yang diharapkan

```
Step 1/10: reading installation identity...
  workspace: zagent-mp-test
  device_id: <GUID baru>
  installation_id: <GUID baru>
  appBridge profile: read-only, verified.
Step 2/10: computing principal...
  principal: principal_v1_<64 hex>
Step 3/10: reading introspection secret...
  secret format OK (64 hex). Value not printed.
Step 4/10: locating dashboard certificate...
  thumbprint: <40 hex>
  RSA key size: 3072 bits; cert_sha256 computed.
Step 5/10: building RSA package...
  package written (ciphertext only, no plaintext secret).
Step 6/10: importing DPAPI credential...
  credential imported; DPAPI + owner-only ACL verified.
Step 7/10: stopping Core...
  Core stopped; Files approval unchanged.
Step 8/10: writing resource_server (staged, grant REVOKED)...
OAUTH_RESOURCE_CONFIG_WRITTEN; read-back verified; grant REVOKED; public MCP NOT_VERIFIED.
  tunnel.json backup: <path .bak>
Step 9/10: activating grant...
OAUTH_READONLY_GRANT_ACTIVE; read-back verified; files_stat/files_read only; authenticated MCP NOT_VERIFIED.
  tunnel.json backup: <path .bak>
Step 10/10: restarting Core and verifying...
  PASS healthz CONFIGURED
  PASS oauth-protected-resource metadata 200
  PASS /mcp unauthenticated 401 + WWW-Authenticate

OAUTH PROVISIONING COMPLETE
  workspace: zagent-mp-test
  principal: principal_v1_<64 hex>
  policy_revision: oauth-read-<guid>
  grant: ACTIVE, files:read, files_stat/files_read, expires in 24 hour(s).
  certificate thumbprint: <40 hex>
  tunnel.json backup: <path .bak>
  Next: log in to ChatGPT with the Zagent Multi Platform plugin ...
```

Setelah itu, login ChatGPT dengan plugin Zagent Multi Platform
(URL `https://zagent.ikbalzohr.web.id/mcp`, OAuth client
`chatgpt-zagent-mp`). Token lama dari instalasi lama sudah mati — login
ulang wajib. Verifikasi di ChatGPT: `tools/list` tampil dan
`files_stat {"path":"."}` berhasil.

## Mode kegagalan

| Kegagalan | Arti | Yang dilakukan |
| --- | --- | --- |
| `tunnel.json already has a resource_server` | Konfigurasi sudah ada | Berhenti; review eksplisit dulu, skrip tidak menimpa |
| `Introspection secret must be exactly 64 ... hex` | Secret salah format | Berhenti; periksa sumber secret, jangan ulangi buta |
| `No dashboard certificate found` / `More than one ...` | Sertifikat tidak ditemukan / ambigu | Berhenti; jalankan dengan `-CertificateThumbprint` |
| `OAuthCredentialImport failed` | Impor ditolak | Berhenti; periksa metadata parsial secara lokal sebelum retry; jangan ulangi buta |
| `Core is still running` | Core belum berhenti | Berhenti tanpa menulis apa pun |
| `Files approval changed while waiting` | Profil berubah saat menunggu | Berhenti; tidak ada penulisan |
| `Concurrent configuration change` | `tunnel.json` berubah saat ditulis | Berhenti; temp file dihapus, target utuh |
| `Router did not respond ... within 60 seconds` | Router belum naik | Berhenti; periksa log dashboard/Router |
| `/mcp ... 401` tidak terpenuhi | Masih 503 / status lain | Berhenti; laporkan status yang teramati |

Semua kegagalan bersifat fail-closed: tidak ada penulisan setengah jalan
yang dibiarkan tanpa backup `.bak` dan read-back.

## Masa berlaku grant dan renewal

Grant yang dibuat berlaku **24 jam** (default `-GrantHours 24`, maksimal
168). Setelah kedaluwarsa, ChatGPT harus login ulang dan grant harus
diaktifkan kembali. **Renewal otomatis belum ada di skrip ini** — itu
follow-up terpisah. Menjalankan ulang skrip tidak bisa dipakai untuk
renewal begitu saja, karena skrip menolak bila `resource_server` sudah
ada.

## Yang TIDAK dilakukan skrip ini

- Tidak meluaskan scope (tetap `files:read` + `files_stat`/`files_read`).
  Perluasan ke 6 scope mengikuti preseden November dan butuh persetujuan
  terpisah.
- Tidak menyentuh Zagent Production, tidak mengubah `Configure-OwnerOAuth.ps1`
  (alur dev lama, dibiarkan apa adanya).
- Tidak mengintegrasikan provisioning ke `FirstRun` — itu follow-up
  terpisah: FirstRun nantinya bisa menawarkan langkah ini setelah
  dashboard ter-provision, memakai skrip ini.
- Tidak menyimpan secret di mana pun: secret hanya ada di memori proses
  selama skrip berjalan; file paket RSA hanya berisi ciphertext dan
  dihapus setelah impor.
