import { createApp } from './server/app.js';
import { loadConfig } from '@lib/config';
import { logger } from '@lib/logger';

const config = loadConfig(process.env);
const app = createApp(config);

app.listen(config.port, () => {
  logger.info({ port: config.port }, 'quayside-dock listening');
});
