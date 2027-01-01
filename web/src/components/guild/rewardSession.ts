/** One automatic reward prompt per account per browser-tab session. */
export function createRewardSession(storage?: Pick<Storage, 'getItem' | 'setItem'> | null) {
  const checked = new Set<string>();
  return {
    shouldOpen(accountId: string, rewardCount: number): boolean {
      if (!accountId || checked.has(accountId)) return false;
      const key = `craftlife:guild-reward-check:${accountId}`;
      try { if (storage?.getItem(key) === '1') { checked.add(accountId); return false; } } catch { /* storage may be disabled */ }
      checked.add(accountId);
      try { storage?.setItem(key, '1'); } catch { /* keep the in-memory fallback */ }
      return rewardCount > 0;
    },
  };
}

let sessionStorageSafe: Storage | null = null;
try { sessionStorageSafe = window.sessionStorage; } catch { /* unavailable in some desktop contexts */ }
export const rewardSession = createRewardSession(sessionStorageSafe);
