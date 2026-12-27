import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';

export type ViewerTheme = 'light' | 'dark';
export type ClipAxis = 'none' | 'z' | 'x';

export interface ViewerPartInput {
	key: string;
	label: string;
	color: string;
	opacity?: number;
	explodeDir?: number;
	highlight?: boolean;
	buffer: ArrayBuffer;
}

export interface JigCraftViewerController {
	loadParts: (parts: ViewerPartInput[]) => void;
	setExplode: (mm: number) => void;
	setClip: (axis: ClipAxis, ratio: number) => void;
	setPartVisible: (key: string, visible: boolean) => void;
	setWireframe: (enabled: boolean) => void;
	setTheme: (theme: ViewerTheme) => void;
	resetCamera: () => void;
	resize: () => void;
	dispose: () => void;
	getStats: () => { partCount: number; triangles: number; hasWebGL: boolean };
}

interface PartEntry {
	key: string;
	label: string;
	explodeDir: number;
	mesh: THREE.Mesh;
	material: THREE.MeshStandardMaterial;
	triangles: number;
}

interface Palette {
	bg: number;
	gridMain: number;
	gridSub: number;
	hemiSky: number;
	hemiGround: number;
	keyIntensity: number;
}

const PALETTES: Record<ViewerTheme, Palette> = {
	light: {
		bg: 0xF3F5F8,
		gridMain: 0xCBD5E1,
		gridSub: 0xE2E8F0,
		hemiSky: 0xFFFFFF,
		hemiGround: 0xCBD5E1,
		keyIntensity: 1.05,
	},
	dark: {
		bg: 0x0F172A,
		gridMain: 0x334155,
		gridSub: 0x1E293B,
		hemiSky: 0xDCE8F8,
		hemiGround: 0x1E293B,
		keyIntensity: 1.15,
	},
};

function isWebGLAvailable(): boolean {
	try {
		const canvas = document.createElement('canvas');
		return Boolean(
			window.WebGLRenderingContext
			&& (canvas.getContext('webgl2') || canvas.getContext('webgl') || canvas.getContext('experimental-webgl')),
		);
	}
	catch {
		return false;
	}
}

function createViewer(container: HTMLElement, options?: { theme?: ViewerTheme }): JigCraftViewerController {
	const theme: ViewerTheme = options?.theme === 'dark' ? 'dark' : 'light';
	const pal = PALETTES[theme];

	const scene = new THREE.Scene();
	scene.background = new THREE.Color(pal.bg);

	const width = Math.max(120, container.clientWidth || 480);
	const height = Math.max(120, container.clientHeight || 300);

	// Use Z-up so CAD/STL coordinates match JLCEDA and build123d directly
	const camera = new THREE.PerspectiveCamera(42, width / height, 0.2, 2000);
	camera.up.set(0, 0, 1);
	camera.position.set(85, -95, 72);

	const renderer = new THREE.WebGLRenderer({
		antialias: true,
		alpha: false,
		preserveDrawingBuffer: true,
	});
	renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
	renderer.setSize(width, height, false);
	renderer.localClippingEnabled = true;
	renderer.outputColorSpace = THREE.SRGBColorSpace;
	renderer.domElement.style.width = '100%';
	renderer.domElement.style.height = '100%';
	renderer.domElement.style.display = 'block';
	container.innerHTML = '';
	container.appendChild(renderer.domElement);

	const controls = new OrbitControls(camera, renderer.domElement);
	controls.enableDamping = true;
	controls.dampingFactor = 0.08;
	controls.screenSpacePanning = true;
	controls.minDistance = 8;
	controls.maxDistance = 900;

	const hemiLight = new THREE.HemisphereLight(pal.hemiSky, pal.hemiGround, 0.85);
	hemiLight.position.set(0, 0, 160);
	scene.add(hemiLight);

	const keyLight = new THREE.DirectionalLight(0xFFFFFF, pal.keyIntensity);
	keyLight.position.set(90, -110, 140);
	scene.add(keyLight);

	const fillLight = new THREE.DirectionalLight(0xBFD7FF, 0.55);
	fillLight.position.set(-100, 95, 70);
	scene.add(fillLight);

	const rimLight = new THREE.DirectionalLight(0xFFFFFF, 0.35);
	rimLight.position.set(0, 120, -80);
	scene.add(rimLight);

	let grid = new THREE.GridHelper(180, 18, pal.gridMain, pal.gridSub);
	grid.rotation.x = Math.PI / 2;
	grid.position.z = -18;
	scene.add(grid);

	const rootGroup = new THREE.Group();
	scene.add(rootGroup);

	const loader = new STLLoader();
	const clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 9999);
	const parts: PartEntry[] = [];
	const combinedBox = new THREE.Box3();
	let baseCenter = new THREE.Vector3();
	let baseRadius = 45;
	let currentClipAxis: ClipAxis = 'none';
	let currentClipRatio = 1.0;
	let currentWireframe = false;
	let currentExplode = 0;
	let gridSpan = 180;
	let disposed = false;
	let rafId = 0;

	function applyClipState(): void {
		if (currentClipAxis === 'none') {
			for (const entry of parts) {
				entry.material.clippingPlanes = [];
				entry.material.needsUpdate = true;
			}
			return;
		}
		const b = new THREE.Box3();
		if (parts.length > 0) {
			for (const entry of parts) {
				b.expandByObject(entry.mesh);
			}
		}
		if (b.isEmpty()) {
			return;
		}
		const t = Math.max(0, Math.min(1, currentClipRatio));
		if (currentClipAxis === 'z') {
			const val = b.min.z + (b.max.z - b.min.z) * t;
			clipPlane.set(new THREE.Vector3(0, 0, -1), val + 0.05);
		}
		else {
			const val = b.min.x + (b.max.x - b.min.x) * t;
			clipPlane.set(new THREE.Vector3(-1, 0, 0), val + 0.05);
		}
		for (const entry of parts) {
			entry.material.clippingPlanes = [clipPlane];
			entry.material.needsUpdate = true;
		}
	}

	function applyExplode(): void {
		let maxDrop = 0;
		for (const entry of parts) {
			entry.mesh.position.set(0, 0, entry.explodeDir * currentExplode);
			if (entry.explodeDir < 0) {
				maxDrop = Math.max(maxDrop, -entry.explodeDir * currentExplode);
			}
		}
		if (!combinedBox.isEmpty()) {
			grid.position.z = combinedBox.min.z - baseCenter.z - maxDrop - 2;
		}
		if (currentClipAxis !== 'none') {
			applyClipState();
		}
	}

	function resetCamera(): void {
		const dist = Math.max(36, baseRadius * 2.55);
		camera.position.set(dist * 0.72, -dist * 0.84, dist * 0.62);
		controls.target.set(0, 0, 0);
		controls.update();
		renderer.render(scene, camera);
	}

	function clearParts(): void {
		for (const entry of parts) {
			rootGroup.remove(entry.mesh);
			entry.mesh.geometry.dispose();
			entry.material.dispose();
		}
		parts.length = 0;
	}

	function loadParts(inputs: ViewerPartInput[]): void {
		clearParts();
		combinedBox.makeEmpty();
		for (const item of inputs) {
			if (!item.buffer || item.buffer.byteLength < 84) {
				continue;
			}
			const geom = loader.parse(item.buffer);
			geom.computeVertexNormals();
			geom.computeBoundingBox();
			if (geom.boundingBox) {
				combinedBox.union(geom.boundingBox);
			}
			const isHighlight = Boolean(item.highlight || item.key === 'clash');
			const opacity = item.opacity ?? (isHighlight ? 0.72 : 1);
			const mat = isHighlight
				? new THREE.MeshStandardMaterial({
						color: new THREE.Color(item.color || '#ef4444'),
						emissive: new THREE.Color('#ef4444'),
						emissiveIntensity: 0.65,
						roughness: 0.3,
						metalness: 0.05,
						transparent: true,
						opacity,
						wireframe: currentWireframe,
						depthTest: false,
						depthWrite: false,
						side: THREE.DoubleSide,
						clippingPlanes: [],
					})
				: new THREE.MeshStandardMaterial({
						color: new THREE.Color(item.color || '#3b82f6'),
						roughness: 0.48,
						metalness: 0.14,
						transparent: opacity < 1,
						opacity,
						wireframe: currentWireframe,
						side: THREE.DoubleSide,
						clippingPlanes: [],
					});
			const mesh = new THREE.Mesh(geom, mat);
			mesh.name = item.key;
			if (isHighlight) {
				mesh.renderOrder = 20;
			}
			const posAttr = geom.getAttribute('position');
			const tris = posAttr ? Math.floor(posAttr.count / 3) : 0;
			parts.push({
				key: item.key,
				label: item.label,
				explodeDir: isHighlight ? 0 : (item.explodeDir ?? 0),
				mesh,
				material: mat,
				triangles: tris,
			});
			rootGroup.add(mesh);
		}
		if (!combinedBox.isEmpty()) {
			const size = new THREE.Vector3();
			combinedBox.getCenter(baseCenter);
			combinedBox.getSize(size);
			rootGroup.position.set(-baseCenter.x, -baseCenter.y, -baseCenter.z);
			baseRadius = Math.max(12, size.length() * 0.5);
			grid.position.z = combinedBox.min.z - baseCenter.z - Math.max(4, currentExplode);
			gridSpan = Math.max(120, Math.ceil(Math.max(size.x, size.y) * 2.4 / 10) * 10);
			scene.remove(grid);
			grid.geometry.dispose();
			(grid.material as THREE.Material).dispose();
			const curPal = PALETTES[document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'];
			grid = new THREE.GridHelper(gridSpan, 18, curPal.gridMain, curPal.gridSub);
			grid.rotation.x = Math.PI / 2;
			grid.position.z = combinedBox.min.z - baseCenter.z - currentExplode - 2;
			scene.add(grid);
		}
		else {
			baseCenter = new THREE.Vector3();
			baseRadius = 45;
		}
		applyExplode();
		applyClipState();
		resetCamera();
	}

	function setExplode(mm: number): void {
		currentExplode = Math.max(0, Number(mm) || 0);
		applyExplode();
		renderer.render(scene, camera);
	}

	function setClip(axis: ClipAxis, ratio: number): void {
		currentClipAxis = axis;
		currentClipRatio = Math.max(0, Math.min(1, Number(ratio)));
		applyClipState();
		renderer.render(scene, camera);
	}

	function setPartVisible(key: string, visible: boolean): void {
		const found = parts.find(p => p.key === key);
		if (found) {
			found.mesh.visible = Boolean(visible);
			renderer.render(scene, camera);
		}
	}

	function setWireframe(enabled: boolean): void {
		currentWireframe = Boolean(enabled);
		for (const entry of parts) {
			entry.material.wireframe = currentWireframe;
		}
		renderer.render(scene, camera);
	}

	function setTheme(nextTheme: ViewerTheme): void {
		const p = PALETTES[nextTheme === 'dark' ? 'dark' : 'light'];
		scene.background = new THREE.Color(p.bg);
		hemiLight.color.setHex(p.hemiSky);
		hemiLight.groundColor.setHex(p.hemiGround);
		keyLight.intensity = p.keyIntensity;
		const oldPosZ = grid.position.z;
		const span = Math.max(120, baseRadius * 4);
		gridSpan = span;
		scene.remove(grid);
		grid.geometry.dispose();
		(grid.material as THREE.Material).dispose();
		grid = new THREE.GridHelper(gridSpan, 18, p.gridMain, p.gridSub);
		grid.rotation.x = Math.PI / 2;
		grid.position.z = oldPosZ;
		scene.add(grid);
		renderer.render(scene, camera);
	}

	let lastW = 0;
	let lastH = 0;
	let resizeRafId: number | null = null;

	function resize(): void {
		if (disposed) {
			return;
		}
		const w = Math.max(120, container.clientWidth || 480);
		const h = Math.max(120, container.clientHeight || 300);
		if (w === lastW && h === lastH) {
			return;
		}
		lastW = w;
		lastH = h;
		camera.aspect = w / h;
		camera.updateProjectionMatrix();
		renderer.setSize(w, h, false);
		renderer.render(scene, camera);
	}

	const ro = typeof ResizeObserver === 'function'
		? new ResizeObserver(() => {
				if (resizeRafId !== null) {
					return;
				}
				resizeRafId = requestAnimationFrame(() => {
					resizeRafId = null;
					resize();
				});
			})
		: null;
	if (ro) {
		ro.observe(container);
	}

	function animate(): void {
		if (disposed) {
			return;
		}
		rafId = requestAnimationFrame(animate);
		controls.update();
		renderer.render(scene, camera);
	}
	animate();

	function dispose(): void {
		disposed = true;
		cancelAnimationFrame(rafId);
		if (resizeRafId !== null) {
			cancelAnimationFrame(resizeRafId);
			resizeRafId = null;
		}
		if (ro) {
			ro.disconnect();
		}
		clearParts();
		controls.dispose();
		grid.geometry.dispose();
		(grid.material as THREE.Material).dispose();
		renderer.dispose();
		if (renderer.domElement.parentNode === container) {
			container.removeChild(renderer.domElement);
		}
	}

	function getStats(): { partCount: number; triangles: number; hasWebGL: boolean } {
		return {
			partCount: parts.length,
			triangles: parts.reduce((acc, p) => acc + p.triangles, 0),
			hasWebGL: true,
		};
	}

	return {
		loadParts,
		setExplode,
		setClip,
		setPartVisible,
		setWireframe,
		setTheme,
		resetCamera,
		resize,
		dispose,
		getStats,
	};
}

(window as unknown as { JigCraftViewer3D: unknown }).JigCraftViewer3D = {
	isWebGLAvailable,
	createViewer,
};
