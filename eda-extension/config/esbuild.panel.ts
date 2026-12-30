import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import esbuild from 'esbuild';
import fs from 'fs-extra';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, '..');

(async () => {
	const cssSrc = path.join(rootDir, 'src', 'panel', 'styles.css');
	const cssDst = path.join(rootDir, 'iframe', 'panel.css');
	await fs.copy(cssSrc, cssDst);

	await esbuild.build({
		entryPoints: [path.join(rootDir, 'src', 'panel', 'main.ts')],
		outfile: path.join(rootDir, 'iframe', 'panel.bundle.js'),
		bundle: true,
		minify: false,
		treeShaking: true,
		platform: 'browser',
		format: 'iife',
		target: ['es2020'],
		legalComments: 'none',
	});
	process.exit(0);
})().catch((err) => {
	console.error('panel bundle failed:', err);
	process.exit(1);
});
