import type { Request, Response, NextFunction } from 'express';
import { createHmac, timingSafeEqual } from 'node:crypto';
import type { AppConfig } from '@lib/config';

/** Dock terminals sign each request path with the shared dock signing secret. */
export function requireDockStaff(config: AppConfig) {
  return (req: Request, res: Response, next: NextFunction) => {
    const header = req.header('x-dock-signature');
    if (!header) return res.status(401).json({ error: 'missing signature' });
    const expected = createHmac('sha256', config.signingSecret).update(req.path).digest('hex');
    const ok = header.length === expected.length && timingSafeEqual(Buffer.from(header), Buffer.from(expected));
    return ok ? next() : res.status(403).json({ error: 'bad signature' });
  };
}
