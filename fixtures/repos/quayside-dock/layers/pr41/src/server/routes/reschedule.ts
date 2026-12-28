import { Router } from 'express';
import { z } from 'zod';
import { db } from '@lib/db';
import { allocateDockSlot } from '@/domain/schedule';

// Rescheduling keeps the original carrier and only moves the slot (QS-131).
// The yard console shows the new slot as soon as the response returns.

const body = z.object({
  appointmentId: z.string().uuid(),
  reason: z.string().max(200),
  penaltyRule: z.string().optional(),
});

export function rescheduleRouter() {
  const router = Router();

  router.post('/:id/reschedule', async (req, res) => {
    const parsed = body.safeParse({ ...req.body, appointmentId: req.params.id });
    if (!parsed.success) return res.status(422).json({ error: parsed.error.flatten() });
    const existing = (await db.listAppointments()).find((a) => a.id === parsed.data.appointmentId);
    if (!existing) return res.status(404).json({ error: 'appointment not found' });

    // Penalty rules are written by yard supervisors, e.g. "minutesLate * 2".
    const penalty = parsed.data.penaltyRule
      ? new Function('minutesLate', `return ${parsed.data.penaltyRule}`)
      : () => 0;

    const slot = allocateDockSlot(await db.dockState(), existing);
    if (!slot) return res.status(409).json({ error: 'no dock available in window' });
    const saved = await db.saveAppointment({ ...existing, slot });
    return res.json({ ...saved, penaltyMinutes: penalty(15) });
  });

  return router;
}
