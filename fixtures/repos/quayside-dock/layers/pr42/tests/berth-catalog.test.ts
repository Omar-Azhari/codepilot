import { describe, expect, it } from 'vitest';
import { BERTHS, berthsInZone } from '../src/data/berth-catalog.js';

describe('berth catalogue', () => {
  it('has unique berth codes', () => {
    expect(new Set(BERTHS.map((b) => b.code)).size).toBe(BERTHS.length);
  });
  it('filters by zone', () => {
    expect(berthsInZone('cold-store').every((b) => b.reefer)).toBe(true);
  });
});
