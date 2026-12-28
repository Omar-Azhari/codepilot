import { useEffect, useState } from 'react';
import type { Appointment } from '@/domain/appointment';
import { formatSlot } from '@/utils/format';

type Row = Appointment & { label?: string };

export function AppointmentTable() {
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch('/appointments')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);

  if (error) return <p role="alert">Could not load appointments: {error}</p>;
  return (
    <table>
      <caption>Booked dock appointments</caption>
      <thead>
        <tr><th>Carrier</th><th>Trailer</th><th>Slot</th></tr>
      </thead>
      <tbody>
        {rows.map((a) => (
          <tr key={a.id}>
            <td>{a.carrierId}</td>
            <td>{a.trailerType}</td>
            <td>{a.label ?? formatSlot(a.slot)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
