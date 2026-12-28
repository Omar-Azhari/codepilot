import { describe, expect, it } from 'vitest';
import { compileRule } from '../src/legacy/rules-engine.js';

describe('compileRule', () => {
  it('compares numeric fields', () => {
    expect(compileRule('carrier.onTimeRate < 0.8')({ onTimeRate: 0.71 })).toBe(true);
  });
  it('compares quoted string literals', () => {
    expect(compileRule("carrier.scac === 'XQZT'")({ scac: 'HFLX' })).toBe(false);
  });
  it('rejects anything that is not a simple comparison', () => {
    expect(() => compileRule('process.exit(1)')).toThrow(/unsupported rule/);
  });
});
