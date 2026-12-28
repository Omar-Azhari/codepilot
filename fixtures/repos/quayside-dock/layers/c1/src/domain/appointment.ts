import { z } from 'zod';

export const appointmentSchema = z.object({
  id: z.string().uuid(),
  carrierId: z.string().min(1),
  trailerType: z.enum(['dry-van', 'reefer', 'flatbed']),
  pallets: z.number().int().min(1).max(30),
  windowStart: z.string().datetime(),
  windowEnd: z.string().datetime(),
  hazmat: z.boolean().default(false),
  slot: z.object({ dock: z.number().int(), start: z.string(), end: z.string() }),
});

export type Appointment = z.infer<typeof appointmentSchema>;
export type AppointmentRequest = Omit<Appointment, 'id' | 'slot'>;
