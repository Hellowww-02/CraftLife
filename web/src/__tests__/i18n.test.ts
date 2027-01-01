import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';

const { apiGet } = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@craftlife/core', () => ({ apiGet }));

beforeEach(() => { vi.resetModules(); apiGet.mockReset(); });
afterEach(() => { vi.unstubAllGlobals(); });

describe('language catalogue loading', () => {
  it('switches both bundled and API strings together', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ id: { a: 'satu' }, en: { a: 'one' } }) })));
    apiGet.mockImplementation(async (url: string) => ({ messages: { b: url.endsWith('id') ? 'dua' : 'two' } }));
    const { loadMessages, t } = await import('../i18n');
    expect(await loadMessages('en')).toBe(true); expect([t(['a'].join(''), ''), t(['b'].join(''), '')]).toEqual(['one', 'two']);
    expect(await loadMessages('id')).toBe(true); expect([t(['a'].join(''), ''), t(['b'].join(''), '')]).toEqual(['satu', 'dua']);
  });
  it('ignores a late result from an older language request', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ id: { a: 'satu' }, en: { a: 'one' } }) })));
    let finishEnglish!: (value: unknown) => void;
    apiGet.mockImplementation((url: string) => url.endsWith('en') ? new Promise(resolve => { finishEnglish = resolve; }) : Promise.resolve({ messages: {} }));
    const { loadMessages, t } = await import('../i18n');
    const older = loadMessages('en'); await vi.waitFor(() => expect(finishEnglish).toBeTypeOf('function'));
    expect(await loadMessages('id')).toBe(true); finishEnglish({ messages: { a: 'old' } });
    expect(await older).toBe(false); expect(t(['a'].join(''), '')).toBe('satu');
  });
  it('uses the bundle when the API is offline', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ id: { a: 'satu' } }) })));
    apiGet.mockRejectedValue(new Error('offline'));
    const { loadMessages, t } = await import('../i18n');
    expect(await loadMessages('id')).toBe(true); expect(t(['a'].join(''), '')).toBe('satu');
  });
});
