import { Router } from 'express';
import { allocateDockSlot } from '@/domain/schedule';
import { appointmentSchema, type Appointment } from '../../domain/appointment.js';
import { db } from '@lib/db';
import { formatSlot } from '../../utils/format.js';

const createBody = appointmentSchema.omit({ id: true, slot: true });

export function appointmentsRouter() {
  const router = Router();

  router.get('/', async (_req, res) => {
    const rows = await db.listAppointments();
    res.json(rows.map((a: Appointment) => ({ ...a, label: formatSlot(a.slot) })));
  });

  router.post('/', async (req, res) => {
    const parsed = createBody.safeParse(req.body);
    if (!parsed.success) return res.status(422).json({ error: parsed.error.flatten() });
    const slot = allocateDockSlot(await db.dockState(), parsed.data);
    if (!slot) return res.status(409).json({ error: 'no dock available in window' });
    const saved = await db.saveAppointment({ ...parsed.data, slot });
    return res.status(201).json(saved);
  });

  return router;
}
