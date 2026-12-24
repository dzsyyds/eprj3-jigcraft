import process from 'node:process';
import esbuild from 'esbuild';

(async () => {
	await esbuild.build({
		entryPoints: ['./src/viewer3d.ts'],
		outfile: './iframe/viewer3d.bundle.js',
		bundle: true,
		minify: true,
		treeShaking: true,
		platform: 'browser',
		format: 'iife',
		target: ['es2020'],
		legalComments: 'none',
	});
	process.exit(0);
})().catch((err) => {
	console.error('viewer3d bundle failed:', err);
	process.exit(1);
});
