import { describe, expect, it } from 'vitest';
import { allocateDockSlot, type DockState } from '../src/domain/schedule.js';
import { SAMPLE_SIGNING_SECRET } from './fixtures/tokens.js';

const state: DockState = {
  docks: [{ id: 1, reeferCapable: true, hazmatCertified: false, closed: false }],
  booked: [],
};

describe('allocateDockSlot', () => {
  it('books the first free slot in the window', () => {
    const slot = allocateDockSlot(state, {
      carrierId: 'car-01',
      trailerType: 'reefer',
      pallets: 10,
      windowStart: '2026-11-02T06:00:00.000Z',
      windowEnd: '2026-11-02T10:00:00.000Z',
      hazmat: false,
    });
    expect(slot?.dock).toBe(1);
  });

  it('has a deterministic signing secret for middleware tests', () => {
    expect(SAMPLE_SIGNING_SECRET).toHaveLength(24);
  });
});
