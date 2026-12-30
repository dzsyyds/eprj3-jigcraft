import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';

export type ViewerTheme = 'light' | 'dark';
export type ClipAxis = 'none' | 'z' | 'x';
export type ViewPreset = 'iso' | 'top' | 'front' | 'right';
export type PartFormat = 'stl' | 'glb';

export interface ViewerStateSnapshot {
	explode: number;
	clipAxis: ClipAxis;
	clipRatio: number;
	wireframe: boolean;
	hiddenKeys: string[];
}

export interface ViewerPartInput {
	key: string;
	label: string;
	color: string;
	opacity?: number;
	explodeDir?: number;
	highlight?: boolean;
	format?: PartFormat;
	defaultVisible?: boolean;
	buffer: ArrayBuffer;
}

export interface JigCraftViewerController {
	loadParts: (parts: ViewerPartInput[]) => Promise<void>;
	setExplode: (mm: number) => void;
	setClip: (axis: ClipAxis, ratio: number) => void;
	setPartVisible: (key: string, visible: boolean) => void;
	setWireframe: (enabled: boolean) => void;
	setTheme: (theme: ViewerTheme) => void;
	setViewPreset: (preset: ViewPreset) => void;
	setPaused: (paused: boolean) => void;
	getState: () => ViewerStateSnapshot;
	applyViewState: (snap: Partial<ViewerStateSnapshot>) => void;
	resetCamera: () => void;
	resize: () => void;
	dispose: () => void;
	getStats: () => { partCount: number; triangles: number; hasWebGL: boolean; sizeMm: [number, number, number] };
}

interface PartEntry {
	key: string;
	label: string;
	explodeDir: number;
	object: THREE.Object3D;
	materials: THREE.Material[];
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
		keyIntensity: 1.12,
	},
	dark: {
		bg: 0x0F172A,
		gridMain: 0x334155,
		gridSub: 0x1E293B,
		hemiSky: 0xDCE8F8,
		hemiGround: 0x1E293B,
		keyIntensity: 1.22,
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

function isGlbBuffer(buffer: ArrayBuffer, declaredFormat?: PartFormat): boolean {
	if (declaredFormat === 'glb') {
		return true;
	}
	if (buffer.byteLength >= 4) {
		const magic = new Uint8Array(buffer, 0, 4);
		// ASCII "glTF" = 0x67 0x6C 0x54 0x46
		return magic[0] === 0x67 && magic[1] === 0x6C && magic[2] === 0x54 && magic[3] === 0x46;
	}
	return false;
}

function disposeObjectTree(obj: THREE.Object3D): void {
	const disposedMaterials = new Set<THREE.Material>();
	const disposedTextures = new Set<THREE.Texture>();
	obj.traverse((child) => {
		const mesh = child as THREE.Mesh;
		if (mesh.geometry && typeof mesh.geometry.dispose === 'function') {
			mesh.geometry.dispose();
		}
		if (!mesh.material) {
			return;
		}
		const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
		for (const mat of mats) {
			if (disposedMaterials.has(mat)) {
				continue;
			}
			disposedMaterials.add(mat);
			const rec = mat as unknown as Record<string, unknown>;
			for (const prop of ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'aoMap']) {
				const tex = rec[prop];
				if (tex && typeof (tex as THREE.Texture).dispose === 'function' && !disposedTextures.has(tex as THREE.Texture)) {
					disposedTextures.add(tex as THREE.Texture);
					(tex as THREE.Texture).dispose();
				}
			}
			mat.dispose();
		}
	});
}

function createViewer(container: HTMLElement, options?: { theme?: ViewerTheme }): JigCraftViewerController {
	const theme: ViewerTheme = options?.theme === 'dark' ? 'dark' : 'light';
	const pal = PALETTES[theme];

	const scene = new THREE.Scene();
	scene.background = new THREE.Color(pal.bg);

	const width = Math.max(120, container.clientWidth || 480);
	const height = Math.max(120, container.clientHeight || 300);

	// Use Z-up so CAD/STL/GLB coordinates match JLCEDA and build123d directly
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
	renderer.toneMapping = THREE.ACESFilmicToneMapping;
	renderer.toneMappingExposure = 1.08;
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

	const hemiLight = new THREE.HemisphereLight(pal.hemiSky, pal.hemiGround, 0.92);
	hemiLight.position.set(0, 0, 160);
	scene.add(hemiLight);

	const keyLight = new THREE.DirectionalLight(0xFFFFFF, pal.keyIntensity);
	keyLight.position.set(90, -110, 140);
	scene.add(keyLight);

	const fillLight = new THREE.DirectionalLight(0xBFD7FF, 0.65);
	fillLight.position.set(-100, 95, 70);
	scene.add(fillLight);

	const rimLight = new THREE.DirectionalLight(0xFFFFFF, 0.42);
	rimLight.position.set(0, 120, -80);
	scene.add(rimLight);

	let grid = new THREE.GridHelper(180, 18, pal.gridMain, pal.gridSub);
	grid.rotation.x = Math.PI / 2;
	grid.position.z = -18;
	scene.add(grid);

	const rootGroup = new THREE.Group();
	scene.add(rootGroup);

	const stlLoader = new STLLoader();
	const gltfLoader = new GLTFLoader();
	const clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 9999);
	const parts: PartEntry[] = [];
	const combinedBox = new THREE.Box3();
	let baseCenter = new THREE.Vector3();
	const baseSize = new THREE.Vector3(0, 0, 0);
	let baseRadius = 45;
	let currentClipAxis: ClipAxis = 'none';
	let currentClipRatio = 1.0;
	let currentWireframe = false;
	let currentExplode = 0;
	let gridSpan = 180;
	let disposed = false;
	let paused = false;
	let pointerActive = false;
	let settleFrames = 0;
	let rafId = 0;
	let loadSeq = 0;

	function parseGlbBuffer(buffer: ArrayBuffer): Promise<THREE.Group> {
		return new Promise((resolve, reject) => {
			gltfLoader.parse(
				buffer,
				'',
				(gltf) => {
					resolve(gltf.scene);
				},
				(err) => {
					reject(err instanceof Error ? err : new Error(String(err)));
				},
			);
		});
	}

	function tick(): void {
		rafId = 0;
		if (disposed || paused) {
			return;
		}
		const prevPos = camera.position.clone();
		const prevTgt = controls.target.clone();
		controls.update();
		renderer.render(scene, camera);
		const moved = prevPos.distanceToSquared(camera.position) + prevTgt.distanceToSquared(controls.target) > 1e-8;
		if (settleFrames > 0) {
			settleFrames -= 1;
		}
		if (pointerActive || moved || settleFrames > 0) {
			rafId = requestAnimationFrame(tick);
		}
	}

	function scheduleRender(frames = 2): void {
		if (disposed || paused) {
			return;
		}
		settleFrames = Math.max(settleFrames, frames);
		if (!rafId) {
			rafId = requestAnimationFrame(tick);
		}
	}

	controls.addEventListener('start', () => {
		pointerActive = true;
		scheduleRender(4);
	});
	controls.addEventListener('change', () => {
		scheduleRender(2);
	});
	controls.addEventListener('end', () => {
		pointerActive = false;
		scheduleRender(12);
	});

	function setMaterialWireframe(mat: THREE.Material, enabled: boolean): void {
		if ('wireframe' in mat) {
			(mat as THREE.MeshStandardMaterial).wireframe = enabled;
		}
	}

	function applyClipState(): void {
		if (currentClipAxis === 'none') {
			for (const entry of parts) {
				for (const mat of entry.materials) {
					mat.clippingPlanes = [];
					mat.needsUpdate = true;
				}
			}
			return;
		}
		const b = new THREE.Box3();
		if (parts.length > 0) {
			for (const entry of parts) {
				b.expandByObject(entry.object);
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
			for (const mat of entry.materials) {
				mat.clippingPlanes = [clipPlane];
				mat.needsUpdate = true;
			}
		}
	}

	function applyExplode(): void {
		let maxDrop = 0;
		for (const entry of parts) {
			entry.object.position.set(0, 0, entry.explodeDir * currentExplode);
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

	function setViewPreset(preset: ViewPreset): void {
		const dist = Math.max(36, baseRadius * 2.55);
		if (preset === 'top') {
			camera.position.set(0, -0.01, dist * 1.18);
		}
		else if (preset === 'front') {
			camera.position.set(0, -dist * 1.18, 0.01);
		}
		else if (preset === 'right') {
			camera.position.set(dist * 1.18, 0, 0.01);
		}
		else {
			camera.position.set(dist * 0.72, -dist * 0.84, dist * 0.62);
		}
		controls.target.set(0, 0, 0);
		controls.update();
		scheduleRender(2);
	}

	function resetCamera(): void {
		setViewPreset('iso');
	}

	function clearParts(): void {
		for (const entry of parts) {
			rootGroup.remove(entry.object);
			disposeObjectTree(entry.object);
		}
		parts.length = 0;
	}

	async function loadParts(inputs: ViewerPartInput[]): Promise<void> {
		const mySeq = ++loadSeq;
		const parsedEntries: PartEntry[] = [];
		const nextBox = new THREE.Box3();

		for (const item of inputs) {
			if (disposed || mySeq !== loadSeq) {
				for (const pe of parsedEntries) {
					disposeObjectTree(pe.object);
				}
				return;
			}
			if (!item.buffer || item.buffer.byteLength < 64) {
				continue;
			}
			const isHighlight = Boolean(item.highlight || item.key === 'clash');
			const visible = item.defaultVisible !== false;

			if (isGlbBuffer(item.buffer, item.format)) {
				const gltfScene = await parseGlbBuffer(item.buffer);
				if (disposed || mySeq !== loadSeq) {
					disposeObjectTree(gltfScene);
					for (const pe of parsedEntries) {
						disposeObjectTree(pe.object);
					}
					return;
				}
				const wrapper = new THREE.Group();
				wrapper.name = item.key;
				wrapper.add(gltfScene);
				wrapper.visible = visible;

				const mats: THREE.Material[] = [];
				let tris = 0;
				const forceOpacity = item.opacity != null && item.opacity < 1 ? item.opacity : null;
				wrapper.traverse((child) => {
					const mesh = child as THREE.Mesh;
					if (!mesh.isMesh) {
						return;
					}
					const geom = mesh.geometry;
					if (geom) {
						if (!geom.getAttribute('normal')) {
							geom.computeVertexNormals();
						}
						if (geom.index) {
							tris += Math.floor(geom.index.count / 3);
						}
						else {
							const posAttr = geom.getAttribute('position');
							if (posAttr) {
								tris += Math.floor(posAttr.count / 3);
							}
						}
					}
					const rawMats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
					for (const m of rawMats) {
						if (!m) {
							continue;
						}
						m.side = THREE.DoubleSide;
						m.clippingPlanes = [];
						setMaterialWireframe(m, currentWireframe);
						if (forceOpacity !== null) {
							m.transparent = true;
							m.opacity = forceOpacity;
							m.depthWrite = false;
						}
						m.needsUpdate = true;
						mats.push(m);
					}
				});
				const objBox = new THREE.Box3().setFromObject(wrapper);
				if (!objBox.isEmpty()) {
					nextBox.union(objBox);
				}
				parsedEntries.push({
					key: item.key,
					label: item.label,
					explodeDir: isHighlight ? 0 : (item.explodeDir ?? 0),
					object: wrapper,
					materials: mats,
					triangles: tris,
				});
				continue;
			}

			if (item.buffer.byteLength < 84) {
				continue;
			}
			const geom = stlLoader.parse(item.buffer);
			geom.computeVertexNormals();
			geom.computeBoundingBox();
			if (geom.boundingBox) {
				nextBox.union(geom.boundingBox);
			}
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
			mesh.visible = visible;
			if (isHighlight) {
				mesh.renderOrder = 20;
			}
			const posAttr = geom.getAttribute('position');
			const tris = posAttr ? Math.floor(posAttr.count / 3) : 0;
			parsedEntries.push({
				key: item.key,
				label: item.label,
				explodeDir: isHighlight ? 0 : (item.explodeDir ?? 0),
				object: mesh,
				materials: [mat],
				triangles: tris,
			});
		}

		if (disposed || mySeq !== loadSeq) {
			for (const pe of parsedEntries) {
				disposeObjectTree(pe.object);
			}
			return;
		}

		clearParts();
		combinedBox.copy(nextBox);
		for (const pe of parsedEntries) {
			parts.push(pe);
			rootGroup.add(pe.object);
		}
		if (!combinedBox.isEmpty()) {
			combinedBox.getCenter(baseCenter);
			combinedBox.getSize(baseSize);
			rootGroup.position.set(-baseCenter.x, -baseCenter.y, -baseCenter.z);
			baseRadius = Math.max(12, baseSize.length() * 0.5);
			grid.position.z = combinedBox.min.z - baseCenter.z - Math.max(4, currentExplode);
			gridSpan = Math.max(120, Math.ceil(Math.max(baseSize.x, baseSize.y) * 2.4 / 10) * 10);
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
			baseSize.set(0, 0, 0);
			baseRadius = 45;
		}
		applyExplode();
		applyClipState();
		resetCamera();
	}

	function setExplode(mm: number): void {
		currentExplode = Math.max(0, Number(mm) || 0);
		applyExplode();
		scheduleRender(2);
	}

	function setClip(axis: ClipAxis, ratio: number): void {
		currentClipAxis = axis;
		currentClipRatio = Math.max(0, Math.min(1, Number(ratio)));
		applyClipState();
		scheduleRender(2);
	}

	function setPartVisible(key: string, visible: boolean): void {
		const found = parts.find(p => p.key === key);
		if (found) {
			found.object.visible = Boolean(visible);
			scheduleRender(2);
		}
	}

	function setWireframe(enabled: boolean): void {
		currentWireframe = Boolean(enabled);
		for (const entry of parts) {
			for (const mat of entry.materials) {
				setMaterialWireframe(mat, currentWireframe);
			}
		}
		scheduleRender(2);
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
		scheduleRender(2);
	}

	function setPaused(nextPaused: boolean): void {
		paused = Boolean(nextPaused);
		if (paused) {
			if (rafId) {
				cancelAnimationFrame(rafId);
				rafId = 0;
			}
			return;
		}
		resize();
		scheduleRender(2);
	}

	function getState(): ViewerStateSnapshot {
		return {
			explode: currentExplode,
			clipAxis: currentClipAxis,
			clipRatio: currentClipRatio,
			wireframe: currentWireframe,
			hiddenKeys: parts.filter(p => !p.object.visible).map(p => p.key),
		};
	}

	function applyViewState(snap: Partial<ViewerStateSnapshot>): void {
		if (snap.explode != null) {
			currentExplode = Math.max(0, Number(snap.explode) || 0);
			applyExplode();
		}
		if (snap.clipAxis != null) {
			currentClipAxis = snap.clipAxis;
		}
		if (snap.clipRatio != null) {
			currentClipRatio = Math.max(0, Math.min(1, Number(snap.clipRatio)));
		}
		if (snap.clipAxis != null || snap.clipRatio != null) {
			applyClipState();
		}
		if (snap.wireframe != null) {
			currentWireframe = Boolean(snap.wireframe);
			for (const entry of parts) {
				for (const mat of entry.materials) {
					setMaterialWireframe(mat, currentWireframe);
				}
			}
		}
		if (Array.isArray(snap.hiddenKeys)) {
			const hidden = new Set(snap.hiddenKeys);
			for (const entry of parts) {
				entry.object.visible = !hidden.has(entry.key);
			}
		}
		scheduleRender(2);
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
		scheduleRender(2);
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

	scheduleRender(2);

	function dispose(): void {
		disposed = true;
		loadSeq += 1;
		if (rafId) {
			cancelAnimationFrame(rafId);
			rafId = 0;
		}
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

	function getStats(): { partCount: number; triangles: number; hasWebGL: boolean; sizeMm: [number, number, number] } {
		return {
			partCount: parts.length,
			triangles: parts.reduce((acc, p) => acc + p.triangles, 0),
			hasWebGL: true,
			sizeMm: [
				Number(baseSize.x.toFixed(1)),
				Number(baseSize.y.toFixed(1)),
				Number(baseSize.z.toFixed(1)),
			],
		};
	}

	return {
		loadParts,
		setExplode,
		setClip,
		setPartVisible,
		setWireframe,
		setTheme,
		setViewPreset,
		setPaused,
		getState,
		applyViewState,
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
