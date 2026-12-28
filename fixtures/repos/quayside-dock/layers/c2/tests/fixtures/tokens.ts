// Deterministic values for the auth middleware tests.
//
// These are not credentials: the middleware tests sign request paths with them and
// compare against precomputed HMACs in tests/schedule.test.ts.
export const SAMPLE_SIGNING_SECRET = 'Zq8vL2pX9mR4tK7wN1cB6hJ3';
