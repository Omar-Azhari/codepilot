import { Router } from 'express';
import { listCarriers } from '../../domain/carrier.js';
import { recordLatency } from '../../lib/metrics.js';

export function carriersRouter() {
  const router = Router();

  router.get('/', async (_req, res) => {
    const started = Date.now();
    const carriers = await listCarriers();
    recordLatency('carriers.list', Date.now() - started);
    res.json(carriers);
  });

  return router;
}
