# Pelunakan rekonsiliasi orphan — 3 Desember 2026

## Ringkasan

Rekonsiliasi orphan **tidak dihapus**, hanya dilunakkan. Sebelum perubahan ini,
satu task yang terputus (orphan) bisa mengunci satu keluarga agent sampai
dibersihkan manual lewat script owner. Setelah perubahan ini, orphan yang
sudah tidak mungkin masih berjalan, atau yang memang tidak punya efek,
tidak lagi memblokir — sementara writer yang baru dan belum pasti efeknya
tetap dikarantina.

Ambang yang dipakai: **3600 detik (1 jam)**, di `STALE_ORPHAN_SECONDS` pada
`agents/tunnel/engine/router/orphan_conflicts.py`.

## Yang berubah

1. **Gate pre-dispatch (`server.py` `_executor`)**
   - Orphan yang **stale (> 1 jam)** tidak lagi memblokir task baru.
   - Orphan yang berupa **bacaan aman** (safe read) tidak lagi memblokir.
   - `arcmap_get_status` ditambahkan ke daftar safe read di
     `safe_read_target()` — sebelumnya hanya `arcmap_ping`,
     `arcmap_execution_capabilities`, dan `arcmap_stage3_health`.
   - Selain itu, gate tidak berubah: service yang tidak dikenal, workflow
     lintas agent, dan pasangan service/tool yang tidak cocok tetap
     fail-closed (memblokir).

2. **Startup Router (`orchestration.py` `TaskJournal.recover_incomplete`)**
   Saat Router start, task yang belum terminal diklasifikasikan:
   - tidak pernah mulai (`started_at` kosong) → `failed`,
     error `RECOVERY_REQUIRED_NEVER_STARTED`;
   - bacaan aman / probe tanpa efek → `failed`,
     error `RECOVERY_REQUIRED_SAFE_READ_AUTO_FAILED`;
   - writer yang sudah stale (> 1 jam) → `failed`,
     error `STALE_ORPHAN_AUTO_FAILED`;
   - hanya writer yang tidak pasti dan **masih baru (< 1 jam)** yang tetap
     `orphaned` dengan error `RECOVERY_REQUIRED`.
   - Baris historis dipertahankan; hanya `state`, `error`, `updated_at`
     (dan `recovered_at` untuk yang auto-fail) yang berubah. Baris yang
     sudah `orphaned` sebelum restart — termasuk baris legacy-owner —
     tidak disentuh di sini; gate-lah yang mengabaikan orphan stale /
     safe-read tersebut.

3. **Pemulihan lewat MCP (`task_recovery.py` `zagent_task_recover`)**
   - Selain `files_search` read-only seperti sebelumnya, kini **Files
     writer yang sudah stale (> 1 jam)** juga bisa dibersihkan lewat
     plan/apply, dengan klasifikasi `stale_uncertain_writer_no_replay`
     dan aksi plan `orphaned_stale_writer_to_failed`.
   - Pemulihan **tidak pernah me-replay** tulisannya: baris hanya
     ditandai `failed` lewat full-row CAS, dengan audit di
     `task_recovery_audit`, sama seperti jalur read-only.
   - Syarat writer stale: service Files, `public_tool` sama dengan nama
     tool baris, scope kanonis tool cocok dengan `required_scope`,
     identitas principal/workspace/device/instalasi/policy masih sama,
     dan grant saat ini memuat `files:read`, `files:write`, scope asli,
     serta tool aslinya. `files_search` **tidak** disyaratkan di grant
     untuk kelas ini.
   - `zagent_reconciliation_status` kini mengklasifikasikan orphan
     tersebut sebagai `review_stale_writer_recovery_plan`.

4. **Yang TIDAK berubah**
   - Writer **ArcMap dan QGIS** yang stale **tidak** bisa dipulihkan lewat
     tool MCP ini. Mereka dibersihkan otomatis saat startup (poin 2),
     bukan lewat `zagent_task_recover`.
   - Tidak ada penghapusan journal, tidak ada replay task, tidak ada
     perubahan pada lock resource, idempotency, atau otorisasi OAuth/grant.

## Yang masih memblokir

- Writer yang tidak pasti dan berumur **di bawah 1 jam**.
- Orphan dari service yang tidak dikenal atau workflow lintas agent.
- Baris yang konteksnya tidak cocok / rusak (fail-closed).
- Task tulis yang masih aktif (ada lock, runner, atau antrean) saat
  pemulihan diminta — `zagent_task_recover` tetap menolaknya (409).

## Cara membersihkan writer Files yang stale

Dari klien MCP yang sama, dengan grant yang memuat `files:read`,
`files:write`, scope asli tool tersebut, dan tool aslinya:

1. Periksa status:
   `zagent_reconciliation_status` — cari entri dengan
   `recovery: "review_stale_writer_recovery_plan"`.
2. Minta rencana (tidak mengubah apa pun):
   `zagent_task_recover` dengan `{"task_id": "tsk_..."}`.
   Periksa `classification` dan simpan `expected_plan`.
3. Terapkan dengan digest yang persis sama:
   `zagent_task_recover` dengan
   `{"task_id": "tsk_...", "plan_only": false, "expected_plan": "<digest>"}`.
4. Periksa ulang dengan memanggil `zagent_task_recover` lagi hanya dengan
   `task_id` — harus mengembalikan `audit_verified: true`.

## Deployment

Perubahan ini baru berlaku setelah Router yang terinstal di-redeploy dan
di-restart. Perubahan ini sendiri **tidak** melakukan deploy, restart,
atau menyentuh instalasi Production.

## Pengujian

- Suite Router harus dijalankan di Windows sebelum deploy
  (`agents/tunnel/engine/tests/`): `test_orphan_conflict_isolation`,
  `test_job_recovery`, `test_task_recovery`,
  `test_safe_observations_and_parallel`, dan
  `test_predispatch_rejection`.
- Test baru mencakup: ambang stale 3600 detik, timestamp hilang/rusak
  yang fail-closed, stale writer yang tidak memblokir, auto-fail saat
  startup untuk never-started / safe-read / stale, diagnostik dan
  plan/apply writer stale lewat HTTP, writer baru yang tetap 409, dan
  bukti bahwa pemulihan writer stale tidak mensyaratkan `files_search`.
- Tidak ada test yang dijalankan di lingkungan tempat perubahan ini dibuat;
  jalankan suite di atas di Windows dan pastikan hijau sebelum deploy.
