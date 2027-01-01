"""
CraftLife — database.py  v1.0
Works as PyInstaller .exe (Desktop)
"""

# ══════════════════════════════════════════════════════════════════════════════
# STRUKTUR FILE  (Table of Contents) — database.py
# ══════════════════════════════════════════════════════════════════════════════
# 1.  KONEKSI & MIGRASI DB : get_conn (pooled), init_db, _safe_alter, migrate_*
# 2.  AUTH & USER          : register_user, login_user, change_password, get_user,
#                            update_user, set_avatar, delete_account
# 3.  XP / GOLD / HP/SKILL : gain_xp_gold, lose_hp, penalize_*, recalculate_all_buffs,
#                            use_class_skill, apply_skill_effect
# 4.  TASKS                : habits, dailies, todos (CRUD + complete + folders + reorder)
# 5.  SPORT                : sport_activities (CRUD + complete + sport points)
# 6.  ECONOMY              : economy_items, debts, savings, investments, subscriptions
# 7.  SHOP / PETS          : SHOP_ITEMS, PETS_DATA, buy/use/sell, adopt/feed/train pet
# 8.  GUILD & BOSS         : create_guild, guild_members, BOSSES, start/attack_boss
# 9.  ACHIEVEMENTS         : check_achievements, claim, ACHIEVEMENTS_REBALANCED
# 10. HEALTH / FOOD        : food_logs, nutrition goals, water, health_logs, recipes
# 11. NOTES / REMINDERS    : notes (nested folders), reminders (repeat), calendar_notes
# 12. MUSIC / PLAYLIST     : playlists CRUD, song move/copy
# 13. LOCK PROFILE         : lock_account, unlock_account, is_account_locked
# 14. RANK                 : calculate_rank
# 15. THEME & SETTINGS     : THEMES (7 tema), get/set_user_theme, language, currency
# 16. BACKUP & CHECKPOINT  : force_checkpoint, backup_database, periodic checkpoint
# ══════════════════════════════════════════════════════════════════════════════

from food_data import DEFAULT_FOODS, get_food_name
from applog import get_logger

import functools
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import uuid
import re
from datetime import date, datetime, timedelta
from pathlib import Path

log = get_logger(__name__)

try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None

# ========== TERJEMAHAN UNTUK DATABASE ==========
def tr_db(user_id=None, key=None, lang=None, **kwargs):
    """Ambil terjemahan untuk user tertentu berdasarkan bahasa di database."""
    if user_id is not None:
        try:
            conn = get_conn()
            row = conn.execute("SELECT language FROM users WHERE id=?", (user_id,)).fetchone()
            conn.close()
            lang = row["language"] if row and row["language"] else "id"
        except:
            lang = "id"
    elif lang is None:
        lang = "id"  # default
    
    from translations import get_text
    text = get_text(key, lang)
    if kwargs:
        return text.format(**kwargs)
    return text

def log_crash(error_msg):
    """Catat error ke file crash.log di folder yang sama dengan database."""
    log_path = os.path.join(os.path.dirname(DB_PATH), "crash.log")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now()} - ERROR: {error_msg}\n")
        traceback.print_exc(file=f)
        f.write("\n")

def retry_on_lock(func):
    """Coba ulang jika database locked (maks 3 kali)"""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        for attempt in range(3):
            try:
                return func(*args, **kwargs)
            except sqlite3.OperationalError as e:
                if "database is locked" in str(e) and attempt < 2:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise
        return func(*args, **kwargs)
    return wrapper

def local_now():
    try:
        import tzlocal
        tz = tzlocal.get_localzone()
        return datetime.now(tz)
    except ImportError:
        # fallback ke waktu lokal sistem
        return datetime.now()

# ── Path auto-detect (VSCode + .exe) ─────────────────────────────────────────

def log_db_error(e, query=""):
    with open("db_error.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now()} - Error: {e}\nQuery: {query}\n\n")

def get_db_path():
    if getattr(sys, 'frozen', False):
        # Jika dijalankan sebagai .exe, simpan DB di %APPDATA%\CraftLife
        appdata = os.getenv('APPDATA')
        if not appdata:
            appdata = os.path.expanduser('~')
        app_dir = Path(appdata) / 'CraftLife'
        app_dir.mkdir(parents=True, exist_ok=True)
        return str(app_dir / 'craftlife.db')
    else:
        # Jika dijalankan sebagai skrip Python biasa, simpan di folder yang sama dengan skrip
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'craftlife.db')

DB_PATH = get_db_path()

import threading as _db_threading
_db_conn_local = _db_threading.local()

class _PooledConnection:
    """Wrapper koneksi: .close() jadi no-op supaya koneksi bisa di-reuse
    (connection pooling) -> jauh lebih cepat & bebas 'database is locked'.
    Akses lain didelegasikan ke koneksi asli."""
    def __init__(self, conn):
        object.__setattr__(self, "_conn", conn)
    def close(self):
        pass  # no-op: jangan benar-benar tutup
    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_conn"), name)
    def __setattr__(self, name, value):
        if name == "_conn":
            object.__setattr__(self, name, value)
        else:
            setattr(object.__getattribute__(self, "_conn"), name, value)

def _foreign_keys_on(conn):
    """Nyalakan kembali foreign key dengan benar.

    ``PRAGMA foreign_keys`` DIABAIKAN SQLite bila dijalankan di dalam transaksi
    — tanpa error, tanpa peringatan. Semua pemanggil di bawah dulu memanggil
    pragma ini dari blok ``finally`` sesudah DML, jadi transaksinya masih terbuka
    dan pragma-nya tidak berlaku: koneksi pooled tetap FK OFF, sehingga
    ``ON DELETE CASCADE`` tidak pernah jalan dan constraint tidak pernah
    ditegakkan.

    Rollback hanya terjadi bila memang masih ada transaksi terbuka, yang berarti
    operasi pemanggilnya belum di-commit dan memang harus dibatalkan.
    """
    try:
        if getattr(conn, "in_transaction", False):
            conn.rollback()
    except Exception:
        pass
    try:
        conn.execute("PRAGMA foreign_keys = ON")
    except Exception:
        pass


def get_conn():
    """Koneksi DB yang di-reuse per thread (pooled). .close() adalah no-op."""
    c = getattr(_db_conn_local, "conn", None)
    if c is None:
        real = sqlite3.connect(DB_PATH, timeout=60.0, check_same_thread=False, cached_statements=256)
        real.row_factory = sqlite3.Row
        real.execute("PRAGMA foreign_keys = ON")
        real.execute("PRAGMA journal_mode = WAL")
        real.execute("PRAGMA busy_timeout = 60000")
        real.execute("PRAGMA synchronous = NORMAL")
        real.execute("PRAGMA cache_size = -20000")
        real.execute("PRAGMA wal_autocheckpoint = 0")
        c = _PooledConnection(real)
        _db_conn_local.conn = c
    return c


def reset_connection():
    """Tutup & buang koneksi pooled milik thread ini.

    Dipakai saat file DB berganti (mis. unit test yang membuat DB sementara
    baru); tanpa ini, koneksi lama masih menunjuk ke file DB sebelumnya.
    """
    global_conn = getattr(_db_conn_local, "conn", None)
    if global_conn is not None:
        try:
            object.__getattribute__(global_conn, "_conn").close()
        except Exception:
            pass
        _db_conn_local.conn = None

def _safe_alter(cur, table, col, defn):
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {defn}") 
    except Exception:
        pass


# Kolom yang dipakai sinkronisasi row-level (M04). Ditambahkan di M03.
#
# `updated_at` sengaja TANPA default. `DEFAULT(datetime('now'))` adalah default
# non-konstan: SQLite menerimanya di tabel kosong tetapi MENOLAKNYA di tabel
# berisi data ("Cannot add a column with non-constant default"). Karena
# _safe_alter menelan exception, kolomnya akan hilang diam-diam di database
# pengguna lama sementara di database baru terlihat berhasil. Nilainya diisi
# oleh trigger (baris baru) dan backfill (baris lama) di bawah.
SYNC_COLUMNS = (
    ("uuid", "TEXT"),
    ("rev", "INTEGER DEFAULT 0"),
    ("updated_at", "TEXT"),
    ("deleted_at", "TEXT"),
)


def _install_sync_tables(c):
    """M04b — buku besar perubahan baris untuk sinkronisasi row-level.

    ``sync_tombstones`` mencatat penghapusan. Roadmap M04 meminta delete menulis
    ``deleted_at`` alih-alih ``DELETE``; pengukuran menunjukkan biayanya 47 titik
    delete dan 368 referensi query yang semuanya harus diberi filter
    ``deleted_at IS NULL`` (hanya 7 yang sudah punya). Trigger ini mencapai tujuan
    yang sama — penghapusan merambat ke perangkat lain — tanpa mengubah satu pun
    dari titik-titik itu, jadi perilaku aplikasi tetap identik (P4).

    ``sync_entity_state`` menyimpan ``base_rev`` terakhir yang diketahui server
    untuk setiap baris, yaitu sisi "base" dari merge 3-way.
    """
    c.execute("""CREATE TABLE IF NOT EXISTS sync_tombstones(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        table_name TEXT NOT NULL,
        entity_uuid TEXT NOT NULL,
        deleted_at TEXT DEFAULT(datetime('now')),
        pushed_at TEXT
    )""")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sync_tombstones_entity "
              "ON sync_tombstones(table_name, entity_uuid)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sync_tombstones_pending "
              "ON sync_tombstones(pushed_at, id)")

    c.execute("""CREATE TABLE IF NOT EXISTS sync_entity_state(
        local_user_id INTEGER NOT NULL,
        table_name TEXT NOT NULL,
        entity_uuid TEXT NOT NULL,
        base_rev INTEGER NOT NULL DEFAULT 0,
        last_synced_at TEXT,
        PRIMARY KEY(local_user_id, table_name, entity_uuid)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sync_entity_state_lookup "
              "ON sync_entity_state(local_user_id, table_name, last_synced_at)")

    # Kanal A ditarik INKREMENTAL: tiap tabel menyimpan server_updated_at
    # tertinggi yang sudah dilihat, dan tarikan berikutnya meminta yang lebih
    # baru saja. Tanpa ini fetch_entities() dipanggil tanpa `since`, sehingga
    # seluruh riwayat 7 tabel append-only diunduh ulang setiap 60 detik — dan
    # tabel append-only tidak pernah menyusut, jadi biayanya naik selamanya.
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_channel_a_state(
        local_user_id INTEGER NOT NULL,
        table_name TEXT NOT NULL,
        last_server_updated_at TEXT,
        PRIMARY KEY(local_user_id, table_name)
    )""")

    # Status layanan cloud per pengguna. Diisi saat Supabase menjawab 402
    # (kuota habis / project dibatasi) supaya aplikasi berhenti memukuli
    # project yang sedang dibatasi, dan memberi tahu pengguna apa yang terjadi
    # alih-alih gagal diam-diam tiap 60 detik.
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_service_state(
        local_user_id INTEGER PRIMARY KEY,
        suspended_reason TEXT,
        suspended_at TEXT,
        last_probe_at TEXT
    )""")

    # M04c: konflik field yang terselesaikan otomatis oleh merge. K11 menuntut
    # sisi kalah disimpan dan bisa dipulihkan, bukan dibuang diam-diam — dan
    # "bisa dipulihkan" hanya berarti sesuatu kalau pengguna bisa MELIHAT dan
    # menekannya. Inilah daftar itu.
    c.execute("""CREATE TABLE IF NOT EXISTS sync_conflicts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        local_user_id INTEGER NOT NULL,
        table_name TEXT NOT NULL,
        entity_uuid TEXT NOT NULL,
        field TEXT NOT NULL,
        kept_value TEXT,
        lost_value TEXT,
        kept_side TEXT NOT NULL,
        detected_at TEXT DEFAULT(datetime('now')),
        restored_at TEXT
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sync_conflicts_recent "
              "ON sync_conflicts(local_user_id, restored_at, detected_at)")

    # M05c: jejak operasi untuk Rules API. Sengaja tidak menyimpan isi request —
    # body bisa berisi kata sandi, token, dan data kesehatan. Kolom
    # `local_user_id` boleh NULL karena request yang ditolak sebelum identitas
    # diketahui justru yang paling perlu tercatat.
    c.execute("""CREATE TABLE IF NOT EXISTS rules_audit_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        local_user_id INTEGER,
        method TEXT,
        path TEXT,
        status INTEGER,
        ip TEXT,
        user_agent_hash TEXT,
        created_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_rules_audit_recent "
              "ON rules_audit_log(created_at, local_user_id)")


def _install_sync_columns(c, tables):
    """M03 — beri setiap tabel yang ikut sync identitas baris + tombstone.

    Menutup G3 (PK integer lokal di-remap saat import, jadi identitas entitas
    tidak stabil lintas device) dan G4 (tanpa tombstone, delete tidak bisa
    merambat). Bersifat aditif: kolom-kolom ini belum dibaca kode mana pun,
    jadi perilaku aplikasi tidak berubah (P4).

    Tiga batasan SQLite memaksa bentuk implementasinya, semuanya sudah diuji:

    1. ``ALTER TABLE ADD COLUMN ... UNIQUE`` DITOLAK ("Cannot add a UNIQUE
       column"). Keunikan ``uuid`` therefore ditegakkan lewat UNIQUE INDEX,
       bukan constraint kolom.
    2. ``ALTER TABLE ADD COLUMN ... DEFAULT (lower(hex(randomblob(16))))``
       lolos di tabel kosong tapi GAGAL di tabel berisi data ("Cannot add a
       column with non-constant default"). Karena itu kolom ``uuid`` dibuat
       polos, lalu diisi oleh trigger + backfill di bawah.
    3. UNIQUE INDEX memperlakukan NULL sebagai saling berbeda, jadi index boleh
       dibuat sebelum backfill selesai tanpa menolak baris ber-uuid NULL.

    Baris baru diisi oleh trigger ``AFTER INSERT``; baris lama oleh satu UPDATE
    ``WHERE uuid IS NULL``. Keduanya idempoten — menjalankan init_db() berulang
    kali tidak mengubah uuid yang sudah ada, dan tidak ada PK integer yang
    disentuh (P4).

    ``uuid`` dibuat ACAK, bukan diturunkan dari (tabel, id). Turunan deterministik
    akan menghasilkan uuid yang SAMA untuk baris ber-id sama di dua perangkat
    berbeda — persis tabrakan yang ingin dihindari. Yang dibutuhkan adalah
    hasilnya yang stabil (idempoten), bukan nilainya yang bisa dihitung ulang.

    G10 (``debt_notes`` ikut sync) sengaja TIDAK ditutup di sini. Kolomnya
    dipasang supaya prasyaratnya siap, tetapi ``debt_notes`` tidak dimasukkan ke
    ``EXPORT_TABLES`` karena itu terbukti merusak cloud sync, bukan sekadar
    berisiko:

    * ``_sanitize_cloud_personal_snapshot`` menolak snapshot yang tabelnya tidak
      persis ``EXPORT_TABLES``. Diuji: dokumen cloud pra-M03 (40 tabel) ditolak
      klien M03 dengan ``ValueError: incomplete cloud tracker snapshot:
      debt_notes`` — restore-from-cloud mati untuk setiap pengguna lama.
    * Melonggarkan guard itu menjadi "tabel hilang = kosong" TIDAK aman:
      ``import_tracker_data`` memanggil ``_clear_tracker_data_conn`` lebih dulu,
      jadi daftar kosong akan MENGHAPUS ``debt_notes`` lokal secara diam-diam.
      Error berubah menjadi kehilangan data (P6), bukan diperbaiki.

    Menutup G10 dengan benar butuh preservasi per-tabel di jalur impor plus
    versioning ``cloud_schema`` — itu pekerjaan M04, tempat sync engine memang
    dirombak.
    """
    for t in tables:
        for col, defn in SYNC_COLUMNS:
            _safe_alter(c, t, col, defn)

        cols = {r[1] for r in c.execute(f"PRAGMA table_info({t})")}

        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{t}_uuid ON {t}(uuid)")
        # recipe_items tidak punya user_id (di-scope lewat recipe_id), jadi
        # dua index per-user di bawah dilewati untuk tabel itu.
        if "user_id" in cols:
            c.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{t}_user_deleted "
                f"ON {t}(user_id, deleted_at)"
            )
            c.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{t}_user_updated "
                f"ON {t}(user_id, updated_at)"
            )

        # Baris yang dibuat setelah init_db() mendapat uuid + updated_at
        # otomatis. Satu trigger untuk keduanya, dan COALESCE membuatnya aman
        # dijalankan berapa kali pun. Tabel yang updated_at-nya sudah punya
        # DEFAULT(datetime('now')) tidak terpengaruh — nilainya tak pernah NULL.
        c.execute(
            f"CREATE TRIGGER IF NOT EXISTS trg_{t}_sync_defaults "
            f"AFTER INSERT ON {t} "
            f"WHEN NEW.uuid IS NULL OR NEW.updated_at IS NULL "
            f"BEGIN "
            f"UPDATE {t} SET "
            f"uuid = COALESCE(uuid, lower(hex(randomblob(16)))), "
            f"updated_at = COALESCE(updated_at, datetime('now')) "
            f"WHERE rowid = NEW.rowid; "
            f"END"
        )

        # M04b: tanpa ini updated_at tidak pernah berubah setelah baris dibuat.
        # Terbukti terukur — update_habit() meninggalkan updated_at apa adanya,
        # dan 31 dari 34 tabel Kanal B begitu, sehingga "kirim hanya yang berubah
        # sejak sinkron terakhir" tidak mungkin dilakukan. WHEN-nya memastikan
        # kode yang memang mengisi updated_at sendiri tidak ditimpa, dan
        # recursive_triggers default OFF membuat UPDATE di dalam trigger ini
        # tidak memicu dirinya sendiri.
        c.execute(
            f"CREATE TRIGGER IF NOT EXISTS trg_{t}_sync_touch "
            f"AFTER UPDATE ON {t} "
            f"WHEN NEW.updated_at IS OLD.updated_at OR NEW.updated_at IS NULL "
            f"BEGIN "
            f"UPDATE {t} SET updated_at = datetime('now') WHERE rowid = NEW.rowid; "
            f"END"
        )

        # M04b: catat penghapusan supaya bisa dirambatkan (G4). DELETE tetap
        # DELETE; yang bertambah hanya satu baris buku besar.
        c.execute(
            f"CREATE TRIGGER IF NOT EXISTS trg_{t}_sync_tombstone "
            f"AFTER DELETE ON {t} WHEN OLD.uuid IS NOT NULL "
            f"BEGIN "
            f"INSERT OR REPLACE INTO sync_tombstones(table_name, entity_uuid, deleted_at) "
            f"VALUES('{t}', OLD.uuid, datetime('now')); "
            f"END"
        )

        # Backfill baris lama. WHERE ... IS NULL membuatnya idempoten, dan
        # randomblob dievaluasi ulang per baris sehingga tiap baris unik.
        c.execute(f"UPDATE {t} SET uuid = lower(hex(randomblob(16))) WHERE uuid IS NULL")
        # updated_at NULL membuat LWW per baris di M04 tidak punya pembanding.
        # Hanya NULL yang disentuh; nilai yang sudah ada tidak pernah ditimpa.
        c.execute(f"UPDATE {t} SET updated_at = datetime('now') WHERE updated_at IS NULL")

def update_guild(guild_id, **kwargs):
    conn = get_conn()
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn.execute(f"UPDATE guilds SET {fields} WHERE id=?", list(kwargs.values()) + [guild_id])
    conn.commit()
    conn.close()

def get_friend_profile_details(friend_id):
    """Data lengkap untuk dialog profil teman (lebih detail dari versi lama):
    dasar user, progres XP, guild, achievement (jumlah + 6 terbaru), statistik
    tugas, sport level, rebirth, dan tanggal bergabung."""
    u = get_user(friend_id)
    if not u:
        return None
    conn = get_conn()
    ach_total = conn.execute("SELECT COUNT(*) FROM achievements").fetchone()[0]
    ach_done = conn.execute(
        "SELECT COUNT(*) FROM user_achievements WHERE user_id=? AND unlocked_at IS NOT NULL",
        (friend_id,)
    ).fetchone()[0]
    latest = conn.execute("""
        SELECT a.name, a.icon, a.category, ua.unlocked_at
        FROM user_achievements ua JOIN achievements a ON a.id = ua.achievement_id
        WHERE ua.user_id=? AND ua.unlocked_at IS NOT NULL
        ORDER BY ua.unlocked_at DESC LIMIT 6
    """, (friend_id,)).fetchall()
    tasks_done = conn.execute(
        "SELECT COUNT(*) FROM task_history WHERE user_id=? AND action='success'",
        (friend_id,)
    ).fetchone()[0]
    pomodoro_min = conn.execute(
        "SELECT COALESCE(SUM(duration_minutes),0) FROM pomodoro_sessions WHERE user_id=?",
        (friend_id,)
    ).fetchone()[0]
    guild_name = None
    if u.get("guild_id"):
        g = conn.execute("SELECT name FROM guilds WHERE id=?", (u["guild_id"],)).fetchone()
        guild_name = g["name"] if g else None
    conn.close()

    level = u.get("level", 1) or 1
    xp = u.get("xp", 0) or 0
    return {
        "user": u,
        "level": level, "xp": xp, "xp_needed": level * 150,
        "total_xp_earned": u.get("total_xp_earned", 0) or 0,
        "sport_level": u.get("sport_level", 1) or 1,
        "rebirth_count": u.get("rebirth_count", 0) or 0,
        "selected_title": u.get("selected_title", "") or "",
        "avatar_class": u.get("avatar_class", "") or "",
        "guild_name": guild_name,
        "join_date": (u.get("created_at") or "")[:10],
        "achievements_done": ach_done, "achievements_total": ach_total,
        "latest_achievements": [dict(r) for r in latest],
        "tasks_done": tasks_done,
        "pomodoro_minutes": pomodoro_min,
        "stats": get_stats(friend_id),
    }


def get_leaderboard(limit=50):
    conn = get_conn()
    rows = conn.execute("""
        SELECT id, username, display_name, level, total_xp_earned, gold,
               COALESCE(selected_title, '') as selected_title,
               COALESCE(sport_level, 1) as sport_level,
               (SELECT COUNT(*) FROM user_pets WHERE user_id=users.id) as pet_count,
               COALESCE(rebirth_count, 0) as rebirth_count
        FROM users
        WHERE is_admin = 0
        ORDER BY level DESC, total_xp_earned DESC
        LIMIT ?
    """, (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def migrate_sort_order():
    """Isi sort_order untuk data yang sudah ada berdasarkan created_at."""
    max_retries = 3
    for attempt in range(max_retries):
        try:
            conn = get_conn()
            tables = ["habits", "dailies", "todos", "sport_activities", "economy_items", "notes"]
            for table in tables:
                users = conn.execute(f"SELECT DISTINCT user_id FROM {table}").fetchall()
                for u in users:
                    uid = u["user_id"]
                    rows = conn.execute(f"""
                        SELECT id, folder_id, created_at FROM {table}
                        WHERE user_id = ?
                        ORDER BY COALESCE(folder_id, -1), created_at
                    """, (uid,)).fetchall()
                    current_folder = None
                    order = 0
                    for row in rows:
                        if row["folder_id"] != current_folder:
                            current_folder = row["folder_id"]
                            order = 0
                        order += 1
                        conn.execute(
                            f"UPDATE {table} SET sort_order = ? WHERE id = ?",
                            (order, row["id"])
                        )
            conn.commit()
            conn.close()
            return  # sukses
        except sqlite3.OperationalError as e:
            if "database is locked" in str(e) and attempt < max_retries - 1:
                time.sleep(1 * (attempt + 1))
                continue
            else:
                raise
    conn.close()

def init_db():
    conn = get_conn()
    c = conn.cursor()

    # ========== SCHEMA MIGRATION (selalu dijalankan) ==========
    # Matikan foreign key sementara agar migrasi aman
    c.execute("PRAGMA foreign_keys = OFF")

    # --- Buat semua tabel dengan struktur baru (IF NOT EXISTS) ---
    c.execute("""CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        display_name TEXT DEFAULT '',
        bio TEXT DEFAULT '',
        avatar_class TEXT DEFAULT 'warrior',
        avatar_color TEXT DEFAULT '#5a8a2e',
        avatar_emoji TEXT DEFAULT '⚔️',
        level INTEGER DEFAULT 1,
        xp INTEGER DEFAULT 0,
        hp INTEGER DEFAULT 50,
        max_hp INTEGER DEFAULT 50,
        mp INTEGER DEFAULT 30,
        max_mp INTEGER DEFAULT 30,
        gold REAL DEFAULT 0,
        gems INTEGER DEFAULT 10,
        longest_streak INTEGER DEFAULT 0,
        total_habits_done INTEGER DEFAULT 0,
        total_dailies_done INTEGER DEFAULT 0,
        total_todos_done INTEGER DEFAULT 0,
        total_xp_earned INTEGER DEFAULT 0,
        total_gold_earned REAL DEFAULT 0,
        boss_damage_bonus REAL DEFAULT 0,
        xp_multiplier REAL DEFAULT 1.0,
        gold_multiplier REAL DEFAULT 1.0,
        hp_damage_reduction REAL DEFAULT 0,
        has_revive INTEGER DEFAULT 0,
        mp_bonus INTEGER DEFAULT 0,
        guild_id INTEGER,
        last_login TEXT,
        theme TEXT DEFAULT 'modern_dark', 
        sound_enabled INTEGER DEFAULT 1,
        created_at TEXT DEFAULT(datetime('now'))
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS guilds(
        id INTEGER PRIMARY KEY,   -- tanpa AUTOINCREMENT
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        leader_id INTEGER,
        quest_id TEXT,
        created_at TEXT DEFAULT(datetime('now')),
        level INTEGER DEFAULT 1,
        exp INTEGER DEFAULT 0,
        buff_xp REAL DEFAULT 0,
        buff_gold REAL DEFAULT 0,
        buff_damage REAL DEFAULT 0
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS guild_members(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        user_id INTEGER,
        joined_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(guild_id) REFERENCES guilds(id),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS habits(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '⚔️',
        difficulty TEXT DEFAULT 'medium',
        xp_reward INTEGER DEFAULT 25,
        gold_reward REAL DEFAULT 5,
        positive INTEGER DEFAULT 1,
        negative INTEGER DEFAULT 0,
        counter_up INTEGER DEFAULT 0,
        counter_down INTEGER DEFAULT 0,
        streak INTEGER DEFAULT 0,
        fail_streak INTEGER DEFAULT 0,
        done_today INTEGER DEFAULT 0,
        last_done TEXT,
        notes TEXT DEFAULT '',
        last_action TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS dailies(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📅',
        difficulty TEXT DEFAULT 'medium',
        xp_reward INTEGER DEFAULT 30,
        gold_reward REAL DEFAULT 6,
        streak INTEGER DEFAULT 0,
        fail_streak INTEGER DEFAULT 0,
        done_today INTEGER DEFAULT 0,
        last_done TEXT,
        notes TEXT DEFAULT '',
        last_action TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS todos(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📜',
        priority TEXT DEFAULT 'medium',
        xp_reward INTEGER DEFAULT 40,
        gold_reward REAL DEFAULT 8,
        done INTEGER DEFAULT 0,
        due_date TEXT,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS economy_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '💰',
        type TEXT NOT NULL,      -- 'income' atau 'expense'
        amount REAL NOT NULL,
        category TEXT DEFAULT 'other',
        date TEXT NOT NULL,      -- format YYYY-MM-DD
        notes TEXT DEFAULT '',
        folder_id INTEGER,
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # D03a (v1.6.7): anggaran pengeluaran bulanan per kategori. month='' berarti
    # berulang tiap bulan; baris per-bulan spesifik dicadangkan untuk override.
    c.execute("""CREATE TABLE IF NOT EXISTS economy_budgets(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        category TEXT NOT NULL,      -- '*' = semua pengeluaran
        month TEXT NOT NULL DEFAULT '',  -- '' = berulang, atau YYYY-MM
        amount REAL NOT NULL,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        UNIQUE(user_id, category, month)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS inventory(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        item_type TEXT NOT NULL,
        quantity INTEGER DEFAULT 1,
        equipped INTEGER DEFAULT 0,
        equip_slot INTEGER DEFAULT 0,
        obtained_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS user_pets(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        pet_id TEXT NOT NULL,
        is_active INTEGER DEFAULT 0,
        happiness INTEGER DEFAULT 50,
        level INTEGER DEFAULT 1,
        exp INTEGER DEFAULT 0,
        hunger INTEGER DEFAULT 100,
        last_fed TEXT,
        adopted_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS boss_battles(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        boss_id TEXT NOT NULL,
        boss_name TEXT NOT NULL,
        boss_icon TEXT DEFAULT '🐉',
        boss_tier TEXT DEFAULT 'normal',
        boss_hp REAL DEFAULT 100,
        boss_max_hp REAL DEFAULT 100,
        boss_attack REAL DEFAULT 5,
        status TEXT DEFAULT 'active',
        started_at TEXT DEFAULT(datetime('now')),
        ended_at TEXT,
        FOREIGN KEY(guild_id) REFERENCES guilds(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS boss_rewards(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        boss_name TEXT NOT NULL,
        boss_tier TEXT DEFAULT 'normal',
        xp_reward INTEGER DEFAULT 0,
        gold_reward REAL DEFAULT 0,
        is_claimed INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(guild_id) REFERENCES guilds(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS debts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        amount REAL NOT NULL,
        due_date TEXT,
        is_paid INTEGER DEFAULT 0,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        paid_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # Catatan Hutang (piutang): orang lain berhutang KE user.
    # Saat dibuat → auto-catat EXPENSE; saat lunas → auto-catat INCOME.
    # expense_item_id/income_item_id menunjuk entri economy_items terkait.
    c.execute("""CREATE TABLE IF NOT EXISTS debt_notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        person_name TEXT NOT NULL,
        amount REAL NOT NULL DEFAULT 0,
        date TEXT,
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'unpaid',
        expense_item_id INTEGER,
        income_item_id INTEGER,
        created_at TEXT DEFAULT(datetime('now')),
        paid_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS activity_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        action TEXT NOT NULL,
        detail TEXT,
        xp_gained INTEGER DEFAULT 0,
        gold_gained REAL DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS notifications(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        type TEXT DEFAULT 'info',
        is_read INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS guild_invites(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(guild_id) REFERENCES guilds(id),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS guild_requests(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(guild_id) REFERENCES guilds(id),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS friends(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        friend_id INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        action_user_id INTEGER,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id),
        FOREIGN KEY(friend_id) REFERENCES users(id),
        UNIQUE(user_id, friend_id)
    )""")

    # Profile photos and consent-based couple relationships use the same local DB.
    c.execute("""CREATE TABLE IF NOT EXISTS user_profile_photos(
        user_id INTEGER PRIMARY KEY,
        image_data BLOB NOT NULL,
        mime_type TEXT NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        size_bytes INTEGER NOT NULL,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS couple_relationships(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_a_id INTEGER NOT NULL,
        user_b_id INTEGER NOT NULL,
        requested_by INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','accepted','rejected','cancelled')),
        created_at TEXT DEFAULT(datetime('now')),
        responded_at TEXT,
        UNIQUE(user_a_id, user_b_id),
        CHECK(user_a_id < user_b_id),
        FOREIGN KEY(user_a_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(user_b_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(requested_by) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS love_spaces(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        couple_relationship_id INTEGER NOT NULL UNIQUE,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(couple_relationship_id) REFERENCES couple_relationships(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS love_space_members(
        love_space_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        role TEXT DEFAULT 'member',
        joined_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(love_space_id, user_id),
        FOREIGN KEY(love_space_id) REFERENCES love_spaces(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS love_space_photos(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        love_space_id INTEGER,
        owner_user_id INTEGER NOT NULL,
        visibility TEXT NOT NULL DEFAULT 'private'
            CHECK(visibility IN ('private','shared')),
        image_data BLOB NOT NULL,
        mime_type TEXT NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        size_bytes INTEGER NOT NULL,
        caption TEXT DEFAULT '',
        photo_date TEXT,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(love_space_id) REFERENCES love_spaces(id) ON DELETE CASCADE,
        FOREIGN KEY(owner_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_couple_status_a ON couple_relationships(user_a_id,status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_couple_status_b ON couple_relationships(user_b_id,status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_members_user ON love_space_members(user_id,love_space_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_photos_space ON love_space_photos(love_space_id,created_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_photos_owner ON love_space_photos(owner_user_id,created_at)")

    c.execute("""CREATE TABLE IF NOT EXISTS guild_leader_transfers(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        old_leader_id INTEGER NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        status TEXT DEFAULT 'pending'
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_id INTEGER NOT NULL,
        receiver_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        is_read INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(sender_id) REFERENCES users(id),
        FOREIGN KEY(receiver_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS guild_messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        sender_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(guild_id) REFERENCES guilds(id),
        FOREIGN KEY(sender_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS user_sessions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        token_hash TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        expires_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id)")

    # Optional Supabase offline-first metadata. No credentials are stored here.
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_wallet_cache(
        user_id INTEGER PRIMARY KEY,
        xp INTEGER DEFAULT 0,
        gold INTEGER DEFAULT 0,
        gems INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        updated_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS supplies_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        category TEXT DEFAULT '',
        unit TEXT DEFAULT 'pcs',
        stock REAL DEFAULT 0,
        min_stock REAL DEFAULT 0,
        price REAL DEFAULT 0,
        location TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_supplies_user ON supplies_items(user_id, category, name)")
    c.execute("""CREATE TABLE IF NOT EXISTS supplies_tx(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('in','out','adjust')),
        qty REAL NOT NULL,
        note TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_supplies_tx ON supplies_tx(user_id, item_id, created_at DESC)")
    c.execute("""CREATE TABLE IF NOT EXISTS music_play_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        path TEXT NOT NULL,
        title TEXT DEFAULT '',
        artist TEXT DEFAULT '',
        played_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_music_hist ON music_play_history(user_id, played_at DESC)")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_inventory_cache(
        user_id INTEGER NOT NULL,
        item_key TEXT NOT NULL,
        qty INTEGER DEFAULT 0,
        equipped INTEGER DEFAULT 0,
        enchant_level INTEGER DEFAULT 0,
        updated_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, item_key)
    )""")
    # M09a: cermin lokal koleksi pet + state spin cloud (sumber kebenarannya
    # server lewat RPC spin_pet_cloud; tabel ini hanya cache baca).
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_pets_cache(
        user_id INTEGER NOT NULL,
        pet_key TEXT NOT NULL,
        level INTEGER DEFAULT 1,
        exp INTEGER DEFAULT 0,
        hunger INTEGER DEFAULT 100,
        happiness INTEGER DEFAULT 50,
        is_active INTEGER DEFAULT 0,
        updated_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, pet_key)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_pet_spin_state_cache(
        user_id INTEGER PRIMARY KEY,
        spins_total INTEGER DEFAULT 0,
        since_epic INTEGER DEFAULT 0,
        since_legendary INTEGER DEFAULT 0,
        updated_at TEXT DEFAULT(datetime('now'))
    )""")
    # M09b: cache talent cloud (cermin fetch_cloud_talents).
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_talents_cache(
        user_id INTEGER NOT NULL,
        talent_key TEXT NOT NULL,
        updated_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, talent_key)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_user_links(
        local_user_id INTEGER PRIMARY KEY,
        cloud_user_id TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL,
        status TEXT DEFAULT 'linked',
        linked_at TEXT DEFAULT(datetime('now')),
        last_sync_at TEXT,
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS sync_queue(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        local_user_id INTEGER NOT NULL,
        entity_type TEXT NOT NULL,
        entity_local_id TEXT,
        operation TEXT NOT NULL,
        payload TEXT DEFAULT '{}',
        status TEXT DEFAULT 'pending',
        retry_count INTEGER DEFAULT 0,
        next_retry_at TEXT,
        last_error TEXT,
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_entity_map(
        local_user_id INTEGER NOT NULL,
        entity_type TEXT NOT NULL,
        local_id TEXT NOT NULL,
        cloud_id TEXT NOT NULL,
        updated_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(local_user_id,entity_type,local_id),
        UNIQUE(entity_type,cloud_id),
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_conversations(
        cloud_id TEXT PRIMARY KEY,
        local_user_id INTEGER NOT NULL,
        other_local_user_id INTEGER NOT NULL,
        updated_at TEXT,
        unread_count INTEGER DEFAULT 0,
        last_message_at TEXT,
        last_message_preview TEXT DEFAULT '',
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(other_local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_messages(
        cloud_id TEXT PRIMARY KEY,
        conversation_cloud_id TEXT NOT NULL,
        sender_cloud_id TEXT NOT NULL,
        client_message_id TEXT,
        reply_to_cloud_id TEXT,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        edited_at TEXT,
        deleted_at TEXT,
        sync_status TEXT DEFAULT 'synced'
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_message_reactions(
        message_cloud_id TEXT NOT NULL,
        user_cloud_id TEXT NOT NULL,
        reaction TEXT NOT NULL,
        updated_at TEXT,
        PRIMARY KEY(message_cloud_id,user_cloud_id)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS local_message_reactions(
        message_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        reaction TEXT NOT NULL,
        updated_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(message_id,user_id),
        FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_guild_messages_cache(
        cloud_id TEXT PRIMARY KEY,
        guild_cloud_id TEXT NOT NULL,
        sender_cloud_id TEXT NOT NULL,
        client_message_id TEXT,
        reply_to_cloud_id TEXT,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        edited_at TEXT,
        deleted_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_guild_reactions_cache(
        message_cloud_id TEXT NOT NULL,
        user_cloud_id TEXT NOT NULL,
        reaction TEXT NOT NULL,
        updated_at TEXT,
        PRIMARY KEY(message_cloud_id,user_cloud_id)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS chat_attachments_cache(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cloud_id TEXT UNIQUE,
        local_user_id INTEGER NOT NULL,
        conversation_cloud_id TEXT,
        message_cloud_id TEXT,
        local_message_id INTEGER,
        uploader_cloud_id TEXT,
        storage_path TEXT,
        original_filename TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        width INTEGER,
        height INTEGER,
        sha256 TEXT NOT NULL,
        file_data BLOB,
        thumbnail_data BLOB,
        sync_status TEXT DEFAULT 'pending',
        created_at TEXT DEFAULT(datetime('now')),
        deleted_at TEXT,
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(local_message_id) REFERENCES messages(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_presence_cache(
        cloud_user_id TEXT PRIMARY KEY,
        status TEXT DEFAULT 'offline',
        device_name TEXT DEFAULT '',
        last_seen_at TEXT,
        updated_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_notifications_cache(
        cloud_id TEXT PRIMARY KEY,
        local_user_id INTEGER NOT NULL,
        notification_type TEXT NOT NULL,
        actor_cloud_id TEXT,
        entity_type TEXT,
        entity_id TEXT,
        payload TEXT DEFAULT '{}',
        is_read INTEGER DEFAULT 0,
        created_at TEXT,
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    # Phase 3: stable non-secret device identity and conflict-safe personal snapshots.
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_device_state(
        local_user_id INTEGER PRIMARY KEY,
        device_id TEXT NOT NULL UNIQUE,
        device_name TEXT NOT NULL DEFAULT 'CraftLife Desktop',
        platform TEXT NOT NULL DEFAULT 'desktop',
        app_version TEXT NOT NULL DEFAULT '',
        registered_at TEXT,
        last_seen_at TEXT,
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS cloud_personal_sync_state(
        local_user_id INTEGER NOT NULL,
        document_key TEXT NOT NULL DEFAULT 'tracker_v1',
        last_local_hash TEXT,
        remote_revision INTEGER NOT NULL DEFAULT 0,
        remote_hash TEXT,
        remote_updated_at TEXT,
        conflict_status TEXT NOT NULL DEFAULT 'none',
        remote_payload TEXT,
        local_backup_payload TEXT,
        last_pushed_at TEXT,
        last_pulled_at TEXT,
        PRIMARY KEY(local_user_id,document_key),
        FOREIGN KEY(local_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sync_queue_pending ON sync_queue(local_user_id,status,next_retry_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_cloud_messages_conversation ON cloud_messages(conversation_cloud_id,created_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_cloud_reactions_message ON cloud_message_reactions(message_cloud_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_local_reactions_message ON local_message_reactions(message_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_cloud_guild_messages_time ON cloud_guild_messages_cache(guild_cloud_id,created_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_chat_attachments_message_cloud ON chat_attachments_cache(message_cloud_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_chat_attachments_local_message ON chat_attachments_cache(local_message_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_chat_attachments_pending ON chat_attachments_cache(local_user_id,sync_status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_cloud_notifications_unread ON cloud_notifications_cache(local_user_id,is_read,created_at)")

    c.execute("""CREATE TABLE IF NOT EXISTS pomodoro_sessions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        task_name TEXT DEFAULT '',
        duration_minutes INTEGER DEFAULT 25,
        xp_earned INTEGER DEFAULT 0,
        gold_earned REAL DEFAULT 0,
        completed_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS trash_bin(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_type TEXT NOT NULL,
        item_name TEXT DEFAULT '',
        payload TEXT NOT NULL,
        deleted_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_trash_user ON trash_bin(user_id)")

    c.execute("""CREATE TABLE IF NOT EXISTS user_talents(
        user_id INTEGER NOT NULL,
        talent_key TEXT NOT NULL,
        unlocked_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, talent_key),
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS custom_bosses(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        creator_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '👾',
        hp INTEGER DEFAULT 500,
        atk INTEGER DEFAULT 10,
        min_level INTEGER DEFAULT 1,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(creator_id) REFERENCES users(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS pvp_challenges(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        challenger_id INTEGER NOT NULL,
        opponent_id INTEGER NOT NULL,
        start_date TEXT,
        end_date TEXT,
        status TEXT DEFAULT 'pending',
        winner_id INTEGER,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(challenger_id) REFERENCES users(id),
        FOREIGN KEY(opponent_id) REFERENCES users(id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_pvp_users ON pvp_challenges(challenger_id, opponent_id)")

    c.execute("""CREATE TABLE IF NOT EXISTS backup_codes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        code_hash TEXT NOT NULL,
        is_used INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS sport_activities(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        sport_type TEXT DEFAULT 'running',
        icon TEXT DEFAULT '🏃',
        difficulty TEXT DEFAULT 'medium',
        xp_reward INTEGER DEFAULT 25,
        gold_reward REAL DEFAULT 5,
        sport_points_reward INTEGER DEFAULT 15,
        done_today INTEGER DEFAULT 0,
        streak INTEGER DEFAULT 0,
        last_done TEXT,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # Log reps per aktivitas olahraga (push-up, pull-up, squat, dst.) —
    # menggerakkan sistem RANK per variasi yang dibuat user.
    c.execute("""CREATE TABLE IF NOT EXISTS sport_rep_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        activity_id INTEGER NOT NULL,
        reps INTEGER NOT NULL DEFAULT 0,
        sets INTEGER DEFAULT 1,
        log_date TEXT NOT NULL,
        note TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(activity_id) REFERENCES sport_activities(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS food_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '🍎',
        calories REAL DEFAULT 0,
        protein REAL DEFAULT 0,
        carbs REAL DEFAULT 0,
        fat REAL DEFAULT 0,
        is_custom INTEGER DEFAULT 0,
        user_id INTEGER,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS food_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        food_id INTEGER NOT NULL,
        serving REAL DEFAULT 1.0,
        calories REAL DEFAULT 0,
        protein REAL DEFAULT 0,
        carbs REAL DEFAULT 0,
        fat REAL DEFAULT 0,
        meal_type TEXT DEFAULT 'snack',  -- breakfast, lunch, dinner, snack
        log_date TEXT NOT NULL,  -- YYYY-MM-DD
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(food_id) REFERENCES food_items(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS user_nutrition_goals(
        user_id INTEGER PRIMARY KEY,
        daily_calories INTEGER DEFAULT 2000,
        daily_protein INTEGER DEFAULT 50,
        daily_carbs INTEGER DEFAULT 250,
        daily_fat INTEGER DEFAULT 70,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # D03b (v1.6.7): makanan favorit user (acuan ke food_items, cascade ikut).
    c.execute("""CREATE TABLE IF NOT EXISTS user_food_favorites(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        food_id INTEGER NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(food_id) REFERENCES food_items(id) ON DELETE CASCADE,
        UNIQUE(user_id, food_id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS food_achievements(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        achievement_date TEXT NOT NULL,  -- YYYY-MM-DD
        bonus_claimed INTEGER DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        UNIQUE(user_id, achievement_date)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS water_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        amount_ml INTEGER DEFAULT 0,
        log_date TEXT NOT NULL,  -- YYYY-MM-DD
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS user_water_goals(
        user_id INTEGER PRIMARY KEY,
        daily_ml INTEGER DEFAULT 2000,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS user_health_goals(
        user_id INTEGER PRIMARY KEY,
        daily_steps INTEGER DEFAULT 10000,
        daily_sleep_hours REAL DEFAULT 7.0,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS recipes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '🍲',
        serving_size REAL DEFAULT 1,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS recipe_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        recipe_id INTEGER NOT NULL,
        food_id INTEGER NOT NULL,
        quantity REAL DEFAULT 1,
        FOREIGN KEY(recipe_id) REFERENCES recipes(id) ON DELETE CASCADE,
        FOREIGN KEY(food_id) REFERENCES food_items(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS savings(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '🏦',
        target_amount REAL DEFAULT 0,
        current_amount REAL DEFAULT 0,
        target_date TEXT,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""
        CREATE TABLE IF NOT EXISTS health_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            log_date TEXT NOT NULL,
            steps INTEGER DEFAULT 0,
            sleep_hours REAL DEFAULT 0,
            water_ml INTEGER DEFAULT 0,
            weight_kg REAL DEFAULT 0,
            resting_hr INTEGER DEFAULT 0,
            stress_level TEXT DEFAULT 'normal',
            mood TEXT DEFAULT 'normal',
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT(datetime('now')),
            net_calories REAL DEFAULT 0,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            UNIQUE(user_id, log_date)
        )
    """)   

    # L05 (v1.7.4): state spin & pity per user (idempotent).
    c.execute("""
        CREATE TABLE IF NOT EXISTS pet_spin_state (
            user_id INTEGER PRIMARY KEY,
            spins_total INTEGER DEFAULT 0,
            since_epic INTEGER DEFAULT 0,
            since_legendary INTEGER DEFAULT 0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            icon TEXT DEFAULT '🏆',
            category TEXT NOT NULL,
            requirement_type TEXT NOT NULL,
            requirement_value INTEGER NOT NULL,
            xp_reward INTEGER DEFAULT 0,
            gold_reward REAL DEFAULT 0,
            is_hidden INTEGER DEFAULT 0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS user_achievements (
            user_id INTEGER NOT NULL,
            achievement_id INTEGER NOT NULL,
            progress INTEGER DEFAULT 0,
            unlocked_at TEXT,
            claimed INTEGER DEFAULT 0,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(achievement_id) REFERENCES achievements(id) ON DELETE CASCADE,
            PRIMARY KEY(user_id, achievement_id)
        )
    """)

    c.execute("""CREATE TABLE IF NOT EXISTS investments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📈',
        amount REAL DEFAULT 0,
        invested_date TEXT DEFAULT(datetime('now')),
        last_update TEXT DEFAULT(datetime('now')),
        target_return REAL DEFAULT 0,
        notes TEXT DEFAULT '',
        is_active INTEGER DEFAULT 1,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS subscriptions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📅',
        amount REAL DEFAULT 0,
        due_date TEXT NOT NULL,
        period TEXT DEFAULT 'monthly',
        is_recurring INTEGER DEFAULT 1,
        last_charged TEXT,
        notes TEXT DEFAULT '',
        is_active INTEGER DEFAULT 1,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS redeem_codes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        reward_type TEXT NOT NULL,   -- 'admin', 'xp', 'gold', 'item', etc.
        reward_value INTEGER DEFAULT 0,
        reward_item TEXT,            -- untuk item
        is_one_time INTEGER DEFAULT 1,
        used_by INTEGER,             -- user_id yang memakai (jika one-time)
        used_at TEXT,
        created_at TEXT DEFAULT(datetime('now'))
    )""")

    # ── P47: riwayat penukaran PER-USER. Semantik lama (kolom used_by) membuat
    # kode one-time hangus GLOBAL: sekali dipakai satu akun, akun lain di
    # desktop yang sama tidak bisa menukar salinannya sendiri. Tabel ini membuat
    # one-time = sekali per akun dan menjadi sumber kebenaran status penukaran
    # (kolom used_by dipertahankan hanya untuk kompatibilitas tampilan lama). ──
    c.execute("""CREATE TABLE IF NOT EXISTS redeem_code_redemptions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        redeemed_at TEXT DEFAULT(datetime('now')),
        UNIQUE(code_id, user_id),
        FOREIGN KEY(code_id) REFERENCES redeem_codes(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS task_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        task_type TEXT NOT NULL,
        task_id INTEGER NOT NULL,
        action_date TEXT NOT NULL,
        action TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_task_history_user_task_date ON task_history(user_id, task_type, task_id, action_date)")

    c.execute("""CREATE TABLE IF NOT EXISTS note_folders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📁',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        folder_id INTEGER,
        title TEXT NOT NULL,
        content TEXT DEFAULT '',
        is_archived INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(folder_id) REFERENCES note_folders(id) ON DELETE SET NULL
    )""")
    _safe_alter(c, "notes", "sort_order", "INTEGER DEFAULT 0")
    # G02 (v1.6.7): sematkan catatan (kolom selama ini tak ada → isPinned selalu false).
    _safe_alter(c, "notes", "pinned", "INTEGER DEFAULT 0")
    # A08: sitasi jawaban AI (JSON) pada riwayat chat — DB lama belum punya kolomnya.
    _safe_alter(c, "learning_chats", "citations", "TEXT")

    # P54: lampiran catatan — file di disk (craftlife_attachments/<uid>/),
    # metadata di DB. kind: image | file.
    c.execute("""CREATE TABLE IF NOT EXISTS note_attachments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        note_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        file_name TEXT NOT NULL,
        mime TEXT DEFAULT '',
        size INTEGER DEFAULT 0,
        kind TEXT DEFAULT 'file',
        storage_path TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_note_att_user_note ON note_attachments(user_id, note_id)")

    # P58: lirik tersimpan per track (web / import user / embedded) + offset live-sync.
    # track_key = 'path:<file>' atau 'meta:<artist>::<title>' (dibuat frontend, opaque).
    c.execute("""CREATE TABLE IF NOT EXISTS song_lyrics(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        track_key TEXT NOT NULL,
        track_title TEXT DEFAULT '',
        artist TEXT DEFAULT '',
        source TEXT DEFAULT 'web',
        plain TEXT DEFAULT '',
        synced TEXT DEFAULT '',
        offset_ms INTEGER DEFAULT 0,
        updated_at TEXT DEFAULT(datetime('now')),
        UNIQUE(user_id, track_key),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_song_lyrics_user ON song_lyrics(user_id, track_key)")

    # P62: state pembersihan bulanan (retention default 30 hari, keputusan user).
    c.execute("""CREATE TABLE IF NOT EXISTS maintenance_state(
        user_id INTEGER PRIMARY KEY,
        retention_days INTEGER DEFAULT 30,
        auto INTEGER DEFAULT 1,
        last_purge_at TEXT
    )""")
    # C06: jadwal auto-clean mandiri (terpisah dari retensi).
    _safe_alter(c, "maintenance_state", "schedule", "TEXT DEFAULT 'monthly'")
    # Backup tracker ke cloud (P6). `last_backup_at` tanpa default: kolom
    # bertipe TEXT kosong sudah cukup, dan menambah DEFAULT(datetime('now'))
    # akan gagal di tabel yang sudah berisi baris.
    _safe_alter(c, "maintenance_state", "last_backup_at", "TEXT")
    _safe_alter(c, "maintenance_state", "backup_auto", "INTEGER DEFAULT 1")
    try:
        c.execute("UPDATE maintenance_state SET schedule='monthly'"
                  " WHERE schedule IS NULL OR schedule NOT IN ('daily','weekly','monthly')")
    except Exception:
        pass

    # ========== REMINDERS ==========
    c.execute("""CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        reminder_datetime TEXT NOT NULL,
        sound_type TEXT DEFAULT 'default',
        sound_file TEXT,
        is_active INTEGER DEFAULT 1,
        triggered INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    c.execute("CREATE INDEX IF NOT EXISTS idx_reminders_user_datetime ON reminders(user_id, reminder_datetime)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_reminders_active ON reminders(user_id, is_active, triggered)")
    # Local, short-lived delivery leases coordinate UI and background worker.
    c.execute("""CREATE TABLE IF NOT EXISTS reminder_delivery_leases(
        user_id INTEGER NOT NULL,
        reminder_id INTEGER NOT NULL,
        occurrence TEXT NOT NULL,
        token TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        PRIMARY KEY(user_id, reminder_id)
    )""")

    # ========== CALENDAR NOTES ==========
    c.execute("""CREATE TABLE IF NOT EXISTS calendar_notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        note_date TEXT NOT NULL,  -- YYYY-MM-DD
        note TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        UNIQUE(user_id, note_date)
    )""")

    # D06: independent local agenda, never a replacement for daily text notes.
    # Not included in tracker_v1 until older-client compatibility is designed.
    c.execute("""CREATE TABLE IF NOT EXISTS calendar_agenda_items(
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        agenda_date TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0, 1)),
        local_time TEXT,
        created_at TEXT NOT NULL DEFAULT(datetime('now')),
        updated_at TEXT NOT NULL DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    _safe_alter(c, "calendar_agenda_items", "reminder_enabled", "INTEGER NOT NULL DEFAULT 0")
    _safe_alter(c, "calendar_agenda_items", "reminder_delivered_at", "TEXT")
    _safe_alter(c, "calendar_agenda_items", "reminder_error", "TEXT")
    c.execute("CREATE INDEX IF NOT EXISTS idx_calendar_agenda_user_date "
              "ON calendar_agenda_items(user_id, agenda_date, local_time, id)")

    c.execute("""CREATE TABLE IF NOT EXISTS playlists(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        tracks TEXT NOT NULL DEFAULT '[]',
        is_favorite INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    # P59: icon playlist khusus — emoji, atau 'photo:<id>' (tabel playlist_icons).
    _safe_alter(c, "playlists", "icon", "TEXT DEFAULT '🎵'")
    c.execute("""CREATE TABLE IF NOT EXISTS playlist_icons(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        playlist_id INTEGER NOT NULL,
        storage_path TEXT NOT NULL,
        mime TEXT DEFAULT 'image/jpeg',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_playlist_icons_user ON playlist_icons(user_id, playlist_id)")

    # ========== LEARNING PAGE (NotebookLM) ==========
    c.execute("""CREATE TABLE IF NOT EXISTS learning_notebooks(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_sources(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notebook_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        title TEXT NOT NULL,
        path TEXT,
        content TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(notebook_id) REFERENCES learning_notebooks(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_chunks(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id INTEGER NOT NULL,
        chunk_text TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        FOREIGN KEY(source_id) REFERENCES learning_sources(id) ON DELETE CASCADE
    )""")
    # C02: kolom berkas asli di learning_sources (instalasi lama otomatis
    # dilengkapi; instalasi baru dapat kolom via _safe_alter yang sama).
    for _col, _ddl in (("file_name", "TEXT DEFAULT ''"),
                       ("mime_type", "TEXT DEFAULT ''"),
                       ("file_size", "INTEGER DEFAULT 0"),
                       ("file_path", "TEXT DEFAULT ''"),
                       ("extracted_at", "TEXT")):
        _safe_alter(c, "learning_sources", _col, _ddl)
    c.execute("CREATE INDEX IF NOT EXISTS idx_learning_sources_nb_user "
              "ON learning_sources(notebook_id, user_id)")
    # C03: ringkasan panduan per sumber (dibangkitkan malas + disimpan).
    _safe_alter(c, "learning_sources", "summary", "TEXT DEFAULT ''")
    _safe_alter(c, "learning_sources", "rich_html", "TEXT DEFAULT ''")
    _safe_alter(c, "learning_sources", "rich_attachments", "TEXT DEFAULT '[]'")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_audio(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notebook_id INTEGER NOT NULL,
        generation_id INTEGER,
        path TEXT NOT NULL,
        language TEXT DEFAULT 'id',
        engine TEXT DEFAULT '',
        voice_a TEXT DEFAULT '',
        voice_b TEXT DEFAULT '',
        duration_sec REAL DEFAULT 0,
        size_bytes INTEGER DEFAULT 0,
        turns_json TEXT,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(notebook_id) REFERENCES learning_notebooks(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_chats(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notebook_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        citations TEXT,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(notebook_id) REFERENCES learning_notebooks(id) ON DELETE CASCADE
    )""")
    # C04: catatan tersimpan per notebook (dari jawaban AI).
    c.execute("""CREATE TABLE IF NOT EXISTS learning_notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notebook_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(notebook_id) REFERENCES learning_notebooks(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_learning_notes_nb_user "
              "ON learning_notes(notebook_id, user_id)")
    c.execute("""CREATE TABLE IF NOT EXISTS learning_generations(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        notebook_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(notebook_id) REFERENCES learning_notebooks(id) ON DELETE CASCADE
    )""")

    # ========== LOVE PAGE ==========
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_profiles(
        user_id INTEGER PRIMARY KEY,
        partner_name TEXT DEFAULT '',
        partner_gender TEXT DEFAULT 'female',
        partner_age INTEGER DEFAULT 25,
        relationship_type TEXT DEFAULT 'dating',
        start_date TEXT,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        event_date TEXT NOT NULL,
        category TEXT DEFAULT 'date',
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        memory_date TEXT NOT NULL,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_checkins(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        checkin_date TEXT NOT NULL,
        my_mood INTEGER DEFAULT 3,
        partner_mood INTEGER DEFAULT 3,
        connection_score INTEGER DEFAULT 3,
        note TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        UNIQUE(user_id, checkin_date),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_prompt_responses(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        prompt_key TEXT NOT NULL,
        category TEXT DEFAULT 'connection',
        prompt_text TEXT NOT NULL,
        my_answer TEXT DEFAULT '',
        partner_answer TEXT DEFAULT '',
        response_date TEXT DEFAULT(date('now')),
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_prompt_favorites(
        user_id INTEGER NOT NULL,
        prompt_key TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, prompt_key),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_weekly_reviews(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        week_start TEXT NOT NULL,
        appreciation TEXT DEFAULT '',
        wins TEXT DEFAULT '',
        support_needed TEXT DEFAULT '',
        shared_intention TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now')),
        UNIQUE(user_id, week_start),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS relationship_bucket_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        category TEXT DEFAULT 'dream',
        target_date TEXT,
        is_done INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        completed_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS menstrual_settings(
        user_id INTEGER PRIMARY KEY,
        tracked_person TEXT DEFAULT 'partner',
        last_period_start TEXT,
        cycle_length INTEGER DEFAULT 28,
        period_length INTEGER DEFAULT 5,
        updated_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS menstrual_cycles(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT,
        notes TEXT DEFAULT '',
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_events_user_date ON relationship_events(user_id, event_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_memories_user_date ON relationship_memories(user_id, memory_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_checkins_user_date ON relationship_checkins(user_id, checkin_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_prompts_user_date ON relationship_prompt_responses(user_id, response_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_reviews_user_week ON relationship_weekly_reviews(user_id, week_start)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_menstrual_cycles_user_start ON menstrual_cycles(user_id, start_date)")

    # ========== MIGRASI PLAYLISTS KE SKEMA BARU ==========
    c.execute("PRAGMA table_info(playlists)")
    cols = [row[1] for row in c.fetchall()]
    
    if 'tracks' not in cols:
        log.info("Migrasi playlists ke skema baru...")
        
        # 1. Buat tabel baru dengan skema yang benar
        c.execute("""
            CREATE TABLE IF NOT EXISTS playlists_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                tracks TEXT NOT NULL DEFAULT '[]',
                is_favorite INTEGER DEFAULT 0,
                created_at TEXT DEFAULT(datetime('now'))
            )
        """)
        
        # 2. Copy data dari tabel lama
        if 'files' in cols:
            # Ada kolom files, ambil datanya
            c.execute("""
                INSERT INTO playlists_new (id, user_id, name, tracks, is_favorite, created_at)
                SELECT id, user_id, name, files, is_favorite, created_at FROM playlists
            """)
        else:
            # Tidak ada files, gunakan tracks kosong
            c.execute("""
                INSERT INTO playlists_new (id, user_id, name, tracks, is_favorite, created_at)
                SELECT id, user_id, name, '[]', is_favorite, created_at FROM playlists
            """)
        
        # 3. Hapus tabel lama dan rename tabel baru
        c.execute("DROP TABLE playlists")
        c.execute("ALTER TABLE playlists_new RENAME TO playlists")
        log.info("Migrasi playlists selesai.")

    # ========== HAPUS KOLOM 'files' LAMA JIKA MASIH ADA ==========
    c.execute("PRAGMA table_info(playlists)")
    cols = [row[1] for row in c.fetchall()]
    if 'files' in cols:
        log.warning("Menghapus kolom 'files' usang dari playlists...")
        # Buat tabel baru tanpa kolom files
        c.execute("""
            CREATE TABLE IF NOT EXISTS playlists_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                tracks TEXT NOT NULL DEFAULT '[]',
                is_favorite INTEGER DEFAULT 0,
                created_at TEXT DEFAULT(datetime('now'))
            )
        """)
        # Salin data dari tabel lama, abaikan kolom files
        c.execute("""
            INSERT INTO playlists_new (id, user_id, name, tracks, is_favorite, created_at)
            SELECT id, user_id, name, tracks, is_favorite, created_at FROM playlists
        """)
        c.execute("DROP TABLE playlists")
        c.execute("ALTER TABLE playlists_new RENAME TO playlists")
        log.warning("Kolom 'files' berhasil dihapus.")

    # --- MIGRASI: Perbaiki tabel boss_battles jika masih pakai party_id ---
    try:
        c.execute("PRAGMA table_info(boss_battles)")
        columns = [row[1] for row in c.fetchall()]
        if 'party_id' in columns:
            log.info("Migrasi boss_battles: party_id -> guild_id")
            c.execute("""CREATE TABLE boss_battles_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                boss_id TEXT NOT NULL,
                boss_name TEXT NOT NULL,
                boss_icon TEXT DEFAULT '🐉',
                boss_tier TEXT DEFAULT 'normal',
                boss_hp REAL DEFAULT 100,
                boss_max_hp REAL DEFAULT 100,
                boss_attack REAL DEFAULT 5,
                status TEXT DEFAULT 'active',
                started_at TEXT DEFAULT(datetime('now')),
                ended_at TEXT
            )""")
            c.execute("""INSERT INTO boss_battles_new
                (id, guild_id, boss_id, boss_name, boss_icon, boss_tier, boss_hp, boss_max_hp, boss_attack, status, started_at, ended_at)
                SELECT id, party_id, boss_id, boss_name, boss_icon, boss_tier, boss_hp, boss_max_hp, boss_attack, status, started_at, ended_at
                FROM boss_battles""")
            c.execute("DROP TABLE boss_battles")
            c.execute("ALTER TABLE boss_battles_new RENAME TO boss_battles")
            log.info("Migrasi boss_battles selesai.")
    except Exception as e:
        log.error(f"Migrasi boss_battles gagal (bisa diabaikan jika tidak perlu): {e}")
        log_crash(f"Migrasi boss_battles gagal: {e}")

    # --- Safe migration untuk kolom tambahan (schema) ---
    migrate_cols = [
        ("bio","TEXT DEFAULT ''"),
        ("avatar_emoji","TEXT DEFAULT '⚔️'"),
        ("gems","INTEGER DEFAULT 10"),
        ("longest_streak","INTEGER DEFAULT 0"),
        ("total_habits_done","INTEGER DEFAULT 0"),
        ("total_dailies_done","INTEGER DEFAULT 0"),
        ("total_todos_done","INTEGER DEFAULT 0"),
        ("total_xp_earned","INTEGER DEFAULT 0"),
        ("total_gold_earned","REAL DEFAULT 0"),
        ("boss_damage_bonus","REAL DEFAULT 0"),
        ("xp_multiplier","REAL DEFAULT 1.0"),
        ("gold_multiplier","REAL DEFAULT 1.0"),
        ("hp_damage_reduction","REAL DEFAULT 0"),
        ("has_revive","INTEGER DEFAULT 0"),
        ("mp_bonus","INTEGER DEFAULT 0"),
        ("theme","TEXT DEFAULT 'modern_dark'"),
        ("sound_enabled","INTEGER DEFAULT 1"),
        ("last_class_change", "TEXT"),
        ("reset_code", "TEXT"),
        ("reset_expiry", "TEXT"),
        ("sport_level", "INTEGER DEFAULT 1"),
        ("sport_xp", "INTEGER DEFAULT 0"),
        ("total_sport_points_earned", "INTEGER DEFAULT 0"),
        ("skill_buff_data", "TEXT DEFAULT '{}'"),
        ("class_passive_buffs", "TEXT DEFAULT '{}'"),
        ("is_admin", "INTEGER DEFAULT 0"),
        ("language", "TEXT DEFAULT 'en'")
    ]

    for col, defn in migrate_cols:
        _safe_alter(c, "users", col, defn)

    # Migrasi kolom untuk tabel lain
    _safe_alter(c, "habits", "last_action", "TEXT DEFAULT ''")
    _safe_alter(c, "dailies", "last_action", "TEXT DEFAULT ''")
    _safe_alter(c, "users", "security_question", "TEXT")
    _safe_alter(c, "users", "security_answer_hash", "TEXT")
    # ── Anti brute-force login (lockout sementara) ──
    _safe_alter(c, "users", "failed_attempts", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "locked_until", "TEXT")
    # ── Recurrence fleksibel (jadwal hari tertentu) ──
    _safe_alter(c, "habits", "repeat_days", "TEXT DEFAULT ''")
    _safe_alter(c, "dailies", "repeat_days", "TEXT DEFAULT ''")
    # ── Gamifikasi v1.3.0 Tahap 3 ──
    _safe_alter(c, "inventory", "enchant_level", "INTEGER DEFAULT 0")
    # ── P26: sistem 10 slot equipment (ala Minecraft). equip_slot=1..10 = aktif di
    # slot itu; 0 = tidak di-slot. Item boleh dobel per tipe (2 senjata sekaligus). ──
    _safe_alter(c, "inventory", "equip_slot", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "last_login_reward", "TEXT")
    _safe_alter(c, "users", "login_streak", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "selected_title", "TEXT DEFAULT ''")
    _safe_alter(c, "users", "total_crafts", "INTEGER DEFAULT 0")
    # ── Akses & Fitur Besar Tahap 4 ──
    _safe_alter(c, "users", "font_scale", "INTEGER DEFAULT 100")
    _safe_alter(c, "users", "high_contrast", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "onboarding_done", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "talent_points_spent", "INTEGER DEFAULT 0")
    # D08 local ledger: preserve legacy earned/spent; never award the same
    # five-level milestone twice, even after level loss or rebirth.
    c.execute("""CREATE TABLE IF NOT EXISTS d09_skill_receipts(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL, message_key TEXT NOT NULL,
        created_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(user_id, request_id)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS talent_progress(
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        high_milestone INTEGER NOT NULL DEFAULT 0,
        earned INTEGER NOT NULL DEFAULT 0
    )""")
    c.execute("""INSERT OR IGNORE INTO talent_progress(user_id,high_milestone,earned)
        SELECT id, max(0, coalesce(level,1)/5), max(0, coalesce(level,1)/5) FROM users""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS d08_talent_user_insert AFTER INSERT ON users BEGIN
        INSERT OR IGNORE INTO talent_progress(user_id,high_milestone,earned)
        VALUES(NEW.id,max(0,coalesce(NEW.level,1)/5),max(0,coalesce(NEW.level,1)/5)); END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS d08_talent_level_update AFTER UPDATE OF level ON users BEGIN
        INSERT OR IGNORE INTO talent_progress(user_id,high_milestone,earned)
        VALUES(NEW.id,max(0,coalesce(OLD.level,1)/5),max(0,coalesce(OLD.level,1)/5));
        UPDATE talent_progress SET
            earned=earned+max(0, coalesce(NEW.level,1)/5-high_milestone),
            high_milestone=max(high_milestone, coalesce(NEW.level,1)/5)
        WHERE user_id=NEW.id; END""")
    # M09b: jumlah member saat reward boss dibuat — server menghitung ulang
    # reward dari katalog dibagi angka ini. Baris lama default 1.
    _safe_alter(c, "boss_rewards", "member_count", "INTEGER DEFAULT 1")
    _safe_alter(c, "users", "dashboard_widgets", "TEXT DEFAULT ''")
    _safe_alter(c, "users", "gemini_api_key", "TEXT DEFAULT ''")
    _safe_alter(c, "users", "cloud_user_id", "TEXT")
    _safe_alter(c, "users", "is_cloud_shadow", "INTEGER DEFAULT 0")
    _safe_alter(c, "friends", "cloud_id", "TEXT")
    _safe_alter(c, "notifications", "cloud_id", "TEXT")
    _safe_alter(c, "couple_relationships", "cloud_id", "TEXT")
    _safe_alter(c, "couple_relationships", "cloud_status", "TEXT")
    _safe_alter(c, "couple_relationships", "cloud_ended_at", "TEXT")
    _safe_alter(c, "couple_relationships", "cloud_grace_ends_at", "TEXT")
    _safe_alter(c, "love_spaces", "cloud_id", "TEXT")
    _safe_alter(c, "love_space_photos", "cloud_id", "TEXT")
    _safe_alter(c, "love_space_photos", "cloud_storage_path", "TEXT")
    _safe_alter(c, "love_space_photos", "sync_status", "TEXT DEFAULT 'local'")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_cloud_id ON users(cloud_user_id) WHERE cloud_user_id IS NOT NULL")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_friends_cloud_id ON friends(cloud_id) WHERE cloud_id IS NOT NULL")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_cloud_id ON notifications(cloud_id) WHERE cloud_id IS NOT NULL")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_couple_cloud_id ON couple_relationships(cloud_id) WHERE cloud_id IS NOT NULL")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_love_space_cloud_id ON love_spaces(cloud_id) WHERE cloud_id IS NOT NULL")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_love_photo_cloud_id ON love_space_photos(cloud_id) WHERE cloud_id IS NOT NULL")
    # Phase 4A cloud-native shared Love Space mirrors.
    for love_table in (
        "relationship_profiles","relationship_events","relationship_memories",
        "relationship_checkins","relationship_prompt_responses",
        "relationship_prompt_favorites","relationship_weekly_reviews",
        "relationship_bucket_items","menstrual_settings","menstrual_cycles"
    ):
        _safe_alter(c,love_table,"cloud_id","TEXT")
        _safe_alter(c,love_table,"cloud_updated_at","TEXT")
        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{love_table}_cloud_id ON {love_table}(cloud_id) WHERE cloud_id IS NOT NULL")
    # ── A09: catatan, ikon, lokasi, Special Day & pengingat pada acara Love Space ──
    # (kolom `notes` sudah ada sejak awal, tetapi dulu tidak pernah bisa diisi karena
    #  UI tidak punya input-nya — bug itu ditutup di A09.)
    _safe_alter(c, "relationship_events", "icon", "TEXT DEFAULT ''")
    _safe_alter(c, "relationship_events", "location", "TEXT DEFAULT ''")
    _safe_alter(c, "relationship_events", "is_special", "INTEGER DEFAULT 0")
    _safe_alter(c, "relationship_events", "recurring", "TEXT DEFAULT 'none'")
    _safe_alter(c, "relationship_events", "remind_days_before", "INTEGER DEFAULT 0")
    _safe_alter(c, "relationship_events", "updated_at", "TEXT DEFAULT ''")
    # ── A10: kenangan & bucket list jadi fitur matang ─────────────────────
    #  memories : emoji bisa dipilih (dulu selalu hardcoded 💖), tag, favorit,
    #             tautan foto dari galeri, jejak waktu ubah.
    #  bucket   : catatan, prioritas, target tanggal (kolom target_date &
    #             category sudah ada sejak awal → _safe_alter hanya memastikan),
    #             serta promoted_memory_id penanda "sudah disimpan jadi kenangan".
    for _tab, _col, _defn in (
        ("relationship_memories", "emoji", "TEXT DEFAULT ''"),
        ("relationship_memories", "tags", "TEXT DEFAULT ''"),
        ("relationship_memories", "is_favorite", "INTEGER DEFAULT 0"),
        ("relationship_memories", "photo_id", "INTEGER"),
        ("relationship_memories", "updated_at", "TEXT DEFAULT ''"),
        ("relationship_bucket_items", "category", "TEXT DEFAULT 'dream'"),
        ("relationship_bucket_items", "target_date", "TEXT"),
        ("relationship_bucket_items", "notes", "TEXT DEFAULT ''"),
        ("relationship_bucket_items", "priority", "INTEGER DEFAULT 0"),
        ("relationship_bucket_items", "updated_at", "TEXT DEFAULT ''"),
        ("relationship_bucket_items", "promoted_memory_id", "INTEGER DEFAULT 0"),
    ):
        _safe_alter(c, _tab, _col, _defn)
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_memories_user_fav ON relationship_memories(user_id, is_favorite)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_relationship_bucket_items_user_due ON relationship_bucket_items(user_id, is_done, target_date)")
    # ── A11: connection · cycle · gallery diprofesionalkan ───────────────
    #  cycles : `notes` (catatan per siklus) sudah ada sejak awal → _safe_alter
    #           hanya memastikan; `updated_at` baru = jejak audit saat edit.
    #  albums : `cover_photo_id` = foto sampul album (0 = tanpa cover → UI
    #           memakai foto pertama album).
    for _tab, _col, _defn in (
        ("menstrual_cycles", "notes", "TEXT DEFAULT ''"),
        ("menstrual_cycles", "updated_at", "TEXT DEFAULT ''"),
        ("love_albums", "cover_photo_id", "INTEGER DEFAULT 0"),
    ):
        _safe_alter(c, _tab, _col, _defn)
    c.execute("CREATE INDEX IF NOT EXISTS idx_menstrual_cycles_user_start "
              "ON menstrual_cycles(user_id, start_date)")

    # ── A12: reminders — pengulangan TAHUNAN (ulang tahun / anniversary) ────
    #  repeat_until : batas akhir pengulangan (sudah didukung get_next_reminder_datetime
    #                 & whitelist update_reminder, tetapi KOLOMNYA belum pernah dibuat —
    #                 jadi setiap perubahan repeat_until selama ini gagal "no such column").
    #  source_ref   : penanda asal pengingat (mis. `love_event:12`, `love_profile:start_date`)
    #                 supaya "Buat pengingat" dari Love Space bersifat idempoten —
    #                 klik dua kali memperbarui pengingat yang sama, bukan menggandakan.
    for _tab, _col, _defn in (
        ("reminders", "repeat_until", "TEXT"),
        ("reminders", "source_ref", "TEXT DEFAULT ''"),
    ):
        _safe_alter(c, _tab, _col, _defn)
    c.execute("CREATE INDEX IF NOT EXISTS idx_reminders_source_ref "
              "ON reminders(user_id, source_ref)")
    #  CATATAN: indeks `idx_love_albums_user_cover` dipindah ke bawah pembuatan tabel
    #  `love_albums` (A12) — di posisi lama ia dijalankan sebelum tabelnya ada sehingga
    #  database BARU gagal init ("no such table: main.love_albums").
    _safe_alter(c, "sport_activities", "calories_burned", "INTEGER DEFAULT 0")
    _safe_alter(c, "sport_activities", "duration_minutes", "INTEGER DEFAULT 30")
    _safe_alter(c, "habits", "folder_id", "INTEGER")
    _safe_alter(c, "dailies", "folder_id", "INTEGER")
    _safe_alter(c, "todos", "folder_id", "INTEGER")
    _safe_alter(c, "sport_activities", "folder_id", "INTEGER")
    _safe_alter(c, "economy_items", "folder_id", "INTEGER")
    _safe_alter(c, "debts", "penalty_applied", "INTEGER DEFAULT 0")
    _safe_alter(c, "debts", "penalty_amount", "INTEGER DEFAULT 0")
    _safe_alter(c, "debts", "name", "TEXT NOT NULL")
    _safe_alter(c, 'health_logs', 'water_ml', 'INTEGER DEFAULT 0')
    _safe_alter(c, 'health_logs', 'weight_kg', 'REAL DEFAULT 0')
    _safe_alter(c, 'health_logs', 'resting_hr', 'INTEGER DEFAULT 0')
    _safe_alter(c, 'health_logs', 'stress_level', "TEXT DEFAULT 'normal'")
    _safe_alter(c, "users", "total_tasks_completed", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "total_gold_spent", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "currency", "TEXT DEFAULT 'IDR'")
    _safe_alter(c, "health_logs", "net_calories", "REAL DEFAULT 0")
    # P52: tinggi badan per-hari di health_logs untuk tren 7 hari
    # (dulu hanya tersimpan sebagai nilai goal tunggal di user_health_goals).
    _safe_alter(c, "health_logs", "height_cm", "REAL")
    _safe_alter(c, "user_health_goals", "height_cm", "INTEGER DEFAULT 170")
    _safe_alter(c, "user_health_goals", "weight_kg", "REAL DEFAULT 70")
    _safe_alter(c, "user_health_goals", "age", "INTEGER DEFAULT 25")
    _safe_alter(c, "user_health_goals", "gender", "TEXT DEFAULT 'Laki-laki'")
    _safe_alter(c, "user_health_goals", "activity_factor", "REAL DEFAULT 1.55")
    _safe_alter(c, "users", "is_admin", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "rebirth_count", "INTEGER DEFAULT 0")
    _safe_alter(c, "economy_items", "sort_order", "INTEGER DEFAULT 0")
    _safe_alter(c, "food_logs", "sort_order", "INTEGER DEFAULT 0")
    _safe_alter(c, "dailies", "fail_streak", "INTEGER DEFAULT 0")
    _safe_alter(c, "habits", "fail_streak", "INTEGER DEFAULT 0")  # C08: streak gagal nyata
    _safe_alter(c, "messages", "deleted_by", "TEXT DEFAULT ''")
    # Phase 4B.1 direct-chat reply/edit/delete/reaction cache.
    _safe_alter(c,"messages","reply_to_id","INTEGER")
    _safe_alter(c,"messages","edited_at","TEXT")
    _safe_alter(c,"messages","deleted_at","TEXT")
    _safe_alter(c,"cloud_messages","reply_to_cloud_id","TEXT")
    _safe_alter(c,"cloud_messages","edited_at","TEXT")
    _safe_alter(c,"cloud_messages","deleted_at","TEXT")
    _safe_alter(c,"cloud_conversations","unread_count","INTEGER DEFAULT 0")
    _safe_alter(c,"cloud_conversations","last_message_at","TEXT")
    _safe_alter(c,"cloud_conversations","last_message_preview","TEXT DEFAULT ''")
    _safe_alter(c,"chat_attachments_cache","thumbnail_data","BLOB")
    _safe_alter(c, "note_folders", "parent_id", "INTEGER DEFAULT NULL")
    _safe_alter(c, "reminders", "repeat_type", "TEXT DEFAULT 'none'")
    _safe_alter(c, "reminders", "repeat_days", "TEXT DEFAULT ''")
    _safe_alter(c, "users", "has_spyglass", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "crit_chance", "INTEGER DEFAULT 10")
    _safe_alter(c, "guilds", "crit_chance", "INTEGER DEFAULT 0")
    _safe_alter(c, "boss_battles", "boss_crit_chance", "INTEGER DEFAULT 15")
    _safe_alter(c, "users", "block_chance", "INTEGER DEFAULT 20")
    _safe_alter(c, "users", "block_strength", "INTEGER DEFAULT 10")
    _safe_alter(c, "users", "ultimate_last_used", "TEXT")
    _safe_alter(c, "users", "boss_attacks_today", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "boss_attacks_date", "TEXT")
    _safe_alter(c, "boss_battles", "participants", "TEXT")
    _safe_alter(c, "boss_battles", "attack_counts", "TEXT")
    _safe_alter(c, "boss_battles", "raid_leader_id", "INTEGER")
    _safe_alter(c, "guilds", "boss_defeated_today", "INTEGER DEFAULT 0")
    _safe_alter(c, "guilds", "boss_defeated_date", "TEXT")
    _safe_alter(c, "dailies", "freeze_slots", "INTEGER DEFAULT 0")
    _safe_alter(c, "playlists", "is_favorite", "INTEGER DEFAULT 0")
    _safe_alter(c, "playlists", "tracks", "TEXT NOT NULL DEFAULT '[]'")
    _safe_alter(c, "playlists", "is_blend", "INTEGER DEFAULT 0")
    _safe_alter(c, "playlists", "updated_at", "TEXT DEFAULT ''")
    _safe_alter(c, "notes", "zoom_level", "INTEGER DEFAULT 100")
    _safe_alter(c, "users", "is_locked", "INTEGER DEFAULT 0")
    _safe_alter(c, "users", "locked_at", "TEXT")
    _safe_alter(c, "users", "last_tracking_date", "TEXT")
    # ── Learning: ukuran font chat & studio per user ──
    _safe_alter(c, "users", "learning_chat_font", "INTEGER DEFAULT 13")
    _safe_alter(c, "users", "learning_studio_font", "INTEGER DEFAULT 14")
    # ── A06: daftar artefak Studio — waktu perubahan terakhir (rename/duplikat) ──
    # ── A15: ikon & deskripsi notebook tersimpan (dulu hanya di UI, hilang saat
    #  dikirim ke server → rail kiri Learning selalu menampilkan 📚).
    _safe_alter(c, "learning_notebooks", "icon", "TEXT DEFAULT '📚'")
    _safe_alter(c, "learning_notebooks", "description", "TEXT DEFAULT ''")
    _safe_alter(c, "learning_notebooks", "updated_at", "TEXT DEFAULT ''")
    _safe_alter(c, "learning_generations", "updated_at", "TEXT DEFAULT ''")
    # ── Supplies: link ke kategori Economy (full-link integration) ──
    _safe_alter(c, "supplies_items", "economy_category", "TEXT DEFAULT ''")
    # ── Love Space: profil couple DUA sisi (kamu + pasangan, gender terintegrasi) ──
    _safe_alter(c, "relationship_profiles", "my_name", "TEXT DEFAULT ''")
    _safe_alter(c, "relationship_profiles", "my_gender", "TEXT DEFAULT 'male'")
    _safe_alter(c, "relationship_profiles", "my_age", "INTEGER DEFAULT 25")
    _safe_alter(c, "relationship_profiles", "my_birthdate", "TEXT")
    _safe_alter(c, "relationship_profiles", "partner_birthdate", "TEXT")
    # ── Love Space Gallery: album pribadi & bersama pasangan ──
    c.execute("""CREATE TABLE IF NOT EXISTS love_albums(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'personal',
        created_at TEXT DEFAULT(datetime('now')),
        updated_at TEXT DEFAULT(datetime('now'))
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_albums_user ON love_albums(user_id, scope)")
    # A11/A12: `cover_photo_id` WAJIB dipastikan di sini (bukan hanya di blok migrasi atas)
    # karena pada database BARU tabel `love_albums` belum ada saat blok itu berjalan —
    # _safe_alter-nya diam-diam tidak melakukan apa pun sehingga kolomnya hilang.
    _safe_alter(c, "love_albums", "cover_photo_id", "INTEGER DEFAULT 0")
    # A11/A12: indeks sampul album (dibuat SETELAH tabelnya ada — lihat catatan di
    # blok migrasi atas; urutan ini wajib supaya database baru bisa init).
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_albums_user_cover "
              "ON love_albums(user_id, cover_photo_id)")
    c.execute("""CREATE TABLE IF NOT EXISTS love_album_items(
        album_id INTEGER NOT NULL,
        photo_id INTEGER NOT NULL,
        added_at TEXT DEFAULT(datetime('now')),
        PRIMARY KEY(album_id, photo_id)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_album_items_photo ON love_album_items(photo_id)")
    # ── Performa: index pencarian foto per pemilik & album ──
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_photos_owner ON love_space_photos(owner_user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_love_photos_space ON love_space_photos(love_space_id)")

    for col, defn in [("level", "INTEGER DEFAULT 1"),
                      ("exp", "INTEGER DEFAULT 0"),
                      ("buff_xp", "REAL DEFAULT 0"),
                      ("buff_gold", "REAL DEFAULT 0"),
                      ("buff_damage", "REAL DEFAULT 0")]:
        try: c.execute(f"ALTER TABLE guilds ADD COLUMN {col} {defn}")
        except: pass

    for col, defn in [("level", "INTEGER DEFAULT 1"),
                      ("exp", "INTEGER DEFAULT 0"),
                      ("hunger", "INTEGER DEFAULT 100"),
                      ("last_fed", "TEXT"),
                      # L05 (v1.7.4): epoch detik pemakaian skill aktif (cooldown).
                      ("skill_used_at", "INTEGER DEFAULT 0")]:
        try: c.execute(f"ALTER TABLE user_pets ADD COLUMN {col} {defn}")
        except: pass

    # Tambahkan sort_order untuk drag & drop reorder
    for table in ["habits", "dailies", "todos", "sport_activities"]:
        _safe_alter(c, table, "sort_order", "INTEGER DEFAULT 0")

    # ── Task Folders (for organize habits/dailies/todos/sport) ────────────────
    c.execute("""CREATE TABLE IF NOT EXISTS task_folders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        mode TEXT NOT NULL,
        name TEXT NOT NULL,
        icon TEXT DEFAULT '📁',
        collapsed INTEGER DEFAULT 0,
        created_at TEXT DEFAULT(datetime('now')),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")

    # ========== DATA MIGRATION (hanya untuk database baru/kosong) ==========
    # CEK: Apakah database sudah memiliki data?
    table_check = c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    is_new_db = True
    if table_check:
        user_count = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count > 0:
            is_new_db = False
            log.warning(f"Database sudah terisi ({user_count} user), skip initial data insertion.")

    # ========== HANYA UNTUK DATABASE BARU ==========
    log.info("Database baru, menjalankan migrasi data...")

    # Inisialisasi achievements
    init_achievements()

    # ========== MIGRASI ACHIEVEMENT ==========
    migrate_achievements()

    # ========== MIGRASI REDEEM CODES ==========
    migrate_redeem_codes()

    # Tambah makanan default
    cur = c.execute("SELECT name FROM food_items WHERE is_custom = 0")
    existing_default_names = {row[0] for row in cur.fetchall()}
    new_foods_added = 0
    for food in DEFAULT_FOODS:
        name_id = food[0]   # ambil nama Indonesia
        if name_id not in existing_default_names:
            c.execute(
                "INSERT INTO food_items(name, icon, calories, protein, carbs, fat, is_custom) "
                "VALUES(?,?,?,?,?,?,?)",
                (name_id, food[2], food[3], food[4], food[5], food[6], 0)
            )
            new_foods_added += 1
    if new_foods_added > 0:
        log.info(f"Menambahkan {new_foods_added} makanan default baru.")
    else:
        log.warning("Tidak ada makanan default baru, skip.")

    # v1.6.5: sinkron nilai gizi default ke kanonik hasil dedupe + koreksi.
    # Idempoten & aman untuk DB lama: hanya baris is_custom=0 yg disentuh,
    # makanan custom user tidak pernah diubah. Dipasang SETELAH seed agar
    # item baru pun langsung bernilai kanonik. ──
    for food in DEFAULT_FOODS:
        c.execute(
            "UPDATE food_items SET icon=?, calories=?, protein=?, carbs=?, fat=? "
            "WHERE name=? AND is_custom=0",
            (food[2], food[3], food[4], food[5], food[6], food[0]))
    # v1.6.5: gabung duplikat semantik (beda nama, makanan sama). Log & resep
    # user dipindah ke entri kanonik dulu, baru baris ganda dihapus. ──
    for _dupe, _canon in (
        ("Kopi Susu Aren", "Kopi Susu Gula Aren"),
        ("Yogurt Greek", "Greek Yogurt"),
        ("Es Soda Gembira", "Soda Gembira"),
    ):
        _d = c.execute(
            "SELECT id FROM food_items WHERE name=? AND is_custom=0", (_dupe,)).fetchone()
        _k = c.execute(
            "SELECT id FROM food_items WHERE name=? AND is_custom=0", (_canon,)).fetchone()
        if _d and _k and _d[0] != _k[0]:
            c.execute("UPDATE food_logs SET food_id=? WHERE food_id=?", (_k[0], _d[0]))
            c.execute("UPDATE recipe_items SET food_id=? WHERE food_id=?", (_k[0], _d[0]))
            c.execute("DELETE FROM food_items WHERE id=?", (_d[0],))
            log.info(f"Menggabung makanan duplikat '{_dupe}' -> '{_canon}'.")

    # ── P47 FIX (bug "Invalid or expired code" untuk SEMUA kode default) ──
    # Dulu: blok ini hanya jalan bila tabel redeem_codes KOSONG, padahal
    # migrate_redeem_codes() di atas sudah mengisi 15 kode baru SEBELUM blok
    # ini dievaluasi → COUNT(*) != 0 → 5 kode default (termasuk kode admin
    # ADMINADMINADMIN) TIDAK PERNAH di-seed, baik di DB baru MAUPUN lama.
    # Sekarang: INSERT OR IGNORE per kode → idempoten, bebas urutan, dan
    # sekalian memulihkan kode default yang hilang di database user lama. ──
    default_codes = [
        ("ADMINADMINADMIN", "admin", 0, None, 1),
        ("WELCOME100", "xp", 100, None, 1),
        ("STARTGOLD", "gold", 500, None, 1),
        ("WOODSWORD", "item", 0, "wooden_sword", 1),
        ("GOLDENAPPLE", "item", 0, "golden_apple", 1),
    ]
    for code, rtype, rval, ritem, onetime in default_codes:
        try:
            c.execute(
                "INSERT OR IGNORE INTO redeem_codes(code, reward_type, reward_value, reward_item, is_one_time) VALUES(?,?,?,?,?)",
                (code, rtype, rval, ritem, onetime)
            )
        except Exception:
            pass

    # ── P47: migrasi riwayat lama — kode yang sudah ditandai used_by (semantik
    # lama: global) dipindah ke tabel per-user redeem_code_redemptions, agar
    # status "sudah ditukar" milik user lama tetap dikenali setelah update. ──
    try:
        c.execute(
            """INSERT OR IGNORE INTO redeem_code_redemptions(code_id, user_id, redeemed_at)
               SELECT id, used_by, COALESCE(used_at, datetime('now'))
               FROM redeem_codes WHERE used_by IS NOT NULL"""
        )
    except Exception:
        pass

    # ── OPTIMASI: Buat indeks untuk mempercepat query ─────────────────────────
    c.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_user_id ON activity_log(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_created_at ON activity_log(created_at)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_food_logs_user_log ON food_logs(user_id, log_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_food_logs_user_id ON food_logs(user_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_health_logs_user_log ON health_logs(user_id, log_date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_health_logs_user_id ON health_logs(user_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_water_logs_user_log ON water_logs(user_id, log_date)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_sport_activities_user_done ON sport_activities(user_id, done_today, last_done)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sport_activities_user_id ON sport_activities(user_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_economy_items_user_date ON economy_items(user_id, date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_economy_items_user_type ON economy_items(user_id, type)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_habits_user_id ON habits(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dailies_user_id ON dailies(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_todos_user_id ON todos(user_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_user_pets_user_active ON user_pets(user_id, is_active)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_guild_members_guild ON guild_members(guild_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_guild_members_user ON guild_members(user_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_messages_users ON messages(sender_id, receiver_id)")
    
    c.execute("CREATE INDEX IF NOT EXISTS idx_debts_user_paid ON debts(user_id, is_paid)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_debt_notes_user_status ON debt_notes(user_id, status)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_habits_sort_order ON habits(user_id, sort_order)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dailies_sort_order ON dailies(user_id, sort_order)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_todos_sort_order ON todos(user_id, sort_order)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sport_activities_sort_order ON sport_activities(user_id, sort_order)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sport_rep_logs_user_act_date ON sport_rep_logs(user_id, activity_id, log_date)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_economy_items_sort_order ON economy_items(user_id, sort_order)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_food_logs_sort_order ON food_logs(user_id, sort_order)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_folder ON notes(user_id, folder_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_archived ON notes(user_id, is_archived)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_note_folders_parent ON note_folders(parent_id)")

    c.execute("CREATE INDEX IF NOT EXISTS idx_habits_last_done ON habits(user_id, last_done)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dailies_last_done ON dailies(user_id, last_done)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_task_history_user_date ON task_history(user_id, task_type, action_date)")

    # ========== M03: prasyarat skema row-level (G3 + G4) ==========
    # Dijalankan SETELAH seed data supaya baris hasil seeding ikut ter-backfill.
    _install_sync_tables(c)
    _install_sync_columns(c, list(SYNC_TABLES))

    # Nyalakan kembali foreign key.
    #
    # Commit-nya HARUS lebih dulu. SQLite mengabaikan perubahan
    # `PRAGMA foreign_keys` yang dijalankan di dalam transaksi — tanpa
    # diam-diam, tanpa error. Sebelumnya pragma ini dieksekusi saat transaksi
    # migrasi masih terbuka, jadi nilainya tetap OFF dari baris di atas, dan
    # karena koneksi ini di-pool maka FK mati seumur hidup proses: setiap
    # ON DELETE CASCADE tidak pernah jalan dan constraint tidak pernah
    # ditegakkan.
    conn.commit()
    c.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    conn.close()
    log.info(f"Ready: {DB_PATH}")

    # Refresh derived fields for pre-existing users of rebalanced D08 nodes.
    # Keys and unlock rows stay untouched; this is safe to repeat at startup.
    for row in c.execute("SELECT DISTINCT user_id FROM user_talents WHERE talent_key IN ('mage_t3_hex','healer_t3_holy','rogue_t3_assassin')").fetchall():
        try:
            recalculate_all_buffs(row["user_id"])
        except Exception as exc:
            log.warning("D08 talent buff refresh failed for user %s: %s", row["user_id"], exc)

    for row in c.execute("SELECT id FROM users WHERE avatar_class IN ('healer','rogue') AND COALESCE(is_locked,0)=0").fetchall():
        try:
            update_class_passive_buffs(row["id"])
        except Exception as exc:
            log.warning("D09 passive refresh failed for user %s: %s", row["id"], exc)

    # ── Migrasi SATU KALI (ditandai PRAGMA user_version=1) ──
    # 1) migrate_sort_order: backfill sort_order hanya SEKALI — bukan tiap
    #    startup! (Dulu dipanggil setiap init sehingga urutan manual hasil
    #    tombol ⬆/⬇ selalu tertimpa oleh urutan created_at saat restart.)
    # 2) Urutkan ulang economy_items per user+folder: TERBARU di paling atas
    #    (date DESC, created_at DESC). Ekspektasi user: entri terakhir
    #    ditambahkan tampil paling atas, bukan tanggal paling lama.
    try:
        uv = c.execute("PRAGMA user_version").fetchone()[0]
        if uv < 1:
            migrate_sort_order()
            rows = c.execute(
                """SELECT id, user_id, folder_id FROM economy_items
                   ORDER BY user_id, folder_id, date DESC, created_at DESC, id DESC"""
            ).fetchall()
            counters = {}
            for r in rows:
                key = (r["user_id"], r["folder_id"])
                pos = counters.get(key, 0)
                c.execute("UPDATE economy_items SET sort_order=? WHERE id=?", (pos, r["id"]))
                counters[key] = pos + 1
            c.execute("PRAGMA user_version = 1")
            log.info("Migrasi urutan economy_items (terbaru di atas) selesai.")
    except Exception as e:
        log.error(f"Migrasi urutan economy_items gagal (aman diabaikan): {e}")

# ========== KODE REDEEM BARU ==========
NEW_REDEEM_CODES = [
    ("FREEXP200", "xp", 200, None, 1),
    ("FREEGOLD500", "gold", 500, None, 1),
    ("FREEPOTION", "item", 0, "health_potion", 1),
    ("FREESWORD", "item", 0, "iron_sword", 1),
    ("BIGBONUS", "gold", 1000, None, 1),
    # ── 🆕 v1.4.0 — Redeem baru (shop items baru & bonus) ──
    ("BRONZE70", "item", 0, "bronze_sword", 1),
    ("STEEL250", "item", 0, "steel_helm", 1),
    ("TRAVEL190", "item", 0, "travelers_boots", 1),
    ("ARCANE450", "item", 0, "arcane_ring", 1),
    ("BERRYPIE", "item", 0, "berry_pie", 1),
    ("MANACOOKIE", "item", 0, "mana_cookie", 1),
    ("FROST550", "item", 0, "frost_guard", 1),
    ("VOID800", "item", 0, "void_core", 1),
    ("SCHOLAR500", "item", 0, "scholar_crown", 1),
    ("EMBER400", "item", 0, "ember_charm", 1),
    # ── 🆕 v1.7.4 (L03) — 3 kode baru: pet SECRET via kode, gold besar, item langka ──
    ("VOIDHATCH", "pet", 0, "void_dragon", 1),
    ("ROYALVAULT", "gold", 25000, None, 1),
    ("BLAZECODE", "item", 0, "inferno_blade", 1),
]

def migrate_redeem_codes():
    """Tambahkan kode redeem baru jika belum ada."""
    conn = get_conn()
    cur = conn.cursor()
    for code, rtype, rval, ritem, onetime in NEW_REDEEM_CODES:
        existing = cur.execute("SELECT id FROM redeem_codes WHERE code = ?", (code,)).fetchone()
        if not existing:
            try:
                cur.execute(
                    "INSERT INTO redeem_codes(code, reward_type, reward_value, reward_item, is_one_time) VALUES(?,?,?,?,?)",
                    (code, rtype, rval, ritem, onetime)
                )
            except:
                pass
    conn.commit()
    conn.close()
    log.info(f"Migrated {len(NEW_REDEEM_CODES)} new redeem codes.")

# ========== KONSTANTA TABEL YANG DI-EKSPOR ==========
EXPORT_TABLES = [
    'task_folders',
    'note_folders',
    'food_items',
    'recipes',
    'habits',
    'dailies',
    'todos',
    'sport_activities',
    'notes',
    'recipe_items',
    'food_logs',
    'user_food_favorites',
    'economy_items',
    'economy_budgets',
    'debts',
    'savings',
    'investments',
    'subscriptions',
    'water_logs',
    'health_logs',
    'user_nutrition_goals',
    'user_water_goals',
    'user_health_goals',
    'task_history',
    'pomodoro_sessions',
    'sport_rep_logs',
    'calendar_notes',
    'reminders',
    'supplies_items',
    'supplies_tx',
    'relationship_profiles',
    'relationship_events',
    'relationship_memories',
    'relationship_checkins',
    'relationship_prompt_responses',
    'relationship_prompt_favorites',
    'relationship_weekly_reviews',
    'relationship_bucket_items',
    'menstrual_settings',
    'menstrual_cycles',
]

# ========== M03: tabel yang diberi kolom identitas & tombstone ==========
# EXPORT_TABLES + debt_notes. debt_notes sengaja BELUM dimasukkan ke
# EXPORT_TABLES (G10 masih terbuka) — lihat catatan di _install_sync_columns.
SYNC_TABLES = tuple(EXPORT_TABLES) + ("debt_notes",)

# ========== EKSPOR ==========
def export_tracker_data(user_id, allow_admin=False, include_local_agenda=True):
    conn = get_conn()
    # Cek admin. Larangan ini menjaga vektor curang: admin mengekspor lalu
    # mengimpor kembali data tracker untuk memanipulasi statistik. Sebuah
    # BACKUP tidak termasuk vektor itu — ia baca-saja, tidak menulis apa pun,
    # dan menolak admin di sini berarti admin tidak punya cadangan data sama
    # sekali (melanggar P6). Karena itu hanya jalur backup yang boleh meminta
    # allow_admin=True; default tetap False supaya semua pemanggil lama tidak
    # berubah perilaku sedikit pun.
    u = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if u and u["is_admin"] and not allow_admin:
        conn.close()
        raise PermissionError("Admin tidak diperbolehkan mengekspor data tracker.")
    
    data = {"version": 1, "tables": {}}
    
    for table in EXPORT_TABLES:
        if table == "recipe_items":
            # Ambil recipe_items yang terkait dengan recipes milik user, sertakan food_name
            rows = conn.execute("""
                SELECT ri.*, fi.name as food_name
                FROM recipe_items ri
                JOIN recipes r ON ri.recipe_id = r.id
                JOIN food_items fi ON ri.food_id = fi.id
                WHERE r.user_id = ?
            """, (user_id,)).fetchall()
        elif table == "food_items":
            # Hanya custom food
            rows = conn.execute(
                "SELECT * FROM food_items WHERE user_id=? AND is_custom=1",
                (user_id,)
            ).fetchall()
        elif table == "food_logs":
            # Ambil food_logs beserta nama makanan (untuk mapping default food nanti)
            rows = conn.execute("""
                SELECT fl.*, fi.name as food_name
                FROM food_logs fl
                LEFT JOIN food_items fi ON fl.food_id = fi.id
                WHERE fl.user_id = ?
            """, (user_id,)).fetchall()
        elif table == "user_food_favorites":
            # Sertakan nama + flag custom agar impor bisa mapping ulang food_id.
            rows = conn.execute("""
                SELECT uf.*, fi.name as food_name, fi.is_custom as food_custom
                FROM user_food_favorites uf
                JOIN food_items fi ON uf.food_id = fi.id
                WHERE uf.user_id = ?
            """, (user_id,)).fetchall()
        else:
            # Tabel lain yang memiliki kolom user_id
            rows = conn.execute(f"SELECT * FROM {table} WHERE user_id=?", (user_id,)).fetchall()
        
        list_rows = [dict(r) for r in rows]
        # Hapus kolom user_id dari setiap baris (jika ada)
        for row in list_rows:
            row.pop('user_id', None)
        
        data["tables"][table] = list_rows

    if include_local_agenda:
        rows = conn.execute("SELECT id,agenda_date,title,description,completed,local_time,reminder_enabled,reminder_delivered_at,created_at,updated_at FROM calendar_agenda_items WHERE user_id=?", (user_id,)).fetchall()
        data["local_calendar_agenda"] = [dict(row) for row in rows]
    conn.close()
    return data

# ========== BERSIHKAN DATA TRACKER ==========
def _clear_tracker_data_conn(conn, user_id):
    """Hapus tracker memakai koneksi aktif agar import dapat benar-benar atomik."""
    conn.execute(
        "DELETE FROM recipe_items WHERE recipe_id IN (SELECT id FROM recipes WHERE user_id=?)",
        (user_id,)
    )
    for table in EXPORT_TABLES:
        if table == 'recipe_items':
            continue
        conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


def clear_tracker_data(user_id):
    """Hapus semua data tracker user (tanpa menyentuh data akun)."""
    conn = get_conn()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        _clear_tracker_data_conn(conn, user_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _foreign_keys_on(conn)
        conn.close()

# ========== HELPER: DAPATKAN ID DEFAULT FOOD BERDASARKAN NAMA ==========
@retry_on_lock
def set_food_favorite(user_id, food_id, fav):
    """Tandai/hapus favorit. Idempoten; abaikan food_id tak dikenal."""
    conn = get_conn()
    try:
        fid = int(food_id)
    except (TypeError, ValueError):
        conn.close()
        return {"ok": False}
    exists = conn.execute("SELECT id FROM food_items WHERE id=?", (fid,)).fetchone()
    if not exists:
        conn.close()
        return {"ok": False}
    if fav:
        conn.execute("INSERT OR IGNORE INTO user_food_favorites(user_id, food_id) VALUES(?,?)",
                     (user_id, fid))
    else:
        conn.execute("DELETE FROM user_food_favorites WHERE user_id=? AND food_id=?",
                     (user_id, fid))
    conn.commit()
    conn.close()
    return {"ok": True, "fav": bool(fav)}

def get_favorite_foods(user_id):
    """Baris food_items yg difavoritkan user (urutan nama)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT fi.* FROM user_food_favorites uf
        JOIN food_items fi ON fi.id = uf.food_id
        WHERE uf.user_id = ? ORDER BY fi.name""", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_recent_foods(user_id, limit=10):
    """Makanan berbeda yg terakhir dicatat (dari food_logs, terbaru dulu)."""
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 10
    conn = get_conn()
    rows = conn.execute("""
        SELECT fi.*, MAX(fl.id) AS _r FROM food_logs fl
        JOIN food_items fi ON fi.id = fl.food_id
        WHERE fl.user_id = ?
        GROUP BY fl.food_id ORDER BY _r DESC LIMIT ?""", (user_id, limit)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d.pop("_r", None)
        out.append(d)
    return out

def get_default_food_id_by_name(name):
    """Cari ID makanan default (is_custom=0) berdasarkan nama."""
    conn = get_conn()
    row = conn.execute(
        "SELECT id FROM food_items WHERE is_custom=0 AND name=?",
        (name,)
    ).fetchone()
    conn.close()
    return row["id"] if row else None

# ========== IMPOR ==========
def import_tracker_data(user_id, data, preserve_progress=False):
    """Impor data tracker ke ``user_id``.

    Impor manual lama tetap mereset progres. Sinkronisasi cloud memakai
    ``preserve_progress=True`` agar streak, status selesai, dan history tetap utuh.
    """
    conn = get_conn()
    # Cek admin
    u = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if u and u["is_admin"]:
        conn.close()
        raise PermissionError("Admin tidak diperbolehkan mengimpor data tracker.")
    
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        # 1. Hapus data lama pada transaksi yang sama. Jika import gagal,
        # rollback menjaga data lokal lama tetap utuh.
        _clear_tracker_data_conn(conn, user_id)
        
        # 2. Mapping untuk foreign key
        mapping = {
            'task_folders': {},
            'note_folders': {},
            'food_items': {},      # hanya custom yang di-insert
            'recipes': {},
            'habits': {},
            'dailies': {},
            'todos': {},
            'sport_activities': {},
            'notes': {},
        }
        # Mapping khusus task_history
        task_mapping = {
            'habit': {},
            'daily': {},
            'todo': {},
            'sport': {},
        }
        
        # 3. Insert parent tables (tanpa FK ke tabel lain dalam export)
        parent_tables = ['task_folders', 'note_folders', 'food_items', 'recipes']
        note_folder_parents = {}
        for table in parent_tables:
            rows = data['tables'].get(table, [])
            for row in rows:
                old_parent = row.get('parent_id')  
                insert_row = {k: v for k, v in row.items() if k != 'id'}
                insert_row['user_id'] = user_id
                # Jika ada kolom created_at/updated_at, tetap pakai nilai dari file
                cols = ','.join(insert_row.keys())
                placeholders = ','.join(['?'] * len(insert_row))
                cur = conn.execute(
                    f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
                    list(insert_row.values())
                )
                new_id = cur.lastrowid                 # ← PERBAIKI TYPO
                mapping[table][row['id']] = new_id
                if table == 'note_folders':            # ← HANYA UNTUK note_folders
                    note_folder_parents[row['id']] = old_parent
        
        # Update parent_id untuk note_folders
        for old_id, old_parent in note_folder_parents.items():
            if old_parent is not None and old_parent in mapping['note_folders']:
                new_parent = mapping['note_folders'][old_parent]
                new_id = mapping['note_folders'][old_id]
                conn.execute(
                    "UPDATE note_folders SET parent_id = ? WHERE id = ?",
                    (new_parent, new_id)
                )

        # 4. Insert child tables dengan foreign key
        # 4a. habits, dailies, todos, sport
        for table, fk_table, fk_col in [
            ('habits', 'task_folders', 'folder_id'),
            ('dailies', 'task_folders', 'folder_id'),
            ('todos', 'task_folders', 'folder_id'),
            ('sport_activities', 'task_folders', 'folder_id'),
        ]:
            rows = data['tables'].get(table, [])
            for row in rows:
                insert_row = {k: v for k, v in row.items() if k != 'id'}
                insert_row['user_id'] = user_id

                # Impor manual mempertahankan perilaku lama (template tanpa progres).
                # Cloud restore harus mereplikasi progres secara utuh.
                if not preserve_progress:
                    if table == 'habits':
                        insert_row['streak'] = 0
                        insert_row['done_today'] = 0
                        insert_row['counter_up'] = 0
                        insert_row['counter_down'] = 0
                        insert_row['last_done'] = None
                        insert_row['last_action'] = ''
                    elif table == 'dailies':
                        insert_row['streak'] = 0
                        insert_row['done_today'] = 0
                        insert_row['fail_streak'] = 0
                        insert_row['last_done'] = None
                        insert_row['last_action'] = ''
                    elif table == 'todos':
                        insert_row['done'] = 0
                    elif table == 'sport_activities':
                        insert_row['streak'] = 0
                        insert_row['done_today'] = 0
                        insert_row['last_done'] = None
                    
                # Map folder_id
                old_fid = row.get('folder_id')
                if old_fid is not None and old_fid in mapping['task_folders']:
                    insert_row['folder_id'] = mapping['task_folders'][old_fid]
                else:
                    insert_row['folder_id'] = None
                cols = ','.join(insert_row.keys())
                placeholders = ','.join(['?'] * len(insert_row))
                cur = conn.execute(
                    f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
                    list(insert_row.values())
                )
                new_id = cur.lastrowid
                mapping[table][row['id']] = new_id
                # Simpan di task_mapping
                ttype = 'habit' if table == 'habits' else \
                        'daily' if table == 'dailies' else \
                        'todo' if table == 'todos' else 'sport'
                task_mapping[ttype][row['id']] = new_id
        
        # 4b. notes
        rows = data['tables'].get('notes', [])
        for row in rows:
            old_parent = row.get('parent_id')
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            old_fid = row.get('folder_id')
            if old_fid is not None and old_fid in mapping['note_folders']:
                insert_row['folder_id'] = mapping['note_folders'][old_fid]
            else:
                insert_row['folder_id'] = None
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            cur = conn.execute(
                f"INSERT INTO notes ({cols}) VALUES ({placeholders})",
                list(insert_row.values())
            )
            mapping['notes'][row['id']] = cur.lastrowid
        
        # 4c. recipe_items
        rows = data['tables'].get('recipe_items', [])
        for row in rows:
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            # Map recipe_id
            old_rid = row.get('recipe_id')
            if old_rid in mapping['recipes']:
                insert_row['recipe_id'] = mapping['recipes'][old_rid]
            else:
                continue  # skip jika resep tidak ada (seharusnya tidak terjadi)
            # Map food_id
            old_fid = row.get('food_id')
            if old_fid in mapping['food_items']:
                insert_row['food_id'] = mapping['food_items'][old_fid]
            else:
                # Cari default food berdasarkan nama (jika tersedia)
                food_name = row.get('food_name')
                if food_name:
                    default_id = get_default_food_id_by_name(food_name)
                    if default_id:
                        insert_row['food_id'] = default_id
                    else:
                        # Jika tidak ditemukan, skip atau raise error
                        continue
                else:
                    continue
            # food_name hanya metadata portabel untuk memetakan default food.
            insert_row.pop('food_name', None)
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(
                f"INSERT INTO recipe_items ({cols}) VALUES ({placeholders})",
                list(insert_row.values())
            )
        
        # 4d. food_logs
        rows = data['tables'].get('food_logs', [])
        for row in rows:
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            old_fid = row.get('food_id')
            if old_fid in mapping['food_items']:
                insert_row['food_id'] = mapping['food_items'][old_fid]
            else:
                food_name = row.get('food_name')
                if food_name:
                    default_id = get_default_food_id_by_name(food_name)
                    if default_id:
                        insert_row['food_id'] = default_id
                    else:
                        continue
                else:
                    continue
            # Hapus food_name agar tidak ikut INSERT
            insert_row.pop('food_name', None)

            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(
                f"INSERT INTO food_logs ({cols}) VALUES ({placeholders})",
                list(insert_row.values())
            )
        
        # 4d2. user_food_favorites (D03b v1.6.7): mapping custom via mapping,
        # default via nama (pola sama seperti food_logs di atas).
        rows = data['tables'].get('user_food_favorites', [])
        for row in rows:
            new_fid = None
            if row.get('food_custom'):
                new_fid = mapping['food_items'].get(row.get('food_id'))
            elif row.get('food_name'):
                new_fid = get_default_food_id_by_name(row.get('food_name'))
            if not new_fid:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO user_food_favorites(user_id, food_id) VALUES(?,?)",
                (user_id, new_fid)
            )

        # 4e. economy_items (opsional folder_id)
        rows = data['tables'].get('economy_items', [])
        for row in rows:
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            old_fid = row.get('folder_id')
            if old_fid is not None and old_fid in mapping['task_folders']:
                insert_row['folder_id'] = mapping['task_folders'][old_fid]
            else:
                insert_row['folder_id'] = None
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(
                f"INSERT INTO economy_items ({cols}) VALUES ({placeholders})",
                list(insert_row.values())
            )
        
        # 4e2. economy_budgets (D03a v1.6.7): tanpa FK selain user_id.
        rows = data['tables'].get('economy_budgets', [])
        for row in rows:
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(
                f"INSERT INTO economy_budgets ({cols}) VALUES ({placeholders})",
                list(insert_row.values())
            )

        # 4f. Riwayat task dan log repetisi perlu memetakan ID task/activity baru.
        for row in data['tables'].get('task_history', []):
            task_type = row.get('task_type')
            old_task_id = row.get('task_id')
            new_task_id = task_mapping.get(task_type, {}).get(old_task_id)
            if new_task_id is None:
                continue
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            insert_row['task_id'] = new_task_id
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(f"INSERT INTO task_history ({cols}) VALUES ({placeholders})", list(insert_row.values()))

        for row in data['tables'].get('sport_rep_logs', []):
            new_activity_id = mapping['sport_activities'].get(row.get('activity_id'))
            if new_activity_id is None:
                continue
            insert_row = {k: v for k, v in row.items() if k != 'id'}
            insert_row['user_id'] = user_id
            insert_row['activity_id'] = new_activity_id
            cols = ','.join(insert_row.keys())
            placeholders = ','.join(['?'] * len(insert_row))
            conn.execute(f"INSERT INTO sport_rep_logs ({cols}) VALUES ({placeholders})", list(insert_row.values()))

        # 4g. Tabel tanpa foreign key selain user_id.
        tables_no_fk = [
            'debts', 'savings', 'investments', 'subscriptions',
            'water_logs', 'health_logs', 'user_nutrition_goals',
            'user_water_goals', 'user_health_goals', 'pomodoro_sessions',
            'calendar_notes', 'reminders',
            'relationship_profiles', 'relationship_events', 'relationship_memories',
            'relationship_checkins', 'relationship_prompt_responses',
            'relationship_prompt_favorites', 'relationship_weekly_reviews',
            'relationship_bucket_items', 'menstrual_settings', 'menstrual_cycles'
        ]
        for table in tables_no_fk:
            rows = data['tables'].get(table, [])
            for row in rows:
                insert_row = {k: v for k, v in row.items() if k != 'id'}
                insert_row['user_id'] = user_id
                cols = ','.join(insert_row.keys())
                placeholders = ','.join(['?'] * len(insert_row))
                conn.execute(
                    f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
                    list(insert_row.values())
                )
        
        # The optional local-only backup section is absent from old exports and cloud snapshots.
        # Absence must preserve local agenda rather than treating it as an empty collection.
        if 'local_calendar_agenda' in data:
            rows = data['local_calendar_agenda']
            if not isinstance(rows, list) or len(rows) > 100000:
                raise ValueError('invalid_agenda_backup')
            conn.execute("DELETE FROM calendar_agenda_items WHERE user_id=?", (user_id,))
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError('invalid_agenda_backup')
                item_id = str(uuid.UUID(str(row.get('id'))))
                _validate_agenda_date(row.get('agenda_date'))
                title, description, local_time = row.get('title'), row.get('description', ''), row.get('local_time')
                if not isinstance(title, str) or not title.strip() or len(title)>200 or not isinstance(description,str) or len(description)>10000:
                    raise ValueError('invalid_agenda_backup')
                if local_time is not None and (not isinstance(local_time,str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", local_time)):
                    raise ValueError('invalid_agenda_backup')
                completed, reminder = row.get('completed', 0), row.get('reminder_enabled', 0)
                if completed not in (0,1) or reminder not in (0,1) or (reminder and not local_time):
                    raise ValueError('invalid_agenda_backup')
                if conn.execute("SELECT 1 FROM calendar_agenda_items WHERE id=?", (item_id,)).fetchone():
                    item_id = str(uuid.uuid4())
                delivered = row.get('reminder_delivered_at')
                if delivered is not None and (not isinstance(delivered,str) or len(delivered)>32):
                    raise ValueError('invalid_agenda_backup')
                conn.execute("""INSERT INTO calendar_agenda_items(id,user_id,agenda_date,title,description,completed,local_time,reminder_enabled,reminder_delivered_at)
                    VALUES(?,?,?,?,?,?,?,?,?)""", (item_id,user_id,row['agenda_date'],title,description,completed,local_time,reminder,delivered))
        conn.commit()
    
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        _foreign_keys_on(conn)
        conn.close()

def get_food_translation(name_id: str, lang: str = "id") -> str:
    """Wrapper untuk memudahkan akses terjemahan nama makanan dari database."""
    from food_data import get_food_name
    return get_food_name(name_id, lang)

# ========== DATABASE BACKUP & FORCE SYNC ==========
def force_checkpoint():
    """Paksa WAL checkpoint agar semua data di memori tertulis ke database utama."""
    try:
        conn = get_conn()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
        log.info("Checkpoint berhasil.")
    except Exception as e:
        log.error(f"Checkpoint gagal: {e}")

def prune_backups(backup_dir, keep=7, max_age_days=30):
    """Rotasi backup: simpan `keep` file terbaru; file yang lebih tua dari
    `max_age_days` hari juga dihapus. Return jumlah file yang dihapus."""
    removed = 0
    try:
        files = [f for f in os.listdir(backup_dir)
                 if f.startswith("craftlife_backup_") and f.endswith(".db")]
        files.sort(key=lambda f: os.path.getmtime(os.path.join(backup_dir, f)),
                   reverse=True)
        now = time.time()
        for i, f in enumerate(files):
            path = os.path.join(backup_dir, f)
            too_many = i >= keep                                # lewat kuota terbaru
            too_old = os.path.getmtime(path) < now - (max_age_days * 86400)
            if too_many or too_old:
                try:
                    os.remove(path)
                    removed += 1
                    log.info(f"Backup dipangkas: {f}")
                except OSError as e:
                    log.warning(f"Gagal menghapus backup {f}: {e}")
    except Exception as e:
        log.error(f"Prune backup gagal: {e}")
    return removed


def backup_database():
    """Buat backup database ke folder backups/ dengan timestamp.
    Rotasi otomatis: hanya 7 backup terbaru (maks 30 hari) yang disimpan."""
    try:
        # Force checkpoint dulu agar backup lengkap
        force_checkpoint()

        src = DB_PATH
        if not os.path.exists(src):
            log.warning("Database tidak ditemukan, backup batal.")
            return None

        backup_dir = os.path.join(os.path.dirname(src), "backups")
        os.makedirs(backup_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = os.path.join(backup_dir, f"craftlife_backup_{timestamp}.db")
        # Hindari tabrakan nama jika dua backup terjadi dalam detik yang sama
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(backup_dir, f"craftlife_backup_{timestamp}_{n}.db")
            n += 1

        import shutil
        shutil.copy2(src, dst)
        log.info(f"Backup berhasil: {dst}")

        prune_backups(backup_dir)
        return dst
    except Exception as e:
        log.error(f"Backup gagal: {e}")
        return None

# ── Auth ──────────────────────────────────────────────────────────────────────

_PBKDF2_ITERATIONS = 260_000
_PBKDF2_PREFIX = "pbkdf2_sha256"


def _hash(pw):
    """LEGACY: SHA-256 tanpa salt.

    HANYA dipakai untuk memverifikasi hash lama milik user yang sudah ada
    sebelum migrasi PBKDF2. Jangan gunakan untuk menyimpan hash baru —
    gunakan _hash_password().
    """
    return hashlib.sha256(pw.encode()).hexdigest()


def _hash_password(pw):
    """Hash password baru: PBKDF2-HMAC-SHA256 dengan salt acak per password.

    Format: pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>
    """
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", pw.encode(), bytes.fromhex(salt), _PBKDF2_ITERATIONS
    )
    return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def _verify_password(pw, stored):
    """Verifikasi password terhadap hash tersimpan.

    Mendukung format baru (PBKDF2) dan format legacy (SHA-256 tanpa salt),
    jadi user lama tetap bisa login. Perbandingan memakai compare_digest
    untuk mencegah timing attack.
    """
    if not stored:
        return False
    if stored.startswith(_PBKDF2_PREFIX + "$"):
        try:
            _, iters, salt, expected = stored.split("$")
            dk = hashlib.pbkdf2_hmac(
                "sha256", pw.encode(), bytes.fromhex(salt), int(iters)
            )
            return secrets.compare_digest(dk.hex(), expected)
        except (ValueError, TypeError):
            return False
    # Legacy: SHA-256 tanpa salt
    return secrets.compare_digest(_hash(pw), stored)


def _is_legacy_hash(stored):
    """True jika hash masih format lama (belum PBKDF2)."""
    return bool(stored) and not stored.startswith(_PBKDF2_PREFIX + "$")


# ── Keamanan: aturan password & anti brute-force ─────────────────────────────

PASSWORD_MIN_LEN = 8          # minimal panjang password baru
LOGIN_MAX_ATTEMPTS = 5        # percobaan gagal sebelum lockout
LOGIN_LOCK_MINUTES = 5        # durasi lockout sementara
SESSION_TOKEN_DAYS = 30       # masa berlaku token "Remember Me"


def validate_password_strength(pw: str):
    """Cek aturan minimal password. Return (ok, pesan_key atau None)."""
    if len(pw or "") < PASSWORD_MIN_LEN:
        return False, "db_password_too_short"
    return True, None


# ── Session token "Remember Me" ───────────────────────────────────────────────
# File session di disk HANYA menyimpan token acak (bukan password_hash).
# Di database tersimpan hash SHA-256 dari token (token ber-entropy tinggi,
# jadi SHA-256 tanpa salt sudah memadai). Token dicuri pun hanya berlaku
# sampai expires_at dan ikut hangus saat password diganti / akun di-lock.

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session_token(user_id: int) -> str:
    """Buat token session baru; return token mentah untuk disimpan di client."""
    purge_expired_sessions()
    token = secrets.token_urlsafe(32)
    expires = (datetime.now() + timedelta(days=SESSION_TOKEN_DAYS)).isoformat()
    conn = get_conn()
    conn.execute(
        "INSERT INTO user_sessions(user_id, token_hash, created_at, expires_at)"
        " VALUES(?,?,?,?)",
        (user_id, _hash_token(token), datetime.now().isoformat(), expires)
    )
    conn.commit()
    conn.close()
    log.info(f"Session token dibuat untuk user_id={user_id}")
    return token


def validate_session_token(user_id: int, token: str) -> bool:
    """True jika token valid & belum kedaluwarsa."""
    if not token:
        return False
    conn = get_conn()
    row = conn.execute(
        "SELECT expires_at FROM user_sessions WHERE user_id=? AND token_hash=?",
        (user_id, _hash_token(token))
    ).fetchone()
    conn.close()
    if not row:
        return False
    try:
        if datetime.fromisoformat(row["expires_at"]) < datetime.now():
            return False
    except (ValueError, TypeError):
        return False
    return True


def delete_session_token(user_id: int, token: str) -> None:
    """Hapus satu token (dipakai saat logout)."""
    conn = get_conn()
    conn.execute(
        "DELETE FROM user_sessions WHERE user_id=? AND token_hash=?",
        (user_id, _hash_token(token))
    )
    conn.commit()
    conn.close()


def delete_all_session_tokens(user_id: int) -> None:
    """Hanguskan SEMUA session user (dipakai saat ganti password/lock/hapus akun)."""
    conn = get_conn()
    conn.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()
    log.info(f"Semua session token user_id={user_id} dihanguskan")


def purge_expired_sessions() -> None:
    """Bersihkan token kedaluwarsa (hemat storage, dipanggil tiap login)."""
    try:
        conn = get_conn()
        conn.execute("DELETE FROM user_sessions WHERE expires_at < ?",
                     (datetime.now().isoformat(),))
        conn.commit()
        conn.close()
    except Exception as e:
        log.warning(f"Purge session kedaluwarsa gagal: {e}")


def register_user(username, password, display_name="", bio="", avatar_class="warrior"):
    ok_pw, key = validate_password_strength(password)
    if not ok_pw:
        return {"ok": False, "msg": tr_db(lang="id", key=key)}
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO users(username,password_hash,display_name,bio,avatar_class)"
            " VALUES(?,?,?,?,?)",
            (username.lower().strip(), _hash_password(password),
             display_name or username, bio, avatar_class)
        )
        conn.commit()
        user_id = conn.execute("SELECT id FROM users WHERE username=?", (username.lower().strip(),)).fetchone()
        uid = user_id["id"] if user_id else None
        if uid:
            try:
                update_class_passive_buffs(uid)
                apply_hp_multiplier(uid)
            except Exception as exc:
                log.warning("Could not initialize class passive for user %s: %s", uid, exc)
        msg = tr_db(user_id=uid, key="db_register_success") if uid else "Registrasi berhasil!"
        return {"ok": True, "msg": msg}
    except sqlite3.IntegrityError:
        return {"ok": False, "msg": tr_db(lang="id", key="db_register_username_taken")}
    finally:
        conn.close()


def login_user(username, password):
    """Login dengan proteksi brute-force: setelah LOGIN_MAX_ATTEMPTS kali gagal,
    akun di-lock sementara selama LOGIN_LOCK_MINUTES menit."""
    uname = username.lower().strip()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()

    if row:
        # ── Cek lockout aktif ──
        locked_until = row["locked_until"] if "locked_until" in row.keys() else None
        if locked_until:
            try:
                until = datetime.fromisoformat(locked_until)
            except (ValueError, TypeError):
                until = None
            if until and datetime.now() < until:
                mins = max(1, int((until - datetime.now()).total_seconds() // 60) + 1)
                conn.close()
                log.warning(f"Login ditolak (lockout aktif) untuk '{uname}'")
                return {"ok": False, "locked": True,
                        "msg": tr_db(lang="id", key="db_login_locked", mins=mins)}
            # Lockout sudah lewat → bersihkan
            conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?",
                         (row["id"],))
            conn.commit()

        if _verify_password(password, row["password_hash"]):
            # Sukses: reset counter gagal
            conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?",
                         (row["id"],))
            # Migrasi transparan: upgrade hash legacy (SHA-256 tanpa salt) ke PBKDF2
            if _is_legacy_hash(row["password_hash"]):
                new_hash = _hash_password(password)
                conn.execute("UPDATE users SET password_hash=? WHERE id=?",
                             (new_hash, row["id"]))
            conn.execute("UPDATE users SET last_login=? WHERE id=?",
                         (local_now().isoformat(), row["id"]))
            conn.commit()
            # Ambil ulang agar user dict membawa data terbaru
            row = conn.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
            conn.close()
            log.info(f"Login sukses: '{uname}' (user_id={row['id']})")
            return {"ok": True, "user": dict(row)}

        # ── Password salah: naikkan counter, lock jika melewati batas ──
        attempts = (row["failed_attempts"] or 0) + 1
        if attempts >= LOGIN_MAX_ATTEMPTS:
            lock_until = (datetime.now()
                          + timedelta(minutes=LOGIN_LOCK_MINUTES)).isoformat()
            conn.execute("UPDATE users SET failed_attempts=0, locked_until=? WHERE id=?",
                         (lock_until, row["id"]))
            conn.commit()
            conn.close()
            log.warning(f"Lockout {LOGIN_LOCK_MINUTES} mnt untuk '{uname}' "
                        f"setelah {LOGIN_MAX_ATTEMPTS}x gagal")
            return {"ok": False, "locked": True,
                    "msg": tr_db(lang="id", key="db_login_locked",
                                 mins=LOGIN_LOCK_MINUTES)}
        conn.execute("UPDATE users SET failed_attempts=? WHERE id=?",
                     (attempts, row["id"]))
        conn.commit()
        conn.close()
        log.info(f"Login gagal untuk '{uname}' (percobaan {attempts}/{LOGIN_MAX_ATTEMPTS})")
        return {"ok": False,
                "msg": tr_db(lang="id", key="db_login_failed_attempts",
                             left=LOGIN_MAX_ATTEMPTS - attempts)}

    conn.close()
    log.info(f"Login gagal: username '{uname}' tidak dikenal")
    return {"ok": False, "msg": tr_db(lang="id", key="db_login_failed")}


def change_password(user_id, old_pw, new_pw):
    u = get_user(user_id)
    if not _verify_password(old_pw, u.get("password_hash", "")):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_old_password_wrong")}
    ok_pw, key = validate_password_strength(new_pw)
    if not ok_pw:
        return {"ok": False, "msg": tr_db(user_id=user_id, key=key)}
    conn = get_conn()
    conn.execute("UPDATE users SET password_hash=? WHERE id=?",
                 (_hash_password(new_pw), user_id))
    conn.commit()
    conn.close()
    # Ganti password = semua session lama hangus (termasuk perangkat lain)
    delete_all_session_tokens(user_id)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_password_changed")}


# ── User ──────────────────────────────────────────────────────────────────────

def get_user(user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}

@retry_on_lock
def update_user(user_id, **kw):
    if not kw:
        return
    fields = ", ".join(f"{k}=?" for k in kw)
    conn = get_conn()
    conn.execute(f"UPDATE users SET {fields} WHERE id=?",
                 list(kw.values()) + [user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def recalculate_all_buffs(user_id):
    conn = get_conn()
    try:
        # Ambil data user
        u = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not u:
            return
        u = dict(u)

        # Inventory (hanya item yang DIEQUIP — equipped=1). Bug P25: sebelumnya
        # menghitung semua item milik; unequip tidak menghapus buff. Sekarang hanya
        # item aktif (equipped) yang sumbang buff, sesuai PyQt _apply_item_buffs.
        inv_rows = conn.execute(
            "SELECT item_id, COALESCE(enchant_level,0) AS el FROM inventory WHERE user_id=? AND equipped=1",
            (user_id,),
        ).fetchall()
        owned = {row["item_id"] for row in inv_rows}
        enchant_lvl = {}
        for row in inv_rows:
            enchant_lvl[row["item_id"]] = max(enchant_lvl.get(row["item_id"], 0), row["el"])

        # Hitung buff dari item
        dmg = 0.0
        xp_pct = 0.0
        gold_pct = 0.0
        reduc = 0.0
        mp = 0
        revive = 0
        has_spyglass = False
        crit = 0
        block_chance = 20
        block_strength = 10
        for iid in owned:
            b = SHOP_ITEMS.get(iid, {}).get("buff", {})
            # Enchant: +ENCHANT_BUFF_BONUS kekuatan buff per level (item consumable tidak dihitung di sini)
            mult = 1.0 + ENCHANT_BUFF_BONUS * enchant_lvl.get(iid, 0)
            dmg += b.get("boss_dmg", 0) * mult
            xp_pct += b.get("xp_pct", 0) / 100 * mult
            gold_pct += b.get("gold_pct", 0) / 100 * mult
            reduc += b.get("hp_reduc", 0) * mult
            mp += int(b.get("mp_bonus", 0) * mult)
            crit += b.get("crit_chance", 0) * mult
            block_chance += b.get("block_chance", 0) * mult
            block_strength += b.get("block_strength", 0) * mult
            if b.get("revive"):
                revive = 1
            if iid == "spyglass":
                has_spyglass = True

        # Ambil semua pet aktif
        active_pets = conn.execute(
            "SELECT pet_id, level FROM user_pets WHERE user_id=? AND is_active=1",
            (user_id,)
        ).fetchall()
        for pet_row in active_pets:
            pid = pet_row["pet_id"]
            base = PETS_DATA.get(pid, {}).get("base_buff", {})
            level = pet_row["level"]
            scale = 1 + (level - 1) * 0.05   # scaling 5% per level
            xp_pct += base.get("xp_pct", 0) * scale / 100   
            gold_pct += base.get("gold_pct", 0) * scale / 100
            dmg += base.get("boss_dmg", 0) * scale
            reduc += base.get("hp_reduc", 0) * scale

        # Guild buff
        gid = u.get("guild_id")
        if gid:
            guild = conn.execute("SELECT buff_xp, buff_gold, buff_damage FROM guilds WHERE id=?", (gid,)).fetchone()
            if guild:
                xp_pct += guild["buff_xp"] / 100
                gold_pct += guild["buff_gold"] / 100
                dmg += guild["buff_damage"]

        # Rebirth buffs
        rebirth_count = u.get("rebirth_count", 0)
        xp_pct += rebirth_count * 0.10
        gold_pct += rebirth_count * 0.05

        # Class passive buffs
        class_row = conn.execute("SELECT class_passive_buffs FROM users WHERE id=?", (user_id,)).fetchone()
        class_buffs = {}
        if class_row and class_row["class_passive_buffs"]:
            import json
            class_buffs = json.loads(class_row["class_passive_buffs"])
        xp_pct += class_buffs.get("xp_multiplier", 1.0) - 1.0
        gold_pct += class_buffs.get("gold_multiplier", 1.0) - 1.0
        dmg += class_buffs.get("boss_dmg", 0)
        reduc += class_buffs.get("hp_reduc", 0)

        # Talent tree (node pasif yang di-unlock user)
        try:
            unlocked = conn.execute(
                "SELECT talent_key FROM user_talents WHERE user_id=?", (user_id,)
            ).fetchall()
            for trow in unlocked:
                teff = TALENTS.get(trow["talent_key"], {}).get("buff", {})
                dmg += teff.get("boss_dmg", 0)
                xp_pct += teff.get("xp_pct", 0) / 100
                gold_pct += teff.get("gold_pct", 0) / 100
                reduc += teff.get("hp_reduc", 0)
                mp += teff.get("mp_bonus", 0)
        except Exception:
            pass  # tabel user_talents mungkin belum ada pada DB lama pra-migrasi

        # Hitung MP baru
        base_mp = 30 + (u["level"] - 1) * 5
        new_max_mp = base_mp + mp
        current_mp = u["mp"]
        if current_mp > new_max_mp:
            current_mp = new_max_mp

        # Update user dalam satu pernyataan
        conn.execute("""UPDATE users SET
            boss_damage_bonus=?,
            xp_multiplier=?,
            gold_multiplier=?,
            hp_damage_reduction=?,
            mp_bonus=?,
            max_mp=?,
            mp=?,
            has_revive=?,
            has_spyglass=?,
            crit_chance=?,
            block_chance=?,
            block_strength=?
            WHERE id=?""",
            (dmg, 
            round(1.0 + xp_pct, 4), 
            round(1.0 + gold_pct, 4),
            reduc, 
            mp, 
            new_max_mp, 
            current_mp, 
            revive, 
            1 if has_spyglass else 0, 
            crit + 10, 
            block_chance, 
            block_strength, 
            user_id))
        conn.commit()
    finally:
        conn.close()


# ── XP / Gold / HP ────────────────────────────────────────────────────────────

@retry_on_lock
def gain_xp_gold(user_id, xp_base, gold_base, skip_achievements=False):
    # Serialize reward balances and skill consumption with casts, pets and boss turns.
    nested = isinstance(getattr(_db_conn_local, 'conn', None), _RewardTransactionConnection)
    conn = get_conn() if nested else sqlite3.connect(DB_PATH, timeout=60.0)
    if not nested:
        conn.row_factory = sqlite3.Row
    try:
        if not nested:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found"), "leveled_up": False}
        u = dict(row)
        if u['is_locked']:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
        buffs = json.loads(u['skill_buff_data'] or '{}')
        if not isinstance(buffs, dict):
            raise ValueError('invalid skill buff state')
        multipliers = []
        for kind in ('xp', 'gold'):
            remaining = kind + '_remaining'
            multiplier = kind + '_multiplier'
            if buffs.get(remaining, 0) > 0:
                multipliers.append(buffs.get(multiplier, 1.0))
                buffs[remaining] -= 1
                if buffs[remaining] == 0:
                    buffs.pop(remaining, None)
                    buffs.pop(multiplier, None)
                    if buffs.get('d09_nonboss_origin') == ('mage' if kind == 'xp' else 'archer'):
                        buffs.pop('d09_nonboss_origin', None)
            else:
                multipliers.append(1.0)
        admin_mult = 5 if u.get('is_admin') else 1
        xp = int(xp_base * u.get('xp_multiplier', 1.0) * multipliers[0] * admin_mult)
        gold = int(round(gold_base * u.get('gold_multiplier', 1.0) * multipliers[1] * admin_mult))
        new_xp, new_lvl = u['xp'] + xp, u['level']
        level_events = []
        while new_xp >= new_lvl * 150:
            new_xp -= new_lvl * 150
            new_lvl += 1
            level_events.append(new_lvl)
        leveled = bool(level_events)
        if leveled:
            passive = json.loads(u.get('class_passive_buffs') or '{}')
            mhp = int((50 + (new_lvl - 1) * 10) * passive.get('hp_multiplier', 1.0))
            mmp = 30 + (new_lvl - 1) * 5 + (u.get('mp_bonus') or 0)
        else:
            mhp, mmp = u['max_hp'], u['max_mp']
        conn.execute("""UPDATE users SET xp=?, level=?, gold=gold+?,
            total_xp_earned=COALESCE(total_xp_earned,0)+?,
            total_gold_earned=COALESCE(total_gold_earned,0)+?,
            max_hp=?,hp=?,max_mp=?,mp=?,skill_buff_data=? WHERE id=?""",
            (new_xp,new_lvl,gold,xp,gold,mhp,mhp if leveled else u['hp'],
             mmp,mmp if leveled else u['mp'],json.dumps(buffs),user_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    # Secondary notifications/achievements are best effort after the atomic reward.
    # A post-commit failure must never cause the retry decorator to award twice.
    def _post_reward(fn, *args):
        try:
            fn(*args)
        except Exception as exc:
            if nested:
                raise
            log.warning("Post-reward side effect failed for %s: %s", user_id, exc)
    for lvl in level_events:
        _post_reward(add_notification, user_id, tr_db(user_id=user_id, key='db_level_up', lvl=lvl), 'levelup')
    if leveled and not skip_achievements:
        _post_reward(check_achievements, user_id, 'level_reach', new_lvl)
    if not skip_achievements:
        _post_reward(check_achievements, user_id, 'total_gold', (u.get('total_gold_earned') or 0) + gold)
    _post_reward(log_activity, user_id, 'reward', tr_db(user_id=user_id, key='log_reward', xp=xp, gold=gold), xp, gold)
    if u.get('guild_id'):
        _post_reward(add_guild_exp, u['guild_id'], xp_base // 5)
    return {"ok": True, "leveled_up": leveled, "new_level": new_lvl,
            "new_xp": new_xp, "xp_gained": xp, "gold_gained": gold}


def lose_hp(user_id, base_amount, ignore_reduction=False):
    u = get_user(user_id)
    if is_account_locked(user_id):
        return {"revived": False, "new_hp": 0}
    if not u:
        return {"revived": False, "new_hp": 0}
    level = u.get("level", 1)
    additional = min(25, level * 0.5)
    total_damage = base_amount + additional
    if ignore_reduction:
        reduc = 0
    else:
        reduc = u.get("hp_damage_reduction", 0)
    actual = max(0.0, total_damage - reduc)
    actual_int = int(actual)                     # bulatkan ke bawah
    new_hp = max(0, u["hp"] - actual_int)
    new_hp_int = int(new_hp)                     # pastikan integer

    if new_hp_int == 0 and u.get("has_revive"):
        new_hp_int = int(u["max_hp"] * 0.3)
        update_user(user_id, hp=new_hp_int, has_revive=0)
        recalculate_all_buffs(user_id)
        add_notification(user_id, tr_db(user_id=user_id, key="db_totem_revive"), "success")
        return {"revived": True, "new_hp": new_hp_int, "damage_taken": actual_int}

    update_user(user_id, hp=new_hp_int)
    if new_hp_int == 0:
        add_notification(user_id, tr_db(user_id=user_id, key="db_hp_zero"), "danger")
    return {"revived": False, "new_hp": new_hp_int, "damage_taken": actual_int}

def penalize_gold(user_id, base_amount=5):
    u = get_user(user_id)
    if is_account_locked(user_id):
        return {"gold_lost": 0, "remaining_gold": 0}
    if not u:
        return {"gold_lost": 0, "remaining_gold": 0}
    level = u.get("level", 1)
    additional = min(25, level * 0.5)
    total_penalty = int(base_amount + additional)
    current_gold = u.get("gold", 0)
    if current_gold <= 0:
        return {"gold_lost": 0, "remaining_gold": 0}
    gold_lost = min(total_penalty, current_gold)
    new_gold = current_gold - gold_lost
    update_user(user_id, gold=new_gold)
    log_activity(user_id, "penalty_gold", tr_db(user_id=user_id, key="log_penalty_gold", gold=gold_lost), 0, -gold_lost)
    return {"gold_lost": gold_lost, "remaining_gold": new_gold}


def penalize_xp(user_id):
    """
    Kurangi XP user sebesar 10% dari XP yang dimiliki saat itu.
    Minimal 1 XP (jika XP > 0).
    Bisa menyebabkan turun level jika XP tidak cukup untuk menahan penalti.
    """
    u = get_user(user_id)
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if not u:
        return {"xp_lost": 0, "new_level": 1}
    
    current_xp = u.get("xp", 0)
    current_level = u.get("level", 1)
    
    # Hitung 10% dari XP yang dimiliki, minimal 1 XP
    if current_xp <= 0:
        return {"xp_lost": 0, "new_level": current_level}
    
    xp_lost = max(1, int(current_xp * 0.1))  # 10% dari XP, minimal 1
    
    new_xp = current_xp - xp_lost
    new_level = current_level
    
    # Turunkan level jika XP negatif
    while new_xp < 0 and new_level > 1:
        new_level -= 1
        new_xp += new_level * 150
    if new_xp < 0:
        new_xp = 0
    
    update_user(user_id, xp=new_xp, level=new_level)
    log_activity(
        user_id,
        "penalty_xp",
        tr_db(user_id=user_id, key="log_penalty_xp", xp=xp_lost, level=new_level),
        -xp_lost,
        0
    )
    add_notification(
        user_id,
        tr_db(user_id=user_id, key="penalty_xp_loss_percent", xp=xp_lost, new_level=new_level),
        "danger"
    )
    
    return {"xp_lost": xp_lost, "new_level": new_level, "new_xp": new_xp}

def restore_mp(user_id, amount=5):
    # max_mp already includes mp_bonus in recalculate_all_buffs.
    # Perform the increment and cap in one SQL statement to avoid lost updates.
    conn = get_conn()
    conn.execute("UPDATE users SET mp=min(max_mp, mp+?) WHERE id=?", (amount, user_id))
    conn.commit()
    conn.close()


# ── Class Skills ──────────────────────────────────────────────────────────────

# D09: desktop boss skill effects; one eligible hit, expire after 24 hours.
D09_BOSS_EFFECTS = {
    "warrior": {"kind": "defense", "percent": 50},
    "mage": {"kind": "attack", "percent": 20},
    "archer": {"kind": "attack", "percent": 15},
    "healer": {"kind": "defense", "percent": 15},
    "rogue": {"kind": "attack", "percent": 25},
}
D09_BOSS_EFFECT_SECONDS = 24 * 60 * 60

CLASS_SKILLS = {
    "warrior": {"name": "Shield Bash",  "icon": "🛡️",
                "mp_cost": 10,
                "desc": "Kurangi 50% damage dari boss satu kali"},
    "mage":    {"name": "Arcane Surge", "icon": "✨",
                "mp_cost": 15,
                "desc": "+30% XP untuk 3 reward berikutnya"},
    "archer":  {"name": "Gold Shot",    "icon": "🏹",
                "mp_cost": 10,
                "desc": "+50% Gold dari reward berikutnya"},
    "healer":  {"name": "Regenerate",   "icon": "💚",
                "mp_cost": 20,
                "desc": "Pulihkan hingga 30 HP sekarang juga"},
    "rogue":   {"name": "Shadow Step",  "icon": "🗡️",
                "mp_cost": 15,
                "desc": "+1 streak untuk daily berikutnya"},
}


for _hero, _def in CLASS_SKILLS.items():
    from translations import get_text as _skill_translation
    _def["desc_id"] = _skill_translation("d09_skill_" + _hero, "id")
    _def["desc_en"] = _skill_translation("d09_skill_" + _hero, "en")
    _def["boss_effect"] = dict(D09_BOSS_EFFECTS[_hero])
    _def["boss_duration_seconds"] = D09_BOSS_EFFECT_SECONDS


@retry_on_lock
def use_class_skill(user_id, request_id=None):
    """Atomically cast; a supplied request id is replay-safe per user."""
    if request_id is not None and (not isinstance(request_id, str) or not request_id or len(request_id) > 128):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="d09_invalid_request")}
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    conn.row_factory = sqlite3.Row
    message_key = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        u = conn.execute("SELECT avatar_class,mp,hp,max_hp,is_admin,is_locked,skill_buff_data FROM users WHERE id=?", (user_id,)).fetchone()
        if not u:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}
        if request_id:
            receipt = conn.execute("SELECT message_key FROM d09_skill_receipts WHERE user_id=? AND request_id=?", (user_id,request_id)).fetchone()
            if receipt:
                conn.rollback()
                return {"ok": True, "replay": True, "msg": tr_db(user_id=user_id, key=receipt['message_key'])}
        if u['is_locked']:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
        cls = u['avatar_class'] or 'warrior'
        skill = CLASS_SKILLS.get(cls)
        if not skill:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_skill_unknown")}
        cost = 0 if u['is_admin'] else skill['mp_cost']
        if u['mp'] < cost:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_mp_insufficient", cost=cost, mp=u['mp'])}
        buffs = json.loads(u['skill_buff_data'] or '{}')
        if not isinstance(buffs, dict):
            raise ValueError('invalid skill buff state')
        # Legacy non-boss effects remain unchanged; the boss component is
        # independent and replaces (never stacks with) a previous class cast.
        buffs['d09_boss'] = {'class': cls, **D09_BOSS_EFFECTS[cls],
                             'expires': int(time.time()) + D09_BOSS_EFFECT_SECONDS}
        hp = u['hp']
        if cls in ('mage', 'archer', 'rogue'):
            buffs['d09_nonboss_origin'] = cls
        if cls == 'healer':
            hp = min(u['max_hp'], hp + 30); message_key = 'db_heal_regenerate'
        elif cls == 'warrior':
            buffs['shield_active'] = True; message_key = 'db_skill_shield'
        elif cls == 'mage':
            buffs['xp_multiplier'] = 1.3; buffs['xp_remaining'] = 3; message_key = 'db_skill_arcane'
        elif cls == 'archer':
            buffs['gold_multiplier'] = 1.5; buffs['gold_remaining'] = 1; message_key = 'db_skill_gold_shot'
        elif cls == 'rogue':
            buffs['double_streak'] = 1; message_key = 'db_skill_shadow'
        conn.execute("UPDATE users SET mp=?,hp=?,skill_buff_data=? WHERE id=?", (u['mp']-cost,hp,json.dumps(buffs),user_id))
        if request_id:
            conn.execute("INSERT INTO d09_skill_receipts(user_id,request_id,message_key) VALUES(?,?,?)", (user_id,request_id,message_key))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    msg = tr_db(user_id=user_id, key=message_key)
    if message_key != 'db_heal_regenerate':
        try: add_notification(user_id, msg, 'info')
        except Exception as exc: log.warning("Class skill committed but notification failed: %s", exc)
    return {"ok": True, "msg": msg}

def get_skill_buffs(user_id):
    """Ambil data buff skill user dari database (JSON)"""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    row = conn.execute("SELECT skill_buff_data FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    if row and row["skill_buff_data"]:
        return json.loads(row["skill_buff_data"])
    return {}

def set_skill_buffs(user_id, buffs):
    """Simpan data buff skill user ke database"""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("UPDATE users SET skill_buff_data=? WHERE id=?", (json.dumps(buffs), user_id))
    conn.commit()
    conn.close()

def get_class_passive_buffs(user_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    row = conn.execute("SELECT class_passive_buffs FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    if row and row["class_passive_buffs"]:
        return json.loads(row["class_passive_buffs"])
    return {}

def set_class_passive_buffs(user_id, buffs):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("UPDATE users SET class_passive_buffs=? WHERE id=?", (json.dumps(buffs), user_id))
    conn.commit()
    conn.close()

def update_class_passive_buffs(user_id):
    u = get_user(user_id)
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    cls = u.get("avatar_class", "warrior")
    buffs = {}
    if cls == "warrior":
        buffs = {"hp_multiplier": 1.10, "hp_bonus": 0}   # +10% HP (dari 20%)
    elif cls == "mage":
        buffs = {"xp_multiplier": 1.08}                  # +8% XP (dari 15%)
    elif cls == "archer":
        buffs = {"gold_multiplier": 1.06}                # +6% Gold (dari 10%)
    elif cls == "healer":
        buffs = {"hp_reduc": 2}
    elif cls == "rogue":
        buffs = {"boss_dmg": 3}
    set_class_passive_buffs(user_id, buffs)
    recalculate_all_buffs(user_id)

def apply_skill_effect(user_id, skill_name):
    """Legacy effect helper; mutate only its own keys under a SQLite lock."""
    effects = {
        'warrior': ({'shield_active': True}, 'db_skill_shield'),
        'mage': ({'xp_multiplier': 1.3, 'xp_remaining': 3}, 'db_skill_arcane'),
        'archer': ({'gold_multiplier': 1.5, 'gold_remaining': 1}, 'db_skill_gold_shot'),
        'rogue': ({'double_streak': 1}, 'db_skill_shadow'),
    }
    if skill_name not in effects:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_skill_unknown")}
    conn = sqlite3.connect(DB_PATH, timeout=60.0); conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT is_locked,skill_buff_data FROM users WHERE id=?',(user_id,)).fetchone()
        if not row or row['is_locked']:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
        buffs = json.loads(row['skill_buff_data'] or '{}')
        if not isinstance(buffs, dict): raise ValueError('invalid skill buff state')
        buffs.update(effects[skill_name][0])
        conn.execute('UPDATE users SET skill_buff_data=? WHERE id=?',(json.dumps(buffs),user_id))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key=effects[skill_name][1])}

# ── Habits ────────────────────────────────────────────────────────────────────

_XP  = {"trivial": 8,  "easy": 15, "medium": 25, "hard": 40, "epic": 60}
_GLD = {"trivial": 2,  "easy": 3,  "medium": 5,  "hard": 8,  "epic": 12}

# Daily rewards
_DAILY_XP = {"easy": 20, "medium": 30, "hard": 50, "epic": 75}
_DAILY_GLD = {"easy": 4, "medium": 6, "hard": 10, "epic": 15}

# Todo rewards
_TODO_XP = {"trivial": 10, "easy": 20, "medium": 40, "hard": 60}
_TODO_GLD = {"trivial": 2, "easy": 4, "medium": 8, "hard": 14}


def get_habits(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM habits WHERE user_id=? ORDER BY sort_order",
        (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_habit(user_id, name, icon="⚔️", difficulty="medium", positive=1, negative=0, notes="", repeat_days=""):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM habits WHERE user_id=? AND folder_id IS NULL",
        (user_id,)
    ).fetchone()[0]
    new_order = max_order + 1

    conn.execute(
        "INSERT INTO habits(user_id,name,icon,difficulty,"
        "xp_reward,gold_reward,positive,negative,notes,sort_order,repeat_days)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (user_id, name, icon, difficulty,
         _XP.get(difficulty, 25), _GLD.get(difficulty, 5),
         positive, negative, notes, new_order, repeat_days or "")
    )
    conn.commit()
    conn.close()

def update_habit(habit_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if "difficulty" in kwargs:
        diff = kwargs["difficulty"]
        kwargs.setdefault("xp_reward", _XP.get(diff, 25))
        kwargs.setdefault("gold_reward", _GLD.get(diff, 5))
    
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(f"UPDATE habits SET {fields} WHERE id=? AND user_id=?", list(kwargs.values()) + [habit_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def complete_habit(user_id, habit_id, direction="up"):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        h = conn.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, user_id)).fetchone()
        if not h:
            return {"ok": False}
        today = date.today().isoformat()
        if h["done_today"]:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_habit_already_done")}
        new_streak = h["streak"] + 1 if direction == "up" else 0
        # C08: fail_streak nyata (parity dailies) — up mereset, down +1.
        prev_fail = h["fail_streak"] if "fail_streak" in h.keys() else 0
        new_fail = 0 if direction == "up" else (prev_fail or 0) + 1
        conn.execute("""UPDATE habits SET done_today=1, streak=?, last_done=?, last_action=?, 
                        counter_up=counter_up+?, counter_down=counter_down+?, fail_streak=? WHERE id=?""",
                     (new_streak, today, direction, 1 if direction=="up" else 0, 1 if direction=="down" else 0, new_fail, habit_id))
        conn.execute("UPDATE users SET total_habits_done=total_habits_done+1 WHERE id=?", (user_id,))
        conn.execute("UPDATE users SET total_tasks_completed = total_tasks_completed + 1 WHERE id=?", (user_id,))
        new_total = conn.execute("SELECT total_tasks_completed FROM users WHERE id=?", (user_id,)).fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    if direction == "up":
        restore_mp(user_id, 3)
        u = get_user(user_id)
        if new_streak > u.get("longest_streak", 0):
            update_user(user_id, longest_streak=new_streak)
        # Panggil achievements
        check_achievements(user_id, "habit_complete", 1)
        check_achievements(user_id, "habit_streak", new_streak)
        check_achievements(user_id, "total_tasks", new_total)
        today = date.today().isoformat()
        log_task_history(user_id, "habit", habit_id, "success", today)
        return gain_xp_gold(user_id, h["xp_reward"], h["gold_reward"])
    else:
        today = date.today().isoformat()
        log_task_history(user_id, "habit", habit_id, "fail", today)
        damage_result = lose_hp(user_id, 5, ignore_reduction=True)
        return {"ok": True, "lost_hp": damage_result.get("damage_taken", 5)}

def add_guild_exp(guild_id, amount):
    # ── Step 1: Hitung level & update guilds, lalu TUTUP koneksi ─────────────
    conn = get_conn()
    g = conn.execute("SELECT * FROM guilds WHERE id=?", (guild_id,)).fetchone()
    if not g:
        conn.close()
        return
    g = dict(g)
    new_exp = g["exp"] + amount
    new_level = g["level"]
    needed = new_level * 500
    leveled = False
    member_ids = []
    while new_exp >= needed:
        new_exp -= needed
        new_level += 1
        leveled = True
        needed = new_level * 500
    if leveled:
        buff_xp = new_level * 2
        buff_gold = new_level * 1
        buff_damage = new_level * 1
        buff_crit = new_level * 1
        conn.execute(
            "UPDATE guilds SET level=?, exp=?, buff_xp=?, buff_gold=?, buff_damage=?, crit_chance=? WHERE id=?",
            (new_level, new_exp, buff_xp, buff_gold, buff_damage, buff_crit, guild_id))
        members = conn.execute("SELECT user_id FROM guild_members WHERE guild_id=?", (guild_id,)).fetchall()
        member_ids = [m["user_id"] for m in members]
    else:
        conn.execute("UPDATE guilds SET exp=? WHERE id=?", (new_exp, guild_id))
    conn.commit()
    conn.close()   # ← TUTUP dulu sebelum panggil add_notification / recalculate_all_buffs

    # ── Step 2: Notifikasi & recalc buff (koneksi terpisah, tidak nested) ─────
    if leveled:
        for uid in member_ids:
            add_notification(uid, tr_db(user_id=uid, key="db_guild_level_up", name=g['name'], lvl=new_level), "levelup")
            recalculate_all_buffs(uid)

def delete_habit(user_id, habit_id):
    purge_trash()
    conn = get_conn()
    trash_id = _stash_before_delete(conn, user_id, "habits", habit_id, "habit")
    conn.execute("DELETE FROM habits WHERE id=? AND user_id=?",
                 (habit_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "trash_id": trash_id}


@retry_on_lock
def reset_daily_tasks(user_id):
    today = date.today().isoformat()
    conn = get_conn()
    conn.execute(
        "UPDATE habits SET done_today=0"
        " WHERE user_id=? AND (last_done IS NULL OR last_done!=?)",
        (user_id, today))
    conn.execute(
        "UPDATE dailies SET done_today=0"
        " WHERE user_id=? AND (last_done IS NULL OR last_done!=?)",
        (user_id, today))
    conn.execute(
        "UPDATE sport_activities SET done_today=0"
        " WHERE user_id=? AND (last_done IS NULL OR last_done!=?)",
        (user_id, today))
    conn.commit()
    fill_skipped_history(user_id) 
    conn.close()


# ── Dailies ───────────────────────────────────────────────────────────────────
def get_dailies(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM dailies WHERE user_id=? ORDER BY sort_order",
        (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_daily(user_id, name, icon="📅", difficulty="medium", notes="", repeat_days=""):
    conn = get_conn()
    # Hitung sort_order terakhir untuk user ini tanpa folder
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM dailies WHERE user_id=? AND folder_id IS NULL",
        (user_id,)
    ).fetchone()[0]
    new_order = max_order + 1

    conn.execute(
        "INSERT INTO dailies(user_id,name,icon,difficulty,"
        "xp_reward,gold_reward,notes,sort_order,repeat_days) VALUES(?,?,?,?,?,?,?,?,?)",
        (user_id, name, icon, difficulty,
         _DAILY_XP.get(difficulty, 30), _DAILY_GLD.get(difficulty, 6), notes, new_order,
         repeat_days or "")
    )
    conn.commit()
    conn.close()

def update_daily(daily_id, user_id, **kwargs):
    if "difficulty" in kwargs:
        diff = kwargs["difficulty"]
        kwargs.setdefault("xp_reward", _DAILY_XP.get(diff, 30))
        kwargs.setdefault("gold_reward", _DAILY_GLD.get(diff, 6))
    
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(f"UPDATE dailies SET {fields} WHERE id=? AND user_id=?", list(kwargs.values()) + [daily_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def complete_daily(user_id, daily_id):
    conn = get_conn()
    if conn.in_transaction:
        return {"ok": False, "msg": "Daily transaction already in progress"}
    original = _db_conn_local.conn
    proxy = _RewardTransactionConnection(conn)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _db_conn_local.conn = proxy
        user = conn.execute("SELECT is_locked,skill_buff_data FROM users WHERE id=?", (user_id,)).fetchone()
        if not user or user['is_locked']:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
        row = conn.execute("SELECT * FROM dailies WHERE id=? AND user_id=?", (daily_id,user_id)).fetchone()
        if not row or row['done_today']:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_daily_already_done")}
        d = dict(row)
        buffs = json.loads(user['skill_buff_data'] or '{}')
        if not isinstance(buffs, dict):
            raise ValueError('invalid skill buff state')
        streak_bonus = 2 if buffs.pop('double_streak', None) else 1
        if streak_bonus == 2 and buffs.get('d09_nonboss_origin') == 'rogue':
            buffs.pop('d09_nonboss_origin', None)
        today = date.today().isoformat()
        conn.execute("UPDATE dailies SET done_today=1, streak=?, last_done=?, last_action='up', fail_streak=0 WHERE id=?", (d['streak']+streak_bonus,today,daily_id))
        conn.execute("UPDATE users SET skill_buff_data=?,total_dailies_done=total_dailies_done+1,total_tasks_completed=total_tasks_completed+1 WHERE id=?", (json.dumps(buffs),user_id))
        new_total = conn.execute("SELECT total_tasks_completed FROM users WHERE id=?", (user_id,)).fetchone()[0]
        restore_mp(user_id, 5)
        check_achievements(user_id, "daily_complete", 1)
        check_achievements(user_id, "total_tasks", new_total)
        log_task_history(user_id, "daily", daily_id, "success", today)
        result = gain_xp_gold(user_id, d["xp_reward"], d["gold_reward"])
        if not result or not result.get('ok') or proxy.rolled_back or not conn.in_transaction:
            conn.rollback()
            return result or {"ok": False, "msg": tr_db(user_id=user_id, key="db_daily_already_done")}
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        _db_conn_local.conn = original
        conn.close()

@retry_on_lock
def fail_daily(user_id, daily_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    d = conn.execute("SELECT * FROM dailies WHERE id=? AND user_id=?", (daily_id, user_id)).fetchone()
    if not d or d["done_today"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_daily_fail_already")}
    
    today = date.today().isoformat()
    
    # ── CEK FREEZE SLOT ──
    if d["freeze_slots"] > 0:
        new_freeze = d["freeze_slots"] - 1
        conn.execute("""
            UPDATE dailies 
            SET done_today=1, freeze_slots=?, last_done=?, last_action='frozen' 
            WHERE id=?
        """, (new_freeze, today, daily_id))
        conn.execute("UPDATE users SET total_dailies_done=total_dailies_done+1 WHERE id=?", (user_id,))
        conn.commit()
        conn.close()
        log_task_history(user_id, "daily", daily_id, "freeze", today)
        return {
            "ok": True,
            "freeze_used": True,
            "remaining_freezes": new_freeze,
            "msg": tr_db(user_id, "freeze_used_message", remaining=new_freeze)
        }
    
    # ── LOGIKA PENALTI NORMAL (jika tidak ada freeze) ──
    new_fail_streak = (d["fail_streak"] or 0) + 1
    conn.execute("""
        UPDATE dailies 
        SET done_today=1, streak=0, fail_streak=?, last_done=?, last_action='down' 
        WHERE id=?
    """, (new_fail_streak, today, daily_id))
    conn.execute("UPDATE users SET total_dailies_done=total_dailies_done+1 WHERE id=?", (user_id,))
    conn.commit()
    conn.close()

    log_task_history(user_id, "daily", daily_id, "fail", today)

    u = get_user(user_id)
    damage_taken = 0
    penalty_type = "hp"
    penalty_amount = 0

    if u.get("hp", 0) > 0:
        hp_result = lose_hp(user_id, 5, ignore_reduction=True)
        damage_taken = hp_result.get("damage_taken", 0)
        penalty_type = "hp"
        penalty_amount = damage_taken
        u = get_user(user_id)

    if u.get("hp", 0) <= 0:
        gold_result = penalize_gold(user_id, base_amount=5)
        gold_lost = gold_result.get("gold_lost", 0)
        if gold_lost > 0:
            penalty_type = "gold"
            penalty_amount = gold_lost
            add_notification(user_id, tr_db(user_id=user_id, key="penalty_hp_zero_gold", gold=gold_lost), "warning")
        else:
            xp_result = penalize_xp(user_id)
            xp_lost = xp_result.get("xp_lost", 0)
            if xp_lost > 0:
                penalty_type = "xp"
                penalty_amount = xp_lost
            else:
                penalty_type = "none"
                penalty_amount = 0
                add_notification(user_id, tr_db(user_id=user_id, key="penalty_all_failed"), "error")

    return {
        "ok": True,
        "lost_hp": damage_taken,
        "fail_streak": new_fail_streak,
        "penalty_type": penalty_type,
        "penalty_amount": penalty_amount
    }

def delete_daily(user_id, daily_id):
    purge_trash()
    conn = get_conn()
    trash_id = _stash_before_delete(conn, user_id, "dailies", daily_id, "daily")
    conn.execute("DELETE FROM dailies WHERE id=? AND user_id=?",
                 (daily_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "trash_id": trash_id}

def add_freeze_to_daily(user_id, daily_id):
    """Gunakan 1 Ice Block untuk menambah 1 freeze slot ke Daily tertentu (max 3)."""
    conn = get_conn()
    try:
        daily = conn.execute(
            "SELECT id, freeze_slots FROM dailies WHERE id=? AND user_id=?",
            (daily_id, user_id)
        ).fetchone()
        if not daily:
            return {"ok": False, "msg": tr_db(user_id, "db_daily_not_found")}
        
        if daily["freeze_slots"] >= 3:
            return {"ok": False, "msg": tr_db(user_id, "freeze_max_reached")}
        
        inv = conn.execute(
            "SELECT id FROM inventory WHERE user_id=? AND item_id='ice_block' AND quantity>0",
            (user_id,)
        ).fetchone()
        if not inv:
            return {"ok": False, "msg": tr_db(user_id, "freeze_no_item")}
        
        conn.execute("UPDATE inventory SET quantity = quantity - 1 WHERE id=?", (inv["id"],))
        new_freeze = daily["freeze_slots"] + 1
        conn.execute(
            "UPDATE dailies SET freeze_slots = freeze_slots + 1 WHERE id=?",
            (daily_id,)
        )
        conn.commit()
        return {
            "ok": True,
            "remaining": new_freeze,
            "msg": tr_db(user_id, "freeze_added_success", remaining=new_freeze)
        }
    except Exception as e:
        conn.rollback()
        return {"ok": False, "msg": tr_db(user_id, "freeze_error", error=str(e))}
    finally:
        conn.close()


# ── Todos ─────────────────────────────────────────────────────────────────────

def get_todos(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM todos WHERE user_id=? ORDER BY sort_order",
        (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_todo(user_id, name, priority="medium", icon="📜",
             due_date=None, notes=""):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Hitung sort_order terakhir untuk user ini tanpa folder
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM todos WHERE user_id=? AND folder_id IS NULL",
        (user_id,)
    ).fetchone()[0]
    new_order = max_order + 1

    conn.execute(
        "INSERT INTO todos(user_id,name,icon,priority,"
        "xp_reward,gold_reward,due_date,notes,sort_order) VALUES(?,?,?,?,?,?,?,?,?)",
        (user_id, name, icon, priority,
         _TODO_XP.get(priority, 40), _TODO_GLD.get(priority, 8), due_date, notes, new_order)
    )
    conn.commit()
    conn.close()

def update_todo(todo_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if "priority" in kwargs:
        prio = kwargs["priority"]
        kwargs.setdefault("xp_reward", _TODO_XP.get(prio, 40))
        kwargs.setdefault("gold_reward", _TODO_GLD.get(prio, 8))
    
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(f"UPDATE todos SET {fields} WHERE id=? AND user_id=?", list(kwargs.values()) + [todo_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def complete_todo(user_id, todo_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        t = conn.execute("SELECT * FROM todos WHERE id=? AND user_id=?", (todo_id, user_id)).fetchone()
        if not t or t["done"]:
            return {"ok": False}
        conn.execute("UPDATE todos SET done=1 WHERE id=?", (todo_id,))
        conn.execute("UPDATE users SET total_todos_done=total_todos_done+1 WHERE id=?", (user_id,))
        conn.execute("UPDATE users SET total_tasks_completed = total_tasks_completed + 1 WHERE id=?", (user_id,))
        new_total = conn.execute("SELECT total_tasks_completed FROM users WHERE id=?", (user_id,)).fetchone()[0]
        xp_reward = t["xp_reward"]
        gold_reward = t["gold_reward"]
        conn.commit()
    finally:
        conn.close()
    
    # Panggil log_task_history setelah transaksi selesai untuk menghindari deadlock
    today = date.today().isoformat()
    log_task_history(user_id, "todo", todo_id, "success", today)
    
    restore_mp(user_id, 4)
    check_achievements(user_id, "todo_complete", 1)
    check_achievements(user_id, "total_tasks", new_total)
    return gain_xp_gold(user_id, xp_reward, gold_reward)

def delete_todo(user_id, todo_id):
    purge_trash()
    conn = get_conn()
    if is_account_locked(user_id):
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    trash_id = _stash_before_delete(conn, user_id, "todos", todo_id, "todo")
    conn.execute("DELETE FROM todos WHERE id=? AND user_id=?",
                 (todo_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "trash_id": trash_id}

# ═══════════════════════════════════════════════════════════════════════════
#  TASK FOLDERS  (shared by habits / dailies / todos / sport)
# ═══════════════════════════════════════════════════════════════════════════

def get_task_folders(user_id, mode):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM task_folders WHERE user_id=? AND mode=? ORDER BY created_at",
        (user_id, mode)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_task_folder(user_id, mode, name, icon="📁"):
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO task_folders(user_id,mode,name,icon) VALUES(?,?,?,?)",
        (user_id, mode, name, icon))
    folder_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "folder_id": folder_id}


def update_task_folder(folder_id, user_id, **kwargs):
    if not kwargs:
        return
    conn = get_conn()
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn.execute(
        f"UPDATE task_folders SET {fields} WHERE id=? AND user_id=?",
        list(kwargs.values()) + [folder_id, user_id])
    conn.commit()
    conn.close()


def delete_task_folder(user_id, folder_id, mode):
    """Hapus folder dan lepas semua item dari folder tersebut (set folder_id=NULL)."""
    conn = get_conn()
    table_map = {"habit": "habits", "daily": "dailies",
                 "todo": "todos", "sport": "sport_activities"}
    tbl = table_map.get(mode)
    if tbl:
        conn.execute(f"UPDATE {tbl} SET folder_id=NULL WHERE folder_id=? AND user_id=?",
                     (folder_id, user_id))
    conn.execute("DELETE FROM task_folders WHERE id=? AND user_id=?",
                 (folder_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}


def duplicate_task_folder(user_id, folder_id, mode):
    """Duplikasi folder beserta semua item di dalamnya."""
    conn = get_conn()
    folder = conn.execute(
        "SELECT * FROM task_folders WHERE id=? AND user_id=?",
        (folder_id, user_id)).fetchone()
    if not folder:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_folder_not_found")}

    # Buat folder baru
    cur = conn.execute(
        "INSERT INTO task_folders(user_id,mode,name,icon) VALUES(?,?,?,?)",
        (user_id, mode, folder["name"], folder["icon"]))
    new_folder_id = cur.lastrowid
    conn.commit()
    conn.close()

    # Duplikasi semua item dalam folder
    table_map = {"habit": "habits", "daily": "dailies",
                 "todo": "todos", "sport": "sport_activities"}
    tbl = table_map.get(mode)
    if tbl:
        conn2 = get_conn()
        items = conn2.execute(
            f"SELECT * FROM {tbl} WHERE folder_id=? AND user_id=?",
            (folder_id, user_id)).fetchall()
        for item in items:
            d = dict(item)
            d.pop("id", None)
            d["folder_id"] = new_folder_id
            # Reset progress fields
            for field in ("done_today","done","streak","last_done","last_action","counter_up","counter_down"):
                if field in d:
                    d[field] = 0 if field != "last_done" and field != "last_action" else ""
            cols   = ", ".join(d.keys())
            placeholders = ", ".join("?" * len(d))
            conn2.execute(f"INSERT INTO {tbl}({cols}) VALUES({placeholders})",
                          list(d.values()))
        conn2.commit()
        conn2.close()

    return {"ok": True, "new_folder_id": new_folder_id}


def set_item_folder(user_id, mode, item_id, folder_id):
    table_map = {
        "habit": "habits",
        "daily": "dailies",
        "todo": "todos",
        "sport": "sport_activities",
        "economy": "economy_items",
        "food": "food_logs"
    }
    tbl = table_map.get(mode)
    if not tbl:
        return

    conn = get_conn()
    try:
        if mode == "food":
            # folder_id di sini adalah meal_type (string)
            if folder_id not in ("breakfast", "lunch", "dinner", "snack", None):
                folder_id = "snack"  # fallback
            conn.execute(
                f"UPDATE {tbl} SET meal_type=? WHERE id=? AND user_id=?",
                (folder_id, item_id, user_id)
            )
            conn.commit()
            return

        # Mode lain: update folder_id dan sort_order
        if folder_id is not None:
            row = conn.execute(
                f"SELECT MAX(sort_order) as max_order FROM {tbl} WHERE user_id=? AND folder_id=?",
                (user_id, folder_id)
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT MAX(sort_order) as max_order FROM {tbl} WHERE user_id=? AND folder_id IS NULL",
                (user_id,)
            ).fetchone()
        max_order = row["max_order"] if row and row["max_order"] is not None else -1
        new_order = max_order + 1
        conn.execute(
            f"UPDATE {tbl} SET folder_id=?, sort_order=? WHERE id=? AND user_id=?",
            (folder_id, new_order, item_id, user_id)
        )
        conn.commit()
    finally:
        conn.close()


@retry_on_lock
def reorder_tasks(user_id, mode, items):
    """Persist drag & drop order.

    ``mode``: 'habit' | 'daily' | 'todo' (alias 'quest').
    ``items``: list of ``{'id': <int>, 'folderId': <int|None>}`` in the desired
    order. Reassigns ``sort_order = index`` (0..n) and ``folder_id`` for each,
    so the same call handles reorder-within-a-folder AND moves across folders.
    Returns ``{'ok': True}``.
    """
    mapping = {"habit": "habits", "daily": "dailies", "todo": "todos", "quest": "todos",
               "sport": "sport_activities"}
    tbl = mapping.get(str(mode).lower())
    if not tbl:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_invalid_mode")}
    conn = get_conn()
    try:
        for idx, itm in enumerate(items or []):
            try:
                item_id = int(itm.get("id"))
            except (TypeError, ValueError):
                continue
            fid = itm.get("folderId") if "folderId" in itm else itm.get("folder_id")
            if fid in (None, "", "null"):
                conn.execute(
                    f"UPDATE {tbl} SET sort_order=?, folder_id=NULL WHERE id=? AND user_id=?",
                    (idx, item_id, user_id),
                )
            else:
                try:
                    fid = int(fid)
                except (TypeError, ValueError):
                    continue
                conn.execute(
                    f"UPDATE {tbl} SET sort_order=?, folder_id=? WHERE id=? AND user_id=?",
                    (idx, fid, item_id, user_id),
                )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@retry_on_lock
def restore_task_from_trash(user_id, trash_id):
    """Alias aman untuk restore_from_trash agar dipakai endpoint /api/trash/restore."""
    try:
        return restore_from_trash(user_id, int(trash_id))
    except (TypeError, ValueError):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}


SPORT_TYPES = {
    "running":      {"name": "Lari",          "icon": "🏃"},
    "gym":          {"name": "Gym",            "icon": "🏋️"},
    "cycling":      {"name": "Bersepeda",      "icon": "🚴"},
    "swimming":     {"name": "Renang",         "icon": "🏊"},
    "yoga":         {"name": "Yoga",           "icon": "🧘"},
    "football":     {"name": "Olahraga Bola",  "icon": "⚽"},
    "calisthenics": {"name": "Kalistenik",     "icon": "🤸"},
    "martial_arts": {"name": "Bela Diri",      "icon": "🥊"},
    "badminton":    {"name": "Badminton",       "icon": "🏸"},
    "other":        {"name": "Lainnya",         "icon": "🏅"},
}

# XP / Gold / Sport Points reward per difficulty
_SP_XP  = {"easy": 15, "medium": 25, "hard": 40, "epic": 60}
_SP_GLD = {"easy": 3,  "medium": 5,  "hard": 8,  "epic": 12}
_SP_PTS = {"easy": 8,  "medium": 15, "hard": 25, "epic": 40}


def get_sport_activities(user_id, sport_type=None):
    conn = get_conn()
    if sport_type:
        rows = conn.execute(
            "SELECT * FROM sport_activities WHERE user_id=? AND sport_type=? ORDER BY sort_order",
            (user_id, sport_type)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM sport_activities WHERE user_id=? ORDER BY sort_order",
            (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_sport_activity(user_id, name, sport_type="running", icon="🏃",
                       difficulty="medium", notes="", calories_burned=0, duration_minutes=30):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Hitung sort_order terakhir untuk user ini tanpa folder
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM sport_activities WHERE user_id=? AND folder_id IS NULL",
        (user_id,)
    ).fetchone()[0]
    new_order = max_order + 1

    conn.execute("""
        INSERT INTO sport_activities
        (user_id, name, sport_type, icon, difficulty,
         xp_reward, gold_reward, sport_points_reward, notes,
         calories_burned, duration_minutes, sort_order)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
    """, (user_id, name, sport_type, icon, difficulty,
          _SP_XP.get(difficulty, 25), _SP_GLD.get(difficulty, 5),
          _SP_PTS.get(difficulty, 15), notes,
          calories_burned, duration_minutes, new_order))
    conn.commit()
    conn.close()


def update_sport_activity(activity_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Jika difficulty berubah, sesuaikan reward otomatis
    if "difficulty" in kwargs:
        diff = kwargs["difficulty"]
        kwargs.setdefault("xp_reward",           _SP_XP.get(diff, 25))
        kwargs.setdefault("gold_reward",          _SP_GLD.get(diff, 5))
        kwargs.setdefault("sport_points_reward",  _SP_PTS.get(diff, 15))
    conn = get_conn()
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn.execute(
        f"UPDATE sport_activities SET {fields} WHERE id=? AND user_id=?",
        list(kwargs.values()) + [activity_id, user_id])
    conn.commit()
    conn.close()


@retry_on_lock
def delete_sport_activity(user_id, activity_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    row = conn.execute("SELECT last_done FROM sport_activities WHERE id=? AND user_id=?", (activity_id, user_id)).fetchone()
    log_date = row["last_done"] if row else None
    conn.execute("DELETE FROM sport_activities WHERE id=? AND user_id=?", (activity_id, user_id))
    conn.commit()
    conn.close()
    if log_date:
        update_daily_net_calories(user_id, log_date)


@retry_on_lock
def complete_sport_activity(user_id, activity_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        a = conn.execute("SELECT * FROM sport_activities WHERE id=? AND user_id=?", (activity_id, user_id)).fetchone()
        if not a:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_sport_activity_not_found")}
        if a["done_today"]:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_sport_activity_done_today")}
        today = date.today().isoformat()
        conn.execute("UPDATE sport_activities SET done_today=1, streak=streak+1, last_done=? WHERE id=?", (today, activity_id))
        conn.commit()
    finally:
        conn.close()
    today = date.today().isoformat()
    log_task_history(user_id, "sport", activity_id, "success", today)
    result = gain_xp_gold(user_id, a["xp_reward"], a["gold_reward"])
    sp_result = gain_sport_points(user_id, a["sport_points_reward"])
    result["sport_points_gained"] = a["sport_points_reward"]
    result["sport_leveled_up"] = sp_result.get("leveled_up", False)
    result["new_sport_level"] = sp_result.get("new_sport_level", 1)
    result["new_sport_xp"] = sp_result.get("new_sport_xp", 0)
    check_achievements(user_id, "sport_points", a["sport_points_reward"])
    check_achievements(user_id, "sport_streak", a["streak"] + 1)
    update_daily_net_calories(user_id, today)
    return result


def gain_sport_points(user_id, points):
    """Tambahkan sport points & hitung sport level.
    Sport level TIDAK mempengaruhi main level/XP user sama sekali.
    Formula naik level: butuh level*100 sport points.
    """
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    row = conn.execute(
        "SELECT COALESCE(sport_level,1) as sport_level,"
        " COALESCE(sport_xp,0) as sport_xp,"
        " COALESCE(total_sport_points_earned,0) as total_sport_points_earned"
        " FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        conn.close()
        return {"ok": False}

    new_sport_xp   = row["sport_xp"] + points
    new_sport_lvl  = row["sport_level"]
    total_earned   = row["total_sport_points_earned"] + points
    leveled        = False
    needed         = new_sport_lvl * 100
    while new_sport_xp >= needed:
        new_sport_xp -= needed
        new_sport_lvl += 1
        leveled = True
        needed = new_sport_lvl * 100

    conn.execute(
        "UPDATE users SET sport_xp=?, sport_level=?, total_sport_points_earned=?"
        " WHERE id=?",
        (new_sport_xp, new_sport_lvl, total_earned, user_id))
    conn.commit()
    conn.close()

    if leveled:
        add_notification(user_id, tr_db(user_id=user_id, key="db_sport_level_up", lvl=new_sport_lvl), "levelup")

    return {"ok": True, "leveled_up": leveled,
            "new_sport_level": new_sport_lvl,
            "new_sport_xp": new_sport_xp}

# ── Duplikasi ─────────────────────────────────────────
def duplicate_habit(user_id, habit_id, folder_id=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    h = conn.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, user_id)).fetchone()
    if not h:
        conn.close()
        return {"ok": False}
    new_name = h['name']  # tanpa tambahan (copy)
    # I01 (v1.7.2): duplikat masuk folder target eksplisit (folder aktif UI),
    # bila tidak ada → salin folder asli (dulu folder_id terbuang → Ungrouped).
    target_folder = folder_id if folder_id not in (None, "") else h['folder_id']
    conn.execute("""
        INSERT INTO habits(user_id,name,icon,difficulty,xp_reward,gold_reward,positive,negative,notes,folder_id)
        VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (user_id, new_name, h['icon'], h['difficulty'], h['xp_reward'], h['gold_reward'],
          h['positive'], h['negative'], h['notes'], target_folder))
    conn.commit()
    conn.close()
    return {"ok": True}

def duplicate_daily(user_id, daily_id, folder_id=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    d = conn.execute("SELECT * FROM dailies WHERE id=? AND user_id=?", (daily_id, user_id)).fetchone()
    if not d:
        conn.close()
        return {"ok": False}
    new_name = d['name']  # tanpa tambahan (copy)
    # I01 (v1.7.2): folder target eksplisit / salin folder asli (lihat duplicate_habit).
    target_folder = folder_id if folder_id not in (None, "") else d['folder_id']
    conn.execute("""
        INSERT INTO dailies(user_id,name,icon,difficulty,xp_reward,gold_reward,notes,folder_id)
        VALUES(?,?,?,?,?,?,?,?)
    """, (user_id, new_name, d['icon'], d['difficulty'], d['xp_reward'], d['gold_reward'], d['notes'], target_folder))
    conn.commit()
    conn.close()
    return {"ok": True}

def duplicate_todo(user_id, todo_id, folder_id=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    t = conn.execute("SELECT * FROM todos WHERE id=? AND user_id=?", (todo_id, user_id)).fetchone()
    if not t:
        conn.close()
        return {"ok": False}
    new_name = t['name']  # tanpa tambahan (copy)
    # I01 (v1.7.2): folder target eksplisit / salin folder asli (lihat duplicate_habit).
    target_folder = folder_id if folder_id not in (None, "") else t['folder_id']
    conn.execute("""
        INSERT INTO todos(user_id,name,icon,priority,xp_reward,gold_reward,due_date,notes,folder_id)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, (user_id, new_name, t['icon'], t['priority'], t['xp_reward'], t['gold_reward'], t['due_date'], t['notes'], target_folder))
    conn.commit()
    conn.close()
    return {"ok": True}

def duplicate_sport_activity(user_id, activity_id, folder_id=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    a = conn.execute("SELECT * FROM sport_activities WHERE id=? AND user_id=?", (activity_id, user_id)).fetchone()
    if not a:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_sport_activity_not_found")}
    new_name = a['name']  # tanpa tambahan (copy)
    # I01 (v1.7.2): folder target eksplisit / salin folder asli (lihat duplicate_habit).
    target_folder = folder_id if folder_id not in (None, "") else a['folder_id']
    conn.execute("""
        INSERT INTO sport_activities(
            user_id, name, sport_type, icon, difficulty,
            xp_reward, gold_reward, sport_points_reward, notes, folder_id
        ) VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (user_id, new_name, a['sport_type'], a['icon'], a['difficulty'],
          a['xp_reward'], a['gold_reward'], a['sport_points_reward'], a['notes'], target_folder))
    conn.commit()
    conn.close()
    return {"ok": True}

# ── Shop data ─────────────────────────────────────────────────────────────────

SHOP_ITEMS = {
    "wooden_sword": {"name": "Wooden Sword", "icon": "🗡️", "cost": 50, "type": "weapon", "desc": "Starter blade", "buff": {"boss_dmg": 2}, "buff_desc": "+2 Boss Damage"},
    "enchanted_bow": {"name": "Enchanted Bow", "icon": "🏹", "cost": 180, "type": "weapon", "desc": "Ranged power", "buff": {"boss_dmg": 7}, "buff_desc": "+6 Boss Damage"},
    "trident": {"name": "Trident", "icon": "🔱", "cost": 350, "type": "weapon", "desc": "Legendary weapon", "buff": {"boss_dmg": 11}, "buff_desc": "+10 Boss Damage"},
    "iron_sword": {"name": "Iron Sword", "icon": "🗡️", "cost": 100, "type": "weapon", "desc": "Sharp blade", "buff": {"crit_chance": 8}, "buff_desc": "+8% Critical Chance"},
    "diamond_sword": {"name": "Diamond Sword", "icon": "💎", "cost": 320, "type": "weapon", "desc": "Powerful strike", "buff": {"crit_chance": 15}, "buff_desc": "+15% Critical Chance"},
    "netherite_sword": {"name": "Netherite Sword", "icon": "⚔️", "cost": 650, "type": "weapon", "desc": "Legendary blade", "buff": {"crit_chance": 20, "boss_dmg": 5}, "buff_desc": "+20% Critical Chance, +5 Boss DMG"},
    "shield": {"name": "Shield", "icon": "🛡️", "cost": 120, "type": "armor", "desc": "Reduces HP damage", "buff": {"hp_reduc": 9}, "buff_desc": "-8 per HP hit taken"},
    "golden_boots": {"name": "Golden Boots", "icon": "👢", "cost": 140, "type": "armor", "desc": "Swift & rich", "buff": {"gold_pct": 11}, "buff_desc": "+10% Gold earned"},
    "diamond_armor": {"name": "Diamond Armor", "icon": "💎", "cost": 300, "type": "armor", "desc": "Max protection", "buff": {"hp_reduc": 15}, "buff_desc": "-15 per HP hit taken"},
    "elytra": {"name": "Elytra Wings", "icon": "🪽", "cost": 500, "type": "armor", "desc": "Glide & grow", "buff": {"xp_pct": 12}, "buff_desc": "+10% XP all sources"},
    "tower_shield": {"name": "Tower Shield", "icon": "🛡️", "cost": 200, "type": "armor", "desc": "Great defense", "buff": {"block_strength": 18}, "buff_desc": "+15 Block Strength"},
    "guardian_chestplate": {"name": "Guardian Chestplate", "icon": "🛡️", "cost": 380, "type": "armor", "desc": "Guardian armor", "buff": {"block_chance": 10, "block_strength": 15}, "buff_desc": "+10% Block Chance, +15 Block Strength"},
    "diamond_chestplate": {"name": "Diamond Chestplate", "icon": "💎", "cost": 600, "type": "armor", "desc": "Diamond protection", "buff": {"block_chance": 16, "block_strength": 20}, "buff_desc": "+15% Block Chance, +20 Block Strength"},
    "iron_pickaxe": {"name": "Iron Pickaxe", "icon": "⛏️", "cost": 100, "type": "tool", "desc": "Mine habits faster", "buff": {"xp_pct": 9}, "buff_desc": "+8% XP from habits"},
    "compass": {"name": "Compass", "icon": "🧭", "cost": 80, "type": "tool", "desc": "Navigate to gold", "buff": {"gold_pct": 7}, "buff_desc": "+6% Gold earned"},
    "spyglass": {"name": "Spyglass", "icon": "🔭", "cost": 90, "type": "tool", "desc": "Scout ahead", "buff": {}, "buff_desc": "Reveal boss stats"},
    "ice_block": {"name": "Ice Block", "icon": "🧊", "cost": 25, "type": "consumable", "desc": "Freeze Daily streak (1 slot)", "buff": {}, "buff_desc": "Use: +1 Freeze Slot for a Daily"},
    "blaze_rod": {"name": "Blaze Rod", "icon": "🔥", "cost": 160, "type": "special", "desc": "Nether fire", "buff": {"boss_dmg": 4}, "buff_desc": "+4 Boss Damage"},
    "totem": {"name": "Totem of Life", "icon": "🗿", "cost": 400, "type": "legendary", "desc": "Auto-revive from death", "buff": {"revive": True}, "buff_desc": "Auto-revive once at 30% HP"},
    "golden_apple": {"name": "Golden Apple", "icon": "🍎", "cost": 50, "type": "consumable", "desc": "Restore 25 HP", "buff": {}, "buff_desc": "Use: +25 HP"},
    "enchanted_apple": {"name": "Enchanted Apple", "icon": "🍏", "cost": 200, "type": "consumable", "desc": "Restore 100 HP", "buff": {}, "buff_desc": "Use: +100 HP"},
    "health_potion": {"name": "Health Potion", "icon": "❤️‍🩹", "cost": 100, "type": "consumable", "desc": "Restore 50 HP", "buff": {}, "buff_desc": "Use: +50 HP"},
    "greater_health_potion": {"name": "Greater Health Potion", "icon": "❤️", "cost": 150, "type": "consumable", "desc": "Restore 75 HP", "buff": {}, "buff_desc": "Use: +75 HP"},
    "mana_potion": {"name": "Mana Potion", "icon": "💙", "cost": 80, "type": "consumable", "desc": "Restore 15 MP", "buff": {}, "buff_desc": "Use: +15 MP"},
    "greater_mana_potion": {"name": "Greater Mana Potion", "icon": "💎", "cost": 200, "type": "consumable", "desc": "Restore 35 MP", "buff": {}, "buff_desc": "Use: +35 MP"},
    "super_mana_potion": {"name": "Super Mana Potion", "icon": "🔮", "cost": 500, "type": "consumable", "desc": "Restore 80 MP", "buff": {}, "buff_desc": "Use: +80 MP"},
    "elixir": {"name": "Elixir of Life", "icon": "🧪", "cost": 1000, "type": "consumable", "desc": "Restore 80 HP & 40 MP", "buff": {}, "buff_desc": "Use: +80 HP & +40 MP"},
    "ender_pearl": {"name": "Ender Pearl", "icon": "🔮", "cost": 300, "type": "consumable", "desc": "Permanently increase Max MP", "buff": {}, "buff_desc": "Use: +30 Max MP (permanent)"},
    "nether_star": {"name": "Nether Star", "icon": "⭐", "cost": 700, "type": "legendary", "desc": "Power of the Nether", "buff": {"xp_pct": 10, "gold_pct": 10, "boss_dmg": 5}, "buff_desc": "+10% XP, +10% Gold, +5 Boss DMG"},
    "beacon": {"name": "Beacon", "icon": "🏮", "cost": 1200, "type": "legendary", "desc": "Strongest relic", "buff": {"xp_pct": 12, "gold_pct": 12, "boss_dmg": 9, "hp_reduc": 5}, "buff_desc": "+12% XP, +12% Gold, +8 DMG, -5 HP taken"},
    "bedrock_sword": {"name": "Bedrock Sword", "icon": "🪨", "cost": 2500, "type": "weapon", "desc": "Crafted from two legends", "buff": {"crit_chance": 25, "boss_dmg": 18}, "buff_desc": "+25% Critical Chance, +18 Boss DMG", "craft_only": True},
    "phantom_wings": {"name": "Phantom Wings", "icon": "🕊️", "cost": 1800, "type": "armor", "desc": "Crafted wind & riches", "buff": {"xp_pct": 18, "gold_pct": 10}, "buff_desc": "+18% XP, +10% Gold earned", "craft_only": True},
    "aegis_of_void": {"name": "Aegis of the Void", "icon": "🛡️", "cost": 2400, "type": "armor", "desc": "Crafted ultimate defense", "buff": {"hp_reduc": 25, "block_chance": 20, "block_strength": 30}, "buff_desc": "-25 HP taken, +20% Block, +30 Block STR", "craft_only": True},
    "ketupat_feast": {"name": "Ketupat Feast", "icon": "🍙", "cost": 75, "type": "consumable", "desc": "Lebaran special meal", "buff": {}, "buff_desc": "Use: +75 HP", "seasonal": "ramadan"},
    "candy_bag": {"name": "Candy Bag", "icon": "🍬", "cost": 40, "type": "consumable", "desc": "Trick or treat!", "buff": {}, "buff_desc": "Use: +30 HP", "seasonal": "halloween"},
    "snowball_fight": {"name": "Snowball Fight", "icon": "❄️", "cost": 50, "type": "consumable", "desc": "Christmas fun", "buff": {}, "buff_desc": "Use: +50 HP", "seasonal": "christmas"},
    "storm_blade": {"name": "Storm Blade", "icon": "🌩️", "cost": 950, "type": "weapon", "desc": "Slash with thunder speed", "buff": {"boss_dmg": 13, "crit_chance": 8}, "buff_desc": "+10 Boss DMG, +8% Crit Chance"},
    "obsidian_dagger": {"name": "Obsidian Dagger", "icon": "🔪", "cost": 420, "type": "weapon", "desc": "Silent but deadly", "buff": {"crit_chance": 19}, "buff_desc": "+18% Critical Chance"},
    "turtle_shell": {"name": "Turtle Shell Helm", "icon": "🐢", "cost": 380, "type": "armor", "desc": "Slow but unbreakable", "buff": {"hp_reduc": 10, "block_chance": 6}, "buff_desc": "-10 HP taken, +6% Block Chance"},
    "wind_cloak": {"name": "Wind Cloak", "icon": "🌬️", "cost": 380, "type": "armor", "desc": "Light as air, rich as wind", "buff": {"xp_pct": 7, "gold_pct": 7}, "buff_desc": "+6% XP, +6% Gold"},
    "lucky_charm": {"name": "Lucky Charm", "icon": "🍀", "cost": 260, "type": "tool", "desc": "Fortune favors the grind", "buff": {"xp_pct": 5, "gold_pct": 6}, "buff_desc": "+4% XP, +6% Gold"},
    "scholar_tome": {"name": "Scholar's Tome", "icon": "📖", "cost": 320, "type": "tool", "desc": "Knowledge is XP", "buff": {"xp_pct": 10}, "buff_desc": "+9% XP earned"},
    "honey_bottle": {"name": "Honey Bottle", "icon": "🍯", "cost": 60, "type": "consumable", "desc": "Sweet recovery", "buff": {}, "buff_desc": "Use: +35 HP"},
    "sturdy_stew": {"name": "Sturdy Stew", "icon": "🍲", "cost": 90, "type": "consumable", "desc": "Warm meal for body & mind", "buff": {}, "buff_desc": "Use: +20 HP & +10 MP"},
    "dragon_breath": {"name": "Dragon's Breath", "icon": "🐉", "cost": 240, "type": "consumable", "desc": "Bottled arcane fire", "buff": {}, "buff_desc": "Use: +60 MP"},
    "dragon_egg": {"name": "Dragon Egg", "icon": "🐲", "cost": 1600, "type": "legendary", "desc": "Slumbering ancient power", "buff": {"xp_pct": 13, "gold_pct": 12, "boss_dmg": 11}, "buff_desc": "+12% XP, +12% Gold, +10 Boss DMG"},
    "inferno_blade": {"name": "Inferno Blade", "icon": "🔥", "cost": 2800, "type": "weapon", "desc": "Forged in nether fire", "buff": {"boss_dmg": 24, "crit_chance": 12}, "buff_desc": "+22 Boss DMG, +12% Crit Chance", "craft_only": True},
    "healers_blessing": {"name": "Healer's Blessing", "icon": "💚", "cost": 2200, "type": "armor", "desc": "Blessed restorative ward", "buff": {"hp_reduc": 12, "mp_bonus": 30}, "buff_desc": "-8 HP taken, +25 Max MP", "craft_only": True},
    "gilded_compass": {"name": "Gilded Compass", "icon": "🧭", "cost": 2000, "type": "tool", "desc": "Points straight to treasure", "buff": {"gold_pct": 15, "xp_pct": 12}, "buff_desc": "+15% Gold, +10% XP", "craft_only": True},
    "bronze_sword": {"name": "Bronze Sword", "icon": "🗡️", "cost": 70, "type": "weapon", "desc": "Balanced starter blade", "buff": {"boss_dmg": 3}, "buff_desc": "+3 Boss Damage"},
    "steel_helm": {"name": "Steel Helm", "icon": "⛑️", "cost": 220, "type": "armor", "desc": "Sturdy head protection", "buff": {"hp_reduc": 9, "block_chance": 4}, "buff_desc": "-7 HP taken, +4% Block Chance"},
    "travelers_boots": {"name": "Traveler's Boots", "icon": "🥾", "cost": 190, "type": "armor", "desc": "For long journeys", "buff": {"gold_pct": 8, "xp_pct": 3}, "buff_desc": "+7% Gold, +3% XP"},
    "arcane_ring": {"name": "Arcane Ring", "icon": "💍", "cost": 450, "type": "tool", "desc": "Whispers of mana", "buff": {"xp_pct": 8, "gold_pct": 4}, "buff_desc": "+7% XP, +4% Gold"},
    "berry_pie": {"name": "Berry Pie", "icon": "🥧", "cost": 45, "type": "consumable", "desc": "Sweet healing", "buff": {}, "buff_desc": "Use: +30 HP"},
    "mana_cookie": {"name": "Mana Cookie", "icon": "🍪", "cost": 110, "type": "consumable", "desc": "Crumbly mana boost", "buff": {}, "buff_desc": "Use: +20 MP"},
    "frost_guard": {"name": "Frost Guard", "icon": "❄️", "cost": 2600, "type": "armor", "desc": "Crafted ice shield", "buff": {"hp_reduc": 18, "block_chance": 12, "block_strength": 10}, "buff_desc": "-12 HP taken, +8% Block, +10 Block STR", "craft_only": True},
    "scholar_crown": {"name": "Scholar Crown", "icon": "👑", "cost": 2400, "type": "tool", "desc": "Crown of wisdom", "buff": {"xp_pct": 15, "gold_pct": 6}, "buff_desc": "+14% XP, +6% Gold", "craft_only": True},
    "void_core": {"name": "Void Core", "icon": "🌑", "cost": 3000, "type": "legendary", "desc": "Heart of the void", "buff": {"xp_pct": 12, "gold_pct": 10, "boss_dmg": 7, "hp_reduc": 5}, "buff_desc": "+10% XP, +10% Gold, +7 DMG, -5 HP", "craft_only": True},
    "ember_charm": {"name": "Ember Charm", "icon": "🧿", "cost": 2200, "type": "tool", "desc": "Warm lucky ember", "buff": {"gold_pct": 9, "xp_pct": 6, "boss_dmg": 3}, "buff_desc": "+9% Gold, +6% XP, +2 Boss DMG", "craft_only": True},
}

# L05 (v1.7.4): PETS_DATA v2 — 39 pet dengan rank (common→secret), buff
# direbalance per tier, nama bilingual, skill aktif untuk Legendary+.
# Kunci lama (name/icon/cost/bonus/base_buff) tetap ada → backward compatible.
PETS_DATA = {
    "wolf": {"name": "Wolf", "name_id": "Serigala", "icon": "🐺", "cost": 150,
                 "rank": "common", "bonus": "+5% XP",
                 "base_buff": {"xp_pct": 5},
                 },
    "cat": {"name": "Cat", "name_id": "Kucing", "icon": "🐱", "cost": 120,
                 "rank": "common", "bonus": "-5 HP loss",
                 "base_buff": {"hp_reduc": 5},
                 },
    "parrot": {"name": "Parrot", "name_id": "Burung Beo", "icon": "🦜", "cost": 140,
                 "rank": "common", "bonus": "+4% Gold",
                 "base_buff": {"gold_pct": 4},
                 },
    "bee": {"name": "Bee", "name_id": "Lebah", "icon": "🐝", "cost": 110,
                 "rank": "common", "bonus": "-4 HP loss",
                 "base_buff": {"hp_reduc": 4},
                 },
    "turtle": {"name": "Turtle", "name_id": "Kura-kura", "icon": "🐢", "cost": 130,
                 "rank": "common", "bonus": "-6 HP loss",
                 "base_buff": {"hp_reduc": 6},
                 },
    "skeleton": {"name": "Skeleton", "name_id": "Tengkorak", "icon": "💀", "cost": 120,
                 "rank": "common", "bonus": "+3% Gold, +1 boss dmg",
                 "base_buff": {"gold_pct": 3, "boss_dmg": 1},
                 },
    "zombie": {"name": "Zombie", "name_id": "Zombi", "icon": "🧟", "cost": 100,
                 "rank": "common", "bonus": "+3% XP",
                 "base_buff": {"xp_pct": 3},
                 },
    "creeper": {"name": "Creeper", "name_id": "Creeper", "icon": "💥", "cost": 90,
                 "rank": "common", "bonus": "+3% Gold",
                 "base_buff": {"gold_pct": 3},
                 },
    "hamster": {"name": "Hamster", "name_id": "Hamster", "icon": "🐹", "cost": 95,
                 "rank": "common", "bonus": "-3 HP loss",
                 "base_buff": {"hp_reduc": 3},
                 },
    "ghast": {"name": "Ghast", "name_id": "Ghast", "icon": "👻", "cost": 150,
                 "rank": "common", "bonus": "+4% XP",
                 "base_buff": {"xp_pct": 4},
                 },
    "slime": {"name": "Slime", "name_id": "Slime", "icon": "🟢", "cost": 80,
                 "rank": "common", "bonus": "+3% Gold",
                 "base_buff": {"gold_pct": 3},
                 },
    "rabbit": {"name": "Rabbit", "name_id": "Kelinci", "icon": "🐇", "cost": 100,
                 "rank": "common", "bonus": "-4 HP loss",
                 "base_buff": {"hp_reduc": 4},
                 },
    "chick": {"name": "Chick", "name_id": "Anak Ayam", "icon": "🐤", "cost": 90,
                 "rank": "common", "bonus": "+3% XP",
                 "base_buff": {"xp_pct": 3},
                 },
    "snail": {"name": "Snail", "name_id": "Siput", "icon": "🐌", "cost": 85,
                 "rank": "common", "bonus": "+3% Gold",
                 "base_buff": {"gold_pct": 3},
                 },
    "bat": {"name": "Bat", "name_id": "Kelelawar", "icon": "🦇", "cost": 160,
                 "rank": "rare", "bonus": "-5 HP loss",
                 "base_buff": {"hp_reduc": 5},
                 },
    "capybara": {"name": "Capybara", "name_id": "Kapibara", "icon": "🦫", "cost": 180,
                 "rank": "rare", "bonus": "+4% XP",
                 "base_buff": {"xp_pct": 4},
                 },
    "fox": {"name": "Fox", "name_id": "Rubah", "icon": "🦊", "cost": 180,
                 "rank": "rare", "bonus": "+6% Gold",
                 "base_buff": {"gold_pct": 6},
                 },
    "axolotl": {"name": "Axolotl", "name_id": "Axolotl", "icon": "🦎", "cost": 200,
                 "rank": "rare", "bonus": "-5 HP loss",
                 "base_buff": {"hp_reduc": 5},
                 },
    "owl": {"name": "Owl", "name_id": "Burung Hantu", "icon": "🦉", "cost": 220,
                 "rank": "rare", "bonus": "+5% XP",
                 "base_buff": {"xp_pct": 5},
                 },
    "panda": {"name": "Panda", "name_id": "Panda", "icon": "🐼", "cost": 240,
                 "rank": "rare", "bonus": "+7% XP",
                 "base_buff": {"xp_pct": 7},
                 },
    "hedgehog": {"name": "Hedgehog", "name_id": "Landak", "icon": "🦔", "cost": 190,
                 "rank": "rare", "bonus": "-5 HP loss",
                 "base_buff": {"hp_reduc": 5},
                 },
    "raccoon": {"name": "Raccoon", "name_id": "Rakun", "icon": "🦝", "cost": 210,
                 "rank": "rare", "bonus": "+5% Gold",
                 "base_buff": {"gold_pct": 5},
                 },
    "dolphin": {"name": "Dolphin", "name_id": "Lumba-lumba", "icon": "🐬", "cost": 300,
                 "rank": "epic", "bonus": "+6% Gold, -3 HP loss",
                 "base_buff": {"gold_pct": 6, "hp_reduc": 3},
                 },
    "enderman": {"name": "Enderman", "name_id": "Enderman", "icon": "👾", "cost": 400,
                 "rank": "epic", "bonus": "+9% XP, +2 boss dmg",
                 "base_buff": {"xp_pct": 9, "boss_dmg": 2},
                 },
    "mermaid": {"name": "Mermaid", "name_id": "Putri Duyung", "icon": "🧜‍♀️", "cost": 500,
                 "rank": "epic", "bonus": "+5% Gold, -6 HP loss",
                 "base_buff": {"gold_pct": 5, "hp_reduc": 6},
                 },
    "lion": {"name": "Lion", "name_id": "Singa", "icon": "🦁", "cost": 550,
                 "rank": "epic", "bonus": "+7% XP, +3 boss dmg",
                 "base_buff": {"xp_pct": 7, "boss_dmg": 3},
                 },
    "peacock": {"name": "Peacock", "name_id": "Merak", "icon": "🦚", "cost": 420,
                 "rank": "epic", "bonus": "+7% Gold",
                 "base_buff": {"gold_pct": 7},
                 },
    "otter": {"name": "Otter", "name_id": "Berang-berang", "icon": "🦦", "cost": 380,
                 "rank": "epic", "bonus": "+5% XP, -4 HP loss",
                 "base_buff": {"xp_pct": 5, "hp_reduc": 4},
                 },
    "kangaroo": {"name": "Kangaroo", "name_id": "Kanguru", "icon": "🦘", "cost": 460,
                 "rank": "epic", "bonus": "-8 HP loss",
                 "base_buff": {"hp_reduc": 8},
                 },
    "dragon": {"name": "Dragon", "name_id": "Naga", "icon": "🐉", "cost": 600,
                 "rank": "legendary", "bonus": "+12% XP, +4 boss dmg",
                 "base_buff": {"xp_pct": 12, "boss_dmg": 4},
                 "skill": {"key": "dragon_breath", "name": "Dragon Breath", "name_id": "Napas Naga", "effect": "xp_boost", "base": 15, "per_level": 1.5}},
    "unicorn": {"name": "Unicorn", "name_id": "Unicorn", "icon": "🦄", "cost": 650,
                 "rank": "legendary", "bonus": "+8% XP, +8% Gold",
                 "base_buff": {"xp_pct": 8, "gold_pct": 8},
                 "skill": {"key": "rainbow_blessing", "name": "Rainbow Blessing", "name_id": "Berkat Pelangi", "effect": "gold_boost", "base": 15, "per_level": 1.5}},
    "griffin": {"name": "Griffin", "name_id": "Griffin", "icon": "🦅", "cost": 700,
                 "rank": "legendary", "bonus": "+10% XP, -5 HP loss",
                 "base_buff": {"xp_pct": 10, "hp_reduc": 5},
                 "skill": {"key": "storm_wing", "name": "Storm Wing", "name_id": "Sayap Badai", "effect": "xp_boost", "base": 12, "per_level": 1.2}},
    "tiger": {"name": "Tiger", "name_id": "Harimau", "icon": "🐅", "cost": 720,
                 "rank": "legendary", "bonus": "+8% XP, +5 boss dmg",
                 "base_buff": {"xp_pct": 8, "boss_dmg": 5},
                 "skill": {"key": "feral_roar", "name": "Feral Roar", "name_id": "Auman Liar", "effect": "xp_boost", "base": 14, "per_level": 1.4}},
    "orca": {"name": "Orca", "name_id": "Paus Orca", "icon": "🐋", "cost": 680,
                 "rank": "legendary", "bonus": "+9% Gold, -6 HP loss",
                 "base_buff": {"gold_pct": 9, "hp_reduc": 6},
                 "skill": {"key": "tidal_surge", "name": "Tidal Surge", "name_id": "Gelombang Pasang", "effect": "gold_boost", "base": 14, "per_level": 1.4}},
    "phoenix": {"name": "Phoenix", "name_id": "Phoenix", "icon": "🐦‍🔥", "cost": 800,
                 "rank": "mythic", "bonus": "+12% XP, +8% Gold, +3 boss dmg",
                 "base_buff": {"xp_pct": 12, "gold_pct": 8, "boss_dmg": 3},
                 "skill": {"key": "rebirth_flame", "name": "Rebirth Flame", "name_id": "Api Kelahiran Kembali", "effect": "xp_boost", "base": 18, "per_level": 1.8}},
    "basilisk": {"name": "Basilisk", "name_id": "Basilisk", "icon": "🐍", "cost": 850,
                 "rank": "mythic", "bonus": "+9% XP, +7 boss dmg",
                 "base_buff": {"xp_pct": 9, "boss_dmg": 7},
                 "skill": {"key": "petrifying_gaze", "name": "Petrifying Gaze", "name_id": "Tatapan Batu", "effect": "xp_boost", "base": 20, "per_level": 2.0}},
    "kirin": {"name": "Kirin", "name_id": "Kirin", "icon": "🦌", "cost": 900,
                 "rank": "mythic", "bonus": "+10% XP, +8% Gold, -5 HP loss",
                 "base_buff": {"xp_pct": 10, "gold_pct": 8, "hp_reduc": 5},
                 "skill": {"key": "celestial_step", "name": "Celestial Step", "name_id": "Langit Surgawi", "effect": "gold_boost", "base": 20, "per_level": 2.0}},
    "void_dragon": {"name": "Void Dragon", "name_id": "Naga Hampa", "icon": "🐲", "cost": 1500,
                 "rank": "secret", "bonus": "+15% XP, +8 boss dmg, +8% Gold",
                 "base_buff": {"xp_pct": 15, "boss_dmg": 8, "gold_pct": 8},
                 "skill": {"key": "void_devour", "name": "Void Devour", "name_id": "Santapan Hampa", "effect": "xp_boost", "base": 25, "per_level": 2.5}},
    "luminara": {"name": "Luminara", "name_id": "Luminara", "icon": "🦢", "cost": 1500,
                 "rank": "secret", "bonus": "+12% XP, +12% Gold, -8 HP loss",
                 "base_buff": {"xp_pct": 12, "gold_pct": 12, "hp_reduc": 8},
                 "skill": {"key": "radiant_halo", "name": "Radiant Halo", "name_id": "Halo Bercahaya", "effect": "gold_boost", "base": 25, "per_level": 2.5}},
}

# ══════════════════════════════════════════════════════════════════════
# L05 (v1.7.4) — PET GACHA: spin menggantikan pembelian shop (K2–K6).
# Semua formula gacha & training HANYA di sini (P3 single source of truth).
# ══════════════════════════════════════════════════════════════════════
PET_RANKS = ["common", "rare", "epic", "legendary", "mythic", "secret"]
# Peluang per rank (%, total 100) — ditampilkan apa adanya di UI spin (K4).
SPIN_ODDS = {"common": 34, "rare": 26, "epic": 18, "legendary": 12, "mythic": 8, "secret": 2}
SPIN_COST = 120            # gold per spin
PITY_EPIC = 10             # tanpa epic+ dalam 10 spin → spin ke-10 dijamin epic+
PITY_LEGENDARY = 30        # tanpa legendary+ dalam 30 spin → spin ke-30 dijamin legendary+
# (K2) Duplikat spin → dikonversi jadi EXP latihan senilai 50% biaya spin.
SPIN_DUPE_EXP_RATIO = 0.5
# (K6) Training per rank: (biaya dasar, tambahan biaya per level, EXP min, EXP max).
PET_TRAINING = {
    "common":    (20, 4, 20, 45),
    "rare":      (35, 6, 30, 65),
    "epic":      (55, 9, 45, 95),
    "legendary": (80, 12, 65, 135),
    "mythic":    (110, 16, 90, 185),
    "secret":    (150, 20, 120, 240),
}
# (K5) Skill aktif per rank: cooldown (detik), biaya MP user, level unlock,
# jumlah aksi buff bertahan. Efek memakai vocab buff yang SUDAH ada
# (xp/gold multiplier aksi-based di skill_buff_data + restore MP).
PET_SKILL_RANK = {
    "legendary": {"cooldown": 1800, "mp_cost": 10, "unlock_level": 5, "actions": 12},
    "mythic":    {"cooldown": 1200, "mp_cost": 14, "unlock_level": 5, "actions": 15},
    "secret":    {"cooldown": 900,  "mp_cost": 18, "unlock_level": 5, "actions": 18},
}

def pet_rank(pet_id: str) -> str:
    """Rank sebuah pet (fallback common untuk data lama tak ber-rank)."""
    return (PETS_DATA.get(pet_id) or {}).get("rank", "common")

def pet_training_cost(rank: str, level: int) -> int:
    """(K6) Harga latihan = dasar rank + (level-1) x step rank."""
    base, step, _, _ = PET_TRAINING.get(rank, PET_TRAINING["common"])
    return base + max(0, int(level) - 1) * step

def pet_training_exp(rank: str, level: int) -> int:
    """(K6) EXP latihan acak dalam rentang rank + bonus kecil per level."""
    import random as _rnd
    _, _, lo, hi = PET_TRAINING.get(rank, PET_TRAINING["common"])
    return _rnd.randint(lo, hi) + int(level) * 2


BOSSES = {
    # Beginner
    "zombie":         {"name": "Zombie",          "icon": "🧟",
                       "tier": "beginner", "hp": 200,  "atk": 5,
                       "xp": 80,   "gold": 20,  "min_level": 1},
    "skeleton":       {"name": "Skeleton Archer", "icon": "💀",
                       "tier": "beginner", "hp": 300,  "atk": 8,
                       "xp": 120,  "gold": 30,  "min_level": 1},
    "creeper":        {"name": "Creeper",         "icon": "💥",
                       "tier": "beginner", "hp": 250,  "atk": 12,
                       "xp": 100,  "gold": 25,  "min_level": 2},
    # Normal
    "zombie_king":    {"name": "Zombie King",     "icon": "👑",
                       "tier": "normal",   "hp": 600,  "atk": 15,
                       "xp": 250,  "gold": 60,  "min_level": 3},
    "skeleton_lord":  {"name": "Skeleton Lord",   "icon": "☠️",
                       "tier": "normal",   "hp": 800,  "atk": 20,
                       "xp": 350,  "gold": 80,  "min_level": 5},
    "blaze_lord":     {"name": "Blaze Lord",      "icon": "🔥",
                       "tier": "normal",   "hp": 700,  "atk": 18,
                       "xp": 300,  "gold": 70,  "min_level": 4},
    # Hard
    "iron_golem":     {"name": "Iron Golem Boss", "icon": "⚙️",
                       "tier": "hard",    "hp": 1500, "atk": 25,
                       "xp": 600,  "gold": 150, "min_level": 8},
    "creeper_god":    {"name": "Creeper God",     "icon": "💣",
                       "tier": "hard",    "hp": 1200, "atk": 30,
                       "xp": 700,  "gold": 180, "min_level": 10},
    "spider_queen":   {"name": "Spider Queen",    "icon": "🕷️",
                       "tier": "hard",    "hp": 1000, "atk": 22,
                       "xp": 500,  "gold": 120, "min_level": 7},
    # Elite
    "wither":         {"name": "The Wither",      "icon": "💀",
                       "tier": "elite",   "hp": 2500, "atk": 40,
                       "xp": 1200, "gold": 300, "min_level": 15},
    "ender_dragon":   {"name": "Ender Dragon",    "icon": "🐲",
                       "tier": "elite",   "hp": 3000, "atk": 50,
                       "xp": 1500, "gold": 400, "min_level": 20},
    # Legendary
    "elder_guardian": {"name": "Elder Guardian",  "icon": "👁️",
                       "tier": "legendary", "hp": 5000, "atk": 70,
                       "xp": 3000, "gold": 800, "min_level": 30},
    "herobrine":      {"name": "Herobrine",       "icon": "👻",
                       "tier": "legendary", "hp": 8000, "atk": 100,
                       "xp": 5000, "gold": 1500,"min_level": 50},
    # ── Seasonal bosses (hanya saat event aktif) ──
    "ketupat_golem":  {"name": "Ketupat Golem",   "icon": "🌙",
                       "tier": "seasonal", "hp": 900,  "atk": 16,
                       "xp": 400,  "gold": 120, "min_level": 3,
                       "seasonal_event": "ramadan"},
    "pumpkin_king":   {"name": "Pumpkin King",    "icon": "🎃",
                       "tier": "seasonal", "hp": 1100, "atk": 24,
                       "xp": 600,  "gold": 160, "min_level": 6,
                       "seasonal_event": "halloween"},
    "krampus":        {"name": "Krampus",          "icon": "🎄",
                       "tier": "seasonal", "hp": 1800, "atk": 32,
                       "xp": 900,  "gold": 250, "min_level": 10,
                       "seasonal_event": "christmas"},
}

BOSS_TIER_ORDER = ["beginner", "normal", "hard", "elite", "legendary", "seasonal"]
BOSS_TIER_COLOR = {
    "beginner":  "#7bbf3e",
    "normal":    "#f0a800",
    "hard":      "#e05050",
    "elite":     "#a97fff",
    "legendary": "#ff6b00",
    "seasonal":  "#2dd4bf",
}

SECURITY_QUESTIONS = [
    "Apa nama hewan peliharaan pertama Anda?",
    "Apa nama sekolah dasar Anda?",
    "Apa nama ibu kota tempat Anda lahir?",
    "Siapa tokoh idola Anda?",
    "Apa makanan favorit Anda?",
    "Apa merek handphone pertama Anda?",
    "Apa nama jalan tempat Anda tinggal saat kecil?",
]


def security_question_key(question):
    """Map historical numeric IDs and translated question text to a stable key."""
    from translations import get_text
    value = str(question or "").strip()
    if value.isdigit() and 1 <= int(value) <= len(SECURITY_QUESTIONS):
        return f"security_q{int(value)}"
    for i in range(1, len(SECURITY_QUESTIONS) + 1):
        key = f"security_q{i}"
        if value in (get_text(key, "id"), get_text(key, "en")):
            return key
    return None


def security_question_label(question, lang="id"):
    from translations import get_text
    key = security_question_key(question)
    return get_text(key, lang) if key else str(question or "")

# ── Inventory / Shop ──────────────────────────────────────────────────────────

def get_inventory(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM inventory WHERE user_id=?", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def buy_item(user_id, item_id):
    item = SHOP_ITEMS.get(item_id)
    if not item:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}
    u = get_user(user_id)
    if u["gold"] < item["cost"]:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_gold_insufficient", cost=item['cost'])}
    conn = get_conn()
    ex = conn.execute(
        "SELECT * FROM inventory WHERE user_id=? AND item_id=?",
        (user_id, item_id)).fetchone()
    if ex and item["type"] not in ("consumable",):
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_already_owned")}
    if ex:
        conn.execute("UPDATE inventory SET quantity=quantity+1 WHERE id=?",
                     (ex["id"],))
    else:
        conn.execute(
            "INSERT INTO inventory(user_id,item_id,item_type) VALUES(?,?,?)",
            (user_id, item_id, item["type"]))
    conn.execute("UPDATE users SET gold=gold-? WHERE id=?",
                 (item["cost"], user_id))
    conn.commit()
    conn.close()
    update_total_spent(user_id, item["cost"])
    recalculate_all_buffs(user_id)
    log_activity(user_id, "buy", tr_db(user_id=user_id, key="log_buy", item=item['name'], gold=item['cost']), 0, -item["cost"])
    _queue_cloud_econ(user_id, "shop_buy", "buy", {"item_key": item_id, "qty": 1})
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_item_bought", icon=item['icon'], name=item['name'], buff=item['buff_desc'])}


# ───────────────────────────────────────────────────────────────────────────────
# Sistem 10 SLOT EQUIPMENT (P26) — ala Minecraft hotbar.
# Item NON-consumable (equipment buff) boleh aktif lebih dari satu sekaligus,
# dibatasi 10 slot. Satu item boleh menempati 1 slot; dobel per tipe diizinkan
# (mis. 2 senjata sekaligus). Slot dianggap berisi bila equip_slot >= 1.
# Consumable TIDAK masuk slot (dipakai lewat use_item).
# ───────────────────────────────────────────────────────────────────────────────
MAX_EQUIP_SLOTS = 10

def _is_equippable_item(item_meta) -> bool:
    """Equipment slot hanya untuk item dengan buff permanen (bukan consumable)."""
    if not item_meta:
        return False
    return item_meta.get("type") not in ("consumable",)

def equip_item_slot(user_id, item_id):
    """Aktifkan item ke slot terendah yang kosong (1..MAX_EQUIP_SLOTS).
    Mengembalikan slot yang dipakai; error bila penuh / bukan equipment."""
    item = SHOP_ITEMS.get(item_id)
    if not _is_equippable_item(item):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_equip_not_equippable")}
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM inventory WHERE user_id=? AND item_id=?", (user_id, item_id)
    ).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_equip_not_owned")}
    if int(row["equip_slot"] or 0) >= 1:
        conn.close()
        # Sudah aktif — idempoten, return slot yang sudah dipakai.
        return {"ok": True, "slot": int(row["equip_slot"])}
    # Cari slot kosong terendah.
    used = {r[0] for r in conn.execute(
        "SELECT equip_slot FROM inventory WHERE user_id=? AND equip_slot>=1", (user_id,)
    ).fetchall()}
    slot = next((s for s in range(1, MAX_EQUIP_SLOTS + 1) if s not in used), None)
    if slot is None:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_equip_slots_full")}
    conn.execute(
        "UPDATE inventory SET equip_slot=?, equipped=1 WHERE user_id=? AND item_id=?",
        (slot, user_id, item_id))
    conn.commit()
    conn.close()
    recalculate_all_buffs(user_id)
    return {"ok": True, "slot": slot}

def unequip_item_slot(user_id, item_id):
    """Nonaktifkan item (hapus dari slot mana pun)."""
    conn = get_conn()
    conn.execute(
        "UPDATE inventory SET equip_slot=0, equipped=0 WHERE user_id=? AND item_id=?",
        (user_id, item_id))
    conn.commit()
    conn.close()
    recalculate_all_buffs(user_id)
    return {"ok": True}

def use_item(user_id, item_id):
    item = SHOP_ITEMS.get(item_id)
    if not item or item["type"] != "consumable":
        return {"ok": False}
    conn = get_conn()
    inv = conn.execute(
        "SELECT * FROM inventory WHERE user_id=? AND item_id=? AND quantity>0",
        (user_id, item_id)
    ).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}
    
    hp_map = {
        "golden_apple": 25,
        "enchanted_apple": 100,
        "health_potion": 50,
        "greater_health_potion": 75,
        "honey_bottle": 35,
        "sturdy_stew": 20,
        "berry_pie": 30,
        # Seasonal consumables
        "ketupat_feast": 75,
        "candy_bag": 30,
        "snowball_fight": 50
    }
    mp_map = {
        "mana_potion": 15,
        "greater_mana_potion": 35,
        "super_mana_potion": 80,
        "elixir": 40,
        "sturdy_stew": 10,
        "dragon_breath": 60,
        "mana_cookie": 20
    }
    max_mp_map = {
        "ender_pearl": 30
    }
    
    restore_hp = hp_map.get(item_id, 0)
    restore_mp = mp_map.get(item_id, 0)
    restore_max_mp = max_mp_map.get(item_id, 0)
    
    if restore_hp == 0 and restore_mp == 0 and restore_max_mp == 0:
        conn.close()
        return {"ok": False, "msg": "Item tidak bisa digunakan."}
    
    msg_parts = []
    
    if restore_hp > 0:
        conn.execute("UPDATE users SET hp = MIN(max_hp, hp + ?) WHERE id=?", (restore_hp, user_id))
        msg_parts.append(f"+{restore_hp} HP")
    
    if restore_mp > 0:
        conn.execute("UPDATE users SET mp = MIN(max_mp, mp + ?) WHERE id=?", (restore_mp, user_id))
        msg_parts.append(f"+{restore_mp} MP")
    
    if restore_max_mp > 0:
        # Tambah Max MP permanen + isi MP sebesar jumlah yang sama agar langsung terasa
        conn.execute(
            "UPDATE users SET max_mp = max_mp + ?, mp = mp + ? WHERE id=?",
            (restore_max_mp, restore_max_mp, user_id)
        )
        msg_parts.append(f"+{restore_max_mp} Max MP (permanen)")
    
    conn.execute("UPDATE inventory SET quantity = quantity - 1 WHERE id=?", (inv["id"],))
    conn.commit()
    conn.close()
    
    msg = " & ".join(msg_parts)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_item_used", icon=item['icon'], restore=msg)}

@retry_on_lock
def sell_item(user_id, item_id, quantity=1):
    """
    Menjual item kembali ke shop dengan harga 10% dari harga asli.
    - item_id: ID item di inventory (bukan shop item_id)
    - quantity: jumlah yang dijual (default 1)
    """
    conn = get_conn()
    try:
        # Ambil data item dari inventory
        inv = conn.execute(
            "SELECT * FROM inventory WHERE id = ? AND user_id = ?",
            (item_id, user_id)
        ).fetchone()
        if not inv:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}
        
        # Ambil data shop item
        shop_item = SHOP_ITEMS.get(inv["item_id"])
        if not shop_item:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}
        
        # Hitung harga jual (10% dari harga beli)
        sell_price = shop_item["cost"] * 0.1
        sell_price = max(1, int(sell_price))  # minimal 1 Gold
        
        # Cek quantity
        if inv["quantity"] < quantity:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_insufficient_quantity")}
        
        # Kurangi quantity atau hapus item
        new_quantity = inv["quantity"] - quantity
        if new_quantity <= 0:
            conn.execute("DELETE FROM inventory WHERE id = ?", (item_id,))
        else:
            conn.execute("UPDATE inventory SET quantity = quantity - ? WHERE id = ?", (quantity, item_id))
        
        # Tambahkan gold ke user
        total_gold = sell_price * quantity
        conn.execute("UPDATE users SET gold = gold + ? WHERE id = ?", (total_gold, user_id))
        conn.commit()
    
        try:
            recalculate_all_buffs(user_id)
        except Exception as e:
            log_crash(f"recalculate_all_buffs failed after selling item: {e}")

        # Catat aktivitas
        log_activity(
            user_id,
            "sell_item",
            tr_db(user_id=user_id, key="log_sell_item", name=shop_item['name'], qty=quantity, gold=total_gold),
            0,
            total_gold
        )
        
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_item_sold", name=shop_item['name'], qty=quantity, gold=total_gold)}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "msg": str(e)}
    finally:
        conn.close()

# ── Pets ──────────────────────────────────────────────────────────────────────
def get_user_pets(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM user_pets WHERE user_id=?", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def adopt_pet(user_id, pet_id):
    pet = PETS_DATA.get(pet_id)
    if not pet:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
    u = get_user(user_id)
    if u["gold"] < pet["cost"]:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_gold_insufficient", cost=pet['cost'])}
    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM user_pets WHERE user_id=? AND pet_id=?", (user_id, pet_id)).fetchone():
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_already_owned")}
        conn.execute("UPDATE users SET gold=gold-? WHERE id=?", (pet["cost"], user_id))
        conn.execute("INSERT INTO user_pets(user_id, pet_id, hunger, happiness) VALUES(?,?,100,50)", (user_id, pet_id))
        conn.commit()
    finally:
        conn.close()
    check_achievements(user_id, "pet_adopt", 1)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_pet_adopted", icon=pet['icon'], name=pet['name'])}

def get_spin_state(user_id):
    """State spin + pity user (untuk UI: counter pity & total spin)."""
    conn = get_conn()
    row = conn.execute("SELECT * FROM pet_spin_state WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return {"spins_total": 0, "since_epic": 0, "since_legendary": 0}
    return {"spins_total": int(row["spins_total"] or 0),
            "since_epic": int(row["since_epic"] or 0),
            "since_legendary": int(row["since_legendary"] or 0)}

def _spin_pick_rank(since_epic: int, since_legendary: int) -> str:
    """(K4) Pilih rank: peluang normal, dengan pity epic+ / legendary+.
    Pity hanya MENAIKKAN lantai rank — hasil tetap acak di antara rank >= lantai."""
    import random as _rnd
    floor = None
    # since_x = jumlah spin sejak terakhir dapat rank tsb; spin BERIKUTNYA
    # adalah spin ke (since_x + 1).
    if since_legendary + 1 >= PITY_LEGENDARY:
        floor = "legendary"
    elif since_epic + 1 >= PITY_EPIC:
        floor = "epic"
    order = PET_RANKS
    roll = _rnd.uniform(0, 100)
    acc = 0.0
    picked = order[0]
    for r in order:
        acc += SPIN_ODDS[r]
        if roll <= acc:
            picked = r
            break
    if floor:
        if order.index(picked) < order.index(floor):
            # paksa acak di antara rank >= lantai dengan bobot relatifnya
            candidates = order[order.index(floor):]
            weights = [SPIN_ODDS[r] for r in candidates]
            picked = _rnd.choices(candidates, weights=weights, k=1)[0]
    return picked

def spin_pet(user_id):
    """(K2/K4) Spin gacha pet — biaya gold, hasil per rank + pity.
    Duplikat (sudah dimiliki) dikonversi menjadi EXP latihan (K2)."""
    import random as _rnd
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn = get_conn()
    try:
        # Serialize the balance check, roll, pet award and pity update. Two
        # simultaneous spins cannot both spend the same last 120 gold.
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT gold FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}
        if float(user["gold"] or 0) < SPIN_COST:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_gold_insufficient", cost=SPIN_COST)}
        row = conn.execute("SELECT * FROM pet_spin_state WHERE user_id=?", (user_id,)).fetchone()
        state = {"since_epic": int(row["since_epic"] or 0) if row else 0,
                 "since_legendary": int(row["since_legendary"] or 0) if row else 0}
        rank = _spin_pick_rank(state["since_epic"], state["since_legendary"])
        pool = [pid for pid, p in PETS_DATA.items() if p.get("rank") == rank]
        if not pool:
            rank = "common"
            pool = [pid for pid, p in PETS_DATA.items() if p.get("rank") == rank]
        pet_id = _rnd.choice(pool)
        pet = PETS_DATA[pet_id]
        owned = conn.execute("SELECT id, level FROM user_pets WHERE user_id=? AND pet_id=?", (user_id, pet_id)).fetchone()
        conn.execute("UPDATE users SET gold=gold-? WHERE id=?", (SPIN_COST, user_id))
        is_new = not owned
        dupe_exp = 0
        if owned:
            dupe_exp = int(SPIN_COST * SPIN_DUPE_EXP_RATIO)
            add_pet_exp(conn, owned["id"], dupe_exp)
        else:
            conn.execute("INSERT INTO user_pets(user_id, pet_id, hunger, happiness) VALUES(?,?,100,50)",
                         (user_id, pet_id))
        hi = PET_RANKS.index(rank)
        conn.execute("""
            INSERT INTO pet_spin_state(user_id, spins_total, since_epic, since_legendary)
            VALUES(?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                spins_total=spins_total+1,
                since_epic=CASE WHEN ? THEN 0 ELSE since_epic+1 END,
                since_legendary=CASE WHEN ? THEN 0 ELSE since_legendary+1 END
        """, (user_id, 1,
              1 if hi >= PET_RANKS.index("epic") else state["since_epic"] + 1,
              1 if hi >= PET_RANKS.index("legendary") else state["since_legendary"] + 1,
              hi >= PET_RANKS.index("epic"), hi >= PET_RANKS.index("legendary")))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if is_new:
        check_achievements(user_id, "pet_adopt", 1)
        recalculate_all_buffs(user_id)
        msg_key = "db_spin_new"
    else:
        msg_key = "db_spin_dupe"
    return {
        "ok": True,
        "msg": tr_db(user_id=user_id, key=msg_key, icon=pet["icon"], name=pet["name"]),
        "pet_id": pet_id, "icon": pet["icon"], "name": pet["name"],
        "name_id": pet.get("name_id") or pet["name"],
        "rank": rank, "is_new": is_new, "dupe_exp": dupe_exp,
        "cost": SPIN_COST, "odds": SPIN_ODDS,
    }

def activate_pet_skill(user_id, pet_id):
    """(K5) Skill aktif pet Legendary/Mythic/Secret: biaya MP user, cooldown
    per rank, kekuatan skala level pet, efek via vocab buff yang sudah ada."""
    import time as _time
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    pet_data = PETS_DATA.get(pet_id)
    if not pet_data:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
    rank = pet_data.get("rank", "common")
    skill = pet_data.get("skill")
    rank_cfg = PET_SKILL_RANK.get(rank)
    if not skill or not rank_cfg:
        return {"ok": False, "code": "no_skill", "msg": tr_db(user_id=user_id, key="db_pet_skill_none")}
    now = int(_time.time())
    mp_cost = rank_cfg["mp_cost"]
    conn = sqlite3.connect(DB_PATH, timeout=60.0); conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN IMMEDIATE')
        user = conn.execute('SELECT mp,max_mp,is_locked,skill_buff_data FROM users WHERE id=?',(user_id,)).fetchone()
        upet = conn.execute('SELECT * FROM user_pets WHERE user_id=? AND pet_id=?',(user_id,pet_id)).fetchone()
        if not user or user['is_locked']:
            conn.rollback(); return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
        if not upet:
            conn.rollback(); return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
        if not upet['is_active']:
            conn.rollback(); return {"ok": False, "code": "not_equipped", "msg": tr_db(user_id=user_id, key="db_pet_skill_not_equipped")}
        level = int(upet['level'] or 1)
        if level < rank_cfg['unlock_level']:
            conn.rollback(); return {"ok": False, "code": "locked", "msg": tr_db(user_id=user_id, key="db_pet_skill_locked", level=rank_cfg['unlock_level'])}
        wait = rank_cfg['cooldown'] - (now - int(upet['skill_used_at'] or 0))
        if wait > 0:
            conn.rollback(); return {"ok": False, "code": "cooldown", "msg": tr_db(user_id=user_id, key="db_pet_skill_cooldown", mins=(wait+59)//60), "cooldown_left": wait}
        if (user['mp'] or 0) < mp_cost:
            conn.rollback(); return {"ok": False, "code": "no_mp", "msg": tr_db(user_id=user_id, key="db_pet_skill_no_mp", cost=mp_cost)}
        power = round(skill['base'] + skill['per_level'] * level, 1)
        effect = skill['effect']
        buffs = json.loads(user['skill_buff_data'] or '{}')
        if not isinstance(buffs, dict): raise ValueError('invalid skill buff state')
        mp = user['mp'] - mp_cost
        if effect == 'mp_restore':
            mp = min(user['max_mp'], mp + int(power))
        elif effect in ('xp_boost', 'gold_boost'):
            kind = 'xp' if effect == 'xp_boost' else 'gold'
            if buffs.get('d09_nonboss_origin') == ('mage' if kind == 'xp' else 'archer'):
                buffs.pop('d09_nonboss_origin', None)
            buffs[kind + '_multiplier'] = 1 + power / 100.0
            buffs[kind + '_remaining'] = rank_cfg['actions']
        conn.execute('UPDATE users SET mp=?,skill_buff_data=? WHERE id=?',(mp,json.dumps(buffs),user_id))
        conn.execute('UPDATE user_pets SET skill_used_at=? WHERE id=?',(now,upet['id']))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()

    return {
        "ok": True, "code": "cast",
        "msg": tr_db(user_id=user_id, key="db_pet_skill_cast", icon=pet_data["icon"], name=skill.get("name"), power=power),
        "effect": effect, "power": power, "mp_cost": mp_cost,
        "cooldown": rank_cfg["cooldown"], "actions": rank_cfg["actions"],
    }

def get_pet_pokedex(user_id):
    """(K-L06) Ensiklopedia pet: semua pet + status kepemilikan user."""
    conn = get_conn()
    owned_rows = conn.execute(
        "SELECT pet_id, level FROM user_pets WHERE user_id=?", (user_id,)
    ).fetchall()
    conn.close()
    owned = {r["pet_id"]: int(r["level"] or 1) for r in owned_rows}
    out = []
    for pid, p in PETS_DATA.items():
        out.append({
            "id": pid, "name": p["name"], "name_id": p.get("name_id") or p["name"],
            "icon": p["icon"], "rank": p.get("rank", "common"),
            "bonus": p.get("bonus", ""), "baseBuff": p.get("base_buff", {}),
            "owned": pid in owned, "level": owned.get(pid),
            "hasSkill": bool(p.get("skill")),
        })
    return out

def max_active_pets(user_level: int) -> int:
    """Slot pet aktif bertingkat (P43): 1 pet di bawah level 25; di level 25
    naik ke 2, lalu +1 tiap kelipatan 5 level di atasnya (25→2, 30→3, 35→4, ...)."""
    level = int(user_level or 1)
    if level < 25:
        return 1
    return 2 + (level - 25) // 5


def equip_pet(user_id, pet_id):
    """Equip pet (aktifkan). Maksimal slot pet aktif mengikuti level user
       (db.max_active_pets). Jika sudah mencapai batas, pet aktif paling lama
       (ID terkecil) diganti."""
    conn = get_conn()
    try:
        # Ambil level user
        user = conn.execute("SELECT level FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}
        max_pets = max_active_pets(user["level"])
        
        # Cek apakah pet yang akan di-equip sudah aktif?
        pet = conn.execute(
            "SELECT is_active FROM user_pets WHERE user_id=? AND pet_id=?",
            (user_id, pet_id)
        ).fetchone()
        if not pet:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
        if pet["is_active"]:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_already_active")}
        
        # Hitung jumlah pet yang sudah aktif
        active_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM user_pets WHERE user_id=? AND is_active=1",
            (user_id,)
        ).fetchone()["cnt"]
        
        if active_count >= max_pets:
            # Cari pet aktif yang paling lama (ID terkecil) untuk diganti
            oldest_active = conn.execute(
                "SELECT id FROM user_pets WHERE user_id=? AND is_active=1 ORDER BY id LIMIT 1",
                (user_id,)
            ).fetchone()
            if oldest_active:
                # Nonaktifkan pet lama
                conn.execute("UPDATE user_pets SET is_active=0 WHERE id=?", (oldest_active["id"],))
            else:
                # Seharusnya tidak terjadi
                return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_equip_fail")}
        
        # Aktifkan pet baru
        conn.execute("UPDATE user_pets SET is_active=1 WHERE user_id=? AND pet_id=?", (user_id, pet_id))
        conn.commit()
    finally:
        conn.close()
    
    recalculate_all_buffs(user_id)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_pet_equipped", name=pet_id)}

def unequip_pet(user_id, pet_id):
    """Nonaktifkan pet (unequip). Hanya bisa dilakukan jika pet sedang aktif."""
    conn = get_conn()
    try:
        # Cek apakah pet ada dan aktif
        pet = conn.execute(
            "SELECT is_active FROM user_pets WHERE user_id=? AND pet_id=?",
            (user_id, pet_id)
        ).fetchone()
        if not pet:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
        if not pet["is_active"]:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_active")}
        
        # Nonaktifkan pet
        conn.execute(
            "UPDATE user_pets SET is_active=0 WHERE user_id=? AND pet_id=?",
            (user_id, pet_id)
        )
        conn.commit()
    finally:
        conn.close()
    
    recalculate_all_buffs(user_id)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_pet_unequipped", name=pet_id)}

@retry_on_lock
def feed_pet(user_id, pet_id):
    pet = get_user_pet_by_id(user_id, pet_id)
    if not pet:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
    
    u = get_user(user_id)
    cost = 30
    if u["gold"] < cost:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_gold_insufficient", cost=cost)}
    
    # Ambil nama pet dengan aman
    pet_data = PETS_DATA.get(pet_id, {})
    pet_name = pet_data.get('name', f"Pet-{pet_id}")
    
    conn = get_conn()
    try:
        conn.execute("UPDATE user_pets SET hunger=100, last_fed=? WHERE id=?", (local_now().isoformat(), pet["id"]))
        conn.execute("UPDATE users SET gold=gold-? WHERE id=?", (cost, user_id))
        conn.commit()
    finally:
        conn.close()
    
    # Kembalikan data mentah, BUKAN string terjemahan
    return {
        "ok": True,
        "name": pet_name,
        "cost": cost
    }

@retry_on_lock
def train_pet(user_id, pet_id):
    MAX_PET_LEVEL = 20
    pet = get_user_pet_by_id(user_id, pet_id)
    if not pet:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_not_found")}
    
    level = pet["level"]  # ← WAJIB, ambil level dari pet
    
    if level >= MAX_PET_LEVEL:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_max_level", max=MAX_PET_LEVEL)}
    
    if pet["hunger"] < 20:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pet_hungry")}
    
    u = get_user(user_id)
    pet_data = PETS_DATA.get(pet_id, {})
    pet_name = pet_data.get('name', f"Pet-{pet_id}")
    
    # L05 (v1.7.4, K6): harga & EXP latihan berbasis rank (formula di
    # pet_training_cost/pet_training_exp — single source of truth).
    rank = pet_rank(pet_id)
    cost = pet_training_cost(rank, level)
    if u["gold"] < cost:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_gold_insufficient", cost=cost)}
    
    needed = level * 100
    current_exp = pet["exp"] or 0
    missing = max(1, needed - current_exp)
    exp_gain = pet_training_exp(rank, level)
    exp_gain = max(5, exp_gain)
    exp_gain = min(exp_gain, missing)
    
    conn = get_conn()
    leveled = False
    try:
        new_hunger = max(0, pet["hunger"] - 20)
        conn.execute("UPDATE user_pets SET hunger=? WHERE id=?", (new_hunger, pet["id"]))
        leveled = add_pet_exp(conn, pet["id"], exp_gain)
        conn.execute("UPDATE users SET gold=gold-? WHERE id=?", (cost, user_id))
        conn.commit()
    finally:
        conn.close()
    
    new_level = level
    if leveled:
        updated_pet = get_user_pet_by_id(user_id, pet_id)
        new_level = updated_pet["level"] if updated_pet else level + 1
        add_notification(user_id, tr_db(user_id=user_id, key="db_pet_level_up", name=pet_name, level=new_level), "levelup")
        recalculate_all_buffs(user_id)
    
    return {
        "ok": True,
        "name": pet_name,
        "exp_gained": exp_gain,
        "cost": cost,
        "leveled_up": leveled,
        "new_level": new_level
    }

def add_pet_exp(conn, pet_row_id, amount):
    """Return True jika level naik, False jika tidak"""
    pet = conn.execute("SELECT user_id, exp, level FROM user_pets WHERE id=?", (pet_row_id,)).fetchone()
    if not pet:
        return False
    new_exp = pet["exp"] + amount
    new_level = pet["level"]
    needed = pet["level"] * 100
    leveled = False
    while new_exp >= needed:
        new_exp -= needed
        new_level += 1
        needed = new_level * 100
        leveled = True
    conn.execute("UPDATE user_pets SET exp=?, level=? WHERE id=?", (new_exp, new_level, pet_row_id))
    return leveled

def get_user_pet_by_id(user_id, pet_id):
    conn = get_conn()
    pet = conn.execute("SELECT * FROM user_pets WHERE user_id=? AND pet_id=?", (user_id, pet_id)).fetchone()
    conn.close()
    return pet

# ── Party / Boss ──────────────────────────────────────────────────────────────

def create_guild(leader_id, name, description=""):
    u = get_user(leader_id)
    if u.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_admin_cannot_guild")}
    conn = get_conn()
    gid = get_next_guild_id()
    conn.execute("INSERT INTO guilds(id, name, description, leader_id) VALUES(?,?,?,?)",
                 (gid, name, description, leader_id))
    conn.execute("INSERT INTO guild_members(guild_id, user_id) VALUES(?,?)", (gid, leader_id))
    conn.execute("UPDATE users SET guild_id=? WHERE id=?", (gid, leader_id))
    conn.commit()
    conn.close()
    check_achievements(leader_id, "join_guild", 1)
    return {"ok": True, "guild_id": gid, "msg": tr_db(user_id=leader_id, key="db_guild_created", name=name, id=gid)}


# ── Guild Request Join ───────────────────────────────────
def send_guild_request(user_id, guild_id):
    u = get_user(user_id)
    if u.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_admin_cannot_guild")}
    conn = get_conn()
    guild = conn.execute("SELECT id, name FROM guilds WHERE id=?", (guild_id,)).fetchone()
    if not guild:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_not_found")}
    # Cek apakah sudah member
    existing = conn.execute("SELECT 1 FROM guild_members WHERE guild_id=? AND user_id=?", (guild_id, user_id)).fetchone()
    if existing:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_already_in_guild")}
    # Cek apakah sudah ada request pending
    pending = conn.execute("SELECT 1 FROM guild_requests WHERE guild_id=? AND user_id=? AND status='pending'", (guild_id, user_id)).fetchone()
    if pending:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_request_pending")}
    conn.execute("INSERT INTO guild_requests(guild_id, user_id) VALUES(?,?)", (guild_id, user_id))
    conn.commit()
    # Ambil leader_id sebelum conn ditutup
    leader = conn.execute("SELECT leader_id FROM guilds WHERE id=?", (guild_id,)).fetchone()
    leader_id = leader["leader_id"] if leader else None
    conn.close()
    # Notifikasi ke leader (setelah conn ditutup agar tidak nested)
    if leader_id:
        add_notification(leader_id, tr_db(user_id=leader_id, key="db_guild_request_notif", name=get_user(user_id)['display_name'], guild=guild['name']), "info")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_guild_request_sent")}

def get_guild_requests(guild_id):
    conn = get_conn()
    rows = conn.execute("""
        SELECT gr.*, u.display_name, u.username
        FROM guild_requests gr
        JOIN users u ON gr.user_id = u.id
        WHERE gr.guild_id=? AND gr.status='pending'
    """, (guild_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def accept_guild_request(guild_id, leader_id, request_id):
    conn = get_conn()
    guild = conn.execute("SELECT leader_id, name FROM guilds WHERE id=?", (guild_id,)).fetchone()
    if not guild or guild["leader_id"] != leader_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_request_accept_only_leader")}
    
    # Cek jumlah member
    count = conn.execute("SELECT COUNT(*) FROM guild_members WHERE guild_id=?", (guild_id,)).fetchone()[0]
    if count >= 20:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_full")}
    
    req = conn.execute("SELECT * FROM guild_requests WHERE id=? AND guild_id=? AND status='pending'", (request_id, guild_id)).fetchone()
    if not req:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_request_not_found")}
    conn.execute("UPDATE guild_requests SET status='accepted' WHERE id=?", (request_id,))
    conn.execute("INSERT INTO guild_members(guild_id, user_id) VALUES(?,?)", (guild_id, req["user_id"]))
    conn.execute("UPDATE users SET guild_id=? WHERE id=?", (guild_id, req["user_id"]))
    conn.commit()
    conn.close()
    check_achievements(req["user_id"], "join_guild", 1)
    add_notification(req["user_id"], tr_db(user_id=req["user_id"], key="db_guild_request_accepted_notif", name=guild['name']), "success")
    return {"ok": True, "msg": tr_db(user_id=leader_id, key="db_guild_member_accepted")}

def reject_guild_request(guild_id, leader_id, request_id):
    conn = get_conn()
    guild = conn.execute("SELECT leader_id FROM guilds WHERE id=?", (guild_id,)).fetchone()
    if not guild or guild["leader_id"] != leader_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_request_reject_only_leader")}
    conn.execute("UPDATE guild_requests SET status='rejected' WHERE id=? AND guild_id=?", (request_id, guild_id))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=leader_id, key="db_guild_request_rejected")}

def get_guild(guild_id):
    conn = get_conn()
    g = conn.execute("SELECT * FROM guilds WHERE id=?",
                     (guild_id,)).fetchone()
    if not g:
        conn.close()
        return {}
    members = conn.execute(
        "SELECT u.id,u.display_name,u.level,u.avatar_class,"
        "u.avatar_emoji,u.hp,u.max_hp"
        " FROM users u JOIN guild_members gm ON u.id=gm.user_id"
        " WHERE gm.guild_id=?",
        (guild_id,)).fetchall()
    boss = conn.execute("SELECT * FROM boss_battles WHERE guild_id=? AND status='active'", (guild_id,)).fetchone()
    conn.close()
    return {
        "guild":   dict(g),
        "members": [dict(m) for m in members],
        "boss":    dict(boss) if boss else None,
    }

def get_next_guild_id():
    conn = get_conn()
    # Cari ID terkecil yang tidak terpakai
    used = conn.execute("SELECT id FROM guilds ORDER BY id").fetchall()
    used_ids = {row[0] for row in used}
    next_id = 1
    while next_id in used_ids:
        next_id += 1
    conn.close()
    return next_id

def get_active_boss_for_user(user_id):
    """Active guild boss battle for this user, or None. No combat math."""
    u = get_user(user_id) or {}
    gid = u.get("guild_id")
    if not gid:
        return None
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM boss_battles WHERE guild_id=? AND status='active' ORDER BY id DESC LIMIT 1",
        (gid,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def start_boss(guild_id, boss_id, user_data, participant_ids=None):
    """
    Memulai boss battle dengan peserta tertentu.
    user_data: dict user leader (harus berisi id, level, guild_id)
    participant_ids: list of user_id (termasuk leader). Jika None, hanya leader.
    """
    import json

    # ── FALLBACK: Jika user_data bukan dict, coba ambil dari database ──
    if not isinstance(user_data, dict):
        try:
            uid = int(user_data)
            conn = get_conn()
            row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            conn.close()
            if row:
                user_data = dict(row)
            else:
                return {"ok": False, "msg": "User tidak ditemukan."}
        except:
            return {"ok": False, "msg": "Data user tidak valid."}
    
    # ── Validasi user_data ──
    if not user_data:
        return {"ok": False, "msg": "Data user kosong."}
    if not isinstance(user_data, dict):
        return {"ok": False, "msg": f"Data user bukan dict: {type(user_data)}"}
    
    user_id = user_data.get("id")
    if not user_id:
        return {"ok": False, "msg": "ID user tidak ditemukan dalam data."}
    try:
        user_id = int(user_id)
    except:
        return {"ok": False, "msg": "ID user tidak valid."}
    if user_id <= 0:
        return {"ok": False, "msg": "ID user harus positif."}
    
    # ── Ambil data boss (bawaan atau custom buatan user/guild) ──
    boss = get_effective_boss(boss_id)
    if not boss:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_not_found")}
    # ── Boss seasonal hanya saat event aktif (custom boss tidak dibatasi) ──
    if not is_boss_available(boss_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_seasonal_inactive")}
    
    conn = get_conn()
    try:
        # ── CEK LIMIT BOSS PER HARI (GUILD) ──
        from datetime import date
        today = date.today().isoformat()
        guild = conn.execute(
            "SELECT boss_defeated_today, boss_defeated_date FROM guilds WHERE id=?",
            (guild_id,)
        ).fetchone()
        if guild:
            if guild["boss_defeated_date"] == today:
                if guild["boss_defeated_today"] >= 3:
                    conn.close()
                    return {"ok": False, "msg": "Guild sudah mengalahkan 3 boss hari ini. Tunggu besok!"}
            else:
                # Reset counter jika hari berbeda
                conn.execute(
                    "UPDATE guilds SET boss_defeated_today=0, boss_defeated_date=? WHERE id=?",
                    (today, guild_id)
                )
                conn.commit()
        else:
            # Guild tidak ditemukan (seharusnya tidak terjadi)
            conn.close()
            return {"ok": False, "msg": "Guild tidak ditemukan."}

        # ── Cek apakah leader berada di guild yang benar ──
        if user_data.get("guild_id") != guild_id:
            conn.close()
            return {"ok": False, "msg": "Kamu tidak berada di guild ini."}
        
        # ── Cek level leader ──
        if user_data["level"] < boss.get("min_level", 1):
            conn.close()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_level_too_low", min_lvl=boss['min_level'])}
        
        # ── Cek boss aktif ──
        if conn.execute("SELECT 1 FROM boss_battles WHERE guild_id=? AND status='active'", (guild_id,)).fetchone():
            conn.close()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_already_active")}
        
        # ── Proses peserta ──
        if participant_ids is None:
            participant_ids = [user_id]
        
        valid_participants = []
        for pid in participant_ids:
            try:
                pid = int(pid)
            except:
                continue
            if pid <= 0:
                continue
            p_row = conn.execute("SELECT id, level, guild_id FROM users WHERE id=?", (pid,)).fetchone()
            if p_row and p_row["guild_id"] == guild_id:
                p_level = p_row["level"]
                if p_level >= boss.get("min_level", 1) and p_level <= boss.get("max_level", 999):
                    valid_participants.append(pid)
        
        # Leader wajib ada
        if user_id not in valid_participants:
            valid_participants.insert(0, user_id)
        
        # Maksimal 5
        valid_participants = valid_participants[:5]
        
        # ── Insert boss battle ──
        tier_crit = {"beginner": 10, "normal": 15, "hard": 25, "elite": 35, "legendary": 50}
        crit_chance = tier_crit.get(boss["tier"], 15)
        
        participants_str = [str(uid) for uid in valid_participants]
        participants_json = json.dumps(participants_str)
        attack_counts_json = json.dumps({str(uid): 0 for uid in valid_participants})
        
        conn.execute(
            "INSERT INTO boss_battles(guild_id,boss_id,boss_name,boss_icon,boss_tier,"
            "boss_hp,boss_max_hp,boss_attack,boss_crit_chance,participants,attack_counts,raid_leader_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (guild_id, boss_id, boss["name"], boss["icon"], boss["tier"],
             boss["hp"], boss["hp"], boss["atk"], crit_chance,
             participants_json, attack_counts_json, user_id)
        )
        conn.execute("UPDATE guilds SET quest_id=? WHERE id=?", (boss_id, guild_id))
        conn.commit()
        conn.close()
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_boss_started", icon=boss['icon'], name=boss['name'], tier=boss['tier'].upper())}
    
    except Exception as e:
        conn.rollback()
        conn.close()
        return {"ok": False, "msg": f"Error: {str(e)}"}

@retry_on_lock
def attack_boss(user_id, guild_id, action="light"):
    import random
    import json
    from datetime import datetime, timedelta, date

    conn = None
    try:
        conn = sqlite3.connect(DB_PATH, timeout=60.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        # Ambil data user
        u = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not u:
            return {"ok": False, "msg": "User not found"}
        u = dict(u)
        if u["hp"] <= 0:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_hp_zero")}
        if u["mp"] < 0:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_mp_invalid")}

        # Ambil data boss
        boss_row = conn.execute(
            "SELECT * FROM boss_battles WHERE guild_id=? AND status='active'", (guild_id,)
        ).fetchone()
        if not boss_row:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_no_active")}
        boss = dict(boss_row)

        # Cek peserta
        participants_data = boss.get("participants")
        participants = json.loads(participants_data) if participants_data else []
        participants = [str(p) for p in participants]
        if str(user_id) not in participants:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_raid_not_participant")}

        # Ambil buff skill
        buff_row = conn.execute(
            "SELECT skill_buff_data FROM users WHERE id=?", (user_id,)
        ).fetchone()
        buffs = json.loads(buff_row["skill_buff_data"]) if buff_row and buff_row["skill_buff_data"] else {}
        shield_active = buffs.get("shield_active", False)
        boss_skill = buffs.get("d09_boss")
        if isinstance(boss_skill, dict):
            valid = boss_skill.get('class') == u.get('avatar_class') and int(boss_skill.get('expires', 0) or 0) > int(time.time())
            if not valid:
                if boss_skill.get('class') == 'warrior':
                    buffs.pop('shield_active', None); shield_active = False
                buffs.pop('d09_boss', None); boss_skill = None
                conn.execute("UPDATE users SET skill_buff_data=? WHERE id=?", (json.dumps(buffs), user_id))
        else:
            boss_skill = None

        # Hitung damage maksimum user
        base_damage = 25
        user_max_dmg = int(base_damage + u.get("boss_damage_bonus", 0))
        if u.get("is_admin", 0):
            user_max_dmg *= 10
        if user_max_dmg < 1:
            user_max_dmg = 1

        ultimate_multipliers = {
            "warrior": 3,
            "mage": 4,
            "archer": 3.5,
            "healer": 2.5,
            "rogue": 5
        }
        cls = u.get("avatar_class", "warrior")

        # ── Action handling ──
        if action == "block":
            # ── CEK MP ──
            if u["mp"] < 5:
                return {"ok": False, "msg": tr_db(user_id=user_id, key="db_mp_insufficient_msg", cost=5, mp=u['mp'])}
            # ── KURANGI MP ──
            conn.execute("UPDATE users SET mp = mp - 5 WHERE id=?", (user_id,))
            
            block_strength = u.get("block_strength", 10)
            roll = random.randint(1, 100)
            if roll <= 50:
                reduction = block_strength
            else:
                reduction = random.randint(0, block_strength)
            buffs["block_active"] = True
            buffs["block_reduction"] = reduction
            conn.execute(
                "UPDATE users SET skill_buff_data=? WHERE id=?",
                (json.dumps(buffs), user_id)
            )
            conn.commit()
            conn.close()
            conn = None
            return {
                "ok": True,
                "action": "block",
                "block_reduction": reduction,
                "msg": tr_db(user_id=user_id, key="db_boss_block_success", reduction=reduction)
            }

        if action == "light":
            max_dmg_action = user_max_dmg // 2
            if max_dmg_action < 1:
                max_dmg_action = 1
            mp_cost = 0
        elif action == "heavy":
            max_dmg_action = user_max_dmg
            mp_cost = 5
            if u["mp"] < mp_cost:
                return {"ok": False, "msg": tr_db(user_id=user_id, key="db_mp_insufficient_msg", cost=mp_cost, mp=u['mp'])}
        elif action == "ultimate":
            max_dmg_action = int(user_max_dmg * ultimate_multipliers.get(cls, 3))
            mp_cost = 50
            if u["mp"] < mp_cost:
                return {"ok": False, "msg": tr_db(user_id=user_id, key="db_mp_insufficient_msg", cost=mp_cost, mp=u['mp'])}
            last_used = u.get("ultimate_last_used")
            if last_used:
                try:
                    last_dt = datetime.fromisoformat(last_used)
                    if datetime.now() - last_dt < timedelta(minutes=5):
                        remaining_sec = int((timedelta(minutes=5) - (datetime.now() - last_dt)).total_seconds())
                        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_ultimate_cooldown", seconds=remaining_sec)}
                except:
                    pass
            conn.execute("UPDATE users SET ultimate_last_used=? WHERE id=?", (datetime.now().isoformat(), user_id))
            extra_effect = ""
            if cls == "warrior":
                extra_effect = tr_db(user_id=user_id, key="db_ultimate_warrior_effect")
            elif cls == "mage":
                extra_effect = tr_db(user_id=user_id, key="db_ultimate_mage_effect")
            elif cls == "archer":
                extra_effect = tr_db(user_id=user_id, key="db_ultimate_archer_effect")
            elif cls == "healer":
                new_hp = min(u["max_hp"], u["hp"] + 20)
                conn.execute("UPDATE users SET hp=? WHERE id=?", (new_hp, user_id))
                extra_effect = tr_db(user_id=user_id, key="db_ultimate_healer_effect", heal=20)
            elif cls == "rogue":
                extra_effect = tr_db(user_id=user_id, key="db_ultimate_rogue_effect")
        else:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_unknown_action")}

        if mp_cost > 0:
            conn.execute("UPDATE users SET mp = mp - ? WHERE id=?", (mp_cost, user_id))

        # Critical user
        user_crit = u.get("crit_chance", 10)
        guild = conn.execute("SELECT crit_chance FROM guilds WHERE id=?", (guild_id,)).fetchone()
        if guild:
            user_crit += int(guild["crit_chance"])
        if action == "ultimate" and cls == "rogue":
            user_crit += 20

        roll_user = random.randint(1, 100)
        if roll_user <= user_crit:
            user_damage = max_dmg_action
            user_critical = True
        else:
            user_damage = random.randint(1, max(1, max_dmg_action - 1))
            user_critical = False

        # Offensive class effect is applied once to a valid damaging turn.
        if boss_skill and boss_skill.get('kind') == 'attack':
            percent = max(0, min(100, int(boss_skill.get('percent', 0))))
            user_damage = int(user_damage * (100 + percent) / 100)
            buffs.pop('d09_boss', None)
            conn.execute("UPDATE users SET skill_buff_data=? WHERE id=?", (json.dumps(buffs), user_id))

        # Update attack_counts
        attack_counts = json.loads(boss["attack_counts"]) if boss.get("attack_counts") else {}
        key = str(user_id)
        attack_counts[key] = attack_counts.get(key, 0) + 1
        conn.execute(
            "UPDATE boss_battles SET attack_counts=? WHERE id=?",
            (json.dumps(attack_counts), boss["id"])
        )

        # Terapkan damage ke boss
        new_boss_hp = max(0.0, boss["boss_hp"] - user_damage)

        # ── Jika boss mati ──
        if new_boss_hp <= 0:
            conn.execute(
                "UPDATE boss_battles SET boss_hp=0, status='defeated', ended_at=? WHERE id=?",
                (local_now().isoformat(), boss["id"])
            )

            # ── Tambah counter guild ──
            today = date.today().isoformat()
            conn.execute(
                """UPDATE guilds 
                   SET boss_defeated_today = boss_defeated_today + 1,
                       boss_defeated_date = ?
                   WHERE id = ?""",
                (today, guild_id)
            )

            bdata = BOSSES.get(boss["boss_id"], {})
            members = conn.execute(
                "SELECT user_id FROM guild_members WHERE guild_id=?", (guild_id,)
            ).fetchall()
            cnt = max(1, len(members))
            xp_reward = bdata.get("xp", 200) // cnt
            gold_reward = bdata.get("gold", 50) // cnt

            rewarded_members = []
            for m in members:
                uid = str(m["user_id"])
                if attack_counts.get(uid, 0) > 0:
                    rewarded_members.append(m["user_id"])
                    conn.execute("""
                        INSERT INTO boss_rewards(user_id, guild_id, boss_name, boss_tier, xp_reward, gold_reward, member_count)
                        VALUES(?,?,?,?,?,?,?)
                    """, (m["user_id"], guild_id, boss["boss_name"], boss["boss_tier"], xp_reward, gold_reward, cnt))

            # Join immediate awards and associated local side effects to the
            # boss transaction, so a failed reward cannot leave a defeated boss
            # with consumed skill state and only part of its rewards applied.
            original = getattr(_db_conn_local, 'conn', None)
            if original is not None and original.in_transaction:
                raise RuntimeError("Cannot join boss rewards to an existing transaction")
            proxy = _RewardTransactionConnection(conn)
            _db_conn_local.conn = proxy
            try:
                for uid in rewarded_members:
                    awarded = gain_xp_gold(uid, xp_reward, gold_reward)
                    if not awarded or not awarded.get('ok'):
                        raise RuntimeError('Boss reward could not be awarded')
                    check_achievements(uid, "boss_kill", 1)
                    add_notification(uid, tr_db(user_id=uid, key="db_boss_defeated_notif", name=boss['boss_name']), "success")
                if proxy.rolled_back or not conn.in_transaction:
                    raise RuntimeError('Boss reward transaction ended unexpectedly')
                conn.commit()
            finally:
                _db_conn_local.conn = original
            conn.close()
            conn = None

            return {
                "ok": True,
                "defeated": True,
                "action": action,
                "user_damage": user_damage,
                "user_critical": user_critical,
                "boss_hp_left": 0,
                "extra_effect": extra_effect if action == "ultimate" else "",
                "msg": tr_db(user_id=user_id, key="db_boss_defeated", name=boss['boss_name'])
            }

        # ── Boss serang balik ──
        boss_max_dmg = int(boss["boss_attack"])
        if boss_max_dmg < 1:
            boss_max_dmg = 1
        boss_crit = int(boss.get("boss_crit_chance", 15))
        roll_boss = random.randint(1, 100)
        if roll_boss <= boss_crit:
            boss_damage_raw = boss_max_dmg
            boss_critical = True
        else:
            boss_damage_raw = random.randint(1, max(1, boss_max_dmg - 1))
            boss_critical = False

        # Block
        block_reduction = 0
        if buffs.get("block_active"):
            block_reduction = buffs.get("block_reduction", 0)
            boss_damage_raw = max(0, boss_damage_raw - block_reduction)
            buffs.pop("block_active", None)
            buffs.pop("block_reduction", None)
            conn.execute(
                "UPDATE users SET skill_buff_data=? WHERE id=?",
                (json.dumps(buffs), user_id)
            )

        # Shield Bash
        if shield_active:
            boss_damage_raw = boss_damage_raw // 2
            buffs.pop("shield_active", None)
            if boss_skill and boss_skill.get('class') == 'warrior': buffs.pop('d09_boss', None)
            conn.execute(
                "UPDATE users SET skill_buff_data=? WHERE id=?",
                (json.dumps(buffs), user_id)
            )

        # Healer's independent guard applies after block; Warrior uses the
        # existing shield above so it is never applied twice.
        if boss_skill and boss_skill.get('class') == 'healer' and boss_skill.get('kind') == 'defense':
            percent = max(0, min(100, int(boss_skill.get('percent', 0))))
            boss_damage_raw = int(boss_damage_raw * (100 - percent) / 100)
            buffs.pop('d09_boss', None)
            conn.execute("UPDATE users SET skill_buff_data=? WHERE id=?", (json.dumps(buffs), user_id))

        # Damage ke user
        reduc = u.get("hp_damage_reduction", 0)
        actual = max(0.0, boss_damage_raw - reduc)
        actual_int = int(actual)
        actual_damage = actual_int
        new_hp = max(0, u["hp"] - actual_int)
        new_hp_int = int(new_hp)

        revived = False
        if new_hp_int == 0 and u.get("has_revive"):
            new_hp_int = int(u["max_hp"] * 0.3)
            conn.execute("UPDATE users SET hp=?, has_revive=0 WHERE id=?", (new_hp_int, user_id))
            revived = True
        else:
            conn.execute("UPDATE users SET hp=? WHERE id=?", (new_hp_int, user_id))

        conn.execute("UPDATE boss_battles SET boss_hp=? WHERE id=?", (new_boss_hp, boss["id"]))

        conn.commit()
        conn.close()
        conn = None

        if revived:
            recalculate_all_buffs(user_id)
            add_notification(user_id, tr_db(user_id=user_id, key="db_totem_revive"), "success")

        return {
            "ok": True,
            "defeated": False,
            "action": action,
            "user_damage": user_damage,
            "user_critical": user_critical,
            "boss_hp_left": new_boss_hp,
            "boss_max_hp": boss["boss_max_hp"],
            "boss_damage": boss_damage_raw,
            "boss_critical": boss_critical,
            "actual_damage": actual_damage,
            "shield_used": shield_active,
            "block_reduction": block_reduction,
            "revived": revived,
            "extra_effect": extra_effect if action == "ultimate" else "",
            "mp_cost": mp_cost
        }

    except Exception as e:
        if conn:
            conn.rollback()
        log_crash(f"attack_boss error: {e}")
        return {"ok": False, "msg": f"Error: {str(e)}"}
    finally:
        if conn:
            if conn.in_transaction: conn.rollback()
            conn.close()

def get_unclaimed_boss_rewards(user_id):
    """Ambil daftar reward boss yang belum diklaim oleh user"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM boss_rewards 
        WHERE user_id=? AND is_claimed=0 
        ORDER BY created_at DESC
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

class _RewardTransactionConnection:
    """Join nested XP/buff/achievement writes to the reward's transaction."""
    def __init__(self, connection):
        self._connection = connection
        self.rolled_back = False

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def commit(self):
        # Helpers invoked by gain_xp_gold commit independently in ordinary calls.
        # The outer reward transaction owns the only real commit.
        pass

    def rollback(self):
        self.rolled_back = True
        self._connection.rollback()

    def close(self):
        pass


@retry_on_lock
def claim_boss_reward(reward_id, user_id):
    """Atomically claim and award XP/gold, including nested local side effects."""
    conn = get_conn()
    if conn.in_transaction:
        return {"ok": False, "msg": "Reward transaction already in progress"}
    conn.execute("BEGIN IMMEDIATE")
    original = _db_conn_local.conn
    proxy = _RewardTransactionConnection(conn)
    _db_conn_local.conn = proxy
    reward = None
    result = None
    try:
        row = conn.execute("SELECT * FROM boss_rewards WHERE id=? AND user_id=? AND is_claimed=0",
                           (reward_id, user_id)).fetchone()
        if not row:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_reward_invalid")}
        reward = dict(row)
        changed = conn.execute("UPDATE boss_rewards SET is_claimed=1 WHERE id=? AND user_id=? AND is_claimed=0",
                               (reward_id, user_id)).rowcount
        if changed != 1:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_reward_invalid")}
        result = gain_xp_gold(user_id, reward["xp_reward"], reward["gold_reward"])
        if not result or not result.get("ok"):
            conn.rollback()
            return result or {"ok": False, "msg": tr_db(user_id=user_id, key="db_boss_reward_invalid")}
        boss_key = next((k for k, b in BOSSES.items()
                         if b.get("name") == reward["boss_name"]
                         and b.get("tier") == reward["boss_tier"]), None)
        if boss_key:
            _queue_cloud_econ(user_id, "boss_reward", "claim",
                              {"boss_key": boss_key, "member_count": int(reward.get("member_count") or 1),
                               "reward_id": int(reward_id)})
        if proxy.rolled_back or not conn.in_transaction:
            raise RuntimeError("Reward transaction ended unexpectedly")
        conn.commit()
    except Exception as error:
        if conn.in_transaction:
            conn.rollback()
        log_crash(f"claim_boss_reward error: {error}")
        return {"ok": False, "msg": str(error)}
    finally:
        _db_conn_local.conn = original
        conn.close()
    return {
        "ok": True,
        "msg": tr_db(user_id=user_id, key="db_boss_reward_claimed", xp=reward['xp_reward'], gold=reward['gold_reward']),
        "xp_gained": reward["xp_reward"],
        "gold_gained": reward["gold_reward"],
        "leveled_up": result.get("leveled_up", False),
    }

# ── Stats ─────────────────────────────────────────────────────────────────────

def get_stats(user_id):
    conn = get_conn()
    u  = dict(conn.execute(
        "SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
    hd = conn.execute(
        "SELECT COUNT(*) c FROM habits WHERE user_id=? AND done_today=1",
        (user_id,)).fetchone()["c"]
    ht = conn.execute(
        "SELECT COUNT(*) c FROM habits WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    dd = conn.execute(
        "SELECT COUNT(*) c FROM dailies WHERE user_id=? AND done_today=1",
        (user_id,)).fetchone()["c"]
    dt = conn.execute(
        "SELECT COUNT(*) c FROM dailies WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    td = conn.execute(
        "SELECT COUNT(*) c FROM todos WHERE user_id=? AND done=1",
        (user_id,)).fetchone()["c"]
    tt = conn.execute(
        "SELECT COUNT(*) c FROM todos WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    ms = conn.execute(
        "SELECT MAX(streak) s FROM habits WHERE user_id=?",
        (user_id,)).fetchone()["s"] or 0
    ic = conn.execute(
        "SELECT COUNT(*) c FROM inventory WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    pc = conn.execute(
        "SELECT COUNT(*) c FROM user_pets WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    bk = conn.execute(
        "SELECT COUNT(*) c FROM boss_battles bb"
        " JOIN guild_members gm ON bb.guild_id=gm.guild_id"
        " WHERE gm.user_id=? AND bb.status='defeated'",
        (user_id,)).fetchone()["c"]
    log = conn.execute(
        "SELECT * FROM activity_log WHERE user_id=?"
        " ORDER BY created_at DESC LIMIT 30",
        (user_id,)).fetchall()
    wk = conn.execute(
        "SELECT date(created_at) day,"
        "SUM(xp_gained) xp, SUM(gold_gained) gold"
        " FROM activity_log WHERE user_id=?"
        " AND created_at>=date('now','-7 days')"
        " GROUP BY day ORDER BY day",
        (user_id,)).fetchall()
    conn.close()
    return {
        "user": u,
        "habits_done_today": hd, "habits_total": ht,
        "dailies_done_today": dd, "dailies_total": dt,
        "todos_done": td, "todos_total": tt,
        "max_streak": ms, "inv_count": ic, "pet_count": pc,
        "bosses_killed": bk,
        "recent_log": [dict(r) for r in log],
        "weekly": [dict(r) for r in wk],
    }


# ── Sport Stats helper (dipakai get_stats & StatsPage) ───────────────────────
# ============================================================
# SPORT REP TRACKING & RANKS — push-up/pull-up/dll per variasi
# ============================================================

# Tier rank berdasarkan TOTAL reps kumulatif per aktivitas.
# (min_reps, key) — nama terjemahan via key "sport_rank_<key>".
SPORT_REP_RANKS = [
    (0,    "rookie"),
    (50,   "bronze"),
    (150,  "silver"),
    (300,  "gold"),
    (600,  "platinum"),
    (1200, "diamond"),
    (2500, "master"),
    (5000, "mythic"),
]

_RANK_ICONS = {
    "rookie": "🎽", "bronze": "🥉", "silver": "🥈", "gold": "🥇",
    "platinum": "💠", "diamond": "💎", "master": "👑", "mythic": "🌌",
}


def get_rep_rank(total_reps):
    """Info tier rank untuk total reps tertentu.

    Return: {index, key, icon, min_reps, next_reps(None=jika MAX), progress_frac}
    — nama tampil diterjemahkan di UI via tr("sport_rank_<key>")."""
    total = max(0, int(total_reps or 0))
    idx = 0
    for i, (min_r, _key) in enumerate(SPORT_REP_RANKS):
        if total >= min_r:
            idx = i
        else:
            break
    min_reps, key = SPORT_REP_RANKS[idx]
    next_reps = SPORT_REP_RANKS[idx + 1][0] if idx + 1 < len(SPORT_REP_RANKS) else None
    if next_reps:
        frac = min(1.0, max(0.0, (total - min_reps) / (next_reps - min_reps)))
    else:
        frac = 1.0
    return {
        "index": idx, "key": key, "icon": _RANK_ICONS.get(key, "🎽"),
        "min_reps": min_reps, "next_reps": next_reps, "progress_frac": frac,
    }


def add_sport_rep_log(user_id, activity_id, reps, sets=1, log_date=None, note=""):
    """Catat sesi reps untuk satu aktivitas. Return info rank before/after
    supaya UI bisa merayakan kenaikan rank."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        reps = int(reps)
        sets = max(1, int(sets))
    except (TypeError, ValueError):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="msg_invalid_amount")}
    if reps <= 0:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="msg_invalid_amount")}
    if not log_date:
        log_date = date.today().isoformat()

    conn = get_conn()
    a = conn.execute(
        "SELECT id FROM sport_activities WHERE id=? AND user_id=?",
        (activity_id, user_id)
    ).fetchone()
    if not a:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_sport_activity_not_found")}
    total_before = conn.execute(
        "SELECT COALESCE(SUM(reps),0) AS t FROM sport_rep_logs WHERE user_id=? AND activity_id=?",
        (user_id, activity_id)
    ).fetchone()["t"]
    conn.execute("""
        INSERT INTO sport_rep_logs(user_id, activity_id, reps, sets, log_date, note, created_at)
        VALUES(?,?,?,?,?,?,?)
    """, (user_id, activity_id, reps, sets, log_date, (note or "").strip(),
          local_now().isoformat()))
    conn.commit()
    total_after = total_before + reps
    conn.close()

    before, after = get_rep_rank(total_before), get_rep_rank(total_after)
    return {
        "ok": True, "total_reps": total_after,
        "rank_before": before, "rank_after": after,
        "rank_up": after["index"] > before["index"],
    }


def get_sport_rep_total(user_id, activity_id):
    """Total reps kumulatif satu aktivitas (penggerak rank)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(reps),0) AS t FROM sport_rep_logs WHERE user_id=? AND activity_id=?",
        (user_id, activity_id)
    ).fetchone()
    conn.close()
    return row["t"]


def get_sport_reps_between(user_id, start_date, end_date, activity_id=None):
    """Total reps pada rentang tanggal (aktivitas tertentu atau semua)."""
    conn = get_conn()
    q = """SELECT COALESCE(SUM(reps),0) AS t FROM sport_rep_logs
           WHERE user_id=? AND log_date BETWEEN ? AND ?"""
    params = [user_id, start_date, end_date]
    if activity_id is not None:
        q += " AND activity_id=?"
        params.append(activity_id)
    row = conn.execute(q, params).fetchone()
    conn.close()
    return row["t"]


def get_sport_rep_series(user_id, end_date=None, days=7, activity_id=None):
    """Deret reps harian untuk chart: [{date, reps}] dengan zero-fill."""
    end_d = date.fromisoformat(end_date) if end_date else date.today()
    start_d = end_d - timedelta(days=days - 1)
    conn = get_conn()
    q = """SELECT log_date, COALESCE(SUM(reps),0) AS reps FROM sport_rep_logs
           WHERE user_id=? AND log_date BETWEEN ? AND ?"""
    params = [user_id, start_d.isoformat(), end_d.isoformat()]
    if activity_id is not None:
        q += " AND activity_id=?"
        params.append(activity_id)
    q += " GROUP BY log_date"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    by_date = {r["log_date"]: r["reps"] for r in rows}
    out = []
    for i in range(days):
        d = (start_d + timedelta(days=i)).isoformat()
        out.append({"date": d, "reps": by_date.get(d, 0)})
    return out


def get_sport_rep_history(user_id, activity_id, limit=5):
    """Sesi reps terakhir untuk satu aktivitas (terbaru dulu)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM sport_rep_logs
        WHERE user_id=? AND activity_id=?
        ORDER BY log_date DESC, id DESC LIMIT ?
    """, (user_id, activity_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_user_sport_rep_stats(user_id):
    """Ringkasan reps per aktivitas: {activity_id: {"total": t, "today": x,
    "week": y, "rank": get_rep_rank(t)}} — dipakai kartu & header Sport page."""
    today = date.today().isoformat()
    week_start = (date.today() - timedelta(days=6)).isoformat()
    conn = get_conn()
    rows = conn.execute("""
        SELECT activity_id,
               SUM(reps) AS total,
               SUM(CASE WHEN log_date=? THEN reps ELSE 0 END) AS today,
               SUM(CASE WHEN log_date>=? THEN reps ELSE 0 END) AS week
        FROM sport_rep_logs WHERE user_id=? GROUP BY activity_id
    """, (today, week_start, user_id)).fetchall()
    conn.close()
    out = {}
    for r in rows:
        total = r["total"] or 0
        out[r["activity_id"]] = {
            "total": total, "today": r["today"] or 0, "week": r["week"] or 0,
            "rank": get_rep_rank(total),
        }
    return out


def get_sport_stats(user_id):
    conn = get_conn()
    total_sport = conn.execute(
        "SELECT COUNT(*) c FROM sport_activities WHERE user_id=?",
        (user_id,)).fetchone()["c"]
    done_sport_today = conn.execute(
        "SELECT COUNT(*) c FROM sport_activities WHERE user_id=? AND done_today=1",
        (user_id,)).fetchone()["c"]
    max_sport_streak = conn.execute(
        "SELECT MAX(streak) s FROM sport_activities WHERE user_id=?",
        (user_id,)).fetchone()["s"] or 0
    u = conn.execute(
        "SELECT COALESCE(sport_level,1) as sport_level,"
        " COALESCE(sport_xp,0) as sport_xp,"
        " COALESCE(total_sport_points_earned,0) as total_sport_points_earned"
        " FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return {
        "total_sport": total_sport,
        "done_sport_today": done_sport_today,
        "max_sport_streak": max_sport_streak,
        "sport_level": u["sport_level"] if u else 1,
        "sport_xp": u["sport_xp"] if u else 0,
        "total_sport_points_earned": u["total_sport_points_earned"] if u else 0,
    }


# ── Notifications ─────────────────────────────────────────────────────────────

@retry_on_lock
def add_notification(user_id, message, type_="info"):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO notifications(user_id, message, type, created_at) VALUES(?,?,?,?)",
            (user_id, message, type_, local_now().isoformat())
        )
        conn.commit()
    finally:
        conn.close()


def get_notifications(user_id, unread_only=True):
    conn = get_conn()
    q = ("SELECT * FROM notifications WHERE user_id=?"
         + (" AND is_read=0" if unread_only else "")
         + " ORDER BY created_at DESC LIMIT 20")
    rows = conn.execute(q, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def mark_read(user_id):
    conn = get_conn()
    conn.execute("UPDATE notifications SET is_read=1 WHERE user_id=?",(user_id,))
    conn.execute("UPDATE cloud_notifications_cache SET is_read=1 WHERE local_user_id=?",(user_id,))
    conn.commit();conn.close()


def get_notification_center(user_id,limit=50,offset=0,type_filter=None):
    conn=get_conn();params=[user_id];where="n.user_id=?"
    if type_filter and type_filter!="all":
        where+=" AND (COALESCE(c.notification_type,n.type)=? OR COALESCE(c.entity_type,'')=?)";params.extend([type_filter,type_filter])
    params.extend([max(1,min(500,int(limit))),max(0,int(offset))])
    rows=conn.execute(f"""SELECT n.*,c.notification_type,c.actor_cloud_id,c.entity_type,c.entity_id,c.payload AS cloud_payload
      FROM notifications n LEFT JOIN cloud_notifications_cache c ON c.cloud_id=n.cloud_id
      WHERE {where} ORDER BY n.created_at DESC,n.id DESC LIMIT ? OFFSET ?""",tuple(params)).fetchall();conn.close()
    result=[]
    for row in rows:
        item=dict(row)
        try:item["payload"]=json.loads(item.get("cloud_payload") or "{}")
        except (TypeError,ValueError):item["payload"]={}
        result.append(item)
    return result


def mark_notification_read(user_id,notification_id):
    conn=get_conn();row=conn.execute("SELECT cloud_id FROM notifications WHERE id=? AND user_id=?",(notification_id,user_id)).fetchone()
    conn.execute("UPDATE notifications SET is_read=1 WHERE id=? AND user_id=?",(notification_id,user_id))
    if row and row["cloud_id"]:conn.execute("UPDATE cloud_notifications_cache SET is_read=1 WHERE cloud_id=? AND local_user_id=?",(row["cloud_id"],user_id))
    conn.commit();conn.close();return row["cloud_id"] if row else None


@retry_on_lock
def log_activity(user_id, action, detail, xp, gold):
    conn = get_conn()
    conn.execute(
        "INSERT INTO activity_log(user_id, action, detail, xp_gained, gold_gained, created_at) VALUES(?,?,?,?,?,?)",
        (user_id, action, detail, xp, gold, local_now().isoformat())
    )
    conn.commit()
    conn.close()


# ── Avatar / Settings ─────────────────────────────────────────────────────────

AVATAR_CLASSES = {
    "warrior": {"name": "Warrior", "icon": "⚔️",
                "bonus": "HP+10%, Skill: Shield Bash (10 MP)"},
    "mage":    {"name": "Mage",    "icon": "🧙",
                "bonus": "XP+8%, Skill: Arcane Surge (15 MP)"},
    "archer":  {"name": "Archer",  "icon": "🏹",
                "bonus": "Gold+6%, Skill: Gold Shot (10 MP)"},
    "healer":  {"name": "Healer",  "icon": "💊",
                "bonus": "HP damage -2, Skill: Regenerate +30 HP (20 MP)"},
    "rogue":   {"name": "Rogue",   "icon": "🗡️",
                "bonus": "Boss DMG +3, Skill: Shadow Step (15 MP)"},
}

THEMES = {
    # ═══════════════════════════════════════════════════════════════════════
    # I02 (v1.7.2): 12 tema — 7 lama dipoles paletnya (kontras & kedalaman
    # lebih profesional), 5 baru: Sakura, Desert, Sunflower, Royal, Graphite.
    # Kontrak palet tidak berubah (13 kunci) → web applyTheme() & PyQt6
    # SettingsPage otomatis kompatibel (satu sumber kebenaran, R6).
    # ═══════════════════════════════════════════════════════════════════════
    # ── Modern Aurora (default, toggle target) ──
    "modern_dark": {
        "label": "🔮 Aurora Dark",
        "primary": "#8256e7", "light": "#a78bfa",
        "bg": "#0a0a14", "bg2": "#131129", "bg3": "#0b1824",
        "panel": "rgba(24,26,48,0.92)", "border": "rgba(150,140,255,0.24)",
        "accent": "#22d3ee", "accent2": "#8b5cf6", "accent3": "#34d399", "glow": "#a78bfa",
        "text": "#eef0ff", "muted": "#a0a4c8",
        "on_primary": "#ffffff", "on_accent": "#052530"
    },
    "modern_light": {
        "label": "🌤️ Aurora Light",
        "primary": "#7c3aed", "light": "#6d28d9",
        "bg": "#eef1fb", "bg2": "#e8e2f9", "bg3": "#e3eff8",
        "panel": "rgba(255,255,255,0.94)", "border": "rgba(124,108,210,0.32)",
        "accent": "#077f9c", "accent2": "#7c3aed", "accent3": "#059669", "glow": "#8b5cf6",
        "text": "#191430", "muted": "#57516b",
        "on_primary": "#ffffff", "on_accent": "#ffffff"
    },
    "overworld": {
        "label": "🌿 Overworld",
        "primary": "#22c55e", "light": "#4ade80",
        "bg": "#05130b", "bg2": "#0a2413", "bg3": "#0d1f12",
        "panel": "rgba(16,44,26,0.92)", "border": "rgba(74,222,128,0.24)",
        "accent": "#a3e635", "accent2": "#22c55e", "accent3": "#fbbf24", "glow": "#6ee7b7",
        "text": "#e8f8ee", "muted": "#8fb3a0",
        "on_primary": "#062b16", "on_accent": "#1a2e05"
    },
    "nether": {
        "label": "🔥 Nether",
        "primary": "#d23b3b", "light": "#f87171",
        "bg": "#140508", "bg2": "#26090f", "bg3": "#1c0a04",
        "panel": "rgba(46,16,20,0.92)", "border": "rgba(248,113,113,0.26)",
        "accent": "#fb923c", "accent2": "#ef4444", "accent3": "#fbbf24", "glow": "#fb7185",
        "text": "#ffecee", "muted": "#b89090",
        "on_primary": "#ffffff", "on_accent": "#431407"
    },
    "the_end": {
        "label": "🌌 The End",
        "primary": "#974cde", "light": "#c084fc",
        "bg": "#0a0616", "bg2": "#180b2b", "bg3": "#120a20",
        "panel": "rgba(32,20,54,0.92)", "border": "rgba(192,132,252,0.24)",
        "accent": "#818cf8", "accent2": "#a855f7", "accent3": "#e879f9", "glow": "#d8b4fe",
        "text": "#f4ebff", "muted": "#ab99bd",
        "on_primary": "#ffffff", "on_accent": "#0e1136"
    },
    "ocean": {
        "label": "🌊 Ocean",
        "primary": "#0ea5e9", "light": "#38bdf8",
        "bg": "#03101c", "bg2": "#072238", "bg3": "#051622",
        "panel": "rgba(14,38,58,0.92)", "border": "rgba(56,189,248,0.24)",
        "accent": "#22d3ee", "accent2": "#0ea5e9", "accent3": "#2dd4bf", "glow": "#7dd3fc",
        "text": "#e6f5ff", "muted": "#8fadbf",
        "on_primary": "#032b3d", "on_accent": "#052530"
    },
    "ancient_city": {
        "label": "🏚️ Ancient City",
        "primary": "#0ea295", "light": "#14b8a6",
        "bg": "#051214", "bg2": "#0a2226", "bg3": "#06181b",
        "panel": "rgba(16,42,44,0.92)", "border": "rgba(45,212,191,0.24)",
        "accent": "#5eead4", "accent2": "#0d9488", "accent3": "#93c5fd", "glow": "#2dd4bf",
        "text": "#e5f7f3", "muted": "#8caca4",
        "on_primary": "#032e2a", "on_accent": "#04302a"
    },
    # ── I02: 5 tema baru (v1.7.2) ──
    "sakura": {
        "label": "🌸 Sakura",
        "primary": "#ec4899", "light": "#f472b6",
        "bg": "#140712", "bg2": "#241021", "bg3": "#1a0a16",
        "panel": "rgba(44,20,36,0.92)", "border": "rgba(244,114,182,0.26)",
        "accent": "#fb7185", "accent2": "#ec4899", "accent3": "#c084fc", "glow": "#f9a8d4",
        "text": "#fdeef5", "muted": "#bb93a6",
        "on_primary": "#440416", "on_accent": "#4c0519"
    },
    "desert": {
        "label": "🏜️ Desert",
        "primary": "#d97706", "light": "#f59e0b",
        "bg": "#140d04", "bg2": "#251807", "bg3": "#1a1004",
        "panel": "rgba(44,28,12,0.92)", "border": "rgba(245,158,11,0.26)",
        "accent": "#fbbf24", "accent2": "#d97706", "accent3": "#fb923c", "glow": "#fcd34d",
        "text": "#fdf3e3", "muted": "#bda37e",
        "on_primary": "#3f1206", "on_accent": "#451a03"
    },
    "sunflower": {
        "label": "🌻 Sunflower",
        "primary": "#eab308", "light": "#facc15",
        "bg": "#100f04", "bg2": "#1f1d07", "bg3": "#14130a",
        "panel": "rgba(38,36,12,0.92)", "border": "rgba(250,204,21,0.24)",
        "accent": "#a3e635", "accent2": "#eab308", "accent3": "#fb923c", "glow": "#fde047",
        "text": "#fbf8e7", "muted": "#b3ae7f",
        "on_primary": "#221c02", "on_accent": "#1a2e05"
    },
    "royal": {
        "label": "👑 Royal",
        "primary": "#eab308", "light": "#facc15",
        "bg": "#060a1c", "bg2": "#0b1230", "bg3": "#081026",
        "panel": "rgba(16,24,56,0.92)", "border": "rgba(250,204,21,0.28)",
        "accent": "#facc15", "accent2": "#3b82f6", "accent3": "#f8fafc", "glow": "#fde68a",
        "text": "#f1f4ff", "muted": "#98a2c8",
        "on_primary": "#0b1e4b", "on_accent": "#422006"
    },
    "graphite": {
        "label": "🖤 Graphite",
        "primary": "#e2e8f0", "light": "#f8fafc",
        "bg": "#0a0a0b", "bg2": "#141416", "bg3": "#0e0e10",
        "panel": "rgba(24,24,27,0.92)", "border": "rgba(226,232,240,0.18)",
        "accent": "#94a3b8", "accent2": "#e2e8f0", "accent3": "#64748b", "glow": "#cbd5e1",
        "text": "#f4f4f5", "muted": "#9d9da5",
        "on_primary": "#10131a", "on_accent": "#0f172a"
    },
}

def get_user_theme(user_id):
    u = get_user(user_id)
    return THEMES.get(u.get("theme", "modern_dark"), THEMES["modern_dark"])


def set_user_theme(user_id, key):
    if key in THEMES:
        update_user(user_id, theme=key)
        return {"ok": True}
    return {"ok": False}


def set_avatar(user_id, avatar_class=None, color=None,
               emoji=None, bio=None, display_name=None):
    kw = {}
    if avatar_class and avatar_class != (get_user(user_id) or {}).get("avatar_class"):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="d08_class_confirmation_required")}
    if color:
        kw["avatar_color"] = color
    if emoji:
        kw["avatar_emoji"] = emoji
    if bio is not None:
        kw["bio"] = bio
    if display_name:
        kw["display_name"] = display_name
    if kw:
        update_user(user_id, **kw)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_avatar_updated")}

@retry_on_lock
def change_class(user_id, new_class, confirmed=False):
    """Change class with explicit consent and atomically forfeit local talents."""
    if new_class not in AVATAR_CLASSES:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_class_unknown")}
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    conn.row_factory = sqlite3.Row
    code = None
    remaining = 0
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        u = conn.execute("SELECT avatar_class,last_class_change,level FROM users WHERE id=?", (user_id,)).fetchone()
        if not u:
            code = 'db_user_not_found'
        elif u['avatar_class'] == new_class:
            conn.rollback()
            return {"ok": True, "unchanged": True, "msg": tr_db(user_id=user_id, key="d08_class_same")}
        elif not confirmed:
            code = 'd08_class_confirmation_required'
        else:
            today = date.today()
            last = u['last_class_change'] or ''
            try: last_dt = date.fromisoformat(str(last)[:10]) if last else None
            except ValueError: last_dt = None
            if last_dt and (today - last_dt).days < 7:
                remaining = max(1, 7 - (today - last_dt).days)
                code = 'db_class_change_cooldown_days'
            else:
                skill_row = conn.execute("SELECT skill_buff_data FROM users WHERE id=?", (user_id,)).fetchone()
                skill_state = json.loads(skill_row['skill_buff_data'] or '{}')
                if not isinstance(skill_state, dict): raise ValueError('invalid skill buff state')
                old_boss = skill_state.pop('d09_boss', None)
                if isinstance(old_boss, dict) and old_boss.get('class') == 'warrior': skill_state.pop('shield_active', None)
                origin = skill_state.pop('d09_nonboss_origin', None)
                if origin == 'mage':
                    skill_state.pop('xp_multiplier', None); skill_state.pop('xp_remaining', None)
                elif origin == 'archer':
                    skill_state.pop('gold_multiplier', None); skill_state.pop('gold_remaining', None)
                elif origin == 'rogue':
                    skill_state.pop('double_streak', None)
                conn.execute("DELETE FROM user_talents WHERE user_id=?", (user_id,))
                conn.execute("UPDATE users SET avatar_class=?,last_class_change=?,talent_points_spent=0,skill_buff_data=? WHERE id=?", (new_class,today.isoformat(),json.dumps(skill_state),user_id))
                conn.execute("""INSERT INTO talent_progress(user_id,high_milestone,earned) VALUES(?,?,0)
                    ON CONFLICT(user_id) DO UPDATE SET earned=0,
                    high_milestone=max(talent_progress.high_milestone,excluded.high_milestone)""", (user_id,max(0,(u['level'] or 1)//5)))
                conn.commit()
        if code:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key=code, days=remaining)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    update_class_passive_buffs(user_id)
    recalculate_all_buffs(user_id)
    apply_hp_multiplier(user_id)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_class_changed", name=AVATAR_CLASSES[new_class]['name'])}

def apply_hp_multiplier(user_id):
    u = get_user(user_id)
    class_buffs = get_class_passive_buffs(user_id)
    hp_mult = class_buffs.get("hp_multiplier", 1.0)
    base_max_hp = 50 + (u["level"] - 1) * 10
    new_max_hp = int(base_max_hp * hp_mult)
    new_hp = min(u["hp"], new_max_hp)
    update_user(user_id, max_hp=new_max_hp, hp=new_hp)

def set_user_settings(user_id, sound_enabled=None):
    kw = {}
    if sound_enabled is not None:
        kw["sound_enabled"] = int(sound_enabled)
    if kw:
        update_user(user_id, **kw)

# ── Ekspor ke Excel ─────────────────────────────────────────
def export_habits_excel(user_id, filepath):
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill
    habits = get_habits(user_id)
    dailies = get_dailies(user_id)
    todos = get_todos(user_id)
    
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CraftLife Data"
    
    # Header
    headers = ["Jenis", "Nama", "Kesulitan/Prioritas", "Streak", "Terakhir", "Catatan"]
    ws.append(headers)
    for col in range(1, 7):
        cell = ws.cell(row=1, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(start_color="5a8a2e", end_color="5a8a2e", fill_type="solid")
        cell.alignment = Alignment(horizontal="center")
    
    for h in habits:
        ws.append(["Habit", h["name"], h["difficulty"], h["streak"], h["last_done"], h["notes"]])
    for d in dailies:
        ws.append(["Daily", d["name"], d["difficulty"], d["streak"], d["last_done"], d["notes"]])
    for t in todos:
        ws.append(["Quest", t["name"], t["priority"], "", "", t["notes"]])
    
    for col in ws.columns:
        max_length = 0
        col_letter = col[0].column_letter
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[col_letter].width = adjusted_width
    
    wb.save(filepath)
    return filepath

# ── Ekspor ke Word ─────────────────────────────────────────
def export_habits_word(user_id, filepath):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    habits = get_habits(user_id)
    dailies = get_dailies(user_id)
    todos = get_todos(user_id)
    
    doc = Document()
    title = doc.add_heading("CraftLife - Data Habits", 0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    # Habits
    doc.add_heading("Habits", level=1)
    for h in habits:
        p = doc.add_paragraph()
        p.add_run(f"{h['icon']} {h['name']}  ").bold = True
        p.add_run(f"[{h['difficulty']}]  ")
        p.add_run(f"+{h['xp_reward']} XP, +{h['gold_reward']} Gold  ")
        if h['streak'] > 0:
            p.add_run(f"🔥 Streak: {h['streak']} hari")
        if h['notes']:
            doc.add_paragraph(f"📝 Catatan: {h['notes']}", style="Intense Quote")
    
    # Dailies
    doc.add_heading("Dailies", level=1)
    for d in dailies:
        p = doc.add_paragraph()
        p.add_run(f"{d['icon']} {d['name']}  ").bold = True
        p.add_run(f"[{d['difficulty']}]  ")
        p.add_run(f"+{d['xp_reward']} XP, +{d['gold_reward']} Gold  ")
        if d['streak'] > 0:
            p.add_run(f"🔥 Streak: {d['streak']} hari")
        if d['notes']:
            doc.add_paragraph(f"📝 Catatan: {d['notes']}", style="Intense Quote")
    
    # Todos / Quests
    doc.add_heading("Quests", level=1)
    for t in todos:
        p = doc.add_paragraph()
        p.add_run(f"{t['icon']} {t['name']}  ").bold = True
        p.add_run(f"[{t['priority']}]  ")
        p.add_run(f"+{t['xp_reward']} XP, +{t['gold_reward']} Gold")
        if t['notes']:
            doc.add_paragraph(f"📝 Catatan: {t['notes']}", style="Intense Quote")
    
    doc.save(filepath)
    return filepath

# ── Ekspor ke PDF ─────────────────────────────────────────
def export_habits_pdf(user_id, filepath):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    habits = get_habits(user_id)
    dailies = get_dailies(user_id)
    todos = get_todos(user_id)
    
    doc = SimpleDocTemplate(filepath, pagesize=landscape(A4))
    story = []
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(name='Title', parent=styles['Title'], alignment=1, fontSize=16)
    story.append(Paragraph("CraftLife - Data Habits", title_style))
    story.append(Spacer(1, 0.2*inch))
    
    # Data tabel
    data = [["Jenis", "Nama", "Difficulty/Priority", "Streak", "Last Done", "Notes"]]
    for h in habits:
        data.append(["Habit", h['name'], h['difficulty'], str(h['streak']), h['last_done'] or "-", h['notes'] or "-"])
    for d in dailies:
        data.append(["Daily", d['name'], d['difficulty'], str(d['streak']), d['last_done'] or "-", d['notes'] or "-"])
    for t in todos:
        data.append(["Quest", t['name'], t['priority'], "-", "-", t['notes'] or "-"])
    
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#5a8a2e")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,0), 10),
        ('BOTTOMPADDING', (0,0), (-1,0), 8),
        ('BACKGROUND', (0,1), (-1,-1), colors.beige),
        ('GRID', (0,0), (-1,-1), 0.5, colors.grey),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(table)
    doc.build(story)
    return filepath

def export_habits_csv(user_id, filepath):
    import csv
    habits = get_habits(user_id)
    dailies = get_dailies(user_id)
    todos = get_todos(user_id)
    with open(filepath, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(["Jenis", "Nama", "Kesulitan", "Streak", "Terakhir", "Catatan"])
        for h in habits:
            writer.writerow(["Habit", h["name"], h["difficulty"], h["streak"], h["last_done"], h["notes"]])
        for d in dailies:
            writer.writerow(["Daily", d["name"], d["difficulty"], d["streak"], d["last_done"], d["notes"]])
        for t in todos:
            writer.writerow(["Quest", t["name"], t["priority"], "", "", t["notes"]])
    return filepath

# ── Friend System ─────────────────────────────────────────
def send_friend_request(user_id, target_username):
    conn = get_conn()
    # Cek apakah pengirim admin
    sender = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if sender and sender["is_admin"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_admin_cannot_send")}
    
    target = conn.execute("SELECT id, is_admin FROM users WHERE username=?", (target_username.lower(),)).fetchone()
    if not target:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}
    if target["is_admin"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_admin_target")}
    target = conn.execute("SELECT id FROM users WHERE username=?", (target_username.lower(),)).fetchone()
    if not target:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}
    if target["id"] == user_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_self")}
    existing = conn.execute("SELECT * FROM friends WHERE (user_id=? AND friend_id=?) OR (user_id=? AND friend_id=?)", 
                            (user_id, target["id"], target["id"], user_id)).fetchone()
    if existing:
        if existing["status"] == "accepted":
            conn.close()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_already")}
        else:
            conn.close()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_request_pending")}
    conn.execute("INSERT INTO friends(user_id, friend_id, status, action_user_id) VALUES(?,?,?,?)",
                 (user_id, target["id"], "pending", user_id))
    conn.commit()
    conn.close()
    add_notification(target["id"], tr_db(user_id=target["id"], key="db_friend_request_notif", name=get_user(user_id)['display_name']), "info")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_friend_request_sent")}

def accept_friend_request(user_id, request_id):
    conn = get_conn()
    # Cek apakah penerima admin
    user = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if user and user["is_admin"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_accept_admin_cannot")}
    req = conn.execute("SELECT * FROM friends WHERE id=? AND friend_id=? AND status='pending'", (request_id, user_id)).fetchone()
    if not req:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_request_invalid")}
    conn.execute("UPDATE friends SET status='accepted' WHERE id=?", (request_id,))
    conn.commit()
    conn.close()
    check_achievements(req["user_id"], "friend_count", 1)
    check_achievements(user_id, "friend_count", 1)
    add_notification(req["user_id"], tr_db(user_id=req["user_id"], key="db_friend_accepted_notif", name=get_user(user_id)['display_name']), "success")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_friend_accepted")}

def reject_friend_request(user_id, request_id):
    conn = get_conn()
    conn.execute("DELETE FROM friends WHERE id=? AND friend_id=? AND status='pending'", (request_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_friend_rejected")}

def get_friends(user_id):
    conn = get_conn()
    # Cek jika user admin, langsung return []
    u = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if u and u["is_admin"]:
        conn.close()
        return []
    rows = conn.execute("""
        SELECT u.id, u.display_name, u.username, u.avatar_emoji, u.avatar_color, u.level, u.cloud_user_id
        FROM friends f
        JOIN users u ON (f.user_id = u.id OR f.friend_id = u.id)
        WHERE (f.user_id=? OR f.friend_id=?) AND f.status='accepted' AND u.id != ?
        GROUP BY u.id
    """, (user_id, user_id, user_id)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_friendship_between(user_id,friend_id):
    conn=get_conn();row=conn.execute("""SELECT * FROM friends WHERE status='accepted'
        AND ((user_id=? AND friend_id=?) OR (user_id=? AND friend_id=?)) LIMIT 1""",
        (user_id,friend_id,friend_id,user_id)).fetchone();conn.close();return dict(row) if row else {}


def get_friendship_record(friendship_id,user_id=None):
    conn=get_conn()
    if user_id is None:row=conn.execute("SELECT * FROM friends WHERE id=?",(friendship_id,)).fetchone()
    else:row=conn.execute("SELECT * FROM friends WHERE id=? AND (user_id=? OR friend_id=?)",(friendship_id,user_id,user_id)).fetchone()
    conn.close();return dict(row) if row else {}


def get_couple_relationship_record(relationship_id,user_id=None):
    conn=get_conn()
    if user_id is None:row=conn.execute("SELECT * FROM couple_relationships WHERE id=?",(relationship_id,)).fetchone()
    else:row=conn.execute("SELECT * FROM couple_relationships WHERE id=? AND (user_a_id=? OR user_b_id=?)",(relationship_id,user_id,user_id)).fetchone()
    conn.close();return dict(row) if row else {}

def attach_cloud_id_to_couple(user_id,other_user_id,cloud_id):
    """P61: simpan cloud_id pada relasi couple lokal (canonical pair) — jembatan
    couple web → cloud agar pasangan di device lain dapat mirror."""
    a,b=_canonical_couple_pair(user_id,other_user_id)
    conn=get_conn();conn.execute("UPDATE couple_relationships SET cloud_id=? WHERE user_a_id=? AND user_b_id=?",(cloud_id,a,b))
    conn.commit();conn.close()


# ── P62: pembersihan bulanan history tracker ────────────────────────────────
def db_file_size_bytes():
    # Total ukuran file DB (db + wal + shm) dalam byte.
    total = 0
    for p in (DB_PATH, DB_PATH + "-wal", DB_PATH + "-shm"):
        try:
            total += os.path.getsize(p)
        except Exception:
            pass
    return total


def _tracker_purge_specs():
    # Tabel history tracker per-user: (tabel, kolom_user, kolom_waktu).
    # Data master (health/food/water logs, economy, tasks) TIDAK disentuh.
    return [
        ("task_history", "user_id", "created_at"),
        ("activity_log", "user_id", "created_at"),
        ("pomodoro_sessions", "user_id", "completed_at"),
        ("sport_rep_logs", "user_id", "created_at"),
        ("music_play_history", "user_id", "played_at"),
        ("boss_rewards", "user_id", "created_at"),
        ("notifications", "user_id", "created_at"),
        ("trash_bin", "user_id", "deleted_at"),
        ("chat_attachments_cache", "local_user_id", "created_at"),
    ]


def get_maintenance_state(user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM maintenance_state WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    if row:
        # P62: hati-hati falsy — retention 0 (= nonaktif) harus tetap 0, bukan 30.
        rd = row["retention_days"] if row["retention_days"] is not None else 30
        try:
            sched = row["schedule"] or "monthly"
        except Exception:
            sched = "monthly"
        if sched not in _SCHEDULE_DAYS:
            sched = "monthly"
        return {"retention_days": int(rd), "auto": bool(row["auto"]),
                "last_purge_at": row["last_purge_at"] or "", "schedule": sched,
                # backup_auto default NYALA: mencadangkan data adalah perilaku
                # aman, dan mematikannya harus keputusan sadar pengguna.
                "backup_auto": bool(row["backup_auto"]) if row["backup_auto"] is not None else True,
                "last_backup_at": row["last_backup_at"] or ""}
    return {"retention_days": 30, "auto": True, "last_purge_at": "", "schedule": "monthly",
            "backup_auto": True, "last_backup_at": ""}


def set_maintenance_state(user_id, retention_days=None, auto=None, schedule=None,
                          backup_auto=None):
    if schedule is not None:
        schedule = str(schedule).strip().lower()
        if schedule not in _SCHEDULE_DAYS:
            raise ValueError("schedule_invalid")
    if (retention_days is None and auto is None and schedule is None
            and backup_auto is None):
        return
    conn = get_conn()
    row = conn.execute("SELECT user_id FROM maintenance_state WHERE user_id=?", (user_id,)).fetchone()
    if row:
        if retention_days is not None:
            conn.execute("UPDATE maintenance_state SET retention_days=? WHERE user_id=?",
                         (int(retention_days), user_id))
        if auto is not None:
            conn.execute("UPDATE maintenance_state SET auto=? WHERE user_id=?",
                         (1 if auto else 0, user_id))
        if schedule is not None:
            conn.execute("UPDATE maintenance_state SET schedule=? WHERE user_id=?",
                         (schedule, user_id))
        if backup_auto is not None:
            conn.execute("UPDATE maintenance_state SET backup_auto=? WHERE user_id=?",
                         (1 if backup_auto else 0, user_id))
    else:
        rd = int(retention_days) if retention_days is not None else 30
        au = 1 if (auto if auto is not None else True) else 0
        sc = schedule if schedule is not None else "monthly"
        conn.execute("INSERT INTO maintenance_state(user_id, retention_days, auto, schedule,"
                     " backup_auto) VALUES(?,?,?,?,?)",
                     (user_id, rd, au, sc,
                      1 if (backup_auto if backup_auto is not None else True) else 0))
    conn.commit()
    conn.close()


def estimate_tracker_purge(user_id, retention_days):
    # Dry-run: hitung baris history yang akan dihapus + ukuran DB saat ini.
    conn = get_conn()
    cutoff = conn.execute("SELECT datetime('now', ?)", (f"-{int(retention_days)} day",)).fetchone()[0]
    tables = {}
    for tbl, ucol, tcol in _tracker_purge_specs():
        tables[tbl] = int(conn.execute(
            f"SELECT COUNT(*) c FROM {tbl} WHERE {ucol}=? AND {tcol} < ?", (user_id, cutoff)
        ).fetchone()["c"])
    tables["boss_battles"] = int(conn.execute(
        "SELECT COUNT(*) c FROM boss_battles WHERE COALESCE(ended_at, started_at) < ?",
        (cutoff,)).fetchone()["c"])
    tables["cloud_messages"] = int(conn.execute(
        "SELECT COUNT(*) c FROM cloud_messages WHERE created_at < ?"
        " AND (sync_status IS NULL OR sync_status != 'pending')",
        (cutoff,)).fetchone()["c"])
    conn.close()
    return {"cutoff": cutoff, "tables": tables, "total_rows": sum(tables.values()),
            "db_size_bytes": db_file_size_bytes()}


def purge_tracker_history(user_id, retention_days, do_backup=True):
    # Hapus history tracker lebih tua dari cutoff; backup dulu, lalu
    # checkpoint + VACUUM. Return laporan sebelum/sesudah.
    report = {"before_bytes": db_file_size_bytes(), "deleted": {}, "backup_path": None}
    if do_backup:
        try:
            report["backup_path"] = backup_database() or None
        except Exception:
            report["backup_path"] = None
    cutoff = estimate_tracker_purge(user_id, retention_days)["cutoff"]
    conn = get_conn()
    for tbl, ucol, tcol in _tracker_purge_specs():
        report["deleted"][tbl] = conn.execute(
            f"DELETE FROM {tbl} WHERE {ucol}=? AND {tcol} < ?", (user_id, cutoff)).rowcount
    report["deleted"]["boss_battles"] = conn.execute(
        "DELETE FROM boss_battles WHERE COALESCE(ended_at, started_at) < ?", (cutoff,)).rowcount
    report["deleted"]["cloud_messages"] = conn.execute(
        "DELETE FROM cloud_messages WHERE created_at < ?"
        " AND (sync_status IS NULL OR sync_status != 'pending')", (cutoff,)).rowcount
    conn.execute(
        "INSERT INTO maintenance_state(user_id, last_purge_at) VALUES(?, datetime('now'))"
        " ON CONFLICT(user_id) DO UPDATE SET last_purge_at=excluded.last_purge_at", (user_id,))
    conn.commit()
    conn.close()
    # C06: checkpoint + VACUUM via koneksi khusus (laporan + error terlihat,
    # tidak lagi bisu; VACUUM menulis ulang lalu TRUNCATE di dalam run_vacuum).
    report["checkpoint"] = run_checkpoint()
    report["vacuum"] = run_vacuum()
    report["after_bytes"] = db_file_size_bytes()
    report["freed_bytes"] = max(0, report["before_bytes"] - report["after_bytes"])
    report["total_deleted"] = sum(report["deleted"].values())
    return report


def mark_backup_done(user_id, when=None):
    """Catat kapan backup cloud terakhir berhasil."""
    conn = get_conn()
    conn.execute(
        "INSERT INTO maintenance_state(user_id, last_backup_at) VALUES(?, COALESCE(?, datetime('now')))"
        " ON CONFLICT(user_id) DO UPDATE SET last_backup_at=excluded.last_backup_at",
        (user_id, when))
    conn.commit()
    conn.close()


def maybe_auto_purge(user_id):
    # C06: jadwal mandiri (daily/weekly/monthly) terpisah dari retensi; tanpa
    # last_purge_at (= belum pernah) dianggap DUE agar auto-clean jalan sejak awal.
    # Best-effort — tidak pernah raise.
    try:
        st = get_maintenance_state(user_id)
        rd = int(st.get("retention_days") or 0)
        if not st.get("auto") or rd <= 0:
            return {"ok": False, "code": "disabled"}
        sched = st.get("schedule") or "monthly"
        interval = _SCHEDULE_DAYS.get(sched, 30)
        conn = get_conn()
        row = conn.execute("SELECT last_purge_at FROM maintenance_state WHERE user_id=?",
                           (user_id,)).fetchone()
        conn.close()
        due = True
        if row and row["last_purge_at"]:
            try:
                conn2 = get_conn()
                el = conn2.execute("SELECT julianday('now') - julianday(?)",
                                   (row["last_purge_at"],)).fetchone()[0]
                conn2.close()
                due = el is None or float(el) >= interval
            except Exception:
                due = True
        if due:
            return {"ok": True, "report": purge_tracker_history(user_id, rd, do_backup=True),
                    "schedule": sched, "interval_days": interval}
        return {"ok": False, "code": "not_due", "schedule": sched, "interval_days": interval}
    except Exception as e:
        return {"ok": False, "code": "error", "error": str(e)}


# C06: jadwal auto-clean (hari) — terpisah dari retensi.
_SCHEDULE_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def db_table_sizes():
    """C06: ukuran per tabel (dbstat; fallback hitung baris) + total file."""
    tables = []
    try:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT name, SUM(pgsize) s, SUM(ncell) n"
                                " FROM dbstat GROUP BY name").fetchall()
            for r in rows:
                name = r["name"] or ""
                if name.startswith("sqlite_"):
                    continue
                tables.append({"name": name, "bytes": int(r["s"] or 0),
                               "rows": int(r["n"] or 0)})
        except Exception:
            for (name,) in conn.execute("SELECT name FROM sqlite_master"
                                        " WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                try:
                    n = conn.execute(f'SELECT COUNT(*) c FROM "{name}"').fetchone()["c"]
                except Exception:
                    n = 0
                tables.append({"name": name, "bytes": 0, "rows": int(n or 0)})
        conn.close()
    except Exception:
        tables = []
    tables.sort(key=lambda t: t["bytes"], reverse=True)
    return {"tables": tables, "total_bytes": db_file_size_bytes()}


def _fresh_db_conn():
    """C06: koneksi SQLite baru non-pooled (untuk VACUUM/checkpoint manual)."""
    import sqlite3 as _s3
    c = _s3.connect(DB_PATH, timeout=60.0)
    c.execute("PRAGMA busy_timeout = 60000")
    return c


def run_checkpoint():
    """C06: checkpoint WAL manual (koneksi khusus) + laporan sebelum/sesudah."""
    rep = {"ok": False, "before_bytes": db_file_size_bytes(), "after_bytes": 0,
           "freed_bytes": 0, "error": ""}
    try:
        c = _fresh_db_conn()
        try:
            row = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            rep["checkpoint"] = [int(x or 0) for x in (tuple(row) if row else (0, 0, 0))]
        finally:
            c.close()
        rep["after_bytes"] = db_file_size_bytes()
        rep["freed_bytes"] = max(0, rep["before_bytes"] - rep["after_bytes"])
        rep["ok"] = True
    except Exception as e:
        rep["error"] = str(e)[:300]
        try:
            rep["after_bytes"] = db_file_size_bytes()
        except Exception:
            pass
    return rep


def run_vacuum():
    """C06: VACUUM manual di koneksi khusus non-pooled.

    Pooled `get_conn` memakai cached_statements + bisa menahan transaksi —
    VACUUM di sana rawan gagal diam-diam. Di sini koneksi segar + laporan +
    error terlihat.
    """
    rep = {"ok": False, "before_bytes": db_file_size_bytes(), "after_bytes": 0,
           "freed_bytes": 0, "error": ""}
    try:
        c = _fresh_db_conn()
        try:
            c.execute("VACUUM")
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            c.close()
        rep["after_bytes"] = db_file_size_bytes()
        rep["freed_bytes"] = max(0, rep["before_bytes"] - rep["after_bytes"])
        rep["ok"] = True
    except Exception as e:
        rep["error"] = str(e)[:300]
        try:
            rep["after_bytes"] = db_file_size_bytes()
        except Exception:
            pass
    return rep


def get_pending_friend_requests(user_id):
    conn = get_conn()
    u = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if u and u["is_admin"]:
        conn.close()
        return []
    rows = conn.execute("""
        SELECT f.id, u.id AS sender_id, u.display_name, u.username
        FROM friends f
        JOIN users u ON f.user_id = u.id
        WHERE f.friend_id=? AND f.status='pending'
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Profile Photo / Couple Relationship / Shared Love Space ─────────────
PROFILE_PHOTO_MAX_BYTES = 3 * 1024 * 1024
LOVE_PHOTO_MAX_BYTES = 4 * 1024 * 1024


def _decoded_image_dimensions(blob):
    if blob.startswith(b"\x89PNG\r\n\x1a\n") and len(blob) >= 24 and blob[12:16] == b"IHDR":
        return int.from_bytes(blob[16:20], "big"), int.from_bytes(blob[20:24], "big"), "image/png"
    if blob.startswith(b"\xff\xd8\xff") and blob.endswith(b"\xff\xd9"):
        pos = 2; sof = {0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF}
        while pos + 4 <= len(blob):
            if blob[pos] != 0xFF:
                pos += 1; continue
            while pos < len(blob) and blob[pos] == 0xFF: pos += 1
            if pos >= len(blob): break
            marker = blob[pos]; pos += 1
            if marker in (0xD8,0xD9) or 0xD0 <= marker <= 0xD7: continue
            if pos + 2 > len(blob): break
            length = int.from_bytes(blob[pos:pos+2], "big")
            if length < 2 or pos + length > len(blob): break
            if marker in sof and length >= 7:
                height = int.from_bytes(blob[pos+3:pos+5], "big")
                width = int.from_bytes(blob[pos+5:pos+7], "big")
                return width, height, "image/jpeg"
            pos += length
    return 0, 0, ""


def _validate_stored_image(image_data, mime_type, width, height, max_bytes):
    if not isinstance(image_data, (bytes, bytearray, memoryview)):
        return False, "invalid_data"
    blob = bytes(image_data)
    if not blob or len(blob) > max_bytes:
        return False, "file_size"
    actual_width, actual_height, detected_mime = _decoded_image_dimensions(blob)
    if not detected_mime or detected_mime != mime_type:
        return False, "file_type"
    if ((actual_width, actual_height) != (int(width), int(height))
            or not (32 <= actual_width <= 4096 and 32 <= actual_height <= 4096)):
        return False, "dimensions"
    return True, ""


def set_profile_photo(actor_user_id, target_user_id, image_data, mime_type, width, height):
    if int(actor_user_id) != int(target_user_id):
        return {"ok": False, "code": "forbidden", "msg": tr_db(user_id=actor_user_id, key="photo_forbidden")}
    ok, code = _validate_stored_image(image_data, mime_type, width, height, PROFILE_PHOTO_MAX_BYTES)
    if not ok:
        return {"ok": False, "code": code, "msg": tr_db(user_id=actor_user_id, key=f"photo_error_{code}")}
    blob = bytes(image_data)
    conn = get_conn(); conn.execute("""
        INSERT INTO user_profile_photos(user_id,image_data,mime_type,width,height,size_bytes,updated_at)
        VALUES(?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET image_data=excluded.image_data,
            mime_type=excluded.mime_type,width=excluded.width,height=excluded.height,
            size_bytes=excluded.size_bytes,updated_at=datetime('now')
    """, (target_user_id, blob, mime_type, int(width), int(height), len(blob)))
    conn.commit(); conn.close()
    return {"ok": True, "code": "saved"}


def remove_profile_photo(actor_user_id, target_user_id):
    if int(actor_user_id) != int(target_user_id):
        return {"ok": False, "code": "forbidden", "msg": tr_db(user_id=actor_user_id, key="photo_forbidden")}
    conn = get_conn(); conn.execute("DELETE FROM user_profile_photos WHERE user_id=?", (target_user_id,))
    conn.commit(); conn.close(); return {"ok": True}


def get_profile_photo(user_id):
    conn = get_conn(); row = conn.execute(
        "SELECT image_data,mime_type,width,height,size_bytes,updated_at FROM user_profile_photos WHERE user_id=?",
        (user_id,)).fetchone(); conn.close()
    if not row:
        return None
    data = dict(row); data["image_data"] = bytes(data["image_data"]); return data


def _canonical_couple_pair(user_id, other_user_id):
    a, b = sorted((int(user_id), int(other_user_id)))
    return a, b


def _friendship_is_accepted(conn, user_id, other_user_id):
    return conn.execute("""
        SELECT 1 FROM friends WHERE status='accepted'
          AND ((user_id=? AND friend_id=?) OR (user_id=? AND friend_id=?))
    """, (user_id, other_user_id, other_user_id, user_id)).fetchone() is not None


def get_active_couple_relationship(user_id):
    conn = get_conn(); row = conn.execute("""
        SELECT cr.*, ls.id AS love_space_id
        FROM couple_relationships cr
        LEFT JOIN love_spaces ls ON ls.couple_relationship_id=cr.id
        WHERE (cr.status='accepted' OR (cr.cloud_status='ended' AND datetime(cr.cloud_grace_ends_at)>datetime('now')))
          AND (cr.user_a_id=? OR cr.user_b_id=?)
        ORDER BY CASE WHEN cr.status='accepted' THEN 0 ELSE 1 END LIMIT 1
    """, (user_id, user_id)).fetchone(); conn.close()
    if not row:return None
    result=dict(row);result["read_only_grace"]=result.get("cloud_status")=="ended";return result


def get_couple_context(user_id):
    relationship = get_active_couple_relationship(user_id)
    owner = get_user(user_id)
    if not relationship:
        return {"active": False, "user": owner, "partner": None, "relationship": None, "love_space_id": None}
    partner_id = relationship["user_b_id"] if relationship["user_a_id"] == user_id else relationship["user_a_id"]
    return {"active": True, "user": owner, "partner": get_user(partner_id),
            "relationship": relationship, "love_space_id": relationship.get("love_space_id")}


def get_couple_status_between(user_id, other_user_id):
    a, b = _canonical_couple_pair(user_id, other_user_id)
    conn = get_conn(); row = conn.execute(
        "SELECT * FROM couple_relationships WHERE user_a_id=? AND user_b_id=?", (a, b)).fetchone(); conn.close()
    if not row:
        return {"status": "friend"}
    data = dict(row)
    if data.get("cloud_status")=="ended":data["status"]="ended"
    if data["status"] == "pending":
        data["direction"] = "outgoing" if data["requested_by"] == user_id else "incoming"
    return data


def send_couple_request(user_id, friend_id):
    if int(user_id) == int(friend_id):
        return {"ok": False, "code": "self"}
    a, b = _canonical_couple_pair(user_id, friend_id)
    conn = get_conn()
    if not _friendship_is_accepted(conn, user_id, friend_id):
        conn.close(); return {"ok": False, "code": "not_friends"}
    busy = conn.execute("""
        SELECT id FROM couple_relationships WHERE status='accepted'
          AND (user_a_id IN (?,?) OR user_b_id IN (?,?)) LIMIT 1
    """, (user_id, friend_id, user_id, friend_id)).fetchone()
    if busy:
        conn.close(); return {"ok": False, "code": "partner_exists"}
    row = conn.execute("SELECT * FROM couple_relationships WHERE user_a_id=? AND user_b_id=?", (a, b)).fetchone()
    if row and row["status"] == "accepted":
        conn.close(); return {"ok": False, "code": "already_couple"}
    if row and row["status"] == "pending":
        conn.close(); return {"ok": False, "code": "pending"}
    if row:
        conn.execute("""UPDATE couple_relationships SET requested_by=?,status='pending',
                        created_at=datetime('now'),responded_at=NULL WHERE id=?""", (user_id, row["id"]))
        relationship_id = row["id"]
    else:
        cur = conn.execute("""INSERT INTO couple_relationships
            (user_a_id,user_b_id,requested_by,status) VALUES(?,?,?,'pending')""", (a, b, user_id))
        relationship_id = cur.lastrowid
    conn.commit(); conn.close()
    add_notification(friend_id, tr_db(user_id=friend_id, key="couple_request_notification",
                                     name=get_user(user_id).get("display_name", "")), "info")
    return {"ok": True, "code": "pending", "relationship_id": relationship_id}


def get_pending_couple_requests(user_id):
    conn = get_conn(); rows = conn.execute("""
        SELECT cr.*,
          CASE WHEN cr.user_a_id=? THEN cr.user_b_id ELSE cr.user_a_id END AS other_user_id,
          u.display_name AS other_display_name,u.username AS other_username
        FROM couple_relationships cr
        JOIN users u ON u.id=CASE WHEN cr.user_a_id=? THEN cr.user_b_id ELSE cr.user_a_id END
        WHERE cr.status='pending' AND (cr.user_a_id=? OR cr.user_b_id=?)
        ORDER BY cr.created_at DESC
    """, (user_id, user_id, user_id, user_id)).fetchall(); conn.close()
    out=[]
    for row in rows:
        item=dict(row); item["direction"]="outgoing" if item["requested_by"]==user_id else "incoming"; out.append(item)
    return out


def respond_couple_request(user_id, relationship_id, accept):
    conn = get_conn(); conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM couple_relationships WHERE id=? AND status='pending'", (relationship_id,)).fetchone()
        if not row or user_id not in (row["user_a_id"], row["user_b_id"]) or row["requested_by"] == user_id:
            conn.rollback(); return {"ok": False, "code": "invalid_request"}
        if not accept:
            conn.execute("UPDATE couple_relationships SET status='rejected',responded_at=datetime('now') WHERE id=?", (relationship_id,))
            conn.commit(); return {"ok": True, "code": "rejected"}
        busy = conn.execute("""SELECT id FROM couple_relationships WHERE status='accepted' AND id!=?
            AND (user_a_id IN (?,?) OR user_b_id IN (?,?)) LIMIT 1""",
            (relationship_id, row["user_a_id"], row["user_b_id"], row["user_a_id"], row["user_b_id"])).fetchone()
        if busy:
            conn.rollback(); return {"ok": False, "code": "partner_exists"}
        if not _friendship_is_accepted(conn, row["user_a_id"], row["user_b_id"]):
            conn.rollback(); return {"ok": False, "code": "not_friends"}
        conn.execute("UPDATE couple_relationships SET status='accepted',responded_at=datetime('now') WHERE id=?", (relationship_id,))
        space = conn.execute("SELECT id FROM love_spaces WHERE couple_relationship_id=?", (relationship_id,)).fetchone()
        if space:
            love_space_id = space["id"]
        else:
            love_space_id = conn.execute("INSERT INTO love_spaces(couple_relationship_id) VALUES(?)", (relationship_id,)).lastrowid
        conn.executemany("INSERT OR IGNORE INTO love_space_members(love_space_id,user_id) VALUES(?,?)",
                         [(love_space_id,row["user_a_id"]),(love_space_id,row["user_b_id"])])
        bind_unbound_shared_photos(love_space_id,row["user_a_id"],row["user_b_id"])
        # Keep a single shared profile/settings owner while preserving either user's old data.
        primary_id, secondary_id = min(row["user_a_id"], row["user_b_id"]), max(row["user_a_id"], row["user_b_id"])
        primary_profile = conn.execute("SELECT 1 FROM relationship_profiles WHERE user_id=?", (primary_id,)).fetchone()
        if not primary_profile:
            old_profile = conn.execute("SELECT * FROM relationship_profiles WHERE user_id=?", (secondary_id,)).fetchone()
            if old_profile:
                conn.execute("""INSERT OR IGNORE INTO relationship_profiles
                    (user_id,partner_name,partner_gender,partner_age,relationship_type,start_date,updated_at)
                    VALUES(?,?,?,?,?,?,?)""", (primary_id,old_profile["partner_name"],old_profile["partner_gender"],
                    old_profile["partner_age"],old_profile["relationship_type"],old_profile["start_date"],old_profile["updated_at"]))
        primary_cycle = conn.execute("SELECT 1 FROM menstrual_settings WHERE user_id=?", (primary_id,)).fetchone()
        if not primary_cycle:
            old_cycle = conn.execute("SELECT * FROM menstrual_settings WHERE user_id=?", (secondary_id,)).fetchone()
            if old_cycle:
                conn.execute("""INSERT OR IGNORE INTO menstrual_settings
                    (user_id,tracked_person,last_period_start,cycle_length,period_length,updated_at)
                    VALUES(?,?,?,?,?,?)""", (primary_id,old_cycle["tracked_person"],old_cycle["last_period_start"],
                    old_cycle["cycle_length"],old_cycle["period_length"],old_cycle["updated_at"]))
        # Other user-owned Love rows remain intact and become visible through shared scope reads.
        conn.commit()
        partner_id = row["user_b_id"] if row["user_a_id"] == user_id else row["user_a_id"]
        add_notification(partner_id, tr_db(user_id=partner_id, key="couple_request_accepted_notification",
                                           name=get_user(user_id).get("display_name", "")), "success")
        return {"ok": True, "code": "accepted", "love_space_id": love_space_id}
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()


def cancel_couple_request(user_id, relationship_id):
    conn = get_conn(); cur = conn.execute("""UPDATE couple_relationships
        SET status='cancelled',responded_at=datetime('now')
        WHERE id=? AND requested_by=? AND status='pending'""", (relationship_id, user_id))
    conn.commit(); conn.close()
    return {"ok": cur.rowcount > 0, "code": "cancelled" if cur.rowcount else "invalid_request"}


def end_local_couple_relationship(user_id,relationship_id):
    """End a local-only Couple immediately; cloud relationships use the server RPC/grace policy."""
    conn=get_conn();cur=conn.execute("""UPDATE couple_relationships SET status='cancelled',responded_at=datetime('now')
      WHERE id=? AND status='accepted' AND (user_a_id=? OR user_b_id=?)""",(relationship_id,user_id,user_id));conn.commit();changed=cur.rowcount;conn.close()
    return {"ok":bool(changed),"code":"ended" if changed else "invalid_relationship"}


def _love_scope_user_ids(user_id):
    relationship = get_active_couple_relationship(user_id)
    if not relationship:
        return [int(user_id)]
    return [int(relationship["user_a_id"]), int(relationship["user_b_id"])]


def _love_primary_user_id(user_id):
    return min(_love_scope_user_ids(user_id))


def _love_space_membership(conn, user_id, love_space_id):
    return conn.execute("SELECT 1 FROM love_space_members WHERE love_space_id=? AND user_id=?",
                        (love_space_id, user_id)).fetchone() is not None


def add_love_space_photo(requester_user_id, image_data, mime_type, width, height,
                         caption="", photo_date=None, visibility="private"):
    visibility = visibility if visibility in ("private", "shared") else "private"
    ok, code = _validate_stored_image(image_data, mime_type, width, height, LOVE_PHOTO_MAX_BYTES)
    if not ok:
        return {"ok": False, "code": code, "msg": tr_db(user_id=requester_user_id, key=f"photo_error_{code}")}
    love_space_id = None
    if visibility == "shared":
        relationship = get_active_couple_relationship(requester_user_id)
        if not relationship or not relationship.get("love_space_id"):
            return {"ok": False, "code": "no_couple"}
        love_space_id = relationship["love_space_id"]
        conn = get_conn()
        if not _love_space_membership(conn, requester_user_id, love_space_id):
            conn.close(); return {"ok": False, "code": "forbidden"}
        conn.close()
    blob=bytes(image_data); conn=get_conn(); cur=conn.execute("""
        INSERT INTO love_space_photos(love_space_id,owner_user_id,visibility,image_data,mime_type,
                                      width,height,size_bytes,caption,photo_date)
        VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (love_space_id,requester_user_id,visibility,blob,mime_type,int(width),int(height),
          len(blob),caption.strip(),photo_date or date.today().isoformat()))
    conn.commit(); conn.close(); return {"ok": True, "photo_id": cur.lastrowid}


def get_love_space_photos(requester_user_id, limit=100):
    relationship = get_active_couple_relationship(requester_user_id)
    love_space_id = relationship.get("love_space_id") if relationship else None
    conn=get_conn()
    if love_space_id and _love_space_membership(conn, requester_user_id, love_space_id):
        rows=conn.execute("""SELECT p.*,u.display_name AS uploader_name FROM love_space_photos p
            JOIN users u ON u.id=p.owner_user_id
            WHERE (p.owner_user_id=?)
               OR (p.visibility='shared' AND p.love_space_id=?
                   AND EXISTS(SELECT 1 FROM love_space_members m WHERE m.love_space_id=p.love_space_id AND m.user_id=?))
            ORDER BY p.photo_date DESC,p.created_at DESC LIMIT ?""",
            (requester_user_id,love_space_id,requester_user_id,limit)).fetchall()
    else:
        rows=conn.execute("""SELECT p.*,u.display_name AS uploader_name FROM love_space_photos p
            JOIN users u ON u.id=p.owner_user_id
            WHERE p.owner_user_id=?
            ORDER BY p.photo_date DESC,p.created_at DESC LIMIT ?""", (requester_user_id,limit)).fetchall()
    conn.close(); out=[]
    for row in rows:
        item=dict(row); item["image_data"]=bytes(item["image_data"]); out.append(item)
    return out


def get_love_space_photo_meta(requester_user_id, limit=1000):
    """Metadata foto TANPA BLOB (image_data) — jauh lebih cepat untuk daftar galeri.
    Struktur hasil sama dengan get_love_space_photos minus 'image_data' & 'size_bytes'."""
    relationship = get_active_couple_relationship(requester_user_id)
    love_space_id = relationship.get("love_space_id") if relationship else None
    cols = ("p.id,p.love_space_id,p.owner_user_id,p.visibility,p.width,p.height,"
            "p.mime_type,p.caption,p.photo_date,p.created_at,p.cloud_id,p.sync_status,"
            "u.display_name AS uploader_name")
    conn=get_conn()
    if love_space_id and _love_space_membership(conn, requester_user_id, love_space_id):
        rows=conn.execute(f"""SELECT {cols} FROM love_space_photos p
            JOIN users u ON u.id=p.owner_user_id
            WHERE (p.owner_user_id=?)
               OR (p.visibility='shared' AND p.love_space_id=?
                   AND EXISTS(SELECT 1 FROM love_space_members m WHERE m.love_space_id=p.love_space_id AND m.user_id=?))
            ORDER BY p.photo_date DESC,p.created_at DESC LIMIT ?""",
            (requester_user_id,love_space_id,requester_user_id,limit)).fetchall()
    else:
        rows=conn.execute(f"""SELECT {cols} FROM love_space_photos p
            JOIN users u ON u.id=p.owner_user_id
            WHERE p.owner_user_id=?
            ORDER BY p.photo_date DESC,p.created_at DESC LIMIT ?""", (requester_user_id,limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_love_space_photo(requester_user_id, photo_id):
    # Performa: ambil langsung per id (jangan muat semua foto + blob).
    conn = get_conn()
    row = conn.execute(
        "SELECT p.*, u.display_name AS uploader_name FROM love_space_photos p "
        "JOIN users u ON u.id=p.owner_user_id WHERE p.id=?", (photo_id,)).fetchone()
    conn.close()
    if not row:
        return None
    item = dict(row); item["image_data"] = bytes(item["image_data"])
    scope = _love_scope_user_ids(requester_user_id)
    if int(item["owner_user_id"]) == int(requester_user_id):
        return item
    if item.get("visibility") == "shared" and item.get("love_space_id"):
        if int(requester_user_id) in scope:
            return item
    return None


def get_love_space_photo_raw(photo_id):
    """Ambil foto apa adanya tanpa filter visibility/couple — untuk sinkronisasi."""
    conn=get_conn();row=conn.execute("SELECT * FROM love_space_photos WHERE id=?", (photo_id,)).fetchone();conn.close()
    if not row: return None
    item=dict(row); item["image_data"]=bytes(item["image_data"]); return item


def delete_love_space_photo(requester_user_id, photo_id):
    """Hapus foto milik sendiri.

    A11 (temuan audit): dulu baris `love_album_items` dan `love_albums.cover_photo_id`
    dibiarkan menunjuk foto yang sudah hilang → album tetap menghitung foto itu dan
    sampul album jadi kotak kosong. Kini keduanya dibersihkan sekaligus.
    """
    conn=get_conn(); cur=conn.execute(
        "DELETE FROM love_space_photos WHERE id=? AND owner_user_id=?", (photo_id,requester_user_id))
    if cur.rowcount:
        conn.execute("DELETE FROM love_album_items WHERE photo_id=?", (photo_id,))
        conn.execute("UPDATE love_albums SET cover_photo_id=0, updated_at=datetime('now') "
                     "WHERE cover_photo_id=?", (photo_id,))
    conn.commit(); conn.close(); return {"ok": cur.rowcount>0, "code": "deleted" if cur.rowcount else "forbidden"}


# ========== GUILD KICK MEMBER ==========
def kick_guild_member(guild_id, leader_id, target_user_id):
    conn = get_conn()
    guild = conn.execute("SELECT leader_id, name FROM guilds WHERE id=?", (guild_id,)).fetchone()
    if not guild or guild["leader_id"] != leader_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_kick_only_leader")}
    if target_user_id == leader_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_kick_self")}
    member = conn.execute("SELECT 1 FROM guild_members WHERE guild_id=? AND user_id=?", (guild_id, target_user_id)).fetchone()
    if not member:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_kick_not_member")}
    conn.execute("DELETE FROM guild_members WHERE guild_id=? AND user_id=?", (guild_id, target_user_id))
    conn.execute("UPDATE users SET guild_id=NULL WHERE id=?", (target_user_id,))
    conn.commit()
    conn.close()
    add_notification(target_user_id, tr_db(user_id=target_user_id, key="db_guild_kicked_notif", name=guild['name']), "danger")
    return {"ok": True, "msg": tr_db(user_id=leader_id, key="db_guild_kicked")}

def transfer_guild_leadership(guild_id, current_leader_id, new_leader_id):
    """Transfer kepemimpinan guild dari current_leader ke new_leader."""
    conn = get_conn()
    try:
        # Ambil data guild (termasuk name)
        guild = conn.execute(
            "SELECT leader_id, name FROM guilds WHERE id = ?", (guild_id,)
        ).fetchone()
        if not guild or guild["leader_id"] != current_leader_id:
            return {"ok": False, "msg": tr_db(user_id=current_leader_id, key="db_guild_transfer_not_leader")}
        
        # Cek apakah new_leader adalah member guild
        member = conn.execute(
            "SELECT 1 FROM guild_members WHERE guild_id = ? AND user_id = ?",
            (guild_id, new_leader_id)
        ).fetchone()
        if not member:
            return {"ok": False, "msg": tr_db(user_id=current_leader_id, key="db_guild_transfer_not_member")}
        
        # Transfer leadership
        conn.execute(
            "UPDATE guilds SET leader_id = ? WHERE id = ?",
            (new_leader_id, guild_id)
        )
        conn.commit()
        
        # Kirim notifikasi
        add_notification(new_leader_id, tr_db(user_id=new_leader_id, key="db_guild_leader_transfer_notif", name=guild['name']), "success")
        add_notification(current_leader_id, tr_db(user_id=current_leader_id, key="db_guild_transfer_old_notif", name=guild['name'], id=new_leader_id), "info")
    except Exception as e:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=current_leader_id, key="db_guild_transfer_failed", error=str(e))}
    finally:
        conn.close()
    return {"ok": True, "msg": tr_db(user_id=current_leader_id, key="db_guild_transfer_success")}

# ========== GUILD LEADER TRANSFER (saat leader keluar) ==========
def leave_guild_with_transfer(user_id):
    u = get_user(user_id)
    if u.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_leave_admin")}
    u = get_user(user_id)
    gid = u.get("guild_id")
    if not gid:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_leave_not_in")}
    conn = get_conn()
    guild = conn.execute("SELECT leader_id, name FROM guilds WHERE id=?", (gid,)).fetchone()
    if not guild:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_not_found")}
    
    # Jika user adalah leader
    if guild["leader_id"] == user_id:
        # Ambil member lain (kecuali dirinya sendiri)
        members = conn.execute("SELECT user_id FROM guild_members WHERE guild_id=? AND user_id!=?", (gid, user_id)).fetchall()
        if members:
            # Ada member lain: lakukan transfer leader
            conn.execute("INSERT INTO guild_leader_transfers(guild_id, old_leader_id) VALUES(?,?)", (gid, user_id))
            conn.commit()
            conn.execute("DELETE FROM guild_members WHERE user_id=? AND guild_id=?", (user_id, gid))
            conn.execute("UPDATE users SET guild_id=NULL WHERE id=?", (user_id,))
            conn.commit()
            for m in members:
                add_notification(m["user_id"], tr_db(user_id=m["user_id"], key="db_guild_leader_left", name=guild['name']), "warning")
            conn.close()
            return {"ok": True, "msg": tr_db(user_id=user_id, key="db_guild_leave_transfer")}
        else:
            # Tidak ada anggota lain: hapus semua data terkait guild, lalu guild
            conn.execute("DELETE FROM guild_members WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM guild_invites WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM guild_requests WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM guild_leader_transfers WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM boss_battles WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM guild_messages WHERE guild_id=?", (gid,))
            conn.execute("DELETE FROM boss_rewards WHERE guild_id=?", (gid,))   # <-- TAMBAHKAN INI
            conn.execute("DELETE FROM guilds WHERE id=?", (gid,))
            conn.execute("UPDATE users SET guild_id=NULL WHERE id=?", (user_id,))
            conn.commit()
            conn.close()
            return {"ok": True, "msg": tr_db(user_id=user_id, key="db_guild_leave_disband")}
    else:
        # Bukan leader: keluar biasa
        conn.execute("DELETE FROM guild_members WHERE user_id=? AND guild_id=?", (user_id, gid))
        conn.execute("UPDATE users SET guild_id=NULL WHERE id=?", (user_id,))
        conn.commit()
        conn.close()
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_guild_leave_success")}

def accept_leader_transfer(user_id, transfer_id):
    conn = get_conn()
    trans = conn.execute("SELECT * FROM guild_leader_transfers WHERE id=? AND status='pending'", (transfer_id,)).fetchone()
    if not trans:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_transfer_invalid")}
    member = conn.execute("SELECT 1 FROM guild_members WHERE guild_id=? AND user_id=?", (trans["guild_id"], user_id)).fetchone()
    if not member:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_transfer_not_member_accept")}
    conn.execute("UPDATE guilds SET leader_id=? WHERE id=?", (user_id, trans["guild_id"]))
    conn.execute("UPDATE guild_leader_transfers SET status='accepted' WHERE id=?", (transfer_id,))
    conn.commit()
    conn.close()
    add_notification(user_id, tr_db(user_id=user_id, key="db_guild_leader_accepted"), "success")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_guild_transfer_accepted")}

# ========== KICK FRIEND ==========
def remove_friend(user_id, friend_id):
    u = get_user(user_id)
    if u.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_friend_remove_admin")}
    conn = get_conn()
    conn.execute("DELETE FROM friends WHERE (user_id=? AND friend_id=?) OR (user_id=? AND friend_id=?)",
                 (user_id, friend_id, friend_id, user_id))
    # Memutus pertemanan juga mengakhiri Couple aktif dengan user tersebut.
    conn.execute("""UPDATE couple_relationships SET status='cancelled', responded_at=datetime('now')
                    WHERE status='accepted' AND ((user_a_id=? AND user_b_id=?) OR (user_a_id=? AND user_b_id=?))""",
                 (user_id, friend_id, friend_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_friend_removed")}

# ========== PRIVATE CHAT ==========
def send_message(sender_id, receiver_id, message, created_at=None, reply_to_id=None):
    sender = get_user(sender_id)
    if sender.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=sender_id, key="db_chat_admin_cannot_send")}
    conn = get_conn()
    if created_at is None:
        created_at = datetime.now().isoformat()
    if reply_to_id is not None:
        target=conn.execute("""SELECT 1 FROM messages WHERE id=? AND
          ((sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?))""",
          (reply_to_id,sender_id,receiver_id,receiver_id,sender_id)).fetchone()
        if not target:reply_to_id=None
    cur=conn.execute(
        "INSERT INTO messages(sender_id,receiver_id,message,created_at,reply_to_id) VALUES(?,?,?,?,?)",
        (sender_id,receiver_id,message,created_at,reply_to_id)
    )
    conn.commit();message_id=cur.lastrowid;conn.close()
    add_notification(receiver_id, tr_db(user_id=receiver_id, key="db_chat_new_message", name=get_user(sender_id)['display_name']), "info")
    return {"ok": True,"message_id":message_id}

def get_messages(user_id, other_id, limit=50):
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM messages
        WHERE ((sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?))
        AND (deleted_by IS NULL OR deleted_by NOT LIKE ?)
        ORDER BY created_at DESC LIMIT ?
    """, (user_id, other_id, other_id, user_id, f'%{user_id}%', limit)).fetchall()
    result=[dict(r) for r in reversed(rows)]
    for message in result:
        reactions=conn.execute("SELECT user_id,reaction FROM local_message_reactions WHERE message_id=?",(message["id"],)).fetchall()
        message["reactions"]={str(row["user_id"]):row["reaction"] for row in reactions}
        attachments=conn.execute("SELECT * FROM chat_attachments_cache WHERE local_message_id=? AND deleted_at IS NULL ORDER BY id",(message["id"],)).fetchall()
        message["attachments"]=[dict(row) for row in attachments]
    conn.close();return result


def edit_local_message(user_id,message_id,body):
    body=(body or "").strip()
    if not body:return {"ok":False,"code":"empty"}
    conn=get_conn();cur=conn.execute("""UPDATE messages SET message=?,edited_at=datetime('now')
      WHERE id=? AND sender_id=? AND deleted_at IS NULL""",(body[:4000],message_id,user_id));conn.commit();changed=cur.rowcount;conn.close()
    return {"ok":bool(changed),"code":"ok" if changed else "forbidden"}


def delete_local_message(user_id,message_id):
    conn=get_conn();cur=conn.execute("""UPDATE messages SET message='',deleted_at=COALESCE(deleted_at,datetime('now')),edited_at=NULL
      WHERE id=? AND sender_id=?""",(message_id,user_id));changed=cur.rowcount
    if changed:
        conn.execute("DELETE FROM local_message_reactions WHERE message_id=?",(message_id,))
        conn.execute("UPDATE chat_attachments_cache SET deleted_at=datetime('now') WHERE local_message_id=?",(message_id,))
    conn.commit();conn.close();return {"ok":bool(changed)}


def set_local_message_reaction(user_id,message_id,reaction):
    conn=get_conn();exists=conn.execute("SELECT 1 FROM messages WHERE id=? AND deleted_at IS NULL",(message_id,)).fetchone()
    if not exists:conn.close();return {"ok":False}
    if reaction:
        conn.execute("""INSERT INTO local_message_reactions(message_id,user_id,reaction,updated_at) VALUES(?,?,?,datetime('now'))
          ON CONFLICT(message_id,user_id) DO UPDATE SET reaction=excluded.reaction,updated_at=datetime('now')""",
          (message_id,user_id,str(reaction)[:16]))
    else:conn.execute("DELETE FROM local_message_reactions WHERE message_id=? AND user_id=?",(message_id,user_id))
    conn.commit();conn.close();return {"ok":True,"active":bool(reaction)}


def get_unread_count_between(user_id,other_id):
    conn=get_conn();count=conn.execute("""SELECT COUNT(*) FROM messages WHERE receiver_id=? AND sender_id=?
      AND is_read=0 AND deleted_at IS NULL""",(user_id,other_id)).fetchone()[0];conn.close();return count


def mark_messages_read(user_id, other_id):
    conn = get_conn()
    conn.execute("UPDATE messages SET is_read=1 WHERE receiver_id=? AND sender_id=?", (user_id, other_id))
    conn.commit()
    conn.close()

def get_unread_count(user_id):
    conn = get_conn()
    count = conn.execute("SELECT COUNT(*) FROM messages WHERE receiver_id=? AND is_read=0 AND deleted_at IS NULL", (user_id,)).fetchone()[0]
    conn.close()
    return count

def clear_friend_chat(user_id, friend_id):
    """Tandai semua pesan antara user_id dan friend_id sebagai dihapus oleh user_id (soft delete)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, deleted_by FROM messages WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)",
        (user_id, friend_id, friend_id, user_id)
    ).fetchall()
    for row in rows:
        deleted_by = row["deleted_by"] or ""
        ids = set(deleted_by.split(',')) if deleted_by else set()
        if str(user_id) not in ids:
            ids.add(str(user_id))
            new_deleted_by = ','.join(sorted(ids, key=int))
            conn.execute("UPDATE messages SET deleted_by=? WHERE id=?", (new_deleted_by, row["id"]))
    conn.commit()
    conn.close()

def clear_guild_chat(guild_id):
    """Hapus semua pesan guild (hard delete)."""
    conn = get_conn()
    conn.execute("DELETE FROM guild_messages WHERE guild_id=?", (guild_id,))
    conn.commit()
    conn.close()

# ========== GUILD CHAT ==========
def send_guild_message(guild_id, sender_id, message, created_at=None):
    sender = get_user(sender_id)
    if sender.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=sender_id, key="db_guild_chat_admin_cannot")}
    if created_at is None:
        created_at = datetime.now().isoformat()
    # ── Step 1: Insert pesan & ambil member list, lalu TUTUP koneksi ─────────
    conn = get_conn()
    conn.execute(
        "INSERT INTO guild_messages(guild_id, sender_id, message, created_at) VALUES(?,?,?,?)",
        (guild_id, sender_id, message, created_at)
    )
    conn.commit()
    members = conn.execute(
        "SELECT user_id FROM guild_members WHERE guild_id=? AND user_id!=?",
        (guild_id, sender_id)
    ).fetchall()
    member_ids = [m["user_id"] for m in members]
    conn.close()   # ← TUTUP sebelum panggil get_user / add_notification
    # ── Step 2: Notifikasi (koneksi terpisah, tidak nested) ──────────────────
    sender_name = get_user(sender_id)["display_name"]
    for uid in member_ids:
        add_notification(uid, tr_db(user_id=uid, key="db_guild_chat_message", name=sender_name, msg=message[:50]), "info")
    return {"ok": True}

def get_guild_messages(guild_id, limit=100):
    conn = get_conn()
    rows = conn.execute("""
        SELECT gm.*, u.display_name
        FROM guild_messages gm
        JOIN users u ON gm.sender_id = u.id
        WHERE gm.guild_id=?
        ORDER BY gm.created_at DESC LIMIT ?
    """, (guild_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]

# ── Guild Invites (Undangan dari Leader) ─────────────────────────────────
def get_guild_invites(user_id):
    conn = get_conn()
    rows = conn.execute("""
        SELECT gi.*, g.name as guild_name 
        FROM guild_invites gi 
        JOIN guilds g ON gi.guild_id = g.id 
        WHERE gi.user_id=? AND gi.status='pending'
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def accept_invite(user_id, invite_id):
    u = get_user(user_id)
    if u.get("is_admin", 0):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_admin_cannot_guild")}
    conn = get_conn()
    inv = conn.execute("SELECT * FROM guild_invites WHERE id=? AND user_id=? AND status='pending'", (invite_id, user_id)).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_invite_invalid")}
    
    # Cek jumlah member
    count = conn.execute("SELECT COUNT(*) FROM guild_members WHERE guild_id=?", (inv["guild_id"],)).fetchone()[0]
    if count >= 20:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_guild_full")}
    
    conn.execute("UPDATE guild_invites SET status='accepted' WHERE id=?", (invite_id,))
    conn.execute("INSERT INTO guild_members(guild_id, user_id) VALUES(?,?)", (inv["guild_id"], user_id))
    conn.execute("UPDATE users SET guild_id=? WHERE id=?", (inv["guild_id"], user_id))
    conn.commit()
    conn.close()
    add_notification(user_id, tr_db(user_id=user_id, key="db_guild_joined"), "success")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_accept_invite_welcome")}

def reject_invite(user_id, invite_id):
    conn = get_conn()
    conn.execute("UPDATE guild_invites SET status='rejected' WHERE id=? AND user_id=?", (invite_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_invite_rejected")}

def send_guild_invite(leader_id, friend_id):
    """P26: pemimpin guild mengundang seorang TEMAN untuk bergabung.
    Seller-enforced di sisi server:
      - hanya leader guild yang boleh mengundang;
      - target harus teman (status='accepted'), bukan diri sendiri;
      - target belum menjadi member/pemilik guild;
      - target bukan admin;
      - duplikat invite pending dihindari (update created_at).
    """
    if int(leader_id) == int(friend_id):
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_self")}
    conn = get_conn()
    leader = conn.execute("SELECT id,guild_id,is_admin FROM users WHERE id=?", (leader_id,)).fetchone()
    if not leader or leader["is_admin"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_admin_no_guild") if leader and leader["is_admin"] else tr_db(user_id=leader_id, key="db_guild_invite_not_leader")}
    gid = leader["guild_id"]
    if not gid:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_no_guild")}
    # Hanya leader guild.
    guild = conn.execute("SELECT leader_id,name FROM guilds WHERE id=?", (gid,)).fetchone()
    if not guild or guild["leader_id"] != leader_id:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_not_leader")}
    # Teman (accepted, salah satu arah).
    fr = conn.execute(
        "SELECT 1 FROM friends WHERE status='accepted' "
        "AND ((user_id=? AND friend_id=?) OR (user_id=? AND friend_id=?)) LIMIT 1",
        (leader_id, friend_id, friend_id, leader_id)).fetchone()
    if not fr:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_not_friend")}
    target = conn.execute("SELECT id,guild_id,is_admin FROM users WHERE id=?", (friend_id,)).fetchone()
    if not target:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_no_target")}
    if target["is_admin"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_admin_target")}
    if target["guild_id"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_invite_already_guild")}
    # Cek kapasitas guild.
    count = conn.execute("SELECT COUNT(*) FROM guild_members WHERE guild_id=?", (gid,)).fetchone()[0]
    if count >= 20:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=leader_id, key="db_guild_full")}
    # Duplikat pending → perbarui created_at, jangan duplikat baris.
    existing = conn.execute(
        "SELECT id FROM guild_invites WHERE guild_id=? AND user_id=? AND status='pending'",
        (gid, friend_id)).fetchone()
    if existing:
        conn.execute("UPDATE guild_invites SET created_at=datetime('now') WHERE id=?", (existing["id"],))
    else:
        conn.execute(
            "INSERT INTO guild_invites(guild_id,user_id,status) VALUES(?,?,'pending')",
            (gid, friend_id))
    conn.commit()
    conn.close()
    add_notification(friend_id, tr_db(user_id=friend_id, key="db_guild_invite_notif", name=guild["name"]), "info")
    return {"ok": True, "msg": tr_db(user_id=leader_id, key="db_guild_invite_sent", name=guild["name"])}


# ─────────────────────────────────────────────────────────────────────────────── #
# Prefix marks the normalization policy, not the hashing algorithm. Old PBKDF2
# hashes were lowercased before hashing and cannot reveal their original case.
_SECURITY_ANSWER_EXACT_PREFIX = "security_exact_v1$"


def set_security_question(user_id, question, answer):
    """Store a new case-sensitive security answer using a salted password hash."""
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("security_answer_required")
    encoded = _SECURITY_ANSWER_EXACT_PREFIX + _hash_password(answer)
    conn = get_conn()
    conn.execute(
        "UPDATE users SET security_question=?, security_answer_hash=? WHERE id=?",
        (question, encoded, user_id)
    )
    conn.commit()
    conn.close()


def security_answer_is_legacy(user_id):
    """Identify answers which still need the case-sensitive transition."""
    conn = get_conn()
    row = conn.execute(
        "SELECT security_answer_hash FROM users WHERE id=?", (user_id,)
    ).fetchone()
    conn.close()
    stored = row["security_answer_hash"] if row else None
    return bool(stored and not stored.startswith(_SECURITY_ANSWER_EXACT_PREFIX))


def verify_security_answer(user_id, answer):
    """Verify exact new answers; preserve legacy normalization until replaced."""
    if not isinstance(answer, str):
        return False
    conn = get_conn()
    row = conn.execute(
        "SELECT security_answer_hash FROM users WHERE id=?",
        (user_id,)
    ).fetchone()
    conn.close()
    if not row or not row["security_answer_hash"]:
        return False
    stored = row["security_answer_hash"]
    if stored.startswith(_SECURITY_ANSWER_EXACT_PREFIX):
        return _verify_password(answer, stored[len(_SECURITY_ANSWER_EXACT_PREFIX):])
    return _verify_password(answer.strip().lower(), stored)

def reset_password_by_security(user_id, new_password, new_answer=None, verified_answer=None):
    """Reset after verification; legacy answers must be replaced atomically."""
    ok_pw, key = validate_password_strength(new_password)
    if not ok_pw:
        return {"ok": False, "msg": tr_db(user_id=user_id, key=key)}
    conn = get_conn()
    row = conn.execute("SELECT security_answer_hash FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": "user_not_found"}
    old_hash = row["security_answer_hash"] or ""
    legacy = bool(old_hash and not old_hash.startswith(_SECURITY_ANSWER_EXACT_PREFIX))
    if verified_answer is not None:
        candidate = verified_answer if not legacy else verified_answer.strip().lower()
        digest = old_hash[len(_SECURITY_ANSWER_EXACT_PREFIX):] if not legacy else old_hash
        if not _verify_password(candidate, digest):
            conn.close()
            return {"ok": False, "msg": "invalid_answer"}
    if legacy and (not isinstance(new_answer, str) or not new_answer.strip()):
        conn.close()
        return {"ok": False, "msg": "security_answer_upgrade_required"}
    if legacy:
        replacement = _SECURITY_ANSWER_EXACT_PREFIX + _hash_password(new_answer)
        cursor = conn.execute("UPDATE users SET password_hash=?, security_answer_hash=? WHERE id=? AND security_answer_hash=?",
                              (_hash_password(new_password), replacement, user_id, old_hash))
    else:
        cursor = conn.execute("UPDATE users SET password_hash=? WHERE id=? AND security_answer_hash=?",
                              (_hash_password(new_password), user_id, old_hash))
    if cursor.rowcount != 1:
        conn.rollback()
        conn.close()
        return {"ok": False, "msg": "security_answer_changed"}
    conn.commit()
    conn.close()
    delete_all_session_tokens(user_id)
    return {"ok": True}


def generate_backup_codes(user_id, num_codes=5):
    """Generate backup codes untuk user, simpan hash-nya."""
    conn = get_conn()
    # Hapus kode lama yang belum dipakai
    conn.execute("DELETE FROM backup_codes WHERE user_id=? AND is_used=0", (user_id,))
    codes = []
    for _ in range(num_codes):
        # Generate kode 8 karakter alfanumerik
        raw_code = secrets.token_hex(4).upper()  # 8 karakter
        code_hash = hashlib.sha256(raw_code.encode()).hexdigest()
        conn.execute("INSERT INTO backup_codes(user_id, code_hash) VALUES(?,?)", (user_id, code_hash))
        codes.append(raw_code)
    conn.commit()
    conn.close()
    return codes  # kembalikan kode asli (hanya sekali ini, untuk ditampilkan ke user)

def get_user_backup_codes(user_id, only_unused=True):
    """Ambil daftar backup codes (hash) user."""
    conn = get_conn()
    if only_unused:
        rows = conn.execute("SELECT id, code_hash FROM backup_codes WHERE user_id=? AND is_used=0", (user_id,)).fetchall()
    else:
        rows = conn.execute("SELECT id, code_hash, is_used FROM backup_codes WHERE user_id=?", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def verify_backup_code(user_id, raw_code):
    """Cek apakah kode cadangan valid dan belum dipakai."""
    code_hash = hashlib.sha256(raw_code.upper().strip().encode()).hexdigest()
    conn = get_conn()
    row = conn.execute("SELECT id FROM backup_codes WHERE user_id=? AND code_hash=? AND is_used=0", (user_id, code_hash)).fetchone()
    if row:
        # Tandai sebagai terpakai
        conn.execute("UPDATE backup_codes SET is_used=1 WHERE id=?", (row["id"],))
        conn.commit()
        conn.close()
        return True
    conn.close()
    return False

def reset_password_with_backup_code(user_id, new_password):
    """Reset password setelah verifikasi backup code (fungsi terpisah agar aman)."""
    conn = get_conn()
    ok_pw, key = validate_password_strength(new_password)
    if not ok_pw:
        return {"ok": False, "msg": tr_db(user_id=user_id, key=key)}
    conn.execute("UPDATE users SET password_hash=? WHERE id=?", (_hash_password(new_password), user_id))
    conn.commit()
    conn.close()
    delete_all_session_tokens(user_id)
    return {"ok": True}

def regenerate_backup_codes(user_id):
    """Generate ulang semua backup codes (menghapus yang lama)."""
    return generate_backup_codes(user_id, num_codes=5)


# --- Economy CRUD --- #
# ============================================================
# CATATAN HUTANG (PIUTANG) — orang lain berhutang KE user.
# Membuat catatan → otomatis tercatat EXPENSE (uang keluar);
# saat ditandai lunas → otomatis tercatat INCOME (uang kembali).
# ============================================================

def add_debt_note(user_id, person_name, amount_idr, date_str=None, notes=''):
    """Buat catatan hutang orang lain + catat nominal sebagai expense."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    name = (person_name or "").strip()
    if not name:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="debnote_person_empty")}
    try:
        amt = float(amount_idr)
    except (TypeError, ValueError):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="msg_invalid_amount")}
    if amt <= 0:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="msg_invalid_amount")}
    if not date_str:
        date_str = date.today().isoformat()
    else:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="economy_debt_date_invalid")}

    # 1) Catat expense lebih dulu (uang keluar ke peminjam)
    cat = tr_db(user_id=user_id, key="economy_debnote_category")
    exp_name = tr_db(user_id=user_id, key="economy_debnote_expense_name", name=name)
    r = add_economy_item(user_id, exp_name, "📤", "expense", amt, cat, date_str, notes)
    if not r.get("ok"):
        return {"ok": False, "msg": r.get("msg", tr_db(user_id=user_id, key="msg_invalid_amount"))}

    # 2) Simpan catatan dengan tautan ke entri expense
    conn = get_conn()
    cur = conn.execute("""
        INSERT INTO debt_notes(user_id, person_name, amount, date, notes, status, expense_item_id, created_at)
        VALUES(?,?,?,?,?,'unpaid',?,?)
    """, (user_id, name, amt, date_str, notes, r["id"], local_now().isoformat()))
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "id": new_id}


def get_debt_notes(user_id, status=None):
    """Daftar catatan hutang: yang belum lunas di atas, lalu tanggal terbaru."""
    conn = get_conn()
    q = "SELECT * FROM debt_notes WHERE user_id=?"
    params = [user_id]
    if status in ("unpaid", "paid"):
        q += " AND status=?"
        params.append(status)
    q += " ORDER BY CASE status WHEN 'unpaid' THEN 0 ELSE 1 END, date DESC, id DESC"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_total_unpaid_debt_notes(user_id):
    """Total nominal yang belum dilunasi orang lain ke user (IDR)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS t FROM debt_notes WHERE user_id=? AND status='unpaid'",
        (user_id,)
    ).fetchone()
    conn.close()
    return row["t"]


def settle_debt_note(user_id, note_id):
    """Tandai lunas + catat nominal sebagai INCOME (uang kembali ke user)."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM debt_notes WHERE id=? AND user_id=?", (note_id, user_id)
    ).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="debnote_not_found")}
    if row["status"] == "paid":
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="debnote_already_paid")}
    row = dict(row)
    conn.close()

    # Catat income (pelunasan = uang masuk kembali)
    cat = tr_db(user_id=user_id, key="economy_debnote_category")
    inc_name = tr_db(user_id=user_id, key="economy_debnote_income_name", name=row["person_name"])
    r = add_economy_item(user_id, inc_name, "📥", "income", row["amount"], cat,
                         date.today().isoformat(), row["notes"])
    if not r.get("ok"):
        return {"ok": False, "msg": r.get("msg", tr_db(user_id=user_id, key="msg_invalid_amount"))}

    conn = get_conn()
    conn.execute(
        "UPDATE debt_notes SET status='paid', paid_at=?, income_item_id=? WHERE id=?",
        (local_now().isoformat(), r["id"], note_id)
    )
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key="debnote_settled", name=row["person_name"])}


def delete_debt_note(user_id, note_id):
    """Hapus catatan hutang BESERTA entri ekonomi terkait (expense/income)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT expense_item_id, income_item_id FROM debt_notes WHERE id=? AND user_id=?",
        (note_id, user_id)
    ).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="debnote_not_found")}
    linked_ids = [row["expense_item_id"], row["income_item_id"]]
    conn.execute("DELETE FROM debt_notes WHERE id=? AND user_id=?", (note_id, user_id))
    for eid in linked_ids:
        if eid:
            conn.execute("DELETE FROM economy_items WHERE id=? AND user_id=?", (eid, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}


def get_economy_items(user_id, type_filter=None, category_filter=None, search=None):
    """Ambil semua item ekonomi user, dengan filter opsional."""
    conn = get_conn()
    query = "SELECT * FROM economy_items WHERE user_id = ?"
    params = [user_id]
    if type_filter and type_filter in ('income', 'expense'):
        query += " AND type = ?"
        params.append(type_filter)
    if category_filter and category_filter != 'all':
        query += " AND category = ?"
        params.append(category_filter)
    if search:
        query += " AND name LIKE ?"
        params.append(f'%{search}%')
    query += " ORDER BY sort_order, date DESC, created_at DESC"   # sort_order utama
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def add_economy_item(user_id, name, icon, type_, amount, category, date_str, notes='', folder_id=None):
    """Tambah pemasukan/pengeluaran."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Item baru tampil PALING ATAS (terbaru → terlama) per folder (termasuk NULL).
    # sort_order ASC = posisi teratas, jadi item baru mengambil min-1.
    if folder_id is None:
        min_order = conn.execute(
            "SELECT COALESCE(MIN(sort_order), 1) FROM economy_items WHERE user_id=? AND folder_id IS NULL",
            (user_id,)
        ).fetchone()[0]
    else:
        min_order = conn.execute(
            "SELECT COALESCE(MIN(sort_order), 1) FROM economy_items WHERE user_id=? AND folder_id=?",
            (user_id, folder_id)
        ).fetchone()[0]
    new_order = min_order - 1

    cur = conn.execute("""
        INSERT INTO economy_items(user_id, name, icon, type, amount, category, date, notes, folder_id, sort_order, updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?, datetime('now'))
    """, (user_id, name, icon, type_, amount, category, date_str, notes, folder_id, new_order))
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "id": new_id}

def update_economy_item(item_id, user_id, **kwargs):
    """Update item ekonomi (nama, icon, type, amount, category, date, notes, folder_id)."""
    if not kwargs:
        return
    kwargs['updated_at'] = 'datetime("now")'  # special case
    fields = []
    values = []
    for k, v in kwargs.items():
        if k == 'updated_at':
            fields.append("updated_at = datetime('now')")
        else:
            fields.append(f"{k} = ?")
            values.append(v)
    values.append(item_id)
    values.append(user_id)
    query = f"UPDATE economy_items SET {', '.join(fields)} WHERE id = ? AND user_id = ?"
    conn = get_conn()
    conn.execute(query, values)
    conn.commit()
    conn.close()

def delete_economy_item(user_id, item_id):
    conn = get_conn()
    conn.execute("DELETE FROM economy_items WHERE id = ? AND user_id = ?", (item_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def add_budget(user_id, category, amount, month="", notes=""):
    """Tambah/ plung anggaran: kategori sama + bulan sama = update jumlah (idempoten)."""
    category = (category or "").strip()[:64] or "*"
    month = (month or "").strip()[:7]
    if month and (len(month) != 7 or month[4] != "-" or not month.replace("-", "").isdigit()):
        month = ""
    try:
        amount = max(0.0, float(amount or 0))
    except (TypeError, ValueError):
        amount = 0.0
    notes = (notes or "").strip()[:500]
    conn = get_conn()
    row = conn.execute(
        "SELECT id FROM economy_budgets WHERE user_id=? AND category=? COLLATE NOCASE AND month=?",
        (user_id, category, month)).fetchone()
    if row:
        conn.execute("UPDATE economy_budgets SET amount=?, notes=?, updated_at=datetime('now') WHERE id=?",
                     (amount, notes, row["id"] if isinstance(row, dict) else row[0]))
        bid = row["id"] if isinstance(row, dict) else row[0]
    else:
        cur = conn.execute("INSERT INTO economy_budgets(user_id, category, month, amount, notes) VALUES(?,?,?,?,?)",
                           (user_id, category, month, amount, notes))
        bid = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "id": bid}

def get_budgets(user_id, month):
    """Anggaran + realisasi pengeluaran bulan YYYY-MM (berulang '' selalu ikut)."""
    month = (month or "")[:7]
    conn = get_conn()
    rows = conn.execute("SELECT * FROM economy_budgets WHERE user_id=? AND month IN ('', ?) ORDER BY category",
                        (user_id, month)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d["category"] == "*":
            spent = conn.execute("SELECT COALESCE(SUM(amount),0) FROM economy_items "
                                 "WHERE user_id=? AND type='expense' AND substr(date,1,7)=?",
                                 (user_id, month)).fetchone()[0]
        else:
            spent = conn.execute("SELECT COALESCE(SUM(amount),0) FROM economy_items "
                                 "WHERE user_id=? AND type='expense' AND substr(date,1,7)=? "
                                 "AND category=? COLLATE NOCASE",
                                 (user_id, month, d["category"])).fetchone()[0]
        spent = float(spent or 0)
        amt = float(d["amount"] or 0)
        d["spent"] = spent
        d["remaining"] = amt - spent
        d["pct"] = (spent / amt * 100.0) if amt > 0 else (100.0 if spent > 0 else 0.0)
        out.append(d)
    conn.close()
    return out

@retry_on_lock
def update_budget(budget_id, user_id, **kwargs):
    """Update parsial: hanya field yg dikirim yg berubah (None = biarkan)."""
    sets, vals = [], []
    if kwargs.get("category") is not None:
        sets.append("category=?")
        vals.append((kwargs.get("category") or "").strip()[:64] or "*")
    if kwargs.get("amount") is not None:
        try:
            sets.append("amount=?")
            vals.append(max(0.0, float(kwargs.get("amount"))))
        except (TypeError, ValueError):
            sets.pop()
    if kwargs.get("notes") is not None:
        sets.append("notes=?")
        vals.append((kwargs.get("notes") or "").strip()[:500])
    if not sets:
        return {"ok": True}
    conn = get_conn()
    try:
        conn.execute("UPDATE economy_budgets SET " + ", ".join(sets) + " WHERE id=? AND user_id=?",
                     (*vals, budget_id, user_id))
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        conn.close()
    return {"ok": True}

@retry_on_lock
def delete_budget(user_id, budget_id):
    conn = get_conn()
    conn.execute("DELETE FROM economy_budgets WHERE id=? AND user_id=?", (budget_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}

def duplicate_economy_item(user_id, item_id):
    """Duplikasi item ekonomi (tanpa folder_id biar user pilih sendiri)."""
    conn = get_conn()
    original = conn.execute("SELECT * FROM economy_items WHERE id = ? AND user_id = ?", (item_id, user_id)).fetchone()
    if not original:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_redeem_item_fail")}
    d = dict(original)
    d.pop('id')
    d.pop('created_at')
    d.pop('updated_at')
    d['name'] = d['name']  # biarkan sama, user bisa edit nanti
    d['folder_id'] = None
    conn.execute("""
        INSERT INTO economy_items(user_id, name, icon, type, amount, category, date, notes, folder_id)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, (d['user_id'], d['name'], d['icon'], d['type'], d['amount'], d['category'], d['date'], d['notes'], d['folder_id']))
    conn.commit()
    conn.close()
    return {"ok": True}

def get_economy_summary(user_id, year=None, month=None):
    """Ringkasan pemasukan, pengeluaran, saldo per bulan.
       Jika year/month None, ambil bulan berjalan berdasarkan date item.
    """
    conn = get_conn()
    # Ambil data semua item
    rows = conn.execute("SELECT type, amount FROM economy_items WHERE user_id = ?", (user_id,)).fetchall()
    conn.close()
    total_income = sum(r['amount'] for r in rows if r['type'] == 'income')
    total_expense = sum(r['amount'] for r in rows if r['type'] == 'expense')
    balance = total_income - total_expense
    return {
        'total_income': total_income,
        'total_expense': total_expense,
        'balance': balance,
    }

def get_economy_count(user_id):
    """Ambil jumlah total transaksi ekonomi user."""
    conn = get_conn()
    row = conn.execute("SELECT COUNT(*) as cnt FROM economy_items WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    return row['cnt'] if row else 0

def get_economy_weekly(user_id):
    """Return list of daily income/expense for last 7 days."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT date(date) as day,
               SUM(CASE WHEN type='income' THEN amount ELSE 0 END) as income,
               SUM(CASE WHEN type='expense' THEN amount ELSE 0 END) as expense
        FROM economy_items
        WHERE user_id = ? AND date >= date('now', '-6 days')
        GROUP BY date(date)
        ORDER BY day
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_economy_daily_totals(user_id, date_str):
    """Total income/expense/net untuk SATU tanggal (kolom date, format ISO).
    Dipakai kartu harian di tab Harian halaman Economy."""
    conn = get_conn()
    row = conn.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN type='income' THEN amount END), 0) AS income,
            COALESCE(SUM(CASE WHEN type='expense' THEN amount END), 0) AS expense
        FROM economy_items
        WHERE user_id = ? AND date = ?
    """, (user_id, date_str)).fetchone()
    conn.close()
    inc, exp = row["income"], row["expense"]
    return {"income": inc, "expense": exp, "net": inc - exp}


def get_economy_balance_until(user_id, date_str):
    """Saldo kumulatif (income - expense) untuk SEMUA transaksi s.d. akhir
    tanggal date_str — 'saldo per hari itu', melengkapi saldo all-time."""
    conn = get_conn()
    row = conn.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN type='income' THEN amount END), 0) AS income,
            COALESCE(SUM(CASE WHEN type='expense' THEN amount END), 0) AS expense
        FROM economy_items
        WHERE user_id = ? AND date <= ?
    """, (user_id, date_str)).fetchone()
    conn.close()
    return row["income"] - row["expense"]


def get_economy_items_by_date(user_id, date_str):
    """Item ekonomi pada satu tanggal — urutan terbaru di atas (konsisten
    dengan urutan tab Semua)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM economy_items
        WHERE user_id = ? AND date = ?
        ORDER BY sort_order, created_at DESC, id DESC
    """, (user_id, date_str)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_economy_daily_series(user_id, end_date=None, days=7):
    """Deret harian untuk chart: [{date, income, expense}] sebanyak `days`
    hari BERURUTAN berakhir di end_date (default: hari ini). Hari tanpa
    transaksi tetap muncul dengan nilai 0 supaya chart tidak bolong."""
    end_d = date.fromisoformat(end_date) if end_date else date.today()
    start_d = end_d - timedelta(days=days - 1)
    conn = get_conn()
    rows = conn.execute("""
        SELECT date,
               COALESCE(SUM(CASE WHEN type='income' THEN amount END), 0) AS income,
               COALESCE(SUM(CASE WHEN type='expense' THEN amount END), 0) AS expense
        FROM economy_items
        WHERE user_id = ? AND date BETWEEN ? AND ?
        GROUP BY date
    """, (user_id, start_d.isoformat(), end_d.isoformat())).fetchall()
    conn.close()
    by_date = {r["date"]: (r["income"], r["expense"]) for r in rows}
    out = []
    for i in range(days):
        d = (start_d + timedelta(days=i)).isoformat()
        inc, exp = by_date.get(d, (0, 0))
        out.append({"date": d, "income": inc, "expense": exp})
    return out


def get_economy_categories(user_id):
    """Ambil daftar kategori unik yang pernah dipakai user."""
    conn = get_conn()
    rows = conn.execute("SELECT DISTINCT category FROM economy_items WHERE user_id = ? ORDER BY category", (user_id,)).fetchall()
    conn.close()
    return [r['category'] for r in rows]


def get_full_export_data(user_id):
    """Ambil semua data user untuk keperluan ekspor."""
    user = get_user(user_id)
    stats = get_stats(user_id)
    sport_stats = get_sport_stats(user_id)
    eco_summary = get_economy_summary(user_id)
    eco_weekly = get_economy_weekly(user_id)
    habits = get_habits(user_id)
    dailies = get_dailies(user_id)
    todos = get_todos(user_id)
    sport_activities = get_sport_activities(user_id)
    economy_items = get_economy_items(user_id)
    health_summary = get_health_summary(user_id, days=30)
    health_logs = get_health_logs(user_id, days=30)
    return {
        "user": user,
        "stats": stats,
        "sport_stats": sport_stats,
        "eco_summary": eco_summary,
        "eco_weekly": eco_weekly,
        "habits": habits,
        "dailies": dailies,
        "todos": todos,
        "sport_activities": sport_activities,
        "economy_items": economy_items,
        "health_summary": health_summary,
        "health_logs": health_logs,
    }


# ========== DEBT FUNCTIONS ==========
@retry_on_lock
def add_debt(user_id, name, amount, due_date=None, notes=''):
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO debts(user_id, name, amount, due_date, notes) VALUES(?,?,?,?,?)",
            (user_id, name, amount, due_date, notes))
        debt_id = cur.lastrowid
        conn.commit()
        return {"ok": True, "debt_id": debt_id}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def get_debts(user_id, include_paid=False):
    conn = get_conn()
    if include_paid:
        rows = conn.execute("""
            SELECT *, 
                CASE 
                    WHEN due_date IS NOT NULL AND due_date < date('now') THEN 1 
                    ELSE 0 
                END as is_overdue
            FROM debts 
            WHERE user_id=?
            ORDER BY is_paid ASC, due_date ASC, created_at DESC
        """, (user_id,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM debts WHERE user_id=? AND is_paid=0 ORDER BY due_date ASC, created_at DESC",
            (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

# ========== SAVINGS FUNCTIONS ==========
@retry_on_lock
def add_saving(user_id, name, icon, target_amount, current_amount, target_date, notes):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        cur = conn.execute("""
            INSERT INTO savings(user_id, name, icon, target_amount, current_amount, target_date, notes)
            VALUES(?,?,?,?,?,?,?)
        """, (user_id, name, icon, target_amount, current_amount, target_date, notes))
        saving_id = cur.lastrowid
        conn.commit()
        return {"ok": True, "saving_id": saving_id}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def get_savings(user_id):
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM savings 
        WHERE user_id=?
        ORDER BY target_date ASC, created_at DESC
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def update_saving(saving_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(
        f"UPDATE savings SET {fields}, updated_at=datetime('now') WHERE id=? AND user_id=?",
        list(kwargs.values()) + [saving_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def delete_saving(saving_id, user_id):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn = get_conn()
    conn.execute("DELETE FROM savings WHERE id=? AND user_id=?", (saving_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def add_to_saving(saving_id, user_id, amount):
    """Tambahkan dana ke tabungan (update current_amount)"""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        cur = conn.execute("SELECT current_amount FROM savings WHERE id=? AND user_id=?", (saving_id, user_id))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "msg": "Tabungan tidak ditemukan"}
        new_amount = row["current_amount"] + amount
        conn.execute("UPDATE savings SET current_amount=? WHERE id=?", (new_amount, saving_id))
        conn.commit()
        return {"ok": True, "new_amount": new_amount}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def withdraw_from_saving(saving_id, user_id, amount):
    """Kurangi current_amount tabungan, return new amount"""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        cur = conn.execute("SELECT current_amount FROM savings WHERE id=? AND user_id=?", (saving_id, user_id))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "msg": "Tabungan tidak ditemukan"}
        if row["current_amount"] < amount:
            return {"ok": False, "msg": "Saldo tabungan tidak cukup"}
        new_amount = row["current_amount"] - amount
        conn.execute("UPDATE savings SET current_amount=? WHERE id=?", (new_amount, saving_id))
        conn.commit()
        return {"ok": True, "new_amount": new_amount}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def update_debt(debt_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(
        f"UPDATE debts SET {fields} WHERE id=? AND user_id=?",
        list(kwargs.values()) + [debt_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def delete_debt(debt_id, user_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("DELETE FROM debts WHERE id=? AND user_id=?", (debt_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def mark_debt_paid(debt_id, user_id):
    """
    Tandai hutang sebagai lunas, kurangi saldo ekonomi (pemasukan - pengeluaran),
    buat transaksi expense otomatis, TIDAK mempengaruhi gold.
    """
    # Step 1: Ambil data hutang
    conn = get_conn()
    debt = conn.execute("SELECT * FROM debts WHERE id=? AND user_id=? AND is_paid=0", (debt_id, user_id)).fetchone()
    if not debt:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_debt_not_found")}
    debt = dict(debt)
    conn.close()

    # Step 2: Hitung saldo ekonomi saat ini (total pemasukan - total pengeluaran)
    eco_items = get_economy_items(user_id)
    total_income = sum(i['amount'] for i in eco_items if i['type'] == 'income')
    total_expense = sum(i['amount'] for i in eco_items if i['type'] == 'expense')
    current_balance = total_income - total_expense

    # Step 3: Validasi kecukupan saldo
    if current_balance < debt['amount']:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_debt_insufficient_balance", balance=current_balance)}

    # Step 4: Buat transaksi expense otomatis
    from datetime import date
    today = date.today().isoformat()
    expense_name = f"PELUNASAN HUTANG: {debt['name']}"
    add_economy_item(
        user_id,
        name=expense_name,
        icon="💸",
        type_="expense",
        amount=debt["amount"],
        category="Hutang",
        date_str=today,
        notes=f"Pelunasan hutang {debt['name']} (ID hutang {debt_id})"
    )

    # Step 5: Catat activity log (opsional)
    log_activity(user_id, "debt_paid", tr_db(user_id=user_id, key="log_debt_paid", name=debt['name'], amount=debt['amount']), 0, 0)

    # Step 6: Tandai hutang sebagai lunas
    conn2 = get_conn()
    conn2.execute(
        "UPDATE debts SET is_paid=1, paid_at=? WHERE id=?",
        (datetime.now().isoformat(), debt_id))
    conn2.commit()
    conn2.close()

    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_debt_paid", name=debt['name'], amount=debt['amount'])}

def apply_late_debt_penalty(user_id, debt_id, days_late):
    """Terapkan penalti untuk hutang yang terlambat >3 hari.
       Penalti = 10 * (level/5) gold, minimal 10, maksimal 100.
       Penalti hanya diterapkan sekali per hutang.
       Mengembalikan dict dengan jumlah gold yang hilang.
    """
    conn = get_conn()
    try:
        # Cek hutang
        debt = conn.execute(
            "SELECT is_paid, penalty_applied, name FROM debts WHERE id=? AND user_id=?",
            (debt_id, user_id)
        ).fetchone()
        if not debt or debt["is_paid"] == 1 or debt.get("penalty_applied", 0) == 1:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_debt_penalty_already")}
        
        # Ambil data user dari koneksi yang sama
        u = conn.execute("SELECT id, gold, level FROM users WHERE id=?", (user_id,)).fetchone()
        if not u:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_debt_penalty_user_not_found")}
        
        level = u["level"]
        penalty = max(10, min(100, int(10 * (level / 5))))
        current_gold = u["gold"]
        new_gold = max(0, current_gold - penalty)
        
        # Update gold user dan tandai hutang (pakai koneksi yang sama)
        conn.execute("UPDATE users SET gold=? WHERE id=?", (new_gold, user_id))
        conn.execute("UPDATE debts SET penalty_applied=1, penalty_amount=? WHERE id=?", (penalty, debt_id))
        conn.commit()
    finally:
        conn.close()
    
    # Notifikasi & log (koneksi terpisah, setelah conn ditutup)
    log_activity(user_id, "debt_penalty", tr_db(user_id=user_id, key="log_debt_penalty", gold=penalty), 0, -penalty)
    add_notification(user_id, tr_db(user_id=user_id, key="db_debt_penalty_notif", name=debt['name'], days=days_late, gold=penalty), "danger")
    
    return {"ok": True, "gold_lost": penalty}

def get_overdue_debts_count(user_id):
    conn = get_conn()
    row = conn.execute("""
        SELECT COUNT(*) as cnt FROM debts 
        WHERE user_id=? AND is_paid=0 
        AND due_date IS NOT NULL AND due_date < date('now')
    """, (user_id,)).fetchone()
    conn.close()
    return row["cnt"] if row else 0

def get_total_unpaid_debt(user_id):
    conn = get_conn()
    row = conn.execute("SELECT COALESCE(SUM(amount),0) as total FROM debts WHERE user_id=? AND is_paid=0", (user_id,)).fetchone()
    conn.close()
    return row["total"] if row else 0.0


# ========== FOOD & NUTRITION TRACKER ==========

@retry_on_lock
def get_food_items(user_id, include_default=True):
    """Ambil semua makanan (default + custom milik user)."""
    conn = get_conn()
    if include_default:
        rows = conn.execute("""
            SELECT * FROM food_items 
            WHERE is_custom=0 OR (is_custom=1 AND user_id=?)
            ORDER BY name
        """, (user_id,)).fetchall()
    else:
        rows = conn.execute("""
            SELECT * FROM food_items 
            WHERE user_id=? AND is_custom=1
            ORDER BY name
        """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def add_custom_food(user_id, name, icon, calories, protein, carbs, fat):
    """Tambah makanan custom user."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    cur = conn.execute("""
        INSERT INTO food_items(user_id, name, icon, calories, protein, carbs, fat, is_custom)
        VALUES(?,?,?,?,?,?,?,1)
    """, (user_id, name, icon, calories, protein, carbs, fat))
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "id": new_id}

@retry_on_lock
def delete_food_item(user_id, food_id):
    """Hapus makanan custom (hanya milik sendiri)."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("DELETE FROM food_items WHERE id=? AND user_id=? AND is_custom=1", (food_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def log_food(user_id, food_id, serving, meal_type, log_date, notes=""):
    """Catat konsumsi makanan."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    food = conn.execute("SELECT calories, protein, carbs, fat FROM food_items WHERE id=?", (food_id,)).fetchone()
    if not food:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_food_not_found")}
    calories = food["calories"] * serving
    protein = food["protein"] * serving
    carbs = food["carbs"] * serving
    fat = food["fat"] * serving
    conn.execute("""
        INSERT INTO food_logs(user_id, food_id, serving, calories, protein, carbs, fat, meal_type, log_date, notes)
        VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (user_id, food_id, serving, calories, protein, carbs, fat, meal_type, log_date, notes))
    conn.commit()
    conn.close()
    update_daily_net_calories(user_id, log_date)
    return {"ok": True, "calories": calories, "protein": protein, "carbs": carbs, "fat": fat}

@retry_on_lock
def get_food_logs(user_id, log_date=None):
    """Ambil catatan makanan untuk tanggal tertentu (default: hari ini)."""
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    conn = get_conn()
    rows = conn.execute("""
        SELECT fl.*, fi.name, fi.icon 
        FROM food_logs fl
        JOIN food_items fi ON fl.food_id = fi.id
        WHERE fl.user_id=? AND fl.log_date=?
        ORDER BY fl.meal_type, fl.created_at
    """, (user_id, log_date)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def delete_food_log(user_id, log_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    row = conn.execute("SELECT log_date FROM food_logs WHERE id=? AND user_id=?", (log_id, user_id)).fetchone()
    if not row:
        conn.close()
        return
    log_date = row["log_date"]
    conn.execute("DELETE FROM food_logs WHERE id=? AND user_id=?", (log_id, user_id))
    conn.commit()
    conn.close()
    update_daily_net_calories(user_id, log_date)

@retry_on_lock
def get_nutrition_summary(user_id, log_date=None):
    """Hitung total kalori, protein, carbs, fat untuk suatu tanggal."""
    logs = get_food_logs(user_id, log_date)
    # Jika get_food_logs mengembalikan dict error (akun terkunci)
    if isinstance(logs, dict) and logs.get("ok") is False:
        return {"calories": 0, "protein": 0, "carbs": 0, "fat": 0}
    # Jika logs bukan list (misal None atau tipe lain), amankan juga
    if not isinstance(logs, list):
        return {"calories": 0, "protein": 0, "carbs": 0, "fat": 0}
    total = {"calories": 0, "protein": 0, "carbs": 0, "fat": 0}
    for log in logs:
        total["calories"] += log["calories"]
        total["protein"] += log["protein"]
        total["carbs"] += log["carbs"]
        total["fat"] += log["fat"]
    return total

@retry_on_lock
def get_nutrition_goals(user_id):
    """Ambil target nutrisi harian user."""
    conn = get_conn()
    row = conn.execute("SELECT * FROM user_nutrition_goals WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    if row:
        return dict(row)
    # Default goals
    return {"user_id": user_id, "daily_calories": 2000, "daily_protein": 50, 
            "daily_carbs": 250, "daily_fat": 70}

@retry_on_lock
def update_nutrition_goals(user_id, calories, protein, carbs, fat):
    """Update target nutrisi harian."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("""
        INSERT OR REPLACE INTO user_nutrition_goals(user_id, daily_calories, daily_protein, daily_carbs, daily_fat, updated_at)
        VALUES(?,?,?,?,?,datetime('now'))
    """, (user_id, calories, protein, carbs, fat))
    conn.commit()
    conn.close()
    return {"ok": True}

@retry_on_lock
def get_health_goals(user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM user_health_goals WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    if row:
        return dict(row)
    return {"user_id": user_id, "daily_steps": 10000, "daily_sleep_hours": 7.0, "height_cm": 170, "weight_kg": 70}


@retry_on_lock
def update_health_goals(user_id, daily_steps, daily_sleep_hours, height_cm=None, weight_kg=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    current = get_health_goals(user_id)
    height_cm = height_cm if height_cm is not None else current.get("height_cm", 170)
    weight_kg = weight_kg if weight_kg is not None else current.get("weight_kg", 70)
    # FIX: sebelumnya INSERT OR REPLACE menghapus baris lalu insert baru -> kolom
    # age/gender/activity_factor ikut ter-reset ke default (umur balik ke 25).
    # Sekarang UPDATE in-place agar data BMI/profil tidak hilang.
    conn.execute("""
        INSERT INTO user_health_goals(user_id, daily_steps, daily_sleep_hours, height_cm, weight_kg, updated_at)
        VALUES(?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET
            daily_steps=excluded.daily_steps,
            daily_sleep_hours=excluded.daily_sleep_hours,
            height_cm=excluded.height_cm,
            weight_kg=excluded.weight_kg,
            updated_at=excluded.updated_at
    """, (user_id, daily_steps, daily_sleep_hours, height_cm, weight_kg))
    conn.commit()
    conn.close()
    return {"ok": True}

@retry_on_lock
def check_daily_nutrition_bonus(user_id, log_date=None):
    """Jika user mencapai minimal 90% target kalori, beri bonus XP 50 dan Gold 10 (sekali sehari)."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    
    # Step 1: Cek apakah sudah dapat bonus hari ini, lalu TUTUP koneksi
    conn = get_conn()
    try:
        existing = conn.execute(
            "SELECT id FROM food_achievements WHERE user_id=? AND achievement_date=? AND bonus_claimed=1",
            (user_id, log_date)
        ).fetchone()
    finally:
        conn.close()
    
    if existing:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_nutrition_bonus_claimed")}
    
    # Step 2: Ambil data nutrisi dan target (koneksi terpisah via fungsi masing-masing)
    summary = get_nutrition_summary(user_id, log_date)
    goals = get_nutrition_goals(user_id)
    if goals["daily_calories"] == 0:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_nutrition_goal_not_set")}
    
    percent = (summary["calories"] / goals["daily_calories"]) * 100
    if percent >= 90:
        xp_bonus = 50
        gold_bonus = 10
        # Step 3: Update user (via update_user yang sudah punya koneksi sendiri)
        user = get_user(user_id)
        new_xp = user["xp"] + xp_bonus
        new_gold = user["gold"] + gold_bonus
        new_lvl = user["level"]
        leveled = False
        needed = new_lvl * 150
        while new_xp >= needed:
            new_xp -= needed
            new_lvl += 1
            leveled = True
            needed = new_lvl * 150
        update_user(user_id, xp=new_xp, level=new_lvl, gold=new_gold,
                    total_xp_earned=user.get("total_xp_earned",0) + xp_bonus,
                    total_gold_earned=user.get("total_gold_earned",0.0) + gold_bonus)
        check_achievements(user_id, "calorie_goal", 1)
        # Step 4: Tandai sudah klaim (koneksi baru setelah semua write selesai)
        conn2 = get_conn()
        try:
            conn2.execute(
                "INSERT OR IGNORE INTO food_achievements(user_id, achievement_date, bonus_claimed) VALUES(?,?,1)",
                (user_id, log_date)
            )
            conn2.commit()
        finally:
            conn2.close()
        add_notification(user_id, tr_db(user_id=user_id, key="db_nutrition_bonus_notif", xp=xp_bonus, gold=gold_bonus), "success")
        return {"ok": True, "xp_gained": xp_bonus, "gold_gained": gold_bonus, "leveled_up": leveled}
    return {"ok": False, "msg": tr_db(user_id=user_id, key="db_nutrition_goal_not_reached", percent=percent)}

@retry_on_lock
def get_weekly_calories(user_id):
    """Ambil total kalori per hari untuk 7 hari terakhir (termasuk hari ini)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT log_date, SUM(calories) as total_calories
        FROM food_logs
        WHERE user_id=? AND log_date >= date('now', '-6 days')
        GROUP BY log_date
        ORDER BY log_date
    """, (user_id,)).fetchall()
    conn.close()
    # Buat dictionary untuk semua 7 hari
    from datetime import date, timedelta
    result = {}
    today = date.today()
    for i in range(7):
        d = (today - timedelta(days=6-i)).isoformat()
        result[d] = 0
    for row in rows:
        result[row["log_date"]] = row["total_calories"] or 0
    return result

@retry_on_lock
def get_water_goal(user_id):
    conn = get_conn()
    row = conn.execute("SELECT daily_ml FROM user_water_goals WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return row["daily_ml"] if row else 2000

@retry_on_lock
def set_water_goal(user_id, daily_ml):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("""
        INSERT OR REPLACE INTO user_water_goals(user_id, daily_ml, updated_at)
        VALUES(?,?,datetime('now'))
    """, (user_id, daily_ml))
    conn.commit()
    conn.close()

@retry_on_lock
def add_water_log(user_id, amount_ml, log_date=None):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    conn = get_conn()
    from database import local_now
    # Total SEBELUM insert — water_goal hanya terhitung SEKALI saat target
    # baru tercapai hari itu (anti dobel-count di setiap log berikutnya).
    prev_total = get_water_total(user_id, log_date)
    conn.execute("""
        INSERT INTO water_logs(user_id, amount_ml, log_date, created_at)
        VALUES(?,?,?,?)
    """, (user_id, amount_ml, log_date, local_now().isoformat()))
    conn.commit()
    total = get_water_total(user_id, log_date)
    goal = get_water_goal(user_id)
    if prev_total < goal <= total:
        check_achievements(user_id, "water_goal", 1)
    conn.close()

@retry_on_lock
def get_water_total(user_id, log_date=None):
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    conn = get_conn()
    row = conn.execute("SELECT COALESCE(SUM(amount_ml),0) as total FROM water_logs WHERE user_id=? AND log_date=?", (user_id, log_date)).fetchone()
    conn.close()
    return row["total"]

@retry_on_lock
def delete_water_log(user_id, log_id):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn = get_conn()
    conn.execute("DELETE FROM water_logs WHERE id=? AND user_id=?", (log_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def reset_water_today(user_id, log_date=None):
    """Hapus semua water_logs hari ini agar total mulai dari 0 (PyQt reset)."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if log_date is None:
        log_date = date.today().isoformat()
    conn = get_conn()
    conn.execute("DELETE FROM water_logs WHERE user_id=? AND log_date=?", (user_id, log_date))
    conn.commit()
    conn.close()
    return {"ok": True}

@retry_on_lock
def get_water_logs(user_id, log_date=None):
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    conn = get_conn()
    rows = conn.execute("SELECT * FROM water_logs WHERE user_id=? AND log_date=? ORDER BY created_at DESC", (user_id, log_date)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def get_recipes(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM recipes WHERE user_id=? ORDER BY name", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def get_recipe_details(recipe_id):
    conn = get_conn()
    recipe = conn.execute("SELECT * FROM recipes WHERE id=?", (recipe_id,)).fetchone()
    if not recipe:
        conn.close()
        return None
    items = conn.execute("""
        SELECT ri.*, fi.name, fi.icon, fi.calories, fi.protein, fi.carbs, fi.fat
        FROM recipe_items ri
        JOIN food_items fi ON ri.food_id = fi.id
        WHERE ri.recipe_id=?
    """, (recipe_id,)).fetchall()
    conn.close()
    return {"recipe": dict(recipe), "items": [dict(i) for i in items]}

@retry_on_lock
def add_recipe(user_id, name, icon, serving_size, notes, food_items):
    """food_items: list of (food_id, quantity)"""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    cur = conn.execute("""
        INSERT INTO recipes(user_id, name, icon, serving_size, notes)
        VALUES(?,?,?,?,?)
    """, (user_id, name, icon, serving_size, notes))
    recipe_id = cur.lastrowid
    for food_id, qty in food_items:
        conn.execute("INSERT INTO recipe_items(recipe_id, food_id, quantity) VALUES(?,?,?)",
                     (recipe_id, food_id, qty))
    conn.commit()
    conn.close()
    return {"ok": True, "recipe_id": recipe_id}

@retry_on_lock
def delete_recipe(user_id, recipe_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("DELETE FROM recipes WHERE id=? AND user_id=?", (recipe_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def log_recipe(user_id, recipe_id, serving_multiplier, meal_type, log_date, notes=""):
    """Catat seluruh bahan resep ke food_logs sekaligus."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    details = get_recipe_details(recipe_id)
    if not details:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_recipe_not_found")}
    total_cal = 0
    total_pro = 0
    total_carb = 0
    total_fat = 0
    for item in details["items"]:
        qty = item["quantity"] * serving_multiplier
        total_cal += item["calories"] * qty
        total_pro += item["protein"] * qty
        total_carb += item["carbs"] * qty
        total_fat += item["fat"] * qty
    conn = get_conn()
    for item in details["items"]:
        qty = item["quantity"] * serving_multiplier
        conn.execute("""
            INSERT INTO food_logs(user_id, food_id, serving, calories, protein, carbs, fat, meal_type, log_date, notes)
            VALUES(?,?,?,?,?,?,?,?,?,?)
        """, (user_id, item["food_id"], qty, item["calories"]*qty, item["protein"]*qty, item["carbs"]*qty, item["fat"]*qty, meal_type, log_date, notes))
    conn.commit()
    conn.close()
    return {"ok": True, "calories": total_cal, "protein": total_pro, "carbs": total_carb, "fat": total_fat}

@retry_on_lock
def update_sport_calories(activity_id, user_id, calories_burned, duration_minutes):
    """Update data kalori terbakar untuk aktivitas sport."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("""
        UPDATE sport_activities 
        SET calories_burned=?, duration_minutes=?
        WHERE id=? AND user_id=?
    """, (calories_burned, duration_minutes, activity_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def get_total_calories_burned_today(user_id, log_date=None):
    """Total kalori terbakar dari sport hari ini."""
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    conn = get_conn()
    row = conn.execute("""
        SELECT COALESCE(SUM(calories_burned), 0) as total
        FROM sport_activities
        WHERE user_id=? AND done_today=1 AND last_done=?
    """, (user_id, log_date)).fetchone()
    conn.close()
    return row["total"] if row else 0

def get_food_export_data(user_id, days=30):
    """Ambil data nutrisi dan air per hari untuk export (default 30 hari terakhir)."""
    from datetime import date, timedelta
    end_date = date.today()
    start_date = end_date - timedelta(days=days-1)
    data = []
    for i in range(days):
        d = start_date + timedelta(days=i)
        d_str = d.isoformat()
        nutri = get_nutrition_summary(user_id, d_str)
        water = get_water_total(user_id, d_str)
        burned = get_total_calories_burned_today(user_id, d_str)
        data.append({
            "date": d_str,
            "calories": nutri['calories'],
            "protein": nutri['protein'],
            "carbs": nutri['carbs'],
            "fat": nutri['fat'],
            "water_ml": water,
            "calories_burned": burned,
            "net_calories": nutri['calories'] - burned
        })
    return data

def get_food_summary_stats(user_id):
    """Ringkasan statistik nutrisi 30 hari terakhir."""
    from datetime import date, timedelta
    end_date = date.today()
    start_date = end_date - timedelta(days=29)
    total_calories = 0
    total_water = 0
    days_with_data = 0
    for i in range(30):
        d = (start_date + timedelta(days=i)).isoformat()
        nutri = get_nutrition_summary(user_id, d)
        water = get_water_total(user_id, d)
        if nutri['calories'] > 0 or water > 0:
            days_with_data += 1
        total_calories += nutri['calories']
        total_water += water
    return {
        "avg_calories": total_calories / 30,
        "total_calories_30d": total_calories,
        "avg_water": total_water / 30,
        "total_water_30d": total_water,
        "days_tracked": days_with_data
    }

# ========== HEALTH TRACKER (steps, sleep, etc.) ==========
@retry_on_lock
def add_health_log(user_id, log_date, steps=0, sleep_hours=0, water_ml=0, weight_kg=None, resting_hr=0, stress_level="normal", mood="normal", notes="", net_calories=None, height_cm=None):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}

    try:
        # Hitung net_calories jika tidak diberikan
        if net_calories is None:
            food = conn.execute(
                "SELECT COALESCE(SUM(calories),0) as total FROM food_logs WHERE user_id=? AND log_date=?",
                (user_id, log_date)
            ).fetchone()
            total_food = food["total"] if food else 0
            sport = conn.execute(
                "SELECT COALESCE(SUM(calories_burned),0) as total FROM sport_activities "
                "WHERE user_id=? AND done_today=1 AND last_done=?",
                (user_id, log_date)
            ).fetchone()
            total_burned = sport["total"] if sport else 0
            net_calories = total_food - total_burned

        # Cek apakah baris sudah ada
        existing = conn.execute(
            "SELECT id, weight_kg FROM health_logs WHERE user_id=? AND log_date=?",
            (user_id, log_date)
        ).fetchone()

        if existing:
            # Jika weight_kg tidak diberikan (None), gunakan nilai yang sudah ada
            if weight_kg is None:
                weight_kg = existing["weight_kg"] if existing["weight_kg"] is not None else 0.0
            # P52: pertahankan tinggi lama bila tidak dikirim (mirror pola weight).
            if height_cm is None:
                height_cm = existing["height_cm"]
            # Update hanya kolom yang diberikan
            conn.execute("""
                UPDATE health_logs 
                SET steps=?, sleep_hours=?, water_ml=?, weight_kg=?, resting_hr=?, 
                    stress_level=?, mood=?, notes=?, net_calories=?, height_cm=?
                WHERE id=?
            """, (steps, sleep_hours, water_ml, weight_kg, resting_hr, stress_level, mood, notes, net_calories, height_cm, existing["id"]))
        else:
            # Insert baru, default weight_kg 0 jika None
            if weight_kg is None:
                weight_kg = 0.0
            conn.execute("""
                INSERT INTO health_logs(user_id, log_date, steps, sleep_hours, water_ml, weight_kg, resting_hr, stress_level, mood, notes, net_calories, height_cm)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, (user_id, log_date, steps, sleep_hours, water_ml, weight_kg, resting_hr, stress_level, mood, notes, net_calories, height_cm))
        conn.commit()
    finally:
        conn.close()
    # ── Tracking streak kesehatan (achievement Health Tracker / Health Nut) ──
    # Sebelumnya TIDAK ada yang memanggil event "health_streak" → achievement
    # kategori health tidak pernah berprogres. Dihitung dari hari-hari
    # berurutan yang punya log, berakhir di log_date.
    try:
        conn2 = get_conn()
        rows = conn2.execute(
            """SELECT DISTINCT log_date FROM health_logs
               WHERE user_id=? AND log_date<=? ORDER BY log_date DESC""",
            (user_id, log_date)
        ).fetchall()
        conn2.close()
        streak = 0
        expected = date.fromisoformat(log_date)
        for r in rows:
            d = date.fromisoformat(r["log_date"])
            if d == expected:
                streak += 1
                expected -= timedelta(days=1)
            elif d < expected:
                break
        if streak > 0:
            check_achievements(user_id, "health_streak", streak)
    except Exception as e:
        log.error(f"Health streak tracking gagal (non-fatal): {e}")

@retry_on_lock
def get_health_logs(user_id, days=7):
    """Ambil health logs untuk `days` terakhir (termasuk hari ini)"""
    from datetime import date, timedelta
    end_date = date.today()
    start_date = end_date - timedelta(days=days-1)
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM health_logs
        WHERE user_id=? AND log_date BETWEEN ? AND ?
        ORDER BY log_date
    """, (user_id, start_date.isoformat(), end_date.isoformat())).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def update_daily_net_calories(user_id, log_date):
    """Hitung net kalori = total makanan - total kalori terbakar, lalu simpan ke health_logs.
       Hanya perbarui kolom net_calories, tanpa menghapus data lain.
    """
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        # Total kalori dari makanan
        food = conn.execute(
            "SELECT COALESCE(SUM(calories),0) as total FROM food_logs WHERE user_id=? AND log_date=?",
            (user_id, log_date)
        ).fetchone()
        total_food = food["total"] if food else 0

        # Total kalori terbakar dari sport (hanya yang sudah done_today)
        sport = conn.execute(
            "SELECT COALESCE(SUM(calories_burned),0) as total FROM sport_activities "
            "WHERE user_id=? AND done_today=1 AND last_done=?",
            (user_id, log_date)
        ).fetchone()
        total_burned = sport["total"] if sport else 0

        net_cal = total_food - total_burned

        # Cek apakah sudah ada baris untuk tanggal ini
        existing = conn.execute(
            "SELECT id FROM health_logs WHERE user_id=? AND log_date=?",
            (user_id, log_date)
        ).fetchone()

        if existing:
            # UPDATE, hanya kolom net_calories
            conn.execute(
                "UPDATE health_logs SET net_calories=? WHERE id=?",
                (net_cal, existing["id"])
            )
        else:
            # INSERT baru, kolom lain akan bernilai default (0/null)
            conn.execute(
                "INSERT INTO health_logs(user_id, log_date, net_calories) VALUES(?,?,?)",
                (user_id, log_date, net_cal)
            )
        conn.commit()
    finally:
        conn.close()

@retry_on_lock
def get_health_summary(user_id, days=30):
    """Rata-rata health metrics selama `days` hari terakhir, dengan avg water dari water_logs."""
    from datetime import date, timedelta
    start_date = date.today() - timedelta(days=days-1)
    conn = get_conn()

    # 1. Ambil rata-rata steps, sleep, weight, hr dari health_logs
    row = conn.execute("""
        SELECT AVG(steps) as avg_steps,
               AVG(sleep_hours) as avg_sleep,
               AVG(weight_kg) as avg_weight,
               AVG(resting_hr) as avg_hr,
               COUNT(*) as days_recorded
        FROM health_logs
        WHERE user_id=? AND log_date >= ?
    """, (user_id, start_date.isoformat())).fetchone()

    # 2. Ambil rata-rata air per hari dari water_logs (hanya hari yang ada catatan)
    water_row = conn.execute("""
        SELECT AVG(daily_total) as avg_water
        FROM (
            SELECT SUM(amount_ml) as daily_total
            FROM water_logs
            WHERE user_id=? AND log_date >= ?
            GROUP BY log_date
        )
    """, (user_id, start_date.isoformat())).fetchone()
    conn.close()

    avg_water = int(water_row['avg_water'] or 0) if water_row else 0

    if row and row['days_recorded']:
        return {
            'avg_steps': int(row['avg_steps'] or 0),
            'avg_sleep': round(row['avg_sleep'] or 0, 1),
            'avg_water': avg_water,
            'avg_weight': round(row['avg_weight'] or 0, 1),
            'avg_hr': int(row['avg_hr'] or 0),
            'days_recorded': row['days_recorded']
        }
    return {'avg_steps': 0, 'avg_sleep': 0, 'avg_water': 0, 'avg_weight': 0.0, 'avg_hr': 0, 'days_recorded': 0}

# ========== DEBT INSTALLMENT ==========
@retry_on_lock
def pay_debt_installment(debt_id, user_id, amount):
    """
    Membayar sebagian hutang.
    - amount: jumlah yang dibayar (akan dikurangi dari hutang)
    - Membuat transaksi expense di economy_items
    - Jika hutang lunas, tandai is_paid=1
    - Tidak mempengaruhi gold (hanya catatan ekonomi)
    """
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Step 1: Ambil data hutang
    conn = get_conn()
    debt = conn.execute(
        "SELECT id, name, amount, is_paid FROM debts WHERE id=? AND user_id=? AND is_paid=0",
        (debt_id, user_id)
    ).fetchone()
    if not debt:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_debt_not_found")}
    debt = dict(debt)
    conn.close()

    if amount <= 0:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_installment_zero")}
    if amount > debt['amount']:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_installment_exceed", amount=debt['amount'])}

    # Step 2: Catat transaksi expense di economy_items
    from datetime import date
    today = date.today().isoformat()
    expense_name = f"CICILAN HUTANG: {debt['name']} (Rp{amount:.0f})"
    add_economy_item(
        user_id,
        name=expense_name,
        icon="💸",
        type_="expense",
        amount=amount,
        category="Hutang",
        date_str=today,
        notes=f"Cicilan hutang {debt['name']} (ID {debt_id})"
    )

    # Step 3: Update sisa hutang
    remaining = debt['amount'] - amount
    conn2 = get_conn()
    if remaining <= 0.01:
        # Lunas
        conn2.execute(
            "UPDATE debts SET amount=0, is_paid=1, paid_at=? WHERE id=?",
            (datetime.now().isoformat(), debt_id)
        )
    else:
        conn2.execute(
            "UPDATE debts SET amount=? WHERE id=?",
            (remaining, debt_id)
        )
    conn2.commit()
    conn2.close()

    # Step 4: Log aktivitas
    log_activity(user_id, "debt_installment", tr_db(user_id=user_id, key="log_debt_installment", name=debt['name'], amount=amount), 0, 0)

    return {"ok": True, "remaining": remaining, "msg": tr_db(user_id=user_id, key="db_debt_installment", amount=amount, remaining=remaining)}

# ========== ACHIEVEMENT SYSTEM ==========
ACHIEVEMENTS_REBALANCED = [
    # ---- Level ----
    ("Pemula", "Mencapai level 5", "🎯", "level", "level_reach", 5, 150, 75),
    ("Prajurit", "Mencapai level 10", "⚔️", "level", "level_reach", 10, 300, 150),
    ("Ksatria", "Mencapai level 20", "🛡️", "level", "level_reach", 20, 600, 300),
    ("Legenda", "Mencapai level 50", "👑", "level", "level_reach", 50, 2000, 800),

    # ---- Habits ----
    ("Habit Starter", "Selesaikan 10 habit (positif)", "✅", "habit", "habit_complete", 10, 80, 30),
    ("Habit Enthusiast", "Selesaikan 50 habit", "🔥", "habit", "habit_complete", 50, 250, 100),
    ("Habit Master", "Selesaikan 200 habit", "💪", "habit", "habit_complete", 200, 600, 250),
    ("Streak Warrior", "Pertahankan streak habit 7 hari", "⚡", "habit", "habit_streak", 7, 150, 50),
    ("Streak Legend", "Pertahankan streak habit 30 hari", "🏅", "habit", "habit_streak", 30, 600, 200),

    # ---- Dailies ----
    ("Daily Doer", "Selesaikan 20 daily", "📅", "daily", "daily_complete", 20, 100, 40),
    ("Daily Devotee", "Selesaikan 100 daily", "🌟", "daily", "daily_complete", 100, 400, 150),

    # ---- Todos ----
    ("Quest Beginner", "Selesaikan 10 quest", "📜", "todo", "todo_complete", 10, 80, 30),
    ("Quest Champion", "Selesaikan 50 quest", "🏆", "todo", "todo_complete", 50, 300, 100),

    # ---- Sport ----
    ("Sport Rookie", "Kumpulkan 100 sport points", "🏃", "sport", "sport_points", 100, 150, 50),
    ("Sport Athlete", "Kumpulkan 500 sport points", "🏅", "sport", "sport_points", 500, 400, 150),
    ("Sport Legend", "Kumpulkan 2000 sport points", "🏆", "sport", "sport_points", 2000, 1000, 400),
    ("Sport Streak 7", "Sport streak 7 hari", "🔥", "sport", "sport_streak", 7, 150, 60),

    # ---- Economy ----
    ("Saver", "Kumpulkan total 1000 Gold", "💰", "economy", "total_gold", 1000, 150, 75),
    ("Rich Player", "Kumpulkan total 10000 Gold", "💎", "economy", "total_gold", 10000, 600, 300),
    ("Big Spender", "Belanjakan total 5000 Gold di shop", "🛒", "economy", "total_spent", 5000, 300, 100),

    # ---- Pets ----
    ("Pet Lover", "Adopsi 1 pet", "🐾", "pet", "pet_adopt", 1, 80, 30),
    ("Pet Collector", "Adopsi 3 pets", "🐕", "pet", "pet_adopt", 3, 200, 80),
    ("Pet Master", "Adopsi 5 pets", "🐉", "pet", "pet_adopt", 5, 400, 150),

    # ---- Guild & Boss ----
    ("Guild Member", "Bergabung ke guild", "👥", "guild", "join_guild", 1, 150, 75),
    ("Boss Slayer", "Mengalahkan 1 boss", "⚔️", "boss", "boss_kill", 1, 300, 100),
    ("Boss Hunter", "Mengalahkan 5 boss", "🏹", "boss", "boss_kill", 5, 600, 250),

    # ---- Social ----
    ("Friendly", "Miliki 1 teman", "👫", "social", "friend_count", 1, 80, 30),
    ("Popular", "Miliki 5 teman", "🎉", "social", "friend_count", 5, 200, 80),

    # ---- Health & Food ----
    ("Health Tracker", "Catat kesehatan 7 hari berturut-turut", "💚", "health", "health_streak", 7, 150, 60),
    ("Calorie Master", "Mencapai target kalori 10 kali", "🍎", "nutrition", "calorie_goal", 10, 200, 80),
    ("Hydration Hero", "Mencapai target air 20 kali", "💧", "nutrition", "water_goal", 20, 250, 100),

    # ---- Special ----
    ("Completionist", "Selesaikan 1000 tugas total (habit+daily+todo)", "🏆", "special", "total_tasks", 1000, 2500, 1000),
    ("All-Rounder", "Dapatkan minimal 1 achievement dari setiap kategori", "🌟", "special", "category_mastery", 1, 1500, 600),

    # ========== 10 ACHIEVEMENT BARU ==========
    ("Explorer", "Selesaikan 100 quest", "🗺️", "todo", "todo_complete", 100, 300, 100),
    ("Gym Rat", "Kumpulkan 1000 sport points", "🏋️", "sport", "sport_points", 1000, 400, 150),
    ("Millionaire", "Kumpulkan total 50000 Gold", "💰", "economy", "total_gold", 50000, 1000, 500),
    ("Shopaholic", "Belanjakan total 20000 Gold di shop", "🛍️", "economy", "total_spent", 20000, 500, 200),
    ("Pet Breeder", "Adopsi 10 pets", "🐶", "pet", "pet_adopt", 10, 500, 250),
    ("Boss Slayer Elite", "Mengalahkan 20 boss", "⚔️", "boss", "boss_kill", 20, 1000, 400),
    ("Social Butterfly", "Miliki 10 teman", "🦋", "social", "friend_count", 10, 300, 150),
    ("Health Nut", "Catat kesehatan 30 hari berturut-turut", "🥦", "health", "health_streak", 30, 500, 200),
    ("Calorie Crusher", "Mencapai target kalori 50 kali", "🔥", "nutrition", "calorie_goal", 50, 600, 250),
    ("Hydration Champion", "Mencapai target air 50 kali", "💪", "nutrition", "water_goal", 50, 600, 250),

    # ========== 12 ACHIEVEMENT BARU — Fokus, Crafting & tier lanjutan (v1.3.0) ==========
    # ---- Focus (Pomodoro) ----
    ("Focus Sprout", "Selesaikan 5 sesi pomodoro", "🍅", "focus", "pomodoro_sessions", 5, 80, 30),
    ("Focus Warrior", "Selesaikan 50 sesi pomodoro", "🧠", "focus", "pomodoro_sessions", 50, 300, 120),
    ("Time Bender", "Kumpulkan 1000 menit fokus total", "⏳", "focus", "pomodoro_minutes", 1000, 500, 200),
    # ---- Crafting ----
    ("Smith Apprentice", "Tempa 1 item di halaman Crafting", "🔨", "crafting", "craft_count", 1, 150, 60),
    ("Master Forger", "Tempa 3 item di halaman Crafting", "⚒️", "crafting", "craft_count", 3, 400, 180),
    # ---- Tier lanjutan ----
    ("Demigod", "Mencapai level 99", "🌌", "level", "level_reach", 99, 3000, 1200),
    ("Streak Immortal", "Pertahankan streak habit 100 hari", "🌟", "habit", "habit_streak", 100, 1500, 500),
    ("Daily Legend", "Selesaikan 250 daily", "📆", "daily", "daily_complete", 250, 600, 250),
    ("Quest Overlord", "Selesaikan 200 quest", "👑", "todo", "todo_complete", 200, 500, 200),
    ("Boss Terminator", "Mengalahkan 50 boss", "💀", "boss", "boss_kill", 50, 1800, 700),
    ("Gold Emperor", "Kumpulkan total 100000 Gold", "💰", "economy", "total_gold", 100000, 2000, 800),
    ("Task Machine", "Selesaikan 5000 tugas total (habit+daily+todo)", "🤖", "special", "total_tasks", 5000, 3000, 1500),
    # ========== 🆕 8 ACHIEVEMENT BARU v1.4.0 — tier lanjutan grindy ==========
    ("Habit God", "Selesaikan 500 habit", "🔱", "habit", "habit_complete", 500, 1200, 500),
    ("Daily God", "Selesaikan 500 daily", "📆", "daily", "daily_complete", 500, 1200, 500),
    ("Sport God", "Kumpulkan 5000 sport points", "🏆", "sport", "sport_points", 5000, 1500, 600),
    ("Gold Titan", "Kumpulkan total 200000 Gold", "👑", "economy", "total_gold", 200000, 3000, 1200),
    ("Pet God", "Adopsi 15 pets", "🐾", "pet", "pet_adopt", 15, 800, 400),
    ("Boss Emperor", "Mengalahkan 100 boss", "👹", "boss", "boss_kill", 100, 2500, 1000),
    ("Social King", "Miliki 20 teman", "👑", "social", "friend_count", 20, 600, 300),
    ("Focus Overlord", "Selesaikan 200 sesi pomodoro", "⏰", "focus", "pomodoro_sessions", 200, 800, 400),
    ("Craft Legend", "Tempa 10 item di halaman Crafting", "⚒️", "crafting", "craft_count", 10, 800, 350),
    # ── 🆕 v1.7.4 (L03) — 10 achievement baru (metrik+target unik) ──
    ("Sang Perintis", "Mencapai level 75", "⛰️", "level", "level_reach", 75, 3000, 1200),
    ("Seribu Langkah Kecil", "Selesaikan 1.000 habit", "🌋", "habit", "habit_complete", 1000, 4000, 1500),
    ("Ikon Rutinitas", "Selesaikan 1.000 daily", "📅", "daily", "daily_complete", 1000, 3500, 1400),
    ("Setahun Penuh Bara", "Pertahankan streak habit 365 hari", "🗓️", "habit", "habit_streak", 365, 5000, 2000),
    ("Penakluk Misi", "Selesaikan 500 quest", "🗺️", "todo", "todo_complete", 500, 3000, 1200),
    ("Arsitek Waktu", "Kumpulkan 5.000 menit fokus pomodoro", "⏳", "focus", "pomodoro_minutes", 5000, 2500, 1000),
    ("Atlet Abadi", "Kumpulkan 10.000 poin olahraga", "🏃", "sport", "sport_points", 10000, 3500, 1500),
    ("Seratus Hari Bugar", "Pertahankan streak kesehatan 100 hari", "💚", "health", "health_streak", 100, 3000, 1200),
    ("Sumber Kehidupan", "Capai target minum air 100 hari", "💧", "nutrition", "water_goal", 100, 2000, 800),
    ("Ahli Gizi Pribadi", "Capai target kalori 100 hari", "🥗", "nutrition", "calorie_goal", 100, 2500, 1000),

]

def init_achievements():
    """Insert data achievement default jika belum ada."""
    conn = get_conn()
    cur = conn.cursor()
    # Cek apakah sudah ada data
    cur.execute("SELECT COUNT(*) FROM achievements")
    if cur.fetchone()[0] > 0:
        conn.close()
        return
    
    achievements = [
        # ---- Level & XP ----
        ("Pemula", "Mencapai level 5", "🎯", "level", "level_reach", 5, 100, 50),
        ("Prajurit", "Mencapai level 10", "⚔️", "level", "level_reach", 10, 250, 100),
        ("Ksatria", "Mencapai level 20", "🛡️", "level", "level_reach", 20, 500, 200),
        ("Legenda", "Mencapai level 50", "👑", "level", "level_reach", 50, 1500, 500),
        # ---- Habits ----
        ("Habit Starter", "Selesaikan 10 habit (positif)", "✅", "habit", "habit_complete", 10, 50, 20),
        ("Habit Enthusiast", "Selesaikan 50 habit", "🔥", "habit", "habit_complete", 50, 200, 80),
        ("Habit Master", "Selesaikan 200 habit", "💪", "habit", "habit_complete", 200, 500, 200),
        ("Streak Warrior", "Pertahankan streak habit 7 hari", "⚡", "habit", "habit_streak", 7, 100, 30),
        ("Streak Legend", "Pertahankan streak habit 30 hari", "🏅", "habit", "habit_streak", 30, 500, 150),
        # ---- Dailies ----
        ("Daily Doer", "Selesaikan 20 daily", "📅", "daily", "daily_complete", 20, 80, 30),
        ("Daily Devotee", "Selesaikan 100 daily", "🌟", "daily", "daily_complete", 100, 300, 100),
        # ---- Todos ----
        ("Quest Beginner", "Selesaikan 10 quest", "📜", "todo", "todo_complete", 10, 60, 25),
        ("Quest Champion", "Selesaikan 50 quest", "🏆", "todo", "todo_complete", 50, 250, 80),
        # ---- Sport ----
        ("Sport Rookie", "Kumpulkan 100 sport points", "🏃", "sport", "sport_points", 100, 100, 30),
        ("Sport Athlete", "Kumpulkan 500 sport points", "🏅", "sport", "sport_points", 500, 300, 100),
        ("Sport Legend", "Kumpulkan 2000 sport points", "🏆", "sport", "sport_points", 2000, 800, 300),
        ("Sport Streak 7", "Sport streak 7 hari", "🔥", "sport", "sport_streak", 7, 100, 40),
        # ---- Economy ----
        ("Saver", "Kumpulkan total 1000 Gold", "💰", "economy", "total_gold", 1000, 100, 50),
        ("Rich Player", "Kumpulkan total 10000 Gold", "💎", "economy", "total_gold", 10000, 500, 200),
        ("Big Spender", "Belanjakan total 5000 Gold di shop", "🛒", "economy", "total_spent", 5000, 200, 80),
        # ---- Pets ----
        ("Pet Lover", "Adopsi 1 pet", "🐾", "pet", "pet_adopt", 1, 50, 20),
        ("Pet Collector", "Adopsi 3 pets", "🐕", "pet", "pet_adopt", 3, 150, 60),
        ("Pet Master", "Adopsi 5 pets", "🐉", "pet", "pet_adopt", 5, 300, 120),
        # ---- Guild & Boss ----
        ("Guild Member", "Bergabung ke guild", "👥", "guild", "join_guild", 1, 100, 50),
        ("Boss Slayer", "Mengalahkan 1 boss", "⚔️", "boss", "boss_kill", 1, 200, 80),
        ("Boss Hunter", "Mengalahkan 5 boss", "🏹", "boss", "boss_kill", 5, 500, 200),
        # ---- Social ----
        ("Friendly", "Miliki 1 teman", "👫", "social", "friend_count", 1, 50, 20),
        ("Popular", "Miliki 5 teman", "🎉", "social", "friend_count", 5, 150, 60),
        # ---- Health & Food ----
        ("Health Tracker", "Catat kesehatan 7 hari berturut-turut", "💚", "health", "health_streak", 7, 100, 40),
        ("Calorie Master", "Mencapai target kalori 10 kali", "🍎", "nutrition", "calorie_goal", 10, 150, 60),
        ("Hydration Hero", "Mencapai target air 20 kali", "💧", "nutrition", "water_goal", 20, 200, 80),
        # ---- Special ----
        ("Completionist", "Selesaikan 1000 tugas total (habit+daily+todo)", "🏆", "special", "total_tasks", 1000, 2000, 800),
        ("All-Rounder", "Dapatkan minimal 1 achievement dari setiap kategori", "🌟", "special", "category_mastery", 1, 1000, 400),
    ]
    
    for ach in achievements:
        cur.execute("""
            INSERT INTO achievements(name, description, icon, category, requirement_type, requirement_value, xp_reward, gold_reward)
            VALUES(?,?,?,?,?,?,?,?)
        """, ach)
    conn.commit()
    conn.close()
    log.info(f"[Achievements] {len(achievements)} achievements initialized.")

def migrate_achievements():
    """Update/rebalance achievement yang sudah ada dan tambah yang baru."""
    conn = get_conn()
    cur = conn.cursor()
    for ach in ACHIEVEMENTS_REBALANCED:
        name, desc, icon, category, req_type, req_val, xp, gold = ach
        # Cek apakah achievement sudah ada
        existing = cur.execute(
            "SELECT id, xp_reward, gold_reward, requirement_value FROM achievements WHERE name = ?",
            (name,)
        ).fetchone()
        if existing:
            # Update jika ada perubahan.
            # Khusus 'category_mastery': requirement_value disinkronkan DINAMIS
            # oleh _eval_category_mastery (= jumlah kategori aktual), jadi
            # migrasi tidak boleh menimpanya kembali ke nilai di list.
            is_mastery = (req_type == "category_mastery")
            req_changed = (existing["requirement_value"] != req_val) and not is_mastery
            reward_changed = (existing["xp_reward"] != xp or existing["gold_reward"] != gold)
            if is_mastery and reward_changed:
                cur.execute("""
                    UPDATE achievements
                    SET description=?, icon=?, category=?, requirement_type=?,
                        xp_reward=?, gold_reward=?
                    WHERE id=?
                """, (desc, icon, category, req_type, xp, gold, existing["id"]))
            elif (not is_mastery) and (req_changed or reward_changed):
                cur.execute("""
                    UPDATE achievements
                    SET description=?, icon=?, category=?, requirement_type=?,
                        requirement_value=?, xp_reward=?, gold_reward=?
                    WHERE id=?
                """, (desc, icon, category, req_type, req_val, xp, gold, existing["id"]))
        else:
            # Insert baru
            cur.execute("""
                INSERT INTO achievements(name, description, icon, category, requirement_type,
                                         requirement_value, xp_reward, gold_reward)
                VALUES(?,?,?,?,?,?,?,?)
            """, (name, desc, icon, category, req_type, req_val, xp, gold))
    conn.commit()
    conn.close()
    log.info(f"[Achievements] Migrated {len(ACHIEVEMENTS_REBALANCED)} achievements.")

def get_achievements_list():
    """Ambil semua data achievement."""
    conn = get_conn()
    rows = conn.execute("SELECT * FROM achievements ORDER BY category, requirement_value").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def tr_achievement(ach_or_name, lang=None):
    """Pusat teks achievement → SELALU dari translations.py (bukan kolom DB).

    Return (name_text, desc_text) sesuai bahasa; kolom name/description di DB
    hanya dipakai sebagai fallback bila key terjemahan belum ada.
    """
    from translations import TRANSLATIONS
    if isinstance(ach_or_name, dict):
        raw_name = ach_or_name.get("name", "")
        raw_desc = ach_or_name.get("description", "")
    else:
        raw_name, raw_desc = str(ach_or_name), ""
    lang = lang or "id"
    idx = 0 if lang == "id" else 1
    nk, dk = f"ach_name_{raw_name}", f"ach_desc_{raw_name}"
    name_text = TRANSLATIONS.get(nk, (raw_name, raw_name))[idx]
    desc_text = TRANSLATIONS.get(dk, (raw_desc, raw_desc))[idx]
    return name_text, desc_text

def _eval_category_mastery(user_id):
    """Evaluasi achievement 'category_mastery' (mis. All-Rounder) setiap ada
    achievement baru yang ter-unlock.

    - requirement_value disinkronkan dinamis = jumlah kategori yang benar-benar
      ada (tidak termasuk baris mastery itu sendiri, agar tidak sirkular).
    - progress = jumlah kategori yang sudah punya >=1 unlock.
    - Aman dari rekursi: reward diberikan dengan skip_achievements=True.
    """
    conn = get_conn()
    mastery = [dict(r) for r in conn.execute(
        "SELECT * FROM achievements WHERE requirement_type='category_mastery'"
    ).fetchall()]
    if not mastery:
        conn.close()
        return
    total_cats = conn.execute(
        "SELECT COUNT(DISTINCT category) FROM achievements WHERE requirement_type!='category_mastery'"
    ).fetchone()[0]
    have_cats = conn.execute("""
        SELECT COUNT(DISTINCT a.category) FROM achievements a
        JOIN user_achievements ua ON ua.achievement_id = a.id AND ua.unlocked_at IS NOT NULL
        WHERE ua.user_id=? AND a.requirement_type!='category_mastery'
    """, (user_id,)).fetchone()[0]

    unlocked = []
    for m in mastery:
        if m["requirement_value"] != total_cats:
            conn.execute("UPDATE achievements SET requirement_value=? WHERE id=?",
                         (total_cats, m["id"]))
            m["requirement_value"] = total_cats
        cur = conn.execute(
            "SELECT progress, unlocked_at FROM user_achievements WHERE user_id=? AND achievement_id=?",
            (user_id, m["id"])
        ).fetchone()
        if cur:
            conn.execute("UPDATE user_achievements SET progress=? WHERE user_id=? AND achievement_id=?",
                         (have_cats, user_id, m["id"]))
            already = cur["unlocked_at"] is not None
        else:
            conn.execute("INSERT INTO user_achievements(user_id, achievement_id, progress) VALUES(?,?,?)",
                         (user_id, m["id"], have_cats))
            already = False
        if not already and have_cats >= total_cats:
            ts = datetime.now().isoformat()
            conn.execute("UPDATE user_achievements SET unlocked_at=?, progress=? WHERE user_id=? AND achievement_id=?",
                         (ts, total_cats, user_id, m["id"]))
            unlocked.append(m)
    conn.commit()
    conn.close()

    # Reward di luar koneksi (gain_xp_gold membuka koneksinya sendiri)
    for ach in unlocked:
        gain_xp_gold(user_id, ach["xp_reward"], ach["gold_reward"], skip_achievements=True)
        ach_name, _desc = tr_achievement(ach, get_user_language(user_id))
        add_notification(user_id, tr_db(user_id=user_id, key="db_achievement_unlocked", icon=ach['icon'], name=ach_name, xp=ach['xp_reward'], gold=ach['gold_reward']), "success")
        log_activity(user_id, "achievement", tr_db(user_id=user_id, key="log_achievement", name=ach_name), ach["xp_reward"], ach["gold_reward"])

def get_user_achievements(user_id):
    """Ambil data progress user untuk semua achievement."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT a.*, 
               COALESCE(ua.progress, 0) as progress,
               ua.unlocked_at,
               ua.claimed
        FROM achievements a
        LEFT JOIN user_achievements ua ON a.id = ua.achievement_id AND ua.user_id = ?
        ORDER BY a.category, a.requirement_value
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def check_achievements(user_id, event_type, value=1, extra_data=None):
    """Dipanggil setiap kali ada aksi. Update progress achievement.
    Sekarang lebih aman: reward hanya sekali, progress tidak regresif.
    """
    conn = get_conn()
    # Ambil semua achievement yang requirement_type-nya sesuai
    rows = conn.execute("SELECT * FROM achievements WHERE requirement_type = ?", (event_type,)).fetchall()
    if not rows:
        conn.close()
        return []
    
    unlocked_list = []
    for ach in rows:
        ach_id = ach["id"]
        req_val = ach["requirement_value"]
        
        # Ambil progress saat ini
        cur = conn.execute(
            "SELECT progress, unlocked_at, claimed FROM user_achievements WHERE user_id=? AND achievement_id=?",
            (user_id, ach_id)
        ).fetchone()
        progress = cur["progress"] if cur else 0
        already_unlocked = cur and cur["unlocked_at"] is not None
        
        # Hitung progress baru berdasarkan tipe event
        new_progress = progress
        if event_type in ("habit_streak", "sport_streak", "health_streak", "level_reach"):
            # Untuk streak/level, kita simpan nilai maksimum yang pernah dicapai
            new_progress = max(progress, value)
        elif event_type in ("total_tasks", "total_gold", "total_spent",
                            "pomodoro_minutes", "craft_count"):
            # value adalah total absolut saat ini (bukan increment)
            new_progress = value
        else:
            # Default: increment
            new_progress = progress + value
        
        # Simpan progress (selalu update)
        if cur:
            conn.execute(
                "UPDATE user_achievements SET progress=? WHERE user_id=? AND achievement_id=?",
                (new_progress, user_id, ach_id)
            )
        else:
            conn.execute(
                "INSERT INTO user_achievements(user_id, achievement_id, progress) VALUES(?,?,?)",
                (user_id, ach_id, new_progress)
            )
        
        # Cek apakah baru tercapai (belum pernah unlock)
        if not already_unlocked and new_progress >= req_val:
            unlocked_time = datetime.now().isoformat()
            conn.execute(
                "UPDATE user_achievements SET unlocked_at=?, progress=? WHERE user_id=? AND achievement_id=?",
                (unlocked_time, req_val, user_id, ach_id)
            )
            unlocked_list.append(dict(ach))
    
    conn.commit()
    conn.close()
    
    for ach in unlocked_list:
        gain_xp_gold(user_id, ach["xp_reward"], ach["gold_reward"], skip_achievements=True)
        # Nama achievement SELALU dari translations.py (bukan teks mentah DB)
        ach_name, _desc = tr_achievement(ach, get_user_language(user_id))
        add_notification(user_id, tr_db(user_id=user_id, key="db_achievement_unlocked", icon=ach['icon'], name=ach_name, xp=ach['xp_reward'], gold=ach['gold_reward']), "success")
        log_activity(user_id, "achievement", tr_db(user_id=user_id, key="log_achievement", name=ach_name), ach["xp_reward"], ach["gold_reward"])

    # Setiap ada unlock baru → evaluasi ulang achievement 'category_mastery'
    # (mis. All-Rounder): sebelumnya tipe event ini tidak punya call site.
    if unlocked_list:
        _eval_category_mastery(user_id)
    return unlocked_list

def claim_achievement_reward(user_id, achievement_id):
    """Klaim reward jika achievement sudah unlocked tapi belum diklaim (opsional)."""
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn = get_conn()
    ua = conn.execute(
        "SELECT claimed, unlocked_at FROM user_achievements WHERE user_id=? AND achievement_id=? AND unlocked_at IS NOT NULL",
        (user_id, achievement_id)
    ).fetchone()
    if not ua or ua["claimed"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_achievement_reward_unavailable")}
    
    ach = conn.execute("SELECT xp_reward, gold_reward FROM achievements WHERE id=?", (achievement_id,)).fetchone()
    if not ach:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_achievement_not_found")}
    
    conn.execute("UPDATE user_achievements SET claimed=1 WHERE user_id=? AND achievement_id=?", (user_id, achievement_id))
    conn.commit()
    conn.close()
    
    gain_xp_gold(user_id, ach["xp_reward"], ach["gold_reward"])
    add_notification(user_id, tr_db(user_id=user_id, key="db_achievement_claimed", xp=ach['xp_reward'], gold=ach['gold_reward']), "info")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_achievement_reward_claimed")}

def update_total_tasks(user_id):
    conn = get_conn()
    conn.execute("UPDATE users SET total_tasks_completed = total_tasks_completed + 1 WHERE id=?", (user_id,))
    new_total = conn.execute("SELECT total_tasks_completed FROM users WHERE id=?", (user_id,)).fetchone()[0]
    conn.commit()
    conn.close()
    check_achievements(user_id, "total_tasks", new_total)

def update_total_spent(user_id, amount):
    conn = get_conn()
    conn.execute("UPDATE users SET total_gold_spent = COALESCE(total_gold_spent,0) + ? WHERE id=?", (amount, user_id))
    new_total = conn.execute("SELECT total_gold_spent FROM users WHERE id=?", (user_id,)).fetchone()[0]
    conn.commit()
    conn.close()
    check_achievements(user_id, "total_spent", new_total)

def update_total_gold_earned(user_id, amount):
    conn = get_conn()
    conn.execute("UPDATE users SET total_gold_earned = total_gold_earned + ? WHERE id=?", (amount, user_id))
    new_total = conn.execute("SELECT total_gold_earned FROM users WHERE id=?", (user_id,)).fetchone()[0]
    conn.commit()
    conn.close()
    check_achievements(user_id, "total_gold", new_total)

def delete_account(user_id, password):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    u = get_user(user_id)
    if not u or not _verify_password(password, u.get("password_hash", "")):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_delete_account_wrong_password")}
    
    conn = get_conn()
    try:
        # Matikan foreign key sementara agar tidak ada constraint error
        conn.execute("PRAGMA foreign_keys = OFF")

        # 1. Hapus semua data yang terkait dengan user_id
        conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_pets WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM inventory WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM economy_items WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM debts WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM savings WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM food_logs WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM water_logs WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM health_logs WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM habits WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM dailies WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM todos WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sport_activities WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM task_folders WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM notifications WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM activity_log WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM backup_codes WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM messages WHERE sender_id = ? OR receiver_id = ?", (user_id, user_id))
        conn.execute("DELETE FROM friends WHERE user_id = ? OR friend_id = ?", (user_id, user_id))
        conn.execute("DELETE FROM guild_members WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_invites WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_requests WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_messages WHERE sender_id = ?", (user_id,))
        conn.execute("DELETE FROM boss_rewards WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_achievements WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_nutrition_goals WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM food_achievements WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_water_goals WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_health_goals WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM recipes WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_leader_transfers WHERE old_leader_id = ?", (user_id,))
        
        # 2. Handle jika user adalah leader guild
        guilds = conn.execute("SELECT id FROM guilds WHERE leader_id = ?", (user_id,)).fetchall()
        for guild in guilds:
            other = conn.execute("SELECT user_id FROM guild_members WHERE guild_id = ? LIMIT 1", (guild["id"],)).fetchone()
            if other:
                conn.execute("UPDATE guilds SET leader_id = ? WHERE id = ?", (other["user_id"], guild["id"]))
            else:
                conn.execute("DELETE FROM guilds WHERE id = ?", (guild["id"],))
        
        # 3. Terakhir, hapus user
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        
        conn.commit()
    except Exception as e:
        conn.rollback()
        _foreign_keys_on(conn)
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_delete_account_failed", error=str(e))}
    finally:
        _foreign_keys_on(conn)
        conn.close()
    
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_delete_account_success")}

# ── INVESTING ──────────────────────────────────────────────────────────────
@retry_on_lock
def add_investment(user_id, name, icon, amount, notes=''):
    """Tambahkan kartu investasi baru. Amount diambil dari saldo ekonomi."""
    # Validasi saldo (maksimal 10% dari saldo)
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    try:
        # Hitung saldo ekonomi saat ini
        rows = conn.execute("SELECT type, amount FROM economy_items WHERE user_id=?", (user_id,)).fetchall()
        total_income = sum(r['amount'] for r in rows if r['type'] == 'income')
        total_expense = sum(r['amount'] for r in rows if r['type'] == 'expense')
        balance = total_income - total_expense
        if amount <= 0 or amount > balance:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_exceeds_balance", balance=balance)}
        if amount > balance * 0.1:
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_max_10", max=balance*0.1)}
    finally:
        conn.close()

    # Kurangi saldo melalui economy_items (buat expense)
    from datetime import date
    add_economy_item(user_id, name=f"Investasi: {name}", icon=icon,
                     type_="expense", amount=amount, category="Investasi",
                     date_str=date.today().isoformat(), notes=notes)
    # Tambahkan ke tabel investments
    conn2 = get_conn()
    cur = conn2.execute("""
        INSERT INTO investments(user_id, name, icon, amount, notes)
        VALUES(?,?,?,?,?)
    """, (user_id, name, icon, amount, notes))
    inv_id = cur.lastrowid
    conn2.commit()
    conn2.close()
    log_activity(user_id, "invest", tr_db(user_id=user_id, key="log_invest", name=name, amount=amount), 0, -amount)
    return {"ok": True, "invest_id": inv_id, "msg": tr_db(user_id=user_id, key="db_investment_success", name=name, amount=amount)}

@retry_on_lock
def add_investment_return(invest_id, user_id, amount):
    """Tambah nilai investasi secara manual sebesar amount (IDR)."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    inv = conn.execute("SELECT amount FROM investments WHERE id=? AND user_id=? AND is_active=1", (invest_id, user_id)).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_not_found")}
    new_amount = inv['amount'] + amount
    conn.execute("UPDATE investments SET amount=?, last_update=datetime('now') WHERE id=?", (new_amount, invest_id))
    conn.commit()
    conn.close()
    log_activity(user_id, "invest_return", tr_db(user_id=user_id, key="log_invest_return", amount=amount), 0, 0)
    return {"ok": True, "gain": amount, "new_amount": new_amount}

@retry_on_lock
def get_investments(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM investments WHERE user_id=? AND is_active=1 ORDER BY invested_date DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def delete_investment(invest_id, user_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("UPDATE investments SET is_active=0 WHERE id=? AND user_id=?", (invest_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def update_investment(invest_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(f"UPDATE investments SET {fields}, last_update=datetime('now') WHERE id=? AND user_id=?", 
                 list(kwargs.values()) + [invest_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def collect_investment_return(invest_id, user_id, percent=5):
    """Tambah nilai investasi secara manual sebesar persen tertentu (default 5% dari amount saat ini)."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    inv = conn.execute("SELECT amount FROM investments WHERE id=? AND user_id=? AND is_active=1", (invest_id, user_id)).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_not_found")}
    gain = inv['amount'] * percent / 100
    if gain <= 0:
        gain = 100  # minimal gain 100 jika amount kecil
    new_amount = inv['amount'] + gain
    conn.execute("UPDATE investments SET amount=?, last_update=datetime('now') WHERE id=?", (new_amount, invest_id))
    conn.commit()
    conn.close()
    log_activity(user_id, "invest_return", f"Return investasi +{gain:.0f}", 0, 0)
    return {"ok": True, "gain": gain, "new_amount": new_amount}

@retry_on_lock
def withdraw_investment(invest_id, user_id):
    """Tarik semua dana investasi, masukkan ke income, lalu nonaktifkan kartu."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    inv = conn.execute("SELECT name, amount FROM investments WHERE id=? AND user_id=? AND is_active=1", (invest_id, user_id)).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_not_found")}
    amount = inv['amount']
    if amount <= 0:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_investment_no_funds")}
    # Catat sebagai income
    from datetime import date
    add_economy_item(user_id, name=f"Penarikan Investasi: {inv['name']}", icon="📈",
                     type_="income", amount=amount, category="Investasi",
                     date_str=date.today().isoformat(), notes="Penarikan dana investasi")
    # Nonaktifkan investasi
    conn.execute("UPDATE investments SET is_active=0 WHERE id=?", (invest_id,))
    conn.commit()
    conn.close()
    log_activity(user_id, "invest_withdraw", tr_db(user_id=user_id, key="log_invest_withdraw", name=inv['name'], amount=amount), 0, amount)
    return {"ok": True, "amount": amount, "msg": tr_db(user_id=user_id, key="db_investment_withdrawn", amount=amount)}

# ── SUBSCRIPTION ───────────────────────────────────────────────────────────
@retry_on_lock
def add_subscription(user_id, name, icon, amount, due_date, period, is_recurring, notes=''):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    cur = conn.execute("""
        INSERT INTO subscriptions(user_id, name, icon, amount, due_date, period, is_recurring, notes)
        VALUES(?,?,?,?,?,?,?,?)
    """, (user_id, name, icon, amount, due_date, period, 1 if is_recurring else 0, notes))
    sub_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "subscription_id": sub_id}

@retry_on_lock
def get_subscriptions(user_id, active_only=True):
    conn = get_conn()
    if active_only:
        rows = conn.execute("SELECT * FROM subscriptions WHERE user_id=? AND is_active=1 ORDER BY due_date ASC", (user_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM subscriptions WHERE user_id=? ORDER BY due_date ASC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def delete_subscription(sub_id, user_id):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("UPDATE subscriptions SET is_active=0 WHERE id=? AND user_id=?", (sub_id, user_id))
    conn.commit()
    conn.close()

@retry_on_lock
def update_subscription(sub_id, user_id, **kwargs):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    if not kwargs:
        return
    fields = ", ".join(f"{k}=?" for k in kwargs)
    conn = get_conn()
    conn.execute(f"UPDATE subscriptions SET {fields} WHERE id=? AND user_id=?", list(kwargs.values()) + [sub_id, user_id])
    conn.commit()
    conn.close()

@retry_on_lock
def renew_subscription(sub_id, user_id, auto_pay=True):
    """Perpanjang subscription: untuk non-recurring (manual) atau recurring (auto charge)."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    sub = conn.execute("SELECT name, amount, due_date, period, is_recurring FROM subscriptions WHERE id=? AND user_id=? AND is_active=1", (sub_id, user_id)).fetchone()
    if not sub:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_subscription_not_found")}
    sub = dict(sub)
    today = date.today().isoformat()
    if auto_pay and sub['is_recurring']:
        # Cek saldo ekonomi
        rows = conn.execute("SELECT type, amount FROM economy_items WHERE user_id=?", (user_id,)).fetchall()
        total_income = sum(r['amount'] for r in rows if r['type'] == 'income')
        total_expense = sum(r['amount'] for r in rows if r['type'] == 'expense')
        balance = total_income - total_expense
        if balance < sub['amount']:
            conn.close()
            add_notification(user_id, tr_db(user_id=user_id, key="db_subscription_insufficient_notif", name=sub['name'], amount=sub['amount']), "danger")
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_subscription_insufficient_balance")}
        # Catat expense
        add_economy_item(user_id, name=f"Langganan: {sub['name']}", icon="📅",
                         type_="expense", amount=sub['amount'], category="Subscription",
                         date_str=today, notes=f"Perpanjangan otomatis")
        # Update due_date
        new_due = date.today()
        if sub['period'] == 'monthly':
            from dateutil.relativedelta import relativedelta
            new_due += relativedelta(months=1)
        elif sub['period'] == 'yearly':
            new_due += relativedelta(years=1)
        else:
            new_due = None  # one-time tidak auto renew
        if new_due:
            conn.execute("UPDATE subscriptions SET due_date=?, last_charged=? WHERE id=?", (new_due.isoformat(), today, sub_id))
        else:
            # one-time: nonaktifkan setelah renew (manual)
            conn.execute("UPDATE subscriptions SET is_active=0, last_charged=? WHERE id=?", (today, sub_id))
            add_notification(user_id, tr_db(user_id=user_id, key="db_subscription_renew_warning", name=sub['name']), "warning")
        conn.commit()
        conn.close()
        log_activity(user_id, "subscription", tr_db(user_id=user_id, key="log_subscription_auto", name=sub['name'], amount=sub['amount']), 0, -sub['amount'])
        add_notification(user_id, tr_db(user_id=user_id, key="db_subscription_renewed_auto_notif", name=sub['name'], amount=sub['amount']), "success")
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_subscription_renewed_auto")}
    else:
        # Renew manual (pengguna klik tombol Renew)
        if not auto_pay:
            # Cek saldo dulu
            rows = conn.execute("SELECT type, amount FROM economy_items WHERE user_id=?", (user_id,)).fetchall()
            total_income = sum(r['amount'] for r in rows if r['type'] == 'income')
            total_expense = sum(r['amount'] for r in rows if r['type'] == 'expense')
            balance = total_income - total_expense
            if balance < sub['amount']:
                conn.close()
                return {"ok": False, "msg": tr_db(user_id=user_id, key="db_subscription_insufficient_balance")}
            add_economy_item(user_id, name=f"Langganan: {sub['name']}", icon="📅",
                             type_="expense", amount=sub['amount'], category="Subscription",
                             date_str=today, notes="Perpanjangan manual")
        # Update due_date
        new_due = date.today()
        if sub['period'] == 'monthly':
            from dateutil.relativedelta import relativedelta
            new_due += relativedelta(months=1)
        elif sub['period'] == 'yearly':
            new_due += relativedelta(years=1)
        else:
            new_due = None
        if new_due:
            conn.execute("UPDATE subscriptions SET due_date=?, last_charged=?, is_active=1 WHERE id=?", (new_due.isoformat(), today, sub_id))
        else:
            conn.execute("UPDATE subscriptions SET last_charged=?, is_active=1 WHERE id=?", (today, sub_id))
        conn.commit()
        conn.close()
        log_activity(user_id, "subscription", tr_db(user_id=user_id, key="log_subscription_manual", name=sub['name'], amount=sub['amount']), 0, -sub['amount'])
        add_notification(user_id, tr_db(user_id=user_id, key="db_subscription_renew_manual_success", name=sub['name'], date=new_due), "success")
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_subscription_renewed_manual")}

def check_all_subscriptions(user_id):
    """Cek semua subscription user yang melewati due_date. Untuk recurring auto-charge otomatis."""
    subs = get_subscriptions(user_id, active_only=True)
    today = date.today().isoformat()
    for sub in subs:
        if sub['due_date'] < today:
            if sub['is_recurring']:
                renew_subscription(sub['id'], user_id, auto_pay=True)
            else:
                add_notification(user_id, tr_db(user_id=user_id, key="db_subscription_expired_notif", name=sub['name'], date=sub['due_date']), "warning")

# ========== CURRENCY SETTINGS ========== #
def get_user_currency(user_id):
    conn = get_conn()
    row = conn.execute("SELECT currency FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row["currency"] if row else "IDR"

def set_user_currency(user_id, currency):
    conn = get_conn()
    conn.execute("UPDATE users SET currency=? WHERE id=?", (currency, user_id))
    conn.commit()
    conn.close()

# Currency conversion rates (hardcoded, bisa diupdate nanti)
CURRENCY_RATES = {"IDR": 1, "USD": 17800, "EUR": 20700}

def convert_to_idr(amount, from_currency):
    """Konversi dari mata uang user ke IDR"""
    rate = CURRENCY_RATES.get(from_currency, 1)
    return amount * rate

def convert_from_idr(amount_idr, to_currency):
    """Konversi dari IDR ke mata uang user"""
    rate = CURRENCY_RATES.get(to_currency, 1)
    return amount_idr / rate

def get_user_bmi_settings(user_id):
    """Ambil data BMI user (tinggi, berat, usia, gender, aktivitas)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT height_cm, weight_kg, age, gender, activity_factor FROM user_health_goals WHERE user_id=?",
        (user_id,)
    ).fetchone()
    conn.close()
    if row:
        return dict(row)
    return {
        "height_cm": 170,
        "weight_kg": 70,
        "age": 25,
        "gender": "male",
        "activity_factor": 1.55
    }

def update_user_bmi_settings(user_id, height_cm, weight_kg, age, gender, activity_factor):
    """Simpan data BMI user."""
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("""
        INSERT INTO user_health_goals(user_id, height_cm, weight_kg, age, gender, activity_factor, updated_at)
        VALUES(?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET
            height_cm=excluded.height_cm,
            weight_kg=excluded.weight_kg,
            age=excluded.age,
            gender=excluded.gender,
            activity_factor=excluded.activity_factor,
            updated_at=datetime('now')
    """, (user_id, height_cm, weight_kg, age, gender, activity_factor))
    conn.commit()
    conn.close()
    return {"ok": True}

@retry_on_lock
def log_user_weight(user_id, weight_kg, log_date=None):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    """Catat berat badan user ke health_logs untuk tanggal tertentu (default hari ini)."""
    if log_date is None:
        from datetime import date
        log_date = date.today().isoformat()
    
    conn = get_conn()
    try:
        # Cek apakah sudah ada entry untuk tanggal tersebut
        existing = conn.execute(
            "SELECT id FROM health_logs WHERE user_id=? AND log_date=?",
            (user_id, log_date)
        ).fetchone()
        
        if existing:
            # Update weight_kg pada entry yang sudah ada
            conn.execute(
                "UPDATE health_logs SET weight_kg=? WHERE id=?",
                (weight_kg, existing["id"])
            )
        else:
            # Buat entry baru dengan nilai default lainnya
            conn.execute("""
                INSERT INTO health_logs(user_id, log_date, weight_kg, steps, sleep_hours, water_ml, resting_hr, stress_level, mood, net_calories)
                VALUES(?,?,?,0,0,0,0,'normal','normal',0)
            """, (user_id, log_date, weight_kg))
        conn.commit()
    finally:
        conn.close()

def get_active_pets_info(user_id):
    """Return list of active pets with their details."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT up.pet_id, up.level, up.is_active, p.name, p.icon, p.base_buff
        FROM user_pets up
        JOIN pets_data p ON up.pet_id = p.id
        WHERE up.user_id=? AND up.is_active=1
    """, (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_active_pets(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT pet_id, level FROM user_pets WHERE user_id=? AND is_active=1", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def redeem_admin_code(user_id, code):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    """Untuk kompatibilitas, gunakan redeem_code."""
    return redeem_code(user_id, code)

def add_redeem_code(code, reward_type, reward_value=0, reward_item=None, is_one_time=1):
    """Tambahkan kode redeem baru."""
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO redeem_codes(code, reward_type, reward_value, reward_item, is_one_time) VALUES(?,?,?,?,?)",
            (code, reward_type, reward_value, reward_item, is_one_time)
        )
        conn.commit()
        return {"ok": True}
    except sqlite3.IntegrityError:
        return {"ok": False, "msg": tr_db(lang="id", key="db_redeem_code_exists")}
    finally:
        conn.close()

def _mark_redeemed(code_data, user_id):
    """P47: catat penukaran per-user SETELAH hadiah sukses diberikan.

    - redeem_code_redemptions = sumber kebenaran status "sudah ditukar" (per akun).
    - Kolom lama used_by/used_at tetap diisi (kode one-time) demi kompatibilitas
      tampilan/admin versi lama, tapi TIDAK lagi dipakai untuk validasi.
    """
    try:
        conn = get_conn()
        conn.execute(
            "INSERT OR IGNORE INTO redeem_code_redemptions(code_id, user_id, redeemed_at) VALUES(?,?,?)",
            (code_data["id"], user_id, datetime.now().isoformat())
        )
        if code_data.get("is_one_time"):
            conn.execute(
                "UPDATE redeem_codes SET used_by=?, used_at=? WHERE id=? AND used_by IS NULL",
                (user_id, datetime.now().isoformat(), code_data["id"])
            )
        conn.commit()
        conn.close()
    except Exception as e:
        log.warning(f"Gagal mencatat penukaran kode (code_id={code_data.get('id')}): {e}")


def redeem_code(user_id, code):
    """Redeem kode dan berikan hadiah.

    P47 FIX:
    - One-time kini berarti sekali PER AKUN (tabel redeem_code_redemptions),
      bukan sekali global (kolom used_by) — tiap akun di desktop ini tetap
      bisa menukar salinan kodenya sendiri.
    - Kode ditandai terpakai SETELAH hadiah berhasil diberikan: hadiah gagal
      (mis. item tidak ada) tidak lagi menghanguskan kode tanpa kompensasi.
    - Field "code" pada return membedakan penyebab gagal (invalid /
      already_redeemed / already_admin / item_fail / unknown) untuk UI.
    """
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "code": "locked", "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    # Cek apakah kode valid (P47: validitas per-user, bukan kolom used_by global)
    row = conn.execute(
        "SELECT * FROM redeem_codes WHERE code = ?",
        (code.upper().strip(),)
    ).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "code": "invalid", "msg": tr_db(user_id=user_id, key="db_redeem_invalid")}

    code_data = dict(row)

    # One-time = sekali per akun
    if code_data["is_one_time"]:
        used = conn.execute(
            "SELECT id FROM redeem_code_redemptions WHERE code_id=? AND user_id=?",
            (code_data["id"], user_id)
        ).fetchone()
        if used:
            conn.close()
            return {"ok": False, "code": "already_redeemed",
                    "msg": tr_db(user_id=user_id, key="db_redeem_already_used")}
    conn.close()
    
    # Proses hadiah berdasarkan reward_type
    reward_type = code_data["reward_type"]
    reward_value = code_data["reward_value"]
    reward_item = code_data["reward_item"]
    
    if reward_type == "admin":
        # Ubah user menjadi admin (hanya bisa sekali seumur hidup)
        u = get_user(user_id)
        if u.get("is_admin", 0):
            return {"ok": False, "code": "already_admin", "msg": tr_db(user_id=user_id, key="db_redeem_admin_already")}
        set_user_admin(user_id, True)
        _mark_redeemed(code_data, user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_redeem_admin_success")}
    
    elif reward_type == "xp":
        gain_xp_gold(user_id, reward_value, 0)
        _mark_redeemed(code_data, user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_redeem_xp", xp=reward_value), "xp": reward_value}
    
    elif reward_type == "gold":
        gain_xp_gold(user_id, 0, reward_value)
        _mark_redeemed(code_data, user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_redeem_gold", gold=reward_value), "gold": reward_value}
    
    elif reward_type == "item":
        # Tambahkan item ke inventory
        item = SHOP_ITEMS.get(reward_item)
        if not item:
            return {"ok": False, "code": "item_fail", "msg": tr_db(user_id=user_id, key="db_redeem_item_fail")}
        conn2 = get_conn()
        ex = conn2.execute(
            "SELECT * FROM inventory WHERE user_id=? AND item_id=?", (user_id, reward_item)
        ).fetchone()
        if ex:
            conn2.execute("UPDATE inventory SET quantity=quantity+1 WHERE id=?", (ex["id"],))
        else:
            conn2.execute(
                "INSERT INTO inventory(user_id, item_id, item_type) VALUES(?,?,?)",
                (user_id, reward_item, item["type"])
            )
        conn2.commit()
        conn2.close()
        recalculate_all_buffs(user_id)
        _mark_redeemed(code_data, user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_redeem_item_success", name=item['name'])}
    
    elif reward_type == "pet":
        # L03 (v1.7.4): kode redeem berhadiah pet (mis. pet SECRET).
        # Pet valid = ada di PETS_DATA; sudah dimiliki = kode TIDAK hangus.
        pet = PETS_DATA.get(reward_item)
        if not pet:
            return {"ok": False, "code": "item_fail", "msg": tr_db(user_id=user_id, key="db_redeem_item_fail")}
        conn2 = get_conn()
        owned = conn2.execute(
            "SELECT 1 FROM user_pets WHERE user_id=? AND pet_id=?", (user_id, reward_item)
        ).fetchone()
        if owned:
            conn2.close()
            return {"ok": False, "code": "pet_owned", "msg": tr_db(user_id=user_id, key="db_pet_already_owned")}
        conn2.execute(
            "INSERT INTO user_pets(user_id, pet_id, hunger, happiness) VALUES(?,?,100,50)",
            (user_id, reward_item)
        )
        conn2.commit()
        conn2.close()
        check_achievements(user_id, "pet_adopt", 1)
        _mark_redeemed(code_data, user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_redeem_pet_success", icon=pet['icon'], name=pet['name'])}

    else:
        return {"ok": False, "code": "unknown_type", "msg": tr_db(user_id=user_id, key="db_redeem_unknown")}
    
def set_user_admin(user_id, is_admin):
    conn = get_conn()
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (1 if is_admin else 0, user_id))
    conn.commit()
    conn.close()

# ========== ADMIN CHEAT FUNCTIONS FOR PETS ==========
@retry_on_lock
def admin_level_up_all_pets(user_id):
    """Naikkan level semua pet milik user sebanyak 1 level (tanpa mengubah EXP)."""
    conn = get_conn()
    try:
        pets = conn.execute("SELECT id, level, exp FROM user_pets WHERE user_id=?", (user_id,)).fetchall()
        for pet in pets:
            new_level = pet["level"] + 1
            # EXP tetap, tidak perlu diubah
            conn.execute("UPDATE user_pets SET level=? WHERE id=?", (new_level, pet["id"]))
        conn.commit()
        # Recalculate buff setelah perubahan
        recalculate_all_buffs(user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_admin_cheat_pets_level_up")}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def admin_add_exp_all_pets(user_id, amount):
    """Tambahkan EXP ke semua pet (amount dalam integer)."""
    conn = get_conn()
    leveled_any = False
    try:
        pets = conn.execute("SELECT id, exp, level FROM user_pets WHERE user_id=?", (user_id,)).fetchall()
        for pet in pets:
            new_exp = pet["exp"] + amount
            new_level = pet["level"]
            needed = new_level * 100
            while new_exp >= needed:
                new_exp -= needed
                new_level += 1
                needed = new_level * 100
                leveled_any = True
            conn.execute("UPDATE user_pets SET exp=?, level=? WHERE id=?", (new_exp, new_level, pet["id"]))
        conn.commit()
        if leveled_any:
            recalculate_all_buffs(user_id)
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_admin_cheat_pets_add_exp", amount=amount)}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

@retry_on_lock
def admin_feed_all_pets(user_id):
    """Isi hunger semua pet menjadi 100 (kenyang)."""
    conn = get_conn()
    try:
        conn.execute("UPDATE user_pets SET hunger=100, last_fed=? WHERE user_id=?", (local_now().isoformat(), user_id))
        conn.commit()
        return {"ok": True, "msg": tr_db(user_id=user_id, key="db_admin_cheat_pets_feed")}
    except Exception as e:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_general_error", error=str(e))}
    finally:
        conn.close()

def get_user_language(user_id):
    conn = get_conn()
    row = conn.execute("SELECT language FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row["language"] if row and row["language"] else "id"

def set_user_language(user_id, lang_code):
    conn = get_conn()
    conn.execute("UPDATE users SET language=? WHERE id=?", (lang_code, user_id))
    conn.commit()
    conn.close()

# ── TASK HISTORY ──────────────────────────────────────────────────────────
@retry_on_lock
def log_task_history(user_id, task_type, task_id, action, action_date=None):
    if action_date is None:
        from datetime import date
        action_date = date.today().isoformat()
    conn = get_conn()
    try:
        conn.execute(
            "DELETE FROM task_history WHERE user_id=? AND task_type=? AND task_id=? AND action_date=?",
            (user_id, task_type, task_id, action_date)
        )
        conn.execute(
            "INSERT INTO task_history(user_id, task_type, task_id, action_date, action) VALUES(?,?,?,?,?)",
            (user_id, task_type, task_id, action_date, action)
        )
        conn.commit()
    finally:
        conn.close()
    if action == "success":
        cloud_type = "quest" if task_type == "todo" else task_type
        enqueue_productivity_event(
            user_id, cloud_type, task_id,
            f"{cloud_type}:{task_id}:{action_date}", local_now().isoformat(),
            {"action_date": action_date},
        )

def fill_skipped_history(user_id):
    from datetime import date, timedelta
    conn = get_conn()
    try:
        # Cek apakah ada habits/dailies yang perlu diproses
        for table, ttype in [("habits", "habit"), ("dailies", "daily")]:
            check = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=? AND last_done IS NOT NULL AND last_done < date('now')",
                (user_id,)
            ).fetchone()[0]
            if check == 0:
                continue
            
            # Ambil data
            if table == "habits":
                rows = conn.execute(f"SELECT id, last_done, streak, repeat_days FROM {table} WHERE user_id=?", (user_id,)).fetchall()
            else:
                rows = conn.execute(f"SELECT id, last_done, streak, fail_streak, repeat_days FROM {table} WHERE user_id=?", (user_id,)).fetchall()
            
            for r in rows:
                last = r["last_done"]
                if not last:
                    continue
                try:
                    last_date = datetime.strptime(last, "%Y-%m-%d").date()
                except ValueError:
                    continue
                current_date = date.today()
                if last_date >= current_date:
                    continue
                
                max_days = 30
                cutoff = current_date - timedelta(days=max_days)
                if last_date < cutoff:
                    last_date = cutoff
                
                d = last_date + timedelta(days=1)
                updates_needed = False
                
                while d < current_date:
                    if QApplication:
                        QApplication.processEvents()
                    d_str = d.isoformat()
                    existing = conn.execute(
                        "SELECT id FROM task_history WHERE user_id=? AND task_type=? AND task_id=? AND action_date=?",
                        (user_id, ttype, r["id"], d_str)
                    ).fetchone()
                    if not existing:
                        # Recurrence: hari di luar jadwal tidak dihitung skip
                        if not is_due_on(r["repeat_days"] if "repeat_days" in r.keys() else "", d):
                            d += timedelta(days=1)
                            continue
                        conn.execute(
                            "INSERT INTO task_history(user_id, task_type, task_id, action_date, action) VALUES(?,?,?,?,?)",
                            (user_id, ttype, r["id"], d_str, "skip")
                        )
                        updates_needed = True
                    d += timedelta(days=1)
                
                # Update hanya sekali di akhir
                if updates_needed:
                    if ttype == "daily":
                        new_fail = (r["fail_streak"] or 0) + 1
                        conn.execute(
                            f"UPDATE {table} SET streak = 0, fail_streak = ? WHERE id = ?",
                            (new_fail, r["id"])
                        )
                    else:
                        conn.execute(
                            # C08: habit terlewat — streak putus + fail_streak +1.
                            f"UPDATE {table} SET streak = 0, fail_streak = COALESCE(fail_streak, 0) + 1 WHERE id = ?",
                            (r["id"],)
                        )
        conn.commit()
    finally:
        conn.close()

def get_task_last_history(user_id, task_type, task_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT action_date, action FROM task_history WHERE user_id=? AND task_type=? AND task_id=? ORDER BY action_date DESC, created_at DESC LIMIT 1",
        (user_id, task_type, task_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def get_all_task_history(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM task_history WHERE user_id=? ORDER BY action_date DESC, created_at DESC",
        (user_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

@retry_on_lock
def reset_user_progress(user_id):
    """
    Reset semua progres user, tetapi pertahankan struktur task dan folder.
    """
    conn = get_conn()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")

        # ========== 1. Reset kolom progres di users ==========
        conn.execute("""
            UPDATE users SET
                level = 1,
                xp = 0,
                hp = 50,
                max_hp = 50,
                mp = 30,
                max_mp = 30,
                gold = 0,
                gems = 10,
                longest_streak = 0,
                total_habits_done = 0,
                total_dailies_done = 0,
                total_todos_done = 0,
                total_xp_earned = 0,
                total_gold_earned = 0,
                boss_damage_bonus = 0,
                xp_multiplier = 1.0,
                gold_multiplier = 1.0,
                hp_damage_reduction = 0,
                has_revive = 0,
                mp_bonus = 0,
                sport_level = 1,
                sport_xp = 0,
                total_sport_points_earned = 0,
                total_tasks_completed = 0,
                total_gold_spent = 0,
                skill_buff_data = '{}',
                class_passive_buffs = '{}'
            WHERE id = ?
        """, (user_id,))

        # ========== 2. Reset habits, dailies, todos, sport ==========
        conn.execute("""
            UPDATE habits SET
                streak = 0,
                done_today = 0,
                counter_up = 0,
                counter_down = 0,
                last_done = NULL,
                last_action = ''
            WHERE user_id = ?
        """, (user_id,))

        conn.execute("""
            UPDATE dailies SET
                streak = 0,
                done_today = 0,
                last_done = NULL,
                last_action = ''
            WHERE user_id = ?
        """, (user_id,))

        conn.execute("UPDATE todos SET done = 0 WHERE user_id = ?", (user_id,))

        conn.execute("""
            UPDATE sport_activities SET
                streak = 0,
                done_today = 0,
                last_done = NULL
            WHERE user_id = ?
        """, (user_id,))

        # ========== 3. Hapus semua data progres yang punya user_id ==========
        tables_with_user_id = [
            "activity_log", "notifications", "task_history",
            "health_logs", "food_logs", "water_logs",
            "economy_items", "debts", "savings", "investments", "subscriptions",
            "user_pets", "inventory", "user_achievements",
            "boss_rewards", "food_achievements",
            "backup_codes"
        ]
        for table in tables_with_user_id:
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

        # ========== 4. Hapus data dari tabel yang tidak punya user_id ==========
        # guild_messages pakai sender_id
        conn.execute("DELETE FROM guild_messages WHERE sender_id = ?", (user_id,))
        # messages pakai sender_id atau receiver_id
        conn.execute("DELETE FROM messages WHERE sender_id = ? OR receiver_id = ?", (user_id, user_id))
        # guild_invites dan guild_requests punya user_id, tapi kita juga hapus
        conn.execute("DELETE FROM guild_invites WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_requests WHERE user_id = ?", (user_id,))
        # guild_leader_transfers punya old_leader_id
        conn.execute("DELETE FROM guild_leader_transfers WHERE old_leader_id = ?", (user_id,))
        # recipe_items? Kita hapus recipe dulu agar FK tidak error
        conn.execute("DELETE FROM recipe_items WHERE recipe_id IN (SELECT id FROM recipes WHERE user_id = ?)", (user_id,))
        conn.execute("DELETE FROM recipes WHERE user_id = ?", (user_id,))

        # ========== 5. Reset goals ke default ==========
        conn.execute("""
            INSERT OR REPLACE INTO user_nutrition_goals(user_id, daily_calories, daily_protein, daily_carbs, daily_fat)
            VALUES(?, 2000, 50, 250, 70)
        """, (user_id,))

        conn.execute("""
            INSERT OR REPLACE INTO user_water_goals(user_id, daily_ml)
            VALUES(?, 2000)
        """, (user_id,))

        conn.execute("""
            INSERT OR REPLACE INTO user_health_goals(user_id, daily_steps, daily_sleep_hours, height_cm, weight_kg, age, gender, activity_factor)
            VALUES(?, 10000, 7.0, 170, 70, 25, 'Laki-laki', 1.55)
        """, (user_id,))

        # ========== 6. Reset redeem_codes ==========
        conn.execute("UPDATE redeem_codes SET used_by = NULL, used_at = NULL WHERE used_by = ?", (user_id,))
        # P47: riwayat penukaran per-user ikut direset agar kode bisa ditukar ulang
        conn.execute("DELETE FROM redeem_code_redemptions WHERE user_id = ?", (user_id,))

        # ========== 7. Hapus teman? Tidak, biarkan hubungan tetap ==========
        # ========== 8. Security question? Biarkan, tidak direset ==========

        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        _foreign_keys_on(conn)
        conn.close()

def reset_progress_keep_assets(user_id):
    """Reset progres, tetapi pertahankan inventory, pets, task, dan folder."""
    conn = get_conn()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")

        # Reset statistik user (sama seperti reset_user_progress)
        conn.execute("""
            UPDATE users SET
                level = 1,
                xp = 0,
                hp = 50,
                max_hp = 50,
                mp = 30,
                max_mp = 30,
                gold = 0,
                gems = 10,
                longest_streak = 0,
                total_habits_done = 0,
                total_dailies_done = 0,
                total_todos_done = 0,
                total_xp_earned = 0,
                total_gold_earned = 0,
                boss_damage_bonus = 0,
                xp_multiplier = 1.0,
                gold_multiplier = 1.0,
                hp_damage_reduction = 0,
                has_revive = 0,
                mp_bonus = 0,
                sport_level = 1,
                sport_xp = 0,
                total_sport_points_earned = 0,
                total_tasks_completed = 0,
                total_gold_spent = 0,
                skill_buff_data = '{}',
                class_passive_buffs = '{}'
            WHERE id = ?
        """, (user_id,))

        # Reset habits, dailies, todos, sport (sama)
        conn.execute("""
            UPDATE habits SET
                streak = 0,
                done_today = 0,
                counter_up = 0,
                counter_down = 0,
                last_done = NULL,
                last_action = ''
            WHERE user_id = ?
        """, (user_id,))

        conn.execute("""
            UPDATE dailies SET
                streak = 0,
                done_today = 0,
                last_done = NULL,
                last_action = ''
            WHERE user_id = ?
        """, (user_id,))

        conn.execute("UPDATE todos SET done = 0 WHERE user_id = ?", (user_id,))

        conn.execute("""
            UPDATE sport_activities SET
                streak = 0,
                done_today = 0,
                last_done = NULL
            WHERE user_id = ?
        """, (user_id,))

        # Hapus data progres (kecuali inventory dan user_pets)
        tables_to_delete = [
            "activity_log", "notifications", "task_history",
            "health_logs", "food_logs", "water_logs",
            "economy_items", "debts", "savings", "investments", "subscriptions",
            "user_achievements",  # achievement direset agar bisa diraih lagi
            "boss_rewards", "food_achievements",
            "backup_codes"
        ]
        for table in tables_to_delete:
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

        # Hapus data chat, invite, request, recipe
        conn.execute("DELETE FROM guild_messages WHERE sender_id = ?", (user_id,))
        conn.execute("DELETE FROM messages WHERE sender_id = ? OR receiver_id = ?", (user_id, user_id))
        conn.execute("DELETE FROM guild_invites WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_requests WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM guild_leader_transfers WHERE old_leader_id = ?", (user_id,))
        conn.execute("DELETE FROM recipe_items WHERE recipe_id IN (SELECT id FROM recipes WHERE user_id = ?)", (user_id,))
        conn.execute("DELETE FROM recipes WHERE user_id = ?", (user_id,))

        # Reset goals
        conn.execute("""
            INSERT OR REPLACE INTO user_nutrition_goals(user_id, daily_calories, daily_protein, daily_carbs, daily_fat)
            VALUES(?, 2000, 50, 250, 70)
        """, (user_id,))

        conn.execute("""
            INSERT OR REPLACE INTO user_water_goals(user_id, daily_ml)
            VALUES(?, 2000)
        """, (user_id,))

        conn.execute("""
            INSERT OR REPLACE INTO user_health_goals(user_id, daily_steps, daily_sleep_hours, height_cm, weight_kg, age, gender, activity_factor)
            VALUES(?, 10000, 7.0, 170, 70, 25, 'Laki-laki', 1.55)
        """, (user_id,))

        # Reset redeem_codes
        conn.execute("UPDATE redeem_codes SET used_by = NULL, used_at = NULL WHERE used_by = ?", (user_id,))
        # P47: riwayat penukaran per-user ikut direset agar kode bisa ditukar ulang
        conn.execute("DELETE FROM redeem_code_redemptions WHERE user_id = ?", (user_id,))

        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        _foreign_keys_on(conn)
        conn.close()

def perform_rebirth(user_id):
    """Lakukan rebirth: cek syarat, reset progres (kecuali inventory/pet), beri buff permanen."""
    u = get_user(user_id)
    if not u:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_user_not_found")}

    conn = get_conn()
    # Syarat 1: minimal 10 achievement
    ach_count = conn.execute(
        "SELECT COUNT(*) FROM user_achievements WHERE user_id=? AND unlocked_at IS NOT NULL",
        (user_id,)
    ).fetchone()[0]
    if ach_count < 10:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_rebirth_achievements_required", count=10)}

    # Syarat 2: level >= 25
    if u["level"] < 25:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_rebirth_level_required", level=25)}

    # Syarat 3: minimal 2 pet
    pet_count = conn.execute("SELECT COUNT(*) FROM user_pets WHERE user_id=?", (user_id,)).fetchone()[0]
    if pet_count < 2:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_rebirth_pets_required", pets=2)}

    # Syarat 4: minimal 6 item di inventory
    item_count = conn.execute("SELECT COUNT(*) FROM inventory WHERE user_id=?", (user_id,)).fetchone()[0]
    if item_count < 6:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_rebirth_items_required", items=6)}
    conn.close()

    # Reset progres (pertahankan inventory, pet, task, folder)
    reset_progress_keep_assets(user_id)

    # Tambah rebirth_count
    conn2 = get_conn()
    conn2.execute("UPDATE users SET rebirth_count = rebirth_count + 1 WHERE id = ?", (user_id,))
    conn2.commit()
    conn2.close()

    # Recalculate buffs untuk mengaplikasikan bonus rebirth
    recalculate_all_buffs(user_id)

    new_count = get_user(user_id).get("rebirth_count", 0)
    add_notification(user_id, tr_db(user_id=user_id, key="db_rebirth_success", count=new_count), "levelup")

    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_rebirth_success", count=new_count), "rebirth_count": new_count}

def get_leaderboard_for_user(user_id):
    """Ambil leaderboard yang hanya menampilkan user sendiri, teman, dan anggota guild."""
    conn = get_conn()
    # Ambil ID teman yang sudah accepted
    friends = conn.execute(
        "SELECT friend_id FROM friends WHERE user_id=? AND status='accepted' "
        "UNION SELECT user_id FROM friends WHERE friend_id=? AND status='accepted'",
        (user_id, user_id)
    ).fetchall()
    friend_ids = [row[0] for row in friends]

    # Ambil guild_id user
    guild_row = conn.execute("SELECT guild_id FROM users WHERE id=?", (user_id,)).fetchone()
    guild_id = guild_row["guild_id"] if guild_row else None

    # Ambil anggota guild jika ada
    guild_member_ids = []
    if guild_id:
        members = conn.execute(
            "SELECT user_id FROM guild_members WHERE guild_id=?", (guild_id,)
        ).fetchall()
        guild_member_ids = [row[0] for row in members]

    # Gabungkan semua ID unik: user sendiri, teman, anggota guild
    all_ids = set([user_id] + friend_ids + guild_member_ids)
    if not all_ids:
        return []

    # Buat query dengan placeholders
    placeholders = ",".join("?" * len(all_ids))
    query = f"""
        SELECT id, username, display_name, level, total_xp_earned, gold,
               COALESCE(selected_title, '') as selected_title,
               COALESCE(sport_level, 1) as sport_level,
               (SELECT COUNT(*) FROM user_pets WHERE user_id=users.id) as pet_count,
               COALESCE(rebirth_count, 0) as rebirth_count,
               cloud_user_id
        FROM users
        WHERE id IN ({placeholders})
        AND is_admin = 0
        ORDER BY level DESC, total_xp_earned DESC
    """
    rows = conn.execute(query, tuple(all_ids)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def move_item_up(user_id, mode, item_id):
    """Tukar sort_order dengan item sebelumnya."""
    table_map = {...}  # sama
    tbl = table_map[mode]
    conn = get_conn()
    # Ambil item saat ini dan sebelumnya
    current = conn.execute(f"SELECT sort_order, folder_id FROM {tbl} WHERE id=?", (item_id,)).fetchone()
    if not current:
        return
    folder_id = current["folder_id"]
    prev = conn.execute(
        f"SELECT id, sort_order FROM {tbl} WHERE user_id=? AND folder_id IS ? AND sort_order < ? ORDER BY sort_order DESC LIMIT 1",
        (user_id, folder_id, current["sort_order"])
    ).fetchone()
    if prev:
        # Tukar sort_order
        conn.execute(f"UPDATE {tbl} SET sort_order=? WHERE id=?", (prev["sort_order"], item_id))
        conn.execute(f"UPDATE {tbl} SET sort_order=? WHERE id=?", (current["sort_order"], prev["id"]))
        conn.commit()
    conn.close()

def move_item_down(user_id, mode, item_id):
    """Tukar sort_order dengan item berikutnya."""
    # Analog

def move_item_to_folder(user_id, mode, item_id, target_folder_id):
    """Pindahkan item ke folder tertentu (untuk habit/daily/todo/sport/economy) 
       atau ubah meal_type (untuk food_logs)."""
    table_map = {
        "habit": "habits",
        "daily": "dailies",
        "todo": "todos",
        "sport": "sport_activities",
        "economy": "economy_items",
        "food": "food_logs"
    }
    tbl = table_map.get(mode)
    if not tbl:
        return
    
    conn = get_conn()
    now = datetime.now().isoformat()
    
    if mode == "food":
        # target_folder_id sebenarnya adalah meal_type
        valid_meals = ("breakfast", "lunch", "dinner", "snack", None)
        if target_folder_id not in valid_meals:
            target_folder_id = "snack"  # fallback
        conn.execute(
            f"UPDATE {tbl} SET meal_type=? WHERE id=? AND user_id=?",
            (target_folder_id, item_id, user_id)
        )
    else:
        conn.execute(
            f"UPDATE {tbl} SET folder_id=?, created_at=? WHERE id=? AND user_id=?",
            (target_folder_id, now, item_id, user_id)
        )
    
    conn.commit()
    conn.close()

def reorder_item(user_id, mode, item_id, direction, status=None):
    """Tukar sort_order dengan item di atas/bawah dalam folder dan status yang sama.
    status: untuk todo = done, untuk habit/daily/sport = done_today.
    """
    table_map = {
        "habit": "habits",
        "daily": "dailies",
        "todo": "todos",
        "sport": "sport_activities",
        "economy": "economy_items"
    }
    tbl = table_map.get(mode)
    if not tbl:
        return {"ok": False, "msg": "Mode tidak didukung"}

    # Tentukan kolom status berdasarkan mode
    if mode == "todo":
        status_col = "done"
    elif mode in ("habit", "daily", "sport"):
        status_col = "done_today"
    else:
        status_col = None

    conn = get_conn()
    try:
        # Ambil data item saat ini
        if status_col:
            current = conn.execute(
                f"SELECT folder_id, sort_order, {status_col} as status FROM {tbl} WHERE id=? AND user_id=?",
                (item_id, user_id)
            ).fetchone()
        else:
            current = conn.execute(
                f"SELECT folder_id, sort_order FROM {tbl} WHERE id=? AND user_id=?",
                (item_id, user_id)
            ).fetchone()
        if not current:
            return {"ok": False, "msg": "Item tidak ditemukan"}

        folder_id = current["folder_id"]
        current_order = current["sort_order"]
        current_status = current["status"] if status_col else None

        # Gunakan status dari parameter jika diberikan, atau status item saat ini
        target_status = status if status is not None else current_status

        # Cari item target (atas/bawah) dengan status yang sama (jika ada)
        if status_col is not None and target_status is not None:
            params = [user_id, folder_id, target_status, current_order]
            if direction == "up":
                query = f"""SELECT id, sort_order FROM {tbl}
                            WHERE user_id=? AND folder_id IS ? AND {status_col}=? AND sort_order < ?
                            ORDER BY sort_order DESC LIMIT 1"""
            else:
                query = f"""SELECT id, sort_order FROM {tbl}
                            WHERE user_id=? AND folder_id IS ? AND {status_col}=? AND sort_order > ?
                            ORDER BY sort_order ASC LIMIT 1"""
            target = conn.execute(query, tuple(params)).fetchone()
        else:
            # Tanpa status (misal economy)
            params = [user_id, folder_id, current_order]
            if direction == "up":
                query = f"""SELECT id, sort_order FROM {tbl}
                            WHERE user_id=? AND folder_id IS ? AND sort_order < ?
                            ORDER BY sort_order DESC LIMIT 1"""
            else:
                query = f"""SELECT id, sort_order FROM {tbl}
                            WHERE user_id=? AND folder_id IS ? AND sort_order > ?
                            ORDER BY sort_order ASC LIMIT 1"""
            target = conn.execute(query, tuple(params)).fetchone()

        if not target:
            return {"ok": True, "moved": False, "msg": "Sudah di posisi paling ujung"}

        # Tukar sort_order
        conn.execute(
            f"UPDATE {tbl} SET sort_order = ? WHERE id = ? AND user_id = ?",
            (target["sort_order"], item_id, user_id)
        )
        conn.execute(
            f"UPDATE {tbl} SET sort_order = ? WHERE id = ? AND user_id = ?",
            (current_order, target["id"], user_id)
        )
        conn.commit()
        return {"ok": True, "moved": True}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "msg": str(e)}
    finally:
        conn.close()

def reorder_item_relative(user_id, mode, source_id, target_id):
    """
    Pindahkan source_id ke posisi relatif terhadap target_id dalam folder yang sama.
    Jika source berada di atas target, pindahkan ke bawah target (after).
    Jika source berada di bawah target, pindahkan ke atas target (before).
    """
    table_map = {
        "habit": "habits",
        "daily": "dailies",
        "todo": "todos",
        "sport": "sport_activities",
        "economy": "economy_items"
    }
    tbl = table_map.get(mode)
    if not tbl:
        return {"ok": False}

    conn = get_conn()
    try:
        # Ambil folder_id source dan target
        source = conn.execute(
            f"SELECT folder_id FROM {tbl} WHERE id=? AND user_id=?",
            (source_id, user_id)
        ).fetchone()
        target = conn.execute(
            f"SELECT folder_id FROM {tbl} WHERE id=? AND user_id=?",
            (target_id, user_id)
        ).fetchone()
        if not source or not target or source["folder_id"] != target["folder_id"]:
            return {"ok": False}

        folder_id = source["folder_id"]

        # Ambil semua id item dalam folder, urutkan berdasarkan sort_order
        rows = conn.execute(
            f"SELECT id FROM {tbl} WHERE user_id=? AND folder_id IS ? ORDER BY sort_order",
            (user_id, folder_id)
        ).fetchall()
        item_ids = [r["id"] for r in rows]

        if source_id not in item_ids or target_id not in item_ids:
            return {"ok": False}

        src_idx = item_ids.index(source_id)
        tgt_idx = item_ids.index(target_id)

        if src_idx == tgt_idx:
            return {"ok": True}  # tidak ada perubahan

        # Hapus source dari list
        item_ids.pop(src_idx)

        # Cari indeks target yang baru (setelah source dihapus)
        new_tgt_idx = item_ids.index(target_id)

        if src_idx < tgt_idx:
            # Source berada di atas target → pindahkan ke bawah target
            insert_pos = new_tgt_idx + 1
        else:
            # Source berada di bawah target → pindahkan ke atas target
            insert_pos = new_tgt_idx

        item_ids.insert(insert_pos, source_id)

        # Update ulang sort_order secara berurutan
        for i, item_id in enumerate(item_ids, start=1):
            conn.execute(
                f"UPDATE {tbl} SET sort_order = ? WHERE id = ? AND user_id = ?",
                (i, item_id, user_id)
            )
        conn.commit()
        return {"ok": True}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "msg": str(e)}
    finally:
        conn.close()

# ========== NOTES CRUD ==========
def get_note_folders(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM note_folders WHERE user_id=? ORDER BY name",
        (user_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_note_folders_tree(user_id):
    """Ambil semua folder user dan bangun struktur tree (nested)."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM note_folders WHERE user_id=? ORDER BY name",
        (user_id,)
    ).fetchall()
    conn.close()

    folders = [dict(r) for r in rows]
    # Bangun mapping id -> node
    node_map = {f["id"]: {**f, "children": []} for f in folders}
    tree = []
    for f in folders:
        node = node_map[f["id"]]
        parent_id = f.get("parent_id")
        if parent_id is None:
            tree.append(node)
        else:
            parent = node_map.get(parent_id)
            if parent:
                parent["children"].append(node)
            else:
                # fallback: jika parent tidak ditemukan, taruh di root
                tree.append(node)
    return tree

def add_note_folder(user_id, name, icon="📁", parent_id=None):
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO note_folders(user_id, name, icon, parent_id) VALUES(?,?,?,?)",
        (user_id, name, icon, parent_id)
    )
    folder_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "folder_id": folder_id}

def update_note_folder(folder_id, user_id, name=None, icon=None):
    updates = []
    values = []
    if name is not None:
        updates.append("name=?")
        values.append(name)
    if icon is not None:
        updates.append("icon=?")
        values.append(icon)
    if not updates:
        return
    values.append(folder_id)
    values.append(user_id)
    conn = get_conn()
    conn.execute(
        f"UPDATE note_folders SET {', '.join(updates)} WHERE id=? AND user_id=?",
        values
    )
    conn.commit()
    conn.close()

def delete_note_folder(folder_id, user_id):
    conn = get_conn()
    conn.execute("DELETE FROM note_folders WHERE id=? AND user_id=?", (folder_id, user_id))
    conn.commit()
    conn.close()

def duplicate_note_folder(user_id, folder_id):
    """Duplikasi folder beserta semua subfolder dan isi notes-nya."""
    conn = get_conn()
    try:
        # Ambil data folder asli
        src = conn.execute(
            "SELECT name, icon, parent_id FROM note_folders WHERE id=? AND user_id=?",
            (folder_id, user_id)
        ).fetchone()
        if not src:
            return {"ok": False, "msg": "Folder tidak ditemukan"}
        
        new_name = src["name"]
        icon = src["icon"]
        parent_id = src["parent_id"]

        cur = conn.execute(
            "INSERT INTO note_folders(user_id, name, icon, parent_id) VALUES(?,?,?,?)",
            (user_id, new_name, icon, parent_id)
        )
        new_folder_id = cur.lastrowid

        # Duplikasi semua note dari folder asli ke folder baru
        notes = conn.execute(
            "SELECT title, content, is_archived FROM notes WHERE user_id=? AND folder_id=?",
            (user_id, folder_id)
        ).fetchall()
        for note in notes:
            conn.execute(
                "INSERT INTO notes(user_id, folder_id, title, content, is_archived) VALUES(?,?,?,?,?)",
                (user_id, new_folder_id, note["title"], note["content"], note["is_archived"])
            )

        # Duplikasi subfolder secara rekursif
        subfolders = conn.execute(
            "SELECT id FROM note_folders WHERE user_id=? AND parent_id=?",
            (user_id, folder_id)
        ).fetchall()
        for sub in subfolders:
            _duplicate_subfolder(conn, user_id, sub["id"], new_folder_id)

        conn.commit()
        return {"ok": True, "new_folder_id": new_folder_id, "msg": f"Folder '{new_name}' berhasil diduplikasi!"}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "msg": str(e)}
    finally:
        conn.close()

def _duplicate_subfolder(conn, user_id, src_folder_id, new_parent_id):
    """Fungsi internal rekursif untuk duplikasi subfolder."""
    src = conn.execute(
        "SELECT name, icon FROM note_folders WHERE id=? AND user_id=?",
        (src_folder_id, user_id)
    ).fetchone()
    if not src:
        return
    cur = conn.execute(
        "INSERT INTO note_folders(user_id, name, icon, parent_id) VALUES(?,?,?,?)",
        (user_id, src["name"], src["icon"], new_parent_id)
    )
    new_sub_id = cur.lastrowid

    # Duplikasi notes di subfolder
    notes = conn.execute(
        "SELECT title, content, is_archived FROM notes WHERE user_id=? AND folder_id=?",
        (user_id, src_folder_id)
    ).fetchall()
    for note in notes:
        conn.execute(
            "INSERT INTO notes(user_id, folder_id, title, content, is_archived) VALUES(?,?,?,?,?)",
            (user_id, new_sub_id, note["title"], note["content"], note["is_archived"])
        )

    # Proses sub-sub folder
    subsub = conn.execute(
        "SELECT id FROM note_folders WHERE user_id=? AND parent_id=?",
        (user_id, src_folder_id)
    ).fetchall()
    for s in subsub:
        _duplicate_subfolder(conn, user_id, s["id"], new_sub_id)

def update_note_folder_icon(folder_id, user_id, new_icon):
    conn = get_conn()
    conn.execute(
        "UPDATE note_folders SET icon=? WHERE id=? AND user_id=?",
        (new_icon, folder_id, user_id)
    )
    conn.commit()
    conn.close()
    return {"ok": True}

@retry_on_lock
@retry_on_lock
def reorder_notes(user_id, items):
    """Persist drag & drop order for notes.

    ``items``: list of ``{'id': <int>, 'folderId': <int|None>}`` (or raw ints)
    in the desired order. Remains same-folder: reassigns ``sort_order = index``
    (0..n) per id; if a ``folderId`` is supplied it is also persisted. Returns
    ``{'ok': True}``.
    """
    conn = get_conn()
    try:
        for idx, itm in enumerate(items or []):
            try:
                if isinstance(itm, dict):
                    nid_int = int(itm.get("id"))
                else:
                    nid_int = int(itm)
            except (TypeError, ValueError):
                continue
            fid = itm.get("folderId") if isinstance(itm, dict) and "folderId" in itm else (
                itm.get("folder_id") if isinstance(itm, dict) else None)
            if fid in (None, "", "null"):
                conn.execute(
                    "UPDATE notes SET sort_order=?, updated_at=datetime('now') WHERE id=? AND user_id=?",
                    (idx, nid_int, user_id))
            else:
                try:
                    fid = int(fid)
                except (TypeError, ValueError):
                    continue
                conn.execute(
                    "UPDATE notes SET sort_order=?, folder_id=?, updated_at=datetime('now') WHERE id=? AND user_id=?",
                    (idx, fid, nid_int, user_id))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


def get_notes(user_id, folder_id=None, include_archived=False):
    conn = get_conn()
    query = "SELECT * FROM notes WHERE user_id=?"
    params = [user_id]
    if folder_id == -1:
        query += " AND folder_id IS NULL"
    elif folder_id is not None:
        query += " AND folder_id=?"
        params.append(folder_id)
    # jika folder_id is None, tidak ada filter folder
    if not include_archived:
        query += " AND is_archived=0"
    query += " ORDER BY sort_order ASC, updated_at DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_note(note_id, user_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM notes WHERE id=? AND user_id=?",
        (note_id, user_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def add_note(user_id, folder_id, title, content=""):
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO notes(user_id, folder_id, title, content, zoom_level) VALUES(?,?,?,?,?)",
        (user_id, folder_id, title, content, 100)
    )
    note_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "note_id": note_id}

def update_note(note_id, user_id, title=None, content=None, folder_id=None, zoom_level=None, pinned=None):
    updates = []
    values = []
    if title is not None:
        updates.append("title=?")
        values.append(title)
    if content is not None:
        updates.append("content=?")
        values.append(content)
    if folder_id is not None:
        updates.append("folder_id=?")
        values.append(folder_id)
    if zoom_level is not None:
        updates.append("zoom_level=?")
        values.append(zoom_level)
    if pinned is not None:
        updates.append("pinned=?")
        values.append(1 if pinned else 0)
    if not updates:
        return
    updates.append("updated_at=datetime('now')")
    values.append(note_id)
    values.append(user_id)
    conn = get_conn()
    conn.execute(
        f"UPDATE notes SET {', '.join(updates)} WHERE id=? AND user_id=?",
        values
    )
    conn.commit()
    conn.close()

def duplicate_note(user_id, note_id, dest_folder_id=None):
    """Duplikasi catatan. P53:
    - dest_folder_id None (default) = folder note SUMBER (dulu jatuh ke root "All Notes").
    - Judul TANPA sufiks " (Copy)" (permintaan user #10).
    - sort_order disisipkan TEPAT SETELAH note sumber (normalisasi urutan folder dulu,
      lalu geser sisanya) sehingga duplikat muncul di sebelah aslinya.
    """
    conn = get_conn()
    src = conn.execute("SELECT title, content, is_archived, folder_id FROM notes WHERE id=? AND user_id=?", (note_id, user_id)).fetchone()
    if not src:
        conn.close()
        return {"ok": False, "msg": "Catatan tidak ditemukan"}
    # Default: folder yang sama dengan note sumber.
    dest = dest_folder_id if dest_folder_id is not None else src["folder_id"]
    if dest is not None:
        chk = conn.execute("SELECT id FROM note_folders WHERE id=? AND user_id=?", (dest, user_id)).fetchone()
        if not chk:
            conn.close()
            return {"ok": False, "msg": "Folder tujuan tidak valid"}
    # P53: normalisasi sort_order folder tujuan sesuai urutan tampilan saat ini
    # (sort_order ASC, updated_at DESC — legacy semua 0).
    rows = conn.execute(
        "SELECT id FROM notes WHERE user_id=? AND folder_id IS ? ORDER BY sort_order ASC, updated_at DESC",
        (user_id, dest)
    ).fetchall()
    ids = [r["id"] for r in rows]
    for idx, nid in enumerate(ids):
        conn.execute("UPDATE notes SET sort_order=? WHERE id=?", (idx, nid))
    # Posisi sisipan: tepat setelah note sumber (atau di akhir bila sumber tak ada di folder tujuan).
    pos = ids.index(note_id) + 1 if note_id in ids else len(ids)
    conn.execute(
        "UPDATE notes SET sort_order = sort_order + 1 WHERE user_id=? AND folder_id IS ? AND sort_order >= ?",
        (user_id, dest, pos)
    )
    cur = conn.execute(
        "INSERT INTO notes(user_id, folder_id, title, content, is_archived, sort_order) VALUES(?,?,?,?,?,?)",
        (user_id, dest, src["title"], src["content"], src["is_archived"], pos)
    )
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    dup_title = src["title"]
    return {"ok": True, "new_note_id": new_id, "folder_id": dest,
            "msg": f"Catatan '{dup_title}' berhasil diduplikasi!"}

def delete_note(note_id, user_id):
    purge_trash()
    conn = get_conn()
    trash_id = _stash_before_delete(conn, user_id, "notes", note_id, "note")
    conn.execute("DELETE FROM notes WHERE id=? AND user_id=?", (note_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True, "trash_id": trash_id}

def archive_note(note_id, user_id, archived):
    conn = get_conn()
    conn.execute(
        "UPDATE notes SET is_archived=?, updated_at=datetime('now') WHERE id=? AND user_id=?",
        (1 if archived else 0, note_id, user_id)
    )
    conn.commit()
    conn.close()

# ========== NOTE ATTACHMENTS (P54) =========
def add_note_attachment(user_id, note_id, file_name, mime, size, kind, storage_path):
    """Metadata lampiran catatan (file fisik ditangani api_server)."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO note_attachments(note_id, user_id, file_name, mime, size, kind, storage_path) VALUES(?,?,?,?,?,?,?)",
        (note_id, user_id, file_name, mime or "", int(size or 0), kind or "file", storage_path)
    )
    att_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "attachment": {"id": att_id, "noteId": note_id, "fileName": file_name,
            "mime": mime or "", "size": int(size or 0), "kind": kind or "file"}}

def get_note_attachments(user_id, note_id=None):
    conn = get_conn()
    if note_id is None:
        rows = conn.execute("SELECT * FROM note_attachments WHERE user_id=? ORDER BY id DESC", (user_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM note_attachments WHERE user_id=? AND note_id=? ORDER BY id DESC", (user_id, note_id)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_note_attachment(user_id, attachment_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM note_attachments WHERE id=? AND user_id=?", (attachment_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None

def delete_note_attachment(user_id, attachment_id):
    conn = get_conn()
    row = conn.execute("SELECT id FROM note_attachments WHERE id=? AND user_id=?", (attachment_id, user_id)).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": "Lampiran tidak ditemukan"}
    conn.execute("DELETE FROM note_attachments WHERE id=?", (attachment_id,))
    conn.commit()
    conn.close()
    return {"ok": True}

# ========== REMINDERS CRUD ==========
def get_reminders(user_id, active_only=False):
    conn = get_conn()
    query = "SELECT * FROM reminders WHERE user_id=?"
    params = [user_id]
    if active_only:
        query += " AND is_active=1"
    query += " ORDER BY reminder_datetime ASC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_reminder(reminder_id, user_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM reminders WHERE id=? AND user_id=?",
        (reminder_id, user_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def add_reminder(user_id, title, description, reminder_datetime, sound_type="default", sound_file=None, repeat_type="none", repeat_days=""):
    conn = get_conn()
    cur = conn.execute(
        """INSERT INTO reminders(user_id, title, description, reminder_datetime, sound_type, sound_file, repeat_type, repeat_days)
           VALUES(?,?,?,?,?,?,?,?)""",
        (user_id, title, description, reminder_datetime, sound_type, sound_file, repeat_type, repeat_days)
    )
    reminder_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "reminder_id": reminder_id}

def update_reminder(reminder_id, user_id, **kwargs):
    fields = []
    values = []
    for key, value in kwargs.items():
        if key in ("title", "description", "reminder_datetime", "sound_type", "sound_file", "is_active", "triggered", "repeat_type", "repeat_days", "repeat_until"):
            fields.append(f"{key}=?")
            values.append(value)
    if not fields:
        return
    values.append(reminder_id)
    values.append(user_id)
    conn = get_conn()
    conn.execute(
        f"UPDATE reminders SET {', '.join(fields)} WHERE id=? AND user_id=?",
        values
    )
    conn.commit()
    conn.close()

def delete_reminder(reminder_id, user_id):
    conn = get_conn()
    conn.execute("DELETE FROM reminders WHERE id=? AND user_id=?", (reminder_id, user_id))
    conn.commit()
    conn.close()

def get_pending_reminders(user_id):
    """Ambil reminder yang harus dipicu (waktu <= sekarang, aktif, belum terpicu)"""
    conn = get_conn()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute(
        """SELECT * FROM reminders
           WHERE user_id=? AND is_active=1 AND triggered=0 AND reminder_datetime <= ?
           ORDER BY reminder_datetime ASC""",
        (user_id, now)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def mark_reminder_triggered(reminder_id, user_id):
    conn = get_conn()
    conn.execute(
        "UPDATE reminders SET triggered=1 WHERE id=? AND user_id=?",
        (reminder_id, user_id)
    )
    conn.commit()
    conn.close()

def reset_reminder_triggered(reminder_id, user_id):
    """Reset triggered untuk reminder yang sudah lewat (misal untuk besok)"""
    conn = get_conn()
    conn.execute(
        "UPDATE reminders SET triggered=0 WHERE id=? AND user_id=?",
        (reminder_id, user_id)
    )
    conn.commit()
    conn.close()

def create_reminder_from_special_day(user_id, event_id, days_before=None, time_str="09:00"):
    """A12: buat/perbarui pengingat dari hari istimewa Love Space.

    `event_id` menerima:
      · id acara Love Space (angka), atau
      · kunci profil: "my_birthdate" | "partner_birthdate" | "start_date"
        (ulang tahun kamu/pasangan & hari jadi hubungan — sumber yang sama
        dipakai `upcoming_relationship_events`).

    Perilaku:
      · tanggal pengingat = kejadian berikutnya − `days_before` (default: nilai
        `remind_days_before` acara, atau 7 hari untuk hari istimewa tahunan);
      · `repeat_type='yearly'` bila kejadiannya berulang tahunan, selain itu 'none';
      · **idempoten** lewat `source_ref` — klik dua kali memperbarui pengingat yang
        sama (judul, tanggal, ulangi) dan menghidupkannya kembali, bukan menumpuk.

    Mengembalikan dict: {ok, already, updated, reminder_id, reminder_date,
    days_before, repeat_type, title}.
    """
    from datetime import date as _d
    today = _d.today()
    key = str(event_id or "").strip()
    if not key:
        return {"ok": False, "code": "bad_event"}

    profile_keys = {
        "my_birthdate": ("my_birthdate", "my_name"),
        "partner_birthdate": ("partner_birthdate", "partner_name"),
        "start_date": ("start_date", None),
    }
    source_ref = ""
    title = ""
    category = "date"
    notes = ""
    raw_date = ""
    recurring = "none"

    if key in profile_keys:
        col, name_col = profile_keys[key]
        try:
            prof = get_relationship_profile(user_id) or {}
        except Exception:
            prof = {}
        raw_date = str(prof.get(col) or "")[:10]
        if not raw_date:
            return {"ok": False, "code": "no_date"}
        recurring = "yearly"
        source_ref = f"love_profile:{key}"
        if key == "start_date":
            title = tr_db(user_id=user_id, key="love_reminder_anniversary")
            category = "anniversary"
        else:
            who = (prof.get(name_col) or "").strip()
            title = tr_db(user_id=user_id, key="love_reminder_birthday",
                          name=who or tr_db(user_id=user_id, key="love_partner_not_set"))
            category = "birthday"
    else:
        try:
            ev_id = int(key)
        except (TypeError, ValueError):
            return {"ok": False, "code": "bad_event"}
        ev = get_relationship_event(user_id, ev_id)
        if not ev:
            return {"ok": False, "code": "not_found"}
        raw_date = str(ev.get("event_date") or "")[:10]
        recurring = _love_recurring_norm(ev.get("recurring"))
        source_ref = f"love_event:{ev_id}"
        title = (ev.get("title") or "").strip() or tr_db(user_id=user_id, key="love_create_reminder")
        category = ev.get("category") or "date"
        notes = (ev.get("notes") or "").strip()[:400]
        if days_before is None:
            try:
                days_before = int(ev.get("remind_days_before") or 0) or None
            except (TypeError, ValueError):
                days_before = None

    nxt = _love_next_occurrence(raw_date, recurring, today)
    if not nxt:
        return {"ok": False, "code": "no_date"}

    # default H-n: 7 hari untuk tahunan (siap-siap hadiah), 1 hari untuk sekali jalan.
    try:
        days_before = int(days_before) if days_before is not None else (7 if recurring == "yearly" else 1)
    except (TypeError, ValueError):
        days_before = 7 if recurring == "yearly" else 1
    days_before = max(0, min(365, days_before))

    when_date = _love_date_add_days(nxt, -days_before)
    stamp_time = (str(time_str or "09:00").strip() or "09:00")
    if len(stamp_time) == 5:
        stamp_time += ":00"
    stamp = f"{when_date} {stamp_time}"
    repeat_type = "yearly" if recurring == "yearly" else "none"
    description = notes or tr_db(user_id=user_id, key="love_reminder_from_love")

    conn = get_conn()
    existing = conn.execute(
        "SELECT * FROM reminders WHERE user_id=? AND source_ref=? ORDER BY id LIMIT 1",
        (user_id, source_ref)).fetchone()
    if existing:
        conn.execute(
            "UPDATE reminders SET title=?, description=?, reminder_datetime=?, repeat_type=?, "
            "repeat_days='', is_active=1, triggered=0 WHERE id=? AND user_id=?",
            (title, description, stamp, repeat_type, int(existing["id"]), user_id))
        conn.commit()
        rid = int(existing["id"])
        conn.close()
        return {"ok": True, "already": True, "updated": True, "reminder_id": rid,
                "reminder_date": when_date, "days_before": days_before,
                "repeat_type": repeat_type, "title": title, "category": category,
                "next_date": nxt, "source_ref": source_ref}
    cur = conn.execute(
        """INSERT INTO reminders(user_id,title,description,reminder_datetime,sound_type,
                                 sound_file,repeat_type,repeat_days,source_ref)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (user_id, title, description, stamp, "default", None, repeat_type, "", source_ref))
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return {"ok": True, "already": False, "updated": False, "reminder_id": rid,
            "reminder_date": when_date, "days_before": days_before,
            "repeat_type": repeat_type, "title": title, "category": category,
            "next_date": nxt, "source_ref": source_ref}


def get_next_reminder_datetime(current_dt_str, repeat_type, repeat_days, repeat_until=None):
    """
    Hitung tanggal/waktu berikutnya berdasarkan repeat_type.
    - repeat_type: 'none', 'daily', 'weekly', 'monthly' (tidak dipakai UI), 'yearly', 'custom'
    - repeat_days: string angka hari (0=Senin, 6=Minggu) dipisah koma, misal "0,2,4"
    - repeat_until: tanggal akhir (YYYY-MM-DD) atau None
    Mengembalikan string datetime baru (YYYY-MM-DD HH:MM:SS) atau None jika tidak ada (sudah melewati repeat_until)
    """
    if repeat_type == 'none':
        return None

    # A12: nilai waktu bisa saja tidak valid (mis. baris lama/rusak). Sebelumnya
    # strptime langsung dipakai sehingga satu baris rusak membuat seluruh proses
    # pengingat gagal; kini baris seperti itu dilewati (dianggap tidak berulang).
    try:
        current_dt = datetime.strptime(str(current_dt_str).strip()[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    time_part = current_dt.strftime("%H:%M:%S")

    # Hitung next date
    if repeat_type == 'daily':
        next_dt = current_dt + timedelta(days=1)
    elif repeat_type == 'weekly':
        next_dt = current_dt + timedelta(days=7)
    elif repeat_type == 'yearly':
        # A12: ulang tahun / anniversary — tambah 1 tahun dengan aman untuk 29 Feb
        # (tahun non-kabisat → 28 Feb, pola yang sama dipakai _love_next_occurrence).
        year = current_dt.year + 1
        try:
            next_dt = current_dt.replace(year=year)
        except ValueError:
            next_dt = current_dt.replace(year=year, day=28)
    elif repeat_type == 'custom':
        if not repeat_days:
            return None
        days_list = [int(d.strip()) for d in repeat_days.split(',') if d.strip()]
        if not days_list:
            return None
        # Cari hari berikutnya yang ada di days_list
        current_weekday = current_dt.weekday()  # 0=Senin, 6=Minggu
        for offset in range(1, 8):
            candidate = current_dt + timedelta(days=offset)
            if candidate.weekday() in days_list:
                next_dt = candidate
                break
        else:
            # Tidak ada hari yang cocok dalam 7 hari ke depan (seharusnya tidak terjadi)
            return None
    else:
        return None

    # Jika repeat_until, cek apakah next_dt melewati batas
    if repeat_until:
        # A12: `repeat_until` bisa berupa 'YYYY-MM-DD' (input tanggal UI) MAUPUN
        # 'YYYY-MM-DD HH:MM:SS' (nilai yang tersimpan apa adanya), dan bisa saja
        # tidak terbaca. Sebelumnya strptime langsung dipakai → ValueError membuat
        # seluruh perhitungan pengingat gagal. Kini batasnya hanya dipakai bila
        # valid; selain itu diabaikan (dianggap tanpa batas akhir).
        until_date = None
        try:
            until_date = datetime.strptime(str(repeat_until).strip()[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            until_date = None
        if until_date and next_dt.date() > until_date:
            return None

    # Gabungkan dengan waktu dari reminder asli
    next_dt_str = next_dt.strftime("%Y-%m-%d") + " " + time_part
    return next_dt_str

# ═══════════════════════════════════════════════════════════════════
#  CALENDAR NOTES
# ═══════════════════════════════════════════════════════════════════
@retry_on_lock
def list_calendar_agenda(user_id, date_str):
    """Return one day's local agenda in time order, untimed entries last."""
    _validate_agenda_date(date_str)
    conn = get_conn()
    return [dict(r) for r in conn.execute(
        "SELECT * FROM calendar_agenda_items WHERE user_id=? AND agenda_date=? "
        "ORDER BY local_time IS NULL, local_time, created_at, id", (user_id, date_str))]


def _validate_agenda_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid_date")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid_date") from None


def save_calendar_agenda(user_id, item_id, date_str, title, description='', local_time=None, completed=False, reminder_enabled=False):
    """Idempotent, account-scoped local agenda upsert; rejects ownership collisions."""
    try:
        item_id = str(uuid.UUID(str(item_id)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("invalid_id") from None
    _validate_agenda_date(date_str)
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError("invalid_title")
    if not isinstance(description, str) or len(description) > 10000:
        raise ValueError("invalid_description")
    if local_time in ('', None):
        local_time = None
    elif not isinstance(local_time, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", local_time):
        raise ValueError("invalid_time")
    if not isinstance(completed, bool):
        raise ValueError("invalid_completion")
    if not isinstance(reminder_enabled, bool) or (reminder_enabled and not local_time):
        raise ValueError("invalid_reminder")
    conn = get_conn()
    try:
        existing = conn.execute("SELECT * FROM calendar_agenda_items WHERE id=?", (item_id,)).fetchone()
        if existing and existing['user_id'] != user_id:
            raise ValueError("invalid_id")
        reset = not existing or (existing['agenda_date'] != date_str or existing['local_time'] != local_time
                                  or not existing['reminder_enabled'] or existing['completed'])
        conn.execute("""INSERT INTO calendar_agenda_items(id,user_id,agenda_date,title,description,local_time,completed,reminder_enabled)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            agenda_date=excluded.agenda_date,title=excluded.title,description=excluded.description,
            local_time=excluded.local_time,completed=excluded.completed,reminder_enabled=excluded.reminder_enabled,
            reminder_delivered_at=CASE WHEN ? THEN NULL ELSE reminder_delivered_at END,
            reminder_error=CASE WHEN ? THEN NULL ELSE reminder_error END,updated_at=datetime('now')
            WHERE calendar_agenda_items.user_id=excluded.user_id""",
            (item_id, user_id, date_str, title.strip(), description, local_time, int(completed), int(reminder_enabled), int(reset), int(reset)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {'ok': True, 'id': item_id}


def delete_calendar_agenda(user_id, item_id):
    conn = get_conn()
    conn.execute("DELETE FROM calendar_agenda_items WHERE id=? AND user_id=?", (str(item_id), user_id))
    conn.commit()
    return {'ok': True}


@retry_on_lock
def get_calendar_notes(user_id, year=None, month=None):
    """Ambil catatan kalender untuk user, opsional filter tahun/bulan."""
    conn = get_conn()
    query = "SELECT note_date, note FROM calendar_notes WHERE user_id = ?"
    params = [user_id]
    if year is not None and month is not None:
        start_date = f"{year:04d}-{month:02d}-01"
        # akhir bulan
        from calendar import monthrange
        last_day = monthrange(year, month)[1]
        end_date = f"{year:04d}-{month:02d}-{last_day:02d}"
        query += " AND note_date BETWEEN ? AND ?"
        params.extend([start_date, end_date])
    elif year is not None:
        start_date = f"{year:04d}-01-01"
        end_date = f"{year:04d}-12-31"
        query += " AND note_date BETWEEN ? AND ?"
        params.extend([start_date, end_date])
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return {row["note_date"]: row["note"] for row in rows}

@retry_on_lock
def get_calendar_note(user_id, date_str):
    """Ambil catatan untuk satu tanggal."""
    conn = get_conn()
    row = conn.execute("SELECT note FROM calendar_notes WHERE user_id = ? AND note_date = ?", (user_id, date_str)).fetchone()
    conn.close()
    return row["note"] if row else ""

@retry_on_lock
def save_calendar_note(user_id, date_str, note):
    """Simpan atau update catatan untuk tanggal tertentu."""
    conn = get_conn()
    conn.execute(
        """INSERT INTO calendar_notes(user_id, note_date, note, updated_at)
           VALUES(?,?,?,datetime('now'))
           ON CONFLICT(user_id, note_date) DO UPDATE SET note=excluded.note, updated_at=datetime('now')""",
        (user_id, date_str, note)
    )
    conn.commit()
    conn.close()

@retry_on_lock
def delete_calendar_note(user_id, date_str):
    """Hapus catatan untuk tanggal tertentu."""
    conn = get_conn()
    conn.execute("DELETE FROM calendar_notes WHERE user_id = ? AND note_date = ?", (user_id, date_str))
    conn.commit()
    conn.close()

_checkpoint_timer = None
_checkpoint_interval = 300

def start_periodic_checkpoint(interval=300):
    # C06: default 5 menit; interval disimpan & dipakai ulang (dulu re-arm
    # hardcoded 10 detik sehingga argumen diabaikan). Desktop memanggil (10).
    global _checkpoint_timer, _checkpoint_interval
    if _checkpoint_timer:
        return
    _checkpoint_interval = max(5, int(interval or 300))
    _checkpoint_timer = threading.Timer(_checkpoint_interval, _do_checkpoint)
    _checkpoint_timer.daemon = True
    _checkpoint_timer.start()

def _do_checkpoint():
    global _checkpoint_timer
    try:
        _c = sqlite3.connect(DB_PATH, timeout=60.0)
        _c.execute("PRAGMA wal_checkpoint(PASSIVE)")
        _c.close()  # koneksi langsung (bukan pooled) -> hindari bocor di thread Timer
    except:
        pass
    try:
        iv = max(5, int(globals().get("_checkpoint_interval") or 300))
    except Exception:
        iv = 300
    _checkpoint_timer = threading.Timer(iv, _do_checkpoint)
    _checkpoint_timer.daemon = True
    _checkpoint_timer.start()

def stop_periodic_checkpoint():
    global _checkpoint_timer
    if _checkpoint_timer:
        _checkpoint_timer.cancel()
        _checkpoint_timer = None
    force_checkpoint()

# ========== GET ALL ACTIVE BUFFS ==========
def format_buff_number(value, lang="en"):
    """Format a display-only number, never modifying the stored game value."""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return "0"
        number = number.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if not number:
            number = abs(number)
        text = format(number, "f").rstrip("0").rstrip(".") if number % 1 else format(number, ".0f")
        return text.replace(".", ",") if lang == "id" else text
    except (InvalidOperation, ValueError, TypeError):
        return "0"


def get_all_active_buffs(user_id):
    """Localized text for legacy Qt callers, derived from structured values."""
    result = []
    for item in get_active_buffs_structured(user_id):
        params = {key: value for key, value in item.items() if key != "key"}
        label = tr_db(user_id=user_id, key=item["key"], **params)
        prefix = tr_db(user_id=user_id, key="d05_detail_label" if item.get("section") == "detail" else "d05_total_label")
        result.append(f"{prefix}: {label}")
    return result


def get_active_buffs_structured(user_id):
    """Buff aktif user dalam bentuk terstruktur (key + params) untuk i18n React.

    Parity dengan get_all_active_buffs() (string Indonesia, dipakai PyQt), tapi
    mengembalikan list dict {"key": ..., **params} supaya React bisa merender
    label lewat translation key id/en (P30: navbar menampilkan SELURUH buff aktif).
    """
    u = get_user(user_id)
    if not u:
        return []
    items = []

    section = "total"
    def add(key, **params):
        items.append({"key": key, "section": section, **params})

    lang = u.get("language") or "id"
    fmt = lambda value: format_buff_number(value, lang)
    # Aggregate effects are taken directly from the actual stored character stats.
    if u.get("xp_multiplier", 1.0) > 1.0:
        add("buff_xp_multiplier", value=fmt(u["xp_multiplier"]))
    if u.get("gold_multiplier", 1.0) > 1.0:
        add("buff_gold_multiplier", value=fmt(u["gold_multiplier"]))
    if u.get("boss_damage_bonus", 0) > 0:
        add("buff_boss_damage", value=fmt(u["boss_damage_bonus"]))
    if u.get("hp_damage_reduction", 0) > 0:
        add("buff_hp_reduction", value=fmt(u["hp_damage_reduction"]))
    if u.get("mp_bonus", 0) > 0:
        add("buff_mp_bonus", value=fmt(u["mp_bonus"]))
    if u.get("has_revive", 0):
        add("buff_revive")
    if u.get("crit_chance", 10) > 10:
        add("buff_crit_chance", value=fmt(u["crit_chance"] - 10))
    if u.get("block_chance", 20) > 20:
        add("buff_block_chance", value=fmt(u["block_chance"] - 20))
    if u.get("block_strength", 10) > 10:
        add("buff_block_strength", value=fmt(u["block_strength"] - 10))

    # 10. Spyglass
    if u.get("has_spyglass", 0):
        add("buff_spyglass")

    # Everything below explains a source or an independent conditional effect;
    # it must not be summed again with the aggregates above.
    section = "detail"
    effect_labels = (("xp_pct", "d05_pet_xp"), ("gold_pct", "d05_pet_gold"),
                     ("boss_dmg", "d05_pet_damage"), ("hp_reduc", "d05_pet_reduction"),
                     ("mp_bonus", "d05_effect_mp"), ("crit_chance", "d05_effect_crit"),
                     ("block_chance", "d05_effect_block"), ("block_strength", "d05_effect_block_strength"))
    def effect_text(effects, scale=1.0, equipment=False):
        labels = []
        for field, key in effect_labels:
            value = (effects or {}).get(field, 0) * scale
            # Recalculation truncates each equipped item's MP contribution.
            if field == "mp_bonus" and equipment:
                value = int(value)
            if value:
                labels.append(tr_db(user_id=user_id, key=key, value=fmt(value)))
        if (effects or {}).get("revive"):
            labels.append(tr_db(user_id=user_id, key="buff_revive"))
        return ", ".join(labels)

    conn = get_conn()
    equipment = conn.execute("""SELECT item_id, MAX(COALESCE(enchant_level,0)) AS level
        FROM inventory WHERE user_id=? AND equipped=1 GROUP BY item_id ORDER BY item_id""", (user_id,)).fetchall()
    talents = conn.execute("SELECT talent_key FROM user_talents WHERE user_id=? ORDER BY talent_key", (user_id,)).fetchall()
    conn.close()
    for equipped in equipment:
        item = SHOP_ITEMS.get(equipped["item_id"], {})
        effects = effect_text(item.get("buff", {}), 1 + ENCHANT_BUFF_BONUS * equipped["level"], True)
        if equipped["item_id"] == "spyglass":
            effects = ", ".join(filter(None, (effects, tr_db(user_id=user_id, key="buff_spyglass"))))
        if effects:
            add("d05_source_equipment", name=item.get("name", equipped["item_id"]), bonus=effects)
    for unlocked in talents:
        talent = TALENTS.get(unlocked["talent_key"], {})
        # recalculate_all_buffs currently applies only these five talent keys.
        effects = {k: v for k, v in talent.get("buff", {}).items()
                   if k in ("xp_pct", "gold_pct", "boss_dmg", "hp_reduc", "mp_bonus")}
        label = effect_text(effects)
        if label:
            name = talent.get("name") or (unlocked["talent_key"], unlocked["talent_key"])
            add("d05_source_talent", name=name[0 if lang == "id" else 1], bonus=label)

    # 11. Guild buffs
    guild_id = u.get("guild_id")
    if guild_id:
        conn = get_conn()
        g = conn.execute(
            "SELECT buff_xp, buff_gold, buff_damage, crit_chance FROM guilds WHERE id=?",
            (guild_id,),
        ).fetchone()
        conn.close()
        if g:
            if g["buff_xp"] > 0:
                add("buff_guild_xp", value=fmt(g["buff_xp"]))
            if g["buff_gold"] > 0:
                add("buff_guild_gold", value=fmt(g["buff_gold"]))
            if g["buff_damage"] > 0:
                add("buff_guild_damage", value=fmt(g["buff_damage"]))
            if g["crit_chance"] > 0:
                add("buff_guild_crit", value=fmt(g["crit_chance"]))

    # Match recalculate_all_buffs: every active pet contributes its scaled
    # base effects, not the unscaled marketing description in the catalog.
    conn = get_conn()
    active_pets = conn.execute("SELECT pet_id, level FROM user_pets WHERE user_id=? AND is_active=1 ORDER BY id", (user_id,)).fetchall()
    conn.close()
    pet_keys = (("xp_pct", "d05_pet_xp"), ("gold_pct", "d05_pet_gold"),
                ("boss_dmg", "d05_pet_damage"), ("hp_reduc", "d05_pet_reduction"))
    for active_pet in active_pets:
        pet = PETS_DATA.get(active_pet["pet_id"], {})
        level = int(active_pet["level"] or 1)
        scale = 1 + (level - 1) * 0.05
        bonus = []
        for key, label in pet_keys:
            value = (pet.get("base_buff") or {}).get(key, 0) * scale
            if value:
                bonus.append(tr_db(user_id=user_id, key=label, value=fmt(value)))
        add("buff_pet", name=(pet.get("name_id") if lang == "id" else pet.get("name")) or active_pet["pet_id"],
            level=level, bonus=", ".join(bonus) or tr_db(user_id=user_id, key="d05_pet_no_bonus"))

    # 13. Class passive
    class_buffs = get_class_passive_buffs(user_id)
    if class_buffs.get("hp_multiplier", 1.0) > 1.001:
        add("buff_class_hp", value=fmt((class_buffs["hp_multiplier"] - 1) * 100))
    if class_buffs.get("hp_reduc", 0):
        add("d09_passive_healer", value=fmt(class_buffs["hp_reduc"]))
    if class_buffs.get("boss_dmg", 0):
        add("d09_passive_rogue", value=fmt(class_buffs["boss_dmg"]))

    if class_buffs.get("xp_multiplier", 1.0) != 1.0:
        add("d05_source_class_xp", value=fmt((class_buffs["xp_multiplier"] - 1) * 100))
    if class_buffs.get("gold_multiplier", 1.0) != 1.0:
        add("d05_source_class_gold", value=fmt((class_buffs["gold_multiplier"] - 1) * 100))

    # 14. Skill buffs aktif
    skill_buffs = get_skill_buffs(user_id)
    current_boss = skill_buffs.get('d09_boss')
    try:
        show_shield = not isinstance(current_boss, dict) or (
            current_boss.get('class') == u.get('avatar_class') and int(current_boss.get('expires', 0)) > int(time.time()))
    except (ValueError, TypeError):
        show_shield = False
    if skill_buffs.get("shield_active") and show_shield:
        add("buff_skill_shield")
    if skill_buffs.get("xp_multiplier") and skill_buffs.get("xp_remaining", 0) > 0:
        add("d05_skill_xp", value=fmt((skill_buffs["xp_multiplier"] - 1) * 100), remaining=int(skill_buffs["xp_remaining"]))
    if skill_buffs.get("gold_multiplier") and skill_buffs.get("gold_remaining", 0) > 0:
        add("d05_skill_gold", value=fmt((skill_buffs["gold_multiplier"] - 1) * 100), remaining=int(skill_buffs["gold_remaining"]))
    if skill_buffs.get("double_streak"):
        add("buff_skill_shadow")

    boss_effect = skill_buffs.get("d09_boss")
    if isinstance(boss_effect, dict) and boss_effect.get('class') == u.get('avatar_class'):
        try:
            if int(boss_effect.get('expires', 0)) > int(time.time()):
                kind = 'd09_effect_attack' if boss_effect.get('kind') == 'attack' else 'd09_effect_defense'
                if boss_effect.get('class') != 'warrior':
                    add(kind, value=fmt(boss_effect.get('percent', 0)))
        except (TypeError, ValueError):
            pass

    # 15. Rebirth buff
    rebirth_count = u.get("rebirth_count", 0)
    if rebirth_count > 0:
        add("buff_rebirth", xp=rebirth_count * 10, gold=rebirth_count * 5)

    return items

# ========== PLAYLIST FUNCTIONS ==========
def save_playlist(user_id, name, files):
    """Simpan playlist ke database, kembalikan ID playlist."""
    try:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO playlists(user_id, name, tracks, is_favorite) VALUES(?,?,?,?)",
            (user_id, name, json.dumps(files), 0)
        )
        playlist_id = cur.lastrowid
        conn.commit()
        conn.close()
        return {"ok": True, "id": playlist_id, "msg": "Playlist berhasil disimpan!"}
    except Exception as e:
        return {"ok": False, "msg": f"Gagal menyimpan playlist: {str(e)}"}

def load_playlist(playlist_id, user_id):
    """Ambil tracks dari playlist."""
    conn = get_conn()
    row = conn.execute(
        "SELECT tracks, name FROM playlists WHERE id=? AND user_id=?",
        (playlist_id, user_id)
    ).fetchone()
    conn.close()
    if row:
        return {"ok": True, "tracks": json.loads(row["tracks"]), "name": row["name"]}
    return {"ok": False}

def create_playlist(user_id, name, is_favorite=0):
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO playlists(user_id, name, tracks, is_favorite) VALUES(?,?,?,?)",
        (user_id, name, json.dumps([]), is_favorite)
    )
    playlist_id = cur.lastrowid
    conn.commit()
    conn.close()
    return playlist_id

def get_all_playlists(user_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, name, tracks, is_favorite, icon FROM playlists WHERE user_id=? ORDER BY is_favorite DESC, name",
        (user_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_playlist(user_id, playlist_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT id, name, tracks, is_favorite, icon FROM playlists WHERE id=? AND user_id=?",
        (playlist_id, user_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def update_playlist_tracks(user_id, playlist_id, tracks):
    conn = get_conn()
    conn.execute(
        "UPDATE playlists SET tracks=? WHERE id=? AND user_id=?",
        (json.dumps(tracks), playlist_id, user_id)
    )
    conn.commit()
    conn.close()

def rename_playlist(user_id, playlist_id, new_name):
    """Ganti nama playlist."""
    conn = get_conn()
    conn.execute(
        "UPDATE playlists SET name=? WHERE id=? AND user_id=?",
        (new_name, playlist_id, user_id)
    )
    conn.commit()
    conn.close()

def delete_playlist(user_id, playlist_id):
    """Hapus playlist (tidak bisa hapus Favorite)."""
    # Cek apakah ini favorite
    playlist = get_playlist(user_id, playlist_id)
    if playlist and playlist['is_favorite']:
        return False  # tidak bisa hapus favorite
    conn = get_conn()
    # P59: bersihkan file icon foto playlist yang dihapus.
    icon_rows = conn.execute(
        "SELECT id, storage_path FROM playlist_icons WHERE playlist_id=? AND user_id=?", (playlist_id, user_id)
    ).fetchall()
    if icon_rows:
        conn.execute("DELETE FROM playlist_icons WHERE playlist_id=? AND user_id=?", (playlist_id, user_id))
    conn.execute("DELETE FROM playlists WHERE id=? AND user_id=?", (playlist_id, user_id))
    conn.commit()
    conn.close()
    for _r in icon_rows:
        try:
            import os as _os
            _os.remove(_r["storage_path"])
        except Exception:
            pass
    return True

def add_song_to_playlist(user_id, playlist_id, file_path):
    playlist = get_playlist(user_id, playlist_id)
    if not playlist:
        return False
    tracks = json.loads(playlist['tracks'])
    if file_path not in tracks:
        tracks.append(file_path)
        update_playlist_tracks(user_id, playlist_id, tracks)
        return True
    return False

def remove_song_from_playlist(user_id, playlist_id, index):
    playlist = get_playlist(user_id, playlist_id)
    if not playlist:
        return False
    tracks = json.loads(playlist['tracks'])
    if 0 <= index < len(tracks):
        del tracks[index]
        update_playlist_tracks(user_id, playlist_id, tracks)
        return True
    return False

def move_song_to_playlist(user_id, from_playlist_id, to_playlist_id, index):
    from_pl = get_playlist(user_id, from_playlist_id)
    to_pl = get_playlist(user_id, to_playlist_id)
    if not from_pl or not to_pl:
        return False
    from_tracks = json.loads(from_pl['tracks'])
    if index < 0 or index >= len(from_tracks):
        return False
    song = from_tracks.pop(index)
    update_playlist_tracks(user_id, from_playlist_id, from_tracks)
    to_tracks = json.loads(to_pl['tracks'])
    to_tracks.append(song)
    update_playlist_tracks(user_id, to_playlist_id, to_tracks)
    return True

def copy_song_to_playlist(user_id, from_playlist_id, to_playlist_id, index):
    from_pl = get_playlist(user_id, from_playlist_id)
    to_pl = get_playlist(user_id, to_playlist_id)
    if not from_pl or not to_pl:
        return False
    from_tracks = json.loads(from_pl['tracks'])
    if index < 0 or index >= len(from_tracks):
        return False
    song = from_tracks[index]
    to_tracks = json.loads(to_pl['tracks'])
    to_tracks.append(song)
    update_playlist_tracks(user_id, to_playlist_id, to_tracks)
    return True

# ── P58: lirik tersimpan per track ──────────────────────────────────────
def save_song_lyrics(user_id, track_key, track_title="", artist="", source="web", plain="", synced="", offset_ms=None):
    """Upsert lirik per (user, track_key). offset_ms None → pertahankan offset lama."""
    conn = get_conn()
    off_val = int(offset_ms or 0)
    if offset_ms is None:
        row = conn.execute("SELECT offset_ms FROM song_lyrics WHERE user_id=? AND track_key=?",
                           (user_id, track_key)).fetchone()
        off_val = int(row["offset_ms"] or 0) if row else 0
    conn.execute(
        """INSERT INTO song_lyrics(user_id, track_key, track_title, artist, source, plain, synced, offset_ms, updated_at)
           VALUES(?,?,?,?,?,?,?,?,datetime('now'))
           ON CONFLICT(user_id, track_key) DO UPDATE SET
             track_title=excluded.track_title, artist=excluded.artist, source=excluded.source,
             plain=excluded.plain, synced=excluded.synced, offset_ms=excluded.offset_ms,
             updated_at=excluded.updated_at""",
        (user_id, track_key, track_title or "", artist or "", source or "web", plain or "", synced or "", off_val),
    )
    conn.commit()
    conn.close()
    return True

def get_song_lyrics(user_id, track_key):
    conn = get_conn()
    row = conn.execute("SELECT * FROM song_lyrics WHERE user_id=? AND track_key=?",
                       (user_id, track_key)).fetchone()
    conn.close()
    return dict(row) if row else None

def delete_song_lyrics(user_id, track_key):
    conn = get_conn()
    cur = conn.execute("DELETE FROM song_lyrics WHERE user_id=? AND track_key=?", (user_id, track_key))
    conn.commit()
    conn.close()
    return cur.rowcount > 0

def set_song_lyrics_offset(user_id, track_key, offset_ms):
    """Update offset baris yang sudah ada (return False bila belum tersimpan)."""
    conn = get_conn()
    cur = conn.execute(
        "UPDATE song_lyrics SET offset_ms=?, updated_at=datetime('now') WHERE user_id=? AND track_key=?",
        (int(offset_ms or 0), user_id, track_key),
    )
    conn.commit()
    conn.close()
    return cur.rowcount > 0

# ── P59: icon playlist khusus (emoji | photo:<id>) ──────────────────────────────
def _drop_playlist_photo(user_id, icon_id):
    """Hapus baris + file icon foto (best-effort)."""
    import os as _os
    conn = get_conn()
    row = conn.execute("SELECT storage_path FROM playlist_icons WHERE id=? AND user_id=?",
                       (int(icon_id), user_id)).fetchone()
    conn.execute("DELETE FROM playlist_icons WHERE id=? AND user_id=?", (int(icon_id), user_id))
    conn.commit()
    conn.close()
    if row and row["storage_path"]:
        try:
            _os.remove(row["storage_path"])
        except Exception:
            pass

def set_playlist_icon(user_id, playlist_id, icon):
    """P59: set icon playlist (emoji / default). Beralih dari photo: ke emoji
    otomatis membersihkan file foto lama."""
    conn = get_conn()
    row = conn.execute("SELECT icon FROM playlists WHERE id=? AND user_id=?",
                       (playlist_id, user_id)).fetchone()
    if not row:
        conn.close()
        return False
    prev = row["icon"] or ""
    conn.execute("UPDATE playlists SET icon=? WHERE id=? AND user_id=?",
                 (icon or '🎵', playlist_id, user_id))
    conn.commit()
    conn.close()
    if prev.startswith("photo:"):
        try:
            _drop_playlist_photo(user_id, prev[6:])
        except Exception:
            pass
    return True

def add_playlist_icon(user_id, playlist_id, storage_path, mime):
    """P59: simpan file icon foto baru, return id; playlists.icon=photo:id.
    Icon foto lama playlist yang sama dibersihkan."""
    conn = get_conn()
    row = conn.execute("SELECT icon FROM playlists WHERE id=? AND user_id=?",
                       (playlist_id, user_id)).fetchone()
    if not row:
        conn.close()
        return None
    prev = row["icon"] or ""
    cur = conn.execute(
        "INSERT INTO playlist_icons(user_id, playlist_id, storage_path, mime) VALUES(?,?,?,?)",
        (user_id, playlist_id, storage_path, mime or "image/jpeg"))
    icon_id = cur.lastrowid
    conn.execute("UPDATE playlists SET icon=? WHERE id=? AND user_id=?",
                 (f"photo:{icon_id}", playlist_id, user_id))
    conn.commit()
    conn.close()
    if prev.startswith("photo:") and prev[6:] != str(icon_id):
        try:
            _drop_playlist_photo(user_id, prev[6:])
        except Exception:
            pass
    return icon_id

def get_playlist_icon(user_id, icon_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM playlist_icons WHERE id=? AND user_id=?",
                       (icon_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None

def lock_account(user_id, password):
    """Lock akun, hanya jika password benar. Kembalikan dict."""
    u = get_user(user_id)
    if not u or not _verify_password(password, u.get("password_hash", "")):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_old_password_wrong")}
    
    conn = get_conn()
    now = datetime.now().isoformat()
    conn.execute(
        "UPDATE users SET is_locked=1, locked_at=?, last_tracking_date=? WHERE id=?",
        (now, now, user_id)
    )
    conn.commit()
    conn.close()
    delete_all_session_tokens(user_id)
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_account_locked")}

def unlock_account(user_id, password):
    """Unlock akun, hanya jika password benar."""
    u = get_user(user_id)
    if not u or not _verify_password(password, u.get("password_hash", "")):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_old_password_wrong")}
    
    conn = get_conn()
    conn.execute("UPDATE users SET is_locked=0, locked_at=NULL WHERE id=?", (user_id,))
    conn.commit()
    conn.close()
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_account_unlocked")}

def is_account_locked(user_id):
    conn = get_conn()
    row = conn.execute("SELECT is_locked FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row["is_locked"] == 1 if row else False

def calculate_rank(user_id):
    """Hitung rank user berdasarkan overall progress."""
    u = get_user(user_id)
    if not u:
        return {
            "rank": 0,
            "rank_name_key": "rank_pemula",
            "rank_icon": "🥚",
            "rank_desc_key": "rank_desc_pemula",
            "score": 0,
            "progress": 0,
            "next_rank_name_key": "rank_penambang",
            "next_rank_icon": "⛏️",
            "has_next": True,
            "max_score": 100,
            "scores": {},
        }
    
    # Ambil data tambahan
    conn = get_conn()
    
    # Pet count
    pet_count = conn.execute("SELECT COUNT(*) FROM user_pets WHERE user_id=?", (user_id,)).fetchone()[0]
    
    # Item count
    item_count = conn.execute("SELECT COUNT(*) FROM inventory WHERE user_id=?", (user_id,)).fetchone()[0]
    
    # Achievement unlocked
    ach_count = conn.execute(
        "SELECT COUNT(*) FROM user_achievements WHERE user_id=? AND unlocked_at IS NOT NULL",
        (user_id,)
    ).fetchone()[0]
    
    # Boss killed
    boss_killed = conn.execute(
        "SELECT COUNT(*) FROM boss_battles bb "
        "JOIN guild_members gm ON bb.guild_id = gm.guild_id "
        "WHERE gm.user_id=? AND bb.status='defeated'",
        (user_id,)
    ).fetchone()[0]
    
    conn.close()
    
    # Hitung score (masing-masing max 100 poin)
    scores = {}
    
    # Level (max 100 poin, level 50 = 100 poin)
    scores['level'] = min(100, int(u.get('level', 1) * 2))
    
    # Total XP (max 100 poin, 100000 XP = 100 poin)
    total_xp = u.get('total_xp_earned', 0)
    scores['xp'] = min(100, int(total_xp / 1000))
    
    # Gold (max 100 poin, 100000 Gold = 100 poin)
    gold = u.get('gold', 0)
    scores['gold'] = min(100, int(gold / 1000))
    
    # Pet (max 100 poin, 10 pet = 100 poin)
    scores['pet'] = min(100, pet_count * 10)
    
    # Item (max 100 poin, 20 item = 100 poin)
    scores['item'] = min(100, item_count * 5)
    
    # Achievement (max 100 poin, 30 achievement = 100 poin)
    scores['achievement'] = min(100, int(ach_count * 3.33))
    
    # Rebirth (max 100 poin, 10 rebirth = 100 poin)
    rebirth = u.get('rebirth_count', 0)
    scores['rebirth'] = min(100, rebirth * 10)
    
    # Boss (max 100 poin, 10 boss = 100 poin)
    scores['boss'] = min(100, boss_killed * 10)
    
    # Sport Level (max 100 poin, level 20 = 100 poin)
    sport_level = u.get('sport_level', 1)
    scores['sport'] = min(100, sport_level * 5)
    
    # Total score (rata-rata dari semua kategori)
    total_score = int(sum(scores.values()) / len(scores))
    
    # --- 10 Rank ---
    RANKS = [
        {"min_score": 0,  "name_key": "rank_pemula",          "icon": "🥚", "desc_key": "rank_desc_pemula"},
        {"min_score": 10, "name_key": "rank_penambang",       "icon": "⛏️", "desc_key": "rank_desc_penambang"},
        {"min_score": 20, "name_key": "rank_penjelajah",      "icon": "🪓", "desc_key": "rank_desc_penjelajah"},
        {"min_score": 30, "name_key": "rank_petualang",       "icon": "⚔️", "desc_key": "rank_desc_petualang"},
        {"min_score": 40, "name_key": "rank_ksatria",         "icon": "🛡️", "desc_key": "rank_desc_ksatria"},
        {"min_score": 50, "name_key": "rank_veteran",         "icon": "⭐", "desc_key": "rank_desc_veteran"},
        {"min_score": 60, "name_key": "rank_legenda",         "icon": "🌟", "desc_key": "rank_desc_legenda"},
        {"min_score": 70, "name_key": "rank_raja",            "icon": "👑", "desc_key": "rank_desc_raja"},
        {"min_score": 80, "name_key": "rank_penguasa_naga",   "icon": "🐉", "desc_key": "rank_desc_penguasa_naga"},
        {"min_score": 90, "name_key": "rank_dewa",            "icon": "🌌", "desc_key": "rank_desc_dewa"},
    ]

    # Hitung rank saat ini
    current_rank = 0
    for i, rank in enumerate(RANKS):
        if total_score >= rank["min_score"]:
            current_rank = i

    rank_data = RANKS[current_rank]
    
    # Hitung progress ke rank berikutnya
    next_rank = current_rank + 1
    if next_rank < len(RANKS):
        min_score = RANKS[current_rank]["min_score"]
        next_min_score = RANKS[next_rank]["min_score"]
        progress = int(((total_score - min_score) / (next_min_score - min_score)) * 100) if next_min_score > min_score else 100
        next_rank_name_key = RANKS[next_rank]["name_key"]
        next_rank_icon = RANKS[next_rank]["icon"]
        has_next = True
    else:
        progress = 100
        next_rank_name_key = None
        next_rank_icon = "👑"
        has_next = False

    return {
        "rank": current_rank,
        "rank_name_key": rank_data["name_key"],
        "rank_icon": rank_data["icon"],
        "rank_desc_key": rank_data["desc_key"],
        "score": total_score,
        "progress": progress,
        "next_rank_name_key": next_rank_name_key,
        "next_rank_icon": next_rank_icon,
        "has_next": has_next,
        "max_score": 100,
        "scores": scores
    }


# ══════════════════════════════════════════════════════════════════════════════
#  v1.3.0 TAHAP 2 — Pomodoro, Heatmap, Recurrence, Trash (Undo), Template
# ══════════════════════════════════════════════════════════════════════════════

# ── Pomodoro / Focus Mode ─────────────────────────────────────────────────────

POMODORO_XP_PER_MIN = 1     # 1 XP per menit fokus
POMODORO_GOLD_DIV = 5       # 1 Gold per 5 menit fokus (minimal 2)


def complete_pomodoro(user_id, duration_minutes, task_name=""):
    """Selesaikan 1 sesi fokus → catat sesi + beri XP/Gold bonus."""
    try:
        minutes = int(duration_minutes)
    except (TypeError, ValueError):
        minutes = 0
    if minutes <= 0:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pomodoro_invalid")}

    xp = max(1, minutes * POMODORO_XP_PER_MIN)
    gold = max(2, minutes // POMODORO_GOLD_DIV)

    conn = get_conn()
    completed_at = local_now().isoformat()
    cur = conn.execute(
        "INSERT INTO pomodoro_sessions(user_id, task_name, duration_minutes,"
        " xp_earned, gold_earned, completed_at) VALUES(?,?,?,?,?,?)",
        (user_id, (task_name or "").strip(), minutes, xp, gold, completed_at)
    )
    session_id = cur.lastrowid
    conn.commit()
    conn.close()
    enqueue_productivity_event(user_id,"pomodoro",session_id,f"pomodoro:{session_id}",completed_at,
                               {"duration_minutes":minutes,"task_name":(task_name or "")[:120]})

    r = gain_xp_gold(user_id, xp, gold)
    r["session_minutes"] = minutes
    # Achievement: jumlah sesi (increment) & total menit fokus (absolut)
    check_achievements(user_id, "pomodoro_sessions", 1)
    check_achievements(user_id, "pomodoro_minutes", get_pomodoro_stats(user_id)["total_minutes"])
    log.info(f"Pomodoro selesai user_id={user_id}: {minutes} mnt, +{r['xp_gained']} XP, +{r['gold_gained']} gold")
    return r


def get_pomodoro_stats(user_id):
    """Statistik pomodoro: sesi & menit hari ini + total."""
    conn = get_conn()
    today = date.today().isoformat()
    row_today = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(duration_minutes),0) m FROM pomodoro_sessions"
        " WHERE user_id=? AND substr(completed_at,1,10)=?",
        (user_id, today)
    ).fetchone()
    row_total = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(duration_minutes),0) m FROM pomodoro_sessions"
        " WHERE user_id=?",
        (user_id,)
    ).fetchone()
    conn.close()
    return {
        "today_sessions": row_today["c"], "today_minutes": row_today["m"],
        "total_sessions": row_total["c"], "total_minutes": row_total["m"],
    }


def get_recent_pomodoros(user_id, limit=5):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM pomodoro_sessions WHERE user_id=? ORDER BY id DESC LIMIT ?",
        (user_id, limit)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Heatmap aktivitas (GitHub-style) ──────────────────────────────────────────

def get_activity_heatmap(user_id, days=119):
    """Jumlah aktivitas 'success' per hari, `days` hari ke belakang.
    Return: {'YYYY-MM-DD': count, ...}"""
    cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
    conn = get_conn()
    rows = conn.execute(
        "SELECT action_date, COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND action_date>=?"
        " GROUP BY action_date",
        (user_id, cutoff)
    ).fetchall()
    conn.close()
    return {r["action_date"]: r["c"] for r in rows}


# ── Recurrence fleksibel (jadwalkan habit/daily per hari) ────────────────────
# repeat_days: string "0,2,4" (0=Senin .. 6=Minggu); kosong = setiap hari.

_DAY_NAMES = {
    "id": ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}


def parse_repeat_days(s):
    """'0,2,4' -> {0, 2, 4}; kosong/invalid -> set() (artinya: tiap hari)."""
    out = set()
    for part in str(s or "").split(","):
        part = part.strip()
        if part.isdigit():
            d = int(part)
            if 0 <= d <= 6:
                out.add(d)
    return out


def repeat_days_to_str(days):
    """{0,2,4} -> '0,2,4' (terurut)."""
    return ",".join(str(d) for d in sorted(int(d) for d in days if 0 <= int(d) <= 6))


def is_due_on(repeat_days_str, day_date):
    """True jika item terjadwal pada tanggal `day_date` (datetime.date)."""
    days = parse_repeat_days(repeat_days_str)
    if not days:
        return True                      # kosong = setiap hari
    return day_date.weekday() in days


def is_due_today(repeat_days_str):
    return is_due_on(repeat_days_str, date.today())


def describe_repeat_days(repeat_days_str, lang="id"):
    """Untuk tampilan: '' → 'Tiap hari'; '0,2,4' → 'Sen, Rab, Jum'."""
    days = parse_repeat_days(repeat_days_str)
    names = _DAY_NAMES.get(lang, _DAY_NAMES["en"])
    if not days:
        return tr_db(lang=lang, key="db_recur_every_day")
    return ", ".join(names[d] for d in sorted(days))


# ── Trash bin (Undo delete) ───────────────────────────────────────────────────

TRASH_MAX_AGE_HOURS = 48

# Pemetaan tipe item → (tabel, kolom label nama)
_TRASH_TABLES = {
    "habit": ("habits", "name"),
    "daily": ("dailies", "name"),
    "todo":  ("todos", "name"),
    "note":  ("notes", "title"),
}


def _table_columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def push_to_trash(user_id, item_type, payload: dict, item_name=""):
    """Simpan snapshot baris yang dihapus; return trash_id."""
    if item_type not in _TRASH_TABLES:
        return None
    purge_trash()
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO trash_bin(user_id, item_type, item_name, payload, deleted_at)"
        " VALUES(?,?,?,?,?)",
        (user_id, item_type, item_name or payload.get("name") or payload.get("title") or "",
         json.dumps(payload, ensure_ascii=False), local_now().isoformat())
    )
    trash_id = cur.lastrowid
    conn.commit()
    conn.close()
    log.info(f"Item {item_type} '{item_name}' masuk trash (id={trash_id})")
    return trash_id


def restore_from_trash(user_id, trash_id):
    """Kembalikan item dari trash ke tabel asalnya (dengan id baru)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM trash_bin WHERE id=? AND user_id=?", (trash_id, user_id)
    ).fetchone()
    if not row:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}

    item_type = row["item_type"]
    table = _TRASH_TABLES.get(item_type, (None,))[0]
    if not table:
        conn.close()
        return {"ok": False}

    try:
        data = json.loads(row["payload"])
    except (ValueError, TypeError):
        data = {}

    # Hanya kolom yang memang ada di tabel (id dibuang → auto-increment baru)
    cols = _table_columns(conn, table)
    data = {k: v for k, v in data.items() if k in cols and k != "id" and v is not None}
    if not data:
        conn.close()
        return {"ok": False}

    fields = ", ".join(data.keys())
    placeholders = ", ".join("?" for _ in data)
    conn.execute(f"INSERT INTO {table}({fields}) VALUES({placeholders})",
                 list(data.values()))
    conn.execute("DELETE FROM trash_bin WHERE id=?", (trash_id,))
    conn.commit()
    conn.close()
    log.info(f"Item {item_type} dikembalikan dari trash (trash_id={trash_id})")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_restore_success"),
            "item_type": item_type}


def delete_trash_item(user_id, trash_id):
    conn = get_conn()
    conn.execute("DELETE FROM trash_bin WHERE id=? AND user_id=?", (trash_id, user_id))
    conn.commit()
    conn.close()


def purge_trash(older_than_hours=TRASH_MAX_AGE_HOURS):
    """Hapus item trash yang lebih tua dari `older_than_hours` jam."""
    try:
        cutoff = (datetime.now() - timedelta(hours=older_than_hours)).isoformat()
        conn = get_conn()
        conn.execute("DELETE FROM trash_bin WHERE deleted_at < ?", (cutoff,))
        conn.commit()
        conn.close()
    except Exception as e:
        log.warning(f"Purge trash gagal: {e}")


def _stash_before_delete(conn, user_id, table, row_id, item_type):
    """Serialisasi baris ke trash_bin TEPAT sebelum dihapus (pakai koneksi aktif)."""
    row = conn.execute(f"SELECT * FROM {table} WHERE id=? AND user_id=?",
                       (row_id, user_id)).fetchone()
    if not row:
        return None
    payload = dict(row)
    name = payload.get(_TRASH_TABLES[item_type][1], "")
    cur = conn.execute(
        "INSERT INTO trash_bin(user_id, item_type, item_name, payload, deleted_at)"
        " VALUES(?,?,?,?,?)",
        (user_id, item_type, name, json.dumps(payload, ensure_ascii=False),
         local_now().isoformat())
    )
    return cur.lastrowid


# ── Template habit siap pakai ────────────────────────────────────────────────
# items: (nama_id, nama_en, ikon, difficulty)

HABIT_TEMPLATES = [
    {
        "key": "morning_routine", "icon": "🌅",
        "name": ("Rutinitas Pagi", "Morning Routine"),
        "desc": ("Bangun pagi penuh energi dan mulai hari dengan benar",
                 "Wake up energized and start the day right"),
        "items": [
            ("Bangun sebelum jam 6", "Wake up before 6 AM", "⏰", "hard"),
            ("Minum air putih segelas", "Drink a glass of water", "💧", "easy"),
            ("Olahraga ringan 10 menit", "10 minutes light exercise", "🏃", "medium"),
            ("Sarapan sehat", "Healthy breakfast", "🍳", "easy"),
            ("Rencanakan 3 prioritas hari ini", "Plan today's top 3 priorities", "🎯", "medium"),
        ],
    },
    {
        "key": "healthy_life", "icon": "💪",
        "name": ("Hidup Sehat", "Healthy Life"),
        "desc": ("Kebiasaan kecil untuk tubuh yang lebih sehat",
                 "Small habits for a healthier body"),
        "items": [
            ("Minum 8 gelas air", "Drink 8 glasses of water", "💧", "medium"),
            ("Makan sayur & buah", "Eat vegetables & fruits", "🥗", "easy"),
            ("Jalan 5.000 langkah", "Walk 5,000 steps", "👟", "medium"),
            ("Tidur sebelum jam 11 malam", "Sleep before 11 PM", "💤", "hard"),
            ("Tanpa gula berlebih", "No excessive sugar", "🚫", "hard"),
        ],
    },
    {
        "key": "coding_study", "icon": "💻",
        "name": ("Belajar Coding", "Coding Study"),
        "desc": ("Konsisten belajar ngoding setiap hari",
                 "Consistent daily coding practice"),
        "items": [
            ("Ngoding minimal 1 jam", "Code at least 1 hour", "💻", "medium"),
            ("Baca dokumentasi / artikel teknis", "Read docs / tech articles", "📚", "easy"),
            ("Kerjakan 1 soal latihan", "Solve 1 practice problem", "🧩", "medium"),
            ("Review & refactor kode kemarin", "Review & refactor yesterday's code", "🔍", "easy"),
            ("Push/commit proyek pribadi", "Push/commit personal project", "🚀", "medium"),
        ],
    },
    {
        "key": "mindfulness", "icon": "🧘",
        "name": ("Ketenangan Pikiran", "Mindfulness"),
        "desc": ("Rawat kesehatan mental dengan momen tenang setiap hari",
                 "Care for your mental health with daily calm moments"),
        "items": [
            ("Meditasi 5 menit", "5 minutes of meditation", "🧘", "easy"),
            ("Jurnal syukur (3 hal)", "Gratitude journal (3 things)", "📓", "easy"),
            ("Tanpa media sosial 1 jam", "1 hour without social media", "📵", "hard"),
            ("Tarik napas dalam saat stres", "Deep breaths when stressed", "🌬️", "easy"),
        ],
    },
    {
        "key": "student", "icon": "🎓",
        "name": ("Pelajar Rajin", "Diligent Student"),
        "desc": ("Bangun kebiasaan belajar yang konsisten",
                 "Build consistent study habits"),
        "items": [
            ("Belajar fokus 30 menit", "30 minutes focused study", "📖", "medium"),
            ("Catat materi penting", "Take notes on key material", "✏️", "easy"),
            ("Review pelajaran hari ini", "Review today's lessons", "🔁", "easy"),
            ("Kerjakan PR/tugas tepat waktu", "Finish homework on time", "✅", "medium"),
        ],
    },
]


def get_habit_templates(lang="id"):
    """Daftar template untuk ditampilkan di UI."""
    out = []
    for t in HABIT_TEMPLATES:
        out.append({
            "key": t["key"], "icon": t["icon"],
            "name": t["name"][0] if lang == "id" else t["name"][1],
            "desc": t["desc"][0] if lang == "id" else t["desc"][1],
            "count": len(t["items"]),
        })
    return out


def apply_habit_template(user_id, template_key):
    """Buat semua habit dalam template. Return jumlah habit yang dibuat."""
    template = next((t for t in HABIT_TEMPLATES if t["key"] == template_key), None)
    if not template:
        return 0
    u = get_user(user_id)
    lang = u.get("language", "id")
    idx = 0 if lang == "id" else 1
    for item in template["items"]:
        add_habit(user_id, item[idx], item[2], item[3])
    log.info(f"Template '{template_key}' diterapkan user_id={user_id} ({len(template['items'])} habit)")
    return len(template["items"])


# ══════════════════════════════════════════════════════════════════════════════
#  v1.3.0 TAHAP 3 — Crafting, Enchanting, Daily Login, Titles, Seasonal Events
# ══════════════════════════════════════════════════════════════════════════════

# ── Helper internal: beri item ke inventory ──────────────────────────────────

def _give_item(user_id, item_id, quantity=1):
    """Tambah item ke inventory (stack untuk consumable, unik untuk equipment)."""
    item = SHOP_ITEMS.get(item_id)
    if not item:
        return False
    conn = get_conn()
    ex = conn.execute(
        "SELECT * FROM inventory WHERE user_id=? AND item_id=?",
        (user_id, item_id)).fetchone()
    if ex:
        conn.execute("UPDATE inventory SET quantity=quantity+? WHERE id=?",
                     (quantity, ex["id"]))
    else:
        conn.execute(
            "INSERT INTO inventory(user_id, item_id, item_type, quantity) VALUES(?,?,?,?)",
            (user_id, item_id, item["type"], quantity))
    conn.commit()
    conn.close()
    return True


# ── 🔨 CRAFTING ───────────────────────────────────────────────────────────────

CRAFTING_RECIPES = {
    "bedrock_sword": {
        "output": "bedrock_sword",
        "inputs": ["netherite_sword", "diamond_sword"],
        "gold": 500,
        "desc": ("Lebur dua pedang legendaris menjadi satu",
                 "Fuse two legendary swords into one"),
    },
    "phantom_wings": {
        "output": "phantom_wings",
        "inputs": ["elytra", "golden_boots"],
        "gold": 400,
        "desc": ("Sayap angin yang juga membawa keberuntungan",
                 "Wings of wind that also bring fortune"),
    },
    "aegis_of_void": {
        "output": "aegis_of_void",
        "inputs": ["tower_shield", "diamond_chestplate"],
        "gold": 600,
        "desc": ("Pertahanan pamungkas hasil tempaan",
                 "Ultimate defense, forged"),
    },

    # ── 🆕 v1.3.0 — resep baru ──
    "inferno_blade": {
        "output": "inferno_blade",
        "inputs": ["netherite_sword", "blaze_rod"],
        "gold": 700,
        "desc": ("Tempa pedang legendaris dalam api nether",
                 "Forge a legendary blade in nether fire"),
    },
    "healers_blessing": {
        "output": "healers_blessing",
        "inputs": ["golden_apple", "greater_health_potion", "elixir"],
        "gold": 300,
        "desc": ("Suling ramuan kehidupan menjadi pelindung suci",
                 "Distill life potions into a sacred ward"),
    },
    "gilded_compass": {
        "output": "gilded_compass",
        "inputs": ["compass", "golden_apple"],
        "gold": 450,
        "desc": ("Kompas yang disepuh emas keberuntungan",
                 "A compass gilded with fortune's gold"),
    },
    # ── 🆕 v1.4.0 — Resep baru (grindy but rewarding) ──
    "frost_guard": {
        "output": "frost_guard",
        "inputs": ["turtle_shell", "ice_block", "wind_cloak"],
        "gold": 550,
        "desc": ("Perisai es yang kokoh untuk pertahanan sempurna",
                 "Sturdy ice shield for perfect defense"),
    },
    "scholar_crown": {
        "output": "scholar_crown",
        "inputs": ["scholar_tome", "golden_boots", "compass"],
        "gold": 500,
        "desc": ("Mahkota kebijaksanaan penambah pengalaman",
                 "Crown of wisdom boosting experience"),
    },
    "void_core": {
        "output": "void_core",
        "inputs": ["ender_pearl", "nether_star", "blaze_rod"],
        "gold": 800,
        "desc": ("Inti kehampaan yang menyerap kekuatan",
                 "Void heart absorbing all power"),
    },
    "ember_charm": {
        "output": "ember_charm",
        "inputs": ["blaze_rod", "honey_bottle", "lucky_charm"],
        "gold": 400,
        "desc": ("Jimat bara hangat pembawa keberuntungan",
                 "Warm ember charm of fortune"),
    },
}


def get_crafting_recipes():
    """Daftar resep untuk UI: output + inputs + detail item."""
    out = []
    for rid, r in CRAFTING_RECIPES.items():
        o = SHOP_ITEMS.get(r["output"], {})
        out.append({
            "id": rid,
            "output_id": r["output"],
            "output_name": o.get("name", r["output"]),
            "output_icon": o.get("icon", "🔨"),
            "output_buff": o.get("buff_desc", ""),
            "inputs": [{"id": iid,
                        "name": SHOP_ITEMS.get(iid, {}).get("name", iid),
                        "icon": SHOP_ITEMS.get(iid, {}).get("icon", "❔")}
                       for iid in r["inputs"]],
            "gold": r["gold"],
            "desc": r["desc"],
        })
    return out


def can_craft(user_id, recipe_id):
    """Cek kelengkapan: {ok, missing:[item_id...], need_gold, have_gold}."""
    r = CRAFTING_RECIPES.get(recipe_id)
    if not r:
        return {"ok": False, "missing": [], "need_gold": 0, "have_gold": 0}
    inv = {row["item_id"]: row["quantity"] for row in get_inventory(user_id)}
    missing = [iid for iid in r["inputs"] if inv.get(iid, 0) < 1]
    u = get_user(user_id)
    have_gold = u.get("gold", 0)
    gold_ok = have_gold >= r["gold"]
    return {"ok": not missing and gold_ok, "missing": missing,
            "need_gold": r["gold"], "have_gold": have_gold, "gold_ok": gold_ok}


@retry_on_lock
def craft_item(user_id, recipe_id):
    """Craft: konsumsi input + gold → hasilkan output. Max 1 per resep."""
    r = CRAFTING_RECIPES.get(recipe_id)
    if not r:
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}
    output = r["output"]

    # Sudah punya output-nya? (equipment unik)
    conn = get_conn()
    ex = conn.execute(
        "SELECT id FROM inventory WHERE user_id=? AND item_id=?",
        (user_id, output)).fetchone()
    if ex:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_craft_already_owned")}

    chk = can_craft(user_id, recipe_id)
    if not chk["ok"]:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_craft_missing")}

    # Konsumsi 1 dari tiap input
    for iid in r["inputs"]:
        row = conn.execute(
            "SELECT * FROM inventory WHERE user_id=? AND item_id=?",
            (user_id, iid)).fetchone()
        if row["quantity"] <= 1:
            conn.execute("DELETE FROM inventory WHERE id=?", (row["id"],))
        else:
            conn.execute("UPDATE inventory SET quantity=quantity-1 WHERE id=?",
                         (row["id"],))

    # Potong gold + beri output + counter untuk title Blacksmith
    u = get_user(user_id)
    conn.execute("UPDATE users SET gold=gold-?, total_crafts=total_crafts+1 WHERE id=?",
                 (r["gold"], user_id))
    o = SHOP_ITEMS[output]
    conn.execute(
        "INSERT INTO inventory(user_id, item_id, item_type, quantity) VALUES(?,?,?,1)",
        (user_id, output, o["type"]))
    conn.commit()
    conn.close()

    recalculate_all_buffs(user_id)
    add_notification(user_id, tr_db(user_id=user_id, key="db_craft_success",
                                    icon=o["icon"], name=o["name"]), "success")
    # Achievement: jumlah item yang sudah ditempa (absolut)
    check_achievements(user_id, "craft_count",
                       (get_user(user_id) or {}).get("total_crafts", 0))
    log.info(f"Craft sukses user_id={user_id}: {output}")
    _queue_cloud_econ(user_id, "craft", "craft", {"recipe_key": recipe_id})
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_craft_success",
                                     icon=o["icon"], name=o["name"])}


# ── ✨ ENCHANTING (upgrade equipment memakai XP, ala Minecraft) ──────────────

ENCHANT_MAX_LEVEL = 5
ENCHANT_BASE_XP = 50          # biaya = (level_sekarang+1) × 50 XP
ENCHANT_BUFF_BONUS = 0.12     # +12% kekuatan buff per level enchant


def enchant_cost(current_level):
    """Biaya XP untuk enchant ke level berikutnya."""
    return (current_level + 1) * ENCHANT_BASE_XP


def get_enchant_level(user_id, item_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT enchant_level FROM inventory WHERE user_id=? AND item_id=?",
        (user_id, item_id)).fetchone()
    conn.close()
    return row["enchant_level"] if row else 0


def get_enchant_preview(user_id, item_id):
    """Read-only display of the exact row and effect formulas used by enchant_item."""
    item = SHOP_ITEMS.get(item_id)
    if not item or item.get('type') == 'consumable':
        return {'ok': False, 'code': 'not_allowed'}
    conn = get_conn()
    inv = conn.execute("SELECT * FROM inventory WHERE user_id=? AND item_id=?", (user_id, item_id)).fetchone()
    user = conn.execute("SELECT xp FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    if not inv or not user:
        return {'ok': False, 'code': 'not_owned'}
    lvl = int(inv['enchant_level'] or 0)
    next_lvl = lvl + 1 if lvl < ENCHANT_MAX_LEVEL else None
    specs = {
        'boss_dmg': ('boss_damage', 'flat'), 'xp_pct': ('xp', 'percent'),
        'gold_pct': ('gold', 'percent'), 'hp_reduc': ('hp_reduction', 'flat'),
        'mp_bonus': ('mp', 'integer'), 'crit_chance': ('crit', 'percent'),
        'block_chance': ('block', 'percent'), 'block_strength': ('block_strength', 'percent'),
        'revive': ('revive', 'flag'),
    }
    def val(base, level, kind):
        if kind == 'flag':
            return bool(base)
        scaled = base * (1.0 + ENCHANT_BUFF_BONUS * level)
        return int(scaled) if kind == 'integer' else scaled
    effects = []
    unknown = False
    for key, base in item.get('buff', {}).items():
        if key not in specs:
            unknown = True
            continue
        effect, kind = specs[key]
        effects.append({'key': effect, 'kind': kind, 'current': val(base, lvl, kind),
                        'next': val(base, next_lvl, kind) if next_lvl is not None else None})
    if item_id == 'spyglass':
        effects.append({'key': 'spyglass', 'kind': 'flag', 'current': True,
                        'next': True if next_lvl is not None else None})
    xp = int(user['xp'] or 0)
    cost = enchant_cost(lvl) if next_lvl is not None else None
    return {'ok': True, 'itemId': item_id, 'rowId': inv['id'], 'level': lvl,
            'maxLevel': ENCHANT_MAX_LEVEL, 'nextLevel': next_lvl, 'cost': cost,
            'xp': xp, 'canEnchant': cost is not None and xp >= cost,
            'equipped': bool(inv['equipped']), 'bonusPerLevel': ENCHANT_BUFF_BONUS * 100,
            'effects': effects, 'hasUnknownEffects': unknown}


@retry_on_lock
def enchant_item(user_id, item_id):
    """Naikkan enchant level item equipment sebesar 1, bayar dengan XP."""
    item = SHOP_ITEMS.get(item_id)
    if not item or item["type"] == "consumable":
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_enchant_not_allowed")}

    conn = get_conn()
    inv = conn.execute(
        "SELECT * FROM inventory WHERE user_id=? AND item_id=?",
        (user_id, item_id)).fetchone()
    if not inv:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_item_not_found")}

    lvl = inv["enchant_level"] or 0
    if lvl >= ENCHANT_MAX_LEVEL:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_enchant_max",
                                          max=ENCHANT_MAX_LEVEL)}

    cost = enchant_cost(lvl)
    u = get_user(user_id)
    if u.get("xp", 0) < cost:
        conn.close()
        return {"ok": False, "cost": cost,
                "msg": tr_db(user_id=user_id, key="db_enchant_no_xp", cost=cost)}

    conn.execute("UPDATE users SET xp=xp-? WHERE id=?", (cost, user_id))
    conn.execute("UPDATE inventory SET enchant_level=? WHERE id=?", (lvl + 1, inv["id"]))
    conn.commit()
    conn.close()

    recalculate_all_buffs(user_id)
    log.info(f"Enchant user_id={user_id}: {item_id} → +{lvl+1} (biaya {cost} XP)")
    _queue_cloud_econ(user_id, "enchant", "enchant", {"item_key": item_id})
    return {"ok": True, "new_level": lvl + 1, "cost": cost,
            "msg": tr_db(user_id=user_id, key="db_enchant_success",
                         icon=item["icon"], name=item["name"], lvl=lvl + 1)}


def get_enchant_map(user_id):
    """{item_id: enchant_level} — dipakai recalculate_all_buffs."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT item_id, enchant_level FROM inventory WHERE user_id=?",
        (user_id,)).fetchall()
    conn.close()
    out = {}
    for r in rows:
        out[r["item_id"]] = max(out.get(r["item_id"], 0), r["enchant_level"] or 0)
    return out


# ── 🎁 DAILY LOGIN REWARD ────────────────────────────────────────────────────

DAILY_REWARDS = [
    {"xp": 20,  "gold": 10},                          # hari 1
    {"xp": 30,  "gold": 15},                          # hari 2
    {"xp": 40,  "gold": 20},                          # hari 3
    {"xp": 50,  "gold": 30},                          # hari 4
    {"xp": 60,  "gold": 40, "item": "health_potion"}, # hari 5
    {"xp": 75,  "gold": 50},                          # hari 6
    {"xp": 100, "gold": 75, "item": "golden_apple"},  # hari 7 (siklus ulang)
]


@retry_on_lock
def claim_daily_login(user_id):
    """Klaim hadiah login harian (1×/hari). Streak naik jika berurutan,
    reset ke 1 jika putus, berputar 7→1 setelah seminggu penuh."""
    today = date.today()
    today_str = today.isoformat()
    u = get_user(user_id)
    last = u.get("last_login_reward") or ""
    if last == today_str:
        return {"claimed": False, "streak": u.get("login_streak", 0)}

    streak = u.get("login_streak", 0) or 0
    if last:
        try:
            last_date = date.fromisoformat(last)
            if last_date == today - timedelta(days=1):
                streak = streak + 1 if streak < 7 else 1   # wrap setelah hari ke-7
            else:
                streak = 1
        except ValueError:
            streak = 1
    else:
        streak = 1

    reward = DAILY_REWARDS[streak - 1]
    conn = get_conn()
    conn.execute("UPDATE users SET last_login_reward=?, login_streak=? WHERE id=?",
                 (today_str, streak, user_id))
    conn.commit()
    conn.close()

    r = gain_xp_gold(user_id, reward["xp"], reward["gold"])
    item_given = reward.get("item")
    if item_given:
        _give_item(user_id, item_given, 1)

    log.info(f"Daily login user_id={user_id}: hari ke-{streak}, "
             f"+{reward['xp']} XP, +{reward['gold']} G, item={item_given}")
    return {"claimed": True, "streak": streak,
            "xp": r.get("xp_gained", reward["xp"]),
            "gold": r.get("gold_gained", reward["gold"]),
            "item": item_given, "leveled_up": r.get("leveled_up", False),
            "new_level": r.get("new_level", 0)}


# ── 🎖️ TITLES / BADGES (terbuka otomatis dari statistik) ────────────────────
# req: (field, nilai_minimal). Field khusus dihitung di get_unlocked_titles.

TITLES = [
    {"key": "novice",    "name": ("🌱 Pemula", "🌱 Novice"),
     "req": None},
    {"key": "streak7",   "name": ("🔥 Pejuang Konsisten", "🔥 Consistent Fighter"),
     "req": ("longest_streak", 7)},
    {"key": "pomodoro",  "name": ("🍅 Ninja Fokus", "🍅 Focus Ninja"),
     "req": ("pomodoro_sessions", 10)},
    {"key": "habit50",   "name": ("💪 Master Habit", "💪 Habit Master"),
     "req": ("total_habits_done", 50)},
    {"key": "level10",   "name": ("⭐ Petarung Berpengalaman", "⭐ Seasoned Fighter"),
     "req": ("level", 10)},
    {"key": "blacksmith","name": ("🔨 Pandai Besi", "🔨 Blacksmith"),
     "req": ("total_crafts", 1)},
    {"key": "gold10k",   "name": ("💰 Sultan", "💰 Tycoon"),
     "req": ("total_gold_earned", 10000)},
    {"key": "habit200",  "name": ("⚡ Legenda Habit", "⚡ Habit Legend"),
     "req": ("total_habits_done", 200)},
    {"key": "level25",   "name": ("🌟 Master Dunia", "🌟 World Master"),
     "req": ("level", 25)},
    {"key": "tasks500",  "name": ("👑 Raja Produktivitas", "👑 Productivity King"),
     "req": ("total_tasks_completed", 500)},
]


def get_unlocked_titles(user_id):
    """Daftar title yang sudah terbuka: [{key, name, unlocked, current, target}]."""
    u = get_user(user_id)
    lang = u.get("language", "id")
    stats = {
        "longest_streak": u.get("longest_streak", 0) or 0,
        "total_habits_done": u.get("total_habits_done", 0) or 0,
        "total_gold_earned": u.get("total_gold_earned", 0) or 0,
        "total_tasks_completed": u.get("total_tasks_completed", 0) or 0,
        "total_crafts": u.get("total_crafts", 0) or 0,
        "level": u.get("level", 1) or 1,
        "pomodoro_sessions": get_pomodoro_stats(user_id)["total_sessions"],
    }
    out = []
    for t in TITLES:
        idx = 0 if lang == "id" else 1
        req = t["req"]
        if req is None:
            unlocked, current, target = True, 1, 0
        else:
            field, target = req
            current = stats.get(field, 0)
            unlocked = current >= target
        out.append({"key": t["key"], "name": t["name"][idx],
                    "unlocked": unlocked, "current": current, "target": target})
    return out


def set_title(user_id, title_key):
    """Pilih title yang tampil di profil & leaderboard."""
    keys = {t["key"] for t in get_unlocked_titles(user_id) if t["unlocked"]}
    if title_key not in keys and title_key != "":
        return {"ok": False}
    update_user(user_id, selected_title=title_key)
    return {"ok": True}


def get_title_display(user_id, lang="id"):
    """Nama title terpilih (untuk profil/leaderboard)."""
    u = get_user(user_id)
    key = u.get("selected_title") or "novice"
    for t in TITLES:
        if t["key"] == key:
            return t["name"][0] if lang == "id" else t["name"][1]
    return ""


# ── 🌙 SEASONAL EVENTS ───────────────────────────────────────────────────────

SEASONAL_EVENTS = {
    "ramadan": {
        "name": ("Ramadan & Lebaran", "Ramadan & Eid"), "icon": "🌙",
        "start": "02-15", "end": "04-15",
        "bosses": ["ketupat_golem"], "items": ["ketupat_feast"],
    },
    "halloween": {
        "name": ("Halloween", "Halloween"), "icon": "🎃",
        "start": "10-25", "end": "11-02",
        "bosses": ["pumpkin_king"], "items": ["candy_bag"],
    },
    "christmas": {
        "name": ("Natal", "Christmas"), "icon": "🎄",
        "start": "12-18", "end": "12-31",
        "bosses": ["krampus"], "items": ["snowball_fight"],
    },
}


def _md_in_window(md, start, end):
    """Cek 'MM-DD' dalam rentang (mendukung rentang yang melewati tahun baru)."""
    if start <= end:
        return start <= md <= end
    return md >= start or md <= end      # wrap, mis. 12-18 s/d 01-05


def get_active_seasonal_events(on_date=None):
    """Event yang aktif pada tanggal tertentu (default: hari ini)."""
    d = on_date or date.today()
    md = d.strftime("%m-%d")
    out = []
    for eid, e in SEASONAL_EVENTS.items():
        if _md_in_window(md, e["start"], e["end"]):
            out.append({"id": eid, "name": e["name"], "icon": e["icon"],
                        "bosses": e["bosses"], "items": e["items"]})
    return out


def _event_window_active(event_id, on_date=None):
    if not event_id or event_id not in SEASONAL_EVENTS:
        return False
    d = on_date or date.today()
    e = SEASONAL_EVENTS[event_id]
    return _md_in_window(d.strftime("%m-%d"), e["start"], e["end"])


def is_boss_available(boss_id, on_date=None):
    """Boss seasonal hanya bisa dilawan saat event-nya aktif; custom bebas."""
    if str(boss_id).startswith("custom_"):
        return get_custom_boss(boss_id) is not None
    boss = BOSSES.get(boss_id)
    if not boss:
        return False
    ev = boss.get("seasonal_event")
    if not ev:
        return True
    return _event_window_active(ev, on_date)


def is_shop_item_visible(item_id, on_date=None):
    """Item craft_only TIDAK tampil di shop; item seasonal hanya saat event."""
    item = SHOP_ITEMS.get(item_id, {})
    if item.get("craft_only"):
        return False
    ev = item.get("seasonal")
    if ev and not _event_window_active(ev, on_date):
        return False
    return True


# ══════════════════════════════════════════════════════════════════════════════
#  v1.3.0 TAHAP 4 — Insights, Korelasi, Wrapped, Talents, Custom Boss, PvP
# ══════════════════════════════════════════════════════════════════════════════

# ── 💡 INSIGHTS OTOMATIS ─────────────────────────────────────────────────────

_WEEKDAY_FULL = {
    "id": ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}


def get_insights(user_id):
    """Statistik insight otomatis untuk dashboard."""
    conn = get_conn()
    u = get_user(user_id)
    lang = u.get("language", "id")

    # Hari paling produktif (jumlah success per weekday, 90 hari terakhir)
    cutoff = (date.today() - timedelta(days=90)).isoformat()
    rows = conn.execute(
        "SELECT action_date, COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND action_date>=? GROUP BY action_date",
        (user_id, cutoff)
    ).fetchall()
    conn.close()

    weekday_counts = [0] * 7
    best_day, best_count = None, 0
    for r in rows:
        try:
            d = date.fromisoformat(r["action_date"])
        except ValueError:
            continue
        weekday_counts[d.weekday()] += r["c"]
        if r["c"] > best_count:
            best_day, best_count = r["action_date"], r["c"]

    top_wd = max(range(7), key=lambda i: weekday_counts[i]) if any(weekday_counts) else None
    names = _WEEKDAY_FULL.get(lang, _WEEKDAY_FULL["en"])

    # Daily yang sedang ber-streak
    conn = get_conn()
    active_streaks = conn.execute(
        "SELECT COUNT(*) c FROM dailies WHERE user_id=? AND streak>0", (user_id,)
    ).fetchone()["c"]
    conn.close()

    return {
        "top_weekday": names[top_wd] if top_wd is not None else None,
        "top_weekday_count": weekday_counts[top_wd] if top_wd is not None else 0,
        "best_day": best_day, "best_day_count": best_count,
        "longest_streak": u.get("longest_streak", 0) or 0,
        "active_streaks": active_streaks,
        "focus_minutes": get_pomodoro_stats(user_id)["total_minutes"],
        "has_data": any(weekday_counts),
    }


# ── 📊 KORELASI KESEHATAN ↔ PRODUKTIVITAS ────────────────────────────────────

def pearson(xs, ys):
    """Koefisien korelasi Pearson sederhana; 0 jika data tidak cukup/konstan."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = sum((x - mx) ** 2 for x in xs) ** 0.5
    den_y = sum((y - my) ** 2 for y in ys) ** 0.5
    if den_x == 0 or den_y == 0:
        return 0.0
    return num / (den_x * den_y)


def get_health_productivity_series(user_id, days=30):
    """Seri harian (tanggal, jam tidur, task selesai) + korelasi Pearson."""
    cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
    conn = get_conn()
    health = conn.execute(
        "SELECT log_date, sleep_hours FROM health_logs"
        " WHERE user_id=? AND log_date>=?", (user_id, cutoff)
    ).fetchall()
    tasks = conn.execute(
        "SELECT action_date, COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND action_date>=?"
        " GROUP BY action_date", (user_id, cutoff)
    ).fetchall()
    conn.close()

    sleep_map = {r["log_date"]: r["sleep_hours"] or 0 for r in health}
    task_map = {r["action_date"]: r["c"] for r in tasks}

    series = []
    for i in range(days):
        d = (date.today() - timedelta(days=days - 1 - i)).isoformat()
        series.append((d, sleep_map.get(d, 0.0), task_map.get(d, 0)))

    # Korelasi hanya di hari yang punya data tidur
    pairs = [(s, t) for _, s, t in series if s > 0]
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    return {"series": series, "correlation": pearson(xs, ys),
            "days_with_sleep_data": len(pairs)}


# ── 🎁 YEAR WRAPPED ──────────────────────────────────────────────────────────

def get_wrapped_years(user_id):
    """A13: tahun-tahun yang punya aktivitas (untuk pemilih tahun Year Wrapped).

    Digabung dari tiga sumber yang dipakai `get_year_wrapped`: riwayat task,
    sesi pomodoro, dan transaksi ekonomi. Dikembalikan menurun (terbaru dulu)
    dan selalu memuat tahun berjalan, sehingga pemilih tahun tidak pernah kosong
    walau pengguna baru mulai memakai aplikasi tahun ini.
    """
    from datetime import date as _d
    tahun = set()
    conn = get_conn()
    try:
        for sql, col in (
            ("SELECT DISTINCT substr(action_date,1,4) y FROM task_history WHERE user_id=?", "y"),
            ("SELECT DISTINCT substr(completed_at,1,4) y FROM pomodoro_sessions WHERE user_id=?", "y"),
            ("SELECT DISTINCT substr(date,1,4) y FROM economy_items WHERE user_id=?", "y"),
        ):
            try:
                for r in conn.execute(sql, (user_id,)).fetchall():
                    v = str(r[col] or "").strip()
                    if len(v) == 4 and v.isdigit():
                        tahun.add(int(v))
            except Exception:
                continue
    finally:
        conn.close()
    tahun.add(_d.today().year)
    return sorted(tahun, reverse=True)


def get_year_wrapped(user_id, year=None):
    """Ringkasan setahun ala 'Wrapped'. Sumber: task_history, pomodoro, ekonomi."""
    year = year or date.today().year
    yprefix = f"{year:04d}-"
    conn = get_conn()

    # Penyelesaian per tipe
    done_by_type = {}
    for r in conn.execute(
        "SELECT task_type, COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND substr(action_date,1,5)=?"
        " GROUP BY task_type", (user_id, yprefix)
    ).fetchall():
        done_by_type[r["task_type"]] = r["c"]

    # Hari aktif + hari terbaik
    days = conn.execute(
        "SELECT action_date, COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND substr(action_date,1,5)=?"
        " GROUP BY action_date ORDER BY c DESC", (user_id, yprefix)
    ).fetchall()
    conn.close()

    # Top 3 habit paling sering
    conn = get_conn()
    top = conn.execute(
        "SELECT th.task_id, COUNT(*) c FROM task_history th"
        " WHERE th.user_id=? AND th.action='success' AND th.task_type='habit'"
        " AND substr(th.action_date,1,5)=? GROUP BY th.task_id ORDER BY c DESC LIMIT 3",
        (user_id, yprefix)
    ).fetchall()
    top_habits = []
    for t in top:
        name_row = conn.execute("SELECT name, icon FROM habits WHERE id=?", (t["task_id"],)).fetchone()
        if name_row:
            top_habits.append({"name": name_row["name"], "icon": name_row["icon"], "count": t["c"]})
    pomo = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(duration_minutes),0) m FROM pomodoro_sessions"
        " WHERE user_id=? AND substr(completed_at,1,5)=?", (user_id, yprefix)
    ).fetchone()
    eco = conn.execute(
        "SELECT type, COALESCE(SUM(amount),0) s FROM economy_items"
        " WHERE user_id=? AND substr(date,1,5)=? GROUP BY type", (user_id, yprefix)
    ).fetchall()
    conn.close()

    eco_map = {r["type"]: r["s"] for r in eco}
    u = get_user(user_id)
    total_done = sum(done_by_type.values())
    return {
        "year": year,
        "total_done": total_done,
        "by_type": done_by_type,
        "active_days": len(days),
        "best_day": days[0]["action_date"] if days else None,
        "best_day_count": days[0]["c"] if days else 0,
        "top_habits": top_habits,
        "focus_sessions": pomo["c"],
        "focus_minutes": pomo["m"],
        "income": eco_map.get("income", 0),
        "expense": eco_map.get("expense", 0),
        "level": u.get("level", 1),
        "longest_streak": u.get("longest_streak", 0) or 0,
    }


# ── 🌳 TALENT TREE PER CLASS ─────────────────────────────────────────────────

TALENTS = {
    # Warrior ⚔️
    "warrior_t1_skin":    {"class": "warrior", "tier": 1, "icon": "🛡️",
                           "name": ("Iron Skin", "Iron Skin"), "buff": {"hp_reduc": 4},
                           "desc": ("-4 HP dari tiap kerusakan", "-4 HP from every hit")},
    "warrior_t1_rage":    {"class": "warrior", "tier": 1, "icon": "💢",
                           "name": ("Berserker", "Berserker"), "buff": {"boss_dmg": 4},
                           "desc": ("+4 Boss DMG", "+4 Boss DMG")},
    "warrior_t2_chest":   {"class": "warrior", "tier": 2, "icon": "💰",
                           "name": ("War Chest", "War Chest"), "buff": {"gold_pct": 8},
                           "desc": ("+8% Gold", "+8% Gold")},
    "warrior_t2_veteran": {"class": "warrior", "tier": 2, "icon": "🎖️",
                           "name": ("Veteran", "Veteran"), "buff": {"xp_pct": 8},
                           "desc": ("+8% XP", "+8% XP")},
    "warrior_t3_jugg":    {"class": "warrior", "tier": 3, "icon": "🏰",
                           "name": ("Juggernaut", "Juggernaut"), "buff": {"hp_reduc": 10},
                           "desc": ("-10 HP dari tiap kerusakan", "-10 HP from every hit")},
    "warrior_t3_slayer":  {"class": "warrior", "tier": 3, "icon": "⚔️",
                           "name": ("Slayer", "Slayer"), "buff": {"boss_dmg": 10},
                           "desc": ("+10 Boss DMG", "+10 Boss DMG")},
    # Mage 🧙
    "mage_t1_mana":       {"class": "mage", "tier": 1, "icon": "🔮",
                           "name": ("Mana Well", "Mana Well"), "buff": {"mp_bonus": 10},
                           "desc": ("+10 Max MP", "+10 Max MP")},
    "mage_t1_mind":       {"class": "mage", "tier": 1, "icon": "📖",
                           "name": ("Arcane Mind", "Arcane Mind"), "buff": {"xp_pct": 6},
                           "desc": ("+6% XP", "+6% XP")},
    "mage_t2_alch":       {"class": "mage", "tier": 2, "icon": "⚗️",
                           "name": ("Alchemist", "Alchemist"), "buff": {"gold_pct": 8},
                           "desc": ("+8% Gold", "+8% Gold")},
    "mage_t2_flow":       {"class": "mage", "tier": 2, "icon": "🌊",
                           "name": ("Focus Flow", "Focus Flow"), "buff": {"mp_bonus": 15},
                           "desc": ("+15 Max MP", "+15 Max MP")},
    "mage_t3_arch":       {"class": "mage", "tier": 3, "icon": "🌟",
                           "name": ("Archmage", "Archmage"), "buff": {"xp_pct": 15},
                           "desc": ("+15% XP", "+15% XP")},
    "mage_t3_hex":        {"class": "mage", "tier": 3, "icon": "🪄",
                           "name": ("Hexer", "Hexer"), "buff": {"boss_dmg": 10},
                           "desc": ("+10 Boss DMG", "+10 Boss DMG")},
    # Archer 🏹
    "archer_t1_keen":     {"class": "archer", "tier": 1, "icon": "🎯",
                           "name": ("Keen Eye", "Keen Eye"), "buff": {"xp_pct": 6},
                           "desc": ("+6% XP", "+6% XP")},
    "archer_t1_scout":    {"class": "archer", "tier": 1, "icon": "🥾",
                           "name": ("Scout", "Scout"), "buff": {"gold_pct": 6},
                           "desc": ("+6% Gold", "+6% Gold")},
    "archer_t2_tracker":  {"class": "archer", "tier": 2, "icon": "🐾",
                           "name": ("Tracker", "Tracker"), "buff": {"boss_dmg": 5},
                           "desc": ("+5 Boss DMG", "+5 Boss DMG")},
    "archer_t2_quiver":   {"class": "archer", "tier": 2, "icon": "🏹",
                           "name": ("Endless Quiver", "Endless Quiver"), "buff": {"gold_pct": 8},
                           "desc": ("+8% Gold", "+8% Gold")},
    "archer_t3_deadeye":  {"class": "archer", "tier": 3, "icon": "☄️",
                           "name": ("Deadeye", "Deadeye"), "buff": {"boss_dmg": 12},
                           "desc": ("+12 Boss DMG", "+12 Boss DMG")},
    "archer_t3_ranger":   {"class": "archer", "tier": 3, "icon": "🌲",
                           "name": ("Ranger Lord", "Ranger Lord"), "buff": {"xp_pct": 15},
                           "desc": ("+15% XP", "+15% XP")},
    # Healer ❤️ — defensive/support
    "healer_t1_medic":    {"class": "healer", "tier": 1, "icon": "💊",
                           "name": ("Medic", "Medic"), "buff": {"hp_reduc": 4},
                           "desc": ("-4 HP dari tiap kerusakan", "-4 HP from every hit")},
    "healer_t1_bless":    {"class": "healer", "tier": 1, "icon": "🙏",
                           "name": ("Blessing", "Blessing"), "buff": {"xp_pct": 8},
                           "desc": ("+8% XP", "+8% XP")},
    "healer_t2_charity":  {"class": "healer", "tier": 2, "icon": "🎁",
                           "name": ("Charity", "Charity"), "buff": {"gold_pct": 8},
                           "desc": ("+8% Gold", "+8% Gold")},
    "healer_t2_prayer":   {"class": "healer", "tier": 2, "icon": "🕯️",
                           "name": ("Prayer", "Prayer"), "buff": {"mp_bonus": 15},
                           "desc": ("+15 Max MP", "+15 Max MP")},
    "healer_t3_guard":    {"class": "healer", "tier": 3, "icon": "😇",
                           "name": ("Guardian", "Guardian"), "buff": {"hp_reduc": 10},
                           "desc": ("-10 HP dari tiap kerusakan", "-10 HP from every hit")},
    "healer_t3_holy":     {"class": "healer", "tier": 3, "icon": "✨",
                           "name": ("Holy Strike", "Holy Strike"), "buff": {"boss_dmg": 8},
                           "desc": ("+8 Boss DMG", "+8 Boss DMG")},
    # Rogue 🗡
    "rogue_t1_pick":      {"class": "rogue", "tier": 1, "icon": "🪙",
                           "name": ("Pickpocket", "Pickpocket"), "buff": {"gold_pct": 6},
                           "desc": ("+6% Gold", "+6% Gold")},
    "rogue_t1_nimble":    {"class": "rogue", "tier": 1, "icon": "💨",
                           "name": ("Nimble", "Nimble"), "buff": {"xp_pct": 6},
                           "desc": ("+6% XP", "+6% XP")},
    "rogue_t2_shadow":    {"class": "rogue", "tier": 2, "icon": "🌫️",
                           "name": ("Shadow Mend", "Shadow Mend"), "buff": {"hp_reduc": 4},
                           "desc": ("-4 HP dari tiap kerusakan", "-4 HP from every hit")},
    "rogue_t2_loot":      {"class": "rogue", "tier": 2, "icon": "💎",
                           "name": ("Lootmaster", "Lootmaster"), "buff": {"gold_pct": 10},
                           "desc": ("+10% Gold", "+10% Gold")},
    "rogue_t3_phantom":   {"class": "rogue", "tier": 3, "icon": "👤",
                           "name": ("Phantom", "Phantom"), "buff": {"gold_pct": 15},
                           "desc": ("+15% Gold", "+15% Gold")},
    "rogue_t3_assassin":  {"class": "rogue", "tier": 3, "icon": "🗡️",
                           "name": ("Assassin", "Assassin"), "buff": {"boss_dmg": 12},
                           "desc": ("+12 Boss DMG", "+12 Boss DMG")},
}

TALENT_POINT_PER_LEVELS = 5   # 1 poin tiap 5 level


def get_talent_state(user_id):
    """{points, class, unlocked:set, tiers:{1:[node...],...}} untuk UI."""
    u = get_user(user_id)
    cls = u.get("avatar_class", "warrior")
    lang = u.get("language", "id")
    level = u.get("level", 1) or 1
    spent = u.get("talent_points_spent", 0) or 0
    conn = get_conn()
    progress = conn.execute("SELECT earned FROM talent_progress WHERE user_id=?", (user_id,)).fetchone()
    earned = progress["earned"] if progress else level // TALENT_POINT_PER_LEVELS
    rows = conn.execute("SELECT talent_key FROM user_talents WHERE user_id=?",
                        (user_id,)).fetchall()
    conn.close()
    unlocked = {r["talent_key"] for r in rows}

    tiers = {1: [], 2: [], 3: []}
    for key, t in TALENTS.items():
        if t["class"] != cls:
            continue
        idx = 0 if lang == "id" else 1
        tier = t["tier"]
        if key in unlocked:
            reason = "owned"
        elif max(0, earned - spent) < tier:
            reason = "points"
        elif level < tier * TALENT_POINT_PER_LEVELS:
            reason = "level"
        elif tier > 1 and not any(k in unlocked for k, node in TALENTS.items()
                                  if node["class"] == cls and node["tier"] == tier - 1):
            reason = "prereq"
        else:
            reason = None
        tiers[tier].append({
            "key": key, "icon": t["icon"], "name": t["name"][idx],
            "desc": t["desc"][idx], "tier": tier,
            "unlocked": key in unlocked, "cost": tier,
            "can_unlock": reason is None, "lock_reason": reason,
            "tier_req_level": tier * TALENT_POINT_PER_LEVELS,
        })
    return {"points": max(0, earned - spent), "earned": earned,
            "class": cls, "level": level, "unlocked": unlocked, "tiers": tiers}


def can_unlock_talent(user_id, talent_key):
    """Aturan: class cocok, belum di-unlock, punya poin, level ≥ tier×5,
    dan tier N>1 butuh minimal 1 talent di tier N-1."""
    st = get_talent_state(user_id)
    t = TALENTS.get(talent_key)
    if not t or t["class"] != st["class"]:
        return {"ok": False, "reason": "class"}
    if talent_key in st["unlocked"]:
        return {"ok": False, "reason": "owned"}
    if st["points"] < t["tier"]:
        return {"ok": False, "reason": "points"}
    tier = t["tier"]
    if st["level"] < tier * TALENT_POINT_PER_LEVELS:
        return {"ok": False, "reason": "level",
                "need_level": tier * TALENT_POINT_PER_LEVELS}
    if tier > 1:
        prev = [k for k, x in TALENTS.items()
                if x["class"] == st["class"] and x["tier"] == tier - 1]
        if not any(k in st["unlocked"] for k in prev):
            return {"ok": False, "reason": "prereq", "tier": tier}
    return {"ok": True}


@retry_on_lock
def unlock_talent(user_id, talent_key):
    """Beli 1 node talent dengan 1 poin, lalu hitung ulang buff."""
    # Validate and spend under the same SQLite write lock. A separate
    # connection prevents unrelated pooled work from committing this action.
    conn = sqlite3.connect(DB_PATH, timeout=60.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("SELECT avatar_class, level, talent_points_spent FROM users WHERE id=?", (user_id,)).fetchone()
        talent = TALENTS.get(talent_key)
        keys = {r[0] for r in conn.execute("SELECT talent_key FROM user_talents WHERE user_id=?", (user_id,))}
        reason = None
        if not user or not talent or talent['class'] != user['avatar_class']:
            reason = 'class'
        elif talent_key in keys:
            reason = 'owned'
        elif max(0, (conn.execute("SELECT earned FROM talent_progress WHERE user_id=?", (user_id,)).fetchone() or [0])[0] - (user['talent_points_spent'] or 0)) < talent['tier']:
            reason = 'points'
        elif (user['level'] or 1) < talent['tier'] * TALENT_POINT_PER_LEVELS:
            reason = 'level'
        elif talent['tier'] > 1 and not any(
                k in keys for k, value in TALENTS.items()
                if value['class'] == talent['class'] and value['tier'] == talent['tier'] - 1):
            reason = 'prereq'
        if reason:
            conn.rollback()
            return {"ok": False, "msg": tr_db(user_id=user_id, key="db_talent_cant", reason=reason)}
        conn.execute("INSERT INTO user_talents(user_id, talent_key) VALUES(?,?)", (user_id, talent_key))
        conn.execute("UPDATE users SET talent_points_spent=COALESCE(talent_points_spent,0)+? WHERE id=?", (talent['tier'], user_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    recalculate_all_buffs(user_id)
    # M09b (Kanal C): unlock dicatat server; server memvalidasi ulang
    # class/level/poin/prasyarat dari katalognya sendiri.
    t = TALENTS[talent_key]
    u = get_user(user_id)
    name = t["name"][0] if u.get("language", "id") == "id" else t["name"][1]
    log.info(f"Talent unlocked user_id={user_id}: {talent_key}")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_talent_unlocked",
                                     icon=t["icon"], name=name)}


# ── 👾 CUSTOM BOSS (buatan user/guild) ────────────────────────────────────────

CUSTOM_BOSS_ICONS = ["👾", "👹", "🤖", "🦖", "🐙", "🦂", "🧌", "🐉", "🦇", "🍄"]


def _boss_from_custom(row):
    """Ubah baris custom_bosses → dict ala BOSSES."""
    return {"name": row["name"], "icon": row["icon"], "tier": "custom",
            "hp": row["hp"], "atk": row["atk"],
            "xp": max(50, row["hp"] // 2), "gold": max(20, row["hp"] // 5),
            "min_level": row["min_level"], "custom": True}


def get_custom_boss(boss_key):
    """boss_key 'custom_<id>' → dict boss atau None."""
    if not str(boss_key).startswith("custom_"):
        return None
    try:
        cid = int(str(boss_key)[7:])
    except ValueError:
        return None
    conn = get_conn()
    row = conn.execute("SELECT * FROM custom_bosses WHERE id=?", (cid,)).fetchone()
    conn.close()
    return _boss_from_custom(row) if row else None


def get_effective_boss(boss_key):
    """BOSSES biasa dulu, fallback ke custom_bosses."""
    b = BOSSES.get(boss_key)
    if b:
        return b
    return get_custom_boss(boss_key)


def get_all_bosses_for_guild(guild_id):
    """BOSSES bawaan + custom milik guild ini: {boss_key: boss_dict}."""
    all_b = dict(BOSSES)
    conn = get_conn()
    if guild_id:
        rows = conn.execute(
            "SELECT * FROM custom_bosses WHERE guild_id=? OR guild_id IS NULL",
            (guild_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM custom_bosses WHERE guild_id IS NULL",
                            ()).fetchall()
    conn.close()
    for r in rows:
        all_b[f"custom_{r['id']}"] = _boss_from_custom(r)
    return all_b


def create_custom_boss(user_id, guild_id, name, icon, hp, atk, min_level=1):
    """Validasi + simpan boss buatan user."""
    name = (name or "").strip()
    if not (3 <= len(name) <= 30):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_cboss_name_bad")}
    if icon not in CUSTOM_BOSS_ICONS:
        icon = CUSTOM_BOSS_ICONS[0]
    try:
        hp = int(hp); atk = int(atk); min_level = int(min_level)
    except (TypeError, ValueError):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_cboss_bad_stats")}
    if not (100 <= hp <= 10000) or not (1 <= atk <= 150) or not (1 <= min_level <= 99):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_cboss_bad_stats")}
    conn = get_conn()
    conn.execute(
        "INSERT INTO custom_bosses(guild_id, creator_id, name, icon, hp, atk, min_level)"
        " VALUES(?,?,?,?,?,?,?)",
        (guild_id, user_id, name, icon, hp, atk, min_level))
    conn.commit()
    conn.close()
    log.info(f"Custom boss dibuat user_id={user_id}: '{name}' (hp={hp}, atk={atk})")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_cboss_created", name=name)}


def delete_custom_boss(user_id, boss_db_id):
    conn = get_conn()
    conn.execute("DELETE FROM custom_bosses WHERE id=? AND creator_id=?",
                 (boss_db_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}


# ── ⚔️ PvP STREAK BATTLE (tantangan produktivitas antar-teman) ───────────────

PVP_DURATION_DAYS = 7
PVP_WINNER_XP = 100
PVP_WINNER_GOLD = 50


def _are_friends(a, b):
    conn = get_conn()
    r = conn.execute(
        "SELECT 1 FROM friends WHERE user_id=? AND friend_id=? AND status='accepted'",
        (a, b)).fetchone()
    conn.close()
    return bool(r)


def _pvp_score(user_id, start, end):
    conn = get_conn()
    r = conn.execute(
        "SELECT COUNT(*) c FROM task_history"
        " WHERE user_id=? AND action='success' AND action_date>=? AND action_date<=?",
        (user_id, start, end)).fetchone()
    conn.close()
    return r["c"]


def send_pvp_challenge(user_id, friend_id):
    """Kirim tantangan PvP 7 hari ke teman (status accepted)."""
    if not _are_friends(user_id, friend_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pvp_not_friends")}
    conn = get_conn()
    dup = conn.execute(
        "SELECT 1 FROM pvp_challenges WHERE status IN ('pending','active')"
        " AND ((challenger_id=? AND opponent_id=?) OR (challenger_id=? AND opponent_id=?))",
        (user_id, friend_id, friend_id, user_id)).fetchone()
    if dup:
        conn.close()
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_pvp_dup")}
    conn.execute(
        "INSERT INTO pvp_challenges(challenger_id, opponent_id) VALUES(?,?)",
        (user_id, friend_id))
    conn.commit()
    conn.close()
    log.info(f"PvP challenge: {user_id} → {friend_id}")
    return {"ok": True, "msg": tr_db(user_id=user_id, key="db_pvp_sent")}


def respond_pvp_challenge(challenge_id, user_id, accept=True):
    """Terima/tolak tantangan (hanya oleh opponent)."""
    conn = get_conn()
    ch = conn.execute("SELECT * FROM pvp_challenges WHERE id=?", (challenge_id,)).fetchone()
    if not ch or ch["opponent_id"] != user_id or ch["status"] != "pending":
        conn.close()
        return {"ok": False}
    if accept:
        today = date.today()
        end = today + timedelta(days=PVP_DURATION_DAYS - 1)
        conn.execute(
            "UPDATE pvp_challenges SET status='active', start_date=?, end_date=? WHERE id=?",
            (today.isoformat(), end.isoformat(), challenge_id))
    else:
        conn.execute("UPDATE pvp_challenges SET status='declined' WHERE id=?",
                     (challenge_id,))
    conn.commit()
    conn.close()
    return {"ok": True}


def _finalize_pvp_if_due(ch):
    """Jika lewat end_date: tentukan pemenang + beri hadiah. Return row terbaru."""
    if ch["status"] != "active" or not ch["end_date"]:
        return ch
    if date.today() <= date.fromisoformat(ch["end_date"]):
        return ch
    ca = _pvp_score(ch["challenger_id"], ch["start_date"], ch["end_date"])
    cb = _pvp_score(ch["opponent_id"], ch["start_date"], ch["end_date"])
    winner = ch["challenger_id"] if ca > cb else (ch["opponent_id"] if cb > ca else None)
    conn = get_conn()
    conn.execute("UPDATE pvp_challenges SET status='finished', winner_id=? WHERE id=?",
                 (winner, ch["id"]))
    conn.commit()
    conn.close()
    if winner:
        gain_xp_gold(winner, PVP_WINNER_XP, PVP_WINNER_GOLD)
        add_notification(winner, tr_db(user_id=winner, key="db_pvp_won",
                                       xp=PVP_WINNER_XP, gold=PVP_WINNER_GOLD), "success")
    log.info(f"PvP #{ch['id']} selesai: {ca}-{cb}, winner={winner}")
    conn = get_conn()
    row = conn.execute("SELECT * FROM pvp_challenges WHERE id=?", (ch["id"],)).fetchone()
    conn.close()
    return row


def get_pvp_challenges(user_id):
    """Semua tantangan user (pending/active/finished) dengan skor live."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM pvp_challenges WHERE challenger_id=? OR opponent_id=?"
        " ORDER BY id DESC LIMIT 20", (user_id, user_id)).fetchall()
    conn.close()

    out = []
    for ch in rows:
        ch = _finalize_pvp_if_due(dict(ch))
        opp_id = ch["opponent_id"] if ch["challenger_id"] == user_id else ch["challenger_id"]
        ou = get_user(opp_id)
        item = {
            "id": ch["id"], "status": ch["status"],
            "is_challenger": ch["challenger_id"] == user_id,
            "opponent_name": ou.get("display_name") or ou.get("username", "?"),
            "opponent_id": opp_id,
            "start": ch["start_date"], "end": ch["end_date"],
            "winner_id": ch["winner_id"],
        }
        if ch["status"] in ("active", "finished") and ch["start_date"]:
            start, end = ch["start_date"], ch["end_date"]
            item["my_score"] = _pvp_score(user_id, start, end)
            item["opponent_score"] = _pvp_score(opp_id, start, end)
            try:
                item["days_left"] = max(0, (date.fromisoformat(end)
                                            - date.today()).days + 1)
            except (ValueError, TypeError):
                item["days_left"] = 0
        out.append(item)
    return out


# ── ♿ AKSESIBILITAS & ONBOARDING ─────────────────────────────────────────────

def set_font_scale(user_id, scale):
    """Skala font UI (80–140%)."""
    try:
        scale = int(scale)
    except (TypeError, ValueError):
        return False
    scale = max(80, min(140, scale))
    update_user(user_id, font_scale=scale)
    return True


def set_high_contrast(user_id, enabled):
    update_user(user_id, high_contrast=1 if enabled else 0)
    return True


def mark_onboarding_done(user_id):
    update_user(user_id, onboarding_done=1)


def set_dashboard_widgets(user_id, widgets):
    """Simpan konfigurasi widget dashboard (list of dict) sebagai JSON."""
    update_user(user_id, dashboard_widgets=json.dumps(widgets, ensure_ascii=False))


def get_daily_task_counts(user_id, days=28):
    """Hitung jumlah task yang diselesaikan per hari (semua jenis tugas) untuk
    28 hari terakhir, dari `task_history` (ACTION='success'). Ini sumber data
    HEATMAP yang akurat — bukan hanya `last_done` terakhir per daily.

    Return dict {YYYY-MM-DD: count} untuk N hari terakhir (termasuk hari ini).
    """
    conn = get_conn()
    today = date.today()
    start = today - timedelta(days=days - 1)
    rows = conn.execute(
        "SELECT action_date, COUNT(*) c FROM task_history "
        "WHERE user_id=? AND action='success' AND action_date>=? AND action_date<=? "
        "GROUP BY action_date",
        (user_id, start.isoformat(), today.isoformat()),
    ).fetchall()
    conn.close()
    counts = {r["action_date"]: int(r["c"]) for r in rows}
    out = {}
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        out[d] = counts.get(d, 0)
    return out


def get_dashboard_widgets(user_id):
    """Konfigurasi widget dashboard; default jika belum diatur."""
    u = get_user(user_id)
    raw = u.get("dashboard_widgets") or ""
    try:
        data = json.loads(raw)
        if isinstance(data, list) and data:
            return data
    except (ValueError, TypeError):
        pass
    return [
        {"key": "heatmap", "visible": True, "compact": False},
        {"key": "insights", "visible": True, "compact": False},
        {"key": "health_chart", "visible": True, "compact": False},
    ]


# ========== LEARNING PAGE (NotebookLM) ==========
def set_gemini_api_key(user_id, api_key):
    """Simpan API key Gemini untuk user."""
    conn = get_conn()
    conn.execute("UPDATE users SET gemini_api_key=? WHERE id=?", (api_key, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}

def get_gemini_api_key(user_id):
    u = get_user(user_id)
    return (u.get("gemini_api_key") or "").strip() if u else ""

# ── Notebooks ──
def _notebook_icon(value):
    """A15: bersihkan ikon notebook — emoji pendek, tanpa spasi berlebih, fallback 📚."""
    s = str(value or "").strip()
    s = "".join(ch for ch in s if ch not in "\r\n\t")
    if not s:
        return "📚"
    return s[:8]


def create_learning_notebook(user_id, title, icon="📚", description=""):
    """A15: ikon & deskripsi notebook ikut disimpan (dulu parameter ini tidak ada sehingga
    ikon pilihan user hilang dan rail kiri Learning selalu menampilkan 📚)."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO learning_notebooks(user_id, title, icon, description, updated_at)"
        " VALUES(?,?,?,?,datetime('now'))",
        (user_id, (title or "Notebook").strip() or "Notebook", _notebook_icon(icon),
         str(description or "").strip()[:400]))
    nid = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "notebook_id": nid}

def get_learning_notebooks(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM learning_notebooks WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_learning_notebook(notebook_id, user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM learning_notebooks WHERE id=? AND user_id=?", (notebook_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None

def delete_learning_notebook(notebook_id, user_id):
    conn = get_conn()
    conn.execute("DELETE FROM learning_notebooks WHERE id=? AND user_id=?", (notebook_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}

def update_learning_notebook(notebook_id, user_id, title=None, icon=None, description=None):
    """A15: update parsial — hanya kolom yang dikirim yang diubah.

    `title=None` (default) berarti judul tidak disentuh, sehingga mengubah ikon tidak
    berisiko mengosongkan judul (pola bug yang sama seperti update reminder di A12).
    """
    sets, args = [], []
    if title is not None:
        sets.append("title=?")
        args.append(str(title).strip())
    if icon is not None:
        sets.append("icon=?")
        args.append(_notebook_icon(icon))
    if description is not None:
        sets.append("description=?")
        args.append(str(description).strip()[:400])
    if not sets:
        return {"ok": False, "msg": "learning_no_fields"}
    sets.append("updated_at=datetime('now')")
    conn = get_conn()
    conn.execute("UPDATE learning_notebooks SET %s WHERE id=? AND user_id=?" % ", ".join(sets),
                 (*args, notebook_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}

# ── Sources ──
def add_learning_source(notebook_id, user_id, type_, title, path, content,
                         file_name="", mime_type="", file_size=0, file_path="", rich_html="", rich_attachments="[]"):
    conn = get_conn()
    # C02: kolom file_* selalu ada (migrasi di init_db); parameter opsional agar
    # pemanggil lama (teks tempel/URL) tetap jalan tanpa perubahan.
    cur = conn.execute("INSERT INTO learning_sources(notebook_id, user_id, type, title, path, content,"
                       " file_name, mime_type, file_size, file_path, rich_html, rich_attachments, extracted_at)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?,?, datetime('now'))",
                       (notebook_id, user_id, type_, title, path, content,
                        file_name or "", mime_type or "", int(file_size or 0), file_path or "", rich_html or "", rich_attachments or "[]"))
    sid = cur.lastrowid
    conn.commit()
    conn.close()
    # Chunking
    try:
        import learning_helper as lh
        chunks = lh.chunk_text(content)
    except:
        # Fallback simple chunk
        chunks = [content[i:i+800] for i in range(0, len(content), 800)]
    conn = get_conn()
    for idx, ch in enumerate(chunks):
        conn.execute("INSERT INTO learning_chunks(source_id, chunk_text, chunk_index) VALUES(?,?,?)", (sid, ch, idx))
    conn.commit()
    conn.close()
    return {"ok": True, "source_id": sid, "chunks": len(chunks)}

def get_learning_sources(notebook_id, user_id=None):
    conn = get_conn()
    # Avoid loading potentially large snapshots for every notebook refresh.
    select = ("id, notebook_id, user_id, type, title, path, content, created_at, "
              "file_name, mime_type, file_size, file_path, extracted_at, summary")
    if user_id:
        rows = conn.execute("SELECT " + select + " FROM learning_sources WHERE notebook_id=? AND user_id=? ORDER BY created_at DESC", (notebook_id, user_id)).fetchall()
    else:
        rows = conn.execute("SELECT " + select + " FROM learning_sources WHERE notebook_id=? ORDER BY created_at DESC", (notebook_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def delete_learning_source(source_id, user_id):
    # C02: hapus chunk + baris + berkas KELOLAAN app saja.
    conn = get_conn()
    row = conn.execute("SELECT file_path FROM learning_sources WHERE id=? AND user_id=?",
                       (source_id, user_id)).fetchone()
    conn.execute("DELETE FROM learning_chunks WHERE source_id=?", (source_id,))
    conn.execute("DELETE FROM learning_sources WHERE id=? AND user_id=?", (source_id, user_id))
    conn.commit()
    conn.close()
    fp = (row["file_path"] if row else "") or ""
    if fp and is_managed_source_file(fp):
        try:
            os.remove(fp)
        except Exception:
            pass
    return {"ok": True}


def get_learning_source(source_id, user_id):
    """C02: satu baris sumber milik user (dict) atau None."""
    conn = get_conn()
    row = conn.execute("SELECT * FROM learning_sources WHERE id=? AND user_id=?",
                       (source_id, user_id)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_learning_source_content(source_id, user_id, content):
    """C02: ganti isi + bangun ulang chunk + cap extracted_at (re-extract)."""
    conn = get_conn()
    conn.execute("UPDATE learning_sources SET content=?, extracted_at=datetime('now') "
                 "WHERE id=? AND user_id=?", (content, source_id, user_id))
    conn.execute("DELETE FROM learning_chunks WHERE source_id=?", (source_id,))
    conn.commit()
    conn.close()
    try:
        import learning_helper as lh
        chunks = lh.chunk_text(content)
    except Exception:
        chunks = [content[i:i + 800] for i in range(0, len(content), 800)]
    conn = get_conn()
    for idx, ch in enumerate(chunks):
        conn.execute("INSERT INTO learning_chunks(source_id, chunk_text, chunk_index) VALUES(?,?,?)",
                     (source_id, ch, idx))
    conn.commit()
    conn.close()
    return {"ok": True, "chunks": len(chunks)}


def update_learning_source_summary(source_id, user_id, summary):
    """C03: simpan ringkasan panduan (backfill malas dari _nb_map)."""
    conn = get_conn()
    conn.execute("UPDATE learning_sources SET summary=? WHERE id=? AND user_id=?",
                 (summary or "", source_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}


def learning_sources_root():
    """C02: folder learning_sources/ absolut (sama dengan api_server)."""
    try:
        base = os.path.dirname(os.path.abspath(DB_PATH))
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    root = os.path.join(base, "learning_sources")
    try:
        os.makedirs(root, exist_ok=True)
    except Exception:
        pass
    return root


def is_managed_source_file(path):
    """C02: True hanya bila path absolut di bawah learning_sources/ app."""
    try:
        if not path:
            return False
        root = os.path.realpath(learning_sources_root())
        fp = os.path.realpath(path)
        return fp == root or fp.startswith(root + os.sep)
    except Exception:
        return False

def get_learning_chunks(notebook_id, user_id=None):
    conn = get_conn()
    # Ambil semua chunks untuk notebook ini
    rows = conn.execute("""
        SELECT c.chunk_text, c.source_id, s.title as source_title
        FROM learning_chunks c
        JOIN learning_sources s ON s.id = c.source_id
        WHERE s.notebook_id=? 
        ORDER BY c.chunk_index
    """, (notebook_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_relevant_chunks(notebook_id, query, top_k=3):
    """Cari chunks relevan via keyword overlap (simple RAG)."""
    all_chunks = get_learning_chunks(notebook_id)
    if not all_chunks:
        return []
    try:
        import learning_helper as lh
        texts = [c["chunk_text"] for c in all_chunks]
        relevant = lh.find_relevant_chunks(texts, query, top_k)
        # Map back to dict with source
        result = []
        for r in relevant:
            for ch in all_chunks:
                if ch["chunk_text"] == r:
                    result.append(ch)
                    break
        return result[:top_k]
    except:
        # Fallback: just return first few
        return all_chunks[:top_k]

# ── Chats ──
def add_learning_chat(notebook_id, role, content, citations=None):
    conn = get_conn()
    conn.execute("INSERT INTO learning_chats(notebook_id, role, content, citations) VALUES(?,?,?,?)",
                 (notebook_id, role, content, json.dumps(citations) if citations else None))
    conn.commit()
    conn.close()
    return {"ok": True}

def get_learning_chats(notebook_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM learning_chats WHERE notebook_id=? ORDER BY created_at ASC", (notebook_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def clear_learning_chats(notebook_id):
    conn = get_conn()
    conn.execute("DELETE FROM learning_chats WHERE notebook_id=?", (notebook_id,))
    conn.commit()
    conn.close()
    return {"ok": True}

# ── C04: catatan tersimpan (dari jawaban AI) ─────────────────────────────
def add_learning_note(notebook_id, user_id, title, content):
    conn = get_conn()
    cur = conn.execute("INSERT INTO learning_notes(notebook_id, user_id, title, content)"
                       " VALUES(?,?,?,?)",
                       (notebook_id, user_id, (title or "").strip() or "Catatan",
                        (content or "").strip()))
    nid = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "note_id": nid}


def get_learning_notes(notebook_id, user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM learning_notes WHERE notebook_id=? AND user_id=?"
                        " ORDER BY created_at DESC", (notebook_id, user_id)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_learning_note(note_id, user_id):
    conn = get_conn()
    conn.execute("DELETE FROM learning_notes WHERE id=? AND user_id=?", (note_id, user_id))
    conn.commit()
    conn.close()
    return {"ok": True}

# ── A08: audio podcast dua host (cache per generasi) ────────────────────
def save_learning_audio(notebook_id, generation_id, path, language="id", engine="",
                        voice_a="", voice_b="", duration_sec=0.0, size_bytes=0,
                        turns=None):
    """Simpan/ganti metadata audio podcast satu generasi (1 baris per generasi)."""
    conn = get_conn()
    try:
        conn.execute(
            "DELETE FROM learning_audio WHERE notebook_id=? AND generation_id IS ?",
            (notebook_id, generation_id),
        )
        conn.execute(
            """INSERT INTO learning_audio(notebook_id, generation_id, path, language, engine,
                                          voice_a, voice_b, duration_sec, size_bytes, turns_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (notebook_id, generation_id, path, language, engine, voice_a, voice_b,
             float(duration_sec or 0), int(size_bytes or 0),
             json.dumps(turns) if turns else None),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def get_learning_audio(notebook_id, generation_id):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM learning_audio WHERE notebook_id=? AND generation_id IS ? ORDER BY id DESC LIMIT 1",
            (notebook_id, generation_id),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    data = dict(row)
    try:
        data["turns"] = json.loads(data.get("turns_json") or "[]")
    except Exception:
        data["turns"] = []
    return data


def delete_learning_audio(notebook_id, generation_id=None):
    conn = get_conn()
    try:
        if generation_id is None:
            conn.execute("DELETE FROM learning_audio WHERE notebook_id=?", (notebook_id,))
        else:
            conn.execute("DELETE FROM learning_audio WHERE notebook_id=? AND generation_id IS ?",
                         (notebook_id, generation_id))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def get_learning_generation_row(generation_id, notebook_id):
    """Baris generasi mentah (dipakai A08 untuk mengambil transkrip podcast)."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM learning_generations WHERE id=? AND notebook_id=?",
            (generation_id, notebook_id),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def get_learning_source_rows(notebook_id, user_id=None):
    """Semua sumber mentah satu notebook (A08: grounding per sourceId)."""
    conn = get_conn()
    try:
        if user_id:
            rows = conn.execute(
                "SELECT * FROM learning_sources WHERE notebook_id=? AND user_id=? ORDER BY id ASC",
                (notebook_id, user_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM learning_sources WHERE notebook_id=? ORDER BY id ASC",
                (notebook_id,),
            ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]

# ── Generations (Studio) ──
def add_learning_generation(notebook_id, type_, title, content):
    conn = get_conn()
    cur = conn.execute("INSERT INTO learning_generations(notebook_id, type, title, content) VALUES(?,?,?,?)",
                       (notebook_id, type_, title, content))
    gid = cur.lastrowid
    conn.commit()
    conn.close()
    return {"ok": True, "generation_id": gid}

def get_learning_generations(notebook_id, type_=None):
    conn = get_conn()
    if type_:
        rows = conn.execute("SELECT * FROM learning_generations WHERE notebook_id=? AND type=? ORDER BY created_at DESC", (notebook_id, type_)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM learning_generations WHERE notebook_id=? ORDER BY created_at DESC", (notebook_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_learning_generation(gen_id, notebook_id):
    """A06: satu baris generasi Studio (dipakai rename/duplikat/ekspor artefak)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM learning_generations WHERE id=? AND notebook_id=?", (gen_id, notebook_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def rename_learning_generation(gen_id, notebook_id, title):
    """A06: ganti nama artefak Studio. Judul wajib tidak kosong, maksimal 120 karakter."""
    clean = " ".join(str(title or "").split())[:120]
    if not clean:
        return {"ok": False, "msg": "title_required"}
    conn = get_conn()
    cur = conn.execute(
        "UPDATE learning_generations SET title=?, updated_at=datetime('now') WHERE id=? AND notebook_id=?",
        (clean, gen_id, notebook_id),
    )
    conn.commit()
    changed = cur.rowcount
    conn.close()
    if not changed:
        return {"ok": False, "msg": "learning_not_found"}
    return {"ok": True, "generationId": str(gen_id), "title": clean}


def duplicate_learning_generation(gen_id, notebook_id):
    """A06: duplikat artefak Studio (judul + " (copy)") tanpa menyentuh aslinya."""
    row = get_learning_generation(gen_id, notebook_id)
    if not row:
        return {"ok": False, "msg": "learning_not_found"}
    base = " ".join(str(row.get("title") or "Artifact").split()) or "Artifact"
    suffix = " (copy)"
    title = (base[:120 - len(suffix)] + suffix)
    res = add_learning_generation(
        notebook_id, row.get("type") or "summary", title, row.get("content") or "",
    )
    if isinstance(res, dict):
        res["title"] = title
    return res


def delete_learning_generation(gen_id, notebook_id):
    conn = get_conn()
    conn.execute("DELETE FROM learning_generations WHERE id=? AND notebook_id=?", (gen_id, notebook_id))
    conn.commit()
    conn.close()
    return {"ok": True}

# ========== LOVE PAGE ==========
def get_relationship_profile(user_id):
    owner_id = _love_primary_user_id(user_id)
    conn = get_conn()
    row = conn.execute("SELECT * FROM relationship_profiles WHERE user_id=?", (owner_id,)).fetchone()
    conn.close()
    profile = dict(row) if row else {}
    # Sisi "kamu" mengikuti perspektif user yang melihat, supaya cowo & cewe
    # masing-masing melihat datanya di sisi yang benar pada profil bersama.
    relationship = get_active_couple_relationship(user_id)
    if relationship and (relationship.get("user_a_id") == user_id or relationship.get("user_b_id") == user_id):
        other = relationship["user_b_id"] if relationship["user_a_id"] == user_id else relationship["user_a_id"]
        me = get_user(user_id) or {}
        other_u = get_user(other) or {}
        # Data "my_*" pada baris tersimpan relatif ke primary user; putar bila perlu.
        stored_my = profile.get("my_name") or ""
        stored_my_gender = profile.get("my_gender") or ""
        stored_my_age = profile.get("my_age")
        stored_my_birthdate = profile.get("my_birthdate")
        stored_partner = profile.get("partner_name") or ""
        stored_partner_birthdate = profile.get("partner_birthdate")
        if owner_id != user_id:
            # Pemirsa adalah secondary user → sisi tersimpan tertukar untuknya.
            profile["my_name"] = stored_partner
            profile["my_gender"] = profile.get("partner_gender")
            profile["my_age"] = profile.get("partner_age")
            profile["my_birthdate"] = stored_partner_birthdate
            profile["partner_name"] = stored_my
            profile["partner_gender"] = stored_my_gender
            profile["partner_age"] = stored_my_age
            profile["partner_birthdate"] = stored_my_birthdate
        # Auto-lengkapi dari akun asli bila sisi kosong.
        if not profile.get("my_name"):
            profile["my_name"] = me.get("display_name") or me.get("username") or ""
        if not profile.get("partner_name"):
            profile["partner_name"] = other_u.get("display_name") or other_u.get("username") or ""
    elif not profile.get("partner_name"):
        me = get_user(user_id) or {}
        profile["my_name"] = me.get("display_name") or me.get("username") or ""
    return profile


def save_relationship_profile(user_id, partner_name, partner_gender, partner_age,
                              relationship_type, start_date,
                              my_name="", my_gender="male", my_age=25, my_birthdate=None,
                              partner_birthdate=None):
    if is_account_locked(user_id):
        return {"ok": False, "msg": tr_db(user_id=user_id, key="db_account_locked_msg")}
    owner_id = _love_primary_user_id(user_id)
    try:
        my_age = int(my_age or 25)
    except (TypeError, ValueError):
        my_age = 25
    try:
        partner_age = int(partner_age or 25)
    except (TypeError, ValueError):
        partner_age = 25
    # Baris tersimpan relatif ke primary user. Bila penyimpan adalah secondary,
    # tukar sisi agar data tetap konsisten untuk kedua akun.
    if owner_id != int(user_id):
        my_name, partner_name = partner_name, my_name
        my_gender, partner_gender = partner_gender, my_gender
        my_age, partner_age = partner_age, my_age
        my_birthdate, partner_birthdate = partner_birthdate, my_birthdate
    conn = get_conn()
    conn.execute("""
        INSERT INTO relationship_profiles(user_id, partner_name, partner_gender, partner_age,
                                          relationship_type, start_date, my_name, my_gender, my_age,
                                          my_birthdate, partner_birthdate, updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET
            partner_name=excluded.partner_name, partner_gender=excluded.partner_gender,
            partner_age=excluded.partner_age, relationship_type=excluded.relationship_type,
            start_date=excluded.start_date, my_name=excluded.my_name, my_gender=excluded.my_gender,
            my_age=excluded.my_age, my_birthdate=excluded.my_birthdate,
            partner_birthdate=excluded.partner_birthdate, updated_at=datetime('now')
    """, (owner_id, (partner_name or "").strip(), partner_gender, partner_age,
          relationship_type, start_date, (my_name or "").strip(), my_gender, my_age,
          my_birthdate, partner_birthdate))
    conn.commit(); conn.close()
    return {"ok": True}


def _love_recurring_norm(value):
    """Normalisasi pilihan pengulangan acara: 'none' | 'yearly'."""
    v = str(value or "none").strip().lower()
    return "yearly" if v in ("yearly", "annual", "annually", "year", "tahunan", "setiap tahun") else "none"


def _love_remind_norm(value):
    """Pengingat 0..365 hari; nilai liar dibulatkan, bukan ditolak."""
    try:
        n = int(float(value or 0))
    except (TypeError, ValueError):
        n = 0
    if n not in (0, 1, 3, 7, 14, 30, 60, 90):
        # pilihan bebas tetap dihormati, hanya dibatasi rentangnya
        n = max(0, min(365, n))
    return n


def _love_date_add_days(iso_date, days):
    from datetime import date as _d, timedelta as _td
    try:
        base = _d.fromisoformat(str(iso_date)[:10])
    except (TypeError, ValueError):
        return ""
    return (base + _td(days=int(days or 0))).isoformat()


def _love_next_occurrence(iso_date, recurring, today=None, birthday=False):
    """Tanggal kejadian berikutnya untuk sebuah acara.

    - `recurring='yearly'` → bulan/tanggal yang sama pada tahun ini; bila sudah lewat
      (atau jatuh tepat hari ini dan `birthday=False`) pindah ke tahun depan.
    - selain itu → tanggal aslinya, atau "" bila sudah lewat (tak akan datang lagi).

    Tahan tanggal 29 Feb: bila tahun tujuan tidak punya 29 Feb, dipakai 28 Feb.
    """
    from datetime import date as _d
    today = today or _d.today()
    if isinstance(today, str):
        try:
            today = _d.fromisoformat(today[:10])
        except ValueError:
            today = _d.today()
    try:
        base = _d.fromisoformat(str(iso_date)[:10])
    except (TypeError, ValueError):
        return ""
    if _love_recurring_norm(recurring) != "yearly":
        return base.isoformat() if base >= today else ""

    def _mk(year):
        try:
            return base.replace(year=year)
        except ValueError:  # 29 Feb pada tahun non-kabisat
            return base.replace(year=year, day=28)

    nxt = _mk(today.year)
    if nxt < today:
        nxt = _mk(today.year + 1)
    return nxt.isoformat()


def _love_days_until(iso_date, today=None):
    from datetime import date as _d
    today = today or _d.today()
    if isinstance(today, str):
        try:
            today = _d.fromisoformat(today[:10])
        except ValueError:
            today = _d.today()
    try:
        return (_d.fromisoformat(str(iso_date)[:10]) - today).days
    except (TypeError, ValueError):
        return None


def add_relationship_event(user_id, title, event_date, category="date", notes="",
                           icon="", location="", is_special=0, recurring="none",
                           remind_days_before=0):
    """Tambah acara Love Space (A09: + ikon, lokasi, Special Day, pengulangan, pengingat)."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO relationship_events(user_id,title,event_date,category,notes,icon,location,"
        "is_special,recurring,remind_days_before,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,datetime('now'))",
        (user_id, (title or "").strip(), event_date, category or "date", (notes or "").strip(),
         (icon or "").strip(), (location or "").strip(), 1 if is_special else 0,
         _love_recurring_norm(recurring), _love_remind_norm(remind_days_before)))
    conn.commit(); conn.close()
    return {"ok": True, "event_id": cur.lastrowid}


def get_relationship_event(user_id, event_id):
    """Satu baris acara (dipakai handler update untuk tahu apakah barisnya ada)."""
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    row = conn.execute(f"SELECT * FROM relationship_events WHERE id=? AND user_id IN ({marks})",
                       (int(event_id), *scope)).fetchone()
    conn.close(); return dict(row) if row else None


def update_relationship_event(user_id, event_id, **fields):
    """Perbarui acara Love Space. Hanya kolom whitelist yang boleh berubah.

    Nama kunci menerima bentuk camelCase (dari API) maupun snake_case.
    Mengembalikan {"ok": True, "event_id": …} atau {"ok": False, "msg": "learning_not_found"}.
    """
    mapping = {
        "title": "title", "date": "event_date", "eventdate": "event_date", "event_date": "event_date",
        "category": "category", "notes": "notes", "icon": "icon", "location": "location",
        "isspecial": "is_special", "is_special": "is_special",
        "recurring": "recurring",
        "reminddaysbefore": "remind_days_before", "remind_days_before": "remind_days_before",
    }
    sets, values = [], []
    for key, value in (fields or {}).items():
        col = mapping.get(str(key).lower().replace("-", ""))
        if not col:
            continue
        if col == "is_special":
            value = 1 if value in (True, 1, "1", "true", "True", "yes") else 0
        elif col == "recurring":
            value = _love_recurring_norm(value)
        elif col == "remind_days_before":
            value = _love_remind_norm(value)
        elif col in ("title", "notes", "icon", "location", "category"):
            value = str(value or "").strip()
        elif col == "event_date":
            value = str(value or "")[:32]
        sets.append(f"{col}=?"); values.append(value)
    if not sets:
        return {"ok": False, "msg": "no_fields"}
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    existing = conn.execute(f"SELECT id FROM relationship_events WHERE id=? AND user_id IN ({marks})",
                            (int(event_id), *scope)).fetchone()
    if not existing:
        conn.close(); return {"ok": False, "msg": "learning_not_found"}
    sets.append("updated_at=datetime('now')")
    conn.execute(f"UPDATE relationship_events SET {', '.join(sets)} WHERE id=?", (*values, int(event_id)))
    conn.commit()
    row = conn.execute("SELECT * FROM relationship_events WHERE id=?", (int(event_id),)).fetchone()
    conn.close()
    return {"ok": True, "event_id": int(event_id), "event": dict(row) if row else None}


def upcoming_relationship_events(user_id, days=90):
    """Acara & hari istimewa yang akan datang dalam `days` hari (A09).

    Isi:
      · acara biasa yang tanggalnya masih di depan,
      · acara `recurring='yearly'` (ulang tahun/anniversary) — tanggal tahun berjalan,
      · **ulang tahun & anniversary pasangan** dari `relationship_profiles`
        (`start_date`, `my_birthdate`, `partner_birthdate`) sebagai `source='profile'`.

    Tiap baris memuat `nextDate`, `daysUntil`, `yearsCount` (tahun ke-berapa) dan
    `remindDate` (tanggal pengingat = nextDate − remind_days_before).
    """
    from datetime import date as _d
    today = _d.today()
    if isinstance(days, str):
        try:
            days = int(days)
        except ValueError:
            days = 90
    days = max(1, min(730, int(days or 90)))

    items = []
    for ev in (get_relationship_events(user_id) or []):
        recurring = _love_recurring_norm(ev.get("recurring"))
        nxt = _love_next_occurrence(ev.get("event_date"), recurring, today)
        if not nxt:
            continue
        delta = _love_days_until(nxt, today)
        if delta is None or delta > days:
            continue
        years = 0
        if recurring == "yearly":
            try:
                years = _d.fromisoformat(str(nxt)).year - _d.fromisoformat(str(ev.get("event_date"))[:10]).year
            except ValueError:
                years = 0
        items.append({
            "id": str(ev.get("id")),
            "kind": "event",
            "source": "event",
            "title": ev.get("title") or "",
            "category": ev.get("category") or "date",
            "icon": ev.get("icon") or "",
            "location": ev.get("location") or "",
            "notes": ev.get("notes") or "",
            "date": ev.get("event_date") or "",
            "nextDate": nxt,
            "daysUntil": delta,
            "isSpecial": bool(ev.get("is_special")),
            "recurring": recurring,
            "remindDaysBefore": int(ev.get("remind_days_before") or 0),
            "remindDate": _love_date_add_days(nxt, -int(ev.get("remind_days_before") or 0)),
            "yearsCount": years,
        })

    # Hari istimewa dari profil (ulang tahun & hari jadi) — tanpa baris manual.
    try:
        prof = get_relationship_profile(user_id) or {}
    except Exception:
        prof = {}
    profil_hari = (
        ("my_birthdate", "birthday", "🎂", prof.get("my_name") or "Aku"),
        ("partner_birthdate", "birthday", "🎂", prof.get("partner_name") or "Pasangan"),
        ("start_date", "anniversary", "💞", ""),
    )
    for key, kategori, ikon, nama in profil_hari:
        raw = prof.get(key)
        if not raw:
            continue
        nxt = _love_next_occurrence(raw, "yearly", today)
        if not nxt:
            continue
        delta = _love_days_until(nxt, today)
        if delta is None or delta > days:
            continue
        label = {
            "birthday": ("Ulang tahun " + nama).strip(),
            "anniversary": "Hari jadi hubungan",
        }[kategori]
        years = 0
        try:
            years = _d.fromisoformat(nxt).year - _d.fromisoformat(str(raw)[:10]).year
        except ValueError:
            years = 0
        items.append({
            "id": f"{key}",
            "kind": "profile",
            "source": "profile",
            "title": label,
            "category": kategori,
            "icon": ikon,
            "location": "",
            "notes": "",
            "date": str(raw)[:10],
            "nextDate": nxt,
            "daysUntil": delta,
            "isSpecial": True,
            "recurring": "yearly",
            "remindDaysBefore": 7,
            "remindDate": _love_date_add_days(nxt, -7),
            "yearsCount": years,
        })

    items.sort(key=lambda it: (it.get("daysUntil") if it.get("daysUntil") is not None else 9999,
                               it.get("title") or ""))
    return items


def get_relationship_events(user_id, upcoming_only=False, limit=100):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    if upcoming_only:
        rows = conn.execute(f"SELECT * FROM relationship_events WHERE user_id IN ({marks}) AND event_date>=date('now') ORDER BY event_date LIMIT ?",
                            (*scope, limit)).fetchall()
    else:
        rows = conn.execute(f"SELECT * FROM relationship_events WHERE user_id IN ({marks}) ORDER BY event_date DESC LIMIT ?",
                            (*scope, limit)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def delete_relationship_event(user_id, event_id):
    conn = get_conn(); conn.execute("DELETE FROM relationship_events WHERE id=? AND user_id=?", (event_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def _love_tags_norm(value):
    """Normalisasi tag kenangan: terima list atau string "a, b" → "a, b" (unik, ≤12 tag)."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        parts = [str(x) for x in value]
    else:
        parts = str(value).replace(";", ",").replace("|", ",").split(",")
    seen, out = set(), []
    for part in parts:
        tag = " ".join(str(part).split()).lower()[:24]
        if not tag or tag in seen:
            continue
        seen.add(tag); out.append(tag)
    return ", ".join(out[:12])


def love_memory_tags(value):
    """Kebalikan `_love_tags_norm`: nilai kolom → list tag (dipakai API/snapshot)."""
    return [t.strip() for t in str(value or "").split(",") if t.strip()]


def add_relationship_memory(user_id, title, memory_date, notes="", emoji="",
                           tags="", is_favorite=0, photo_id=None):
    """Tambah kenangan (A10: + emoji, tag, favorit, tautan foto)."""
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO relationship_memories(user_id,title,memory_date,notes,emoji,tags,is_favorite,photo_id,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,datetime('now'))",
        (user_id, (title or "").strip()[:200], memory_date, (notes or "").strip(),
         (emoji or "").strip()[:8], _love_tags_norm(tags), 1 if is_favorite else 0,
         int(photo_id) if photo_id else None))
    conn.commit(); conn.close(); return {"ok": True, "memory_id": cur.lastrowid}


def get_relationship_memories(user_id, limit=100):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(
        f"SELECT * FROM relationship_memories WHERE user_id IN ({marks}) ORDER BY memory_date DESC LIMIT ?",
        (*scope, limit)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def delete_relationship_memory(user_id, memory_id):
    conn = get_conn(); conn.execute("DELETE FROM relationship_memories WHERE id=? AND user_id=?", (memory_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def get_relationship_memory(user_id, memory_id):
    """Satu kenangan (dalam lingkup couple) atau {} bila tidak ada."""
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    row = conn.execute(f"SELECT * FROM relationship_memories WHERE id=? AND user_id IN ({marks})",
                       (int(memory_id), *scope)).fetchone()
    conn.close(); return dict(row) if row else {}


def update_relationship_memory(user_id, memory_id, **fields):
    """Perbarui kenangan (A10: dulu tidak ada edit sama sekali).

    Menerima camelCase (API) maupun snake_case; hanya kolom whitelist.
    """
    mapping = {
        "title": "title", "date": "memory_date", "memorydate": "memory_date",
        "memory_date": "memory_date", "notes": "notes", "description": "notes",
        "emoji": "emoji", "tags": "tags",
        "isfavorite": "is_favorite", "is_favorite": "is_favorite",
        "photoid": "photo_id", "photo_id": "photo_id",
    }
    sets, values = [], []
    for key, value in (fields or {}).items():
        col = mapping.get(str(key).lower().replace("-", ""))
        if not col:
            continue
        if col in ("title", "notes", "emoji", "memory_date"):
            value = str(value or "").strip()
            if col == "title":
                value = value[:200]
            elif col == "emoji":
                value = value[:8]
        elif col == "tags":
            value = _love_tags_norm(value)
        elif col == "is_favorite":
            value = 1 if value in (True, 1, "1", "true", "True", "yes") else 0
        elif col == "photo_id":
            try:
                value = int(value) if value not in (None, "", 0, "0") else None
            except (TypeError, ValueError):
                value = None
        sets.append(f"{col}=?"); values.append(value)
    if not sets:
        return {"ok": False, "msg": "no_fields"}
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    existing = conn.execute(f"SELECT id FROM relationship_memories WHERE id=? AND user_id IN ({marks})",
                            (int(memory_id), *scope)).fetchone()
    if not existing:
        conn.close(); return {"ok": False, "msg": "learning_not_found"}
    sets.append("updated_at=datetime('now')")
    conn.execute(f"UPDATE relationship_memories SET {', '.join(sets)} WHERE id=?", (*values, int(memory_id)))
    conn.commit()
    row = conn.execute("SELECT * FROM relationship_memories WHERE id=?", (int(memory_id),)).fetchone()
    conn.close()
    return {"ok": True, "memory_id": int(memory_id), "memory": dict(row) if row else None}


def toggle_relationship_memory_favorite(user_id, memory_id):
    """Bintang favorit kenangan (toggle) → {"ok": True, "favorite": bool}."""
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    row = conn.execute(f"SELECT is_favorite FROM relationship_memories WHERE id=? AND user_id IN ({marks})",
                       (int(memory_id), *scope)).fetchone()
    if not row:
        conn.close(); return {"ok": False, "msg": "learning_not_found"}
    favorite = 0 if int(row["is_favorite"] or 0) else 1
    conn.execute("UPDATE relationship_memories SET is_favorite=?, updated_at=datetime('now') WHERE id=?",
                 (favorite, int(memory_id)))
    conn.commit(); conn.close()
    return {"ok": True, "favorite": bool(favorite), "memory_id": int(memory_id)}


def save_relationship_checkin(user_id, checkin_date, my_mood, partner_mood, connection_score, note=""):
    conn = get_conn()
    conn.execute("""
        INSERT INTO relationship_checkins(user_id,checkin_date,my_mood,partner_mood,connection_score,note)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(user_id,checkin_date) DO UPDATE SET
            my_mood=excluded.my_mood, partner_mood=excluded.partner_mood,
            connection_score=excluded.connection_score, note=excluded.note
    """, (user_id, checkin_date, my_mood, partner_mood, connection_score, note.strip()))
    conn.commit(); conn.close(); return {"ok": True}


def get_relationship_checkins(user_id, limit=14):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(
        f"SELECT * FROM relationship_checkins WHERE user_id IN ({marks}) ORDER BY checkin_date DESC LIMIT ?",
        (*scope, limit)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def add_relationship_prompt_response(user_id, prompt_key, category, prompt_text,
                                     my_answer, partner_answer, response_date=None):
    response_date = response_date or date.today().isoformat()
    conn = get_conn(); cur = conn.execute("""
        INSERT INTO relationship_prompt_responses
        (user_id,prompt_key,category,prompt_text,my_answer,partner_answer,response_date)
        VALUES(?,?,?,?,?,?,?)
    """, (user_id, prompt_key, category, prompt_text,
          my_answer.strip(), partner_answer.strip(), response_date))
    conn.commit(); conn.close()
    return {"ok": True, "response_id": cur.lastrowid}


def get_relationship_prompt_responses(user_id, limit=30):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(f"""
        SELECT * FROM relationship_prompt_responses
        WHERE user_id IN ({marks}) ORDER BY response_date DESC, id DESC LIMIT ?
    """, (*scope, limit)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def delete_relationship_prompt_response(user_id, response_id):
    conn = get_conn(); conn.execute(
        "DELETE FROM relationship_prompt_responses WHERE id=? AND user_id=?",
        (response_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def get_relationship_prompt_favorites(user_id):
    conn = get_conn(); rows = conn.execute(
        "SELECT prompt_key FROM relationship_prompt_favorites WHERE user_id=?",
        (user_id,)).fetchall()
    conn.close(); return {row["prompt_key"] for row in rows}


def toggle_relationship_prompt_favorite(user_id, prompt_key):
    conn = get_conn(); row = conn.execute(
        "SELECT 1 FROM relationship_prompt_favorites WHERE user_id=? AND prompt_key=?",
        (user_id, prompt_key)).fetchone()
    if row:
        conn.execute("DELETE FROM relationship_prompt_favorites WHERE user_id=? AND prompt_key=?",
                     (user_id, prompt_key)); favorite = False
    else:
        conn.execute("INSERT INTO relationship_prompt_favorites(user_id,prompt_key) VALUES(?,?)",
                     (user_id, prompt_key)); favorite = True
    conn.commit(); conn.close(); return {"ok": True, "favorite": favorite}


def save_relationship_weekly_review(user_id, week_start, appreciation, wins,
                                    support_needed, shared_intention):
    conn = get_conn(); conn.execute("""
        INSERT INTO relationship_weekly_reviews
        (user_id,week_start,appreciation,wins,support_needed,shared_intention)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(user_id,week_start) DO UPDATE SET
            appreciation=excluded.appreciation, wins=excluded.wins,
            support_needed=excluded.support_needed,
            shared_intention=excluded.shared_intention, updated_at=datetime('now')
    """, (user_id, week_start, appreciation.strip(), wins.strip(),
          support_needed.strip(), shared_intention.strip()))
    conn.commit(); conn.close(); return {"ok": True}


def get_relationship_weekly_reviews(user_id, limit=12):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(f"""
        SELECT * FROM relationship_weekly_reviews
        WHERE user_id IN ({marks}) ORDER BY week_start DESC LIMIT ?
    """, (*scope, limit)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def delete_relationship_weekly_review(user_id, review_id):
    conn = get_conn(); conn.execute(
        "DELETE FROM relationship_weekly_reviews WHERE id=? AND user_id=?",
        (review_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def add_relationship_bucket_item(user_id, title, category="dream", target_date=None,
                                 notes="", priority=0):
    """Tambah item bucket list (A10: + catatan & prioritas)."""
    conn = get_conn(); cur = conn.execute(
        "INSERT INTO relationship_bucket_items(user_id,title,category,target_date,notes,priority,updated_at)"
        " VALUES(?,?,?,?,?,?,datetime('now'))",
        (user_id, (title or "").strip()[:200], (category or "dream").strip()[:24],
         (str(target_date).strip()[:32] if target_date else None),
         (notes or "").strip(), max(0, min(3, int(priority or 0)))))
    conn.commit(); conn.close(); return {"ok": True, "item_id": cur.lastrowid}


def get_relationship_bucket_items(user_id):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(
        f"SELECT * FROM relationship_bucket_items WHERE user_id IN ({marks}) ORDER BY is_done, COALESCE(target_date,'9999-12-31'), created_at DESC",
        tuple(scope)).fetchall()
    conn.close(); return [dict(row) for row in rows]


def toggle_relationship_bucket_item(user_id, item_id, done):
    conn = get_conn(); conn.execute(
        "UPDATE relationship_bucket_items SET is_done=?, completed_at=CASE WHEN ?=1 THEN datetime('now') ELSE NULL END WHERE id=? AND user_id=?",
        (1 if done else 0, 1 if done else 0, item_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def delete_relationship_bucket_item(user_id, item_id):
    conn = get_conn(); conn.execute("DELETE FROM relationship_bucket_items WHERE id=? AND user_id=?", (item_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def get_relationship_bucket_item(user_id, item_id):
    """Satu item bucket list (dalam lingkup couple) atau {} bila tidak ada."""
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    row = conn.execute(f"SELECT * FROM relationship_bucket_items WHERE id=? AND user_id IN ({marks})",
                       (int(item_id), *scope)).fetchone()
    conn.close(); return dict(row) if row else {}


def update_relationship_bucket_item(user_id, item_id, **fields):
    """Perbarui item bucket list (A10: judul, kategori, target, catatan, prioritas, selesai)."""
    mapping = {
        "title": "title", "category": "category",
        "targetdate": "target_date", "target_date": "target_date", "date": "target_date",
        "notes": "notes", "priority": "priority",
        "isdone": "is_done", "is_done": "is_done", "done": "is_done",
    }
    sets, values = [], []
    for key, value in (fields or {}).items():
        col = mapping.get(str(key).lower().replace("-", ""))
        if not col:
            continue
        if col in ("title", "category", "notes"):
            value = str(value or "").strip()
            if col == "title":
                value = value[:200]
            elif col == "category":
                value = value[:24] or "dream"
        elif col == "target_date":
            value = str(value or "").strip()[:32] or None
        elif col == "priority":
            try:
                value = max(0, min(3, int(value or 0)))
            except (TypeError, ValueError):
                value = 0
        elif col == "is_done":
            done = 1 if value in (True, 1, "1", "true", "True", "yes") else 0
            sets.append("completed_at=CASE WHEN ?=1 THEN datetime('now') ELSE NULL END")
            values.append(done)
            value = done
        sets.append(f"{col}=?"); values.append(value)
    if not sets:
        return {"ok": False, "msg": "no_fields"}
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    existing = conn.execute(f"SELECT id FROM relationship_bucket_items WHERE id=? AND user_id IN ({marks})",
                            (int(item_id), *scope)).fetchone()
    if not existing:
        conn.close(); return {"ok": False, "msg": "learning_not_found"}
    sets.append("updated_at=datetime('now')")
    conn.execute(f"UPDATE relationship_bucket_items SET {', '.join(sets)} WHERE id=?", (*values, int(item_id)))
    conn.commit()
    row = conn.execute("SELECT * FROM relationship_bucket_items WHERE id=?", (int(item_id),)).fetchone()
    conn.close()
    return {"ok": True, "item_id": int(item_id), "item": dict(row) if row else None}


def get_relationship_bucket_stats(user_id):
    """Statistik bucket list: total/selesai/terbuka/terlewat/akan jatuh tempo (%).

    `overdue` = belum selesai tapi target_date sudah lewat; `dueSoon` = ≤30 hari lagi.
    """
    from datetime import date as _d, timedelta as _td
    items = get_relationship_bucket_items(user_id) or []
    today = _d.today()
    total = len(items)
    done = sum(1 for it in items if it.get("is_done"))
    overdue = due_soon = 0
    for it in items:
        if it.get("is_done") or not it.get("target_date"):
            continue
        try:
            target = _d.fromisoformat(str(it["target_date"])[:10])
        except ValueError:
            continue
        if target < today:
            overdue += 1
        elif target <= today + _td(days=30):
            due_soon += 1
    return {
        "total": total, "done": done, "open": total - done,
        "overdue": overdue, "dueSoon": due_soon,
        "percent": int(round(done * 100 / total)) if total else 0,
        "targeted": sum(1 for it in items if it.get("target_date")),
    }


def promote_relationship_bucket_item(user_id, item_id):
    """Ubah item bucket list menjadi kenangan (1 klik, idempoten).

    Kenangan baru memakai judul item, tanggal pencapaian (`completed_at` atau hari ini),
    catatan item + penanda asal bucket, emoji kategori, dan tag `bucket` + kategori.
    Item ditandai `promoted_memory_id` supaya tidak bisa diduplikasi.
    """
    from datetime import date as _d
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn()
    row = conn.execute(f"SELECT * FROM relationship_bucket_items WHERE id=? AND user_id IN ({marks})",
                       (int(item_id), *scope)).fetchone()
    if not row:
        conn.close(); return {"ok": False, "msg": "learning_not_found"}
    item = dict(row)
    if item.get("promoted_memory_id"):
        conn.close()
        return {"ok": True, "memory_id": int(item["promoted_memory_id"]), "already": True}
    category = item.get("category") or "dream"
    emoji = {"dream": "🌟", "travel": "✈️", "experience": "🎢", "learning": "📚",
             "gift": "🎁", "home": "🏡"}.get(category, "🌟")
    achieved = str(item.get("completed_at") or _d.today().isoformat())[:10]
    notes = (item.get("notes") or "").strip()
    marker = f"Dari bucket list · {category}"
    notes = f"{notes}\n{marker}".strip() if notes else marker
    cur = conn.execute(
        "INSERT INTO relationship_memories(user_id,title,memory_date,notes,emoji,tags,is_favorite,updated_at)"
        " VALUES(?,?,?,?,?,?,0,datetime('now'))",
        (item.get("user_id") or user_id, item.get("title") or "Bucket list", achieved,
         notes, emoji, _love_tags_norm(f"bucket, {category}")))
    memory_id = cur.lastrowid
    conn.execute("UPDATE relationship_bucket_items SET is_done=1,"
                 " completed_at=COALESCE(completed_at, datetime('now')),"
                 " promoted_memory_id=?, updated_at=datetime('now') WHERE id=?",
                 (memory_id, int(item_id)))
    conn.commit(); conn.close()
    return {"ok": True, "memory_id": memory_id, "item_id": int(item_id)}


def get_menstrual_settings(user_id):
    owner_id = _love_primary_user_id(user_id)
    conn = get_conn(); row = conn.execute("SELECT * FROM menstrual_settings WHERE user_id=?", (owner_id,)).fetchone()
    conn.close()
    return dict(row) if row else {"tracked_person": "partner", "last_period_start": "", "cycle_length": 28, "period_length": 5}


def save_menstrual_settings(user_id, tracked_person, last_period_start, cycle_length, period_length):
    owner_id = _love_primary_user_id(user_id)
    conn = get_conn(); conn.execute("""
        INSERT INTO menstrual_settings(user_id,tracked_person,last_period_start,cycle_length,period_length,updated_at)
        VALUES(?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET tracked_person=excluded.tracked_person,
            last_period_start=excluded.last_period_start, cycle_length=excluded.cycle_length,
            period_length=excluded.period_length, updated_at=datetime('now')
    """, (owner_id, tracked_person, last_period_start, int(cycle_length), int(period_length)))
    conn.commit(); conn.close(); return {"ok": True}


def add_menstrual_cycle(user_id, start_date, end_date=None, notes=""):
    owner_id = _love_primary_user_id(user_id)
    start_date = str(start_date or "").strip()
    if not start_date:
        return {"ok": False, "code": "start_date"}
    end_date = (str(end_date).strip() or None) if end_date else None
    notes = (notes or "").strip()
    conn = get_conn(); cur = conn.execute(
        "INSERT INTO menstrual_cycles(user_id,start_date,end_date,notes,updated_at) "
        "VALUES(?,?,?,?,datetime('now'))",
        (user_id, start_date, end_date, notes))
    conn.execute("""
        INSERT INTO menstrual_settings(user_id,last_period_start) VALUES(?,?)
        ON CONFLICT(user_id) DO UPDATE SET last_period_start=excluded.last_period_start, updated_at=datetime('now')
    """, (owner_id, start_date))
    conn.commit(); conn.close(); return {"ok": True, "cycle_id": cur.lastrowid}


def update_menstrual_cycle(user_id, cycle_id, start_date=None, end_date=None, notes=None):
    """A11: edit riwayat siklus — dulu hanya bisa ditambah & dihapus.

    Nilai `None` = jangan ubah. Tanggal selesai boleh dikosongkan (string kosong)
    untuk menandai siklus masih berjalan.
    """
    conn = get_conn()
    row = conn.execute("SELECT * FROM menstrual_cycles WHERE id=?", (cycle_id,)).fetchone()
    if not row:
        conn.close(); return {"ok": False, "code": "not_found"}
    scope = [int(x) for x in _love_scope_user_ids(user_id)]
    if int(row["user_id"]) not in scope:
        conn.close(); return {"ok": False, "code": "forbidden"}
    fields, args = [], []
    if start_date is not None:
        start = str(start_date).strip()
        if not start:
            conn.close(); return {"ok": False, "code": "start_date"}
        fields.append("start_date=?"); args.append(start)
    if notes is not None:
        fields.append("notes=?"); args.append(str(notes).strip())
    if end_date is not None:
        end = str(end_date).strip()
        cur_start = str(start_date).strip() if start_date is not None else (row["start_date"] or "")
        if end and cur_start and end < cur_start:
            conn.close(); return {"ok": False, "code": "range"}
        fields.append("end_date=?"); args.append(end or None)
    if not fields:
        conn.close(); return {"ok": False, "code": "no_fields"}
    fields.append("updated_at=datetime('now')")
    args.append(int(cycle_id))
    conn.execute("UPDATE menstrual_cycles SET " + ", ".join(fields) + " WHERE id=?", args)
    conn.commit()
    out = dict(conn.execute("SELECT * FROM menstrual_cycles WHERE id=?", (cycle_id,)).fetchone())
    conn.close()
    out["length_days"] = _cycle_length_days(out.get("start_date"), out.get("end_date"))
    return {"ok": True, "cycle_id": int(cycle_id), "cycle": out}


def _cycle_length_days(start_date, end_date):
    """Panjang siklus dalam hari (inklusif) atau None bila tanggal tak lengkap."""
    try:
        s = date.fromisoformat(str(start_date)[:10])
        if not end_date:
            return None
        e = date.fromisoformat(str(end_date)[:10])
        if e < s:
            return None
        return (e - s).days + 1
    except (ValueError, TypeError):
        return None


def get_menstrual_cycles(user_id, limit=12):
    scope = _love_scope_user_ids(user_id); marks = ",".join("?" for _ in scope)
    conn = get_conn(); rows = conn.execute(
        f"SELECT * FROM menstrual_cycles WHERE user_id IN ({marks}) ORDER BY start_date DESC LIMIT ?",
        (*scope, limit)).fetchall()
    conn.close()
    out = []
    for row in rows:
        item = dict(row)
        item["length_days"] = _cycle_length_days(item.get("start_date"), item.get("end_date"))
        out.append(item)
    return out


def delete_menstrual_cycle(user_id, cycle_id):
    conn = get_conn(); conn.execute("DELETE FROM menstrual_cycles WHERE id=? AND user_id=?", (cycle_id, user_id))
    conn.commit(); conn.close(); return {"ok": True}


def get_menstrual_prediction(user_id, on_date=None):
    settings = get_menstrual_settings(user_id)
    cycles = get_menstrual_cycles(user_id, 1)
    raw_start = cycles[0]["start_date"] if cycles else settings.get("last_period_start")
    if not raw_start:
        return {}
    try:
        start = date.fromisoformat(raw_start)
        today = date.fromisoformat(on_date) if on_date else date.today()
        cycle_length = max(20, min(45, int(settings.get("cycle_length") or 28)))
        period_length = max(2, min(10, int(settings.get("period_length") or 5)))
        predicted = start
        while predicted + timedelta(days=period_length - 1) < today:
            predicted += timedelta(days=cycle_length)
        return {
            "tracked_person": settings.get("tracked_person", "partner"),
            "predicted_start": predicted.isoformat(),
            "predicted_end": (predicted + timedelta(days=period_length - 1)).isoformat(),
            "days_until": (predicted - today).days,
            "cycle_length": cycle_length,
            "period_length": period_length,
            "is_estimate": True,
        }
    except (ValueError, TypeError):
        return {}


# ========== OPTIONAL SUPABASE OFFLINE-FIRST METADATA ==========
def save_cloud_wallet(user_id, data):
    """Cache lokal wallet cloud (SQLite = cache, sumber resmi = ledger server)."""
    conn=get_conn(); conn.execute("""INSERT INTO cloud_wallet_cache(user_id,xp,gold,gems,level,updated_at)
        VALUES(?,?,?,?,?,datetime('now')) ON CONFLICT(user_id) DO UPDATE SET
        xp=excluded.xp,gold=excluded.gold,gems=excluded.gems,level=excluded.level,updated_at=excluded.updated_at""",
        (user_id,int(data.get("xp",0) or 0),int(data.get("gold",0) or 0),int(data.get("gems",0) or 0),int(data.get("level",1) or 1)))
    conn.commit();conn.close()


def get_cloud_wallet(user_id):
    conn=get_conn();row=conn.execute("SELECT * FROM cloud_wallet_cache WHERE user_id=?",(user_id,)).fetchone();conn.close()
    return dict(row) if row else None


def save_cloud_user_link(local_user_id, cloud_user_id, email, status="linked"):
    conn=get_conn(); conn.execute("""INSERT INTO cloud_user_links
        (local_user_id,cloud_user_id,email,status,linked_at)
        VALUES(?,?,?,?,datetime('now'))
        ON CONFLICT(local_user_id) DO UPDATE SET cloud_user_id=excluded.cloud_user_id,
            email=excluded.email,status=excluded.status""",
        (local_user_id,cloud_user_id,email,status))
    conn.execute("UPDATE users SET cloud_user_id=?,is_cloud_shadow=0 WHERE id=?", (cloud_user_id,local_user_id))
    conn.commit();conn.close();return {"ok":True}


def get_cloud_user_link(local_user_id):
    conn=get_conn();row=conn.execute("SELECT * FROM cloud_user_links WHERE local_user_id=?",(local_user_id,)).fetchone();conn.close()
    return dict(row) if row else {}


def get_local_user_id_for_cloud(cloud_user_id):
    conn=get_conn();row=conn.execute("SELECT id FROM users WHERE cloud_user_id=?",(cloud_user_id,)).fetchone();conn.close()
    return row["id"] if row else None


def mark_cloud_sync_complete(local_user_id):
    conn=get_conn();conn.execute("UPDATE cloud_user_links SET last_sync_at=datetime('now'),status='linked' WHERE local_user_id=?",(local_user_id,));conn.commit();conn.close()


def _enqueue_sync_conn(conn, local_user_id, entity_type, entity_local_id, operation, payload=None):
    """Enqueue on the caller's transaction without committing it."""
    payload_text = json.dumps(payload or {}, ensure_ascii=False)
    entity_id = str(entity_local_id) if entity_local_id is not None else None
    existing = conn.execute("""SELECT id FROM sync_queue WHERE local_user_id=? AND entity_type=?
        AND COALESCE(entity_local_id,'')=COALESCE(?,'') AND operation=? AND status IN ('pending','retry')
        ORDER BY id DESC LIMIT 1""", (local_user_id, entity_type, entity_id, operation)).fetchone()
    if existing:
        conn.execute("UPDATE sync_queue SET payload=?,status='pending',next_retry_at=NULL,last_error=NULL,updated_at=datetime('now') WHERE id=?", (payload_text, existing['id']))
        return existing['id']
    return conn.execute("INSERT INTO sync_queue(local_user_id,entity_type,entity_local_id,operation,payload) VALUES(?,?,?,?,?)",
        (local_user_id, entity_type, entity_id, operation, payload_text)).lastrowid


def enqueue_sync(local_user_id,entity_type,entity_local_id,operation,payload=None):
    conn = get_conn()
    job_id = _enqueue_sync_conn(conn, local_user_id, entity_type, entity_local_id, operation, payload)
    conn.commit(); conn.close()
    return {"ok": True, "job_id": job_id}


# Urutan drain: induk harus diproses sebelum anak, kalau tidak job anak gagal
# karena dependensinya belum ada di server dan masuk backoff tanpa perlu.
# Angka kecil = lebih dulu. Entity type yang tidak terdaftar memakai nilai tengah
# supaya perilaku lama tidak berubah.
SYNC_DRAIN_PRIORITY = {
    "profile": 10,
    "profile_photo": 20,
    "love_space_bundle": 30,
    "couple_end": 31,
    "personal_snapshot": 40,
    "event_append": 50,
    "productivity_event": 60,
    "achievement_claim": 70,
    "shop_buy": 70,
    "craft": 70,
    "enchant": 70,
    "talent_unlock": 70,
    "boss_reward": 70,
    "direct_message": 80,
    "direct_message_attachment": 80,
    "gallery_photo": 90,
}
SYNC_DRAIN_DEFAULT_PRIORITY = 55


def _drain_order_sql():
    cases = " ".join(f"WHEN '{k}' THEN {v}" for k, v in sorted(SYNC_DRAIN_PRIORITY.items()))
    return f"CASE entity_type {cases} ELSE {SYNC_DRAIN_DEFAULT_PRIORITY} END"


def get_pending_sync_jobs(local_user_id,limit=25):
    conn=get_conn();rows=conn.execute(f"""SELECT * FROM sync_queue WHERE local_user_id=?
        AND status IN ('pending','retry') AND entity_type <> 'talent_unlock'
        AND (next_retry_at IS NULL OR next_retry_at<=datetime('now'))
        ORDER BY {_drain_order_sql()},created_at,id LIMIT ?""",(local_user_id,limit)).fetchall();conn.close();return [dict(r) for r in rows]


def get_unsettled_boss_reward_jobs(local_user_id):
    """Return all unacknowledged local boss claims without changing their keys."""
    conn = get_conn()
    try:
        rows = conn.execute("""SELECT * FROM sync_queue WHERE local_user_id=?
            AND entity_type='boss_reward' AND operation='claim'
            AND status IN ('pending','retry','failed') ORDER BY id""", (local_user_id,)).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def mark_sync_job_done(job_id):
    conn=get_conn();conn.execute("UPDATE sync_queue SET status='done',last_error=NULL,updated_at=datetime('now') WHERE id=?",(job_id,));conn.commit();conn.close()


# Overlap sengaja diambil ulang setiap tarikan Kanal A. RPC memfilter dengan
# `server_updated_at > p_since` (tajam), jadi beberapa baris yang persis di
# batas limit bisa terlewat kalau watermark maju tepat ke nilai terakhir.
# Mengambil ulang beberapa baris itu AMAN: apply_entity_append_rows()
# melewati baris yang uuid-nya sudah dikenal.
CHANNEL_A_OVERLAP_SECONDS = 1


def get_channel_a_watermark(local_user_id, table_name):
    """server_updated_at tertinggi yang sudah ditarik untuk tabel ini."""
    conn = get_conn()
    row = conn.execute(
        "SELECT last_server_updated_at FROM cloud_channel_a_state"
        " WHERE local_user_id=? AND table_name=?",
        (local_user_id, table_name)).fetchone()
    conn.close()
    return row["last_server_updated_at"] if row else None


def set_channel_a_watermark(local_user_id, table_name, value):
    if not value:
        return
    conn = get_conn()
    conn.execute(
        "INSERT INTO cloud_channel_a_state(local_user_id, table_name, last_server_updated_at)"
        " VALUES(?,?,?)"
        " ON CONFLICT(local_user_id, table_name)"
        " DO UPDATE SET last_server_updated_at=excluded.last_server_updated_at",
        (local_user_id, table_name, str(value)))
    conn.commit()
    conn.close()


def channel_a_since(local_user_id, table_name):
    """Nilai `since` untuk tarikan berikutnya, sudah dikurangi overlap."""
    mark = get_channel_a_watermark(local_user_id, table_name)
    if not mark:
        return None
    try:
        from datetime import datetime, timedelta
        parsed = datetime.fromisoformat(str(mark).replace("Z", "+00:00"))
        return (parsed - timedelta(seconds=CHANNEL_A_OVERLAP_SECONDS)).isoformat()
    except Exception:
        # Penanda yang tidak bisa dibaca lebih baik diabaikan daripada membuat
        # tarikan gagal selamanya; tarikan penuh berikutnya memulihkan keadaan.
        return None


#: Error yang tidak akan sembuh sendiri dengan mencoba lagi. Job dengan error
#: ini dimatikan lebih awal. Error jaringan SENGAJA tidak masuk daftar:
#: mematikan job karena koneksi putus berarti kehilangan data, dan P6
#: melarangnya.
PERMANENT_SYNC_ERRORS = (
    "402", "401", "403", "payment required", "quota", "unauthorized",
    "forbidden", "account_unavailable", "unsupported_table",
    "invalid_jwt", "jwt_expired",
)

#: Berapa kali percobaan sebelum job dengan error permanen dinyatakan mati.
MAX_PERMANENT_RETRIES = 3


#: Jeda antar percobaan ulang saat layanan ditangguhkan. Selama jeda ini
#: aplikasi TIDAK mengirim satu permintaan pun — itu inti dari berhenti
#: memukuli project yang dibatasi.
CLOUD_SUSPEND_PROBE_SECONDS = 3600


def get_cloud_service_state(local_user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM cloud_service_state WHERE local_user_id=?",
                       (local_user_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def set_cloud_suspended(local_user_id, reason):
    conn = get_conn()
    conn.execute(
        "INSERT INTO cloud_service_state(local_user_id, suspended_reason, suspended_at)"
        " VALUES(?,?,datetime('now'))"
        " ON CONFLICT(local_user_id) DO UPDATE SET"
        " suspended_reason=excluded.suspended_reason,"
        " suspended_at=excluded.suspended_at",
        (local_user_id, str(reason or "")[:200]))
    conn.commit()
    conn.close()


def clear_cloud_suspended(local_user_id):
    conn = get_conn()
    conn.execute("DELETE FROM cloud_service_state WHERE local_user_id=?", (local_user_id,))
    conn.commit()
    conn.close()


def cloud_suspension_active(local_user_id, now=None):
    """True selama masa tunggu belum lewat.

    Mengembalikan (aktif, alasan). Setelah jeda berakhir hasilnya False, yang
    berarti loop boleh melakukan SATU percobaan; kalau berhasil, penangguhan
    dibersihkan, dan kalau gagal lagi, diperbarui.
    """
    row = get_cloud_service_state(local_user_id)
    if not row.get("suspended_reason"):
        return False, ""
    mark = row.get("suspended_at") or ""
    try:
        from datetime import datetime, timezone
        parsed = datetime.fromisoformat(str(mark).replace("Z", "+00:00"))
        # SQLite `datetime('now')` menulis UTC TANPA penanda zona. Kalau itu
        # dibandingkan dengan datetime.now() (waktu lokal), selisihnya meleset
        # sebesar offset zona — di Asia/Jakarta jadi 7 jam, sehingga
        # penangguhan selalu dianggap kedaluwarsa dan aplikasi tidak pernah
        # berhenti menembak project yang dibatasi. Keduanya dipaksa UTC.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        now_dt = now or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        elapsed = (now_dt - parsed).total_seconds()
    except Exception:
        # Penanda yang tidak terbaca: anggap sudah lewat supaya pengguna tidak
        # terkunci selamanya oleh satu baris yang rusak.
        return False, row.get("suspended_reason") or ""
    return elapsed < CLOUD_SUSPEND_PROBE_SECONDS, row.get("suspended_reason") or ""


def mark_cloud_probe(local_user_id):
    conn = get_conn()
    conn.execute(
        "INSERT INTO cloud_service_state(local_user_id, last_probe_at)"
        " VALUES(?,datetime('now'))"
        " ON CONFLICT(local_user_id) DO UPDATE SET last_probe_at=excluded.last_probe_at",
        (local_user_id,))
    conn.commit()
    conn.close()


def is_permanent_sync_error(error) -> bool:
    text = str(error or "").lower()
    return any(marker in text for marker in PERMANENT_SYNC_ERRORS)


def mark_sync_job_failed(job_id,error,retry_count):
    """Jadwalkan ulang, atau matikan kalau errornya tidak akan sembuh.

    Sebelumnya job SELALU dikembalikan ke status 'retry' dengan backoff yang
    mentok di 1 jam, tanpa batas dan tanpa status mati. Akibatnya job yang
    tidak akan pernah berhasil — misalnya karena project Supabase dibatasi dan
    menjawab 402 — dicoba ulang selamanya, tiap jam, tanpa pernah berhenti.

    Error jaringan tetap dicoba selamanya. Itu disengaja: P6 melarang
    kehilangan data, dan mematikan job karena koneksi sedang putus akan
    menghapus perubahan pengguna diam-diam.
    """
    retry_count = int(retry_count)
    conn = get_conn()
    if is_permanent_sync_error(error) and retry_count >= MAX_PERMANENT_RETRIES:
        conn.execute(
            """UPDATE sync_queue SET status='failed',retry_count=?,last_error=?,
               next_retry_at=NULL,updated_at=datetime('now') WHERE id=?""",
            (retry_count, str(error)[:1000], job_id))
    else:
        # M11: jitter deterministik per job (+0..20%) supaya banyak job yang
        # gagal bersamaan (mis. jaringan baru pulih) tidak menyerbu server
        # di detik yang sama. Deterministik per (job, retry) agar bisa diuji.
        base_delay = min(3600, 30 * (2 ** min(retry_count, 6)))
        jitter = (int(job_id or 0) * 31 + retry_count * 17) % 21
        delay = base_delay + (base_delay * jitter) // 100
        conn.execute(
            """UPDATE sync_queue SET status='retry',retry_count=?,last_error=?,
               next_retry_at=datetime('now', ?),updated_at=datetime('now') WHERE id=?""",
            (retry_count, str(error)[:1000], f'+{delay} seconds', job_id))
    conn.commit()
    conn.close()


def sync_queue_summary(local_user_id):
    conn=get_conn();rows=conn.execute("SELECT status,COUNT(*) c FROM sync_queue WHERE local_user_id=? GROUP BY status",(local_user_id,)).fetchall();conn.close()
    return {r["status"]:r["c"] for r in rows}


# ========== M04a: Kanal A — union merge untuk tabel append-only (G1) ==========
# Tabel di bawah ini ditulis sekali dan tidak pernah diedit, jadi dua perangkat
# yang menambahkan baris bersamaan tidak mungkin berkonflik. Merge yang benar
# adalah union by uuid, BUKAN last-writer-wins. Ini yang menyebabkan perangkat
# bisa kehilangan baris perangkat lain saat kanal snapshot mengganti seluruh
# dokumen.
#
# Daftarnya harus sama persis dengan public.sync_append_only_tables() di
# supabase/migrations/20261007000000_phase_m04a_entity_channel_a.sql; test
# tests/test_m04_channel_a.py memaku keduanya agar tidak bisa menyimpang (P2).
APPEND_ONLY_TABLES = (
    "food_logs",
    "water_logs",
    "health_logs",
    "task_history",
    "pomodoro_sessions",
    "sport_rep_logs",
    "supplies_tx",
)

# Foreign key yang menunjuk entitas milik pengguna. Isinya id lokal, dan id lokal
# berbeda di setiap perangkat (G3), jadi payload ikut membawa uuid induknya dan
# sisi penerima menerjemahkannya kembali. `user_id` tidak termasuk: itu selalu
# ditulis ulang ke pengguna lokal.
APPEND_FK_UUID = {
    "food_logs": ("food_id", "food_items", "food_uuid"),
    "sport_rep_logs": ("activity_id", "sport_activities", "activity_uuid"),
}

# Kanal B (M04b): sisanya adalah tabel mutable — barisnya diedit setelah dibuat,
# jadi butuh merge per field, bukan union. Diturunkan, bukan ditulis ulang, supaya
# tidak ada tabel yang bisa terlewat saat SYNC_TABLES bertambah (P2).
CHANNEL_B_TABLES = tuple(t for t in SYNC_TABLES if t not in APPEND_ONLY_TABLES)


def _require_append_only(table_name):
    if table_name not in APPEND_ONLY_TABLES:
        raise ValueError(f"unsupported append-only table: {table_name}")


def build_entity_append_batch(local_user_id, table_name, limit=1000, only_uuid=None):
    """Kumpulkan baris append-only milik pengguna untuk dikirim ke Kanal A.

    ``id`` lokal sengaja dibuang: tidak berarti di perangkat lain. ``uuid`` dari
    M03 adalah identitasnya. ``only_uuid`` dipakai jalur queue, yang mengantrekan
    satu baris, supaya tidak perlu membaca ulang seluruh tabel.
    """
    _require_append_only(table_name)
    conn = get_conn()
    try:
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})")]
        if "uuid" not in cols:
            return []
        if only_uuid:
            rows = conn.execute(
                f"SELECT * FROM {table_name} WHERE user_id=? AND uuid=?",
                (local_user_id, only_uuid)).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM {table_name} WHERE user_id=? AND uuid IS NOT NULL "
                f"ORDER BY id LIMIT ?", (local_user_id, int(limit))).fetchall()
        fk = APPEND_FK_UUID.get(table_name)
        batch = []
        for row in rows:
            payload = {c: row[c] for c in cols if c != "id"}
            if fk:
                col, parent, key = fk
                parent_row = conn.execute(
                    f"SELECT uuid FROM {parent} WHERE id=?", (row[col],)).fetchone()
                payload[key] = parent_row["uuid"] if parent_row else None
            batch.append(payload)
        return batch
    finally:
        conn.close()


def apply_entity_append_rows(local_user_id, table_name, rows):
    """Terapkan baris dari Kanal A dengan semantik union.

    Baris yang uuid-nya sudah ada dibiarkan persis apa adanya — tidak ditimpa,
    tidak diduplikasi. Itu yang membuat replay outbox aman dan membuat perangkat
    yang mengirim ulang versi lama tidak bisa merusak baris yang lebih baru.

    ``unresolved`` menghitung baris yang induknya belum dikenal secara lokal.
    Baris itu dilewati, bukan dimasukkan dengan FK rusak; pengirim lain akan
    mengirim induknya dan percobaan berikutnya menyelesaikannya.
    """
    _require_append_only(table_name)
    conn = get_conn()
    inserted = skipped = unresolved = 0
    try:
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})")]
        fk = APPEND_FK_UUID.get(table_name)
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            entity_uuid = row.get("uuid")
            if not entity_uuid:
                continue
            if conn.execute(f"SELECT 1 FROM {table_name} WHERE uuid=?",
                            (entity_uuid,)).fetchone():
                skipped += 1
                continue
            values = dict(row)
            if fk:
                col, parent, key = fk
                parent_uuid = values.get(key)
                parent_row = (conn.execute(f"SELECT id FROM {parent} WHERE uuid=?",
                                           (parent_uuid,)).fetchone()
                              if parent_uuid else None)
                if parent_row is None:
                    unresolved += 1
                    continue
                values[col] = parent_row["id"]
            # Perangkat lain punya id pengguna yang berbeda; baris ini milik
            # pengguna lokal.
            values["user_id"] = local_user_id
            insert_cols = [c for c in cols if c in values and c != "id"]
            conn.execute(
                f"INSERT INTO {table_name}({','.join(insert_cols)}) "
                f"VALUES({','.join(['?'] * len(insert_cols))})",
                [values[c] for c in insert_cols])
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "inserted": inserted, "skipped": skipped,
            "unresolved": unresolved}


def enqueue_entity_append(local_user_id, table_name, entity_uuid):
    """Antrekan satu baris append-only lewat dedupe sync_queue yang sudah ada."""
    _require_append_only(table_name)
    return enqueue_sync(local_user_id, "event_append", entity_uuid, "append",
                        {"table": table_name, "uuid": entity_uuid})


# ========== M04b: Kanal B — merge 3-way untuk tabel mutable (G1) ==========

def _require_channel_b(table_name):
    if table_name not in CHANNEL_B_TABLES:
        raise ValueError(f"not a Channel B table: {table_name}")


def _entity_owner_predicate(table_name):
    """Fragment SQL "baris ini milik local_user_id" untuk tabel kanal B.

    33 dari 34 tabel kanal B punya kolom ``user_id``. ``recipe_items`` tidak —
    bahan dimiliki lewat resep induknya. Mengasumsikan ``user_id`` ada membuat
    ``build_entity_change_batch('recipe_items')`` melempar "no such column",
    yang ditelan oleh isolasi per-tabel di _sync_channel_b, sehingga bahan resep
    diam-diam tidak pernah ikut tersinkron ke perangkat lain.
    """
    if table_name == "recipe_items":
        return ("EXISTS(SELECT 1 FROM recipes r WHERE r.id=t.recipe_id AND r.user_id=?)", 1)
    return ("t.user_id=?", 1)


def build_entity_change_batch(local_user_id, table_name, limit=1000):
    """Kumpulkan baris mutable untuk dikirim ke Kanal B.

    Setiap baris membawa ``base_rev``: versi yang terakhir kali perangkat ini
    lihat dari server. Itulah sisi "base" dari merge 3-way — tanpa itu server
    tidak bisa membedakan field yang memang diedit pengguna dari field yang
    hanya ikut terkirim.
    """
    _require_channel_b(table_name)
    conn = get_conn()
    try:
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})")]
        if "uuid" not in cols:
            return []
        owner_sql, owner_n = _entity_owner_predicate(table_name)
        rows = conn.execute(
            f"SELECT * FROM {table_name} t WHERE {owner_sql} AND t.uuid IS NOT NULL "
            f"ORDER BY t.rowid LIMIT ?",
            [local_user_id] * owner_n + [int(limit)]).fetchall()
        base = {r["entity_uuid"]: r["base_rev"] for r in conn.execute(
            "SELECT entity_uuid, base_rev FROM sync_entity_state "
            "WHERE local_user_id=? AND table_name=?", (local_user_id, table_name))}
        batch = []
        for row in rows:
            uuid = row["uuid"]
            payload = {c: row[c] for c in cols if c not in ("id", "user_id")}
            batch.append({
                "uuid": uuid,
                "base_rev": int(base.get(uuid) or 0),
                "rev": int(row["rev"] or 0),
                "updated_at": row["updated_at"],
                "deleted_at": row["deleted_at"],
                "payload": payload,
            })
        return batch
    finally:
        conn.close()


def apply_entity_tombstones(local_user_id, table_name, tombstones):
    """Terapkan penghapusan dari perangkat lain (G4).

    DELETE tetap DELETE secara lokal — lihat catatan di _install_sync_tables.
    Yang dirambatkan adalah FAKTA penghapusannya, bukan baris bertanda
    ``deleted_at``.
    """
    _require_channel_b(table_name)
    conn = get_conn()
    deleted = missing = 0
    try:
        for item in tombstones or []:
            if not isinstance(item, dict):
                continue
            uuid = item.get("uuid") or item.get("entity_uuid")
            if not uuid:
                continue
            cursor = conn.execute(
                f"DELETE FROM {table_name} WHERE user_id=? AND uuid=?",
                (local_user_id, uuid))
            if cursor.rowcount:
                deleted += cursor.rowcount
            else:
                missing += 1
            # Jangan sampai baris yang sudah dihapus di perangkat lain dihidupkan
            # lagi oleh push berikutnya dari perangkat ini.
            conn.execute(
                "DELETE FROM sync_entity_state WHERE local_user_id=? AND table_name=? "
                "AND entity_uuid=?", (local_user_id, table_name, uuid))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "deleted": deleted, "already_absent": missing}


def record_entity_revisions_synced(local_user_id, table_name, rows):
    """Catat ``rev`` yang diakui server sebagai base_rev berikutnya.

    ``last_synced_at`` diisi dari ``updated_at`` baris itu sendiri, bukan dari
    ``datetime('now')``. Selisihnya penting: ``now()`` adalah saat server selesai
    menjawab, yang bisa beberapa detik sesudah barisnya dibaca untuk dikirim,
    sehingga edit yang terjadi di antara keduanya akan tertutup dan tidak pernah
    terlihat sebagai pending. Menyimpan penanda waktu versi yang benar-benar
    dikirim membuat perbandingannya tepat.
    """
    _require_channel_b(table_name)
    conn = get_conn()
    try:
        for row in rows or []:
            uuid = row.get("uuid")
            if not uuid:
                continue
            current = conn.execute(
                f"SELECT updated_at FROM {table_name} WHERE uuid=?", (uuid,)).fetchone()
            watermark = current["updated_at"] if current else None
            conn.execute(
                "INSERT OR REPLACE INTO sync_entity_state"
                "(local_user_id, table_name, entity_uuid, base_rev, last_synced_at) "
                "VALUES(?,?,?,?,COALESCE(?, datetime('now')))",
                (local_user_id, table_name, uuid, int(row.get("rev") or 0), watermark))
        conn.commit()
    finally:
        conn.close()


def pending_sync_tombstones(table_name, limit=500):
    """Tombstone lokal yang belum dikirim ke server."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT entity_uuid, deleted_at FROM sync_tombstones "
            "WHERE table_name=? AND pushed_at IS NULL ORDER BY id LIMIT ?",
            (table_name, int(limit))).fetchall()
        return [{"uuid": r["entity_uuid"], "deleted_at": r["deleted_at"]} for r in rows]
    finally:
        conn.close()


def mark_tombstones_pushed(table_name, uuids):
    if not uuids:
        return
    conn = get_conn()
    try:
        marks = ",".join(["?"] * len(uuids))
        conn.execute(
            f"UPDATE sync_tombstones SET pushed_at=datetime('now') "
            f"WHERE table_name=? AND entity_uuid IN ({marks})",
            [table_name, *uuids])
        conn.commit()
    finally:
        conn.close()


# ========== M04c: konflik yang terlihat dan bisa dipulihkan (K11) ==========

def _conflict_text(value):
    """Nilai field bisa berupa apa saja; simpan sebagai teks yang bisa dibaca."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def record_sync_conflict(local_user_id, table_name, entity_uuid, field,
                         kept_value, lost_value, kept_side):
    """Catat satu field yang diselesaikan otomatis oleh merge.

    Tanpa ini K11 hanya setengah benar: sisi kalah memang tidak dibuang, tapi
    pengguna tidak pernah tahu ada yang dikalahkan, jadi tidak bisa memulihkannya.
    """
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO sync_conflicts(local_user_id, table_name, entity_uuid, "
            "field, kept_value, lost_value, kept_side) VALUES(?,?,?,?,?,?,?)",
            (local_user_id, table_name, entity_uuid, field,
             _conflict_text(kept_value), _conflict_text(lost_value), kept_side))
        conn.commit()
    finally:
        conn.close()


def list_sync_conflicts(local_user_id, limit=50, include_restored=False):
    """Konflik terbaru, yang belum dipulihkan lebih dulu."""
    conn = get_conn()
    try:
        sql = ("SELECT * FROM sync_conflicts WHERE local_user_id=?"
               + ("" if include_restored else " AND restored_at IS NULL")
               + " ORDER BY restored_at IS NOT NULL, detected_at DESC, id DESC LIMIT ?")
        return [dict(r) for r in conn.execute(sql, (local_user_id, int(limit))).fetchall()]
    finally:
        conn.close()


def restore_sync_conflict(local_user_id, conflict_id):
    """Tulis kembali nilai yang kalah ke barisnya.

    Sengaja menulis kolomnya langsung, bukan menukar seluruh baris: yang kalah
    adalah satu FIELD, jadi hanya field itu yang dikembalikan.
    """
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM sync_conflicts WHERE id=? AND local_user_id=?",
            (int(conflict_id), local_user_id)).fetchone()
        if row is None:
            return {"ok": False, "code": "conflict_not_found"}
        if row["restored_at"]:
            return {"ok": False, "code": "already_restored"}
        table_name = row["table_name"]
        if table_name not in SYNC_TABLES:
            return {"ok": False, "code": "unsupported_table"}
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})")}
        field = row["field"]
        if field not in cols:
            return {"ok": False, "code": "unknown_field"}
        target = conn.execute(
            f"SELECT id FROM {table_name} WHERE uuid=? AND user_id=?",
            (row["entity_uuid"], local_user_id)).fetchone()
        if target is None:
            return {"ok": False, "code": "entity_not_found"}
        conn.execute(
            f"UPDATE {table_name} SET {field}=?, updated_at=datetime('now') WHERE id=?",
            (row["lost_value"], target["id"]))
        conn.execute(
            "UPDATE sync_conflicts SET restored_at=datetime('now') WHERE id=?",
            (int(conflict_id),))
        conn.commit()
        return {"ok": True, "table": table_name, "field": field,
                "value": row["lost_value"]}
    finally:
        conn.close()


def pending_entity_change_count(local_user_id):
    """Baris kanal B yang berubah lokal tapi belum diakui server.

    Kanal B sengaja TIDAK memakai sync_queue: set perubahannya diturunkan dengan
    membandingkan ``rev`` tiap baris terhadap ``base_rev`` terakhir yang diakui
    server. Konsekuensinya angka "pending" yang hanya membaca sync_queue akan
    melaporkan 0 sambil ada edit yang belum terkirim — panel status lalu menulis
    "semua tersinkron" padahal tidak. Hitungan inilah yang menutup lubang itu.

    Baris dianggap belum tersinkron bila belum punya catatan sama sekali (baru
    dibuat, belum pernah dikirim) atau ``updated_at``-nya lebih baru daripada
    ``last_synced_at`` pada catatan itu.

    Catatan: kolom ``rev`` lokal TIDAK dipakai sebagai penanda. Tidak ada satu
    pun pernyataan di database.py yang menaikkannya saat baris diedit — yang
    menstempel perubahan adalah trigger ``trg_*_sync_touch`` pada ``updated_at``.
    Membandingkan rev terhadap base_rev karena itu selalu menjawab "sudah
    sinkron", dan panel status akan berbohong.
    """
    conn = get_conn()
    try:
        parts = []
        params = []
        for table_name in CHANNEL_B_TABLES:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})")}
            if "uuid" not in cols or "rev" not in cols:
                continue
            owner_sql, owner_n = _entity_owner_predicate(table_name)
            parts.append(
                f"SELECT COUNT(*) FROM {table_name} t WHERE {owner_sql} AND t.uuid IS NOT NULL "
                f"AND NOT EXISTS(SELECT 1 FROM sync_entity_state s WHERE s.local_user_id=? "
                f"AND s.table_name=? AND s.entity_uuid=t.uuid "
                f"AND COALESCE(t.updated_at,'') <= COALESCE(s.last_synced_at,''))")
            params.extend([local_user_id] * owner_n + [local_user_id, table_name])
        if not parts:
            return 0
        rows = conn.execute(" UNION ALL ".join(parts), params).fetchall()
        return int(sum(r[0] or 0 for r in rows))
    finally:
        conn.close()


def sync_status_summary(local_user_id):
    """Ringkasan untuk UI status sync: antrean, kegagalan, sinkron terakhir."""
    conn = get_conn()
    try:
        counts = {r["status"]: r["c"] for r in conn.execute(
            "SELECT status, COUNT(*) c FROM sync_queue WHERE local_user_id=? "
            "GROUP BY status", (local_user_id,))}
        pending = int(counts.get("pending") or 0)
        retry = int(counts.get("retry") or 0)
        failed_jobs = [
            {"entity_type": r["entity_type"], "operation": r["operation"],
             "retry_count": r["retry_count"],
             "last_error": (r["last_error"] or "")[:200],
             "next_retry_at": r["next_retry_at"]}
            for r in conn.execute(
                "SELECT entity_type, operation, retry_count, last_error, next_retry_at "
                "FROM sync_queue WHERE local_user_id=? AND status='retry' "
                "ORDER BY next_retry_at LIMIT 10", (local_user_id,))]
        unresolved = conn.execute(
            "SELECT COUNT(*) FROM sync_conflicts WHERE local_user_id=? "
            "AND restored_at IS NULL", (local_user_id,)).fetchone()[0]
        pending_tombstones = conn.execute(
            "SELECT COUNT(*) FROM sync_tombstones WHERE pushed_at IS NULL").fetchone()[0]
        # Kanal B tidak lewat sync_queue, jadi hitung terpisah lalu gabungkan —
        # tanpa ini `pending` bisa 0 padahal ada baris yang belum diakui server.
        pending_entities = pending_entity_change_count(local_user_id)
        state = conn.execute(
            "SELECT last_pushed_at, last_pulled_at FROM cloud_personal_sync_state "
            "WHERE local_user_id=? AND document_key='tracker_v1'",
            (local_user_id,)).fetchone()
        # Tidak ada kolom `last_synced_at`; yang tercatat adalah push dan pull.
        # Yang lebih baru di antaranya adalah saat terakhir terjadi sinkronisasi.
        last_synced = None
        if state:
            stamps = [s for s in (state["last_pushed_at"], state["last_pulled_at"]) if s]
            last_synced = max(stamps) if stamps else None
        return {
            "pending": pending + retry + pending_entities,
            "pending_queue": pending + retry,
            "pending_entities": pending_entities,
            "failed": len(failed_jobs),
            "failed_jobs": failed_jobs,
            "unresolved_conflicts": int(unresolved),
            "pending_tombstones": int(pending_tombstones),
            "last_synced_at": last_synced,
        }
    finally:
        conn.close()


def get_all_sync_jobs(local_user_id, limit=100):
    """Semua antrean (pending+retry+done) untuk inspeksi UI — termasuk yang masih backoff."""
    conn=get_conn();rows=conn.execute(f"""SELECT * FROM sync_queue WHERE local_user_id=?
        ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'retry' THEN 1 ELSE 2 END,
        {_drain_order_sql()}, created_at,id LIMIT ?""",(local_user_id,limit)).fetchall();conn.close();return [dict(r) for r in rows]


def get_sync_failed_samples(local_user_id, limit=5):
    conn=get_conn();rows=conn.execute("""SELECT entity_type,operation,retry_count,substr(last_error,1,120) AS err,next_retry_at
        FROM sync_queue WHERE local_user_id=? AND status='retry' ORDER BY updated_at DESC LIMIT ?""",(local_user_id,limit)).fetchall();conn.close();return [dict(r) for r in rows]


def reset_sync_backoff(local_user_id):
    """Paksa semua job retry menjadi pending agar Sync Sekarang langsung mencoba lagi (dipakai tombol manual)."""
    conn=get_conn();cur=conn.execute("""UPDATE sync_queue SET status='pending',next_retry_at=NULL,updated_at=datetime('now')
        WHERE local_user_id=? AND status='retry'""",(local_user_id,));conn.commit();n=cur.rowcount;conn.close();return {"ok":True,"reset":n}


def clear_sync_queue_done(local_user_id):
    conn=get_conn();cur=conn.execute("DELETE FROM sync_queue WHERE local_user_id=? AND status='done'",(local_user_id,));conn.commit();n=cur.rowcount;conn.close();return {"ok":True,"cleared":n}


# ---------- Phase 3 personal realtime snapshot state ----------
def get_or_create_cloud_device(local_user_id, app_version="1.0-phase3"):
    """Return a stable, non-secret UUID for this local account/device pair."""
    conn=get_conn();row=conn.execute("SELECT * FROM cloud_device_state WHERE local_user_id=?",(local_user_id,)).fetchone()
    if row:
        conn.close();return dict(row)
    name=(os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "CraftLife Desktop")[:120]
    platform_name=(sys.platform or "desktop")[:80]
    device_id=str(uuid.uuid4())
    conn.execute("""INSERT INTO cloud_device_state(local_user_id,device_id,device_name,platform,app_version)
        VALUES(?,?,?,?,?)""",(local_user_id,device_id,name,platform_name,str(app_version)[:40]))
    conn.commit();conn.close()
    return {"local_user_id":local_user_id,"device_id":device_id,"device_name":name,
            "platform":platform_name,"app_version":str(app_version)[:40]}


def mark_cloud_device_registered(local_user_id, registered_at=None, last_seen_at=None):
    conn=get_conn();conn.execute("""UPDATE cloud_device_state SET registered_at=COALESCE(?,registered_at,datetime('now')),
        last_seen_at=COALESCE(?,datetime('now')) WHERE local_user_id=?""",
        (registered_at,last_seen_at,local_user_id));conn.commit();conn.close()


def rename_local_cloud_device(local_user_id,name):
    conn=get_conn();conn.execute("UPDATE cloud_device_state SET device_name=? WHERE local_user_id=?",(str(name)[:120],local_user_id));conn.commit();conn.close()


def build_cloud_personal_snapshot(local_user_id, allow_admin=False):
    """Build the private tracker_v1 document; BLOB/media and credentials are excluded."""
    snapshot=export_tracker_data(local_user_id, allow_admin=allow_admin, include_local_agenda=False)
    # Absolute custom-sound paths are device-local and can reveal Windows folder
    # names. Sync reminder metadata without uploading that unusable path.
    for reminder in snapshot.get("tables",{}).get("reminders",[]):
        reminder["sound_file"]=None
    snapshot["cloud_schema"]=1
    snapshot["document_key"]="tracker_v1"
    return snapshot


# --- M11: payload inkremental untuk snapshot personal (menutup G5) --------
#
# Dulu seluruh tracker adalah SATU dokumen JSON dan server menolak payload
# di atas 8 MB (RPC octet_length) — pengguna dengan data besar tidak bisa
# sync sama sekali. Sekarang dokumen yang besar dipecah menjadi beberapa
# dokumen part (`tracker_v1/part/NNN`), masing-masing jauh di bawah plafon
# transport. Setiap part membawa `generation` = hash Kanonik dokumen utuh:
# penerima hanya menggabungkan part dari generasi yang sama dan set yang
# lengkap, jadi tarikan di tengah proses unggah perangkat lain menghasilkan
# "belum lengkap" — bukan data setengah rusak. Dokumen tunggal lama tetap
# didukung penuh (snapshot kecil tidak berubah perilaku sama sekali).
SNAPSHOT_PART_MAX_BYTES=3*1024*1024
SNAPSHOT_PART_KEY_PREFIX="tracker_v1/part/"
SNAPSHOT_TRANSPORT_MAX_BYTES=8*1024*1024


def snapshot_part_key(index):
    return f"{SNAPSHOT_PART_KEY_PREFIX}{int(index):03d}"


def _snapshot_tables_size(tables):
    return len(json.dumps({"tables":tables},ensure_ascii=False).encode("utf-8"))


def split_cloud_personal_snapshot(snapshot, max_bytes=SNAPSHOT_PART_MAX_BYTES):
    """Pecah snapshot menjadi part-part <= max_bytes (satu part bila muat).

    Ukuran dihitung inkremental (panjang JSON per baris) supaya tabel
    dengan puluhan ribu baris tidak membuat serialisasi ulang seluruh
    dokumen untuk setiap baris. Marginnya besar: part dibatasi 3 MB
    sedangkan plafon transport server 8 MB.
    """
    snapshot=snapshot or {}
    tables=snapshot.get("tables") or {}
    generation=cloud_personal_snapshot_hash(snapshot)
    chunks=[]
    current={}
    current_size=_snapshot_tables_size({})
    for table, rows in tables.items():
        if not isinstance(rows, list):
            rows=[]
        for row in rows:
            row_size=len(json.dumps(row,ensure_ascii=False).encode("utf-8"))+1
            extra=row_size+(0 if table in current else len(str(table))+8)
            if current and current_size+extra>max_bytes:
                chunks.append(current)
                current={}
                current_size=_snapshot_tables_size({})
                extra=row_size+len(str(table))+8
            if table not in current:
                current[table]=[]
            current[table].append(row)
            current_size+=extra
        if table not in current:
            current[table]=[]
    if current or not chunks:
        chunks.append(current)
    total=len(chunks)
    parts=[]
    for index, chunk in enumerate(chunks):
        parts.append({
            "version":int(snapshot.get("version") or 1),
            "cloud_schema":1,
            "document_key":"tracker_v1",
            "part":{"index":index,"total":total,"generation":generation},
            "tables":{table:(chunk.get(table) or []) for table in tables},
        })
    return parts


def merge_cloud_personal_parts(parts):
    """Gabungkan part satu generasi menjadi snapshot utuh; None bila belum lengkap."""
    valid=[p for p in (parts or []) if isinstance(p,dict) and isinstance(p.get("part"),dict)]
    if not valid:
        return None
    generations={p["part"].get("generation") for p in valid}
    totals={int(p["part"].get("total") or 0) for p in valid}
    if len(generations)!=1 or len(totals)!=1:
        return None
    total=totals.pop()
    if total<=0:
        return None
    by_index={}
    for p in valid:
        idx=p["part"].get("index")
        if idx is None:
            return None
        by_index[int(idx)]=p
    if sorted(by_index)!=list(range(total)):
        return None
    tables={table:[] for table in EXPORT_TABLES}
    for index in range(total):
        for table, rows in (by_index[index].get("tables") or {}).items():
            if table in tables and isinstance(rows,list):
                tables[table].extend(rows)
    return {"version":int(valid[0].get("version") or 1),"cloud_schema":1,
            "document_key":"tracker_v1","tables":tables}


def _sanitize_cloud_personal_snapshot_part(part):
    """Validasi SATU part sebelum digabung: whitelist tabel + plafon transport."""
    if not isinstance(part,dict) or not isinstance(part.get("part"),dict):
        raise ValueError("invalid snapshot part")
    meta=part["part"]
    idx = meta.get("index")
    if int(meta.get("total") or 0)<=0 or idx is None or int(idx)<0:
        raise ValueError("invalid snapshot part metadata")
    if not str(meta.get("generation") or ""):
        raise ValueError("snapshot part has no generation")
    tables=part.get("tables")
    if not isinstance(tables,dict):
        raise ValueError("invalid snapshot part tables")
    if any(table not in EXPORT_TABLES for table in tables):
        raise ValueError("snapshot part contains an unsupported table")
    raw_size=len(json.dumps(part,ensure_ascii=False).encode("utf-8"))
    if raw_size>SNAPSHOT_TRANSPORT_MAX_BYTES:
        raise ValueError("snapshot part exceeds transport size")
    for table, rows in tables.items():
        if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):
            raise ValueError(f"invalid rows for {table}")
    return part


def cloud_personal_snapshot_hash(snapshot):
    # SQL row order is not semantic. Sort every table by canonical row JSON so
    # query-plan/order differences do not create phantom cloud revisions.
    normalized=json.loads(json.dumps(snapshot,ensure_ascii=False))
    for rows in (normalized.get("tables") or {}).values():
        if isinstance(rows,list):
            rows.sort(key=lambda row:json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":")))
    canonical=json.dumps(normalized,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cloud_personal_snapshot_is_empty(snapshot):
    tables=(snapshot or {}).get("tables") or {}
    defaults={
        "user_nutrition_goals":{"daily_calories":2000,"daily_protein":50,"daily_carbs":250,"daily_fat":70},
        "user_water_goals":{"daily_ml":2000},
        "user_health_goals":{"daily_steps":10000,"daily_sleep_hours":7.0,"height_cm":170,
                             "weight_kg":70,"age":25,"gender":"Laki-laki","activity_factor":1.55},
    }
    for table,rows in tables.items():
        if not rows:continue
        if table not in defaults:return False
        expected=defaults[table]
        if any(any(row.get(key)!=value for key,value in expected.items()) for row in rows):return False
    return True


def _sanitize_cloud_personal_snapshot(snapshot):
    """Whitelist tables/columns before remote JSON reaches dynamic SQLite INSERTs."""
    if not isinstance(snapshot,dict) or not isinstance(snapshot.get("tables"),dict):
        raise ValueError("invalid cloud tracker snapshot")
    tables=snapshot["tables"]
    missing=[table for table in EXPORT_TABLES if table not in tables]
    if missing:
        raise ValueError("incomplete cloud tracker snapshot: "+", ".join(missing[:5]))
    if any(table not in EXPORT_TABLES for table in tables):
        raise ValueError("cloud tracker snapshot contains an unsupported table")
    # M11 (G5): plafon total 8 MB dihapus. Ukuran kini dibatasi per part di
    # jalur transport (SNAPSHOT_TRANSPORT_MAX_BYTES lewat
    # _sanitize_cloud_personal_snapshot_part); dokumen utuh yang sampai ke
    # sini adalah hasil gabungan part yang sah, jadi menolaknya di sini
    # justru mengembalikan bug lama. Batas jumlah baris di bawah tetap ada.
    conn=get_conn();allowed={}
    try:
        for table in EXPORT_TABLES:
            allowed[table]={str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    finally:
        conn.close()
    cleaned={"version":int(snapshot.get("version") or 1),"cloud_schema":1,
             "document_key":"tracker_v1","tables":{}}
    total_rows=0
    for table in EXPORT_TABLES:
        rows=tables.get(table)
        if not isinstance(rows,list):raise ValueError(f"invalid rows for {table}")
        total_rows+=len(rows)
        if total_rows>200000:raise ValueError("cloud tracker snapshot has too many rows")
        extras={"food_name"} if table in ("food_logs","recipe_items") else set()
        clean_rows=[]
        for row in rows:
            if not isinstance(row,dict):raise ValueError(f"invalid row for {table}")
            clean_rows.append({key:value for key,value in row.items() if key in allowed[table] or key in extras})
        cleaned["tables"][table]=clean_rows
    return cleaned


# Kolom yang tidak ikut di-merge per field: identitas dan metadata sinkronisasi.
_MERGE_META_FIELDS = ("id", "uuid", "rev", "updated_at", "deleted_at")


def _merge_tracker_row(local_row, remote_row, on_conflict=None):
    """Gabungkan satu baris dari dua perangkat, field demi field.

    ``on_conflict`` dipanggil untuk setiap field yang kedua sisinya ubah, dengan
    (field, nilai yang dipakai, nilai yang dikalahkan, sisi pemenang). Fungsi ini
    tetap murni — tidak menyentuh database — supaya logika merge yang paling rawan
    bisa diuji tanpa harness; pencatatan konflik adalah urusan pemanggil.

    Sisi dengan ``updated_at`` lebih baru menang; kalau seri, lokal menang agar
    hasilnya deterministik di kedua perangkat. Field yang kosong di sisi menang
    diisi dari sisi kalah, jadi informasi tidak hilang hanya karena salah satu
    perangkat belum pernah mengisinya.
    """
    local_ts = str(local_row.get("updated_at") or "")
    remote_ts = str(remote_row.get("updated_at") or "")
    if remote_ts > local_ts:
        base, other = dict(remote_row), local_row
    else:
        base, other = dict(local_row), remote_row
    for key, value in other.items():
        if key in _MERGE_META_FIELDS:
            continue
        if base.get(key) in (None, ""):
            base[key] = value
    if on_conflict is not None:
        # Hanya catat kalau ada nilai yang benar-benar DISINGKIRKAN. Kalau field
        # sisi pemenang kosong, aturan "isi dari sisi kalah" di atas memakainya,
        # jadi tidak ada yang hilang dan itu bukan konflik — tanpa pengecualian ini
        # daftar konflik akan penuh baris yang sebenarnya tidak kehilangan apa-apa.
        if remote_ts > local_ts:
            winner, loser, side = remote_row, local_row, "cloud"
        elif local_ts > remote_ts:
            winner, loser, side = local_row, remote_row, "local"
        else:
            winner = loser = None
        if winner is not None:
            for key, lost_value in loser.items():
                if key in _MERGE_META_FIELDS or lost_value in (None, ""):
                    continue
                kept_value = winner.get(key)
                if kept_value in (None, "") or kept_value == lost_value:
                    continue
                on_conflict(key, kept_value, lost_value, side)
    base["uuid"] = local_row.get("uuid") or remote_row.get("uuid")
    try:
        base["rev"] = max(int(local_row.get("rev") or 0), int(remote_row.get("rev") or 0))
    except (TypeError, ValueError):
        pass
    base["updated_at"] = max(local_ts, remote_ts) or None
    # Penghapusan menang atas edit yang lebih tua, kalau tidak delete tidak akan
    # pernah merambat (G4).
    tombstones = [str(r.get("deleted_at")) for r in (local_row, remote_row) if r.get("deleted_at")]
    base["deleted_at"] = max(tombstones) if tombstones else None
    return base


def _row_conflict(on_conflict, table_name, entity_uuid):
    """Bungkus callback agar pemanggil mendapat konteks tabel + baris."""
    if on_conflict is None:
        return None

    def emit(field, kept, lost, kept_side):
        on_conflict(table_name, entity_uuid, field, kept, lost, kept_side)

    return emit


def merge_tracker_snapshots(local_snapshot, remote_snapshot, on_conflict=None):
    """Gabungkan dua snapshot tracker per baris, bukan saling menggantikan.

    Inilah inti penutupan G1. Sebelumnya snapshot cloud MENGGANTIKAN seluruh
    dokumen lokal, sehingga apa pun yang dibuat perangkat lain selagi offline
    hilang dan hanya tersisa di ``local_backup_payload``. Sekarang:

    * baris yang hanya ada di salah satu sisi dipertahankan (union);
    * baris yang ada di kedua sisi digabung per field (LWW by ``updated_at``);
    * baris tanpa uuid tidak bisa dicocokkan, jadi yang lokal dipertahankan
      alih-alih dibuang diam-diam.

    Fungsi ini murni — tidak menyentuh database — supaya logika merge yang paling
    rawan bisa diuji tanpa harness.
    """
    local_tables = (local_snapshot or {}).get("tables") or {}
    remote_tables = (remote_snapshot or {}).get("tables") or {}
    merged = {}
    for table in set(local_tables) | set(remote_tables):
        local_rows = local_tables.get(table) or []
        remote_rows = remote_tables.get(table) or []
        local_by_uuid = {r["uuid"]: r for r in local_rows
                         if isinstance(r, dict) and r.get("uuid")}
        remote_by_uuid = {r["uuid"]: r for r in remote_rows
                          if isinstance(r, dict) and r.get("uuid")}
        out = [r for r in local_rows if not (isinstance(r, dict) and r.get("uuid"))]
        for uuid, remote_row in remote_by_uuid.items():
            local_row = local_by_uuid.get(uuid)
            out.append(_merge_tracker_row(local_row, remote_row,
                                          _row_conflict(on_conflict, table, uuid))
                       if local_row else remote_row)
        out.extend(row for uuid, row in local_by_uuid.items() if uuid not in remote_by_uuid)
        merged[table] = out
    result = dict(remote_snapshot or {})
    result["tables"] = merged
    return result


def apply_cloud_personal_snapshot(local_user_id, snapshot):
    """Gabungkan snapshot cloud ke data lokal (M04b).

    Dulunya fungsi ini mengganti seluruh dokumen, dan itu penyebab utama G1.
    Kanal snapshot sekarang diturunkan jadi backup/import/recovery (K6/K14):
    impor manual tetap memakai ``import_tracker_data`` langsung dengan semantik
    ganti, sedangkan jalur sync menggabung.
    """
    clean=_sanitize_cloud_personal_snapshot(snapshot)
    local_backup=build_cloud_personal_snapshot(local_user_id)
    merged=merge_tracker_snapshots(local_backup,clean,
                                   on_conflict=lambda *a: record_sync_conflict(local_user_id,*a))
    import_tracker_data(local_user_id,merged,preserve_progress=True)
    # SQLite remaps relational integer IDs on import. Baseline the actual local
    # representation so an unchanged device does not upload a duplicate revision.
    imported_local=build_cloud_personal_snapshot(local_user_id)
    return {"ok":True,"local_backup":local_backup,
            "local_hash":cloud_personal_snapshot_hash(imported_local)}


def get_cloud_personal_sync_state(local_user_id, document_key="tracker_v1"):
    conn=get_conn();row=conn.execute("""SELECT * FROM cloud_personal_sync_state
        WHERE local_user_id=? AND document_key=?""",(local_user_id,document_key)).fetchone();conn.close()
    if not row:return {}
    result=dict(row)
    for key in ("remote_payload","local_backup_payload"):
        try:result[key]=json.loads(result[key]) if result.get(key) else None
        except (TypeError,ValueError):result[key]=None
    return result


def record_cloud_personal_synced(local_user_id, snapshot_row, local_hash, direction="push", local_backup=None):
    revision=int((snapshot_row or {}).get("revision") or 0);remote_hash=(snapshot_row or {}).get("content_hash") or local_hash
    updated=(snapshot_row or {}).get("server_updated_at")
    backup_text=json.dumps(local_backup,ensure_ascii=False) if local_backup is not None else None
    pushed=local_now().isoformat() if direction=="push" else None
    pulled=local_now().isoformat() if direction=="pull" else None
    conn=get_conn();conn.execute("""INSERT INTO cloud_personal_sync_state(
        local_user_id,document_key,last_local_hash,remote_revision,remote_hash,remote_updated_at,
        conflict_status,remote_payload,local_backup_payload,last_pushed_at,last_pulled_at)
        VALUES(?,'tracker_v1',?,?,?,?,'none',NULL,?,?,?)
        ON CONFLICT(local_user_id,document_key) DO UPDATE SET
          last_local_hash=excluded.last_local_hash,remote_revision=excluded.remote_revision,
          remote_hash=excluded.remote_hash,remote_updated_at=excluded.remote_updated_at,
          conflict_status='none',remote_payload=NULL,
          local_backup_payload=COALESCE(excluded.local_backup_payload,cloud_personal_sync_state.local_backup_payload),
          last_pushed_at=COALESCE(excluded.last_pushed_at,cloud_personal_sync_state.last_pushed_at),
          last_pulled_at=COALESCE(excluded.last_pulled_at,cloud_personal_sync_state.last_pulled_at)""",
        (local_user_id,local_hash,revision,remote_hash,updated,backup_text,pushed,pulled))
    conn.commit();conn.close()


def record_cloud_personal_conflict(local_user_id, snapshot_row, local_snapshot):
    remote_payload=(snapshot_row or {}).get("payload") or {};revision=int((snapshot_row or {}).get("revision") or 0)
    conn=get_conn();conn.execute("""INSERT INTO cloud_personal_sync_state(
        local_user_id,document_key,last_local_hash,remote_revision,remote_hash,remote_updated_at,
        conflict_status,remote_payload,local_backup_payload,last_pulled_at)
        VALUES(?,'tracker_v1',?,?,?,?,'needs_resolution',?,?,?)
        ON CONFLICT(local_user_id,document_key) DO UPDATE SET
          last_local_hash=excluded.last_local_hash,
          remote_revision=excluded.remote_revision,remote_hash=excluded.remote_hash,
          remote_updated_at=excluded.remote_updated_at,conflict_status='needs_resolution',
          remote_payload=excluded.remote_payload,local_backup_payload=excluded.local_backup_payload,
          last_pulled_at=excluded.last_pulled_at""",
        (local_user_id,cloud_personal_snapshot_hash(local_snapshot),revision,
         (snapshot_row or {}).get("content_hash"),(snapshot_row or {}).get("server_updated_at"),
         json.dumps(remote_payload,ensure_ascii=False),json.dumps(local_snapshot,ensure_ascii=False),local_now().isoformat()))
    conn.commit();conn.close()


def mark_cloud_personal_resolution_pending(local_user_id):
    conn=get_conn();conn.execute("""UPDATE cloud_personal_sync_state SET conflict_status='keep_local_pending'
        WHERE local_user_id=? AND document_key='tracker_v1'""",(local_user_id,));conn.commit();conn.close()


# ---------- Phase 4A cloud-native shared Love Space cache ----------
_LOVE_RECORD_TABLES={
    "event":"relationship_events","memory":"relationship_memories",
    "checkin":"relationship_checkins","prompt_response":"relationship_prompt_responses",
    "weekly_review":"relationship_weekly_reviews","bucket_item":"relationship_bucket_items",
    "cycle":"menstrual_cycles",
}


def get_cloud_love_space_id(local_user_id):
    context=get_couple_context(local_user_id);local_space=context.get("love_space_id")
    if not local_space:return None
    conn=get_conn();row=conn.execute("SELECT cloud_id FROM love_spaces WHERE id=?",(local_space,)).fetchone();conn.close()
    if row and row["cloud_id"]:
        return row["cloud_id"]
    mapped=get_cloud_id("love_space",local_space)
    if mapped:
        return mapped
    rel=(context.get("relationship") or {})
    return rel.get("love_space_cloud_id") or None


def get_love_record_cloud_id(record_type,local_id):
    table=_LOVE_RECORD_TABLES.get(record_type)
    if not table or local_id is None:return None
    conn=get_conn();row=conn.execute(f"SELECT cloud_id FROM {table} WHERE id=?",(local_id,)).fetchone();conn.close()
    return row["cloud_id"] if row else None


def ensure_love_record_cloud_id(record_type,local_id):
    table=_LOVE_RECORD_TABLES.get(record_type)
    if not table:raise ValueError("unsupported Love record type")
    conn=get_conn();row=conn.execute(f"SELECT cloud_id FROM {table} WHERE id=?",(local_id,)).fetchone()
    if not row:conn.close();return None
    cloud_id=row["cloud_id"] or str(uuid.uuid4())
    if not row["cloud_id"]:
        conn.execute(f"UPDATE {table} SET cloud_id=? WHERE id=?",(cloud_id,local_id));conn.commit()
    conn.close();return cloud_id


def get_local_love_record(record_type,local_id):
    table=_LOVE_RECORD_TABLES.get(record_type)
    if not table:return {}
    conn=get_conn();row=conn.execute(f"SELECT * FROM {table} WHERE id=?",(local_id,)).fetchone();conn.close()
    return dict(row) if row else {}


def delete_cached_cloud_love_record(record_type,cloud_id):
    table=_LOVE_RECORD_TABLES.get(record_type)
    if not table or not cloud_id:return
    conn=get_conn();conn.execute(f"DELETE FROM {table} WHERE cloud_id=?",(str(cloud_id),));conn.commit();conn.close()


def mirror_cloud_love_profile(local_user_id,row):
    if not row:return None
    owner=_love_primary_user_id(local_user_id);space=str(row["love_space_id"]);conn=get_conn()
    conn.execute("""INSERT INTO relationship_profiles(
        user_id,partner_name,partner_gender,partner_age,relationship_type,start_date,
        my_name,my_gender,my_age,my_birthdate,partner_birthdate,
        updated_at,cloud_id,cloud_updated_at
      ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(user_id) DO UPDATE SET partner_name=excluded.partner_name,
        partner_gender=excluded.partner_gender,partner_age=excluded.partner_age,
        relationship_type=excluded.relationship_type,start_date=excluded.start_date,
        my_name=excluded.my_name,my_gender=excluded.my_gender,my_age=excluded.my_age,
        my_birthdate=excluded.my_birthdate,partner_birthdate=excluded.partner_birthdate,
        updated_at=excluded.updated_at,cloud_id=excluded.cloud_id,cloud_updated_at=excluded.cloud_updated_at""",
      (owner,row.get("partner_name") or "",row.get("partner_gender") or "female",int(row.get("partner_age") or 25),
       row.get("relationship_type") or "dating",row.get("start_date"),
       row.get("my_name") or "",row.get("my_gender") or "male",int(row.get("my_age") or 25),
       row.get("my_birthdate"),row.get("partner_birthdate"),
       row.get("updated_at") or local_now().isoformat(), space, row.get("updated_at")))
    conn.commit();conn.close();return owner


def mirror_cloud_love_cycle_settings(local_user_id,row):
    if not row:return None
    owner=_love_primary_user_id(local_user_id);space=str(row["love_space_id"]);conn=get_conn()
    conn.execute("""INSERT INTO menstrual_settings(
        user_id,tracked_person,last_period_start,cycle_length,period_length,updated_at,cloud_id,cloud_updated_at
      ) VALUES(?,?,?,?,?,?,?,?)
      ON CONFLICT(user_id) DO UPDATE SET tracked_person=excluded.tracked_person,
        last_period_start=excluded.last_period_start,cycle_length=excluded.cycle_length,
        period_length=excluded.period_length,updated_at=excluded.updated_at,
        cloud_id=excluded.cloud_id,cloud_updated_at=excluded.cloud_updated_at""",
      (owner,row.get("tracked_person") or "partner",row.get("last_period_start"),int(row.get("cycle_length") or 28),
       int(row.get("period_length") or 5),row.get("updated_at") or local_now().isoformat(),space,row.get("updated_at")))
    conn.commit();conn.close();return owner


def _love_creator_local(local_user_id,row):
    return get_local_user_id_for_cloud(row.get("created_by")) or local_user_id


def mirror_cloud_love_record(local_user_id,record_type,row):
    if not row:return None
    uid=_love_creator_local(local_user_id,row);cloud_id=str(row["id"]);updated=row.get("updated_at") or row.get("created_at")
    conn=get_conn();existing=conn.execute(f"SELECT id FROM {_LOVE_RECORD_TABLES[record_type]} WHERE cloud_id=?",(cloud_id,)).fetchone()
    if record_type=="event":
        values=(uid,row.get("title") or "",row.get("event_date"),row.get("category") or "date",row.get("notes") or "",row.get("created_at"),cloud_id,updated)
        if existing:conn.execute("""UPDATE relationship_events SET user_id=?,title=?,event_date=?,category=?,notes=?,created_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,existing["id"]));local_id=existing["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_events(user_id,title,event_date,category,notes,created_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="memory":
        # A10: emoji/tag/favorit ikut dari cloud (photo_id murni lokal).
        values=(uid,row.get("title") or "",row.get("memory_date"),row.get("notes") or "",row.get("emoji") or "",
                _love_tags_norm(row.get("tags")),1 if row.get("is_favorite") else 0,
                row.get("created_at"),updated or row.get("created_at"),cloud_id,updated)
        if existing:conn.execute("""UPDATE relationship_memories SET user_id=?,title=?,memory_date=?,notes=?,emoji=?,tags=?,is_favorite=?,created_at=?,updated_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,existing["id"]));local_id=existing["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_memories(user_id,title,memory_date,notes,emoji,tags,is_favorite,created_at,updated_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="checkin":
        values=(uid,row.get("checkin_date"),int(row.get("my_mood") or 3),int(row.get("partner_mood") or 3),int(row.get("connection_score") or 3),row.get("note") or "",row.get("created_at"),cloud_id,updated)
        same=existing or conn.execute("SELECT id FROM relationship_checkins WHERE user_id=? AND checkin_date=?",values[:2]).fetchone()
        if same:conn.execute("""UPDATE relationship_checkins SET user_id=?,checkin_date=?,my_mood=?,partner_mood=?,connection_score=?,note=?,created_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,same["id"]));local_id=same["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_checkins(user_id,checkin_date,my_mood,partner_mood,connection_score,note,created_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="prompt_response":
        values=(uid,row.get("prompt_key") or "",row.get("category") or "connection",row.get("prompt_text") or "",row.get("my_answer") or "",row.get("partner_answer") or "",row.get("response_date"),row.get("created_at"),cloud_id,updated)
        if existing:conn.execute("""UPDATE relationship_prompt_responses SET user_id=?,prompt_key=?,category=?,prompt_text=?,my_answer=?,partner_answer=?,response_date=?,created_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,existing["id"]));local_id=existing["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_prompt_responses(user_id,prompt_key,category,prompt_text,my_answer,partner_answer,response_date,created_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="weekly_review":
        values=(uid,row.get("week_start"),row.get("appreciation") or "",row.get("wins") or "",row.get("support_needed") or "",row.get("shared_intention") or "",row.get("created_at"),updated or row.get("created_at"),cloud_id,updated)
        same=existing or conn.execute("SELECT id FROM relationship_weekly_reviews WHERE user_id=? AND week_start=?",values[:2]).fetchone()
        if same:conn.execute("""UPDATE relationship_weekly_reviews SET user_id=?,week_start=?,appreciation=?,wins=?,support_needed=?,shared_intention=?,created_at=?,updated_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,same["id"]));local_id=same["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_weekly_reviews(user_id,week_start,appreciation,wins,support_needed,shared_intention,created_at,updated_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="bucket_item":
        # A10: catatan & prioritas ikut dari cloud.
        values=(uid,row.get("title") or "",row.get("category") or "dream",row.get("target_date"),
                row.get("notes") or "",int(row.get("priority") or 0),1 if row.get("is_done") else 0,
                row.get("created_at"),row.get("completed_at"),updated or row.get("created_at"),cloud_id,updated)
        if existing:conn.execute("""UPDATE relationship_bucket_items SET user_id=?,title=?,category=?,target_date=?,notes=?,priority=?,is_done=?,created_at=?,completed_at=?,updated_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,existing["id"]));local_id=existing["id"]
        else:local_id=conn.execute("""INSERT INTO relationship_bucket_items(user_id,title,category,target_date,notes,priority,is_done,created_at,completed_at,updated_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",values).lastrowid
    elif record_type=="cycle":
        values=(uid,row.get("start_date"),row.get("end_date"),row.get("notes") or "",row.get("created_at"),cloud_id,updated)
        if existing:conn.execute("""UPDATE menstrual_cycles SET user_id=?,start_date=?,end_date=?,notes=?,created_at=?,cloud_id=?,cloud_updated_at=? WHERE id=?""",(*values,existing["id"]));local_id=existing["id"]
        else:local_id=conn.execute("""INSERT INTO menstrual_cycles(user_id,start_date,end_date,notes,created_at,cloud_id,cloud_updated_at) VALUES(?,?,?,?,?,?,?)""",values).lastrowid
    else:conn.close();raise ValueError("unsupported Love record type")
    conn.commit();conn.close();return local_id


def mirror_cloud_love_favorite(local_user_id,row,favorite=True,prompt_key=None):
    uid=_love_creator_local(local_user_id,row or {});key=(row or {}).get("prompt_key") or prompt_key
    if not key:return
    conn=get_conn()
    if favorite:
        conn.execute("""INSERT INTO relationship_prompt_favorites(user_id,prompt_key,created_at,cloud_id,cloud_updated_at)
          VALUES(?,?,?,?,?) ON CONFLICT(user_id,prompt_key) DO UPDATE SET
          cloud_id=excluded.cloud_id,cloud_updated_at=excluded.cloud_updated_at""",
          (uid,key,(row or {}).get("created_at") or local_now().isoformat(),str((row or {}).get("id") or "") or None,(row or {}).get("created_at")))
    else:conn.execute("DELETE FROM relationship_prompt_favorites WHERE user_id=? AND prompt_key=?",(uid,key))
    conn.commit();conn.close()


def mirror_cloud_love_bundle(local_user_id,bundle):
    profile=(bundle.get("profile") or []);settings=(bundle.get("cycle_settings") or [])
    if profile:mirror_cloud_love_profile(local_user_id,profile[0])
    if settings:mirror_cloud_love_cycle_settings(local_user_id,settings[0])
    mapping={"events":"event","memories":"memory","checkins":"checkin",
             "prompt_responses":"prompt_response","weekly_reviews":"weekly_review",
             "bucket_items":"bucket_item","cycles":"cycle"}
    scope=_love_scope_user_ids(local_user_id);marks=",".join("?" for _ in scope);conn=get_conn()
    for bundle_key,record_type in mapping.items():
        rows=bundle.get(bundle_key) or []
        for row in rows:mirror_cloud_love_record(local_user_id,record_type,row)
        ids=[str(row["id"]) for row in rows];table=_LOVE_RECORD_TABLES[record_type]
        if ids:
            cloud_marks=",".join("?" for _ in ids);conn.execute(f"DELETE FROM {table} WHERE cloud_id IS NOT NULL AND user_id IN ({marks}) AND cloud_id NOT IN ({cloud_marks})",(*scope,*ids))
        else:conn.execute(f"DELETE FROM {table} WHERE cloud_id IS NOT NULL AND user_id IN ({marks})",tuple(scope))
    favorite_rows=bundle.get("prompt_favorites") or []
    for row in favorite_rows:mirror_cloud_love_favorite(local_user_id,row,True)
    fav_ids=[str(row["id"]) for row in favorite_rows]
    if fav_ids:
        fm=",".join("?" for _ in fav_ids);conn.execute(f"DELETE FROM relationship_prompt_favorites WHERE cloud_id IS NOT NULL AND user_id IN ({marks}) AND cloud_id NOT IN ({fm})",(*scope,*fav_ids))
    else:conn.execute(f"DELETE FROM relationship_prompt_favorites WHERE cloud_id IS NOT NULL AND user_id IN ({marks})",tuple(scope))
    conn.commit();conn.close()
    return {"records":sum(len(bundle.get(key) or []) for key in mapping)+len(favorite_rows),"profile":bool(profile),"cycle_settings":bool(settings)}


def build_local_love_migration_bundle(local_user_id):
    return {
      "profile":get_relationship_profile(local_user_id),"events":get_relationship_events(local_user_id),
      "memories":get_relationship_memories(local_user_id),"checkins":get_relationship_checkins(local_user_id,1000),
      "prompt_responses":get_relationship_prompt_responses(local_user_id,1000),
      "prompt_favorites":sorted(get_relationship_prompt_favorites(local_user_id)),
      "weekly_reviews":get_relationship_weekly_reviews(local_user_id,1000),
      "bucket_items":get_relationship_bucket_items(local_user_id),"cycle_settings":get_menstrual_settings(local_user_id),
      "cycles":get_menstrual_cycles(local_user_id,1000),
    }


def save_cloud_entity_map(local_user_id,entity_type,local_id,cloud_id):
    conn=get_conn();conn.execute("""INSERT INTO cloud_entity_map(local_user_id,entity_type,local_id,cloud_id,updated_at)
        VALUES(?,?,?,?,datetime('now')) ON CONFLICT(local_user_id,entity_type,local_id)
        DO UPDATE SET cloud_id=excluded.cloud_id,updated_at=datetime('now')""",
        (local_user_id,entity_type,str(local_id),str(cloud_id)));conn.commit();conn.close()


def get_cloud_id(entity_type,local_id):
    if local_id is None:return None
    conn=get_conn();row=conn.execute("SELECT cloud_id FROM cloud_entity_map WHERE entity_type=? AND local_id=?",
                                     (entity_type,str(local_id))).fetchone();conn.close();return row["cloud_id"] if row else None


def save_cloud_conversation(local_user_id,other_local_user_id,cloud_id,updated_at=None):
    conn=get_conn();conn.execute("""INSERT INTO cloud_conversations(cloud_id,local_user_id,other_local_user_id,updated_at)
        VALUES(?,?,?,?) ON CONFLICT(cloud_id) DO UPDATE SET local_user_id=excluded.local_user_id,
        other_local_user_id=excluded.other_local_user_id,updated_at=COALESCE(excluded.updated_at,cloud_conversations.updated_at)""",
        (str(cloud_id),local_user_id,other_local_user_id,updated_at));conn.commit();conn.close()


def get_cloud_conversation(local_user_id,other_local_user_id):
    conn=get_conn();row=conn.execute("SELECT * FROM cloud_conversations WHERE local_user_id=? AND other_local_user_id=?",
        (local_user_id,other_local_user_id)).fetchone();conn.close();return dict(row) if row else {}


def cache_cloud_messages(messages):
    conn=get_conn()
    for message in messages:
        if message.get("client_message_id"):
            conn.execute("DELETE FROM cloud_messages WHERE sender_cloud_id=? AND client_message_id=? AND sync_status='pending'",
                         (str(message["sender_id"]),str(message["client_message_id"])))
        conn.execute("""INSERT INTO cloud_messages(cloud_id,conversation_cloud_id,sender_cloud_id,client_message_id,
            reply_to_cloud_id,body,created_at,edited_at,deleted_at,sync_status)
            VALUES(?,?,?,?,?,?,?,?,?,'synced') ON CONFLICT(cloud_id) DO UPDATE SET
            reply_to_cloud_id=excluded.reply_to_cloud_id,body=excluded.body,created_at=excluded.created_at,
            edited_at=excluded.edited_at,deleted_at=excluded.deleted_at,sync_status='synced'""",
            (str(message["id"]),str(message["conversation_id"]),str(message["sender_id"]),
             str(message.get("client_message_id") or ""),message.get("reply_to_id"),message.get("body") or "",
             message.get("created_at") or datetime.now().isoformat(),message.get("edited_at"),message.get("deleted_at")))
        if message.get("deleted_at"):
            conn.execute("UPDATE chat_attachments_cache SET deleted_at=? WHERE message_cloud_id=?",(message.get("deleted_at"),str(message["id"])))
    conn.commit();conn.close()


def cache_cloud_message_reactions(rows,message_ids=None):
    conn=get_conn();ids=[str(value) for value in (message_ids or [])]
    if ids:
        marks=','.join('?' for _ in ids);conn.execute(f"DELETE FROM cloud_message_reactions WHERE message_cloud_id IN ({marks})",tuple(ids))
    for row in rows:
        conn.execute("""INSERT INTO cloud_message_reactions(message_cloud_id,user_cloud_id,reaction,updated_at)
          VALUES(?,?,?,?) ON CONFLICT(message_cloud_id,user_cloud_id) DO UPDATE SET
          reaction=excluded.reaction,updated_at=excluded.updated_at""",
          (str(row["message_id"]),str(row["user_id"]),row.get("reaction") or "",row.get("updated_at")))
    conn.commit();conn.close()


def get_cached_cloud_messages(conversation_cloud_id,limit=200):
    conn=get_conn();rows=conn.execute("SELECT * FROM cloud_messages WHERE conversation_cloud_id=? ORDER BY created_at DESC LIMIT ?",
        (str(conversation_cloud_id),limit)).fetchall();result=[dict(r) for r in reversed(rows)]
    for message in result:
        reactions=conn.execute("SELECT user_cloud_id,reaction FROM cloud_message_reactions WHERE message_cloud_id=?",(message["cloud_id"],)).fetchall()
        message["reactions"]={row["user_cloud_id"]:row["reaction"] for row in reactions}
        attachments=conn.execute("SELECT * FROM chat_attachments_cache WHERE message_cloud_id=? AND deleted_at IS NULL ORDER BY id",(message["cloud_id"],)).fetchall()
        message["attachments"]=[dict(row) for row in attachments]
    conn.close();return result


def cache_pending_cloud_message(conversation_cloud_id,sender_cloud_id,client_message_id,body,reply_to_cloud_id=None):
    conn=get_conn();conn.execute("""INSERT OR REPLACE INTO cloud_messages
        (cloud_id,conversation_cloud_id,sender_cloud_id,client_message_id,reply_to_cloud_id,body,created_at,sync_status)
        VALUES(?,?,?,?,?,?,?,'pending')""",
        (f"pending:{client_message_id}",conversation_cloud_id,sender_cloud_id,client_message_id,
         reply_to_cloud_id,body,local_now().isoformat()))
    conn.commit();conn.close()


def create_pending_chat_attachment(local_user_id,cloud_id,filename,mime_type,file_data,sha256,width=None,height=None,thumbnail_data=None):
    blob=bytes(file_data)
    if not blob or len(blob)>10*1024*1024:raise ValueError("attachment size invalid")
    conn=get_conn();cur=conn.execute("""INSERT INTO chat_attachments_cache(
      cloud_id,local_user_id,original_filename,mime_type,size_bytes,width,height,sha256,file_data,thumbnail_data,sync_status)
      VALUES(?,?,?,?,?,?,?,?,?,?,'pending')""",
      (str(cloud_id),local_user_id,str(filename)[:160],mime_type,len(blob),width,height,sha256,blob,bytes(thumbnail_data) if thumbnail_data else None))
    conn.commit();local_id=cur.lastrowid;conn.close();return local_id


def get_chat_attachment(local_id):
    conn=get_conn();row=conn.execute("SELECT * FROM chat_attachments_cache WHERE id=?",(local_id,)).fetchone();conn.close()
    if not row:return {}
    result=dict(row)
    if result.get("file_data") is not None:result["file_data"]=bytes(result["file_data"])
    return result


def get_chat_attachments_for_message(message_id,cloud=True):
    column="message_cloud_id" if cloud else "local_message_id"
    conn=get_conn();rows=conn.execute(f"SELECT * FROM chat_attachments_cache WHERE {column}=? AND deleted_at IS NULL ORDER BY id",(str(message_id) if cloud else message_id,)).fetchall();conn.close()
    return [dict(row) for row in rows]


def link_local_chat_attachments(local_user_id,local_message_id,attachment_ids):
    if not attachment_ids:return
    conn=get_conn();marks=','.join('?' for _ in attachment_ids)
    conn.execute(f"UPDATE chat_attachments_cache SET local_message_id=?,sync_status='local' WHERE local_user_id=? AND id IN ({marks})",
                 (local_message_id,local_user_id,*attachment_ids));conn.commit();conn.close()


def mark_chat_attachments_synced(local_user_id,message_cloud_id,conversation_cloud_id,rows):
    conn=get_conn()
    for row in rows:
        conn.execute("""UPDATE chat_attachments_cache SET message_cloud_id=?,conversation_cloud_id=?,
          uploader_cloud_id=?,storage_path=?,original_filename=?,mime_type=?,size_bytes=?,width=?,height=?,sha256=?,
          sync_status='synced',deleted_at=? WHERE local_user_id=? AND cloud_id=?""",
          (str(message_cloud_id),str(conversation_cloud_id),row.get("uploader_id"),row.get("storage_path"),
           row.get("original_filename") or "attachment",row.get("mime_type"),int(row.get("size_bytes") or 0),
           row.get("width"),row.get("height"),row.get("sha256"),row.get("deleted_at"),local_user_id,str(row["id"])))
    conn.commit();conn.close()


def cache_cloud_chat_attachments(local_user_id,rows):
    conn=get_conn()
    for row in rows:
        existing=conn.execute("SELECT id FROM chat_attachments_cache WHERE cloud_id=?",(str(row["id"]),)).fetchone()
        values=(local_user_id,str(row.get("conversation_id") or ""),str(row.get("message_id") or ""),row.get("uploader_id"),
                row.get("storage_path"),row.get("original_filename") or "attachment",row.get("mime_type"),
                int(row.get("size_bytes") or 0),row.get("width"),row.get("height"),row.get("sha256") or "",row.get("created_at"),row.get("deleted_at"))
        if existing:conn.execute("""UPDATE chat_attachments_cache SET local_user_id=?,conversation_cloud_id=?,message_cloud_id=?,
          uploader_cloud_id=?,storage_path=?,original_filename=?,mime_type=?,size_bytes=?,width=?,height=?,sha256=?,
          created_at=?,deleted_at=?,sync_status='synced' WHERE id=?""",(*values,existing["id"]))
        else:conn.execute("""INSERT INTO chat_attachments_cache(local_user_id,conversation_cloud_id,message_cloud_id,
          uploader_cloud_id,storage_path,original_filename,mime_type,size_bytes,width,height,sha256,created_at,deleted_at,cloud_id,sync_status)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'synced')""",(*values,str(row["id"])))
    conn.commit();conn.close()


def cache_chat_attachment_data(cloud_id,file_data,thumbnail_data=None):
    blob=bytes(file_data);thumb=bytes(thumbnail_data) if thumbnail_data else None;conn=get_conn();conn.execute("UPDATE chat_attachments_cache SET file_data=?,thumbnail_data=COALESCE(?,thumbnail_data) WHERE cloud_id=?",(blob,thumb,str(cloud_id)));conn.commit();conn.close()


def delete_pending_chat_attachments(local_user_id,attachment_ids):
    if not attachment_ids:return
    conn=get_conn();marks=','.join('?' for _ in attachment_ids);conn.execute(f"DELETE FROM chat_attachments_cache WHERE local_user_id=? AND sync_status='pending' AND id IN ({marks})",(local_user_id,*attachment_ids));conn.commit();conn.close()


def cache_cloud_guild_messages(rows):
    conn=get_conn()
    for row in rows:
        conn.execute("""INSERT INTO cloud_guild_messages_cache(cloud_id,guild_cloud_id,sender_cloud_id,client_message_id,
          reply_to_cloud_id,body,created_at,edited_at,deleted_at) VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(cloud_id) DO UPDATE SET reply_to_cloud_id=excluded.reply_to_cloud_id,body=excluded.body,
          edited_at=excluded.edited_at,deleted_at=excluded.deleted_at""",
          (str(row["id"]),str(row["guild_id"]),str(row["sender_id"]),str(row.get("client_message_id") or ""),
           row.get("reply_to_id"),row.get("body") or "",row.get("created_at") or local_now().isoformat(),row.get("edited_at"),row.get("deleted_at")))
    conn.commit();conn.close()


def cache_cloud_guild_reactions(rows,message_ids=None):
    conn=get_conn();ids=[str(value) for value in (message_ids or [])]
    if ids:
        marks=','.join('?' for _ in ids);conn.execute(f"DELETE FROM cloud_guild_reactions_cache WHERE message_cloud_id IN ({marks})",tuple(ids))
    for row in rows:
        conn.execute("""INSERT INTO cloud_guild_reactions_cache(message_cloud_id,user_cloud_id,reaction,updated_at)
          VALUES(?,?,?,?) ON CONFLICT(message_cloud_id,user_cloud_id) DO UPDATE SET reaction=excluded.reaction,updated_at=excluded.updated_at""",
          (str(row["message_id"]),str(row["user_id"]),row.get("reaction") or "",row.get("updated_at")))
    conn.commit();conn.close()


def get_cached_cloud_guild_messages(guild_id,limit=200):
    conn=get_conn();rows=conn.execute("SELECT * FROM cloud_guild_messages_cache WHERE guild_cloud_id=? ORDER BY created_at DESC LIMIT ?",(str(guild_id),limit)).fetchall();result=[dict(row) for row in reversed(rows)]
    for message in result:
        reactions=conn.execute("SELECT user_cloud_id,reaction FROM cloud_guild_reactions_cache WHERE message_cloud_id=?",(message["cloud_id"],)).fetchall()
        message["reactions"]={row["user_cloud_id"]:row["reaction"] for row in reactions}
    conn.close();return result


def cache_cloud_conversation_summaries(local_user_id,rows):
    conn=get_conn()
    for row in rows:
        other_local=get_local_user_id_for_cloud(row.get("other_user_id"))
        if not other_local:continue
        conn.execute("""INSERT INTO cloud_conversations(cloud_id,local_user_id,other_local_user_id,updated_at,
          unread_count,last_message_at,last_message_preview) VALUES(?,?,?,?,?,?,?)
          ON CONFLICT(cloud_id) DO UPDATE SET other_local_user_id=excluded.other_local_user_id,
          updated_at=excluded.updated_at,unread_count=excluded.unread_count,
          last_message_at=excluded.last_message_at,last_message_preview=excluded.last_message_preview""",
          (str(row["conversation_id"]),local_user_id,other_local,row.get("conversation_updated_at"),
           int(row.get("unread_count") or 0),row.get("last_message_at"),row.get("last_message_preview") or ""))
    conn.commit();conn.close()


def get_cloud_unread_count(local_user_id,other_local_user_id):
    row=get_cloud_conversation(local_user_id,other_local_user_id);return int(row.get("unread_count") or 0)


def mark_cloud_conversation_read_local(conversation_cloud_id):
    conn=get_conn();conn.execute("UPDATE cloud_conversations SET unread_count=0 WHERE cloud_id=?",(str(conversation_cloud_id),));conn.commit();conn.close()


def cache_cloud_presence(rows):
    conn=get_conn()
    for row in rows:
        conn.execute("""INSERT INTO cloud_presence_cache(cloud_user_id,status,device_name,last_seen_at,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(cloud_user_id) DO UPDATE SET status=excluded.status,
            device_name=excluded.device_name,last_seen_at=excluded.last_seen_at,updated_at=excluded.updated_at""",
            (str(row["user_id"]),row.get("status","offline"),row.get("device_name","") or "",row.get("last_seen_at"),row.get("updated_at")))
    conn.commit();conn.close()


def get_cached_presence(cloud_user_id):
    conn=get_conn();row=conn.execute("SELECT * FROM cloud_presence_cache WHERE cloud_user_id=?",(str(cloud_user_id),)).fetchone();conn.close();return dict(row) if row else {}


def cache_cloud_notifications(local_user_id,rows):
    conn=get_conn()
    for row in rows:
        payload=row.get("payload") or {};cloud_id=str(row["id"]);is_read=1 if row.get("is_read") else 0
        conn.execute("""INSERT INTO cloud_notifications_cache(cloud_id,local_user_id,notification_type,actor_cloud_id,
            entity_type,entity_id,payload,is_read,created_at) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(cloud_id) DO UPDATE SET is_read=excluded.is_read,payload=excluded.payload""",
            (cloud_id,local_user_id,row.get("notification_type","info"),row.get("actor_id"),
             row.get("entity_type"),str(row.get("entity_id") or ""),json.dumps(payload),is_read,row.get("created_at")))
        preview=payload.get("preview") or payload.get("message") or row.get("notification_type","Cloud update").replace("_"," ").title()
        existing=conn.execute("SELECT id FROM notifications WHERE cloud_id=?",(cloud_id,)).fetchone()
        if existing:
            conn.execute("UPDATE notifications SET message=?,is_read=?,created_at=? WHERE id=?",
                         (preview,is_read,row.get("created_at") or local_now().isoformat(),existing["id"]))
        else:
            conn.execute("INSERT INTO notifications(user_id,message,type,is_read,created_at,cloud_id) VALUES(?,?,?,?,?,?)",
                         (local_user_id,preview,"info",is_read,row.get("created_at") or local_now().isoformat(),cloud_id))
    conn.commit();conn.close()


def enqueue_productivity_event(user_id,event_type,source_local_id,idempotency_key,completed_at,payload=None):
    if not get_cloud_user_link(user_id):return {"ok":False,"code":"not_linked"}
    return enqueue_sync(user_id,"productivity_event",source_local_id,"record",{
        "event_type":event_type,"source_local_id":str(source_local_id),"idempotency_key":idempotency_key,
        "completed_at":completed_at,"device_id":"CraftLife Desktop","payload":payload or {}})


def upsert_cloud_profile(cloud_user_id,profile):
    existing=get_local_user_id_for_cloud(cloud_user_id)
    if existing:
        current = get_user(existing)
        local_account = bool(get_cloud_user_link(existing)) and not current.get("is_cloud_shadow")
        update_user(existing,display_name=profile.get("display_name") or profile.get("username") or "Cloud User",
                    bio=profile.get("bio") or "",avatar_class=current.get("avatar_class") if local_account else profile.get("avatar_class") or "warrior",
                    avatar_color=profile.get("avatar_color") or "#5a8a2e",avatar_emoji=profile.get("avatar_emoji") or "⚔️")
        return existing
    base=(profile.get("username") or f"cloud_{str(cloud_user_id)[:8]}").lower().strip()
    base="".join(ch for ch in base if ch.isalnum() or ch in "_-") or f"cloud_{str(cloud_user_id)[:8]}"
    conn=get_conn();username=base;n=2
    while conn.execute("SELECT 1 FROM users WHERE username=?",(username,)).fetchone():
        username=f"{base}_{n}";n+=1
    cur=conn.execute("""INSERT INTO users(username,password_hash,display_name,bio,avatar_class,avatar_color,avatar_emoji,
        cloud_user_id,is_cloud_shadow) VALUES(?,?,?,?,?,?,?,?,1)""",
        (username,f"!cloud-only!{cloud_user_id}",profile.get("display_name") or username,profile.get("bio") or "",
         profile.get("avatar_class") or "warrior",profile.get("avatar_color") or "#5a8a2e",profile.get("avatar_emoji") or "⚔️",cloud_user_id))
    conn.commit();local_id=cur.lastrowid;conn.close();return local_id


def prune_cloud_friendships(local_user_id,active_cloud_ids):
    conn=get_conn()
    if active_cloud_ids:
        marks=','.join('?' for _ in active_cloud_ids)
        conn.execute(f"DELETE FROM friends WHERE cloud_id IS NOT NULL AND (user_id=? OR friend_id=?) AND cloud_id NOT IN ({marks})",
                     (local_user_id,local_user_id,*active_cloud_ids))
    else:conn.execute("DELETE FROM friends WHERE cloud_id IS NOT NULL AND (user_id=? OR friend_id=?)",(local_user_id,local_user_id))
    conn.commit();conn.close()


def prune_cloud_couples(local_user_id,active_cloud_ids):
    """Akhiri (lokal) relasi Couple ber-cloud_id yang barisnya sudah tidak ada lagi di cloud
    (mis. akun pasangan dihapus / database Supabase di-reset)."""
    conn=get_conn()
    if active_cloud_ids:
        marks=','.join('?' for _ in active_cloud_ids)
        conn.execute(f"""UPDATE couple_relationships SET status='cancelled',responded_at=datetime('now')
            WHERE status='accepted' AND cloud_id IS NOT NULL AND (user_a_id=? OR user_b_id=?) AND cloud_id NOT IN ({marks})""",
            (local_user_id,local_user_id,*active_cloud_ids))
    else:
        conn.execute("""UPDATE couple_relationships SET status='cancelled',responded_at=datetime('now')
            WHERE status='accepted' AND cloud_id IS NOT NULL AND (user_a_id=? OR user_b_id=?)""",
            (local_user_id,local_user_id))
    conn.commit();conn.close()


def end_cloud_orphan_couple(local_user_id,cloud_id):
    """Akhiri Couple lokal karena akun pasangan sudah tidak ada lagi di cloud."""
    conn=get_conn()
    conn.execute("""UPDATE couple_relationships SET status='cancelled',responded_at=datetime('now')
        WHERE cloud_id=? AND status='accepted' AND (user_a_id=? OR user_b_id=?)""",
        (cloud_id,local_user_id,local_user_id))
    conn.commit();conn.close()


def mirror_cloud_friendship(cloud_row,profile_by_cloud):
    requester=upsert_cloud_profile(cloud_row["requester_id"],profile_by_cloud[cloud_row["requester_id"]])
    addressee=upsert_cloud_profile(cloud_row["addressee_id"],profile_by_cloud[cloud_row["addressee_id"]])
    conn=get_conn();row=conn.execute("SELECT id FROM friends WHERE cloud_id=?",(cloud_row["id"],)).fetchone()
    status=cloud_row.get("status","pending")
    if row:
        conn.execute("UPDATE friends SET user_id=?,friend_id=?,status=?,action_user_id=? WHERE id=?",
                     (requester,addressee,status,requester,row["id"]))
    else:
        # Remove an equivalent non-cloud mirror before insertion to satisfy directional uniqueness.
        eq=conn.execute("SELECT id FROM friends WHERE user_id=? AND friend_id=?",(requester,addressee)).fetchone()
        if eq: conn.execute("UPDATE friends SET status=?,cloud_id=? WHERE id=?",(status,cloud_row["id"],eq["id"]))
        else: conn.execute("INSERT INTO friends(user_id,friend_id,status,action_user_id,cloud_id) VALUES(?,?,?,?,?)",
                           (requester,addressee,status,requester,cloud_row["id"]))
    conn.commit();conn.close()


def mirror_cloud_couple(cloud_row,profile_by_cloud):
    a=upsert_cloud_profile(cloud_row["user_a_id"],profile_by_cloud[cloud_row["user_a_id"]]);b=upsert_cloud_profile(cloud_row["user_b_id"],profile_by_cloud[cloud_row["user_b_id"]])
    a,b=sorted((a,b));requested=get_local_user_id_for_cloud(cloud_row["requested_by"])
    status="cancelled" if cloud_row.get("status")=="ended" else cloud_row.get("status","pending")
    conn=get_conn();row=conn.execute("SELECT id FROM couple_relationships WHERE cloud_id=?",(cloud_row["id"],)).fetchone()
    cloud_status=cloud_row.get("status");ended_at=cloud_row.get("ended_at");grace_ends=cloud_row.get("grace_ends_at")
    if row: conn.execute("UPDATE couple_relationships SET user_a_id=?,user_b_id=?,requested_by=?,status=?,responded_at=?,cloud_status=?,cloud_ended_at=?,cloud_grace_ends_at=? WHERE id=?",
                         (a,b,requested or a,status,cloud_row.get("responded_at"),cloud_status,ended_at,grace_ends,row["id"]));local_rel=row["id"]
    else:
        pair=conn.execute("SELECT id FROM couple_relationships WHERE user_a_id=? AND user_b_id=?",(a,b)).fetchone()
        if pair: conn.execute("UPDATE couple_relationships SET cloud_id=?,requested_by=?,status=?,responded_at=?,cloud_status=?,cloud_ended_at=?,cloud_grace_ends_at=? WHERE id=?",
                              (cloud_row["id"],requested or a,status,cloud_row.get("responded_at"),cloud_status,ended_at,grace_ends,pair["id"]));local_rel=pair["id"]
        else: local_rel=conn.execute("INSERT INTO couple_relationships(user_a_id,user_b_id,requested_by,status,responded_at,cloud_id,cloud_status,cloud_ended_at,cloud_grace_ends_at) VALUES(?,?,?,?,?,?,?,?,?)",
                                     (a,b,requested or a,status,cloud_row.get("responded_at"),cloud_row["id"],cloud_status,ended_at,grace_ends)).lastrowid
    conn.commit();conn.close();return local_rel


def mirror_cloud_love_space(cloud_space,local_relationship_id,member_local_ids):
    conn=get_conn();row=conn.execute("SELECT id FROM love_spaces WHERE cloud_id=?",(cloud_space["id"],)).fetchone()
    if row: local_space=row["id"]
    else:
        existing=conn.execute("SELECT id FROM love_spaces WHERE couple_relationship_id=?",(local_relationship_id,)).fetchone()
        if existing: local_space=existing["id"];conn.execute("UPDATE love_spaces SET cloud_id=? WHERE id=?",(cloud_space["id"],local_space))
        else: local_space=conn.execute("INSERT INTO love_spaces(couple_relationship_id,cloud_id) VALUES(?,?)",(local_relationship_id,cloud_space["id"])).lastrowid
    conn.executemany("INSERT OR IGNORE INTO love_space_members(love_space_id,user_id) VALUES(?,?)",[(local_space,uid) for uid in member_local_ids])
    if len(member_local_ids)>=2:
        bind_unbound_shared_photos(local_space,member_local_ids[0],member_local_ids[1])
    conn.commit();conn.close();return local_space


def update_love_space_photo_meta(user_id, photo_id, caption=None, photo_date=None, visibility=None):
    """Edit foto milik sendiri: caption, tanggal, dan/atau visibility."""
    conn = get_conn()
    row = conn.execute("SELECT * FROM love_space_photos WHERE id=? AND owner_user_id=?", (photo_id, user_id)).fetchone()
    if not row:
        conn.close(); return {"ok": False, "code": "forbidden"}
    cap = caption if caption is not None else row["caption"]
    pd = photo_date if photo_date is not None else row["photo_date"]
    conn.close()
    if visibility is not None and visibility != row["visibility"]:
        r = update_love_space_photo_visibility(user_id, photo_id, visibility)
        if not r.get("ok"):
            return r
    conn = get_conn()
    conn.execute("UPDATE love_space_photos SET caption=?, photo_date=? WHERE id=?", (cap, pd, photo_id))
    conn.commit(); conn.close()
    return {"ok": True}


def update_love_space_photo_visibility(user_id, photo_id, visibility):
    """Switch privat↔shared milik sendiri; boleh kapan pun (tak perlu couple accepted).
    Bila shared dan belum ada space, foto di-bind otomatis begitu couple terbentuk."""
    if visibility not in ("private", "shared"):
        return {"ok": False, "code": "invalid"}
    conn = get_conn()
    row = conn.execute("SELECT * FROM love_space_photos WHERE id=? AND owner_user_id=?", (photo_id, user_id)).fetchone()
    if not row:
        conn.close(); return {"ok": False, "code": "forbidden"}
    space_id = row["love_space_id"]
    if visibility == "shared" and not space_id:
        rel = get_active_couple_relationship(user_id)
        if rel and rel.get("love_space_id"):
            space_id = rel["love_space_id"]
    pending = "pending" if (row["cloud_id"] and get_cloud_user_link(user_id)) else None
    conn.execute("UPDATE love_space_photos SET visibility=?, love_space_id=?, sync_status=COALESCE(?, sync_status) WHERE id=?",
                 (visibility, space_id, pending, photo_id))
    conn.commit(); conn.close()
    return {"ok": True}


def bind_unbound_shared_photos(love_space_id, user_a, user_b):
    """Saat couple/space terbentuk, ikat foto shared yang menunggu pasangan."""
    conn = get_conn()
    conn.execute("""UPDATE love_space_photos SET love_space_id=? WHERE visibility='shared'
                    AND love_space_id IS NULL AND owner_user_id IN (?,?)""",
                 (love_space_id, user_a, user_b))
    conn.commit(); conn.close()


def get_love_photo_owner(local_photo_id):
    conn=get_conn();row=conn.execute("SELECT owner_user_id FROM love_space_photos WHERE id=?",(local_photo_id,)).fetchone();conn.close();return row["owner_user_id"] if row else None


def mark_love_photo_synced(local_photo_id,cloud_id,storage_path):
    conn=get_conn();conn.execute("UPDATE love_space_photos SET cloud_id=?,cloud_storage_path=?,sync_status='synced' WHERE id=?",
                                 (cloud_id,storage_path,local_photo_id));conn.commit();conn.close()


def cache_cloud_profile_photo(local_user_id,image_data,mime_type,width,height):
    ok,code=_validate_stored_image(image_data,mime_type,width,height,PROFILE_PHOTO_MAX_BYTES)
    if not ok:return {"ok":False,"code":code}
    blob=bytes(image_data);conn=get_conn();conn.execute("""INSERT INTO user_profile_photos
        (user_id,image_data,mime_type,width,height,size_bytes,updated_at) VALUES(?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(user_id) DO UPDATE SET image_data=excluded.image_data,mime_type=excluded.mime_type,
        width=excluded.width,height=excluded.height,size_bytes=excluded.size_bytes,updated_at=datetime('now')""",
        (local_user_id,blob,mime_type,width,height,len(blob)));conn.commit();conn.close();return {"ok":True}


def cache_cloud_gallery_photo(cloud_row,image_data,mime_type,width,height):
    uploader=get_local_user_id_for_cloud(cloud_row.get("uploader_id"));
    if not uploader:return {"ok":False,"code":"unknown_uploader"}
    ok,code=_validate_stored_image(image_data,mime_type,width,height,LOVE_PHOTO_MAX_BYTES)
    if not ok:return {"ok":False,"code":code}
    conn=get_conn();space=None
    if cloud_row.get("love_space_id"):
        row=conn.execute("SELECT id FROM love_spaces WHERE cloud_id=?",(cloud_row["love_space_id"],)).fetchone();space=row["id"] if row else None
    existing=conn.execute("SELECT id FROM love_space_photos WHERE cloud_id=?",(cloud_row["id"],)).fetchone();blob=bytes(image_data)
    values=(space,uploader,cloud_row.get("visibility","shared"),blob,mime_type,width,height,len(blob),
            cloud_row.get("caption") or "",cloud_row.get("photo_date"),cloud_row.get("id"),cloud_row.get("storage_path"))
    if existing:
        conn.execute("""UPDATE love_space_photos SET love_space_id=?,owner_user_id=?,visibility=?,image_data=?,mime_type=?,
            width=?,height=?,size_bytes=?,caption=?,photo_date=?,cloud_id=?,cloud_storage_path=?,sync_status='synced' WHERE id=?""",
            (*values,existing["id"]))
    else:
        conn.execute("""INSERT INTO love_space_photos(love_space_id,owner_user_id,visibility,image_data,mime_type,width,height,
            size_bytes,caption,photo_date,cloud_id,cloud_storage_path,sync_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'synced')""",values)
    conn.commit();conn.close();return {"ok":True}


# ===========================================================================================================================#
# ============================================================
# SUPPLIES — personal inventory / stock tracker (offline-first)
# ============================================================
def get_supplies_items(user_id, category=None, search=None):
    conn = get_conn()
    q = "SELECT * FROM supplies_items WHERE user_id=?"
    args = [user_id]
    if category:
        q += " AND category=?"; args.append(category)
    if search:
        q += " AND lower(name) LIKE ?"; args.append(f"%{str(search).lower()}%")
    q += " ORDER BY category COLLATE NOCASE, name COLLATE NOCASE"
    rows = conn.execute(q, args).fetchall(); conn.close()
    return [dict(r) for r in rows]


def get_supplies_categories(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT DISTINCT category FROM supplies_items WHERE user_id=? AND category<>'' ORDER BY category COLLATE NOCASE", (user_id,)).fetchall()
    conn.close()
    return [r["category"] for r in rows]


def add_supply_item(user_id, name, category="", unit="pcs", stock=0, min_stock=0, price=0, location="", notes="", economy_category=""):
    if not (name or "").strip():
        return {"ok": False, "code": "name"}
    conn = get_conn()
    cur = conn.execute("""INSERT INTO supplies_items(user_id,name,category,unit,stock,min_stock,price,location,notes,economy_category)
                          VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (user_id, name.strip(), category or "", unit or "pcs", stock or 0, min_stock or 0, price or 0, location or "", notes or "", economy_category or ""))
    iid = cur.lastrowid
    if stock:
        conn.execute("INSERT INTO supplies_tx(user_id,item_id,kind,qty,note) VALUES(?,?,?,?,?)", (user_id, iid, "adjust", stock, "initial"))
    conn.commit(); conn.close()
    return {"ok": True, "id": iid}


def update_supply_item(user_id, item_id, **kw):
    allowed = {"name", "category", "unit", "stock", "min_stock", "price", "location", "notes", "economy_category"}
    sets = [f"{k}=?" for k in kw if k in allowed]
    if not sets:
        return {"ok": False, "code": "noop"}
    sets.append("updated_at=datetime('now')")
    args = [kw[k] for k in kw if k in allowed]
    conn = get_conn()
    cur = conn.execute(f"UPDATE supplies_items SET {','.join(sets)} WHERE id=? AND user_id=?", (*args, item_id, user_id))
    conn.commit(); ok = cur.rowcount; conn.close()
    return {"ok": bool(ok)}


def delete_supply_item(user_id, item_id):
    conn = get_conn()
    conn.execute("DELETE FROM supplies_tx WHERE item_id=? AND user_id=?", (item_id, user_id))
    cur = conn.execute("DELETE FROM supplies_items WHERE id=? AND user_id=?", (item_id, user_id))
    conn.commit(); ok = cur.rowcount; conn.close()
    return {"ok": bool(ok)}


def record_supply_tx(user_id, item_id, kind, qty, note=""):
    try:
        qty = float(qty)
    except (TypeError, ValueError):
        return {"ok": False, "code": "qty"}
    if kind in ("in", "out") and qty <= 0:
        return {"ok": False, "code": "qty"}
    conn = get_conn()
    item = conn.execute("SELECT * FROM supplies_items WHERE id=? AND user_id=?", (item_id, user_id)).fetchone()
    if not item:
        conn.close(); return {"ok": False, "code": "item"}
    stock = float(item["stock"] or 0)
    if kind == "in":
        delta = qty
    elif kind == "out":
        if qty > stock:
            conn.close(); return {"ok": False, "code": "insufficient"}
        delta = -qty
    else:  # adjust: qty = stok absolut baru
        delta = qty - stock
    conn.execute("UPDATE supplies_items SET stock=?, updated_at=datetime('now') WHERE id=?", (stock + delta, item_id))
    conn.execute("INSERT INTO supplies_tx(user_id,item_id,kind,qty,note) VALUES(?,?,?,?,?)", (user_id, item_id, kind, delta, note or ""))
    conn.commit(); conn.close()
    return {"ok": True, "stock": stock + delta}


def get_supplies_tx(user_id, item_id=None, limit=100):
    conn = get_conn()
    if item_id:
        rows = conn.execute("SELECT * FROM supplies_tx WHERE user_id=? AND item_id=? ORDER BY created_at DESC LIMIT ?", (user_id, item_id, limit)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM supplies_tx WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def supplies_stats(user_id):
    conn = get_conn()
    total = conn.execute("SELECT COUNT(*) c, COALESCE(SUM(stock*price),0) v, SUM(CASE WHEN stock<=min_stock THEN 1 ELSE 0 END) l FROM supplies_items WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return {"items": total["c"], "value": total["v"], "low": total["l"]}


# ============================================================
# COUPLE TRACKING, BLEND PLAYLIST & MUSIC HISTORY
# ============================================================
def log_music_play(user_id, path, title="", artist=""):
    conn = get_conn()
    conn.execute("INSERT INTO music_play_history(user_id,path,title,artist) VALUES(?,?,?,?)",
                 (user_id, path, title or "", artist or ""))
    conn.execute("""DELETE FROM music_play_history WHERE user_id=? AND id NOT IN
                    (SELECT id FROM music_play_history WHERE user_id=? ORDER BY id DESC LIMIT 500)""",
                 (user_id, user_id))
    conn.commit(); conn.close()


def get_music_play_history(user_id, limit=20):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM music_play_history WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_couple_partners_map():
    """Map user_id -> (partner_id, partner_display_name) untuk couple accepted."""
    conn = get_conn()
    rows = conn.execute("""SELECT cr.user_a_id a, cr.user_b_id b,
                                  ua.display_name na, ua.username uan, ub.display_name nb, ub.username ubn
                           FROM couple_relationships cr
                           JOIN users ua ON ua.id=cr.user_a_id JOIN users ub ON ub.id=cr.user_b_id
                           WHERE cr.status='accepted'""").fetchall()
    conn.close()
    m = {}
    for r in rows:
        m[r["a"]] = (r["b"], (r["na"] or r["uan"] or ""))
        m[r["b"]] = (r["a"], (r["nb"] or r["ubn"] or ""))
    return m


def _blend_score_tracks(a, b, limit=30):
    """Skor lagu couple 30 hari: frekuensi*2 + bonus recency; maks 30 lagu."""
    conn = get_conn()
    rows = conn.execute("""SELECT path, COUNT(*) c, MAX(played_at) last FROM music_play_history
                           WHERE user_id IN (?,?) AND played_at>=datetime('now','-30 days')
                           GROUP BY path""", (a, b)).fetchall()
    conn.close()
    scored = []
    for r in rows:
        try:
            age = (datetime.now() - datetime.fromisoformat(r["last"])).total_seconds() / 86400.0
        except (TypeError, ValueError):
            age = 30
        scored.append((r["c"] * 2 + max(0.0, 7 - age), r["path"]))
    scored.sort(key=lambda p: (-p[0], p[1]))
    return [p for _s, p in scored[:limit]]


def save_cloud_inventory(user_id, rows):
    """Cache lokal inventori cloud (hasil pull sync)."""
    conn = get_conn()
    conn.execute("DELETE FROM cloud_inventory_cache WHERE user_id=?", (user_id,))
    for r in rows or []:
        conn.execute("INSERT INTO cloud_inventory_cache(user_id,item_key,qty,equipped,enchant_level,updated_at) VALUES(?,?,?,?,?,datetime('now'))",
                     (user_id, r.get("item_key"), int(r.get("qty") or 0), 1 if r.get("equipped") else 0, int(r.get("enchant_level") or 0)))
    conn.commit(); conn.close()


def get_cloud_inventory_cache(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM cloud_inventory_cache WHERE user_id=? ORDER BY item_key", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def save_cloud_pets(user_id, payload):
    """M09a: cache lokal koleksi pet cloud (hasil fetch_cloud_pets)."""
    payload = payload or {}
    conn = get_conn()
    conn.execute("DELETE FROM cloud_pets_cache WHERE user_id=?", (user_id,))
    for r in payload.get("pets") or []:
        conn.execute("INSERT INTO cloud_pets_cache(user_id,pet_key,level,exp,hunger,happiness,is_active,updated_at) VALUES(?,?,?,?,?,?,?,datetime('now'))",
                     (user_id, r.get("pet_key"), int(r.get("level") or 1), int(r.get("exp") or 0),
                      int(r.get("hunger") or 100), int(r.get("happiness") or 50), 1 if r.get("is_active") else 0))
    state = payload.get("spin_state") or {}
    conn.execute("""INSERT INTO cloud_pet_spin_state_cache(user_id,spins_total,since_epic,since_legendary,updated_at)
                    VALUES(?,?,?,?,datetime('now'))
                    ON CONFLICT(user_id) DO UPDATE SET spins_total=excluded.spins_total,
                        since_epic=excluded.since_epic, since_legendary=excluded.since_legendary,
                        updated_at=datetime('now')""",
                 (user_id, int(state.get("spins_total") or 0), int(state.get("since_epic") or 0),
                  int(state.get("since_legendary") or 0)))
    conn.commit(); conn.close()


def get_cloud_pets_cache(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM cloud_pets_cache WHERE user_id=? ORDER BY pet_key", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_cloud_pet_spin_state_cache(user_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM cloud_pet_spin_state_cache WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return {"spins_total": 0, "since_epic": 0, "since_legendary": 0}
    return {"spins_total": int(row["spins_total"] or 0),
            "since_epic": int(row["since_epic"] or 0),
            "since_legendary": int(row["since_legendary"] or 0)}


def save_cloud_talents(user_id, payload):
    """M09b: cache lokal daftar talent cloud (hasil fetch_cloud_talents)."""
    payload = payload or {}
    conn = get_conn()
    conn.execute("DELETE FROM cloud_talents_cache WHERE user_id=?", (user_id,))
    for key in payload.get("talents") or []:
        conn.execute("INSERT OR IGNORE INTO cloud_talents_cache(user_id,talent_key) VALUES(?,?)",
                     (user_id, key))
    conn.commit(); conn.close()


def get_cloud_talents_cache(user_id):
    conn = get_conn()
    rows = conn.execute("SELECT talent_key FROM cloud_talents_cache WHERE user_id=? ORDER BY talent_key", (user_id,)).fetchall()
    conn.close()
    return [r["talent_key"] for r in rows]


def apply_cloud_talents(user_id, payload):
    """D08 talent state is desktop-local; old cloud snapshots cannot restore it."""
    return {"ok": False, "code": "talents_local_only", "applied": 0}


def apply_cloud_spin_result(user_id, result, payload=None):
    """M09a: terapkan hasil spin SERVER ke tabel lokal yang dibaca UI.

    Client TIDAK mengundi apa pun di sini: pet, rank, dan EXP duplikat sudah
    diputuskan RPC `spin_pet_cloud`. Fungsi ini hanya mencerminkan keputusan
    itu ke `user_pets`/`pet_spin_state` lokal (nilai absolut dari
    `fetch_cloud_pets` bila tersedia, jadi penerapan ulang hasil yang sama
    tidak menggandakan apa pun) dan memotong gold lokal sebagai cermin
    dompet cloud — sekali per spin segar, tidak pada putar-ulang idempoten.
    """
    result = result or {}
    pet_id = result.get("pet_id")
    if not pet_id:
        return {"ok": False, "msg": "invalid_spin_result"}
    payload = payload or {}
    cloud_row = None
    for r in payload.get("pets") or []:
        if r.get("pet_key") == pet_id:
            cloud_row = r
            break
    is_new = bool(result.get("is_new"))
    replay = bool(result.get("replay"))
    conn = get_conn()
    try:
        owned = conn.execute(
            "SELECT id FROM user_pets WHERE user_id=? AND pet_id=?", (user_id, pet_id)
        ).fetchone()
        if owned:
            if cloud_row:
                conn.execute(
                    "UPDATE user_pets SET level=?, exp=?, hunger=?, happiness=? WHERE id=?",
                    (int(cloud_row.get("level") or 1), int(cloud_row.get("exp") or 0),
                     int(cloud_row.get("hunger") or 100), int(cloud_row.get("happiness") or 50),
                     owned["id"]))
            elif int(result.get("dupe_exp") or 0):
                add_pet_exp(conn, owned["id"], int(result["dupe_exp"]))
        else:
            conn.execute(
                "INSERT INTO user_pets(user_id, pet_id, hunger, happiness, level, exp) VALUES(?,?,?,?,?,?)",
                (user_id, pet_id,
                 int((cloud_row or {}).get("hunger") or 100),
                 int((cloud_row or {}).get("happiness") or 50),
                 int((cloud_row or {}).get("level") or 1),
                 int((cloud_row or {}).get("exp") or 0)))
        state = payload.get("spin_state") or {}
        if state or result.get("spins_total") is not None:
            conn.execute("""INSERT INTO pet_spin_state(user_id, spins_total, since_epic, since_legendary)
                            VALUES(?,?,?,?)
                            ON CONFLICT(user_id) DO UPDATE SET spins_total=excluded.spins_total,
                                since_epic=excluded.since_epic, since_legendary=excluded.since_legendary""",
                         (user_id,
                          int(state.get("spins_total", result.get("spins_total") or 0)),
                          int(state.get("since_epic", result.get("since_epic") or 0)),
                          int(state.get("since_legendary", result.get("since_legendary") or 0))))
        if not replay:
            # Cermin potongan dompet cloud; MAX(0,...) karena saldo lokal
            # adalah cermin, bukan otoritas (server sudah memotong persis).
            conn.execute("UPDATE users SET gold=MAX(0, gold-?) WHERE id=?",
                         (int(result.get("cost") or SPIN_COST), user_id))
        conn.commit()
    finally:
        conn.close()
    if is_new and not replay:
        check_achievements(user_id, "pet_adopt", 1)
        recalculate_all_buffs(user_id)
    return {"ok": True, "pet_id": pet_id, "is_new": is_new}


def _queue_cloud_econ(user_id, entity, operation, payload):
    """Antre aksi ekonomi lokal ke cloud (idempoten via key uuid)."""
    if not get_cloud_user_link(user_id):
        return
    payload = dict(payload)
    payload.setdefault("idempotency_key", str(uuid.uuid4()))
    # Separate boss victories must not coalesce into one pending queue row.
    entity_id = (str(payload["reward_id"]) if entity == "boss_reward" and payload.get("reward_id") is not None
                 else payload.get("item_key") or payload.get("recipe_key") or payload.get("talent_key") or payload.get("boss_key") or "")
    enqueue_sync(user_id, entity, entity_id, operation, payload)


def get_blend_playlist_for_user(user_id):
    rel = get_active_couple_relationship(user_id)
    if not rel:
        return None
    owner = min(rel["user_a_id"], rel["user_b_id"])
    conn = get_conn()
    row = conn.execute("SELECT * FROM playlists WHERE user_id=? AND is_blend=1", (owner,)).fetchone()
    conn.close()
    return dict(row) if row else None


def ensure_blend_playlist(user_id):
    """Buat/refresh blend playlist couple (maks 30 lagu, ganti harian)."""
    rel = get_active_couple_relationship(user_id)
    if not rel:
        return None
    a, b = rel["user_a_id"], rel["user_b_id"]
    owner = min(a, b)
    today = date.today().isoformat()
    conn = get_conn()
    row = conn.execute("SELECT * FROM playlists WHERE user_id=? AND is_blend=1", (owner,)).fetchone()
    if row is None:
        pid = conn.execute("INSERT INTO playlists(user_id,name,tracks,is_favorite,is_blend,updated_at) VALUES(?,?,?,0,1,?)",
                           (owner, tr_db(user_id=owner, key="blend_default_name"), "[]", datetime.now().isoformat())).lastrowid
    else:
        pid = row["id"]
        if (row["updated_at"] or "")[:10] == today and (row["tracks"] or "[]") not in ("[]", "", None):
            conn.close()
            return dict(row)
    tracks = _blend_score_tracks(a, b)
    conn.execute("UPDATE playlists SET tracks=?, updated_at=? WHERE id=?",
                 (json.dumps(tracks), datetime.now().isoformat(), pid))
    conn.commit()
    row = conn.execute("SELECT * FROM playlists WHERE id=?", (pid,)).fetchone()
    conn.close()
    return dict(row) if row else None


def rename_blend_playlist(user_id, playlist_id, new_name):
    """Kedua pasangan boleh mengganti nama blend."""
    rel = get_active_couple_relationship(user_id)
    if not rel:
        return {"ok": False}
    owner = min(rel["user_a_id"], rel["user_b_id"])
    conn = get_conn()
    cur = conn.execute("UPDATE playlists SET name=? WHERE id=? AND user_id=? AND is_blend=1", (new_name, playlist_id, owner))
    conn.commit(); ok = cur.rowcount; conn.close()
    return {"ok": bool(ok)}


# ══════════════════════════════════════════════════════════════════════════════
#  LEARNING — UKURAN FONT CHAT & STUDIO (per user)
# ══════════════════════════════════════════════════════════════════════════════

def get_learning_font_sizes(user_id):
    u = get_user(user_id) or {}
    try:
        chat = int(u.get("learning_chat_font") or 13)
    except (TypeError, ValueError):
        chat = 13
    try:
        studio = int(u.get("learning_studio_font") or 14)
    except (TypeError, ValueError):
        studio = 14
    return {"chat": max(10, min(30, chat)), "studio": max(10, min(30, studio))}


def set_learning_font_sizes(user_id, chat=None, studio=None):
    kw = {}
    if chat is not None:
        try:
            kw["learning_chat_font"] = max(10, min(30, int(chat)))
        except (TypeError, ValueError):
            pass
    if studio is not None:
        try:
            kw["learning_studio_font"] = max(10, min(30, int(studio)))
        except (TypeError, ValueError):
            pass
    if kw:
        update_user(user_id, **kw)
    return True


# ══════════════════════════════════════════════════════════════════════════════
#  LOVE SPACE GALLERY — ALBUM (pribadi & bersama pasangan, seperti galeri HP)
# ══════════════════════════════════════════════════════════════════════════════

def _love_album_accessible(user_id, album_row):
    if not album_row:
        return False
    if int(album_row["user_id"]) == int(user_id):
        return True
    if album_row.get("scope") == "shared":
        return int(user_id) in _love_scope_user_ids(user_id)
    return False


def create_love_album(user_id, name, scope="personal"):
    name = (name or "").strip()
    if not name:
        return {"ok": False, "code": "name"}
    scope = scope if scope in ("personal", "shared") else "personal"
    conn = get_conn()
    cur = conn.execute("INSERT INTO love_albums(user_id,name,scope) VALUES(?,?,?)", (user_id, name, scope))
    conn.commit(); aid = cur.lastrowid; conn.close()
    return {"ok": True, "id": aid}


def get_love_albums(user_id):
    scope_ids = _love_scope_user_ids(user_id)
    conn = get_conn()
    q = "SELECT * FROM love_albums WHERE (user_id=? AND scope='personal')"
    args = [int(user_id)]
    if len(scope_ids) > 1:
        q += " OR (scope='shared' AND user_id IN (%s))" % ",".join("?" * len(scope_ids))
        args += [int(i) for i in scope_ids]
    q += " ORDER BY scope DESC, name COLLATE NOCASE"
    rows = conn.execute(q, args).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_love_album(album_id):
    conn = get_conn()
    row = conn.execute("SELECT * FROM love_albums WHERE id=?", (album_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def rename_love_album(user_id, album_id, name):
    name = (name or "").strip()
    if not name:
        return {"ok": False, "code": "name"}
    album = get_love_album(album_id)
    if not _love_album_accessible(user_id, album):
        return {"ok": False, "code": "forbidden"}
    conn = get_conn()
    conn.execute("UPDATE love_albums SET name=?, updated_at=datetime('now') WHERE id=?", (name, album_id))
    conn.commit(); conn.close()
    return {"ok": True}


def delete_love_album(user_id, album_id):
    album = get_love_album(album_id)
    if not _love_album_accessible(user_id, album):
        return {"ok": False, "code": "forbidden"}
    conn = get_conn()
    conn.execute("DELETE FROM love_album_items WHERE album_id=?", (album_id,))
    cur = conn.execute("DELETE FROM love_albums WHERE id=?", (album_id,))
    conn.commit(); ok = cur.rowcount; conn.close()
    return {"ok": bool(ok)}


def _love_photo_visible_to(user_id, photo_id):
    return get_love_space_photo(user_id, photo_id)


def add_photo_to_love_album(user_id, album_id, photo_id):
    if not _love_album_accessible(user_id, get_love_album(album_id)):
        return {"ok": False, "code": "album"}
    if not _love_photo_visible_to(user_id, photo_id):
        return {"ok": False, "code": "photo"}
    conn = get_conn()
    conn.execute("INSERT OR IGNORE INTO love_album_items(album_id,photo_id) VALUES(?,?)", (album_id, photo_id))
    conn.commit(); conn.close()
    return {"ok": True}


def remove_photo_from_love_album(user_id, album_id, photo_id):
    if not _love_album_accessible(user_id, get_love_album(album_id)):
        return {"ok": False, "code": "album"}
    conn = get_conn()
    conn.execute("DELETE FROM love_album_items WHERE album_id=? AND photo_id=?", (album_id, photo_id))
    conn.commit(); conn.close()
    return {"ok": True}


def move_photo_to_love_album(user_id, source_album_id, target_album_id, photo_id):
    """source_album_id 0/None = dari 'Semua foto' (hanya salin)."""
    if source_album_id == target_album_id:
        return {"ok": True}
    if not _love_album_accessible(user_id, get_love_album(target_album_id)):
        return {"ok": False, "code": "album"}
    if source_album_id and not _love_album_accessible(user_id, get_love_album(source_album_id)):
        return {"ok": False, "code": "album"}
    if not _love_photo_visible_to(user_id, photo_id):
        return {"ok": False, "code": "photo"}
    conn = get_conn()
    if source_album_id:
        conn.execute("DELETE FROM love_album_items WHERE album_id=? AND photo_id=?", (source_album_id, photo_id))
    conn.execute("INSERT OR IGNORE INTO love_album_items(album_id,photo_id) VALUES(?,?)", (target_album_id, photo_id))
    conn.commit(); conn.close()
    return {"ok": True}


def set_love_album_cover(user_id, album_id, photo_id):
    """A11: jadikan sebuah foto sebagai sampul album (0/kosong = hapus sampul).

    Bila foto belum ada di album, foto otomatis dimasukkan — aksi "jadikan sampul"
    dari grid galeri tidak boleh gagal hanya karena urutan klik.
    """
    album = get_love_album(album_id)
    if not _love_album_accessible(user_id, album):
        return {"ok": False, "code": "album"}
    try:
        pid = int(photo_id) if photo_id not in (None, "", 0, "0") else 0
    except (TypeError, ValueError):
        pid = 0
    if not pid:
        conn = get_conn()
        conn.execute("UPDATE love_albums SET cover_photo_id=0, updated_at=datetime('now') WHERE id=?",
                     (album_id,))
        conn.commit(); conn.close()
        return {"ok": True, "album_id": int(album_id), "photo_id": 0, "added": False}
    if not _love_photo_visible_to(user_id, pid):
        return {"ok": False, "code": "photo"}
    conn = get_conn()
    has = conn.execute("SELECT 1 FROM love_album_items WHERE album_id=? AND photo_id=?",
                       (album_id, pid)).fetchone()
    if not has:
        conn.execute("INSERT OR IGNORE INTO love_album_items(album_id,photo_id) VALUES(?,?)",
                     (album_id, pid))
    conn.execute("UPDATE love_albums SET cover_photo_id=?, updated_at=datetime('now') WHERE id=?",
                 (pid, album_id))
    conn.commit(); conn.close()
    return {"ok": True, "album_id": int(album_id), "photo_id": pid, "added": not bool(has)}


def bulk_love_photos(user_id, photo_ids, action, album_id=None, visibility=None):
    """A11: aksi massal galeri dalam SATU panggilan (hapus / visibilitas / pindah album).

    Aturan aman: hanya foto milik user sendiri yang boleh dihapus / diubah
    visibilitasnya (foto pasangan tidak bisa disentuh); pemindahan album cukup foto
    yang terlihat oleh user. Tiap id yang gagal dilaporkan di `failed`.
    """
    ids = []
    for raw in (photo_ids or []):
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {"ok": False, "code": "no_photos"}
    if action not in ("delete", "visibility", "move"):
        return {"ok": False, "code": "bad_action"}

    affected, failed = 0, []
    if action == "move":
        try:
            target = int(album_id) if album_id not in (None, "", 0, "0") else 0
        except (TypeError, ValueError):
            target = 0
        if not target or not _love_album_accessible(user_id, get_love_album(target)):
            return {"ok": False, "code": "album"}
        for pid in ids:
            if not _love_photo_visible_to(user_id, pid):
                failed.append(pid); continue
            res = move_photo_to_love_album(user_id, None, target, pid)
            if res.get("ok"):
                affected += 1
            else:
                failed.append(pid)
    elif action == "visibility":
        if visibility not in ("private", "shared"):
            return {"ok": False, "code": "invalid"}
        for pid in ids:
            res = update_love_space_photo_visibility(user_id, pid, visibility)
            if res.get("ok"):
                affected += 1
            else:
                failed.append(pid)
    else:  # delete
        for pid in ids:
            res = delete_love_space_photo(user_id, pid)
            if res.get("ok"):
                affected += 1
            else:
                failed.append(pid)
    return {"ok": True, "action": action, "affected": affected,
            "failed": failed, "requested": len(ids)}


def get_love_album_photos(user_id, album_id):
    conn = get_conn()
    ids = [r[0] for r in conn.execute("SELECT photo_id FROM love_album_items WHERE album_id=?", (album_id,)).fetchall()]
    conn.close()
    photos = get_love_space_photos(user_id, 1000)
    by_id = {p["id"]: p for p in photos}
    return [by_id[i] for i in ids if i in by_id]


def get_love_album_photo_ids(user_id, album_id):
    """ID foto milik album (tanpa memuat blob) — untuk listing cepat."""
    conn = get_conn()
    rows = conn.execute("SELECT photo_id FROM love_album_items WHERE album_id=?", (album_id,)).fetchall()
    conn.close()
    return [r[0] for r in rows]


def get_photo_album_ids(user_id, photo_id):
    conn = get_conn()
    rows = conn.execute("SELECT album_id FROM love_album_items WHERE photo_id=?", (photo_id,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        album = get_love_album(r[0])
        if _love_album_accessible(user_id, album):
            out.append(album["id"])
    return out


# ══════════════════════════════════════════════════════════════════════════════
#  SUPPLIES — INTEGRASI FULL-LINK DENGAN ECONOMY
# ══════════════════════════════════════════════════════════════════════════════

def get_low_stock_supplies(user_id, limit=50):
    conn = get_conn()
    rows = conn.execute("""SELECT * FROM supplies_items
        WHERE user_id=? AND min_stock>0 AND stock<=min_stock
        ORDER BY stock ASC LIMIT ?""", (user_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def supplies_stats_by_category(user_id):
    conn = get_conn()
    rows = conn.execute("""SELECT category, COUNT(*) AS items, COALESCE(SUM(stock*price),0) AS value,
        SUM(CASE WHEN stock<=min_stock AND min_stock>0 THEN 1 ELSE 0 END) AS low
        FROM supplies_items WHERE user_id=? GROUP BY category ORDER BY category COLLATE NOCASE""", (user_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_supplies_expense(user_id, item_name, amount, category="Supplies", date_str=None, notes=""):
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return {"ok": False, "code": "amount"}
    if amount <= 0:
        return {"ok": False, "code": "amount"}
    add_economy_item(user_id, item_name or "Supplies", "🛒", "expense", amount,
                     category or "Supplies", date_str or date.today().isoformat(), notes or "")
    return {"ok": True}


def record_supply_tx_with_economy(user_id, item_id, kind, qty, note="",
                                  log_economy=False, economy_amount=0, economy_category=""):
    result = record_supply_tx(user_id, item_id, kind, qty, note)
    if result.get("ok") and log_economy:
        try:
            amount = float(economy_amount or 0)
        except (TypeError, ValueError):
            amount = 0
        if amount > 0:
            conn = get_conn()
            item = conn.execute("SELECT * FROM supplies_items WHERE id=?", (item_id,)).fetchone()
            conn.close()
            item = dict(item) if item else {}
            name = item.get("name") or "Supplies"
            category = economy_category or item.get("economy_category") or "Supplies"
            add_economy_item(user_id, name, "🛒", "expense", amount,
                             category, date.today().isoformat(), note or "")
    return result


# ══════════════════════════════════════════════════════════════════════════════
#  TEMPLATE KARTU TUGAS — Dailies / Quests / SportTrack (gaya template Habits)
#  Struktur daily/todo: (id, en, icon, difficulty) · sport: (id, en, sport_type, icon, difficulty)
# ══════════════════════════════════════════════════════════════════════════════

DAILY_TEMPLATES = [
    {
        "key": "morning_routine_d", "icon": "🌅",
        "name": ("Rutinitas Pagi", "Morning Routine"),
        "desc": ("Dailies ringan untuk memulai hari dengan benar",
                 "Light dailies to start the day right"),
        "items": [
            ("Minum air setelah bangun", "Drink water after waking up", "💧", "easy"),
            ("Rapikan tempat tidur", "Make the bed", "🛏️", "easy"),
            ("Sarapan sehat", "Healthy breakfast", "🍳", "easy"),
            ("Olahraga ringan 15 menit", "15 minutes light exercise", "🏃", "medium"),
            ("Review agenda hari ini", "Review today's agenda", "📋", "easy"),
        ],
    },
    {
        "key": "work_daily", "icon": "💼",
        "name": ("Produktivitas Kerja", "Work Productivity"),
        "desc": ("Dailies untuk hari kerja yang fokus",
                 "Dailies for a focused workday"),
        "items": [
            ("Cek email penting", "Check important emails", "📧", "easy"),
            ("Selesaikan 1 tugas prioritas", "Finish 1 priority task", "🎯", "medium"),
            ("Rapikan meja kerja", "Tidy your desk", "🗂️", "easy"),
            ("Update progres ke tim", "Update progress to the team", "👥", "easy"),
            ("Tutup hari: review & rencana besok", "Wrap up: review & plan tomorrow", "🌙", "medium"),
        ],
    },
    {
        "key": "self_care_daily", "icon": "🌿",
        "name": ("Perawatan Diri", "Self Care"),
        "desc": ("Dailies untuk menjaga kesehatan fisik & mental",
                 "Dailies to keep body and mind healthy"),
        "items": [
            ("Meditasi 5 menit", "5 minutes of meditation", "🧘", "easy"),
            ("Jalan kaki 20 menit", "20-minute walk", "🚶", "easy"),
            ("Tidur sebelum jam 11", "Sleep before 11 PM", "💤", "hard"),
            ("Sikat gigi sebelum tidur", "Brush teeth before bed", "🦷", "easy"),
            ("Baca 10 halaman", "Read 10 pages", "📖", "medium"),
        ],
    },
    {
        "key": "study_daily", "icon": "🎓",
        "name": ("Belajar Harian", "Daily Study"),
        "desc": ("Dailies untuk kebiasaan belajar konsisten",
                 "Dailies for consistent study habits"),
        "items": [
            ("Belajar fokus 30 menit", "30 minutes focused study", "📖", "medium"),
            ("Catat 3 poin penting", "Note 3 key points", "✏️", "easy"),
            ("Kerjakan latihan soal", "Do practice exercises", "🧩", "medium"),
            ("Review catatan kemarin", "Review yesterday's notes", "🔁", "easy"),
        ],
    },
    {
        "key": "household_daily", "icon": "🏠",
        "name": ("Urusan Rumah", "Household"),
        "desc": ("Dailies agar rumah tetap rapi dan teratur",
                 "Dailies to keep the home tidy"),
        "items": [
            ("Cuci piring", "Wash the dishes", "🍽️", "easy"),
            ("Bersihkan kamar 10 menit", "10 minutes tidying your room", "🧹", "easy"),
            ("Siapkan makanan", "Prepare a meal", "🍲", "medium"),
            ("Buang sampah", "Take out the trash", "🗑️", "easy"),
        ],
    },
]

TODO_TEMPLATES = [
    {
        "key": "project_launch_t", "icon": "🚀",
        "name": ("Persiapan Proyek", "Project Prep"),
        "desc": ("Quest bertahap untuk meluncurkan proyek",
                 "Staged quests to launch a project"),
        "items": [
            ("Riset kebutuhan proyek", "Research project requirements", "🔍", "medium"),
            ("Buat rencana kerja", "Create a work plan", "📋", "medium"),
            ("Siapkan proposal", "Prepare the proposal", "📄", "hard"),
            ("Review dengan tim", "Review with the team", "👥", "medium"),
            ("Kirim hasil akhir", "Submit the final result", "📮", "hard"),
        ],
    },
    {
        "key": "event_planning_t", "icon": "🎉",
        "name": ("Rencana Acara", "Event Planning"),
        "desc": ("Quest untuk menyiapkan sebuah acara",
                 "Quests to organize an event"),
        "items": [
            ("Tentukan tema & tanggal", "Set theme & date", "📅", "easy"),
            ("Buat daftar tamu", "Make the guest list", "📝", "easy"),
            ("Pesan venue/catering", "Book venue/catering", "📞", "medium"),
            ("Sebar undangan", "Send invitations", "✉️", "medium"),
            ("Konfirmasi kehadiran", "Confirm attendance", "✅", "medium"),
        ],
    },
    {
        "key": "learning_goals_t", "icon": "🎓",
        "name": ("Target Belajar", "Learning Goals"),
        "desc": ("Quest untuk menuntaskan materi baru",
                 "Quests to master new material"),
        "items": [
            ("Pilih materi baru", "Pick new material", "📚", "easy"),
            ("Selesaikan modul 1", "Finish module 1", "📖", "hard"),
            ("Buat rangkuman", "Write a summary", "✏️", "medium"),
            ("Kerjakan ujian latihan", "Take a practice exam", "🧩", "hard"),
            ("Review & evaluasi", "Review & evaluate", "🔁", "medium"),
        ],
    },
    {
        "key": "house_move_t", "icon": "📦",
        "name": ("Pindahan Rumah", "Moving House"),
        "desc": ("Quest untuk pindahan yang tertata",
                 "Quests for an organized move"),
        "items": [
            ("Sortir barang", "Sort belongings", "🗃️", "medium"),
            ("Packing kardus", "Pack boxes", "📦", "medium"),
            ("Sewa transportasi", "Book transport", "🚚", "hard"),
            ("Update alamat", "Update your address", "🏠", "medium"),
            ("Unpack & tata rumah", "Unpack & arrange the home", "🛋️", "hard"),
        ],
    },
]

SPORT_TEMPLATES = [
    {
        "key": "running_starter_s", "icon": "🏃",
        "name": ("Mulai Lari", "Running Starter"),
        "desc": ("Aktivitas lari dari pemula ke rutin",
                 "Running activities from beginner to routine"),
        "items": [
            ("Lari pagi 30 menit", "30-minute morning run", "running", "🏃", "medium"),
            ("Interval lari 5x200m", "5x200m sprint intervals", "running", "⏱️", "hard"),
            ("Jalan cepat 20 menit", "20-minute brisk walk", "running", "🚶", "easy"),
            ("Lari sore 15 menit", "15-minute evening run", "running", "🌇", "easy"),
            ("Long run 5 km", "5 km long run", "running", "🛣️", "hard"),
        ],
    },
    {
        "key": "gym_strength_s", "icon": "🏋️",
        "name": ("Kekuatan Gym", "Gym Strength"),
        "desc": ("Jadwal latihan beban terstruktur",
                 "A structured weight-training schedule"),
        "items": [
            ("Push day", "Push day", "gym", "🏋️", "hard"),
            ("Pull day", "Pull day", "gym", "🏋️", "hard"),
            ("Leg day", "Leg day", "gym", "🦵", "hard"),
            ("Full body ringan", "Light full body", "gym", "💪", "medium"),
        ],
    },
    {
        "key": "cycling_week_s", "icon": "🚴",
        "name": ("Bersepeda", "Cycling"),
        "desc": ("Aktivitas bersepeda santai hingga menanjak",
                 "Cycling from casual to climbing"),
        "items": [
            ("Sepeda santai 10 km", "10 km easy ride", "cycling", "🚴", "easy"),
            ("Sepeda 20 km", "20 km ride", "cycling", "🚵", "medium"),
            ("Hill climb 5 km", "5 km hill climb", "cycling", "⛰️", "hard"),
        ],
    },
    {
        "key": "yoga_flow_s", "icon": "🧘",
        "name": ("Yoga & Kelenturan", "Yoga & Flexibility"),
        "desc": ("Rutin yoga untuk kelenturan dan ketenangan",
                 "Yoga routines for flexibility and calm"),
        "items": [
            ("Yoga pagi 15 menit", "15-minute morning yoga", "yoga", "🧘", "easy"),
            ("Peregangan sebelum tidur", "Bedtime stretching", "yoga", "🌙", "easy"),
            ("Vinyasa 30 menit", "30-minute vinyasa", "yoga", "🧘", "medium"),
        ],
    },
    {
        "key": "swim_casual_s", "icon": "🏊",
        "name": ("Renang", "Swimming"),
        "desc": ("Aktivitas renang teknik & daya tahan",
                 "Swimming for technique & endurance"),
        "items": [
            ("Renang 20 putaran", "Swim 20 laps", "swimming", "🏊", "medium"),
            ("Latihan napas & teknik", "Breathing & technique drill", "swimming", "💨", "easy"),
            ("Renang interval 10x50m", "10x50m intervals", "swimming", "⏱️", "hard"),
        ],
    },
]

TEMPLATE_BY_MODE = {
    "habit": HABIT_TEMPLATES,
    "daily": DAILY_TEMPLATES,
    "todo": TODO_TEMPLATES,
    "sport": SPORT_TEMPLATES,
}


def get_templates_by_mode(mode, lang="id"):
    templates = TEMPLATE_BY_MODE.get(mode) or HABIT_TEMPLATES
    out = []
    for t in templates:
        out.append({
            "key": t["key"], "icon": t["icon"],
            "name": t["name"][0] if lang == "id" else t["name"][1],
            "desc": t["desc"][0] if lang == "id" else t["desc"][1],
            "count": len(t["items"]),
        })
    return out


def apply_template_by_mode(user_id, mode, template_key):
    templates = TEMPLATE_BY_MODE.get(mode) or HABIT_TEMPLATES
    template = next((t for t in templates if t["key"] == template_key), None)
    if not template:
        return 0
    u = get_user(user_id)
    lang = u.get("language", "id")
    idx = 0 if lang == "id" else 1
    n = 0
    for item in template["items"]:
        if mode == "daily":
            add_daily(user_id, item[idx], item[2], item[3])
        elif mode == "todo":
            add_todo(user_id, item[idx], item[3], item[2])
        elif mode == "sport":
            add_sport_activity(user_id, item[idx], item[2], item[3], item[4])
        else:
            add_habit(user_id, item[idx], item[2], item[3])
        n += 1
    return n


if __name__ == "__main__":
    init_db()
    print("Database OK!")
