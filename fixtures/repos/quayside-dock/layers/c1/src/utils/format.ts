import { format, parseISO } from 'date-fns';
import type { DockSlot } from '../domain/slots.js';

export function formatSlot(slot: DockSlot): string {
  const day = format(parseISO(slot.start), 'EEE d MMM HH:mm');
  const end = format(parseISO(slot.end), 'HH:mm');
  return `Dock ${slot.dock} · ${day}–${end}`;
}
