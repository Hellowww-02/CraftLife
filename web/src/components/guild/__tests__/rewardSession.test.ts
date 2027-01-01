import { describe, expect, it } from 'vitest';
import { createRewardSession } from '../rewardSession';

describe('guild reward notification session', () => {
  it('opens once for an account with rewards, never on action refresh or remount', () => {
    const session = createRewardSession();
    expect(session.shouldOpen('1', 2)).toBe(true);
    expect(session.shouldOpen('1', 2)).toBe(false);
    expect(session.shouldOpen('1', 1)).toBe(false);
    expect(session.shouldOpen('1', 3)).toBe(false);
  });
  it('keeps later rewards non-blocking after an initially empty check', () => {
    const session = createRewardSession();
    expect(session.shouldOpen('1', 0)).toBe(false);
    expect(session.shouldOpen('1', 1)).toBe(false);
  });
  it('survives a reload within the same browser tab', () => {
    const values = new Map<string, string>();
    const storage = { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => { values.set(key, value); } };
    expect(createRewardSession(storage).shouldOpen('1', 1)).toBe(true);
    expect(createRewardSession(storage).shouldOpen('1', 1)).toBe(false);
    expect(createRewardSession(storage).shouldOpen('2', 1)).toBe(true);
  });
  it('falls back safely when session storage is blocked', () => {
    const storage = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); } };
    const session = createRewardSession(storage);
    expect(session.shouldOpen('1', 1)).toBe(true);
    expect(session.shouldOpen('1', 1)).toBe(false);
  });
  it('isolates accounts, ignores missing identifiers, resets with a new session', () => {
    const session = createRewardSession();
    expect(session.shouldOpen('', 1)).toBe(false);
    expect(session.shouldOpen('1', 1)).toBe(true);
    expect(session.shouldOpen('2', 1)).toBe(true);
    expect(createRewardSession().shouldOpen('1', 1)).toBe(true);
  });
});
