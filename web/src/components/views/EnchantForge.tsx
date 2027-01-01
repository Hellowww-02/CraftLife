import React, { useEffect, useMemo, useState } from 'react';
import { apiGet } from '@craftlife/core';
import { useGame } from '../../context/GameContext';
import { liveShopItems } from '../../data/liveCatalog';
import { t } from '../../i18n';

const tr = (key: string, vars?: Record<string, string | number>) => {
  let result = t(key, key);
  for (const [name, value] of Object.entries(vars || {})) result = result.split(`{${name}}`).join(String(value));
  return result;
};
interface Effect { key: string; kind: 'flat' | 'percent' | 'integer' | 'flag'; current: number | boolean; next: number | boolean | null }
interface ForgePreview {
  ok: boolean; itemId: string; rowId: number; level: number; maxLevel: number; nextLevel: number | null;
  cost: number | null; xp: number; canEnchant: boolean; equipped: boolean; bonusPerLevel: number;
  effects: Effect[]; hasUnknownEffects: boolean;
}

export const EnchantForge: React.FC = () => {
  const { inventory, user, enchantItem, lang } = useGame();
  const shop = liveShopItems() as Record<string, any>;
  const [selection, setSelection] = useState<string | null>(null);
  const [preview, setPreview] = useState<ForgePreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const [forging, setForging] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [previewError, setPreviewError] = useState(false);

  // The backend command selects one row by item id. Represent each id once,
  // in inventory order, rather than implying that it selects a different copy.
  const equips = useMemo(() => {
    const seen = new Set<string>();
    return inventory.filter((inv: any) => {
      const type = shop[inv.itemId]?.type;
      if (!type || type === 'consumable' || seen.has(inv.itemId)) return false;
      seen.add(inv.itemId); return true;
    });
  }, [inventory, shop]);
  const selected = equips.find((inv: any) => inv.itemId === selection) || equips[0];
  const itemId = selected?.itemId as string | undefined;
  const item = itemId ? shop[itemId] : null;
  const snapshotLevel = Number(selected?.enchantLevel ?? 0);
  const xp = Number(user.xp || 0);

  useEffect(() => {
    if (!itemId) { setPreview(null); setLoading(false); return; }
    let alive = true;
    setLoading(true); setPreviewError(false); setPreview(null);
    apiGet<ForgePreview>(`/api/shop/enchant/preview?itemId=${encodeURIComponent(itemId)}`)
      .then(data => { if (!data.ok) throw new Error('preview'); if (alive) setPreview(data); })
      .catch(() => { if (alive) setPreviewError(true); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [itemId, snapshotLevel, xp, revision]);

  const name = (id: string) => lang === 'id' ? shop[id]?.name_id || shop[id]?.name || id : shop[id]?.name || id;
  const format = (value: number | boolean | null, kind: Effect['kind']) => {
    if (value === null) return '—';
    if (kind === 'flag') return value ? tr('d07_enabled') : '—';
    const n = new Intl.NumberFormat(lang === 'id' ? 'id-ID' : 'en-US', { maximumFractionDigits: 3 }).format(Number(value));
    return kind === 'percent' ? `${n}%` : n;
  };
  const forge = async () => {
    if (!itemId || !preview?.canEnchant || preview.itemId !== itemId || preview.level !== snapshotLevel || preview.xp !== xp || forging || loading) return;
    setForging(true); setResult(null);
    try {
      const [response] = await Promise.all([enchantItem(itemId), new Promise(resolve => window.setTimeout(resolve, 500))]);
      const data = response?.result || response;
      if (!data?.ok) throw new Error(data?.msg || tr('d07_failure'));
      setResult({ ok: true, text: data.msg || tr('forge_success', { lvl: data.new_level }) });
      setRevision(n => n + 1);
      window.dispatchEvent(new CustomEvent('ct-led-pulse'));
    } catch (error: any) {
      setResult({ ok: false, text: String(error?.message || tr('d07_failure')) });
      setRevision(n => n + 1);
    } finally { setForging(false); }
  };
  const level = preview?.level ?? snapshotLevel;
  const max = preview?.maxLevel ?? 0;
  const stars = (value: number, maximum: number) => {
    const safe = Math.max(0, Math.min(value, maximum));
    return '★'.repeat(safe) + '☆'.repeat(Math.max(0, maximum - safe));
  };

  return <div className="ct-forge-layout grid grid-cols-1 lg:grid-cols-[minmax(12rem,0.85fr)_minmax(20rem,1.5fr)_minmax(15rem,1fr)] gap-4">
    <section className="ct-panel p-4 space-y-2 max-h-[32rem] overflow-y-auto" aria-label={tr('forge_pick_title')}>
      <h3 className="text-sm font-black text-slate-100">⚔️ {tr('forge_pick_title')}</h3>
      {equips.length === 0 && <p className="text-sm text-slate-400">{tr('forge_pick_empty')}</p>}
      {equips.map((inv: any) => {
        const selectedItem = itemId === inv.itemId;
        const itemLevel = selectedItem && preview ? preview.level : Number(inv.enchantLevel || 0);
        return <button key={inv.itemId} type="button" disabled={forging} onClick={() => { if (inv.itemId !== itemId) { setSelection(inv.itemId); setPreview(null); setResult(null); } }}
          className={`w-full min-h-14 flex items-center gap-3 p-3 rounded-xl text-left transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-300 ${selectedItem ? 'bg-violet-950/60 border border-violet-500/50' : 'bg-slate-900/40 border border-transparent hover:border-slate-600'}`}
          aria-pressed={selectedItem}>
          <span className="text-2xl" aria-hidden="true">{shop[inv.itemId]?.icon || '📦'}</span>
          <span className="min-w-0 flex-1"><span className="block text-sm font-bold text-slate-100 break-words">{name(inv.itemId)}</span>
            {max > 0 && <span className="block text-xs text-violet-300 font-bold" aria-label={tr('d07_level', { level: itemLevel, max })}>{stars(itemLevel,max)}</span>}</span>
          <span className="text-xs font-bold text-slate-300 tabular-nums">+{itemLevel}</span>
        </button>;
      })}
    </section>

    <section className="ct-panel ct-forge-center p-5 sm:p-6 flex flex-col items-center justify-center gap-3 relative overflow-hidden text-center" aria-busy={forging || loading}>
      <div className="relative z-10"><p className="ct-forge-eyebrow">{tr('d07_heading')}</p><h3 className="text-lg sm:text-xl font-black text-slate-100">{tr('d07_subtitle')}</h3></div>
      <div className={`ct-forge-stage${forging ? ' ct-forge-stage--on' : ''}${result?.ok ? ' ct-forge-stage--ok' : ''}`} aria-hidden="true">
        <span className="ct-forge-hammer">⚒️</span><span className="ct-forge-item">{item?.icon || '❔'}</span>
        <span className="ct-forge-anvil">🪨</span><span className="ct-forge-sparks"><i /><i /><i /><i /></span>
      </div>
      <div className="relative z-10 w-full space-y-2">
        <p className="text-base font-black text-slate-100 break-words">{item && itemId ? name(itemId) : tr('forge_pick_empty')}</p>
        {item && preview && <><p className="ct-forge-stars" role="img" aria-label={tr('d07_level', {level,max})}>{stars(level,max)}</p>
          <p className="text-sm font-bold text-violet-200 tabular-nums">{tr('d07_level_short', {level,max})}</p></>}
        {preview && <div className="ct-forge-stats"><div><span>{tr('d07_your_xp')}</span><strong>{format(preview.xp,'integer')} XP</strong></div><div><span>{tr('d07_cost')}</span><strong>{preview.cost === null ? tr('d07_max_cost') : `${format(preview.cost,'integer')} XP`}</strong></div></div>}
        {loading && <p className="text-sm text-slate-300" role="status">{tr('d07_loading')}</p>}
        {previewError && <div role="alert" className="text-sm text-rose-300">{tr('d07_load_error')} <button type="button" className="underline" onClick={() => setRevision(n => n + 1)}>{tr('d07_retry')}</button></div>}
        {result && <p className={`text-sm font-bold ${result.ok ? 'text-emerald-300' : 'text-rose-300'}`} role="status">{result.text}</p>}
        <button type="button" onClick={() => void forge()} disabled={!preview?.canEnchant || preview.itemId !== itemId || preview.level !== snapshotLevel || preview.xp !== xp || forging || loading}
          className="ct-btn ct-btn-glow min-h-12 px-8 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-300">
          {forging ? tr('forge_working') : preview?.nextLevel === null ? tr('d07_max') : preview?.cost != null ? tr('forge_btn', {cost: preview.cost}) : tr('forge_working')}
        </button>
        {preview && preview.cost !== null && preview.xp < preview.cost && <p className="text-xs text-rose-300">{tr('db_enchant_no_xp', {cost: preview.cost})}</p>}
      </div>
    </section>

    <section className="ct-panel p-4 sm:p-5 space-y-3" aria-label={tr('forge_preview_title')}>
      <h3 className="text-sm font-black text-slate-100">📈 {tr('forge_preview_title')}</h3>
      {!item && <p className="text-sm text-slate-400">{tr('forge_pick_empty')}</p>}
      {preview && <><p className="text-xs text-slate-300">{tr(preview.equipped ? 'd07_equipped' : 'd07_unequipped')}</p>
        {preview.effects.length === 0 ? <p className="text-sm text-slate-400">{tr('forge_no_buff')}</p> : <div className="overflow-x-auto"><table className="w-full text-sm tabular-nums">
          <thead><tr className="text-slate-400 text-xs"><th className="text-left pb-2">{tr('d07_effect')}</th><th className="text-right pb-2">{tr('d07_current')}</th>{preview.nextLevel !== null && <th className="text-right pb-2 pl-3">{tr('d07_next_total')}</th>}</tr></thead>
          <tbody>{preview.effects.map(effect => <tr key={effect.key} className="text-slate-200 border-t border-slate-700/50"><th scope="row" className="py-2 text-left font-semibold">{tr(`d07_effect_${effect.key}`)}</th><td className="py-2 text-right">{format(effect.current,effect.kind)}</td>{preview.nextLevel !== null && <td className="py-2 pl-3 text-right font-bold text-emerald-300">{format(effect.next,effect.kind)}</td>}</tr>)}</tbody>
        </table></div>}
        {preview.hasUnknownEffects && <p className="text-xs text-amber-300">{tr('d07_unknown')}</p>}
        <p className="text-xs text-slate-400">{tr('d07_item_note')}</p>
        <p className="text-xs text-slate-400">{tr('d07_scaled_note', {pct: format(preview.bonusPerLevel,'integer')})}</p>
      </>}
    </section>
  </div>;
};
