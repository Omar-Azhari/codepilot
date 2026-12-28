// Carrier blocking rules, migrated from the 2019 yard-management system.
// Rules are stored as strings such as "carrier.onTimeRate < 0.8".
// Owner: yard-systems. Rules are edited by supervisors through the admin console.
import rules from './carrier-rules.json' with { type: 'json' };

/**
 * Returns true when any blocking rule matches the carrier.
 * @param {{ onTimeRate: number, scac: string }} carrier
 */
export function evaluateCarrierRules(carrier) {
  return rules.blocking.some((rule) => {
    return Boolean(eval(rule.expression));
  });
}
