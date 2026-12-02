# Verifikasi Parity M12 — Desktop ↔ Android ↔ Cloud

Tanggal audit: 23 Oktober 2026. Metode: setiap baris matriks §7 roadmap
dibandingkan dengan kode nyata (bukan klaim fase sebelumnya). "Bukti"
berarti: uji otomatis yang bisa dijalankan ulang, atau catatan verifikasi
pengguna bertanggal. Sel yang buktinya belum ada ditandai jujur
**MENUNGGU BUKTI** — tidak diisi ✓ karangan.

## Ringkasan bukti otomatis (dijalankan di sandbox, 2026-10-23)

| Suite | Hasil |
|---|---|
| Python (`CraftLife/tests/`) | 531 test OK |
| Android vitest (`CraftLife-Android/tests/`, 16 file) | 273 test OK |
| `@craftlife/core` vitest | 42 OK / 3 skipped |
| TypeScript Android (`tsc --noEmit`) | 0 error |
| Gate §7 (`scripts/verify_gates.py`) | 17 lulus / 0 gagal / 1 skip (tidak ada Postgres di sandbox) |
| i18n | 4.737 kunci id/en, CJK 0 |

## Matriks baris demi baris

Status: ✓ terbukti · ◐ sebagian (batas tertulis) · ⛔ sengaja tidak ·
⏳ implementasi ada, bukti perangkat/live masih menunggu pengguna.

| Fitur | Desktop | Android | Bukti |
|---|---|---|---|
| Dashboard | ✓ | ✓ | Android `DashboardScreen`; `dashboardModel.test.ts`; tampil di emulator 2026-10-22 |
| Profile | ✓ | ✓ | `ProfileScreen`; snapshot profil via `/api/bootstrap` |
| Habits | ✓ | ✓ | `HabitsScreen`; Kanal B — `test_m04_channel_b.py` |
| Dailies | ✓ | ✓ | `DailiesScreen`; `tasksModel.test.ts` |
| Quests | ✓ | ✓ | `QuestsScreen`; `taskActions.test.ts` |
| Settings (akun) | ✓ | ✓ | `SettingsScreen`; Kanal B |
| Settings (device) | ✓ | ✓ per-device | Tema/bahasa lokal perangkat — memang tidak disinkronkan (lihat ⛔ di bawah) |
| SportTrack | ✓ | ✓ | `SportScreen`; Kanal A+B — `test_m04_channel_a.py` |
| Health & Food | ✓ | ✓ | `HealthScreen`, `FoodScreen`; `lifeModels.test.ts` |
| Health logs / water | ✓ | ✓ | Log kesehatan di `HealthScreen`; air = kartu di dalam `FoodScreen` (rute `/more/water`, sama seperti desktop yang menaruh air di dalam HealthFood); Kanal A |
| Economy | ✓ | ✓ | `EconomyScreen`; `organizeModels` + model ekonomi core |
| Supplies | ✓ | ✓ | `SuppliesScreen`; Kanal A+B |
| Notes | ✓ | ✓ | `NotesScreen`; Kanal B |
| Note attachments | ✓ | ◐ | Tampil saja (display-only); unduh/unggah berkas dari ponsel belum ada — batas M08 yang didokumentasikan |
| Reminders | ✓ | ✓ + notif lokal | `RemindersScreen`; penjadwalan notifikasi lokal di perangkat |
| Calendar | ✓ | ✓ | `CalendarScreen` |
| Pomodoro | ✓ | ✓ | `PomodoroScreen`; Kanal A |
| Crafting | ✓ | ✓ (online) | `CraftingScreen`; Kanal C — `test_m05*` rules guard; offline ◐ memang desain Kanal C |
| Shop | ✓ | ✓ (online) | `ShopScreen`; Kanal C |
| Enchant Forge | ✓ | ✓ (online) | Di dalam `CraftingScreen` (tab forge); Kanal C |
| Pets (gacha) | ✓ | ⏳ | `PetsScreen` + RPC M09a; migrasi SUDAH ter-push pengguna 2026-10-23, tetapi spin live di Postgres belum pernah dijalankan — menunggu bukti pengguna |
| Boss | ✓ | ◐ | Klaim hadiah boss server (M09b) + boss guild lokal/online; arena boss solo desktop belum ada padanannya di ponsel |
| Achievements | ✓ | ✓ | `AchievementsScreen`; validasi server M09b (`test_m09b_rpg_server.py`, 19 test) |
| Talents | ✓ | ✓ | Di layar Profile/Achievements; RPC M09b (sudah difix `div()` + push ulang menunggu) |
| Friends + chat | ✓ | ⏳ | `FriendsScreen`, `ChatScreen`; `socialModel.test.ts`, `test_m10_social_bridge.py`; chat dua perangkat nyata belum direkam |
| Guild | ✓ | ✓ lokal + ⏳ online | `GuildScreen`; guild online lewat jembatan cloud — bukti dua perangkat menunggu |
| PvP | ✓ | ⏳ | `PvpScreen`; jembatan cloud sama seperti di atas |
| Leaderboard | ✓ | ✓ lokal + cloud | `LeaderboardScreen` dua mode; mode cloud jujur kosong bila belum tertaut |
| Love Space | ✓ | ✓ | `LoveScreen` (6 tab); data dari `/api/love` |
| Notifications | ✓ | ◐ | `NotificationsScreen` (daftar + baca); push saat aplikasi tertutup ⏳ — butuh konfigurasi Firebase yang memang belum dipasang (kode jujur no-op) |
| Command Palette | ✓ | ⛔ → diganti pencarian | Lihat daftar ⛔ di bawah |
| Year Wrapped | ✓ | ⛔ belum dibangun | Layar khusus ponsel belum ada; datanya derived dari snapshot yang sama. Dicatat sebagai celah terbuka, bukan ✓ |
| Learning | ✓ | ◐ (BARU di M12) | `LearningScreen`: notebook/sumber/catatan terbaca + buat notebook + tambah catatan; generasi AI tetap dari desktop (kunci tidak keluar server) |
| Music | ✓ | ◐ (BARU di M12) | `MusicScreen`: playlist/perpustakaan/cari/unduh (dikerjakan desktop); pemutaran ⛔ — lihat bawah |
| Settings → Cloud | ✓ | ✓ (BARU di M12) | `CloudScreen` membaca `/api/cloud/status`; rute lama yang kosong sudah diganti |
| Auto-update | ✓ | ⛔ Play/OTA | Keputusan K27 roadmap |
| Legacy Qt pages | ✓ fallback | ⛔ | Halaman Qt lama memang desktop-only |

## Baris ⛔ dan alasannya

1. **Command Palette di Android** — diganti pola pencarian native (search
   sheet). Palette ala desktop (Ctrl+K) tidak punya padanan sentuh yang
   masuk akal; fungsi pencariannya ada, bentuknya beda. Keputusan desain
   M07, tercatat di matriks sejak awal.
2. **Music playback di Android** — berkas audio tinggal di disk desktop;
   API hanya mencatat riwayat putar (`/api/music/play` = log), tidak ada
   endpoint streaming. Tombol "putar" tanpa suara = fitur karangan, jadi
   tidak ditampilkan. Batas ini tertulis di layar Music itu sendiri.
3. **Auto-update Android** — distribusi lewat Play Store/OTA (K27), bukan
   updater bawaan desktop.
4. **Legacy Qt pages** — halaman Qt murni milik desktop; web/Android memakai
   implementasi ulang per fitur (yang baris-barisnya ada di matriks ini).
5. **Settings device disinkronkan** — tema & preferensi per-perangkat memang
   per-perangkat; menyinkronkannya akan menimpa pilihan ponsel dengan
   pilihan desktop.

## Masih MENUNGGU BUKTI pengguna (jujur, belum ✓)

1. Spin pet cloud live (RPC M09a di Postgres asli) — migrasi sudah ter-push;
   tinggal coba spin dari ponsel dengan akun tertaut.
2. Push 2 migrasi perbaikan lint (`20261023020000`, `20261023030000`) +
   `supabase db lint` kembali `[]`.
3. Migrasi M11 `20261023010000` ter-push + sync snapshot besar dari ponsel.
4. Chat/guild/PvP antara dua perangkat/akun berbeda.
5. Push notifikasi saat aplikasi tertutup (butuh konfigurasi Firebase —
   keputusan produk, belum dipasang).
6. Skenario perangkat M11: mode pesawat di tengah antrean, force-kill lalu
   buka lagi (simulasinya hijau di `resilience.test.ts`; bukti perangkat
   aslinya belum direkam).
