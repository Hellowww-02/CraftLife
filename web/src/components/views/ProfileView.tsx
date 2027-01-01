import React, { useEffect, useMemo, useRef, useState } from 'react';
import { PageSignature } from '../ui/SignatureKit';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useGame } from '../../context/GameContext';
import { apiGet, apiPost, apiUploadFile, apiBase } from '@craftlife/core';
import { life } from '../../api/life';
import { t } from '../../i18n';
import { User, Camera, Trash2, Save, RotateCcw } from 'lucide-react';

/** Daftar class (parity db.AVATAR_CLASSES) sebagai fallback bila katalog gagal dimuat. */
const CLASS_KEYS = ['warrior', 'mage', 'archer', 'healer', 'rogue'];
const DEFAULT_CLASSES = [
  { key: 'warrior', name: 'Warrior', icon: '⚔️', bonus: 'HP+10%, Skill: Shield Bash (10 MP)' },
  { key: 'mage', name: 'Mage', icon: '🧙', bonus: 'XP+8%, Skill: Arcane Surge (15 MP)' },
  { key: 'archer', name: 'Archer', icon: '🏹', bonus: 'Gold+6%, Skill: Gold Shot (10 MP)' },
  { key: 'healer', name: 'Healer', icon: '💊', bonus: 'HP damage -2, Skill: Regenerate +30 HP (20 MP)' },
  { key: 'rogue', name: 'Rogue', icon: '🗡️', bonus: 'Boss damage +3, Skill: Shadow Step (15 MP)' },
];
const AVATAR_OPTIONS = ['🧙‍♂️', '🧝‍♀️', '⚔️', '🛡️', '🏹', '🥷', '🧙‍♀️', '👑', '🐉', '🐺', '🦊', '🦅'];

/** Panel foto profil (parity _ImagePickerDialog PyQt: PNG/JPEG → server
 * normalisasi via Pillow; hapus = kembali ke avatar emoji). */
const ProfilePhotoCard: React.FC<{ lang: string; showToast: (k: any, a: string, b: string) => void }> = ({ lang, showToast }) => {
  const { user, updateUserProfile } = useGame();
  const [photoVersion, setPhotoVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const pick = () => fileRef.current?.click();
  const onFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    setBusy(true);
    try {
      const r: any = await apiUploadFile('profile_photo', f);
      if (r?.ok === false) {
        showToast('info', r?.result?.msg || r?.error || 'upload_failed', '');
        return;
      }
      updateUserProfile({ hasProfilePhoto: true });
      setPhotoVersion((v) => v + 1);
      showToast('success', t('profile_photo_change', 'Ganti Foto'), '');
    } catch (err: any) {
      showToast('info', String(err?.message || err), '');
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm(t('profile_photo_remove_confirm', 'Kembalikan foto profil ke avatar default?'))) return;
    setBusy(true);
    try {
      await life.removeProfilePhoto();
      updateUserProfile({ hasProfilePhoto: false });
      setPhotoVersion((v) => v + 1);
      showToast('success', t('profile_photo_remove', 'Hapus Foto'), '');
    } catch (err: any) {
      showToast('info', String(err?.message || err), '');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ct-panel p-4 space-y-3">
        <div className="text-xs font-bold text-slate-300">{t('profile_photo', lang === 'id' ? 'Foto profil' : 'Profile photo')}</div>
      <div className="flex items-center gap-4">
        <div className="ct-socket w-20 h-20 rounded-2xl overflow-hidden flex items-center justify-center text-4xl shrink-0" style={{ backgroundColor: user.avatarColor ? `${user.avatarColor}33` : undefined }}>
          {user.hasProfilePhoto ? (
            <img
              src={`${apiBase()}/api/profile/photo?v=${photoVersion}`}
              alt="profile"
              className="w-full h-full object-cover"
              onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
            />
          ) : (
            <span>{user.avatarEmoji || '⚔️'}</span>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <button type="button" disabled={busy} onClick={pick}
            className="px-3 py-2 rounded-xl bg-yellow-500 text-slate-950 text-xs font-black flex items-center gap-1.5 disabled:opacity-50">
            <Camera className="w-3.5 h-3.5" /> {t('profile_photo_change', 'Ganti Foto')}
          </button>
          <button type="button" disabled={busy || !user.hasProfilePhoto} onClick={remove}
            className="px-3 py-2 rounded-xl bg-rose-900/60 border border-rose-700/50 text-rose-200 text-xs font-black flex items-center gap-1.5 disabled:opacity-40">
            <Trash2 className="w-3.5 h-3.5" /> {t('profile_photo_remove', 'Hapus Foto')}
          </button>
        </div>
        <input ref={fileRef} type="file" accept="image/png,image/jpeg" className="hidden" onChange={onFile} />
      </div>
    </div>
  );
};

/** Panel 🎖️ Title (parity _fill_title_cb PyQt): yang terbuka bisa dipilih,
 * yang terkunci tampil sebagai hint (maks 4). */
const ProfileTitleCard: React.FC<{ lang: string; showToast: (k: any, a: string, b: string) => void }> = ({ lang, showToast }) => {
  const { user, updateUserProfile } = useGame();
  const [state, setState] = useState<any>(null);
  const [sel, setSel] = useState(user.selectedTitle || '');

  useEffect(() => {
    life.profileTitles()
      .then((d) => {
        if (d?.ok === false) return;
        setState(d);
        setSel(d?.selectedTitle ?? user.selectedTitle ?? '');
      })
      .catch(() => setState(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const titles: any[] = Array.isArray(state?.titles) ? state.titles : [];
  const unlocked = titles.filter((t0) => t0.unlocked);
  const lockedHints = titles
    .filter((t0) => !t0.unlocked)
    .map((t0) =>
      t('title_locked_hint', '🔒 {name} — butuh {target} (kamu: {current})')
        .replace('{name}', String(t0.name))
        .replace('{target}', String(t0.target))
        .replace('{current}', String(t0.current))
    )
    .slice(0, 4);

  const apply = async (key: string) => {
    setSel(key);
    try {
      const r: any = await life.selectTitle(key);
      if (r?.ok === false) {
        showToast('info', r?.error || 'title_locked', '');
        setSel(user.selectedTitle || '');
        return;
      }
      updateUserProfile({ selectedTitle: key });
      showToast('success', key || t('title_none', '(Tanpa gelar)'), '');
    } catch (err: any) {
      showToast('info', String(err?.message || err), '');
    }
  };

  return (
    <div className="ct-panel p-4 space-y-2">
      <label className="block text-xs font-bold text-slate-300">
        {t('title_selector_label', '🎖️ Gelar Profil (tampil di leaderboard):')}
      </label>
      <select value={sel} onChange={(e) => apply(e.target.value)}
        className="ct-input w-full px-3 py-2 rounded-xl text-sm">
        <option value="">{t('title_none', '(Tanpa gelar)')}</option>
        {unlocked.map((t0) => (
          <option key={t0.key} value={t0.key}>{t0.name}</option>
        ))}
      </select>
      {lockedHints.map((h, i) => (
        <p key={i} className="text-[10px] text-slate-500 leading-snug"
          dangerouslySetInnerHTML={{ __html: h.replace(/</g, '&lt;') }} />
      ))}
    </div>
  );
};

const TalentPanel: React.FC<{ lang: string; showToast: (k: any, a: string, b: string) => void }> = ({ lang, showToast }) => {
  const { user: talentUser } = useGame();
  const [state, setState] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const text = (key: string, id: string, en: string, vars: Record<string, string | number> = {}) => {
    let result = t(key, lang === 'id' ? id : en);
    for (const [name, value] of Object.entries(vars)) result = result.split(`{${name}}`).join(String(value));
    return result;
  };
  const load = async () => {
    setFailed(false);
    try {
      const response = await apiGet<any>('/api/profile/talents');
      setState(response.talents || response.result || response);
    } catch { setFailed(true); }
    finally { setLoading(false); }
  };
  useEffect(() => { setLoading(true); void load(); }, [lang, talentUser.heroClass]);
  const unlock = async (node: any) => {
    if (busy) return;
    setBusy(node.key);
    try {
      const response = await apiPost<any>('/api/profile/talent', { key: node.key });
      const result = response?.result || response;
      showToast(result?.ok ? 'success' : 'info', result?.msg || text('d08_unlock_error','Talent tidak dapat dibuka.','Could not unlock talent.'), '');
      await load();
    } catch (e: any) { showToast('info', String(e?.message || e), ''); }
    finally { setBusy(null); }
  };
  const tiers = state?.tiers || {};
  return <section className="ct-talent-tree" aria-labelledby="talent-tree-title" aria-busy={loading || !!busy}>
    <header className="ct-talent-header">
      <div><p className="ct-talent-eyebrow">✦ {state?.class ? t(`class_${state.class}_name`, state.class) : '—'}</p>
        <h3 id="talent-tree-title" className="text-lg font-black">{text('d08_title','Pohon Talent','Talent Tree')}</h3>
        <p className="text-sm text-slate-300">{text('d08_subtitle','Pilih jalur kekuatan untuk class aktifmu.','Choose a path of strength for your active class.')}</p></div>
      <div className="ct-talent-points"><strong>{state?.points ?? '—'}</strong><span>{text('d08_points','Poin tersedia','Available points')}</span></div>
    </header>
    <p className="text-xs text-slate-300">{text('d08_cadence','Dapatkan satu poin di setiap kelipatan 5 di atas level tertinggi yang tercatat.','Earn one point at each five-level milestone above your recorded highest level.')}</p>
    <p className="text-xs text-slate-300">{text('d08_local_only','Talent tersimpan lokal; sinkronisasi antar perangkat akan hadir nanti.','Talents are stored locally; cross-device sync will come later.')}</p>
    {loading && <p role="status">{text('d08_loading','Memuat talent…','Loading talents…')}</p>}
    {failed && <div role="alert" className="text-rose-300">{text('d08_load_error','Talent tidak dapat dimuat.','Could not load talents.')} <button type="button" className="underline" onClick={() => void load()}>{text('d08_retry','Coba lagi','Try again')}</button></div>}
    {state && <div className="ct-talent-graph">{[1,2,3].map(tier => <section key={tier} className="ct-talent-tier" aria-label={text('d08_tier','Tingkat {tier}','Tier {tier}',{tier})}>
      <div className="ct-talent-tier-head"><strong>{text('d08_tier','Tingkat {tier}','Tier {tier}',{tier})}</strong><span>{text('d08_level_required','Level {level}','Level {level}',{level:tier * 5})}</span></div>
      <div className="ct-talent-nodes">{(tiers[tier] || []).map((node: any) => {
        const reason = node.lock_reason;
        const reasonText = reason === 'level' ? text('d08_need_level','Memerlukan level {level}.','Requires level {level}.',{level:node.tier_req_level})
          : reason === 'prereq' ? text('d08_prereq','Buka satu talent tingkat {tier} terlebih dahulu.','First unlock one tier {tier} talent.',{tier:tier-1})
          : reason === 'points' ? text('d08_no_points','Poin belum cukup.','Not enough points.') : '';
        return <article key={node.key} className={`ct-talent-node ${node.unlocked ? 'ct-talent-node--unlocked' : ''}`}>
          <div className="flex gap-3 items-start"><span className="ct-talent-icon" aria-hidden="true">{node.icon}</span><div className="min-w-0"><h4 className="font-black break-words">{node.name}</h4><p className="text-sm text-slate-300">{node.desc}</p></div></div>
          <div className="ct-talent-node-foot"><span className="text-xs text-slate-300">{text('d08_cost','Biaya: {cost} poin','Cost: {cost} point(s)',{cost:node.cost ?? 1})}</span>
            {node.unlocked ? <strong className="text-xs text-emerald-300">✓ {text('d08_unlocked','Terbuka','Unlocked')}</strong> : <button type="button" disabled={!!busy || !node.can_unlock} onClick={() => void unlock(node)} className="ct-btn ct-btn-gold ct-btn-sm min-h-10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-300">{busy === node.key ? text('d08_unlocking','Membuka…','Unlocking…') : text('d08_unlock','Buka talent','Unlock talent')}</button>}</div>
          {reasonText && <p className="text-xs text-slate-300">{reasonText}</p>}
        </article>;
      })}</div>
    </section>)}</div>}
  </section>;
};

/** Rebirth info + conditions + type-to-confirm (parity ProfilePage._rebirth). */
const RebirthCard: React.FC<{ lang: string; showToast: (k: any, a: string, b: string) => void }> = ({ lang, showToast }) => {
  const { user, rebirthCharacter, updateUserProfile } = useGame();
  const [status, setStatus] = useState<any>(null);
  const [modalOpen, setModalOpen] = useState(false);
  useEscapeClose(modalOpen, () => setModalOpen(false));
  const [confirmText, setConfirmText] = useState('');

  const load = () => {
    apiGet<any>('/api/profile/rebirth/status').then((r) => setStatus(r?.ok ? r : null)).catch(() => setStatus(null));
  };
  useEffect(() => { load(); }, []);
  useEffect(() => {
    // freskan setelah rebirth (user.rebirthCount berubah)
    if (user && status && user.rebirthCount !== status.rebirthCount) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.rebirthCount]);

  const conds = status?.conditions || {};
  const rows: { key: string; lbl: string }[] = [
    { key: 'achievements', lbl: t('profile_rebirth_cond_achievements', '🏆 Achievement: {count} / {need}') },
    { key: 'level', lbl: t('profile_rebirth_cond_level', '⭐ Level: {level} / {need}') },
    { key: 'pets', lbl: t('profile_rebirth_cond_pets', '🐾 Pet: {count} / {need}') },
    { key: 'items', lbl: t('profile_rebirth_cond_items', '🎒 Item: {count} / {need}') },
  ];
  const fill = (lbl: string, c: any) =>
    lbl
      .replace('{count}', String(c?.count ?? 0))
      .replace('{need}', String(c?.need ?? 0))
      .replace('{level}', String(c?.count ?? 0));

  const doRebirth = () => {
    if (confirmText.trim().toUpperCase() !== 'REBIRTH') {
      showToast('info', t('reset_confirm_invalid', 'Teks konfirmasi tidak sesuai.'), '');
      return;
    }
    rebirthCharacter();
    setModalOpen(false);
    setConfirmText('');
  };

  return (
    <div className="rounded-2xl border border-violet-500/30 bg-violet-950/20 p-4 space-y-2">
      <div className="flex items-center gap-2 text-sm font-black text-violet-200">
        <User className="w-4 h-4" /> {t('profile_rebirth_title', '🔄 Rebirth')}
      </div>
      <p className="text-xs text-violet-300/90">
        {t('profile_rebirth_info', 'Rebirth: {count} kali  |  Bonus XP: +{xp_bonus}%  |  Bonus Gold: +{gold_bonus}%')
          .replace('{count}', String(status?.rebirthCount ?? user.rebirthCount ?? 0))
          .replace('{xp_bonus}', String(status?.xpBonus ?? 0))
          .replace('{gold_bonus}', String(status?.goldBonus ?? 0))}
      </p>

      <div className="space-y-1 text-[11px]">
        {rows.map((r) => {
          const c = conds[r.key];
          const met = c?.met;
          return (
            <div key={r.key} className={`flex items-center gap-1.5 ${met ? 'text-emerald-400' : 'text-rose-400'}`}>
              <span>{met ? '✅' : '❌'}</span>
              <span>{fill(r.lbl, c)}</span>
            </div>
          );
        })}
      </div>

      <button
        type="button"
        onClick={() => { load(); setModalOpen(true); }}
        className="px-4 py-2 rounded-xl bg-violet-500 text-slate-950 text-xs font-black disabled:opacity-50"
        disabled={status ? !status.canRebirth : false}
      >
        {t('profile_rebirth_btn', '🌀 Lakukan Rebirth')}
      </button>

      {modalOpen && (
        <div className="ct-backdrop fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="ct-dialog max-w-md w-full p-6 space-y-4">
            <h3 className="text-lg font-black text-slate-100 flex items-center gap-2"><RotateCcw className="w-4 h-4 text-violet-400" /> {t('profile_rebirth_confirm_title', 'Konfirmasi Rebirth')}</h3>
            <p className="text-sm font-bold text-rose-300">{t('profile_rebirth_confirm_warning', 'Anda yakin ingin melakukan Rebirth?')}</p>
            <p className="text-xs text-slate-400 leading-relaxed">{t('profile_rebirth_confirm_detail', 'Progres akan direset, tetapi inventory, pet, task, dan folder dipertahankan.')}</p>
            <p className="text-xs text-emerald-300">{t('profile_rebirth_confirm_benefit', '✅ +{xp}% XP  ·  +{gold}% Gold  (permanen)').replace('{xp}', '10').replace('{gold}', '5')}</p>
            <div>
              <label className="block text-xs font-bold text-slate-300 mb-1">{t('reset_confirm_type_label', 'Ketik untuk mengonfirmasi')}</label>
              <input
                value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)}
                placeholder={t('profile_rebirth_confirm_placeholder', 'REBIRTH')}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-slate-100 text-sm"
              />
            </div>
            <div className="flex items-center justify-end gap-2 pt-1">
              <button type="button" onClick={() => { setModalOpen(false); setConfirmText(''); }} className="ct-btn ct-btn-secondary ct-btn-sm">
                {t('btn_cancel', lang === 'id' ? 'Batal' : 'Cancel')}
              </button>
              <button type="button" onClick={doRebirth} className="px-4 py-2 rounded-xl bg-violet-500 text-slate-950 font-bold">
                {t('profile_rebirth_confirm_btn', '🌀 Rebirth')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

/** Mirror ProfilePage: identitas, class, rebirth, redeem — bukan Settings. */
export const ProfileView: React.FC<{ onOpenSettings?: () => void }> = ({ onOpenSettings }) => {
  const { user, lang, inventory, userPets, habits, dailies, quests, updateUserProfile, showToast, today, applyLive } = useGame();
  const [name, setName] = useState(user.displayName || user.name || '');
  const [bio, setBio] = useState(user.bio || '');
  const [emoji, setEmoji] = useState(user.avatarEmoji || user.avatar || '⚔️');
  const [heroClass, setHeroClass] = useState(CLASS_KEYS.includes(String(user.heroClass || user.avatarClass || 'warrior').toLowerCase()) ? String(user.heroClass || user.avatarClass || 'warrior').toLowerCase() : 'warrior');
  const [classes, setClasses] = useState<any[]>([]);
  const [code, setCode] = useState('');
  const [oldPw, setOldPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [lockPw, setLockPw] = useState('');
  const [secQ, setSecQ] = useState('1');
  const [secA, setSecA] = useState('');
  const [backupCodes, setBackupCodes] = useState<string[] | null>(null);
  const [locked, setLocked] = useState(Boolean(user.locked));

  // Sinkronkan status lock saat user object dari snapshot berubah (mis. setelah
  // lock/unlock di tempat lain, atau pindah akun).
  useEffect(() => { setLocked(Boolean(user.locked)); }, [user.locked]);

  // Katalog kelas (parity db.AVATAR_CLASSES) untuk select hero class.
  useEffect(() => {
    apiGet<any>('/api/catalog/avatar-classes')
      .then((d) => setClasses(d.classes || d.items || []))
      .catch(() => setClasses([]));
  }, []);

  // Sisa hari cooldown ganti class (parity db.change_class: 7 hari).
  const classCooldownDays = useMemo(() => {
    const lc = String((user as any).lastClassChange || '').slice(0, 10);
    const todayStr = String(today || '').slice(0, 10);
    if (!lc || !todayStr) return 0;
    const a = new Date(`${lc}T00:00:00`).getTime();
    const b = new Date(`${todayStr}T00:00:00`).getTime();
    if (Number.isNaN(a) || Number.isNaN(b)) return 0;
    const days = Math.floor((b - a) / 86400000);
    const remaining = 7 - days;
    return remaining > 0 ? remaining : 0;
  }, [user, today]);

  // Class kunci aktual yang tersimpan (untuk rollback UI saat cooldown menolak).
  const currentClassKey = CLASS_KEYS.includes(String(user.heroClass || '').toLowerCase())
    ? String(user.heroClass).toLowerCase()
    : 'warrior';

  // P24: class diubah lewat /api/profile/class (db.change_class → cooldown 7 hari ter-enforce).
  // Simpan identitas lewat /api/settings TANPA heroClass, agar class tidak bypass cooldown.
  const save = () => {
    updateUserProfile({ displayName: name, name, bio, avatarEmoji: emoji, avatar: emoji });
    apiPost('/api/settings', { displayName: name, bio, avatar: emoji }).catch(() => undefined);
    showToast('success', t('web_profile_saved', 'Profil tersimpan!'), '');
  };

  const changeClass = (cls: string) => {
    if (cls === currentClassKey) return;
    if (!window.confirm(t('d08_class_confirm', lang === 'id'
      ? 'Ganti class akan menghapus semua talent dan poin yang tersedia. Poin baru hanya didapat pada kelipatan 5 di atas level tertinggi yang tercatat. Lanjutkan?'
      : 'Changing class removes all talents and available points. New points are earned only at five-level milestones above your recorded highest level. Continue?'))) return;
    setHeroClass(cls);
    apiPost<any>('/api/profile/class', { class: cls, confirmTalentForfeit: true })
      .then((r) => {
        const inner = r?.result || {};
        // Backend _ok_payload: ok top-level selalu true; keberhasilan sebenarnya di result.ok
        if (r?.ok === false || inner.ok === false) {
          showToast('info', inner.msg || r?.error || 'class_change_failed', '');
          setHeroClass(currentClassKey);
          return;
        }
        updateUserProfile({ heroClass: cls, avatarClass: cls as any, lastClassChange: today });
        showToast('success', inner.msg || cls, '');
      })
      .catch((e) => {
        showToast('info', String(e?.error || e?.message || e), '');
        setHeroClass(currentClassKey);
      });
  };

  return (
    <div className="space-y-6 w-full mx-auto max-w-2xl">
      {/* I04 (v1.7.2): Signature Profile — pola 'wave' (garis hidup/identitas) */}
      <PageSignature
        icon={<User className="w-6 h-6" />}
        title={t('page_profile_title', 'Profile')}
        tagline={t('page_profile_subtitle', 'Identitas, keamanan, dan progres karakter')}
        accent="#facc15"
        pattern="wave"
      />

      {/* ===== P51: badge ADMIN (parity ProfilePage.admin_badge / admin_mode_active) ===== */}
      {Boolean((user as any).isAdmin) && (
        <div className="rounded-xl bg-[#2a0808] border border-[#e05050]/40 text-[#e05050] text-[11px] font-black text-center px-3 py-2.5 whitespace-pre-line">
          {t('admin_mode_active', '🔒 MODE ADMIN AKTIF 🔒\nAkun ini berdiri sendiri: tidak muncul di leaderboard, tidak bisa berteman, tidak bisa join guild, tidak bisa chat.')}
        </div>
      )}

      {/* ===== P31: Hero Customization & Class (dipindah dari Settings — parity ProfilePage) ===== */}
      <div className="rounded-3xl bg-slate-900 border border-slate-800 p-6 space-y-5">
        <div className="flex items-center gap-2 pb-1 border-b border-slate-800">
          <User className="w-4 h-4 text-yellow-400" />
          <span className="font-bold text-sm text-slate-200">{t('web_hero_custom', 'Kustomisasi Karakter & Kelas')}</span>
        </div>

        {/* Identitas ringkas */}
        <div className="flex items-center gap-3">
          <div className="ct-socket w-12 h-12 rounded-2xl text-3xl flex items-center justify-center" style={{ backgroundColor: user.avatarColor ? `${user.avatarColor}33` : undefined }}>{emoji}</div>
          <div className="min-w-0">
            <div className="text-base font-black truncate">{user.displayName || user.name || user.username}</div>
            <div className="text-[11px] text-slate-400">@{user.username} · Lv {user.level}</div>
          </div>
          {onOpenSettings && (
            <button type="button" onClick={onOpenSettings} className="ct-btn ct-btn-secondary ct-btn-sm ml-auto">
              {t('nav_settings', lang === 'id' ? 'Pengaturan' : 'Settings')}
            </button>
          )}
        </div>

        {/* Avatar emoji */}
        <div>
          <label className="block text-slate-300 font-semibold mb-2 text-xs">{t('web_hero_avatar', 'Avatar')}</label>
          <div className="flex items-center gap-2 flex-wrap">
            {AVATAR_OPTIONS.map((av) => (
              <button
                key={av}
                type="button"
                onClick={() => setEmoji(av)}
                className={`w-11 h-11 rounded-2xl text-2xl flex items-center justify-center transition-all ${
                  emoji === av
                    ? 'bg-yellow-500/20 border-2 border-yellow-400 scale-105 shadow-md shadow-yellow-500/20'
                    : 'bg-slate-800 border border-slate-700 hover:bg-slate-700'
                }`}
              >
                {av}
              </button>
            ))}
          </div>
        </div>

        {/* Warna avatar (parity profile_color) */}
        <div>
          <label className="block text-slate-300 font-semibold mb-2 text-xs">{t('profile_color', '🎨 Warna Avatar')}</label>
          <div className="flex flex-wrap gap-2">
            {['#5a8a2e', '#d04020', '#4da6ff', '#f0a800', '#9a50e0', '#4dd9e0', '#e8e8e8', '#ff6a00'].map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => {
                  apiPost('/api/settings', { avatarColor: c }).catch(() => undefined);
                  updateUserProfile({ avatarColor: c });
                  showToast('success', c, '');
                }}
                className={`w-8 h-8 rounded-lg border ${user.avatarColor === c ? 'border-yellow-400 ring-2 ring-yellow-400/40' : 'border-slate-700'}`}
                style={{ background: c }}
              />
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="block text-slate-300 font-semibold mb-1 text-xs">{t('web_hero_name', 'Nama Pahlawan')}</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="ct-input w-full px-3 py-2 rounded-xl text-slate-100 focus:border-transparent"
            />
          </div>
          <div>
            <label className="block text-slate-300 font-semibold mb-1 text-xs">{t('web_hero_class', 'Kelas Karakter')}</label>
            <select
              value={heroClass}
              onChange={(e) => changeClass(e.target.value)}
              className="ct-input w-full px-3 py-2 rounded-xl text-slate-100 focus:border-transparent"
            >
              {(classes.length ? classes : DEFAULT_CLASSES).map((c: any) => (
                <option key={c.key} value={c.key}>
                  {c.icon ? `${c.icon} ` : ''}{c.name}{c.bonus ? ` — ${c.bonus}` : ''}
                </option>
              ))}
            </select>
          </div>
        </div>

        {classCooldownDays > 0 && (
          <p className="text-[11px] text-amber-300/90 bg-amber-500/5 border border-amber-500/20 rounded-lg px-3 py-2">
            {t('profile_class_cooldown_hint', '⏳ Ganti class berikutnya tersedia dalam {days} hari.').replace('{days}', String(classCooldownDays))}
          </p>
        )}

        <div>
          <label className="block text-slate-300 font-semibold mb-1 text-xs">{t('web_hero_bio', 'Bio / Motto')}</label>
          <input
            type="text"
            value={bio}
            onChange={(e) => setBio(e.target.value)}
            placeholder={t('ph_e_g_master_of_habits_conqueror_of_procra', 'e.g. Master of habits, conqueror of procrastination.')}
            className="ct-input w-full px-3 py-2 rounded-xl text-slate-100 focus:border-transparent"
          />
        </div>

        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={save}
            className="ct-btn ct-btn-gold ct-btn-sm inline-flex items-center gap-1"
          >
            <Save className="w-3.5 h-3.5" /> {t('web_profile_save', 'Simpan Perubahan')}
          </button>
        </div>
      </div>

      {/* P3 parity ProfilePage: foto profil (ubah/hapus, normalisasi server) */}
      <ProfilePhotoCard lang={lang} showToast={showToast} />

      {/* P3 parity ProfilePage: 🎖️ pemilihan gelar profil */}
      <ProfileTitleCard lang={lang} showToast={showToast} />

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center">
        {[
          ['HP', `${user.hp}/${user.maxHp}`],
          ['MP', `${user.mp}/${user.maxMp}`],
          ['Gold', String(user.gold)],
          ['XP', `${user.xp}/${user.xpToNextLevel}`],
          ['Habits', String(habits.length)],
          ['Dailies', String(dailies.length)],
          ['Quests', String(quests.length)],
          ['Pets', String(userPets.length)],
          ['Sport Lv', String(user.sportLevel || 1)],
          ['Rebirth', String(user.rebirthCount || 0)],
          ['Gems', String(user.gems || 0)],
          ['Inv', String(inventory.length)],
        ].map(([k, v]) => (
          <div key={k} className="ct-panel p-3">
            <div className="text-[10px] uppercase text-slate-500">{k}</div>
            <div className="font-black">{v}</div>
          </div>
        ))}
      </div>

      <RebirthCard lang={lang} showToast={showToast} />

      <TalentPanel lang={lang} showToast={showToast} />

      <div className="ct-panel p-4 space-y-2">
        <div className="text-xs font-bold text-slate-300">{t('profile_security', '🔐 Pertanyaan Keamanan (untuk reset password)')}</div>
        <select
          value={secQ}
          onChange={(e) => setSecQ(e.target.value)}
          className="ct-input w-full px-3 py-2 rounded-xl text-xs"
        >
          {Array.from({ length: 7 }, (_, i) => i + 1).map((i) => (
            <option key={i} value={String(i)}>{t(`security_q${i}`, `Q${i}`)}</option>
          ))}
        </select>
        <p className="text-xs text-slate-400">{t('d01_answer_hint', 'Case, characters, and spaces matter. Store your answer safely.')}</p>
        <input type="password" aria-label={t('profile_security_answer', 'Security answer')} value={secA} onChange={(e) => setSecA(e.target.value)} placeholder={t('profile_security_answer', 'Jawaban (simpan baik-baik)')} className="ct-input w-full px-3 py-2 rounded-xl text-xs" />
        <button
          type="button"
          onClick={() => {
            if (!secA.trim()) {
              showToast('info', t('security_questions_not_empty', 'Jawaban tidak boleh kosong'), '');
              return;
            }
            apiPost('/api/profile/security', { question: secQ, answer: secA }).then((r: any) => {
              showToast('success', t('security_questions_saved', 'Pertanyaan keamanan berhasil disimpan!'), '');
              setSecA('');
            }).catch((e) => showToast('info', String(e?.message || e), ''));
          }}
          className="ct-btn ct-btn-secondary ct-btn-sm"
        >
          {t('profile_save_security_btn', 'Simpan Pertanyaan Keamanan')}
        </button>

        <div className="pt-1 border-t border-slate-800" />
        <div className="text-xs font-bold text-slate-300">{t('backup_codes_title', 'Kode Cadangan')}</div>
        <p className="text-[11px] text-slate-400 leading-relaxed">{t('backup_codes_intro', 'Kode Cadangan Anda (simpan baik-baik, jangan sampai hilang):')}</p>
        {backupCodes && (
          <div className="rounded-xl bg-slate-950 border border-amber-500/40 p-3 space-y-1">
            {Array.isArray(backupCodes) && backupCodes.map((c, i) => (
              <div key={i} className="text-xs font-mono text-amber-200">{i + 1}. {c}</div>
            ))}
            <button
              type="button"
              onClick={() => {
                try {
                  navigator.clipboard?.writeText(backupCodes.join('\n'));
                  showToast('success', t('backup_codes_copy', 'Salin kode'), '');
                } catch { /* clipboard unavailable */ }
              }}
              className="ct-btn ct-btn-sm mt-1 bg-amber-500/20 text-amber-300 text-[11px]"
            >
              {t('backup_codes_copy', 'Salin kode')}
            </button>
          </div>
        )}
        <p className="text-[10px] text-rose-400/90 leading-relaxed">{t('backup_codes_warning', 'Setiap kode hanya bisa dipakai SEKALI untuk reset password. Simpan di tempat aman!')}</p>
        <button
          type="button"
          onClick={() => {
            apiPost<any>('/api/profile/backup-codes', {}).then((r) => {
              const codes = r.result || r.codes || [];
              setBackupCodes(Array.isArray(codes) ? codes : String(codes).split(/\s+/).filter(Boolean));
            }).catch((e) => showToast('info', String(e?.message || e), ''));
          }}
          className="px-3 py-2 rounded-xl bg-amber-500 text-slate-950 text-xs font-black"
        >
          {t('generate_backup_codes', lang === 'id' ? 'Generate kode cadangan' : 'Generate backup codes')}
        </button>
      </div>

      {/* Account security: change password + lock/unlock (parity with PyQt) */}
      <div className="ct-panel p-4 space-y-2">
        <div className="text-xs font-bold text-slate-300">{t('account_security', lang === 'id' ? 'Keamanan Akun' : 'Account Security')}</div>
        <div className="grid sm:grid-cols-2 gap-2">
          <input type="password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} placeholder={t('old_password', lang === 'id' ? 'Kata sandi lama' : 'Current password')} className="px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs" />
          <input type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder={t('new_password', lang === 'id' ? 'Kata sandi baru (min. 8)' : 'New password (min. 8)')} className="px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs" />
        </div>
        <button
          type="button"
          onClick={() => {
            apiPost<any>('/api/profile/password', { oldPassword: oldPw, newPassword: newPw }).then((r) => {
              showToast(r.ok ? 'success' : 'info', r.result?.msg || r.error || 'password', '');
              if (r.ok) { setOldPw(''); setNewPw(''); }
            }).catch((e) => showToast('info', String(e?.message || e), ''));
          }}
          className="ct-btn ct-btn-secondary ct-btn-sm"
        >
          {t('change_password', lang === 'id' ? 'Ganti kata sandi' : 'Change password')}
        </button>
        <div className="pt-2 border-t border-slate-800" />
        <div className="text-xs font-bold text-slate-300">{t('profile_lock_account', '🔒 Lock Akun (Freeze Tracking)')}</div>
        {locked ? (
          <>
            <p className="text-[11px] font-bold text-rose-300">{t('profile_account_locked', '🔒 Akun sedang di-LOCK. Tracking dinonaktifkan.')}</p>
            <div className="flex gap-2">
              <input type="password" value={lockPw} onChange={(e) => setLockPw(e.target.value)} placeholder={t('profile_unlock_confirm', 'Masukkan password untuk membuka lock:')} className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs" />
              <button
                type="button"
                onClick={() => {
                  apiPost<any>('/api/profile/lock', { unlock: true, password: lockPw }).then((r: any) => {
                    if (r?.ok) { showToast('success', 'unlocked', ''); setLockPw(''); setLocked(false); }
                    else { showToast('info', r?.result?.msg || r?.error || 'unlock_failed', ''); }
                  }).catch((e) => showToast('info', String(e?.message || e), ''));
                }}
                className="px-3 py-2 rounded-xl bg-emerald-600 text-white text-xs font-bold"
              >
                {t('profile_unlock_account', '🔓 Buka Lock Akun')}
              </button>
            </div>
          </>
        ) : (
          <div className="flex gap-2">
            <input type="password" value={lockPw} onChange={(e) => setLockPw(e.target.value)} placeholder={t('profile_lock_confirm', 'Masukkan password untuk mengunci akun:')} className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs" />
            <button
              type="button"
              onClick={() => {
                apiPost<any>('/api/profile/lock', { password: lockPw }).then((r: any) => {
                  if (r?.ok) { showToast('success', 'locked', ''); setLockPw(''); setLocked(true); }
                  else { showToast('info', r?.result?.msg || r?.error || 'lock_failed', ''); }
                }).catch((e) => showToast('info', String(e?.message || e), ''));
              }}
              className="px-3 py-2 rounded-xl bg-rose-600 text-white text-xs font-bold"
            >
              {t('profile_lock_account', '🔒 Lock Akun')}
            </button>
          </div>
        )}
      </div>

      <div className="ct-panel p-4 space-y-2">
        <div className="text-xs font-bold text-slate-300">{t('redeem_code', lang === 'id' ? 'Kode redeem' : 'Redeem code')}</div>
        <div className="flex gap-2">
          <input value={code} onChange={(e) => setCode(e.target.value)} className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs" />
          <button
            type="button"
            onClick={() => {
              // P47: alur password kode admin digerakkan SERVER. Coba tanpa password
              // dulu — bila kode bertipe admin, server membalas error
              // 'admin_redeem_password_required' → prompt password → ulangi.
              // (Sebelumnya frontend meng-hardcode /^ADMINADMINADMIN$/ sehingga kode
              // admin kustom tidak pernah diminta passwordnya.)
              const doRedeem = (password?: string) => {
                apiPost<any>('/api/profile/redeem', { code, ...(password !== undefined ? { password } : {}) }).then((r) => {
                  // P47: status sukses/gagal dibaca dari result DALAMAN — envelope
                  // luar selalu ok:true (200) walau redeem gagal, jadi dulu toast
                  // gagal tampil sebagai "success".
                  const res = r?.result || {};
                  showToast(res.ok ? 'success' : 'info', res.msg || r?.error || 'redeem', '');
                  // P51: merge snapshot (termasuk user.isAdmin) SEGERA — akun admin
                  // aktif tanpa reload (parity PyQt _check_admin_panel).
                  if (res.ok) { setCode(''); applyLive(r); }
                }).catch((e: any) => {
                  const err = String(e?.message || e);
                  if (err === 'admin_redeem_password_required') {
                    showToast('info', t('redeem_admin_password_required', 'Kode admin terdeteksi — masukkan password akun kamu untuk menyelesaikan penukaran.'), '');
                    const pwd = window.prompt(t('redeem_admin_password_prompt', 'Masukkan password akun untuk menukar kode admin:'), '');
                    if (pwd === null || pwd === '') return;
                    doRedeem(pwd);
                    return;
                  }
                  if (err === 'admin_redeem_password_wrong') {
                    showToast('info', t('redeem_admin_password_wrong', 'Password salah.'), '');
                    return;
                  }
                  showToast('info', err, '');
                });
              };
              doRedeem();
            }}
            className="px-3 py-2 rounded-xl bg-emerald-500 text-slate-950 text-xs font-black"
          >
            Redeem
          </button>
        </div>
      </div>
    </div>
  );
};
