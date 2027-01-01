"""Windows opt-in scheduler for local agenda notifications (not tracker sync)."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

TASK_NAME = 'CraftLifeAgendaReminder'
APP_ID = 'CraftLife.Desktop.Reminders'
SHORTCUT_NAME = 'CraftLife Reminders.lnk'


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=25,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _worker_command():
    """Return task argv and Start-menu target, for frozen and source installations."""
    if getattr(sys, 'frozen', False):
        exe = str(Path(sys.executable).resolve())
        return [exe, '--d06-agenda-worker'], exe, ''
    python = Path(sys.executable).resolve()
    pythonw = python.with_name('pythonw.exe')
    if pythonw.exists():
        python = pythonw
    script = str(Path(__file__).resolve().with_name('MainPyQt6.py'))
    return [str(python), script, '--d06-agenda-worker'], str(python), subprocess.list2cmdline([script])


def _powershell(script):
    encoded = base64.b64encode(script.encode('utf-16le')).decode()
    return _run(['powershell.exe', '-NoProfile', '-NonInteractive', '-STA', '-EncodedCommand', encoded])


def register_notification_shortcut(target, arguments):
    """Register a per-user Start-menu shortcut with a stable AppUserModelID.

    Registration makes the desktop app eligible for Windows toast identity.
    Windows still controls notification policy, indexing and delivery.
    """
    payload = base64.b64encode(json.dumps({'target': target, 'arguments': arguments,
        'appid': APP_ID, 'name': SHORTCUT_NAME}, ensure_ascii=False).encode()).decode()
    script = r'''$ErrorActionPreference = 'Stop'
$d = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("PAYLOAD")) | ConvertFrom-Json
$dir = [Environment]::GetFolderPath('Programs')
if (!$dir) { throw 'Programs folder unavailable' }
$path = [IO.Path]::Combine($dir, [string]$d.name)
$w = New-Object -ComObject WScript.Shell
$link = $w.CreateShortcut($path)
$link.TargetPath = [string]$d.target
$link.Arguments = [string]$d.arguments
$link.Description = 'CraftLife notifications'
$link.Save()
$source = @"
using System;
using System.Runtime.InteropServices;
public static class CraftLifeShortcutIdentity {
  [StructLayout(LayoutKind.Sequential, Pack=4)] public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit, Size=24)] public struct PROPVARIANT {
    [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr value;
  }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPropertyStore {
    int GetCount(out uint count); int GetAt(uint i, out PROPERTYKEY key);
    int GetValue(ref PROPERTYKEY key, out PROPVARIANT value);
    [PreserveSig] int SetValue(ref PROPERTYKEY key, ref PROPVARIANT value);
    [PreserveSig] int Commit();
  }
  [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=true)]
  static extern int SHGetPropertyStoreFromParsingName(string path, IntPtr bind, uint flags, ref Guid iid, out IPropertyStore store);
  [DllImport("ole32.dll")] static extern int PropVariantClear(ref PROPVARIANT value);
  public static void Set(string path, string id) {
    Guid iid = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"); IPropertyStore store;
    Marshal.ThrowExceptionForHR(SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref iid, out store));
    PROPERTYKEY key = new PROPERTYKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
    PROPVARIANT value = new PROPVARIANT { vt = 31, value = Marshal.StringToCoTaskMemUni(id) };
    try { Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref value)); Marshal.ThrowExceptionForHR(store.Commit()); }
    finally { PropVariantClear(ref value); Marshal.ReleaseComObject(store); }
  }
}
"@
Add-Type -TypeDefinition $source
[CraftLifeShortcutIdentity]::Set($path, [string]$d.appid)
'''.replace('PAYLOAD', payload)
    return _powershell(script).returncode == 0


def remove_notification_shortcut():
    payload = base64.b64encode(SHORTCUT_NAME.encode()).decode()
    script = r'''$ErrorActionPreference = 'Stop'
$name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("PAYLOAD"))
$dir = [Environment]::GetFolderPath('Programs')
if (!$dir) { throw 'Programs folder unavailable' }
$path = [IO.Path]::Combine($dir, $name)
if ([IO.File]::Exists($path)) { [IO.File]::Delete($path) }
'''.replace('PAYLOAD', payload)
    return _powershell(script).returncode == 0


def scheduler_status():
    if sys.platform != 'win32':
        return {'available': False, 'enabled': False, 'code': 'unsupported'}
    try:
        r = _run(['schtasks', '/Query', '/TN', TASK_NAME])
        return {'available': True, 'enabled': r.returncode == 0,
                'code': 'enabled' if r.returncode == 0 else 'disabled'}
    except (OSError, subprocess.SubprocessError):
        return {'available': False, 'enabled': False, 'code': 'scheduler_unavailable'}


def configure_scheduler(enable):
    if sys.platform != 'win32':
        return {'ok': False, 'code': 'unsupported'}
    try:
        if not enable:
            _run(['schtasks', '/End', '/TN', TASK_NAME])
            result = _run(['schtasks', '/Delete', '/TN', TASK_NAME, '/F'])
            if result.returncode and scheduler_status()['enabled']:
                return {'ok': False, 'code': 'scheduler_error'}
            if not remove_notification_shortcut():
                return {'ok': False, 'code': 'shortcut_remove_failed', 'enabled': False}
            return {'ok': True, 'enabled': False}
        argv, target, shortcut_args = _worker_command()
        if not register_notification_shortcut(target, shortcut_args):
            return {'ok': False, 'code': 'notification_registration_failed'}
        # Only fixed program paths are passed; user text is never a shell command.
        command = subprocess.list2cmdline(argv)
        result = _run(['schtasks', '/Create', '/TN', TASK_NAME, '/TR', command,
                       '/SC', 'MINUTE', '/MO', '1', '/IT', '/F'])
        if result.returncode:
            return {'ok': False, 'code': 'scheduler_error'}
        started = _run(['schtasks', '/Run', '/TN', TASK_NAME])
        if started.returncode:
            return {'ok': False, 'code': 'scheduler_start_failed', 'enabled': True}
        return {'ok': True, 'enabled': True}
    except (OSError, subprocess.SubprocessError):
        return {'ok': False, 'code': 'scheduler_error'}


def notify_windows(title, description):
    # Encode data separately, not as PowerShell source; XML DOM performs escaping.
    payload = base64.b64encode(json.dumps({'title': title, 'body': description}, ensure_ascii=False).encode()).decode()
    script = r'''$ErrorActionPreference = 'Stop'
$d = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("PAYLOAD")) | ConvertFrom-Json
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast><visual><binding template="ToastGeneric"><text></text><text></text></binding></visual></toast>')
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode([string]$d.title)) > $null
$t.Item(1).AppendChild($x.CreateTextNode([string]$d.body)) > $null
$n = [Windows.UI.Notifications.ToastNotification]::new($x)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('CraftLife.Desktop.Reminders').Show($n)
'''.replace('PAYLOAD', payload)
    return _powershell(script).returncode == 0



def process_due(db_path, now=None, notifier=notify_windows):
    """Process due local items; serialize claim with edits and other workers.

    Wall-clock times follow the machine's current local zone. Expire items over
    24h late. The UI remains usable if delivery fails; a later pass retries.
    """
    now = now or datetime.now()
    conn = sqlite3.connect(db_path, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    sent = 0
    try:
        conn.execute('PRAGMA busy_timeout=5000')
        rows = conn.execute("""SELECT id FROM calendar_agenda_items WHERE reminder_enabled=1
            AND completed=0 AND local_time IS NOT NULL AND reminder_delivered_at IS NULL
            AND (agenda_date || ' ' || local_time) <= ? ORDER BY agenda_date,local_time,id""",
            (now.strftime('%Y-%m-%d %H:%M'),)).fetchall()
        for row in rows:
            conn.execute('BEGIN IMMEDIATE')
            item = conn.execute("""SELECT * FROM calendar_agenda_items WHERE id=? AND reminder_enabled=1
                AND completed=0 AND reminder_delivered_at IS NULL AND local_time IS NOT NULL
                AND (agenda_date || ' ' || local_time)<=?""", (row['id'], now.strftime('%Y-%m-%d %H:%M'))).fetchone()
            if not item:
                conn.execute('COMMIT'); continue
            when = datetime.strptime(item['agenda_date'] + ' ' + item['local_time'], '%Y-%m-%d %H:%M')
            if when < now - timedelta(hours=24):
                conn.execute("UPDATE calendar_agenda_items SET reminder_delivered_at='expired' WHERE id=?", (row['id'],))
                conn.execute('COMMIT'); continue
            try:
                delivered = notifier(item['title'], item['description'])
            except Exception:
                delivered = False
            if delivered:
                conn.execute('UPDATE calendar_agenda_items SET reminder_delivered_at=?, reminder_error=NULL WHERE id=?',
                             (now.isoformat(timespec='seconds'), row['id']))
                sent += 1
            else:
                conn.execute("UPDATE calendar_agenda_items SET reminder_error='delivery_failed' WHERE id=?", (row['id'],))
            conn.execute('COMMIT')
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.close()
    return sent


def run_worker(db_path):
    """One scheduler invocation. Windows starts this once per minute."""
    if sys.platform != 'win32':
        return 1
    try:
        process_due(db_path)
        process_standalone_reminders(db_path)
        return 0
    except Exception:
        return 1


def claim_standalone_reminders(db_path, user_id=None, now=None):
    """Lease currently due reminders across UI and OS-worker processes."""
    import uuid
    now = now or datetime.now()
    stamp = now.strftime('%Y-%m-%d %H:%M:%S')
    expiry = (now + timedelta(seconds=90)).strftime('%Y-%m-%d %H:%M:%S')
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN IMMEDIATE')
        where = '' if user_id is None else ' AND r.user_id=?'
        args = (stamp,) if user_id is None else (stamp, user_id)
        rows = conn.execute("""SELECT r.* FROM reminders r WHERE r.is_active=1 AND r.triggered=0
            AND REPLACE(r.reminder_datetime,'T',' ')<=?""" + where + ' ORDER BY r.reminder_datetime,r.id', args).fetchall()
        claimed = []
        for row in rows:
            lease = conn.execute('SELECT * FROM reminder_delivery_leases WHERE user_id=? AND reminder_id=?',
                                 (row['user_id'], row['id'])).fetchone()
            if lease and lease['occurrence'] == row['reminder_datetime'] and lease['expires_at'] > stamp:
                continue
            token = str(uuid.uuid4())
            conn.execute('''INSERT INTO reminder_delivery_leases(user_id,reminder_id,occurrence,token,expires_at)
                VALUES(?,?,?,?,?) ON CONFLICT(user_id,reminder_id) DO UPDATE SET
                occurrence=excluded.occurrence,token=excluded.token,expires_at=excluded.expires_at''',
                (row['user_id'], row['id'], row['reminder_datetime'], token, expiry))
            item = dict(row); item['lease_token'] = token; claimed.append(item)
        conn.execute('COMMIT')
        return claimed
    finally:
        if conn.in_transaction: conn.rollback()
        conn.close()


def renew_standalone_lease(db_path, user_id, reminder_id, token, now=None):
    now = now or datetime.now()
    expiry = (now + timedelta(seconds=90)).strftime('%Y-%m-%d %H:%M:%S')
    with sqlite3.connect(db_path, timeout=10) as conn:
        cursor = conn.execute('''UPDATE reminder_delivery_leases SET expires_at=? WHERE user_id=?
            AND reminder_id=? AND token=? AND expires_at>?''',
            (expiry, user_id, reminder_id, str(token), now.strftime('%Y-%m-%d %H:%M:%S')))
        return cursor.rowcount == 1


def finish_standalone_reminder(db_path, user_id, reminder_id, token, delivered=True):
    """Complete exactly the leased occurrence, or release it after a failure."""
    import database as db
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('BEGIN IMMEDIATE')
        lease = conn.execute('SELECT * FROM reminder_delivery_leases WHERE user_id=? AND reminder_id=? AND token=?',
                             (user_id, reminder_id, str(token))).fetchone()
        if not lease:
            conn.execute('COMMIT'); return False
        rem = conn.execute('SELECT * FROM reminders WHERE user_id=? AND id=?', (user_id,reminder_id)).fetchone()
        if delivered and rem and rem['is_active'] and not rem['triggered'] and rem['reminder_datetime'] == lease['occurrence']:
            repeat = rem['repeat_type'] or 'none'
            if repeat != 'none':
                next_dt = db.get_next_reminder_datetime(rem['reminder_datetime'], repeat, rem['repeat_days'], rem['repeat_until'])
                if next_dt:
                    conn.execute('UPDATE reminders SET reminder_datetime=?,triggered=0,is_active=1 WHERE user_id=? AND id=?', (next_dt,user_id,reminder_id))
                else:
                    conn.execute('UPDATE reminders SET triggered=1,is_active=0 WHERE user_id=? AND id=?', (user_id,reminder_id))
            else:
                conn.execute('UPDATE reminders SET triggered=1 WHERE user_id=? AND id=?', (user_id,reminder_id))
        conn.execute('DELETE FROM reminder_delivery_leases WHERE user_id=? AND reminder_id=? AND token=?', (user_id,reminder_id,str(token)))
        conn.execute('COMMIT'); return True
    finally:
        if conn.in_transaction: conn.rollback()
        conn.close()


def process_standalone_reminders(db_path, now=None, notifier=notify_windows):
    import database as db
    claimed = claim_standalone_reminders(db_path, now=now)
    sent = 0
    for item in claimed:
        current = now or datetime.now()
        conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('BEGIN IMMEDIATE')
            lease = conn.execute("""SELECT * FROM reminder_delivery_leases WHERE user_id=?
                AND reminder_id=? AND token=? AND expires_at>?""", (item['user_id'],item['id'],
                item['lease_token'],current.strftime('%Y-%m-%d %H:%M:%S'))).fetchone()
            rem = conn.execute('SELECT * FROM reminders WHERE user_id=? AND id=?',
                               (item['user_id'],item['id'])).fetchone()
            if not lease or not rem or not rem['is_active'] or rem['triggered'] or rem['reminder_datetime'] != lease['occurrence']:
                conn.execute('COMMIT'); continue
            try:
                delivered = bool(notifier(rem['title'], rem['description'] or ''))
            except Exception:
                delivered = False
            if delivered:
                repeat = rem['repeat_type'] or 'none'
                if repeat != 'none':
                    nxt = db.get_next_reminder_datetime(rem['reminder_datetime'], repeat, rem['repeat_days'], rem['repeat_until'])
                    # Coalesce missed repetitions into one notification, then schedule the next future occurrence.
                    for _ in range(10000):
                        if not nxt or nxt.replace('T', ' ') > current.strftime('%Y-%m-%d %H:%M:%S'):
                            break
                        following = db.get_next_reminder_datetime(nxt, repeat, rem['repeat_days'], rem['repeat_until'])
                        if following == nxt:
                            nxt = None
                            break
                        nxt = following
                    if nxt:
                        conn.execute('UPDATE reminders SET reminder_datetime=?,triggered=0,is_active=1 WHERE user_id=? AND id=?', (nxt,item['user_id'],item['id']))
                    else:
                        conn.execute('UPDATE reminders SET triggered=1,is_active=0 WHERE user_id=? AND id=?', (item['user_id'],item['id']))
                else:
                    conn.execute('UPDATE reminders SET triggered=1 WHERE user_id=? AND id=?', (item['user_id'],item['id']))
                sent += 1
            conn.execute('DELETE FROM reminder_delivery_leases WHERE user_id=? AND reminder_id=? AND token=?',
                         (item['user_id'],item['id'],item['lease_token']))
            conn.execute('COMMIT')
        finally:
            if conn.in_transaction: conn.rollback()
            conn.close()
    return sent
