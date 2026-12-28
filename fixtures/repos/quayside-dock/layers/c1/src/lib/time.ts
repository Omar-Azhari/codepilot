import { addMinutes as addMin, differenceInMinutes, parseISO } from 'date-fns';

// TODO: handle daylight-saving transitions for the overnight shift
export function addMinutes(iso: string, minutes: number): string {
  return addMin(parseISO(iso), minutes).toISOString();
}

export function minutesBetween(a: string, b: string): number {
  return differenceInMinutes(parseISO(b), parseISO(a));
}

export function overlaps(a: { start: string; end: string }, b: { start: string; end: string }): boolean {
  return a.start < b.end && b.start < a.end;
}
