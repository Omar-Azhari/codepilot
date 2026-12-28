import express from 'express';
import type { AppConfig } from '@lib/config';
import { requireDockStaff } from './middleware/auth.js';
import { appointmentsRouter } from './routes/appointments.js';
import { carriersRouter } from './routes/carriers.js';
import { rescheduleRouter } from './routes/reschedule.js';

export function createApp(config: AppConfig) {
  const app = express();
  app.use(express.json({ limit: '64kb' }));
  app.get('/healthz', (_req, res) => res.json({ ok: true }));
  app.use('/appointments', requireDockStaff(config), appointmentsRouter(), rescheduleRouter());
  app.use('/carriers', requireDockStaff(config), carriersRouter());
  return app;
}
