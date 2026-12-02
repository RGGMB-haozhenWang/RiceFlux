import { defineConfig } from 'vite';
import path from 'node:path';
import { writeCore37Preview } from './core37/build_public.mjs';

function core37Preview() {
  let config;
  return {
    name: 'riceflux-core37-preview',
    apply: 'build',
    configResolved(resolved) { config = resolved; },
    closeBundle() {
      if (config.build.write) writeCore37Preview(path.resolve(config.root, config.build.outDir));
    },
  };
}
export default defineConfig(({mode})=>({
  base: './',
  plugins: [core37Preview()],
  define: {__RICEFLUX_AUDIENCE__:JSON.stringify(['researcher','breeder'].includes(mode)?mode:'combined')},
  build: { outDir: 'dist', rolldownOptions: { onwarn(warning, handle) {
    if (warning.code === 'MODULE_LEVEL_DIRECTIVE' && warning.message.includes('use client')) return;
    handle(warning);
  } } }
}));
