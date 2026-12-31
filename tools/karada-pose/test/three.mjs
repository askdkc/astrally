// Lets Node find `three` in vendor/, as the import map does in the browser.
import { registerHooks } from 'node:module'
registerHooks({ resolve: (name, context, next) => name === 'three' ? { url: new URL('../vendor/three.module.min.js', import.meta.url).href, shortCircuit: true } : next(name, context) })
