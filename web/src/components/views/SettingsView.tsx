import React, { useEffect, useState } from 'react';
import { PageSignature } from '../ui/SignatureKit';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { NumberInput } from '../NumberInput';
import { useGame } from '../../context/GameContext';
import { apiGet, apiPost, saveFileToComputer, downloadTargetInfo, openDownloadsFolder } from '@craftlife/core';
import {
  cloudConflict,
  cloudStatus,
  type CloudStatus,
} from '../../api/cloud';
// H06 (v1.7.0): konfigurasi cloud dipindah ke dialog profesional.
import CloudAccountDialog, { cloudErrMsg } from '../CloudAccountDialog';
import { t } from '../../i18n';
import { Settings, User, Volume2, VolumeX, Globe, Download, Upload, Trash2, Cloud, Palette, Database, RefreshCcw, FolderOpen } from 'lucide-react';

// ===== Parity SettingsPage: panel admin (debug cheats, gated is_admin) =====
const AdminDebugPanel: React.FC = () => {
  const [xp, setXp] = useState(1000);
  const [gold, setGold] = useState(500);
  const [petExp, setPetExp] = useState(100);
  const run = (action: string, amount?: number) => {
    apiPost('/api/admin/debug', { action, amount }).then(() => window.location.reload()).catch(() => undefined);
  };
  return (
    <div className="ct-panel p-5 space-y-3 border-rose-800/40">
      <h3 className="font-bold text-xs text-rose-300 uppercase tracking-wider">{t('admin_panel', 'Panel Admin')}</h3>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <NumberInput value={xp} onValueChange={setXp} integer inputClassName="ct-input w-24 px-2 py-1 rounded-lg" />
        <button type="button" onClick={() => run('add_xp', xp)} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_add_xp', '+ XP')}</button>
        <NumberInput value={gold} onValueChange={setGold} integer inputClassName="ct-input w-24 px-2 py-1 rounded-lg" />
        <button type="button" onClick={() => run('add_gold', gold)} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_add_gold', '+ Gold')}</button>
        <button type="button" onClick={() => run('fill_hp_mp')} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_fill_hp_mp', 'Isi HP/MP')}</button>
        <button type="button" onClick={() => run('max_level')} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_max_level', 'Max Level (50)')}</button>
        <button type="button" onClick={() => run('complete_tasks')} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_complete_tasks', 'Tuntaskan Semua Tugas')}</button>
        <button type="button" onClick={() => run('pet_level_up')} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_pet_level_up', 'Pet +1 Level')}</button>
        <NumberInput value={petExp} onValueChange={setPetExp} integer inputClassName="ct-input w-24 px-2 py-1 rounded-lg" />
        <button type="button" onClick={() => run('pet_add_exp', petExp)} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_pet_add_exp', 'Pet + EXP')}</button>
        <button type="button" onClick={() => run('pet_feed')} className="ct-btn ct-btn-secondary ct-btn-sm">{t('admin_pet_feed', 'Beri Makan Semua Pet')}</button>
      </div>
      <p className="text-[11px] text-rose-300/80">{t('admin_warning', 'Alat debug — mengubah data game Anda. Gunakan untuk keperluan pengujian.')}</p>
    </div>
  );
};

/** P6 — Backup Cloud: salinan harian seluruh data tracker ke Supabase Storage.
 *  Mesinnya jalan otomatis saat login; panel ini memberi pengguna kendali
 *  manual dan, yang lebih penting, kemampuan MELIHAT bahwa backup benar-benar
 *  terjadi. Backup yang tidak terlihat tidak bisa dipercaya. */
const CloudBackupSection: React.FC = () => {
  const { showToast } = useGame();
  const [st, setSt] = useState<{
    backupAuto: boolean; lastBackupAt: string; linked: boolean; error?: string;
    backups: { name: string; path: string; sizeBytes: number; createdAt?: string }[];
  } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = () => apiGet<any>('/api/cloud/backups')
    .then((d) => { if (d) setSt(d); })
    .catch(() => undefined);
  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const run = (action: 'create' | 'set-auto' | 'restore', extra: Record<string, unknown> = {}) => {
    setBusy(true);
    apiPost<any>('/api/cloud/backup', { action, ...extra })
      .then((d) => {
        if (d?.ok) {
          if (action === 'create') {
            showToast('success',
              t('settings_backup_done', 'Backup selesai ({size}) ✓')
                .replace('{size}', fmtBytes(d.sizeBytes || 0)), '');
          } else if (action === 'restore') {
            showToast('success', t('settings_backup_restored', 'Data dipulihkan dari cadangan ✓'), '');
          }
        } else {
          showToast('info',
            t('settings_backup_failed', 'Backup gagal: {error}')
              .replace('{error}', String(d?.error || 'unknown')), '');
        }
        load();
      })
      .catch((e) => showToast('info',
        t('settings_backup_failed', 'Backup gagal: {error}')
          .replace('{error}', String((e as any)?.message || e)), ''))
      .finally(() => setBusy(false));
  };

  if (!st) return null;

  return (
    <div className="ct-panel rounded-3xl p-6 space-y-4">
      <h3 className="font-bold text-sm text-slate-200 flex items-center gap-2">
        <Cloud className="w-4 h-4 text-sky-400" />
        <span>{t('settings_backup_title', 'Backup Cloud')}</span>
      </h3>

      <p className="text-[11px] text-slate-400">
        {t('settings_backup_desc',
          'Salinan seluruh data tracker Anda disimpan ke cloud setiap hari. Melindungi Anda kalau perangkat hilang atau database bermasalah.')}
      </p>

      {!st.linked && (
        <p className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/25 rounded-xl p-2.5">
          ⚠️ {t('settings_backup_not_linked', 'Hubungkan akun cloud dulu untuk memakai backup.')}
        </p>
      )}

      <div className="flex flex-wrap gap-2 text-[11px]">
        <span className="px-2.5 py-1 rounded-full bg-slate-800/80 border border-slate-700/60 text-slate-300 font-bold">
          {t('settings_backup_last', 'Backup terakhir')}:{' '}
          <span className="ct-num text-emerald-300">
            {st.lastBackupAt ? String(st.lastBackupAt).slice(0, 16).replace('T', ' ')
              : t('settings_backup_never', 'Belum pernah')}
          </span>
        </span>
        <span className="px-2.5 py-1 rounded-full bg-slate-800/80 border border-slate-700/60 text-slate-300 font-bold">
          {t('settings_backup_list', 'Cadangan tersimpan')}:{' '}
          <span className="ct-num text-sky-300">{(st.backups || []).length}</span>
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs font-bold text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={st.backupAuto}
            disabled={busy}
            onChange={() => run('set-auto', { enabled: !st.backupAuto })}
            className="accent-sky-500 w-4 h-4"
          />
          {t('settings_backup_auto', 'Backup otomatis setiap hari')}
        </label>
        <button
          type="button"
          disabled={busy || !st.linked}
          onClick={() => run('create')}
          className="px-3 py-2 rounded-xl bg-sky-500/80 hover:bg-sky-500 text-white text-xs font-black disabled:opacity-40"
        >
          {busy ? t('settings_backup_running', 'Sedang mencadangkan…')
                : t('settings_backup_cloud_now', 'Backup Sekarang')}
        </button>
      </div>

      {(st.backups || []).length === 0 && st.linked && (
        <p className="text-[11px] text-slate-500">
          {t('settings_backup_empty', 'Belum ada cadangan')}
        </p>
      )}

      {(st.backups || []).length > 0 && (
        <div className="max-h-44 overflow-y-auto rounded-xl border border-slate-800 divide-y divide-slate-800/60">
          {st.backups.map((b) => (
            <div key={b.path} className="flex items-center gap-2 px-2.5 py-1.5 text-[11px]">
              <span className="text-slate-300 font-mono truncate flex-1">{b.name}</span>
              <span className="ct-num text-slate-200 w-16 text-right">{fmtBytes(b.sizeBytes)}</span>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  if (window.confirm(t('settings_backup_restore_confirm',
                    'Pulihkan dari cadangan ini? Data Anda saat ini akan DITIMPA. Backup lokal dibuat lebih dulu supaya bisa dibatalkan.'))) {
                    run('restore', { path: b.path });
                  }
                }}
                className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-bold disabled:opacity-40"
              >
                {t('settings_backup_restore', 'Pulihkan')}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

interface ThemeRow {
  key: string; label: string; primary: string; glow: string;
  bg?: string; bg2?: string; panel?: string; accent?: string; accent2?: string; text?: string;
}

const fmtBytes = (n: number): string => {
  if (!n || n <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
};

/** P62 — Pemeliharaan Data: ukuran DB, retensi history tracker, purge manual + auto bulanan. */
const MaintenanceSection: React.FC = () => {
  const { showToast } = useGame();
  const [state, setState] = useState<{
    retentionDays: number; auto: boolean; lastPurgeAt: string;
    totalRows: number; dbSizeBytes: number; cutoff: string;
    schedule: string; dbTotalBytes: number;
    tableSizes: { name: string; bytes: number; rows: number }[];
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [opMsg, setOpMsg] = useState('');

  const load = () => apiGet<any>('/api/settings/cleanup')
    .then((d) => { if (d?.cleanup) setState(d.cleanup); })
    .catch(() => undefined);
  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const setRetention = (rd: number) => {
    setBusy(true);
    apiPost<any>('/api/settings/cleanup', { action: 'set', retentionDays: rd })
      .then(() => { load(); })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };
  const toggleAuto = () => {
    if (!state) return;
    setBusy(true);
    apiPost<any>('/api/settings/cleanup', { action: 'set', auto: !state.auto })
      .then(() => { load(); })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };
  const setSchedule = (schedule: string) => {
    setBusy(true);
    apiPost<any>('/api/settings/cleanup', { action: 'set', schedule })
      .then(() => { load(); })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };
  const runOp = (action: 'checkpoint' | 'vacuum') => {
    setBusy(true);
    setOpMsg('');
    apiPost<any>('/api/settings/cleanup', { action })
      .then((d) => {
        const rep = d?.result?.report;
        if (rep?.ok) {
          setOpMsg(t('settings_maintenance_done', 'Selesai: {before} → {after} (hemat {freed})')
            .replace('{before}', fmtBytes(rep.beforeBytes || 0))
            .replace('{after}', fmtBytes(rep.afterBytes || 0))
            .replace('{freed}', fmtBytes(rep.freedBytes || 0)));
        } else {
          setOpMsg(t('settings_maintenance_failed', 'Gagal: {error}')
            .replace('{error}', String(rep?.error || d?.result?.msg || action)));
        }
        load();
      })
      .catch((e) => setOpMsg(String((e as any)?.message || e)))
      .finally(() => setBusy(false));
  };
  const runCleanup = () => {
    if (!window.confirm(t('settings_cleanup_confirm', 'Bersihkan riwayat tracker lama sekarang? Backup otomatis dibuat dulu.'))) return;
    setBusy(true);
    apiPost<any>('/api/settings/cleanup', { action: 'run' })
      .then((d) => {
        const rep = d?.result?.report;
        if (d?.result?.ok && rep) {
          showToast('success',
            t('settings_cleanup_done', 'Selesai: {rows} baris dihapus, hemat {size} ✓')
              .replace('{rows}', String(rep.totalDeleted || 0))
              .replace('{size}', fmtBytes(rep.freedBytes || 0)), '');
        } else {
          showToast('info', d?.result?.msg || 'cleanup', '');
        }
        load();
      })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };

  if (!state) return null;
  const ret = state.retentionDays;
  const retOpts: { v: number; key: string }[] = [
    { v: 1, key: 'settings_cleanup_retention_1d' },
    { v: 7, key: 'settings_cleanup_retention_7d' },
    { v: 30, key: 'settings_cleanup_retention_30d' },
    { v: 90, key: 'settings_cleanup_retention_90d' },
    { v: 0, key: 'settings_cleanup_retention_off' },
  ];

  return (
    <div className="ct-panel rounded-3xl p-6 space-y-4">
      <h3 className="font-bold text-sm text-slate-200 flex items-center gap-2">
        <Database className="w-4 h-4 text-emerald-400" />
        <span>{t('settings_maintenance_title', 'Pemeliharaan Data')}</span>
      </h3>

      <div className="flex flex-wrap gap-2 text-[11px]">
        <span className="px-2.5 py-1 rounded-full bg-slate-800/80 border border-slate-700/60 text-slate-300 font-bold">
          {t('settings_db_size', 'Ukuran DB')}: <span className="ct-num text-emerald-300">{fmtBytes(state.dbSizeBytes)}</span>
        </span>
        {ret > 0 && (
          <span className="px-2.5 py-1 rounded-full bg-slate-800/80 border border-slate-700/60 text-slate-300 font-bold">
            {t('settings_cleanup_estimate', 'Bisa dibersihkan')}: <span className="ct-num text-amber-300">~{state.totalRows}</span>
          </span>
        )}
        {state.lastPurgeAt && (
          <span className="px-2.5 py-1 rounded-full bg-slate-800/80 border border-slate-700/60 text-slate-400 font-bold">
            {t('settings_cleanup_last', 'Terakhir dibersihkan')}: {String(state.lastPurgeAt).slice(0, 16)}
          </span>
        )}
      </div>

      <p className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/25 rounded-xl p-2.5">
        ⚠️ {t('settings_cleanup_warning', 'Hanya riwayat tracker (riwayat tugas, aktivitas, pomodoro, olahraga, musik, notifikasi lama, cache chat) yang dihapus. Data master (tugas, kesehatan, keuangan, catatan) TIDAK disentuh. Heatmap/pencapaian lama bisa kehilangan hitungan; streak tetap aman. Backup DB dibuat otomatis sebelum membersihkan.')}
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-bold text-slate-300">{t('settings_cleanup_retention', 'Simpan riwayat')}</span>
        {retOpts.map((o) => (
          <button
            key={o.v}
            type="button"
            disabled={busy}
            onClick={() => setRetention(o.v)}
            className={`px-2.5 py-1.5 rounded-xl text-[11px] font-bold border transition-colors disabled:opacity-40 ${
              ret === o.v ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50' : 'bg-slate-800 text-slate-400 border-slate-700 hover:bg-slate-700'
            }`}
          >
            {t(o.key, o.key)}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-bold text-slate-300">{t('settings_cleanup_schedule', 'Jadwal otomatis')}</span>
        {(['daily', 'weekly', 'monthly'] as const).map((s) => (
          <button
            key={s}
            type="button"
            disabled={busy}
            onClick={() => setSchedule(s)}
            className={`px-2.5 py-1.5 rounded-xl text-[11px] font-bold border transition-colors disabled:opacity-40 ${
              state.schedule === s ? 'bg-emerald-500/20 text-emerald-300 border-emerald-400/50' : 'bg-slate-800 text-slate-400 border-slate-700 hover:bg-slate-700'
            }`}
          >
            {t(`settings_schedule_${s}`, s)}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs font-bold text-slate-300 cursor-pointer">
          <input type="checkbox" checked={state.auto} onChange={toggleAuto} disabled={busy} className="accent-emerald-500 w-4 h-4" />
          {t('settings_cleanup_auto', 'Bersihkan otomatis')}
        </label>
        <button
          type="button"
          onClick={runCleanup}
          disabled={busy || ret <= 0}
          className="px-3 py-2 rounded-xl bg-rose-500/80 hover:bg-rose-500 text-white text-xs font-black disabled:opacity-40 inline-flex items-center gap-1.5"
        >
          <Trash2 className="w-3.5 h-3.5" /> {t('settings_cleanup_now', 'Bersihkan Sekarang')}
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => runOp('checkpoint')}
          disabled={busy}
          className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold disabled:opacity-40"
        >
          {t('settings_checkpoint_now', 'Checkpoint WAL')}
        </button>
        <button
          type="button"
          onClick={() => { if (window.confirm(t('settings_cleanup_confirm', 'Bersihkan riwayat tracker lama sekarang? Backup otomatis dibuat dulu.'))) runOp('vacuum'); }}
          disabled={busy}
          className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold disabled:opacity-40"
        >
          {t('settings_vacuum_now', 'VACUUM')}
        </button>
        {opMsg && <span className="text-[11px] text-slate-300">{opMsg}</span>}
      </div>

      {(state.tableSizes?.length || 0) > 0 && (
        <div className="space-y-1">
          <div className="text-[11px] font-bold text-slate-300">{t('settings_cleanup_tables', 'Ukuran per tabel')} · {t('settings_cleanup_total', 'Total')}: <span className="ct-num text-emerald-300">{fmtBytes(state.dbTotalBytes || state.dbSizeBytes)}</span></div>
          <div className="max-h-40 overflow-y-auto rounded-xl border border-slate-800 divide-y divide-slate-800/60">
            {(state.tableSizes || []).map((tb) => (
              <div key={tb.name} className="flex items-center gap-2 px-2.5 py-1 text-[11px]">
                <span className="text-slate-300 font-mono truncate flex-1">{tb.name}</span>
                <span className="ct-num text-slate-500">{tb.rows}</span>
                <span className="ct-num text-slate-200 w-16 text-right">{fmtBytes(tb.bytes)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

export const SettingsView: React.FC = () => {
  const { user, soundEnabled, setSoundEnabled, lang, setLang, resetAllData, showToast, today, activeTheme, setActiveTheme, setPendingUpdate } = useGame();

  const [cloud, setCloud] = useState<CloudStatus | null>(null);
  const [cloudBusy, setCloudBusy] = useState(false);
  // H06 (v1.7.0): seluruh konfigurasi cloud dipindah ke dialog profesional.
  const [cloudDlg, setCloudDlg] = useState(false);
  useEscapeClose(cloudDlg, () => setCloudDlg(false));

  // Parity SettingsPage state: theme, currency, font scale, high contrast
  const [themes, setThemes] = useState<ThemeRow[]>([]);

  const [currency, setCurrency] = useState(String(user.currency || 'IDR'));
  const [fontScale, setFontScale] = useState(Number(user.fontScale || 100));
  const [highContrast, setHighContrast] = useState(Boolean((user as any).highContrast));
  // v1.7.4 rev: preferensi efek ambient LED (localStorage, default ON).
  const [fxAmbient, setFxAmbient] = useState(() => localStorage.getItem('craftlife_fx_ambient') !== '0');
  const [dbPath, setDbPath] = useState('');
  const [appVersion, setAppVersion] = useState('');

  const isAdmin = Boolean((user as any).isAdmin);

  const loadCloud = async () => {
    try {
      const st = await cloudStatus();
      setCloud(st);
    } catch {
      setCloud({ ok: false, configured: false });
    }
  };

  useEffect(() => {
    loadCloud();
    // Katalog tema (parity SettingsPage theme radios dari db.THEMES)
    apiGet<any>('/api/catalog/themes')
      .then((d) => setThemes(d.themes || []))
      .catch(() => setThemes([]));
    // Versi app + path DB (parity update_version + settings_db_path)
    apiGet<any>('/api/version')
      .then((d) => {
        setAppVersion(String(d?.version || ''));
        setDbPath(String(d?.dbPath || ''));
      })
      .catch(() => undefined);
  }, []);

  /** Parity: perubahan setting tertentu butuh restart (web = reload). */
  const confirmRestart = () => {
    if (window.confirm(t('settings_change_restart_msg', 'Perubahan ini membutuhkan muat ulang agar diterapkan sepenuhnya. Muat ulang sekarang?'))) {
      window.location.reload();
    }
  };

  const changeLanguage = (l: 'id' | 'en') => {
    setLang(l);
    apiPost('/api/settings', { language: l })
      .then(() => {
        if (window.confirm(
          t('settings_language_restart_msg', 'Bahasa telah diganti. Muat ulang sekarang untuk menerapkan sepenuhnya?'),
        )) {
          window.location.reload();
        }
      })
      .catch(() => undefined);
  };

  const handleExportData = async () => {
    if (isAdmin) {
      // Parity: admin diblokir dari ekspor/impor (admin_export_blocked)
      showToast('info', t('admin_export_blocked', 'Ekspor dinonaktifkan untuk akun admin.'), '');
      return;
    }
    try {
      const res = await apiGet<any>('/api/tracker/export');
      const payload = res?.tracker ?? res;
      // A03.5: berkas dititipkan ke server lalu diunduh sebagai attachment HTTP
      // (jalur yang pasti tersimpan di komputer + nama berkas benar).
      await saveFileToComputer({
        name: `craftlife_tracker_${today}.json`,
        mime: 'application/json',
        text: JSON.stringify(payload, null, 2),
      });
      const info = await downloadTargetInfo();
      showToast('success', t('export_success', 'Data tracker diekspor!'),
        t('download_started_msg', 'Menyimpan ke: {dir}').replace('{dir}',
          info.dir || t('download_folder_default', 'folder unduhan CraftLife')));
    } catch (err: any) {
      showToast('info', t('export_failed', 'Ekspor gagal: {error}').replace('{error}', String(err?.message || err)), '');
    }
  };

  const handleImportData = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (isAdmin) {
      showToast('info', t('admin_import_blocked', 'Impor dinonaktifkan untuk akun admin.'), '');
      e.target.value = '';
      return;
    }
    if (!window.confirm(t('import_confirm_warning', 'Semua data tracker saat ini akan DIGANTI. Data akun tetap aman. Lanjutkan?'))) {
      e.target.value = '';
      return;
    }
    const reader = new FileReader();
    reader.onload = async (event) => {
      try {
        const parsed = JSON.parse(event.target?.result as string);
        const res = await apiPost<any>('/api/tracker/import', { tracker: parsed.tracker || parsed });
        if (res?.ok === false) throw new Error(res.error || 'import');
        showToast('success', t('import_success', 'Data tracker diimpor!'), '');
        window.location.reload();
      } catch (err: any) {
        showToast('info', t('import_failed', 'Impor gagal: {error}').replace('{error}', String(err?.message || err)), '');
      }
    };
    reader.readAsText(file);
  };

  /** Parity _manual_backup → db.backup_database() */
  const handleBackupNow = async () => {
    try {
      const res = await apiPost<any>('/api/settings/backup', {});
      if (res?.ok === false) throw new Error(res.error || 'backup');
      showToast('success', t('berhasil_title', 'Berhasil'), String(res?.path || ''));
    } catch (err: any) {
      showToast('info', t('msg_error', 'Error'), String(err?.message || err));
    }
  };

  /** C07: cek update — bila ada, buka dialog global; error tampil jelas. */
  const handleCheckUpdate = async () => {
    try {
      const res = await apiGet<any>('/api/update/check');
      if (res?.error) {
        showToast('info', t('update_check_failed', 'Gagal memeriksa update: {error}').replace('{error}', String(res.error)), '');
      } else if (res?.update?.version) {
        setPendingUpdate({ version: String(res.update.version), notes: res.update.notes || '', size_bytes: res.update.size_bytes || 0 });
      } else {
        showToast('success', t('update_latest', 'Kamu sudah di versi terbaru.'), '');
      }
    } catch {
      showToast('info', t('update_check_offline', 'Tidak bisa memeriksa update.'), '');
    }
  };

  const switchLocalAccount = () => {
    try {
      // P57: hentikan musik global sebelum kembali ke layar login.
      (window as any).craftlifeStopAllAudio?.();
      sessionStorage.setItem('craftlife_show_login', '1');
    } catch {
      /* ignore */
    }
    window.location.reload();
  };

  /** Parity Reset Progress: password verify → dialog ketik "RESET PROGRESS" → reset → toast sukses → reload */
  const handleResetProgress = async () => {
    const pwd = window.prompt(
      `${t('reset_verify_password_title', 'Verifikasi Password')}\n${t('reset_verify_password_prompt', 'Masukkan password akun kamu untuk melanjutkan:')}`,
    );
    if (!pwd) return;

    const typed = window.prompt(
      `${t('reset_confirm_title', 'Konfirmasi Reset Progress')}\n\n` +
      `${t('reset_confirm_warning', 'PERINGATAN: Seluruh progress tracker akan DIHAPUS!')}\n` +
      `${t('reset_confirm_type_label', 'Ketik "RESET PROGRESS" untuk konfirmasi:')}`,
    );
    if (typed === null) return;
    if (typed.trim().toUpperCase() !== 'RESET PROGRESS') {
      showToast('info', t('reset_confirm_invalid', 'Konfirmasi tidak cocok. Reset dibatalkan.'), '');
      return;
    }
    const ok = await resetAllData(pwd);
    if (ok) {
      toastResetSuccess();
    }
  };

  const toastResetSuccess = () => {
    showToast('success', t('reset_success_title', 'Berhasil'), t('reset_success_msg', 'Progress berhasil direset.'));
  };

  const runCloud = async (fn: () => Promise<any>, okMsg?: string) => {
    setCloudBusy(true);
    try {
      const result = await fn();
      if (result?.status) setCloud(result.status);
      else await loadCloud();
      if (result?.ok === false) {
        // H06: kode error server → teks bilingual (bukan lagi "HTTP 400").
        showToast('info', cloudErrMsg(String(result.error || result.code || 'cloud_unknown_error')), '');
      } else if (okMsg) {
        showToast('success', okMsg, '');
      }
      return result;
    } catch (err: any) {
      showToast('info', cloudErrMsg(err), '');
    } finally {
      setCloudBusy(false);
    }
  };

  const conflict = cloud?.personal?.conflict_status === 'needs_resolution';
  const linked = Boolean(cloud?.linked && cloud?.configured);
  const pending = (cloud?.queue?.pending || 0) + (cloud?.queue?.retry || 0);

  let statusText = t('cloud_status_not_configured', 'Supabase belum dikonfigurasi.');
  if (cloud && !cloud.configured) {
    statusText = t('cloud_off_hint', 'Cloud is not configured or is disabled. Local features remain available.');
  } else if (cloud?.configured && linked) {
    const last = cloud.link?.last_sync_at || t('cloud_never', 'belum pernah');
    statusText = t('cloud_status_linked', `Linked: ${cloud.email} · queue ${pending} · last sync ${last}`)
      .replace('{email}', cloud.email || '')
      .replace('{pending}', String(pending))
      .replace('{last}', String(last));
  } else if (cloud?.configured) {
    statusText = t('cloud_status_ready_unlinked', 'Supabase siap. Hubungkan akun lokal ini dengan email cloud.');
  }

  return (
    <div className="space-y-6 w-full mx-auto max-w-4xl">
      {/* I06 (v1.7.2): Signature Settings — 'grid' slate (panel kendali) */}
      <PageSignature
        icon={<Settings className="w-6 h-6" />}
        title={t('settings_title', 'Pengaturan')}
        tagline={lang === 'id' ? 'Panel kendali akun, tema, dan preferensi' : 'Control panel for account, themes, and preferences'}
        accent="#94a3b8"
        pattern="grid"
      />

      {/* ===== Akun lokal (custom web) ===== */}
      <div className="ct-panel rounded-3xl p-6 space-y-3">
        <h3 className="font-bold text-sm text-slate-200 flex items-center gap-2">
          <User className="w-4 h-4 text-emerald-400" />
          <span>{t('web_local_account', 'Local game account')}</span>
        </h3>
        <p className="text-xs text-slate-400">
          {user.name} · @{String((user as any).username || '')} · Lv {user.level}
        </p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={switchLocalAccount}
            className="px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-xs font-bold text-slate-200"
          >
            {t('web_switch_local', 'Ganti akun lokal')}
          </button>
        </div>
      </div>

      {/* ===== Cloud & Sync — H06 (v1.7.0): kartu status ringkas + dialog
            konfigurasi profesional (semua fungsi lama pindah ke dialog). ===== */}
      <div className="ct-panel rounded-3xl p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="font-bold text-sm text-slate-200 flex items-center gap-2">
            <Cloud className="w-4 h-4 text-sky-400" />
            <span>{t('cloud_group', 'Cloud & Sync')}</span>
          </h3>
          <button
            type="button"
            onClick={() => setCloudDlg(true)}
            className="ct-btn ct-btn-primary ct-btn-sm inline-flex items-center gap-1.5 font-black"
          >
            <Cloud className="w-3.5 h-3.5" aria-hidden="true" />
            {t('cloud_dialog_open', 'Konfigurasi Cloud')}
          </button>
        </div>

        {/* Kartu status */}
        <div className="rounded-2xl border border-slate-800 bg-slate-950/50 p-4 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[10px] font-bold ${
              linked ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' : 'bg-slate-800/70 text-slate-400 border-slate-700'
            }`}>
              <span className={`w-1.5 h-1.5 rounded-full ${linked ? 'bg-emerald-400' : 'bg-slate-600'}`} aria-hidden="true" />
              {linked ? t('cloud_badge_linked', 'Terhubung') : t('cloud_badge_unlinked', 'Belum terhubung')}
            </span>
            {linked && cloud?.email && <span className="text-[11px] text-slate-300 truncate">{cloud.email}</span>}
            {cloud?.configured && cloud.realtime_connected && (
              <span className="text-[10px] font-bold text-sky-300">{t('cloud_realtime_on', 'Realtime aktif')}</span>
            )}
            {pending > 0 && (
              <span className="text-[10px] font-bold text-amber-300 ct-nlm-num">
                {t('cloud_queue_pending', '{n} antrean').replace('{n}', String(pending))}
              </span>
            )}
          </div>
          <p className="text-xs text-slate-400 whitespace-pre-wrap">{statusText}</p>
        </div>

        {/* Konflik data tetap tampil di halaman (aksi juga tersedia di dialog) */}
        {conflict && (
          <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-3 space-y-2">
            <p className="text-xs text-amber-200">{t('cloud_conflict_hint', 'Data tracker berubah di perangkat ini dan perangkat lain. Pilih sumber yang ingin dipertahankan.')}</p>
            <div className="flex flex-wrap gap-2">
              <button disabled={cloudBusy} onClick={() => { if (window.confirm(t('cloud_conflict_keep_local_confirm', 'Keep local?'))) runCloud(() => cloudConflict('local'), t('cloud_conflict_resolved', 'Conflict resolved')); }} className="px-3 py-2 rounded-xl bg-yellow-500 text-slate-950 text-xs font-black">
                {t('cloud_conflict_keep_local', 'Pertahankan Data Lokal')}
              </button>
              <button disabled={cloudBusy} onClick={() => { if (window.confirm(t('cloud_conflict_use_remote_confirm', 'Restore cloud?'))) runCloud(() => cloudConflict('cloud'), t('cloud_conflict_resolved', 'Conflict resolved')); }} className="px-3 py-2 rounded-xl bg-rose-500/80 text-white text-xs font-black">
                {t('cloud_conflict_use_remote', 'Pulihkan Data Cloud')}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Dialog konfigurasi cloud (H06) */}
      <CloudAccountDialog
        open={cloudDlg}
        onClose={() => { setCloudDlg(false); void loadCloud(); }}
        cloud={cloud}
        busy={cloudBusy}
        runCloud={runCloud}
      />

      {/* ===== P62: Pemeliharaan Data (cleanup history tracker) ===== */}
      <MaintenanceSection />
      <CloudBackupSection />

      {/* ===== Parity SettingsPage: THEME group — kartu preview semua db.THEMES (I02: 12 tema) ===== */}
      <div className="ct-panel p-5 space-y-3">
        <span className="text-xs font-bold text-slate-300 flex items-center gap-2">
          <Palette className="w-4 h-4 text-fuchsia-400" /> {t('settings_theme', 'Tema')}
          <span className="ml-auto text-[10px] font-semibold text-slate-500">{themes.length} {lang === 'id' ? 'pilihan' : 'options'}</span>
        </span>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2.5">
          {themes.map((th) => {
            const active = activeTheme === th.key;
            return (
              <button
                type="button"
                key={th.key}
                aria-pressed={active}
                onClick={() => {
                  if (active) return;
                  // Parity SettingsPage theme radios: terapkan + persist via GameContext
                  // (yang juga mengaplikasikan CSS vars — bukan theme dummy).
                  setActiveTheme(th.key);
                  showToast('success', t('settings_theme_changed', 'Tema diganti: {name}').replace('{name}', th.label), '');
                }}
                className={`group relative rounded-xl border overflow-hidden text-left transition-all focus-visible:ring-2 focus-visible:ring-fuchsia-400 ${
                  active
                    ? 'ct-glow border-fuchsia-400/70 ring-1 ring-fuchsia-400/40'
                    : 'border-slate-700 hover:border-slate-500 hover:-translate-y-0.5'
                }`}
              >
                {/* Kanvas mini: bg gradasi + strip panel + titik warna primer/aksen */}
                <span className="block h-14 relative" style={{ background: `linear-gradient(135deg, ${th.bg || '#0b0b16'} 0%, ${th.bg2 || '#14122c'} 100%)` }} aria-hidden="true">
                  <span className="absolute left-2 top-2 right-5 h-4 rounded-md border" style={{ background: th.panel || 'rgba(30,30,50,.9)', borderColor: `${th.primary || '#8b5cf6'}55` }} />
                  <span className="absolute left-2 bottom-2 flex gap-1">
                    <span className="w-3 h-3 rounded-full" style={{ background: th.primary || '#8b5cf6', boxShadow: `0 0 6px ${th.glow || th.primary || '#8b5cf6'}` }} />
                    <span className="w-3 h-3 rounded-full" style={{ background: th.accent || '#22d3ee' }} />
                    <span className="w-3 h-3 rounded-full" style={{ background: th.accent2 || th.primary || '#8b5cf6' }} />
                  </span>
                  <span className="absolute right-2 bottom-2 w-8 h-1.5 rounded-full" style={{ background: `${th.text || '#ffffff'}33` }} />
                  {active && (
                    <span className="absolute right-1.5 top-1.5 w-5 h-5 rounded-full bg-fuchsia-500 text-white flex items-center justify-center text-[11px] font-bold" aria-hidden="true">✓</span>
                  )}
                </span>
                <span className={`block px-2.5 py-2 text-[11px] font-bold truncate ${active ? 'bg-fuchsia-500/15 text-fuchsia-200' : 'bg-slate-800/60 text-slate-300 group-hover:text-slate-100'}`}>
                  {th.label}
                </span>
              </button>
            );
          })}
          {themes.length === 0 && (
            <p className="text-[11px] text-slate-500 col-span-3">{lang === 'id' ? 'Memuat katalog tema…' : 'Loading theme catalog…'}</p>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        {/* ===== Parity SettingsPage: LANGUAGE group (id/en + restart prompt) ===== */}
        <div className="ct-panel p-5 space-y-3">
          <span className="text-xs font-bold text-slate-300 flex items-center gap-2">
            <Globe className="w-4 h-4 text-sky-400" /> {t('settings_language', 'Bahasa')}
          </span>
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={() => changeLanguage('id')}
              className={`py-2 rounded-xl text-xs font-bold border transition-all ${
                lang === 'id'
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/50'
                  : 'bg-slate-800 text-slate-400 border-slate-700'
              }`}
            >
              🇮🇩 {t('settings_language_id', 'Bahasa Indonesia')}
            </button>
            <button
              onClick={() => changeLanguage('en')}
              className={`py-2 rounded-xl text-xs font-bold border transition-all ${
                lang === 'en'
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/50'
                  : 'bg-slate-800 text-slate-400 border-slate-700'
              }`}
            >
              🇬🇧 {t('settings_language_en', 'English')}
            </button>
          </div>
        </div>

        {/* ===== Parity SettingsPage: SOUND group ===== */}
        <div className="ct-panel p-5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-slate-300 flex items-center gap-2">
              {soundEnabled ? <Volume2 className="w-4 h-4 text-emerald-400" /> : <VolumeX className="w-4 h-4 text-slate-500" />}
              {t('settings_sound', 'Suara')}
            </span>
            <button
              onClick={() => {
                const next = !soundEnabled;
                setSoundEnabled(next);
                apiPost('/api/settings', { soundEnabled: next }).catch(() => undefined);
              }}
              className={`w-11 h-6 rounded-full transition-colors relative ${
                soundEnabled ? 'bg-emerald-500' : 'bg-slate-800'
              }`}
              aria-label={t('settings_sound_enable', 'Aktifkan suara efek')}
            >
              <div
                className={`w-4 h-4 rounded-full bg-white transition-transform absolute top-1 ${
                  soundEnabled ? 'right-1' : 'left-1'
                }`}
              />
            </button>
          </div>
          <p className="text-[11px] text-slate-400">{t('settings_sound_hint', 'Efek suara kecil untuk aksi penting (klaim, level up, dsb.)')}</p>
        </div>
      </div>

      {/* ===== Parity SettingsPage: CURRENCY combo IDR/USD/EUR ===== */}
      <div className="ct-panel p-5 space-y-2">
        <span className="text-xs font-bold text-slate-300">{t('settings_currency', 'Mata uang')}</span>
        <select
          value={currency}
          onChange={(e) => {
            const v = e.target.value;
            apiPost('/api/settings', { currency: v }).then(() => {
              setCurrency(v);
              confirmRestart();
            }).catch(() => undefined);
          }}
          className="ct-input w-full px-3 py-2 rounded-xl text-xs"
        >
          {['IDR', 'USD', 'EUR'].map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </div>

      {/* ===== Parity SettingsPage: A11Y group (font scale combo + high contrast + hint) ===== */}
      <div className="ct-panel p-5 space-y-3">
        <span className="text-xs font-bold text-slate-300">{t('a11y_group', 'Aksesibilitas')}</span>
        <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
          <label className="flex items-center gap-2">
            {t('a11y_font_scale', 'Skala font')}
            <select
              value={fontScale}
              onChange={(e) => {
                const v = Number(e.target.value);
                document.documentElement.style.fontSize = `${(v / 100) * 16}px`;
                apiPost('/api/settings', { fontScale: v }).then(() => {
                  setFontScale(v);
                  confirmRestart();
                }).catch(() => undefined);
              }}
              className="ct-btn ct-btn-secondary ct-btn-sm"
            >
              {[80, 90, 100, 110, 120, 130, 140].map((v) => (
                <option key={v} value={v}>{v}%</option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2">
            {t('a11y_high_contrast', 'Kontras tinggi')}
            <input
              type="checkbox"
              checked={highContrast}
              onChange={(e) => {
                const v = e.target.checked;
                document.documentElement.classList.toggle('high-contrast', v);
                apiPost('/api/settings', { highContrast: v }).then(() => setHighContrast(v)).catch(() => undefined);
              }}
            />
          </label>
        </div>
        <p className="text-[11px] text-slate-500">{t('a11y_font_apply_hint', 'Perubahan skala font diterapkan setelah muat ulang.')}</p>
      </div>

      {/* ===== v1.7.4 rev: EFEK VISUAL — on/off ambient LED ===== */}
      <div className="ct-panel p-5 space-y-3">
        <h3 className="font-bold text-xs text-slate-300 uppercase tracking-wider">{t('settings_fx_title', 'Efek Visual')}</h3>
        <label className="flex items-center gap-2 text-sm text-slate-200 cursor-pointer">
          <input
            type="checkbox"
            className="accent-emerald-500 w-4 h-4"
            checked={fxAmbient}
            onChange={(e) => {
              const v = e.target.checked;
              localStorage.setItem('craftlife_fx_ambient', v ? '1' : '0');
              document.documentElement.setAttribute('data-fx-leds', v ? 'on' : 'off');
              window.dispatchEvent(new CustomEvent('ct-fx-ambient-change'));
              setFxAmbient(v);
            }}
          />
          {t('settings_fx_ambient', 'Lampu ambient LED')}
          <span className="text-[11px] text-slate-500">{t('settings_fx_ambient_desc', 'Pencahayaan LED dekoratif di lingkungan aplikasi (per halaman × tema).')}</span>
        </label>
      </div>

      {/* ===== Parity SettingsPage: ADMIN panel (is_admin gated) ===== */}
      {isAdmin && <AdminDebugPanel />}

      {/* ===== Parity SettingsPage: DATA MANAGEMENT (export/import + backup) ===== */}
      <div className="ct-panel p-5 space-y-4">
        <h3 className="font-bold text-xs text-slate-300 uppercase tracking-wider">{t('settings_data_management', 'Manajemen Data')}</h3>

        <div className="flex flex-col sm:flex-row items-center gap-3">
          <button
            onClick={handleExportData}
            className="ct-btn ct-btn-secondary ct-btn-sm w-full sm:w-auto flex items-center justify-center gap-2"
          >
            <Download className="w-4 h-4 text-sky-400" />
            <span>{t('settings_export_tracker', 'Ekspor Tracker (JSON)')}</span>
          </button>

          {/* A03.5: buka folder unduhan (sesuai permintaan: ekspor harus jelas ke mana) */}
          <button
            onClick={async () => {
              const okOpen = await openDownloadsFolder();
              const info = await downloadTargetInfo();
              showToast(okOpen ? 'success' : 'info', t('download_open_folder', 'Buka folder unduhan'),
                okOpen ? info.dir : t('download_open_failed', 'Folder tidak bisa dibuka otomatis: {dir}').replace('{dir}', info.dir));
            }}
            className="ct-btn ct-btn-secondary ct-btn-sm w-full sm:w-auto flex items-center justify-center gap-2"
          >
            <FolderOpen className="w-4 h-4 text-amber-400" />
            <span>{t('download_open_folder', 'Buka folder unduhan')}</span>
          </button>

          <label className="w-full sm:w-auto px-4 py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 font-bold text-xs border border-slate-700 flex items-center justify-center gap-2 cursor-pointer transition-colors">
            <Upload className="w-4 h-4 text-emerald-400" />
            <span>{t('settings_import_tracker', 'Impor Tracker (JSON)')}</span>
            <input type="file" accept=".json" onChange={handleImportData} className="hidden" />
          </label>

          {/* Parity _manual_backup: tombol Backup Sekarang → db.backup_database() di server */}
          <button
            onClick={handleBackupNow}
            className="ct-btn ct-btn-secondary ct-btn-sm w-full sm:w-auto flex items-center justify-center gap-2"
          >
            <RefreshCcw className="w-4 h-4 text-amber-400" />
            <span>{t('settings_backup_now', 'Backup Sekarang')}</span>
          </button>

          {/* Parity Reset Progress */}
          <button
            onClick={handleResetProgress}
            className="w-full sm:w-auto sm:ml-auto px-4 py-2.5 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 font-bold text-xs border border-rose-500/30 flex items-center justify-center gap-2 transition-colors"
          >
            <Trash2 className="w-4 h-4" />
            <span>{t('settings_reset_btn', 'Reset Progress')}</span>
          </button>
        </div>
        <p className="text-[11px] text-rose-300/70">{t('settings_reset_warning', 'Reset menghapus SEMUA progress tracker (tidak bisa dibatalkan).')}</p>
      </div>

      {/* ===== Parity SettingsPage: UPDATE + DATABASE group ===== */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div className="ct-panel p-5 space-y-2">
          <span className="text-xs font-bold text-slate-300">{t('update_group_title', 'Pembaruan Aplikasi')}</span>
          <p className="text-[11px] text-slate-400">
            {t('update_version', 'Versi: {version}').replace('{version}', appVersion || '…')}
          </p>
          <button
            type="button"
            onClick={handleCheckUpdate}
            className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-slate-200"
          >
            {t('update_check', 'Cek Pembaruan')}
          </button>
        </div>

        <div className="ct-panel p-5 space-y-2">
          <span className="text-xs font-bold text-slate-300 flex items-center gap-2">
            <Database className="w-4 h-4 text-amber-400" /> {t('settings_database', 'Database')}
          </span>
          <p className="text-[11px] text-slate-500 break-all font-mono">
            {t('settings_db_path', 'Lokasi database lokal:')} {dbPath || '…'}
          </p>
          <button
            type="button"
            onClick={handleBackupNow}
            className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-slate-200"
          >
            {t('settings_backup_now', 'Backup Sekarang')}
          </button>
        </div>
      </div>
    </div>
  );
};
