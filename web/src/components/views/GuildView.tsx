import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import './GuildView.css';
import { PageSignature } from '../ui/SignatureKit';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useFocusTrap } from '../../hooks/useFocusTrap';
import { NumberInput } from '../NumberInput';
import { useGame } from '../../context/GameContext';
import { studio } from '../../api/studio';
import { authToken } from '@craftlife/core';
import { t } from '../../i18n';
import { fmtChatTime } from '@craftlife/core';
import { X } from 'lucide-react';
import { rewardSession } from '../guild/rewardSession';

const tr = (key: string, vars?: Record<string, string | number>) => {
  let s = t(key, key);
  if (!vars) return s;
  return s.replace(/\{(\w+)(:[^}]*)?\}/g, (m, name) =>
    name in vars ? String(vars[name]) : m);
};

// Restore focus to the invoking control when a guild dialog closes.
function useGuildDialogFocus(active: boolean) {
  const ref = useFocusTrap<HTMLDivElement>(active);
  useLayoutEffect(() => {
    if (!active) return;
    const previous = document.activeElement as HTMLElement | null;
    return () => { if (previous?.isConnected) previous.focus({ preventScroll: true }); };
  }, [active]);
  return ref;
}

const CUSTOM_BOSS_ICONS = ['👾', '👹', '🤖', '🦖', '🐙', '🦂', '🧌', '🐉', '🦇', '🍄'];
const TIERS = ['all', 'beginner', 'normal', 'hard', 'elite', 'legendary', 'seasonal', 'custom'] as const;
// Parity db.BOSS_TIER_COLOR (database.py)
const TIER_COLORS: Record<string, string> = {
  beginner: '#7bbf3e', normal: '#f0a800', hard: '#e05050',
  elite: '#a97fff', legendary: '#ff6b00', seasonal: '#2dd4bf', custom: '#f0a800',
};

interface BossItem {
  id: string; name: string; icon: string; tier: string; hp: number; atk: number;
  xp: number; gold: number; minLevel: number; maxLevel: number | null; available: boolean;
}

export const GuildView: React.FC = () => {
  const { user, guild, friends, refreshSocial, showToast, applyLive } = useGame();
  const isLeader = !!guild.leaderId && String(guild.leaderId) === String(user.id ?? '');

  const [skillPending, setSkillPending] = useState(false);
  const skillPendingRef = useRef(false);
  const [tick, setTick] = useState(0);
  const reload = () => { refreshSocial(); setTick((x) => x + 1); };
  const post = (p: Promise<any>, okMsg?: string) =>
    p.then((r) => { applyLive(r); const m = r?.result || r; showToast(m?.ok === false ? 'info' : 'success', m?.msg || okMsg || 'OK', ''); reload(); })
     .catch((e) => showToast('info', String(e?.message || e), ''));

  // ── Data tambahan: invites, rewards belum diklaim, katalog boss, class skills ──
  const [invites, setInvites] = useState<{ id: string; guildName: string }[]>([]);
  const [rewards, setRewards] = useState<any[]>([]);
  const [rewardDlg, setRewardDlg] = useState(false);
  const [claimingRewards, setClaimingRewards] = useState<Set<string>>(new Set());
  const pendingClaims = useRef(new Set<string>());
  const rewardsRequest = useRef(0);
  const accountId = String(user.id ?? '');
  const currentAccount = useRef(accountId);
  const mounted = useRef(false);
  currentAccount.current = accountId;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEscapeClose(rewardDlg, () => setRewardDlg(false));
  useEffect(() => {
    setRewards([]); setRewardDlg(false); pendingClaims.current.clear();
    setClaimingRewards(new Set());
    return () => { rewardsRequest.current += 1; };
  }, [accountId]);
  useEffect(() => { if (!rewards.length) setRewardDlg(false); }, [rewards.length]);
  const [catalogState, setCatalogState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [bossList, setBossList] = useState<BossItem[]>([]);
  const [skills, setSkills] = useState<Record<string, { name: string; icon: string; mp_cost: number; desc: string }>>({});

  useEffect(() => { reload(); /* mount */ }, []);
  useEffect(() => {
    let cancelled = false;
    const request = ++rewardsRequest.current;
    studio.guild().then((d) => { if (!cancelled && Array.isArray(d?.guildInvites)) setInvites(d.guildInvites); }).catch(() => undefined);
    studio.guildRewards().then((d) => {
      if (cancelled || request !== rewardsRequest.current || d?.ok === false || !Array.isArray(d?.rewards)) return;
      const arr = d.rewards;
      setRewards(arr);
      if (rewardSession.shouldOpen(accountId, arr.length)) setRewardDlg(true);
    }).catch(() => undefined);
    setCatalogState('loading');
    fetch('/api/guild/bosses', { headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {} })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!cancelled) { if (d && Array.isArray(d.bosses)) { setBossList(d.bosses); setCatalogState('ready'); } else setCatalogState('error'); } })
      .catch(() => { if (!cancelled) setCatalogState('error'); });
    fetch('/api/catalog/class-skills', { headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {} })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d?.skills) setSkills(d.skills); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [tick, accountId]);

  const claimReward = async (id: string) => {
    if (pendingClaims.current.has(id)) return;
    pendingClaims.current.add(id);
    setClaimingRewards(new Set(pendingClaims.current));
    // A pending pre-claim fetch must not restore an already claimed reward.
    rewardsRequest.current += 1;
    try {
      const response = await studio.claimGuildReward(id);
      if (!mounted.current || currentAccount.current !== accountId) return;
      const result = response?.result ?? response;
      if (response?.ok === false || result?.ok !== true) {
        showToast('info', tr('d03_reward_claim_failed'), result?.msg || '');
      } else {
        applyLive(response);
        setRewards((prev) => prev.filter((reward) => String(reward.id) !== id));
        showToast('success', result.msg || tr('guild_claim'), '');
      }
    } catch (error) {
      if (mounted.current && currentAccount.current === accountId) showToast('info', tr('d03_reward_claim_failed'), String((error as Error)?.message || error));
    } finally {
      if (mounted.current && currentAccount.current === accountId) {
        // Discard refreshes started while the claim was in flight.
        rewardsRequest.current += 1;
        pendingClaims.current.delete(id);
        setClaimingRewards(new Set(pendingClaims.current));
        reload();
      }
    }
  };

  // ── No-guild state ──
  const [gName, setGName] = useState('');
  const [gDesc, setGDesc] = useState('');
  const [joinId, setJoinId] = useState('');

  // ── Boss selector + raid team (parity _boss_selector/_show_team_selection) ──
  const [tier, setTier] = useState<(typeof TIERS)[number]>('all');
  const [bossId, setBossId] = useState('');
  const [teamDlg, setTeamDlg] = useState(false);
  useEscapeClose(teamDlg, () => setTeamDlg(false));
  const [teamSel, setTeamSel] = useState<Set<string>>(new Set());

  // ── Custom boss dialog (parity CustomBossDialog) ──
  const [bossModal, setBossModal] = useState(false);
  const [cbName, setCbName] = useState('');
  const [cbIcon, setCbIcon] = useState('👾');
  const [cbHp, setCbHp] = useState(1000);
  const [cbAtk, setCbAtk] = useState(20);
  const [cbMinLvl, setCbMinLvl] = useState(10);

  // ── Deskripsi & invite member ──
  const [descDraft, setDescDraft] = useState('');
  const [editingDesc, setEditingDesc] = useState(false);
  const [inviteFriendDlg, setInviteFriendDlg] = useState(false);

  // ── Hasil serangan boss (parity _perform_action → _show) ──
  // H08 (v1.7.0): hasil serangan tidak lagi tampil sebagai popup modal, tetapi
  // sebagai KOTAK PESAN di dalam arena (konsep duel Pokémon) — state lama
  // `attackModal` digantikan `arenaMsg` dengan isi informasi yang identik.
  const [arenaMsg, setArenaMsg] = useState<{ title: string; body: string; variant: 'info' | 'success' } | null>(null);

  // ── Guild chat dialog (parity GuildChatDialog lokal: send + clear leader + poll 3s) ──
  const [chatOpen, setChatOpen] = useState(false);
  const [guildMsgs, setGuildMsgs] = useState<any[]>([]);
  const [chatLoadState, setChatLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [chatText, setChatText] = useState('');
  const [chatIsLeader, setChatIsLeader] = useState(false);
  const chatTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const rewardTrap = useGuildDialogFocus(rewardDlg);
  const teamTrap = useGuildDialogFocus(teamDlg);
  const bossTrap = useGuildDialogFocus(bossModal);
  const chatTrap = useGuildDialogFocus(chatOpen);
  const inviteTrap = useGuildDialogFocus(inviteFriendDlg);
  useEscapeClose(bossModal, () => setBossModal(false));
  useEscapeClose(inviteFriendDlg, () => setInviteFriendDlg(false));
  useEscapeClose(chatOpen, () => closeGuildChat());


  const members: any[] = guild.members || [];
  const memberCount = members.length;
  const leader = members.find((m) => m.role === 'leader');
  const regular = members.filter((m) => m.role !== 'leader');

  const filteredBosses = useMemo(
    () => bossList.filter((b) => (tier === 'all' ? true : b.tier === tier) && b.available),
    [bossList, tier],
  );
  const selectedBoss = filteredBosses.find((b) => b.id === bossId) || null;

  const myClass = (user as any).avatarClass || 'warrior';
  const skill = skills[myClass] || { name: 'Shield Bash', icon: '🛡️', mp_cost: 10, desc: '' };
  const hasSpyglass = !!(user as any).hasSpyglass;
  const bossDamageBonus = Number((user as any).bossDamageBonus || 0);

  // ═══ Guild chat (parity GuildChatDialog) ═══
  const fetchGuildChat = () => {
    studio.guildChat(100).then((d) => {
      if (d?.ok === false || !Array.isArray(d?.messages)) { setChatLoadState('error'); return; }
      setGuildMsgs(d.messages); setChatLoadState('ready');
      setChatIsLeader(!!d?.isLeader);
    }).catch(() => setChatLoadState('error'));
  };
  const openGuildChat = () => {
    setChatOpen(true);
    setChatLoadState('loading');
    fetchGuildChat();
    if (chatTimer.current) clearInterval(chatTimer.current);
    chatTimer.current = setInterval(fetchGuildChat, 3000);
  };
  const closeGuildChat = () => {
    if (chatTimer.current) { clearInterval(chatTimer.current); chatTimer.current = null; }
    setChatOpen(false);
  };
  useEffect(() => () => { if (chatTimer.current) clearInterval(chatTimer.current); }, []);
  const sendGuildChat = () => {
    const text = chatText.trim();
    if (!text) return;
    setChatText('');
    studio.sendGuild(text)
      .then((r) => {
        applyLive(r);
        const m = r?.result || r;
        if (m?.ok === false) { setChatText((current) => current || text); showToast('info', tr('guild_chat_send_fail'), m?.msg ? tr(m.msg) : ''); }
        else showToast('success', tr('guild_chat_send_ok'), '');
        fetchGuildChat();
      })
      .catch(() => { setChatText((current) => current || text); showToast('info', tr('guild_chat_send_fail'), ''); });
  };
  const doClearGuildChat = () => {
    if (!window.confirm(tr('chat_clear_all_confirm'))) return;
    void post(studio.clearGuildChat()).then(() => fetchGuildChat());
  };

  // ═══ aksi boss (parity _perform_action) ═══
  const startSolo = () => {
    if (!bossId) { showToast('info', tr('msg_error'), tr('raid_select_boss_first')); return; }
    void post(studio.startGuildBoss(bossId));
  };
  const openTeamDialog = () => {
    if (!bossId) { showToast('info', tr('msg_error'), tr('raid_select_boss_first')); return; }
    setTeamSel(new Set());
    setTeamDlg(true);
  };
  const participantOfTeam = (mid: string) => teamSel.has(mid);
  const toggleTeam = (mid: string) => {
    setTeamSel((prev) => {
      const next = new Set(prev);
      if (next.has(mid)) next.delete(mid);
      else if (next.size < 4) next.add(mid); // maks 4 + leader
      return next;
    });
  };
  const startWithTeam = () => {
    void post(studio.startGuildBoss(bossId, [...teamSel]));
    setTeamDlg(false);
  };
  const attack = (action: 'light' | 'heavy' | 'block' | 'ultimate') => {
    if ((user.hp || 0) <= 0) {
      showToast('info', tr('hp_habis_title'), tr('guild_hp_zero_msg'));
      return;
    }
    void studio.attackGuildBoss(action)
      .then((res) => {
        applyLive(res);
        const m = res?.result || res;
        const freshUser = res?.user || user;
        if (!m?.ok) {
          showToast('info', tr('guild_cant_attack'), String(m?.msg || tr('guild_no_boss')));
          reload();
          return;
        }
        if (m.defeated) {
          let body = String(m.msg || '');
          if (m.extra_effect) body += '\n' + m.extra_effect;
          pushAttackResult({ title: tr('victory_title'), body, variant: 'success' });
          reload();
          return;
        }
        // BLOCK — ditangani terpisah (parity _perform_action)
        if (action === 'block') {
          pushAttackResult({
            title: tr('boss_block_title'),
            body: tr('boss_block_result', { reduction: Number(m.block_reduction || 0) }),
            variant: 'info',
          });
          reload();
          return;
        }
        const userDmg = Number(m.user_damage || 0);
        const userHp = Number(freshUser?.hp ?? user.hp ?? 0);
        let body: string;
        if (hasSpyglass) {
          const bossDmgText = tr('boss_damage_text', { dmg: Number(m.boss_damage || 0) })
            + (m.boss_critical ? ` ${tr('boss_critical_mark')}` : '');
          body = tr('boss_attack_spyglass', {
            user_dmg: userDmg,
            boss_hp_left: Math.round(Number(m.boss_hp_left || 0)),
            boss_max_hp: Math.round(Number(m.boss_max_hp || 0)),
            boss_dmg_text: bossDmgText,
            user_hp: userHp,
          });
        } else {
          body = tr('boss_attack_no_spyglass', {
            user_dmg: userDmg,
            actual_damage: Number(m.actual_damage || 0),
            user_hp: userHp,
          });
        }
        // ── Informasi tambahan (parity _perform_action) ──
        if (Number(m.block_reduction || 0) > 0) {
          body += '\n' + tr('boss_block_active_info', { reduction: Number(m.block_reduction) });
        }
        const reduc = Number((user as any).hpDamageReduction || 0);
        if (reduc > 0) {
          if (hasSpyglass) body += ' ' + tr('boss_reduction_info', { reduction: reduc });
          else body += '\n' + tr('boss_reduction_info', { reduction: reduc });
        }
        if (m.shield_used) body += '\n' + tr('boss_shield_used');
        if (m.revived) body += tr('attack_totem_revive');
        if (action === 'ultimate' && m.extra_effect) body += '\n' + m.extra_effect;
        pushAttackResult({ title: tr('attack_title'), body, variant: m.revived ? 'success' : 'info' });
        reload();
      })
      .catch((e) => showToast('info', String(e?.message || e), ''));
  };

  const myHpZero = (user.hp || 0) <= 0;

  // ═══ H04 (v1.7.0): efek arena EVENT-DRIVEN + log pertempuran ═══
  // Semua animasi dipicu perubahan data (selisih HP), bukan loop idle (R10).
  // Log & float bersifat aditif — logika serangan di atas tidak diubah.
  const [battleLog, setBattleLog] = useState<{ id: number; text: string; kind: 'info' | 'win' }[]>([]);
  const [floats, setFloats] = useState<{ id: number; text: string; kind: 'deal' | 'take' | 'heal'; left: number; top: number }[]>([]);
  const [stageFx, setStageFx] = useState('');
  const [bossFx, setBossFx] = useState('');
  const fxId = useRef(0);
  const prevBossHp = useRef<number>(guild.bossHp ?? 0);
  const prevUserHp = useRef<number>(user.hp ?? 0);

  const spawnFloat = (text: string, kind: 'deal' | 'take' | 'heal', topPct: number) => {
    const id = ++fxId.current;
    setFloats((f) => [...f.slice(-5), { id, text, kind, left: 32 + Math.random() * 36, top: topPct }]);
    window.setTimeout(() => setFloats((f) => f.filter((x) => x.id !== id)), 1000);
  };
  const pulse = (setter: React.Dispatch<React.SetStateAction<string>>, cls: string, ms: number) => {
    setter('');
    requestAnimationFrame(() => setter(cls));
    window.setTimeout(() => setter((c) => (c === cls ? '' : c)), ms);
  };

  // Damage ke boss: HP guild turun → angka melayang + goyang.
  useEffect(() => {
    const now = guild.bossHp ?? 0;
    const prev = prevBossHp.current;
    prevBossHp.current = now;
    if (prev > 0 && now < prev) {
      spawnFloat(`-${Math.round(prev - now)}`, 'deal', 24);
      pulse(setBossFx, 'ct-boss-hit', 480);
      pulse(setStageFx, 'ct-arena-shake', 480);
    }
  }, [guild.bossHp]);

  // Damage ke pemain / heal: HP user berubah → kilat merah atau float hijau.
  useEffect(() => {
    const now = user.hp ?? 0;
    const prev = prevUserHp.current;
    prevUserHp.current = now;
    if (prev > now) {
      spawnFloat(`-${Math.round(prev - now)}`, 'take', 66);
      pulse(setStageFx, 'ct-arena-hurt', 560);
    } else if (now > prev && prev > 0) {
      spawnFloat(`+${Math.round(now - prev)}`, 'heal', 66);
    }
  }, [user.hp]);

  // Wrapper hasil serangan: tulis ke log pertempuran + kotak pesan arena.
  const pushAttackResult = (modal: { title: string; body: string; variant: 'info' | 'success' }) => {
    const line = `${modal.title} · ${String(modal.body).split('\n')[0]}`;
    setBattleLog((log) => [{ id: ++fxId.current, text: line, kind: modal.variant === 'success' ? 'win' as const : 'info' as const }, ...log].slice(0, 8));
    setArenaMsg(modal);
  };

  // Boss baru dipanggil → pesan pertarungan lama (mis. kemenangan) dibersihkan.
  const bossAlive = (guild.bossMaxHp || 0) > 0 ? 1 : 0;
  useEffect(() => {
    if (bossAlive === 1) setArenaMsg(null);
  }, [bossAlive]);

  const rewardPanel = rewards.length > 0 ? (
    <>
      {!rewardDlg && <button type="button" onClick={() => setRewardDlg(true)}
        className="ct-btn ct-btn-sm w-full justify-center bg-amber-500/20 border-amber-500/50 text-amber-300 font-black">
        {tr('guild_unclaimed_reward', { n: rewards.length })}
      </button>}
      {rewardDlg && <div className="ct-backdrop fixed inset-0 z-[70] flex items-center justify-center p-4">
        <div ref={rewardTrap} role="dialog" aria-modal="true" aria-label={tr('guild_unclaimed_rewards')} className="ct-dialog max-w-md w-full p-6 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-lg font-black text-slate-100">{tr('guild_unclaimed_rewards')}</h3>
            <button type="button" aria-label={tr('btn_close')} onClick={() => setRewardDlg(false)} className="text-slate-400"><X className="w-5 h-5" /></button>
          </div>
          <div className="space-y-2 max-h-64 overflow-y-auto">
            {rewards.map((r: any) => <div key={r.id} className="flex items-center justify-between gap-3 text-xs bg-slate-950 rounded-xl p-3 border border-slate-800">
              <span className="text-slate-300">{tr('guild_reward_format', { name: r.boss_name || 'Boss', xp: r.xp_reward ?? r.xp ?? 0, gold: r.gold_reward ?? r.gold ?? 0 })}</span>
              <button type="button" disabled={claimingRewards.has(String(r.id))} onClick={() => void claimReward(String(r.id))}
                className="ct-btn ct-btn-gold ct-btn-sm font-black disabled:opacity-50">{tr('guild_claim')}</button>
            </div>)}
          </div>
        </div>
      </div>}
    </>
  ) : null;

  // ═══ Admin block (parity load(): admin tidak pakai guild lokal) ═══
  if ((user as any).isAdmin) {
    return (
      <div className="px-4 md:px-8 pb-24 pt-4 max-w-3xl mx-auto animate-fade-in-up">
        <p className="text-center text-slate-500 py-10">{tr('guild_admin_warning')}</p>
      </div>
    );
  }

  // ═══ render ═══
  if (!guild.id) {
    return (
      <div className="guild-page guild-empty px-4 md:px-8 pb-24 pt-4 max-w-3xl mx-auto space-y-4 animate-fade-in-up">
        {/* I06 (v1.7.2): Signature Guild — 'peaks' violet (benteng klan) */}
        <PageSignature
          icon={<span className="text-xl">🛡️</span>}
          title={tr('page_guild_title')}
          tagline={tr('page_guild_subtitle')}
          accent="#a78bfa"
          pattern="peaks"
        />
        <p className="text-sm text-slate-500">{tr('guild_no_guild')}</p>
        {rewardPanel}

        <div className="guild-onboarding">
        <div className="ct-panel p-4 space-y-2">
          <h3 className="text-sm font-black text-slate-100">{tr('guild_create')}</h3>
          <label className="block space-y-1">
            <span className="text-xs text-slate-500">{tr('dialog_name')}</span>
            <input value={gName} onChange={(e) => setGName(e.target.value)} placeholder={tr('guild_name')}
              className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-sm text-slate-100" />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-slate-500">{tr('guild_desc')}</span>
            <input value={gDesc} onChange={(e) => setGDesc(e.target.value)} placeholder={tr('guild_desc')}
              className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-sm text-slate-100" />
          </label>
          <button type="button"
            onClick={() => { if (gName.trim()) void post(studio.createGuild(gName.trim(), gDesc.trim())); }}
            className="ct-btn ct-btn-gold ct-btn-sm w-full justify-center font-black">
            {tr('guild_create_btn')}
          </button>
        </div>

        <div className="ct-panel p-4 space-y-2">
          <h3 className="text-sm font-black text-slate-100">{tr('guild_request')}</h3>
          <input aria-label={tr('guild_request')} type="number" min={1} value={joinId} onChange={(e) => setJoinId(e.target.value)} placeholder="ID"
            className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-sm text-slate-100" />
          <button type="button"
            onClick={() => { if (joinId.trim()) void post(studio.joinGuild(joinId.trim())); }}
            className="w-full py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-100 text-xs font-bold">
            {tr('guild_request_btn')}
          </button>
        </div>

        </div>
        {/* Invites juga bisa masuk saat belum punya guild — parity _add_requests_and_invites */}
        {invites.length > 0 && (
          <InvitesBlock invites={invites} onAct={(id, ok) => void post(ok ? studio.acceptGuildInvite(id) : studio.rejectGuildInvite(id))} />
        )}
      </div>
    );
  }

  const need = (guild.level || 1) * 500;
  const tierColor = TIER_COLORS[guild.bossTier || 'normal'] || '#f0a800';
  const bossTitle = tr('boss_title_format', {
    icon: guild.bossIcon || '🐉',
    name: guild.bossName || 'Boss',
    tier: String(guild.bossTier || 'normal').toUpperCase(),
  });

  return (
    <div className="guild-page guild-dashboard px-4 md:px-8 pb-24 pt-4 max-w-6xl mx-auto space-y-4 animate-fade-in-up">
      {/* Header: judul + level + xp/progress (parity _make_header) */}
      <header className="guild-header flex flex-wrap items-center justify-between gap-3">
        <div className="guild-identity">
          <span className="guild-crest" aria-hidden="true">🛡️</span>
          <div className="guild-identity-copy">
          <p className="text-[11px] uppercase tracking-[0.2em] text-amber-400/80 font-bold">{tr('page_guild_subtitle')}</p>
          <h2 className="text-2xl font-black text-slate-100">{tr('guild_name_header', { name: guild.name })}</h2>
          <p className="text-xs text-slate-400">{tr('guild_id_level', { id: guild.id, level: guild.level || 1 })}</p>
          {guild.description && <p className="guild-description text-xs text-slate-400">{tr('guild_description_label', { desc: guild.description })}</p>}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={openGuildChat}
            className="ct-btn ct-btn-primary ct-btn-sm">
            💬 {tr('guild_chat_title')}
          </button>
          {isLeader && (
            <button type="button" onClick={() => setInviteFriendDlg(true)}
              className="ct-btn ct-btn-success ct-btn-sm">
              {tr('guild_invite_friend_btn')}
            </button>
          )}
          {isLeader && (
            <button type="button" onClick={() => { setDescDraft(guild.description || ''); setEditingDesc(true); }}
              className="ct-btn ct-btn-secondary ct-btn-sm">
              ✏️ {tr('guild_edit_desc_btn')}
            </button>
          )}
          <button type="button" onClick={() => { if (window.confirm(tr('cloud_guild_leave_confirm'))) void post(studio.leaveGuild()); }}
            className="ct-btn ct-btn-danger ct-btn-sm">
            {tr('guild_leave_btn')}
          </button>
        </div>
      </header>

      {editingDesc && (
        <div className="flex gap-2 p-3 rounded-xl border border-slate-800 bg-slate-900/80">
          <input aria-label={tr('guild_desc')} value={descDraft} onChange={(e) => setDescDraft(e.target.value)}
            className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-sm text-slate-100" />
          <button type="button"
            onClick={() => { void post(studio.guildDescription(descDraft.trim())); setEditingDesc(false); setDescDraft(''); }}
            className="px-3 py-2 rounded-xl bg-amber-500 text-slate-950 text-xs font-black">{tr('dialog_save')}</button>
          <button type="button" onClick={() => { setEditingDesc(false); setDescDraft(''); }}
            className="px-3 py-2 rounded-xl bg-slate-800 text-xs font-bold">{tr('btn_cancel')}</button>
        </div>
      )}

      {/* Stat cards (parity _make_stats) */}
      <div className="guild-stat-grid grid grid-cols-2 md:grid-cols-3 gap-2.5">
        {/* L08: kartu statistik guild dengan stagger masuk. */}
        {[
          [tr('guild_stats_level'), tr('guild_stats_level_value', { level: guild.level || 1 }), 'text-lime-400'],
          [tr('guild_stats_members'), tr('guild_stats_members_value', { count: memberCount }), 'text-sky-400'],
          [tr('guild_stats_bonus_xp'), tr('guild_stats_bonus_xp_value', { xp: guild.buffXp ?? 0 }), 'text-amber-400'],
          [tr('guild_stats_bonus_gold'), tr('guild_stats_bonus_gold_value', { gold: guild.buffGold ?? 0 }), 'text-amber-400'],
          [tr('guild_stats_bonus_damage'), tr('guild_stats_bonus_damage_value', { damage: guild.buffDamage ?? 0 }), 'text-rose-400'],
          [tr('guild_stats_bonus_crit'), tr('guild_stats_bonus_crit_value', { crit: guild.critChance ?? 0 }), 'text-violet-400'],
        ].map(([title, value, color], i) => (
          /* L08 (v1.7.4): kartu statistik masuk berurutan + hover-lift. */
          <div key={i} style={{ ['--ct-stag-i' as any]: i }}
               className="ct-stagger ct-card-lift rounded-xl border border-slate-800 bg-slate-900/70 p-3 text-center">
            <div className="text-[10px] uppercase tracking-wider text-slate-500">{title}</div>
            <div className={`text-sm font-black ${color}`}>{value}</div>
          </div>
        ))}
        <div className="col-span-2 md:col-span-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3 space-y-2">
          <div className="text-xs text-slate-300">{tr('guild_exp_progress', { exp: guild.exp || 0, need })}</div>
          <div className="h-4 rounded-full bg-slate-800 overflow-hidden">
            <div className="h-full bg-lime-500" style={{ width: `${Math.min(100, ((guild.exp || 0) / Math.max(1, need)) * 100)}%` }} />
          </div>
        </div>
      </div>

      {/* Skill bar (parity _make_actions) */}
      <div className="guild-skill flex items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3">
        <p className="flex-1 text-xs text-slate-300">
          {tr('guild_skill_info', { mp: user.mp || 0, max_mp: user.maxMp || 0, skill_icon: skill.icon, skill_name: skill.name, skill_cost: skill.mp_cost })}
          <span className="block mt-1">{tr(`d09_skill_${myClass}`)}</span>
          <span className="block mt-1">{tr('d09_duration')}</span>
          <span className="block mt-1">{tr('d09_local_note')}</span>
        </p>
        <button type="button" disabled={skillPending} onClick={() => {
          if (skillPendingRef.current) return;
          skillPendingRef.current = true; setSkillPending(true);
          void post(studio.guildSkill()).finally(() => { skillPendingRef.current = false; setSkillPending(false); });
        }}
          className="ct-btn ct-btn-primary ct-btn-sm min-w-[140px] font-black disabled:opacity-50">
          {tr('guild_use_skill_with_icon', { icon: skill.icon })}
        </button>
      </div>

      {rewardPanel}

      <div className="guild-overview-grid">
      {/* SECTION MEMBERS (parity _make_members_section) */}
      <section className="guild-roster space-y-2">
        <h3 className="text-sm font-black text-slate-100">{tr('guild_members', { count: memberCount })}</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {leader && <MemberCard m={leader} isLeader currentUserId={String(user.id ?? '')} isMe leadersView={isLeader}
            onKick={(id) => void post(studio.kickGuild(id))}
            onTransfer={(id) => { if (window.confirm(tr('guild_transfer_confirm_msg'))) void post(studio.transferGuild(id)); }} />}
          {regular.map((m) => (
            <MemberCard key={m.id} m={m} isLeader={false} currentUserId={String(user.id ?? '')} isMe={String(m.id) === String(user.id ?? '')} leadersView={isLeader}
              onKick={(id) => void post(studio.kickGuild(id))}
              onTransfer={(id) => { if (window.confirm(tr('guild_transfer_confirm_msg'))) void post(studio.transferGuild(id)); }} />
          ))}
        </div>
      </section>

      {/* SECTION BOSS (parity _make_boss_section + _boss_selector)
          H04 (v1.7.0): direkonstruksi menjadi panggung arena interaktif —
          semua fungsi & handler identik, hanya presentasi yang berubah. */}
      <section className="guild-boss ct-panel p-4 space-y-3" aria-label={tr('guild_boss_battle')}>
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-black text-slate-100">⚔️ {tr('guild_boss_battle')}</h3>
          {guild.bossMaxHp > 0 && (
            <span className="text-[9px] font-black uppercase tracking-[0.18em] px-2 py-0.5 rounded-full border"
              style={{ color: tierColor, borderColor: `color-mix(in srgb, ${tierColor} 55%, transparent)`, background: `color-mix(in srgb, ${tierColor} 14%, transparent)` }}>
              ● LIVE
            </span>
          )}
        </div>
        {/* H08 (v1.7.0): kotak pesan pertarungan ala duel Pokémon — hasil serangan
            tampil DI SINI (bukan popup), tetap ada saat boss tumbang (kemenangan),
            dan dibersihkan otomatis ketika boss baru dipanggil. */}
        {arenaMsg && (
          <div className={`ct-arena-msg ${arenaMsg.variant === 'success' ? 'is-win' : ''}`} role="status" aria-live="polite" aria-label={tr('guild_battle_box_aria')}>
            <div className="flex items-start gap-2.5">
              <span className="text-lg leading-none shrink-0 mt-0.5" aria-hidden="true">{arenaMsg.variant === 'success' ? '🏆' : '⚔️'}</span>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-black text-slate-100">{arenaMsg.title}</p>
                <pre className="text-[11px] leading-relaxed text-slate-300 whitespace-pre-wrap break-words font-sans mt-1 max-h-36 overflow-y-auto">{arenaMsg.body}</pre>
              </div>
              <button
                type="button"
                onClick={() => setArenaMsg(null)}
                aria-label={tr('btn_close')}
                title={tr('btn_close')}
                className="shrink-0 p-1 rounded-lg text-slate-500 hover:text-slate-200 hover:bg-slate-800/70 transition-colors"
              >
                <X className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
        )}
        {guild.bossMaxHp > 0 ? (
          <>
            {/* Panggung arena: boss + HP bar + angka damage melayang (event-driven) */}
            <div className={`ct-arena ${stageFx} px-5 pt-4 pb-5`} role="region" aria-label={tr('guild_boss_battle')}>
              {floats.map((f) => (
                <span key={f.id} className={`ct-dmg-float is-${f.kind}`} style={{ left: `${f.left}%`, top: `${f.top}%` }} aria-hidden="true">{f.text}</span>
              ))}
              <div className="relative flex flex-col items-center gap-2.5">
                <div className={`ct-boss-plate ${bossFx}`} style={{ color: tierColor }} aria-hidden="true">{guild.bossIcon || '🐉'}</div>
                <p className="font-black text-sm text-center" style={{ color: tierColor }}>{bossTitle}</p>
                <div className="w-full max-w-md space-y-1">
                  <div className="flex justify-between text-[10px] font-bold">
                    <span style={{ color: tierColor }}>HP</span>
                    <span className="text-slate-300 ct-nlm-num">{tr('guild_boss_hp', { hp: Math.max(0, Math.round(guild.bossHp ?? 0)), max_hp: Math.round(guild.bossMaxHp) })}</span>
                  </div>
                  <div className="h-4 rounded-lg bg-slate-900/80 border border-slate-700/60 overflow-hidden" role="progressbar"
                    aria-valuenow={Math.max(0, Math.round(guild.bossHp ?? 0))} aria-valuemin={0} aria-valuemax={Math.round(guild.bossMaxHp)} aria-label="HP Boss">
                    <div className="h-full rounded-lg" style={{
                      width: `${Math.max(2, ((guild.bossHp ?? 0) / guild.bossMaxHp) * 100)}%`,
                      background: `linear-gradient(90deg, ${tierColor}, color-mix(in srgb, ${tierColor} 60%, #ffffff))`,
                      transition: 'width var(--ct-t-slow) var(--ct-ease)',
                    }} />
                  </div>
                </div>
              </div>
              {/* Status pemain di dasar panggung */}
              <div className="relative mt-4 grid grid-cols-2 gap-2 text-center max-w-md mx-auto">
                <div className="rounded-lg bg-slate-950/60 border border-slate-800/80 px-2 py-1.5">
                  <p className="text-[9px] uppercase tracking-wider text-slate-500 font-bold">{tr('nav_hp_abbr')}</p>
                  <p className="text-xs font-black text-emerald-300 ct-nlm-num">{user.hp ?? 0}/{user.maxHp ?? 0}</p>
                </div>
                <div className="rounded-lg bg-slate-950/60 border border-slate-800/80 px-2 py-1.5">
                  <p className="text-[9px] uppercase tracking-wider text-slate-500 font-bold">{tr('nav_mp_abbr')}</p>
                  <p className="text-xs font-black text-sky-300 ct-nlm-num">{user.mp ?? 0}/{user.maxMp ?? 0}</p>
                </div>
              </div>
            </div>
            <p className="text-xs text-slate-400">
              {tr('guild_boss_atk_info', { atk: guild.bossAttack ?? 0, bonus: bossDamageBonus, total: 25 + bossDamageBonus })}
            </p>
            <p className="text-xs font-bold text-amber-300">
              {tr('raid_ultimate_label', { name: tr(`boss_ultimate_name_${myClass}`) })}
            </p>
            {myHpZero ? (
              <>
                <p className="text-xs font-bold text-rose-400">{tr('guild_hp_zero')}</p>
                <button type="button" onClick={() => void post(studio.guildQuickHeal())}
                  className="ct-btn ct-btn-gold ct-btn-sm w-full justify-center font-black">
                  {tr('guild_quick_heal')}
                </button>
              </>
            ) : (
              <div className="grid grid-cols-2 gap-2.5">
                <button type="button" title={tr('boss_action_light_tip')} onClick={() => attack('light')}
                  className="ct-btn ct-btn-gold h-11 text-xs font-black">⚔️ {tr('boss_action_light_label')}</button>
                <button type="button" title={tr('boss_action_heavy_tip')} onClick={() => attack('heavy')}
                  className="ct-btn ct-btn-danger h-11 text-xs font-black">💥 {tr('boss_action_heavy_label')}</button>
                <button type="button" title={tr('boss_action_block_tip')} onClick={() => attack('block')}
                  className="ct-btn ct-btn-secondary h-11 text-xs font-black">🛡️ {tr('boss_action_block_label')}</button>
                <button type="button" title={tr('boss_action_ultimate_tip')} onClick={() => attack('ultimate')}
                  className="ct-btn ct-btn-primary h-11 text-xs font-black">⚡ {tr('boss_action_ultimate_label')}</button>
              </div>
            )}
            {/* H04: log pertempuran lokal (aditif) — 8 aksi terakhir */}
            {battleLog.length > 0 && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-2.5 space-y-1" aria-live="polite">
                <p className="text-[9px] uppercase tracking-wider font-bold text-slate-500">📜 {tr('guild_battle_log')}</p>
                {battleLog.map((l) => (
                  <p key={l.id} className={`text-[10px] truncate ${l.kind === 'win' ? 'text-amber-300' : 'text-slate-400'}`}>▸ {l.text}</p>
                ))}
              </div>
            )}
          </>
        ) : (
          <>
            <p className="text-xs text-slate-500">{tr('guild_boss_none')}</p>
            {catalogState === 'loading' && <p role="status">{tr('d10_boss_loading')}</p>}
            {catalogState === 'error' && <div role="alert" className="guild-catalog-error"><span>{tr('d10_boss_load_error')}</span> <button type="button" className="ct-btn ct-btn-secondary ct-btn-sm" onClick={reload}>{tr('d10_retry')}</button></div>}
            {/* Selector (parity _boss_selector: tier filter + item gabungan + custom boss btn) */}
            <div className="flex flex-wrap gap-2">
              <select aria-label={tr('d10_boss_tier_filter')} value={tier} onChange={(e) => setTier(e.target.value as typeof tier)}
                className="px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-100">
                <option value="all">{tr('guild_boss_all')}</option>
                {TIERS.filter((t2) => t2 !== 'all').map((t2) => <option key={t2} value={t2}>{t2 === 'custom' ? tr('cboss_custom_tag') : t2.toUpperCase()}</option>)}
              </select>
              <select aria-label={tr('d10_boss_selector')} value={bossId} onChange={(e) => setBossId(e.target.value)}
                className="ct-input flex-1 min-w-[200px] px-3 py-2 rounded-xl text-xs text-slate-100">
                <option value="">—</option>
                {filteredBosses.map((b) => (
                  <option key={b.id} value={b.id}>
                    {tr('guild_boss_selector_item', {
                      lock: (user.level || 1) < b.minLevel ? '🔒 ' : '',
                      icon: b.icon, name: b.name, tier: b.tier.toUpperCase(), hp: b.hp, min_level: b.minLevel,
                    })}
                  </option>
                ))}
              </select>
              <button type="button" onClick={() => { setBossModal(true); setCbName(''); setCbIcon('👾'); setCbHp(1000); setCbAtk(20); setCbMinLvl(10); }}
                className="ct-btn ct-btn-sm bg-amber-900/60 hover:bg-amber-900/90 text-amber-200">
                {tr('cboss_btn')}
              </button>
            </div>
            {/* Info boss terpilih (parity _update_boss_info: spyglass = detail penuh)
                H04: dibungkus kartu pratinjau arena + piringan ikon tier. */}
            {selectedBoss && (
              <div className="ct-arena p-4 flex items-start gap-4">
                <div className="ct-boss-plate shrink-0" style={{ color: TIER_COLORS[selectedBoss.tier] || '#f0a800' }} aria-hidden="true">{selectedBoss.icon}</div>
                <div className="min-w-0 flex-1 text-xs text-slate-300 whitespace-pre-line">
                {hasSpyglass ? (
                  <>
                    <span style={{ color: TIER_COLORS[selectedBoss.tier] || '#f0a800' }}>
                      {tr('guild_boss_info_format', {
                        color: '',
                        icon: selectedBoss.icon,
                        name: selectedBoss.name,
                        tier: selectedBoss.tier.toUpperCase(),
                        hp: selectedBoss.hp,
                        atk: selectedBoss.atk,
                        xp: selectedBoss.xp,
                        gold: selectedBoss.gold,
                        min_level: selectedBoss.minLevel,
                        ok: (user.level || 1) >= selectedBoss.minLevel ? '✅' : '🔒',
                      }).replace(/<[^>]+>/g, '')}
                    </span>
                    {`\n🔭 ${tr('guild_spyglass_detail')}`}
                  </>
                ) : (
                  <>
                    <span className="font-bold" style={{ color: TIER_COLORS[selectedBoss.tier] || '#f0a800' }}>
                      {selectedBoss.icon} {selectedBoss.name} [{selectedBoss.tier.toUpperCase()}]
                    </span>
                    {`\n${tr('guild_boss_min_level', { min_level: selectedBoss.minLevel })}  ${(user.level || 1) >= selectedBoss.minLevel ? '✅' : '🔒'}`}
                    {`\n\n${tr('guild_spyglass_buy_hint')}`}
                  </>
                )}
                </div>
              </div>
            )}
            {hasSpyglass && (
              <p className="text-[11px] italic text-amber-300">{tr('guild_spyglass_active')}</p>
            )}
            <div className="flex flex-wrap gap-2">
              {isLeader ? (
                <>
                  <button type="button" onClick={startSolo}
                    className="ct-btn ct-btn-danger ct-btn-sm font-black">
                    {tr('guild_start_boss')}
                  </button>
                  <button type="button" onClick={openTeamDialog}
                    className="ct-btn ct-btn-primary ct-btn-sm font-black">
                    🛡️ {tr('raid_team_selection')}
                  </button>
                </>
              ) : (
                <button type="button" disabled
                  className="ct-btn ct-btn-secondary ct-btn-sm text-slate-500 cursor-not-allowed opacity-50">
                  {tr('guild_only_leader')}
                </button>
              )}
            </div>
          </>
        )}
      </section>

      </div>
      {/* Invites & join requests (parity _add_requests_and_invites) */}
      <InvitesBlock invites={invites} onAct={(id, ok) => void post(ok ? studio.acceptGuildInvite(id) : studio.rejectGuildInvite(id))} />
      {isLeader && (guild.requests || []).length > 0 && (
        <section className="ct-panel p-4 space-y-2">
          <h3 className="text-sm font-black text-slate-100">{tr('guild_join_requests')}</h3>
          {(guild.requests || []).map((req: any) => (
            <div key={req.id} className="flex items-center justify-between text-xs">
              <span>{tr('guild_join_request_format', { name: req.name, username: req.username })}</span>
              <span className="flex gap-1.5">
                <button type="button" onClick={() => void post(studio.approveGuildRequest(req.id))}
                  className="ct-btn ct-btn-success ct-btn-sm">{tr('guild_accept')}</button>
                <button type="button" onClick={() => void post(studio.rejectGuildRequest(req.id))}
                  className="ct-btn ct-btn-danger ct-btn-sm">{tr('guild_reject')}</button>
              </span>
            </div>
          ))}
        </section>
      )}

      {/* ── Dialog raid team (parity _show_team_selection) ── */}
      {teamDlg && selectedBoss && (
        <div className="ct-backdrop fixed inset-0 z-[70] flex items-center justify-center p-4">
          <div ref={teamTrap} role="dialog" aria-modal="true" aria-label={tr('raid_team_selection_title')} className="ct-dialog max-w-md w-full p-6 space-y-3">
            <h3 className="text-lg font-black text-slate-100">{tr('raid_team_selection')}</h3>
            <p className="text-xs text-slate-400 whitespace-pre-line">
              {tr('raid_team_selection_info', {
                min_lvl: selectedBoss.minLevel,
                max_lvl: selectedBoss.maxLevel ?? 999,
              })}
            </p>
            <div className="space-y-1.5 max-h-60 overflow-y-auto">
              {regular
                .filter((m) => m.level >= selectedBoss.minLevel && (!selectedBoss.maxLevel || m.level <= selectedBoss.maxLevel))
                .map((m) => (
                  <label key={m.id} className="flex items-center gap-2 text-sm text-slate-200">
                    <input type="checkbox" checked={participantOfTeam(String(m.id))} onChange={() => toggleTeam(String(m.id))}
                      className="accent-amber-400" />
                    {m.displayName || m.name} (Lv.{m.level})
                  </label>
                ))}
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setTeamDlg(false)}
                className="px-4 py-2 rounded-xl bg-slate-800 text-slate-300 text-xs font-bold">{tr('btn_cancel')}</button>
              <button type="button" onClick={startWithTeam}
                className="ct-btn ct-btn-gold ct-btn-sm font-black">{tr('raid_start_btn')}</button>
            </div>
          </div>
        </div>
      )}

      {/* H08 (v1.7.0): dialog hasil serangan dihapus — digantikan kotak pesan
          di dalam seksi arena (lihat ct-arena-msg di atas judul LIVE). */}

      {/* ── Dialog custom boss (parity CustomBossDialog) ── */}
      {bossModal && (
        <div className="ct-backdrop fixed inset-0 z-[70] flex items-center justify-center p-4">
          <div ref={bossTrap} role="dialog" aria-modal="true" aria-label={tr('cboss_title')} className="ct-dialog max-w-md w-full p-6 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-black text-slate-100">{tr('cboss_title')}</h3>
              <button type="button" onClick={() => setBossModal(false)} aria-label={tr('btn_close')} className="text-slate-400"><X className="w-5 h-5" /></button>
            </div>
            <div>
              <label htmlFor="guild-custom-name" className="text-xs text-slate-400 font-semibold">{tr('cboss_name')}</label>
              <input id="guild-custom-name" value={cbName} onChange={(e) => setCbName(e.target.value)} placeholder="👾 ..."
                className="w-full px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-slate-100 text-sm" />
            </div>
            <div>
              <label className="text-xs text-slate-400 font-semibold">{tr('cboss_icon')}</label>
              <div className="flex flex-wrap gap-1.5 mt-1">
                {CUSTOM_BOSS_ICONS.map((ic) => (
                  <button key={ic} type="button" aria-label={`${tr('cboss_icon')} ${ic}`} aria-pressed={cbIcon === ic} onClick={() => setCbIcon(ic)}
                    className={`ct-socket w-9 h-9 rounded-lg text-lg flex items-center justify-center ${cbIcon === ic ? 'ct-glow bg-amber-500/20 border-amber-500/60' : 'bg-slate-800 border-slate-700'}`}>{ic}</button>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label id="guild-hp-label" className="text-xs text-slate-400 font-semibold">{tr('cboss_hp')}</label>
                <NumberInput ariaLabelledBy="guild-hp-label" value={cbHp} onValueChange={setCbHp} min={100} max={10000} integer emptyValue={100}
                  inputClassName="w-full px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-slate-100 text-sm" />
              </div>
              <div>
                <label id="guild-atk-label" className="text-xs text-slate-400 font-semibold">{tr('cboss_atk')}</label>
                <NumberInput ariaLabelledBy="guild-atk-label" value={cbAtk} onValueChange={setCbAtk} min={1} max={150} integer emptyValue={1}
                  inputClassName="w-full px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-slate-100 text-sm" />
              </div>
              <div>
                <label id="guild-minlvl-label" className="text-xs text-slate-400 font-semibold">{tr('cboss_minlvl')}</label>
                <NumberInput ariaLabelledBy="guild-minlvl-label" value={cbMinLvl} onValueChange={setCbMinLvl} min={1} max={99} integer emptyValue={1}
                  inputClassName="w-full px-3 py-2 rounded-xl bg-slate-800 border border-slate-700 text-slate-100 text-sm" />
              </div>
            </div>
            <div className="flex items-center justify-end gap-2 pt-1">
              <button type="button" onClick={() => setBossModal(false)}
                className="px-4 py-2 rounded-xl bg-slate-800 text-slate-300 text-xs font-semibold">{tr('btn_cancel')}</button>
              <button type="button"
                onClick={() => {
                  if (!cbName.trim()) return;
                  void post(studio.customBoss({ name: cbName.trim(), icon: cbIcon, hp: cbHp, atk: cbAtk, minLevel: cbMinLvl }));
                  setBossModal(false);
                }}
                className="ct-btn ct-btn-gold ct-btn-sm">
                {tr('cboss_create')}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Dialog Guild Chat (parity GuildChatDialog lokal) ── */}
      {chatOpen && (
        <div className="ct-backdrop fixed inset-0 z-[70] flex items-center justify-center p-4">
          <div ref={chatTrap} role="dialog" aria-modal="true" aria-label={tr('guild_chat_title')} className="w-full max-w-md bg-slate-900 border border-slate-700 rounded-2xl p-5 space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-black text-slate-100">{tr('guild_chat_title')}</h3>
              <div className="flex items-center gap-2">
                {chatIsLeader && (
                  <button type="button" onClick={doClearGuildChat}
                    className="text-[11px] px-2 py-1 rounded-lg bg-slate-800 text-slate-400 hover:text-rose-300">{tr('chat_clear_all')}</button>
                )}
                <button type="button" onClick={closeGuildChat} aria-label={tr('btn_close')} className="text-slate-400 text-lg leading-none">×</button>
              </div>
            </div>
            <div className="h-72 overflow-y-auto rounded-xl border border-slate-800 bg-slate-950 p-3 space-y-1.5">
              {chatLoadState === 'loading' && <p role="status" className="text-slate-300">{tr('d10_chat_loading')}</p>}
              {chatLoadState === 'error' && <p role="alert" className="text-rose-300">{tr('d10_chat_error')}</p>}
              {chatLoadState === 'ready' && guildMsgs.length === 0 && <p className="text-slate-400">{tr('d10_chat_empty')}</p>}
              {guildMsgs.map((m) => (
                <div key={m.id} className={`text-xs ${m.isSelf ? 'text-amber-200' : 'text-slate-300'}`}>
                  {tr('guild_chat_message_format', {
                    time: fmtChatTime(m.createdAt, m.epoch),
                    name: m.senderName,
                    message: m.text,
                  })}
                </div>
              ))}
            </div>
            <div className="flex gap-2">
              <input aria-label={tr('chat_input_placeholder')} value={chatText} onChange={(e) => setChatText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') sendGuildChat(); }}
                placeholder={tr('chat_input_placeholder')}
                className="flex-1 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-100" />
              <button type="button" onClick={sendGuildChat}
                className="px-4 py-2 rounded-xl bg-sky-600 text-white text-xs font-bold">{tr('chat_send_btn')}</button>
            </div>
          </div>
        </div>
      )}

      {/* ── P26: Leader undang teman (server-enforced) ── */}
      {inviteFriendDlg && (
        <div className="ct-backdrop fixed inset-0 z-[70] flex items-center justify-center p-4">
          <div ref={inviteTrap} role="dialog" aria-modal="true" aria-label={tr('guild_invite_friend_title')} className="w-full max-w-md bg-slate-900 border border-slate-700 rounded-2xl p-5 space-y-3 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-black text-slate-100">{tr('guild_invite_friend_title')}</h3>
              <button type="button" onClick={() => setInviteFriendDlg(false)} aria-label={tr('btn_close')} className="text-slate-400 text-lg leading-none">×</button>
            </div>
            {(friends || []).length === 0 ? (
              <p className="text-xs text-slate-500 text-center py-6">{tr('guild_invite_friend_empty')}</p>
            ) : (
              <div className="space-y-2">
                {(friends || []).map((f: any) => (
                  <div key={f.id} className="flex items-center gap-2 rounded-lg bg-slate-800/60 border border-slate-700 px-3 py-2">
                    <span className="text-xl">{f.avatarEmoji || '⚔️'}</span>
                    <span className="flex-1 text-xs">
                      <b className="text-slate-100">{f.displayName || f.name}</b>
                      <span className="text-slate-500 block">@{f.username}</span>
                    </span>
                    <button type="button"
                      onClick={() => void post(studio.inviteGuildFriend(String(f.id)))}
                      className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold">
                      {tr('guild_invite_friend_send')}
                    </button>
                  </div>
                ))}
              </div>
            )}
            <div className="flex justify-end">
              <button type="button" onClick={() => setInviteFriendDlg(false)}
                className="px-4 py-2 rounded-xl bg-slate-800 text-slate-300 text-xs font-semibold">{tr('btn_close')}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

function MemberCard({ m, isLeader, currentUserId, isMe, leadersView, onKick, onTransfer }: {
  m: any; isLeader: boolean; currentUserId: string; isMe?: boolean; leadersView: boolean;
  onKick: (id: string) => void; onTransfer: (id: string) => void;
}) {
  const hp = Number(m.hp ?? 0); const maxHp = Math.max(1, Number(m.maxHp ?? 1));
  return (
    <div className={`rounded-xl border p-3 space-y-1.5 bg-slate-900/80 ${isLeader ? 'border-amber-500/70' : 'border-slate-800'}`}>
      <div className="flex items-center gap-2">
        <span className="text-2xl">{m.avatarEmoji || '⚔️'}</span>
        <span className="flex-1 min-w-0 break-words text-xs font-bold text-slate-100">{m.displayName || m.name}</span>
        {isLeader && <span className="text-sm">👑</span>}
      </div>
      <div className="text-[10px] text-slate-500">{tr('level_abbr', { level: m.level || 1 })}</div>
      <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
        <div className={`h-full ${hp > 0 ? 'bg-lime-500' : 'bg-rose-500'}`}
          style={{ width: `${Math.max(2, (hp / maxHp) * 100)}%` }} />
      </div>
      {leadersView && !isMe && String(m.id) !== currentUserId && (
        <div className="flex gap-1.5 pt-1">
          <button type="button" aria-label={`${tr('guild_kick')}: ${m.displayName || m.name}`} onClick={() => { if (window.confirm(tr('d10_kick_confirm', { name: m.displayName || m.name }))) onKick(String(m.id)); }}
            className="min-w-[45px] px-2 py-1 rounded-lg bg-rose-900/50 hover:bg-rose-900/80 text-rose-200 text-[11px] font-bold">{tr('guild_kick')}</button>
          <button type="button" aria-label={`${tr('guild_transfer')}: ${m.displayName || m.name}`} onClick={() => onTransfer(String(m.id))}
            className="min-w-[60px] px-2 py-1 rounded-lg bg-amber-900/50 hover:bg-amber-900/80 text-amber-200 text-[11px] font-bold">{tr('guild_transfer')}</button>
        </div>
      )}
    </div>
  );
}

function InvitesBlock({ invites, onAct }: { invites: { id: string; guildName: string }[]; onAct: (id: string, ok: boolean) => void }) {
  if (!invites.length) return null;
  return (
    <section className="ct-panel p-4 space-y-2">
      <h3 className="text-sm font-black text-slate-100">{tr('guild_invites')}</h3>
      {invites.map((inv) => (
        <div key={inv.id} className="flex items-center justify-between text-xs">
          <span>{tr('guild_invite_from', { name: inv.guildName })}</span>
          <span className="flex gap-1.5">
            <button type="button" onClick={() => onAct(inv.id, true)}
              className="ct-btn ct-btn-success ct-btn-sm">{tr('guild_accept')}</button>
            <button type="button" onClick={() => onAct(inv.id, false)}
              className="ct-btn ct-btn-danger ct-btn-sm">{tr('guild_reject')}</button>
          </span>
        </div>
      ))}
    </section>
  );
}
