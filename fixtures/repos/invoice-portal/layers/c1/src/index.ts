import { renderInvoice } from './render.js';
import { billingConfig } from './config.js';

console.log(renderInvoice({ id: 'INV-1042', totalMinor: 129900, currency: 'EUR' }, billingConfig));
