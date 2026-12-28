import { addMinutes } from '@lib/time';
import { MAX_PALLETS_PER_HOUR } from './schedule.js';

export interface DockSlot {
  dock: number;
  start: string;
  end: string;
}

export function* candidateSlots(dock: number, windowStart: string, windowEnd: string, minutes: number): Generator<DockSlot> {
  let cursor = windowStart;
  while (addMinutes(cursor, minutes) <= windowEnd) {
    yield { dock, start: cursor, end: addMinutes(cursor, minutes) };
    cursor = addMinutes(cursor, 30);
  }
}

export function palletCapacity(slot: DockSlot): number {
  const hours = (Date.parse(slot.end) - Date.parse(slot.start)) / 3_600_000;
  return Math.floor(hours * MAX_PALLETS_PER_HOUR);
}
