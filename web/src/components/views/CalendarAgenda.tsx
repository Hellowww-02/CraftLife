import React, { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost } from '@craftlife/core';
import { t } from '../../i18n';

interface AgendaItem {
  id: string; agenda_date: string; title: string; description: string;
  local_time: string | null; completed: number; reminder_enabled: number;
  reminder_delivered_at: string | null; reminder_error: string | null;
}
interface SchedulerStatus { available: boolean; enabled: boolean; code: string }
const tr = (key: string) => t(key, key);

export const CalendarAgenda: React.FC<{ date: string; onChange: () => void }> = ({ date, onChange }) => {
  const [items, setItems] = useState<AgendaItem[]>([]);
  const [status, setStatus] = useState<SchedulerStatus | null>(null);
  const [edit, setEdit] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [time, setTime] = useState('');
  const [reminder, setReminder] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [newId, setNewId] = useState(() => crypto.randomUUID());

  const reload = useCallback(async () => {
    const data = await apiGet<{ok: boolean; items: AgendaItem[]}>(`/api/calendar/agenda?date=${encodeURIComponent(date)}`);
    if (!data.ok) throw new Error('load');
    setItems(data.items);
  }, [date]);
  const refreshStatus = useCallback(async () => {
    const data = await apiGet<{ status: SchedulerStatus }>('/api/calendar/agenda/scheduler');
    setStatus(data.status);
  }, []);
  useEffect(() => { void reload().catch(() => setError(tr('d06_error'))); void refreshStatus().catch(() => setStatus(null)); }, [reload, refreshStatus]);
  const reset = () => { setEdit(null); setTitle(''); setDescription(''); setTime(''); setReminder(false); setNewId(crypto.randomUUID()); };
  const save = async (item?: AgendaItem) => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const payload = item ? {id: item.id, date: item.agenda_date, title: item.title, description: item.description,
        time: item.local_time, reminder: !!item.reminder_enabled, completed: !item.completed} :
        {id: edit || newId, date, title, description, time, reminder, completed: !!items.find(x => x.id === edit)?.completed};
      const res = await apiPost<{result: {ok: boolean}}>('/api/calendar/agenda/save', payload);
      if (!res.result.ok) throw new Error('save');
      if (!item) reset();
      await reload(); onChange();
    } catch { setError(tr('d06_error')); } finally { setBusy(false); }
  };
  const remove = async (item: AgendaItem) => {
    if (busy || !window.confirm(tr('d06_delete_confirm'))) return;
    setBusy(true); setError('');
    try { await apiPost('/api/calendar/agenda/delete', {id: item.id}); if (edit === item.id) reset(); await reload(); onChange(); }
    catch { setError(tr('d06_error')); } finally { setBusy(false); }
  };
  const scheduler = async (enabled: boolean) => {
    if (busy) return; setBusy(true); setError('');
    try {
      const data = await apiPost<{result:{ok:boolean}}>('/api/calendar/agenda/scheduler', {enabled});
      if (!data.result.ok) throw new Error('scheduler');
      await refreshStatus();
    } catch { setError(tr('d06_scheduler_failed')); await refreshStatus().catch(() => {}); }
    finally { setBusy(false); }
  };
  const sendTest = async () => {
    if (busy) return; setBusy(true); setError(''); setNotice('');
    try {
      const data = await apiPost<{result:{ok:boolean}}>('/api/calendar/agenda/scheduler/test', {});
      if (!data.result.ok) throw new Error('test');
      setNotice(tr('d06_test_submitted'));
    } catch { setError(tr('d06_scheduler_failed')); } finally { setBusy(false); }
  };
  return <section className="space-y-3 border-t border-slate-700 pt-4" aria-label={tr('d06_agenda')}>
    <h4 className="text-sm font-black text-slate-100">{tr('d06_agenda')}</h4>
    <p className="text-xs text-slate-400">{tr('d06_local_notice')}</p>
    <div className="rounded-xl bg-slate-900 p-3 space-y-2">
      <p className="text-xs font-bold text-slate-200">{tr('d06_scheduler')} · {status?.enabled ? tr('d06_scheduler_enabled') : tr('d06_scheduler_disabled')}</p>
      <p className="text-xs text-slate-400">{tr('d06_scheduler_hint')}</p>
      {status?.enabled && <button type="button" disabled={busy} onClick={() => void sendTest()} className="ct-btn ct-btn-secondary ct-btn-sm">{tr('d06_test_button')}</button>}
      {status?.available ? <button type="button" disabled={busy} onClick={() => void scheduler(!status.enabled)} className="ct-btn ct-btn-secondary ct-btn-sm">{tr(status.enabled ? 'd06_scheduler_off' : 'd06_scheduler_on')}</button> : <p className="text-xs text-amber-300">{tr('d06_scheduler_unavailable')}</p>}
    </div>
    {notice && <p role="status" className="text-xs text-emerald-300">{notice}</p>}
    {error && <p role="alert" className="text-xs text-rose-400">{error}</p>}
    {items.length === 0 ? <p className="text-xs text-slate-400">{tr('d06_empty')}</p> : <ul className="space-y-2">{items.map(item => <li key={item.id} className="rounded-xl bg-slate-900 p-3 flex gap-2 items-start">
      <input type="checkbox" checked={!!item.completed} disabled={busy} onChange={() => void save(item)} aria-label={`${tr('d06_complete')}: ${item.title}`} />
      <div className="min-w-0 flex-1"><p className={`text-sm break-words ${item.completed ? 'line-through text-slate-400' : 'text-slate-100'}`}>{item.title}</p>{item.local_time && <p className="text-xs text-slate-400">{item.local_time} {item.reminder_enabled ? '🔔' : ''}</p>}{item.description && <p className="text-xs text-slate-400 whitespace-pre-wrap break-words">{item.description}</p>}{item.reminder_enabled && !item.completed && (item.reminder_error || item.reminder_delivered_at) && <p className="text-xs text-amber-300">{tr(item.reminder_error ? 'd06_delivery_failed' : item.reminder_delivered_at === 'expired' ? 'd06_expired' : 'd06_delivered')}</p>}</div>
      <button type="button" disabled={busy} onClick={() => {setEdit(item.id);setTitle(item.title);setDescription(item.description);setTime(item.local_time || '');setReminder(!!item.reminder_enabled);}} className="text-xs text-amber-300">{tr('d06_edit')}</button>
      <button type="button" disabled={busy} onClick={() => void remove(item)} className="text-xs text-rose-300">{tr('d06_delete')}</button>
    </li>)}</ul>}
    <form onSubmit={e => {e.preventDefault(); void save();}} className="space-y-2">
      <h5 className="text-xs font-bold text-slate-200">{tr(edit ? 'd06_edit' : 'd06_add')}</h5>
      <label className="block text-xs text-slate-300">{tr('d06_title')}<input required maxLength={200} value={title} onChange={e => setTitle(e.target.value)} className="ct-input w-full mt-1 px-3 py-2" /></label>
      <label className="block text-xs text-slate-300">{tr('d06_description')}<textarea maxLength={10000} value={description} onChange={e => setDescription(e.target.value)} className="ct-input w-full mt-1 px-3 py-2" rows={2} /></label>
      <label className="block text-xs text-slate-300">{tr('d06_time')}<input type="time" value={time} onChange={e => {setTime(e.target.value); if (!e.target.value) setReminder(false);}} className="ct-input block mt-1 px-3 py-2" /></label>
      <label className="flex gap-2 items-center text-xs text-slate-300"><input type="checkbox" disabled={!time} checked={reminder} onChange={e => setReminder(e.target.checked)} />{tr('d06_remind')}</label>
      <div className="flex gap-2"><button type="submit" disabled={busy} className="ct-btn ct-btn-primary ct-btn-sm">{tr(edit ? 'dialog_save' : 'd06_add')}</button>{edit && <button type="button" onClick={reset} className="ct-btn ct-btn-secondary ct-btn-sm">{tr('d06_cancel_edit')}</button>}</div>
    </form>
  </section>;
};
