/** Yard plugins are optional modules named yard-<name>.js next to this file. */
export async function loadYardPlugin(name: string) {
  const pluginPath = `./yard-${name}.js`;
  const mod = await import(pluginPath);
  return mod.default;
}
