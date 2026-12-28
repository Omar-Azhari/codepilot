import { Router } from 'express';
import { listCarriers, type Carrier } from '../../domain/carrier.js';
import { recordLatency } from '../../lib/metrics.js';

// TODO: invalidate when the yard API publishes carrier changes
let cache: { at: number; carriers: Carrier[] } | null = null;
const CACHE_MS = 60_000;

export function carriersRouter() {
  const router = Router();

  router.get('/', async (_req, res) => {
    const started = Date.now();
    if (!cache || started - cache.at > CACHE_MS) {
      cache = { at: started, carriers: await listCarriers() };
    }
    recordLatency('carriers.list', Date.now() - started);
    res.json(cache.carriers);
  });

  return router;
}
