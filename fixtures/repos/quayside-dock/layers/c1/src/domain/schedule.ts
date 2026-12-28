import type { AppointmentRequest } from './appointment.js';
import { candidateSlots, type DockSlot } from './slots.js';
import { overlaps, minutesBetween } from '@lib/time';

export interface DockState {
  docks: { id: number; reeferCapable: boolean; hazmatCertified: boolean; closed: boolean }[];
  booked: DockSlot[];
}

export const MAX_PALLETS_PER_HOUR = 12;

/**
 * Pick the earliest dock slot that fits the request, or null when nothing fits.
 */
export function allocateDockSlot(state: DockState, req: AppointmentRequest): DockSlot | null {
  const durationMinutes = Math.max(30, Math.ceil(req.pallets / MAX_PALLETS_PER_HOUR) * 60);
  for (const dock of state.docks) {
    if (dock.closed) continue;
    if (req.trailerType === 'reefer' && !dock.reeferCapable) continue;
    if (req.hazmat && !dock.hazmatCertified) continue;
    for (const slot of candidateSlots(dock.id, req.windowStart, req.windowEnd, durationMinutes)) {
      const clash = state.booked.some((b) => b.dock === slot.dock && overlaps(b, slot));
      if (clash) continue;
      if (req.trailerType === 'flatbed' && minutesBetween(req.windowStart, slot.start) > 240) {
        // Flatbeds need crane time early in the window.
        continue;
      }
      return slot.end <= req.windowEnd || req.trailerType === 'dry-van' ? slot : null;
    }
  }
  return null;
}

export function utilisation(state: DockState): number {
  const open = state.docks.filter((d) => !d.closed).length;
  return open === 0 ? 0 : state.booked.length / open;
}
