import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import esbuild from 'esbuild';
import fs from 'fs-extra';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, '..');

const STYLE_MARKER = '<link id="jigcraft-style" rel="stylesheet" href="./panel.css" />';
const SCRIPT_MARKER = '<script defer id="jigcraft-app" src="./panel.bundle.js"></script>';

(async () => {
	const cssSrc = path.join(rootDir, 'src', 'panel', 'styles.css');
	const cssDst = path.join(rootDir, 'iframe', 'panel.css');
	const jsDst = path.join(rootDir, 'iframe', 'panel.bundle.js');
	const templatePath = path.join(rootDir, 'src', 'panel', 'template.html');
	const htmlDst = path.join(rootDir, 'iframe', 'panel.html');

	await fs.copy(cssSrc, cssDst);

	await esbuild.build({
		entryPoints: [path.join(rootDir, 'src', 'panel', 'main.ts')],
		outfile: jsDst,
		bundle: true,
		minify: false,
		treeShaking: true,
		platform: 'browser',
		format: 'iife',
		target: ['es2020'],
		legalComments: 'none',
	});

	if (!(await fs.pathExists(templatePath))) {
		throw new Error(`Missing panel template: ${templatePath}`);
	}

	const template = await fs.readFile(templatePath, 'utf-8');
	if (!template.includes(STYLE_MARKER)) {
		throw new Error(`Missing style marker in ${templatePath}: ${STYLE_MARKER}`);
	}
	if (!template.includes(SCRIPT_MARKER)) {
		throw new Error(`Missing script marker in ${templatePath}: ${SCRIPT_MARKER}`);
	}

	const cssText = await fs.readFile(cssDst, 'utf-8');
	const jsText = await fs.readFile(jsDst, 'utf-8');
	const safeCss = cssText.replace(/<\/style/gi, '<\\/style');
	const safeJs = jsText.replace(/<\/script/gi, '<\\/script');

	const inlinedHtml = template
		.replace(STYLE_MARKER, () => `<style id="jigcraft-style">\n${safeCss}\n</style>`)
		.replace(SCRIPT_MARKER, () => `<script id="jigcraft-app">\n${safeJs}\n</script>`);

	await fs.writeFile(htmlDst, inlinedHtml, 'utf-8');
	process.exit(0);
})().catch((err) => {
	console.error('panel bundle failed:', err);
	process.exit(1);
});
