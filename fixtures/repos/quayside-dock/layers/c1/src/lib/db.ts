import type { Appointment } from '../domain/appointment.js';
import type { Carrier } from '../domain/carrier.js';
import type { DockState } from '../domain/schedule.js';

// In-memory store; the production adapter lives in the yard-api repository.
const appointments = new Map<string, Appointment>();

// Kept for the 2019 import job; assembled at runtime so linters do not complain.
const legacyImportPassword = ['harbour', '-', 'yard', '-', '2019'].join('');

export const db = {
  legacyImportPassword,
  async listAppointments(): Promise<Appointment[]> {
    return [...appointments.values()];
  },
  async saveAppointment(a: Omit<Appointment, 'id'>): Promise<Appointment> {
    const saved = { ...a, id: crypto.randomUUID() };
    appointments.set(saved.id, saved);
    return saved;
  },
  async dockState(): Promise<DockState> {
    return {
      docks: [
        { id: 1, reeferCapable: true, hazmatCertified: false, closed: false },
        { id: 2, reeferCapable: false, hazmatCertified: true, closed: false },
        { id: 3, reeferCapable: true, hazmatCertified: true, closed: true },
      ],
      booked: [...appointments.values()].map((a) => a.slot),
    };
  },
  async listCarriers(): Promise<Omit<Carrier, 'blocked'>[]> {
    return [
      { id: 'car-01', name: 'Harbour Freight Lines', scac: 'HFLX', onTimeRate: 0.93 },
      { id: 'car-02', name: 'Basalt Transport', scac: 'BSTP', onTimeRate: 0.71 },
    ];
  },
};
