import React, { useEffect, useState } from 'react';
import { apiPost, apiGet } from '@craftlife/core';
import { t } from '../../i18n';

export const LoginView: React.FC<{ onAuthed: () => void }> = ({ onAuthed }) => {
  const [mode, setMode] = useState<'login' | 'register' | 'reset'>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [bio, setBio] = useState('');
  const [avatarClass, setAvatarClass] = useState('warrior');
  const [classes, setClasses] = useState<Record<string, { name: string; icon: string; bonus: string }>>({});
  const [backupCode, setBackupCode] = useState('');
  // P24: metode reset (parity PyQt reset dialog — security answer atau backup code)
  const [resetMethod, setResetMethod] = useState<'backup' | 'security'>('backup');
  const [secAnswer, setSecAnswer] = useState('');
  const [newAnswer, setNewAnswer] = useState('');
  const [question, setQuestion] = useState<{ label: string; username: string; legacy: boolean } | null>(null);
  const [notice, setNotice] = useState('');

  const loadQuestion = async () => {
    setError(''); setQuestion(null); setBusy(true);
    try {
      const result = await apiPost<any>('/api/auth/security-question', { username });
      setQuestion({ label: result.questionKey ? t(result.questionKey, result.questionKey) : result.question,
        username: username.trim().toLowerCase(), legacy: !!result.legacy });
    } catch (e: any) {
      setError(e?.message === 'rate_limited' ? t('d01_rate_limited', 'Too many attempts. Wait and try again.') : t('d01_question_unavailable', 'Question unavailable.'));
    } finally { setBusy(false); }
  };


  // Parity _register_tab: combobox class dari db.AVATAR_CLASSES (name + bonus).
  useEffect(() => {
    if (mode !== 'register') return;
    apiGet<any>('/api/catalog/avatar-classes')
      .then((d) => { if (d?.classes) setClasses(d.classes); })
      .catch(() => undefined);
  }, [mode]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      if (mode === 'reset') {
        if (resetMethod === 'security' && (!question || question.username !== username.trim().toLowerCase())) {
          setError(t('d01_question_unavailable', 'Show your security question first.')); return;
        }
        if (resetMethod === 'security' && question?.legacy && !newAnswer.trim()) {
          setError(t('d01_new_answer_required', 'Enter a new security answer to continue.')); return;
        }
        // P24: kirim method + code (backup) atau answer (security) sesuai pilihan.
        const res = await apiPost<any>('/api/auth/reset', {
          username, password, method: resetMethod,
          ...(resetMethod === 'security' ? { answer: secAnswer, ...(question?.legacy ? { newAnswer } : {}) } : { code: backupCode }),
        });
        if (!res?.ok) {
          setError(res?.error || 'reset_failed');
          return;
        }
        setMode('login');
        setNotice(t('d01_reset_success', 'Password changed. Please sign in.'));
        setSecAnswer(''); setNewAnswer(''); setPassword(''); setQuestion(null);
        setError('');
        return;
      }
      const path = mode === 'login' ? '/api/auth/login' : '/api/auth/register';
      const res = await apiPost<any>(path, { username, password, displayName, ...(mode === 'register' ? { bio, avatarClass } : {}) });
      if (!res?.ok) {
        setError(res?.error || res?.result?.msg || t('web_login_failed_fallback', 'Gagal masuk'));
        return;
      }
      if (res.token) {
        try {
          sessionStorage.setItem('craftlife_token', res.token);
        } catch {
          /* ignore */
        }
      }
      onAuthed();
    } catch (err: any) {
      setError(mode === 'reset' ? (err?.message === 'rate_limited' ? t('d01_rate_limited', 'Too many attempts. Wait and try again.') : t('d01_recovery_failed', 'Recovery failed. Check your details or use a backup code.')) : String(err?.message || err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4 ct-app">
      <form
        onSubmit={submit}
        className="w-full max-w-sm rounded-3xl bg-slate-900 border border-slate-800 p-6 space-y-4 shadow-xl ct-surface ct-pop"
      >
        <div>
          <h1 className="text-xl font-black text-emerald-300 ct-title ct-gradient-text">{t('app_logo', 'CraftLife')}</h1>
          <p className="text-xs text-slate-400 mt-1">
            {mode === 'login'
              ? t('web_login_subtitle', 'Masuk ke petualanganmu')
              : t('web_register_subtitle', 'Buat akun petualang baru')}
          </p>
        </div>
        <input
          className="ct-input w-full px-3 py-2 rounded-xl text-sm"
          placeholder={t('web_username', 'Username')}
          value={username}
          onChange={(e) => { setUsername(e.target.value); setQuestion(null); }}
          autoComplete="username"
        />
        {mode === 'register' && (
          <>
            <input
              className="ct-input w-full px-3 py-2 rounded-xl text-sm"
              placeholder={t('web_display_name', 'Nama tampilan')}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
            {/* Parity _register_tab: bio + combobox kelas (ikon — nama — bonus) */}
            <input
              className="ct-input w-full px-3 py-2 rounded-xl text-sm"
              placeholder={t('register_bio', 'Bio')}
              value={bio}
              onChange={(e) => setBio(e.target.value)}
            />
            <select
              className="w-full px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-sm text-slate-100"
              value={avatarClass}
              onChange={(e) => setAvatarClass(e.target.value)}
            >
              {Object.entries(classes).length
                ? Object.entries(classes).map(([cid, c]) => (
                    <option key={cid} value={cid}>{c.icon}  {c.name}  —  {c.bonus}</option>
                  ))
                : <option value="warrior">⚔️  Warrior</option>}
            </select>
          </>
        )}
        {mode === 'reset' && (
          <>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setResetMethod('backup')}
                className={`ct-socket flex-1 py-1.5 rounded-xl text-[11px] font-bold ${
                  resetMethod === 'backup'
                    ? 'ct-glow bg-emerald-500/20 border-emerald-500/50 text-emerald-200'
                    : 'bg-slate-800 border-slate-700 text-slate-400'
                }`}
              >
                {t('reset_method_backup', 'Kode Cadangan')}
              </button>
              <button
                type="button"
                onClick={() => setResetMethod('security')}
                className={`ct-socket flex-1 py-1.5 rounded-xl text-[11px] font-bold ${
                  resetMethod === 'security'
                    ? 'ct-glow bg-emerald-500/20 border-emerald-500/50 text-emerald-200'
                    : 'bg-slate-800 border-slate-700 text-slate-400'
                }`}
              >
                {t('reset_method_security', 'Pertanyaan Keamanan')}
              </button>
            </div>
            {resetMethod === 'backup' ? (
              <input
                className="ct-input w-full px-3 py-2 rounded-xl text-sm"
                placeholder={t('web_backup_code', 'Kode cadangan')}
                value={backupCode}
                onChange={(e) => setBackupCode(e.target.value)}
              />
            ) : (
              <div className="space-y-2">
                <button type="button" disabled={busy || !username.trim()} onClick={() => void loadQuestion()} className="ct-btn ct-btn-secondary w-full justify-center">
                  {t('d01_load_question', 'Show question')}
                </button>
                {question && <>
                  <p className="text-sm text-slate-200">{question.label}</p>
                  <label className="block text-xs text-slate-300" htmlFor="security-answer">{t('reset_password_answer', 'Security answer')}</label>
                  <input id="security-answer" type="password" autoComplete="off" className="ct-input w-full px-3 py-2 rounded-xl text-sm" value={secAnswer} onChange={(e) => setSecAnswer(e.target.value)} />
                  {question.legacy && <>
                    <p className="text-xs text-amber-200">{t('d01_legacy_answer_hint', 'Your old answer is not case-sensitive. Create a new case-sensitive answer.')}</p>
                    <label className="block text-xs text-slate-300" htmlFor="new-security-answer">{t('d01_new_answer', 'New security answer')}</label>
                    <input id="new-security-answer" type="password" autoComplete="new-password" className="ct-input w-full px-3 py-2 rounded-xl text-sm" value={newAnswer} onChange={(e) => setNewAnswer(e.target.value)} />
                    <p className="text-xs text-slate-400">{t('d01_answer_hint', 'Case, characters, and spaces matter. Store your answer safely.')}</p>
                  </>}
                </>}
              </div>
            )}
          </>
        )}
        <input
          type="password"
          className="ct-input w-full px-3 py-2 rounded-xl text-sm"
          placeholder={t('web_password', 'Password')}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
        />
        {error && <div role="alert" className="text-xs text-rose-400">{error}</div>}
        {notice && <div role="status" className="text-xs text-emerald-300">{notice}</div>}
        <button
          type="submit"
          disabled={busy}
          className="ct-btn ct-btn-gold w-full justify-center font-black text-sm"
        >
          {busy
            ? t('web_connecting', 'Menghubungkan…')
            : mode === 'login'
              ? t('web_login_btn', 'Masuk')
              : mode === 'reset' ? t('d01_reset_button', 'Reset password') : t('web_register_btn', 'Daftar')}
        </button>
        {(() => {
          try {
            return sessionStorage.getItem('craftlife_show_login') === '1';
          } catch {
            return false;
          }
        })() && (
          <button
            type="button"
            className="w-full text-xs text-emerald-400 hover:text-emerald-200"
            onClick={() => {
              try {
                sessionStorage.removeItem('craftlife_show_login');
              } catch {
                /* ignore */
              }
              window.location.reload();
            }}
          >
            {t('web_stay_logged_in', 'Stay on this account')}
          </button>
        )}
        <button
          type="button"
          className="w-full text-xs text-slate-400 hover:text-slate-200"
          onClick={() => setMode(mode === 'login' ? 'register' : 'login')}
        >
          {mode === 'login'
            ? t('web_need_account', 'Belum punya akun? Daftar')
            : t('web_have_account', 'Sudah punya akun? Masuk')}
        </button>
        {mode !== 'reset' ? (
          <button type="button" className="w-full text-xs text-amber-400" onClick={() => setMode('reset')}>
            {t('web_forgot_password', 'Lupa password? (kode cadangan)')}
          </button>
        ) : (
          <button type="button" className="w-full text-xs text-slate-400" onClick={() => setMode('login')}>
            {t('web_have_account', 'Sudah punya akun? Masuk')}
          </button>
        )}
      </form>
    </div>
  );
};
