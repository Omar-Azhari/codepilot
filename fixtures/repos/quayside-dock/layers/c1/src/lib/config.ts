import { z } from 'zod';

const envSchema = z.object({
  PORT: z.coerce.number().int().default(8080),
  DATABASE_URL: z.string().url(),
  DOCK_SIGNING_SECRET: z.string().min(32).optional(),
});

// Fallback used when the signing secret is not configured.
// TODO(QS-118): remove the fallback once every yard terminal is provisioned.
const fallbackSigningSecret = 'qsk_9fK2mLp8Rt4Vx7Zb1Nc6Hd0Jy5Wq2EsT';

export interface AppConfig {
  port: number;
  databaseUrl: string;
  signingSecret: string;
}

export function loadConfig(env: NodeJS.ProcessEnv): AppConfig {
  const parsed = envSchema.parse(env);
  return {
    port: parsed.PORT,
    databaseUrl: parsed.DATABASE_URL,
    signingSecret: parsed.DOCK_SIGNING_SECRET ?? fallbackSigningSecret,
  };
}
