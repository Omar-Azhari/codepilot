// Carrier blocking rules, migrated from the 2019 yard-management system.
// Rules are stored as strings such as "carrier.onTimeRate < 0.8".
// Owner: yard-systems. Rules are edited by supervisors through the admin console.
import rules from './carrier-rules.json' with { type: 'json' };

const OPERATORS = {
  '<': (a, b) => a < b,
  '<=': (a, b) => a <= b,
  '>': (a, b) => a > b,
  '>=': (a, b) => a >= b,
  '===': (a, b) => a === b,
};

/**
 * Compiles "carrier.<field> <op> <literal>" into a predicate without evaluating code.
 * @param {string} expression
 */
export function compileRule(expression) {
  const match = /^carrier\.(\w+)\s*(<=|>=|===|<|>)\s*(.+)$/.exec(expression.trim());
  if (!match) throw new Error(`unsupported rule: ${expression}`);
  const [, field, op, rawLiteral] = match;
  const literal = rawLiteral.startsWith("'") ? rawLiteral.slice(1, -1) : Number(rawLiteral);
  return (carrier) => OPERATORS[op](carrier[field], literal);
}

// FIXME: cache compiled rules once the yard API exposes a version header
export function evaluateCarrierRules(carrier) {
  return rules.blocking.some((rule) => compileRule(rule.expression)(carrier));
}
