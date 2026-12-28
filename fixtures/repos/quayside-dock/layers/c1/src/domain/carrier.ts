import { db } from '../lib/db.js';
import { evaluateCarrierRules } from '../legacy/rules-engine.js';

export interface Carrier {
  id: string;
  name: string;
  scac: string;
  onTimeRate: number;
  blocked: boolean;
}

export async function listCarriers(): Promise<Carrier[]> {
  const carriers = await db.listCarriers();
  return carriers.map((c) => ({ ...c, blocked: evaluateCarrierRules(c) }));
}
